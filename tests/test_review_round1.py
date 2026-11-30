# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37, review round 1: regression tests for the reviewer's findings.

1 (High) `verdict pass --fresh` with task sweeps keeps the suite's tests in baseline.json.
2 the red gate traces ACs, and the "no tests added or changed" refusal, against tracked tests only.
3 the red gate refuses a `BR-n [sweep]` tag in a tracked test file, unless §8.4 marks that rule's sweep
  `[in-suite]` (a cheap sweep kept in the suite).
4 `probe promote --test` takes only a test file (test_globs) this task added or changed, naming the probe id.
5 verify fails when the regression suite ran a file from the task's sweep folder.
6, 7, 9 docs: migrating committed sweeps; golden files via the Write tool; verdict wording on a changed key.
8 the sweep lock records the command's child process; the sweep pass runs with `{concurrency}` = 1.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
ROOT = HERE.parent

import harness as H  # noqa: E402
import lh_sweep as S  # noqa: E402
import lh_toy as T  # noqa: E402
from lh_machine import isolate, machine_env  # noqa: E402


@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


def commit(toy: T.Toy, msg: str = "work") -> None:
    toy.git("add", "-A")
    toy.git("commit", "-qm", msg)


# --- 1: baseline after a fresh verdict ---------------------------------------------------------------
def test_f1_fresh_verdict_baseline_keeps_suite_tests(base, tmp_path):
    """RV-37.1: green toy -> verify -> Review -> tick AC -> verify -> `verdict pass --fresh`: baseline.json
    lists the regression suite's tests (tests.test_t, tests.test_old), not only the sweep."""
    toy = S.green(base, tmp_path / "t")
    toy.ok("verify")
    toy.ok("set-status", "Review")
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("verify")
    toy.ok("verdict", "pass", "--fresh")
    passing = json.loads(S.trail_file(toy, "baseline.json"))["passing"]
    assert not [n for n in passing if "sweeps" in n], passing  # sweeps stay in their own channel
    assert any(n.startswith("tests.test_t::") for n in passing), passing
    assert any(n.startswith("tests.test_old::") for n in passing), passing


def test_f1_cached_verdict_baseline_keeps_suite_tests(base, tmp_path):
    """RV-37.1 (the reuse path): a plain `verdict pass` on the anchored verify pass keeps the suite's tests too."""
    toy = S.green(base, tmp_path / "t")
    toy.ok("set-status", "Review")
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("verify")
    toy.ok("verdict", "pass")
    passing = json.loads(S.trail_file(toy, "baseline.json"))["passing"]
    assert not [n for n in passing if "sweeps" in n], passing
    assert any(n.startswith("tests.test_t::") for n in passing), passing


# --- 2: tracked tests carry the ACs ------------------------------------------------------------------
def build_from_plan(base: Path, tmp_path: Path) -> T.Toy:
    toy = S.clone(base, "plan", tmp_path / "t")
    toy.ok("set-status", "Build")
    toy.code(T.STUB)
    return toy


def test_f2_redgate_refuses_sweep_only_task(base, tmp_path):
    """RV-37.2: a task whose only new tests are sweep files is refused: "no test files were added or changed"."""
    toy = build_from_plan(base, tmp_path)
    commit(toy, "stub")
    S.write_sweep(toy, text=S.sweep_text(" (AC-1)"))
    rc, out = toy.h("redgate")
    assert rc == 1, f"red gate accepted a sweep-only task (exit {rc}):\n{out}"
    assert "no test files were added or changed" in out, out


