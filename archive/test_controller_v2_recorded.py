import csv
from datetime import datetime
from pathlib import Path

PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0
REQUIRED_CONSECUTIVE = 3

EVENTS = Path("logs/workload_v4_events.csv")

RUNS = [
    ("6221", Path("logs/buddy_monitor_20261015_150302.csv"),
     Path("logs/windows-host-7dc393099425f870/14e3da1ede60df23/fragtune_v7_20261015_150304.csv")),
    ("6428", Path("logs/buddy_monitor_20261015_151358.csv"),
     Path("logs/windows-host-7dc393099425f870/14e3da1ede60df23/fragtune_v7_20261015_151400.csv")),
]

def timestamp(value):
    return datetime.fromisoformat(value)

def load_events(pid):
    events = []
    with EVENTS.open(newline="") as f:
        for row in csv.reader(f):
            if len(row) >= 3 and row[1] == pid:
                events.append((timestamp(row[0]), row[2]))
    return sorted(events)

def phase_at(t, events):
    boundaries = {name: time for time, name in events}
    start = boundaries.get("BASELINE")
    allocating = boundaries.get("ALLOCATING")
    releasing = boundaries.get("RELEASING")
    complete = boundaries.get("COMPLETE")

    if not start or not allocating or not releasing or not complete:
        return None
    if t < start or t >= complete:
        return None
    if t < allocating:
        return "BASELINE"
    if t < releasing:
        return "ALLOCATING_AND_HELD"
    return "RELEASING"

def load_normal_buddy(path, events):
    rows = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["zone"] != "Normal":
                continue
            t = timestamp(row["timestamp"])
            phase = phase_at(t, events)
            if phase is None:
                continue
            counts = [int(x) for x in row["order_counts"].split()]
            rows.append({
                "time": t,
                "phase": phase,
                "blocks": sum(counts[9:]),
            })
    return rows

def load_pressure(path):
    rows = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            try:
                t = timestamp(row["timestamp"])
                pressure = float(row["memory_pressure_pct"])
            except (KeyError, ValueError):
                continue
            rows.append((t, pressure))
    return rows

print("FragTune V2 recorded trigger test")
print("Read-only analysis; no kernel writes.")
print("Thresholds are experimental, not validated.")

for pid, buddy_path, monitor_path in RUNS:
    print(f"\n=== PID {pid} ===")

    if not buddy_path.exists() or not monitor_path.exists():
        print("Required log missing; skipped.")
        continue

    events = load_events(pid)
    buddy = load_normal_buddy(buddy_path, events)
    pressure = load_pressure(monitor_path)

    baseline = [r["blocks"] for r in buddy if r["phase"] == "BASELINE"]
    if not baseline:
        print("No baseline samples; skipped.")
        continue

    baseline_blocks = sum(baseline) / len(baseline)
    print(f"Baseline order>=9 blocks: {baseline_blocks:.2f}")

    hits = 0
    max_hits = 0
    matched = 0

    for sample in buddy:
        nearest = min(
            pressure,
            key=lambda item: abs((item[0] - sample["time"]).total_seconds()),
            default=None,
        )

        if nearest is None or abs(
            (nearest[0] - sample["time"]).total_seconds()
        ) > 7:
            hits = 0
            continue

        matched += 1
        pressure_pct = nearest[1]
        drop_pct = (
            (baseline_blocks - sample["blocks"]) / baseline_blocks
        ) * 100

        qualifies = (
            sample["phase"] == "ALLOCATING_AND_HELD"
            and pressure_pct >= PRESSURE_THRESHOLD
            and drop_pct >= BLOCK_DROP_THRESHOLD
        )

        if qualifies:
            hits += 1
            max_hits = max(max_hits, hits)
        else:
            hits = 0

        print(
            f"{sample['time'].strftime('%H:%M:%S')} "
            f"{sample['phase']:<20} "
            f"blocks={sample['blocks']:>4} "
            f"drop={drop_pct:>6.2f}% "
            f"pressure={pressure_pct:>5.2f}% "
            f"{'HIT' if qualifies else 'no hit'}"
        )

    print(f"Matched samples: {matched}")
    print(f"Maximum consecutive qualifying samples: {max_hits}")

    if max_hits >= REQUIRED_CONSECUTIVE:
        print("Recorded trigger condition: MET")
    else:
        print("Recorded trigger condition: NOT MET")

print("\nNote: nearest-timestamp matching is approximate.")
print("This is offline evidence, not proof of controller effectiveness.")
