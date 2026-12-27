#!/usr/bin/env python3
"""Bounded live V7 monitor (fast-up / slow-down, LOW >= host default); opt-in --apply."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional

from controller_v6_monitor import (
    DEFAULT_LOG_DIR,
    bounded_change_interval,
    bounded_duration,
    bounded_interval,
    run_monitor,
)
from controller_v7 import AdaptivePolicyV7
from proactiveness_actuator import MAX_POLICY_VALUE, ActuationError


def _bounded_low_floor(value: str) -> int:
    num = int(value)
    if not 0 <= num <= MAX_POLICY_VALUE:
        raise argparse.ArgumentTypeError(f"low-floor must be between 0 and {MAX_POLICY_VALUE}")
    return num


def parse_args(argv: Optional[list[str]] = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration-seconds", type=bounded_duration, default=60.0)
    parser.add_argument("--interval-seconds", type=bounded_interval, default=5.0)
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--enable-interval-signals", action="store_true")
    parser.add_argument("--min-change-interval-seconds", type=bounded_change_interval, default=60.0)
    parser.add_argument("--low-floor", type=_bounded_low_floor, default=None,
                        help="optional explicit floor for LOW mode (defaults to host original proactiveness)")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    print("FragTune V7 bounded live monitor (fast-up / slow-down, LOW >= host default)")
    print(f"Duration: {args.duration_seconds:g}s; interval: {args.interval_seconds:g}s")
    if args.apply:
        print("Actuation requested: changes are bounded, rate-limited, and restored on exit.")
    else:
        print("No sysfs or kernel-interface writes will be performed.")
    policy = AdaptivePolicyV7()
    try:
        run_monitor(
            args.duration_seconds,
            args.interval_seconds,
            args.log_dir,
            args.apply,
            args.enable_interval_signals,
            args.min_change_interval_seconds,
            policy=policy,
            log_prefix="controller_v7_observe",
            floor_at_original=True,
            low_floor=args.low_floor,
        )
    except ActuationError as exc:
        print(f"Refusing actuation: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
