#!/usr/bin/env python3
"""Bounded live V6 monitor; kernel writes require explicit --apply opt-in."""

from __future__ import annotations

import argparse
import csv
import os
import signal
import time
from datetime import datetime
from pathlib import Path

from baseline_tracker import HighOrderBaselineTracker
from controller_v6 import AdaptivePolicy
from controller_v7 import AdaptivePolicyV7
from proactiveness_actuator import (
    DEFAULT_PATH,
    ActuationError,
    ProactivenessActuator,
)
from telemetry_adapter import collect_snapshot_with_baseline, to_controller_telemetry


DEFAULT_LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
MAX_DURATION_SECONDS = 3600.0
MAX_INTERVAL_SECONDS = 300.0
MIN_CHANGE_INTERVAL_FLOOR = 5.0
MAX_CHANGE_INTERVAL_CEILING = 3600.0
FIELDS = (
    "timestamp",
    "elapsed_seconds",
    "memory_pressure_pct",
    "low_order_free_pages_pct",
    "high_order_blocks_all_zones",
    "high_order_baseline_blocks",
    "high_order_baseline_state",
    "high_order_change_pct",
    "high_order_loss_pct",
    "thp_demand_score",
    "compaction_cost_score",
    "score",
    "mode",
    "state",
    "reason",
    "transition_streak",
    "action",
    "actuator_mode",
    "actuator_value",
    "actuator_status",
    "kernel_interfaces_written",
    "telemetry_errors",
)


def bounded_duration(value: str) -> float:
    number = float(value)
    if not 1.0 <= number <= MAX_DURATION_SECONDS:
        raise argparse.ArgumentTypeError(
            f"duration must be between 1 and {MAX_DURATION_SECONDS} seconds"
        )
    return number


def bounded_interval(value: str) -> float:
    number = float(value)
    if not 0.1 <= number <= MAX_INTERVAL_SECONDS:
        raise argparse.ArgumentTypeError(
            f"interval must be between 0.1 and {MAX_INTERVAL_SECONDS} seconds"
        )
    return number


def make_record(snapshot, baseline, result, elapsed, actuator_result=None):
    """Build a CSV-safe record and constrain the supported action names."""
    if result.get("action") not in ("NO_KERNEL_WRITE", "APPLY_POLICY_MODE"):
        raise AssertionError("V6 monitor received a non-read-only action")
    applied = actuator_result is not None
    return {
        "timestamp": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "elapsed_seconds": round(elapsed, 3),
        "memory_pressure_pct": snapshot.pressure_pct,
        "low_order_free_pages_pct": snapshot.low_order_share_pct,
        "high_order_blocks_all_zones": snapshot.high_order_blocks,
        "high_order_baseline_blocks": baseline.baseline_blocks,
        "high_order_baseline_state": baseline.state,
        "high_order_change_pct": baseline.change_pct,
        "high_order_loss_pct": snapshot.high_order_loss_pct,
        "thp_demand_score": snapshot.thp_demand_score,
        "compaction_cost_score": snapshot.compaction_cost_score,
        "score": result["score"],
        "mode": result["mode"],
        "state": result["state"],
        "reason": result["reason"],
        "transition_streak": result["transition_streak"],
        "action": result["action"] if not applied else actuator_result["status"],
        "actuator_mode": None if actuator_result is None else actuator_result.get("mode"),
        "actuator_value": None if actuator_result is None else actuator_result.get("value"),
        "actuator_status": "DISABLED" if actuator_result is None else actuator_result["status"],
        "kernel_interfaces_written": bool(applied and actuator_result["status"] == "APPLIED"),
        "telemetry_errors": "; ".join(snapshot.errors),
    }


def bounded_change_interval(value: str) -> float:
    import math
    number = float(value)
    if not math.isfinite(number) or not MIN_CHANGE_INTERVAL_FLOOR <= number <= MAX_CHANGE_INTERVAL_CEILING:
        raise argparse.ArgumentTypeError(
            f"min-change-interval-seconds must be between {MIN_CHANGE_INTERVAL_FLOOR} and {MAX_CHANGE_INTERVAL_CEILING} seconds"
        )
    return number


