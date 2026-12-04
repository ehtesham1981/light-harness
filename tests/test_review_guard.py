# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""AC-10 / BR-13 (issue #22): the reviewer and the sweeper can't change the work. EX-11 (the guard blocks a
reviewer's Edit outside the contract) and EX-12 (`verdict pass` refuses when a tracked file changed after Review
began, line endings included).

Guard: `hook_guard.main()` runs in-process on a PreToolUse payload for a file in a toy task (tests/guard_lab.py),
with `block`/`decide` patched to raise. Verdict tree: a COPY of plugins/light-harness on the toy task of
tests/verdict_lab.py, whose repo has `.gitattributes` `*.sh text eol=lf` and a committed `scripts/a.sh`.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import hook_guard  # noqa: E402
import guard_lab as GL  # noqa: E402
import verdict_lab as VL  # noqa: E402

EXTRA = {".gitattributes": "*.sh text eol=lf\n", "scripts/a.sh": "#!/bin/sh\necho hi\n"}
FALLBACK = "(compared by git tree: line endings and the exec bit were not checked)"


def refusal(*paths: str) -> str:
    return (f"PASS refused: tracked files changed since Review began: {', '.join(paths)}. A reviewer or sweeper must "
            "not change the work: restore them, or record FAIL so the implementer handles them in Rework.")


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VL.Lab:
    base = tmp_path_factory.getbasetemp()
    return VL.build_template(tmp_path_factory.mktemp("lh22guard") / "lab", base, base / "lh22.gitconfig",
                             extra_files=EXTRA)


@pytest.fixture
def lab(template, tmp_path) -> VL.Lab:
    lab = template.clone(tmp_path / "lab")
    lab.counter.write_text("", encoding="utf-8")
    assert lab.stage() == "Build"
    return lab


# --- the guard (EX-11) --------------------------------------------------------------------------------------
@pytest.fixture
def guard_env(lab, monkeypatch):
    for k in list(os.environ):
        if k.upper() in VL.DROP_ENV or k.upper().startswith(VL.DROP_PREFIXES):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(lab.gitconfig))
    paths = GL.target_paths(lab.repo, lab.task, lab.root / "scratch")
    text = lab.text()

    def run(tool, target, agent, **ti):
        data = GL.payload(tool, target, paths, lab.task, text, agent)
        data["tool_input"].update(ti)
        return GL.call(hook_guard, data)
    return run


def test_ac10_ex11_reviewer_edit_of_test_blocked(guard_env):
    """AC-10 EX-11 BR-13: `light-harness:reviewer` Edit of tests/test_t.py is blocked with rule review-write and the
    reviewer's message, which names the contract; so are its Write to src/ and its Edit of .claude/settings.json."""
    want = ["block", "review-write", GL.REVIEWER_MSG]
    assert guard_env("Edit", "tests", "light-harness:reviewer") == want
    assert ".light-harness/contract.md" in want[2]
    assert guard_env("Write", "src", "light-harness:reviewer") == want
    assert guard_env("Edit", "claude", "light-harness:reviewer") == want
    assert guard_env("Write", "main", "light-harness:reviewer") == want


def test_ac10_reviewer_contract_rules_still_apply(guard_env):
    """AC-10 BR-13 (A8): the reviewer's Edit of §11 in the contract is allowed, its Edit of an owned block is still
    blocked as contract-owned, and its Edit of src/ is blocked as review-write."""
    assert guard_env("Edit", "contract", "light-harness:reviewer") == ["pass", "", ""]
    out = guard_env("Edit", "contract", "light-harness:reviewer", old_string="_Pending._", new_string="PASS")
    assert out[:2] == ["block", "contract-owned"], out
    assert guard_env("Edit", "src", "light-harness:reviewer") == ["block", "review-write", GL.REVIEWER_MSG]


@pytest.mark.parametrize("cmd", [
    'light-harness accept-follow-up RV-4 --name "A Person" --reason "defer"',
    'python3 /plugin/scripts/harness.py accept-follow-up RV-4 --name "A Person" --reason "defer"',
])
def test_follow_up_acceptance_is_human_only(guard_env, cmd):
    out = guard_env("Bash", "src", "reviewer", command=cmd)
    assert out[:2] == ["block", "human-only"], out


