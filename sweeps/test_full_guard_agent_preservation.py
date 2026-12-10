# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for guard agent preservation."""
from __future__ import annotations

import pytest

from test_guard_agent_preservation import (
    base_outcomes,
    expected_review,
    GL,
    hook_guard,
    labs,
    os,
    review_cells,
    SAMPLE,
    sample_non_review,
    time,
    VL,
)


@pytest.mark.sweep
def test_ac11_br15_sweep_guard_matches_base(labs, tmp_path, monkeypatch):
    """AC-11 BR-15 [sweep] AC-10 BR-13: agent_type {absent, light-harness:explorer, explorer,
    light-harness:test-author, general-purpose, code-reviewer, light-harness:sweeper-x, Reviewer} (8 non-review
    values, near misses and wrong case included) x tool {Write, Edit, NotebookEdit, Bash `printf x > <target>`,
    Read} x target {contract, src/ file, tests/ file, .claude/settings.json, a scratch folder outside the repo, a
    file in the main checkout} x stage {Build after the red gate, Review} = 480 non-review cells, of which a
    fixed-seed (22) sample of 300 covering every tool x target x stage runs (R-12); plus all 240 review-agent
    cells ({light-harness:reviewer, reviewer, light-harness:sweeper, sweeper} x the same). Every non-review cell
    equals its base cell; every review cell equals its base cell except Write/Edit/NotebookEdit inside the repo
    outside the reviewer's contract, which is block/review-write (EX-11)."""
    for k in list(os.environ):
        if k.upper() in VL.DROP_ENV or k.upper().startswith(VL.DROP_PREFIXES):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(labs["Build"].gitconfig))
    base = base_outcomes(labs, tmp_path)
    kinds = {o[0] for o in base.values()}
    rules = {o[1] for o in base.values() if o[0] == "block"}
    assert {"pass", "block"} <= kinds, kinds
    assert {"harness-files", "locked-test", "machinery", "main-checkout", "stage"} <= rules, rules

    non_review = sample_non_review()
    assert len(non_review) == SAMPLE == len(set(non_review))
    assert {(t, g, s) for _, t, g, s in non_review} == set(GL.cells())
    assert {a for a, *_ in non_review} == set(GL.NON_REVIEW_AGENTS)
    reviews = review_cells()
    assert len(reviews) == 240

    texts = {s: labs[s].text() for s in GL.STAGES}
    started = time.time()
    bad, allowed = [], 0
    for agent, tool, target, stage in non_review + reviews:
        lab = labs[stage]
        paths = GL.target_paths(lab.repo, lab.task, lab.root / "scratch")
        got = GL.call(hook_guard, GL.payload(tool, target, paths, lab.task, texts[stage], agent))
        b = base[(tool, target, stage)]
        want = b if agent in GL.NON_REVIEW_AGENTS else expected_review(agent, tool, target, b)
        if want != b:
            allowed += 1
        if got != want:
            bad.append(f"{GL.cell_name(agent, tool, target, stage)}: got {got}, expected {want} (base {b})")
    took = time.time() - started
    for s in GL.STAGES:
        assert labs[s].text() == texts[s], "a guard call changed the contract"

    assert allowed == 4 * 3 * 5 * 2 - 2 * 3 * 2 == 108, allowed   # review writes in the repo, minus the reviewer's contract
    total = len(non_review) + len(reviews)
    summary = f"BR-15 sweep: {len(bad)} of {total} guard calls differ from the base guard ({took:.1f}s)"
    print(summary)
    assert not bad, summary + ":\n  " + "\n  ".join(bad[:10])
