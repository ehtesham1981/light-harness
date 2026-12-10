# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for amend classify."""
from __future__ import annotations

import pytest

from test_amend_classify import (
    _ac2_other_key_mutations_refused,
    _ac2_test_cmd_concurrency_pairs,
    _ac2_test_cmd_mutations_refused,
    _cfg,
    BASES,
    KEY_MUTATIONS,
    oracle,
    pairs_for,
    TEST_CMD_MUTATIONS,
)


@pytest.mark.sweep
@pytest.mark.parametrize("bid,base,family", BASES, ids=[b[0] for b in BASES])
def test_ac2_sweep_test_cmd_concurrency_pairs(bid, base, family):
    """AC-2 BR-4 [sweep]: for each runner base (node --test, python -m pytest, pytest, py.test, npx jest, a jest
    binary, vitest, a non-runner, npm test), every concurrency unit (each flag form of the runner and of other
    runners, in-set and out-of-set values) at each position (right after the runner marker, after a further
    argument, last, before the runner token) is added, removed and changed; the classifier accepts exactly the
    pairs the BR-4 oracle accepts and names `test_cmd` when refusing."""
    _ac2_test_cmd_concurrency_pairs(bid, base, family)


@pytest.mark.sweep
def test_ac2_sweep_both_outcomes_generated():
    """AC-2 BR-4 [sweep]: the generated space holds both accepted and refused test_cmd changes for every
    runner family (the sweep is not vacuous), and stays bounded."""
    total, seen = 0, {}
    for bid, base, family in BASES:
        for a, l in pairs_for(base, family):
            total += 1
            ok = oracle(_cfg(a), _cfg(a), _cfg(l))["ok"]
            seen.setdefault(family, set()).add(ok)
    assert seen["node"] == {True, False} and seen["pytest"] == {True, False} and seen["jest"] == {True, False}
    assert seen[None] == {False}
    assert 300 < total < 4000, total


@pytest.mark.sweep
@pytest.mark.parametrize("mid,mutate", KEY_MUTATIONS, ids=[m[0] for m in KEY_MUTATIONS])
def test_ac2_sweep_other_key_mutations_refused(mid, mutate):
    """AC-2 BR-4 [sweep]: a change to any other key (test_globs, protected_globs, red_exit_codes, junit_arg,
    junit_path, always_allowed, worktree_dir, an unknown key), alone or together with an allowed concurrency,
    `parallel` or timeout change, refuses the whole amendment and names the key."""
    _ac2_other_key_mutations_refused(mid, mutate)


@pytest.mark.sweep
@pytest.mark.parametrize("mid,mutate", TEST_CMD_MUTATIONS, ids=[m[0] for m in TEST_CMD_MUTATIONS])
def test_ac2_sweep_test_cmd_mutations_refused(mid, mutate):
    """AC-2 BR-4 [sweep]: test_cmd[0], reporters, filters (`-k`, `--grep`, `--test-name-pattern`), file paths
    and dropped options are not concurrency arguments: refused (alone or next to an allowed concurrency
    change), naming test_cmd."""
    _ac2_test_cmd_mutations_refused(mid, mutate)
