# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for guard sh preservation."""
from __future__ import annotations

import pytest

from test_guard_sh_preservation import (
    _ac1_br1_unencodable_paths,
    bash_key,
    br1_check,
    br1_golden,
    br2_check,
    br4_check,
    files_key,
    G,
    json,
    SILENT,
)


@pytest.mark.sweep
def test_ac1_br1_sweep_golden_in_step():
    """AC-1 BR-1 [sweep]: (the sweep's oracle is in step) the golden has one base outcome per BR-1 scenario, for
    exactly the scenarios guard_sh_scenarios builds, and known base facts sit at the right keys: EX-2 (`.env`,
    `.env.local` blocked as `env-file`), EX-3 (`.env.example` allowed), EX-4 (Edit in Draft blocked as `stage`),
    EX-5 (`git status` allowed with a JSON decision) and EX-7 (allowed at base)."""
    scs, at = br1_golden()
    assert len(G.scenarios_files()) == 6 * 23 * 5 + 6 * 23 * 9 == 1932
    n_cmds = len(G.bash_commands())
    assert n_cmds >= 195 and len(G.scenarios_bash()) == n_cmds * 3 * 2
    assert len({G.key(sc) for sc in scs}) == len(scs)
    for name in (".env", ".env.local"):
        tid = {".env": "env", ".env.local": "env_local"}[name]
        code, so, se, ev = at[files_key("Read", tid)]
        assert (code, so) == (2, ""), (name, code, se)
        assert se == f"[light-harness] Blocked: {name} holds secrets and isn't read during a task; ask the human " \
                     "for what you need."
        assert [(e["event"], e["decision"], e["rule"], e["tool"], e.get("session")) for e in json.loads(ev)] == \
            [("guard", "block", "env-file", "Read", "<S>")]
    for tid in ("env_example", "env_sample", "env_template", "ENV", "xenv", "envrc", "src", "space_unicode"):
        assert at[files_key("Read", tid)] == SILENT, tid
    assert at[files_key("Read", "env_example_local")][0] == 2
    code, so, se, ev = at[files_key("Edit", "src", "Draft")]
    assert code == 2 and "status is Draft" in se and json.loads(ev)[0]["rule"] == "stage"
    assert at[files_key("Edit", "src", "Build")] == SILENT
    code, so, se, ev = at[bash_key(G.EX5)]
    assert code == 0 and json.loads(so)["hookSpecificOutput"]["permissionDecision"] == "allow" and ev == "[]"
    for cwd in G.BASH_CWDS:
        for shape in G.BASH_SHAPES:
            assert at[bash_key(G.EX7, cwd, shape)] == SILENT, (cwd, shape)
    ref = at[bash_key(G.EX7_REFERENCE)]
    assert ref[0] == 2 and ref[2] == G.TELEMETRY_MSG and json.loads(ref[3])[0]["rule"] == "telemetry-settings"
    for status in G.STATUSES:
        for tool in G.FILE_TOOLS:
            assert at[files_key(tool, "outside", status)] == SILENT
            assert at[files_key(tool, "notask", status)] == SILENT
    # Q-6: the crashes the allowance is for exist only in malformed shapes, never in the Claude Code shape
    assert not [sc for sc in scs if sc.get("shape") == "cc" and at[G.key(sc)][0] not in (0, 2)]


@pytest.mark.sweep
def test_ac1_br1_sweep_matches_base(tmp_path_factory):
    """AC-1 BR-1 [sweep]: every BR-1 scenario keeps its base-commit outcome through the new guard.sh: exit code,
    decision JSON, stderr and the normalised `guard` telemetry event. The space: (1) tool {Read, Edit, Write,
    MultiEdit, NotebookEdit, Glob} x 23 targets (ordinary, every .env variant incl. `.ENV`, `x.env`, `.envrc`,
    `.env.example.local`, a spaced/unicode path, a relative path, the contract's owned and unowned parts,
    config.json, junit.xml, .light-harness-base/, a test, .claude/agents/, .git/light-harness/, the main
    checkout, outside any repo, a repo with no task) x 5 statuses, Claude Code shape (690); (2) the same in Build
    x 9 JSON shapes (spaced, reversed keys, pretty, `\\/`, `\\u002e`, other separators, no tool_input, null
    tool_input, truncated) (1,242); (3) ~210 Bash commands (selftest guard lists, EX-5, EX-7 and near misses,
    120 from the guard corpus with Random(24), 25 byte-fidelity commands) x cwd {task, main, outside} x
    {Claude Code, spaced}. Every scenario runs with a usable record; parts (1) and compact (3) run again with no
    record (the fallback search). Allowed changes: EX-7 (blocked as `telemetry-settings`) and Q-6 (a base crash
    may exit 0). Both directions are reported."""
    br1_check(tmp_path_factory)


