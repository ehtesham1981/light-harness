# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""AC-11 / BR-14 [Preservation] (issue #22): for `standard` contracts, `check plan` gives the same problems and
hints as at the base commit, apart from BR-14's allowed change (BR-12's new Fail-safe finding, EX-9).

Oracle: `check_plan(text)` and `rule_hints(text)` of tests/base_22/harness.py (base 68cfe63, exported with
`light-harness baseline`, see tests/base_22/README.md), run over every contract of the space in ONE child
process with tests/base_22 first on `sys.path`; the child refuses to run unless `harness` came from there
(R-11). The new side runs in-process. The space is tests/plan_contracts.py's full cross product.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
BASE = HERE / "base_22"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import harness  # noqa: E402
import plan_contracts as P  # noqa: E402

CHILD = r"""
import json, sys
from pathlib import Path
base, spec = Path(sys.argv[1]).resolve(), sys.argv[2]
sys.path.insert(0, str(base))
import harness
if Path(harness.__file__).resolve().parent != base:
    sys.exit(f"harness was loaded from {harness.__file__}, not {base}; refusing to compare")
with open(spec, encoding="utf-8") as f:
    texts = json.load(f)
out = [[harness.check_plan(t), harness.rule_hints(t)] for t in texts]
with open(spec + ".out", "w", encoding="utf-8") as f:
    json.dump({"harness": str(Path(harness.__file__).resolve()), "results": out}, f, ensure_ascii=False)
"""


def base_outcomes(texts: list, tmp: Path) -> list:
    spec = tmp / "br14-texts.json"
    spec.write_text(json.dumps(texts, ensure_ascii=False), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("HARNESS_ROOT", "PYTHONPATH")}
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-c", CHILD, str(BASE), str(spec)], cwd=str(tmp), env=env,
                       capture_output=True, timeout=300)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    got = json.loads(Path(str(spec) + ".out").read_text(encoding="utf-8"))
    assert Path(got["harness"]).parent == BASE.resolve(), got["harness"]
    return got["results"]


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


@pytest.mark.parametrize("old, new, expected", [
    ("Fallback: reject an unsupported input", "Fallback: <describe>", "fallback"),
    ("Stage: Review", "Stage: Done", "Stage: Build or Review"),
    ("Budget (seconds): 5", "Budget (seconds): 0", "positive"),
])
def test_issue60_planning_requires_approved_sweep_fields(monkeypatch, old, new, expected):
    monkeypatch.setattr(harness, "approval_state", lambda text: (False, "unapproved", None))
    entry = ("- BR-2 [sweep]\n"
             "  - Generator: range(8) and unsupported strings\n"
             "  - Supported inputs: integers 0 through 7\n"
             "  - Fallback: reject an unsupported input\n"
             "  - Oracle: base behavior\n"
             "  - Stage: Review\n"
             "  - Budget (seconds): 5")
    text = P.build("", "", P.invariant(), harness._SWEEP_POLICY + "\n" + entry, "none")
    assert harness.sweep_plan_problems(text) == []
    problems = harness.sweep_plan_problems(text.replace(old, new))
    assert len(problems) == 1 and expected in problems[0], problems


def test_issue60_old_form_sweep_keeps_its_obligation_after_approval(monkeypatch):
    text = P.build("", "", P.invariant(), P.sweep(), "none")
    monkeypatch.setattr(harness, "approval_state", lambda text: (False, "unapproved", None))
    assert "budget (seconds)" in harness.sweep_plan_problems(text)[0]
    monkeypatch.setattr(harness, "approval_state", lambda text: (True, "legacy approval", 0))
    assert harness.sweep_plan_problems(text) == []
    assert harness.missing_sweeps(text, "") == ["BR-2"]


def test_issue60_a_rule_mentioned_in_another_sweep_is_not_opted_in():
    entry = ("- BR-2 [sweep] compare behavior with BR-3\n"
             "  - Generator: range(8) and unsupported strings\n"
             "  - Supported inputs: integers 0 through 7\n"
             "  - Fallback: reject an unsupported input\n"
             "  - Oracle: base behavior\n"
             "  - Stage: Review\n"
             "  - Budget (seconds): 5")
    text = P.build("", "", P.invariant() + P.preservation(br="BR-3"), harness._SWEEP_POLICY + "\n" + entry, "none")
    assert harness.sweep_plan_problems(text) == []
    assert harness.missing_sweeps(text, "BR-2 [sweep]") == []
    assert harness._staged_sweeps(text.replace(harness._SWEEP_POLICY, "")) == {}


def test_issue60_in_suite_sweeps_need_their_own_tracked_tag():
    strategy = (harness._SWEEP_POLICY + "\n" + P.sweep() + P.sweep(br="BR-3")).replace("[sweep]", "[sweep] [in-suite]")
    text = P.build("", "", P.invariant() + P.preservation(br="BR-3"), strategy, "none")
    first = '"""BR-2 [sweep]: compare with BR-3"""'
    second = '\n"""BR-3 [sweep]"""'
    assert harness.sweep_plan_problems(text) == []
    assert harness.missing_sweeps(text, first, tracked_text=first) == ["BR-3"]
    assert harness.missing_sweeps(text, first + second, tracked_text=first) == ["BR-3"]
    assert harness.missing_sweeps(text, first + second, tracked_text=first + second) == []


