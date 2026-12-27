# FragTune WSL2 completion and native-Linux migration checklist

Status: read-only WSL2 work completed on 2026-10-28; native Ubuntu validation recorded on 2026-11-04. This checklist does not
authorize kernel-interface writes. The controller remains an offline/read-only
policy simulation until separate safety and evidence gates have been met.

## Reproduce the WSL2 verification

Run from the existing project directory:

~~~
cd ~/FragTune
python3 -m py_compile \
  controller_v6.py telemetry_adapter.py \
  analyze_controlled_experiments_v2.py \
  analyze_thp_comparison_runs.py thp_comparison_probe.py
python3 -m unittest discover -v
python3 analyze_controlled_experiments_v2.py logs/controlled_experiment_*.csv
python3 analyze_thp_comparison_runs.py logs/thp_comparison_*.json
~~~

The analyzers are read-only. Their reports are descriptive: they cannot prove
physical fragmentation, process ownership of global VM counters, causal
benefit, or actuation readiness.

## Repeat the bounded per-mapping probe in WSL2

Only use the existing bounded probe and preserve every new JSON file:

~~~
cd ~/FragTune
python3 thp_comparison_probe.py --size-mib 64 --hold-seconds 5
python3 analyze_thp_comparison_runs.py logs/thp_comparison_*.json
~~~

Repeat the first command on at least five comparable, low-background-activity
occasions. Keep size_mib and hold_seconds identical for a group. The analyzer
intentionally keeps different configurations separate and rejects a log unless
it records kernel_interfaces_written: false plus one completed ordinary and
THP phase.

## Signals accepted in the read-only controller

| Signal | Current status | Boundary |
| --- | --- | --- |
| Memory pressure | Available | Derived from MemTotal and MemAvailable. |
| Low-order free-page share | Available | Page-weighted buddy-order indicator. |
| High-order availability loss | Available only after a stable baseline | Loss of free order-9+ blocks; not a fragmentation percentage. |
| THP demand | Unavailable | Global counters cannot establish process demand or unmet demand. |
| Compaction cost | Unavailable | Global counters cannot establish attributable cost or latency. |

Because THP demand and compaction cost are unavailable, controller_v6.py must
remain in OBSERVE_ONLY and return NO_KERNEL_WRITE.

## Copy to native Linux

1. Copy the whole FragTune directory, including logs/, historical scripts,
   backups, the evaluation plan, and this checklist. Do not replace prior
   result files.
2. Run the WSL2 verification commands above on the native system before
   collecting new evidence.
3. Perform capability detection and retain its output:

   ~~~
   cd ~/FragTune
   python3 capability_detector.py
   python3 readiness_evaluator.py
   ~~~

4. Collect at least five comparable, read-only probe results and analyze them
   before proposing an actuation experiment.
5. Keep the three claims distinct in every report: buddy-order availability,
   THP allocation response, and compaction-counter response.

## Separate future actuation gate

Do not change controller_v6.py to write a kernel interface merely because a
native kernel exposes a writable path. A separate design review and explicit
authorization are required first. It must define the exact interface, a
bounded reversible action, a cooldown, a rollback procedure, audit records,
isolation requirements, success and stop criteria, and a safety review of
global effects. Native-Linux availability alone is not evidence of controller
effectiveness or readiness.


## Native Ubuntu validation completed (read-only)

- Kernel: Ubuntu 22.04, `6.8.0-138-generic`; non-root user.
- Capability detection: `/proc/meminfo`, `/proc/buddyinfo`, and
  `/proc/vmstat` readable; 33 compact/THP counters visible; no matching
  compaction sysfs path found. No writes were attempted.
- Five paired 64 MiB, 5 second runs completed. `MADV_HUGEPAGE` produced
  65,536 KiB `AnonHugePages` and +32 `thp_fault_alloc` per run; ordinary
  advice produced zero for both. Compaction/collapse deltas were zero in all
  phases. These are global observations and do not prove causality.
