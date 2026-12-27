# FragTune — Final Project Report & Demonstration Guide

**Project Title:** FragTune: Workload-Aware Proactive Memory Compaction Controller for Linux  
**Active Implementation:** `src/controller_v6.py`, `src/controller_v7.py`, `src/proactiveness_actuator.py`, `src/interval_signals.py`, `src/fragtune_cli.py`, `src/dashboard.py`, `src/run_paired_trials.py`, `src/make_report.py`

---

## 1. Architecture & Completed Implementation

FragTune implements a closed-loop, fail-closed feedback architecture around Linux memory compaction (`vm.compaction_proactiveness`; see `docs/ARCHITECTURE.md` for the full diagram):

1. **Capability & Readiness Detection (`src/capability_detector.py`, `src/readiness_evaluator.py`)**
   - Inspects `/proc/meminfo`, `/proc/buddyinfo`, `/proc/vmstat`, `/proc/pagetypeinfo`, `/sys/kernel/mm/transparent_hugepage/*`, and `/proc/sys/vm/compaction_proactiveness` without modifying kernel state.
   - Keeps the controller in `OBSERVE_ONLY` unless all five required inputs pass `_valid_score`.
2. **Telemetry & Feature Extraction (`src/telemetry_adapter.py`, `src/buddy_zones.py`, `src/fragmentation_metrics.py`, `src/baseline_tracker.py`, `src/interval_signals.py`)**
   - Computes **Memory Pressure (%)** (`/proc/meminfo`), **Low-Order Free-Page Share (%)** (`/proc/buddyinfo`), and **High-Order Availability Loss (%)** (`HighOrderBaselineTracker`).
   - Leaves `thp_demand_score` and `compaction_cost_score` as `None` by default. With `--enable-interval-signals`, `src/interval_signals.py` computes `thp_demand_score` from `/proc/vmstat` deltas and `compaction_cost_score` from a private `tracefs` instance (`/sys/kernel/tracing/instances/fragtune-<uuid>`).
3. **Adaptive Controllers (`src/controller_v6.py`, `src/controller_v7.py`)**
   - **V6 (`AdaptivePolicy`)**: Benefit/pressure score `0.35*pressure + 0.35*high_order_loss + 0.15*low_order_share + 0.15*thp_demand` (sum `1.00`); symmetric hysteresis (`UP_MEDIUM=40.0`, `DOWN_MEDIUM=30.0`, `UP_HIGH=75.0`, `DOWN_HIGH=60.0`), 3-sample dwell (`MIN_DWELL_SAMPLES=3`), and compaction-cost brake (`compaction_cost_score >= 60.0` caps at `MEDIUM`).
   - **V7 (`AdaptivePolicyV7`)**: Preserves V6 scoring, cost brake, and fail-closed gating, but uses asymmetric **fast-up / slow-down** (`up_dwell_samples=1` on `compact_stall` rate, THP-fallback rate, `thp_demand >= 50`, `pressure >= 70`, or high score; `down_dwell_samples=10` quiet samples before de-escalation) and floors `LOW` at the host default (`floor_at_original=True`). Pre-registered hypothesis documented in `docs/FRAGTUNE_EVALUATION_PLAN.md`.
4. **Guarded & Crash-Safe Sysctl Actuator (`src/proactiveness_actuator.py`, `src/controller_v6_monitor.py`, `src/controller_v7_monitor.py`)**
   - Opt-in (`--apply`), caps `vm.compaction_proactiveness` at `80`, enforces a configurable write cooldown (`--min-change-interval-seconds`, default `60s`, floor `5s`), verifies every write by readback, rolls back on error, persists the startup value to `/run/fragtune/original_proactiveness` (configurable for tests), retries restore once on error, and provides `fragtune_cli.py restore` for crash recovery.
5. **Evaluation, Statistics, Reproducible Reporting, CLI & Dashboard**
   - `src/run_paired_trials.py`: 5-arm counterbalanced evaluation (`static-0`, `static-default`, `static-80`, `adaptive`, `adaptive-v7`, default `--pairs 15`), equalized `--enable-interval-signals` across all arms, inter-trial `compact_memory` reset + `buddyinfo` settle + `start_high_order_blocks`, and system metadata (`thp_enabled`, `thp_defrag`, `kernel`, `ram_total_mib`, `swap_total_mib`).
   - `src/analyze_policy_comparison.py`: exact two-sided Wilcoxon signed-rank tests, Holm-Bonferroni correction, seeded bootstrap 95% CI of the median paired difference, and rank-biserial effect size (`r_rb`).
   - `src/make_report.py`: regenerates SVG figures (`docs/figures/`), sensitivity & drop-one-signal ablation (`docs/sensitivity.md`), and `docs/paired_summary.md` directly from `logs/`.

