# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for verdict fresh preservation."""
from __future__ import annotations

import pytest

from test_verdict_fresh_preservation import (
    br7_check,
    template,
    VS,
)


@pytest.mark.sweep
def test_br7_sweep_fresh_verdict_matches_base(template, tmp_path):
    """AC-3 BR-7 [sweep] BR-2 BR-5: 2 trees x 2 suite outcomes x 3 probe states = 12 cells; per cell the current
    `verdict pass --fresh` matches the base commit's `verdict pass` in suite runs, probe runs, exit code,
    status, refusal message, the normalised §10.4 and §11.4 blocks, the status-log entry, the new audit-trail
    subjects, baseline.json and the suite events (gate, cache, result), apart from the allowed changes; the
    BR-8 anchor commits are exactly one per passing cell with a changed tree and none elsewhere."""
    br7_check(template, tmp_path, VS.cells())
