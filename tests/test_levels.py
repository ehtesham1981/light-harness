# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #22, Part 1: task levels and the small-task plan gate. AC-1 (BR-1, EX-1), AC-3 (BR-3, BR-4; EX-2..EX-6)
and AC-9 (BR-12, EX-9).

The plan-gate functions run in-process on contracts built by tests/plan_contracts.py; one test runs the
`check plan` command itself on a toy task (a COPY of plugins/light-harness, see tests/verdict_lab.py).
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TASK_DIR = HERE.parent
PLUGIN = TASK_DIR / "plugins" / "light-harness"
SCRIPTS = PLUGIN / "scripts"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import harness as H  # noqa: E402
import plan_contracts as P  # noqa: E402
import verdict_lab as VL  # noqa: E402


def contract(level: str = "", questions: str = "", rules: str = "", sweeps: str = "", others: str = "none") -> str:
    strategy = H._SWEEP_POLICY + "\n" + sweeps if sweeps else ""
    return P.build(level, questions, rules, strategy, others)


def small(**kw) -> str:
    return contract(level=P.level_line("small"), **kw)


def qs(n: int) -> str:
    return "\n".join(P.unanswered(n)) + "\n"


def cap_msg(n: int) -> str:
    return P.CAP_MSG.format(n=n)


def sample_problems(probs: list, br: str) -> list:
    pre = P.SAMPLE_PREFIX.format(br=br)
    return [p for p in probs if p.startswith(pre)]


def assert_sample_problem(p: str, br: str, *contains: str) -> None:
    pre = P.SAMPLE_PREFIX.format(br=br)
    assert p.startswith(pre) and p.endswith(P.SAMPLE_SUFFIX), p
    middle = p[len(pre):-len(P.SAMPLE_SUFFIX)]
    assert middle.strip(), f"the message doesn't say what is wrong: {p!r}"
    for c in contains:
        assert c in middle, f"{c!r} not in what-is-wrong {middle!r}"


# --- AC-1: the Level line -------------------------------------------------------------------------------
def goal_block(text: str) -> str:
    return text.split("<!-- harness:goal -->", 1)[1].split("<!-- /harness:goal -->", 1)[0]


def test_ac1_template_has_level_line():
    """AC-1 BR-1: the contract template's harness:goal block holds a `**Level:**` line naming small, standard
    and critical with a reason; the template itself reads as standard with no Level finding and no questions;
    §6 shows the `(default accepted)` form and §7.1 an `Assumptions:` placeholder (plan §8.2 template)."""
    text = (PLUGIN / "template" / "contract.md").read_text(encoding="utf-8")
    lines = [l for l in goal_block(text).splitlines() if l.startswith("**Level:**")]
    assert len(lines) == 1, goal_block(text)
    assert all(w in lines[0] for w in ("small", "standard", "critical", "reason")), lines[0]
    assert H.task_level(text) == "standard"
    assert H.level_problems(text) == []
    assert H.open_questions(text) == []
    six = text.split("## 6.", 1)[1].split("## 7.", 1)[0]
    assert "(default accepted)" in six, six
    findings = text.split("### 7.1", 1)[1].split("### 7.2", 1)[0]
    assert "Assumptions:" in findings, findings


LEVEL_CASES = [
    ("absent", "", "standard"),
    ("placeholder", "**Level:** <small | standard | critical> — <one-line reason>\n", "standard"),
    ("standard", P.level_line("standard"), "standard"),
    ("small", "**Level:** small — one display file\n", "small"),
    ("Critical, no bold", "Level: Critical — payments\n", "critical"),
    ("SMALL", P.level_line("SMALL"), "small"),
    ("critical", P.level_line("critical", "shared gate code"), "critical"),
]


def test_ac1_task_level():
    """AC-1 BR-1 EX-1 (A1): task_level reads §1's Level line, case-insensitive, bold optional; no line or the
    template placeholder reads as standard; none of these gets a level finding."""
    got = {why: (H.task_level(contract(level=line)), H.level_problems(contract(level=line)))
           for why, line, _ in LEVEL_CASES}
    assert got == {why: (want, []) for why, _, want in LEVEL_CASES}


