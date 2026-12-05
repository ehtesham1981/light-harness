# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Contracts for the `check plan` tests of issue #22 (tests/test_levels.py) and the BR-14 [sweep] input space
(tests/test_check_plan_preservation.py). Standard library only; imports nothing from the plugin.

`build()` makes one complete contract from a filled base contract that passes `check plan` at the base
commit, varying §1's Level line, §6's questions, the tagged rule BR-2, its §8.4 sweep entry and the other
plan findings.
"""
from __future__ import annotations

import itertools

TEMPLATE = """# Contract: demo

Status: Plan

<!-- harness:plan -->
## 1. Task

<!-- harness:goal -->
**Goal:** Show the invoice total on the summary page.
{level}**Context / trigger:** Issue #7, asked by the finance team.
**Inputs:** the invoices of one customer
**Outputs:** the summary page
**Constraints:** no new dependencies
**Expected lifespan:** likely permanent
<!-- /harness:goal -->

## 2. Business Rules

<!-- harness:rules -->
- BR-1: every total is shown with two decimals
{rules}<!-- /harness:rules -->

## 3. Examples

<!-- harness:examples -->
| ID | Input | Expected output | Notes |
|----|-------|-----------------|-------|
| EX-1 | three invoices of 1.50 | 4.50 | happy path |
<!-- /harness:examples -->

## 4. Acceptance Criteria

<!-- harness:acs -->
- AC-1: Given invoices, when the summary shows, then the total has two decimals
{acs}<!-- /harness:acs -->

## 5. Out of Scope

- currency conversion

## 6. Open Questions

{questions}
## 7. Exploration

### 7.1 Findings
The summary page is built in src/summary.py.

### 7.2 Risks
<!-- harness:risks -->
| ID | Risk | Likelihood | Impact | Mitigation |
|----|------|------------|--------|------------|
{risks}<!-- /harness:risks -->

### 7.3 Impact Analysis
<!-- harness:impact -->
| Area / file / system | Change | Blast radius | Rollback |
|----------------------|--------|--------------|----------|
| src/summary.py | total | summary page | revert |
<!-- /harness:impact -->

## 8. Implementation Plan

### 8.1 Files in scope
<!-- harness:scope -->
{scope}<!-- /harness:scope -->

### 8.2 Interfaces
`total(invoices) -> str`

### 8.3 Steps
<!-- harness:steps -->
1. the total with two decimals (AC-1)
<!-- /harness:steps -->

### 8.4 Test Strategy
<!-- harness:test-strategy -->
- AC-1 → tests/test_summary.py
{sweeps}<!-- /harness:test-strategy -->
<!-- /harness:plan -->

## 9. Plan Approval
<!-- harness:approval -->
_Not approved._
<!-- /harness:approval -->

## 11. Review

### 11.2 Issues
<!-- harness:issues -->
| ID | Severity | Status | Area | Class | Description | Ref (AC/BR/Plan) |
|----|----------|--------|------|-------|-------------|------------------|
<!-- /harness:issues -->

