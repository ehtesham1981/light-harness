# Contract: <task name>

Status: Draft

> Sections 1–8 form the **plan region**. Changes to the approved plan require fresh approval. The task’s audit trail records approvals and config amendments.
> Blocks marked `harness:` (Status line, approval, red gate, verification, verdict, status log) are owned by the `light-harness` command. Agents must never edit them by hand.

<!-- harness:plan -->
## 1. Task

<!-- harness:goal -->
**Goal:** <one or two sentences: what outcome, for whom>
**Context / trigger:** <why now, who asked, where this runs>
**Inputs:** <data, files, APIs, parameters>
**Outputs:** <files, records, responses, side effects>
**Constraints:** <systems it may touch, data sensitivity, performance, deadline>
**Expected lifespan:** <throwaway | reused | likely permanent>
**Level:** <small | standard | critical> — <one-line reason>
<!-- /harness:goal -->

## 2. Business Rules
<!-- harness:finding-scope-impact-v1 -->

A rule is an Example rule unless tagged. Tag open-ended rules as `[Invariant]` or `[Preservation]`. State the supported `Input space:` and safe fallback under `Otherwise:` as indented sub-bullets, along with `Oracle:`, `Unacceptable failure:` and `Allowed changes:`. The approved §2 defines behavior; an optional §8.4 sweep records evidence for a named high-risk rule. For example:

```
- BR-2 [Preservation]: commands the guard already blocks or allows keep their outcome
  - Input space: prefixes × command words × targets × separators, including ones the rule doesn't know
  - Otherwise: refuse inputs the guard cannot classify with confidence
  - Oracle: the guard at the base commit (light-harness baseline <path>)
  - Unacceptable failure: allowed now but blocked before; blocking more is acceptable only if listed
  - Allowed changes: EX-3, EX-4
```

An `[Invariant]` rule whose unacceptable failure is something skipped, reused, cached or not run also states `- Fail-safe: …` (on doubt or any error, do the full work). On a `small` task, an opted-in sweep uses a seeded sample of at most 200 cases unless the rule is tagged `[Invariant, critical]` or `[Preservation, critical]`.

<!-- harness:rules -->
- BR-1: <rule, stated precisely enough to test>
<!-- /harness:rules -->

## 3. Examples

<!-- harness:examples -->
| ID | Input | Expected output | Notes |
|----|-------|-----------------|-------|
| EX-1 | <input> | <expected> | <happy path / edge / error> |
<!-- /harness:examples -->

## 4. Acceptance Criteria

Each criterion must be observable and testable. Tests reference criteria by ID (e.g. `AC-1`).

<!-- harness:acs -->
- AC-1: <Given … When … Then …>
<!-- /harness:acs -->

## 5. Out of Scope

- <explicitly not doing>

## 6. Open Questions

Only questions whose answer changes scope, behaviour or risk. Record a default the human accepts as `<question> — <answer> (default accepted)`. A `small` task has at most 5.

- <question> — <answer / owner>

## 7. Exploration
*(filled by the explorer subagent during /light-harness:task-plan)*

### 7.1 Findings
<what exists today: code, data, systems, conventions, dependencies discovered>

Assumptions: <decisions the explorer made instead of asking, for the human to see at approval>

### 7.2 Risks
<!-- harness:risks -->
| ID | Risk | Likelihood | Impact | Mitigation |
|----|------|------------|--------|------------|
| R-1 | <risk> | <L/M/H> | <L/M/H> | <mitigation> |
<!-- /harness:risks -->

### 7.3 Impact Analysis
<!-- harness:impact -->
| Area / file / system | Change | Blast radius | Rollback |
|----------------------|--------|--------------|----------|
| <area> | <change> | <who/what is affected> | <how to undo> |
<!-- /harness:impact -->

## 8. Implementation Plan

### 8.1 Files in scope
Paths or globs the implementation may create or change. Changes outside this list fail the anti-drift check unless recorded in §10.3. Agent permissions and agents (`.claude/settings.json`, `.claude/settings.local.json`, `.claude/agents|commands|skills/**`) may change only if listed here by a `.claude/` path; §10.3 can't sanction them.
<!-- harness:scope -->
- <src/path/or/glob>
<!-- /harness:scope -->

### 8.2 Interfaces
<function signatures, CLI usage, schemas: what the stubs will expose before the red gate>

### 8.3 Steps
Each step names the AC(s) it satisfies.
<!-- harness:steps -->
1. <step> (AC-1)
<!-- /harness:steps -->

### 8.4 Test Strategy
Map every AC to focused regression tests. For a high-risk rule the human chooses to sweep, add a `BR-n [sweep]` entry with these indented sub-bullets:

```markdown
- BR-n [sweep] → test_br_n_sweep.py
  - Generator: deterministic dimensions and values, with a fixed seed if sampled
  - Supported inputs: input classes the sweep must cover
  - Fallback: safe behavior when an input is unsupported or the rule cannot decide
  - Oracle: how the expected outcome is computed, including fallback cases
  - Stage: Build
  - Budget (seconds): 60
```