@pytest.mark.parametrize("value", ["medium", "Tiny"])
def test_ac1_unknown_level_is_standard_with_finding(value):
    """AC-1 BR-1 (A1): an unknown Level value reads as standard and gets exactly the level finding, which
    check_plan appends after the existing (here: none) findings."""
    text = contract(level=P.level_line(value))
    msg = f"§1 Level is '{value}'; use small, standard or critical"
    assert H.task_level(text) == "standard"
    assert H.level_problems(text) == [msg]
    assert H.check_plan(text) == [msg]
    other = contract(level=P.level_line(value), others="one")
    assert H.check_plan(other) == ["§7.2 has no risks (if truly none, add a row saying so and why)", msg]


def test_ac1_level_change_invalidates_approval():
    """AC-1 BR-1: a Level change is a §1 edit: the plan hash changes, so an approval is invalidated; the
    level read follows the edit."""
    a = contract(level=P.level_line("small"))
    b = contract(level=P.level_line("critical"))
    c = contract(level="")
    assert (H.task_level(a), H.task_level(b), H.task_level(c)) == ("small", "critical", "standard")
    assert len({H.plan_hash(a), H.plan_hash(b), H.plan_hash(c)}) == 3


def _paragraphs(text: str) -> list:
    return [p for p in re.split(r"\n\s*\n", text) if p.strip()]


def test_ac1_task_init_proposes_level():
    """AC-1 BR-1 EX-1: task-init tells the agent to propose a Level (small, standard or critical) with a
    one-line reason, for the human to confirm."""
    text = (PLUGIN / "skills" / "task-init" / "SKILL.md").read_text(encoding="utf-8")
    hits = [p for p in _paragraphs(text)
            if re.search(r"\bLevel\b", p) and all(re.search(rf"\b{w}\b", p) for w in ("small", "standard", "critical"))
            and re.search(r"\breason\b", p, re.I) and re.search(r"\bconfirm", p, re.I)
            and re.search(r"\bpropos", p, re.I)]
    assert hits, "task-init has no passage proposing a Level with a reason for the human to confirm"


# --- AC-3: the §6 question cap on small (BR-3) -------------------------------------------------------------
def test_ac3_ex2_five_questions_pass():
    """AC-3 EX-2 BR-3: a small plan with 5 question bullets passes the cap (and the whole plan gate)."""
    text = small(questions=qs(5))
    assert len(H.open_questions(text)) == 5
    assert H.small_plan_problems(text) == []
    assert H.check_plan(text) == []


@pytest.mark.parametrize("n", [6, 9])
def test_ac3_ex3_more_than_five_questions_fail(n):
    """AC-3 EX-3 BR-3: a small plan with 6 (and 9) question bullets fails with exactly the EX-3 message."""
    text = small(questions=qs(n))
    assert len(H.open_questions(text)) == n
    assert H.small_plan_problems(text) == [cap_msg(n)]
    assert H.check_plan(text) == [cap_msg(n)]


def test_ac3_question_count_rules():
    """AC-3 BR-3 (A2, R-7): answered and unanswered top-level bullets count, in order; indented sub-bullets
    and the template placeholder don't; numbered and `*` bullets count."""
    six = P.answered(3) + P.unanswered(3, 4)
    text = small(questions="\n".join(six) + "\n")
    got = H.open_questions(text)
    assert len(got) == 6
    assert [re.search(r"Q\d+", q).group(0) for q in got] == [f"Q{i}" for i in range(1, 7)]
    assert H.small_plan_problems(text) == [cap_msg(6)]

    sub = P.unanswered(5) + ["  - a sub-point under Q5", "    - and a deeper one", "- <question> — <answer / owner>"]
    text = small(questions="\n".join(sub) + "\n")
    assert len(H.open_questions(text)) == 5
    assert H.small_plan_problems(text) == []

    assert H.open_questions(small(questions=P.QUESTIONS["placeholder"])) == []
    mixed = ["1. Q1: Should the first total round up?", "* Q2: Should the second?", "- Q3: And the third?"]
    assert len(H.open_questions(small(questions="\n".join(mixed) + "\n"))) == 3


