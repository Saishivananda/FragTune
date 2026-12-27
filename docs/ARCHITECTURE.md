# FragTune Architecture

FragTune is a fail-closed, closed-loop controller around Linux's proactive memory compaction interface (`vm.compaction_proactiveness`).

```mermaid
flowchart TD
    A[Monitor Loop<br/>src/controller_v6_monitor.py] --> B[Telemetry & Feature Extraction<br/>src/telemetry_adapter.py, src/baseline_tracker.py, src/interval_signals.py]
    B --> C[Weighted Benefit/Pressure Score 0-100<br/>src/controller_v6.py<br/>0.35*pressure + 0.35*high_order_loss + 0.15*low_order_share + 0.15*thp_demand]
    B --> D[Compaction Cost Brake<br/>compaction_cost_score >= 60.0 caps mode at MEDIUM]
    C --> E[Hysteresis & 3-Sample Dwell<br/>UP_MED=40, DOWN_MED=30, UP_HI=75, DOWN_HI=60]
    D --> E
    E -->|Missing/Invalid Input| F[Fail-Closed OBSERVE_ONLY<br/>NO_KERNEL_WRITE]
    E -->|3 Consecutive Samples + --apply| G[Guarded Sysctl Actuator<br/>src/proactiveness_actuator.py<br/>bounds<=80, cooldown>=5s default 60s, readback verify, SIGTERM/exit restore]
    G --> H[Linux Kernel<br/>/proc/sys/vm/compaction_proactiveness]
    H -.->|Closed-loop feedback via /proc & private tracefs| B
```

## Directory Layout
- `src/` — Active controller, telemetry, actuator, CLI (`fragtune_cli.py`), web dashboard (`dashboard.py`), workloads, analyzers, and plotting scripts.
- `tests/` — Active unit and HTTP integration test suite (`178` tests).
- `logs/` — Preserved raw CSV/JSON experiment and monitor logs.
- `docs/` — Architecture, viva Q&A, VM runbook, sensitivity report, figures, and evaluation reports.
- `archive/` — Historical `v1`–`v5` prototypes, legacy tests, and `.bak` files preserved for reference.

## Why `vm.compaction_proactiveness` Affects a Direct-Compaction (`MADV_HUGEPAGE`) Workload
Although `MADV_HUGEPAGE` page faults can trigger synchronous direct compaction when order-9 (2 MiB) free blocks are scarce, `vm.compaction_proactiveness` governs background `kcompactd` proactive compaction *before* and *between* fault bursts. Higher proactiveness (e.g. `80`) keeps a larger reserve of order-9+ free blocks ready, so incoming `MADV_HUGEPAGE` faults allocate 2 MiB pages immediately with fewer synchronous `compact_stall` events and fewer 4 KiB `thp_fault_fallback` outcomes. Conversely, `0` disables proactive background compaction, forcing the faulting thread to either stall in direct compaction or fall back to 4 KiB pages.