Use `Build` or `Review` for the stage. Put each rule's exploratory tests in its own test files under `.light-harness/sweeps/` and configure `test_cmd_files`. The red gate locks the files. Verification runs the sweep at the approved stage, reports a timeout, and reuses eligible passing evidence. For a cheap generated test in the tracked suite, use `BR-n [sweep] [in-suite]` with its generator and oracle. Keep the `<!-- sweep-policy: opt-in -->` marker inside the test strategy block when editing the plan's Markdown.

If `test_cmd_targeted` is configured, include one top-level `- Regression: scoped` or `- Regression: full` in the block below. For scoped regression, list approved runnable test files as indented bullets with backticked repo-relative paths. Include downstream tests identified by §7.3. Locked story tests are included automatically, so the list can be empty. Changing the approved regression scope requires reapproval.
<!-- harness:test-strategy -->
<!-- sweep-policy: opt-in -->
- AC-1 → <unit / integration test description, examples used>
<!-- /harness:test-strategy -->
<!-- /harness:plan -->

## 9. Plan Approval
<!-- harness:approval -->
_Check the current approval with `light-harness status` and its history with `light-harness log --task <name>`. A human runs `light-harness approve --task <name> --name "Full Name"` in their own terminal._
<!-- /harness:approval -->

## 10. Build Record

### 10.1 Red Gate
<!-- harness:redgate -->
_Not run._
<!-- /harness:redgate -->

### 10.2 Implementation Notes
<what was built, per plan step, and anything the reviewer should know>

### 10.3 Deviations from Plan
Any file changed outside §8.1, or any step done differently, with justification. Each listed path is surfaced to the reviewer as a warning.
<!-- harness:deviations -->
<!-- /harness:deviations -->

### 10.4 Verification
<!-- harness:verify -->
_Not run._
<!-- /harness:verify -->

## 11. Review

### 11.1 Acceptance Criteria Check
*(reviewer ticks each AC only after confirming it with evidence)*
<!-- harness:ac-check -->
- [ ] AC-1
<!-- /harness:ac-check -->

### 11.2 Issues
Severity: Critical | High | Medium | Low. Status: Open | Fixed | Resolved | Won't fix | Follow-up.
Only the reviewer sets **Resolved**. **Won't fix** is allowed for nonblocking Low findings only. Unresolved Critical, High or Medium findings block PASS. Findings with blocking scope or impact also block regardless of severity; they must be resolved, not deferred or waived. Keep earlier blocking findings visible with their blocking classification until verified resolution.
Direction: every Critical, High or Medium issue states `Direction: wrong result` (a wrong result could get through, or a gate crashes) in its description. An issue that can only cause extra work (an extra run, an extra block) is `Direction: more work` and Low.
Scope and impact: give each finding a unique `RV-n` ID, cite the approved BR, AC or Plan, describe concrete input, expected behavior and observed impact, and state `Scope: supported`, `Scope: fallback`, `Scope: outside` or `Scope: uncertain`, and `Impact: contract violation`, `Impact: regression`, `Impact: unsafe` or `Impact: benign`. Supported, fallback or uncertain scope, or contract violation, regression or unsafe impact, blocks PASS until resolved. The approved §2 defines scope, not the sweep generator.
Follow-up: only from review round 3, propose a Low, benign, outside-scope finding whose approved fallback is met, with `Direction: more work` and an approved BR or AC reference (cite the affected BR if the plan has open-ended rules). An earlier blocking finding cannot become a Follow-up. Before PASS the human must run `light-harness accept-follow-up RV-n --task <name> --name "Full Name" --reason "..."` for each proposal. Acceptance is tied to the exact finding, review round and plan approval. Accepted Follow-ups appear in the verdict with a `gh issue create` command.
Class: the defect class, as `<short name>: <its dimensions>` (examples go in the description). Another instance of an earlier class reuses its short name. `-` for none.
<!-- harness:issues -->
| ID | Severity | Status | Area | Class | Description | Ref (AC/BR/Plan) |
|----|----------|--------|------|-------|-------------|------------------|
<!-- /harness:issues -->

### 11.3 Review Summary
<reviewer's overall assessment. For approved sweeps: check the generator, supported inputs, fallback and oracle. Record the stage, coverage, result, any reused evidence, and any probes saved. For legacy independent sweeps, include the method, sample size, number of differences and whether the sweep was checked or re-run.>

For legacy independent sweep obligations only, record the frozen generator in this format:

Frozen generator BR-n: <dimensions and values>; seed <n>

### 11.4 Verdict
<!-- harness:verdict -->
_Pending._
<!-- /harness:verdict -->

## 12. Status Log
<!-- harness:status-log -->
<!-- /harness:status-log -->
