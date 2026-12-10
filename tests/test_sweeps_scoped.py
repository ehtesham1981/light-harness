# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37 rule 1: task-scoped sweeps. The test-author's generated sweeps live in the task's own
`.light-harness/sweeps/` (never in the tracked tree); the red gate runs and snapshots them, verify checks them
byte for byte and runs them, and no later task ever runs them.

Acceptance item covered: "A new task's `[sweep]` tests are not in the tracked test tree, and a later task's
gates don't run them." The sweep toy is tests/lh_sweep.py (its sweep counts its runs in a file outside the
repo); guard checks drive a copy of hook_guard.py with a PreToolUse JSON on stdin.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import harness as H  # noqa: E402
import lh_sweep as S  # noqa: E402
import lh_toy as T  # noqa: E402
from lh_machine import isolate  # noqa: E402


@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


def opt_in(br, stage, budget):
    return (f"- {br} [sweep]\n"
            "  - Generator: range(50)\n"
            "  - Supported inputs: whole numbers 0..49\n"
            "  - Fallback: reject values outside the supported range\n"
            "  - Oracle: 3 * x\n"
            f"  - Stage: {stage}\n"
            f"  - Budget (seconds): {budget}\n")


def issue60_build(base, tmp_path, entries, *, full_plan=False):
    toy = T.clone(T.chain(base)["plan"], tmp_path / "t", base)
    if full_plan:
        entries += "- Regression: full\n"
    T.edit(toy.contract, "- BR-1: <rule, stated precisely enough to test>",
           S.RULES + "\n" + S.RULES.replace("BR-1 [Invariant]", "BR-2 [Preservation]"),
           "- AC-1 → <unit / integration test description, examples used>", "- AC-1 → test_ac1\n" + entries)
    if entries:
        T.write(toy.task / "run_files.py", S.FILES_RUNNER)
        toy.git("add", "run_files.py")
        toy.git("commit", "-qm", "install targeted runner")
        cfg = json.loads(toy.config.read_text(encoding="utf-8"))
        cfg["test_cmd_files"] = ["python3", "run_files.py", "{files}"]
        if full_plan:
            cfg["test_cmd_targeted"] = cfg["test_cmd_files"]
        toy.config.write_text(json.dumps(cfg), encoding="utf-8")
    rc, out = toy.human("approve", "--name", "Human Approver")
    assert rc == 0, out
    toy.ok("set-status", "Build")
    T.write(toy.task / "tests" / "test_t.py", T.TASK_TEST)
    toy.code(T.STUB)
    S.use_log(toy)
    return toy


def test_issue60_ordinary_input_space_rules_reach_pass(base, tmp_path):
    toy = issue60_build(base, tmp_path, "")
    toy.ok("redgate")
    toy.code(T.IMPL)
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("set-status", "Review")
    assert "Sweeps:" not in toy.ok("status")
    assert "test suite passed" in toy.ok("verify")
    toy.ok("verdict", "pass")
    assert toy.status() == "Done" and S.sweep_runs(toy) == 0


def test_issue60_runs_sweeps_at_their_planned_stage_and_reuses_evidence(base, tmp_path):
    toy = issue60_build(base, tmp_path, opt_in("BR-1", "Build", 30) + opt_in("BR-2", "Review", 30))
    S.write_sweep(toy)
    S.write_sweep(toy, rel=".light-harness/sweeps/test_br2_sweep.py",
                  text=S.sweep_text().replace("br1", "br2").replace("BR-1", "BR-2"))
    toy.ok("redgate")
    meta = json.loads(S.trail_file(toy, "redgate.json"))
    assert len(meta["sweeps"]) == 2 and "sweep_tests" not in meta
    assert S.sweep_runs(toy) == 0

    toy.code(T.IMPL)
    assert "BR-1 passed in Build" in toy.ok("verify")
    assert S.sweep_runs(toy) == 1
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("set-status", "Review")
    assert S.sweep_runs(toy) == 1
    rc, out = toy.h("verdict", "pass")
    assert rc == 1 and "no passing" in out and "missing sweep evidence" in out \
        and S.sweep_runs(toy) == 1, out

    out = toy.ok("verify")
    assert "test suite passed" in out and "cached, key" in out, out
    assert "BR-1 passed (reused" in out and "BR-2 passed in Review" in out, out
    assert S.sweep_runs(toy) == 2
    toy.ok("verdict", "pass")
    assert S.sweep_runs(toy) == 2


