# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #22, Part 2: review rounds, Follow-ups and failure direction. AC-7 (BR-8) and AC-8 (BR-9, BR-11; EX-8,
EX-10, EX-13).

Unit tests call the §8.2 helpers in-process; the lab tests drive a COPY of plugins/light-harness on the toy task
of tests/verdict_lab.py through `verdict fail` -> Rework -> Build -> Review cycles.
"""
from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import harness as H  # noqa: E402
import verdict_lab as VL  # noqa: E402

SEP = VL.SEP
DESC = "the \"net\" total uses `round()` on $amount and isn't rounded half up; Direction: wrong result"
BENIGN = ("For input 2.5, the approved AC covers integer 2 only. The separate request for fractional input "
          "is refused safely; Scope: outside; Impact: benign; Direction: more work")
ACCEPT = ("accept-follow-up", "RV-4", "--name", "Human Reviewer", "--reason", "Track fractional inputs separately")


# --- unit: review_round (BR-8) -----------------------------------------------------------------------------
def status_log(*entries: str) -> str:
    rows = "\n".join(f"- 2026-11-{10 + i:02d} 10:00 UTC: {e}" for i, e in enumerate(entries))
    return f"# Contract: x\n\nStatus: Review\n\n## 12. Status Log\n<!-- harness:status-log -->\n{rows}\n" \
           "<!-- /harness:status-log -->\n"


START = ["Draft → Initialize", "Initialize → Plan", "Plan → Plan (approved by A)", "Plan → Build",
         "Build → Review"]
CYCLE = ["Review → Rework (verdict fail by reviewer)", "Rework → Build", "Build → Review"]


def test_ac7_review_round_counts_rework_entries():
    """AC-7 BR-8: the review round is 1 + the status-log lines entering Rework (0, 1, 2 and 4 fail cycles give
    rounds 1, 2, 3 and 5); `Rework → Build` lines don't count, nor does a Rework mentioned elsewhere in the
    contract."""
    got = {}
    for cycles in (0, 1, 2, 4):
        text = status_log(*(START + CYCLE * cycles))
        noisy = text.replace("## 12. Status Log", "Notes: a Review → Rework round is costly.\n\n## 12. Status Log")
        got[cycles] = (H.review_round(text), H.review_round(noisy))
    assert got == {0: (1, 1), 1: (2, 2), 2: (3, 3), 4: (5, 5)}


# --- unit: issue_direction, follow_ups, gh_issue_command (BR-9, BR-11) ----------------------------------------
def row(iid="RV-4", sev="Medium", status="Follow-up", area="src", cls="-", desc=DESC, ref="AC-1") -> dict:
    return {"id": iid, "severity": sev, "status": status, "area": area, "class": cls, "description": desc,
            "ref": ref}


def test_ac8_issue_direction():
    """AC-8 BR-11 (A5): issue_direction finds `Direction: more work` / `Direction: wrong result` in any cell, case-
    insensitive; None when absent or another value."""
    assert H.issue_direction(row(desc="slow; Direction: more work")) == "more work"
    assert H.issue_direction(row(desc="crash. direction: Wrong Result")) == "wrong result"
    assert H.issue_direction(row(desc="no direction here")) is None
    assert H.issue_direction(row(desc="x", ref="BR-2; Direction: more work")) == "more work"
    assert H.issue_direction(row(desc="Direction: sideways")) is None


def test_ac8_follow_ups():
    """AC-8 BR-9 (§8.2): follow_ups keeps the rows whose status is Follow-up (any case, `Follow up` too), in order."""
    rows = [row("RV-1", status="Open"), row("RV-2", status="Follow-up"), row("RV-3", status="Resolved"),
            row("RV-4", status="follow up"), row("RV-5", status="FOLLOW-UP"), row("RV-6", status="Fixed")]
    assert [r["id"] for r in H.follow_ups(rows)] == ["RV-2", "RV-4", "RV-5"]
    assert H.follow_ups([row("RV-9", status="Open")]) == []


@pytest.mark.parametrize("slug,round_,r", [
    ("speedy", 3, row()),
    ("guard-fix", 4, row("RV-12", "High", area="hook_guard.py", ref="BR-15",
                         desc="a `cp` behind 'exec' passes; $(x) and \"y\"\nsecond line; Direction: wrong result")),
])
def test_ac8_gh_issue_command_round_trips(slug, round_, r):
    """AC-8 EX-8 BR-9 (A6, R-10): the command is `gh issue create --title <q> --body <q>`, POSIX-quoted, so
    shlex.split gives back the title `[<task>] RV-n: <Area>: <description, first 60 chars>` and a body that starts
    with the description and holds the severity, the direction, the ref and `Follow-up from light-harness task
    <task>, review round N.` (quotes, backticks, `$` and newlines included)."""
    cmd = H.gh_issue_command(slug, round_, r)
    argv = shlex.split(cmd)
    assert argv[:3] == ["gh", "issue", "create"] and argv[3] == "--title" and argv[5] == "--body" and len(argv) == 7, argv
    assert argv[4] == f"[{slug}] {r['id']}: {r['area']}: {r['description'][:60]}"
    body = argv[6]
    assert body.startswith(r["description"]), body
    for part in (r["severity"], "wrong result", r["ref"], f"Follow-up from light-harness task {slug}, review round {round_}."):
        assert part in body, (part, body)


def test_ac8_template_issue_legend():
    """AC-8 BR-9 BR-10 BR-11 (§8.2 contract template): §11.2's legend lists `Follow-up` among the statuses and
    states the Direction rule; §11.3 shows the `Frozen generator BR-n: …; seed …` line."""
    text = (HERE.parent / "plugins" / "light-harness" / "template" / "contract.md").read_text(encoding="utf-8")
    issues = text.split("### 11.2", 1)[1].split("<!-- harness:issues -->", 1)[0]
    assert "Status: Open | Fixed | Resolved | Won't fix | Follow-up" in issues, issues
    assert "Direction: more work" in issues and "Direction: wrong result" in issues, issues
    assert re.search(r"\bround 3\b", issues), issues
    summary = text.split("### 11.3", 1)[1].split("### 11.4", 1)[0]
    assert re.search(r"Frozen generator BR-[n\d<][^\n]*; seed", summary), summary


def test_open_ended_rule_requires_supported_inputs_and_safe_fallback():
    def problems(rule):
        text = (f"<!-- harness:plan -->\n<!-- harness:rules -->\n{rule}\n"
                "<!-- /harness:rules -->\n<!-- /harness:plan -->\n")
        return [p for p in H.check_plan(text) if p.startswith("BR-2: state")]

    rule = "- BR-2 [Preservation]: preserve totals for integer inputs\n  - Input space: integers"
    assert "Otherwise" in problems(rule)[0]
    assert not problems(rule + "\n  - Otherwise: refuse fractional input before calculating")
    assert "supported Input space" in problems(rule.replace("integers", "<supported inputs>"))[0]
    assert not problems("- BR-2: Input 2 totals 6")


def test_open_ended_follow_up_requires_the_approved_rule_and_consistent_evidence():
    candidate = row(sev="Low", desc=BENIGN, ref="AC-1")
    spec = {"kind": "Preservation", "text": "Preserve integer totals", "fields": {"input space": "integers"}}

    def problems():
        return H.finding_problems(candidate, H.finding_fields(candidate), {"BR-2": spec}, {"AC-1"},
                                  require_evidence=True)

    assert any("cite the affected BR" in p for p in problems())
    candidate["ref"] = "BR-2"
    assert any("needs supported inputs and a fallback" in p for p in problems())
    spec["fields"]["otherwise"] = "Refuse fractional inputs"
    assert problems() == []
    candidate["description"] = BENIGN.replace("Direction: more work", "Direction: wrong result")
    assert "Follow-up must state only Direction: more work" in problems()


def test_new_example_only_approval_requires_finding_scope_and_impact():
    template = (HERE.parent / "plugins" / "light-harness" / "template" / "contract.md").read_text(encoding="utf-8")
    assert H.finding_schema_approved(template)
    legacy = template.replace(H._FINDING_SCHEMA_MARKER, "")
    assert not H.finding_schema_approved(legacy)


# --- lab ---------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VL.Lab:
    base = tmp_path_factory.getbasetemp()
    return VL.build_template(tmp_path_factory.mktemp("lh22rounds") / "lab", base, base / "lh22.gitconfig")


@pytest.fixture(scope="module")
def round3(template, tmp_path_factory) -> VL.Lab:
    """A clone in Review at round 3 (two fail cycles)."""
    lab = in_review(template, tmp_path_factory.mktemp("lh22r3") / "lab")
    fail_cycle(lab)
    fail_cycle(lab)
    return lab


def in_review(template: VL.Lab, dest: Path) -> VL.Lab:
    lab = template.clone(dest)
    lab.counter.write_text("", encoding="utf-8")
    rc, out, _ = lab.verify()
    assert rc == 0, out
    lab.ok("set-status", "Review")
    return lab


def fail_cycle(lab: VL.Lab) -> None:
    """Review -> verdict fail (the open Low issues) -> Rework -> Build -> Review."""
    lab.ok("verdict", "fail")
    assert lab.stage() == "Rework"
    lab.ok("set-status", "Build")
    lab.ok("set-status", "Review")
    assert lab.stage() == "Review"


def add_row(lab: VL.Lab, r: str) -> None:
    if "Scope:" not in r:
        r = r.replace(" | AC-", "; Scope: supported; Impact: contract violation | AC-", 1)
    VL.edit(lab.contract, SEP + "\n", SEP + "\n" + r + "\n")


def line_after(out: str, prefix: str) -> str:
    lines = out.splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith(prefix))
    return lines[i + 1] if i + 1 < len(lines) else ""


def block_lines(lab: VL.Lab) -> list:
    return [l.rstrip() for l in lab.block("verdict").splitlines()]


def test_ac7_status_and_verdict_show_round(template, tmp_path):
    """AC-7 BR-8: `status` prints `Review:    round 1` right after `Verify:` in Build and Review; after a FAIL
    (block ends `Review round: 1`) it prints round 2 in Rework, Build and Review, and the PASS that follows ends
    its verdict block with `Review round: 2` and Done still shows round 2."""
    lab = template.clone(tmp_path / "lab")
    assert line_after(lab.status_out(), "Verify:") == "Review:    round 1"
    rc, out, _ = lab.verify()
    assert rc == 0, out
    lab.ok("set-status", "Review")
    assert line_after(lab.status_out(), "Verify:") == "Review:    round 1"
    lab.ok("verdict", "fail")
    assert block_lines(lab)[-1] == "Review round: 1", lab.block("verdict")
    assert line_after(lab.status_out(), "Verify:") == "Review:    round 2"
    lab.ok("set-status", "Build")
    assert line_after(lab.status_out(), "Verify:") == "Review:    round 2"
    lab.ok("set-status", "Review")
    assert line_after(lab.status_out(), "Verify:") == "Review:    round 2"
    lab.resolve_review()
    r = lab.verdict("pass")
    assert r["rc"] == 0, r["out"]
    lines = block_lines(lab)
    assert lines[-1] == "Review round: 2", lab.block("verdict")
    assert lines[1] == "Issues: 3 logged, 0 unresolved" and lines[2].startswith("Suite and probes: "), lines
    assert line_after(lab.status_out(), "Verify:") == "Review:    round 2"


INVALID = "issues table invalid:"


def refused(lab: VL.Lab, result: str, msg: str) -> None:
    before = lab.text()
    rc, out = lab.h("verdict", result)
    assert rc != 0 and INVALID in out and msg in out, f"verdict {result}: exit {rc}\n{out}"
    assert lab.stage() == "Review" and lab.text() == before


@pytest.mark.parametrize("rounds", [1, 2])
def test_ac8_ex10_follow_up_refused_before_round_3(template, tmp_path, rounds):
    """AC-8 EX-10 BR-9: in round 1 and round 2 a `Follow-up` row (Medium, Direction: wrong result) makes both
    `verdict pass` and `verdict fail` refuse with `RV-4: Follow-up is allowed from review round 3 (this is round
    N)`; the contract and status are unchanged."""
    lab = in_review(template, tmp_path / "lab")
    for _ in range(rounds - 1):
        fail_cycle(lab)
    lab.resolve_review()
    add_row(lab, f"| RV-4 | Medium | Follow-up | src | rounding: half up | {DESC} | AC-1 |")
    msg = f"RV-4: Follow-up is allowed from review round 3 (this is round {rounds})"
    refused(lab, "pass", msg)
    refused(lab, "fail", msg)


def test_ac8_ex8_follow_up_passes_from_round_3(round3, tmp_path):
    """Only a human-accepted benign candidate passes, and the audit binds the exact finding."""
    lab = round3.clone(tmp_path / "lab")
    lab.resolve_review()
    add_row(lab, f"| RV-4 | Low | Follow-up | src | rounding: fractions | {BENIGN} | AC-1 |")
    tip = lab.ref_sha()
    pending = lab.verdict("pass")
    assert pending["rc"] != 0 and "follow-ups need human acceptance" in pending["out"]
    rc, out = lab.h("verdict", "fail")
    assert rc != 0 and "FAIL needs at least one unresolved issue" in out
    rc, out = lab.h(*ACCEPT)
    assert rc == 3 and "interactive terminal" in out and lab.ref_sha() == tip
    rc, out = human_accept(lab)
    assert rc == 0, out
    assert sum("harness: follow-up-accepted RV-4 by Human Reviewer" in s for s in lab.trail_subjects()) == 1
    approval = lab.git("log", "--first-parent", "--format=%H", "-1", "--grep=^harness: plan-approved", VL.REF).strip()
    event = json.loads(lab.trail_file("follow-up-accepted.json"))
    assert event["key"] == {"approval": approval, "round": 3, "finding": H.issue_rows(lab.text())[0]}
    assert event["actor"] == ACCEPT[3] and event["reason"] == ACCEPT[5]
    VL.edit(lab.contract, "For input 2.5", "For input 2.75")
    r = lab.verdict("pass")
    assert r["rc"] != 0 and "follow-ups need human acceptance" in r["out"]
    VL.edit(lab.contract, "For input 2.75", "For input 2.5")
    r = lab.verdict("pass")
    assert r["rc"] == 0, r["out"]
    assert lab.stage() == "Done"
    block = lab.block("verdict")
    lines = [l.rstrip() for l in block.splitlines()]
    assert lines[0].startswith("**Verdict: PASS** by reviewer — "), block
    assert lines[1] == "Issues: 4 logged, 0 unresolved; follow-ups: RV-4", block
    assert lines[2].startswith("Suite and probes: "), block
    assert lines[3] == "Review round: 3", block
    head = lines.index("**Follow-ups** (not blocking; create each with the command below)")
    assert head > 3 and lines[head - 1] == "", block
    item = next(l for l in lines[head:] if l.startswith("- RV-4 "))
    assert item.startswith("- RV-4 (Low, more work, src): " + BENIGN[:40]), item
    fence = lines.index("```sh", head)
    cmd = lines[fence + 1]
    assert lines[fence + 2] == "```", block
    argv = shlex.split(cmd)
    assert argv[:5] == ["gh", "issue", "create", "--title", f"[{VL.SLUG}] RV-4: src: {BENIGN[:60]}"], argv
    assert argv[5] == "--body" and argv[6].startswith(BENIGN) and "review round 3." in argv[6], argv
    out = r["out"]
    assert "**Follow-ups**" in out and item in out.replace("\r", "") and cmd in out, out


def human_accept(lab, setup=""):
    lab._confined()
    code = VL.HUMAN_CODE.replace('builtins.input = lambda prompt="": "APPROVE"',
                                 setup + '\nbuiltins.input = lambda prompt="": "ACCEPT"')
    return lab.run([sys.executable, "-c", code, str(lab.scripts), *ACCEPT, "--task", VL.SLUG], lab.repo)


def test_unchanged_follow_up_needs_acceptance_again_in_next_round(round3, tmp_path):
    lab = round3.clone(tmp_path / "lab")
    add_row(lab, f"| RV-4 | Low | Follow-up | src | rounding: fractions | {BENIGN} | AC-1 |")
    rc, out = human_accept(lab)
    assert rc == 0, out
    fail_cycle(lab)
    lab.resolve_review()
    r = lab.verdict("pass")
    assert r["rc"] != 0 and "follow-ups need human acceptance" in r["out"]


def test_late_unsafe_finding_cannot_be_accepted(round3, tmp_path):
    lab = round3.clone(tmp_path / "lab")
    lab.resolve_review()
    add_row(lab, "| RV-4 | High | Follow-up | gate | gate: crash | expected refusal but the gate crashes "
                 "on fractional input; Scope: outside; Impact: unsafe; Direction: wrong result | AC-1 |")
    tip = lab.ref_sha()
    rc, out = human_accept(lab)
    assert rc != 0 and "Follow-up requires a Low, benign finding" in out and lab.ref_sha() == tip
    refused(lab, "pass", "blocking scope or impact must be resolved")
    VL.edit(lab.contract, "| High | Follow-up |", "| Low | Open |")
    r = lab.verdict("pass")
    assert r["rc"] != 0 and "unresolved findings with blocking scope or impact: RV-4" in r["out"]
    rc, out = lab.h("verdict", "fail")
    assert rc == 0 and lab.stage() == "Rework", out
    lab.ok("set-status", "Build")
    lab.ok("set-status", "Review")
    # Edit the RV-4 row itself: the template's §11.2 prose also names these field values.
    VL.edit(lab.contract, "| Low | Open |", "| Low | Follow-up |",
            "Scope: outside; Impact: unsafe; Direction: wrong result",
            "Scope: outside; Impact: benign; Direction: more work")
    refused(lab, "pass", "retain the earlier blocking scope or impact")


@pytest.mark.parametrize("scope,impact", [("supported", "regression"), ("fallback", "contract violation")])
def test_approved_behavior_blocks_even_when_labeled_low(round3, tmp_path, scope, impact):
    lab = round3.clone(tmp_path / "lab")
    lab.resolve_review()
    add_row(lab, f"| RV-4 | Low | Open | gate | retries: repeated | input 2 is rejected despite approval; "
                 f"Scope: {scope}; Impact: {impact}; Direction: more work | AC-1 |")
    r = lab.verdict("pass")
    assert r["rc"] != 0 and "unresolved findings with blocking scope or impact: RV-4" in r["out"]


@pytest.mark.parametrize("race", ["finding", "audit"])
def test_acceptance_rechecks_findings_and_audit_tip_before_publication(round3, tmp_path, race):
    lab = round3.clone(tmp_path / "lab")
    add_row(lab, f"| RV-4 | Low | Follow-up | src | rounding: fractions | {BENIGN} | AC-1 |")
    setup = f"""
