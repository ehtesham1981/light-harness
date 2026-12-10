# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for verdict reuse."""
from __future__ import annotations

import pytest

from test_verdict_reuse import (
    _run_cell,
    _setup,
    ANCHOR,
    CHANGES,
    FRESH,
    gitconfig,
    reused_line,
    STORED,
    template,
    ThreadPoolExecutor,
    WORKERS,
)


@pytest.mark.sweep
def test_br6_sweep_verdict_reuse_iff_key_unchanged(template, tmp_path):
    """AC-2 AC-1 AC-8 BR-6 [sweep] BR-1 BR-2: full cross product, 3 stored states x 10 key changes x 2 trail
    anchors x 2 `--fresh` = 120 end-to-end `verdict pass` runs. Oracle, computed independently: reuse iff a
    passing run is stored, nothing in the key changed, its digest is anchored in the trail and no --fresh.
    Reuse = 0 runs, `reused verify <C0 label> (key <C0 key[:12]>)`, event hit, Done; with --fresh exactly 1 run,
    event bypass, `fresh run` and Done, except the config-value cells, which are refused by anti-gaming as at
    base (1 run, no source line, status Review). Issue #37 rule 4: without --fresh and without reuse, the
    verdict refuses and runs nothing (exit 1, no run, no suite event, no source line, status Review)."""
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = {c: ex.submit(_setup, template, tmp_path / f"setup{i}", c) for i, c in enumerate(CHANGES)}
        setups = {c: f.result() for c, f in futures.items()}
    cells = [(s, c, a, f) for s in STORED for c in CHANGES for a in ANCHOR for f in FRESH]
    assert len(cells) == 120
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = [ex.submit(_run_cell, setups[c], tmp_path / f"cell{i}", s, a, f)
                   for i, (s, c, a, f) in enumerate(cells)]
        results = [f.result() for f in futures]

    bad = []
    for (stored, change, anchor, fresh), res in zip(cells, results):
        c0 = setups[change][1]
        reuse = stored == "passed run" and change == "none" and anchor == "present" and not fresh
        passes = change != "config value"
        if reuse:
            want = {"rc": 0, "runs": 0, "source": [reused_line(c0)], "cache": ["hit"], "status": "Done"}
        elif not fresh:
            want = {"rc": 1, "runs": 0, "source": [], "cache": [], "status": "Review"}
        else:
            want = {"rc": 0 if passes else 1, "runs": 1, "source": ["fresh run"] if passes else [],
                    "cache": ["bypass" if fresh else "miss"], "status": "Done" if passes else "Review"}
        got = res["got"]
        if got != want:
            diff = {k: (got[k], want[k]) for k in want if got[k] != want[k]}
            bad.append(f"stored={stored} | change={change} | anchor={anchor} | fresh={fresh}: (got, want) {diff}")
    summary = f"{len(bad)} of {len(cells)} cells differ"
    print(summary)
    assert not bad, summary + ":\n  " + "\n  ".join(bad[:10])
