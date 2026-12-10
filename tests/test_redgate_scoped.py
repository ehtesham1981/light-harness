# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""The scoped red gate (issue #31): with `test_cmd_files` set, `redgate` runs only the task's own test
files (`task_test_files()`), every red-gate refusal still happens, and `verify` still requires every test
that passed in the baseline to run and pass in the full suite. Without `test_cmd_files`, the red gate is
the same as today apart from one `- Mode: full suite` line in its contract block.

End-to-end tests drive a copy of the plugin by subprocess against toy repos (tests/lh_scoped.py): a real
pytest suite behind an argv-logging wrapper, a deterministic runner shaped like `node --test {files}`, and,
where node is installed, a real `node --test` suite. Unit tests call harness.run_tests / run_suite /
suite_timer in process, and telemetry.kpis / render for `metrics`.

Oracle caveat: "the same as today" is checked against tests/base_harness (harness.py and telemetry.py of
release 1.9.0, kept for an earlier issue's preservation tests). Its red gate and metrics rendering match
this branch's base commit apart from a `print_runner_warning` call, which prints nothing for these toys. If
tests/base_harness is ever replaced by a newer base, the default-mode and metrics comparisons follow it.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import harness as H  # noqa: E402
import lh_scoped as S  # noqa: E402
import lh_toy as T  # noqa: E402
import telemetry  # noqa: E402
from lh_machine import isolate  # noqa: E402

# --- task test files ---------------------------------------------------------------------------------
NEW_IN_A = S.PY_TEST_A + '''

def test_new():
    """AC-1"""
    from src.t import triple
    assert triple(2) == 6
'''
NEW_C = '''from src.t import triple


def test_c_new():
    """AC-1: triple(3) is 9"""
    assert triple(3) == 9
'''
PY_T = '''def test_t_new():
    """AC-1"""
    from src.t import triple
    assert triple(2) == 6
'''
PY_STUB = "def triple(x):\n    raise NotImplementedError\n"
PY_IMPL = "def triple(x):\n    return 3 * x\n"

FAKE_T = '''def test_ac1():
    """AC-1"""
    from src.t import triple
    assert triple(2) == 6
'''
SKIPPED = '''

class Skipped(Exception):
    pass


def test_ac1_later():
    """AC-1"""
    raise Skipped("later")
'''
VACUOUS = '''

def test_ac1_vacuous():
    """AC-1"""
    assert True
'''
SWEEP = '''

def test_br2_sweep():
    """AC-1 BR-2 [sweep]: every int from -50 to 50"""
    from src.t import triple
    for x in range(-50, 51):
        assert triple(x) % 3 == 0
'''

PRES_SWEEP = '''

def test_br2_sweep():
    """AC-1 BR-2 [sweep]: double keeps its base-commit result for every int from -50 to 50"""
    from src.m import double
    for x in range(-50, 51):
        assert double(x) == x + x
'''
BAD_FILES_CMDS = {
    "empty-list": [],
    "string": "python run_files.py --test {files}",
    "no-files-element": ["python", "run_files.py", "--test"],
    "files-inside-an-element": ["python", "run_files.py", "--x={files}"],
    "non-string-element": [1, "{files}"],
}
BAD_FILES_MSG = 'test_cmd_files must be a list of strings with a "{files}" argument'

RG_KEYS = {"tests", "existing", "passing_at_red", "passing_sweeps", "allow_passing", "base", "plan_hash", "when"}


@pytest.fixture
def base(tmp_path_factory):
    return tmp_path_factory.getbasetemp()


def files_of(run: dict) -> list:
    """The file arguments of a logged runner call (its non-option arguments)."""
    return [a for a in run["argv"] if not a.startswith("-")]


def redgate_records(toy) -> list:
    return [r for r in toy.suite_records() if r.get("gate") == "redgate"]


def block_lines(toy, name="redgate") -> list:
    return toy.block(name).splitlines()


# =====================================================================================================
# 1. Scoped mode, real pytest
# =====================================================================================================
def test_scoped_pytest_red_gate_runs_only_task_files(base, tmp_path):
    """issue #31: with `test_cmd_files` set, the red gate runs only the test files the task added or changed
    (tests/test_a.py, changed, and tests/test_c.py, new), in order, as ROOT-relative paths. test_old inside
    the changed file passed in the baseline, so it is existing (not new and passing on stubs). The untouched
    tests/test_b.py doesn't run at the red gate, yet its ids are in redgate.json `tests` (from the baseline),
    and `verify` runs the full suite, where they run and pass. The block says `scoped to 2 task test files`,
    the suite record has scope `targeted`, and `metrics` shows the targeted run."""
    toy = S.task(base, "py-scoped", tmp_path / "t")
    baseline = S.baseline_passing(toy)
    assert baseline == ["tests.test_a::test_old", "tests.test_b::test_b_legacy", "tests.test_b::test_b_old"]
    S.put(toy, {"tests/test_a.py": NEW_IN_A, "tests/test_c.py": NEW_C, "src/t.py": PY_STUB})
    toy.ok("redgate")

    runs = S.runs(toy)
    assert len(runs) == 1, runs
    rg = runs[0]
    assert files_of(rg) == ["tests/test_a.py", "tests/test_c.py"], rg
    assert rg["argv"][0] == "-q" and rg["argv"][-1].startswith("--junitxml="), rg
    assert set(rg["ids"]) == {"tests.test_a::test_new", "tests.test_a::test_old", "tests.test_c::test_c_new"}, rg
    assert not any(i.startswith("tests.test_b::") for i in rg["ids"]), "test_b ran at the scoped red gate"

    meta = S.gate_file(toy, "redgate.json")
    assert meta["existing"] == ["tests.test_a::test_old"], meta
    assert meta["passing_at_red"] == [] and meta["passing_sweeps"] == [], meta
    assert meta["tests"] == sorted(set(baseline) | set(rg["ids"])), meta
    assert "tests.test_a::test_new" in meta["tests"] and "tests.test_a::test_new" not in meta["existing"]
    assert meta.get("mode") == "scoped" and meta.get("files") == ["tests/test_a.py", "tests/test_c.py"], meta

    lines = block_lines(toy)
    assert "- Mode: scoped to 2 task test files" in lines and "- Mode: full suite" not in lines, lines
    assert [r.get("scope") for r in redgate_records(toy)] == ["targeted"], toy.suite_records()
    metrics = toy.ok("metrics")
    assert re.search(r"\(1 targeted\)", metrics), metrics

    S.put(toy, {"src/t.py": PY_IMPL})
    out = toy.ok("verify")
    full = S.runs(toy)[-1]
    assert files_of(full) == [], full  # verify runs the full suite (test_cmd, no files)
    assert set(full["ids"]) == set(meta["tests"]), full
    assert "Green gate: test suite passed" in out, out
    assert [r.get("scope") for r in toy.suite_records() if r.get("gate") == "verify"] == ["full"]


# =====================================================================================================
# 2. Every refusal still happens in scoped mode (deterministic `node --test {files}`-shaped runner)
# =====================================================================================================
REFUSALS = [
    # (id, task test file, message the red gate dies with, whether a suite run happens first)
    ("all-pass-on-stubs", '''def test_ac1():\n    """AC-1"""\n    assert True\n''',
     "tests PASS before implementation", True),
    ("collection-error", "import src.no_such_module\n\n" + FAKE_T, "test run exited 2", True),
    ("skipped-test", FAKE_T + SKIPPED, "skipped tests at red gate: tests.test_t::test_ac1_later", True),
    ("new-test-passing-on-stubs", FAKE_T + VACUOUS, "already pass against the stubs", True),
    ("missing-ac-reference", FAKE_T.replace('"""AC-1"""', '"""triple"""'), "don't reference: AC-1", False),
]


@pytest.mark.parametrize("test_file,message,ran", [r[1:] for r in REFUSALS], ids=[r[0] for r in REFUSALS])
def test_scoped_red_gate_refusals(base, tmp_path, test_file, message, ran):
    """issue #31: in scoped mode the red gate refuses as it does today: all tests pass on stubs (exit 0), a
    collection error (exit 2, not in red_exit_codes), a skipped test, a new test passing on stubs without
    --allow-passing, a test file without an AC reference (refused before any run). The run it refuses on
    is the scoped one: only tests/test_t.py is passed to the runner."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": test_file, "src/t.py": PY_STUB})
    rc, out = toy.h("redgate")
    assert rc != 0 and message in out, out
    assert S.gate_file(toy, "redgate.json") is None, "the red gate was recorded"
    runs = S.runs(toy)
    if ran:
        assert [files_of(r) for r in runs] == [["tests/test_t.py"]], runs
    else:
        assert runs == [], runs


def test_scoped_red_gate_refuses_missing_sweep_tag(base, tmp_path):
    """issue #31: in scoped mode an [Invariant] rule (BR-2) without a `BR-2 [sweep]` test is still refused
    (before any run); with the tagged sweep, which fails on the stub, the scoped red gate passes."""
    toy = S.task(base, "fake-scoped-inv", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": FAKE_T, "src/t.py": PY_STUB})
    rc, out = toy.h("redgate")
    assert rc != 0 and "no generated sweep" in out and "BR-2 [Invariant]" in out, out
    assert S.runs(toy) == []
    S.put(toy, {"tests/test_t.py": FAKE_T + SWEEP})
    toy.ok("redgate")
    assert [files_of(r) for r in S.runs(toy)] == [["tests/test_t.py"]]
    assert S.gate_file(toy, "redgate.json")["mode"] == "scoped"
    assert "Sweeps:" not in toy.ok("status")  # an approved in-suite test needs no independent sweeper


def test_scoped_red_gate_allow_passing(base, tmp_path):
    """issue #31: --allow-passing still lets a new test that passes on stubs through in scoped mode, and
    redgate.json lists it in `passing_at_red`."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": FAKE_T + VACUOUS, "src/t.py": PY_STUB})
    toy.ok("redgate", "--allow-passing", "kept as a smoke test")
    meta = S.gate_file(toy, "redgate.json")
    assert meta["passing_at_red"] == ["tests.test_t::test_ac1_vacuous"], meta
    assert meta["allow_passing"] == "kept as a smoke test"
    assert [files_of(r) for r in S.runs(toy)] == [["tests/test_t.py"]]


