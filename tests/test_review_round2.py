# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37, review round 2: regression tests for the reviewer's findings.

1 (Medium) sweep results stay in their own channel: a later task (`start-task --from`) whose sweep has the same
  name as the earlier task's doesn't see it as "existing", so a vacuous sweep there is refused at the red gate.
2 (Medium) the red gate refuses only the `BR-n [sweep]` tags this task added to a tracked test file, not an
  earlier task's tag in a file this task edits.
3 verify refuses a `BR-n [sweep]` tag in a tracked test file added after the red gate.
4 the docs say `probe promote` needs the probe's own id.
5 the sweep-folder leak check is anchored on `.light-harness/sweeps` (no false positive for a project folder
  named `light-harness/sweeps`); the README says which runners' reports can't be checked.
6 an interrupted `sweep-run` kills the command's whole process tree; a sweep lock whose child has no recorded
  start time isn't kept alive by that child.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
ROOT = HERE.parent

import harness as H  # noqa: E402
import lh_sweep as S  # noqa: E402
import lh_toy as T  # noqa: E402
from lh_machine import isolate  # noqa: E402


@pytest.fixture
def base(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp()


def commit(toy: T.Toy, msg: str = "work", cwd: Path | None = None) -> None:
    toy.git("add", "-A", cwd=cwd)
    toy.git("commit", "-qm", msg, cwd=cwd)


def finish_toy(toy: T.Toy) -> None:
    toy.ok("verify")
    toy.ok("set-status", "Review")
    T.edit(toy.contract, "- [ ] AC-1", "- [x] AC-1")
    toy.ok("verify")
    toy.ok("verdict", "pass")
    toy.ok("finish-task", T.SLUG, task=False)


def rules_task_to_build(toy: T.Toy, slug: str, from_ref: str | None = None) -> Path:
    """Start task `slug` in the toy repo (from `from_ref`) with BR-1 [Invariant] and its §8.4 sweep entry,
    approve it and enter Build. Returns the task folder."""
    args = ["start-task", slug] + (["--from", from_ref] if from_ref else [])
    rc, out = toy.run([sys.executable, str(toy.scripts / "harness.py"), *args])
    assert rc == 0, f"start-task {slug} failed (exit {rc}):\n{out}"
    task = toy.repo / ".tasks" / slug
    contract = task / ".light-harness" / "contract.md"
    cfgp = task / ".light-harness" / "config.json"
    cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    cfg["test_cmd"] = ["python3", "run_toy.py"]
    cfg["test_cmd_files"] = ["python3", "run_files.py", "{files}"]
    cfgp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    S.fill_plan(toy, contract)
    S.ok_task(toy, slug, "set-status", "Initialize")
    S.fill_explore(contract)
    S.ok_task(toy, slug, "set-status", "Plan")
    S.ok_task(toy, slug, "approve", "--name", "Human Approver", human=True)
    S.ok_task(toy, slug, "set-status", "Build")
    T.write(task / ".gitignore", ".env\n")
    return task


NEXT_TEST = T.HOOK + '\n\ndef test_next():\n    """AC-1"""\n    from src.n import quad\n    assert quad(2) == 8\n'
NEXT_STUB = "def quad(x):\n    raise NotImplementedError\n"


# --- 1: a later task's sweep with an earlier sweep's name --------------------------------------------
def test_r2_1_chained_vacuous_sweep_refused(base, tmp_path):
    """RV-37.10: task `toy` finishes with its sweep test_br1_sweep; task `next` (--from toy) has a sweep of the
    same name that already passes on its stubs -> its red gate refuses it as passing against the stubs."""
    toy = S.green(base, tmp_path / "t")
    finish_toy(toy)
    task = rules_task_to_build(toy, "next", from_ref=T.SLUG)
    T.write(task / "tests" / "test_next.py", NEXT_TEST)
    T.write(task / "src" / "n.py", NEXT_STUB)
    commit(toy, "next tests", cwd=task)
    T.write(task / S.SWEEP_REL, S.sweep_text())  # triple is already implemented: vacuous for this task
    rc, out = S.h_task(toy, "next", "redgate")
    assert rc == 1, f"the red gate accepted a sweep that passes on the stubs (exit {rc}):\n{out}"
    assert "already pass against the stubs" in out and "test_br1_sweep" in out, out


# --- 2: only this task's own [sweep] tags ------------------------------------------------------------
LEGACY = T.HOOK + '''

def test_legacy_double_sweep():
    """BR-1 [sweep]: an earlier task's cheap sweep, kept in the suite"""
    from src.m import double
    for x in range(5):
        assert double(x) == 2 * x
'''


def legacy_task(base: Path, tmp_path: Path) -> tuple:
    """A toy repo whose main branch holds tests/test_legacy.py with an earlier task's `BR-1 [sweep]` tag, and a
    task `next` (BR-1 [Invariant]) in Build that edits that file."""
    toy = S.clone(base, "build", tmp_path / "t")
    T.write(toy.repo / "tests" / "test_legacy.py", LEGACY)
    toy.git("add", "tests/test_legacy.py", cwd=toy.repo)
    toy.git("commit", "-qm", "legacy sweep", cwd=toy.repo)
    task = rules_task_to_build(toy, "next")
    T.write(task / "src" / "n.py", NEXT_STUB)
    T.write(task / S.SWEEP_REL, S.sweep_text())  # src.t isn't on main: fails on the stubs
    return toy, task


def test_r2_2_old_tag_in_edited_file_accepted(base, tmp_path):
    """RV-37.11: the task appends an untagged AC-1 test to tests/test_legacy.py, which already holds an earlier
    task's `BR-1 [sweep]` line -> the red gate passes."""
    toy, task = legacy_task(base, tmp_path)
    p = task / "tests" / "test_legacy.py"
    T.write(p, p.read_text(encoding="utf-8") + '\n\ndef test_next():\n    """AC-1"""\n'
                                                '    from src.n import quad\n    assert quad(2) == 8\n')
    commit(toy, "next tests", cwd=task)
    rc, out = S.h_task(toy, "next", "redgate")
    assert rc == 0, f"the red gate refused an earlier task's [sweep] tag (exit {rc}):\n{out}"


def test_r2_2_new_tag_in_edited_file_refused(base, tmp_path):
    """RV-37.11: a `BR-1 [sweep]` line this task adds to tests/test_legacy.py -> refused, naming the file."""
    toy, task = legacy_task(base, tmp_path)
    p = task / "tests" / "test_legacy.py"
    T.write(p, p.read_text(encoding="utf-8") + '\n\ndef test_next_sweep():\n    """AC-1 BR-1 [sweep]: new"""\n'
                                                '    from src.n import quad\n    assert quad(2) == 8\n')
    commit(toy, "next tests", cwd=task)
    rc, out = S.h_task(toy, "next", "redgate")
    assert rc == 1, f"the red gate accepted a new [sweep] tag in a tracked test (exit {rc}):\n{out}"
    assert "tests/test_legacy.py" in out and "[in-suite]" in out, out


# --- 3: verify checks test files added after the red gate --------------------------------------------
def test_r2_3_verify_refuses_tag_in_test_added_after_redgate(base, tmp_path):
    """RV-37.12: a tracked test file tagged `BR-1 [sweep]`, added after the red gate -> verify fails, naming it."""
    toy = S.green(base, tmp_path / "t")
    T.write(toy.task / "tests" / "test_extra.py",
            T.HOOK + '\n\ndef test_extra_sweep():\n    """BR-1 [sweep]: late"""\n    from src.t import triple\n'
                     '    assert triple(1) == 3\n')
    commit(toy, "extra")
    rc, out = toy.h("verify")
    assert rc == 1, f"verify passed with a [sweep] tag in a test added after the red gate:\n{out}"
    assert any("tests/test_extra.py" in l and "BR-1" in l and l.lstrip().startswith("- ✗") for l in out.splitlines()), out


# --- 4: docs on probe promote ------------------------------------------------------------------------
PROMOTE_DOCS = [ROOT / "README.md", ROOT / "plugins" / "light-harness" / "skills" / "task-implement" / "SKILL.md",
                ROOT / "plugins" / "light-harness" / "skills" / "task-review" / "SKILL.md"]


@pytest.mark.parametrize("doc", PROMOTE_DOCS, ids=lambda p: p.parent.name if p.name == "SKILL.md" else p.name)
def test_r2_4_promote_docs_need_probe_id(doc):
    """RV-37.13: the promote instructions ask for the probe's own id, not "the probe's or its issue's id"."""
    lines = [l for l in doc.read_text(encoding="utf-8").splitlines() if "probe promote" in l]
    assert lines, doc
    for l in lines:
        assert "or its issue" not in l and "probe or its issue" not in l, l
    assert any("probe's id" in l or "probe's own id" in l for l in lines), lines


# --- 5: leak detection -------------------------------------------------------------------------------
def test_r2_5_leak_check_anchored(monkeypatch):
    """RV-37.14: a project folder `packages/light-harness/sweeps/` isn't the task's sweep folder; the dotted
    `.light-harness/sweeps` (by classname or by junit file) is."""
    monkeypatch.setattr(H, "LAST_FILES", {"a::t": "packages/light-harness/sweeps/a.test.js",
                                          "b::t": "C:/w/.tasks/x/.light-harness/sweeps/b.test.js",
                                          "c::t": "./.light-harness/sweeps/c.test.js"})
    results = {"packages/light-harness/sweeps/x.test.js::t": "passed", "pkg.light-harness.sweeps.y::t": "passed",
               "a::t": "passed", "b::t": "passed", "c::t": "passed",
               "light-harness.sweeps.test_z::t": "passed", ".light-harness.sweeps.test_w::t": "passed"}
    assert H.suite_ran_sweeps(results) == sorted(
        ["b::t", "c::t", "light-harness.sweeps.test_z::t", ".light-harness.sweeps.test_w::t"])


def test_r2_5_readme_names_undetectable_reports():
    """RV-37.14: the README says jest-junit's default report can't be checked, so the folder must be excluded."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    para = next(l for l in text.splitlines() if l.startswith("- **Sweeps are task evidence"))
    assert "jest-junit" in para and "node --test" in para, para


# --- 6: sweep-run's kill path ------------------------------------------------------------------------
def test_r2_6_empty_child_start_is_dead():
    """RV-37.15: a sweep lock whose holder is gone and whose child has no start time isn't kept alive by the
    child's pid (here: this very process, which is alive)."""
    import os
    rec = {"pid": 0, "start": "x", "child_pid": os.getpid(), "child_start": ""}
    assert not H.sweep_holder_alive(rec)


def test_r2_6_interrupt_kills_the_tree(monkeypatch, tmp_path):
    """RV-37.15: Ctrl-C while sweep-run waits -> the command's whole tree is killed (kill_tree on its pid)."""
    isolate(monkeypatch, tmp_path / "machine")
    killed = []

    class Fake:
        pid = 424242

        def __init__(self, *a, **kw):
            self.calls = 0

        def wait(self, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise KeyboardInterrupt
            return -9

        def kill(self):
            pass

        def poll(self):
            return None

    monkeypatch.setattr(H.subprocess, "Popen", Fake)
    monkeypatch.setattr(H, "kill_tree", lambda pid: killed.append(pid))
    with pytest.raises(KeyboardInterrupt):
        H.cmd_sweep_run(argparse.Namespace(command=["--", "anything"]))
    assert killed == [424242], killed
