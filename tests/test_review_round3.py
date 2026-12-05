# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37, review round 3: regression tests for the reviewer's findings.

1 (Medium) the sweep channel keeps per-test checks: the red gate records `sweep_tests`; verify refuses a recorded
  sweep test that is skipped, failed or no longer runs, on a real run and on the cache-hit path (the stored
  pass keeps the sweep results in their own field); sweep ids still stay out of `tests`, `existing` and
  baseline.json.
2 the "tags this task added" diff follows renames; the README says what a merge of a newer main does to it.
3 docs/sweeps.md lists, for each sweep moved out of the default run, the fast tests that keep it covered.
4 the Contributing section says task sweeps never carry `@pytest.mark.sweep`.
5 the CI sweeps job runs on Python 3.9 and 3.12.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ROOT = HERE.parent

import lh_sweep as S  # noqa: E402
import lh_toy as T  # noqa: E402
import test_review_round2 as R2  # noqa: E402

@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


SWEEP_ID = "light-harness.sweeps.test_br1_sweep::test_br1_sweep"
MORE_ID = "light-harness.sweeps.test_br1_sweep::test_br1_sweep_more"

# a sweep whose tests skip (LHT_SWEEP_SKIP) or whose second test disappears (LHT_SWEEP_GONE) at run time
SHIFTY = '''import os


class Skipped(Exception):
    pass


def test_br1_sweep():
    """BR-1 [sweep]: triple(x) == 3 * x for every x in 0..49 (generator: range(50); oracle: 3 * x)"""
    if os.environ.get("LHT_SWEEP_SKIP"):
        raise Skipped("a symbol is missing")
    from src.t import triple
    for x in range(50):
        assert triple(x) == 3 * x


if not os.environ.get("LHT_SWEEP_GONE"):
    def test_br1_sweep_more():
        """BR-1 [sweep]: a second slice"""
        from src.t import triple
        for x in range(50, 60):
            assert triple(x) == 3 * x
'''


def shifty_green(base: Path, dest: Path) -> T.Toy:
    toy = S.clone(base, "build", dest)
    S.write_sweep(toy, text=SHIFTY)
    rc, out = toy.h("redgate")
    assert rc == 0, out
    toy.code(T.IMPL)
    toy.git("add", "-A")
    toy.git("commit", "-qm", "triple")
    return toy


def failed_lines(out: str) -> list:
    return [l for l in out.splitlines() if l.lstrip().startswith("- ✗")]


# --- 1: per-test checks on the sweep channel --------------------------------------------------------
def test_r3_1_redgate_records_sweep_tests_apart(base, tmp_path):
    """RV-37.16: redgate.json lists the sweep's tests in `sweep_tests`, and never in `tests` or `existing`."""
    toy = S.clone(base, "build", tmp_path / "t")
    S.write_sweep(toy, text=SHIFTY)
    rc, out = toy.h("redgate")
    assert rc == 0, out
    meta = json.loads(S.trail_file(toy, "redgate.json"))
    assert meta.get("sweep_tests") == sorted([SWEEP_ID, MORE_ID]), meta
    assert not [n for n in meta["tests"] + meta["existing"] if "sweeps" in n], meta


@pytest.mark.parametrize("case", ["skipped", "gone"])
def test_r3_1_verify_refuses_skipped_or_missing_sweep_test(base, tmp_path, case):
    """RV-37.16: a locked sweep test that skips at run time, or no longer runs, fails verify with the suite's
    refusal texts, though the sweep pass exits 0."""
    toy = shifty_green(base, tmp_path / "t")
    toy.extra_env["LHT_SWEEP_SKIP" if case == "skipped" else "LHT_SWEEP_GONE"] = "1"
    rc, out = toy.h("verify")
    assert rc == 1, f"verify passed with a {case} sweep test:\n{out}"
    want = f"red-gate test is skipped: {SWEEP_ID}" if case == "skipped" else f"red-gate test no longer runs: {MORE_ID}"
    assert any(want in l for l in failed_lines(out)), out
    assert "Task sweeps: all" not in out, out


@pytest.mark.parametrize("case", ["skipped", "gone"])
def test_r3_1_cache_hit_checks_sweep_tests(base, tmp_path, case):
    """RV-37.16: the stored pass keeps the sweep results in their own field; a reused pass whose stored sweep
    results show a skipped or missing sweep test fails verify too."""
    toy = shifty_green(base, tmp_path / "t")
    toy.ok("verify")
    before = len(toy.suite_records())
    entry = json.loads(toy.cache.read_text(encoding="utf-8"))
    assert not [n for n in entry["results"] if "sweeps" in n], entry["results"]
    assert set(entry.get("sweep_results") or {}) == {SWEEP_ID, MORE_ID}, entry
    if case == "skipped":
        entry["sweep_results"][SWEEP_ID] = "skipped"
    else:
        del entry["sweep_results"][MORE_ID]
    toy.cache.write_text(json.dumps(entry), encoding="utf-8")
    rc, out = toy.h("verify")
    assert rc == 0, f"the invalid cached sweep evidence should cause a fresh passing run:\n{out}"
    assert "Verification reuse: missing sweep evidence" in out, out
    assert "cached" not in out, out
    assert len(toy.suite_records()) > before, "verify reused the pass with invalid sweep evidence"
    repaired = json.loads(toy.cache.read_text(encoding="utf-8"))
    assert set(repaired.get("sweep_results") or {}) == {SWEEP_ID, MORE_ID}, repaired


