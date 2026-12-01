# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37 rule 3: saved probes are promoted to tests. `probe promote <id> --test <path>` (agent) records
that a tracked test referencing the probe or its issue now guards the defect class; `probe waive <id>
--reason …` (HUMAN ONLY) marks one as not to keep. `verdict pass` and `finish-task` refuse while a saved probe
is neither; a promoted probe's test added after the red gate is reported as info, not as the "Test file added
after red gate" warning.

Acceptance item covered: "After PASS, every saved probe is a test in the suite (or is explicitly waived), and
`finish-task` checks this." Built on tests/lh_toy.py's snapshots: `probe` (Build, green, RV-1.1 saved) and
`review` (the same in Review, AC-1 ticked, issues resolved). Human-only commands go through Toy.human()
(require_human no-op'd, as tests/test_amend_config.py does).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import guard_scenarios as GS  # noqa: E402
import hook_guard  # noqa: E402
import lh_toy as T  # noqa: E402

REF = f"refs/light-harness/tasks/{T.SLUG}"
PID = "RV-1.1"
TEST_REL = "tests/test_rv1_regress.py"
REGRESS = T.HOOK + '''

def test_rv1_fixed_inputs():
    """RV-1 regression (promoted from probe RV-1.1): the fixed inputs of its defect class"""
    from src.t import triple
    for x in (0, 1, 7):
        assert triple(x) == 3 * x
'''

# a task that reached Done before the finish-task check (its verdict ran with no saved probes visible)
NO_PROBES_CODE = r"""
import sys
sys.path.insert(0, sys.argv[1])
import harness
harness.probes = lambda: []
sys.argv = ["light-harness"] + sys.argv[2:]
harness.main()
"""


@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


def toy_at(base: Path, tmp_path: Path, snap: str) -> T.Toy:
    return T.clone(T.chain(base)[snap], tmp_path / "t", base)


def subjects(toy: T.Toy) -> list:
    out = toy.git("log", "--first-parent", "--reverse", "--format=%s", REF, cwd=toy.repo)
    return [s for s in out.splitlines() if s.startswith("harness:")]


def probes_json(toy: T.Toy) -> list:
    return json.loads(toy.git("show", f"{REF}:probes.json", cwd=toy.repo))


def entry(toy: T.Toy, pid: str = PID) -> dict:
    return next(p for p in probes_json(toy) if p["id"] == pid)


def add_regress(toy: T.Toy, text: str = REGRESS, rel: str = TEST_REL, commit: bool = True) -> None:
    T.write(toy.task / rel, text)
    if commit:
        toy.git("add", "-A")
        toy.git("commit", "-qm", "RV-1 regression test")


def promote(toy: T.Toy) -> str:
    add_regress(toy)
    return toy.ok("probe", "promote", PID, "--test", TEST_REL)


# --- promote -----------------------------------------------------------------------------------------
def test_rule3_promote_happy_path(base, tmp_path):
    """Rule 3 (promote): a tracked test whose text names RV-1 -> exit 0, trail event
    `harness: probe-promoted RV-1.1 to tests/test_rv1_regress.py`, probes.json entry `promoted` {test, when}."""
    toy = toy_at(base, tmp_path, "probe")
    promote(toy)
    assert f"harness: probe-promoted {PID} to {TEST_REL}" in subjects(toy), subjects(toy)
    pr = entry(toy).get("promoted")
    assert isinstance(pr, dict) and pr.get("test") == TEST_REL and pr.get("when"), entry(toy)


def test_rule3_promote_by_probe_id(base, tmp_path):
    """Rule 3 (promote): the probe's own id (RV-1.1) as a whole word is a reference. (Promote runs in Build or
    Rework only since the #22 merge: tests/test_review_round5.py checks the refusal in Review.)"""
    toy = toy_at(base, tmp_path, "probe")
    add_regress(toy, REGRESS.replace("RV-1 regression (promoted from probe RV-1.1)", "guards RV-1.1"))
    toy.ok("probe", "promote", PID, "--test", TEST_REL)
    assert entry(toy).get("promoted", {}).get("test") == TEST_REL


@pytest.mark.parametrize("case", ["unknown-id", "missing-file", "untracked-file", "no-reference",
                                  "not-whole-word"])
def test_rule3_promote_refusals(base, tmp_path, case):
    """Rule 3 (promote refusals): unknown id, missing file, untracked file, a file that doesn't name the probe
    or its issue (RV-12 is not RV-1) -> exit 1, no trail event, probes.json unchanged."""
    toy = toy_at(base, tmp_path, "probe")
    pid, rel = PID, TEST_REL
    if case == "unknown-id":
        add_regress(toy)
        pid = "RV-9.1"
    elif case == "missing-file":
        rel = "tests/test_nowhere.py"
    elif case == "untracked-file":
        add_regress(toy, commit=False)
    elif case == "no-reference":
        add_regress(toy, REGRESS.replace("RV-1 regression (promoted from probe RV-1.1)", "fixed inputs"))
    else:
        add_regress(toy, REGRESS.replace("RV-1 regression (promoted from probe RV-1.1)", "RV-12 and XRV-1"))
    before, trail = probes_json(toy), subjects(toy)
    rc, out = toy.h("probe", "promote", pid, "--test", rel)
    assert rc == 1, f"{case}: exit {rc}:\n{out}"
    assert probes_json(toy) == before and subjects(toy) == trail


# --- waive -------------------------------------------------------------------------------------------
def test_rule3_waive_is_human_only(base, tmp_path):
    """Rule 3 (waive): run by an agent (no terminal) -> exit 3 (require_human), nothing recorded."""
    toy = toy_at(base, tmp_path, "review")
    trail = subjects(toy)
    rc, out = toy.h("probe", "waive", PID, "--reason", "covered elsewhere", "--name", "Human Approver")
    assert rc == 3, f"exit {rc}:\n{out}"
    assert "human" in out.lower(), out
    assert subjects(toy) == trail


def test_rule3_human_waive_works(base, tmp_path):
    """Rule 3 (waive): a human's waive records `harness: probe-waived RV-1.1…: <reason>` and sets `waived`."""
    toy = toy_at(base, tmp_path, "review")
    rc, out = toy.human("probe", "waive", PID, "--reason", "covered by test_double", "--name", "Human Approver")
    assert rc == 0, out
    last = [s for s in subjects(toy) if s.startswith(f"harness: probe-waived {PID}")]
    assert last and last[-1].endswith(": covered by test_double"), subjects(toy)
    assert isinstance(entry(toy).get("waived"), dict), entry(toy)


@pytest.mark.parametrize("cmd", [
    "light-harness probe waive RV-1.1 --reason x --name Me --task toy",
    'python /p/scripts/harness.py probe waive RV-1.1 --reason "not needed"',
    "cd .tasks/toy && light-harness probe   waive RV-1.1 --reason x",
])
def test_rule3_guard_blocks_probe_waive(cmd):
    """Rule 3 (guard): `probe waive` is blocked as human-only, like `probe drop`."""
    assert GS.outcome(hook_guard, cmd) == ["block", "human-only"]


def test_rule3_guard_does_not_block_probe_promote():
    """Rule 3 (guard): `probe promote` is agent-runnable: the guard judges it exactly as the equivalent
    `probe add` (an agent's harness command)."""
    out = GS.outcome(hook_guard, f"light-harness probe promote {PID} --test {TEST_REL} --task toy")
    add = GS.outcome(hook_guard, "light-harness probe add probe_x.py --issue RV-1 --task toy")
    assert out == add, (out, add)


# --- verify ------------------------------------------------------------------------------------------
def test_rule3_promoted_test_is_info_not_warning(base, tmp_path):
    """Rule 3 (verify): a promoted probe's test, added after the red gate, is an INFO line
    `Promoted probe test (added after red gate): <path> (for RV-1.1)`, not the "Test file added after red gate"
    warning; the probe itself still runs."""
    toy = toy_at(base, tmp_path, "probe")
    promote(toy)
    rc, out = toy.h("verify")
    assert rc == 0, out
    assert f"Promoted probe test (added after red gate): {TEST_REL} (for {PID})" in out, out
    assert f"Test file added after red gate (not part of the gate): {TEST_REL}" not in out, out
    assert "Saved probes: all 1 pass" in out, out


def test_rule3_unpromoted_test_still_warns(base, tmp_path):
    """Rule 3 (verify, unchanged): the same test file NOT promoted keeps the warning."""
    toy = toy_at(base, tmp_path, "probe")
    add_regress(toy)
    rc, out = toy.h("verify")
    assert rc == 0, out
    assert f"Test file added after red gate (not part of the gate): {TEST_REL}" in out, out


# --- verdict pass and finish-task --------------------------------------------------------------------
def test_rule3_verdict_pass_refuses_unpromoted_probe(base, tmp_path):
    """Rule 3 (verdict): with RV-1.1 neither promoted nor waived, `verdict pass` (after a passing verify in
    Review) -> exit 1, `PASS refused`, `not promoted or waived: RV-1.1`; status stays Review."""
    toy = toy_at(base, tmp_path, "review")
    toy.ok("verify")
    rc, out = toy.h("verdict", "pass")
    assert rc == 1, out
    assert "PASS refused" in out and f"not promoted or waived: {PID}" in out, out
    assert toy.status() == "Review"


def test_rule3_promoted_probe_passes_and_finishes(base, tmp_path):
    """Rule 3 (verdict, finish-task): RV-1.1 promoted by the implementer in Build -> the issues resolved and AC-1
    ticked -> Review -> verify -> `verdict pass` exit 0 (Done) -> `finish-task` exit 0. (The promoted test is
    committed before Review: issue #22 refuses PASS when tracked files change during Review.)"""
    toy = toy_at(base, tmp_path, "probe")
    promote(toy)
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1", "| RV-1 | Low | Open", "| RV-1 | Low | Resolved",
           "| RV-2 | Low | Open", "| RV-2 | Low | Resolved", "| RV-3 | Low | Open", "| RV-3 | Low | Resolved")
    toy.ok("set-status", "Review")
    toy.ok("verify")
    toy.ok("verdict", "pass")
    assert toy.status() == "Done"
    toy.ok("finish-task", T.SLUG, task=False)


