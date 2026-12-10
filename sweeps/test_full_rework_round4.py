# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for rework round4."""
from __future__ import annotations

import pytest

from test_rework_round4 import (
    _blockers,
    _rv18_outside_file_unchanged,
    _rv19_run_folder_private,
    _rv20_open_errors_mean_exists,
    _rv23_release_failure_never_blocks,
    ERRORS,
    FAILS,
    FORMS,
    hroot,
    itertools,
    NT,
    OTHERS,
    ROLES,
)


@pytest.mark.sweep
def test_rv20_open_errors_mean_exists_sweep(monkeypatch, tmp_path):
    """BR-2 [sweep] RV-20: generator: OpenProcess error {87, 5, and 11 others: generic, resource, quota,
    handle, unknown} × record role {lock, slot, run-folder owner of this user, of another user, without a
    user} × record form {with a start, legacy (no start), start ""}. Oracle: only 87 means no such process;
    5 is a process this user can't open (BR-2's denied rule); every other error means the process exists
    with an unknown start, so the holder stays alive (BR-2 `Otherwise:`, R-2)."""
    _rv20_open_errors_mean_exists(monkeypatch, tmp_path, itertools.product(ERRORS, ROLES, FORMS))


@pytest.mark.sweep
@pytest.mark.parametrize("slots", [1, 2])
def test_rv23_release_failure_never_blocks_sweep(hroot, monkeypatch, slots):
    """BR-5 [sweep] RV-23: generator: the release unlink fails {0, 1, 3, 10 times, always} × slot count {1, 2}
    × the next claim {this process right after, this process from two threads at once, another process}.
    Oracle: a finished holder never blocks: this process's next claims enter at once (a leftover record of
    its own counts as dead, or the retried release removed it), another process enters once this one exits,
    and live holders never exceed the slot count."""
    _rv23_release_failure_never_blocks(hroot, monkeypatch, slots, FAILS)


@pytest.mark.sweep
@pytest.mark.parametrize("blocker", _blockers())
def test_rv18_outside_file_unchanged_sweep(hroot, blocker):
    """BR-9 [sweep] RV-18: generator: an outside file hard-linked into the run folder's TEMP (as a local git
    clone does) × its attributes {read-only, writable} × its permissions {inherited, explicit owner-only}
    × where the link sits {top of TEMP, under a subfolder} × what stops the first delete {none, deny entries,
    a file held open; POSIX: unwritable folders} × run end {normal, start-up clean-up of a killed run}.
    Oracle (BR-9 `Otherwise:`): the outside file's content, attributes and permissions are exactly as
    before; the run folder goes, or stays only while something in it can't be removed."""
    _rv18_outside_file_unchanged(hroot, blocker, itertools.product([True, False], [True, False], [True, False], [False, True]))


@pytest.mark.sweep
@pytest.mark.parametrize("grant", OTHERS if NT else ["mode-777"])
def test_rv19_run_folder_private_sweep(hroot, grant):
    """BR-9 [sweep] RV-19: generator: a run root that grants another principal access {Authenticated Users
    Modify, Users Modify, Everyone Modify, all inheritable; POSIX: a root of mode 777} × run kind {suite,
    probe} × what the suite makes inside {a file, a subfolder, a file in the subfolder}. Oracle (BR-8: the
    user's TEMP is private outside the run as at base): the run folder and everything made in it can be
    opened only by this user (plus SYSTEM and Administrators on Windows)."""
    _rv19_run_folder_private(hroot, grant)
