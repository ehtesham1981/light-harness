# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for rework round3."""
from __future__ import annotations

import pytest

from test_rework_round3 import (
    _br2_holder_decision,
    _br5_otherwise,
    _br5_slot_name_case,
    _br9_fallback_root_kept_while_its_process_lives,
    _rv13_waiting_line_never_raises,
    B14,
    b14_cases,
    b14_expected,
    b14_record,
    b14_world,
    br2_cases,
    dead_child,
    fast_identity,
    H,
    hroot,
    itertools,
    json,
    Kills,
    NOW,
    ORPHAN,
    part_a,
    part_b,
    part_c,
    problems_report,
    REFUSED,
    ROOT_AGES,
    ROOT_CONTENTS,
    ROOT_OWNERS,
    SHAPES,
    SINCES,
    SLOT_NAME_CASES,
    T,
    take_lock_outcome,
    unlock_tree,
)


@pytest.mark.sweep
def test_br2_holder_decision_sweep(hroot, monkeypatch, capsys):
    """AC-2 BR-2 [sweep] RV-14 RV-15 Q-19 Q-20: full cross product of record role {run lock via the real
    _take_lock, slot via the real run_slot (one slot; a claim that doesn't get the slot on its first scan is
    waiting), run-folder owner via the real sweep_temp_root} x record form {harness JSON with a string start,
    start "", padded " tok\\n", start missing, start a list / dict / true / int / float, pid a str / float /
    bool / null / 0 / -1 / 2**31 / 10**30, legacy plain pid (lock and owner only), undecodable bytes,
    truncated JSON} x process at that pid {none, exited or zombie, the recording process, this user's
    process with another start, a process this user can't open (nt only), exists with an unreadable start}
    x owner `user` {this user's, another user's, missing} (owners only) x OS branch {nt with a fake
    kernel32, linux with a fake /proc, other POSIX with fake kill/ps}.
    Oracle: BR-2's table: dead if the pid isn't usable (owners then fall back to the name's pid) or no
    process has it; a slot without a string start is dead (Q-19); a lock or owner without a usable start is
    alive while the pid exists; a record with a start whose pid can't be opened is dead (owners: only when
    the record's user is this user's, Q-20); an unreadable current start is alive; else alive iff the starts
    match. Checks: lock taken iff dead, else refused with the base message; slot taken at once iff dead,
    else the waiting line; folder (and owner file) removed iff dead. Nothing raises; nothing is killed."""
    _br2_holder_decision(hroot, monkeypatch, capsys, br2_cases())


@pytest.mark.sweep
def test_br14_otherwise_sweep(hroot, monkeypatch, capsys):
    """AC-10 AC-2 BR-14 [sweep] BR-2 RV-15: full cross product through the real _take_lock of holder start
    form {matching str, padded str, "", missing, list, dict, true, int, float} x holder state {alive, dead,
    pid reused, can't be opened (nt only)} x suite_pid {missing, the holder's own pid, this process's pid,
    another pid that is alive / dead / reused / can't be opened (nt only), a str, a bool, out of range} x
    suite_start {matching str, padded, "", missing, list, int, a non-str whose str() matches} x OS branch
    {nt fake kernel32, linux fake /proc, other POSIX fake kill/ps}; kill_tree is a recorder.
    Oracle (BR-14 Otherwise + BR-2): the holder is alive iff it exists and its start is unknown (not a
    usable str) or matches (denied with a start: dead); the lock is taken iff the holder isn't alive, else
    refused with the base message. A suite is stopped (kill_tree once with its pid, and the `stopped an
    orphaned suite` line) only when the holder is dead, suite_pid is a usable int that is neither the
    holder's nor this process's, suite_start is a non-empty str, and the suite's current start, read from a
    process this user can open, equals it. Nothing raises."""
    fast_identity(monkeypatch)
    ref: dict = {}
    kills = Kills(ref)
    monkeypatch.setattr(H, "kill_tree", kills)
    cases = b14_cases()
    lock = hroot.tmp / "locks" / "base-lock-x"
    lock.parent.mkdir()
    diffs = []
    for branch, hs, hstate, sp, ss in cases:
        world = ref["w"] = b14_world(branch)
        monkeypatch.setattr(H, "proc_start", world.proc_start)
        rec, hpid = b14_record(branch, hs, hstate, sp, ss)
        alive, kill = b14_expected(hs, hstate, sp, ss)
        lock.write_text(json.dumps(rec), encoding="utf-8")
        kills.calls.clear()
        got, code, out = take_lock_outcome(lock, capsys)
        label = f"[{branch} | holder start {hs} | holder {hstate} | suite_pid {sp} | suite_start {ss}]"
        problems = []
        want = "refused" if alive else "taken"
        if got != want:
            problems.append(f"{got} (expected {want})")
        elif got == "refused" and (code != 1 or f"{REFUSED} (pid {hpid})" not in out):
            problems.append(f"refused with exit {code} / without the base message")
        want_kills = [B14["suite:alive"]] if kill else []
        if kills.calls != want_kills:
            problems.append(f"kill_tree calls {kills.calls} (expected {want_kills})")
        said = "stopped an orphaned suite" in out
        if said != kill or (kill and ORPHAN.format(pid=B14["suite:alive"]) not in out):
            problems.append(f"orphan message printed={said} (expected {kill})")
        if problems:
            diffs.append(label + " " + "; ".join(problems))
        lock.unlink(missing_ok=True)
    assert not diffs, problems_report("BR-14 Otherwise sweep", diffs, len(cases))


