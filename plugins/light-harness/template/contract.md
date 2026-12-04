# Contract: <task name>

Status: Draft

> This file is the single source of truth for the task. Sections 1–8 form the **plan region**: once the plan is approved, any edit there invalidates the approval.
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

A rule is an Example rule unless tagged. Tag open-ended rules as `[Invariant]` or `[Preservation]`. Write the supported inputs and the safe fallback as indented sub-bullets with the oracle, unacceptable failure and allowed changes. §2 defines approved behavior. §8.4 describes sweep evidence.

```
- BR-2 [Preservation]: commands the guard already blocks or allows keep their outcome
  - Input space: the documented prefixes, command words, targets and separators
  - Otherwise: refuse commands the guard cannot classify with confidence
  - Oracle: the guard at the base commit (light-harness baseline <path>)
  - Unacceptable failure: allowed now but blocked before; blocking more is acceptable only if listed
  - Allowed changes: EX-3, EX-4
```

An `[Invariant]` rule whose unacceptable failure is something skipped, reused, cached or not run also states `- Fail-safe: …` (on doubt or any error, do the full work). On a `small` task, tag a rule `[Invariant, critical]` or `[Preservation, critical]` to sweep it in full instead of a seeded sample of at most 200 cases.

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
Map every AC to the tests that will prove it. For each `[Invariant]` or `[Preservation]` rule, add a sweep entry: a bullet with `BR-n [sweep]` and the test, naming its `generator:` (the dimensions and their values, including ones the rule doesn't recognise; a full cross product or a fixed seed) and its `oracle:` (how each expected outcome is computed), on that line or its sub-bullets. The sweep file goes in the task's `.light-harness/sweeps/` (never committed; the config needs `test_cmd_files` to run it). For a cheap sweep kept in the tracked suite, write `BR-n [sweep] [in-suite]`. Examples illustrate; the sweep proves.
<!-- harness:test-strategy -->
- AC-1 → <unit / integration test description, examples used>
<!-- /harness:test-strategy -->
<!-- /harness:plan -->

## 9. Plan Approval
<!-- harness:approval -->
_Not approved. A human runs `light-harness approve --task <name> --name "Full Name"` in their own terminal._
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
Only the reviewer sets **Resolved** after checking the fix. Keep the original scope and impact when closing a blocking finding. **Won't fix** is allowed for nonblocking Low findings only.
Describe the concrete input, expected behavior and observed consequence. Cite the approved rule, AC or plan. Add `; Scope: supported`, `fallback`, `outside` (fallback met), or `uncertain`, and `; Impact: contract violation`, `regression`, `unsafe`, or `benign`. Unsafe includes data loss and hangs. Supported-input failures, fallback violations, regressions, unsafe outcomes and uncertainty block until resolved.
State `Direction: wrong result` or `Direction: more work`. Extra work alone is Low when approved behavior and safety hold.
From round 3 the reviewer may propose a **Follow-up** for a Low, benign finding outside approved scope with `Direction: more work`. Cite the affected BR when the plan has open-ended rules. Before PASS, a human runs `accept-follow-up RV-n --name "Full Name" --reason "..."`. The audit trail binds that decision to the approval, round and finding. The verdict lists accepted findings with a `gh issue create` command.
Class: the defect class, as `<short name>: <its dimensions>` (examples go in the description). Another instance of an earlier class reuses its short name. `-` for none.
<!-- harness:issues -->
| ID | Severity | Status | Area | Class | Description | Ref (AC/BR/Plan) |
|----|----------|--------|------|-------|-------------|------------------|
<!-- /harness:issues -->

### 11.3 Review Summary
<reviewer's overall assessment. For each [Invariant] or [Preservation] rule: the sweep's method (dimensions and values), sample size and number of differences, whether the sweep was re-run in full or checked, and any probes saved>

Frozen generator BR-n: <dimensions and values>; seed <n>

### 11.4 Verdict
<!-- harness:verdict -->
_Pending._
<!-- /harness:verdict -->

## 12. Status Log
<!-- harness:status-log -->
<!-- /harness:status-log -->