def test_issue60_review_sweep_timeout_refuses_pass(base, tmp_path):
    toy = issue60_build(base, tmp_path, opt_in("BR-1", "Review", 1))
    S.write_sweep(toy, text=S.sweep_text().replace("    _log()", "    import time\n    time.sleep(10)"))
    toy.ok("redgate")
    toy.code(T.IMPL)
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("set-status", "Review")
    rc, out = toy.h("verify")
    assert rc != 0 and "BR-1 timed out after 1 s in Review" in out, out
    rc, out = toy.h("verdict", "pass")
    assert rc != 0 and "no passing" in out, out


def test_targeted_review_sweep_failure_invalidates_a_cached_full_pass(base, tmp_path):
    toy = issue60_build(base, tmp_path, opt_in("BR-1", "Review", 30), full_plan=True)
    S.write_sweep(toy, text=S.sweep_text().replace(
        'os.environ.get("LHT_SWEEP_FAIL")', 'os.path.exists(os.environ["LHT_SWEEP_LOG"] + ".fail")'))
    toy.ok("redgate")
    toy.code(T.IMPL)
    toy.ok("set-status", "Review")
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    start = len(toy.suite_records())
    toy.ok("verify", "--full")
    T.write(toy.extra_env["LHT_SWEEP_LOG"] + ".fail", "")
    rc, out = toy.h("verify")
    assert rc == 1 and "cached, key" in out and "BR-1 failed in Review" in out, out
    rc, out = toy.h("verdict", "pass")
    assert rc == 1 and toy.status() == "Rework", out
    scopes = [e["scope"] for e in toy.suite_records()[start:] if e.get("cache") != "hit"]
    assert scopes == ["full", "sweep", "sweep", "full", "sweep"]


def test_issue60_review_does_not_anchor_untrusted_build_evidence(base, tmp_path):
    toy = issue60_build(base, tmp_path, opt_in("BR-1", "Review", 30))
    S.write_sweep(toy)
    toy.ok("redgate")
    toy.code(T.IMPL)
    toy.ok("set-status", "Review")
    entry = json.loads(toy.cache.read_text(encoding="utf-8"))
    fake = "tests.test_fake::test_result_never_run"
    entry["results"][fake] = "passed"
    toy.cache.write_text(json.dumps(entry), encoding="utf-8")

    out = toy.ok("verify")
    assert "cached, key" not in out and "BR-1 passed in Review" in out, out
    assert fake not in json.loads(toy.cache.read_text(encoding="utf-8"))["results"]


def test_issue60_junit_requires_the_exact_sweep_title():
    files = {".light-harness/sweeps/shape.test.js":
             "test('BR-1 [sweep]: empty', () => {});\n"
             "test('BR-1 [sweep]: empty structure', () => {});\n"}
    results = {"shape.test.js::BR-1 [sweep]: empty structure": "passed"}
    assert H._sweep_result_problems("BR-1", files, results) == [
        "BR-1: BR-1 [sweep]: empty did not report a passing result"]


def test_issue60_js_sweep_title_can_contain_an_apostrophe():
    files = {".light-harness/sweeps/shape.test.js":
             "test(\"BR-1 [sweep]: can't parse an empty input\", () => {});\n"
             "test('BR-1 [sweep]: can\\'t parse another input', () => {});\n"}
    assert H.sweep_test_names(files, ["BR-1"], exact=True) == {
        (".light-harness.sweeps.shape.test", "BR-1 [sweep]: can't parse an empty input"),
        (".light-harness.sweeps.shape.test", "BR-1 [sweep]: can't parse another input")}
    results = {"shape.test.js::BR-1 [sweep]: can't parse an empty input": "passed",
               "shape.test.js::BR-1 [sweep]: can't parse another input": "passed"}
    assert H._sweep_result_problems("BR-1", files, results) == []


def test_issue60_junit_requires_each_python_class_method():
    files = {".light-harness/sweeps/test_shapes.py":
             'class TestEmpty:\n    def test_sweep(self):\n        """BR-1 [sweep]"""\n'
             'class TestNested:\n    def test_sweep(self):\n        """BR-1 [sweep]"""\n'}
    results = {"test_shapes.TestEmpty::test_sweep": "passed"}
    assert H._sweep_result_problems("BR-1", files, results) == ["BR-1: test_sweep did not report a passing result"]
    results["test_shapes.TestNested::test_sweep"] = "passed"
    assert H._sweep_result_problems("BR-1", files, results) == []