## 12. Status Log
<!-- harness:status-log -->
- 2026-11-01 10:00 UTC: Draft → Initialize
<!-- /harness:status-log -->
"""

# --- §1 Level -------------------------------------------------------------------------------------------
LEVELS = {
    "absent": "",
    "standard": "**Level:** standard — one display file, no shared logic\n",
}


def level_line(value: str, reason: str = "one display file, no shared logic", bold: bool = True) -> str:
    return (f"**Level:** {value} — {reason}\n" if bold else f"Level: {value} — {reason}\n")


# --- §6 -------------------------------------------------------------------------------------------------
def unanswered(n: int, start: int = 1) -> list:
    return [f"- Q{i}: Should the total for case {i} round half up?" for i in range(start, start + n)]


def answered(n: int, start: int = 1) -> list:
    return [f"- Q{i}: Should the total for case {i} show a currency sign? — no (default accepted)"
            for i in range(start, start + n)]


QUESTIONS = {
    "placeholder": "- <question> — <answer / owner>\n",
    "empty": "",
    "3 unanswered": "\n".join(unanswered(3)) + "\n",
    "5 answered": "\n".join(answered(5)) + "\n",
    "6 mixed": "\n".join(answered(3) + unanswered(3, 4)) + "\n",
    "8 unanswered with a sub-bullet": "\n".join(unanswered(4) + ["  - a sub-point: totals are per customer"]
                                                + unanswered(4, 5)) + "\n",
}

# --- §2 tagged rule BR-2 --------------------------------------------------------------------------------
SKIP_UF = "a stale total is reused from the cache"


def invariant(br: str = "BR-2", uf: str = "a negative total is shown", failsafe: str | None = None,
              oracle: bool = True, tag: str = "Invariant") -> str:
    lines = [f"- {br} [{tag}]: the total is never below zero",
             "  - Input space: invoice lists of 0–50 items, amounts from -1e6 to 1e6",
             "  - Otherwise: reject unsupported invoice formats"]
    if oracle:
        lines.append("  - Oracle: the sum of the amounts, clamped at zero")
    lines += [f"  - Unacceptable failure: {uf}", "  - Allowed changes: none"]
    if failsafe:
        lines.append(f"  - Fail-safe: {failsafe}")
    return "\n".join(lines) + "\n"


def preservation(br: str = "BR-2", uf: str = "a total that changes", tag: str = "Preservation",
                 failsafe: str | None = None) -> str:
    lines = [f"- {br} [{tag}]: totals of existing invoices keep their value",
             "  - Input space: invoice lists × currencies × rounding modes",
             "  - Otherwise: reject unsupported invoice formats",
             "  - Oracle: the summary at the base commit",
             f"  - Unacceptable failure: {uf}", "  - Allowed changes: EX-1"]
    if failsafe:
        lines.append(f"  - Fail-safe: {failsafe}")
    return "\n".join(lines) + "\n"


FAILSAFE = "on doubt or any error, compute the total again"
RULES = {
    "none": "",
    "Invariant full": invariant(),
    "Invariant skip-type UF with Fail-safe": invariant(uf=SKIP_UF, failsafe=FAILSAFE),
    "Invariant skip-type UF without Fail-safe": invariant(uf=SKIP_UF),
    "Preservation full": preservation(),
    "Preservation skip-type UF without Fail-safe": preservation(uf="a cached total is reused"),
    "Invariant missing its Oracle": invariant(oracle=False),
}
ALLOWED_RULES = "Invariant skip-type UF without Fail-safe"   # BR-14's allowed change (EX-9)

# --- §8.4 sweep entry for BR-2 --------------------------------------------------------------------------


def sweep(br: str = "BR-2", generator: bool = True, oracle: bool = True, extra: tuple = ()) -> str:
    lines = [f"- {br} [sweep] tests/test_summary.py::test_{br.lower().replace('-', '')}_sweep"]
    if generator:
        lines.append("  - generator: list sizes {0, 1, 50} × amounts {-1e6, 0, 0.005, 1e6}, full cross product")
    if oracle:
        lines.append("  - oracle: the sum of the amounts, clamped at zero, computed in the test")
    lines += [f"  - {x}" for x in extra]
    return "\n".join(lines) + "\n"


SWEEPS = {
    "none": "",
    "generator+oracle": sweep(),
    "generator+oracle+seed+sample": sweep(extra=("seed: 7", "sample: 5000")),
    "generator only": sweep(oracle=False),
}

# --- the other existing findings ------------------------------------------------------------------------
RISK_ROW = "| R-1 | totals round wrongly | L | M | tests at the boundaries |\n"
SCOPE = "- src/summary.py\n"
OTHERS = {
    "none": {"risks": RISK_ROW, "scope": SCOPE, "acs": ""},
    "one": {"risks": "", "scope": SCOPE, "acs": ""},
    "several": {"risks": "", "scope": "", "acs": "- AC-2: Given no invoices, then the total is 0.00\n"},
}


def build(level: str = "", questions: str = "", rules: str = "", sweeps: str = "", others: str = "none") -> str:
    """One contract. `level`, `questions`, `rules` and `sweeps` are the raw texts (see the dicts above)."""
    o = OTHERS[others]
    return TEMPLATE.format(level=level, questions=questions, rules=rules, sweeps=sweeps, risks=o["risks"],
                           scope=o["scope"], acs=o["acs"])


def space() -> list:
    """The BR-14 input space, a full cross product in a fixed order: (cell dict, contract text)."""
    out = []
    for lv, q, r, s, o in itertools.product(LEVELS, QUESTIONS, RULES, SWEEPS, OTHERS):
        cell = {"level": lv, "questions": q, "rules": r, "sweeps": s, "others": o}
        out.append((cell, build(LEVELS[lv], QUESTIONS[q], RULES[r], SWEEPS[s], o)))
    return out


def cell_name(cell: dict) -> str:
    return "|".join(f"{k}={v}" for k, v in cell.items())


FAILSAFE_MSG = ("{br} [Invariant]: its Unacceptable failure is something skipped, reused, cached or not run, so it "
                "needs a `Fail-safe:` sub-bullet (on doubt or any error, do the full work)")
CAP_MSG = ("§6 has {n} open questions; a small task allows 5. Decide the rest and list them under Assumptions "
           "in §7.1.")
SAMPLE_PREFIX = ("{br}: on a small task its §8.4 [sweep] entry needs a fixed `seed:` and a `sample:` of at most "
                 "200 cases (")
SAMPLE_SUFFIX = "); tag the rule `[Invariant, critical]` or `[Preservation, critical]` to sweep it in full"
