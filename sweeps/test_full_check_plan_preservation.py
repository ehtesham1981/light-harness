# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for check plan preservation."""
from __future__ import annotations

import pytest

from test_check_plan_preservation import (
    base_outcomes,
    harness,
    P,
)


@pytest.mark.sweep
def test_ac11_br14_sweep_check_plan_matches_base(tmp_path, monkeypatch):
    """AC-11 BR-14 [sweep]: full cross product, deterministic, 2 Levels {absent, `**Level:** standard — …`} x 6 §6
    shapes {placeholder only, empty, 3 unanswered, 5 answered, 6 mixed, 8 unanswered with an indented
    sub-bullet} x 7 tagged rules {none, Invariant full, Invariant skip-type UF with Fail-safe, Invariant skip-type
    UF without Fail-safe, Preservation full, Preservation skip-type UF without Fail-safe, Invariant missing its
    Oracle} x 4 §8.4 sweep entries {none, generator+oracle, +seed 7 and sample 5000, generator only} x 3 other
    findings {none, no risks, no risks + empty scope + an AC not covered} = 1,008 standard contracts. Each new
    `check_plan` preserves legacy entry validation and the unaffected findings. Issue #60 removes the
    missing-sweep finding, and BR-12 still adds its Fail-safe finding. `rule_hints` are identical.
    The space holds every base finding kind and the allowed change."""
    space = P.space()
    assert len(space) == 2 * 6 * 7 * 4 * 3 == 1008
    texts = [t for _, t in space]
    assert len(set(texts)) == len(texts)
    base = base_outcomes(texts, tmp_path)
    assert len(base) == len(space)
    monkeypatch.setattr(harness, "approval_state", lambda text: (True, "legacy approval", 0))

    bad, allowed = [], 0
    for (cell, text), (b_probs, b_hints) in zip(space, base):
        want = [p for p in b_probs if "has no [sweep] entry in §8.4" not in p]
        if cell["rules"] == P.ALLOWED_RULES:
            want.append(P.FAILSAFE_MSG.format(br="BR-2"))
            allowed += 1
        got_probs, got_hints = harness.check_plan(text), harness.rule_hints(text)
        if got_probs != want:
            bad.append(f"{P.cell_name(cell)}: check_plan {got_probs!r}, expected {want!r}")
        if got_hints != b_hints:
            bad.append(f"{P.cell_name(cell)}: rule_hints {got_hints!r}, base {b_hints!r}")

    # The space exercises every finding the base gate gives on these plans, and the allowed change
    kinds = {
        "no risks": "§7.2 has no risks",
        "empty scope": "§8.1 files-in-scope is empty",
        "AC not covered": "ACs not covered by §8.3 steps / §8.4 test strategy: AC-2",
        "Invariant without sweep entry": "BR-2 [Invariant] has no [sweep] entry in §8.4",
        "Preservation without sweep entry": "BR-2 [Preservation] has no [sweep] entry in §8.4",
        "sweep entry without oracle": "BR-2: its §8.4 [sweep] entry names no oracle:",
        "missing Oracle field": "BR-2 [Invariant] doesn't state: Oracle",
    }
    flat = [p for probs, _ in base for p in probs]
    missing = [k for k, s in kinds.items() if not any(p.startswith(s) for p in flat)]
    assert not missing, f"the space lacks base findings: {missing}"
    assert any(not probs for probs, _ in base), "no contract in the space passes the base gate"
    assert any(hints for _, hints in base), "no contract in the space gets a hint"
    assert allowed == 1008 // 7

    differ = sorted({b.split(": ", 1)[0] for b in bad})
    summary = f"BR-14 sweep: {len(differ)} of {len(space)} standard contracts differ from the base check plan"
    print(summary)
    assert not bad, summary + ":\n  " + "\n  ".join(bad[:8])
