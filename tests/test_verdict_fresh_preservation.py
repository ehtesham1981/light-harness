# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""AC-3 / BR-7 (issue #39): with `--fresh`, `verdict pass` behaves exactly as `verdict pass` did at the base
commit. The oracle is tests/golden/verdict_fresh_base.json, written once by tests/gen_verdict_golden.py from the
base-commit harness.py on the cells of tests/verdict_scenarios.py. This test never reads .light-harness-base/.

Allowed changes (BR-7, Q-10): the §11.4 line `Suite and probes: fresh run`, and the BR-8 anchor commit
(`harness: verify-pass …`) when the passing run's digest is new. Both are taken out of the current side before
comparing; the anchor commits are checked on their own: exactly one in a passing cell whose tree changed, none in
a passing cell with an unchanged tree (the Review verify already anchored the same digest), none in a failing cell.

Issue #37 (rule 3): `verdict pass` now refuses while a saved probe is neither promoted to a regression test nor
waived. In the cells with a probe, a human waives it (`probe waive RV-1.1`) after the cell is prepared and before
`verdict pass --fresh`; the waiver is outside the reuse key and the observed trail subjects (they start at the
verdict), so it changes nothing else that is compared. (Rule 4 doesn't touch these cells: they all run `--fresh`.)

Issue #22 changed two things on purpose, so they are taken out too: the verdict block's last line `Review round:
N` is stripped (tests/test_review_rounds.py checks it), and the `tree=changed` cells, whose src/t.py is edited
after Review began, are now refused by BR-13 before any run instead of compared with the golden file: exit 1, the
refusal naming src/t.py, status Review, no suite or probe run, no verdict block or commit
(tests/test_review_guard.py checks the rule itself).
"""
from __future__ import annotations

import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import verdict_lab as VL  # noqa: E402
import verdict_scenarios as VS  # noqa: E402

GOLDEN = HERE / "golden" / "verdict_fresh_base.json"
FRESH_LINE = "Suite and probes: fresh run"
ROUND_LINE = re.compile(r"Review round: \d+")
ANCHOR_PREFIX = "harness: verify-pass"
BR13_REFUSAL = ("✗ PASS refused: tracked files changed since Review began: src/t.py. A reviewer or sweeper must not "
                "change the work: restore them, or record FAIL so the implementer handles them in Rework.")
WORKERS = max(2, min(6, (os.cpu_count() or 2)))


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VL.Lab:
    base = tmp_path_factory.getbasetemp()
    return VL.build_template(tmp_path_factory.mktemp("lh39br7") / "lab", base, base / "lh39.gitconfig")


def _run(template: VL.Lab, dest: Path, cell: dict) -> dict:
    lab = VS.prepare(template, dest, cell)
    if cell["probes"] != "none":  # issue #37 rule 3: an unkept probe refuses PASS (see the module docstring)
        lab.human_ok("probe", "waive", "RV-1.1", "--reason", "issue #37: not kept")
    obs = VS.observe(lab, ("--fresh",))
    VL.rmtree(lab.root)
    return obs


def strip_allowed(obs: dict) -> tuple[dict, int]:
    """(the observation without BR-7's allowed changes and issue #22's `Review round: N` line, how many
    verify-pass anchor commits it had)."""
    obs = dict(obs)
    obs["verdict_block"] = "\n".join(l for l in obs["verdict_block"].split("\n")
                                     if l != FRESH_LINE and not ROUND_LINE.fullmatch(l))
    anchors = [s for s in obs["new_subjects"] if s.startswith(ANCHOR_PREFIX)]
    obs["new_subjects"] = [s for s in obs["new_subjects"] if not s.startswith(ANCHOR_PREFIX)]
    return obs, len(anchors)


SUITE_OUTPUT = re.compile(r"^```\n.*?^```$", re.M | re.S)


def without_suite_output(block: str) -> str:
    """The §10.4 block with the fenced test-runner output replaced by a placeholder. That output is pytest's own
    (separator widths follow the terminal, the short summary differs between pytest versions), so it differs
    between the machine that wrote the golden file and the one running the test; the harness's own lines around
    it are still compared."""
    return SUITE_OUTPUT.sub("<suite output>", block)


@pytest.mark.sweep  # slow: runs with `pytest -m sweep` (README, Contributing)
def test_br7_sweep_fresh_verdict_matches_base(template, tmp_path):
    """AC-3 BR-7 [sweep] BR-2 BR-5: 2 trees x 2 suite outcomes x 3 probe states = 12 cells; per cell the current
    `verdict pass --fresh` matches the base commit's `verdict pass` in suite runs, probe runs, exit code,
    status, refusal message, the normalised §10.4 and §11.4 blocks, the status-log entry, the new audit-trail
    subjects, baseline.json and the suite events (gate, cache, result), apart from the allowed changes; the
    BR-8 anchor commits are exactly one per passing cell with a changed tree and none elsewhere."""
    br7_check(template, tmp_path, VS.cells())


def test_br7_sample_fresh_verdict_matches_base(template, tmp_path):
    """AC-3 BR-7 BR-2 BR-5: the fast regression cases kept in the default suite: two of the twelve cells (an
    unchanged tree whose suite and probe pass, and one whose suite fails) match the base commit's `verdict pass`
    as in the sweep. The changed-tree cells are issue #22's BR-13 refusal, which tests/test_review_guard.py
    covers. The full sweep runs with `pytest -m sweep`."""
    br7_check(template, tmp_path, [{"tree": "unchanged", "suite": "pass", "probes": "passing"},
                                   {"tree": "unchanged", "suite": "fail", "probes": "none"}])


def br7_check(template, tmp_path, cells):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["cells"]
    assert sorted(golden) == sorted(VS.name(c) for c in VS.cells()) and len(VS.cells()) == 12
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = [ex.submit(_run, template, tmp_path / f"cell{i}", c) for i, c in enumerate(cells)]
        observed = [f.result() for f in futures]

    bad = []
    for cell, obs in zip(cells, observed):
        name = VS.name(cell)
        want = golden[name]
        got, anchors = strip_allowed(obs)
        if cell["tree"] == "changed":   # issue #22 BR-13: refused before any run
            refused = {"exit": 1, "suite_runs": 0, "probe_runs": 0, "status": "Review", "refusal": [BR13_REFUSAL],
                       "verdict_block": "_Pending._", "new_subjects": [], "suite_events": []}
            for k, v in refused.items():
                if got.get(k) != v:
                    bad.append(f"{name}: {k}: got {got.get(k)!r}, expected the BR-13 refusal's {v!r}")
            if anchors:
                bad.append(f"{name}: {anchors} verify-pass anchor commits, expected 0")
            continue
        for k in want:
            if k == "verify_block":
                if without_suite_output(got.get(k) or "") != without_suite_output(want[k]):
                    bad.append(f"{name}: {k}: got {got.get(k)!r}, base {want[k]!r}")
                continue
            if got.get(k) != want[k]:
                bad.append(f"{name}: {k}: got {got.get(k)!r}, base {want[k]!r}")
        want_anchors = 1 if (want["exit"] == 0 and cell["tree"] == "changed") else 0
        if anchors != want_anchors:
            bad.append(f"{name}: {anchors} verify-pass anchor commits, expected {want_anchors}")
    differ = sorted({b.split(":", 1)[0] for b in bad})
    summary = f"{len(differ)} of {len(cells)} cells differ ({len(bad)} differences)"
    print(summary)
    assert not bad, summary + ":\n  " + "\n  ".join(bad[:10])
