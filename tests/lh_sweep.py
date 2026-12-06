# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Toy tasks with pre-#60 approvals for task-scoped sweeps (issue #37), on top of tests/lh_toy.py.

The sweep toy differs from lh_toy's in three ways:
- its config has `test_cmd_files: ["python3", "run_files.py", "{files}"]` (set before approval), and the repo
  holds `run_files.py`, a runner like `run_toy.py` that runs exactly the files it is given (same output and
  junit format; a test's classname is its path without the extension, `/` as `.`, leading dots dropped);
- §2 holds `BR-1 [Invariant]` (with its four parts) and §8.4 its `BR-1 [sweep]` entry, so the red gate needs
  a `BR-1 [sweep]`-tagged test;
- a test that raises an exception class named `Skipped` is reported as skipped (exit 0, junit `<skipped/>`);
- with `LHT_FILES_NO_JUNIT` set it writes no junit file (a reporter left out of `test_cmd_files`);
- the sweep (`SWEEP`, written to `.light-harness/sweeps/test_br1_sweep.py` by the tests) appends a line to
  the file named by `LHT_SWEEP_LOG` each time it runs (the run counter, outside the repo), and fails when
  `LHT_SWEEP_FAIL` is set.

Snapshots (memoised per pytest session): `plan` (approved, status Plan) and `build` (Build, tests/test_t.py
and the stub committed, no sweep yet). `green()` takes a clone of `build` to "red gate passed with the sweep,
implementation committed"; it is not memoised, because on the code before #37 the red gate refuses there and
each test should fail on its own assertion.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lh_toy as T  # noqa: E402

SWEEP_REL = ".light-harness/sweeps/test_br1_sweep.py"
SWEEP_ID_PART = "test_br1_sweep"
SWEEP_POLICY = "<!-- sweep-policy: opt-in -->"
REF = f"refs/light-harness/tasks/{T.SLUG}"

FILES_RUNNER = r'''"""Toy runner for chosen files: deterministic output, a junit file like pytest's."""
import importlib.util
import os
import sys
from xml.sax.saxutils import quoteattr


def main(argv):
    junit = next((a.split("=", 1)[1] for a in argv if a.startswith("--junitxml=")), None)
    files = [a for a in argv if not a.startswith("--")]
    sys.path.insert(0, os.getcwd())
    cases, errors = [], []
    for f in files:
        rel = os.path.relpath(f).replace(os.sep, "/") if os.path.isabs(f) else f.replace(os.sep, "/")
        name = rel[:-3].replace("/", ".").lstrip(".") if rel.endswith(".py") else rel.lstrip(".")
        spec = importlib.util.spec_from_file_location("lht_" + str(len(cases)) + "_" + name.replace(".", "_"), f)
        mod = importlib.util.module_from_spec(spec)
        try:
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
        print("toy-files: ERROR collecting " + e)
    for mod, fn, outcome, msg in cases:
        print("toy-files: %s::%s %s%s" % (mod, fn, outcome, " (%s)" % msg if msg else ""))
    counts = [(k, sum(c[2] == k for c in cases)) for k in ("passed", "failed", "skipped")]
    print("toy-files: " + ", ".join("%d %s" % (v, k) for k, v in counts) + ", %d errors" % len(errors))
    rc = 2 if errors else 5 if not cases else 1 if dict(counts)["failed"] else 0
    if junit and not errors and not os.environ.get("LHT_FILES_NO_JUNIT"):
        with open(junit, "w", encoding="utf-8") as fh:
            fh.write('<?xml version="1.0" encoding="utf-8"?>\n<testsuites><testsuite name="toy-files">')
            for mod, fn, outcome, msg in cases:
                child = {"failed": "<failure message=%s/>" % quoteattr(msg),
                         "skipped": "<skipped message=%s/>" % quoteattr(msg)}.get(outcome, "")
                fh.write("<testcase classname=%s name=%s>%s</testcase>" % (quoteattr(mod), quoteattr(fn), child))
            fh.write("</testsuite></testsuites>\n")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''

SWEEP = '''import os


def _log():
    p = os.environ.get("LHT_SWEEP_LOG")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write("sweep\\n")


def test_br1_sweep():
    """BR-1 [sweep]{extra}: triple(x) == 3 * x for every x in 0..49 (generator: range(50); oracle: 3 * x)"""
    _log()
    assert not os.environ.get("LHT_SWEEP_FAIL"), "sweep fail switch is on"
    from src.t import triple
    for x in range(50):
        assert triple(x) == 3 * x
'''

RULES = ("- BR-1 [Invariant]: triple(x) is 3 * x for every whole number x\n"
         "  - Input space: whole numbers 0..49\n"
         "  - Otherwise: reject values outside the supported range\n"
         "  - Oracle: 3 * x\n"
         "  - Unacceptable failure: any x where triple(x) != 3 * x\n"
         "  - Allowed changes: none")
STRATEGY = ("- AC-1 → tests/test_t.py::test_ac1 (EX-1)\n"
            f"- BR-1 [sweep] → {SWEEP_REL}::test_br1_sweep; generator: range(50); oracle: 3 * x")


def sweep_text(extra: str = "") -> str:
    return SWEEP.replace("{extra}", extra)


def write_sweep(toy: T.Toy, rel: str = SWEEP_REL, text: str | None = None) -> Path:
    p = toy.task / rel
    T.write(p, sweep_text() if text is None else text)
    return p


def sweep_log(toy: T.Toy) -> Path:
    return toy.root / "sweep.log"


def sweep_runs(toy: T.Toy) -> int:
    p = sweep_log(toy)
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


def use_log(toy: T.Toy) -> None:
    """Point the sweep's (and the saved probe's) run counter at this toy's own logs (outside the repo)."""
    toy.extra_env["LHT_SWEEP_LOG"] = str(sweep_log(toy))
    toy.extra_env["LHT_PROBE_LOG"] = str(toy.root / "probe.log")


COUNTING_PROBE = '''import os
p = os.environ.get("LHT_PROBE_LOG")
if p:
    with open(p, "a", encoding="utf-8") as f:
        f.write("probe\\n")
print("probe: ok")
'''


def probe_runs(toy: T.Toy) -> int:
    p = toy.root / "probe.log"
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


def add_issue_and_probe(toy: T.Toy) -> None:
    """Log RV-1 (Low, Open) in §11.2 and save a passing, counting probe RV-1.1 for it."""
    T.edit(toy.contract, T.SEP + "\n", T.SEP + "\n| RV-1 | Low | Open | src | timing: c1 | probe 1; "
           "Scope: outside; Impact: benign; Direction: more work | AC-1 |\n")
    p = toy.root / "probe_count.py"
    T.write(p, COUNTING_PROBE)
    toy.ok("probe", "add", str(p), "--issue", "RV-1", "--run", f'"{sys.executable}" {{file}} {{base}}')


def sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def trail_file(toy: T.Toy, name: str, ref: str = REF) -> str | None:
    rc, out = toy.run(["git", "show", f"{ref}:{name}"], cwd=toy.repo)
    return out if rc == 0 else None


def fill_plan(toy: T.Toy, contract: Path, rules: bool = True) -> None:
    """§1, §3, §4 (and §2/§8.4 with BR-1 when `rules`) of a fresh contract."""
    pairs = ["<one or two sentences: what outcome, for whom>", "Triple numbers",
             "| EX-1 | <input> | <expected> | <happy path / edge / error> |", "| EX-1 | 2 | 6 | happy |",
             "- AC-1: <Given … When … Then …>", "- AC-1: Given 2, then 6"]
    if rules:
        pairs += ["- BR-1: <rule, stated precisely enough to test>", RULES]
    T.edit(contract, *pairs)


def fill_explore(contract: Path, rules: bool = True) -> None:
    pairs = ["| R-1 | <risk> | <L/M/H> | <L/M/H> | <mitigation> |", "| R-1 | none | L | L | none |",
             "| <area> | <change> | <who/what is affected> | <how to undo> |", "| src/t.py | new | none | delete |",
             "- <src/path/or/glob>", "- src/**\n- tests/**", "1. <step> (AC-1)", "1. triple (AC-1)"]
    if rules:
        pairs += ["- AC-1 → <unit / integration test description, examples used>", STRATEGY]
    T.edit(contract, *pairs)


def seed_legacy_approval(toy: T.Toy, slug: str = T.SLUG) -> None:
    """Seed an in-flight pre-#60 approval without passing the new-plan gate with legacy syntax."""
    assert T.under(toy.repo, toy.sandbox) and not T.under(toy.repo, T.TASK_DIR)
    task = toy.repo / ".tasks" / slug
    script = r"""
import sys
sys.path.insert(0, sys.argv[1])
import harness as H
H.set_root(sys.argv[2])
text = H.contract().replace(sys.argv[3] + "\n", "", 1)
assert H.get_status(text) == "Initialize" and "[sweep]" in H.block("test-strategy", text)
H.CONTRACT.write_text(text, encoding=H.UTF8)
H.write_status("Plan")
plan = H.plan_hash()
H.set_block("approval", f"**Approved by:** Human Approver  \n**Plan hash:** `{plan}`")
H.write_status("Plan", "approved by Human Approver")
H.record(f"harness: plan-approved by Human Approver [plan:{plan}]")
"""
    rc, out = toy.run([sys.executable, "-c", script, str(toy.scripts), str(task), SWEEP_POLICY])
    assert rc == 0, out


def _build_chain(root: Path, sandbox: Path) -> dict:
    machine = root / "machine"
    toy = T.Toy(root / "live", sandbox, machine)
    toy.root.mkdir(parents=True)
    T.make_plugin(toy.plugin, "new")
    toy.repo.mkdir()
    toy.git("init", "-q", cwd=toy.repo)
    T.write(toy.repo / "src" / "__init__.py", "")
    T.write(toy.repo / "src" / "m.py", "def double(x):\n    return x + x\n")
    T.write(toy.repo / "run_toy.py", T.RUNNER)
    T.write(toy.repo / "run_files.py", FILES_RUNNER)
    T.write(toy.repo / "tests" / "test_old.py", T.OLD_TEST)
    T.write(toy.repo / ".gitignore", ".env\n")
    toy.git("add", "-A", cwd=toy.repo)
    toy.git("commit", "-qm", "existing", cwd=toy.repo)
    toy.ok("start-task", T.SLUG, task=False)
    fill_plan(toy, toy.contract)
    cfg = json.loads(toy.config.read_text(encoding="utf-8"))
    cfg["test_cmd"] = ["python3", "run_toy.py"]
    cfg["test_cmd_files"] = ["python3", "run_files.py", "{files}"]
    toy.config.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    toy.ok("set-status", "Initialize")
    fill_explore(toy.contract)
    seed_legacy_approval(toy)
    snaps = {}

    def snap(name):
        dest = root / f"snap-{name}"
        shutil.copytree(toy.root, dest, symlinks=True, ignore=shutil.ignore_patterns("machine"))
        snaps[name] = str(dest)

    snap("plan")
    toy.ok("set-status", "Build")
    T.write(toy.task / "tests" / "test_t.py", T.TASK_TEST)
    toy.code(T.STUB)
    toy.git("add", "-A")
    toy.git("commit", "-qm", "tests and stub")
    snap("build")
    return snaps


def chain(base_temp: Path) -> dict:
    """The sweep toy's `plan` and `build` snapshots, built once per pytest session."""
    base_temp = Path(base_temp)
    root = base_temp / "lhsweep"
    done = root / "done.json"
    if done.exists():
        return json.loads(done.read_text(encoding="utf-8"))
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    snaps = _build_chain(root, base_temp)
    done.write_text(json.dumps(snaps), encoding="utf-8")
    return snaps


def clone(base_temp: Path, name: str, dest: Path) -> T.Toy:
    toy = T.clone(chain(base_temp)[name], dest, Path(base_temp))
    use_log(toy)
    return toy


def redgate_with_sweep(toy: T.Toy) -> str:
    """From `build`: write the sweep, pass the red gate (asserted), return its output."""
    write_sweep(toy)
    rc, out = toy.h("redgate")
    assert rc == 0, f"the red gate refused a task whose BR-1 [sweep] lives in {SWEEP_REL} (exit {rc}):\n{out}"
    return out


def green(base_temp: Path, dest: Path) -> T.Toy:
    """A clone of `build` with the sweep written, the red gate passed and the implementation committed."""
    toy = clone(base_temp, "build", dest)
    redgate_with_sweep(toy)
    toy.code(T.IMPL)
    toy.git("add", "-A")
    toy.git("commit", "-qm", "triple")
    return toy


# --- a second task in the same toy repo -------------------------------------------------------------
def h_task(toy: T.Toy, slug: str, *args: str, human: bool = False) -> tuple:
    if human:
        cmd = [sys.executable, "-c", T.HUMAN_CODE, str(toy.scripts), *args, "--task", slug]
    else:
        cmd = [sys.executable, str(toy.scripts / "harness.py"), *args, "--task", slug]
    return toy.run(cmd)


def ok_task(toy: T.Toy, slug: str, *args: str, human: bool = False) -> str:
    rc, out = h_task(toy, slug, *args, human=human)
    assert rc == 0, f"`{' '.join(args)} --task {slug}` failed (exit {rc}):\n{out}"
    return out


def second_task_to_redgate(toy: T.Toy, slug: str, from_ref: str | None = None) -> tuple:
    """Start task `slug` in the toy repo (from `from_ref`), plan and approve it (no BR rules), write a failing
    test and a stub, run its red gate. Returns (task folder, red-gate exit code, output)."""
    args = ["start-task", slug] + (["--from", from_ref] if from_ref else [])
    rc, out = toy.run([sys.executable, str(toy.scripts / "harness.py"), *args])
    assert rc == 0, f"start-task {slug} failed (exit {rc}):\n{out}"
    task = toy.repo / ".tasks" / slug
    contract = task / ".light-harness" / "contract.md"
    cfg = json.loads((task / ".light-harness" / "config.json").read_text(encoding="utf-8"))
    cfg["test_cmd"] = ["python3", "run_toy.py"]              # (a task from HEAD starts with the template's)
    (task / ".light-harness" / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    fill_plan(toy, contract, rules=False)
    ok_task(toy, slug, "set-status", "Initialize")
    fill_explore(contract, rules=False)
    ok_task(toy, slug, "set-status", "Plan")
    ok_task(toy, slug, "approve", "--name", "Human Approver", human=True)
    ok_task(toy, slug, "set-status", "Build")
    T.write(task / "tests" / f"test_{slug.replace('-', '_')}.py",
            T.HOOK + '\n\ndef test_next():\n    """AC-1"""\n    from src.n import quad\n    assert quad(2) == 8\n')
    T.write(task / "src" / "n.py", "def quad(x):\n    raise NotImplementedError\n")
    T.write(task / ".gitignore", ".env\n")
    for a in (["add", "-A"], ["commit", "-qm", "next tests"]):
        r = subprocess.run(["git", *a], cwd=str(task), env=toy.env(), capture_output=True)
        assert r.returncode == 0, r.stderr
    rc, out = h_task(toy, slug, "redgate")
    return task, rc, out