# --- task_sweep_files() ----------------------------------------------------------------------------
def test_rule1_task_sweep_files(monkeypatch, tmp_path):
    """Rule 1 (task_sweep_files): sorted ROOT-relative posix paths of the files under .light-harness/sweeps/
    (recursive) whose path inside the folder matches test_globs; helpers and cache folders are left out."""
    isolate(monkeypatch, tmp_path / "machine")
    repo = T.mini_repo(tmp_path / "repo")
    T.point(monkeypatch, H, repo)
    sw = repo / ".light-harness" / "sweeps"
    for rel in ("test_b_sweep.py", "test_a_sweep.py", "deep/test_c_sweep.py", "x.test.js", "helper.py",
                "data.json", "__pycache__/test_cached.py"):
        T.write(sw / rel, "# x\n")
    T.write(repo / "tests" / "test_tracked.py", "# not a sweep\n")
    cfg = dict(H.DEFAULT_CONFIG)
    got = H.task_sweep_files(cfg)
    assert got == [".light-harness/sweeps/deep/test_c_sweep.py", ".light-harness/sweeps/test_a_sweep.py",
                   ".light-harness/sweeps/test_b_sweep.py", ".light-harness/sweeps/x.test.js"], got


def test_rule1_task_sweep_files_no_folder(monkeypatch, tmp_path):
    """Rule 1 (task_sweep_files): no sweep folder -> []."""
    isolate(monkeypatch, tmp_path / "machine")
    repo = T.mini_repo(tmp_path / "repo")
    T.point(monkeypatch, H, repo)
    assert H.task_sweep_files(dict(H.DEFAULT_CONFIG)) == []


# --- the guard -------------------------------------------------------------------------------------
def guard_write(toy: T.Toy, rel: str) -> tuple:
    """(exit code, stderr, rule id of the guard event it recorded or None) for a Write of `rel` in the task."""
    n = len(guard_events(toy))
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(toy.task / rel), "content": "x = 1\n"},
               "cwd": str(toy.task), "session_id": "s"}
    r = subprocess.run([sys.executable, str(toy.scripts / "hook_guard.py")], input=json.dumps(payload).encode(),
                       cwd=str(toy.task), env=toy.env(), capture_output=True, timeout=120)
    ev = guard_events(toy)[n:]
    return r.returncode, r.stderr.decode("utf-8", "replace"), (ev[-1].get("rule") if ev else None)


def guard_events(toy: T.Toy) -> list:
    if not toy.events.exists():
        return []
    out = []
    for line in toy.events.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("event") == "guard":
            out.append(e)
    return out


@pytest.mark.parametrize("rel", [S.SWEEP_REL, ".light-harness/sweeps/deep/helper_gen.py"])
def test_rule1_guard_allows_sweeps_before_redgate(base, tmp_path, rel):
    """Rule 1 (guard): in Build, before the red gate, the agent may write files in .light-harness/sweeps/."""
    toy = T.clone(T.chain(base)["build"], tmp_path / "t", base)
    rc, err, rule = guard_write(toy, rel)
    assert rc == 0, f"Write {rel} before the red gate was blocked (exit {rc}, rule {rule}): {err}"


@pytest.mark.parametrize("rel", [".light-harness/notes.md", ".light-harness/probes/probe-x.py",
                                 ".light-harness/sweeps-not/test_x.py"])
def test_rule1_guard_other_live_files_stay_blocked(base, tmp_path, rel):
    """Rule 1 (guard): everything else in .light-harness/ (except contract.md) stays blocked (harness-files)."""
    toy = T.clone(T.chain(base)["build"], tmp_path / "t", base)
    rc, err, rule = guard_write(toy, rel)
    assert rc == 2 and rule == "harness-files", (rc, rule, err)


def test_rule1_guard_blocks_sweeps_after_redgate(base, tmp_path):
    """Rule 1 (guard): after the red gate a write to .light-harness/sweeps/ is blocked with rule `locked-test`
    ("locked by the red gate")."""
    toy = T.clone(T.chain(base)["green"], tmp_path / "t", base)
    rc, err, rule = guard_write(toy, S.SWEEP_REL)
    assert rc == 2, f"Write after the red gate wasn't blocked (exit {rc}): {err}"
    assert rule == "locked-test", (rule, err)
    assert "locked by the red gate" in err, err