def test_ac10_sweeper_writes_only_outside_repo(guard_env):
    """AC-10 BR-13 (A8): `light-harness:sweeper` Write into the task folder (src/ and the contract) is blocked with
    review-write and the sweeper's message; its Write to a temp folder outside the repository passes."""
    want = ["block", "review-write", GL.SWEEPER_MSG]
    assert guard_env("Write", "src", "light-harness:sweeper") == want
    assert guard_env("Write", "contract", "light-harness:sweeper") == want
    assert guard_env("Write", "scratch", "light-harness:sweeper") == ["pass", "", ""]


@pytest.mark.parametrize("agent,role", [("reviewer", "reviewer"), ("sweeper", "sweeper"),
                                        ("light-harness:reviewer", "reviewer")])
def test_ac10_bare_names_tools_and_unchanged_reads(guard_env, agent, role):
    """AC-10 BR-13 (A8, R-1): bare `reviewer` and `sweeper` are handled like the namespaced names; MultiEdit and
    NotebookEdit are blocked like Write and Edit; Read and Bash keep the base guard's outcome."""
    msg = GL.REVIEWER_MSG if role == "reviewer" else GL.SWEEPER_MSG
    want = ["block", "review-write", msg]
    for tool in ("Write", "Edit", "NotebookEdit"):
        assert guard_env(tool, "src", agent) == want, tool
    assert guard_env("Write", "tests", agent) == want
    assert guard_env("Read", "src", agent) == ["pass", "", ""]
    assert guard_env("Bash", "src", agent) == ["pass", "", ""]
    assert guard_env("Bash", "contract", agent)[:2] == ["block", "harness-files"]
    assert guard_env("Read", "tests", agent) == ["pass", "", ""]


def test_ac10_multiedit_blocked(lab, guard_env):
    """AC-10 BR-13 (§8.2 WRITE_TOOLS): a MultiEdit by the reviewer of src/t.py is blocked with review-write; the same
    MultiEdit by the main session passes (Build)."""
    data = {"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": "MultiEdit", "cwd": str(lab.task),
            "tool_input": {"file_path": str(lab.task / "src" / "t.py"),
                           "edits": [{"old_string": "return", "new_string": "return  "}]}}
    assert GL.call(hook_guard, dict(data, agent_type="light-harness:reviewer")) == \
        ["block", "review-write", GL.REVIEWER_MSG]
    assert GL.call(hook_guard, dict(data, agent_type="reviewer")) == ["block", "review-write", GL.REVIEWER_MSG]
    assert GL.call(hook_guard, data) == ["pass", "", ""]


# --- the verdict tree (EX-12) --------------------------------------------------------------------------------
def to_review(lab: VL.Lab) -> None:
    rc, out, _ = lab.verify()
    assert rc == 0, out
    lab.ok("set-status", "Review")
    lab.resolve_review()


def assert_refused(lab: VL.Lab, *paths: str, fallback: bool = False) -> str:
    """`verdict pass` refused naming `paths`: the exact §8.2 message (raw comparison), or its head plus the
    git-tree note (fallback); no suite or probe run, still Review, no verdict written."""
    subjects = lab.trail_subjects()
    r = lab.verdict("pass")
    assert r["rc"] == 1, r["out"]
    if fallback:
        head = f"PASS refused: tracked files changed since Review began: {', '.join(paths)}"
        assert head in r["out"] and FALLBACK in r["out"], r["out"]
    else:
        assert refusal(*paths) in r["out"] and FALLBACK not in r["out"], r["out"]
    assert r["runs"] == 0 and r["probe_runs"] == 0, f"the refused pass ran the suite {r['runs']}x"
    assert lab.stage() == "Review" and lab.block("verdict") == "_Pending._"
    assert not any(s.startswith("harness: verdict") for s in lab.trail_subjects()[len(subjects):])
    return r["out"]


def test_ac10_ex12_crlf_rewrite_refuses_pass(lab):
    """AC-10 EX-12 BR-13 (R-2): after `set-status Review`, scripts/a.sh (`*.sh text eol=lf`) rewritten from LF to
    CRLF makes `verdict pass` refuse, naming scripts/a.sh, with no suite run, status still Review and no verdict
    written; written back as LF, the pass goes through."""
    to_review(lab)
    a = lab.task / "scripts" / "a.sh"
    lf = a.read_bytes()
    assert b"\r" not in lf
    a.write_bytes(lf.replace(b"\n", b"\r\n"))
    assert_refused(lab, "scripts/a.sh")
    a.write_bytes(lf)
    r = lab.verdict("pass")
    assert r["rc"] == 0 and lab.stage() == "Done", r["out"]


