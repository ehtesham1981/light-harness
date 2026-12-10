# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for run locks."""
from __future__ import annotations

import pytest

from test_run_locks import (
    _lock_content,
    _sweep_cases,
    FakeWorld,
    H,
    hroot,
    ORPHAN,
    os,
    PIDS,
)


@pytest.mark.sweep
def test_br14_orphan_decision_sweep(hroot, monkeypatch, capsys):
    """AC-10 AC-2 BR-14 [sweep] BR-2: full cross product of lock holder {alive, dead, pid reused with a different
    start, alive with an unreadable start, legacy plain-pid record of a live pid, of a dead pid, unreadable
    (cut-short) file} x recorded suite {none, alive, dead, pid reused, suite_start missing, alive with an
    unreadable start} x OS branch {nt (fake kernel32), linux (fake /proc), other POSIX (fake kill/ps)}; the
    linux branch has no "start unreadable" state, so 114 cases. kill_tree is a recorder.
    Oracle: the suite is stopped (kill_tree once, with suite_pid, and the `stopped an orphaned suite ...`
    line) exactly when the holder is dead by BR-2 AND the recorded suite pid is alive with the same start;
    the lock is taken exactly when the holder isn't alive, else refused with the base message (exit 1)."""
    cases = _sweep_cases()
    assert len(cases) == 114
    killed: list = []
    current = {}

    def kill_tree(pid):  # records the call; the fake process then no longer exists
        killed.append(pid)
        current["world"].ids.pop(pid, None)
        current["world"].k32.procs.pop(pid, None)

    monkeypatch.setattr(H, "kill_tree", kill_tree)
    diffs = []
    for i, (branch, holder, suite) in enumerate(cases):
        world = current["world"] = FakeWorld(branch)
        monkeypatch.setattr(H, "proc_start", world.proc_start)
        monkeypatch.setattr(H.os, "kill", world.kill)
        content, alive = _lock_content(branch, holder, suite)
        is_json = holder in ("alive", "dead", "pid reused", "alive, start unreadable")
        expect_kill = (not alive) and is_json and suite == "alive"
        lock = hroot.tmp / "locks" / f"lock-{i}"
        lock.parent.mkdir(exist_ok=True)
        lock.write_text(content, encoding="utf-8")
        killed.clear()
        capsys.readouterr()
        try:
            H._take_lock(lock)
            got = "taken"
            code = None
        except SystemExit as e:
            got, code = "refused", e.code
        except BaseException as e:  # noqa: BLE001 - recorded as a difference
            got, code = f"raised {type(e).__name__}: {e}", None
        out = "".join(capsys.readouterr())
        problems = []
        want = "refused" if alive else "taken"
        if got != want:
            problems.append(f"{got} (expected {want})")
        if got == "refused" and (code != 1 or "another test or probe run of this task is in progress" not in out):
            problems.append(f"refused with exit {code} / without the base message")
        if got == "taken" and H.read_record(lock).get("pid") != os.getpid():
            problems.append(f"lock not rewritten for this process: {lock.read_text(encoding='utf-8')[:80]!r}")
        if killed != ([PIDS["suite"]] if expect_kill else []):
            problems.append(f"kill_tree calls {killed} (expected {[PIDS['suite']] if expect_kill else []})")
        said = ORPHAN.format(pid=PIDS["suite"]) in out
        if said != expect_kill:
            problems.append(f"orphan message printed={said} (expected {expect_kill})")
        if problems:
            diffs.append(f"[{branch} | holder {holder} | suite {suite}] " + "; ".join(problems))
    print(f"BR-14 sweep: {len(diffs)} of {len(cases)} cases differ from the oracle")
    assert not diffs, f"{len(diffs)} of {len(cases)} differ; first ones:\n  " + "\n  ".join(diffs[:8])
