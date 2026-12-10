# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for suite overflow."""
from __future__ import annotations

import pytest

from test_suite_overflow import (
    _scenario,
    itertools,
    PREFIX,
    RECORDS,
    TASKS,
    VALUES,
)


@pytest.mark.sweep
def test_ac8_br8_rv2_rv3_overflow_sweep(tmp_path):
    """AC-8 BR-8 BR-7 [sweep] RV-2 RV-3: stored duration as JSON text (15 kinds, incl. ints too big for a
    float, a 5001-digit int whose line is skipped, and finite floats whose sum overflows) x records per
    task {1, 2, 200} x tasks {1, 2} x a valid 60 s record first {no, yes}, through read_events -> kpis -> json.dumps(allow_nan=False) -> render
    (repo view and each task view). metrics never raises, runs = record count, minutes finite, >= 0 and
    equal to the BR-8 oracle."""
    combos = list(itertools.product(VALUES, RECORDS, TASKS, PREFIX))
    diffs, bad, first_per_kind = [], 0, {}
    for k, ((label, text), n, ntasks, prefix) in enumerate(combos):
        tag = f"[{label} x{n} tasks={ntasks} prefix={prefix}]"
        d = _scenario(tmp_path / f"c{k}", tag, text, n, ntasks, prefix)
        bad += bool(d)
        diffs += d
        if d:
            first_per_kind.setdefault(label, d[0])
    print(f"{bad} of {len(combos)} scenarios differ")
    assert not diffs, (f"{bad} of {len(combos)} scenarios differ ({len(diffs)} differences); first per "
                       "duration kind:\n" + "\n".join(first_per_kind.values()))