def test_ac3_ex4_standard_has_no_cap():
    """AC-3 EX-4 BR-3: a standard plan (and one with no Level line, and a critical one) with 12 question bullets
    gets no cap finding."""
    for level in (P.level_line("standard"), "", P.level_line("critical")):
        text = contract(level=level, questions=qs(12))
        assert len(H.open_questions(text)) == 12
        assert H.small_plan_problems(text) == []
        assert H.check_plan(text) == []


# --- AC-3: sweep size on small (BR-4) -------------------------------------------------------------------
def planned_sweep(br: str = "BR-2", extra: tuple = ()) -> str:
    fields = ("Supported inputs: list sizes and amounts", "Fallback: reject invalid values",
              "Stage: Build", "Budget (seconds): 30")
    return P.sweep(br=br, extra=fields + extra)


def inv_with_sweep(br: str, extra: tuple, tag: str = "Invariant") -> dict:
    return {"rules": P.invariant(br=br, tag=tag), "sweeps": planned_sweep(br=br, extra=extra)}


def test_ac3_ex5_sample_5000_fails():
    """AC-3 EX-5 BR-4: a small plan whose BR-2 sweep entry says `sample: 5000, seed: 7` fails, naming BR-2 and the
    200-case cap (and what is wrong: the 5000)."""
    rules = P.invariant()
    sweeps = planned_sweep(extra=("sample: 5000", "seed: 7"))
    text = small(rules=rules, sweeps=sweeps)
    probs = H.small_plan_problems(text)
    assert len(probs) == 1, probs
    assert_sample_problem(probs[0], "BR-2", "5000")
    assert H.check_plan(text) == probs


SAMPLE_CASES = [
    ("sample 200", ("seed: 7", "sample: 200"), True),
    ("sample 1", ("seed: 22", "sample: 1"), True),
    ("sample 201", ("seed: 7", "sample: 201"), False),
    ("sample 2,000", ("seed: 7", "sample: 2,000"), False),
    ("sample 1_000", ("seed: 7", "sample: 1_000"), False),
    ("no seed", ("sample: 100",), False),
    ("no sample", ("seed: 7",), False),
    ("neither", (), False),
]


@pytest.mark.parametrize("why,extra,ok", SAMPLE_CASES, ids=[c[0] for c in SAMPLE_CASES])
@pytest.mark.parametrize("br", ["BR-2", "BR-5"])
def test_ac3_sample_and_seed_boundaries(why, extra, ok, br):
    """AC-3 BR-4 (A3): on small, a sweep entry passes with a seed and a sample <= 200 (200 at the boundary) and
    fails, naming its rule, at 201, with `,`/`_` digit groups over 200, or without a seed or a sample."""
    text = small(**inv_with_sweep(br, extra))
    probs = H.small_plan_problems(text)
    if ok:
        assert probs == [] and H.check_plan(text) == []
        # the same entry one step over the boundary is refused, naming the rule
        over = small(**inv_with_sweep(br, (extra[0], "sample: 201")))
        assert len(H.small_plan_problems(over)) == 1
        assert_sample_problem(H.small_plan_problems(over)[0], br, "201")
    else:
        assert len(probs) == 1, probs
        assert_sample_problem(probs[0], br)
        assert H.check_plan(text) == probs


def test_ac3_sample_finding_per_rule():
    """AC-3 BR-4: two tagged rules, one with a valid entry and one without a seed: only the second is named."""
    rules = P.invariant(br="BR-2") + P.preservation(br="BR-3")
    sweeps = planned_sweep(br="BR-2", extra=("seed: 1", "sample: 150")) + planned_sweep(br="BR-3", extra=("sample: 150",))
    probs = H.small_plan_problems(small(rules=rules, sweeps=sweeps))
    assert len(probs) == 1, probs
    assert_sample_problem(probs[0], "BR-3")


CRITICAL_TAGS = ["Invariant, critical", "critical, Invariant", "Preservation, critical", "critical, Preservation",
                 "Critical, invariant"]


