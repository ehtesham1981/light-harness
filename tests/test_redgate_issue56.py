# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #56: the scoped red gate must not silently run the full suite, and existing tests that skip by
design (e.g. platform-specific skips) must not make the red gate or verify refuse.

1. With test_cmd_files set and no test file before the task, Plan → Build records an empty baseline
   (tests/test_redgate_scoped.py checks the red gate then stays scoped); `check plan` hints about it; the
   remaining full-suite fallback prints a loud, multi-line warning.
2. The baseline lists the tests that skipped before the task; the red gate lets those skip (and records
   them), verify lets them keep skipping, and a skip in any other test still refuses.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import harness as H  # noqa: E402
import lh_scoped as S  # noqa: E402

PLAT = "tests.test_plat::test_posix_only"
STUB = "def triple(x):\n    raise NotImplementedError\n"
IMPL = "def triple(x):\n    return 3 * x\n"
TASK_T = '''def test_ac1():
    """AC-1"""
    from src.t import triple
    assert triple(2) == 6
'''
NEW_SKIP = '''

class Skipped(Exception):
    pass


def test_ac1_later():
    """AC-1"""
    raise Skipped("later")
'''


@pytest.fixture
def base(tmp_path_factory):
    return tmp_path_factory.getbasetemp()


@pytest.mark.parametrize("flavour", ["fake-skip-default", "fake-skip-scoped"])
def test_existing_skip_is_recorded_and_allowed_through_verify(base, tmp_path, flavour):
    """#56: the baseline lists the existing skip; the red gate passes and names it; verify passes with it
    still skipping. The default mode runs it at the red gate; the scoped mode doesn't but verify does."""
    toy = S.task(base, flavour, tmp_path / "t")
    assert S.gate_file(toy, "baseline.json")["skipped"] == [PLAT]
    S.put(toy, {"tests/test_t.py": TASK_T, "src/t.py": STUB})
    rc, out = toy.h("redgate")
    assert rc == 0 and "skipped tests at red gate" not in out, out
    meta = S.gate_file(toy, "redgate.json")
    if flavour == "fake-skip-default":
        assert meta["existing_skipped"] == [PLAT], meta
        assert any("allowed to skip" in l and PLAT in l for l in toy.block("redgate").splitlines())
    S.put(toy, {"src/t.py": IMPL})
    rc, out = toy.h("verify")
    assert rc == 0, out


