import csv
from datetime import datetime
from pathlib import Path
from collections import defaultdict

EVENTS_FILE = Path("logs/workload_v4_events.csv")

RUNS = [
    {
        "pid": "6221",
        "buddy": Path("logs/buddy_monitor_20261015_150302.csv"),
    },
    {
        "pid": "6428",
        "buddy": Path("logs/buddy_monitor_20261015_151358.csv"),
    },
]

def parse_time(value):
    return datetime.fromisoformat(value)

def load_events(pid):
    events = []
    with EVENTS_FILE.open(newline="") as f:
        for row in csv.reader(f):
            if len(row) >= 3 and row[1] == pid:
                events.append((parse_time(row[0]), row[2]))
    return sorted(events)

def phase_at(timestamp, events):
    boundaries = {}
    for time, name in events:
        boundaries.setdefault(name, time)

    if "BASELINE" not in boundaries or "RELEASING" not in boundaries:
        return None

    baseline_start = boundaries["BASELINE"]
    allocating_start = boundaries.get("ALLOCATING")
    release_start = boundaries["RELEASING"]
    complete = boundaries.get("COMPLETE")

    if timestamp < baseline_start:
        return None
    if allocating_start and timestamp < allocating_start:
        return "BASELINE"
    if allocating_start and timestamp < release_start:
        return "ALLOCATING_AND_HELD"
    if complete and timestamp < complete:
        return "RELEASING"
    return None

def load_samples(path, events):
    grouped = defaultdict(list)

    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["zone"] != "Normal":
                continue

            timestamp = parse_time(row["timestamp"])
            phase = phase_at(timestamp, events)
            if phase is None:
                continue

            counts = [int(x) for x in row["order_counts"].split()]
            # Orders are indexed from zero; order 9 and above are 2 MiB+
            # buddy blocks on a 4 KiB-page system.
            actual_order9_blocks = sum(counts[9:])

            grouped[phase].append({
                "blocks": actual_order9_blocks,
                "free_pages": int(row["total_free_pages"]),
                "timestamp": timestamp,
            })

    return grouped

print("FragTune Controller V2 — Recorded-data analysis")
print("Read-only; no kernel settings will be changed.")
print("Experimental threshold: 5% drop in actual order >=9 blocks.")
print("This analysis does not validate a production policy.")

for run in RUNS:
    print(f"\n===== PID {run['pid']} =====")

    if not run["buddy"].exists():
        print(f"Missing buddy log: {run['buddy']}")
        continue

    events = load_events(run["pid"])
    grouped = load_samples(run["buddy"], events)
    baseline = grouped.get("BASELINE", [])

    if not baseline:
        print("No baseline samples matched; cannot compare this run.")
        continue

    baseline_avg = sum(s["blocks"] for s in baseline) / len(baseline)
    print(f"Baseline: n={len(baseline)}, "
          f"mean actual order>=9 blocks={baseline_avg:.2f}")

    for phase in ("BASELINE", "ALLOCATING_AND_HELD", "RELEASING"):
        samples = grouped.get(phase, [])
        if not samples:
            print(f"{phase}: no matched samples")
            continue

        avg_blocks = sum(s["blocks"] for s in samples) / len(samples)
        avg_pages = sum(s["free_pages"] for s in samples) / len(samples)
        drop_pct = (baseline_avg - avg_blocks) / baseline_avg * 100

        print(
            f"{phase}: n={len(samples)}, "
            f"mean actual order>=9 blocks={avg_blocks:.2f}, "
            f"change from baseline={-drop_pct:+.2f}%, "
            f"mean free pages={avg_pages:.0f}"
        )

        if phase == "ALLOCATING_AND_HELD":
            if drop_pct >= 5:
                print("  Block-count condition: threshold met in phase average.")
            else:
                print("  Block-count condition: 5% drop threshold NOT met.")

print("\nNote: phase averages are descriptive, not proof of sustained")
print("three-sample controller conditions or compaction benefit.")