def test_rule3_waived_probe_passes(base, tmp_path):
    """Rule 3 (verdict): RV-1.1 waived by a human -> verify -> `verdict pass` exit 0."""
    toy = toy_at(base, tmp_path, "review")
    rc, out = toy.human("probe", "waive", PID, "--reason", "covered by test_double", "--name", "Human Approver")
    assert rc == 0, out
    out = toy.ok("verify")
    assert "Saved probes: all 1 pass" in out, f"a waived probe must still run in verify:\n{out}"
    assert "Saved probes: all 1 pass; cached" not in out, out   # the waive changed probes.json: a real run
    toy.ok("verdict", "pass")
    assert toy.status() == "Done"
    toy.ok("finish-task", T.SLUG, task=False)


def test_rule3_waive_needs_reason(base, tmp_path):
    """Rule 3 (waive): a human's waive without --reason is refused (non-zero exit), nothing recorded."""
    toy = toy_at(base, tmp_path, "review")
    trail = subjects(toy)
    rc, out = toy.human("probe", "waive", PID, "--name", "Human Approver")
    assert rc != 0, out
    assert "invalid choice" not in out, out
    assert subjects(toy) == trail and not entry(toy).get("waived")


def done_with_unpromoted_probe(toy: T.Toy) -> None:
    rc, out = toy.run([sys.executable, "-c", NO_PROBES_CODE, str(toy.scripts), "verdict", "pass", "--fresh",
                       "--task", T.SLUG])
    assert rc == 0 and toy.status() == "Done", f"setup: verdict pass with probes hidden failed (exit {rc}):\n{out}"