def test_scoped_existing_test_in_changed_file_is_existing(base, tmp_path):
    """issue #31: a baseline-passing test inside a test file the task changed (tests/test_old.py gains
    test_ac1) runs at the scoped red gate and counts as existing: no --allow-passing is needed, and
    redgate.json has it in `existing`, not in `passing_at_red`. The untouched tests/test_other.py doesn't
    run, but its id is in `tests`."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/test_old.py": S.FAKE_OLD + "\n\n" + FAKE_T, "src/t.py": PY_STUB})
    toy.ok("redgate")
    run, = S.runs(toy)
    assert files_of(run) == ["tests/test_old.py"]
    assert set(run["ids"]) == {"tests.test_old::test_ac1", "tests.test_old::test_double"}, run
    meta = S.gate_file(toy, "redgate.json")
    assert meta["existing"] == ["tests.test_old::test_double"] and meta["passing_at_red"] == [], meta
    assert meta["tests"] == ["tests.test_old::test_ac1", "tests.test_old::test_double",
                             "tests.test_other::test_other"], meta
    assert meta["files"] == ["tests/test_old.py"]
    assert "- Mode: scoped to 1 task test file" in block_lines(toy), block_lines(toy)


def test_scoped_red_gate_passes_only_code_files(base, tmp_path):
    """issue #31 (decision A): the task adds tests/fixtures/data.json and changes tests/helpers.py alongside
    its new tests/test_t.py. Only the code files (by suffix) go to the runner: helpers.py and test_t.py, not
    data.json; redgate.json `files` and the mode line count only those two."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": FAKE_T, "tests/fixtures/data.json": '{"x": 2, "expect": 6}\n',
                "tests/helpers.py": S.HELPERS + "\n\ndef three():\n    return 3\n", "src/t.py": PY_STUB})
    toy.ok("redgate")
    rg, = S.runs(toy)
    assert files_of(rg) == ["tests/helpers.py", "tests/test_t.py"], rg
    meta = S.gate_file(toy, "redgate.json")
    assert meta["files"] == ["tests/helpers.py", "tests/test_t.py"], meta
    assert "- Mode: scoped to 2 task test files" in block_lines(toy), block_lines(toy)


