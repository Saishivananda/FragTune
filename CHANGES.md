# FragTune Changes Summary

1. **Compaction-Cost Brake (`src/controller_v6.py`, `tests/test_controller_v6.py`, `src/evaluate_controller_v6_offline.py`)**
   - Changed `compaction_cost_score` from an additive upward weight to a mode-escalation brake (`COST_BRAKE_THRESHOLD = 60.0` caps mode at `MEDIUM` and steps `HIGH -> MEDIUM`).
   - Redistributed remaining benefit/pressure weights to `pressure=0.35`, `high_order_loss=0.35`, `low_order_share=0.15`, `thp_demand=0.15` (sum = `1.00`).
   - Added `test_high_compaction_cost_blocks_high_and_caps_at_medium` and `test_cost_brake_steps_down_from_high_to_medium`.

2. **Configurable Actuator Cooldown (`src/controller_v6_monitor.py`, `src/fragtune_cli.py`, `src/run_paired_trials.py`, `tests/test_controller_v6_monitor.py`, `tests/test_fragtune_cli.py`)**
   - Added `--min-change-interval-seconds` (default `60.0`, floor `5.0`) and passed it through to `ProactivenessActuator`.
   - Added `bounded_change_interval` validation tests.

3. **Bounded `--stress` Fragmentation Mode (`src/fragmentation_workload.py`, `src/run_paired_trials.py`, `tests/test_interval_signals.py`)**
   - Added `--stress` mode using a single anonymous `mmap` (`0.85` default, `0.90` max of `MemAvailable`), `MADV_NOHUGEPAGE` page touching, alternating 4 KiB `MADV_DONTNEED`, and `MADV_HUGEPAGE` allocation.
   - Added preflight refusal if `SwapTotal > 0` or `MemAvailable < 512 MiB`, hard abort if `MemAvailable < 10%` of `MemTotal`, and `finally` cleanup.
   - Added mocked preflight and abort unit tests.

4. **Four-Arm Evaluation & Statistics (`src/run_paired_trials.py`, `src/analyze_policy_comparison.py`, `tests/test_run_paired_trials.py`, `tests/test_analyze_policy_comparison.py`)**
   - Extended evaluation to 4 arms (`static-0`, `static-default`, `static-80`, `adaptive`) with counterbalanced/randomized order, compaction CPU cost (`controller` + `kcompactd` from `/proc/<pid>/stat`), THP success rate, median/min-max, stdlib exact Wilcoxon signed-rank test, CSV export, and Markdown tables.

5. **Result Figures & Sensitivity Analysis (`src/plot_results.py`, `src/sensitivity_analysis.py`, `tests/test_plot_and_sensitivity.py`)**
   - Added stdlib SVG figure generation (`docs/figures/adaptive_timeseries.svg` generated; `four_arm_comparison.svg` prints `"no data yet"` until 4-arm paired data exists).
   - Added `+/-20%` weight/threshold sensitivity replay outputting `docs/sensitivity.md`.

6. **Repository Cleanup & Documentation (`src/`, `tests/`, `logs/`, `docs/`, `archive/`)**
   - Deleted 173 `*Zone.Identifier` files; moved superseded `v1`–`v5` scripts, legacy tests, and `.bak` files to `archive/` after verifying no active module imports them.
   - Added `docs/ARCHITECTURE.md`, `docs/VIVA_QA.md`, `docs/RUN_ON_VM.md`; updated `README.md`, `docs/FRAGTUNE_FINAL_PROJECT_REPORT.md`, and `docs/FRAGTUNE_READINESS_REPORT.md` with the real active test count (`144`).

7. **Web Dashboard upgrade (`src/dashboard.py`, `src/dashboard_static/index.html`, `src/fragtune_cli.py`, `tests/test_dashboard.py`)**
   - New `/api/analysis/paired` (+ `?format=csv|json-download`) re-derives per-arm stats and block-paired exact Wilcoxon tests (latency, THP success, compaction CPU vs `static-default`) from `paired_trials_*.json`; 4-arm panel with median/min-max bars, p-value table, blocked-adaptive warning and multiple-comparison caveats.
   - `/api/config` serves the real controller weights/thresholds (the UI previously showed stale hard-coded weights); history chart now has axes, hysteresis threshold lines, mode shading, hover tooltip and a live window selector; dwell progress, pending mode and cost-brake badge added.
   - Fixed monitor-log viewer dropping `actuator_value`/`kernel_interfaces_written` (it always showed 0 writes); shows actuator status counts.
   - mtime-keyed analysis cache + ETag/304, CSP/nosniff/frame headers, `esc()` on all log-derived `innerHTML`, `/healthz`, and refusal to bind non-loopback hosts without `--allow-remote`.