---

## 2. Verification & Experimental Results

### Automated Test Suite
- **`178 / 178` active unit and HTTP integration tests** (`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -q` on Linux; on Windows host without `/proc` or `os.geteuid`/`MADV_NOHUGEPAGE`, Linux-proc-specific tests require a Linux VM). *(46 superseded `v1`–`v5` tests are preserved in `archive/`.)*
- `python3 -m py_compile src/*.py tests/*.py` passes cleanly.

### Recorded Observations (Kept Strictly Separate by Environment)
| Environment | Kernel | Privilege | Key Observations |
| --- | --- | --- | --- |
| **WSL2 Ubuntu** (2026-10-28) | `6.18.54.1-microsoft-standard-WSL2` | Non-root | Paired 64 MiB probe: `MADV_HUGEPAGE` allocated `65,536 KiB` `AnonHugePages` (`+32 thp_fault_alloc`) vs `0` ordinary; 4 legacy Normal-zone 256 MiB runs showed `-5.29%` to `-8.07%` order-9+ changes with `0` `compact_stall` deltas. |
| **Native Ubuntu 22.04** (2026-11-04) | `6.8.0-138-generic` | Non-root | 6 paired 64 MiB probes: median `65,536 KiB` `AnonHugePages` and `+32 thp_fault_alloc` under `MADV_HUGEPAGE` vs `0` ordinary; 3 all-zone 256 MiB controlled runs showed ambient host variation (`-15.92%`, `0.00%`, `0.00%`) with `0` `compact_stall` deltas. |
| **Linux Sandbox VM** (2026-11-22) | `6.12.105+` | Non-root | `/proc/meminfo`, `/proc/buddyinfo`, `/proc/vmstat` readable; `/proc/pagetypeinfo` `0400` root-only; `compaction_proactiveness=0` (read-only). 32 MiB probe: `32,768 KiB` `AnonHugePages` (`+16 thp_fault_alloc`) vs `0` ordinary. |
| **WSL2 Ubuntu 26.04** (2026-11-22) | `6.18.58.1-microsoft-standard-WSL2` | `root` (`--apply` + `tracefs`) | 40s concurrent `--apply --enable-interval-signals` + 1024 MiB / 256 MiB workload: pressure `7.55% -> 18.09%`, order-9+ `1700 -> 1398`, `MEDIUM -> LOW` (`20 -> 10`, restored to `20`). |

### 4-Arm `--stress` Evaluation (Real Data: `logs/paired_trials_20261124_203957_499752_460.json`)
*Environment: WSL2 `6.18.58.1-microsoft-standard-WSL2`, `1,902 MiB` RAM, `Swap=0`, `n=8` pairs/arm (`32` trials), `stress_fraction=0.85`. All tables below are regenerated from `logs/` by `src/make_report.py`.*

| Arm | Trials | THP Success Rate | Latency Median (min-max ms) | Total `compact_stall` | Compaction CPU Median (s) | Mode Changes | Kernel Writes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `static-0` | 8 | 45.9% | 227.52 (188.63-307.16) | 5169 | 0.078 (0.068-0.089) | 0 | 0 |
| `static-default` | 8 | 68.4% | 218.62 (151.27-253.01) | 4036 | 0.077 (0.064-0.086) | 0 | 0 |
| `static-80` | 8 | 87.8% | 142.995 (116.55-262.19) | 1894 | 0.076 (0.064-0.086) | 0 | 0 |
| `adaptive` | 8 | 56.4% | 240.895 (192.5-284.26) | 4516 | 0.147 (0.13-0.167) | 8 | 8 |

### 5-Arm Bounded Standard Evaluation (Real Data: `logs/paired_trials_20261126_161000_663717_3942.json`)
*Environment: WSL2 Ubuntu, `n=8` pairs per arm (`40` trials), swap enabled, bounded standard workload (`512 MiB` fragmentation allocation and `128 MiB` THP allocation), 10-second change interval, and inter-trial compaction reset. This run uses equalized interval instrumentation for all arms.*

