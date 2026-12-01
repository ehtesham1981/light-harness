# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Issue #37 rule 2: sweeps never run in parallel. A machine-wide sweep lock (`slot_dir()/sweep.lock`, a holder
record) makes sweep runs wait for each other (`waiting for the sweep lock: …`); a dead holder's lock is taken
over; `light-harness sweep-run -- <cmd>` runs any command under it and passes its exit code through; verify's
sweep pass is its own `suite` event (scope "sweep") after the full one; saved probes run one at a time.

Acceptance item covered: "No two sweep processes run at once on the machine, including review sweepers."
Every child runs with tests/lh_machine.py's machine_env, so the slot folder (and the sweep lock) live in
pytest's temp folder.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import harness as H  # noqa: E402
import lh_sweep as S  # noqa: E402
import lh_toy as T  # noqa: E402
from lh_machine import isolate, machine_env  # noqa: E402

WAIT_LINE = "waiting for the sweep lock:"

TIMED = r'''import sys, time
log, name, secs = sys.argv[1], sys.argv[2], float(sys.argv[3])
with open(log, "a", encoding="utf-8") as f:
    f.write("start %s %r\n" % (name, time.time()))
time.sleep(secs)
with open(log, "a", encoding="utf-8") as f:
    f.write("end %s %r\n" % (name, time.time()))
'''


GATED = r'''import os, sys, time
log, name, go = sys.argv[1], sys.argv[2], sys.argv[3]
with open(log, "a", encoding="utf-8") as f:
    f.write("start %s %r\n" % (name, time.time()))
end = time.time() + 90
while not os.path.exists(go) and time.time() < end:  # hold until the test says go (or give up)
    time.sleep(0.05)
with open(log, "a", encoding="utf-8") as f:
    f.write("end %s %r\n" % (name, time.time()))
'''
MARK_ENV = "LHT_SWEEP_RUN_MARK"


@pytest.fixture
def box(monkeypatch, tmp_path):
    """A throwaway machine (this process too) and a mini repo to run `sweep-run` in."""
    machine = tmp_path / "machine"
    isolate(monkeypatch, machine)
    repo = T.mini_repo(tmp_path / "repo")
    script = tmp_path / "gated.py"
    script.write_text(GATED, encoding="utf-8")
    return {"machine": machine, "repo": repo, "script": script, "log": tmp_path / "times.log", "tmp": tmp_path}


def sweep_run_cmd(*cmd: str) -> list:
    return [sys.executable, str(SCRIPTS / "harness.py"), "sweep-run", *cmd]


def env_for(box) -> dict:
    env = T.Toy(box["tmp"], box["tmp"], box["machine"]).env()
    env.update(machine_env(box["machine"]))
    env[MARK_ENV] = "inherited-ok"
    return env


