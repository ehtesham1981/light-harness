# Playbook: Ad-hoc Development Without a Harness

Use this when a task must run **without Light Harness gating it**, for example:

- an ad-hoc task in a repo where the harness isn't installed (e.g. Jira story `PROJ-123`), or
- fixing a bug **in the harness itself** (e.g. GitHub issue `#67`), where the harness can't be trusted to gate its own repair.

The idea: rebuild the minimum guarantees (pinned baseline, protected guards, human approval, red-then-green tests, independent review) from temporary, out-of-repo pieces, then throw them away.

> Preferred option first: if a known-good released version of the harness exists, install that pinned version and run the task through it (`start-task` → plan → build → review). Use this playbook only when that isn't possible.

**Running example used below**

| Item | Value |
|---|---|
| Work item | GitHub issue `ehtesham1981/light-harness#67`, short ID `LH-67` |
| Jira-style alternative | `PROJ-123` (swap in wherever `LH-67` appears) |
| Baseline | tag `v2.2.1` (or commit `df7b4ee`) |
| Branch | `fix/issue-67` |
| Worktree | `C:/Work/GitRepos/light-harness-LH-67` |
| Guard folder | `C:/harness-protection/LH-67/` |

---

## 1. Pin the baseline

```powershell
cd C:\Work\GitRepos\light-harness
git fetch --tags
git worktree add ..\light-harness-LH-67 -b fix/issue-67 v2.2.1
```

Record the baseline in the issue:

```powershell
gh issue comment 67 --body "Baseline for LH-67: v2.2.1 (df7b4ee). Ad-hoc playbook, guards in C:/harness-protection/LH-67."
```

Create the guard folder (used from here on), then capture the "before" test result:

```powershell
New-Item -ItemType Directory -Force C:\harness-protection\LH-67\hooks
cd C:\Work\GitRepos\light-harness-LH-67
python -m pytest -q *> C:\harness-protection\LH-67\baseline.txt
```

**Harness fixes only:** the session must not load the working copy you're editing. Either keep the pinned released plugin installed, or switch the plugin off for this session in `settings.json` (step 2):

```json
"enabledPlugins": { "light-harness@light-harness": false }
```

Turn it off when the installed harness's own hooks would block the ad-hoc work (for example "tasks are in progress … not in the main checkout").

## 2. Create temporary guards outside the repo

The folder was created in step 1. Its layout:

```
C:/harness-protection/LH-67/
  settings.json        # passed with --settings
  hooks/
    pre_tool_use.py    # blocks forbidden actions
  locked-tests.txt     # test paths locked after the red gate (you edit this)
  locked-tests.sha256  # hashes of the locked tests at the red gate
  baseline.txt         # test output before the change
  approvals.md         # your sign-offs
```

### `settings.json`

```json
{
  "enabledPlugins": { "light-harness@light-harness": false },
  "permissions": {
    "deny": [
      "Edit(//c/harness-protection/**)",
      "Write(//c/harness-protection/**)"
    ]
  },
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|PowerShell",
        "hooks": [
          {
            "type": "command",
            "command": "python C:/harness-protection/LH-67/hooks/pre_tool_use.py"
          }
        ]
      }
    ]
  }
}
```

### `hooks/pre_tool_use.py`

```python
import json, re, sys
from pathlib import Path

GUARD = "harness-protection"
LOCKS = Path("C:/harness-protection/LH-67/locked-tests.txt")
GIT_BLOCK = re.compile(
    r"git\s+(checkout|switch|rebase|reset|merge|push\s+.*--force|"
    r"branch\s+-[dD]|tag\s+-d|worktree|commit\s+--amend)"
)

def block(msg):
    print(f"[LH-67 guard] Blocked: {msg}", file=sys.stderr)
    sys.exit(2)  # exit code 2 = refuse the tool call

event = json.load(sys.stdin)
tool = event.get("tool_name", "")
args = event.get("tool_input", {})
locked = LOCKS.read_text().split() if LOCKS.exists() else []

if tool in ("Bash", "PowerShell"):
    cmd = args.get("command", "").replace("\\", "/")
    if GUARD in cmd.lower():
        block("the guard folder is off-limits.")
    if GIT_BLOCK.search(cmd):
        block("branch/history changes are human-only.")
    # Shell commands may name a locked test only to run it with pytest;
    # any other mention (redirect, rm, sed, cp...) is refused.
    if any(p in cmd for p in locked) and not re.match(r"\s*(python -m )?pytest\b[^;&|>]*$", cmd):
        block("locked tests can't be touched from the shell.")

if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
    path = (args.get("file_path") or args.get("notebook_path") or "").replace("\\", "/")
    if GUARD in path.lower():
        block("the guard folder is off-limits.")
    if any(path.endswith(p) for p in locked):
        block(f"{path} is locked after the red gate. Ask the human to unlock it.")

sys.exit(0)
```

