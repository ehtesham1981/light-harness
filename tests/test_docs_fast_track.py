# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #22 instructions and docs: AC-2 (BR-2, EX-1: plain-English interviews in task-init and task-plan),
AC-5 (BR-6, BR-10, BR-11: the reviewer and sweeper check sweeps instead of repeating them, a frozen round-1
generator, Follow-ups and failure direction) and AC-12 (the README documents levels, the small-task caps and
review convergence).

Each check names the term or rule it looks for, so a failure says what the doc is missing. Whether agents
follow these instructions is not automated (contract §8.4)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

TASK_DIR = Path(__file__).resolve().parents[1]
PLUGIN = TASK_DIR / "plugins" / "light-harness"
TASK_INIT = PLUGIN / "skills" / "task-init" / "SKILL.md"
TASK_PLAN = PLUGIN / "skills" / "task-plan" / "SKILL.md"
TASK_REVIEW = PLUGIN / "skills" / "task-review" / "SKILL.md"
REVIEWER = PLUGIN / "agents" / "reviewer.md"
SWEEPER = PLUGIN / "agents" / "sweeper.md"
README = TASK_DIR / "README.md"
PLUGIN_README = PLUGIN / "README.md"


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def paragraphs(text: str) -> list:
    """Blank-line separated blocks, list items kept with their paragraph."""
    return [p for p in re.split(r"\n\s*\n", text) if p.strip()]


def missing(text: str, checks: dict) -> list:
    """The names of the checks ({name: regex}) that don't match `text` (case-insensitive)."""
    return [name for name, pat in checks.items() if not re.search(pat, text, re.I | re.S)]


def para_with(text: str, *pats: str) -> list:
    """Paragraphs that match every pattern (case-insensitive)."""
    return [p for p in paragraphs(text) if all(re.search(x, p, re.I) for x in pats)]


QUESTION_RULES = {
    "at most 3 questions per message": r"(at most|no more than|up to|max(imum)?( of)?) (3|three) questions"
                                       r"[^.]{0,40}\b(per|in (a|each|one)) message",
    "a concrete example per question": r"\bexample\b",
    "a recommended default per question": r"recommend\w*[^.]{0,20}\bdefault|\bdefault\b[^.]{0,40}recommend",
    "phrased as what the user will experience": r"\bexperienc",
}


# --- AC-2 -----------------------------------------------------------------------------------------------
def test_ac2_task_init_drafts_first_with_assumptions():
    """AC-2 BR-2 EX-1: task-init reads the request (and the code or tests it names) first, drafts §1–§6 with
    every inferred detail labelled `Assumption:`, asks at most 3 questions per message (each with an example
    and a recommended default, phrased as what the user will experience), and takes confirmation in one pass;
    'one question at a time' is gone."""
    text = read(TASK_INIT)
    checks = dict(QUESTION_RULES)
    checks.update({
        "reads the request first": r"\bread[^.]{0,80}\brequest\b[^.]{0,120}\b(first|before)\b"
                                   r"|\b(first|before)\b[^.]{0,80}\bread[^.]{0,80}\brequest\b",
        "and the code or tests it names": r"\b(code|tests?)\b[^.]{0,40}\b(it|the request) names\b"
                                          r"|\bnamed (code|tests?)\b|\b(code|tests?) (it|they) (names?|mentions?)\b",
        "a draft of §1–§6": r"\bdraft\b.{0,80}§1[–-]§?6",
        "`Assumption:` labels": r"`?Assumption:`?",
        "confirmation in one pass": r"\b(one|a single) pass\b",
    })
    gaps = missing(text, checks)
    assert not gaps, f"task-init lacks: {gaps}"
    assert para_with(text, r"Assumption:", r"\bdraft\b"), "no passage ties the draft to `Assumption:` labels"
    assert not re.search(r"one question at a time", text, re.I), "task-init still says 'one question at a time'"


def test_ac2_task_plan_question_rules():
    """AC-2 BR-2: task-plan asks §6's questions under the same rules (at most 3 per message, each with an example
    and a recommended default, phrased as user experience), records an unchanged default as
    `(default accepted)`, and no longer says 'one question at a time'."""
    text = read(TASK_PLAN)
    checks = dict(QUESTION_RULES)
    checks["records `(default accepted)`"] = r"\(default accepted\)"
    gaps = missing(text, checks)
    assert not gaps, f"task-plan lacks: {gaps}"
    assert not re.search(r"one question at a time", text, re.I), "task-plan still says 'one question at a time'"


# --- AC-5 -----------------------------------------------------------------------------------------------
SWEEP_CHECK = {
    "a full re-run only if the tree changed since the sweeper ran":
        r"\b(re-?run|run again)\b.{0,200}\btree\b.{0,60}\bchanged\b"
        r"|\btree\b.{0,60}\bchanged\b.{0,200}\b(re-?run|run again)\b",
    "or the report fails a consistency check": r"\bconsisten(t|cy)\b",
    "consistency: sample size": r"\bsample size\b",
    "consistency: oracle": r"\boracle\b",
    "consistency: seed": r"\bseed\b",
    "consistency: differences reproducible": r"\breproduc",
    "otherwise reproduce the differences plus a small fresh sample": r"\bsmall fresh sample\b",
    "§11.3 states the path taken per rule": r"§?11\.3",
}


