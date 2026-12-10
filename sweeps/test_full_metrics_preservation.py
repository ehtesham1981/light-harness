# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for metrics preservation."""
from __future__ import annotations

import pytest

from test_metrics_preservation import (
    _ac4_br7_matches_base,
)


@pytest.mark.sweep
def test_ac4_br7_sweep_matches_base(monkeypatch):
    """AC-4 BR-7 [sweep]: every existing `metrics` figure (kpis JSON, repo view, task views) equals the
    base commit's on the same data, over task status x event family x suite records mixed in x task count
    (385 scenarios, tests/metrics_scenarios.py). Allowed changes: only the new suite-run figures, which
    are 0 / — / 0 for tasks that own no suite records."""
    _ac4_br7_matches_base(monkeypatch, lambda cases: cases)
