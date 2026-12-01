# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37, PR review (ehtesham1981/light-harness#55): regression tests for two findings.

1 A promoted probe stays kept only while its regression test does: the probe gate (verify, `verdict pass`,
  `finish-task`) re-checks the promoted test in the current tracked tree (still there and tracked, still a test
  file, still naming the probe). Deleting the test, or editing it so it no longer names the probe, is refused.
2 SIGTERM or SIGHUP to `sweep-run` (POSIX) stops its command's whole tree and releases the sweep lock.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lh_toy as T  # noqa: E402
import test_probe_promote as PP  # noqa: E402
import test_sweeps_serial as SS  # noqa: E402
from test_sweeps_serial import box  # noqa: E402,F401 - the fixture

RESOLVE = ("- [ ] AC-1", "- [x] AC-1", "| RV-1 | Low | Open", "| RV-1 | Low | Resolved",
           "| RV-2 | Low | Open", "| RV-2 | Low | Resolved", "| RV-3 | Low | Open", "| RV-3 | Low | Resolved")
UNNAMED = '''from src.t import triple


def test_triple_two_regression():
    """a regression test that no longer names its probe"""
    assert triple(2) == 6
'''


@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


# --- 1: a promoted probe's test must still be there --------------------------------------------------
def undo_promoted_test(toy: T.Toy, how: str) -> None:
    """Delete the promoted test, or rewrite it so it no longer names the probe, and commit that."""
    if how == "deleted":
        toy.git("rm", "-q", PP.TEST_REL)
    else:
        T.write(toy.task / PP.TEST_REL, UNNAMED)
        toy.git("add", "-A")
    toy.git("commit", "-qm", f"promoted test {how}")


@pytest.mark.parametrize("how", ["deleted", "unnamed"])
def test_pr55_1_removed_promoted_test_fails_verify(base, tmp_path, how):
    """PR #55 finding 1 (verify, Build): RV-1.1 promoted, then its test deleted (or no longer naming RV-1.1)
    and committed -> verify fails naming the probe and its test, so the task can't go to Review either."""
    toy = PP.toy_at(base, tmp_path, "probe")
    PP.promote(toy)
    undo_promoted_test(toy, how)
    T.edit(toy.contract, *RESOLVE)
    rc, out = toy.h("verify")
    assert rc == 1 and PP.PID in out and PP.TEST_REL in out, f"verify passed with the promoted test {how}:\n{out}"
    rc, out = toy.h("set-status", "Review")
    assert rc == 1 and toy.status() == "Build", out


@pytest.mark.parametrize("how", ["deleted", "unnamed"])
def test_pr55_1_removed_promoted_test_refuses_verdict(base, tmp_path, how):
    """PR #55 finding 1 (verdict): RV-1.1 promoted in Build, the task in Review, then its test deleted (or no
    longer naming RV-1.1) and committed -> `verdict pass` is refused naming the probe and its test; no verdict
    is recorded."""
    toy = PP.toy_at(base, tmp_path, "probe")
    PP.promote(toy)
    T.edit(toy.contract, *RESOLVE)
    toy.ok("set-status", "Review")
    undo_promoted_test(toy, how)
    trail = PP.subjects(toy)
    rc, out = toy.h("verdict", "pass")
    assert rc == 1 and f"{PP.PID} (its promoted test {PP.TEST_REL}" in out, \
        f"verdict pass didn't name the probe whose test is {how}:\n{out}"
    assert toy.status() == "Review"
    assert not [s for s in PP.subjects(toy)[len(trail):] if s.startswith("harness: verdict")]


def test_pr55_1_unit_promoted_test_problem(box):  # noqa: F811 - an isolated machine with a git identity
    """PR #55 finding 1 (unit): promoted_test_problem names what is wrong with a promoted test, or None."""
    import harness as H
    repo = box["repo"]
    T.write(repo / "tests" / "test_rv.py", "def test_x():\n    '''RV-1.1'''\n")
    T.write(repo / "tests" / "test_other.py", "def test_y():\n    pass\n")
    T.write(repo / "notes.txt", "RV-1.1\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "t"], cwd=repo, check=True)
    T.write(repo / "tests" / "test_untracked.py", "# RV-1.1\n")
    cfg = {"test_globs": ["tests/**"], "always_allowed": []}
    old = H.ROOT
    H.set_root(repo)
    try:
        def problem(test):
            return H.promoted_test_problem({"id": "RV-1.1", "issue": "RV-1", "promoted": {"test": test}}, cfg)
        assert problem("tests/test_rv.py") is None
        assert "no longer names" in problem("tests/test_other.py")
        assert "not a test file" in problem("notes.txt")
        assert "isn't tracked" in problem("tests/test_untracked.py")
        assert "isn't tracked" in problem("tests/test_gone.py")
    finally:
        H.set_root(old)


# --- 2: sweep-run stops its command on SIGTERM / SIGHUP ------------------------------------------------
CHILD = r'''import os, sys, time
with open(sys.argv[1], "w") as f:
    f.write(str(os.getpid()))
time.sleep(120)
'''


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie still answers kill(0): count it as gone
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().split(") ", 1)[1][:1] != "Z"
    except OSError:
        return True


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("signame", ["SIGTERM", "SIGHUP"])
def test_pr55_2_signal_to_sweep_run_stops_child_and_frees_lock(box, signame):  # noqa: F811
    """PR #55 finding 2: `sweep-run` running a sleeping child gets SIGTERM (or SIGHUP) -> it exits, the child
    is gone, and the next `sweep-run` takes the lock without waiting."""
    import signal
    script, pidfile = box["tmp"] / "child.py", box["tmp"] / "child.pid"
    script.write_text(CHILD, encoding="utf-8")
    p = SS.start(box, "--", sys.executable, str(script), str(pidfile), out=box["tmp"] / "run.out")
    try:
        T.wait_for(lambda: pidfile.exists() and pidfile.read_text().strip(), 30)
        child = int(pidfile.read_text())
        p.send_signal(getattr(signal, signame))
        SS.finish(p, timeout=60)
    finally:
        if p.poll() is None:
            p.kill()
    if not T.wait_for(lambda: not alive(child), 15):
        os.kill(child, signal.SIGKILL)
        pytest.fail(f"{signame} to sweep-run left its child {child} running")
    t0 = time.monotonic()
    rc, out = SS.run(box, "--", sys.executable, "-c", "print('next')", timeout=30)
    assert rc == 0 and "next" in out and SS.WAIT_LINE not in out, out
    assert time.monotonic() - t0 < 20
