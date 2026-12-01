# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37 docs: the sweeper agent and /task-review run sweepers one at a time, each sweep through
`light-harness sweep-run --` (rule 2); the test-author writes `[sweep]` tests into `.light-harness/sweeps/`
(rule 1). A few stable phrases only."""
from __future__ import annotations

from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "light-harness"
SWEEPER = PLUGIN / "agents" / "sweeper.md"
REVIEW = PLUGIN / "skills" / "task-review" / "SKILL.md"
AUTHOR = PLUGIN / "agents" / "test-author.md"


def text(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def serial(s: str) -> bool:
    return "one at a time" in s or "one after another" in s


def test_rule2_sweeper_runs_serially_through_sweep_run():
    """Rule 2 (docs): agents/sweeper.md says sweepers run one at a time / one after another and tells the
    sweeper to run its sweep with `light-harness sweep-run --`; no longer "several in parallel"."""
    s = text(SWEEPER)
    assert serial(s), "sweeper.md doesn't say sweepers run one at a time / one after another"
    assert "sweep-run --" in s
    assert "several in parallel" not in s


def test_rule2_task_review_starts_sweepers_one_after_another():
    """Rule 2 (docs): skills/task-review/SKILL.md runs sweepers one at a time / one after another, through
    `light-harness sweep-run --`, and no longer offers `parallel` (3-4) sweepers at once."""
    s = text(REVIEW)
    assert serial(s), "task-review doesn't say sweepers run one at a time / one after another"
    assert "sweep-run --" in s
    assert "how many sweepers may run at once" not in s
    assert "`parallel` in the task's config" not in s


def test_rule1_test_author_writes_sweeps_to_task_folder():
    """Rule 1 (docs): agents/test-author.md directs `[sweep]` tests to `.light-harness/sweeps/`."""
    assert ".light-harness/sweeps/" in text(AUTHOR)
