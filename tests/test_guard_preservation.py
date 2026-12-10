"""AC-4 / BR-6 (issue #23): outside the listed changes, `bash_rules` keeps its base-commit outcome for every
command in the BR-6 input space. The oracle is tests/golden/guard_base.json, written once by
tests/gen_guard_golden.py from the base-commit hook_guard.py; this test never reads .light-harness-base/."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import hook_guard  # noqa: E402
import guard_scenarios as GS  # noqa: E402

GOLDEN = HERE / "golden" / "guard_base.json"


def golden():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_ac4_br6_command_boundaries_match_base():
    commands = {
        "grep .light-harness/contract.md 2>/dev/null",
        "cd x && cat -n .light-harness/config.json >/dev/null 2>&1",
        "sed {-i,-s} '1,5p' .light-harness/contract.md",
        "sed {-i,-s} '1,5p' src/a.py",
        "git diff --output=x -- src/a.py",
        "git checkout src/a.py",
        "awk >/dev/null '{print > FILENAME}' .light-harness/config.json",
        "cat -- src/a.py & sed -i s/a/b/ .light-harness/contract.md # it's",
        "frob src/a.py",
    }
    outcomes = golden()["outcomes"]
    checked = set()
    for scenario, base in zip(GS.scenarios(), outcomes):
        command = scenario["cmd"]
        if command in commands:
            checked.add(command)
            allowed, _ = GS.expected(scenario, base)
            assert GS.code(GS.outcome(hook_guard, command)) in allowed, command
    assert checked == commands
