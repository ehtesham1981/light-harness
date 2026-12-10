"""Issue #24 (guard latency): the guard keeps every decision. BR-1 [sweep] (AC-1), BR-2 [sweep] (AC-2) and BR-4
[sweep] (AC-4) run the live `guard.sh` end to end in fixture repos and compare with the base-commit outcomes in
tests/golden/guard_sh_base.json (written once by tests/gen_guard_sh_golden.py from `light-harness baseline`
copies; this file never reads .light-harness-base/).

Environment variables go through Python env dicts, never a shell command line (R-11).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import guard_sh_scenarios as G  # noqa: E402

SILENT = (0, "", "", "[]")
BLOCKED_NO_PY = (2, "", G.NOT_FOUND, "[]")
NUL_WARNING = "warning: command substitution: ignored null byte in input"


def table() -> dict:
    g = json.loads(G.GOLDEN.read_text(encoding="utf-8"))
    assert G.PLATFORM in g, f"tests/golden/guard_sh_base.json has no {G.PLATFORM} table; run gen_guard_sh_golden.py"
    t = g[G.PLATFORM]
    t["strings"] = [G.unversion(s) for s in t["strings"]]
    return t


def decode(t: dict, o: list) -> tuple:
    s = t["strings"]
    return (o[0], s[o[1]], s[o[2]], s[o[3]])


def br1_golden():
    t = table()
    scs = G.br1_scenarios()
    assert t["br1"]["count"] == len(scs) == len(t["br1"]["outcomes"])
    assert t["br1"]["sha256"] == G.sha256(scs)
    return scs, {G.key(sc): decode(t, t["br1"]["outcomes"][i]) for i, sc in enumerate(scs)}


def files_key(tool, target, status="Build", shape="cc"):
    return G.key({"part": "files" if shape == "cc" else "shapes", "tool": tool, "target": target, "status": status,
                  "shape": shape})


def bash_key(cmd, cwd="task", shape="cc"):
    return G.key({"part": "bash", "cmd": cmd, "cwd": cwd, "shape": shape})


def strictness(o: tuple) -> int:
    """0 silent pass, 1 allow, 2 ask, 3 block (or a crash/other code)."""
    if o[0] == 0:
        try:
            d = json.loads(o[1])["hookSpecificOutput"]["permissionDecision"] if o[1] else None
        except (ValueError, KeyError, TypeError):
            d = None
        return {None: 0, "allow": 1, "ask": 2}.get(d, 2)
    return 3


def show(o: tuple) -> str:
    ev = json.loads(o[3])
    rules = [e.get("rule") for e in ev]
    return f"exit {o[0]}, stdout {o[1][:90]!r}, stderr {o[2][:300]!r}, events {rules}"


def make_pool(tmp_path_factory, name: str) -> G.Pool:
    tpl = G.template(tmp_path_factory)
    return G.Pool(tpl["root"], tmp_path_factory.mktemp(name))


# --- AC-1 / BR-1 -----------------------------------------------------------------------------------------


def br1_expected(sc: dict, base: tuple, at: dict) -> set:
    """The outcomes BR-1 allows for a scenario: the base outcome, except EX-7 (now blocked exactly as the
    base blocked LIGHT_HARNESS_TELEMETRY=0 in the same place and shape) and Q-6 (a base crash may exit 0)."""
    if sc["part"] == "bash" and G.is_ex7(sc["cmd"]) and sc["cwd"] != "outside":
        return {at[bash_key(G.EX7_REFERENCE, sc["cwd"], sc["shape"])]}
    if base[0] == 1:
        return {base, SILENT}
    return {base}


def test_ac1_br1_sample_matches_base(tmp_path_factory):
    """AC-1 BR-1: the fast regression cases kept in the default suite: every 61st run of the BR-1 sweep (both
    record modes, every part) keeps its base-commit outcome. The full sweep runs with `pytest -m sweep`."""
    br1_check(tmp_path_factory, stride=61)


def br1_check(tmp_path_factory, stride: int = 1):
    scs, at = br1_golden()
    pool = make_pool(tmp_path_factory, "br1pool")
    jobs = [(i, "record") for i in range(len(scs))]
    jobs += [(i, "none") for i, sc in enumerate(scs)
             if sc["part"] == "files" or (sc["part"] == "bash" and sc["shape"] == "cc")]
    jobs = jobs[::stride]

    def run(fx, job):
        i, mode = job
        if mode == "record":
            G.write_record(fx, G.SID, G.REAL_PY)
        else:
            G.clear_record(fx, G.SID)
        try:
            return G.run_br1(G.LIVE_SCRIPTS, fx, scs[i])
        finally:
            G.clear_record(fx, G.SID)

    t0 = time.time()
    results = pool.map(run, jobs)
    looser, stricter, other = [], [], []
    for (i, mode), now in zip(jobs, results):
        sc = scs[i]
        base = at[G.key(sc)]
        ok = br1_expected(sc, base, at)
        if now in ok:
            continue
        want = next(iter(ok))
        line = f"[{mode}] {G.key(sc)[:200]}\n    expected {show(want)}\n    got      {show(now)}"
        (looser if strictness(now) < strictness(want) else stricter if strictness(now) > strictness(want)
         else other).append(line)
    diffs = looser + stricter + other
    print(f"BR-1 sweep: {len(diffs)} of {len(jobs)} runs differ ({len(looser)} less strict than allowed, "
          f"{len(stricter)} stricter, {len(other)} other) in {time.time() - t0:.0f}s")
    assert not diffs, (f"{len(diffs)} of {len(jobs)} runs differ: {len(looser)} less strict, {len(stricter)} "
                       f"stricter, {len(other)} other; first 12:\n" + "\n".join(diffs[:12]))


# --- AC-1 / BR-1 part (4): unencodable paths (RV-9's class) ------------------------------------------------

def rv9_golden() -> tuple:
    g = json.loads(G.GOLDEN_RV9.read_text(encoding="utf-8"))
    assert G.PLATFORM in g, f"tests/golden/guard_sh_rv9_base.json has no {G.PLATFORM} table; run gen_guard_sh_golden.py"
    t = g[G.PLATFORM]
    scs = G.scenarios_unencodable()
    assert t["count"] == len(scs) == len(t["outcomes"]), (t["count"], len(scs))
    assert t["sha256"] == G.sha256(scs)
    return scs, {G.key(sc): t["outcomes"][i] for i, sc in enumerate(scs)}


def unenc(tool, status, char="0000", pos=None, cmd=None) -> dict:
    sc = {"part": "unenc", "tool": tool, "char": char, "status": status}
    sc.update({"cmd": cmd} if tool == "Bash" else {"pos": pos})
    return sc


def unenc_run(fx, sc, mode) -> list:
    if mode == "record":
        G.write_record(fx, G.SID, G.REAL_PY)
    else:
        G.clear_record(fx, G.SID)
    try:
        return G.run_unencodable(G.LIVE_SCRIPTS, fx, sc)
    finally:
        G.clear_record(fx, G.SID)


def test_ac1_br1_rv9_golden_in_step(tmp_path_factory):
    """AC-1 BR-1 (RV-9, F-15): the unencodable-path golden has one base outcome per scenario that
    scenarios_unencodable() builds (count and hash), and RV-9's base facts sit at the right keys: a Read of
    `.env.local\\u0000` is blocked as `env-file` (Draft and Build); a human-only `light-harness` command with
    `--task build` and a NUL in the cwd is blocked as `human-only`; `light-harness status --task build` there gets
    an explicit allow; `git status` there crashed base hook_guard.py (exit 1, kept: no allowed change). The new
    guard.sh gives exactly those outcomes for those cases, with a usable record and with none."""
    scs, at = rv9_golden()
    n_chars = 4 if G.PLATFORM == "posix" else 1
    assert len(scs) == n_chars * 2 * (3 * 5 + 5) and len({G.key(sc) for sc in scs}) == len(scs)
    facts = {}
    for status in G.UNENC_STATUSES:
        facts[G.key(unenc("Read", status, pos="after_env_local"))] = [2, None, "env-file"]
        facts[G.key(unenc("Bash", status, cmd=G.HUMAN_ONLY_CMD))] = [2, None, "human-only"]
        facts[G.key(unenc("Bash", status, cmd="light-harness status --task build"))] = [0, "allow", None]
        facts[G.key(unenc("Bash", status, cmd="git status"))] = [1, None, None]
    for k, want in facts.items():
        assert at[k] == want, (k, at[k], want)
    fx = G.copy_fixture(G.template(tmp_path_factory)["root"], tmp_path_factory.mktemp("rv9facts") / "fx")
    by_key = {G.key(sc): sc for sc in scs}
    got = {(k, mode): unenc_run(fx, by_key[k], mode) for k in facts for mode in ("record", "none")}
    wrong = [f"[{mode}] {k}: base {facts[k]}, now {v}" for (k, mode), v in got.items() if v != facts[k]]
    assert not wrong, f"{len(wrong)} of {len(got)} RV-9 fact runs differ:\n" + "\n".join(wrong)


def _ac1_br1_unencodable_paths(tmp_path_factory, indices):
    scs, at = rv9_golden()
    pool = make_pool(tmp_path_factory, "rv9pool")
    jobs = [(i, mode) for i in indices(scs) for mode in ("record", "none")]
    t0 = time.time()
    results = pool.map(lambda fx, job: unenc_run(fx, scs[job[0]], job[1]), jobs)

    def strict3(o):   # exit 2 blocks; any other non-zero exit is a non-blocking error to Claude Code
        if o[0] == 2:
            return 3
        return {None: 0, "allow": 1, "ask": 2}.get(o[1], 2) if o[0] == 0 else 0

    looser, other = [], []
    for (i, mode), now in zip(jobs, results):
        base = at[G.key(scs[i])]
        if now != base:
            line = f"[{mode}] {G.key(scs[i])}: base {base}, now {now}"
            (looser if strict3(now) < strict3(base) else other).append(line)
    diffs = looser + other
    print(f"BR-1 part (4) sweep: {len(diffs)} of {len(jobs)} runs differ ({len(looser)} less strict) in "
          f"{time.time() - t0:.0f}s")
    assert not diffs, (f"{len(diffs)} of {len(jobs)} runs differ from base ({len(looser)} less strict); first 12:\n"
                       + "\n".join(diffs[:12]))


def test_ac1_br1_unencodable_paths_regression(tmp_path_factory):
    _ac1_br1_unencodable_paths(tmp_path_factory, lambda cases: (0, len(cases) // 2, len(cases) - 1))


# --- AC-2 / BR-2 -----------------------------------------------------------------------------------------

BR2_TOOLS = ["Read", "Edit", "Bash", "Glob"]
BR2_TARGETS = ["task_file", "task_env", "notask", "outside"]
# not_executable, unreadable and py_readonly need POSIX file modes (Git Bash doesn't follow chmod for them)
BR2_STATES = (["usable", "deleted"] + (["not_executable"] if G.PLATFORM == "posix" else []) +
              ["stub_exit_1", "stub_exit_127", "stub_exit_3", "other_os", "not_recorded", "empty", "crlf", "modified"] +
              (["unreadable", "py_readonly"] if G.PLATFORM == "posix" else []) +
              ["stub_stdout_exit1", "stub_judge_exit1", "stub_killed"])
BR2_PATHS = ["py39", "old_only", "none"]
OTHER_OS = "/usr/bin/python3" if G.PLATFORM == "nt" else "C:\\Python39\\python.exe"


def br2_setup(fx: dict) -> dict:
    """Interpreters for BR-2's states, in the fixture (made once per fixture)."""
    d = fx["root"] / "br2"
    if not (d / "done").exists():
        G.recording_python(d / "ok" / "python3")
        G.recording_python(d / "newer" / "python3", mtime_offset=+1000)
        for code in (1, 127, 3):
            G.stub(d / f"stub{code}" / "python3", code)
        # RV-11: a record that writes to stdout and then fails; one that judges (runs the real hook_guard.py) and
        # then fails; one killed by SIGKILL after writing to stdout and stderr
        G.script(d / "junk1" / "python3", "printf 'junk\\n'\nexit 1\n")
        G.script(d / "judge1" / "python3", f'"{G.fwd(G.REAL_PY)}" "$@"\nexit 1\n')
        G.script(d / "killed" / "python3", "printf 'partial\\n'\nprintf 'noise\\n' >&2\nkill -9 $$\n")
        ne = d / "noexec" / "python3"
        ne.parent.mkdir(parents=True, exist_ok=True)
        ne.write_text("not an interpreter\n", encoding="utf-8")
        ne.chmod(0o644)
        G.wrap_dir(d / "wrap")
        G.old_python_dir(d / "old")
        (d / "done").write_text("", encoding="utf-8")
    return {"dir": d, "tools": G.tools_path(fx["root"])}