def test_scoped_red_gate_with_no_tests_before_task_stays_scoped(base, tmp_path):
    """issue #56 (replaces #31's decision B for this case): with test_cmd_files set and no file matching
    test_globs when the task entered Build, an empty baseline is recorded, so the red gate runs only the
    task's test files instead of silently falling back to the full suite."""
    toy = S.task(base, "fake-nobase-scoped", tmp_path / "t")
    assert S.gate_file(toy, "baseline.json") == {**S.gate_file(toy, "baseline.json"), "passing": [], "skipped": []}
    S.put(toy, {"tests/test_t.py": FAKE_T, "src/t.py": PY_STUB})
    rc, out, err = toy.run_split("redgate")
    assert rc == 0, out + err
    assert "no baseline recorded" not in out, (out, err)
    assert [files_of(r) for r in S.runs(toy)] == [["tests/test_t.py"]], S.runs(toy)
    assert "- Mode: scoped to 1 task test file" in block_lines(toy), block_lines(toy)
    assert [r.get("scope") for r in redgate_records(toy)] == ["targeted"]


def test_scoped_red_gate_rejects_bad_test_cmd_files(base, tmp_path):
    """issue #31 (decision E): a `test_cmd_files` that isn't a non-empty list of strings holding an element
    exactly "{files}" makes the red gate refuse before any suite run, for each malformed shape."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": FAKE_T, "src/t.py": PY_STUB})
    good = json.loads(toy.config.read_text(encoding="utf-8"))
    for name, bad in BAD_FILES_CMDS.items():
        toy.config.write_text(json.dumps(dict(good, test_cmd_files=bad), indent=2) + "\n", encoding="utf-8")
        rc, out = toy.h("redgate")
        assert rc != 0 and BAD_FILES_MSG in out, (name, out)
        assert S.runs(toy) == [], (name, S.runs(toy))
        assert S.gate_file(toy, "redgate.json") is None, name


def test_scoped_preservation_sweep_passing_on_stubs(base, tmp_path):
    """issue #31: a tagged Preservation sweep (BR-2 [Preservation]) that passes on stubs keeping the base
    code is accepted in scoped mode without --allow-passing and listed in `passing_sweeps`; the run is
    scoped to tests/test_t.py."""
    toy = S.task(base, "fake-scoped-pres", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": FAKE_T + PRES_SWEEP, "src/t.py": PY_STUB})
    toy.ok("redgate")
    meta = S.gate_file(toy, "redgate.json")
    assert meta["passing_sweeps"] == ["tests.test_t::test_br2_sweep"] and meta["passing_at_red"] == [], meta
    assert [files_of(r) for r in S.runs(toy)] == [["tests/test_t.py"]]
    assert meta["mode"] == "scoped"


def test_scoped_existing_test_failing_on_stubs_warns(base, tmp_path):
    """issue #31: a baseline test in a changed file (tests/test_old.py::test_double) that fails against the
    stubs (the stub commit breaks src/m.double) is a warning in the block, not a refusal, in scoped mode."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/test_old.py": S.FAKE_OLD + "\n\n" + FAKE_T, "src/t.py": PY_STUB,
                "src/m.py": "def double(x):\n    raise NotImplementedError\n"})
    toy.ok("redgate")
    assert [files_of(r) for r in S.runs(toy)] == [["tests/test_old.py"]]
    want = "- ⚠ Existing tests failing against the stubs (must pass again at verify): tests.test_old::test_double"
    assert want in block_lines(toy), block_lines(toy)
    assert S.gate_file(toy, "redgate.json")["existing"] == ["tests.test_old::test_double"]