def test_f2_redgate_ac_only_in_sweep_is_not_traced(base, tmp_path):
    """RV-37.2: AC-1 named only by the sweep, not by the tracked test -> refused, naming AC-1."""
    toy = build_from_plan(base, tmp_path)
    T.write(toy.task / "tests" / "test_t.py",
            T.HOOK + '\n\ndef test_triple():\n    from src.t import triple\n    assert triple(2) == 6\n')
    commit(toy, "tests and stub")
    S.write_sweep(toy, text=S.sweep_text(" (AC-1)"))
    rc, out = toy.h("redgate")
    assert rc == 1, f"red gate traced AC-1 through the sweep (exit {rc}):\n{out}"
    assert "AC-1" in out and "each AC needs at least one test" in out, out


# --- 3: [sweep] tags in tracked tests ----------------------------------------------------------------
FAST = T.HOOK + '''

def test_br1_fast_sweep():
    """BR-1 [sweep]: a few fast cases kept in the suite"""
    from src.t import triple
    for x in (0, 1, 7):
        assert triple(x) == 3 * x
'''


def test_f3_redgate_refuses_sweep_tag_in_tracked_test(base, tmp_path):
    """RV-37.3: a tracked test tagged `BR-1 [sweep]` without an `[in-suite]` §8.4 entry -> refused, naming BR-1
    and the marker."""
    toy = S.clone(base, "build", tmp_path / "t")
    T.write(toy.task / "tests" / "test_br1_fast.py", FAST)
    commit(toy, "fast sweep")
    S.write_sweep(toy)
    rc, out = toy.h("redgate")
    assert rc == 1, f"red gate accepted a [sweep] tag in a tracked test (exit {rc}):\n{out}"
    assert "BR-1" in out and "tests/test_br1_fast.py" in out and "[in-suite]" in out, out


def test_f3_redgate_accepts_in_suite_sweep(base, tmp_path):
    """RV-37.3: with §8.4's entry marked `BR-1 [sweep] [in-suite]` (re-approved), the tracked tag is accepted."""
    toy = S.clone(base, "plan", tmp_path / "t")
    T.edit(toy.contract, "- BR-1 [sweep] →", "- BR-1 [sweep] [in-suite] →")
    rc, out = toy.human("approve", "--name", "Human Approver")
    assert rc == 0, out
    toy.ok("set-status", "Build")
    T.write(toy.task / "tests" / "test_t.py", T.TASK_TEST)
    T.write(toy.task / "tests" / "test_br1_fast.py", FAST)
    toy.code(T.STUB)
    commit(toy, "tests and stub")
    S.write_sweep(toy)
    rc, out = toy.h("redgate")
    assert rc == 0, f"red gate refused an [in-suite] sweep (exit {rc}):\n{out}"


# --- 4: probe promote --------------------------------------------------------------------------------
REGRESS = T.HOOK + '''

def test_rv1_fixed_inputs():
    """RV-1 regression (promoted from probe RV-1.1)"""
    from src.t import triple
    for x in (0, 1, 7):
        assert triple(x) == 3 * x
'''


@pytest.mark.parametrize("case", ["not-a-test", "issue-id-only", "unchanged-test"])
def test_f4_promote_refusals(base, tmp_path, case):
    """RV-37.4: a tracked non-test file naming RV-1.1, a test naming only the issue (RV-1), and a test file this
    task didn't add or change -> exit 1, nothing recorded."""
    toy = T.clone(T.chain(base)["probe"], tmp_path / "t", base)
    rel = "tests/test_rv1_regress.py"
    if case == "not-a-test":
        rel = "NOTES.md"
        T.write(toy.task / rel, "RV-1.1 is kept by this note\n")
        commit(toy)
    elif case == "issue-id-only":
        T.write(toy.task / rel, REGRESS.replace("(promoted from probe RV-1.1)", ""))
        commit(toy)
    else:  # a test file from before the task; the "added or changed" check comes before the reference check
        rel = "tests/test_old.py"
    trail = toy.git("rev-parse", "refs/light-harness/tasks/" + T.SLUG, cwd=toy.repo)
    rc, out = toy.h("probe", "promote", "RV-1.1", "--test", rel)
    assert rc == 1, f"{case}: promote accepted {rel} (exit {rc}):\n{out}"
    assert toy.git("rev-parse", "refs/light-harness/tasks/" + T.SLUG, cwd=toy.repo) == trail
    if case == "not-a-test":
        assert "test_globs" in out, out
    if case == "unchanged-test":
        assert "added or changed" in out, out