def run_monitor(
    duration: float,
    interval: float,
    log_dir: Path,
    apply: bool = False,
    enable_interval_signals: bool = False,
    min_change_interval_seconds: float = 60.0,
    *,
    policy=None,
    log_prefix: str = "controller_v6_observe",
    floor_at_original: bool = False,
    low_floor: int | None = None,
) -> Path:
    """Sample bounded live inputs; optionally apply fully valid policy modes."""
    if apply and not os.access(DEFAULT_PATH, os.W_OK):
        raise ActuationError(
            f"{DEFAULT_PATH} is not writable by this process; no monitoring or "
            "kernel change was started"
        )
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    log_path = log_dir / f"{log_prefix}_{stamp}_{os.getpid()}.csv"
    tracker = HighOrderBaselineTracker(window_size=5)
    if policy is None:
        policy = AdaptivePolicy()
    from dataclasses import replace
    from interval_signals import IntervalSignalEstimator
    estimator = IntervalSignalEstimator() if enable_interval_signals else None
    if min_change_interval_seconds < MIN_CHANGE_INTERVAL_FLOOR:
        raise ValueError(f"min_change_interval_seconds must be >= {MIN_CHANGE_INTERVAL_FLOOR}")
    actuator = (
        ProactivenessActuator(
            path=DEFAULT_PATH,
            minimum_change_interval=min_change_interval_seconds,
            low_floor=low_floor,
            floor_at_original=floor_at_original,
        )
        if apply
        else None
    )
    actuator_writes = 0
    if actuator is not None:
        try:
            actuator.start()
        except BaseException:
            if estimator is not None:
                estimator.close()
            raise
        # The MEDIUM policy level preserves the value read at startup.
        policy.mode = "MEDIUM"
    started = time.monotonic()
    deadline = started + duration
    next_sample = started

    prev_sigterm = signal.getsignal(signal.SIGTERM)
    def _handle_sigterm(_signum, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        with log_path.open("x", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            handle.flush()
            while time.monotonic() < deadline:
                snapshot, baseline = collect_snapshot_with_baseline(tracker)
                if estimator is not None:
                    thp_s, cost_s = estimator.sample()
                    snapshot = replace(snapshot, thp_demand_score=thp_s, compaction_cost_score=cost_s)
                telemetry_sample = to_controller_telemetry(snapshot)
                if isinstance(policy, AdaptivePolicyV7):
                    result = policy.update(
                        telemetry_sample,
                        compact_stall_rate=getattr(estimator, "last_compact_stall_rate", None) if estimator is not None else None,
                        thp_fallback_rate=getattr(estimator, "last_thp_fallback_rate", None) if estimator is not None else None,
                    )
                else:
                    result = policy.update(telemetry_sample)
                actuator_result = None
                if actuator is not None:
                    if result["score"] is None:
                        actuator_result = {
                            "status": "BLOCKED_MISSING_INPUT",
                            "mode": result["mode"],
                            "value": actuator.current_value,
                        }
                    elif result["transition_streak"] > 0:
                        actuator_result = {
                            "status": "WAITING_FOR_DWELL",
                            "mode": result["mode"],
                            "value": actuator.current_value,
                        }
                    else:
                        actuator_result = actuator.apply_mode(result["mode"])
                        if actuator_result["status"] == "APPLIED":
                            actuator_writes += 1
                    result["action"] = "APPLY_POLICY_MODE"
                record = make_record(
                    snapshot, baseline, result, time.monotonic() - started,
                    actuator_result,
                )
                writer.writerow(record)
                handle.flush()
                print(
                    f"t={record['elapsed_seconds']:.2f}s "
                    f"pressure={record['memory_pressure_pct']}% "
                    f"order9+={record['high_order_blocks_all_zones']} "
                    f"baseline={record['high_order_baseline_state']} "
                    f"score={record['score']} mode={record['mode']} "
                    f"state={record['state']} action={record['action']}"
                )
                next_sample += interval
                remaining = min(next_sample, deadline) - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        if estimator is not None:
            estimator.close()
        if actuator is not None:
            restored = actuator.restore()
            print("Actuator shutdown:", restored)

    print("Kernel interface writes performed:", actuator_writes)
    print("CSV saved:", log_path)
    return log_path


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--duration-seconds", type=bounded_duration, default=60.0,
        help="bounded monitor duration (1 to 3600 seconds; default 60)",
    )
    parser.add_argument(
        "--interval-seconds", type=bounded_interval, default=5.0,
        help="sampling interval (0.1 to 300 seconds; default 5)",
    )
    parser.add_argument(
        "--log-dir", type=Path, default=DEFAULT_LOG_DIR,
        help="directory for a new exclusive CSV log",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help=("opt in to bounded compaction_proactiveness changes; "
              "requires root and valid inputs, restores the startup setting on exit"),
    )
    parser.add_argument(
        "--enable-interval-signals", action="store_true",
        help="opt in to interval vmstat THP-demand and tracefs compaction-cost scoring",
    )
    parser.add_argument(
        "--min-change-interval-seconds", type=bounded_change_interval, default=60.0,
        help="minimum seconds between sysctl writes (5 to 3600; default 60)",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    print("FragTune V6 bounded live monitor")
    print(f"Duration: {args.duration_seconds:g}s; interval: {args.interval_seconds:g}s")
    if args.apply:
        print("Actuation requested: changes are bounded, rate-limited, and restored on exit.")
        print("Each non-zero sysctl write may trigger immediate system-wide compaction.")
    else:
        print("No sysfs or kernel-interface writes will be performed.")
    try:
        run_monitor(args.duration_seconds, args.interval_seconds, args.log_dir, args.apply, args.enable_interval_signals, args.min_change_interval_seconds)
    except ActuationError as exc:
        print(f"Refusing actuation: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
