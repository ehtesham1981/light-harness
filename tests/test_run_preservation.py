# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""BR-7 [Preservation] sweeps for issues #16, #25, #30 (AC-4): a `test_cmd` without `{concurrency}`, run
with a free slot and finishing within `suite_timeout`, gives the same argv, gate outcomes, records and
messages as the base commit. Oracle: tests/golden/run_base.json, written once by tests/gen_run_golden.py
from the base-commit harness in tests/base_harness/ (see tests/run_scenarios.py for the generators).

Allowed differences, and only these: the per-run TEMP/TMP/TMPDIR in the suite's environment (BR-8), the
load fields of suite-run records (BR-12) and the leftover-files warning line (BR-10). The allowed changes
themselves are checked by the example tests of AC-5, AC-6 and AC-8. Issue #39, merged later, also changed a
fresh `verdict pass` (its `Suite and probes: fresh run` line and its suite record's `miss`); the gate sweep
undoes exactly those two before comparing (tests/test_verdict_reuse.py checks them). Issue #22 added the verdict
block's last line `Review round: N` (tests/test_review_rounds.py checks it); the gate sweep strips that line too.
Issue #31, also later, added the red-gate block's `- Mode: full suite` line; the sweep removes exactly that
line before comparing (tests/test_redgate_scoped.py checks it and the scoped mode).
Issue #37, later still, made a plain `verdict pass` on a cache miss refuse without running (the fresh run is
now opt-in, `--fresh`, with the base's `bypass` record) and made it refuse while a saved probe is neither promoted nor waived: the gate sweep
runs the current `verdict pass` cells with `--fresh` after a human waives the snapshot's probe
(run_scenarios.run_gate_case's `issue37`; tests/test_verdict_final.py and tests/test_probe_promote.py check
those changes).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lh_toy as T  # noqa: E402
import run_scenarios as RS  # noqa: E402
from lh_machine import machine_env  # noqa: E402

NEW_SCRIPTS = T.PLUGIN_SRC / "scripts"
GOLDEN = json.loads((HERE / "golden" / "run_base.json").read_text(encoding="utf-8"))


def _child_env(machine: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in T.DROP_ENV and not k.upper().startswith(T.DROP_PREFIXES)}
    env.update(machine_env(machine, slots=2))
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return env


def _first_diff(a: dict, b: dict) -> str:
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            return f"{k}: new {json.dumps(a.get(k), ensure_ascii=False)[:400]} != base {json.dumps(b.get(k), ensure_ascii=False)[:400]}"
    return "?"


def _without_issue39_changes(rec: dict) -> dict:
    """Undo the two changes issue #39 made to a fresh `verdict pass`, which postdate this golden file:
    the verdict block's `Suite and probes: fresh run` line, and the review-gate suite record's cache field,
    now `miss` where the base harness, which never reused a run for the verdict, wrote `bypass`. Also undoes
    issue #22's `Review round: N` line at the end of the verdict block."""
    blocks = dict(rec["blocks"])
    # Issue #22's `Review round: N` line comes last: strip it first, with the line break before it.
    blocks["verdict"] = re.sub(r" *\nReview round: \d+$", "", blocks["verdict"])
    # The line is appended as a Markdown line break: two spaces end the line before it.
    blocks["verdict"] = re.sub(r" *\nSuite and probes: fresh run$", "", blocks["verdict"])
    suite = [dict(e, cache="bypass") if e.get("gate") == "review" and e.get("cache") == "miss" else e
             for e in rec["suite"]]
    return dict(rec, blocks=blocks, suite=suite)


def _without_issue31_changes(rec: dict) -> dict:
    """Undo the one change issue #31 made to a red gate without `test_cmd_files`, which postdates this golden
    file: the red-gate block's `- Mode: full suite` line, right after its first line."""
    blocks = dict(rec["blocks"])
    if isinstance(blocks.get("redgate"), str):
        blocks["redgate"] = blocks["redgate"].replace("\n- Mode: full suite\n", "\n", 1)
    return dict(rec, blocks=blocks)


def _without_issue58_diagnostic(rec: dict) -> dict:
    """Remove the explicit cache-miss reason added after the base preservation snapshot."""
    strip_reason = lambda text: re.sub(r"(?m)^Verification reuse: [^\n]*\n", "", text)
    blocks = {k: strip_reason(v)
              if isinstance(v, str) else v for k, v in rec["blocks"].items()}
    out = strip_reason(rec["out"])
    return dict(rec, out=out, blocks=blocks)


def test_br7_gates_regression(tmp_path, tmp_path_factory):
    base = tmp_path_factory.getbasetemp()
    snaps = T.chain(base, "new")
    cases = [("redgate", "fail"), ("verify", "collection error"), ("verdict pass", "pass")]
    for i, (gate, outcome) in enumerate(cases):
        case = RS.run_gate_case(snaps, gate, outcome, tmp_path / f"g{i}", base, issue37=True)
        actual = RS.comparable_gate(case)
        expected = RS.comparable_gate(GOLDEN["gates"][f"{gate} | {outcome}"])
        if gate == "verdict pass":
            actual = _without_issue39_changes(actual)
        actual = _without_issue58_diagnostic(_without_issue31_changes(actual))
        assert actual == expected, _first_diff(actual, expected)