def test_new_skip_still_refused_with_existing_skip(base, tmp_path):
    """#56: only the existing skip is let through; a skip in the task's own test still refuses."""
    toy = S.task(base, "fake-skip-default", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": TASK_T + NEW_SKIP, "src/t.py": STUB})
    rc, out = toy.h("redgate")
    assert rc != 0, out
    assert "skipped tests at red gate: tests.test_t::test_ac1_later" in out, out
    assert PLAT not in out.split("skipped tests at red gate:")[1].splitlines()[0], out


def test_check_plan_hints_when_test_globs_match_nothing(base, tmp_path):
    """#56: `check plan` warns (without failing) when test_cmd_files is set and test_globs matches nothing.
    The fake-nobase-scoped snapshot is in Build, past planning, but `check plan` only reads the contract."""
    toy = S.task(base, "fake-nobase-scoped", tmp_path / "t")
    rc, out = toy.h("check", "plan")
    assert rc == 0, out
    assert "⚠ test_cmd_files is set, but no file matches test_globs yet" in out, out
    toy2 = S.task(base, "fake-scoped", tmp_path / "t2")
    rc, out = toy2.h("check", "plan")
    assert "no file matches test_globs" not in out, out


def test_full_suite_fallback_is_loud():
    """#56: the fallback message is a multi-line warning that names the cost. It must not recommend a
    Plan → Build reset to re-record the baseline (PR #57 review: that would record the task's own tests)."""
    lines = H.FULL_SUITE_FALLBACK.splitlines()
    assert len(lines) >= 4 and all(l.startswith("⚠") for l in lines), lines
    text = H.FULL_SUITE_FALLBACK
    assert "FULL" in text and "set-status" not in text, text


HELPER = "def three():\n    return 3\n"


def test_test_file_globs_keep_helpers_out_of_the_scoped_run(base, tmp_path):
    """#56 (comment): with test_file_globs set, a changed helper module under test_globs is locked but not
    passed to the runner, so its file-level id can't reach the red-gate record; verify then passes."""
    toy = S.task(base, "fake-scoped-tfg", tmp_path / "t")
    S.put(toy, {"tests/test_t.py": TASK_T, "tests/t_helpers.py": HELPER, "src/t.py": STUB})
    rc, out = toy.h("redgate")
    assert rc == 0, out
    assert "not matching test_file_globs" in out and "tests/t_helpers.py" in out, out
    run, = S.runs(toy)
    assert [a for a in run["argv"] if not a.startswith("-")] == ["tests/test_t.py"], run
    assert "tests/t_helpers.py" in toy.block("redgate"), toy.block("redgate")  # still locked
    S.put(toy, {"src/t.py": IMPL})
    rc, out = toy.h("verify")
    assert rc == 0, out


def test_check_plan_hints_about_helpers_without_test_file_globs(base, tmp_path):
    """#56 (comment): scoped mode without test_file_globs, and tests/helpers.py under test_globs: hinted."""
    toy = S.task(base, "fake-scoped", tmp_path / "t")
    rc, out = toy.h("check", "plan")
    assert rc == 0 and "don't look like tests (tests/helpers.py)" in out, out
    toy2 = S.task(base, "fake-scoped-tfg", tmp_path / "t2")
    rc, out = toy2.h("check", "plan")
    assert "don't look like tests" not in out, out


@pytest.mark.parametrize("value", [[], "tests/*", [""], [1]])
def test_test_file_globs_problem(value):
    assert H.test_file_globs_problem({"test_file_globs": value})
    assert H.test_file_globs_problem({}) is None
    assert H.test_file_globs_problem({"test_file_globs": ["tests/*.test.mjs"]}) is None


@pytest.mark.parametrize("path,glob,want", [
    ("tests/a.test.mjs", "tests/**/*.test.mjs", True),      # **/ matches zero folders (new)
    ("tests/x/a.test.mjs", "tests/**/*.test.mjs", True),
    ("tests/x/y/a.test.mjs", "tests/**/*.test.mjs", True),
    ("a.py", "**/*.py", True),                               # new
    ("src/a.py", "**/*.py", True),
    ("tests/a.test.mjs", "tests/*.test.mjs", True),
    ("tests/x/a.test.mjs", "tests/*.test.mjs", True),        # fnmatch's * crosses /
    ("src/a.test.mjs", "tests/**/*.test.mjs", False),
    ("tests/a.mjs", "tests/**/*.test.mjs", False),
    ("a/b/c.py", "a/**/**/c.py", True),
])
def test_matches_double_star(path, glob, want):
    assert H.matches(path, [glob]) is want


def test_matches_only_adds_matches():
    """#56: the `**/` change only adds matches: a sampled sweep of paths and globs against plain fnmatch
    (the old rule) never loses one."""
    import fnmatch
    import random
    rng = random.Random(56)
    parts = ["a", "b", "tests", "x.py", "t.test.mjs", "**", "*", "*.py", "t?.py"]
    for _ in range(3000):
        path = "/".join(rng.choice(["a", "b", "tests", "x.py", "t.test.mjs", "t1.py"]) for _ in range(rng.randint(1, 4)))
        glob = "/".join(rng.choice(parts) for _ in range(rng.randint(1, 4)))
        name = path.rsplit("/", 1)[-1]
        old = fnmatch.fnmatch(path, glob) or ("/" not in glob and fnmatch.fnmatch(name, glob))
        if old:
            assert H.matches(path, [glob]), (path, glob)


VACUOUS = '''

def test_ac1_vacuous():
    """AC-1"""
    assert True
'''


def test_no_baseline_recorded_once_task_tests_exist(base, tmp_path):
    """PR #57 review: with no baseline at the first Build (no tests then), re-entering Build after the task's
    tests are written must not record one from the worktree: a new test passing on stubs would become an
    "existing" test and get past the red gate without --allow-passing."""
    toy = S.task(base, "fake-nobase-default", tmp_path / "t")
    assert S.gate_file(toy, "baseline.json") is None
    S.put(toy, {"tests/test_t.py": TASK_T + VACUOUS, "src/t.py": STUB})
    toy.ok("set-status", "Plan")
    rc, out = toy.h("set-status", "Build")
    assert rc == 0, out
    assert "No baseline recorded" in out and "tests/test_t.py" in out, out
    assert S.gate_file(toy, "baseline.json") is None
    rc, out = toy.h("redgate")
    assert rc != 0 and "already pass against the stubs" in out and "test_ac1_vacuous" in out, out