def test_rule1_guard_sweeps_in_rework(base, tmp_path):
    """Rule 1 (guard, Rework): with the red gate passed a sweep write is blocked (`locked-test`); once a human
    has unlocked the tests (no valid red gate) it is allowed, as in Build."""
    toy = T.clone(T.chain(base)["green"], tmp_path / "t", base)
    toy.ok("set-status", "Review")
    toy.ok("verdict", "fail")
    assert toy.status() == "Rework"
    rc, err, rule = guard_write(toy, S.SWEEP_REL)
    assert rc == 2 and rule == "locked-test", (rc, rule, err)
    rc, out = toy.human("unlock-tests", "--name", "Human Approver", "--reason", "revise the sweep")
    assert rc == 0, out
    rc, err, rule = guard_write(toy, S.SWEEP_REL)
    assert rc == 0, f"Write in Rework with the tests unlocked was blocked (exit {rc}, rule {rule}): {err}"


def test_rule1_guard_blocks_sweeps_outside_build(base, tmp_path):
    """Rule 1 (guard): outside Build/Rework (here Plan, approved) a sweep write is blocked with rule `stage`."""
    toy = T.clone(T.chain(base)["plan"], tmp_path / "t", base)
    rc, err, rule = guard_write(toy, S.SWEEP_REL)
    assert rc == 2 and rule == "stage", (rc, rule, err)


# --- the red gate ----------------------------------------------------------------------------------
def test_rule1_redgate_refuses_sweeps_without_test_cmd_files(base, tmp_path):
    """Rule 1 (red gate): sweep files but no `test_cmd_files` in the config -> exit 1, message names it."""
    toy = T.clone(T.chain(base)["build"], tmp_path / "t", base)
    S.write_sweep(toy)
    rc, out = toy.h("redgate")
    assert rc == 1, f"red gate exit {rc}:\n{out}"
    assert "test_cmd_files" in out, out


def test_rule1_redgate_runs_and_snapshots_sweeps(base, tmp_path):
    """Rule 1 (red gate): the BR-1 [sweep] tag that exists only in the sweep file satisfies missing_sweeps; the
    red gate runs the sweep (its counter moves), keeps its test id out of redgate.json `tests` (sweep results stay
    in their own channel, review round 2), records every file
    of the folder (helpers too) with its sha256 in redgate.json `sweeps`, and keeps sweeps.json (path: text)."""
    toy = S.clone(base, "build", tmp_path / "t")
    helper = toy.task / ".light-harness" / "sweeps" / "gen_helper.py"
    T.write(helper, "VALUES = list(range(50))\n")
    S.redgate_with_sweep(toy)
    assert S.sweep_runs(toy) >= 1, "the red gate didn't run the sweep"
    meta = json.loads(S.trail_file(toy, "redgate.json"))
    assert not any(S.SWEEP_ID_PART in t for t in meta["tests"]), meta["tests"]
    assert not any(S.SWEEP_ID_PART in t for t in meta["existing"]), meta["existing"]
    assert meta.get("sweeps") == {S.SWEEP_REL: S.sha256(toy.task / S.SWEEP_REL),
                                  ".light-harness/sweeps/gen_helper.py": S.sha256(helper)}, meta.get("sweeps")
    kept = json.loads(S.trail_file(toy, "sweeps.json") or "{}")
    assert kept.get(S.SWEEP_REL) == S.sweep_text(), kept
    assert kept.get(".light-harness/sweeps/gen_helper.py") == "VALUES = list(range(50))\n", kept


def test_rule1_redgate_refuses_sweep_passing_on_stub(base, tmp_path):
    """Rule 1 (red gate): the usual checks apply to the sweep's results: a sweep (of an Invariant rule) that
    already passes against the stub is refused with the existing "already pass against the stubs" message."""
    toy = S.clone(base, "build", tmp_path / "t")
    S.write_sweep(toy, text='def test_br1_sweep():\n    """BR-1 [sweep]: vacuous"""\n    assert True\n')
    rc, out = toy.h("redgate")
    assert rc == 1, out
    assert "already pass against the stubs" in out and S.SWEEP_ID_PART in out, out


def test_rule1_redgate_refuses_without_the_sweep(base, tmp_path):
    """Rule 1 (red gate, unchanged): with no sweep file, BR-1 [Invariant] has no sweep -> refused as today."""
    toy = S.clone(base, "build", tmp_path / "t")
    rc, out = toy.h("redgate")
    assert rc == 1 and "no generated sweep" in out and "BR-1" in out, out
    assert S.sweep_runs(toy) == 0


