# FragTune — Examiner / Viva Q&A

1. **What problem does FragTune solve?**
   Linux uses static compaction settings (such as `vm.compaction_proactiveness`), which can waste CPU migrating pages when compaction is unnecessary or leave memory fragmented when large contiguous THP allocations are needed. FragTune adapts compaction aggressiveness at runtime based on measured memory state and compaction cost.

2. **Why is the controller fail-closed (`OBSERVE_ONLY` when signals are missing)?**
   Acting on incomplete or corrupted telemetry could trigger unnecessary system-wide compaction stalls. Whenever any of the 5 required signals is `None`, `NaN`, `inf`, boolean, or outside `[0, 100]`, `controller_v6.py` refuses to compute a score and emits `NO_KERNEL_WRITE`.

3. **Why did you use hysteresis and a 3-sample minimum dwell time?**
   Memory pressure and buddy-order counts fluctuate on short allocation bursts. Hysteresis (`UP_MEDIUM=40` vs. `DOWN_MEDIUM=30`; `UP_HIGH=75` vs. `DOWN_HIGH=60`) and a 3-sample consecutive dwell (`MIN_DWELL_SAMPLES=3`) prevent rapid oscillation (thrashing) between modes.

4. **Why are `LOW`, `MEDIUM`, and `HIGH` compaction aggressiveness modes and not process priorities?**
   `vm.compaction_proactiveness` is a system-wide kernel VM knob (`0..100`), not a per-process scheduler priority (`nice`). `LOW` (`original // 2`), `MEDIUM` (`original`), and `HIGH` (`min(80, max(original+10, original*2))`) scale kernel compaction aggressiveness.

5. **How does `compaction_cost_score` act as a brake instead of an additive term?**
   High compaction cost should restrain—not increase—compaction aggressiveness. `compaction_cost_score` is validated as a required input, excluded from the upward benefit sum, and acts as a brake: if `compaction_cost_score >= 60.0`, escalation to `HIGH` is blocked (capped at `MEDIUM`, or stepped down from `HIGH` to `MEDIUM`).

6. **Why were the remaining weights set to `0.35, 0.35, 0.15, 0.15`?**
   They sum to `1.00`, prioritizing immediate memory pressure (`0.35`) and high-order block loss (`0.35`) over low-order share (`0.15`) and THP demand (`0.15`). They are explicitly documented as experimental constants awaiting calibration under live compaction stalls.

7. **How does `vm.compaction_proactiveness` work in the Linux kernel?**
   Introduced in Linux 5.9, it takes values `0..100` (default `20`) and controls how aggressively `kcompactd` proactively compacts memory in the background. Writing a nonzero value can trigger immediate system-wide proactive compaction.

8. **What does `/proc/buddyinfo` actually measure, and what can it *not* prove?**
   It counts free blocks per page order (`0..10`) across memory zones. An order-9+ drop shows fewer large contiguous blocks are available globally, which is an availability indicator—not proof of physical fragmentation or zone eligibility for a specific allocation.

9. **Does a successful `MADV_HUGEPAGE` allocation prove compaction occurred?**
   No. If contiguous order-9+ blocks are already free, Linux satisfies `thp_fault_alloc` directly with `compact_stall = 0`.

10. **What are the limits of `/proc/vmstat` and `tracefs` counters?**
    Both `/proc/vmstat` (`thp_fault_alloc`, `thp_fault_fallback`, `compact_stall`) and `tracefs` (`mm_compaction_begin`/`end`) are **system-wide**, so they cannot attribute THP demand or compaction stall latency solely to a single process.

11. **Why does `interval_signals.py` use a private `tracefs` instance?**
    Creating `/sys/kernel/tracing/instances/fragtune-<uuid>` isolates FragTune's `mm_compaction_begin`/`end` tracing without altering global `/sys/kernel/tracing/tracing_on` or other kernel tracing tools, and `stop()` removes the instance cleanly.