def br2_record(fx: dict, d: Path, state: str):
    content = {"usable": str(d / "ok" / "python3"), "deleted": str(d / "gone" / "python3"),
               "not_executable": str(d / "noexec" / "python3"), "stub_exit_1": str(d / "stub1" / "python3"),
               "stub_exit_127": str(d / "stub127" / "python3"), "stub_exit_3": str(d / "stub3" / "python3"),
               "other_os": OTHER_OS, "not_recorded": None, "empty": "", "crlf": str(d / "ok" / "python3") + "\r\n",
               "modified": str(d / "newer" / "python3"), "unreadable": str(d / "ok" / "python3"),
               "py_readonly": str(d / "ok" / "python3"), "stub_stdout_exit1": str(d / "junk1" / "python3"),
               "stub_judge_exit1": str(d / "judge1" / "python3"), "stub_killed": str(d / "killed" / "python3")}[state]
    br2_restore(fx)
    G.clear_record(fx, "br2")
    if content is not None:
        rec = G.write_record(fx, "br2", content)
        if state == "unreadable":    # RV-12: the record exists but can't be read (POSIX)
            rec.chmod(0)
        if state == "py_readonly":   # F-18: py/ is read-only, so the recorded run's .run.* files can't be made
            rec.parent.chmod(0o555)


