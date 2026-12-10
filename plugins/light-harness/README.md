# light-harness

Lightweight gated harness for development tasks in Claude Code: contract-driven `task-init`, explorer-led `task-plan` with human approval, red/green `task-implement` with anti-gaming and anti-drift checks, and an independent `task-review` gate. It leaves nothing in the work repo: each task runs in its own git worktree, its contract, audit trail and telemetry live inside git, and a finished task is a branch holding only the reviewed work.

Install:

```
/plugin install light-harness --marketplace ehtesham1981/light-harness
```

Commands: `/light-harness:task-init`, `/light-harness:task-plan`, `/light-harness:task-implement`, `/light-harness:task-review`.
Subagents: `light-harness:explorer`, `light-harness:test-author`, `light-harness:reviewer`, and `light-harness:sweeper` for previously approved independent sweeps.
Review speed (1.8):
- `verify` reuses a passing run of the suite and probes for as long as its key (code, locked tests, probes, config, harness version and the run environment) is unchanged, however old it is; it says `cached, key <12 hex>`, and `status` shows it too. `verify --fresh` forces a full run.
- Saved probes run one at a time under `probe_timeout`.
- `baseline --out <dir>` (a new or empty folder) gives each sweeper its own base copies.
Parallel tasks share the machine (2.0):
- Suite and probe runs take a machine-wide run slot (`git config --global lightharness.slots N`, default cores ÷ 8) and wait, saying who is ahead, when all are taken. `{concurrency}` in `test_cmd` becomes cores ÷ slots; slots alone doesn't cap how many test files one run starts, so the gates warn when a parallel runner has no `{concurrency}`.
- A human can record a concurrency or timeout change after approval with `amend-config --task <name> --name "Full Name" --reason "..."` (human-only; audited; no re-approval or new red gate).
- A suite past `suite_timeout` (default 3600 s) is killed with its process tree and fails the gate with exit 124. A killed run's lock or slot is taken over at once on every OS, and its orphaned suite is stopped.
- Each run gets its own empty TEMP folder (`<drive>:\lh-tmp\…` on Windows, `$TMPDIR/lh/…` elsewhere), removed afterwards (one user per machine in this version; see the README).
Plan-scoped regression and separate repository sweeps (2.4.0, #15):
- With `test_cmd_targeted`, Build, Rework, and Review use targeted checks. An approved scoped plan names regression files to run alongside locked story tests. An approved full plan requires the full suite at final PASS. See [configuration and examples](../../docs/plan-regression.md).
- `verdict pass` reuses an eligible, audit-anchored verification pass when its key is unchanged for the approved scope and reviewed revision and otherwise runs the approved check for a configured targeted task. Legacy tasks require eligible full evidence or an explicit `verdict pass --fresh`.
- Routine pytest discovery uses `tests/`. Run retained full sweeps separately with `python -m pytest -q -m sweep sweeps`. See the [inventory](../../docs/sweeps.md).
Task-scoped sweeps:
- Ordinary rules use focused tests, verification for the approved scope and independent review. A human opts in to a generated sweep with `BR-n [sweep]` in §8.4 and approves its generator, supported inputs, fallback, oracle, stage and runtime budget. The red gate locks its task files in `.light-harness/sweeps/`. `verify` checks the locked bytes, runs each sweep through `test_cmd_files` when due, and reports timeouts. The runner must write a JUnit report. An unchanged passing run can carry evidence from Build through Review. Existing approvals retain their original sweep and probe obligations.
- Keep `.light-harness/` out of regression discovery. Use `BR-n [sweep] [in-suite]` for a cheap generated regression test in the tracked suite. Track every AC in the regression tests.
- One sweep at a time per machine: every sweep pass, and every sweeper's script run with `light-harness sweep-run -- <command…>`, takes the machine-wide sweep lock. `parallel` is still accepted but no longer fans sweepers or probes out.
- Each saved probe becomes a tracked regression test before PASS (`probe promote <id> --test <path>`), or a human waives it (`probe waive <id> --reason "..."`, human-only); `verdict pass` and `finish-task` refuse until then.
Docs alignment (2.3.1, #65):
- No engine change. The README, session rules and contract template now describe 2.3.0 behaviour: opt-in sweeps, scope/impact findings that block PASS even at Low, human-accepted Follow-ups from round 3, the stale approval prompt refusal and `test_file_globs`. Bumped so installed copies of 2.3.0 pick up the new rules and template.
Scoped red gate (2.2.0, #31):
- With `test_cmd_files` in the task config (the test command with a `{files}` argument, e.g. `["python3", "-m", "pytest", "-q", "{files}"]`, or for node `["node", "--test", "--test-reporter=junit", "--test-reporter-destination=<junit_path>", "{files}"]` with `junit_arg` empty), `redgate` runs only the task's own test files (a test reading a changed data file, or in a file `test_globs` doesn't match, gets no passes-on-stubs check there); every refusal still applies, and verification follows the approved scope. Full verification requires every test that passed before the task to pass. `metrics` counts the scoped run as `targeted`. Without it, the red gate runs the full suite.
- 2.2.1 (#56): when no file matches `test_globs` on entering Build, an empty baseline is recorded so the red gate stays scoped (`check plan` hints about it); a remaining full-suite fallback prints a loud warning with the fix. The baseline also lists tests that skipped before the task (e.g. platform skips): the red gate and `verify` let those keep skipping; any other skip still refuses. Optional `test_file_globs` (set while planning) limits the files the scoped red gate passes to the runner to its own test-file pattern, e.g. `["tests/*.test.mjs"]`, so a changed helper module under `test_globs` isn't run on its own (`test_globs` still decides what is locked).
- Globs (`test_globs`, `protected_globs`, §8.1 scope, …) match like fnmatch: `*` also crosses `/`, so `tests/*.test.mjs` matches `tests/a/b.test.mjs` too; since 2.2.1 `**/` also matches zero folders, so `tests/**/*.test.mjs` matches `tests/a.test.mjs` as in gitignore. `check plan` hints when a glob of the task's own matches no file.
Guard speed (2.1.1):
- The session start records the Python interpreter once, so the guard and the CLI skip the version probe on every call; a plain `Read` is decided in the shell without starting Python. Guard decisions are unchanged.
Fewer questions, fewer review rounds (2.2.0, #22):
- Levels: §1 has `**Level:** small|standard|critical — reason`, proposed by `task-init` for you to confirm (no line = standard). `task-init` reads the request first, shows a draft with `Assumption:` labels, and asks at most 3 questions per message, each with an example and a recommended default. A `small` task allows at most 5 open questions, seeded sweeps of at most 200 cases (unless a rule is tagged `[Invariant, critical]`) and test files up to 200 KB; `critical` runs like `standard` for now.
- Review rounds: the round (1 + times in Rework) shows in `status` and the verdict. In §2, open-ended rules state supported `Input space:` and a safe `Otherwise:` outcome. The reviewer judges each finding against that approval and records the concrete impact. Violations of approved behavior or fallback, regressions, data loss, hangs and other unsafe outcomes block. From round 3, a human can record acceptance of a benign outside-scope finding with `accept-follow-up RV-n --name "Full Name" --reason "..."`. Approved behavior changes go through Rework, Plan and fresh approval.
- The reviewer and sweeper can't write: the guard blocks their edits except the reviewer's contract edits, and `verdict pass` refuses when tracked files changed since Review began.
CLI (on PATH in Claude Code sessions): `light-harness`. KPIs: `light-harness metrics`, including each task's level and a by-level table, each task's time split into agent, human and idle time and its test-suite cost: suite runs, cache hit rate and suite minutes (engineer KPIs are opt-in, under a nickname).

Full documentation: see the repository README.