@pytest.mark.parametrize("doc", [REVIEWER, TASK_REVIEW], ids=["reviewer.md", "task-review"])
def test_ac5_reviewer_checks_sweep_instead_of_repeating(doc):
    """AC-5 BR-6: the reviewer re-runs a sweeper's sweep in full only if the tree changed since the sweeper ran or
    the report fails the consistency check (sample size, oracle, seed, reproducible differences); otherwise it
    reproduces the reported differences plus a small fresh sample; §11.3 says which path it took per rule."""
    text = read(doc)
    gaps = missing(text, SWEEP_CHECK)
    assert not gaps, f"{doc.name} lacks: {gaps}"
    assert para_with(text, r"small fresh sample", r"reproduc"), \
        f"{doc.name}: no passage says to reproduce the reported differences plus a small fresh sample"
    if doc == REVIEWER:
        assert not re.search(r"re-run every sweep", text, re.I), "reviewer.md still says to re-run every sweep"


FROZEN = {
    "the round-1 generator": r"\bround[- ]1\b.{0,80}\bgenerator\b|\bgenerator\b.{0,80}\bround[- ]1\b",
    "recorded with its dimensions and seed": r"\bdimensions\b.{0,60}\bseed\b|\bseed\b.{0,60}\bdimensions\b",
    "frozen in later rounds": r"\bfrozen\b|\bfreez",
    "new dimensions": r"\bnew dimensions?\b",
    "as Follow-up issues": r"\bFollow-ups?\b",
}


@pytest.mark.parametrize("doc", [SWEEPER, REVIEWER], ids=["sweeper.md", "reviewer.md"])
def test_ac5_frozen_generator_and_follow_ups(doc):
    """AC-5 BR-10: the round-1 sweeper's generator (dimensions and seed) is recorded and frozen; later rounds
    re-run it plus dimensions for changed code; new dimensions become Follow-up issues (from round 3)."""
    text = read(doc)
    gaps = missing(text, FROZEN)
    assert not gaps, f"{doc.name} lacks: {gaps}"
    assert para_with(text, r"\bnew dimensions?\b", r"\bFollow-ups?\b"), \
        f"{doc.name}: no passage says new dimensions are reported as Follow-ups"
    if doc == REVIEWER:
        assert re.search(r"Frozen generator BR-", text), "reviewer.md doesn't show the §11.3 `Frozen generator BR-n` line"
        assert para_with(text, r"\bround 3\b", r"\bFollow-up\b", r"\bregression\b"), \
            "reviewer.md lacks the round-3 budget: Follow-up only for a non-regression outside the approved sweep"


def test_ac5_reviewer_failure_direction():
    """AC-5 BR-11: the reviewer gives every issue `Direction: more work` or `Direction: wrong result`, and a
    more-work issue is Low."""
    text = read(REVIEWER)
    assert "Direction: more work" in text and "Direction: wrong result" in text
    assert para_with(text, r"Direction: more work", r"\bLow\b"), "reviewer.md doesn't say a more-work issue is Low"


# --- AC-12 ----------------------------------------------------------------------------------------------
README_TERMS = {
    "`Level:`": r"`\**Level:\**",
    "small": r"`small`",
    "standard": r"`standard`",
    "critical": r"`critical`",
    "the 5-question cap": r"\b(5|five) (open )?questions\b",
    "Assumptions in §7.1": r"\bAssumptions\b",
    "`seed:`": r"`seed:`",
    "`sample:`": r"`sample:`",
    "the 200-case cap": r"\b200\b(?! KB)",
    "the 200 KB golden limit": r"\b200 KB\b",
    "`[Invariant, critical]`": r"\[Invariant, critical\]",
    "the review round": r"\breview round\b",
    "1 + the Rework entries": r"\bRework\b",
    "Follow-up from round 3": r"\bFollow-up\b.{0,200}\bround 3\b|\bround 3\b.{0,200}\bFollow-up\b",
    "`gh issue create`": r"gh issue create",
    "the frozen generator": r"\bfrozen generator\b|\bgenerator\b.{0,40}\bfrozen\b",
    "`Direction: more work`": r"Direction: more work",
    "`Direction: wrong result`": r"Direction: wrong result",
    "`Fail-safe:`": r"`Fail-safe:`",
}


def test_ac12_readme_documents_levels_and_convergence():
    """AC-12: README.md documents `Level:` with small/standard/critical, the small-task caps (5 questions with
    Assumptions, `seed:`/`sample:` <= 200, the 200 KB limit, `[Invariant, critical]`), the review round, Follow-up
    from round 3 with `gh issue create`, the frozen generator, `Direction: more work` / `wrong result` with
    more-work = Low, `Fail-safe:`, the reviewer/sweeper write block and the verdict tree check."""
    text = read(README)
    gaps = missing(text, README_TERMS)
    assert not gaps, f"README.md lacks: {gaps}"
    assert para_with(text, r"more work", r"\bLow\b"), "README.md doesn't say a more-work issue is Low"
    assert para_with(text, r"\breviewer\b", r"\bsweeper\b", r"\bblock"), \
        "README.md doesn't document the guard's block on reviewer and sweeper writes"
    assert para_with(text, r"verdict pass", r"\bReview\b", r"\bchanged\b", r"refus"), \
        "README.md doesn't document that `verdict pass` refuses when tracked files changed since Review began"


def test_ac12_plugin_readme_mentions_levels_and_follow_ups():
    """AC-12: the plugin README mentions the levels (small, standard, critical) and Follow-ups."""
    text = read(PLUGIN_README)
    gaps = missing(text, {"Level": r"\blevels?\b", "small": r"\bsmall\b", "standard": r"\bstandard\b",
                          "critical": r"\bcritical\b", "Follow-ups": r"\bFollow-ups?\b"})
    assert not gaps, f"plugins/light-harness/README.md lacks: {gaps}"
