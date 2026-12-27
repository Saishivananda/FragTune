#!/usr/bin/env python3
"""FragTune V3: read-only, multi-sample memory policy controller."""

import csv
import os
import time
from datetime import datetime, timezone
from pathlib import Path

INTERVAL = 5
BASELINE_SAMPLES = 5
CONFIRM_SAMPLES = 3

# Experimental thresholds; no kernel-write path exists.
PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0

LOG_PATH = Path("logs/controller_v3.csv")


def read_pressure():
    values = {}
    with open("/proc/meminfo", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ("MemTotal:", "MemAvailable:"):
                values[parts[0]] = int(parts[1])

    total = values.get("MemTotal:")
    available = values.get("MemAvailable:")
    if not total or available is None or total <= 0:
        return None

    available = min(max(available, 0), total)
    return (total - available) / total * 100.0


def read_order9_blocks():
    """Count free blocks at buddy orders >= 9 in the first Normal zone."""
    with open("/proc/buddyinfo", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 15 and parts[3] == "Normal":
                counts = [int(x) for x in parts[4:]]
                if len(counts) < 10:
                    return None
                return sum(counts[9:])
    return None


class OfflinePolicy:
    """Pure policy logic, separately testable with synthetic samples."""

    def __init__(self, baseline_samples=BASELINE_SAMPLES,
                 confirm_samples=CONFIRM_SAMPLES,
                 pressure_threshold=PRESSURE_THRESHOLD,
                 block_drop_threshold=BLOCK_DROP_THRESHOLD):
        self.baseline_samples = baseline_samples
        self.confirm_samples = confirm_samples
        self.pressure_threshold = pressure_threshold
        self.block_drop_threshold = block_drop_threshold
        self.baseline_values = []
        self.baseline = None
        self.streak = 0

    def update(self, pressure, blocks):
        # Invalid/missing readings fail safe and break any streak.
        if (pressure is None or blocks is None or
                pressure < 0 or blocks < 0):
            self.streak = 0
            return {
                "state": "INVALID_SAMPLE",
                "baseline": self.baseline,
                "drop_pct": None,
                "streak": 0,
                "confirmed": False,
            }

        # Baseline is the mean of several initial valid block readings.
        if self.baseline is None:
            self.baseline_values.append(float(blocks))
            if len(self.baseline_values) >= self.baseline_samples:
                self.baseline = sum(self.baseline_values) / len(self.baseline_values)
                return {
                    "state": "BASELINE_READY",
                    "baseline": self.baseline,
                    "drop_pct": 0.0,
                    "streak": 0,
                    "confirmed": False,
                }
            return {
                "state": "COLLECTING_BASELINE",
                "baseline": None,
                "drop_pct": None,
                "streak": 0,
                "confirmed": False,
            }

        drop_pct = (
            (self.baseline - blocks) / self.baseline * 100.0
            if self.baseline > 0 else 0.0
        )
        qualifies = (
            pressure >= self.pressure_threshold
            and drop_pct >= self.block_drop_threshold
        )

        if qualifies:
            self.streak += 1
            state = "REVIEW_HIGHER_TARGET"
        else:
            self.streak = 0
            state = "OBSERVE_ONLY"

        return {
            "state": state,
            "baseline": self.baseline,
            "drop_pct": drop_pct,
            "streak": self.streak,
            "confirmed": qualifies and self.streak >= self.confirm_samples,
        }


def main():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    policy = OfflinePolicy()
    current_setting = "unavailable"
    try:
        current_setting = Path(
            "/proc/sys/vm/compaction_proactiveness"
        ).read_text(encoding="utf-8").strip()
    except OSError:
        pass

    print("========== FragTune Controller V3 ==========")
    print("Mode: READ-ONLY / RECOMMENDATION ONLY")
    print(f"Current kernel setting: {current_setting}")
    print(f"Baseline samples required: {BASELINE_SAMPLES}")
    print(f"Log: {LOG_PATH.resolve()}")
    print("No kernel settings will be changed. Ctrl+C stops the controller.")

    fields = [
        "timestamp", "pressure_pct", "order9_blocks", "baseline_blocks",
        "drop_pct", "current_setting", "state", "qualifying_streak",
        "confirmed", "action"
    ]
    new_file = not LOG_PATH.exists() or LOG_PATH.stat().st_size == 0

    try:
        with open(LOG_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            if new_file:
                writer.writeheader()

            while True:
                try:
                    pressure = read_pressure()
                    blocks = read_order9_blocks()
                except (OSError, ValueError):
                    pressure, blocks = None, None

                result = policy.update(pressure, blocks)
                timestamp = datetime.now(timezone.utc).astimezone().isoformat()
                baseline = result["baseline"]
                drop = result["drop_pct"]

                print(
                    f"Pressure={pressure if pressure is not None else 'N/A'}"
                    f" | order>=9 blocks={blocks if blocks is not None else 'N/A'}"
                    f" | baseline={baseline if baseline is not None else 'collecting'}"
                )
                print(
                    f"State={result['state']} | drop={drop if drop is not None else 'N/A'}"
                    f" | qualifying streak={result['streak']}"
                    f" | confirmed={result['confirmed']}"
                )
                print("Action: NO_KERNEL_WRITE\n")

                writer.writerow({
                    "timestamp": timestamp,
                    "pressure_pct": pressure,
                    "order9_blocks": blocks,
                    "baseline_blocks": baseline,
                    "drop_pct": drop,
                    "current_setting": current_setting,
                    "state": result["state"],
                    "qualifying_streak": result["streak"],
                    "confirmed": result["confirmed"],
                    "action": "NO_KERNEL_WRITE",
                })
                f.flush()
                time.sleep(INTERVAL)

    except KeyboardInterrupt:
        print("\nController stopped. No kernel settings were changed.")
        print(f"Log: {LOG_PATH.resolve()}")


if __name__ == "__main__":
    main()
