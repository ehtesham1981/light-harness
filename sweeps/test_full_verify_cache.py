# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for verify cache."""
from __future__ import annotations

import pytest

from test_verify_cache import (
    _sweep_cells,
    lab,
    STALE_RE,
    template,
)


@pytest.mark.sweep
def test_br3_sweep_every_key_part_change_forces_run(lab):
    """BR-3 [sweep] AC-2 BR-1 BR-2: every (key part x change kind) cell, chained from one stored pass to the
    next: the status line is `stale` naming the part with the previous stored key, the next verify runs the
    suite exactly once without `cached`, and stores a pass under a new key. Every control (no key change)
    is `cached` in status and verify doesn't run the suite."""
    cells = _sweep_cells(lab)
    stored = lab.first_pass()
    bad = []
    for label, part, action, extra in cells:
        problem = action()
        if problem:
            bad.append(f"{label}: {problem}")
        line = lab.verify_line(extra)
        rc, out, ran = lab.verify(extra=extra)
        now_key = lab.stored_key()
        if part is None:
            if not (line or "").startswith(f"cached, key {stored[:12]} (passed "):
                bad.append(f"{label}: status {line!r}, expected cached {stored[:12]}")
            if ran != 0 or f"cached, key {stored[:12]}" not in out:
                bad.append(f"{label}: verify ran the suite {ran}x / didn't say cached")
            continue
        m = STALE_RE.match(line or "")
        if not m:
            bad.append(f"{label}: status {line!r}, expected stale")
        elif part not in m.group(1).split(", ") or m.group(2) != stored[:12]:
            bad.append(f"{label}: status {line!r}, expected {part} changed from {stored[:12]}")
        if ran != 1 or "cached" in out:
            bad.append(f"{label}: verify ran the suite {ran}x (expected 1) / said cached={'cached' in out}")
        if now_key is None or now_key == stored:
            bad.append(f"{label}: no pass stored under a new key after the run ({now_key!r})")
        stored = now_key or stored
    n_changes = sum(1 for c in cells if c[1])
    differ = sorted({b.split(":", 2)[0] + ":" + b.split(":", 2)[1] for b in bad})
    summary = (f"{len(differ)} of {len(cells)} cells differ ({n_changes} key changes, {len(cells) - n_changes} "
               f"controls; {len(bad)} problems)")
    print(summary)
    assert not bad, summary + ":\n  " + "\n  ".join(bad[:8])