@pytest.mark.sweep
def test_br5_otherwise_sweep(hroot, tmp_path):
    """AC-3 BR-5 [sweep] BR-2 Q-19 RV-13 RV-14: full cross product, run by real requester processes
    (sys.executable children calling the real run_slot, SLOT_POLL 0.05 s) of slot count {1, 2} x one
    pre-seeded entry `slot-0.json` {undecodable bytes, garbage text, empty, a JSON list, a folder named
    slot-0.json, pid a str / float / bool / null / 0 / 2**31 / 10**30, a pid this user can't open with a
    start (fake everywhere; also real ones on Windows), start missing / "" / list / dict / true / int,
    since NaN / Infinity / "x" / null, repo / task / gate a list / int / ""} x the seeded pid {dead, a live
    child with its right start, a live child with another start} (only for entries that carry a pid) x
    requesters {1, 3}.
    Oracle (BR-5 Otherwise, Q-19): an entry that doesn't parse, whose pid isn't usable, whose start is
    missing or not a str, a folder named like a slot, or an unopenable pid with a start, is freed: every
    requester runs within B5_WAIT (20 s), no more at once than the slots, and the entry is gone (a folder is skipped).
    A well-formed entry of a live child with its right start, or with start "", is live: with one slot
    every requester waits, printing the waiting line with `?` for a display field that can't be shown and
    for a non-finite since, and the entry stays; with two slots they run one at a time beside it. Nothing
    raises in any requester."""
    _br5_otherwise(hroot, tmp_path, lambda seeds: itertools.product(seeds, (1, 2), (1, 3)), ("dead", "live-right", "live-other"))


@pytest.mark.sweep
def test_br9_otherwise_sweep(hroot, monkeypatch):
    """AC-5 BR-9 [sweep] RV-16 RV-17 Q-20, on the running OS, in three parts:
    (A) contents the suite locks, through the real run_temp: Windows `icacls /deny` of (RD), (D),
    (OI)(CI)(D) or (F) on a subfolder or a file, POSIX `chmod 0` / `chmod 100` on a subfolder or a 0500
    folder holding a file (each run folder also holds a link to a folder outside) x outcome {pass or fail
    (run_temp can't tell them apart), exception after the suite, timeout, killed CLI (cleaned by the next
    run's start)} x suite or probe. Oracle: folder and owner file gone after the run, or after the next
    run's start; a full-control deny (F) may stay; a live run's folder under the root and the link's target
    are untouched; nothing raises.
    (B) run roots (RV-17): configured root {usable, a file, a link, unwritable (POSIX)} x private root
    {usable, a file} x the root a killed run used {configured, private, a last-resort lh-run-*}, so the
    next run uses the same root or another; each with lh-run-* roots that are empty and 30 s / 90 s old, a
    link, and one holding a live run's folder. Oracle: the killed run's folder is gone after the next run's
    start whichever root that run uses; an empty lh-run-* root over 60 s old is removed, a younger one kept;
    a linked root is never entered or removed; a live run's folder is kept.
    (C) owners across users (Q-20): owner `user` {this user's, another user's, missing} x owner pid {dead,
    live child, can't be opened (fake everywhere; real ones on Windows)} x entry {folder, file, link}.
    Oracle: removed iff the owner is dead: the pid is gone, or it can't be opened and the record is this
    user's; nothing raises."""
    dead_pid, dead_tok = dead_child()
    live = T.sleeper(120)
    diffs: list = []
    try:
        live_tok = str(H.proc_start(live.pid))
        n = part_a(hroot, diffs, live.pid, live_tok)
        n += part_b(hroot, monkeypatch, diffs, dead_pid, dead_tok, live.pid, live_tok)
        n += part_c(hroot, monkeypatch, diffs, dead_pid, dead_tok, live.pid, live_tok)
    finally:
        live.kill()
        live.wait()
        unlock_tree(hroot.tmp)
    assert not diffs, problems_report("BR-9 Otherwise sweep", diffs, n)


