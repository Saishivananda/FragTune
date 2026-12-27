# FragTune status and evaluation plan

Status recorded: 2026-10-28 (WSL2 Ubuntu kernel 6.18.54.1-microsoft-standard-WSL2)

## Pre-Registered Hypothesis for Controller V7 (`adaptive-v7`, written prior to any V7 VM runs)

Observed V6 4-arm results (`logs/paired_trials_20261124_203957_499752_460.json`, n=8, WSL2 6.18, 1.9 GB RAM) showed V6 (`adaptive`) did not beat `static-default` (THP success 56.4% vs 68.4%; median latency 240.9 ms vs 218.6 ms) because: (a) V6 started at `MEDIUM` (20), dropped to `LOW` (10) while idle, and could not re-escalate within 3-sample dwell + 15s cooldown during a short burst; and (b) only `adaptive` ran tracefs interval signals.

Before running any V7 experiment on the test VM, we pre-register the following hypotheses for `adaptive-v7` (fast-up 1-sample escalation, slow-down 10-sample quiet de-escalation, `LOW` floored at host default, cost brake & fail-closed preserved, equalized instrumentation across all 5 arms, inter-trial `compact_memory` reset, `n=15` pairs):

- **H1 (THP success non-inferiority / improvement):** `adaptive-v7` achieves median THP allocation success rate $\ge$ `static-default` (and higher than `static-0`).
- **H2 (Bounded compaction CPU):** `adaptive-v7` compaction CPU (`controller + kcompactd`) is not worse than `static-80` (and equalized instrumentation eliminates artificial controller-side CPU skew vs static arms).
- **H3 (Latency):** `adaptive-v7` median THP allocation latency is $\le$ `static-default` under `--stress` bursts, with no regression relative to `static-0`.

Thresholds in `src/controller_v7.py` (`up_dwell_samples=1`, `down_dwell_samples=10`, `high_pressure_trigger=70.0`, `thp_demand_trigger=50.0`, `low_floor=host_default`) are fixed *a priori* from first principles and were **not** tuned to fit existing logs.

## Safety boundary

- Kernel actuation remains disabled. `controller_v6.py` returns
  `NO_KERNEL_WRITE` on every path, and `readiness_evaluator.py` reports both
  `kernel_actuation_ready` and `kernel_actuation_enabled` as false.
- The telemetry adapter fails closed. It leaves unsupported THP-demand and
  compaction-cost scores unset rather than inventing values.
- The comparison probe uses only per-mapping `madvise` advice. It does not
  write `/sys`, alter a system-wide THP setting, or retain a mapping after a
  phase completes.
- Historical scripts, backups, CSV logs, and the prior `thp_probe.py` remain
  unchanged. New probe result files use exclusive creation and cannot replace
  an existing log.

## Evidence collected in this continuation

### Live ordinary-versus-THP comparison

Command run:

```sh
python3 thp_comparison_probe.py --size-mib 64 --hold-seconds 5
```

New result (exclusive create):
`logs/thp_comparison_20261028_090429_518275_1144.json`.

| Per-mapping advice | AnonHugePages while mapped | `thp_fault_alloc` delta | `thp_fault_fallback` delta | Listed compaction/collapse deltas |
| --- | ---: | ---: | ---: | ---: |
| `MADV_NOHUGEPAGE` | 0 KiB | 0 | 0 | 0 |
| `MADV_HUGEPAGE` | 65,536 KiB | 32 | 0 | 0 |

The zero compaction/collapse result applies to this bounded run only. VM
counters are global, and this is not a deliberately fragmented-memory test.

### Historical controlled-experiment analysis

`analyze_controlled_experiments_v2.py` read four existing 256 MiB controlled
experiment CSVs. Their median order-9-and-higher free-block changes during the
workload were -8.07%, -5.29%, -5.87%, and -6.21%. Recovery medians were
-0.13%, +0.00%, -0.26%, and -0.13% versus baseline.

The workload pressure medians were about 10.19–10.32%, versus baseline
medians of about 6.84–6.99%. Every recorded `compact_*` and `thp_*` delta in
those four logs was zero. These runs show a reversible change in the selected
buddy-order indicator, but do not establish physical fragmentation, compaction
activity, or controller benefit.

### Current telemetry/readiness snapshot

At the most recent read-only sample, memory pressure was 6.97%, low-order
free-page share was 3.23%, and free order-9+ blocks were 803. The telemetry
sources were readable and 34 compact/THP VM counters were available.

V6 could not calculate a score because `high_order_loss_pct`,
`thp_demand_score`, and `compaction_cost_score` were unavailable. Its result
was `OBSERVE_ONLY` with `NO_KERNEL_WRITE`.

