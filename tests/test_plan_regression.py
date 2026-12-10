# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #15 workflow with an argv-logging runner in disposable Git worktrees."""
import json

import pytest

import lh_scoped as S
import lh_toy as T


STORY = "tests/test_t.py"
APPROVED = "tests/test_old.py"
OTHER = "tests/test_other.py"


@pytest.fixture
def task(tmp_path_factory, tmp_path):
    def build(mode, *, runner=None, story=T.TASK_TEST, flavour="fake-scoped-tfg"):
        toy = S.task(tmp_path_factory.getbasetemp(), flavour, tmp_path / "task")
        if mode:
            toy.ok("set-status", "Plan")
            cfg = json.loads(toy.config.read_text(encoding="utf-8"))
            cfg["test_cmd_targeted"] = cfg["test_cmd_files"]
            T.write_json(toy.config, cfg)
            scope = f"- Regression: {mode}"
            if mode == "scoped":
                scope += f"\n  - `{APPROVED}`"
            T.edit(toy.contract, "- AC-1 → <unit / integration test description, examples used>",
                   "- AC-1 → tests/test_t.py\n" + scope)
            rc, out = toy.human("approve", "--name", "Human Approver")
            assert rc == 0, out
            toy.ok("set-status", "Build")
        if runner is not None:
            T.write(toy.task / "run_files.py", runner)
            T.edit(toy.contract, "<!-- harness:deviations -->",
                   "<!-- harness:deviations -->\n- run_files.py — fixture report variation")
        S.put(toy, {STORY: story, "src/t.py": T.STUB})
        toy.ok("redgate")
        S.put(toy, {"src/t.py": T.IMPL})
        S.clear_runs(toy)
        return toy
    return build


def invocations(toy):
    return [[arg for arg in run["argv"] if arg.startswith("tests/")] for run in S.runs(toy)]


def review(toy):
    toy.ok("set-status", "Review")
    if "- [ ] AC-1" in toy.block("ac-check"):
        T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")


@pytest.mark.parametrize("bad_input", [2, 5])
def test_scoped_verdict_uses_only_approved_files(task, bad_input):
    toy = task("scoped")
    S.put(toy, {"src/m.py": f"def double(x):\n    return 0 if x == {bad_input} else x + x\n"})
    rc, out = toy.h("verify")
    assert invocations(toy) == [[APPROVED, STORY]], out
    if bad_input == 2:
        assert rc == 1 and "test_double" in out
        rc, out = toy.h("set-status", "Review")
        assert rc == 1 and toy.status() == "Build", out
        return
    assert rc == 0, out
    review(toy)
    toy.ok("verdict", "pass")
    assert toy.status() == "Done"
    assert invocations(toy) == [[APPROVED, STORY]]
    assert "scoped" in toy.block("verdict") and APPROVED in toy.block("verdict")


@pytest.mark.parametrize("break_other", [False, True])
def test_full_verdict_runs_full_only_after_targeted_review(task, break_other):
    toy = task("full")
    if break_other:
        S.put(toy, {"src/m.py": "def double(x):\n    return 0 if x == 5 else x + x\n"})
    review(toy)
    assert invocations(toy) == [[STORY]]
    rc, out = toy.h("verdict", "pass")
    assert invocations(toy) == [[STORY], []]
    if break_other:
        assert rc == 1 and toy.status() == "Rework", out
        assert "test_other" in toy.block("verify")
        toy.ok("set-status", "Build")
        S.put(toy, {"src/m.py": S.M_PY})
        review(toy)
        toy.ok("verdict", "pass")
        assert invocations(toy) == [[STORY], [], [STORY], []]
    else:
        assert rc == 0, out
    assert toy.status() == "Done"


def test_targeted_extras_are_deduplicated_and_cannot_change_approved_scope(task):
    toy = task("scoped")
    toy.ok("verify", "--test-file", OTHER, "--test-file", APPROVED, "--test-file", OTHER)
    assert invocations(toy) == [[APPROVED, OTHER, STORY]]
    review(toy)
    toy.ok("verdict", "pass")
    assert invocations(toy) == [[APPROVED, OTHER, STORY], [APPROVED, STORY]]
    assert OTHER not in toy.block("verdict")


def test_targeted_and_full_reuse_are_independent(task):
    toy = task("full")
    toy.ok("verify", "--full")
    toy.ok("verify")
    review(toy)
    toy.ok("verdict", "pass")
    assert invocations(toy) == [[], [STORY]]


