# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for concurrency warning."""
from __future__ import annotations

import pytest

from test_concurrency_warning import (
    _ac6_parallel_runner_warning,
    COMMANDS,
    PREFIXES,
)


@pytest.mark.sweep
def test_ac6_space_has_both_outcomes():
    """AC-6 BR-10 [sweep]: the generated commands hold warning and non-warning cases for every runner."""
    by_fam = {}
    for cid, tc, warn in COMMANDS:
        fam = next((f for f, pres in PREFIXES.items() if any(tc[:len(p)] == p for p in pres)), "other")
        by_fam.setdefault(fam, set()).add(warn)
    for fam in PREFIXES:
        assert by_fam[fam] == {True, False}, fam
    assert by_fam["other"] == {False}


@pytest.mark.sweep
@pytest.mark.parametrize("cid,tc,warn", COMMANDS, ids=[c[0] for c in COMMANDS])
def test_ac6_sweep_parallel_runner_warning(cid, tc, warn):
    """AC-6 BR-10 [sweep]: `parallel_runner_warning` returns a string iff test_cmd has no `{concurrency}` and
    its runner parallelises by default (node --test unless --test-concurrency=1; pytest with -n/--numprocesses
    other than 0/1; jest unless --runInBand/-i/--maxWorkers=1/-w 1; vitest unless --no-file-parallelism/
    --maxWorkers=1; a fixed cap above 1 still warns). Plain pytest, serial runs and non-test commands don't.
    The warning mentions `lightharness.slots` and the `{concurrency}` form."""
    _ac6_parallel_runner_warning(cid, tc, warn)