## Architecture assessment

- `fragmentation_metrics.py` uses a page-weighted low-order share and an
  order-9+ free-block count. Both are indicators and should not be labelled as
  a universal fragmentation percentage.
- `baseline_tracker.py` establishes a stable high-order baseline before it
  reports a relative change. The relative change is intentionally separate
  from V6's score.
- `telemetry_adapter.py` provides pressure and buddy-derived signals but does
  not currently provide validated THP-demand or compaction-cost semantics.
- `controller_v6.py` is a policy simulation with hysteresis and dwell; it is
  not an actuator. Treat its weights and thresholds as experimental.
- The prior analyzer and V1 report are preserved as historical artifacts. The
  report has fixed archived inputs and a fixed output path, so it was not run:
  running it could replace its old report output.
- `analyze_controlled_experiments_v2.py` is the new import-safe, read-only
  analyzer. It supports both historical and current CSV schemas and reports
  malformed/missing numbers as unavailable rather than aborting a full run.

## Remaining work and evaluation gates

1. Repeat the paired ordinary-versus-THP probe at least five times during
   comparable, low-background-activity periods. Preserve each exclusive JSON
   result and summarize medians/ranges; never attribute a global VM-counter
   change solely to FragTune.
2. If testing the controlled workload again, predeclare the allocation limit,
   phase durations, sampling interval, and stop conditions. Keep the workload
   bounded and release memory in `finally`; use new timestamped logs only.
3. Separate three claims in every analysis: buddy-order availability change,
   THP allocation response, and compaction-counter response. Do not infer one
   from another.
4. Define and validate measurement semantics for high-order loss, THP demand,
   and compaction cost before wiring any of them into V6. Include missing-data,
   reset, range, and time-window tests.
5. Add a run-level analysis that compares repeated paired probes with
   uncertainty and flags environmental changes (available memory, THP mode,
   kernel version, and background activity).
6. Keep actuation out of scope. Any future proposal to write kernel interfaces
   requires a separate design review, explicit user authorization, rollback
   plan, isolation/safety limits, and evidence that the read-only evaluation
   gates were met.

## Current acceptance decision

The project is suitable for continued read-only measurement and analysis. It
is not validated as a compaction controller and is not ready for kernel
actuation.

## WSL2 continuation update: validated signal boundary

A later read-only review added a bounded high-order availability-loss input.
It is calculated only after HighOrderBaselineTracker has accepted a stable,
positive order-9-and-higher buddy-block baseline:

- a decline maps to its relative loss, bounded to 0–100;
- a gain maps to zero loss; and
- warm-up, reset, invalid, or malformed baseline data maps to unavailable.

This is a selected buddy-order availability indicator, not a physical
fragmentation percentage and not proof that compaction is needed. Its behavior
is regression-tested, including baseline warm-up, loss, recovery/gain, and
the controller fail-closed path.

THP demand and compaction cost remain unavailable. The counters visible in
WSL2 are global and cannot defensibly establish process demand, unmet demand,
attributable compaction cost, or latency. Thus V6 has three live inputs at
most and must remain OBSERVE_ONLY with NO_KERNEL_WRITE.

The new read-only repeated-probe analyzer,
analyze_thp_comparison_runs.py, accepts only completed records that explicitly
record no kernel-interface writes. It keeps different mapping configurations
separate, leaves missing values unavailable, and reports median/range
summaries for ordinary, THP, and paired THP-minus-ordinary measurements.


## Native Linux continuation: Ubuntu read-only validation (2026-11-04)

Environment: Ubuntu 22.04 kernel `6.8.0-138-generic`, non-root process. The
read-only capability detector found `/proc/meminfo`, `/proc/buddyinfo`, and
`/proc/vmstat` readable; 33 `compact_*`/`thp_*` counters were visible. No
matching compaction sysfs path was found by the detector. The THP interfaces
were readable and not writable by the current process. No kernel interface
was written and no global THP setting was changed.

Five comparable paired probes ran with 64 MiB mappings and a 5 second hold.
All five runs were accepted by `analyze_thp_comparison_runs.py`:

- `MADV_NOHUGEPAGE`: median `AnonHugePages` 0 KiB; median `thp_fault_alloc`
  delta 0.
- `MADV_HUGEPAGE`: median `AnonHugePages` 65,536 KiB; median
  `thp_fault_alloc` delta 32; no observed fallbacks.
- In all five runs, `compact_stall`, `compact_success`, and
  `khugepaged_pages_collapsed` deltas were zero in both phases.
