#!/usr/bin/env python3
"""Offline evaluation of FragTune V3 against two recorded experiments."""

import csv
from datetime import datetime
from pathlib import Path
from statistics import mean

LOGS = Path("logs")
BUDDY_FILES = {
    6221: LOGS / "buddy_monitor_20261015_150302.csv",
    6428: LOGS / "buddy_monitor_20261015_151358.csv",
}
MONITOR_DIR = (
    LOGS / "windows-host-7dc393099425f870"
    / "14e3da1ede60df23"
)
MONITOR_FILES = {
    6221: MONITOR_DIR / "fragtune_v7_20261015_150304.csv",
    6428: MONITOR_DIR / "fragtune_v7_20261015_151400.csv",
}
EVENTS_FILE = LOGS / "workload_v4_events.csv"

MAX_MATCH_SECONDS = 3
PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0
CONFIRM_SAMPLES = 3


def parse_time(value):
    return datetime.fromisoformat(value)


def load_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def order9_blocks(order_counts):
    counts = [int(value) for value in order_counts.split()]
    if len(counts) < 10:
        raise ValueError("Not enough buddy orders")
    return sum(counts[9:])


def nearest_pressure(timestamp, pressure_rows):
    candidates = []
    for row in pressure_rows:
        try:
            pressure = float(row["memory_pressure_pct"])
            delta = abs((parse_time(row["timestamp"]) - timestamp).total_seconds())
            if delta <= MAX_MATCH_SECONDS:
                candidates.append((delta, pressure))
        except (ValueError, TypeError, KeyError):
            continue

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def evaluate(pid, buddy_path, monitor_path, events):
    buddy_rows = [
        row for row in load_csv(buddy_path) if row.get("zone") == "Normal"
    ]
    monitor_rows = load_csv(monitor_path)

    own_events = sorted(
        [event for event in events if int(event["pid"]) == pid],
        key=lambda event: parse_time(event["timestamp"]),
    )
    event_times = {
        event["phase"]: parse_time(event["timestamp"])
        for event in own_events
    }

    start = event_times["BASELINE"]
    allocation = event_times["ALLOCATING"]
    release = event_times["RELEASING"]
    end = event_times["COMPLETE"]

    baseline_values = []
    parsed = []

    for row in buddy_rows:
        try:
            timestamp = parse_time(row["timestamp"])
            blocks = order9_blocks(row["order_counts"])
        except (ValueError, KeyError):
            continue
        parsed.append((timestamp, blocks))

        if start <= timestamp < allocation:
            baseline_values.append(blocks)

    if not baseline_values:
        print(f"\nPID {pid}: ERROR — no baseline buddy samples")
        return

    baseline = mean(baseline_values)
    streak = 0
    max_streak = 0
    qualifying = 0
    matched = 0
    evaluated = 0

    print(f"\nPID {pid}")
    print(f"Baseline samples: {len(baseline_values)}")
    print(f"Baseline mean order>=9 blocks: {baseline:.2f}")
    print("Allocation/hold samples:")

    for timestamp, blocks in parsed:
        if not (allocation <= timestamp < release):
            continue

        evaluated += 1
        pressure = nearest_pressure(timestamp, monitor_rows)

        if pressure is None:
            streak = 0
            print(
                f"  {timestamp.isoformat()} blocks={blocks} "
                "pressure=UNMATCHED streak=0"
            )
            continue

        matched += 1
        drop = (
            (baseline - blocks) / baseline * 100.0
            if baseline > 0 else 0.0
        )
        qualifies = (
            pressure >= PRESSURE_THRESHOLD
            and drop >= BLOCK_DROP_THRESHOLD
        )

        if qualifies:
            streak += 1
            qualifying += 1
        else:
            streak = 0

        max_streak = max(max_streak, streak)
        print(
            f"  {timestamp.isoformat()} blocks={blocks} "
            f"pressure={pressure:.2f}% drop={drop:.2f}% "
            f"qualifies={qualifies} streak={streak}"
        )

    print(f"Matched pressure samples: {matched}/{evaluated}")
    print(f"Qualifying samples: {qualifying}")
    print(f"Maximum qualifying streak: {max_streak}")
    print(
        "Recorded trigger: "
        + ("MET" if max_streak >= CONFIRM_SAMPLES else "NOT MET")
    )
    print("Kernel action: NONE — offline evaluation only")


def main():
    events = load_csv(EVENTS_FILE)
    report = [
        "FRAGTUNE V3 RECORDED-DATA EVALUATION",
        "Offline only; no kernel settings or workload processes changed.",
        f"Pressure threshold: {PRESSURE_THRESHOLD:.1f}%",
        f"Block drop threshold: {BLOCK_DROP_THRESHOLD:.1f}%",
        f"Required consecutive samples: {CONFIRM_SAMPLES}",
        f"Maximum pressure match age: {MAX_MATCH_SECONDS} seconds",
    ]
    print("\n".join(report))

    for pid in (6221, 6428):
        evaluate(pid, BUDDY_FILES[pid], MONITOR_FILES[pid], events)


if __name__ == "__main__":
    main()