def test_scoped_untracked_task_test_file_is_passed(base, tmp_path):
    """issue #31: a task test file that is written but not committed (untracked) is one of the task's test
    files and is passed to the scoped run."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"src/t.py": PY_STUB})
    S.put(toy, {"tests/test_t.py": FAKE_T}, commit=False)
    toy.ok("redgate")
    assert [files_of(r) for r in S.runs(toy)] == [["tests/test_t.py"]], S.runs(toy)
    assert S.gate_file(toy, "redgate.json")["files"] == ["tests/test_t.py"]


# =====================================================================================================
# 3. Deleting, skipping or breaking an existing passing test fails verify, in both modes
# =====================================================================================================
MODES = {"scoped": "py-scoped", "default": "py-default"}


@pytest.mark.parametrize("mode", list(MODES))
def test_old_test_broken_by_implementation_fails_verify(base, tmp_path, mode):
    """issue #31: after the red gate the implementation breaks src/m.double, which tests/test_b.py (never
    touched by the task, so not run by a scoped red gate) asserts on. verify fails in both modes: the suite
    exits non-zero, and tests.test_b::test_b_old is a failing red-gate test (default mode: from the full
    red-gate run's ids; scoped mode: from the baseline ids added to redgate.json `tests`)."""
    toy = S.task(base, MODES[mode], tmp_path / "t")
    S.put(toy, {"tests/test_t.py": PY_T, "src/t.py": PY_STUB})
    toy.ok("redgate")
    S.put(toy, {"src/t.py": PY_IMPL, "src/m.py": "def double(x):\n    return x * 3\n"})
    if mode == "scoped":
        assert "tests.test_b::test_b_old" in S.gate_file(toy, "redgate.json")["tests"]
    rc, out = toy.h("verify")
    assert rc != 0, out
    assert "test suite failed" in out, out
    assert "Green gate: red-gate test is failed: tests.test_b::test_b_old" in out, out


@pytest.mark.parametrize("mode", list(MODES))
def test_old_test_skipped_by_implementation_fails_verify(base, tmp_path, mode):
    """issue #31: after the red gate the implementation deletes src/legacy.py, so pytest skips the untouched
    tests.test_b::test_b_legacy. The suite still exits 0; only the check that every red-gate test id runs
    and passes catches it (default mode: the id came from the full red-gate run; scoped mode: from the
    baseline ids in redgate.json `tests`)."""
    toy = S.task(base, MODES[mode], tmp_path / "t")
    S.put(toy, {"tests/test_t.py": PY_T, "src/t.py": PY_STUB})
    toy.ok("redgate")
    S.put(toy, {"src/t.py": PY_IMPL, "src/legacy.py": None})
    rc, out = toy.h("verify")
    assert rc != 0, out
    assert "test suite passed" in out, out  # the suite itself is green: the id check is what fails
    assert "is skipped: tests.test_b::test_b_legacy" in out, out


def test_old_test_skipped_by_stub_before_red_gate(base, tmp_path):
    """issue #31: the stub commit deletes src/legacy.py, so test_b_legacy is skipped before the red gate.
    Default mode: the full red-gate run sees the skip and refuses (`skipped tests at red gate`). Scoped mode:
    tests/test_b.py isn't run, so the red gate passes, and verify then fails on the baseline id
    tests.test_b::test_b_legacy being skipped (the suite itself exits 0)."""
    default = S.task(base, "py-default", tmp_path / "d")
    S.put(default, {"tests/test_t.py": PY_T, "src/t.py": PY_STUB, "src/legacy.py": None})
    rc, out = default.h("redgate")
    assert rc != 0 and "skipped tests at red gate: tests.test_b::test_b_legacy" in out, out

    scoped = S.task(base, "py-scoped", tmp_path / "s")
    S.put(scoped, {"tests/test_t.py": PY_T, "src/t.py": PY_STUB, "src/legacy.py": None})
    scoped.ok("redgate")
    assert "tests.test_b::test_b_legacy" in S.gate_file(scoped, "redgate.json")["tests"]
    S.put(scoped, {"src/t.py": PY_IMPL})
    rc, out = scoped.h("verify")
    assert rc != 0 and "test suite passed" in out and "is skipped: tests.test_b::test_b_legacy" in out, out


DELETIONS = {
    # deleted before the red gate: (files written with the task test, the baseline id that disappears)
    "whole-file": ({"tests/test_b.py": None}, "tests.test_b::test_b_old"),
    # tests/test_a.py rewritten to hold only a new AC-1 test: test_old is gone
    "one-test-in-changed-file": ({"tests/test_a.py": PY_T}, "tests.test_a::test_old"),
}


@pytest.mark.parametrize("kind", list(DELETIONS))
def test_scoped_old_test_deleted_before_red_gate_fails_verify(base, tmp_path, kind):
    """issue #31: in scoped mode a task deletes an existing passing test before the red gate (the whole
    tests/test_b.py, or test_old from tests/test_a.py, which it rewrites). Nothing at the red gate notices
    (the file isn't in the red-gate tree, or the changed file runs without the test). verify fails because
    the baseline id is in redgate.json `tests` and no longer runs."""
    extra, gone = DELETIONS[kind]
    toy = S.task(base, "py-scoped", tmp_path / "t")
    files = {"tests/test_t.py": PY_T, "src/t.py": PY_STUB}
    files.update(extra)
    S.put(toy, files)
    toy.ok("redgate")
    assert gone in S.gate_file(toy, "redgate.json")["tests"]
    S.put(toy, {"src/t.py": PY_IMPL})
    rc, out = toy.h("verify")
    assert rc != 0 and f"no longer runs: {gone}" in out, out


@pytest.mark.parametrize("kind", list(DELETIONS))
def test_default_old_test_deleted_before_red_gate_fails_verify(base, tmp_path, kind):
    """issue #31 acceptance ("a task that deletes ... an existing passing test still fails verify, in both
    modes"): the same deletions in default mode. The full red-gate run never sees the deleted test, so the
    red-gate ids don't hold it and the file-deletion check doesn't apply (the file isn't in the red-gate
    tree); only a baseline-id check at verify catches it. NOTE: this fails on today's code; it pins the
    reading that verify checks the baseline ids in both modes (a deliberate deviation from "verify results
    identical to today"), with its own message for an id that isn't a red-gate id; default-mode redgate.json
    `tests` stays the full run's ids (no union with the baseline)."""
    extra, gone = DELETIONS[kind]
    toy = S.task(base, "py-default", tmp_path / "t")
    files = {"tests/test_t.py": PY_T, "src/t.py": PY_STUB}
    files.update(extra)
    S.put(toy, files)
    toy.ok("redgate")
    assert gone not in S.gate_file(toy, "redgate.json")["tests"]
    S.put(toy, {"src/t.py": PY_IMPL})
    rc, out = toy.h("verify")
    assert rc != 0, out
    assert f"Green gate: existing test (passed before this task) no longer runs: {gone}" in out, out


@pytest.mark.parametrize("mode", list(MODES))
def test_old_test_file_deleted_after_red_gate_fails_verify(base, tmp_path, mode):
    """issue #31: deleting the untouched tests/test_b.py after the red gate fails verify in both modes:
    the red-gate tree holds the file (the whole tree is snapshotted, scoped or not), so the integrity check
    reports `red-gate file deleted`; its ids no longer run either."""
    toy = S.task(base, MODES[mode], tmp_path / "t")
    S.put(toy, {"tests/test_t.py": PY_T, "src/t.py": PY_STUB})
    toy.ok("redgate")
    S.put(toy, {"src/t.py": PY_IMPL, "tests/test_b.py": None})
    rc, out = toy.h("verify")
    assert rc != 0 and "red-gate file deleted: tests/test_b.py" in out, out
    assert "no longer runs: tests.test_b::test_b_old" in out, out


# =====================================================================================================
# 4. `node --test {files}`: a real node suite (where node is installed) and the fake runner
# =====================================================================================================
def _node_version():
    """(major, minor) of the installed node, or None (not installed / unreadable)."""
    if shutil.which("node") is None:
        return None
    try:
        out = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.(\d+)", out.strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


@pytest.mark.skipif((_node_version() or (0, 0)) < (20, 11),
                    reason="needs node 20.11 or later (node --test with the junit reporter)")
def test_node_test_scoped_red_gate(base, tmp_path):
    """issue #31: `test_cmd_files: ["node", "--test", "--test-reporter=junit",
    "--test-reporter-destination=.light-harness/junit.xml", "{files}"]` (reporter flags before the files:
    node reads every argument after the first file as a file, so this config sets `junit_arg` to ""). The red
    gate loads only tests/t.test.js (each node test file logs itself when loaded); verify loads all three
    and passes once triple is implemented."""
    toy = S.task(base, "node-scoped", tmp_path / "t")
    baseline = set(S.baseline_passing(toy))
    assert len(baseline) == 2, baseline
    test = S.NODE_HEAD + ("const { triple } = require('../src/t.js');\n"
                          "test('AC-1 triple of 2 is 6', () => { assert.strictEqual(triple(2), 6); });\n")
    S.put(toy, {"tests/t.test.js": test,
                "src/t.js": "module.exports.triple = () => { throw new Error('not implemented'); };\n"})
    toy.ok("redgate")
    assert [r["loaded"] for r in S.runs(toy)] == ["t.test.js"], S.runs(toy)
    meta = S.gate_file(toy, "redgate.json")
    assert meta["mode"] == "scoped" and meta["files"] == ["tests/t.test.js"], meta
    tests = set(meta["tests"])
    assert baseline < tests and meta["existing"] == [], meta  # the old tests didn't run, yet are required
    new, = tests - baseline
    assert new.endswith("AC-1 triple of 2 is 6"), meta
    assert [r.get("scope") for r in redgate_records(toy)] == ["targeted"]
    S.clear_runs(toy)
    S.put(toy, {"src/t.js": "module.exports.triple = (x) => 3 * x;\n"})
    toy.ok("verify")
    assert sorted(r["loaded"] for r in S.runs(toy)) == ["old.test.js", "other.test.js", "t.test.js"]


def test_node_shaped_fake_runner_argv(base, tmp_path):
    """issue #31: `test_cmd_files: ["python", "run_files.py", "--test", "{files}"]` (shaped like
    `node --test {files}`) with the default junit_arg: the red gate's argv is exactly
    `--test tests/test_t.py tests/test_u.py --junitxml=<path>` (one element per task test file, in order,
    junit_arg appended); verify's is `--test --junitxml=<path>` (test_cmd, unchanged)."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": FAKE_T, "tests/test_u.py": FAKE_T.replace("test_ac1", "test_ac1_u"),
                "src/t.py": PY_STUB})
    toy.ok("redgate")
    junit = (toy.task / ".light-harness" / "junit.xml").resolve()

    def split(argv):
        assert argv[-1].startswith("--junitxml="), argv
        return argv[:-1], Path(argv[-1].split("=", 1)[1]).resolve()

    rg, = S.runs(toy)
    assert split(rg["argv"]) == (["--test", "tests/test_t.py", "tests/test_u.py"], junit), rg
    assert "- Mode: scoped to 2 task test files" in block_lines(toy)
    S.put(toy, {"src/t.py": PY_IMPL})
    toy.ok("verify")
    assert split(S.runs(toy)[-1]["argv"]) == (["--test"], junit), S.runs(toy)


# =====================================================================================================
# 5. run_tests(cfg, files=...) argv, run_suite / suite_timer scope (in process)
# =====================================================================================================
@pytest.fixture
def hroot(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path / "machine", slots=2)
    repo = T.mini_repo(tmp_path / "repo")
    T.point(monkeypatch, H, repo)
    seen = []

    def fake_run_process(cmd, env, timeout, on_start=None, stdin=None):
        seen.append(list(cmd))
        return 1, "out"

    monkeypatch.setattr(H, "run_process", fake_run_process)
    monkeypatch.setattr(H, "concurrency", lambda *a, **k: 3)
    return SimpleNamespace(repo=repo, seen=seen, junit=f"--junitxml={H.JUNIT}")


def _cfg(**kw):
    cfg = dict(H.DEFAULT_CONFIG)
    cfg.update(kw)
    return cfg


def test_default_config_has_no_test_cmd_files():
    """issue #31: `test_cmd_files` is optional and absent by default (default mode is today's behaviour)."""
    assert H.DEFAULT_CONFIG.get("test_cmd_files") is None


def test_run_tests_files_none_uses_test_cmd(hroot):
    """issue #31: run_tests(cfg) and run_tests(cfg, files=None) run `test_cmd` exactly as today, even when
    `test_cmd_files` is set (python -> sys.executable, junit_arg appended)."""
    cfg = _cfg(test_cmd=["python3", "-m", "pytest", "-q"], test_cmd_files=["node", "--test", "{files}"])
    H.run_tests(cfg)
    H.run_tests(cfg, files=None)
    want = [sys.executable, "-m", "pytest", "-q", hroot.junit]
    assert hroot.seen == [want, want]


@pytest.mark.parametrize("file_attribute", [False, True], ids=["node-22", "node-24"])
def test_targeted_node_report_distinguishes_repeated_titles(hroot, monkeypatch, file_attribute):
    paths = ["tests/a.test.js", "tests/b.test.js"]
    suites = []
    for path in paths:
        T.write(hroot.repo / path, "")
        source = f' file="{(hroot.repo / path).as_posix()}"' if file_attribute else ""
        testcase = f'<testcase classname="test" name="works"{source}/>'
        contexts = "".join(f'<testsuite name="{context}">{testcase}</testsuite>' for context in ("alpha", "beta"))
        suites.append(f'<testsuite name="{path}">{contexts}</testsuite>')

    def run_process(*args, **kwargs):
        T.write(H.JUNIT, "<testsuites>" + "".join(suites) + "</testsuites>")
        return 0, ""

    monkeypatch.setattr(H, "run_process", run_process)
    command = ["node", "--test", "--test-reporter=junit"]
    cfg = _cfg(test_cmd=command, test_cmd_targeted=command + ["{files}"])
    rc, _, results = H.run_tests(cfg)
    assert rc == 0 and len(results) == 4
    assert all(test.partition("::")[2] == "works" for test in results)
    where = H.regression_report_files(cfg, results, H.LAST_FILES)
    assert sorted(where.values()) == sorted(paths * 2)
    assert all(any(test.startswith(path) and context in test.partition("::")[0] for test in results)
               for path in paths for context in ("alpha", "beta"))


@pytest.mark.parametrize("cmd,files,want", [
    (["node", "--test", "{files}"], ["a.test.js", "b.test.js"],
     ["node", "--test", "a.test.js", "b.test.js", "{junit}"]),
    (["node", "--test", "{files}"], ["b.test.js", "a.test.js"],
     ["node", "--test", "b.test.js", "a.test.js", "{junit}"]),
    (["python3", "-m", "pytest", "-q", "{files}"], ["tests/test_a.py"],
     ["{py}", "-m", "pytest", "-q", "tests/test_a.py", "{junit}"]),
    (["python", "-m", "pytest", "-n", "{concurrency}", "{files}", "-x"], ["tests/x.py", "tests/y.py"],
     ["{py}", "-m", "pytest", "-n", "3", "tests/x.py", "tests/y.py", "-x", "{junit}"]),
    (["py", "run.py", "--workers={concurrency}", "{files}"], ["/abs/tests/t.py"],
     ["{py}", "run.py", "--workers=3", "/abs/tests/t.py", "{junit}"]),
], ids=["node-two-files", "order-kept", "pytest-python3-swap", "concurrency-and-trailing-arg", "py-swap-absolute"])
def test_run_tests_files_argv(hroot, cmd, files, want):
    """issue #31: with `files`, the command is `test_cmd_files`; an element exactly `{files}` becomes one
    argv element per file in the given order; `{concurrency}` is substituted and python/python3/py become
    sys.executable as for `test_cmd`; junit_arg is appended at the end."""
    H.run_tests(_cfg(test_cmd=["never", "this"], test_cmd_files=cmd), files=files)
    expect = [hroot.junit if a == "{junit}" else sys.executable if a == "{py}" else a for a in want]
    assert hroot.seen == [expect]


def test_run_tests_files_custom_and_empty_junit_arg(hroot):
    """issue #31: a configured junit_arg is formatted and appended after the files; an empty one appends
    nothing (as with test_cmd)."""
    cmd = ["node", "--test", "{files}"]
    H.run_tests(_cfg(test_cmd_files=cmd, junit_arg="--test-reporter-destination={path}"), files=["a.test.js"])
    H.run_tests(_cfg(test_cmd_files=cmd, junit_arg=""), files=["a.test.js"])
    assert hroot.seen == [["node", "--test", "a.test.js", f"--test-reporter-destination={H.JUNIT}"],
                          ["node", "--test", "a.test.js"]]


def test_run_tests_expands_only_an_exact_files_element(hroot):
    """issue #31 (decision E): run_tests expands only an element exactly equal to "{files}"; called directly
    with `--x={files}` (which the red gate itself refuses), the element stays literal."""
    H.run_tests(_cfg(test_cmd_files=["pytest", "--x={files}"]), files=["a.py"])
    assert hroot.seen == [["pytest", "--x={files}", hroot.junit]]


ENVELOPE = {"cwd", "task", "session", "actor", "background"}


@pytest.fixture
def emitted(monkeypatch, tmp_path):
    calls = []

    def fake_emit(common, event, **kw):
        calls.append((event, {k: v for k, v in kw.items() if k not in ENVELOPE and v is not None}))

    monkeypatch.setattr(telemetry, "emit", fake_emit)
    monkeypatch.setattr(H, "quiet_common", lambda: tmp_path)
    monkeypatch.setattr(H, "quiet_slug", lambda: "t1")
    return calls


def _suites(calls):
    return [a for e, a in calls if e == "suite"]


def test_run_suite_passes_files_and_scope(monkeypatch, emitted):
    """issue #31: run_suite(cfg, gate, files=..., scope=...) calls run_tests with those files and records the
    run with that scope; run_suite(cfg, gate) keeps calling run_tests(cfg) (a one-argument replacement, as
    other tests monkeypatch it, still works) and records scope `full`."""
    calls = []

    def run_tests_two(cfg, files=None):
        calls.append(files)
        return 1, "out", {"tests.test_t::test_a": "failed"}

    monkeypatch.setattr(H, "run_tests", run_tests_two)
    ret = H.run_suite({}, "redgate", files=["tests/test_t.py"], scope="targeted")
    assert ret == (1, "out", {"tests.test_t::test_a": "failed"}) and calls == [["tests/test_t.py"]]

    def run_tests_one(cfg):
        return 0, "ok", {}

    monkeypatch.setattr(H, "run_tests", run_tests_one)
    assert H.run_suite({}, "baseline") == (0, "ok", {})
    got = [(s["gate"], s["scope"], s["result"]) for s in _suites(emitted)]
    assert got == [("redgate", "targeted", "fail"), ("baseline", "full", "pass")]


def test_suite_timer_scope(emitted):
    """issue #31: suite_timer(..., scope=...) records that scope (any string, e.g. `sweep` for another
    issue); without it the record says `full`."""
    with H.suite_timer("verify", "miss", "k" * 64) as run:
        run["rc"] = 0
    with H.suite_timer("review", scope="sweep") as run:
        run["rc"] = 1
    assert [(s["gate"], s["scope"]) for s in _suites(emitted)] == [("verify", "full"), ("review", "sweep")]


def test_suite_timer_scope_on_timeout_and_interrupt(emitted):
    """issue #31: a suite timeout and Ctrl-C are recorded with the timer's scope (`timeout` /
    `interrupted`), and the exception is re-raised."""
    with pytest.raises(H.SuiteTimeout):
        with H.suite_timer("redgate", scope="targeted"):
            raise H.SuiteTimeout(1)
    with pytest.raises(KeyboardInterrupt):
        with H.suite_timer("redgate", scope="targeted"):
            raise KeyboardInterrupt
    got = [(s["gate"], s["scope"], s["result"]) for s in _suites(emitted)]
    assert got == [("redgate", "targeted", "timeout"), ("redgate", "targeted", "interrupted")]


def test_run_suite_timeout_keeps_scope(monkeypatch, emitted):
    """issue #31: run_suite(cfg, "redgate", files=..., scope="targeted") whose run times out records
    ("redgate", "targeted", "timeout") and re-raises SuiteTimeout."""
    def run_tests(cfg, files=None):
        raise H.SuiteTimeout(1)

    monkeypatch.setattr(H, "run_tests", run_tests)
    with pytest.raises(H.SuiteTimeout):
        H.run_suite({}, "redgate", files=["tests/test_t.py"], scope="targeted")
    assert [(s["gate"], s["scope"], s["result"]) for s in _suites(emitted)] == [("redgate", "targeted", "timeout")]


# =====================================================================================================
# 6. Default mode is the same as today
# =====================================================================================================
def _norm(lines: list) -> list:
    """Block lines without the red gate's timestamp (`**Passed** <date time zone> — ...`)."""
    return [re.sub(r"^\*\*Passed\*\* .*? — ", "**Passed** <when> — ", l) for l in lines]


def test_default_mode_red_gate_same_as_base_harness(base, tmp_path):
    """issue #31: without `test_cmd_files`, the same task on the base-commit harness (tests/base_harness, the
    oracle) and on this one: the red gate runs the full suite (no file arguments, test_b included),
    redgate.json has exactly today's keys (no `mode`, no `files`) and the same tests/existing/passing values,
    the contract block differs only by one added `- Mode: full suite` line, the suite record says scope
    `full`, and verify passes with the same green-gate line."""
    got = {}
    for name, flavour in (("old", "py-default-base"), ("new", "py-default")):
        toy = S.task(base, flavour, tmp_path / name)
        S.put(toy, {"tests/test_a.py": NEW_IN_A, "tests/test_c.py": NEW_C, "src/t.py": PY_STUB})
        toy.ok("redgate")
        meta = S.gate_file(toy, "redgate.json")
        block = block_lines(toy)
        rg_runs = S.runs(toy)
        scopes = [r.get("scope") for r in redgate_records(toy)]
        S.put(toy, {"src/t.py": PY_IMPL})
        out = toy.ok("verify")
        green = [l.strip() for l in out.splitlines() if "Green gate" in l]
        got[name] = SimpleNamespace(meta=meta, block=block, runs=rg_runs, scopes=scopes, green=green)
    old, new = got["old"], got["new"]
    assert set(new.meta) == RG_KEYS == set(old.meta), (sorted(new.meta), sorted(old.meta))
    for k in ("tests", "existing", "passing_at_red", "passing_sweeps", "allow_passing"):
        assert new.meta[k] == old.meta[k], k
    assert "tests.test_b::test_b_old" in new.meta["tests"]
    assert [files_of(r) for r in new.runs] == [[]] and "tests.test_b::test_b_old" in new.runs[0]["ids"]
    nb, ob = _norm(new.block), _norm(old.block)
    added = [l for l in nb if l not in ob]
    assert added == ["- Mode: full suite"], (new.block, old.block)
    assert [l for l in nb if l != "- Mode: full suite"] == ob, (new.block, old.block)
    assert new.scopes == ["full"] == old.scopes
    assert new.green == old.green and new.green, (new.green, old.green)


# =====================================================================================================
# 7. metrics: the scoped red gate is a `targeted` run
# =====================================================================================================
T0 = 1_760_000_000.0
NOW = T0 + 86400.0


def _ts(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ev(t, task="t1", **attrs):
    e = {"v": 1, "ts": _ts(T0 + t), "event": "suite", "harness": "1.9.0", "repo": "r", "task": task,
         "session": "s1", "actor": "agent", "_t": T0 + t, "gate": "verify", "scope": "full", "result": "pass",
         "env_failures": 0}
    e.update(attrs)
    return e


def _kpis(task_events: dict, module=telemetry):
    trails = {slug: [(int(T0), f"harness: task-start {slug}")] for slug in task_events}
    events = sorted([e for evs in task_events.values() for e in evs], key=lambda e: e["_t"])
    return module.kpis(trails, set(), events, now=NOW)


FULL_ONLY = [ev(100, gate="baseline", duration_s=20), ev(200, gate="redgate", duration_s=30, result="fail"),
             ev(300, duration_s=60, cache="miss", key="k"), ev(400, duration_s=0, cache="hit", key="k")]
WITH_TARGETED = [ev(100, gate="baseline", duration_s=20),
                 ev(200, gate="redgate", scope="targeted", duration_s=3, result="fail"),
                 ev(300, duration_s=60, cache="miss", key="k"), ev(400, duration_s=0, cache="hit", key="k")]


def test_metrics_shows_targeted_runs():
    """issue #31: a task whose red gate ran scoped (`scope: "targeted"` record) shows the targeted run in
    `metrics`: the task row says `3 (1 targeted) · …` (the targeted run still counts as a suite run), and
    the repo view's summary line says `suite runs 3 (1 targeted) · …`. JSON: `targeted_runs` is 1 in the
    task and in the summary."""
    data = _kpis({"t1": WITH_TARGETED})
    assert data["tasks"]["t1"]["suite_runs"] == 3 and data["tasks"]["t1"]["targeted_runs"] == 1
    assert data["summary"]["targeted_runs"] == 1
    row = next(l for l in telemetry.render(data, "t1").splitlines() if l.strip().startswith("Suite runs"))
    assert re.search(r"Suite runs\s+3 \(1 targeted\) · cache hit rate ", row), row
    summary = [l for l in telemetry.render(data).splitlines() if l.startswith("  suite runs ")]
    assert len(summary) == 1 and summary[0].startswith("  suite runs 3 (1 targeted) · cache hit rate "), summary


def test_metrics_targeted_runs_key_only_where_present():
    """issue #31: with two tasks, one with a targeted run and one without, `targeted_runs` is in the first
    task's dict and in the summary (1), and absent from the second task's; only the first task's row says
    `targeted`."""
    other = [dict(e, task="t2") for e in FULL_ONLY]
    data = _kpis({"t1": WITH_TARGETED, "t2": other})
    assert data["tasks"]["t1"]["targeted_runs"] == 1 and "targeted_runs" not in data["tasks"]["t2"]
    assert data["summary"]["targeted_runs"] == 1
    assert "targeted" not in telemetry.render(data, "t2") and "(1 targeted)" in telemetry.render(data, "t1")


def _base_telemetry():
    spec = importlib.util.spec_from_file_location("lh_base_telemetry_31", HERE / "base_harness" / "telemetry.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_metrics_without_targeted_runs_render_as_before():
    """issue #31: with no targeted record (every record before this change, and every default-mode task),
    `metrics` renders exactly as the base-commit telemetry.py does (tests/base_harness), in the task view,
    the repo view and --json, and never says `targeted`."""
    old_mod = _base_telemetry()
    new, old = _kpis({"t1": FULL_ONLY}), _kpis({"t1": FULL_ONLY}, old_mod)
    for only in ("t1", None):
        n, o = telemetry.render(new, only), old_mod.render(old, only)
        assert n == o, (n, o)
        assert "targeted" not in n
    assert json.dumps(new, sort_keys=True, default=str) == json.dumps(old, sort_keys=True, default=str)


# =====================================================================================================
# Review round 1 (#31): regression tests, written before the fixes
# =====================================================================================================
ODD_NAMES = {"non-ascii": "tests/test_tést.py", "space": "tests/test_x y.py"}
ODD_VACUOUS = '''def test_ac1_vacuous():
    """AC-1"""
    assert True
'''
ODD_FAILING = '''def test_ac1_odd():
    """AC-1"""
    from src.t import triple
    assert triple(2) == 6
'''


@pytest.mark.parametrize("flavour", ["fake-scoped", "fake-default"])
@pytest.mark.parametrize("odd", list(ODD_NAMES.values()), ids=list(ODD_NAMES))
def test_odd_named_task_test_file_gets_the_red_gate(base, tmp_path, flavour, odd):
    """review round 1, Medium: a task test file whose name git quotes by default (non-ASCII) or that holds a
    space is one of the task's test files, in both modes. A new test in it that passes on the stubs is
    refused; once it fails on the stubs the red gate passes, the scoped runner gets the file by its real
    name, and its ids are in redgate.json `tests`, so verify asks for them by name."""
    toy = S.task(base, flavour, tmp_path / "t")
    mod = odd[:-3].replace("/", ".")
    S.put(toy, {"tests/test_t.py": FAKE_T, odd: ODD_VACUOUS, "src/t.py": PY_STUB})
    rc, out = toy.h("redgate")
    assert rc != 0 and "already pass against the stubs" in out and f"{mod}::test_ac1_vacuous" in out, out
    S.put(toy, {odd: ODD_FAILING})
    S.clear_runs(toy)
    toy.ok("redgate")
    run, = S.runs(toy)
    want = sorted(["tests/test_t.py", odd]) if flavour == "fake-scoped" else []
    assert sorted(files_of(run)) == want, run
    meta = S.gate_file(toy, "redgate.json")
    assert f"{mod}::test_ac1_odd" in meta["tests"], meta
    if flavour == "fake-scoped":
        assert sorted(meta["files"]) == want, meta


@pytest.mark.parametrize("mine,want,why", [
    (["tests/data.json", "tests/test_t.py"], ["tests/test_t.py"], None),
    (["tests/data.json"], [], "this task changed no test code files: running the full suite"),
    (['"tests/t\\303\\251st.py"', "tests/test_t.py"], [], "came back quoted by git: running the full suite"),
], ids=["code-and-data", "data-only", "quoted-path"])
def test_scoped_run_files(mine, want, why):
    """review round 1: the files the scoped red gate passes to the runner. Only code files; none (the full
    suite, with a reason) when the task changed only data files, or when a changed path still comes back
    quoted by git (the safety net); none and no reason without test_cmd_files."""
    cfg = {"test_cmd_files": ["python", "-m", "pytest", "{files}"]}
    files, reason = H.scoped_run_files(cfg, mine)
    assert files == want
    assert (reason is None) if why is None else (why in reason), reason
    assert H.scoped_run_files({}, mine) == ([], None)


def test_scoped_red_gate_data_files_only_runs_full_suite(base, tmp_path):
    """review round 1: when the task's changed test files are all data files, the scoped red gate says so
    and runs the full suite (suite record scope `full`), which here passes on the stubs and is refused."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    S.put(toy, {"tests/fixtures/ac1.json": '{"ac": "AC-1", "x": 2, "expect": 6}\n', "src/t.py": PY_STUB})
    rc, out, err = toy.run_split("redgate")
    assert "this task changed no test code files: running the full suite" in out + err, (out, err)
    assert rc != 0 and "tests PASS before implementation" in out + err, (out, err)
    assert [files_of(r) for r in S.runs(toy)] == [[]], S.runs(toy)
    assert [r.get("scope") for r in redgate_records(toy)] == ["full"], toy.suite_records()


@pytest.mark.parametrize("flavour", ["fake-scoped", "fake-default"])
def test_red_gate_notes_test_files_not_passed_to_runner(base, tmp_path, flavour):
    """review round 1: the scoped red gate names the changed test files (test_globs) it didn't pass to the
    runner, so they got no passes-on-stubs check there; the full-suite red gate prints no such note."""
    toy = S.task(base, flavour, tmp_path / "t")
    S.put(toy, {"tests/test_t.py": FAKE_T, "tests/fixtures/data.json": '{"x": 2}\n', "src/t.py": PY_STUB})
    rc, out, err = toy.run_split("redgate")
    assert rc == 0, out + err
    note = [l for l in out.splitlines() if "not passed to the runner" in l]
    if flavour == "fake-scoped":
        assert len(note) == 1 and "tests/fixtures/data.json" in note[0], out
    else:
        assert note == [], out


def test_check_plan_rejects_bad_test_cmd_files(base, tmp_path):
    """review round 1: `check plan` (and so `approve`) refuses a malformed `test_cmd_files`, e.g. a typo like
    `--files={files}`, with the red gate's message, and accepts a well-formed one."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    good = json.loads(toy.config.read_text(encoding="utf-8"))
    rc, out = toy.h("check", "plan")
    assert rc == 0, out
    for name, bad in BAD_FILES_CMDS.items():
        toy.config.write_text(json.dumps(dict(good, test_cmd_files=bad), indent=2) + "\n", encoding="utf-8")
        rc, out = toy.h("check", "plan")
        assert rc != 0 and BAD_FILES_MSG in out, (name, out)


def test_check_plan_runner_hint_covers_test_cmd_files(base, tmp_path):
    """review round 1: the plan check's parallel-runner hint looks at `test_cmd_files` too."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    good = json.loads(toy.config.read_text(encoding="utf-8"))
    par = ["python", "-m", "pytest", "-n", "4", "{files}"]
    toy.config.write_text(json.dumps(dict(good, test_cmd_files=par), indent=2) + "\n", encoding="utf-8")
    rc, out = toy.h("check", "plan")
    assert rc == 0 and "test_cmd_files runs pytest" in out, out


def test_parallel_runner_warning_covers_test_cmd_files():
    """review round 1: the parallel-runner warning also checks `test_cmd_files`; the `test_cmd` warning is
    unchanged when `test_cmd_files` is fine or absent, and a malformed `test_cmd_files` adds nothing."""
    serial = ["python", "-m", "pytest", "-q"]
    par = ["python", "-m", "pytest", "-n", "4", "-q"]
    w = H.parallel_runner_warning({"test_cmd": serial, "test_cmd_files": par + ["{files}"]})
    assert w and w.startswith("test_cmd_files runs pytest") and "to test_cmd_files to cap it" in w, w
    assert H.parallel_runner_warning({"test_cmd": serial, "test_cmd_files": serial + ["{files}"]}) is None
    base_w = H.parallel_runner_warning({"test_cmd": par})
    assert base_w.startswith("test_cmd runs pytest")
    assert H.parallel_runner_warning({"test_cmd": par, "test_cmd_files": serial + ["{files}"]}) == base_w
    both = H.parallel_runner_warning({"test_cmd": par, "test_cmd_files": par + ["{files}"]})
    assert both.startswith(base_w) and "test_cmd_files" in both[len(base_w):], both
    assert H.parallel_runner_warning({"test_cmd": serial, "test_cmd_files": "x"}) is None
