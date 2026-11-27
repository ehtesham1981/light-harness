# Base-commit harness, telemetry and guard (test oracle for issue #22)

`harness.py`, `telemetry.py` and `hook_guard.py` here are the plugin scripts at base commit `68cfe63`
(Light Harness 2.0.0), committed unchanged. They are the oracle for the two Preservation sweeps of task
`issue-22-fewer-questions` (issue #22):

- BR-14: `check plan` on `standard` contracts (tests/test_check_plan_preservation.py) compares the new
  `check_plan` and `rule_hints` with this `harness.py`.
- BR-15: the guard for every agent other than the reviewer and the sweeper
  (tests/test_guard_agent_preservation.py) compares the new `hook_guard.main()` with this `hook_guard.py`.

The tests load these files in a child process of their own, with this folder first on `sys.path`, and
check that `harness` (and `hook_guard`) came from here before using them, so the new and the base code
never share a `sys.modules` entry.

Exported with:

    light-harness baseline --task issue-22-fewer-questions --out <new temp folder> plugins/light-harness/scripts/harness.py plugins/light-harness/scripts/telemetry.py plugins/light-harness/scripts/hook_guard.py

and copied from `<folder>/plugins/light-harness/scripts/` byte for byte.

Don't edit these files. They are not product code and are never imported by the plugin.
