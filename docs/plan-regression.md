# Plan-scoped regression

Available in Light Harness 2.4.0. Set `test_cmd_targeted` before plan approval to use targeted verification. Give it exactly one standalone
`{files}` argument. Targeted and full commands share `junit_arg`, `junit_path`, the run slot, and timeouts.
`test_cmd_files` still controls scoped red gates and task-local sweeps. Keep test identities consistent
across the configured commands so verification can find the tests locked at the red gate.

For pytest, a task can use these settings.

```json
{
  "test_cmd": ["python", "-m", "pytest", "-q", "tests"],
  "test_cmd_targeted": ["python", "-m", "pytest", "-q", "{files}"],
  "test_file_globs": ["tests/**/test_*.py"]
}
```

The Node.js built-in JUnit reporter can identify tests by a `testcase` file attribute. For versions that
omit it, give each file a top-level `describe` named after its repo-relative path, as shown below. The
harness uses the file and enclosing suites to distinguish repeated test titles.

```js
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

describe('tests/totals.test.mjs', () => {
  it('totals an empty invoice', () => assert.equal([].length, 0));
});
```

```json
{
  "test_cmd": ["node", "--test", "--test-reporter=junit", "--test-reporter-destination=.light-harness/junit.xml"],
  "test_cmd_targeted": ["node", "--test", "--test-reporter=junit", "--test-reporter-destination=.light-harness/junit.xml", "{files}"],
  "test_file_globs": ["tests/**/*.test.mjs"],
  "junit_arg": "",
  "junit_path": ".light-harness/junit.xml"
}
```

The planner uses §7.3 impact analysis to propose which files cover affected behavior and downstream
consumers. In §8.4, the pytest scoped plan might include the following.

```markdown
- Regression: scoped
  - `tests/test_api.py`
  - `tests/test_exports.py`
```

A Node scoped plan uses the same format with Node test paths.

```markdown
- Regression: scoped
  - `tests/totals.test.mjs`
```

Locked story tests are included automatically. A scoped plan can have zero additional files. For either
runner, choose full regression with the following entry.

```markdown
- Regression: full
```

Plain `verify` checks the locked story tests and approved scoped regression files. Add optional files for
a single check with repeatable `--test-file <path>`. The harness validates, deduplicates and sorts the file
arguments. Each file must report test results. Changing the approved list requires plan reapproval.
Verification also checks the previously passing tests recorded for those files. If an older baseline
contains a missing test whose source file cannot be determined, the targeted check fails.

`set-status Review` uses targeted verification even for a full plan. The reviewer checks the candidate
and recommends a verdict. `verdict pass` reuses eligible evidence for the approved scope and reviewed
revision, or runs the required check automatically. Evidence is bound to the worktree, HEAD, approval and
verification inputs. A full plan needs full evidence. A product failure
records verification evidence and sends the task to Rework. An interrupted runner leaves Review pending
for retry on the same revision. A changed candidate goes through verification and review again.

`verify --full` requests full verification with reuse. `verify --fresh` forces a fresh full run.
`verdict pass --fresh` bypasses reuse for the approved verdict scope. It runs the full suite for a full
plan and the scoped tests for a scoped plan. Tasks without `test_cmd_targeted` use their existing
full-verification workflow.