# --- 5: the suite must not discover the sweep folder -------------------------------------------------
GREEDY = T.RUNNER.replace(
    '''    for e in errors:''',
    '''    sw = os.path.join(".light-harness", "sweeps")
    if os.path.isdir(sw):
        for f in sorted(os.listdir(sw)):
            if f.startswith("test_") and f.endswith(".py"):
                name = "light-harness.sweeps." + f[:-3]
                spec = importlib.util.spec_from_file_location(name, os.path.join(sw, f))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                for key, fn in list(vars(mod).items()):
                    if key.startswith("test_") and callable(fn):
                        fn()
                        cases.append((name, key, "passed", ""))
    for e in errors:''', 1)


def test_f5_verify_fails_when_suite_runs_sweeps(base, tmp_path):
    """RV-37.5: a `test_cmd` that also discovers .light-harness/sweeps/ fails verify with a clear message."""
    assert GREEDY != T.RUNNER
    toy = S.green(base, tmp_path / "t")
    T.write(toy.task / "run_toy.py", GREEDY)
    commit(toy, "greedy runner")
    rc, out = toy.h("verify")
    assert rc == 1, out
    assert any("regression suite ran" in l and "light-harness.sweeps.test_br1_sweep" in l
               for l in out.splitlines()), out


# --- 8: the sweep lock -------------------------------------------------------------------------------
CHILD = r'''import os, sys, time
open(sys.argv[1], "w").write(str(os.getpid()))
end = time.time() + 90
while not os.path.exists(sys.argv[2]) and time.time() < end:
    time.sleep(0.05)
'''


@pytest.fixture
def box(monkeypatch, tmp_path):
    machine = tmp_path / "machine"
    isolate(monkeypatch, machine)
    repo = T.mini_repo(tmp_path / "repo")
    env = T.Toy(tmp_path, tmp_path, machine).env()
    env.update(machine_env(machine))
    return {"repo": repo, "env": env, "tmp": tmp_path}


