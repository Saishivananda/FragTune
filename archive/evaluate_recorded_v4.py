#!/usr/bin/env python3
"""Offline evaluation of V4 baseline requirements against recorded runs."""

import csv
from datetime import datetime
from pathlib import Path
from statistics import mean

LOGS = Path("logs")
RUNS = {
    6221: {
        "buddy": LOGS / "buddy_monitor_20261015_150302.csv",
        "monitor": LOGS / "windows-host-7dc393099425f870"
        / "14e3da1ede60df23/fragtune_v7_20261015_150304.csv",
    },
    6428: {
        "buddy": LOGS / "buddy_monitor_20261015_151358.csv",
        "monitor": LOGS / "windows-host-7dc393099425f870"
        / "14e3da1ede60df23/fragtune_v7_20261015_151400.csv",
    },
}
EVENTS = LOGS / "workload_v4_events.csv"

REQUIRED_BASELINE_SAMPLES = 5
MAX_BASELINE_RANGE_PCT = 2.0
MAX_MATCH_SECONDS = 3
PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0
CONFIRM_SAMPLES = 3


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def timestamp(value):
    return datetime.fromisoformat(value)


def order9_blocks(order_counts):
    counts = [int(value) for value in order_counts.split()]
    if len(counts) < 10:
        raise ValueError("Insufficient buddy order counts")
    return sum(counts[9:])


def nearest_pressure(ts, rows):
    matches = []
    for row in rows:
        try:
            pressure = float(row["memory_pressure_pct"])
            difference = abs((timestamp(row["timestamp"]) - ts).total_seconds())
            if difference <= MAX_MATCH_SECONDS:
                matches.append((difference, pressure))
        except (ValueError, TypeError, KeyError):
            continue

    if not matches:
        return None
    matches.sort(key=lambda item: item[0])
    return matches[0][1]


def evaluate(pid, paths, events):
    own_events = [
        row for row in events
        if int(row["pid"]) == pid
    ]
    phase_times = {
        row["phase"]: timestamp(row["timestamp"])
        for row in own_events
    }

    baseline_start = phase_times["BASELINE"]
    allocation_start = phase_times["ALLOCATING"]
    release_start = phase_times["RELEASING"]

    buddy_rows = [
        row for row in read_csv(paths["buddy"])
        if row.get("zone") == "Normal"
    ]
    monitor_rows = read_csv(paths["monitor"])

    samples = []
    for row in buddy_rows:
        try:
            ts = timestamp(row["timestamp"])
            blocks = order9_blocks(row["order_counts"])
        except (ValueError, KeyError):
            continue
        samples.append((ts, blocks))

    baseline_values = [
        blocks for ts, blocks in samples
        if baseline_start <= ts < allocation_start
    ]

    print(f"\n=== Run PID {pid} ===")
    print(f"Baseline samples in workload baseline phase: {len(baseline_values)}")
    print(f"V4 baseline samples required: {REQUIRED_BASELINE_SAMPLES}")

    if baseline_values:
        avg = mean(baseline_values)
        variation = (
            (max(baseline_values) - min(baseline_values)) / avg * 100
            if avg > 0 else float("inf")
        )
        print(f"Available-sample mean: {avg:.2f} blocks")
        print(f"Available-sample range: {min(baseline_values)}–"
              f"{max(baseline_values)} blocks")
        print(f"Range relative to mean: {variation:.2f}%")
    else:
        variation = None
        print("No valid baseline samples found.")

    if (
        len(baseline_values) < REQUIRED_BASELINE_SAMPLES
        or variation is None
        or variation > MAX_BASELINE_RANGE_PCT
        or mean(baseline_values) <= 0
    ):
        print("V4 baseline result: NOT ESTABLISHED")
        print("Reason: insufficient samples or baseline outside stability limit.")
        print("Policy trigger result: NOT EVALUABLE without an accepted baseline.")
        print("Kernel action: NONE")
        return

    baseline = mean(baseline_values)
    streak = 0
    max_streak = 0
    matched = 0
    evaluated = 0
    qualifying_count = 0

    print(f"Accepted baseline: {baseline:.2f} blocks")
    print("Allocation/hold samples:")

    for ts, blocks in samples:
        if not (allocation_start <= ts < release_start):
            continue

        evaluated += 1
        pressure = nearest_pressure(ts, monitor_rows)
        if pressure is None:
            streak = 0
            print(f"  {ts.isoformat()} pressure=UNMATCHED; streak reset")
            continue

        matched += 1
        drop = (baseline - blocks) / baseline * 100.0
        qualifies = (
            pressure >= PRESSURE_THRESHOLD
            and drop >= BLOCK_DROP_THRESHOLD
        )

        if qualifies:
            streak += 1
            qualifying_count += 1
        else:
            streak = 0

        max_streak = max(max_streak, streak)
        print(
            f"  blocks={blocks} pressure={pressure:.2f}% "
            f"drop={drop:.2f}% qualifies={qualifies} streak={streak}"
        )

    print(f"Matched pressure samples: {matched}/{evaluated}")
    print(f"Qualifying samples: {qualifying_count}")
    print(f"Maximum qualifying streak: {max_streak}")
    print(
        "Policy trigger: "
        + ("MET" if max_streak >= CONFIRM_SAMPLES else "NOT MET")
    )
    print("Kernel action: NONE")


def main():
    events = read_csv(EVENTS)
    print("FRAGTUNE V4 OFFLINE RECORDED-DATA EVALUATION")
    print("No live controller, workload, or kernel setting is changed.")
    print(f"Baseline rule: {REQUIRED_BASELINE_SAMPLES} samples, "
          f"maximum range {MAX_BASELINE_RANGE_PCT:.1f}%")
    print(f"Pressure match tolerance: {MAX_MATCH_SECONDS} seconds")

    for pid, paths in RUNS.items():
        evaluate(pid, paths, events)


if __name__ == "__main__":
    main()