@pytest.mark.parametrize("tag", CRITICAL_TAGS)
def test_ac3_ex6_critical_rule_sweeps_in_full(tag):
    """AC-3 EX-6 BR-4 (A3, Q4): on small, a rule tagged with the `critical` modifier (either order, any case)
    with a full cross product sweep (no seed, no sample) gets no sweep-size finding and no unknown-kind
    finding; rule_specs reads it as its kind plus critical."""
    kind = "Preservation" if "preserv" in tag.lower() else "Invariant"
    rule = P.preservation(tag=tag) if kind == "Preservation" else P.invariant(tag=tag)
    text = small(rules=rule, sweeps=planned_sweep())
    assert H.small_plan_problems(text) == []
    assert H.check_plan(text) == []
    spec = H.rule_specs(text)["BR-2"]
    assert (spec["kind"], spec["critical"]) == (kind, True)


def test_ac3_critical_modifier_on_standard_and_plain_tags():
    """AC-3 BR-4 (Q4): on a standard plan `[Invariant, critical]` is read as Invariant (no unknown-kind finding);
    a plain `[Invariant]` rule has critical False."""
    text = contract(level=P.level_line("standard"), rules=P.invariant(tag="Invariant, critical"), sweeps=planned_sweep())
    assert H.check_plan(text) == []
    assert H.rule_specs(text)["BR-2"]["kind"] == "Invariant" and H.rule_specs(text)["BR-2"]["critical"] is True
    plain = contract(rules=P.invariant(), sweeps=planned_sweep())
    assert H.rule_specs(plain)["BR-2"]["critical"] is False


@pytest.mark.parametrize("level", ["", P.level_line("standard"), P.level_line("critical")])
def test_ac3_no_small_findings_off_small(level):
    """AC-3 BR-3 BR-4: standard (with and without the Level line) and critical plans with 8 questions and a
    `sample: 5000` entry without a seed get none of the small findings."""
    text = contract(level=level, questions=qs(8), **inv_with_sweep("BR-2", ("sample: 5000",)))
    assert len(H.open_questions(text)) == 8
    assert H.small_plan_problems(text) == []
    assert H.check_plan(text) == []


def test_ac3_findings_appended_in_order():
    """AC-3 AC-9 BR-3 BR-4 BR-12 (A13): new findings come after every existing one, in the order cap, sweep size,
    fail-safe."""
    rules = P.invariant(br="BR-2") + P.invariant(br="BR-3", uf="a cached result is reused")
    sweeps = planned_sweep(br="BR-2", extra=("seed: 7", "sample: 900")) + planned_sweep(br="BR-3", extra=("seed: 7", "sample: 9"))
    text = small(questions=qs(7), rules=rules, sweeps=sweeps, others="one")
    probs = H.check_plan(text)
    assert len(probs) == 4, probs
    assert probs[0] == "§7.2 has no risks (if truly none, add a row saying so and why)"
    assert probs[1] == cap_msg(7)
    assert_sample_problem(probs[2], "BR-2", "900")
    assert probs[3] == P.FAILSAFE_MSG.format(br="BR-3")


# --- AC-9: fail-safe statements (BR-12) -------------------------------------------------------------------
def test_ac9_ex9_stale_pass_reused_needs_failsafe():
    """AC-9 EX-9 BR-12: a standard [Invariant] rule with `Unacceptable failure: a stale pass is reused` and no
    `Fail-safe:` fails check plan naming the rule; with a `- Fail-safe: …` sub-bullet it passes."""
    text = contract(level=P.level_line("standard"), rules=P.invariant(uf="a stale pass is reused"), sweeps=planned_sweep())
    assert H.failsafe_problems(text) == [P.FAILSAFE_MSG.format(br="BR-2")]
    assert H.check_plan(text) == [P.FAILSAFE_MSG.format(br="BR-2")]
    ok = contract(rules=P.invariant(uf="a stale pass is reused", failsafe="on doubt, run the full suite"),
                  sweeps=planned_sweep())
    assert H.failsafe_problems(ok) == []
    assert H.check_plan(ok) == []


SKIP_WORDINGS = ["a test is skipped", "a result is cached and shown", "the probe is not run",
                 "a gate is bypassed", "a file is omitted from the export", "an old pass is reused",
                 "a stale baseline is shown", "the suite isn't run", "the check never runs",
                 "the sweep is not re-run after a fix", "SKIPS the second check"]