def test_f8_sweep_lock_records_the_child(box):
    """RV-37.8: while `sweep-run` runs its command, the sweep lock's record names the command's process
    (`child_pid`), so a killed sweep-run doesn't leave a lock that looks stale while the child runs."""
    script = box["tmp"] / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    pidf, go = box["tmp"] / "child.pid", box["tmp"] / "go"
    p = subprocess.Popen([sys.executable, str(SCRIPTS / "harness.py"), "sweep-run", "--", sys.executable,
                          str(script), str(pidf), str(go)], cwd=str(box["repo"]), env=box["env"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        T.wait_for(lambda: pidf.exists() and pidf.read_text(), 30)
        child = int(pidf.read_text())
        lock = H.slot_dir() / H.SWEEP_LOCK
        T.wait_for(lambda: H.read_record(lock).get("child_pid") == child, 10)
        assert H.read_record(lock).get("child_pid") == child, H.read_record(lock)
    finally:
        go.write_text("x")
        p.wait(timeout=60)


def test_f8_live_child_keeps_the_lock(box):
    """RV-37.8: a lock whose recorded holder is dead but whose child is alive is not taken over: sweep-run waits."""
    dead = T.sleeper(30)
    T.wait_for(lambda: H.proc_start(dead.pid), 10)
    dead_start = str(H.proc_start(dead.pid) or "x")
    T.kill_pid(dead.pid)
    dead.wait(timeout=30)
    child = T.sleeper(120)
    try:
        T.wait_for(lambda: H.proc_start(child.pid), 10)
        T.write_json(H.slot_dir() / H.SWEEP_LOCK,
                     {"pid": dead.pid, "start": dead_start, "repo": "r", "task": "t", "gate": "sweep-run",
                      "since": time.time() - 5, "child_pid": child.pid,
                      "child_start": str(H.proc_start(child.pid) or "")})
        marker = box["tmp"] / "ran.txt"
        out = box["tmp"] / "out.txt"
        with open(out, "wb") as f:
            p = subprocess.Popen([sys.executable, str(SCRIPTS / "harness.py"), "sweep-run", "--", sys.executable,
                                  "-c", f"open({str(marker)!r}, 'w').write('x')"], cwd=str(box["repo"]),
                                 env=box["env"], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            try:
                T.wait_for(lambda: "waiting for the sweep lock:" in out.read_bytes().decode("utf-8", "replace")
                           or p.poll() is not None, 20)
                assert p.poll() is None and not marker.exists(), \
                    "sweep-run took over a lock whose child is still running"
            finally:
                T.kill_pid(child.pid)
                child.wait(timeout=30)
            assert p.wait(timeout=90) == 0
        assert marker.exists()
    finally:
        if child.poll() is None:
            T.kill_pid(child.pid)


def test_f8_sweep_pass_runs_with_concurrency_one(monkeypatch, tmp_path):
    """RV-37.8: `{concurrency}` in test_cmd_files is 1 in the sweep pass, whatever the machine's share."""
    isolate(monkeypatch, tmp_path / "machine")
    monkeypatch.setattr(H, "concurrency", lambda *a, **k: 8)
    seen = []

    def fake_run_tests(cfg, files=None):
        cmd = []
        for a in cfg["test_cmd_files"]:
            cmd += list(files) if a == "{files}" else [a.replace("{concurrency}", str(H.concurrency()))]
        seen.append(cmd)
        return 0, "", {}

    monkeypatch.setattr(H, "run_tests", fake_run_tests)
    cfg = dict(H.DEFAULT_CONFIG, test_cmd_files=["node", "--test", "--test-concurrency={concurrency}", "{files}"])
    H.run_sweeps(cfg, "verify", ["a.test.js"])
    assert seen == [["node", "--test", "--test-concurrency=1", "a.test.js"]], seen


# --- 6, 7, 9: docs -----------------------------------------------------------------------------------
README = ROOT / "README.md"
TEST_AUTHOR = ROOT / "plugins" / "light-harness" / "agents" / "test-author.md"


def test_f6_readme_migration_section():
    """RV-37.6: README has a section on migrating committed sweeps: inventory, a few fast cases kept in the
    suite (`[in-suite]`), full sweeps behind an explicit command (a pytest marker and a node --test example),
    and why the default command must not discover them."""
    text = README.read_text(encoding="utf-8")
    assert "### Migrating committed sweeps" in text, "no migration section"
    sec = text.split("### Migrating committed sweeps", 1)[1].split("\n## ", 1)[0].split("\n### ", 1)[0]
    for needle in ("--durations", "[in-suite]", "-m ", "node --test", "discover"):
        assert needle in sec, f"migration section lacks {needle!r}"


def test_f7_test_author_golden_files_via_write_tool():
    """RV-37.7: the test-author writes golden files into the sweep folder with the Write tool (Bash writes
    there are blocked)."""
    text = TEST_AUTHOR.read_text(encoding="utf-8")
    line = next((l for l in text.splitlines() if "golden" in l.lower() and ".light-harness/sweeps/" in l), "")
    assert line, "test-author.md doesn't say where golden files go"
    assert "Write tool" in line, line


def test_f9_readme_no_cache_miss_for_changed_key_verdict():
    """RV-37.9: README doesn't say a changed-key `verdict pass` counts as a cache miss (it is refused)."""
    text = README.read_text(encoding="utf-8")
    bad = [l for l in text.splitlines() if "`verdict pass`" in l and "key changed" in l and "is a miss" in l]
    assert not bad, bad
