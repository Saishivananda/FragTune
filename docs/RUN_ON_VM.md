# Test-VM Runbook (`docs/RUN_ON_VM.md`)

Run these commands **only as `root` on an isolated, snapshotted Linux test VM** (kernel 5.9+, swap off, never on a production host).

## 1. Pre-flight: Verify Snapshot, Kernel, Swap Off, and Initial Sysctl
```sh
uname -r                     # Expect 5.9+ (for vm.compaction_proactiveness)
free -m                      # Confirm Swap total == 0 (or run: sudo swapoff -a)
cat /proc/sys/vm/compaction_proactiveness   # Record initial host default (do not assume 20)
ls /sys/kernel/tracing/instances            # Confirm tracefs instances directory exists
```

## 2. Verify Test Suite & Dry-Run Plans
```sh
cd /path/to/FragTune
PYTHONDONTWRITEBYTECODE=1 python3 -m py_compile src/*.py tests/*.py
PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -q
python3 src/run_paired_trials.py --pairs 8 --mixed --min-change-interval-seconds 10
python3 src/run_paired_trials.py --pairs 15 --stress --low-floor 20 --min-change-interval-seconds 15
```

## 3. Run Five-Arm Paired Trials (`static-0`, `static-default`, `static-80`, `adaptive`, `adaptive-v7`)
*(By default, `--low-floor 20` is passed to `adaptive-v7` and `--min-change-interval-seconds` accepts down to `5s`. Between trials, `--apply` writes `1` to `/proc/sys/vm/compact_memory` and waits for `/proc/buddyinfo` high-order blocks to settle; pass `--drop-caches` to also flush page cache or `--no-reset-between-trials` to disable.)*

### Option A: Two-Phase Mixed Workload (`--mixed`)
Phase A runs bounded low-pressure, non-THP activity (`--quiet-seconds`, default `15s`) where `static-80` incurs unnecessary compaction overhead; Phase B runs a bounded 4 KiB `MADV_DONTNEED` alternating-page fragmentation + `MADV_HUGEPAGE` burst (`--cycles`, default `1`, fraction `0.60`) where `static-0` suffers fallbacks. All safety guards (`SwapTotal == 0`, `MemAvailable >= 512 MiB`, abort below 10% of `MemTotal`, `finally` cleanup) remain active:
```sh
sudo python3 src/run_paired_trials.py --pairs 8 --mixed --min-change-interval-seconds 10 --execute --apply
```

### Option A2: WSL With Swap Enabled (Bounded Standard Workload)
`--mixed` and `--stress` refuse to run while swap is enabled, because swap changes the memory-pressure experiment. On a normal WSL installation, use this bounded standard workload instead; it still runs all five controller arms and records V7 data:
```sh
sudo python3 src/run_paired_trials.py --pairs 8 --total-mib 512 --thp-mib 128 --min-change-interval-seconds 10 --execute --apply
```

### Option B: Continuous Stress Workload (`--stress`)
Single bounded 4 KiB `MADV_DONTNEED` + `MADV_HUGEPAGE` stress burst (default fraction `0.85`):
```sh
sudo python3 src/run_paired_trials.py \
  --pairs 15 \
  --stress \
  --stress-fraction 0.85 \
  --hold-seconds 5 \
  --low-floor 20 \
  --min-change-interval-seconds 15 \
  --cooldown-seconds 10 \
  --seed 42 \
  --execute \
  --apply
```

## 4. Generate Figures, Sensitivity Table & Inspect Dashboard
```sh
python3 src/plot_results.py
python3 src/sensitivity_analysis.py
python3 src/analyze_policy_comparison.py
python3 src/dashboard.py --host 127.0.0.1 --port 8765
```

## 5. Capture a Live V7 Demonstration (WSL-Safe)

The capture runs the real V7 controller with a dynamically bounded workload,
records kernel readback, and writes `kernel.csv`, the controller CSV, and an
`evidence.svg` chart under `logs/live_demo_capture/`. It preserves the startup
`vm.compaction_proactiveness` value when it exits.

```sh
sudo python3 src/fragtune_wsl_capture.py
```

Outputs are written to:
- `logs/paired_trials_*.json` & `logs/paired_trials_*.csv`
- `docs/figures/four_arm_comparison.svg` & `docs/figures/adaptive_timeseries.svg`
- `docs/sensitivity.md`

## 5. Restore Host State
Verify `/proc/sys/vm/compaction_proactiveness` matches the value recorded in Step 1:
```sh
cat /proc/sys/vm/compaction_proactiveness
```
If you disabled swap temporarily with `swapoff -a`, re-enable it or revert to your VM snapshot.