def test_plan_and_candidate_changes_invalidate_targeted_evidence(task):
    toy = task("scoped")
    toy.ok("verify")
    S.put(toy, {"src/t.py": "def triple(x):\n    return x * 3\n"})
    toy.ok("verify")
    assert invocations(toy) == [[APPROVED, STORY], [APPROVED, STORY]]
    T.edit(toy.contract, f"  - `{APPROVED}`", f"  - `{OTHER}`")
    rc, out = toy.h("verify")
    assert rc == 1 and "approval" in out.lower(), out
    assert len(invocations(toy)) == 2
    toy.ok("set-status", "Plan")
    rc, out = toy.human("approve", "--name", "Human Approver")
    assert rc == 0, out
    toy.ok("set-status", "Build")
    S.put(toy, {"src/t.py": T.STUB})
    toy.ok("redgate")
    S.put(toy, {"src/t.py": T.IMPL})
    S.clear_runs(toy)
    review(toy)
    toy.ok("verdict", "pass")
    assert invocations(toy) == [[OTHER, STORY]]


def test_without_targeting_review_and_verdict_keep_full_workflow(task):
    toy = task(None)
    review(toy)
    assert invocations(toy) == [[]]
    toy.ok("verdict", "pass")
    assert invocations(toy) == [[]]


def test_changed_review_candidate_goes_back_through_review(task):
    toy = task("scoped")
    review(toy)
    S.put(toy, {"src/t.py": "def triple(x):\n    return x * 3\n"})
    rc, out = toy.h("verdict", "pass")
    assert rc == 1 and toy.status() == "Rework", out
    assert invocations(toy) == [[APPROVED, STORY]]
    toy.ok("set-status", "Build")
    review(toy)
    toy.ok("verdict", "pass")
    assert invocations(toy) == [[APPROVED, STORY], [APPROVED, STORY]]


def test_fresh_verify_runs_full_and_rejects_extra_files(task):
    toy = task("scoped")
    for flags in (("--fresh", "--test-file", OTHER), ("--full", "--test-file", OTHER),
                  ("--test-file", "../test_outside.py"), ("--test-file", "tests/helpers.py")):
        rc, out = toy.h("verify", *flags)
        assert rc == 1, out
    assert invocations(toy) == []
    toy.ok("verify", "--full")
    toy.ok("verify", "--fresh")
    assert invocations(toy) == [[], []]


def test_unavailable_full_report_leaves_the_same_review_pending(task):
    toy = task("full")
    # Strip the first full run's report using a control file outside the candidate.
    runner = toy.task / "run_files.py"
    T.edit(runner, "    if junit and not errors:",
           '    if junit and not errors and not os.path.exists(os.environ["LHT_ARGV"] + ".interrupt"):')
    T.edit(toy.contract, "<!-- harness:deviations -->",
           "<!-- harness:deviations -->\n- run_files.py — simulated report interruption")
    review(toy)
    stop = toy.root / "argv.jsonl.interrupt"
    T.write(stop, "")
    rc, out = toy.h("verdict", "pass")
    assert rc == 1 and toy.status() == "Review" and "no per-test JUnit" in out, out
    stop.unlink()
    toy.ok("verdict", "pass")
    assert toy.status() == "Done"
    assert invocations(toy) == [[STORY], [], []]


def test_new_full_failure_invalidates_conflicting_scoped_pass(task):
    toy = task("scoped")
    S.put(toy, {"src/m.py": T.HOOK + "\n\ndef double(x):\n    _hook(x)\n    return x + x\n"})
    toy.ok("verify")
    toy.ctl("if TEST == 2:\n    raise AssertionError('approved case failed')\n")
    rc, out = toy.h("verify", "--fresh")
    assert rc == 1 and "test_double" in out, out
    rc, out = toy.h("set-status", "Review")
    assert rc == 1 and toy.status() == "Build", out
    assert invocations(toy) == [[APPROVED, STORY], [], [APPROVED, STORY]]


def test_full_failure_in_unrelated_file_keeps_scoped_pass(task):
    toy = task("scoped")
    S.put(toy, {"src/m.py": T.HOOK + "\n\ndef double(x):\n    _hook(x)\n    return x + x\n"})
    toy.ok("verify")
    toy.ctl("if TEST == 5:\n    raise AssertionError('unrelated case failed')\n")
    rc, out = toy.h("verify", "--fresh")
    assert rc == 1 and "test_other" in out, out
    review(toy)
    toy.ok("verdict", "pass")
    assert invocations(toy) == [[APPROVED, STORY], []]