def test_rule1_redgate_refuses_sweep_only_task(base, tmp_path):
    """Rule 1 (red gate): a task whose only new tests are sweep files is refused (review round 1, RV-37.2):
    ACs are traced to tracked tests, so "no test files were added or changed" even with AC-1 in the sweep."""
    toy = S.clone(base, "plan", tmp_path / "t")
    toy.ok("set-status", "Build")
    toy.code(T.STUB)
    toy.git("add", "-A")
    toy.git("commit", "-qm", "stub")
    S.write_sweep(toy, text=S.sweep_text(" (AC-1)"))
    rc, out = toy.h("redgate")
    assert rc == 1, f"red gate accepted a sweep-only task (exit {rc}):\n{out}"
    assert "no test files were added or changed" in out, out
    assert S.sweep_runs(toy) == 0, "the red gate ran a sweep it then refused"


# --- verify ----------------------------------------------------------------------------------------
def test_rule1_verify_runs_the_sweep(base, tmp_path):
    """Rule 1 (verify): verify runs the sweeps after the suite (counter moves) and passes on the implementation;
    traceability counts the sweep file's BR-1 [sweep] tag."""
    toy = S.green(base, tmp_path / "t")
    n = S.sweep_runs(toy)
    rc, out = toy.h("verify")
    assert rc == 0, out
    assert S.sweep_runs(toy) > n, "verify didn't run the sweep"
    assert "BR-1 [Invariant] has no generated sweep" not in out, out


def test_rule1_verify_reuse_hit_runs_no_sweep(base, tmp_path):
    """Rule 1 (verify, reuse): a second verify on unchanged code is a cache hit and runs nothing (sweep
    counter unchanged)."""
    toy = S.green(base, tmp_path / "t")
    toy.ok("verify")
    n = S.sweep_runs(toy)
    assert n >= 2, "the first verify didn't run the sweep"
    out = toy.ok("verify")
    assert "cached" in out, out
    assert S.sweep_runs(toy) == n, "a reuse hit ran the sweep"


def anti_gaming_sweep(out: str) -> bool:
    return any(l.lstrip("- ✗").startswith("Anti-gaming: sweep file") for l in out.splitlines())


def test_rule1_byte_check_on_reuse_hit(base, tmp_path):
    """Rule 1 (verify, reuse): a passing verify, then the sweep modified -> the next verify (a reuse hit: the
    sweep folder is outside the tree) still runs the byte check and FAILs with `Anti-gaming: sweep file`."""
    toy = S.green(base, tmp_path / "t")
    toy.ok("verify")
    p = toy.task / S.SWEEP_REL
    p.write_bytes(p.read_bytes().replace(b"range(50)", b"range(5)"))
    rc, out = toy.h("verify")
    assert rc == 1, out
    assert anti_gaming_sweep(out), out


def test_rule1_byte_check_blocks_verdict_pass(base, tmp_path):
    """Rule 1 (verdict): Review, a passing verify, then the sweep modified -> `verdict pass` is refused and no
    PASS is recorded."""
    toy = S.green(base, tmp_path / "t")
    toy.ok("set-status", "Review")
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("verify")
    p = toy.task / S.SWEEP_REL
    p.write_bytes(p.read_bytes().replace(b"range(50)", b"range(5)"))
    rc, out = toy.h("verdict", "pass")
    assert rc == 1 and "PASS refused" in out, out
    assert toy.status() == "Review"
    subjects = toy.git("log", "--format=%s", S.REF, cwd=toy.repo).splitlines()
    assert not [s for s in subjects if s.startswith("harness: verdict pass")], subjects


def test_rule1_verify_fails_on_failing_sweep(base, tmp_path):
    """Rule 1 (verify): a failing sweep fails verify (`Green gate: sweeps failed`)."""
    toy = S.green(base, tmp_path / "t")
    rc, out = toy.h("verify", extra={"LHT_SWEEP_FAIL": "1"})
    assert rc == 1, out
    assert "Green gate: sweeps failed" in out, out