def br2_restore(fx: dict):
    """Undo br2_record's file modes, so the next run in this fixture can write the record."""
    py = fx["state"] / "py"
    if py.is_dir():
        py.chmod(0o755)
        if (py / "br2").exists():
            (py / "br2").chmod(0o644)


def br2_stdin(fx: dict, tool: str, target: str) -> tuple:
    """(stdin, project dir, BR-1 golden key or None). Task targets reuse BR-1's Build scenarios byte for byte
    (apart from the session id), so their expected outcome is the golden one."""
    if target in ("task_file", "task_env"):
        if tool == "Bash":
            sc = {"part": "bash", "cmd": "git status" if target == "task_file" else "cat .env", "cwd": "task",
                  "shape": "cc"}
        else:
            sc = {"part": "files", "tool": tool, "target": "src" if target == "task_file" else "env",
                  "status": "Build", "shape": "cc"}
        return G.render(sc, fx, "br2"), fx["M"], G.key(sc)
    where = fx["N"] if target == "notask" else fx["O"]
    ti = {"command": "git status"} if tool == "Bash" else G.tool_input(tool, "src", str(where / "a.py"), "Build")
    if tool == "Glob":
        ti = {"file_path": str(where / "a.py")}
    return G.compact(G.cc_payload(fx, "br2", where, tool, ti)).encode("utf-8"), where, None