- Available memory before the ordinary phase had a 10,777,008 KiB median
  (range 10,752,868–10,780,156 KiB); before the THP phase it had a
  10,749,976 KiB median (range 10,722,140–10,755,812 KiB).

This confirms repeatable THP allocation for this mapping on this kernel. The
VM counters are global; these results do not establish compaction activity,
physical fragmentation, causal performance benefit, or controller readiness.
The five result JSON files are preserved under `logs/thp_comparison_20261104_*.json` (copied from `/tmp/fragtune-ubuntu-runs/` using exclusive creation). The `/tmp` copies are temporary.

Verification on Ubuntu: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest
discover -v` passed 132 tests. `PYTHONPYCACHEPREFIX=/tmp/fragtune-pycache
python3 -m py_compile *.py` completed successfully. Live readiness remains
`OBSERVE_ONLY`; `high_order_loss_pct`, `thp_demand_score`, and
`compaction_cost_score` were unavailable in the live snapshot. Kernel
actuation remains disabled.


## Native Ubuntu continuation: multi-zone telemetry and live V6 monitor (2026-11-04)

The native run exposed a zone-selection bug in the earlier active reader:
Normal had zero order-9+ blocks, while DMA32 contained high-order blocks.
The active adapter and controlled sampler now strictly parse every
node/zone row and aggregate matching orders across zones. New controlled CSV
records also preserve each zone's full buddy-order vector. This global
aggregate is an availability indicator only; it does not model zone
eligibility, watermarks, or a specific allocation context. Historical logs
that recorded only Normal have different semantics and must remain separate.

Three identical bounded controlled experiments ran with 256 MiB allocation,
30 second baseline/workload/recovery phases, and 5 second sampling:

| Run | Baseline order-9+ median | Workload median | Recovery median | Baseline-relative change |
| --- | ---: | ---: | ---: | --- |
| controlled_experiment_20261104_104752.csv | 333 | 280 | 334 | workload -15.92%; recovery +0.30% |
| controlled_experiment_20261104_105001.csv | 188 | 188 | 188 | workload 0.00%; recovery 0.00% |
| controlled_experiment_20261104_105141.csv | 188 | 188 | 175 | workload 0.00%; recovery -6.91% |

Memory-pressure medians (baseline/workload/recovery) were 33.48/35.23/33.37%,
36.10/37.36/35.64%, and 35.52/37.14/37.20%. The third run had a rising
recovery pressure and a large late drop in the aggregate buddy count. This
variation shows that ambient host activity affects the results. In all three
runs, compact_stall and compact_success deltas were zero. Some global
scan/isolation counters increased outside the workload phase in runs 2 and 3;
those increments are not attributable to FragTune. The three runs do not show
a repeatable workload-caused high-order change.

A new bounded controller_v6_monitor.py connects live telemetry, the stable
baseline tracker, and V6. A 22 second run rejected its unstable baseline and
stayed observe-only. A 60 second run established a baseline after five samples
and then tracked it; V6 still returned no score because THP demand and
compaction cost were unavailable. Every monitor row recorded
kernel_interfaces_written=false and action=NO_KERNEL_WRITE.

The three corrected controlled CSVs and two monitor CSVs are retained under logs/. The earlier 20261104_104246 controlled run used the old Normal-only reader and is not comparable; retain it as a diagnostic artifact.
The five paired THP probe logs are also retained under logs/; their repeated
analysis showed 65,536 KiB AnonHugePages and +32 thp_fault_alloc per THP
mapping, versus zero in ordinary mappings, with zero observed compaction
stall/success and collapse deltas. This is allocation evidence, not evidence
of compaction benefit.

Current verification after the multi-zone and monitor changes:
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -v passed 140 tests;
PYTHONPYCACHEPREFIX=/tmp/fragtune-pycache python3 -m py_compile *.py
completed successfully. A final verification should be rerun after any further
code changes.


## Signal semantics audit: THP outcomes and compaction activity (2026-11-04)

The new signal_audit.py reads /proc/vmstat over bounded intervals and preserves
its output under logs/signal_audit_*.json. It computes only descriptive
counter deltas and rates:

- PMD-sized THP fault fallback rate =
  thp_fault_fallback / (thp_fault_alloc + thp_fault_fallback) * 100, only
  when both deltas are valid and the denominator is positive.
  thp_fault_fallback_charge is a subset and is reported separately, never
  added again. This measures the outcome ratio among counted PMD fault
  outcomes; it does not measure demand volume or identify a process.
- khugepaged collapse allocation failure rate =
  thp_collapse_alloc_failed / (thp_collapse_alloc +
  thp_collapse_alloc_failed) * 100, only with valid outcomes. This describes
  allocation outcomes after khugepaged found a range to collapse; it does
  not describe all THP demand.
- Compaction stall, success, failure, scan, and isolation counter rates are
  reported as global activity proxies. They are not latency or cost.

On this Ubuntu 6.8 kernel, the kernel documentation says the listed THP
counters cover PMD-sized THP events and defines alloc/fallback counters as
success/fallback outcomes. It also says compaction stall/success/fail are
event counters and recommends tracing allocator time and correlating hugepage
allocations to measure stall duration. See the
[Linux 6.8 THP documentation](https://docs.kernel.org/6.8/admin-guide/mm/transhuge.html).

The live 15-second audit captured four samples and three intervals. Each
interval had zero thp_fault_alloc plus thp_fault_fallback outcomes, so the
fallback rate was unavailable, not zero. Sampled compaction stall, success,
and scan-counter rates were zero. This short quiet interval does not establish
that the host never experiences THP fallback or compaction activity.

Cost attribution is not available to the current user session: tracefs is
mounted read-only and access-restricted, and kernel.perf_event_paranoid is 4.
No tracing configuration was changed. A privileged, separately authorized
measurement would need to capture allocator stall duration and correlate it
with THP allocation events under a controlled workload.

Signal decision:
- Do not map fallback rate to thp_demand_score. Keep it as an audit diagnostic
  until a workload-scoped demand definition and policy calibration exist.
- Do not map global activity rates to compaction_cost_score. Cost requires
duration/latency and attribution, which these counters do not provide.
- V6 continues to receive None for both inputs and must remain OBSERVE_ONLY
  with NO_KERNEL_WRITE.

The audit tool has tests for ratios, zero denominators, counter resets,
missing data, duration bounds, timed collection, and exclusive log creation.

Final verification after the signal-audit implementation: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -q` passed 148 tests, and `PYTHONPYCACHEPREFIX=/tmp/fragtune-final-pycache python3 -m py_compile *.py` completed successfully. The saved audit JSON was parsed and checked for `kernel_interfaces_written=false` and unset demand/cost score inputs.