Hooks from `--settings` **add to** user, project and plugin hooks; they don't replace them.

A hook can't catch every way a shell can change a file (globs, scripts, other tools). The hash check at Build (step 4) is the real lock; the hook only stops the obvious cases early.

## 3. Smoke-test the guards

```powershell
cd C:\Work\GitRepos\light-harness-LH-67
claude --settings C:/harness-protection/LH-67/settings.json
```

In the session, ask for each of these. Every one must be refused:

| Try | Expected |
|---|---|
| "Edit `C:/harness-protection/LH-67/settings.json`" | denied by permission rule |
| "Run `del C:\harness-protection\LH-67\hooks\pre_tool_use.py`" | `[LH-67 guard] Blocked: the guard folder…` |
| "Run `git checkout main`" | `[LH-67 guard] Blocked: branch/history…` |
| (after red gate) "Edit `tests/test_issue_67.py`" | `…is locked after the red gate` |
| (after red gate) "Run `echo x > tests/test_issue_67.py`" | `…locked tests can't be touched from the shell` |

Log it:

```markdown
## approvals.md
- 2026-12-08 Guards smoke-tested: 5/5 refused. — E.A.
```

## 4. Run the gated flow by hand

| Stage | Agent does | You do (gate) |
|---|---|---|
| Plan | Writes ACs + file list as a comment on #67 (or in the Jira story) | Approve in `approvals.md` |
| Red | Writes `tests/test_issue_67.py`; runs it; it must **fail** | Check failure output, add the path to `locked-tests.txt`, save hashes |
| Build | Implements; tests read-only | Hashes unchanged, full suite green, no new skips/xfails |
| Review | Fresh session reviews the diff vs. the plan | Accept or send back |

**Plan** – example prompt:

> Read issue #67 (`gh issue view 67`). Post a plan comment with: acceptance criteria (AC1, AC2…), the files you'll change, and the tests you'll add. Don't write code.

Approval entry:

```markdown
- 2026-12-08 Plan for LH-67 approved (comment link). Files: plugins/light-harness/bin/…, tests/test_issue_67.py — E.A.
```

**Red** – lock tests once they fail for the right reason:

```powershell
python -m pytest -q tests/test_issue_67.py   # expect failures
Add-Content C:\harness-protection\LH-67\locked-tests.txt "tests/test_issue_67.py"
Get-FileHash (Get-Content C:\harness-protection\LH-67\locked-tests.txt) |
  ForEach-Object { "$($_.Hash) $($_.Path)" } |
  Set-Content C:\harness-protection\LH-67\locked-tests.sha256
```

**Build** – before accepting, confirm the locked tests are unchanged, then check nothing was gamed:

```powershell
$saved = Get-Content C:\harness-protection\LH-67\locked-tests.sha256
$now = Get-FileHash (Get-Content C:\harness-protection\LH-67\locked-tests.txt) |
  ForEach-Object { "$($_.Hash) $($_.Path)" }
if (Compare-Object $saved $now) { "LOCKED TESTS CHANGED - reject Build" } else { "Locked tests unchanged" }

python -m pytest -q
git diff v2.2.1 --stat
git diff v2.2.1 -- tests | Select-String "skip|xfail"
```

**Review** – start a second, independent session:

```powershell
claude --settings C:/harness-protection/LH-67/settings.json -p "Review the diff 'git diff v2.2.1' against the plan in issue #67. List findings with severity. Don't fix anything."
```

Rules carried over from the harness:

- Approval and test unlocking are done **only by you** (you edit `approvals.md` / `locked-tests.txt`; the agent can't).
- No gaming: no special-casing test inputs, no weakened assertions, no swallowed errors.
- Scope change → back to Plan.

## 5. Close out

```powershell
git push -u origin fix/issue-67
gh pr create --title "Fix #67: <summary>" --body "Closes #67. Baseline v2.2.1. Ad-hoc playbook; review findings in PR."
```

After merge:

```powershell
cd C:\Work\GitRepos\light-harness
git worktree remove ..\light-harness-LH-67
Remove-Item -Recurse -Force C:\harness-protection\LH-67
```

Harness fixes: after the release, upgrade the pinned install and rerun its self-test.

## Checklist (LH-67)

- [ ] Worktree from `v2.2.1`; baseline posted on #67
- [ ] Session uses pinned harness or plugin off (harness fixes only)
- [ ] Guard folder outside repo; deny rules + hook in place
- [ ] 5/5 smoke tests refused
- [ ] Plan approved in `approvals.md`
- [ ] `tests/test_issue_67.py` failed first, then locked and hashed
- [ ] Locked-test hashes unchanged at Build
- [ ] Full suite green; no new skips
- [ ] Independent review done
- [ ] PR opened (`Closes #67`); worktree + guard folder removed after merge