@pytest.mark.parametrize("uf", SKIP_WORDINGS)
@pytest.mark.parametrize("br", ["BR-4", "BR-11"])
def test_ac9_skip_wordings_need_failsafe(uf, br):
    """AC-9 BR-12 (A14): each skip-type stem (skip, cache, not run, bypass, omit, reuse, stale, isn't run, never
    run, not re-run; any case) in an [Invariant] rule's Unacceptable failure needs a Fail-safe."""
    text = contract(rules=P.invariant(br=br, uf=uf), sweeps=planned_sweep(br=br))
    assert H.failsafe_problems(text) == [P.FAILSAFE_MSG.format(br=br)]
    assert H.check_plan(text) == [P.FAILSAFE_MSG.format(br=br)]


NOT_SKIP = [("Invariant", "a refused change is allowed"), ("Invariant", "a negative total is shown"),
            ("Invariant", "the guard blocks a read"), ("Preservation", "a cached total is reused"),
            ("Preservation", "a test is skipped")]


@pytest.mark.parametrize("kind,uf", NOT_SKIP)
def test_ac9_no_finding_without_skip_or_on_preservation(kind, uf):
    """AC-9 BR-12: a non-skip wording on an Invariant rule, and skip wording on a Preservation rule, give no
    fail-safe finding."""
    rule = P.invariant(uf=uf) if kind == "Invariant" else P.preservation(uf=uf)
    text = contract(rules=rule, sweeps=planned_sweep())
    assert H.failsafe_problems(text) == []
    assert H.check_plan(text) == []
    # control: the same contract with a skip-type Invariant beside it is refused, naming only that rule
    both = contract(rules=rule + P.invariant(br="BR-3", uf="a stale pass is reused"),
                    sweeps=planned_sweep() + planned_sweep(br="BR-3"))
    assert H.failsafe_problems(both) == [P.FAILSAFE_MSG.format(br="BR-3")]


def test_ac9_failsafe_belongs_to_its_rule():
    """AC-9 BR-12: a Fail-safe sub-bullet under one rule doesn't cover another; the finding names each rule
    without one, in §2 order; Fail-safe isn't listed among the missing parts of a rule."""
    rules = (P.invariant(br="BR-2", uf="a stale pass is reused", failsafe="on doubt, run it all")
             + P.invariant(br="BR-3", uf="a cached answer is reused")
             + P.invariant(br="BR-6", uf="the probe is skipped"))
    text = contract(rules=rules, sweeps=planned_sweep(br="BR-2") + planned_sweep(br="BR-3") + planned_sweep(br="BR-6"))
    assert H.failsafe_problems(text) == [P.FAILSAFE_MSG.format(br="BR-3"), P.FAILSAFE_MSG.format(br="BR-6")]
    assert not any("Fail-safe" in p and "doesn't state" in p for p in H.check_plan(text))


# --- AC-3: the `check plan` command on a toy task ---------------------------------------------------------
def test_ac3_check_plan_cli_refuses_six_questions_on_small(tmp_path):
    """AC-3 EX-3 BR-3: `light-harness check plan` on a small task whose §6 has 6 questions exits 1 and prints
    the EX-3 message; with 5 questions it exits 0."""
    lab = VL.Lab(tmp_path / "lab", tmp_path, tmp_path / "lh22.gitconfig")
    shutil.copytree(PLUGIN, lab.plugin, ignore=shutil.ignore_patterns("__pycache__"))
    lab.repo.mkdir()
    lab.git("init", "-q", cwd=lab.repo)
    VL.write(lab.repo / "src" / "summary.py", "def total(xs):\n    return sum(xs)\n")
    lab.git("add", "-A", cwd=lab.repo)
    lab.git("commit", "-qm", "existing", cwd=lab.repo)
    lab.ok("start-task", VL.SLUG, task=False)
    lab.contract.write_text(small(questions=qs(6)), encoding="utf-8")
    rc, out = lab.h("check", "plan")
    assert rc == 1, out
    assert f"✗ {cap_msg(6)}" in out.splitlines(), out
    lab.contract.write_text(small(questions=qs(5)), encoding="utf-8")
    rc, out = lab.h("check", "plan")
    assert rc == 0 and "✓ contract satisfies the plan gate" in out, out