12. **What safety guards protect `ProactivenessActuator`?**
    `--apply` is opt-in, refuses an initial sysctl `> 80`, caps policy writes at `80`, enforces a configurable write cooldown (default `60s`, floor `5s`), verifies every write by readback, rolls back on error, and restores the startup value on exit, `SIGINT`, and `SIGTERM`.

13. **Why did earlier 512–1024 MiB runs record `compact_stall = 0`?**
   When `MemAvailable` is large (~7.2 GiB), freeing half of a 1–2 GiB allocation leaves plenty of intact 2 MiB blocks, so Linux never needs direct compaction. Tightening RAM (e.g., 2 GB VM) or using `--stress` (`MADV_DONTNEED` alternating 4 KiB pages) is required to force `compact_stall > 0`.

14. **How do you measure compaction CPU cost in the paired evaluation?**
   `run_paired_trials.py` sums the controller process CPU time (`utime + stime` via `os.wait4()`) and the `kcompactd` kernel thread CPU delta across the trial. All arms run with `--enable-interval-signals` so instrumentation overhead is identical across arms.

15. **What statistical tests and corrections are used?**
   We use a stdlib-only exact two-sided Wilcoxon signed-rank test on block-paired trials vs. `static-default`, **Holm-Bonferroni** step-down correction across all arm-by-metric comparisons (9 tests for 4-arm, 12 for 5-arm), a seeded bootstrap 95% CI of the median paired difference (`n_boot=2000`, `seed=42`), and rank-biserial correlation (`r_rb`) effect size.

16. **Why does `vm.compaction_proactiveness` affect a direct-compaction (`MADV_HUGEPAGE`) workload?**
   `vm.compaction_proactiveness` drives background `kcompactd` compaction *before* and *between* allocation bursts. Higher proactiveness replenishes order-9+ free blocks ahead of the burst so `MADV_HUGEPAGE` faults succeed without stalling in synchronous direct compaction or falling back to 4 KiB pages.

17. **Why did V6 underperform `static-default` in the 2026-11-24 exploratory run, and how does V7 address it?**
   In `logs/paired_trials_20261124_203957_499752_460.json` (`n=8`, WSL2 `6.18`, 1.9 GB RAM), V6 (`adaptive`) achieved `56.4%` THP success vs `68.4%` (`static-default`) and `87.8%` (`static-80`), and used ~2x compaction CPU (`0.147s` vs `0.077s`, `p_raw=0.0078`, `p_Holm=0.0703`). Three causes were identified: (a) only `adaptive` ran `tracefs` interval signals, (b) trials were not reset between runs, and (c) V6 dropped `20 -> 10` while idle and could not re-escalate within 3-sample dwell + `15s` cooldown during a short burst. V7 (`src/controller_v7.py`) keeps V6's cost brake and fail-closed safety, floors `LOW` at the host default, escalates within 1 sample on `compact_stall`/THP-fallback/high-pressure, and de-escalates only after 10 quiet samples.

18. **How is crash-safe rollback guaranteed if the controller dies mid-run?**
   `ProactivenessActuator.start()` persists the original sysctl value to `/run/fragtune/original_proactiveness` (configurable for tests). `restore()` retries once on error, keeps `active=True` and logs loudly if both fail, and `fragtune_cli.py restore` recovers the saved value after a crash.

19. **What do the current results show—and what do they *not* yet show?**
   They show software correctness (`178` passing active tests), safe fail-closed gating, crash-safe sysctl actuation/rollback, exploratory 4-arm stress evidence that high proactiveness (`static-80`) raises THP success (`87.8%` vs `45.9%` at `static-0`), and a completed equalized five-arm WSL run that includes V7. In the bounded five-arm run (`n=8`), every arm had 100% THP success and zero stalls; V7 had the lowest observed median latency (51.04 ms). These results do not establish statistical or general adaptive superiority because the bounded run did not create measurable fragmentation pressure.
