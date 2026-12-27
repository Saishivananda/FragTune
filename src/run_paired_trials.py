#!/usr/bin/env python3
"""Five-arm paired evaluation runner for FragTune.

Compares five arms in counterbalanced/randomized order:
  - static-0 (vm.compaction_proactiveness = 0)
  - static-default (host's original setting)
  - static-80 (vm.compaction_proactiveness = 80)
  - adaptive (FragTune V6 controller --apply)
  - adaptive-v7 (FragTune V7 controller --apply, fast-up/slow-down)

All arms run the identical monitor + interval-signal estimator
(--enable-interval-signals); only the actuator behaviour differs.
Default is dry-run plan inspection; pass --execute --apply (with root) to run
trials, or --execute --allow-read-only-arms for unprivileged smoke runs.
Measures exact monitor CPU time via os.wait4() + kcompactd CPU delta, pairs
trials by pair_index for exact Wilcoxon tests on latency, THP success rate,
and compaction CPU, and flags adaptive trials with >50% blocked samples.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from analyze_policy_comparison import (
    ARMS,
    _summarize_numbers,
    analyze_monitor_csv,
    analyze_workload_json,
    compute_paired_tests,
    exact_wilcoxon_signed_rank,
    format_arm_markdown_table,
    write_arm_csv,
)
from controller_v6_monitor import bounded_change_interval
from controller_v7_monitor import _bounded_low_floor
from fragmentation_workload import (
    DEFAULT_MIXED_FRACTION,
    DEFAULT_STRESS_FRACTION,
    bounded_cycles,
    bounded_quiet_seconds,
    bounded_stress_fraction,
)
from proactiveness_actuator import DEFAULT_PATH as SYSCTL_PATH, ProactivenessActuator, parse_proactiveness

# Arms that run the adaptive controller (--apply) rather than a fixed sysctl.
_ADAPTIVE_ARMS = frozenset({"adaptive", "adaptive-v7"})


PROJECT_DIR = Path(__file__).resolve().parent
REPO_ROOT = PROJECT_DIR.parent
DEFAULT_LOG_DIR = REPO_ROOT / "logs"
MEMINFO_PATH = Path("/proc/meminfo")
BUDDYINFO_PATH = Path("/proc/buddyinfo")
COMPACT_MEMORY_PATH = Path("/proc/sys/vm/compact_memory")
DROP_CACHES_PATH = Path("/proc/sys/vm/drop_caches")
THP_ENABLED_PATH = Path("/sys/kernel/mm/transparent_hugepage/enabled")
THP_DEFRAG_PATH = Path("/sys/kernel/mm/transparent_hugepage/defrag")

# Settle parameters: wait up to this many seconds for high-order blocks to stabilise
SETTLE_POLL_INTERVAL = 1.0
SETTLE_STABLE_RUNS = 3        # consecutive stable readings required
SETTLE_TIMEOUT = 30.0         # give up after this many seconds


def workload_error_summary(returncode: int, stderr: Optional[str]) -> str:
    """Return one actionable workload failure line for terminal output and reports."""
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    detail = lines[-1] if lines else "no stderr output"
    return f"Fragmentation workload exited with code {returncode}: {detail}"


def read_buddyinfo_high_order_blocks(buddyinfo_path: Path = BUDDYINFO_PATH) -> Optional[int]:
    """Return total high-order (order >= 9) free blocks across all zones, or None."""
    from buddy_zones import aggregate_buddyinfo
    try:
        text = buddyinfo_path.read_text(encoding="utf-8")
    except OSError:
        return None
    aggregated = aggregate_buddyinfo(text)
    if aggregated is None or len(aggregated) < 10:
        return None
    return sum(aggregated[9:])


def reset_fragmentation_state(
    apply: bool,
    compact_memory_path: Path = COMPACT_MEMORY_PATH,
    drop_caches_path: Path = DROP_CACHES_PATH,
    buddyinfo_path: Path = BUDDYINFO_PATH,
    drop_caches: bool = False,
    settle_timeout: float = SETTLE_TIMEOUT,
) -> dict[str, Any]:
    """Write 1 to /proc/sys/vm/compact_memory (requires root) between trials.

    Optionally also writes 1 to /proc/sys/vm/drop_caches (page-cache drop).
    Then waits up to settle_timeout seconds for high-order buddyinfo to stabilise
    (SETTLE_STABLE_RUNS consecutive identical readings).  Returns a summary dict.

    When apply=False (read-only mode) the kernel write is skipped, but
    start_high_order_blocks is still recorded for analysis.
    """
    result: dict[str, Any] = {
        "compact_memory_written": False,
        "drop_caches_written": False,
        "settle_seconds": 0.0,
        "settled": False,
        "start_high_order_blocks": None,
    }

    if apply:
        try:
            compact_memory_path.write_text("1\n", encoding="ascii")
            result["compact_memory_written"] = True
        except OSError as exc:
            result["compact_memory_error"] = str(exc)

        if drop_caches:
            try:
                drop_caches_path.write_text("1\n", encoding="ascii")
                result["drop_caches_written"] = True
            except OSError as exc:
                result["drop_caches_error"] = str(exc)

    # Wait for buddyinfo to settle
    t_start = time.monotonic()
    stable_count = 0
    last_val: Optional[int] = None
    while time.monotonic() - t_start < settle_timeout:
        val = read_buddyinfo_high_order_blocks(buddyinfo_path)
        if val == last_val and val is not None:
            stable_count += 1
            if stable_count >= SETTLE_STABLE_RUNS:
                result["settled"] = True
                break
        else:
            stable_count = 1 if (val is not None and last_val is not None) else 0
        last_val = val
        time.sleep(SETTLE_POLL_INTERVAL)

    result["settle_seconds"] = round(time.monotonic() - t_start, 2)
    result["start_high_order_blocks"] = read_buddyinfo_high_order_blocks(buddyinfo_path)
    return result


def read_mem_available_mib(meminfo_path: Path = MEMINFO_PATH) -> Optional[int]:
    try:
        for line in meminfo_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return max(0, int(line.split()[1]) // 1024)
    except (OSError, ValueError, IndexError):
        return None
    return None


def collect_system_info(
    meminfo_path: Path = MEMINFO_PATH,
    thp_enabled_path: Path = THP_ENABLED_PATH,
    thp_defrag_path: Path = THP_DEFRAG_PATH,
) -> dict[str, Any]:
    """Read kernel, RAM, swap, and THP sysfs settings (None when unavailable)."""
    ram_total_mib: Optional[int] = None
    swap_total_mib: Optional[int] = None
    try:
        for line in meminfo_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                ram_total_mib = max(0, int(line.split()[1]) // 1024)
            elif line.startswith("SwapTotal:"):
                swap_total_mib = max(0, int(line.split()[1]) // 1024)
    except (OSError, ValueError, IndexError):
        pass

    def _read_thp(p: Path) -> Optional[str]:
        try:
            return p.read_text(encoding="utf-8").strip()
        except OSError:
            return None

    return {
        "kernel": platform.release(),
        "ram_total_mib": ram_total_mib,
        "swap_total_mib": swap_total_mib,
        "thp_enabled": _read_thp(thp_enabled_path),
        "thp_defrag": _read_thp(thp_defrag_path),
    }


def read_initial_proactiveness(sysctl_path: Path = SYSCTL_PATH) -> Optional[int]:
    try:
        return parse_proactiveness(sysctl_path.read_text(encoding="ascii"))
    except (OSError, Exception):
        return None


def read_proc_cpu_seconds(pid: int, proc_root: Path = Path("/proc")) -> Optional[float]:
    """Read utime + stime in seconds from /proc/<pid>/stat."""
    stat_path = proc_root / str(pid) / "stat"
    try:
        text = stat_path.read_text(encoding="utf-8")
        rparen = text.rfind(")")
        if rparen == -1:
            return None
        fields = text[rparen + 2:].split()
        utime = int(fields[11])
        stime = int(fields[12])
        ticks = os.sysconf("SC_CLK_TCK")
        return (utime + stime) / float(ticks)
    except (OSError, ValueError, IndexError):
        return None


def find_kcompactd_pids(proc_root: Path = Path("/proc")) -> list[int]:
    pids: list[int] = []
    try:
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            comm_path = entry / "comm"
            try:
                if comm_path.read_text(encoding="utf-8", errors="replace").strip().startswith("kcompactd"):
                    pids.append(int(entry.name))
            except OSError:
                continue
    except OSError:
        pass
    return sorted(pids)


def total_kcompactd_cpu_seconds(pids: list[int], proc_root: Path = Path("/proc")) -> Optional[float]:
    if not pids:
        return 0.0
    total = 0.0
    for pid in pids:
        val = read_proc_cpu_seconds(pid, proc_root=proc_root)
        if val is None:
            return None
        total += val
    return total


def compute_safe_workload_sizes(
    mem_available_mib: int,
    requested_total_mib: Optional[int] = None,
    requested_thp_mib: Optional[int] = None,
    stress: bool = False,
) -> tuple[int, int]:
    """Keep standard workload <= 75% of MemAvailable; allow higher only when --stress."""
    if mem_available_mib < 64:
        raise ValueError(f"Insufficient MemAvailable ({mem_available_mib} MiB) for paired trials")
    cap_ratio = 0.90 if stress else 0.75
    budget_mib = max(32, int(mem_available_mib * cap_ratio))

    if requested_total_mib is not None and requested_thp_mib is not None:
        if requested_total_mib + requested_thp_mib > budget_mib:
            raise ValueError(
                f"Requested workload ({requested_total_mib}+{requested_thp_mib} MiB) "
                f"exceeds {int(cap_ratio * 100)}% MemAvailable safety budget ({budget_mib} MiB)"
            )
        return requested_total_mib, requested_thp_mib

    total_mib = min(2048, max(64, (budget_mib * 2) // 3))
    thp_mib = min(512, max(16, (budget_mib // 4) // 2 * 2))
    if total_mib + thp_mib > budget_mib:
        thp_mib = max(16, ((budget_mib - total_mib) // 2) * 2)
    return total_mib, thp_mib


def build_arm_schedule(
    pairs: int,
    arms: tuple[str, ...] = ARMS,
    seed: Optional[int] = None,
) -> list[tuple[int, str]]:
    """Return list of (pair_index, arm) in counterbalanced/randomized order."""
    if not 1 <= pairs <= 50:
        raise ValueError("pairs must be between 1 and 50")
    schedule: list[tuple[int, str]] = []
    rng = random.Random(seed) if seed is not None else None
    for idx in range(pairs):
        block = list(arms)
        if rng is not None:
            rng.shuffle(block)
        else:
            shift = idx % len(block)
            block = block[shift:] + block[:shift]
        for arm in block:
            schedule.append((idx, arm))
    return schedule


def _newest_file(directory: Path, pattern: str, before: set[Path]) -> Optional[Path]:
    after = set(directory.glob(pattern))
    created = sorted(after - before, key=lambda p: p.stat().st_mtime)
    return created[-1] if created else None


def run_single_trial(
    arm: str,
    pair_index: int,
    total_mib: int,
    thp_mib: int,
    interval_seconds: float,
    monitor_duration: float,
    hold_seconds: float,
    log_dir: Path,
    apply: bool,
    min_change_interval_seconds: float = 60.0,
    stress: bool = False,
    stress_fraction: float = DEFAULT_STRESS_FRACTION,
    mixed: bool = False,
    quiet_seconds: float = 15.0,
    cycles: int = 1,
    low_floor: Optional[int] = 20,
    initial_sysctl: Optional[int] = None,
) -> dict[str, Any]:
    """Execute one monitor + concurrent fragmentation_workload trial for an arm.

    All arms run with --enable-interval-signals so the identical monitor and
    interval-signal estimator are used everywhere.  Only the actuator behaviour
    differs: static-0/static-80 set a fixed sysctl via ProactivenessActuator;
    adaptive/adaptive-v7 run the controller with --apply; all other arms
    observe only.
    """
    before_csv = set(log_dir.glob("controller_v*_observe_*.csv"))
    before_json = set(log_dir.glob("frag_workload_*.json"))

    kcompactd_pids = find_kcompactd_pids()
    kcompactd_before = total_kcompactd_cpu_seconds(kcompactd_pids)

    static_actuator: Optional[ProactivenessActuator] = None
    mon_proc: Optional[subprocess.Popen] = None
    controller_cpu_s: Optional[float] = None
    mon_rc: Optional[int] = None
    mon_err = ""

    try:
        if apply and arm in ("static-0", "static-80"):
            target = 0 if arm == "static-0" else 80
            static_actuator = ProactivenessActuator(minimum_change_interval=0.0)
            static_actuator.start()
            if static_actuator.current_value != target:
                static_actuator._write_and_verify(target)

        # Build the monitor command.  --enable-interval-signals is ALWAYS
        # included so all arms produce identical thp_demand_score and
        # compaction_cost_score fields; only actuator flags differ.
        mon_cmd = [
            sys.executable,
            str(PROJECT_DIR / "controller_v6_monitor.py"),
            "--duration-seconds", str(monitor_duration),
            "--interval-seconds", str(interval_seconds),
            "--min-change-interval-seconds", str(min_change_interval_seconds),
            "--log-dir", str(log_dir),
            "--enable-interval-signals",   # equalized: all arms
        ]
        if arm == "adaptive-v7":
            mon_cmd[1] = str(PROJECT_DIR / "controller_v7_monitor.py")
            if low_floor is not None:
                mon_cmd.extend(["--low-floor", str(low_floor)])
            if apply:
                mon_cmd.extend(["--apply"])
        elif arm == "adaptive" and apply:
            mon_cmd.extend(["--apply"])

        mon_proc = subprocess.Popen(
            mon_cmd,
            cwd=str(PROJECT_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        warmup_wait = min(monitor_duration * 0.4, interval_seconds * 5.5)
        time.sleep(warmup_wait)

        wl_cmd = [
            sys.executable,
            str(PROJECT_DIR / "fragmentation_workload.py"),
            "--hold-seconds", str(hold_seconds),
            "--log-dir", str(log_dir),
        ]
        if mixed:
            wl_cmd.extend([
                "--mixed",
                "--stress-fraction", str(stress_fraction),
                # Use the runner's preflight-bounded size.  Without this,
                # the mixed workload independently selected 40% of
                # MemAvailable for THP on top of its fragmentation mapping.
                # That could exhaust a small WSL/VM and leave every metric n/a.
                "--thp-mib", str(thp_mib),
                "--quiet-seconds", str(quiet_seconds),
                "--cycles", str(cycles),
            ])
        elif stress:
            wl_cmd.extend([
                "--stress", "--stress-fraction", str(stress_fraction),
                "--thp-mib", str(thp_mib),
            ])
        else:
            wl_cmd.extend(["--total-mib", str(total_mib), "--thp-mib", str(thp_mib)])

        wl_res = subprocess.run(wl_cmd, cwd=str(PROJECT_DIR), capture_output=True, text=True, check=False)

        # Wait via os.wait4() to obtain complete child ru_utime + ru_stime
        _, status, rusage = os.wait4(mon_proc.pid, 0)
        mon_rc = os.waitstatus_to_exitcode(status)
        mon_proc.returncode = mon_rc
        controller_cpu_s = round(rusage.ru_utime + rusage.ru_stime, 4)
        if mon_proc.stderr is not None:
            mon_err = mon_proc.stderr.read().strip()
            mon_proc.stderr.close()
    except Exception:
        if mon_proc is not None and mon_proc.poll() is None:
            mon_proc.terminate()
            mon_proc.wait(timeout=10)
        raise
    finally:
        if static_actuator is not None:
            static_actuator.restore()

    kcompactd_after = total_kcompactd_cpu_seconds(kcompactd_pids)
    kcompactd_delta = (
        round(max(0.0, kcompactd_after - kcompactd_before), 4)
        if kcompactd_before is not None and kcompactd_after is not None
        else None
    )
    compaction_cpu_s = (
        round((controller_cpu_s or 0.0) + kcompactd_delta, 4)
        if kcompactd_delta is not None
        else controller_cpu_s
    )

    csv_path = _newest_file(log_dir, "controller_v*_observe_*.csv", before_csv)
    json_path = _newest_file(log_dir, "frag_workload_*.json", before_json)

    workload_error = None
    if wl_res.returncode != 0:
        workload_error = workload_error_summary(wl_res.returncode, wl_res.stderr)
    elif json_path is None:
        workload_error = "Fragmentation workload completed but did not create a frag_workload JSON log."

    return {
        "pair_index": pair_index,
        "trial_type": arm,
        "initial_sysctl": initial_sysctl,
        "monitor_returncode": mon_rc,
        "workload_returncode": wl_res.returncode,
        "monitor_csv": csv_path.name if csv_path else None,
        "workload_json": json_path.name if json_path else None,
        "controller_cpu_seconds": controller_cpu_s,
        "kcompactd_cpu_seconds": kcompactd_delta,
        "compaction_cpu_seconds": compaction_cpu_s,
        "start_high_order_blocks": read_buddyinfo_high_order_blocks(),
        "monitor_summary": analyze_monitor_csv(csv_path) if csv_path else None,
        "workload_summary": analyze_workload_json(json_path) if json_path else None,
        "monitor_stderr": mon_err,
        "workload_stderr": wl_res.stderr.strip() if wl_res.stderr else "",
        "workload_error": workload_error,
    }


def _paired_values_by_block(
    trials_a: dict[int, dict[str, Any]],
    trials_b: dict[int, dict[str, Any]],
    extractor,
) -> tuple[list[float], list[float], int]:
    """Pair trials strictly by pair_index; return (vals_a, vals_b, skipped_count)."""
    vals_a: list[float] = []
    vals_b: list[float] = []
    skipped = 0
    for pidx in sorted(set(trials_a) | set(trials_b)):
        ta = trials_a.get(pidx)
        tb = trials_b.get(pidx)
        va = extractor(ta) if ta else None
        vb = extractor(tb) if tb else None
        if va is None or vb is None:
            skipped += 1
        else:
            vals_a.append(va)
            vals_b.append(vb)
    return vals_a, vals_b, skipped


def summarize_arm_results(trials: list[dict[str, Any]], initial_sysctl: Optional[int]) -> dict[str, Any]:
    """Aggregate per-arm metrics, block-paired Wilcoxon tests, and blocked-adaptive warnings."""
    grouped: dict[str, list[dict[str, Any]]] = {arm: [] for arm in ARMS}
    for t in trials:
        kind = t.get("trial_type")
        if kind in grouped:
            grouped[kind].append(t)

    by_arm: dict[str, Any] = {}
    any_stalls = False
    any_fallbacks = False
    blocked_adaptive_trials = 0
    workload_failures: list[str] = []

    for arm, items in grouped.items():
        latencies = []
        thp_rates = []
        stalls = []
        fallbacks = []
        cpus = []
        mode_changes = []
        writes = []
        for it in items:
            ws = it.get("workload_summary") or {}
            ms = it.get("monitor_summary") or {}
            if it.get("workload_error"):
                workload_failures.append(f"{arm} pair {it.get('pair_index', '?')}: {it['workload_error']}")
            if arm in _ADAPTIVE_ARMS:
                sc = ms.get("sample_count", 0) or 0
                blk = ms.get("blocked_missing_samples", 0) or 0
                if sc > 0 and blk > sc * 0.5:
                    blocked_adaptive_trials += 1
                    it["mostly_blocked"] = True
            if ws.get("thp_allocation_latency_ms") is not None:
                latencies.append(ws["thp_allocation_latency_ms"])
            if ws.get("thp_success_rate") is not None:
                thp_rates.append(ws["thp_success_rate"])
            if ws.get("compact_stall") is not None:
                stalls.append(ws["compact_stall"])
                if ws["compact_stall"] > 0:
                    any_stalls = True
            if ws.get("thp_fault_fallback") is not None:
                fallbacks.append(ws["thp_fault_fallback"])
                if ws["thp_fault_fallback"] > 0:
                    any_fallbacks = True
            if it.get("compaction_cpu_seconds") is not None:
                cpus.append(it["compaction_cpu_seconds"])
            if ms.get("mode_changes") is not None:
                mode_changes.append(ms["mode_changes"])
            if ms.get("kernel_writes") is not None:
                writes.append(ms["kernel_writes"])

        by_arm[arm] = {
            "trial_count": len(items),
            "thp_success_rate": _summarize_numbers(thp_rates),
            "latency_ms": _summarize_numbers(latencies),
            "total_compact_stalls": sum(stalls) if stalls else None,
            "total_thp_fallbacks": sum(fallbacks) if fallbacks else None,
            "compaction_cpu_seconds": _summarize_numbers(cpus),
            "total_mode_changes": sum(mode_changes) if mode_changes else None,
            "total_kernel_writes": sum(writes) if writes else None,
        }

    def_by_pair = {it.get("pair_index", i): it for i, it in enumerate(grouped["static-default"])}

    wilcoxon_results: dict[str, Any] = {}
    for adaptive_arm in ("adaptive", "adaptive-v7"):
        adap_by_pair = {it.get("pair_index", i): it for i, it in enumerate(grouped[adaptive_arm])}
        arm_results: dict[str, Any] = {}
        for metric_name, extractor in (
            ("latency_ms", lambda it: (it.get("workload_summary") or {}).get("thp_allocation_latency_ms")),
            ("thp_success_rate", lambda it: (it.get("workload_summary") or {}).get("thp_success_rate")),
            ("compaction_cpu_seconds", lambda it: it.get("compaction_cpu_seconds")),
        ):
            va, vb, skipped = _paired_values_by_block(adap_by_pair, def_by_pair, extractor)
            if va:
                res = exact_wilcoxon_signed_rank(va, vb)
                res["skipped_pairs"] = skipped
                arm_results[metric_name] = res
            else:
                arm_results[metric_name] = None
        wilcoxon_results[adaptive_arm] = arm_results

    warnings_list: list[str] = []
    if blocked_adaptive_trials > 0:
        warnings_list.append(
            f"WARNING: {blocked_adaptive_trials} adaptive trial(s) had >50% BLOCKED_MISSING_INPUT samples and effectively behaved as static-default."
        )
    if workload_failures:
        warnings_list.append(
            f"WARNING: {len(workload_failures)} workload trial(s) failed or produced no JSON; "
            "THP and latency results from this report are incomplete. "
            + " | ".join(workload_failures[:3])
        )

    # Flatten for backward compat: expose adaptive results at top level too
    adap_wilcoxon = wilcoxon_results.get("adaptive", {})
    by_arm_trials = {
        arm: {it.get("pair_index", i): it for i, it in enumerate(items)}
        for arm, items in grouped.items()
    }
    paired_tests = compute_paired_tests(by_arm_trials)
    return {
        "initial_compaction_proactiveness": initial_sysctl,
        "kernel_release": platform.release(),
        "by_arm": by_arm,
        "blocked_adaptive_trials": blocked_adaptive_trials,
        "warnings": warnings_list,
        "workload_failures": workload_failures,
        "paired_tests": paired_tests,
        "wilcoxon_by_arm": wilcoxon_results,
        "wilcoxon_adaptive_vs_static_default": adap_wilcoxon,
        "wilcoxon_adaptive_vs_static_default_latency": adap_wilcoxon.get("latency_ms"),
        "markdown_table": format_arm_markdown_table(by_arm),
        "any_compaction_stalls_observed": any_stalls,
        "any_thp_fallbacks_observed": any_fallbacks,
        "validated_under_fragmentation": bool(any_stalls or any_fallbacks),
        "note": (
            "Stalls or THP fallbacks observed; inspect paired latency, THP success, CPU, and significance tests."
            if (any_stalls or any_fallbacks)
            else "Zero compact_stall and thp_fault_fallback observed; adaptive benefit under fragmentation remains unvalidated."
        ),
    }


# Keep backward-compatible alias used by existing tests
def summarize_four_arm_results(trials: list[dict[str, Any]], initial_sysctl: Optional[int]) -> dict[str, Any]:
    return summarize_arm_results(trials, initial_sysctl)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=15, help="repetitions per arm (1-50; default 15)")
    parser.add_argument("--interval-seconds", type=float, default=2.0)
    parser.add_argument("--min-change-interval-seconds", type=bounded_change_interval, default=60.0)
    parser.add_argument("--monitor-duration", type=float, default=None, help="defaults to >= 3x min-change-interval-seconds")
    parser.add_argument("--hold-seconds", type=float, default=3.0)
    parser.add_argument("--cooldown-seconds", type=float, default=5.0)
    parser.add_argument("--total-mib", type=int, default=None)
    parser.add_argument("--thp-mib", type=int, default=None)
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--stress", action="store_true", help="Use 4 KiB MADV_DONTNEED stress workload (swap=0 test VM only)")
    mode_group.add_argument("--mixed", action="store_true", help="Use bounded two-phase quiet + fragmentation/THP burst workload (swap=0 test VM only)")
    parser.add_argument("--stress-fraction", type=bounded_stress_fraction, default=None)
    parser.add_argument("--quiet-seconds", type=bounded_quiet_seconds, default=15.0)
    parser.add_argument("--cycles", type=bounded_cycles, default=1)
    parser.add_argument("--low-floor", type=_bounded_low_floor, default=20, help="LOW floor (0..80, default 20) passed to adaptive-v7")
    parser.add_argument("--seed", type=int, default=None, help="Optional RNG seed for randomized arm order")
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    parser.add_argument("--execute", action="store_true", help="actually run the trials (default prints plan only)")
    parser.add_argument("--apply", action="store_true", help="enable sysctl actuation on static-0/80 and adaptive arms")
    parser.add_argument("--allow-read-only-arms", action="store_true", help="allow --execute without --apply (runs 5 identical read-only arms)")
    parser.add_argument(
        "--continue-on-workload-error",
        action="store_true",
        help="continue after a failed workload for diagnosis only; results will be incomplete",
    )
    parser.add_argument("--reset-between-trials", action="store_true", default=True,
                        help="write 1 to /proc/sys/vm/compact_memory between trials and wait for buddyinfo to settle (default: on)")
    parser.add_argument("--no-reset-between-trials", dest="reset_between_trials", action="store_false",
                        help="skip the inter-trial compaction reset")
    parser.add_argument("--drop-caches", action="store_true",
                        help="also write 1 to /proc/sys/vm/drop_caches between trials (page-cache drop; requires root)")
    args = parser.parse_args(argv)

    if args.pairs < 1 or args.pairs > 50:
        print(f"Error: --pairs must be between 1 and 50 (got {args.pairs}).", file=sys.stderr)
        return 2
    if args.pairs < 6:
        print(f"Warning: --pairs {args.pairs} < 6 cannot reach p < 0.05 on a two-sided Wilcoxon signed-rank test.", file=sys.stderr)

    mem_avail = read_mem_available_mib()
    if mem_avail is None:
        print("Cannot read MemAvailable from /proc/meminfo.", file=sys.stderr)
        return 2
    initial_sysctl = read_initial_proactiveness()
    effective_stress_fraction = (
        args.stress_fraction
        if args.stress_fraction is not None
        else (DEFAULT_MIXED_FRACTION if args.mixed else DEFAULT_STRESS_FRACTION)
    )
    total_mib, thp_mib = compute_safe_workload_sizes(
        mem_avail, args.total_mib, args.thp_mib, stress=bool(args.stress or args.mixed)
    )
    if args.monitor_duration is not None:
        monitor_duration = args.monitor_duration
    else:
        monitor_duration = max(35.0, args.min_change_interval_seconds * 3.0)
        if args.mixed:
            monitor_duration = max(
                monitor_duration,
                15.0 + args.cycles * (args.quiet_seconds + args.hold_seconds + 10.0),
            )
    schedule = build_arm_schedule(args.pairs, arms=ARMS, seed=args.seed)

    if args.execute and not args.apply and not args.allow_read_only_arms:
        print(
            "Refusing --execute without --apply (would run 5 identical read-only arms). "
            "Pass --apply with root, or --allow-read-only-arms to override.",
            file=sys.stderr,
        )
        return 2

    if args.apply and not os.access(SYSCTL_PATH, os.W_OK):
        print(
            f"Refusing --apply: {SYSCTL_PATH} is not writable by this process (run with sudo on an isolated test host).",
            file=sys.stderr,
        )
        return 2

    sys_info = collect_system_info()
    plan = {
        "kernel_release": sys_info["kernel"],
        "kernel": sys_info["kernel"],
        "ram_total_mib": sys_info["ram_total_mib"],
        "swap_total_mib": sys_info["swap_total_mib"],
        "thp_enabled": sys_info["thp_enabled"],
        "thp_defrag": sys_info["thp_defrag"],
        "mem_available_mib": mem_avail,
        "initial_compaction_proactiveness": initial_sysctl,
        "workload_mode": "mixed" if args.mixed else ("stress" if args.stress else "standard"),
        "workload_total_mib": total_mib,
        "workload_thp_mib": thp_mib,
        "stress_fraction": effective_stress_fraction if (args.stress or args.mixed) else None,
        "quiet_seconds": args.quiet_seconds if args.mixed else None,
        "cycles": args.cycles if args.mixed else None,
        "low_floor": args.low_floor,
        "min_change_interval_seconds": args.min_change_interval_seconds,
        "monitor_duration_seconds": monitor_duration,
        "equalized_interval_signals": True,
        "reset_between_trials": args.reset_between_trials,
        "drop_caches": args.drop_caches,
        "schedule": schedule,
        "apply_enabled": bool(args.apply),
    }
    if not args.execute:
        print("=== FragTune Five-Arm Paired Trials Plan (dry-run; pass --execute --apply to run) ===")
        print(json.dumps(plan, indent=2))
        return 0

    args.log_dir.mkdir(parents=True, exist_ok=True)
    trials = []
    for idx, (pair_index, arm) in enumerate(schedule, start=1):
        print(f"[{idx}/{len(schedule)}] Running pair {pair_index} {arm} trial...")
        # T2: reset fragmentation state before each trial
        if args.reset_between_trials:
            reset_info = reset_fragmentation_state(
                apply=args.apply,
                drop_caches=args.drop_caches,
            )
            print(
                f"  reset: compact_memory={reset_info['compact_memory_written']}, "
                f"settled={reset_info['settled']} in {reset_info['settle_seconds']:.1f}s, "
                f"start_high_order={reset_info['start_high_order_blocks']}"
            )
        else:
            reset_info = {"start_high_order_blocks": read_buddyinfo_high_order_blocks()}

        trial = run_single_trial(
            arm=arm,
            pair_index=pair_index,
            total_mib=total_mib,
            thp_mib=thp_mib,
            interval_seconds=args.interval_seconds,
            monitor_duration=monitor_duration,
            hold_seconds=args.hold_seconds,
            log_dir=args.log_dir,
            apply=args.apply,
            min_change_interval_seconds=args.min_change_interval_seconds,
            stress=args.stress,
            stress_fraction=effective_stress_fraction,
            mixed=args.mixed,
            quiet_seconds=args.quiet_seconds,
            cycles=args.cycles,
            low_floor=args.low_floor,
            initial_sysctl=initial_sysctl,
        )
        trial["reset_info"] = reset_info
        trial["start_high_order_blocks"] = reset_info.get("start_high_order_blocks")
        trials.append(trial)
        if trial.get("workload_error"):
            print(f"  workload warning: {trial['workload_error']}", file=sys.stderr)
            if not args.continue_on_workload_error:
                print(
                    "Stopping: no paired result is valid until the fragmentation workload succeeds. "
                    "Run src/fragmentation_workload.py directly to inspect the full traceback.",
                    file=sys.stderr,
                )
                return 1
        if idx < len(schedule) and args.cooldown_seconds > 0:
            time.sleep(args.cooldown_seconds)

    comparison = summarize_arm_results(trials, initial_sysctl)
    report = {
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "system_info": sys_info,
        "thp_enabled": sys_info["thp_enabled"],
        "thp_defrag": sys_info["thp_defrag"],
        "kernel": sys_info["kernel"],
        "ram_total_mib": sys_info["ram_total_mib"],
        "swap_total_mib": sys_info["swap_total_mib"],
        "plan": plan,
        "trials": trials,
        "comparison": comparison,
    }
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    out_json = args.log_dir / f"paired_trials_{stamp}_{os.getpid()}.json"
    out_csv = args.log_dir / f"paired_trials_{stamp}_{os.getpid()}.csv"
    with out_json.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(report, indent=2))
    write_arm_csv(comparison["by_arm"], out_csv, paired_tests=comparison.get("paired_tests"))

    print(comparison["markdown_table"])
    for w in comparison["warnings"]:
        print(w)
    for m_name, w_res in comparison["wilcoxon_adaptive_vs_static_default"].items():
        if w_res:
            print(f"Wilcoxon adaptive ({m_name}): {w_res['note']}")
    print("Paired trial JSON saved:", out_json)
    print("Paired trial CSV saved:", out_csv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