@pytest.mark.parametrize("change", ["modified", "crlf", "added", "deleted"])
def test_rule1_verify_byte_check(base, tmp_path, change):
    """Rule 1 (verify): a sweep file modified (also: the same text with CRLF line endings: the check is byte for
    byte), added or deleted after the red gate fails verify with a line starting `Anti-gaming: sweep file`."""
    toy = S.green(base, tmp_path / "t")
    p = toy.task / S.SWEEP_REL
    if change == "modified":
        p.write_bytes(p.read_bytes() + b"\n# relaxed\n")
    elif change == "crlf":
        raw = p.read_bytes()
        assert b"\r" not in raw
        p.write_bytes(raw.replace(b"\n", b"\r\n"))
    elif change == "added":
        T.write(toy.task / ".light-harness" / "sweeps" / "test_br1_extra.py", "def test_x():\n    pass\n")
    else:
        p.unlink()
    rc, out = toy.h("verify")
    assert rc == 1, out
    assert any(l.lstrip("- ✗").startswith("Anti-gaming: sweep file") for l in out.splitlines()), out


def test_rule1_sweep_never_tracked(base, tmp_path):
    """Rule 1 / acceptance: the sweep file is not in `git ls-files` and not in the task branch's tree, even
    after `git add -A` and a commit."""
    toy = S.green(base, tmp_path / "t")
    toy.git("add", "-A")
    toy.git("commit", "-qm", "work", "--allow-empty")
    assert S.SWEEP_REL not in toy.git("ls-files").splitlines()
    tree = toy.git("ls-tree", "-r", "--name-only", f"task/{T.SLUG}", cwd=toy.repo).splitlines()
    assert not [f for f in tree if "sweeps" in f], tree
    assert_sweep_absent(toy, f"task/{T.SLUG}")


def assert_sweep_absent(toy: T.Toy, ref: str) -> None:
    """No file in `ref`'s tree holds the sweep's tag, and no blob there has the sweep file's sha256."""
    rc, out = toy.run(["git", "grep", "-l", r"BR-1 \[sweep\]", ref], cwd=toy.repo)
    assert rc == 1 and not out.strip(), f"{ref} holds the sweep's tag:\n{out}"
    want = S.sha256_bytes(S.sweep_text().encode("utf-8"))
    for line in toy.git("ls-tree", "-r", ref, cwd=toy.repo).splitlines():
        meta, _, path = line.partition("\t")
        kind, oid = meta.split()[1:3]
        if kind != "blob":
            continue
        data = subprocess.run(["git", "cat-file", "blob", oid], cwd=str(toy.repo), env=toy.env(),
                              capture_output=True).stdout
        assert S.sha256_bytes(data) != want, f"{ref}:{path} is the sweep file"


def finish_toy(toy: T.Toy) -> None:
    """green -> verify -> Review -> tick AC-1 -> verify (anchored) -> verdict pass -> finish-task."""
    toy.ok("verify")
    toy.ok("set-status", "Review")
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("verify")
    toy.ok("verdict", "pass")
    toy.ok("finish-task", T.SLUG, task=False)


def test_rule1_later_task_from_finished_never_runs_it(base, tmp_path):
    """Rule 1 / acceptance: a task started `--from` the finished one has no sweep file and its red gate
    doesn't run the earlier task's sweep (counter unchanged)."""
    toy = S.green(base, tmp_path / "t")
    finish_toy(toy)
    n = S.sweep_runs(toy)
    assert n >= 1, "the finished task's gates never ran its sweep"
    for ref in ("main", f"task/{T.SLUG}"):
        assert_sweep_absent(toy, ref)
    task, rc, out = S.second_task_to_redgate(toy, "next", from_ref=T.SLUG)
    assert rc == 0, out
    assert not (task / S.SWEEP_REL).exists()
    assert S.sweep_runs(toy) == n, f"the later task's red gate ran the earlier task's sweep:\n{out}"
    assert S.SWEEP_ID_PART not in out


def test_rule1_fresh_task_in_same_repo_never_runs_it(base, tmp_path):
    """Rule 1 / acceptance: another task in the same repo, started while the first is in progress, doesn't run
    the first task's sweep at its red gate."""
    toy = S.clone(base, "build", tmp_path / "t")
    S.redgate_with_sweep(toy)
    n = S.sweep_runs(toy)
    assert n >= 1, "the first task's red gate didn't run its sweep"
    task, rc, out = S.second_task_to_redgate(toy, "other")
    assert rc == 0, out
    assert S.sweep_runs(toy) == n, f"the other task's red gate ran this task's sweep:\n{out}"
