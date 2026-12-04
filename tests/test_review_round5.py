# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37, review round 5 (after merging #22 and #31): regression tests for the reviewer's findings.

1 (Medium) #22's golden-size cap on a `small` task sees the task's sweep folder too: #37 puts golden files in
  `.light-harness/sweeps/`, so `verify` refuses an oversized one there, and passes a normal-size one.
2 `probe promote` runs only in Build and Rework: in Review its commit would make `verdict pass` refuse (#22).
3 a task with sweeps on a scoped red gate records a `targeted` suite run, then a `sweep` run.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lh_sweep as S  # noqa: E402
import lh_toy as T  # noqa: E402
import test_probe_promote as PP  # noqa: E402
import verdict_lab as VL  # noqa: E402

GOLDEN_REL = ".light-harness/sweeps/golden_br1.json"
LIMIT = 200 * 1024


@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


# --- 1: golden size in the sweep folder ------------------------------------------------------------
def small_sweep_task(base: Path, dest: Path, golden_bytes: int) -> T.Toy:
    """The sweep toy as a `small` task (§1 Level, §8.4's sweep entry with a seed and a sample, approved again),
    in Build with its tests, the stub, the sweep and a golden file of `golden_bytes` in the sweep folder; red
    gate passed, implementation committed."""
    toy = S.clone(base, "plan", dest)
    VL.set_level(toy.contract, "small")
    T.edit(toy.contract, S.STRATEGY,
           f"{S.SWEEP_POLICY}\n- AC-1 → tests/test_t.py::test_ac1 (EX-1)\n"
           f"- BR-1 [sweep] → {S.SWEEP_REL}::test_br1_sweep\n"
           "  - Generator: range(50), seed: 1, sample: 50\n"
           "  - Supported inputs: whole numbers 0..49\n"
           "  - Fallback: reject values outside the supported range\n"
           "  - Oracle: 3 * x\n"
           "  - Stage: Build\n"
           "  - Budget (seconds): 30")
    rc, out = toy.human("approve", "--name", "Human Approver")
    assert rc == 0, out
    toy.ok("set-status", "Build")
    T.write(toy.task / "tests" / "test_t.py", T.TASK_TEST)
    toy.code(T.STUB)
    toy.git("add", "-A")
    toy.git("commit", "-qm", "tests and stub")
    S.write_sweep(toy)
    VL_big(toy.task / GOLDEN_REL, golden_bytes)
    rc, out = toy.h("redgate")
    assert rc == 0, out
    toy.code(T.IMPL)
    toy.git("add", "-A")
    toy.git("commit", "-qm", "triple")
    return toy


def VL_big(path: Path, n: int) -> None:
    """A text file of exactly n bytes (as tests/test_golden_size.py's `big`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = b"0123456789" * 9 + b"012345678\n"
    path.write_bytes(line * (n // 100) + b"9" * (n % 100))
    assert path.stat().st_size == n


def test_r5_1_oversized_golden_in_sweep_folder_refused(base, tmp_path):
    """RV-37.23: a small task's 1.65 MB golden file in `.light-harness/sweeps/` -> verify fails with #22's
    `Golden size:` line naming it."""
    toy = small_sweep_task(base, tmp_path / "t", 1_730_151)
    rc, out = toy.h("verify")
    assert rc == 1, f"verify passed a small task with a 1.65 MB golden in the sweep folder:\n{out}"
    assert f"Golden size: {GOLDEN_REL} is 1.65 MB (1,730,151 bytes)" in out, out


def test_r5_1_normal_golden_in_sweep_folder_passes(base, tmp_path):
    """RV-37.23: the same small task with a golden of exactly 200 KB in the sweep folder -> verify passes."""
    toy = small_sweep_task(base, tmp_path / "t", LIMIT)
    rc, out = toy.h("verify")
    assert rc == 0 and "Golden size" not in out, out


# --- 2: promote only in Build and Rework -------------------------------------------------------------
def test_r5_2_promote_refused_in_review(base, tmp_path):
    """RV-37.24: in Review, `probe promote` exits 1, says to promote before review or after a FAIL, and records
    nothing."""
    toy = PP.toy_at(base, tmp_path, "review")
    PP.add_regress(toy)
    trail = PP.subjects(toy)
    rc, out = toy.h("probe", "promote", PP.PID, "--test", PP.TEST_REL)
    assert rc == 1, out
    assert "Build or Rework" in out and "FAIL" in out, out
    assert PP.subjects(toy) == trail and not PP.entry(toy).get("promoted")


def test_r5_2_readme_says_promote_before_review():
    """RV-37.24: the README's and the review skill's promote paragraphs say a probe is promoted in Build or Rework
    (before review, or after a FAIL), not while the task is in Review."""
    for doc, lead in (("README.md", "- **Probes are promoted to tests.**"),
                      ("plugins/light-harness/skills/task-review/SKILL.md", "   **Saved probes.**")):
        line = next(l for l in (HERE.parent / doc).read_text(encoding="utf-8").splitlines() if l.startswith(lead))
        assert "Build or Rework" in line and "FAIL" in line, (doc, line)


# --- 3: suite records of a scoped red gate with sweeps ---------------------------------------------
def test_r5_3_scoped_red_gate_with_sweeps_records_targeted_then_sweep(base, tmp_path):
    """RV-37.25: a task with a sweep in its sweep folder, on a scoped red gate (#31): the red gate records a
    `targeted` suite run, then a `sweep` run."""
    toy = S.clone(base, "build", tmp_path / "t")
    S.redgate_with_sweep(toy)
    scopes = [r.get("scope") for r in toy.suite_records() if r.get("gate") == "redgate"]
    assert scopes == ["targeted", "sweep"], toy.suite_records()
