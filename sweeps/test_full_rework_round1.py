# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for rework round1."""
from __future__ import annotations

import pytest

from test_rework_round1 import (
    _rv1_interrupt_stops_every_probe,
    _rv2_unusable_temp_root,
    _rv6_run_folder_removal,
    _rv7_live_lock_never_taken_while_rewritten,
    _rv7_read_record_retries_transient_errors,
    _rv9_damaged_owner_falls_back_to_name_pid,
    DEPTHS,
    ENDINGS,
    hroot,
    INTERRUPTS,
    itertools,
    KINDS,
    OLD,
    OWNER_TEXTS,
    ROOT_STATES,
)


@pytest.mark.sweep
def test_rv6_run_folder_removal_sweep(hroot, monkeypatch):
    """BR-9 [sweep] RV-6 AC-5: generator: full product depth {40, 300, 420 chars} × ending {normal, error,
    KeyboardInterrupt} × folder {suite, probe} × old same-name folder {none, removable, one that can't be
    removed (deletes of it fail)} = 54 runs. Oracle (property): run_temp never raises an error of its own;
    the body's exception comes out unchanged; the run gets a new, empty folder that isn't the stuck one;
    after the run that folder and its owner file are gone; a removable old folder is gone; a stuck one is
    left alone."""
    _rv6_run_folder_removal(hroot, monkeypatch, itertools.product(DEPTHS, ENDINGS, KINDS, OLD))


@pytest.mark.sweep
@pytest.mark.parametrize("failures,expect_record", [(0, True), (1, True), (3, True), (9, True), (10, False),
                                                    (50, False)])
@pytest.mark.parametrize("error", [PermissionError, OSError])
def test_rv7_read_record_retries_transient_errors_sweep(tmp_path, monkeypatch, failures, error, expect_record):
    """BR-2 [sweep] RV-7: generator: failed reads before a good one {0, 1, 3, 9, 10, 50} × error kind
    {PermissionError (a sharing violation), other OSError}. Oracle: a record readable within the retry window
    (fewer than 10 failures) is returned whole; past it, read_record gives {} without raising. A missing file
    is {} at once (not retried)."""
    _rv7_read_record_retries_transient_errors(tmp_path, monkeypatch, failures, error, expect_record)


@pytest.mark.sweep
@pytest.mark.parametrize("takers", [1, 3])
def test_rv7_live_lock_never_taken_while_rewritten_sweep(hroot, takers):
    """BR-2 [sweep] RV-7: generator: one live holder rewriting its run lock (note_suite) as fast as it can for
    as long as {1, 3} other processes call _take_lock on that lock (3 s each; the holder stays alive until
    they're done). Oracle (property): while the holder is alive, no other process ever takes the lock."""
    _rv7_live_lock_never_taken_while_rewritten(hroot, takers)


@pytest.mark.sweep
@pytest.mark.parametrize("workers,n", [(2, 2), (2, 3), (3, 3), (3, 4)])
@pytest.mark.parametrize("kind", sorted(INTERRUPTS))
def test_rv1_interrupt_stops_every_probe_sweep(hroot, monkeypatch, workers, n, kind):
    """BR-4 [sweep] RV-1: generator: interrupt kind {Ctrl-C (KeyboardInterrupt), SIGTERM and SIGHUP (the
    SystemExit their handler raises)} × (probe workers, probes in the batch) {(2,2), (2,3), (3,3), (3,4)},
    the interrupt arriving in the command's thread while every worker runs a probe. Oracle (property): the
    interrupt comes out unchanged within a few seconds (probes sleep 60 s), every probe process started is
    gone, and the run lock and slot are released."""
    _rv1_interrupt_stops_every_probe(hroot, monkeypatch, workers, n, kind)


@pytest.mark.sweep
@pytest.mark.parametrize("osname", ["nt", "posix"])
@pytest.mark.parametrize("state", ROOT_STATES)
def test_rv2_unusable_temp_root_sweep(hroot, monkeypatch, capsys, osname, state):
    """BR-8 [sweep] RV-2: generator: OS branch {nt, posix} × state of the shared root {absent, this user's,
    this user's and open to all, another user's, another user's but sticky and open to all (like /tmp),
    not writable, a file in its place, a link in its place}; ownership and link-ness are faked through lstat
    and getuid, writability through mkstemp. Oracle (property): a run never fails because of the root; its
    folder is never under a root that is a link, a file, unwritable, or (posix) another user's root that
    isn't sticky and open to all; a usable shared root is used as is, otherwise one warning names the
    fallback, a private folder of this user's."""
    _rv2_unusable_temp_root(hroot, monkeypatch, capsys, osname, state)


@pytest.mark.sweep
@pytest.mark.parametrize("text", OWNER_TEXTS)
@pytest.mark.parametrize("name_pid", ["dead", "live"])
def test_rv9_damaged_owner_falls_back_to_name_pid_sweep(hroot, text, name_pid):
    """BR-9 [sweep] RV-9: generator: owner file content {empty, garbage, a JSON list, no pid, pid as a
    string, pid as a bool, a negative pid} × the pid in the folder's name {an exited process, this live
    process}. Oracle: an owner record that doesn't parse is ignored and the folder's own pid decides: a
    dead pid's folder is removed, a live pid's folder is kept."""
    _rv9_damaged_owner_falls_back_to_name_pid(hroot, text, name_pid)
