#!/usr/bin/env python3
"""Read-only audit of global THP outcomes and compaction activity counters.

This tool reports observed counter rates only. It never converts them into
FragTune's THP-demand or compaction-cost score inputs.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional


VMSTAT = Path("/proc/vmstat")
DEFAULT_LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
MAX_DURATION_SECONDS = 3600.0
MAX_INTERVAL_SECONDS = 300.0

THP_COUNTERS = (
    "pgfault",
    "thp_fault_alloc",
    "thp_fault_fallback",
    "thp_fault_fallback_charge",
    "thp_collapse_alloc",
    "thp_collapse_alloc_failed",
)
COMPACTION_COUNTERS = (
    "compact_stall",
    "compact_success",
    "compact_fail",
    "compact_migrate_scanned",
    "compact_free_scanned",
    "compact_isolated",
    "compact_daemon_wake",
    "compact_daemon_migrate_scanned",
    "compact_daemon_free_scanned",
)
TRACKED_COUNTERS = THP_COUNTERS + COMPACTION_COUNTERS


def parse_vmstat(text: Optional[str]) -> dict[str, Optional[int]]:
    """Parse the counters of interest; malformed or absent values stay missing."""
    if not isinstance(text, str):
        return {name: None for name in TRACKED_COUNTERS}
    found: dict[str, Optional[int]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2 or parts[0] not in TRACKED_COUNTERS:
            continue
        try:
            value = int(parts[1])
        except ValueError:
            found[parts[0]] = None
            continue
        found[parts[0]] = value if value >= 0 else None
    return {name: found.get(name) for name in TRACKED_COUNTERS}


def _valid_counter(value: Any) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 0
    )


def analyze_interval(
    before: dict[str, Any],
    after: dict[str, Any],
    duration_seconds: float,
) -> dict[str, Any]:
    """Calculate valid counter deltas and descriptive interval rates."""
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not math.isfinite(duration_seconds)
        or duration_seconds <= 0
    ):
        raise ValueError("duration_seconds must be finite and positive")

    deltas: dict[str, Optional[int]] = {}
    unavailable = {}
    for name in TRACKED_COUNTERS:
        old = before.get(name)
        new = after.get(name)
        if not _valid_counter(old) or not _valid_counter(new):
            deltas[name] = None
            unavailable[name] = "missing or invalid counter"
        elif new < old:
            deltas[name] = None
            unavailable[name] = "counter decreased (reset or wrap)"
        else:
            deltas[name] = new - old

    alloc = deltas["thp_fault_alloc"]
    fallback = deltas["thp_fault_fallback"]
    fallback_charge = deltas["thp_fault_fallback_charge"]
    fault_outcomes = (
        alloc + fallback
        if alloc is not None and fallback is not None
        else None
    )
    fallback_rate = (
        round(fallback / fault_outcomes * 100.0, 2)
        if fallback is not None and fault_outcomes is not None
        and fault_outcomes > 0
        else None
    )
    charge_share = (
        round(fallback_charge / fallback * 100.0, 2)
        if fallback_charge is not None and fallback is not None
        and fallback > 0 and fallback_charge <= fallback
        else None
    )

    collapse_success = deltas["thp_collapse_alloc"]
    collapse_failed = deltas["thp_collapse_alloc_failed"]
    collapse_attempt_outcomes = (
        collapse_success + collapse_failed
        if collapse_success is not None and collapse_failed is not None
        else None
    )
    collapse_failure_rate = (
        round(collapse_failed / collapse_attempt_outcomes * 100.0, 2)
        if collapse_failed is not None and collapse_attempt_outcomes is not None
        and collapse_attempt_outcomes > 0
        else None
    )

    per_second = {
        name: (
            round(value / duration_seconds, 4)
            if value is not None else None
        )
        for name, value in deltas.items()
    }
    return {
        "duration_seconds": round(float(duration_seconds), 3),
        "counter_deltas": deltas,
        "counter_counts_per_second": per_second,
        "thp_fault_outcomes": {
            "successful_allocations": alloc,
            "fallbacks": fallback,
            "fallback_charge_subset": fallback_charge,
            "outcomes": fault_outcomes,
            "fallback_rate_pct": fallback_rate,
            "charge_fallback_share_pct": charge_share,
        },
        "khugepaged_collapse_allocation_outcomes": {
            "successful_allocations": collapse_success,
            "failed_allocations": collapse_failed,
            "outcomes": collapse_attempt_outcomes,
            "failure_rate_pct": collapse_failure_rate,
        },
        "global_compaction_activity": {
            "stall_events_per_second": per_second["compact_stall"],
            "success_events_per_second": per_second["compact_success"],
            "failed_events_per_second": per_second["compact_fail"],
            "migrate_scanned_counter_per_second": per_second[
                "compact_migrate_scanned"
            ],
            "free_scanned_counter_per_second": per_second[
                "compact_free_scanned"
            ],
            "isolated_counter_per_second": per_second["compact_isolated"],
            "daemon_wake_events_per_second": per_second["compact_daemon_wake"],
        },
        "controller_inputs": {
            "thp_demand_score": None,
            "compaction_cost_score": None,
        },
        "unavailable_counters": unavailable,
        "limitations": [
            "Counters are system-wide and not attributable to a process.",
            "THP fault counters cover PMD-sized events on this kernel; they do not measure all THP sizes.",
            "Fallback percentage is an outcome ratio, not demand volume or a THP-demand score.",
            "Compaction event and scan rates are activity proxies, not elapsed cost or latency.",
            "The charge-fallback counter is a subset of fallback and is not added to the denominator.",
        ],
    }


def read_vmstat(path: Path = VMSTAT) -> dict[str, Optional[int]]:
    try:
        return parse_vmstat(path.read_text(encoding="utf-8"))
    except OSError:
        return parse_vmstat(None)


def collect_audit(
    duration_seconds: float,
    interval_seconds: float,
    read_counters=read_vmstat,
    sleep=time.sleep,
    monotonic=time.monotonic,
) -> dict[str, Any]:
    """Collect timed, read-only samples and adjacent counter-delta reports."""
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not math.isfinite(duration_seconds)
        or not 1.0 <= duration_seconds <= MAX_DURATION_SECONDS
    ):
        raise ValueError("duration_seconds is outside the supported bounds")
    if (
        isinstance(interval_seconds, bool)
        or not isinstance(interval_seconds, (int, float))
        or not math.isfinite(interval_seconds)
        or not 0.1 <= interval_seconds <= MAX_INTERVAL_SECONDS
    ):
        raise ValueError("interval_seconds is outside the supported bounds")
    started = monotonic()
    deadline = started + duration_seconds
    samples = []
    while True:
        captured = monotonic()
        samples.append({
            "timestamp": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "elapsed_seconds": round(captured - started, 3),
            "counters": read_counters(),
        })
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        sleep(min(interval_seconds, remaining))

    intervals = []
    for previous, current in zip(samples, samples[1:]):
        intervals.append(analyze_interval(
            previous["counters"],
            current["counters"],
            current["elapsed_seconds"] - previous["elapsed_seconds"],
        ))
    return {
        "probe": "fragtune global THP and compaction counter audit",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "kernel_interfaces_written": False,
        "configuration": {
            "duration_seconds": duration_seconds,
            "interval_seconds": interval_seconds,
            "counter_source": str(VMSTAT),
        },
        "samples": samples,
        "intervals": intervals,
        "controller_scores": {
            "thp_demand_score": None,
            "compaction_cost_score": None,
        },
        "interpretation": (
            "Read-only global counter observations. Diagnostic outcome and "
            "activity rates do not supply controller score inputs."
        ),
    }


def bounded_duration(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("duration must be numeric") from exc
    if not math.isfinite(number) or not 1.0 <= number <= MAX_DURATION_SECONDS:
        raise argparse.ArgumentTypeError(
            f"duration must be between 1 and {MAX_DURATION_SECONDS} seconds"
        )
    return number


def bounded_interval(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("interval must be numeric") from exc
    if not math.isfinite(number) or not 0.1 <= number <= MAX_INTERVAL_SECONDS:
        raise argparse.ArgumentTypeError(
            f"interval must be between 0.1 and {MAX_INTERVAL_SECONDS} seconds"
        )
    return number


def write_result(log_dir: Path, report: dict[str, Any]) -> Path:
    """Create a uniquely named JSON file without replacing prior evidence."""
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    for sequence in range(1000):
        suffix = "" if sequence == 0 else f"_{sequence}"
        path = log_dir / f"signal_audit_{stamp}_{os.getpid()}{suffix}.json"
        try:
            with path.open("x", encoding="utf-8") as handle:
                json.dump(report, handle, indent=2, sort_keys=True)
                handle.write("\n")
            return path
        except FileExistsError:
            continue
    raise RuntimeError("could not reserve a unique signal-audit filename")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--duration-seconds", type=bounded_duration, default=30.0,
        help="audit duration from 1 to 3600 seconds (default 30)",
    )
    parser.add_argument(
        "--interval-seconds", type=bounded_interval, default=5.0,
        help="counter sample interval from 0.1 to 300 seconds (default 5)",
    )
    parser.add_argument(
        "--log-dir", type=Path, default=DEFAULT_LOG_DIR,
        help="directory for a new exclusive JSON result",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    print("FragTune THP/compaction signal audit (read-only)")
    print("Counters: /proc/vmstat; no kernel interfaces will be written.")
    report = collect_audit(args.duration_seconds, args.interval_seconds)
    for index, interval in enumerate(report["intervals"], start=1):
        outcomes = interval["thp_fault_outcomes"]
        activity = interval["global_compaction_activity"]
        print(
            f"interval {index}: duration={interval['duration_seconds']}s "
            f"THP outcomes={outcomes['outcomes']} "
            f"fallback_rate={outcomes['fallback_rate_pct']}% "
            f"compact stalls/s={activity['stall_events_per_second']} "
            f"success/s={activity['success_events_per_second']} "
            f"scan counters/s="
            f"{activity['migrate_scanned_counter_per_second']}/"
            f"{activity['free_scanned_counter_per_second']}"
        )
    path = write_result(args.log_dir, report)
    print("THP demand score: unavailable")
    print("Compaction cost score: unavailable")
    print("Kernel interfaces written: false")
    print("JSON saved:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
