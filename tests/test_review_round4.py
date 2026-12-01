# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37, review round 4: regression tests for the reviewer's three Lows.

1 a sweep pass that writes no junit results can't be checked test by test: the red gate refuses it and names
  the reporter flags `test_cmd_files` needs.
2 the "stored pass without sweep results, task with sweeps -> miss" rule lives in one place, so `anchored_hit()`
  (what `verdict pass` reuses) and `verify` agree.
3 negative control for renames: a renamed file plus a newly added `BR-1 [sweep]` line is still refused.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lh_sweep as S  # noqa: E402
import lh_toy as T  # noqa: E402
import test_review_round2 as R2  # noqa: E402
import test_review_round3 as R3  # noqa: E402


@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


# --- 1: a sweep pass with no junit results ----------------------------------------------------------
def test_r4_1_redgate_refuses_sweep_pass_without_junit(base, tmp_path):
    """RV-37.20: `test_cmd_files` writes no junit report (the runner fails the sweep on the stubs, exit 1, but
    reports nothing) -> the red gate refuses and names the reporter flags (`junit_arg`, and node's
    `--test-reporter=junit` / `--test-reporter-destination`)."""
    toy = S.clone(base, "build", tmp_path / "t")
    S.write_sweep(toy)
    toy.extra_env["LHT_FILES_NO_JUNIT"] = "1"
    rc, out = toy.h("redgate")
    assert rc == 1, f"the red gate accepted a sweep pass with no junit results (exit {rc}):\n{out}"
    assert "junit_arg" in out and "--test-reporter=junit" in out and "--test-reporter-destination" in out, out
    assert S.trail_file(toy, "redgate.json") is None, "a refused red gate recorded redgate.json"


# --- 2: one rule for verify and the verdict --------------------------------------------------------
ANCHOR_OLD_ENTRY = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import harness as h
e = h.stored_reuse()
e.pop("sweep_results", None)
h.reuse_file().write_text(json.dumps(e), encoding="utf-8")
h.anchor_reuse(e["key"], e["results"], None)
print("ANCHORED", h.reuse_anchored(e))
print("VERDICT_HIT", h.anchored_hit() is not None)
"""


def test_r4_2_anchored_hit_agrees_with_verify(base, tmp_path):
    """RV-37.21: a stored pass written and anchored before sweep results were kept (no `sweep_results`) in a
    task with sweeps: verify won't reuse it, and neither does `anchored_hit()`, so `verdict pass` can't wave it
    through and then run the suite after the review."""
    toy = R3.shifty_green(base, tmp_path / "t")
    toy.ok("verify")
    rc, out = toy.run([sys.executable, "-c", ANCHOR_OLD_ENTRY, str(toy.scripts)], cwd=toy.task)
    assert rc == 0 and "ANCHORED True" in out, out
    assert "VERDICT_HIT False" in out, f"anchored_hit() reuses a pass that verify would run again:\n{out}"
    rc, out = toy.h("verify")
    assert rc == 0, out
    assert "cached" not in out.split("Green gate", 1)[-1].splitlines()[0], out


# --- 3: renames, negative control -----------------------------------------------------------------
def test_r4_3_renamed_file_with_new_tag_refused(base, tmp_path):
    """RV-37.22: the task renames tests/test_legacy.py (an earlier task's `BR-1 [sweep]` line in it) and adds
    a new `BR-1 [sweep]` test to it -> refused, naming the renamed file: following renames only forgives the
    old line. --allow-passing keeps the renamed file's earlier tests (new ids, passing on the stubs) out of it."""
    toy, task = R2.legacy_task(base, tmp_path)
    toy.git("mv", "tests/test_legacy.py", "tests/test_legacy_kept.py", cwd=task)
    p = task / "tests" / "test_legacy_kept.py"
    T.write(p, p.read_text(encoding="utf-8") + '\n\ndef test_next_sweep():\n    """AC-1 BR-1 [sweep]: new"""\n'
                                                '    from src.n import quad\n    assert quad(2) == 8\n')
    R2.commit(toy, "next tests", cwd=task)
    rc, out = S.h_task(toy, "next", "redgate", "--allow-passing", "renamed file: its earlier tests already pass")
    assert rc == 1, f"the red gate accepted a new [sweep] tag in a renamed file (exit {rc}):\n{out}"
    assert "tests/test_legacy_kept.py" in out and "[in-suite]" in out, out