original_snapshot = harness.snapshot

def racing_snapshot():
    harness.snapshot = original_snapshot
    if {race!r} == "finding":
        path = harness.CONTRACT
        path.write_text(path.read_text(encoding="utf-8").replace("For input 2.5", "For input 2.75"),
                        encoding="utf-8")
    else:
        harness.record("harness: parallel event")
    return original_snapshot()

harness.snapshot = racing_snapshot
"""
    rc, out = human_accept(lab, setup)
    assert rc != 0 and "review changed while confirming" in out, out
    assert not any(s.startswith("harness: follow-up-accepted") for s in lab.trail_subjects())


@pytest.mark.parametrize("sev", ["Medium", "High", "Critical"])
def test_ac8_ex13_more_work_must_be_low(template, tmp_path, sev):
    """AC-8 EX-13 BR-11: a Critical/High/Medium row stating `Direction: more work` makes `verdict pass` and
    `verdict fail` refuse with `RV-4: a <Sev> issue with Direction: more work must be Low`, whatever its status;
    the same row as Low is accepted (verdict fail goes to Rework)."""
    lab = in_review(template, tmp_path / "lab")
    lab.resolve_review()
    add_row(lab, f"| RV-4 | {sev} | Resolved | src | runs: extra | an extra suite run; Direction: more work | AC-1 |")
    msg = f"RV-4: a {sev} issue with Direction: more work must be Low"
    refused(lab, "pass", msg)
    refused(lab, "fail", msg)
    VL.edit(lab.contract, f"| RV-4 | {sev} | Resolved", "| RV-4 | Low | Open")
    rc, out = lab.h("verdict", "fail")
    assert rc == 0 and lab.stage() == "Rework", out


@pytest.mark.parametrize("sev,status", [("Medium", "Open"), ("Critical", "Resolved")])
def test_ac8_blocking_issue_needs_direction(template, tmp_path, sev, status):
    """AC-8 BR-11 (A5, R-14): a Critical/High/Medium row with no direction makes pass and fail refuse with
    `RV-4: a <Sev> issue must state its failure direction (Direction: wrong result, or Direction: more work and
    Low)`; Low rows without one (the toy task's RV-1..RV-3) are accepted, and once the row states `Direction: wrong
    result` the verdict goes through."""
    lab = in_review(template, tmp_path / "lab")
    add_row(lab, f"| RV-4 | {sev} | {status} | src | totals: sign | a negative total is shown | AC-1 |")
    msg = (f"RV-4: a {sev} issue must state its failure direction (Direction: wrong result, or Direction: more work "
           "and Low)")
    refused(lab, "pass", msg)
    refused(lab, "fail", msg)
    VL.edit(lab.contract, "a negative total is shown", "a negative total is shown; Direction: wrong result")
    rc, out = lab.h("verdict", "fail")
    assert rc == 0 and lab.stage() == "Rework", out
    assert block_lines(lab)[-1] == "Review round: 1", lab.block("verdict")