def test_scoped_verdict_records_required_test_failure_in_rework(task):
    toy = task("scoped")
    S.put(toy, {"src/m.py": T.HOOK + "\n\ndef double(x):\n    _hook(x)\n    return x + x\n"})
    review(toy)
    toy.ctl("if TEST == 2:\n    raise AssertionError('approved case failed')\n")
    rc, out = toy.h("verdict", "pass", "--fresh")
    assert rc == 1 and toy.status() == "Rework", out
    assert "test_double" in toy.block("verify")
    assert "Verdict: FAIL" in toy.block("verdict")
    assert invocations(toy) == [[APPROVED, STORY], [APPROVED, STORY]]


REPORT_CASE = '                fh.write("<testcase classname=%s name=%s>%s</testcase>"'
REPORT_WITH_SOURCE = '''                source = mod.replace(".", "/") + ".py"
                if fn == "test_double" and os.path.exists(os.environ["LHT_ARGV"] + ".omitted"):
                    continue
                if fn == "test_ac1" and os.path.exists(os.environ["LHT_ARGV"] + ".moved"):
                    source = "tests/test_old.py"
                fh.write("<testcase classname=%s name=%s file=%s>%s</testcase>"
                         % (quoteattr(mod), quoteattr(fn), quoteattr(source), child))
'''


def runner_with_report(write_case):
    prefix, suffix = S.FILES_RUNNER.split(REPORT_CASE)
    return prefix + write_case + suffix.split("\n", 1)[1]


def test_scoped_baseline_case_may_not_disappear_from_a_file_based_report(task, monkeypatch):
    flavour = "fake-file-report-tfg"
    files = S._repo_files("fake")
    files[APPROVED] += "\n\ndef test_second_case():\n    assert double(3) == 6\n"
    report = REPORT_WITH_SOURCE.replace(
        'if fn == "test_double" and os.path.exists(os.environ["LHT_ARGV"] + ".omitted"):',
        'if fn == "test_double" and os.path.exists(os.getenv("LHT_ARGV", "") + ".omitted"):')
    report = report.replace('quoteattr(mod), quoteattr(fn)', 'quoteattr("common"), quoteattr(fn)')
    files["run_files.py"] = runner_with_report(report)
    monkeypatch.setitem(S.FLAVOURS, flavour, S.FLAVOURS["fake-scoped-tfg"])
    monkeypatch.setattr(S, "_repo_files", lambda kind: files)
    toy = task("scoped", flavour=flavour)

    toy.ok("verify")
    T.write(toy.root / "argv.jsonl.omitted", "")
    rc, out = toy.h("verify", extra={"LHT_CHECK": "after-omission"})
    assert rc == 1 and "existing test (passed before this task) no longer runs: common::test_double" in out, out
    assert invocations(toy) == [[APPROVED, STORY], [APPROVED, STORY]]

    (toy.root / "argv.jsonl.omitted").unlink()
    review(toy)
    toy.ok("verdict", "pass")
    where = S.gate_file(toy, "baseline.json")["where"]
    assert where["common::test_double"] == APPROVED
    assert where["common::test_other"] == OTHER


@pytest.mark.parametrize("report_change, message", [
    ("moved", "no longer reports from " + STORY),
    ("omitted", "selected file reported no tests: " + APPROVED),
])
def test_targeted_report_requires_the_selected_files_and_locked_ids(task, report_change, message):
    story = T.TASK_TEST + "\n\ndef test_second_story_case():\n    test_ac1()\n"
    toy = task("scoped", runner=runner_with_report(REPORT_WITH_SOURCE), story=story)
    T.write(toy.root / ("argv.jsonl." + report_change), "")
    rc, out = toy.h("verify")
    assert rc == 1 and message in out, out
    assert invocations(toy) == [[APPROVED, STORY]]


@pytest.mark.parametrize("source", ["", APPROVED], ids=["missing-source", "outside-red-selection"])
def test_unattributed_red_id_is_never_silently_dropped(task, source):
    report = REPORT_WITH_SOURCE.replace(
        'if fn == "test_ac1" and os.path.exists(os.environ["LHT_ARGV"] + ".moved"):\n'
        '                    source = "tests/test_old.py"',
        f'if fn == "test_ac1":\n                    source = {source!r}\n                    mod = "unknown"')
    story = T.TASK_TEST + "\n\ndef test_second_story_case():\n    test_ac1()\n"
    toy = task("scoped", runner=runner_with_report(report), story=story)
    rc, out = toy.h("set-status", "Review")
    assert rc == 1 and "source files of all locked story tests" in out, out
    assert invocations(toy) == []
