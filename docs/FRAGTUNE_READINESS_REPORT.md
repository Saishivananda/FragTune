# FragTune Readiness Assessment

**Verdict:** FragTune is a **tested, fail-closed controller prototype with crash-safe actuation and reproducible reporting**, **not yet a validated adaptive improvement over static defaults**.

## 1. Software Correctness — **Verified (`178` active tests)**
- `src/controller_v6.py`: Weighted benefit/pressure score (`0.35*pressure + 0.35*high_order_loss + 0.15*low_order_share + 0.15*thp_demand`, sum `1.0`), hysteresis (`UP_MEDIUM=40`, `DOWN_MEDIUM=30`, `UP_HIGH=75`, `DOWN_HIGH=60`), 3-sample dwell, compaction-cost brake (`compaction_cost_score >= 60.0` caps at `MEDIUM`), and fail-closed `OBSERVE_ONLY` / `NO_KERNEL_WRITE` when any signal is missing, non-finite, boolean, or outside `[0, 100]`.
- `src/controller_v7.py` & `src/controller_v7_monitor.py`: Fast-up (1-sample escalation on `compact_stall` rate, THP-fallback rate, `thp_demand >= 50`, `pressure >= 70`, or high score), slow-down (10-sample quiet de-escalation), `LOW` floored at host default (`floor_at_original=True`), preserving cost brake and fail-closed gating.
- `src/proactiveness_actuator.py` & `src/fragtune_cli.py`: Bounds `vm.compaction_proactiveness` (`<= 80`), enforces configurable write cooldown (default `60s`, floor `5s`), verifies writes via readback, rolls back on error, persists startup value to `/run/fragtune/original_proactiveness`, retries restore once on error (keeping `active=True` and logging loudly on failure), and provides `fragtune_cli.py restore`.
- `src/run_paired_trials.py`, `src/analyze_policy_comparison.py`, `src/make_report.py`, `src/dashboard.py`: 5-arm counterbalanced runner (default `--pairs 15`) with equalized `--enable-interval-signals`, inter-trial `compact_memory` reset + `buddyinfo` settle, system info recording (`thp_enabled`, `thp_defrag`, `kernel`, `RAM`, `swap`), Holm-Bonferroni correction, seeded bootstrap 95% CIs, rank-biserial effect sizes, and read-only HTTP/JSON dashboard.

## 2. Signal Validity — **Partially Supported (Global Attribution Limits Remain)**
- **Directly measured local `/proc` signals**: `pressure_pct` (`/proc/meminfo`), `low_order_share_pct` (`/proc/buddyinfo`), and `high_order_loss_pct` (relative to `HighOrderBaselineTracker`). All-zone buddy counts are availability indicators only, not proof of physical fragmentation.
- **Opt-in interval signals (`src/interval_signals.py`, `--enable-interval-signals`)**:
  - `thp_demand_score`: Derived from **system-wide** `/proc/vmstat` PMD THP fault/collapse deltas (reset-safe, bounded `0–100`).
  - `compaction_cost_score`: Derived from **system-wide** private-instance `tracefs` `mm_compaction_begin`/`end` stall durations; fails closed to `None` if `tracefs` is unavailable or records are lost/incomplete.
  - **Limitation**: Neither signal attributes demand or stall duration to a specific process or workload.

## 3. Safety — **Verified**
- Default execution is strictly read-only (`NO_KERNEL_WRITE`).
- `--apply` requires explicit opt-in, writable `/proc/sys/vm/compaction_proactiveness`, and all 5 valid inputs.
- `--stress` workload mode refuses swap-enabled hosts and `MemAvailable < 512 MiB`, aborts immediately if `MemAvailable < 10%` of `MemTotal`, and releases all mappings in `finally`.

## 4. Demonstrated Effectiveness — **Exploratory 4-Arm Stress Data and Completed 5-Arm Bounded Run**
- The 32-trial counterbalanced 4-arm `--stress` benchmark (`logs/paired_trials_20261124_203957_499752_460.json`, `1,902 MiB` RAM, `Swap=0`, WSL2 `6.18.58.1`, `n=8`) produced `1,894–5,169` `compact_stall` events per arm and `45.9%–87.8%` THP success (`static-80` `87.8%` / `142.995 ms`; `static-default` `68.4%` / `218.62 ms`; `adaptive` `56.4%` / `240.895 ms`; `static-0` `45.9%` / `227.52 ms`).
- Exact block-paired Wilcoxon tests (`adaptive` vs `static-default`, `n=8`) with Holm-Bonferroni correction across all 9 comparisons: latency `p_raw=0.3125` (`p_Holm=1.0`, diff `+20.84 ms [-21.3, +74]`), THP success `p_raw=0.640625` (`p_Holm=1.0`, diff `-0.0215 [-0.3306, +0.0748]`), compaction CPU `p_raw=0.007812` (`p_Holm=0.070308`, diff `+0.0698s [+0.0613, +0.0808]`, `r_rb=1.0`).
- The completed five-arm bounded run (`logs/paired_trials_20261126_161000_663717_3942.json`, `n=8` per arm) included V7 and equalized instrumentation. All arms reached 100% THP success with zero stalls; V7 recorded the lowest observed median latency (51.04 ms). This is a low-pressure result, not evidence of V7 superiority.
- **Honest Limits**: Current data is exploratory (WSL2, `n=8`, and no test survives Holm correction at `p<0.05`). The old stress run had unequal instrumentation and no inter-trial reset; the new bounded run had no fragmentation stalls. A swap-off/native-Linux five-arm fragmentation evaluation remains needed.
