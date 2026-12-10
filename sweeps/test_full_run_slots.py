# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for run slots."""
from __future__ import annotations

import pytest

from test_run_slots import (
    _br5_slot_limit,
    FATES,
)


@pytest.mark.sweep
def test_br5_slot_limit_sweep(tmp_path, monkeypatch):
    """AC-3 BR-5 [sweep] EX-2 EX-7: full cross product of slot count {1, 2, 3, 4} x requesters {1..6} (each a
    separate sys.executable child calling run_slot against the scenario's own throwaway slot folder, from
    its own repo) x fate of a holder {finishes, crashes holding its slot (os._exit, dead pid), replaced by a
    pre-seeded slot file whose pid is a live unrelated process with a different start} = 72 scenarios; hold
    times from random.Random(25); SLOT_POLL 0.05 s. Oracle: every count of live runs a requester sees inside
    its slot is <= the slot count, and every requester runs within the bound (a dead or reused-pid holder
    never blocks anyone)."""
    _br5_slot_limit(tmp_path, monkeypatch, [(slots, range(1, 7), FATES) for slots in (1, 2, 3, 4)])
