# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for rework round6."""
from __future__ import annotations

import pytest

from test_rework_round6 import (
    _rv28_planted_temp_name,
    GRANTS,
    hroot,
    itertools,
    PLANTS,
    RUNS,
)


@pytest.mark.sweep
@pytest.mark.parametrize("grant", GRANTS)
def test_rv28_planted_temp_name_sweep(hroot, monkeypatch, grant):
    """BR-9 [sweep] RV-28: generator: a shared run root that lets other users create files in it × a file another
    user made in advance under the owner record's temp name {the old predictable pid.thread-id name, the first
    1 / first 5 names handed out} granting {Authenticated Users, Users, Everyone full control; POSIX: mode 666}
    × run kind {suite in the main thread, probe in a worker thread}. Oracle (BR-9: a live run's folder is never
    removed; Q-20): the owner record is never a file someone else made, so no other user can change it, and
    the planted file is left as it was (never opened, moved or written)."""
    _rv28_planted_temp_name(hroot, monkeypatch, grant, list(itertools.product(PLANTS, RUNS)))