def test_ac10_untracked_file_and_exec_bit_refused(lab):
    """AC-10 BR-13 (R-2): a new untracked file (src/new.py) is refused, named; with it removed, an exec-bit flip on
    scripts/a.sh is refused (asserted where os.name != 'nt'); with everything restored the pass goes through."""
    to_review(lab)
    new = lab.task / "src" / "new.py"
    VL.write(new, "X = 1\n")
    assert_refused(lab, "src/new.py")
    new.unlink()
    a = lab.task / "scripts" / "a.sh"
    if os.name != "nt":
        mode = a.stat().st_mode
        os.chmod(a, mode | 0o111)
        assert_refused(lab, "scripts/a.sh")
        os.chmod(a, mode)
    r = lab.verdict("pass")
    assert r["rc"] == 0 and lab.stage() == "Done", r["out"]


def test_ac10_two_changes_named_in_order(lab):
    """AC-10 BR-13: two changed paths (a CRLF rewrite and a new file) are both named, sorted."""
    to_review(lab)
    a = lab.task / "scripts" / "a.sh"
    a.write_bytes(a.read_bytes().replace(b"\n", b"\r\n"))
    VL.write(lab.task / "notes.txt", "scratch\n")
    assert_refused(lab, "notes.txt", "scripts/a.sh")


def test_ac10_cache_dirs_ignored_and_untouched_tree_passes(lab):
    """AC-10 BR-13 (A9, R-3): a file under src/__pycache__/ written during Review is not a change; the untouched
    tree passes, and its verdict block ends with `Review round: 1`."""
    to_review(lab)
    VL.write(lab.task / "src" / "__pycache__" / "t.cpython-312.pyc", "compiled")
    r = lab.verdict("pass")
    assert r["rc"] == 0 and lab.stage() == "Done", r["out"]
    assert "tracked files changed" not in r["out"]
    assert [l.rstrip() for l in lab.block("verdict").splitlines()][-1] == "Review round: 1", lab.block("verdict")


def test_ac10_fail_with_changed_file_lists_it(lab):
    """AC-10 BR-13 (Q5): `verdict fail` with a changed file still goes to Rework and its block lists
    `Changed since Review began: scripts/a.sh`."""
    to_review(lab)
    VL.edit(lab.contract, "| RV-1 | Low | Resolved", "| RV-1 | Low | Open")
    a = lab.task / "scripts" / "a.sh"
    a.write_bytes(a.read_bytes().replace(b"\n", b"\r\n"))
    rc, out = lab.h("verdict", "fail")
    assert rc == 0 and lab.stage() == "Rework", out
    lines = [l.rstrip() for l in lab.block("verdict").splitlines()]
    assert "Changed since Review began: scripts/a.sh" in lines, lines


def _git_in(lab: VL.Lab, args: list, data: bytes | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=str(lab.repo), env=lab.env(), input=data, capture_output=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return r.stdout.decode("utf-8", "replace")


def forge_review_record(lab: VL.Lab, how: str) -> None:
    """Rewrite the newest `harness: review-requested` commit (the trail's tip) without its review-tree.json, or
    with an unreadable one; same parents, same subject."""
    sha = lab.ref_sha()
    assert _git_in(lab, ["log", "-1", "--format=%s", sha]).strip() == "harness: review-requested"
    parents = _git_in(lab, ["rev-list", "--parents", "-n", "1", sha]).split()[1:]
    entries = [l for l in _git_in(lab, ["ls-tree", sha]).splitlines() if not l.endswith("\treview-tree.json")]
    if how == "corrupt":
        blob = _git_in(lab, ["hash-object", "-w", "--stdin"], b"{not json").strip()
        entries.append(f"100644 blob {blob}\treview-tree.json")
    tree = _git_in(lab, ["mktree"], ("\n".join(entries) + "\n").encode("utf-8")).strip()
    args = ["commit-tree", tree, "-m", "harness: review-requested"]
    for p in parents:
        args += ["-p", p]
    new = _git_in(lab, args).strip()
    _git_in(lab, ["update-ref", VL.REF, new, sha])


@pytest.mark.parametrize("how", ["missing", "corrupt"])
def test_ac10_record_missing_falls_back_to_git_tree(lab, how):
    """AC-10 BR-13 (A9): a Review entered without a readable review-tree.json (removed, or unreadable, through a
    forged trail) is compared by git tree: a content edit of src/t.py is refused, named, and the message says line
    endings and the exec bit weren't checked."""
    to_review(lab)
    forge_review_record(lab, how)
    lab.code(VL.IMPL2)
    assert_refused(lab, "src/t.py", fallback=True)