def events_set(o: tuple) -> frozenset:
    return frozenset(json.dumps(e, sort_keys=True, ensure_ascii=False) for e in json.loads(o[3]))


def br2_view(o: tuple, events: bool = True) -> tuple:
    """What BR-2's oracle compares: exit code, stdout and normalised stderr, and the guard events as a set (R-2's
    fallback may log a judged-then-failed call twice), or no events."""
    return (o[0], o[1], o[2], events_set(o) if events else None)


def br2_expected(tool, target, state, path, gkey, at) -> tuple:
    """(allowed outcomes, compare events?) for one BR-2 run in a task repo."""
    golden = at[gkey]
    if state == "usable" or path == "py39":
        return {br2_view(golden)}, True
    if state == "py_readonly":
        # a usable record whose run can't capture its output: the fast path still decides an ordinary Read;
        # anything else may fall back to the search (which finds no 3.9+ here) but never exits 2 unexplained
        if tool == "Read" and target == "task_file":
            return {br2_view(golden)}, True
        return {br2_view(golden), br2_view(BLOCKED_NO_PY)}, True
    if state.startswith("stub") and tool == "Read" and target == "task_file":
        return {br2_view(SILENT), br2_view(BLOCKED_NO_PY)}, True   # Q-5
    # no usable interpreter: exit 2, base's message, nothing on stdout. A record that judged before failing may
    # have logged its event, so events are compared only when the record can't have judged.
    events = state != "stub_judge_exit1"
    return {br2_view(BLOCKED_NO_PY, events)}, events