@pytest.mark.sweep
def test_ac1_br1_sweep_unencodable_paths(tmp_path_factory):
    """AC-1 BR-1 [sweep] (part 4, RV-9's class, F-15, R-15): calls whose path or cwd can't be encoded keep their
    base-commit outcome (exit code, permissionDecision, rule). Full cross product (scenarios_unencodable()):
    Read, Edit and Write `file_path` x bad character {\\u0000 everywhere; \\ud800, \\udfff, \\udc80 on POSIX} x
    position {after `.env.local`, after `.env`, inside `src/a?.py`, in a folder `s?/a.py`, in a `.env?/x` folder}
    x status {Draft, Build}; Bash with cwd `<task>/s?` x {a human-only `light-harness` command with --task build,
    `git status`, `light-harness status --task build`, `git push`, `cp x .light-harness/contract.md`} x status
    {Draft, Build}. Every case runs with a usable record and again with none (fallback search): 80 runs on
    Windows, 320 on POSIX. Oracle: tests/golden/guard_sh_rv9_base.json (base guard.sh, from the baseline
    export). No allowed change: base's exit 1 crashes stay exit 1, base's blocks stay blocks. Both directions are
    reported."""
    _ac1_br1_unencodable_paths(tmp_path_factory, lambda cases: range(len(cases)))


@pytest.mark.sweep
def test_ac2_br2_sweep_fail_closed(tmp_path_factory):
    """AC-2 BR-2 [sweep] EX-6 EX-8: the guard fails closed. Full cross product: tool {Read, Edit, Bash, Glob} x
    target {ordinary file in a task, `.env` in a task, a repo with no task, a folder outside any repo} x
    interpreter state {usable record, recorded then deleted, not executable (POSIX), stubs exiting 1 / 127 / 3,
    another OS's path, not recorded, empty record, record ending in CRLF, interpreter modified after the record;
    re-plan: record unreadable (mode 000, POSIX, RV-12), py/ read-only so the .run.* files can't be created
    (POSIX, F-18), a stub that prints `junk` and exits 1, a stub that runs the real hook_guard.py and then exits 1
    (RV-11), a stub killed by SIGKILL after writing stdout and stderr} x PATH {python3 3.9+, only old Pythons,
    none} (768 runs on POSIX, 624 on Windows). Oracle (property): in a task repo with no usable interpreter and no
    3.9+ on PATH, exit 2, base's exact message on stderr and empty stdout; outside a task repo, exit 0 with no
    output and no interpreter started; otherwise the BR-1 golden outcome, compared on exit code, stdout and
    normalised stderr (so a failing record never adds stdout or stderr), with events as a set. Allowed change
    (Q-5): an ordinary Read with an unchanged executable record that can't start (the stubs) may exit 0."""
    br2_check(tmp_path_factory)


@pytest.mark.sweep
def test_ac4_br4_sweep_fast_path_is_safe(tmp_path_factory):
    """AC-4 BR-4 [sweep]: the shell's Read fast path decides only inputs the base hook_guard.py allows silently.
    3,000 hook stdins from random.Random(24) over the BR-4 input space (key order, whitespace, escapes `\\\\`
    `\\/` `\\"` `\\u002e` `\\u0065` and \\u-escaped non-ASCII in file_path/cwd, 24 basenames incl. `.ENV`, `.Env`,
    `x.env`, `.envrc`, `.env.`, `.env.example.local`, `.env.EXAMPLE`, unicode, spaces and quotes, tool_name
    {Read, read, Edit, Write, NotebookEdit, Bash, missing, duplicated either way, nested in tool_input}, value
    types of tool_input/file_path/cwd, notebook_path, truncation, appended/prepended text, BOM, NUL, garbage).
    The record points at a recording fake interpreter (and a recording python3 is first on PATH), so a run that
    starts no Python took the fast path. Oracle: base hook_guard.py per input (golden `br4` table). Property:
    fast path taken => base exit 0, no stdout, no event. Every input: outcome = base, except Q-6 (a base crash
    may exit 0; raw NUL input may now be judged, which may only block or ask, and bash's "ignored null byte"
    warning on stderr is ignored)."""
    br4_check(tmp_path_factory)
