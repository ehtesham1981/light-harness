# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Toy tasks for the scoped red gate (issue #31). A plain module, not conftest.py (a protected file).

Builds on lh_toy (the `Toy` driver, `clone()`, `make_plugin()`), with repos whose runner honours the
file arguments the harness passes, so a test can tell which files a gate ran:

- "py": a real pytest suite behind `run_pytest.py`, a thin wrapper that runs `python -m pytest` with the
  arguments it got and appends `{"argv": [...], "ids": [...]}` (its arguments and the ids in the junit
  file pytest wrote) to the file named by `LHT_ARGV`, when that is set. Existing tests: `tests/test_a.py`
  (`test_old`) and `tests/test_b.py` (`test_b_old`; `test_b_legacy`, which pytest skips once
  `src/legacy.py` is gone).
- "fake": a deterministic runner `run_files.py` shaped like `node --test {files}`: it runs the Python test
  files named on its command line (all of tests/test_*.py when none is named), writes a pytest-like junit
  file and logs its argv the same way. Its argument parsing is deliberately simple: every argument that
  doesn't start with `-` is a file, `--junitxml=<path>` names the junit file, and any other option is
  ignored (so an option's value must be joined with `=`, never a separate argument). A test that raises an
  exception named `Skipped` is skipped; a file that fails to import is a collection error (exit 2).
  Existing tests: `tests/test_old.py`, `tests/test_other.py`; plus `tests/helpers.py` (no tests).
  "fake-nobase" is the same runner with no tests at all before the task (with test_cmd_files set, an
  empty baseline is recorded, #56). "fake-skip" adds `tests/test_plat.py::test_posix_only`, an existing
  test that always skips (like a platform-specific skip, #56).
- "node": a real `node --test` suite (only built where node is installed). Every node test file appends
  its own name to `LHT_ARGV` when it is loaded, so a test can see which files a gate ran.

A snapshot per flavour is built once per pytest session (memoised in pytest's base temp folder): the plan
approved, then status Build (so the baseline of existing passing tests is recorded), before any task test
is written. Each test clones it and writes its own task tests and stubs.

Flavours: `<kind>-scoped` sets `test_cmd_files`; `<kind>-default` doesn't; `py-default-base` is py-default
on the base-commit harness (tests/base_harness), the oracle for "default mode is the same as today";
`fake-scoped-inv` / `fake-scoped-pres` add an [Invariant] / [Preservation] rule BR-2 (with its §8.4 sweep
entry) to the contract.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import lh_toy as T

PYTEST_WRAPPER = r'''"""Runs pytest with these arguments; logs them and the reported test ids to LHT_ARGV (issue #31 tests)."""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

args = sys.argv[1:]
# only pytest's own plugins (junitxml is built in): installed third-party plugins can't change the run
env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
rc = subprocess.call([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args], env=env)
log = os.environ.get("LHT_ARGV")
if log:
    junit = next((a.split("=", 1)[1] for a in args if a.startswith("--junitxml=")), None)
    ids = []
    if junit and os.path.exists(junit):
        ids = sorted(tc.get("classname", "") + "::" + tc.get("name", "")
                     for tc in ET.parse(junit).getroot().iter("testcase"))
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": args, "ids": ids}) + "\n")
sys.exit(rc)
'''

FILES_RUNNER = r'''"""A deterministic runner shaped like `node --test {files}` (issue #31 tests): runs the Python test files
named on its command line (all of tests/test_*.py when none), writes a pytest-like junit file and logs its
argv and the ids it ran to LHT_ARGV."""
import importlib.util
import json
import os
import sys
from xml.sax.saxutils import quoteattr


def main(argv):
    junit = next((a.split("=", 1)[1] for a in argv if a.startswith("--junitxml=")), None)
    files = [a for a in argv if not a.startswith("-")]
    if not files:
        files = sorted("tests/" + f for f in os.listdir("tests") if f.startswith("test_") and f.endswith(".py"))
    sys.path.insert(0, os.getcwd())
    cases, errors = [], []
    for path in files:
        rel = os.path.relpath(path).replace(os.sep, "/") if os.path.isabs(path) else path
        name = rel[:-3].replace("/", ".")
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception as e:
            errors.append("%s: %s: %s" % (rel, type(e).__name__, e))
            continue
        for key, fn in list(vars(mod).items()):
            if key.startswith("test_") and callable(fn):
                try:
                    fn()
                    cases.append((name, key, "passed", ""))
                except Exception as e:
                    kind = "skipped" if type(e).__name__ == "Skipped" else "failed"
                    cases.append((name, key, kind, "%s: %s" % (type(e).__name__, e)))
    for e in errors:
        print("files: ERROR collecting " + e)
    for mod, fn, outcome, msg in cases:
        print("files: %s::%s %s" % (mod, fn, outcome))
    failed = sum(c[2] == "failed" for c in cases)
    rc = 2 if errors else 5 if not cases else 1 if failed else 0
    if junit and not errors:
        with open(junit, "w", encoding="utf-8") as fh:
            fh.write('<?xml version="1.0" encoding="utf-8"?>\n<testsuites><testsuite name="files">')
            for mod, fn, outcome, msg in cases:
                child = {"failed": "<failure message=%s/>" % quoteattr(msg),
                         "skipped": "<skipped message=%s/>" % quoteattr(msg)}.get(outcome, "")
                fh.write("<testcase classname=%s name=%s>%s</testcase>" % (quoteattr(mod), quoteattr(fn), child))
            fh.write("</testsuite></testsuites>\n")
    log = os.environ.get("LHT_ARGV")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "ids": sorted("%s::%s" % (c[0], c[1]) for c in cases)}) + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''

M_PY = "def double(x):\n    return x + x\n"
PY_TEST_A = '''from src.m import double


def test_old():
    assert double(2) == 4
'''
PY_TEST_B = '''import pytest

from src.m import double


def test_b_old():
    assert double(3) == 6


def test_b_legacy():
    legacy = pytest.importorskip("src.legacy")
    assert legacy.LEGACY is True
'''
FAKE_OLD = '''from src.m import double


def test_double():
    assert double(2) == 4
'''
HELPERS = "def two():\n    return 2\n"
FAKE_PLATFORM_SKIP = '''class Skipped(Exception):
    pass


def test_posix_only():
    raise Skipped("needs POSIX signals")
'''
FAKE_OTHER = '''from src.m import double


def test_other():
    assert double(5) == 10
'''
# node: every test file says it was loaded (LHT_ARGV), so a test can see which files a gate ran
NODE_MARK = ("const fs = require('node:fs');\n"
             "if (process.env.LHT_ARGV) fs.appendFileSync(process.env.LHT_ARGV, "
             "JSON.stringify({loaded: require('node:path').basename(__filename)}) + '\\n');\n")
NODE_HEAD = "const test = require('node:test');\nconst assert = require('node:assert');\n" + NODE_MARK
NODE_M = "module.exports.double = (x) => x + x;\n"
NODE_OLD = NODE_HEAD + ("const { double } = require('../src/m.js');\n"
                        "test('old double', () => { assert.strictEqual(double(2), 4); });\n")
NODE_OTHER = NODE_HEAD + ("const { double } = require('../src/m.js');\n"
                          "test('other double', () => { assert.strictEqual(double(5), 10); });\n")
NODE_JUNIT = "--test-reporter-destination=.light-harness/junit.xml"

PRES_RULE = ("- BR-1: <rule, stated precisely enough to test>",
             "- BR-1: triple(2) is 6\n"
             "- BR-2 [Preservation]: double(x) gives the result it gave at the base commit for every int x\n"
             "  - Input space: ints from -50 to 50\n"
             "  - Otherwise: reject non-integer inputs before calling double\n"
             "  - Oracle: x + x, as src/m.double computes it at the base commit\n"
             "  - Unacceptable failure: any other result\n"
             "  - Allowed changes: none")
# `[in-suite]` (issue #37): these cheap sweeps stay in the tracked test file, which the plan allows only when
# its §8.4 entry says so (a task's sweeps otherwise live in .light-harness/sweeps/).
PRES_STRATEGY = ("- AC-1 → <unit / integration test description, examples used>",
                 "- AC-1 → tests/test_t.py: EX-1\n"
                 "  - BR-2 [sweep] [in-suite] test_br2_sweep: every int in the range\n"
                 "    - generator: ints from -50 to 50, all of them\n"
                 "    - oracle: x + x")
INV_RULE = ("- BR-1: <rule, stated precisely enough to test>",
            "- BR-1: triple(2) is 6\n"
            "- BR-2 [Invariant]: triple(x) is a multiple of 3 for every int x\n"
            "  - Input space: ints from -50 to 50\n"
            "  - Otherwise: reject non-integer inputs before calling triple\n"
            "  - Oracle: triple(x) % 3 == 0\n"
            "  - Unacceptable failure: any result that is not a multiple of 3\n"
            "  - Allowed changes: none")
INV_STRATEGY = ("- AC-1 → <unit / integration test description, examples used>",
                "- AC-1 → tests/test_t.py: EX-1\n"
                "  - BR-2 [sweep] [in-suite] test_br2_sweep: every int in the range\n"
                "    - generator: ints from -50 to 50, all of them\n"
                "    - oracle: triple(x) % 3 == 0")


def _repo_files(kind: str) -> dict:
    if kind == "py":
        return {"pytest.ini": "[pytest]\n", "run_pytest.py": PYTEST_WRAPPER, "src/__init__.py": "",
                "src/m.py": M_PY, "src/legacy.py": "LEGACY = True\n", "tests/test_a.py": PY_TEST_A,
                "tests/test_b.py": PY_TEST_B}
    if kind == "fake":
        return {"run_files.py": FILES_RUNNER, "src/__init__.py": "", "src/m.py": M_PY,
                "tests/test_old.py": FAKE_OLD, "tests/test_other.py": FAKE_OTHER, "tests/helpers.py": HELPERS}
    if kind == "fake-skip":  # #56: an existing test that skips by design (e.g. on this platform)
        return {**_repo_files("fake"), "tests/test_plat.py": FAKE_PLATFORM_SKIP}
    if kind == "fake-nobase":
        return {"run_files.py": FILES_RUNNER, "src/__init__.py": "", "src/m.py": M_PY}
    if kind == "node":
        return {"src/m.js": NODE_M, "tests/old.test.js": NODE_OLD, "tests/other.test.js": NODE_OTHER}
    raise ValueError(kind)


def _config(kind: str, scoped: bool) -> dict:
    if kind == "py":
        cfg = {"test_cmd": ["python", "run_pytest.py", "-q"]}
        files = ["python", "run_pytest.py", "-q", "{files}"]
    elif kind in ("fake", "fake-nobase", "fake-skip"):
        cfg = {"test_cmd": ["python", "run_files.py", "--test"]}
        files = ["python", "run_files.py", "--test", "{files}"]
    else:  # node: reporter flags before the files (node takes everything after the first file as a file)
        cfg = {"test_cmd": ["node", "--test", "--test-reporter=junit", NODE_JUNIT], "junit_arg": ""}
        files = ["node", "--test", "--test-reporter=junit", NODE_JUNIT, "{files}"]
    if scoped:
        cfg["test_cmd_files"] = files
    return cfg


FLAVOURS = {
    # name: (repo kind, test_cmd_files set, plugin flavour, BR-2 rule kind or None)
    "py-scoped": ("py", True, "new", None),
    "py-default": ("py", False, "new", None),
    "py-default-base": ("py", False, "base", None),
    "fake-scoped": ("fake", True, "new", None),
    "fake-default": ("fake", False, "new", None),
    "fake-scoped-inv": ("fake", True, "new", "Invariant"),
    "fake-scoped-pres": ("fake", True, "new", "Preservation"),
    "fake-nobase-scoped": ("fake-nobase", True, "new", None),
    "fake-nobase-default": ("fake-nobase", False, "new", None),
    "fake-scoped-tfg": ("fake", True, "new", None),  # plus test_file_globs (#56), set before approval
    "fake-skip-scoped": ("fake-skip", True, "new", None),
    "fake-skip-default": ("fake-skip", False, "new", None),
    "node-scoped": ("node", True, "new", None),
}


def _build(root: Path, sandbox: Path, flavour: str) -> str:
    kind, scoped, plugin, rule = FLAVOURS[flavour]
    rules = {"Invariant": (INV_RULE, INV_STRATEGY), "Preservation": (PRES_RULE, PRES_STRATEGY)}.get(rule)
    toy = T.Toy(root / "live", sandbox, root / "machine")
    toy.root.mkdir(parents=True)
    T.make_plugin(toy.plugin, plugin)
    toy.repo.mkdir()
    toy.git("init", "-q", cwd=toy.repo)
    for path, text in _repo_files(kind).items():
        T.write(toy.repo / path, text)
    T.write(toy.repo / ".gitignore", ".env\n__pycache__/\n.pytest_cache/\n")
    toy.git("add", "-A", cwd=toy.repo)
    toy.git("commit", "-qm", "existing", cwd=toy.repo)
    toy.ok("start-task", T.SLUG, task=False)
    T.edit(toy.contract, "<one or two sentences: what outcome, for whom>", "Triple numbers",
           "| EX-1 | <input> | <expected> | <happy path / edge / error> |", "| EX-1 | 2 | 6 | happy |",
           "- AC-1: <Given … When … Then …>", "- AC-1: Given 2, then 6")
    if rules:
        T.edit(toy.contract, *rules[0])
    cfg = json.loads(toy.config.read_text(encoding="utf-8"))
    cfg.update(_config(kind, scoped))
    if flavour.endswith("-tfg"):
        cfg["test_file_globs"] = ["tests/test_*.py"]
    toy.config.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    toy.ok("set-status", "Initialize")
    T.edit(toy.contract, "| R-1 | <risk> | <L/M/H> | <L/M/H> | <mitigation> |", "| R-1 | none | L | L | none |",
           "| <area> | <change> | <who/what is affected> | <how to undo> |", "| src/t.py | new | none | delete |",
           "- <src/path/or/glob>", "- src/**\n- tests/**", "1. <step> (AC-1)", "1. triple (AC-1)")
    if rules:
        T.edit(toy.contract, *rules[1])
    toy.ok("set-status", "Plan")
    rc, out = toy.human("approve", "--name", "Human Approver")
    assert rc == 0, out
    toy.ok("set-status", "Build")  # records the baseline: the existing tests pass (none for fake-nobase)
    dest = root / "snap-build"
    shutil.copytree(toy.root, dest, symlinks=True, ignore=shutil.ignore_patterns("machine"))
    return str(dest)


def snapshot(base_temp: Path, flavour: str) -> str:
    """The Build snapshot of a flavour (see the module docstring), built once per pytest session."""
    root = Path(base_temp) / f"lhscoped-{flavour}"
    done = root / "done.json"
    if done.exists():
        return json.loads(done.read_text(encoding="utf-8"))
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    snap = _build(root, Path(base_temp), flavour)
    done.write_text(json.dumps(snap), encoding="utf-8")
    return snap


def task(base_temp: Path, flavour: str, dest: Path) -> T.Toy:
    """A clone of the flavour's Build snapshot in `dest`, logging runner argv to dest/argv.jsonl."""
    toy = T.clone(snapshot(base_temp, flavour), dest, Path(base_temp))
    toy.extra_env["LHT_ARGV"] = str(toy.root / "argv.jsonl")
    return toy


# --- per-test helpers ---------------------------------------------------------------------------
def put(toy: T.Toy, files: dict, msg: str = "change", commit: bool = True) -> None:
    """Write (text) or delete (None) files in the task worktree and commit (unless `commit` is False)."""
    for path, text in files.items():
        p = toy.task / path
        if text is None:
            p.unlink()
        else:
            T.write(p, text)
    if not commit:
        return
    toy.git("add", "-A")
    toy.git("commit", "-qm", msg)


def runs(toy: T.Toy) -> list:
    """The runner's log: one entry per suite run since the clone (argv and ids, or node's loaded files)."""
    p = toy.root / "argv.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def clear_runs(toy: T.Toy) -> None:
    (toy.root / "argv.jsonl").unlink(missing_ok=True)


def gate_file(toy: T.Toy, name: str):
    """A gate record (e.g. redgate.json) from the task's audit trail, parsed; None if absent."""
    r = subprocess.run(["git", "show", f"refs/light-harness/tasks/{T.SLUG}:{name}"], cwd=str(toy.repo),
                       env=toy.env(), capture_output=True)
    if r.returncode != 0:
        return None
    return json.loads(r.stdout.decode("utf-8"))


def baseline_passing(toy: T.Toy) -> list:
    return sorted((gate_file(toy, "baseline.json") or {}).get("passing", []))