@pytest.mark.parametrize("stage", ["Done", "Plan"])
def test_rule3_promote_refused_outside_build_rework(base, tmp_path, stage):
    """Rule 3 (promote): only in Build or Rework; in Done (or Plan) -> exit 1, nothing recorded."""
    toy = toy_at(base, tmp_path, "review" if stage == "Done" else "probe")
    if stage == "Done":
        done_with_unpromoted_probe(toy)   # before the test is added: #22 refuses PASS on a change during Review
        add_regress(toy)
    else:
        add_regress(toy)
        toy.ok("set-status", "Plan")
    trail = subjects(toy)
    rc, out = toy.h("probe", "promote", PID, "--test", TEST_REL)
    assert rc == 1, out
    assert subjects(toy) == trail


def test_rule3_finish_task_refuses_unpromoted_probe(base, tmp_path):
    """Rule 3 (finish-task): a Done task (its PASS recorded while no saved probe was visible: a verdict from
    before this check) whose RV-1.1 is neither promoted nor waived -> `finish-task` exit 1, the message names
    RV-1.1 and `probe promote`; the task folder stays."""
    toy = toy_at(base, tmp_path, "review")
    done_with_unpromoted_probe(toy)
    rc, out = toy.h("finish-task", T.SLUG, task=False)
    assert rc == 1, out
    assert PID in out and "probe promote" in out, out
    assert toy.task.is_dir()