- All 132 discovered tests passed; Python compile check passed.
- Readiness still reports three unavailable signals and `OBSERVE_ONLY`.

Probe JSON results are preserved in `logs/thp_comparison_20261104_*.json`;
identical temporary copies remain in `/tmp/fragtune-ubuntu-runs/`. Kernel actuation is
still disabled. Before any future actuation proposal, complete a separate
safety design and authorization review, define bounded reversible semantics,
rollback, cooldown, isolation, and stop criteria, then re-evaluate the evidence.


## Native Ubuntu follow-up

- The active telemetry now sums matching buddy orders across all
  node/zone rows and logs per-zone vectors in new controlled CSVs. This is
  only a global availability indicator; zone eligibility and allocation
  constraints are not modeled.
- Historical controlled logs used Normal-zone-only metrics. Do not combine
  them with current all-zone results without explicitly separating scope.
- Run the bounded live policy monitor with
  python3 controller_v6_monitor.py --duration-seconds 60 --interval-seconds 5.
  It writes a unique CSV and hard-fails if an action other than
  NO_KERNEL_WRITE is returned.
- Three Ubuntu controlled runs varied substantially; one showed a reversible
  order-9+ drop, one no change, and one post-release drop during rising host
  pressure. No repeatable causal response has been demonstrated.
- No actuation should be enabled from this evidence. THP demand and
  attributable compaction cost remain unavailable, V6 score readiness is
  false, and global counter deltas are not process-attributable.
- See README.md and the native Ubuntu section of
  FRAGTUNE_EVALUATION_PLAN.md for commands, raw log names, and limits.


## THP-demand and compaction-cost signal gate

Run the read-only interval audit:

    python3 signal_audit.py --duration-seconds 30 --interval-seconds 5

It reports global PMD-sized THP allocation/fallback outcome ratios when the
interval has counted outcomes, plus compaction event and counter rates. These
are diagnostic measurements only. A zero denominator means unavailable; it
must not be converted to a zero-demand score. A counter reset or missing
counter also yields unavailable data.

The Linux 6.8 documentation defines the THP counters as allocation outcomes,
and says true compaction stall duration requires tracing allocator time and
correlating it with hugepage allocations:
https://docs.kernel.org/6.8/admin-guide/mm/transhuge.html

The current Ubuntu account cannot collect that duration evidence: tracefs is
read-only/access-restricted and perf_event_paranoid is 4. Any privileged
tracing setup is a separate future measurement task and must not change system
THP or compaction settings. Keep thp_demand_score and compaction_cost_score
unset until workload-scoped semantics, attribution, and calibration have
been validated.


A paired validation captured 32 successful THP fault allocations while a
64 MiB MADV_HUGEPAGE mapping was held (65,536 KiB AnonHugePages); ordinary
advice remained at zero. The fallback percentage was 0% because all observed
fault outcomes succeeded. This is a positive measured THP response, not a
THP-demand score and not evidence of compaction. See the paired audit and probe
JSON named in the evaluation plan.


## Bounded actuator available, live evaluation pending

`controller_v6_monitor.py --apply` is an explicit opt-in. The actuator uses
only `vm.compaction_proactiveness`, preserves and restores the startup value
on normal exit, caps policy values at 80, rate-limits writes, verifies
changes, and fails closed when V6 scores are missing. A nonzero sysctl write
can immediately trigger global compaction, so do not use it on a production
host during initial evaluation. Start on an isolated test machine, capture
the static/default baseline, run the bounded workload repeatedly, then run
the adaptive controller and compare THP results, fragmentation indicators,
compaction overhead, application latency, and controller stability.

This session cannot perform that live evaluation: it runs non-root, the
proactiveness sysctl is read-only, tracefs is access-restricted, and the two
required demand/cost scores remain unavailable. The actuator's behavior has
only been tested with a temporary file; no kernel setting was changed.