def start(box, *cmd: str, out: Path) -> subprocess.Popen:
    f = open(out, "wb")
    p = subprocess.Popen(sweep_run_cmd(*cmd), cwd=str(box["repo"]), env=env_for(box), stdout=f,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    p._lht_out = f  # noqa: SLF001 - closed by finish()
    return p


def finish(p: subprocess.Popen, timeout: float = 60) -> int:
    try:
        return p.wait(timeout=timeout)
    finally:
        p._lht_out.close()  # noqa: SLF001


def run(box, *cmd: str, timeout: float = 60) -> tuple:
    r = subprocess.run(sweep_run_cmd(*cmd), cwd=str(box["repo"]), env=env_for(box), capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def intervals(log: Path) -> dict:
    out = {}
    for line in log.read_text(encoding="utf-8").splitlines():
        kind, name, t = line.split(" ", 2)
        out.setdefault(name, {})[kind] = float(t)
    return out


def holder(pid: int, start: str) -> dict:
    return {"pid": pid, "start": start, "repo": "other-repo", "task": "other", "gate": "verify",
            "since": time.time() - 5}


def sweep_lock() -> Path:
    return H.slot_dir() / "sweep.lock"


# --- sweep-run ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("code", [0, 7])
def test_rule2_sweep_run_passes_exit_code(box, code):
    """Rule 2 (sweep-run): runs the command in the current folder, with the inherited environment, and exits
    with its exit code."""
    rc, out = run(box, "--", sys.executable, "-c",
                  "import os, sys; print('ran in [' + os.path.normcase(os.path.realpath(os.getcwd())) + ']'); "
                  f"print('mark=' + os.environ.get({MARK_ENV!r}, '')); sys.exit({code})")
    assert rc == code, f"sweep-run exit {rc}:\n{out}"
    assert f"ran in [{os.path.normcase(os.path.realpath(box['repo']))}]" in out, out
    assert "mark=inherited-ok" in out, out


def test_rule2_guard_does_not_auto_allow_sweep_run():
    """Rule 2 (guard): `sweep-run` runs arbitrary code, so the guard doesn't skip the prompt for it."""
    import guard_scenarios as GS
    import hook_guard
    assert GS.outcome(hook_guard, "light-harness sweep-run -- python x.py") != ["allow"]


@pytest.mark.parametrize("args", [[], ["--"]], ids=["nothing", "dashes-only"])
def test_rule2_sweep_run_empty_is_usage_error(box, args):
    """Rule 2 (sweep-run): an empty command is a usage error (exit 2) of sweep-run itself, not an unknown
    command."""
    rc, out = run(box, *args)
    assert rc == 2, out
    assert "invalid choice" not in out, out


def test_rule2_live_holder_makes_sweep_run_wait(box):
    """Rule 2 (sweep lock): while a live process holds the sweep lock, sweep-run waits (printing a line that
    starts `waiting for the sweep lock:`) and doesn't run its command; once the holder is gone it runs."""
    sl = T.sleeper(120)
    try:
        T.wait_for(lambda: H.proc_start(sl.pid), 10)
        T.write_json(sweep_lock(), holder(sl.pid, str(H.proc_start(sl.pid) or "")))
        marker = box["tmp"] / "ran.txt"
        out = box["tmp"] / "out.txt"
        p = start(box, "--", sys.executable, "-c", f"open({str(marker)!r}, 'w').write('x')", out=out)
        try:
            T.wait_for(lambda: WAIT_LINE in out.read_bytes().decode("utf-8", "replace") or p.poll() is not None, 20)
            text = out.read_bytes().decode("utf-8", "replace")
            assert p.poll() is None, f"sweep-run didn't wait for the live holder (exit {p.poll()}):\n{text}"
            assert any(l.startswith(WAIT_LINE) for l in text.splitlines()), text
            assert not marker.exists(), "the command ran while another process held the sweep lock"
        finally:
            T.kill_pid(sl.pid)
            sl.wait(timeout=30)
        rc = finish(p, 90)
        assert rc == 0, out.read_bytes().decode("utf-8", "replace")
        assert marker.exists(), "sweep-run never ran its command after the holder died"
    finally:
        if sl.poll() is None:
            T.kill_pid(sl.pid)


def test_rule2_dead_holder_is_taken_over(box):
    """Rule 2 (sweep lock): a lock whose holder is no longer running is taken over at once; the lock is
    released afterwards, so the next sweep-run doesn't wait either."""
    sl = T.sleeper(30)
    T.wait_for(lambda: H.proc_start(sl.pid), 10)
    rec = holder(sl.pid, str(H.proc_start(sl.pid) or "x"))
    T.kill_pid(sl.pid)
    sl.wait(timeout=30)
    T.write_json(sweep_lock(), rec)
    t0 = time.monotonic()
    rc, out = run(box, "--", sys.executable, "-c", "print('first')", timeout=60)
    assert rc == 0 and "first" in out, out
    rc, out2 = run(box, "--", sys.executable, "-c", "print('second')", timeout=60)
    assert rc == 0 and "second" in out2, out2
    assert WAIT_LINE not in out + out2
    assert time.monotonic() - t0 < 30


def test_rule2_two_sweep_runs_never_overlap(box):
    """Rule 2 / acceptance: r1's command starts and holds until told to go; r2 is started only then, and must
    wait (printing the waiting line) instead of starting its command; after go, the logged [start, end]
    intervals don't overlap."""
    outs = [box["tmp"] / f"out{i}.txt" for i in (1, 2)]
    go = box["tmp"] / "go"
    log = box["log"]
    has = lambda s: log.exists() and s in log.read_text(encoding="utf-8")  # noqa: E731
    ps = [start(box, "--", sys.executable, str(box["script"]), str(log), "r1", str(go), out=outs[0])]
    try:
        T.wait_for(lambda: has("start r1") or ps[0].poll() is not None, 30)
        assert has("start r1"), outs[0].read_bytes().decode("utf-8", "replace")
        ps.append(start(box, "--", sys.executable, str(box["script"]), str(log), "r2", str(go), out=outs[1]))
        T.wait_for(lambda: WAIT_LINE in outs[1].read_bytes().decode("utf-8", "replace")
                   or has("start r2") or ps[1].poll() is not None, 30)
    finally:
        go.write_text("go", encoding="utf-8")
    rcs = [finish(p, 120) for p in ps]
    texts = [o.read_bytes().decode("utf-8", "replace") for o in outs]
    assert rcs == [0, 0], texts
    iv = intervals(box["log"])
    assert set(iv) == {"r1", "r2"}, iv
    (a, b) = sorted((v["start"], v["end"]) for v in iv.values())
    assert a[1] <= b[0], f"sweep runs overlapped: {iv}"
    assert any(WAIT_LINE in t for t in texts), texts


# --- verify's sweep pass -------------------------------------------------------------------------------
def test_rule2_verify_records_sweep_pass_after_full(tmp_path_factory, tmp_path):
    """Rule 2 (verify): the sweeps run as their own pass after the regression suite: the verify adds a `suite`
    event with scope "full" and then one with scope "sweep" (same gate)."""
    base = tmp_path_factory.getbasetemp()
    toy = S.green(base, tmp_path / "t")
    n = len(toy.suite_records())
    rc, out = toy.h("verify")
    assert rc == 0, out
    recs = [(r.get("gate"), r.get("scope")) for r in toy.suite_records()[n:]]
    assert recs == [("verify", "full"), ("verify", "sweep")], recs


def gate_waits_for_holder(monkeypatch, toy: T.Toy, *args: str) -> None:
    """A live process holds the sweep lock; `light-harness <args>` started in the background prints the
    waiting line and doesn't run the sweep while the holder lives; once it is killed the gate passes and the
    sweep has run."""
    isolate(monkeypatch, toy.machine)                    # this process sees the toy's slot folder
    sl = T.sleeper(180)
    out = toy.root / "gate.out"
    try:
        T.wait_for(lambda: H.proc_start(sl.pid), 10)
        T.write_json(sweep_lock(), holder(sl.pid, str(H.proc_start(sl.pid) or "")))
        n = S.sweep_runs(toy)
        with open(out, "wb") as f:
            p = subprocess.Popen(toy._cmd(args), cwd=str(toy.repo), env=toy.env(), stdout=f,
                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            text = lambda: out.read_bytes().decode("utf-8", "replace")  # noqa: E731
            T.wait_for(lambda: WAIT_LINE in text() or p.poll() is not None, 60)
            assert p.poll() is None, f"`{' '.join(args)}` didn't wait for the sweep lock (exit {p.poll()}):\n{text()}"
            assert any(l.startswith(WAIT_LINE) for l in text().splitlines()), text()
            time.sleep(1.0)
            assert S.sweep_runs(toy) == n, "the sweep ran while another process held the sweep lock"
            T.kill_pid(sl.pid)
            sl.wait(timeout=30)
            rc = p.wait(timeout=180)
        finally:
            if p.poll() is None:
                T.kill_pid(p.pid)
        assert rc == 0, text()
        assert S.sweep_runs(toy) > n, "the gate never ran the sweep after the holder died"
    finally:
        if sl.poll() is None:
            T.kill_pid(sl.pid)


def test_rule2_verify_takes_the_sweep_lock(monkeypatch, tmp_path_factory, tmp_path):
    """Rule 2 / acceptance: verify's sweep pass runs under the machine-wide sweep lock."""
    toy = S.green(tmp_path_factory.getbasetemp(), tmp_path / "t")
    gate_waits_for_holder(monkeypatch, toy, "verify")


def test_rule2_redgate_takes_the_sweep_lock(monkeypatch, tmp_path_factory, tmp_path):
    """Rule 2 / acceptance: the red gate's sweep pass runs under the machine-wide sweep lock."""
    toy = S.clone(tmp_path_factory.getbasetemp(), "build", tmp_path / "t")
    S.write_sweep(toy)
    gate_waits_for_holder(monkeypatch, toy, "redgate")


# --- saved probes ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [{"parallel": 4}, {"parallel": 3}, {"parallel": 1}, {}], ids=["4", "3", "1", "none"])
def test_rule2_probe_workers_is_one(raw):
    """Rule 2: probe_workers() is always 1 (saved probes run one at a time), whatever `parallel` says."""
    assert H.probe_workers(raw) == 1


def test_rule2_parallel_still_accepted():
    """Rule 2: `parallel` is still accepted and clamped 1..4 by parallel_limit (unchanged)."""
    assert [H.parallel_limit({"parallel": v}) for v in (0, 1, 4, 9)] == [1, 1, 4, 4]


def test_rule2_saved_probes_run_one_at_a_time(tmp_path_factory, tmp_path):
    """Rule 2: two saved probes (config `parallel` 3, from the template) run by `probe run` don't overlap."""
    base = tmp_path_factory.getbasetemp()
    toy = T.clone(T.chain(base)["green"], tmp_path / "t", base)
    log = tmp_path / "probes.log"
    for iid in ("RV-1", "RV-2"):
        p = tmp_path / f"probe_{iid}.py"
        p.write_text(f"import sys\nsys.argv[1:] = [{str(log)!r}, {iid!r}, '2.0']\n" + TIMED, encoding="utf-8")
        toy.ok("probe", "add", str(p), "--issue", iid, "--run", f'"{sys.executable}" {{file}} {{base}}')
    log.unlink()
    rc, out = toy.h("probe", "run")
    assert rc == 0, out
    iv = intervals(log)
    assert set(iv) == {"RV-1", "RV-2"}, iv
    (a, b) = sorted((v["start"], v["end"]) for v in iv.values())
    assert a[1] <= b[0], f"saved probes overlapped: {iv}"
