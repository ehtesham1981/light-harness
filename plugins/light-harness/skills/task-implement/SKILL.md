---
name: task-implement
description: Stage 3. Run the test-author subagent, pass the red gate, implement the approved plan until green, then run verification (red-gate integrity, anti-gaming, anti-drift). Status becomes Build.
disable-model-invocation: true
argument-hint: [task name]
---

You are running **/light-harness:task-implement** as the implementer.

**Which task.** Each task has its own folder, `.tasks/<name>/` (a git worktree on branch `task/<name>`), and this session works on one task. Use the task named in `$ARGUMENTS`, else the task this session started or worked on earlier, else run `light-harness tasks` and use the only task in progress, or ask the human which one. Below, `<name>` is that task:
- Add `--task <name>` to every `light-harness` command (they're shown that way below). If `light-harness` isn't found, use `sh "${CLAUDE_PLUGIN_ROOT}/bin/light-harness"` in its place, and give subagents that full command too.
- The task's contract is `.tasks/<name>/.light-harness/contract.md` (ignored by git, never committed). Scope paths and all code and test files are inside `.tasks/<name>/`. Run tests and git commits there, e.g. `cd .tasks/<name> && python3 -m pytest`.
- Tell every subagent the task folder, the task name and the contract path in its brief.
- If this session was opened inside a task folder itself, paths are relative to it and `--task` is optional.

### 0. Preconditions
Run `light-harness status --task <name>`.
- Status **Plan** with a valid approval, or **Rework**: run `light-harness set-status Build --task <name>`.
- Status **Build**: you're resuming. Continue from the first incomplete step below.
- Anything else, or approval missing or invalid: stop and tell the human what's needed. Never approve on their behalf.

If resuming from **Rework**, read every unresolved issue in §11.2 first. **Your work list is the defect classes those issues name** (their Class column), in addition to the plan, not the instances they list:
- Fix the class. An issue's examples show where the class bites; other inputs of the same class must be fixed too.
- A regression test covers the class's dimensions (a generated sweep over them), not only the inputs quoted in the issue. `verify` warns about a regression test whose inputs all come from its issue's text.
- Before handing back, run the Invariant/Preservation sweep tests and `light-harness verify --task <name>`, which also re-runs the reviewer's saved probes, and check the fix didn't open a new hole in the same rule.
- **Promote every saved probe before handing back.** Add a small, fast regression test to the suite, named after its rule and defect class (e.g. `test_br2_quoted_separator_regression`), with the probe's fixed inputs and the probe's id (e.g. `RV-1.1`; the issue's id alone isn't enough) in its docstring or title. `probe promote` takes only a test file (`test_globs`) this task added or changed. Commit it as a step-N commit, then run `light-harness probe promote <id> --test <path> --task <name>`. The reviewer reviews the promoted test like any other; `verdict pass` and `finish-task` refuse while a probe is neither promoted nor waived (a human-only `probe waive`).
- If you believe a saved probe is wrong (it ignores the rule's `Allowed changes:`, or crashes), don't work around it: explain why in §10.3 and ask the human to run `python "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" probe drop <id> --task <name> --name "Full Name" --reason "..."` in their own terminal, in the project's main folder.
- You may set an issue's status to **Fixed**, but never to Resolved.
- Leave **Follow-up** rows alone: from review round 3 the reviewer may mark an issue that is neither a regression nor inside the approved sweep as a Follow-up. It doesn't block a pass and is handed to the human as a separate issue, so it isn't part of this round's work. Don't change its status or its `Direction:`.

### 1. Tests first (skip if the red gate is already ✓)
Delegate to the **`light-harness:test-author`** subagent: "Write the acceptance tests from contract.md §2–§4 and the §8.4 test strategy, targeting the §8.2 interfaces. Report the AC → tests mapping."
Review what it wrote: every AC covered, examples used verbatim, real assertions, and a generated sweep (tagged `BR-n [sweep]`) against the oracle for every `[Invariant]` or `[Preservation]` BR, with dimensions that include values the rule doesn't recognise. Sweeps live in the task's `.light-harness/sweeps/` (never committed), and the config needs `test_cmd_files` to run them.
On a `small` task (§1 `**Level:** small`), check also that each sweep follows its §8.4 entry's `seed:` and `sample:` (at most 200 cases unless the rule is tagged `critical`), and that no test file is over 200 KB: `verify` fails on a test file added or changed by a small task that is larger than 200 KB, so generate expected results from a small fixture set or from `light-harness baseline` instead of committing a large golden file.

### 2. Stubs
Create the minimal stubs from §8.2 (correct signatures, bodies raising `NotImplementedError`) in files within §8.1 scope, so tests import and fail on behaviour, not on collection errors. Write no logic yet.

### 3. Red gate
Run `light-harness redgate --task <name>`. It checks that every AC is referenced by a test added or changed in this task, that every Invariant/Preservation BR has a `[sweep]`-tagged test, that the suite fails against the stubs, and that none of this task's new tests passes vacuously. A Preservation sweep may pass on stubs that keep the old code: the red gate lists it instead of refusing when the test's own name contains `sweep` and its docstring or title holds `BR-n [sweep]` for a `[Preservation]` rule. Tests that already passed before the task started (from the task it builds on, or existing code) are expected to pass and must keep passing. It then locks the tests: it records a snapshot of them in the task's audit trail (nothing is committed to the branch). With `test_cmd_files` in the config it runs only this task's test files (the block says `Mode: scoped to N task test files`); otherwise the full suite (`Mode: full suite`). The checks are the same either way, and `verify` runs the full suite.
- If tests error on import, fix the **stubs**.
- If a new test passes against the stubs, send it back to the test-author.
- If the red gate warns that an existing test fails against the stubs, the stubs replaced working code. Keep that behaviour, because `verify` requires every existing test to pass again.
- Use `--allow-passing "<reason>"` only for a new test that legitimately passes on stubs (e.g. "input validation already handled by the framework"), and tell the human you did.

### 4. Implement the plan
Work through §8.3 step by step:
- Implement only what the step needs, within §8.1 scope. If you must touch another file, first add `- path — reason` to §10.3 Deviations.
- Run the tests after each step. Commit each step in the task folder: `cd .tasks/<name> && git add -A && git commit -m "step N: <summary>"`.
- **Tests are locked.** If you believe a test is wrong, stop, explain in §10.3, and ask the human to run `python "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" unlock-tests --task <name> --name "Full Name" --reason "..."` in their own terminal, in the project's main folder. Never work around a test.
- **Config is frozen.** If the suite only passes with capped concurrency, or needs a longer timeout, ask the human to edit `.tasks/<name>/.light-harness/config.json` and run `python "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" amend-config --task <name> --name "Full Name" --reason "..."` in their own terminal. It accepts only the runner's concurrency argument, `parallel` and timeouts (raised up to 3×); anything else needs re-approval.
- No special-casing of example values, no test-runtime detection, no skips, no swallowed exceptions to force green.

**Slow suites.** `redgate` (unless `test_cmd_files` scopes it to this task's test files) and `verify` run the project's whole suite, and may first wait for a machine-wide run slot while other tasks' suites run. When the suite takes more than a minute or two, run `redgate` and `verify` in the background (Bash `run_in_background`) and wait for the notification, or give the Bash call a `timeout` above the expected suite time. Don't let the tool kill a gate mid-run and retry in a loop: a killed run is cleaned up by the next one, but the work is lost. A suite past `suite_timeout` fails with exit 124.

### 5. Verify
Run `light-harness verify --task <name>`. This checks:
- **Red-gate integrity**: locked tests and protected files are byte-identical; every red-gate test now runs and passes, and so does every test that passed before the task (the baseline), in either red-gate mode. Renaming, deleting or skipping one of those fails `verify`.
- **Green**: the full suite passes.
- **Anti-gaming**: no runtime sniffing, skips, or focus markers since approval; warns on broad exception handlers, coverage exclusions, mocks in implementation code, and comparisons against test literals.
- **Anti-drift**: plan unchanged since approval; every changed file is in §8.1 scope or declared in §10.3.
- **Traceability**: every AC still has a test, and every Invariant/Preservation BR a `[sweep]`-tagged test.
- **Saved probes**: every sweep the reviewer saved with `light-harness probe add` passes. Implementation code must not be able to tell it is being checked: code that names the harness's folders (`.light-harness-base`, `.light-harness`) fails (a tool config that only ignores them is declared in §10.3); code that names the harness warns, and fails once probes are saved (if it's a genuine domain term, declare the file in §10.3 with the reason); code that inspects its parent process gets a warning. The suite and the probes run with `.light-harness-base/` moved out of the task folder and without agent-session markers (`CLAUDECODE`, `CLAUDE_CODE_*`, `CLAUDE_PROJECT_DIR`, `LIGHT_HARNESS_*`) in their environment, as in CI.
- **Over-fit** (warning): a rework regression test whose inputs all come from its issue's text.

Fix every ✗ and re-run until it passes. For each ⚠, either fix it or explain it in §10.2 so the reviewer can judge it.

A passing run of the suite and probes is reused for as long as the code, config, probes, gates, harness version and run environment stay exactly the same (however old it is), so `/task-review` and its `verdict pass` don't run them again for nothing. `verify` says when it reused a run (`cached, key <12 hex>`), `status` shows whether the next `verify` would, and `verify --fresh` always runs everything.

### 6. Record and hand off
Fill §10.2 Implementation Notes: what each step delivered, how to run the result, known limitations, and the explanation for any ⚠. Commit any remaining work on the task branch (the contract isn't part of the branch). Then report to the human: steps completed, test count, verification result, deviations, and "Next: `/light-harness:task-review`".

Status stays **Build**. `/light-harness:task-review` moves it to Review.

<!-- Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE). SPDX-License-Identifier: Apache-2.0 -->