def test_issue60_in_suite_evidence_requires_a_passing_result_for_the_tagged_test(monkeypatch):
    monkeypatch.setattr(harness, "LAST_FILES", {})
    strategy = (harness._SWEEP_POLICY + "\n" + P.sweep()).replace("[sweep]", "[sweep] [in-suite]")
    text = P.build("", "", P.invariant(), strategy, "none")
    files = {"tests/test_shapes.py": 'def test_shape():\n    """BR-2 [sweep]"""\n    assert True\n'}
    assert harness._in_suite_result_problems(text, files, {}) == [
        "BR-2: test_shape did not report a passing suite result"]
    assert harness._in_suite_result_problems(text, files, {"tests.test_shapes::test_shape": "skipped"}) == [
        "BR-2: test_shape did not report a passing suite result"]
    assert harness._in_suite_result_problems(text, files, {"tests.test_shapes::test_shape": "passed"}) == []
    module_only = {"tests/test_shapes.py": '"""BR-2 [sweep]"""\n\ndef test_shape():\n    assert True\n'}
    assert harness._in_suite_result_problems(text, module_only, {"tests.test_shapes::test_shape": "passed"}) == [
        "BR-2: [in-suite] has no tagged test in the suite results"]


def test_issue60_in_suite_javascript_evidence_requires_the_exact_title(monkeypatch):
    monkeypatch.setattr(harness, "LAST_FILES", {})
    strategy = (harness._SWEEP_POLICY + "\n" + P.sweep()).replace("[sweep]", "[sweep] [in-suite]")
    text = P.build("", "", P.invariant(), strategy, "none")
    files = {"tests/current.js": "export const helper = true;\n",
             "tests/current.test.js":
             "test('BR-2 [sweep]: empty', () => {});\n"
             "test('BR-2 [sweep]: empty structure', () => {});\n"}
    assert harness._in_suite_result_problems(text, files, {
        "tests.current.test.js::BR-2 [sweep]: empty structure": "passed"}) == [
            "BR-2: BR-2 [sweep]: empty did not report a passing suite result"]
    monkeypatch.setitem(harness.LAST_FILES,
                        "tests.current.test.js::BR-2 [sweep]: empty structure", "tests/current.test.js")
    assert harness._in_suite_result_problems(text, files, {
        "tests.current.test.js::BR-2 [sweep]: empty structure": "passed"}) == [
            "BR-2: BR-2 [sweep]: empty did not report a passing suite result"]
    monkeypatch.setitem(harness.LAST_FILES,
                        "tests.current.test.js::BR-2 [sweep]: empty structure", "legacy/tests/current.test.js")
    assert harness._in_suite_result_problems(text, files, {
        "tests.current.test.js::BR-2 [sweep]: empty structure": "passed"}) == [
            "BR-2: BR-2 [sweep]: empty did not report a passing suite result",
            "BR-2: BR-2 [sweep]: empty structure did not report a passing suite result"]
    assert harness._in_suite_result_problems(text, files, {
        "tests.earlier.test.js::BR-2 [sweep]: empty": "passed"}) == [
            "BR-2: BR-2 [sweep]: empty did not report a passing suite result",
            "BR-2: BR-2 [sweep]: empty structure did not report a passing suite result"]
    assert harness._in_suite_result_problems(text, files, {
        "tests.current.js::BR-2 [sweep]: empty": "passed"}) == [
            "BR-2: BR-2 [sweep]: empty did not report a passing suite result",
            "BR-2: BR-2 [sweep]: empty structure did not report a passing suite result"]
    assert harness._in_suite_result_problems(text, files, {
        "tests/current.js::BR-2 [sweep]: empty": "passed"}) == [
            "BR-2: BR-2 [sweep]: empty did not report a passing suite result",
            "BR-2: BR-2 [sweep]: empty structure did not report a passing suite result"]


def test_issue60_in_suite_python_class_result_keeps_its_module(monkeypatch):
    strategy = (harness._SWEEP_POLICY + "\n" + P.sweep()).replace("[sweep]", "[sweep] [in-suite]")
    text = P.build("", "", P.invariant(), strategy, "none")
    files = {"tests/test_shapes.py":
             'class TestShapes:\n    def test_sweep(self):\n        """BR-2 [sweep]"""\n        assert True\n'
             'class TestOther:\n    def test_sweep(self):\n        """BR-2 [sweep]"""\n        assert True\n'}
    monkeypatch.setattr(harness, "LAST_FILES", {})
    result = {"tests.test_shapes.TestShapes::test_sweep": "passed"}
    assert harness._in_suite_result_problems(text, files, result) == [
        "BR-2: test_sweep did not report a passing suite result"]
    result["tests.test_shapes.TestOther::test_sweep"] = "passed"
    assert harness._in_suite_result_problems(text, files, result) == []
    opaque = {"::test_sweep": "passed"}
    assert harness._in_suite_result_problems(text, files, opaque) == [
        "BR-2: test_sweep did not report a passing suite result",
        "BR-2: test_sweep did not report a passing suite result"]
    monkeypatch.setitem(harness.LAST_FILES, "::test_sweep", "C:/work/tests/test_shapes.py")
    assert harness._in_suite_result_problems(text, files, opaque) == [
        "BR-2: test_sweep did not report a passing suite result",
        "BR-2: test_sweep did not report a passing suite result"]