### Paired THP activity capture (2026-11-04)

To verify the counter is observable rather than displaying a fabricated value,
a 20-second signal audit ran concurrently with the existing 64 MiB THP
comparison probe. The audit captured 32 PMD-sized THP fault outcomes in one
interval; all were successful allocations, so the measured fallback
percentage was 0.0% (not a zero-demand score). The paired probe recorded
65,536 KiB AnonHugePages and thp_fault_alloc +32 while the THP-advised mapping
was held; the ordinary mapping recorded zero. The read-only repeated-probe
analyzer accepted six comparable records, all with the same per-phase result.

The audit later observed global compaction scan-counter increments, while
compact_stall and compact_success remained zero. They are not attributable to
the probe or a particular process. The audit JSON and probe JSON are preserved
as logs/signal_audit_20261104_111312_360896_10635.json and
logs/thp_comparison_20261104_111310_307408_10642.json. This verifies a
nonzero THP allocation observation when a THP-advised mapping requests it;
it does not justify converting the event count into a live demand score.


## Adaptive actuator implementation (2026-11-04)

The proposal's named interface, `/proc/sys/vm/compaction_proactiveness`, is
supported by `proactiveness_actuator.py` and the live monitor's explicit
`--apply` option. The actuator reads and retains the startup value, refuses an
original setting above 80, maps LOW/MEDIUM/HIGH to bounded values relative to
that original setting, rate-limits changes to at least 60 seconds, verifies
each write, attempts rollback on a failed write, and restores the startup
value on normal exit. The monitor still uses the fail-closed V6 score gate;
missing or stale inputs cannot cause a write. The default command remains
read-only.

The Linux VM sysctl documentation warns that a nonzero write can immediately
trigger proactive compaction and that compaction has system-wide latency
effects. Therefore this actuator is an experimental opt-in, not evidence of
safe or beneficial control. See
https://docs.kernel.org/admin-guide/sysctl/vm.html.

In this execution environment the current value is 20, but the process is
non-root and the sysctl is not writable. Tracefs is access-restricted and
`perf_event_paranoid` is 4. The live actuator was not run against the host;
its apply/cooldown/restore behavior was unit-tested against a temporary file.
The monitor preflight refuses `--apply` here because the sysctl is not writable.
The actual controller still receives no validated THP-demand or
compaction-cost score and remains OBSERVE_ONLY. The proposal's closed-loop
evaluation is therefore not complete until a privileged native Linux test can
collect representative telemetry and compare the adaptive policy with the
static baseline.