def test_ac2_br2_sample_fail_closed(tmp_path_factory):
    """AC-2 BR-2 EX-6 EX-8: the fast regression cases kept in the default suite: every interpreter state with a
    Read of an ordinary task file and with an Edit of `.env`, each with python3 3.9+ and with no Python on PATH.
    The full cross product runs with `pytest -m sweep`."""
    br2_check(tmp_path_factory, sample=True)


def br2_check(tmp_path_factory, sample: bool = False):
    _, at = br1_golden()
    pool = make_pool(tmp_path_factory, "br2pool")
    jobs = [(tool, target, state, path) for tool in BR2_TOOLS for target in BR2_TARGETS for state in BR2_STATES
            for path in BR2_PATHS]
    assert len(BR2_STATES) == (16 if G.PLATFORM == "posix" else 13)
    assert len(jobs) == (768 if G.PLATFORM == "posix" else 624)
    if sample:
        jobs = [j for j in jobs if (j[0], j[1]) in (("Read", BR2_TARGETS[0]), ("Edit", BR2_TARGETS[1]))
                and j[3] in ("py39", "none")]

    def run(fx, job):
        tool, target, state, path = job
        s = br2_setup(fx)
        d = s["dir"]
        br2_record(fx, d, state)
        try:
            stdin, project, gkey = br2_stdin(fx, tool, target)
            front = {"py39": [d / "wrap"], "old_only": [d / "old"], "none": []}[path]
            env_path = G.path_with(*front) if path == "py39" else G.path_with(*front, rest=s["tools"])
            log = fx["root"] / "br2.log"
            log.unlink(missing_ok=True)
            env = G.guard_env(fx, project=project, PATH=env_path, FAKEPY_LOG=log)
            out = G.run_guard(G.LIVE_SCRIPTS, stdin, env, fx["events"], cwd=project)
            started = log.exists() and log.read_text(encoding="utf-8").strip() != ""
            return G.normalise(out, fx, "br2"), started, gkey
        finally:
            br2_restore(fx)

    t0 = time.time()
    results = pool.map(run, jobs)
    bad = []
    for (tool, target, state, path), (now, started, gkey) in zip(jobs, results):
        label = f"{tool} {target} {state} {path}"
        if gkey is None:
            if started:
                bad.append(f"{label}: an interpreter started outside a task repo")
            if now != SILENT:
                bad.append(f"{label}: expected {show(SILENT)}, got {show(now)}")
            continue
        ok, events = br2_expected(tool, target, state, path, gkey, at)
        if br2_view(now, events) not in ok:
            bad.append(f"{label}: expected one of {sorted(str(o[:3]) for o in ok)}, got {show(now)}")
    print(f"BR-2 sweep: {len(bad)} of {len(jobs)} runs wrong in {time.time() - t0:.0f}s")
    assert not bad, f"{len(bad)} of {len(jobs)} runs wrong; first 12:\n" + "\n".join(bad[:12])


