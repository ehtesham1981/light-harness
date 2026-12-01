# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37 rule 4: review is the final stage. `verdict pass` on an unchanged tree reuses the anchored verify
(no suite run); on a changed tree it now REFUSES (`PASS refused`, re-run verify and review again) instead of
running the suite after the reviewer; `verdict pass --fresh` still runs and can pass.

Acceptance item covered: "`verdict pass` on an unchanged tree runs no suite." Built on tests/verdict_lab.py
(its toy suite counts its own runs; probes count theirs). The lab has no saved probe, so rule 3's check
doesn't apply.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import verdict_lab as VL  # noqa: E402
from verdict_lab import IMPL2  # noqa: E402


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VL.Lab:
    gitconfig = tmp_path_factory.getbasetemp() / "lh37v.gitconfig"
    root = tmp_path_factory.mktemp("lh37vtpl") / "lab"
    return VL.build_template(root, tmp_path_factory.getbasetemp(), gitconfig)


@pytest.fixture
def lab(template, tmp_path) -> VL.Lab:
    lab = template.clone(tmp_path / "lab")
    lab.counter.write_text("", encoding="utf-8")
    lab.probe_counter.write_text("", encoding="utf-8")
    return lab


def review_ready(lab: VL.Lab) -> None:
    """verify (a real run, stored and anchored) -> set-status Review -> the reviewer's §11 edits."""
    rc, out, ran = lab.verify()
    assert rc == 0 and ran == 1, f"setup verify (exit {rc}, ran {ran}):\n{out}"
    lab.ok("set-status", "Review")
    lab.resolve_review()


def test_rule4_unchanged_tree_runs_no_suite(lab):
    """Rule 4 / acceptance: `verdict pass` on an unchanged tree runs no suite and no probe (counters unchanged);
    the only `suite` event it adds is a cache hit with duration 0. (Already true since 2.1.0; must stay.)"""
    review_ready(lab)
    r = lab.verdict("pass")
    assert r["rc"] == 0, r["out"]
    assert (r["runs"], r["probe_runs"]) == (0, 0), r["out"]
    assert [(s.get("cache"), s.get("duration_s")) for s in r["suites"]] in ([], [("hit", 0)]), r["suites"]
    assert lab.stage() == "Done"


def test_rule4_changed_tree_refuses_without_running(lab):
    """Rule 4, with issue #22 BR-13: the tree changed after review started -> `verdict pass` exits 1 with
    `PASS refused`, runs no suite (counter unchanged, no fresh suite event); status stays Review and no verdict
    is recorded. #22's tree check comes first and names the changed file (a change to the work during Review
    goes back to Rework); rule 4's own refusal shows on a key change outside the tree (the tests below)."""
    review_ready(lab)
    trail = lab.trail_subjects()
    lab.code(IMPL2)
    r = lab.verdict("pass")
    assert r["rc"] == 1, r["out"]
    assert "PASS refused" in r["out"], r["out"]
    assert "tracked files changed since Review began: src/t.py" in r["out"], r["out"]
    assert r["runs"] == 0 and r["probe_runs"] == 0, f"verdict pass ran the suite {r['runs']}x:\n{r['out']}"
    assert not [s for s in r["suites"] if s.get("cache") != "hit"], r["suites"]
    assert lab.stage() == "Review"
    assert not [s for s in lab.trail_subjects()[len(trail):] if s.startswith("harness: verdict")]


def test_rule4_unanchored_refuses_without_running(lab):
    """Rule 4: no stored verify pass at all (cache dropped) -> `verdict pass` refuses and runs nothing."""
    review_ready(lab)
    lab.cache.unlink()
    r = lab.verdict("pass")
    assert r["rc"] == 1 and "PASS refused" in r["out"], r["out"]
    assert r["runs"] == 0, r["out"]
    assert lab.stage() == "Review"


def key_changed_in_review(lab) -> None:
    """A reuse-key change during Review that isn't a change to the work (issue #22 refuses those): the reviewer
    saves a probe, and a human waives it (rule 3 refuses an unkept probe)."""
    lab.probe_add("RV-2", note="reviewer")
    lab.human_ok("probe", "waive", "RV-2.1", "--reason", "rule 4 test: not kept")


def test_rule4_fresh_after_key_change_runs_and_passes(lab):
    """Rule 4: `verdict pass --fresh` after the key changed (a probe saved in Review, waived) still runs the suite
    (once) and passes."""
    review_ready(lab)
    key_changed_in_review(lab)
    r = lab.verdict("pass", "--fresh")
    assert r["rc"] == 0, r["out"]
    assert r["runs"] == 1, r["out"]
    assert lab.stage() == "Done"


def test_rule4_reverify_then_pass(lab):
    """Rule 4: after the refusal (the key changed in Review: a probe saved, waived), re-running verify (a real
    run under the new key) lets `verdict pass` reuse it."""
    review_ready(lab)
    key_changed_in_review(lab)
    r = lab.verdict("pass")
    assert r["rc"] == 1 and "light-harness verify" in r["out"] and r["runs"] == 0, r["out"]
    rc, out, ran = lab.verify()
    assert rc == 0 and ran == 1, out
    r = lab.verdict("pass")
    assert r["rc"] == 0 and r["runs"] == 0, r["out"]


def test_rule4_nontree_key_change_refuses_without_running(lab):
    """Rule 4: a reuse-key part other than the tree changes after the anchored verify (the reviewer saves a
    probe) -> `verdict pass` refuses (`PASS refused`) and runs neither the suite nor the probes."""
    review_ready(lab)
    lab.probe_add("RV-2", note="reviewer")
    r = lab.verdict("pass")
    assert r["rc"] == 1 and "PASS refused" in r["out"], r["out"]
    assert (r["runs"], r["probe_runs"]) == (0, 0), r["out"]
    assert lab.stage() == "Review"


def test_rule4_unchanged_tree_with_sweep_and_probe_runs_nothing(tmp_path_factory, tmp_path):
    """Rule 4 / acceptance, with rules 1 and 3: on the sweep toy with a saved probe (waived by a human) ->
    verify -> Review -> AC-1 ticked -> verify -> `verdict pass` on the unchanged tree: exit 0, the sweep and
    probe counters unchanged, no `suite` event but a cache hit, none with scope "sweep"."""
    import lh_sweep as S
    import lh_toy as T
    toy = S.green(tmp_path_factory.getbasetemp(), tmp_path / "t")
    S.add_issue_and_probe(toy)
    rc, out = toy.human("probe", "waive", "RV-1.1", "--reason", "covered by test_t", "--name", "Human Approver")
    assert rc == 0, out
    T.edit(toy.contract, "| RV-1 | Low | Open", "| RV-1 | Low | Resolved")
    toy.ok("verify")
    toy.ok("set-status", "Review")
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("verify")
    sweeps, probes, n = S.sweep_runs(toy), S.probe_runs(toy), len(toy.suite_records())
    out = toy.ok("verdict", "pass")
    assert toy.status() == "Done", out
    assert (S.sweep_runs(toy), S.probe_runs(toy)) == (sweeps, probes), out
    new = toy.suite_records()[n:]
    assert all(e.get("cache") == "hit" and e.get("duration_s") == 0 for e in new), new
    assert not [e for e in new if e.get("scope") == "sweep"], new
