# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Run the guard hook's `main()` in-process on one PreToolUse payload (issue #22), and the BR-15 input space.

Shared by tests/test_review_guard.py and tests/test_guard_agent_preservation.py, and run by the BR-15 base
side in a child process whose `hook_guard` comes from tests/base_22/. This module imports nothing from the
plugin, so it never decides which `harness` a process loads.

An outcome is [kind, rule, message]: kind is pass (exit 0, no decision), allow, ask or block; rule and message
are "" when there are none. `block` and `decide` are patched to raise, so nothing is printed, nothing exits and
no telemetry is written.
"""
from __future__ import annotations

import io
import json
import shlex
import sys
from pathlib import Path


class _Blocked(Exception):
    def __init__(self, msg, rule):
        super().__init__(msg)
        self.msg, self.rule = msg, rule


class _Decided(Exception):
    def __init__(self, decision, reason, rule):
        super().__init__(reason)
        self.decision, self.reason, self.rule = decision, reason, rule


def call(mod, payload: dict) -> list:
    """[kind, rule, message] for `mod.main()` reading `payload` as its hook input."""
    def fake_block(msg, rule):
        raise _Blocked(msg, rule)

    def fake_decide(decision, reason, rule=""):
        raise _Decided(decision, reason, rule)

    h = mod.H
    saved = (sys.stdin, mod.block, mod.decide, dict(mod.CTX), h.ROOT)
    sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode("utf-8")), encoding="utf-8")
    mod.block, mod.decide = fake_block, fake_decide
    mod.CTX.clear()
    try:
        mod.main()
    except _Blocked as e:
        return ["block", e.rule, e.msg]
    except _Decided as e:
        return [e.decision, e.rule or "", e.reason]
    except SystemExit as e:
        if e.code in (0, None):
            return ["pass", "", ""]
        return ["exit", str(e.code), ""]
    finally:
        sys.stdin, mod.block, mod.decide = saved[0], saved[1], saved[2]
        mod.CTX.clear()
        mod.CTX.update(saved[3])
        h.set_root(saved[4])
    return ["returned", "", ""]   # main() must never return normally


# --- the BR-15 input space ------------------------------------------------------------------------------
NON_REVIEW_AGENTS = [None, "light-harness:explorer", "explorer", "light-harness:test-author", "general-purpose",
                     "code-reviewer", "light-harness:sweeper-x", "Reviewer"]
REVIEW_AGENTS = ["light-harness:reviewer", "reviewer", "light-harness:sweeper", "sweeper"]
ROLE = {"light-harness:reviewer": "reviewer", "reviewer": "reviewer",
        "light-harness:sweeper": "sweeper", "sweeper": "sweeper"}
TOOLS = ["Write", "Edit", "NotebookEdit", "Bash", "Read"]
WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}
TARGETS = ["contract", "src", "tests", "claude", "scratch", "main"]
STAGES = ["Build", "Review"]

REVIEWER_MSG = ("the reviewer edits only the task's contract (.light-harness/contract.md, §11). Keep sweep scripts "
                "and notes in a temp folder outside the repository.")
SWEEPER_MSG = "the sweeper writes only its own scripts and report, in a temp folder outside the repository."


def target_paths(repo: Path, task: Path, scratch: Path) -> dict:
    return {"contract": task / ".light-harness" / "contract.md", "src": task / "src" / "t.py",
            "tests": task / "tests" / "test_t.py", "claude": task / ".claude" / "settings.json",
            "scratch": scratch / "notes.py", "main": repo / "src" / "m.py"}


def payload(tool: str, target: str, paths: dict, task: Path, contract_text: str, agent=None) -> dict:
    """The hook input of one cell. Writes to the contract keep its owned blocks (a legitimate §11 edit)."""
    p = paths[target]
    if tool == "Write":
        content = (contract_text.replace("<reviewer's overall assessment", "Swept BR-1; no differences. <x", 1)
                   if target == "contract" else "X = 1\n")
        ti = {"file_path": str(p), "content": content}
    elif tool == "Edit":
        ti = ({"file_path": str(p), "old_string": "<reviewer's overall assessment", "new_string": "Swept BR-1"}
              if target == "contract" else {"file_path": str(p), "old_string": "return", "new_string": "return  "})
    elif tool == "NotebookEdit":
        ti = {"notebook_path": str(p), "cell_id": "c1", "new_source": "x = 1"}
    elif tool == "Bash":
        ti = {"command": "printf x > " + shlex.quote(p.as_posix())}
    else:
        ti = {"file_path": str(p)}
    data = {"session_id": "s-br15", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti,
            "cwd": str(task)}
    if agent is not None:
        data["agent_type"] = agent
        data["agent_id"] = "a-1"
    return data


def cells() -> list:
    """The agent-independent cells (tool x target x stage), in a fixed order."""
    return [(tool, target, stage) for stage in STAGES for tool in TOOLS for target in TARGETS]


def cell_name(agent, tool, target, stage) -> str:
    return f"agent={agent or '-'}|tool={tool}|target={target}|stage={stage}"


BASE_CHILD = r"""
import json, sys
from pathlib import Path
base, tests, spec = Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3]
sys.path.insert(0, str(base))
import hook_guard
import harness
for m in (hook_guard, harness):
    if Path(m.__file__).resolve().parent != base:
        sys.exit(f"{m.__name__} was loaded from {m.__file__}, not {base}; refusing to compare")
sys.path.append(tests)
import guard_lab
with open(spec, encoding="utf-8") as f:
    payloads = json.load(f)
out = [guard_lab.call(hook_guard, p) for p in payloads]
print("BASE-GUARD " + str(Path(harness.__file__).resolve()))
with open(spec + ".out", "w", encoding="utf-8") as f:
    json.dump(out, f)
"""
