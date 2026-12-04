# This repo's own sweeps (issue #37, rule 5)

Light Harness's own features were built through the harness, and their slowest generated sweeps were committed to
`tests/`. The ten below took about 1,155 s of a 2,066 s run (Windows, 24 cores). They now carry
`@pytest.mark.sweep`. `pytest.ini` leaves them out of the default `python -m pytest -q tests`, and
`python -m pytest -q -m sweep tests` runs them (CI: the `sweeps` job). Each one keeps fast tests in the default
run that cover its rule's defect classes and boundaries. "New" marks the sampled cases added when the sweeps
moved. Each of those calls the same check function as its sweep, so the two can't drift apart.

| moved sweep | s | fast tests kept in the default run |
|---|---:|---|
| `test_ac1_br1_sweep_matches_base` | 472 | new `test_ac1_br1_sample_matches_base` (every 61st run, both record modes, every part); `test_ac1_br1_sweep_golden_in_step`, `test_ac1_br1_rv9_golden_in_step`, `test_ac1_br1_sweep_unencodable_paths` |
| `test_ac4_br4_sweep_fast_path_is_safe` | 147 | new `test_ac4_br4_sample_fast_path_is_safe` (every 50th input; the fast-path floor scaled to the sample) |
| `test_br3_sweep_every_key_part_change_forces_run` | 113 | one example per key part: `test_ac2_miss_tree`, `test_ac2_miss_tests`, `test_ac2_miss_probes`, `test_ac2_miss_config`, `test_ac2_miss_version`; `test_ac3_fresh_runs_suite`, `test_ac4_old_pass_reused`, `test_br5_failed_result_never_served` |
| `test_br11_reuse_key_sweep` | 109 | `test_ac7_ex10_reuse_under_other_temp_root_and_slot_count` (another temp root and slot count, the key unchanged, against the same oracle) |
| `test_br6_sweep_verdict_reuse_iff_key_unchanged` | 102 | `test_ac1_ex1_unchanged_review_verdict_reuses`, `test_ac2_ex2_tracked_edit_runs_fresh`, `test_ac2_reviewer_probe_forces_fresh`, `test_ac3_ex5_fresh_flag`, `test_ac4_ex6_changed_key_failing_run_refused`, `test_ac8_ex7_forged_entry_runs_fresh`, `test_verdict_final.py::test_rule4_changed_tree_refuses_without_running`, `test_verdict_final.py::test_rule4_unanchored_refuses_without_running` |
| `test_rv26_deep_tree_never_crashes_cleanup_sweep` | 85 | new `test_rv26_deep_tree_cleanup_regression` (depth 1,100, a read-only file at the bottom, each way the run ends) |
| `test_br14_otherwise_sweep` | 34 | `test_br14_otherwise_real_processes` (RV-15's malformed starts with real processes), `test_rv14_denied_pid_frees_slot_and_lock`, `test_run_locks.py::test_br14_orphan_decision_sweep` (a cheap sweep left in the default run), `test_run_locks.py::test_ac10_killed_command_orphan_stopped_by_next_run` |
| `test_br7_run_tests_sweep` | 34 | `test_br7_gates_sweep` (the same base comparison at gate level, ~10 s, left in the default run); `test_run_concurrency.py::test_ac4_ex3_concurrency_substituted`, `test_run_concurrency.py::test_ac4_ex4_no_placeholder_argv_unchanged` |
| `test_br7_sweep_fresh_verdict_matches_base` | 30 | new `test_br7_sample_fresh_verdict_matches_base` (two of the twelve cells against the same golden); `test_verdict_final.py::test_rule4_fresh_after_key_change_runs_and_passes` |
| `test_ac2_br2_sweep_fail_closed` | 28 | new `test_ac2_br2_sample_fail_closed` (every interpreter state × {Read a task file, Edit `.env`} × {python3 3.9+, no Python}) |

Exploratory task sweeps are opt-in. An approved `BR-n [sweep]` entry in §8.4 schedules them for verification
in Build or Review. Their files live in `.tasks/<name>/.light-harness/sweeps/`, outside routine discovery.
They never carry `@pytest.mark.sweep`. This repo's `addopts` would deselect them, and the sweep pass would
fail verification for missing results.

For the next small story comparable to the 2.2.0 trial, record elapsed time from task start to PASS, actual
sweep time, and review rounds. The trial recorded two review rounds and 1 h 45 min for round two. Compare
the available measures before piloting pre-verification adversarial review.
