# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for rework round5."""
from __future__ import annotations

import pytest

from test_rework_round5 import (
    _rv25_owner_record_private,
    BOTTOMS,
    DEPTHS,
    ENDS,
    hroot,
    itertools,
    NT,
    OTHERS,
    rv26_check,
)


@pytest.mark.sweep
@pytest.mark.parametrize("depth", DEPTHS)
def test_rv26_deep_tree_never_crashes_cleanup_sweep(hroot, depth):
    """BR-9 [sweep] RV-26: generator: nesting depth {995, 1100, 1300} × what sits at the
    bottom {nothing, a file, a read-only file; Windows a delete-denied folder, POSIX a mode-500 folder} × how
    the run ends {passes, raises its own exception, is killed (cleaned up by the next run's start)}. Oracle
    (BR-9 `Otherwise:`, BR-1): clean-up never raises; a run's own outcome comes out unchanged (its exception,
    not a clean-up error); the folder and its owner file are gone after the run, or after the next run's
    start for a killed run; the next run_temp works."""
    rv26_check(hroot, depth, itertools.product(BOTTOMS, ENDS))


@pytest.mark.sweep
@pytest.mark.parametrize("grant", OTHERS if NT else ["mode-1777"])
def test_rv25_owner_record_private_sweep(hroot, grant):
    """BR-9 [sweep] RV-25: generator: a shared run root that lets other users change what is in it {Authenticated
    Users, Users, Everyone with inheritable Modify; POSIX: a sticky mode-1777 root} × run kind {suite, probe}
    × the owner record written {at the run's start, rewritten by a second run of this process under the same
    name}. Oracle (BR-9: a live run's folder is never removed; Q-20): no other user can change a run's owner
    record, so nobody else can make this user's own clean-up judge a live folder dead."""
    _rv25_owner_record_private(hroot, grant)