def test_r3_1_entry_without_sweep_results_runs_again(base, tmp_path):
    """RV-37.16: a stored pass without the sweep field (written before it existed) isn't reused for a task with
    sweeps: verify runs the sweep again and passes."""
    toy = shifty_green(base, tmp_path / "t")
    toy.ok("verify")
    entry = json.loads(toy.cache.read_text(encoding="utf-8"))
    entry.pop("sweep_results", None)
    toy.cache.write_text(json.dumps(entry), encoding="utf-8")
    rc, out = toy.h("verify")
    assert rc == 0, out
    assert "cached" not in out.split("Green gate", 1)[-1].splitlines()[0], out


# --- 2: renames -------------------------------------------------------------------------------------
def test_r3_2_renamed_file_with_old_tag_accepted(base, tmp_path):
    """RV-37.17: the task renames tests/test_legacy.py (an earlier task's `BR-1 [sweep]` line in it) and adds an
    untagged AC-1 test to it -> the red gate passes: the rename is followed, the old tag isn't "added".
    The rename gives the file's earlier tests new ids, which pass on the stubs; that is the ordinary vacuous-pass
    check, so the red gate runs with --allow-passing and only the tag check decides."""
    toy, task = R2.legacy_task(base, tmp_path)
    toy.git("mv", "tests/test_legacy.py", "tests/test_legacy_kept.py", cwd=task)
    p = task / "tests" / "test_legacy_kept.py"
    T.write(p, p.read_text(encoding="utf-8") + '\n\ndef test_next():\n    """AC-1"""\n'
                                                '    from src.n import quad\n    assert quad(2) == 8\n')
    R2.commit(toy, "next tests", cwd=task)
    rc, out = S.h_task(toy, "next", "redgate", "--allow-passing", "renamed file: its earlier tests already pass")
    assert rc == 0, f"the red gate counted a renamed file's old [sweep] tag as added (exit {rc}):\n{out}"
    assert "[sweep]" not in out, out


def test_r3_2_readme_says_what_a_merge_does():
    """RV-37.17: the README says that after merging or rebasing onto a newer main, tags from upstream count as
    added, and what to do."""
    para = next(l for l in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
                if l.startswith("- **Sweeps are task evidence"))
    assert "rename" in para and re.search(r"merg|rebas", para), para


# --- 3: coverage of the moved sweeps ----------------------------------------------------------------
MOVED = ["test_ac1_br1_sweep_matches_base", "test_ac2_br2_sweep_fail_closed", "test_ac4_br4_sweep_fast_path_is_safe",
         "test_br3_sweep_every_key_part_change_forces_run", "test_br11_reuse_key_sweep",
         "test_br6_sweep_verdict_reuse_iff_key_unchanged", "test_rv26_deep_tree_never_crashes_cleanup_sweep",
         "test_br14_otherwise_sweep", "test_br7_run_tests_sweep", "test_br7_sweep_fresh_verdict_matches_base"]


def test_r3_3_docs_list_fast_coverage():
    """RV-37.18: docs/sweeps.md has a row per moved sweep naming at least one fast default test, and every test it
    names as fast exists and isn't marked `sweep`."""
    doc = ROOT / "docs" / "sweeps.md"
    assert doc.exists(), "no docs/sweeps.md"
    rows = [l for l in doc.read_text(encoding="utf-8").splitlines() if l.startswith("|")]
    src = {p.name: p.read_text(encoding="utf-8") for p in HERE.glob("test_*.py")}
    for name in MOVED:
        row = next((r for r in rows if f"`{name}`" in r), None)
        assert row, f"no row for {name}"
        fast = [t for t in re.findall(r"`(?:\w+\.py::)?(test_\w+)", row.split("|")[-2]) if t != name]
        assert fast, row
        for t in fast:
            hits = [f for f, s in src.items() if re.search(rf"^def {t}\(", s, re.M)]
            assert hits, f"{t} (listed for {name}) isn't defined"
            s = src[hits[0]]
            before = s[:s.index(f"def {t}(")].rstrip().splitlines()[-3:]
            assert not any("mark.sweep" in l for l in before), f"{t} is itself marked sweep"


# --- 4, 5: Contributing and CI ----------------------------------------------------------------------
def test_r3_4_contributing_task_sweeps_unmarked():
    """RV-37.19: Contributing says task sweeps in .light-harness/sweeps/ never carry `@pytest.mark.sweep`."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    sec = text.split("## Contributing", 1)[1].split("\n## ", 1)[0]
    assert any(".light-harness/sweeps" in l and "pytest.mark.sweep" in l for l in sec.splitlines()), sec


def test_r3_5_ci_sweeps_on_both_pythons():
    """RV-37.20: the CI sweeps job runs on Python 3.9 and 3.12."""
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = ci.split("\n  sweeps:", 1)[1].split("\n  validate:", 1)[0]
    assert '"3.9"' in job and '"3.12"' in job and "-m sweep" in job, job
