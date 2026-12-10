# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for rework round2."""
from __future__ import annotations

import pytest

from test_rework_round2 import (
    _contents,
    _envs,
    _kinds,
    _rv11_bad_record_doesnt_stop_runs,
    _rv11_out_of_range_pid,
    _rv11_read_record_never_raises,
    _rv12_ps_start_token_independent_of_reader_env,
    _rv8_entry_in_a_runs_place,
    BAD,
    dead_pid,
    hroot,
    itertools,
    OWNERS,
    SUFFIXES,
)


@pytest.mark.sweep
def test_rv11_read_record_never_raises_sweep(tmp_path):
    """BR-9 [sweep] RV-11: generator: record bytes {empty, lone and truncated UTF-8 lead bytes, surrogates,
    5-byte forms, NULs, BOMs, the record in UTF-16/UTF-32/cp1252, non-ASCII digits, deep nesting, huge and
    non-finite numbers, non-object JSON} plus 160 seeded random byte strings. Oracle: read_record never
    raises and returns what `_expected` gives."""
    _rv11_read_record_never_raises(tmp_path, _contents())


@pytest.mark.sweep
@pytest.mark.parametrize("raw", BAD, ids=[f"c{i}" for i in range(len(BAD))])
@pytest.mark.parametrize("role", ["owner", "slot", "lock"])
def test_rv11_bad_record_doesnt_stop_runs_sweep(hroot, dead_pid, role, raw):
    """BR-9 [sweep] RV-11: generator: record role {run-folder owner, machine slot, task run lock} × record
    bytes {undecodable, UTF-16, deep nesting, out-of-range pids, a BOM, non-ASCII digit, bad start}.
    Oracle: nothing raises; a record with no usable pid counts as a dead holder: the dead run's folder is
    removed, the slot is freed and taken, the lock is taken over."""
    _rv11_bad_record_doesnt_stop_runs(hroot, dead_pid, role, raw)


@pytest.mark.sweep
@pytest.mark.parametrize("pid", [0, -1, 2 ** 31, 2 ** 32 + 7, 2 ** 63, 10 ** 30, -(2 ** 40)])
@pytest.mark.parametrize("where", ["owner", "name", "holder"])
def test_rv11_out_of_range_pid_sweep(hroot, dead_pid, pid, where):
    """BR-9 [sweep] RV-11: generator: pid {0, negative, just past 32 bits, 64-bit, huge, hugely negative} ×
    where it sits {owner record, run folder's name, a lock or slot holder's record}. Oracle: never raises;
    it isn't a live process: an owner with it falls back to the name's (dead) pid, a folder named with it is
    removed, a holder with it is dead."""
    _rv11_out_of_range_pid(hroot, dead_pid, pid, where)


@pytest.mark.sweep
def test_rv12_ps_start_token_independent_of_reader_env_sweep(monkeypatch, tmp_path):
    """BR-9 [sweep] RV-12: generator: the harness process's TZ {unset, UTC, three zones, a path, garbage} ×
    locale value {unset, C, POSIX, two locales, garbage} × locale variable {LANG, LC_ALL, LC_TIME,
    LANGUAGE} × ps's own variables {none, PS_FORMAT, PS_PERSONALITY}; 120 stratified combinations. Each
    runs the real `_run_ps` with a fake ps that prints a token from the environment it was started with,
    as `ps -o lstart=` formats by it. Oracle: every environment gives the same token, and ps sees TZ=UTC
    and LC_ALL=C."""
    _rv12_ps_start_token_independent_of_reader_env(monkeypatch, tmp_path, _envs())


@pytest.mark.sweep
def test_rv8_entry_in_a_runs_place_sweep(hroot, dead_pid, tmp_path):
    """BR-9 [sweep] RV-8: generator: entry kind {empty, plain and read-only file, plain, nested and read-only
    folder, link to a folder; on POSIX also a link to a file, a dangling link, a FIFO} × owner file {none,
    a dead run's, a live run's, damaged bytes} × the pid in the name {dead, this live process} × name suffix
    {none, -p3, -r2, -p1-r4}. Oracle: the run is dead by its owner record, or by the name's pid when there
    is no usable owner; a dead run's entry is removed (with its owner) if it is a folder or a link, or if an
    owner file sits next to it; a file with no owner, and every live run's entry, is kept; a link's target
    is never touched."""
    _rv8_entry_in_a_runs_place(hroot, dead_pid, tmp_path, itertools.product(_kinds(), OWNERS, ["dead", "live"], SUFFIXES))