@pytest.mark.sweep
def test_rv13_waiting_line_never_raises_sweep(hroot, monkeypatch, capsys):
    """AC-3 BR-5 [sweep] BR-4 RV-13: waiting_line over since {NaN, Infinity, -Infinity, 1e400, 10**400, 1e308,
    -1e308, 0, "x", None, True, [], {}} x a shape for repo, task and gate at once {"r", "", None, 7, [1],
    {"a": 1}} x now {a fixed time, NaN}: 156 calls; plus each shape in one field at a time with the other two
    "r": 18 calls; plus two holders joined. Oracle: never raises; the age is `?` unless since and now - since
    are finite, else `N s` under a minute, `N min` from one; a field that isn't a non-empty str prints `?`.
    Then the real run_slot, one slot held by a live child whose slot record's since is NaN, Infinity,
    -Infinity or 1e400: it waits and prints `waiting for a run slot: ghost/g running verify (?)`."""
    _rv13_waiting_line_never_raises(hroot, monkeypatch, capsys, [(s, (v, v, v), now) for s in SINCES for v in SHAPES for now in (NOW, float("nan"))]
                                           + [(NOW - 30, tuple(v if j == f else "r" for j in range(3)), NOW)
                                              for v in SHAPES for f in range(3)])


@pytest.mark.sweep
def test_br9_fallback_root_kept_while_its_process_lives_sweep(hroot, monkeypatch):
    """BR-9 [sweep] (Build sweep, round 4): generator: a last-resort `lh-run-*` root's own record {its process
    live, its process dead, damaged bytes, no record (just made)} × idle time {5 s, 90 s, an hour} × what is in
    it {nothing, a dead run's folder with its owner, a live run's folder with its owner}, swept by another
    run's start-up clean-up. Oracle (BR-9 `Otherwise:`, "nothing raises"): a root whose process is live is
    kept however long it has been idle; a root with no usable record is judged by age (kept under
    FALLBACK_MIN_AGE); a dead run's folder in it is removed, a live run's folder is kept, and so is any root
    that still holds something. Then: a process whose own last-resort root was removed under it gets a new
    one, and its next run_temp works."""
    _br9_fallback_root_kept_while_its_process_lives(hroot, monkeypatch, itertools.product(ROOT_OWNERS, ROOT_AGES, ROOT_CONTENTS))


@pytest.mark.sweep
@pytest.mark.parametrize("slots", [1, 2])
def test_br5_slot_name_case_sweep(hroot, monkeypatch, slots):
    """BR-5 [sweep] (Build sweep, round 4): generator: a live holder's slot file name in each letter case
    {slot-i.json, SLOT-i.JSON, Slot-i.Json, slot-i.JSON} × its index {0, 1} × slot count {1, 2}. Oracle: where
    the OS matches names regardless of case (Windows), that file is a live holder: a requester claims only a
    slot the holder doesn't occupy, never overwrites it, and with no free slot waits; elsewhere a name the
    harness doesn't write isn't a slot. The live holder's record is never replaced."""
    _br5_slot_name_case(hroot, monkeypatch, slots, itertools.product(SLOT_NAME_CASES, [0, 1]))
