#!/usr/bin/env python3
"""FragTune V4: stable-baseline, read-only controller."""

import csv
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

INTERVAL = 5
BASELINE_SAMPLES = 5
BASELINE_MAX_RANGE_PCT = 2.0
CONFIRM_SAMPLES = 3
PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0

LOG_PATH = Path("logs/controller_v4.csv")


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
    with open("/proc/buddyinfo", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 15 and parts[3] == "Normal":
                counts = [int(x) for x in parts[4:]]
                if len(counts) < 10:
                    return None
                return sum(counts[9:])
    return None


class StableBaselinePolicy:
    def __init__(self):
        self.samples = []
        self.baseline = None
        self.streak = 0

    def update(self, pressure, blocks):
        if (
            pressure is None or blocks is None
            or pressure < 0 or blocks < 0
        ):
            self.samples.clear()
            self.streak = 0
            return self.result("INVALID_SAMPLE")

        if self.baseline is None:
            self.samples.append(float(blocks))

            if len(self.samples) < BASELINE_SAMPLES:
                return self.result("COLLECTING_BASELINE")

            candidate = mean(self.samples)
            variation = (
                (max(self.samples) - min(self.samples)) / candidate * 100.0
                if candidate > 0 else float("inf")
            )

            if candidate <= 0 or variation > BASELINE_MAX_RANGE_PCT:
                self.samples.clear()
                return self.result("BASELINE_UNSTABLE")

            self.baseline = candidate
            self.samples.clear()
            return self.result("BASELINE_READY", drop=0.0)

        drop = (
            (self.baseline - blocks) / self.baseline * 100.0
            if self.baseline > 0 else 0.0
        )
        qualifies = (
            pressure >= PRESSURE_THRESHOLD
            and drop >= BLOCK_DROP_THRESHOLD
        )

        if qualifies:
            self.streak += 1
            state = "REVIEW_HIGHER_TARGET"
        else:
            self.streak = 0
            state = "OBSERVE_ONLY"

        return self.result(state, drop=drop)

    def result(self, state, drop=None):
        qualifies = state == "REVIEW_HIGHER_TARGET"
        return {
            "state": state,
            "baseline": self.baseline,
            "drop_pct": drop,
            "streak": self.streak,
            "confirmed": qualifies and self.streak >= CONFIRM_SAMPLES,
        }


def main():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    policy = StableBaselinePolicy()

    try:
        setting = Path(
            "/proc/sys/vm/compaction_proactiveness"
        ).read_text(encoding="utf-8").strip()
    except OSError:
        setting = "unavailable"

    print("========== FragTune Controller V4 ==========")
    print("Mode: READ-ONLY / RECOMMENDATION ONLY")
    print(f"Current kernel setting: {setting}")
    print(f"Baseline: {BASELINE_SAMPLES} samples, max range "
          f"{BASELINE_MAX_RANGE_PCT:.1f}%")
    print("No kernel settings will be changed. Ctrl+C stops the controller.")
    print(f"Log: {LOG_PATH.resolve()}")

    fields = [
        "timestamp", "pressure_pct", "order9_blocks", "baseline_blocks",
        "drop_pct", "current_setting", "state", "qualifying_streak",
        "confirmed", "action"
    ]
    new_file = not LOG_PATH.exists() or LOG_PATH.stat().st_size == 0

    try:
        with LOG_PATH.open("a", newline="", encoding="utf-8") as f:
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

                print(
                    f"Pressure={pressure if pressure is not None else 'N/A'}"
                    f" | blocks={blocks if blocks is not None else 'N/A'}"
                    f" | baseline={result['baseline'] if result['baseline'] is not None else 'collecting'}"
                )
                print(
                    f"State={result['state']}"
                    f" | drop={result['drop_pct'] if result['drop_pct'] is not None else 'N/A'}"
                    f" | qualifying streak={result['streak']}"
                    f" | confirmed={result['confirmed']}"
                )
                print("Action: NO_KERNEL_WRITE\n")

                writer.writerow({
                    "timestamp": timestamp,
                    "pressure_pct": pressure,
                    "order9_blocks": blocks,
                    "baseline_blocks": result["baseline"],
                    "drop_pct": result["drop_pct"],
                    "current_setting": setting,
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
