# Light Harness's own generated sweeps

Light Harness 2.4.0 moved the repository’s full generated sweeps into `sweeps/` (#15).

Routine discovery uses `tests/`. This applies to `python -m pytest -q tests` and bare
`python -m pytest`. Run the full generated sweeps with `python -m pytest -q -m sweep sweeps`, as the
dedicated CI job does.

Exploratory task sweeps live under `.light-harness/sweeps/` in the task worktree and have no pytest
`sweep` marker. Put full sweeps deliberately retained for repeat use under the repository's top-level
`sweeps/` directory with `@pytest.mark.sweep`. Keep focused behavior and boundary checks under `tests/`.

## Migration inventory

Issue #37 marked ten full sweeps so the routine command deselected them. They took about 1,155 seconds in
the earlier 2,066-second Windows run. Issue #15 moved those sweeps and generated coverage still discovered
by the routine command. The dedicated run exercises the original 426 collected cases. The base routine
command collected 414 of them and already excluded 12. The focused column gives the checks retained in
routine discovery, including examples that share assertions with their full sweep.

| Before under `tests/` | After under `sweeps/` | Focused coverage under `tests/` |
|---|---|---|
| `test_amend_classify.py` / `test_ac2_sweep_both_outcomes_generated` | `test_full_amend_classify.py` | `test_ac2_test_cmd_concurrency_pairs_regression` |
| `test_amend_classify.py` / `test_ac2_sweep_other_key_mutations_refused` | `test_full_amend_classify.py` | `test_ac2_other_key_mutations_refused_regression` |
| `test_amend_classify.py` / `test_ac2_sweep_test_cmd_concurrency_pairs` | `test_full_amend_classify.py` | `test_ac2_test_cmd_concurrency_pairs_regression` |
| `test_amend_classify.py` / `test_ac2_sweep_test_cmd_mutations_refused` | `test_full_amend_classify.py` | `test_ac2_test_cmd_mutations_refused_regression` |
| `test_check_plan_preservation.py` / `test_ac11_br14_sweep_check_plan_matches_base` | `test_full_check_plan_preservation.py` | `test_ac11_check_plan_regression` |
| `test_concurrency_warning.py` / `test_ac6_space_has_both_outcomes` | `test_full_concurrency_warning.py` | `test_ac6_parallel_runner_warning_regression` |
| `test_concurrency_warning.py` / `test_ac6_sweep_parallel_runner_warning` | `test_full_concurrency_warning.py` | `test_ac6_parallel_runner_warning_regression` |
| `test_guard_agent_preservation.py` / `test_ac11_br15_sweep_guard_matches_base` | `test_full_guard_agent_preservation.py` | `test_ac11_agent_guard_regression` and `test_review_guard.py` |
| `test_guard_preservation.py` / `test_ac4_br6_sweep_golden_in_step` | `test_full_guard_preservation.py` | `test_ac4_br6_command_boundaries_match_base` |
| `test_guard_preservation.py` / `test_ac4_br6_sweep_has_listed_reads` | `test_full_guard_preservation.py` | `test_ac4_br6_command_boundaries_match_base` |
| `test_guard_preservation.py` / `test_ac4_br6_sweep_matches_base` | `test_full_guard_preservation.py` | `test_ac4_br6_command_boundaries_match_base` |
| `test_guard_sh_preservation.py` / `test_ac1_br1_sweep_golden_in_step` | `test_full_guard_sh_preservation.py` | `test_ac1_br1_sample_matches_base` and `test_ac1_br1_rv9_golden_in_step` |
| `test_guard_sh_preservation.py` / `test_ac1_br1_sweep_matches_base` | `test_full_guard_sh_preservation.py` | `test_ac1_br1_sample_matches_base` and `test_ac1_br1_unencodable_paths_regression` |
| `test_guard_sh_preservation.py` / `test_ac1_br1_sweep_unencodable_paths` | `test_full_guard_sh_preservation.py` | `test_ac1_br1_unencodable_paths_regression` |
| `test_guard_sh_preservation.py` / `test_ac2_br2_sweep_fail_closed` | `test_full_guard_sh_preservation.py` | `test_ac2_br2_sample_fail_closed` |
| `test_guard_sh_preservation.py` / `test_ac4_br4_sweep_fast_path_is_safe` | `test_full_guard_sh_preservation.py` | `test_ac4_br4_sample_fast_path_is_safe` |
| `test_metrics_preservation.py` / `test_ac4_br7_sweep_matches_base` | `test_full_metrics_preservation.py` | `test_ac4_br7_matches_base_regression` |
| `test_redgate_issue56.py` / `test_matches_only_adds_matches` | `test_full_redgate_issue56.py` | `test_matches_double_star` and `test_matches_preserves_existing_globs` |
| `test_rework_round1.py` / `test_rv1_interrupt_stops_every_probe_sweep` | `test_full_rework_round1.py` | `test_rv1_interrupt_stops_every_probe_regression` |
| `test_rework_round1.py` / `test_rv2_unusable_temp_root_sweep` | `test_full_rework_round1.py` | `test_rv2_unusable_temp_root_regression` |
| `test_rework_round1.py` / `test_rv6_run_folder_removal_sweep` | `test_full_rework_round1.py` | `test_rv6_run_folder_removal_regression` |
| `test_rework_round1.py` / `test_rv7_live_lock_never_taken_while_rewritten_sweep` | `test_full_rework_round1.py` | `test_rv7_live_lock_never_taken_while_rewritten_regression` |
| `test_rework_round1.py` / `test_rv7_read_record_retries_transient_errors_sweep` | `test_full_rework_round1.py` | `test_rv7_read_record_retries_transient_errors_regression` |
| `test_rework_round1.py` / `test_rv9_damaged_owner_falls_back_to_name_pid_sweep` | `test_full_rework_round1.py` | `test_rv9_damaged_owner_falls_back_to_name_pid_regression` |
| `test_rework_round2.py` / `test_rv11_bad_record_doesnt_stop_runs_sweep` | `test_full_rework_round2.py` | `test_rv11_bad_record_doesnt_stop_runs_regression` |
| `test_rework_round2.py` / `test_rv11_out_of_range_pid_sweep` | `test_full_rework_round2.py` | `test_rv11_out_of_range_pid_regression` |
| `test_rework_round2.py` / `test_rv11_read_record_never_raises_sweep` | `test_full_rework_round2.py` | `test_rv11_read_record_never_raises_regression` |
| `test_rework_round2.py` / `test_rv12_ps_start_token_independent_of_reader_env_sweep` | `test_full_rework_round2.py` | `test_rv12_ps_start_token_independent_of_reader_env_regression` |
| `test_rework_round2.py` / `test_rv8_entry_in_a_runs_place_sweep` | `test_full_rework_round2.py` | `test_rv8_entry_in_a_runs_place_regression` |
| `test_rework_round3.py` / `test_br14_otherwise_sweep` | `test_full_rework_round3.py` | `test_br14_otherwise_real_processes` and `test_rv14_denied_pid_frees_slot_and_lock` |
| `test_rework_round3.py` / `test_br2_holder_decision_sweep` | `test_full_rework_round3.py` | `test_br2_holder_decision_regression` |
| `test_rework_round3.py` / `test_br5_otherwise_sweep` | `test_full_rework_round3.py` | `test_br5_otherwise_regression` |
| `test_rework_round3.py` / `test_br5_slot_name_case_sweep` | `test_full_rework_round3.py` | `test_br5_slot_name_case_regression` |
| `test_rework_round3.py` / `test_br9_fallback_root_kept_while_its_process_lives_sweep` | `test_full_rework_round3.py` | `test_br9_fallback_root_kept_while_its_process_lives_regression` |
| `test_rework_round3.py` / `test_br9_otherwise_sweep` | `test_full_rework_round3.py` | `test_br9_cleanup_regression`, `test_br9_fallback_root_kept_while_its_process_lives_regression` and `test_rv18_outside_file_unchanged_regression` |
| `test_rework_round3.py` / `test_rv13_waiting_line_never_raises_sweep` | `test_full_rework_round3.py` | `test_rv13_waiting_line_never_raises_regression` |
| `test_rework_round4.py` / `test_rv18_outside_file_unchanged_sweep` | `test_full_rework_round4.py` | `test_rv18_outside_file_unchanged_regression` |
| `test_rework_round4.py` / `test_rv19_run_folder_private_sweep` | `test_full_rework_round4.py` | `test_rv19_run_folder_private_regression` |
| `test_rework_round4.py` / `test_rv20_open_errors_mean_exists_sweep` | `test_full_rework_round4.py` | `test_rv20_open_errors_mean_exists_regression` |
| `test_rework_round4.py` / `test_rv23_release_failure_never_blocks_sweep` | `test_full_rework_round4.py` | `test_rv23_release_failure_never_blocks_regression` |
| `test_rework_round5.py` / `test_rv25_owner_record_private_sweep` | `test_full_rework_round5.py` | `test_rv25_owner_record_private_regression` |
| `test_rework_round5.py` / `test_rv26_deep_tree_never_crashes_cleanup_sweep` | `test_full_rework_round5.py` | `test_rv26_deep_tree_cleanup_regression` |
| `test_rework_round6.py` / `test_rv28_planted_temp_name_sweep` | `test_full_rework_round6.py` | `test_rv28_planted_temp_name_regression` |
| `test_run_locks.py` / `test_br14_orphan_decision_sweep` | `test_full_run_locks.py` | `test_ac10_killed_command_orphan_stopped_by_next_run` and `test_ac10_live_run_suite_never_stopped`; lock and slot cases in `test_run_locks.py` |
| `test_run_preservation.py` / `test_br7_gates_sweep` | `test_full_run_preservation.py` | `test_br7_gates_regression` |
| `test_run_preservation.py` / `test_br7_run_tests_sweep` | `test_full_run_preservation.py` | `test_br7_gates_regression`, `test_ac4_ex3_concurrency_substituted` and `test_ac4_ex4_no_placeholder_argv_unchanged` |
| `test_run_reuse.py` / `test_br11_reuse_key_sweep` | `test_full_run_reuse.py` | `test_ac7_ex10_reuse_under_other_temp_root_and_slot_count` |
| `test_run_slots.py` / `test_br5_slot_limit_sweep` | `test_full_run_slots.py` | `test_br5_slot_limit_regression` |
| `test_run_temp.py` / `test_br9_cleanup_sweep` | `test_full_run_temp.py` | `test_br9_cleanup_regression` |
| `test_suite_overflow.py` / `test_ac8_br8_rv2_rv3_overflow_sweep` | `test_full_suite_overflow.py` | `test_ac8_br8_rv2_huge_int_adds_zero`, `test_ac8_br8_rv2_sum_of_valid_big_ints_stays_finite`, `test_ac8_br8_rv2_overlong_int_line_skipped`, `test_ac8_br8_rv3_finite_sum_overflow` and `test_ac8_br8_rv3_json_has_no_infinity` |
| `test_verdict_fresh_preservation.py` / `test_br7_sweep_fresh_verdict_matches_base` | `test_full_verdict_fresh_preservation.py` | `test_br7_sample_fresh_verdict_matches_base` |
| `test_verdict_reuse.py` / `test_br6_sweep_verdict_reuse_iff_key_unchanged` | `test_full_verdict_reuse.py` | `test_ac1_ex1_unchanged_review_verdict_reuses`, `test_ac2_reviewer_probe_forces_fresh`, `test_ac3_ex5_fresh_flag`, `test_ac8_ex7_forged_entry_runs_fresh` and `test_rule4_changed_tree_refuses_without_running` |
| `test_verify_cache.py` / `test_br3_sweep_every_key_part_change_forces_run` | `test_full_verify_cache.py` | `test_ac2_miss_tree`, `test_ac2_miss_tests`, `test_ac2_miss_probes`, `test_ac2_miss_config`, `test_ac2_miss_version` and `test_br5_failed_result_never_served` |