| Arm | Trials | THP Success Rate | Latency Median (min-max ms) | Total `compact_stall` | Compaction CPU Median (s) | Mode Changes | Kernel Writes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `static-0` | 8 | 100.0% | 58.02 (39.48-82.29) | 0 | 0.208 | 0 | 0 |
| `static-default` | 8 | 100.0% | 56.445 (36.66-100.01) | 0 | 0.200 | 0 | 0 |
| `static-80` | 8 | 100.0% | 56.785 (37.96-95.82) | 0 | 0.200 | 0 | 0 |
| `adaptive` | 8 | 100.0% | 54.335 (38.04-111.47) | 0 | 0.211 | 8 | 8 |
| `adaptive-v7` | 8 | 100.0% | **51.04 (38.56-98.16)** | 0 | 0.223 | 8 | 0 |

V7 had the lowest observed median latency in this bounded workload. Every arm achieved 100% THP success with zero stalls, so the run does not establish an adaptive advantage under memory fragmentation or provide evidence of statistical superiority.

#### Paired Statistical Tests vs `static-default` (Exact Wilcoxon + Holm-Bonferroni + 95% Bootstrap CI)
| Arm vs `static-default` | Metric | n | Median Diff [95% Bootstrap CI] | Effect (`r_rb`) | p (raw) | p (Holm) | Sig (Holm<0.05) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | :---: |
| `static-0` | `latency_ms` | 8 | +11.21 [-12.57, +83.72] | 0.4444 | 0.3125 | 1.0 | no |
| `static-0` | `thp_success_rate` | 8 | -0.0572 [-0.3495, -0.0325] | -0.9444 | 0.015625 | 0.125 | no |
| `static-0` | `compaction_cpu_seconds` | 8 | -0.0007 [-0.0081, +0.0129] | -0.0556 | 0.945312 | 1.0 | no |
| `static-80` | `latency_ms` | 8 | -79.56 [-92.5, +9.94] | -0.5 | 0.25 | 1.0 | no |
| `static-80` | `thp_success_rate` | 8 | +0.1781 [-0.0963, +0.6179] | 0.6111 | 0.148438 | 1.0 | no |
| `static-80` | `compaction_cpu_seconds` | 8 | +0.0012 [-0.0107, +0.0077] | -0.1111 | 0.84375 | 1.0 | no |
| `adaptive` | `latency_ms` | 8 | +20.84 [-21.3, +74] | 0.4444 | 0.3125 | 1.0 | no |
| `adaptive` | `thp_success_rate` | 8 | -0.0215 [-0.3306, +0.0748] | -0.2222 | 0.640625 | 1.0 | no |
| `adaptive` | `compaction_cpu_seconds` | 8 | +0.0698 [+0.0613, +0.0808] | 1.0 | 0.007812 | 0.070308 | no |

---

## 3. Sensitivity, Ablation & Honest Limitations

- **Sensitivity & Drop-One-Signal Ablation (`docs/sensitivity.md`)**: Replaying the 32 `controller_v6_observe_20261124_*.csv` files (`8` adaptive logs with all 5 valid V6 inputs, `151` valid samples; `24` pre-T1 static logs lacked `--enable-interval-signals`):
  - `+/-20%` perturbations produced `0.0%` differing samples across 7 of 8 perturbations (`0.5%`, 1 sample, for `thresholds_-20%`).
  - Drop-one-signal ablation showed `drop_high_order_loss` shifted `16` samples (`8.7%`, `LOW` 127→111, `MEDIUM` 57→73), confirming high-order loss is the primary driver of V6's idle `MEDIUM -> LOW` drop, while dropping `pressure`, `low_order_share`, `thp_demand`, or `compaction_cost_brake` caused `0.0%` change on those runs.
- **Why V6 Underperformed & Next Experiment (`adaptive-v7`)**:
  1. In the 2026-11-24 run, only `adaptive` ran `tracefs` interval signals, inflating its controller CPU (`0.147s` vs `0.077s`, raw `p=0.0078`, Holm `p=0.0703`). This is now equalized across all arms.
  2. Trials were not isolated (fragmentation leaked between trials); inter-trial `compact_memory` reset + `buddyinfo` settle is now implemented.
  3. V6 dropped `20 -> 10` while idle and could not re-escalate within 3-sample dwell + `15s` cooldown during a 5s burst. V7 (fast-up / slow-down, `LOW` floored at host default) addresses this; the completed bounded five-arm run shows a lower observed V7 latency, but no fragmentation pressure.
- **Honest Limits**: All VM/tracefs counters are system-wide (not per-process). Both recorded evaluations are exploratory; the new five-arm bounded run has `n=8`, no stalls, and no separation in THP success. A swap-off/native-Linux fragmentation evaluation remains needed to assess adaptive benefit under pressure.
