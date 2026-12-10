# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for run temp."""
from __future__ import annotations

import pytest

from test_run_temp import (
    _br9_cleanup,
    CONTENTS,
    hroot,
    OUTCOMES,
)


@pytest.mark.sweep
def test_br9_cleanup_sweep(hroot, monkeypatch, tmp_path):
    """AC-5 BR-9 [sweep] BR-8: full cross product of outcome {pass, fail, timeout, exception raised in the harness
    after the suite starts, harness child killed hard (cleaned by the next run of another task)} x folder
    contents {empty, 60 files, nested 5 levels, read-only files} = 20 cases, each with a live run's folder
    (owner: a live child, right start), a dead run's folder (owner: an exited child), a dead run's folder
    without an owner file, and entries the rule doesn't recognise (`notes`, `ghost-12ab`, `x-<pid>-q1`, a
    file `stray-<pid>`) under the root. Oracle: after the run (or after the next run for a killed one) the
    run's folder and owner file don't exist, the dead runs' folders are gone, and the live run's folder,
    its owner file and the unrecognised entries are untouched."""
    _br9_cleanup(hroot, monkeypatch, tmp_path, [(o, k) for o in OUTCOMES for k in CONTENTS])