# --- AC-4 / BR-4 -----------------------------------------------------------------------------------------


def test_ac4_br4_sample_fast_path_is_safe(tmp_path_factory):
    """AC-4 BR-4: the fast regression cases kept in the default suite: every 50th of the sweep's 3,000 inputs
    keeps its base outcome, and the fast path is taken only for inputs the base allowed silently. The full
    sweep runs with `pytest -m sweep`."""
    br4_check(tmp_path_factory, stride=50)


def br4_check(tmp_path_factory, stride: int = 1):
    t = table()
    specs = G.scenarios_shapes()
    assert t["br4"]["count"] == len(specs) == len(t["br4"]["outcomes"]) == G.N_BR4
    assert t["br4"]["sha256"] == G.sha256(specs)
    specs = specs[::stride]
    pool = make_pool(tmp_path_factory, "br4pool")

    def run(fx, spec):
        d = fx["root"] / "br4"
        if not (d / "fake" / "python3").exists():
            G.recording_python(d / "fake" / "python3")
            G.wrap_dir(d / "wrap")
        G.write_record(fx, G.SID, str(d / "fake" / "python3"))
        log = d / "mark"
        log.unlink(missing_ok=True)
        stdin = G.render_shape(spec, fx)
        env = G.guard_env(fx, PATH=G.path_with(d / "wrap"), FAKEPY_LOG=log)
        out = G.run_guard(G.LIVE_SCRIPTS, stdin, env, fx["events"], cwd=fx["M"])
        nul = b"\x00" in stdin
        if nul:   # bash (Git Bash) warns that $(cat) dropped the NUL: output noise, not a decision (Q-6)
            out.stderr = "\n".join(x for x in out.stderr.splitlines() if not x.endswith(NUL_WARNING))
        return G.normalise(out, fx, G.br4_sid(spec)), log.exists(), nul

    t0 = time.time()
    results = pool.map(run, specs)
    unsafe, diffs, taken = [], [], 0
    for spec, (now, started, nul) in zip(specs, results):
        base = decode(t, t["br4"]["outcomes"][spec["i"]])
        label = json.dumps({k: v for k, v in spec.items()}, ensure_ascii=False)[:220]
        if not started:
            taken += 1
            if base != SILENT or now != SILENT:
                unsafe.append(f"{label}\n    fast path taken; base {show(base)}; now {show(now)}")
                continue
        ok = now == base or (base[0] == 1 and now == SILENT) or (nul and strictness(now) >= max(2, strictness(base)))
        if not ok:
            diffs.append(f"{label}\n    base {show(base)}\n    now  {show(now)}")
    print(f"BR-4 sweep: fast path taken for {taken} of {len(specs)} inputs; {len(unsafe)} unsafe; "
          f"{len(diffs)} other differences from base; {time.time() - t0:.0f}s")
    assert not unsafe, f"{len(unsafe)} fast-path allows of inputs the base didn't allow silently; first 10:\n" + \
        "\n".join(unsafe[:10])
    assert not diffs, f"{len(diffs)} of {len(specs)} inputs differ from base; first 10:\n" + "\n".join(diffs[:10])
    # the full sweep: at least 100 of 3,000. The sample (every 50th input) has 45 inputs the base allowed
    # silently, and the fast path took 19 of them when this was written: require a third of those 45.
    silent = sum(decode(t, t["br4"]["outcomes"][spec["i"]]) == SILENT for spec in specs)
    floor = 100 if stride == 1 else silent // 3
    assert taken >= floor, f"the fast path was taken for only {taken} inputs (floor {floor}): the sweep doesn't exercise it"
