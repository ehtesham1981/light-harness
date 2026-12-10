<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img alt="Light Harness: run several AI-built stories in parallel, planned, tested and reviewed" src="docs/assets/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="LICENSE"><img alt="Licence: Apache 2.0" src="https://img.shields.io/badge/licence-Apache%202.0-blue"></a>
  <img alt="Version" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fehtesham1981%2Flight-harness%2Fmain%2Fplugins%2Flight-harness%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=blue">
  <a href="https://github.com/ehtesham1981/light-harness/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ehtesham1981/light-harness/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <img alt="Claude Code plugin" src="https://img.shields.io/badge/Claude%20Code-plugin-d97757">
</p>

- **Several stories in parallel.** Each task runs in its own git worktree, so several Claude Code sessions build one project side by side.
- **Nothing left in your repo.** No files, settings or ignore entries are added to your branches; you get a branch with tests and code.
- **Gates the agent can't skip.** A human-approved plan, tests written and failing first, then an independent review.

<!-- Demo: a GIF of a task run or a `light-harness metrics` screenshot goes here. -->

<p align="center"><sub>Built by Ehtesham Ahmed (Algomade Consulting)</sub></p>

# Light Harness

A lightweight, gated development harness for [Claude Code](https://code.claude.com), for tasks where you want agentic work to be planned, test-driven, reviewed, and auditable. A task can be a standalone one-off or one story in a set that builds a project.

**It leaves nothing in your repo.** The harness runs from the plugin. Its contracts and audit trail live inside git, outside the working tree. No files, rules, settings, ignore entries or commits are added to your branches. What a task hands you is a branch with the work on it: tests and code, committed by the agent step by step.

Each task runs in its own folder inside the project, `.tasks/<name>/` (a git worktree on branch `task/<name>`), so several sessions can work in parallel on one repo. You always open the project's main folder, and the session that starts a task works on it. The task's contract is the source of truth, and four commands move the task through enforced gates:

```
task-init ─► Initialize ─► task-plan ─► Plan ─[human approves]─► task-implement ─► Build ─► task-review ─┬─► Done
                                                                        ▲                                │
                                                                        └──────────── Rework ◄───────────┘
```

| Command | Stage | What happens | Gate |
|---|---|---|---|
| `/light-harness:task-init` | Initialize | Starts the task in `.tasks/<name>/`, reads your request, drafts the goal, business rules, examples and acceptance criteria with its assumptions labelled, proposes a level, and asks only what changes scope, behaviour or risk | ≥1 example, ≥1 testable acceptance criterion (AC) |
| `/light-harness:task-plan` | Plan | **explorer** subagent writes findings, risks, impact analysis, files in scope, interfaces, steps and test strategy | Every AC mapped to steps and tests; every rule over an input space has an oracle, and the human can opt a named high-risk rule in to a sweep; **a human approves**, and their name, the time and the plan hash are recorded |
| `/light-harness:task-implement` | Build | **test-author** subagent writes tests → stubs → **red gate** → implementation → **verify** | Red gate: the task's tests trace to every AC and cover approved sweep entries, fail on stubs, none pass vacuously, then get locked; tests from before the task must keep passing · Verify: locked tests unchanged and passing, saved probes passing, anti-gaming scan, anti-drift vs approved scope |
| `/light-harness:task-review` | Done / Rework | **reviewer** subagent checks findings against approved scope and concrete impact, with approved sweep evidence when required | PASS requires resolved blocking findings, human acceptance of proposed follow-ups, every AC ticked, passing verification, and an unchanged Review tree |

## What’s new in 2.4.0

- **Plan-scoped regression.** Set `test_cmd_targeted` and approve a `scoped` or `full` regression plan in §8.4. Build, rework, and Review use targeted checks. Final PASS requires passing verification for the approved scope on the exact reviewed revision. Existing tasks without targeted configuration use the full-verification workflow. See [configuration and examples](docs/plan-regression.md).
- **Reuse at verdict.** An eligible, audit-anchored result for the required scope avoids another run. If no eligible result exists, the verdict runs the approved check for a configured targeted task. A test failure sends the task to Rework with evidence. An interrupted runner leaves Review pending.
- **Separate repository sweeps.** Routine pytest discovery uses `tests/` and keeps focused regression cases. Full generated sweeps run separately from `sweeps/`. See the [migration inventory and commands](docs/sweeps.md).

## Install

In Claude Code:

```
/plugin marketplace add ehtesham1981/light-harness
/plugin install light-harness@light-harness
```

On Claude Code 2.1.275 or later, one step also works: `/plugin install light-harness --marketplace ehtesham1981/light-harness`.

From a local clone: `/plugin marketplace add ./light-harness`. To try it without installing: `claude --plugin-dir ./light-harness/plugins/light-harness`.

**Auto-install for a team:** add this to a shared project's `.claude/settings.json`, and Claude Code offers the plugin to anyone who opens the project. This is the one line of config you choose to add; the harness itself adds nothing.

```json
{
  "extraKnownMarketplaces": {
    "light-harness": { "source": { "source": "github", "repo": "ehtesham1981/light-harness" } }
  },
  "enabledPlugins": { "light-harness@light-harness": true }
}
```

**Prerequisites:** Python 3.9+ (found as `python3`, `python` or `py -3`), git, and your test runner (pytest by default). Works on macOS, Linux and Windows (Git Bash). The repo needs at least one commit, because a task folder is made from one.

## Use

Open the project's main folder (an existing repo, or a new one with a first commit) and start a task:

```bash
cd my-project
claude
```
```
/light-harness:task-init Invoice dedupe
```
This creates the task folder `.tasks/invoice-dedupe/` on branch `task/invoice-dedupe` and goes straight on in the same session: it reads the request, shows you a draft contract with every inferred detail labelled `Assumption:`, and asks a few questions (see [Levels and the fast track](#levels-and-the-fast-track)). If the task builds on a finished one, say so when asked. Then:
```
/light-harness:task-plan
```
Approve the plan **in your own terminal**, in the project's main folder. The command is interactive, and the agent is blocked from running it. The prompt displays the plan and configuration hashes. After you type `APPROVE`, the harness rechecks the plan, configuration, task state and audit reference before recording approval. If the prompt became stale, it refuses; run `approve` again in Plan. `task-plan` prints the exact command with the plugin's path filled in. It looks like this (on Windows use PowerShell or Windows Terminal, and `python` instead of `python3`):
```bash
python3 "<plugin folder>/scripts/harness.py" approve --task invoice-dedupe --name "Your Full Name"
```
```
/light-harness:task-implement
/light-harness:task-review
```
In Claude Code sessions the command is on PATH as `light-harness`. Check progress at any time with `light-harness status --task invoice-dedupe`, or list all tasks with `light-harness tasks`.

After a PASS, `task-review` offers to finish the task. `finish-task` removes the task folder and keeps the reviewed work on its branch, which you merge or open a pull request from like any other branch. The contract and audit trail stay readable with `light-harness show <name>` and `light-harness log <name>`.

For another task, run `/light-harness:task-init <name>` in a new session in the same main folder. Several sessions can each work on their own task at once.

### Contract structure

The contract is the task's source of truth. Sections 1–8 are the approved plan region: changing them after approval requires fresh human approval and invalidates the red gate. Sections 9–12 record execution and review evidence. The harness writes its own protected blocks; agents must not edit them by hand.

| Section | Purpose | Primary contributor |
|---|---|---|
| 1. Task | Goal, context, inputs, outputs, constraints, expected lifespan and task level | Session agent, with human confirmation |
| 2. Business Rules | Example, Invariant and Preservation rules; supported inputs, safe fallback, oracle, unacceptable failure and allowed changes for open-ended rules | Session agent / human |
| 3. Examples | Concrete inputs, expected outcomes and edge/error cases | Session agent / human |
| 4. Acceptance Criteria | Observable, testable outcomes identified by AC IDs | Session agent / human |
| 5. Out of Scope | Explicit exclusions | Session agent / human |
| 6. Open Questions | Decisions that affect scope, behavior or risk | Session agent / human |
| 7. Exploration | Existing system and implementation context | Explorer |
| 7.1 Findings | Existing code, dependencies, conventions and assumptions | Explorer |
| 7.2 Risks | Likelihood, impact and mitigation | Explorer |
| 7.3 Impact Analysis | Affected areas, blast radius and rollback | Explorer |
| 8. Implementation Plan | Approved implementation and testing approach | Explorer / human |
| 8.1 Files in scope | Permitted paths or globs, including explicit approval for agent machinery changes | Explorer / human |
| 8.2 Interfaces | Signatures, schemas or CLI interfaces for the stubs | Explorer |
| 8.3 Steps | Implementation steps mapped to ACs | Explorer |
| 8.4 Test Strategy | Focused tests mapped to ACs; optional named sweep evidence, stage and budget | Explorer / human |
| 9. Plan Approval | Human approval identity, timestamp, plan hash and amendments | Harness, after human action |
| 10. Build Record | Implementation and verification evidence | Implementer / harness |
| 10.1 Red Gate | Recorded red-gate result and locked test evidence | Harness |
| 10.2 Implementation Notes | What was implemented and reviewer context | Implementer |
| 10.3 Deviations from Plan | Justified changes outside approved scope, surfaced to the reviewer; cannot authorize agent machinery changes | Implementer |
| 10.4 Verification | Verification result | Harness |
| 11. Review | Independent assessment and verdict | Reviewer / harness |
| 11.1 Acceptance Criteria Check | Evidence-based AC checklist | Reviewer |
| 11.2 Issues | Findings, severity, status, defect class, scope, impact, direction and contract reference | Reviewer; implementer marks fixes |
| 11.3 Review Summary | Assessment, approved sweep evidence and legacy generator details when applicable | Reviewer |
| 11.4 Verdict | PASS or FAIL and review round | Harness |
| 12. Status Log | Stage transitions and recorded status history | Harness |

See the [contract template](plugins/light-harness/template/contract.md) for the exact structure. The status line and harness-owned approval, red gate, verification, verdict and status-log blocks are not editable by agents.

### Where everything lives

| What | Where | In your branches? |
|---|---|---|
| Task folder | `.tasks/<name>/`, a git worktree, ignored through `.git/info/exclude` and removed by `finish-task` | no |
| Live contract and stack config | `.tasks/<name>/.light-harness/contract.md` and `config.json`, ignored | no |
| Base-commit copies | `.tasks/<name>/.light-harness-base/`, written by `light-harness baseline`, ignored; moved aside to `.git/light-harness/` while the suite and probes run | no |
| Saved probes | the audit trail (`probes.json` and the scripts), run from `.tasks/<name>/.light-harness/probes/` against a fresh base export per probe in `.git/light-harness/` | no |
| Reusable verify run | `.git/light-harness/verify-cache-<name>.json`: the last fully passing run of the suite and probes, and the key it's valid for | no |
| Audit trail | `refs/light-harness/tasks/<name>`: one commit per gate event (task start, approval, baseline, red gate, unlocks, verdicts), each holding the contract and gate records plus a snapshot of the code at that moment | no (a hidden ref, not pushed by `git push`) |
| Finished work | the task's branch (`task/<name>`, or the name you pass to `finish-task --branch`), plus `refs/light-harness/done/<name>` so later tasks can build on it | the branch is the deliverable |
| Repo defaults | `.git/light-harness/config.json`, the last finished task's stack config, used to start the next task | no |
| Telemetry events | `.git/light-harness/telemetry/events.jsonl`, one JSON line per event (see [Telemetry and KPIs](#telemetry-and-kpis)) | no (inside `.git`) |
| Rules for the agent | the plugin's `rules.md`, added to the session's context by a SessionStart hook | no |
| Session interpreter | `.git/light-harness/py/<session id>`: the Python 3.9+ the SessionStart hook found (also `LIGHT_HARNESS_PY` for the CLI), so later hooks and commands don't search again; deleted after 7 days. The guard's `.run.<session id>.<pid>.o`/`.e` there hold a run's output until it's shown, and are deleted after an hour | no (inside `.git`) |
| Permission rules | enforced by the plugin's PreToolUse hook | no |

### Tasks and commands

```bash
light-harness start-task "<name>" [--from <finished-task>]   # new task folder .tasks/<name> + branch task/<name>
light-harness tasks                                         # tasks in progress and finished
light-harness <command> --task <name>                       # any stage command, for one task
light-harness finish-task <name> [--branch feature/x]       # Done task → remove folder, keep the reviewed work on its branch
light-harness show <name>                                   # print a task's contract
light-harness log <name>                                    # print a task's audit trail
light-harness metrics [<name>] [--json]                     # KPIs for tasks, agents and opted-in engineers
light-harness telemetry status                              # where events go, and whether you're opted in
light-harness baseline --task <name> <path…>                # base-commit copies of files (+ local imports) in .tasks/<name>/.light-harness-base/
light-harness baseline --task <name> --out <dir> <path…>    # the same, in a folder outside the repo (one per sweeper)
light-harness probe add <script> --issue RV-n --task <name> # save a sweep that found a defect; verify re-runs it from then on
light-harness probe list|run --task <name>                  # show or run the saved probes
light-harness probe promote <id> --test <path> --task <name> # record that a saved probe became a tracked regression test
light-harness sweep-run -- <command…>                       # run a sweep under the machine-wide sweep lock (one at a time)
light-harness verify --fresh --task <name>                  # verify without reusing an earlier passing run
```

- **Your main branch is never touched.** The harness commits nothing to it, and nothing is merged automatically. You merge or open a PR from a finished task's branch when you're ready.
- **The branch is exactly what was reviewed.** `finish-task` refuses while the task folder has uncommitted changes, or while the branch differs from the code the reviewer passed.
- **Parallel sessions are safe.** Each task has its own folder, branch and contract, and each session sticks to its task with `--task`. The guard hook decides from each edited file's path which task's rules apply. While tasks are in progress it blocks edits to the main checkout, and it never lets the agent switch branches, merge, rewrite history, or add or remove worktrees.
- **Building on earlier work:** `--from <finished-task>` starts the new task from the finished one's code, tests and stack config. Independent tasks start from the current branch.
- **Existing tests:** a passed verdict records which tests pass. On an existing codebase, entering Build records them the first time. At the red gate, those tests may pass (and must keep passing at `verify`). Only the tests added in this task must fail on the stubs. AC numbers start at 1 in every task, because the red gate and `verify` only count the tests added or changed in the current task.
- **Task folder location:** `worktree_dir` in the task's config (default `.tasks`).

### Rules that hold for every input

Some rules cover an open-ended input space: "existing outcomes don't change", "the guard blocks every write into X", "the parser reads every legacy file". A handful of examples can't prove them, and when each stage takes its examples from the stage before, they all share one blind spot. A rewrite of a guard is the classic case: a precise parser that replaces a coarse heuristic turns "blocks too much" into "lets through anything it doesn't recognise", and each review round finds a few more instances of the same class. Focused boundary and failure tests are the default. The human can opt in to a generated sweep for a named high-risk rule.

- **Contract.** A business rule is `[Example]` (the default, untagged), `[Invariant]` (a property of every input) or `[Preservation]` (outcomes unchanged from the base commit, apart from listed changes). For open-ended rules in §2, state the supported `Input space:`, safe fallback under `Otherwise:`, `Oracle:`, `Unacceptable failure:` and `Allowed changes:` as sub-bullets. The approved §2 defines behavior. For an opted-in sweep, §8.4 records evidence and requires `Generator:`, `Supported inputs:`, `Fallback:`, `Oracle:`, `Stage:` and `Budget (seconds):`; otherwise, focused boundary and failure tests are the default.
  ```markdown
  - BR-2 [Preservation]: commands the guard already blocks or allows keep their outcome
    - Input space: prefixes × command words × targets × separators, including ones the rule doesn't know
    - Otherwise: refuse inputs the guard cannot classify with confidence
    - Oracle: the guard at the base commit (`light-harness baseline`)
    - Unacceptable failure: allowed now but blocked before; blocking more is acceptable only if listed
    - Allowed changes: EX-3, EX-4
  ```
- **Oracle from the base commit.** `light-harness baseline --task <name> <path…>` writes the base-commit versions of those files, with their local Python and JS/TS imports, to `.tasks/<name>/.light-harness-base/` (ignored, never committed). Old and new code can then run side by side. The guard blocks agent edits and Bash writes into it as best it can, and it never reaches a probe anyway: probes get a fresh export from git, outside the task folder. Tests turn it into a golden file under the test folder rather than reading it at run time: it isn't there in CI, and the harness moves it out of the task folder while the suite runs.
- **Tests.** The test-author writes focused boundary and failure tests by default, and a deterministic sweep only for an approved sweep entry. Use the agreed generator, supported inputs, fallback and oracle, and tag each test `BR-n [sweep]` in its docstring or title. Include `sweep` in its name. An exploratory sweep goes into the task's own sweep folder, `.tasks/<name>/.light-harness/sweeps/`, not the tracked test tree (see "Sweeps are task evidence" below). A cheap explicitly approved `[in-suite]` sweep is the exception and stays tracked. A Preservation sweep passes on stubs that keep the old code, and the red gate accepts that test, by its tag and name, without `--allow-passing`. A kind tag the plan gate can't read (`[Preservation-rule]`, `(Invariant, Example)`) is refused rather than treated as an Example rule.
- **Review.** The independent reviewer checks focused tests and the evidence for any approved sweep, records its method, result and coverage, and names the defect **class** in the issues table's Class column. A sweep that found a defect is saved with `light-harness probe add`: it's kept in the task's audit trail, where agents can't change it, and every `verify` re-runs it, so later rounds cover earlier classes. Before PASS, each saved probe must be promoted to a small tracked regression test or explicitly waived by the human; the exploratory script itself is task evidence, not automatically a permanent regression. A probe runs with its working directory at the task folder and gets, as its first argument, a fresh export of the base copies it recorded, made outside the task folder; exit 0 means the class is gone, 1 that it found differences, anything else that the probe broke. So that the code under test can't behave differently while it is checked: the test suite and the probes run as in CI, with the task's `.light-harness-base/` moved out of the task folder and no agent-session or harness markers in their environment (`CLAUDECODE`, `CLAUDE_CODE_*`, `CLAUDE_PROJECT_DIR`, `LIGHT_HARNESS_*`, the plugin on PATH; a project's own variables are kept); `verify` fails implementation code that names the harness's folders (`.light-harness-base`, `.light-harness`), and code that names the harness once probes are saved (a tool config that ignores those folders, or a domain term, can be declared in §10.3); and it warns about code that inspects its parent process. A task worktree still differs from CI in small ways (its `.git` is a file, its branch is `task/…`); code that tests for those stands out to the reviewer, and the task's regression tests, promoted probes included, run in CI too. Only a human can drop a probe (`probe drop <id> --name … --reason …`).
- **Sweeps are task evidence, not permanent tests.** An exploratory `[sweep]` test provides evidence for a named rule in one task's change, so it lives in that task's `.tasks/<name>/.light-harness/sweeps/` (ignored by git, never committed). Its file name matches `test_globs`; other files there (helpers, golden files) are snapshotted with it. The guard lets agents write the folder in Build or Rework before the red gate and locks it after, like the tests. Verification runs an exploratory sweep in its approved stage after the regression suite, with the config's `test_cmd_files`: the test command with a `{files}` element that expands to the sweep files (set it during planning; the red gate refuses sweeps without it). The red gate records every file's hash and text in the audit trail, and `verify` fails if one was changed, added or deleted since (byte for byte). A sweep is timed against its approved budget, and a timeout fails verification. Previously approved old-form entries retain their red-gate and independent review sweep obligations. When the task finishes, the folder goes with the task folder, so no later task's gates run its sweeps. Make sure `test_cmd`'s own discovery doesn't reach `.light-harness/`: `verify` (and the red gate) fail when the regression suite ran a test from the sweep folder. pytest skips dot folders by default. vitest and jest don't: exclude it (vitest `exclude: [...configDefaults.exclude, '**/.light-harness/**']`, jest `testPathIgnorePatterns: ['/node_modules/', '/\\.light-harness/']`); for `node --test`, give it explicit globs such as `test/**/*.test.js`. The check recognises a sweep in the junit report by a `file` attribute holding `.light-harness/sweeps/` or a classname starting with `.light-harness.sweeps.`; jest-junit with its default settings writes neither (its classname is the test's title), and `node --test`'s junit reporter may not either, so with those the check can't see a leak: exclude the folder yourself. The ACs are traced to tracked tests only: a sweep counts for its rule's `[sweep]` check, not for an AC, and a task with no tracked test added or changed is refused. A `BR-n [sweep]` tag in a tracked test file is refused too, unless the plan keeps that rule's sweep in the suite: mark its §8.4 entry `BR-n [sweep] [in-suite]` (for a cheap sweep, a few seconds; see "Migrating committed sweeps" below). Only the tags this task added count: the check diffs each tracked test against the task's base commit and follows renames, so an earlier task's tag in a file this task edits or renames isn't refused. If a newer main is merged or rebased into a task branch, tags that arrived from upstream show up in that diff as added, and the red gate (or `verify`) refuses them. Start the task again from the newer main (`start-task`, or `--from` the finished task), so its base includes them. For example:
  - pytest: `"test_cmd": ["python3", "-m", "pytest", "-q"]`, `"test_cmd_files": ["python3", "-m", "pytest", "-q", "{files}"]`, sweep `.light-harness/sweeps/test_br2_sweep.py` with `def test_br2_sweep():` and `"""BR-2 [sweep]: …"""`.
  - `node --test`: `"test_cmd": ["node", "--test", "--test-concurrency={concurrency}", "test/**/*.test.js"]`, `"test_cmd_files": ["node", "--test", "--test-reporter=junit", "--test-reporter-destination=.light-harness/junit.xml", "{files}"]` (with `"junit_arg": ""` and `"junit_path": ".light-harness/junit.xml"`, as for `test_cmd`), sweep `.light-harness/sweeps/br2_sweep.test.js` with `test('BR-2 [sweep]: every prefix keeps its outcome', …)`. A sweep imports the code by a path from the task folder (`require('../../src/x')`), since it runs from there.
- **Sweeps never run in parallel.** Every sweep run takes the machine-wide **sweep lock** (in the run-slot folder), so at most one sweep runs on the computer at a time, whatever the repo or task: a gate's sweep pass, or a sweeper's. A second one waits, saying who holds it (`waiting for the sweep lock: …`); a killed holder's lock is taken over. For existing approvals with independent sweep obligations, `task-review` starts the sweepers beside the reviewer, **one after another** (several rules per sweeper to keep the rounds few), and each sweeper and the reviewer run sweep scripts through `light-harness sweep-run -- <command…>`, which holds the same lock and passes the command's exit code through. `status` lists the rules on its `Sweeps:` line. Each sweeper exports its own base copies with `baseline --out <dir>`, so sweepers never touch the task's `.light-harness-base/` or wait on a test run. The folder must be new or empty and outside the repository, so nothing already there is replaced. Sweepers write a report file: method, sample size, differences, a proposed class, a probe-ready script and the base files it used. They never edit the contract. The skill passes the report files' paths to the same reviewer. The reviewer reads them itself and checks each sweep rather than repeating it (see [Review convergence](#review-convergence)); anything it does run goes through `sweep-run` too. It reproduces each difference, logs the issues, saves the probes and writes §11.3, so only one agent writes §11.

  New exploratory sweeps use their approved budgets. Aim for about 60 s and 5,000 inputs for a legacy independent sweep, and about 30 s for a saved probe. Saved probes run one at a time, each with its own base export, and keep their temp files in a fresh temp folder of their own. `parallel` is still accepted in the config (1 to 4) but no longer starts several sweepers or probes at once. A probe that runs longer than `probe_timeout` seconds (default 600) counts as broken.
- **Probes are promoted to tests.** What survives a task is its saved probes, as small, fast regression tests. In Build or Rework (before review, or after a FAIL sends the task back: `probe promote` refuses in Review, since its commit would change the reviewed work), the implementer adds a tracked test per saved probe, named after its rule and defect class and naming the probe's id, commits it as a step-N commit and runs `light-harness probe promote <id> --test <path> --task <name>` (the test must match `test_globs`, be tracked, be added or changed in this task, and name the probe's id, e.g. `RV-1.1`). The reviewer reviews it like any other test; `verify` lists it as a promoted probe test rather than warning that a test was added after the red gate. A probe not worth keeping is waived by a human with `probe waive <id> --reason "..."`. `verdict pass` and `finish-task` refuse while any saved probe is neither promoted nor waived. Until the task finishes, `verify` still runs every saved probe.
- **Verification through Review.** Build verification covers the locked tests, regression scope for the check, saved probes and Build-stage sweeps. Independent Review completes any Review-stage sweeps and reuses eligible evidence. With `test_cmd_targeted`, Review entry uses targeted checks. After the reviewer recommends PASS, the verdict uses the approved regression scope on the reviewed revision, running it when eligible anchored evidence is unavailable. Legacy tasks reuse the anchored pre-verdict pass, or use `verdict pass --fresh` to force a run. See [plan-scoped regression](docs/plan-regression.md).
- **Re-reviews look at what changed** (from 1.8). From the second round on, the reviewer:
  - diffs against the code snapshot of the last `verdict` event (the code the previous round judged)
  - re-checks every Open and Fixed issue
  - reviews in full whatever the diff touches
  - re-confirms each AC whose code, what that code imports or reads, or its tests changed

  For legacy independent sweeps, use the round-1 generator frozen in §11.3 for rules whose code changed or that an Open or Fixed issue names. Staged sweeps stay within the approved plan. Verify still checks saved probes.
- **Rework** fixes the class, not the listed instances; `verify` warns about a regression test whose inputs all come from its issue's text. `metrics` counts **same class reopened**: issues in a later review round whose class matches an earlier one, or that the reviewer set back to Open after the implementer marked them Fixed (the audit trail records the issues table when each review starts and at each verdict).

### Migrating committed sweeps

Before task-scoped sweeps, sweeps were committed with the task, so every later task's red gate and `verify` ran them again. To move a project's existing ones out of the default run:

1. **Inventory.** Run the default regression command with timings (pytest `--durations=0`; `node --test --test-reporter=spec` and read the durations) and list the slowest tests. Leads: `BR-n [sweep]` tags, test names with `sweep`, golden files, and tests that loop over a cross product or a seeded sample. Measure each candidate; start with the most expensive.
2. **Keep the fast cases.** For each full sweep you move, keep a few regression cases in the default suite: the defect classes it found and the boundaries it covered. In a file that mixes both, the ordinary regression tests stay where they are. A cheap sweep (a few seconds) can stay as it is; in a new task's plan, mark its §8.4 entry `BR-n [sweep] [in-suite]` so the red gate accepts the tag in a tracked file.
3. **Move the full sweeps behind an explicit command.** pytest: mark them (`@pytest.mark.sweep`, registered in `pytest.ini`), add `-m "not sweep"` to the default `addopts`, and run them with `pytest -m sweep`; or move them to a folder the default `testpaths` doesn't list and run `pytest sweeps/`. `node --test`: keep them out of the default globs (e.g. `test/**/*.test.js` for the suite, `sweeps/*.sweep.js` for the sweeps) and run them with an explicit file list or a script: `"sweeps": "node --test sweeps/*.sweep.js"` in `package.json`, run with `npm run sweeps`. Run that command through `light-harness sweep-run --` so it waits for the machine's sweep lock.
4. **Check that the default command doesn't discover them.** The default command is what every later task's gates run, so a full sweep it still finds costs its minutes on every `verify`. Run it once more: the kept fast cases are there and the moved sweeps aren't, and the explicit command still runs the full sweeps. Record the before-and-after time of the default run.

### Levels and the fast track

Not every task needs the same amount of planning. The contract's §1 has a level line:

```markdown
**Level:** small — one display file, no shared logic
```

The level is `small`, `standard` or `critical`. `task-init` proposes one from the request and the files it will likely touch, with a one-line reason, and you confirm it with the draft. A contract with no `**Level:**` line (one made before this change) counts as `standard`. The line sits in §1, so changing the level after approval invalidates the approval like any other §1 edit.

**Interviews, at every level.** `task-init` reads the request, and the code or tests it names, before asking anything. It then shows a draft of §1–§6 with every detail it inferred labelled `Assumption:`. It asks only questions whose answer changes scope, behaviour or risk: at most 3 per message, each phrased as what the user will experience, with a concrete example and a recommended default. You confirm the draft and the defaults in one pass, replying with corrections only. `task-plan` asks §6's questions the same way, and records a default you leave unchanged as `<question> — <answer> (default accepted)`.

**Caps on a `small` task**, enforced by `check plan` (and so by approval) and by `verify`:
- §6 holds at most 5 open questions (answered or not; the template placeholder doesn't count). The explorer decides the rest and lists them under `Assumptions:` in §7.1, where you see them at approval. With 6 or more, `check plan` refuses and names the count and the cap.
- Every approved §8.4 sweep entry for a non-critical rule states a fixed `seed:` and a `sample:` of at most 200 cases, and the test-author follows it. Ordinary rules need no generated sweep. A rule that deserves a full sweep is tagged `[Invariant, critical]` or `[Preservation, critical]` (either order, any level; the modifier only changes anything on `small`).
- `verify` fails when a test file the task added or changed is larger than 200 KB, naming the file and its size. Files in the task's sweep folder count too, golden files included. Generate the expected results from a small fixture set or from `light-harness baseline` instead of committing a large golden file.

`standard` has no caps and keeps the full process. `critical` runs like `standard` for now; it is recorded and shown in `metrics`, so later checks can be added to it.

**Fail-safe statements, at every level.** For caches, skips, reuse and any "don't run X because Y" logic, the explorer proposes a fail-safe design: on doubt or any error, do the full work. An `[Invariant]` rule whose `Unacceptable failure:` says something is skipped, reused, cached or not run needs an additional sub-bullet, `Fail-safe:`, stating that design; `check plan` refuses the rule without it, naming it.

### Review convergence

Review should finish in a few rounds, not chase ever-narrower findings. These rules apply at every level.

- **The review round** is 1 + the number of times the status log shows the task entering Rework. `status` shows it (`Review:    round N`), and the verdict block records it (`Review round: N`).
- **Checking a sweep instead of repeating it.** For legacy independent sweep obligations, the reviewer re-runs a sweeper's sweep in full only if the tree changed since the sweeper ran, or the report fails a consistency check (sample size, oracle, seed, differences reproducible). Otherwise it reproduces the reported differences plus a small fresh sample of its own. §11.3 says which path it took for each rule.
- **The frozen generator (legacy independent sweeps only).** The round-1 sweeper reports its generator (dimensions and seed), and the reviewer records it in §11.3 as `Frozen generator BR-n: <dimensions and values>; seed <n>`. In later rounds, sweepers re-run that generator plus dimensions for the code the rework changed. Generator coverage is evidence, not the definition of approved behavior. Judge new dimensions against the approved §2 supported inputs, fallback and actual impact. Ordinary rules do not acquire sweep obligations during review.
- **Scope and impact govern blocking.** Findings under the new contract schema use a unique `RV-n` ID, cite the approved BR, AC or Plan, describe the concrete input, expected behavior and observed impact, and include `Scope: supported|fallback|outside|uncertain`, `Impact: contract violation|regression|unsafe|benign`, and `Direction: wrong result|more work` (choose one value for each). Supported, fallback or uncertain scope, or contract violation, regression or unsafe impact, blocks PASS until verified resolution, even at Low severity. Unresolved Critical, High and Medium findings also block. Earlier blocking findings must remain visible with their blocking classification; do not delete or downgrade them to bypass resolution. Changes to approved behavior require fresh Plan approval.
- **The round budget.** Only from round 3 may a Low, benign, outside-scope finding whose approved fallback is met be proposed as `Follow-up`, with `Direction: more work` and a reference to the approved BR or AC (an affected BR is required when the plan has open-ended rules). It must not be a previously blocking finding. Each proposal requires human acceptance using `light-harness accept-follow-up RV-n --task <name> --name "Full Name" --reason "..."`. Acceptance is audited against the exact finding, round and plan approval; a changed finding needs fresh acceptance. The gate refuses PASS without matching acceptance. The reviewer must substantiate the fallback and impact; the gate cannot independently prove the semantic classification. Accepted Follow-ups are listed in the verdict with a ready-to-paste `gh issue create` command (Git Bash on Windows). The harness does not call GitHub.
- **Severity by failure direction.** Every issue's description states `Direction: wrong result` (a stale pass reused, a refused change allowed, a gate crash) or `Direction: more work` (an extra run or block). A more work issue is Low. `verdict` refuses, pass or fail, while a Critical, High or Medium issue states `Direction: more work` or no direction, naming the row.

**The reviewer and sweeper can't change the work.** The guard hook blocks Write, Edit, MultiEdit and NotebookEdit calls by the reviewer and sweeper subagents, except the reviewer's edits of the task's contract (§11; its owned blocks stay protected). Sweepers keep their scripts and reports in a temp folder outside the repository, where the guard doesn't apply. The guard tells them apart by the hook's `agent_type` (`light-harness:reviewer`, `reviewer`, `light-harness:sweeper` or `sweeper`); every other agent gets exactly the guard it had before.

**The verdict tree check.** A Bash write can get past the guard, so `set-status Review` records the task's tree on entering Review: every tracked and untracked, not ignored file, by its raw bytes and exec bit. `verdict pass` refuses when any of those files changed since Review began (added, removed, new bytes, line endings, exec bit or on-disk name), and names them. `verdict fail` still goes through and lists the changed files in its block, so the task goes to Rework and the implementer handles them. Test-tool caches (`__pycache__/`, `.pytest_cache/`) don't count. A task that entered Review before this change is compared by git tree instead, and the message says line endings and the exec bit weren't checked.

### Upgrading contracts to 2.3.0

Existing contracts without the new finding-schema marker retain compatible legacy validation, but the stricter Follow-up eligibility and human acceptance rules still apply. Previously approved old-form sweep entries retain their original obligations. New tasks use the opt-in sweep policy and finding schema in the template. Contracts made before levels were introduced keep working: no Level line reads as `standard`, and old telemetry loads in `metrics` with its tasks shown as `standard`. One thing needs a hand edit: a task already in Rework whose §11.2 has Critical, High or Medium rows without a direction. Its next `verdict` refuses until each of those rows has `Direction: wrong result` (or, for an issue that only causes extra work, `Direction: more work` with the severity lowered to Low) in its description. The message names the row.

### Human-only commands
Run these in your own terminal, in the project's main folder, as `python3 "<plugin folder>/scripts/harness.py" <command>`. The agent prints the exact path when one is needed.
```bash
approve --task <name> --name "Full Name"                        # approve the plan
accept-follow-up RV-n --task <name> --name "Full Name" --reason "..." # accept one eligible review follow-up
unlock-tests --task <name> --name "Full Name" --reason "..."    # let tests be revised after the red gate
amend-config --task <name> --name "Full Name" --reason "..."    # record a concurrency/timeout change to the approved config
forget <name>                                                   # delete a finished task's contract and audit trail
uninstall [--dry-run] [--force]                                 # remove every trace of Light Harness from this repo
telemetry opt-in --as "<nickname>" [--repo]                     # attribute your harness events to a nickname you choose
telemetry opt-out [--repo]                                      # stop attributing them
probe drop <id> --task <name> --name "Full Name" --reason "..."  # remove a saved probe that verify re-runs
probe waive <id> --task <name> --reason "..." [--name "Full Name"]  # a saved probe isn't kept as a regression test
```

### Uninstall, and repos set up by 1.x

`uninstall` removes the task refs, `.git/light-harness/`, the lines in `.git/info/exclude` and the empty `.tasks/` folder. Task branches are kept. It refuses while tasks are in progress (`--force` drops their folders but keeps their branches), and while a finished task's work is on no branch.

Light Harness 1.3 and earlier copied itself into the work repo: `contract.md`, `scripts/harness.py`, `.harness/`, `.env.example`, a rules block in `CLAUDE.md`, permission rules in `.claude/settings.json` and lines in `.gitignore`. In such a repo, `start-task` asks you to run `uninstall` first. Uninstall removes only the harness's own content and keeps whatever else those shared files hold. It leaves the changes uncommitted for you to review. It keeps 1.x `done/*` tags and any 1.x task still in progress, which carries its own copy of the old harness: finish that task with its copy before you rely on 1.4. Commits that 1.x made stay in your history.

## What enforces what

| Mechanism | What it stops |
|---|---|
| Stage gates (`set-status`) | Skipping stages, building without approval, entering review with failing verification |
| Plan hash | Changing requirements or the plan after approval. Any edit to contract §1–§8 voids the approval and red gate. Approval also refuses a stale prompt if the plan, configuration, task state or audit reference changed during confirmation |
| Git-anchored audit trail | Task start, approval, baseline, red gate, test unlocks and verdicts are commits on `refs/light-harness/tasks/<name>`, each with a code snapshot. Gates are recomputed from that history, not from a side file. The red gate's snapshot is what locked tests are compared against |
| Guard hook (PreToolUse) | Code edits before Build or during Review, edits to locked tests, hand edits of the Status line and harness-owned contract blocks, edits to the harness's files and to agent permissions (settings, agents, commands, skills under `.claude/`) unless the approved plan lists them by a `.claude/` path in §8.1. Bash: writes to the task's contract and config (reads with `cat`, `grep`, `head` and the other read-only commands run, with quoted `|` or `;` and `/dev/null` redirects; `sed`, `awk` and `git` on them stay blocked, and the message points to the Read tool and `light-harness show`), human-only commands, faked terminals, branch switching, merges, rebases, resets, amends, branch/tag deletion, worktree changes, `rm -rf`, and tampering with the audit trail or the telemetry settings. Network commands and pushes ask first, and `.env` files are unreadable. Reviewer and sweeper subagents can't write with Write, Edit, MultiEdit or NotebookEdit, apart from the reviewer's edits of the contract. It fails closed in a harness repo if Python is missing, and it's inert in other repos |
| Plan gate (`check plan`, `approve`) | An `[Invariant]` or `[Preservation]` rule without a required input space, safe fallback for new-schema rules, oracle, unacceptable failure or allowed changes, or an incomplete opted-in exploratory sweep in §8.4 (generator, supported inputs, fallback, oracle, stage and budget); an unknown rule kind or level; an `[Invariant]` rule with a skip-type unacceptable failure and no `Fail-safe:`; on a `small` task, more than 5 §6 questions or a sweep entry without a `seed:` or with a `sample:` over 200 for a non-critical rule |
| Red gate | New tests that pass before implementation (apart from tagged Preservation sweeps), ACs missing focused tests, approved sweeps missing tagged files, new skipped tests (recorded pre-existing skips may remain), exploratory files without `test_cmd_files`, and legacy sweep runs missing JUnit results |
| `verify` | Saved probes that fail; on a `small` task, a test file over 200 KB added or changed by the task; task sweeps that fail, or that changed since the red gate; implementation code that names the harness's folders, or (once probes are saved) the harness itself, so it could tell a check apart (a tool config that ignores the folders, or a domain term, is declared in §10.3 and becomes a warning); tests that read the base copies at run time (the suite runs with them moved out of the task folder); approved sweeps missing passing evidence when due; modified, deleted or added protected files; test-runtime sniffing; skip/xfail/only markers; changes outside approved scope; stack config changed after approval; changes to agent permissions not listed under `.claude/` in the approved §8.1 (listed ones are a warning for the reviewer). Warns on swallowed exceptions, coverage exclusions, mocks in implementation code, comparisons against test literals, regression tests that only use the inputs quoted in their issue, code that names the harness before any probe is saved, and code that inspects its parent process |
| Reused verify runs | Re-running the suite and probes on unchanged code before the final gate. The implementer's last `verify`, `set-status Review` and the reviewer's `verify` reuse a run only if all of these hold: it passed for the requested scope (the selected suite, applicable locked tests and required probes), and its key still matches. Scoped evidence includes its selected file list and cannot satisfy a full run. How old the run is doesn't matter. The key covers the tracked and untracked files as they are on disk (their bytes, line endings, name case and exec bit, the working trees of embedded repos however deep, and the files in a submodule folder that isn't initialised), the names of ignored files and folders (a wholly ignored folder counts as one name, so a new file inside it doesn't change the key), the locked tests (the red-gate record), the saved probes, the config, the harness version and the harness's own code, the approval record, the base commit, the interpreter and the cleaned run environment, excluding the volatile names `PWD`, `OLDPWD`, `SHLVL` and `_` (matched case-insensitively). Relevant environment changes still invalidate reuse. When diagnostic fingerprints are available, `status` and verification miss diagnostics identify changed variable names without printing values; per-variable fingerprints use a private keyed hash. Older entries or unavailable diagnostics may report only the changed `env` component. Any change to one of them makes the next `verify` run the suite again. A run is stored only if the key is the same after it as before it. Any other real run deletes the stored one, so a failing `verify --fresh` is never followed by a reused pass. Every other `verify` check runs each time. The report says when a run was reused (`cached, key <12 hex>`), and `status` shows the same on its `Verify:` line, or `stale (changed: tree, probes)` naming the parts that changed. **`verdict pass` reuses eligible evidence for the required scope only when its key is unchanged and the run is also anchored in the audit trail**, which a real run writes when it stores a pass (a `verify-pass` line in `light-harness log`); otherwise a configured targeted task runs the approved scope. A legacy task requires another verification and review. `verdict pass --fresh` forces a run. The verdict block says which (`reused verify <label> (key <12 hex>)` or `fresh run`). So a forged stored run can at most get a task into Review, where the reviewer's checks and the final gate still apply. Editing an ignored file's content (say `.env`), or outside state the tests read (a database, the network, the clock), doesn't invalidate a stored run: use `verify --fresh` then |
| `finish-task` | A branch that differs from the code the reviewer passed; a saved probe neither promoted nor waived |
| Reviewer + verdict gate | Subtle gaming (special-casing example values), unmet ACs and rules, missing risk mitigations, unjustified deviations. The verdict also refuses Critical/High/Medium issues without `Direction: wrong result`, invalid scope/impact evidence under the new schema, unresolved blocking scope or impact even at Low severity, missing or reclassified earlier blocking findings, ineligible or unaccepted Follow-ups, and a pass when the Review tree changed |

**Limits:** the agent has a shell, so the harness makes bypass costly and visible rather than impossible. For example, the agent could write git objects through a command the guard doesn't recognise, or a script could write a stored verify run into `.git/light-harness/`. Such a stored run doesn't pass `verdict pass`, because reuse there also needs a `verify-pass` event in the audit trail, which the guard keeps agents from writing and `light-harness log` shows; the most it could do is get a task into Review. A pass stored by a run whose code was swapped and restored before it ended is still trusted by `verdict pass`; use `verdict pass --fresh` for high-stakes tasks. The defences are the guard, gates recomputed from git, and a reviewer that re-runs `verify` and reads the audit trail. For high-stakes tasks, run the review in a fresh session and glance at `light-harness log <name>`.

## Telemetry and KPIs

The harness records what happens to each task as local events. `light-harness metrics` turns them, together with the audit trail, into KPIs for the task, the agents that worked on it and, if they opt in, the engineers who drove it.

**What's recorded, and where.** Each event is one JSON line in `.git/light-harness/telemetry/events.jsonl`. That file is inside `.git`, so it's never committed or pushed. `uninstall` deletes it, and `forget <task>` drops that task's events. These are the events:

| Event | When | Main attributes |
|---|---|---|
| `command` | every gate and lifecycle command (`set-status`, `check`, `redgate`, `verify`, `verdict`, `approve`, `unlock-tests`, `start-task`, `finish-task`, `probe`) | `ok`, `reason` (first line of a refusal), `ms`; plus test counts for the red gate, failure kinds for `verify`, issues by severity and `same_class_reopened` for a verdict, and the unlock reason |
| `stage` | each status change | `from`, `to` |
| `guard` | each guard hook block or ask | `decision`, `rule` (such as `locked-test`, `stage`, `git-surgery`, `network`), `tool`, `agent_type` |
| `agent` | subagent start and stop (SubagentStart/SubagentStop hooks) | `phase`, `agent_type`, `agent_id`; the stop carries `run_s` |
| `session` | session start and end in a harness repo | `phase`, `source` / `reason` |
| `turn` | a main-agent turn starts (UserPromptSubmit) or ends (Stop/StopFailure, or the next prompt or session end after an interrupt) | `phase`, `stage`. Start: `gap_s` (time since the session's previous turn ended), `response_s` (that gap up to the human-gap cap), `capped`, `gap_start`. Stop: `turn_start`, `turn_s`, `wait_s` (time in the turn spent waiting on a human), `agent_s` (`turn_s` − `wait_s`), `interrupted` |
| `wait` | the agent waited on a human inside a turn: a permission dialog (PermissionRequest until the tool starts) or an `AskUserQuestion` until it's answered | `kind` (`permission` or `question`), `tool`, `wait_start`, `wait_s` |
| `suite` | each test-suite run the harness starts (`redgate`, the baseline run on entering Build, `verify`, and `verify` while the task is in Review), and each `verify` that reuses a stored passing run instead | `gate` (`redgate`, `baseline`, `verify` or `review`), `scope` (`full`, `targeted` or `sweep`), `duration_s`, `cache` (`hit`, `miss` or `bypass`; none for `redgate` and `baseline`), `result` (`pass`, `fail` or `interrupted`), `env_failures` (`0` for now), `key` (the verify reuse key) |

Some gate events also carry durations already worked out, so an OTel dashboard can sum or average them directly: a successful `approve` has `wait_s` (from the plan being put up for approval), and a `verdict` has `review_round`, with `lead_time_s` and `first_pass` on the final pass.

Every event also carries `ts`, `harness` (version), `repo`, `task`, `session` (the Claude Code session id) and `actor` (`agent` or `human`). It never holds code, contract text, test output or file contents. Events without a task are attributed through their session.

**KPIs** (`light-harness metrics`, or `metrics <task> --json`):
- **Task:** lead time, time in each stage, review rounds, first-pass review yield, plan approvals, test unlocks, and (from 1.7) same class reopened: issues in a later review round whose Class matches an earlier round's, or that the reviewer set back to Open after the implementer marked them Fixed (the audit trail records the issues table when each review starts and at each verdict). A rising count is the sign of example-anchored checks on a rule that holds for every input; those are the tasks to examine. These come from the audit trail, so they cover tasks from before 1.5 too.
- **Time split** (from 1.6): each task's total time (its lead time, or its age while open) split three ways, overall and by stage:
  - **Agent:** time an agent spent working on the task, shown in two parts (from 1.8.1):
    - **main:** the main agent's turns, not counting waits on a human inside them.
    - **background:** agent work while its own session has no turn running. That's subagent runs, harness commands such as `verify` and `redgate` (by their recorded duration), and a gap that ends when a background task's notification re-invokes the session (up to the human-gap cap).
  - **Human:** time spent waiting on a human. That's the gaps between a turn ending and the person's next prompt in the same session (up to the human-gap cap, 2 hours by default), plus permission dialogs and `AskUserQuestion` answers inside turns. A prompt from another session (a cross-session message) or a background-task notification isn't a human response, and any agent time inside a gap is taken out of it. A wait inside a turn stays human time even while that session's subagent runs.
  - **Idle:** everything else, such as when no session or agent was working on the task, or the part of a gap beyond the cap.

  When several sessions work on one task at once, their time is merged, with agent time counted ahead of human time, so the three always add up to the total. `metrics` shows a time-split table, `metrics <task>` shows the breakdown by stage, and `--json` holds all of it. Tasks run before 1.6 have no turn data, so they show `-`.
- **Suite runs** (from 1.9): how much test-suite running a task cost, from its `suite` events. `metrics` shows them per task, in the summary across tasks, and in a `Suite runs` table:
  - **suite runs:** runs that actually started the suite. A `verify` that reuses a stored passing run (a cache **hit**) starts nothing, so it adds no run and no minutes.
  - **cache hit rate:** hits ÷ (hits + misses), over every `verify` reuse decision, including the reviewer's. A `verdict pass` that reuses the stored run is a hit. For a targeted task the verdict can record a miss and execute the approved scope. A legacy task with stale or missing evidence refuses the verdict without a reuse decision. A `verify --fresh` or a `verdict pass --fresh` forces a run: it's recorded as `bypass`, counts as a run and in the minutes, and stays out of the hit rate. `—` means there were no reuse decisions yet. The summary pools all tasks' hits and misses.
  - **suite minutes:** the time those runs took, measured with a monotonic clock. A `verify` run's time includes its saved probes. A stored duration that is negative or not a number adds nothing.

  A run interrupted with Ctrl-C is recorded as `interrupted` with the time so far. With telemetry off nothing is recorded, so these figures read 0. In `--json`, each task and the summary carry `suite_runs`, `cache_hits`, `cache_misses`, `cache_hit_rate` (a fraction, or `null` with no decisions) and `suite_minutes`.
- **By level:** each task's level and the number of open questions in its §6, read from its live contract or, for a finished task, the newest audit-trail copy (a task without a Level line, or whose contract can't be read, counts as `standard`). `metrics` shows them per task and in a `By level` table: tasks, mean open questions, median lead time (finished tasks), median human and agent time, and mean review rounds per level. In `--json`, each task carries `level` and `questions`, and the summary `by_level`. This is how to see whether `small` tasks really cost less.
- **Agent:** red-gate refusals, `verify` failures by kind, all gate refusals per gate, guard blocks by rule, and subagent runs and time per agent type.
- **Engineer:** approval wait (from the plan being ready to it being approved), median response time between turns (from 1.8.1, the human part of each gap in a task's time, so other sessions' prompts, notifications and agent time don't count), test unlocks, prompts (guard asks that stopped for the human) and tasks and sessions. These are **per engineer only for engineers who opted in**. Otherwise they appear only in aggregate.

**Engineer identity is opt-in, under a nickname.** By default events carry no engineer at all. An engineer opts in by running `telemetry opt-in --as "<nickname>"` themselves, in their own terminal. Agents can't run it. From then on, their events carry that nickname and nothing else about them. The nickname can be anything they like, and it's stored in their own git config (`lightharness.engineer`), for all their repos, or for one repo with `--repo`. `telemetry opt-out` stops it. Telemetry never uses the git user name or email, or the name given to `approve`. The audit trail still records that name, because it's part of the approval itself.

**Tokens and cost.** Turn on Claude Code's own telemetry (`CLAUDE_CODE_ENABLE_TELEMETRY=1`) and send it to the same OpenTelemetry collector. Its events carry `session.id`, and so do the harness's, so token use and cost can be broken down by task and stage.

**Settings** (the guard blocks agents from changing them):

| Setting | Effect |
|---|---|
| `LIGHT_HARNESS_OTLP_ENDPOINT` or `git config lightharness.otlpEndpoint` | Also send each event as an OTLP/HTTP log record to this collector (e.g. `http://localhost:4318`). Best effort, with a 2 s timeout. Hook events are sent from a detached process, so a slow collector never delays a turn |
| `LIGHT_HARNESS_OTLP_HEADERS` or `git config lightharness.otlpHeaders` | Extra headers for the collector, `key=value,key2=value2` |
| `LIGHT_HARNESS_HUMAN_GAP_CAP` or `git config lightharness.humanGapCap` | How much of a gap between turns counts as human time, or as background agent time when a background-task notification ends it (the rest is idle), e.g. `2h`, `90m`, `600s` or `600`. Default `2h` |
| `LIGHT_HARNESS_TELEMETRY=0` or `git config lightharness.telemetry false` | Record nothing |

Telemetry never changes a gate's outcome. If an event can't be written or sent, the command carries on as if telemetry were off.

## Customise per task

- **Stack:** during planning, set `test_cmd`, `test_cmd_files` (for scoped red gates and approved exploratory sweeps), `test_file_globs` (optional runnable-test filter), `junit_arg` / `junit_path`, `test_globs` and `protected_globs` in `.tasks/<name>/.light-harness/config.json`. The config is frozen once the plan is approved, and the next task in the repo starts from it. Example for Jest: `"test_cmd": ["npx","jest","--ci","--reporters=default","--reporters=jest-junit"]`, `"junit_arg": ""`, `"junit_path": ".light-harness/junit.xml"`, with `JEST_JUNIT_OUTPUT_FILE=.light-harness/junit.xml` set in the environment.
- **Review speed:** `parallel` (default 3, 1 to 4) is still accepted, but sweepers and saved probes run one at a time (see "Sweeps never run in parallel"). `probe_timeout` (default 600) is how many seconds a saved probe may run before it counts as broken. Set them before approval, like the rest of the config.
- **Suite timeout:** `suite_timeout` (default 3600) is how many seconds a suite run may take. Past it, the harness kills the suite's whole process tree, releases the task's run lock and its run slot, puts the base copies back, and fails the gate with `suite timed out after N s` and exit code 124. That applies to `redgate`, `verify`, `set-status Review`, `verdict pass` and the baseline run by `set-status Build`. A saved probe that runs past `probe_timeout` also has its whole tree killed.
- **Worker count:** put `{concurrency}` in an argument of `test_cmd` and the harness replaces it with `max(1, cores ÷ slots)` for each run, e.g. `"test_cmd": ["node", "--test", "--test-concurrency={concurrency}"]`. Without the placeholder, `test_cmd` runs unchanged.
- **Scoped red gate:** set `test_cmd_files` to the test command with a `{files}` argument, and `redgate` runs only the task's own test files (code files matching `test_globs` that the task added or changed; data files such as fixtures aren't passed) instead of the whole suite. Optionally set `test_file_globs` to a nonempty list of runnable-test patterns (e.g. `["tests/*.test.mjs"]`) to exclude helper code matched by the broader `test_globs`. `test_globs` still defines test scope. The plan gate provides hints for unmatched globs and likely helper files. `{files}`, as an argument of its own, becomes one argument per file, `{concurrency}` works as in `test_cmd`, and `junit_arg` is appended as usual. For pytest: `"test_cmd_files": ["python3", "-m", "pytest", "-q", "{files}"]`. For node: `"test_cmd_files": ["node", "--test", "--test-reporter=junit", "--test-reporter-destination=.light-harness/junit.xml", "{files}"]` with `"junit_arg": ""` and `"junit_path": ".light-harness/junit.xml"`, because `node --test` reads every argument after the first file as another file. With `junit_arg` empty, `test_cmd` must name the junit reporter and its destination itself too, e.g. `["node", "--test", "--test-reporter=junit", "--test-reporter-destination=.light-harness/junit.xml"]`. If no baseline was recorded for the task, or no runnable task test files remain after filtering, the red gate runs the full suite and says so; it names any changed test files it didn't pass to the runner. With `test_cmd_files` configured and no existing files matching `test_globs`, entering Build records an empty baseline for new development. A scoped red gate can't run the passes-on-stubs check for tests parametrised from a data file the task changed, or for tests in files the runner collects but `test_globs` doesn't match; full verification still runs them. Every red-gate refusal still applies (a new test passing on the stubs, a new skipped test (recorded pre-existing skips may remain), an AC no test references, a missing `[sweep]` tag, a collection error), and a test that passed before the task is still existing even inside a file the task changed. Full verification requires every test that passed before the task (the baseline), along with the task's own tests. With targeting configured, plain verification checks the locked story tests and approved scoped files. The red-gate block says `Mode: scoped to N task test files` or `Mode: full suite`, and `metrics` counts the scoped run as `targeted`. Without `test_cmd_files`, the red gate runs the full suite as before. Set it during planning: it is frozen with the rest of the config.
- **Slots vs `{concurrency}`:** `lightharness.slots` limits how many suite runs share the machine at once; it does not limit how many test files one run starts. Only `{concurrency}` in `test_cmd` does that. Without it, `node --test`, jest and vitest run as many files at once as the machine has cores, and so does `pytest -n auto`, whatever slots is set to, so two suites at once can overload the machine. `redgate`, `verify`, the Build baseline and `check plan` warn when `test_cmd` uses one of these runners with no `{concurrency}` (the warning never fails a gate). The explorer suggests it while planning, and the next task starts from the finished task's config.
- **Changing concurrency or timeouts after approval:** the config is frozen at approval, and `verify` fails if it changes. For changes that only affect how the suite runs, a human can edit `.tasks/<name>/.light-harness/config.json` and run the human-only `amend-config --task <name> --name "Full Name" --reason "..."` in Build, Review or Rework, with no re-approval and no new red gate. It accepts only:
  - the runner's concurrency argument in `test_cmd`, in either direction: node `--test-concurrency=N`, pytest `-n N` / `--numprocesses N` (`auto`, `logical`), jest and vitest `--maxWorkers=N` (or `{concurrency}` for N). It must sit right after the runner (`--test`, `pytest`, `jest`, `vitest`) or, for pytest, jest and vitest, be the last argument. jest's `-w` and npm-script wrappers (`npm test -- …`) aren't recognised;
  - `parallel` (1 to 4);
  - `suite_timeout` and `probe_timeout`: lowered freely, raised up to 3× the value approved with the plan. `verify` lists every raised timeout so the reviewer checks probes and tests that rely on it.

  Anything else (other `test_cmd` arguments such as filters or paths, `test_globs`, `protected_globs`, `red_exit_codes`, `junit_arg`, reporters) is refused with the field named, and needs `set-status Plan` and a new approval. The audit event (`config-amended by <name>: <changes> — <reason>`) records the new config and appends the amendment to the approval note in the contract snapshot. `verify` uses the config from that event. A new `approve` replaces earlier amendments.

### Sharing the machine between parallel tasks

Every suite or probe run the harness starts takes one **machine-wide run slot**, shared by every repo on the computer. When all slots are taken, the command waits, with no time limit, and says who is ahead, e.g. `waiting for a run slot: repo-b/task-x running redgate (4 min)`. The slot is held only around the suite or probe run itself, and the base copies stay in place while a command waits.

- **How many slots:** the human's user-level git config `lightharness.slots`, e.g. `git config --global lightharness.slots 2`. Without it (or if it isn't a positive whole number), it's `max(1, cores ÷ 8)`. Agents can't change `lightharness.*` settings.
- **Where they live:** one small file per running slot in `%LOCALAPPDATA%\light-harness\slots\` (Windows), `~/Library/Caches/light-harness/slots/` (macOS) or `$XDG_CACHE_HOME/light-harness/slots/` (`~/.cache/…`, Linux). It's safe to delete the folder when nothing is running.
- **Killed runs don't block anyone:** a slot or a task's run lock records its holder's process id and start time. If that process is gone, or the id now belongs to a later process, the next run takes over at once, on every OS. If a killed command left its suite running, the next run of that task stops the suite first and says `stopped an orphaned suite from a killed run (pid N)`.
- **A temp folder per run:** each suite or probe run gets its own new, empty `TEMP`/`TMP`/`TMPDIR`: `<drive>:\lh-tmp\<task>-<pid>` on the drive of your TEMP folder (Windows; `<TEMP>\lh\…` if that can't be created), or `$TMPDIR/lh/<task>-<pid>`. It's removed when the run ends, whatever the outcome, and a killed run's folder is removed by the next run that starts. Your own `TEMP` is unchanged outside harness runs. When a run leaves more than 50 entries in its folder, `verify` warns that the suite's own clean-up looks broken. The harness's own tests point the temp root elsewhere with `LIGHT_HARNESS_TEMP_ROOT`; it's never passed on to a suite.
- **Load in `metrics`:** suite-run records also store the slot count, the runs in progress when the run took its slot, the load average (not on Windows) and the time spent waiting for a slot. Waiting isn't counted as suite time. `metrics` shows a `Suite load` row once records carry these fields.
- **One user per machine (this version):** the temp root (`<drive>:\lh-tmp` on Windows, `$TMPDIR/lh` elsewhere) is shared by every account on the computer. Each run's folder and its owner record are private to you. But another local account that creates or controls that root, or plants names in it, can stop your runs from starting, or make your own clean-up remove a live run's temp folder. Light Harness doesn't defend against another account acting on purpose. On a computer that several people log in to, treat that as a known limitation.

## Repository layout

```
.claude-plugin/marketplace.json      marketplace (this repo is installable directly)
plugins/light-harness/
  .claude-plugin/plugin.json
  skills/task-{init,plan,implement,review}/SKILL.md    stage commands
  agents/{explorer,test-author,reviewer,sweeper}.md    subagents
  hooks/hooks.json         SessionStart → scripts/session.sh, PreToolUse → scripts/guard.sh,
                           Session/Subagent start and stop, UserPromptSubmit, Stop,
                           PermissionRequest, PostToolUse → scripts/telemetry.sh (async,
                           except SessionEnd)
  bin/light-harness        the command line (a Python launcher for scripts/harness.py)
  rules.md                 working rules added to sessions in repos with tasks
  scripts/harness.py       gate engine
  scripts/hook_guard.py    guard rules (file edits, reads, Bash)
  scripts/guard.sh         cross-platform Python launcher for the guard
  scripts/session.sh       puts bin/ on PATH, passes on the session id, adds rules.md to the session
  scripts/telemetry.py     event log, opt-in engineer nickname, OTLP export, KPIs
  scripts/telemetry_hook.py, telemetry.sh   session, subagent, turn and wait events (fail open)
  template/                contract and default stack config for new tasks
tests/selftest.sh          end-to-end gate test (also run in CI)
sweeps/                    generated sweeps in the dedicated pytest suite
pytest.ini                 pytest discovery and the `sweep` marker
```

## Contributing

1. Change things under `plugins/light-harness/`.
2. Run `bash tests/selftest.sh` (Linux or WSL; it needs `script` from util-linux). It drives toy tasks through every stage, including deliberate gaming attempts that must be caught. It also checks that the repo, the main checkout and the task branches end up free of any harness residue.
3. Run `python -m pytest -q tests` for routine regression. Keep exploratory sweeps task-local under `.light-harness/sweeps/` without `@pytest.mark.sweep`. Keep a full sweep deliberately retained for repeat use under `sweeps/` with `@pytest.mark.sweep`. Run the dedicated suite with `python -m pytest -q -m sweep sweeps`. See [the inventory](docs/sweeps.md) for the focused cases retained under `tests/`.
4. Run `claude plugin validate --strict .`
5. Bump `version` in `plugins/light-harness/.claude-plugin/plugin.json` and `__version__` in `scripts/harness.py`, so users get the update via `/plugin update`.

CI runs the self-test, the pytest modules and the sweeps (`-m sweep`) on Python 3.9 and 3.12, validates the manifests, and checks the hook launcher and a task start on Windows.

## Citing Light Harness

Light Harness was designed and created by Ehtesham Ahmed (Algomade Consulting). If you use it, or adapt its design or code in your own harness, workflow or writing, please cite it. GitHub's **Cite this repository** button gives the citation in APA and BibTeX, from [CITATION.cff](CITATION.cff).

## License

Copyright 2026 Ehtesham Ahmed. Licensed under the [Apache License, Version 2.0](LICENSE).

If you redistribute Light Harness or a work derived from it, under any name, keep the [NOTICE](NOTICE) file with it and mark the files you changed (sections 4(b) and 4(d) of the License). Versions up to 1.6.0 were released under the MIT License, and 1.6.1 onward are under Apache 2.0.

"Light Harness™" is a trademark of Ehtesham Ahmed, and "Algomade™" is a trademark of Algomade Consulting. The License grants no right to use either for your own product or fork (section 6), other than to say where the work comes from.
