import csv
from datetime import datetime
from pathlib import Path

PRESSURE_LIMIT = 20.0
DROP_LIMIT = 5.0
REQUIRED_HITS = 3
MAX_MATCH_SECONDS = 3.0

EVENTS_FILE = Path("logs/workload_v4_events.csv")

RUNS = [
    ("6221", Path("logs/buddy_monitor_20261015_150302.csv"),
     Path("logs/windows-host-7dc393099425f870/14e3da1ede60df23/fragtune_v7_20261015_150304.csv")),
    ("6428", Path("logs/buddy_monitor_20261015_151358.csv"),
     Path("logs/windows-host-7dc393099425f870/14e3da1ede60df23/fragtune_v7_20261015_151400.csv")),
]

def dt(value):
    return datetime.fromisoformat(value)

def read_events(pid):
    events = []
    with EVENTS_FILE.open(newline="") as f:
        for row in csv.reader(f):
            if len(row) >= 3 and row[1] == pid:
                events.append((dt(row[0]), row[2]))
    return sorted(events)

def get_boundaries(events):
    # Keep the first timestamp for each event name.
    result = {}
    for time, name in events:
        result.setdefault(name, time)
    return result

def phase_at(t, b):
    if not all(k in b for k in
               ("BASELINE", "ALLOCATING", "RELEASING", "COMPLETE")):
        return None
    if t < b["BASELINE"] or t >= b["COMPLETE"]:
        return None
    if t < b["ALLOCATING"]:
        return "BASELINE"
    if t < b["RELEASING"]:
        return "ALLOCATING_AND_HELD"
    return "RELEASING"

def read_buddy(path, boundaries):
    result = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["zone"] != "Normal":
                continue
            t = dt(row["timestamp"])
            phase = phase_at(t, boundaries)
            if phase is None:
                continue
            counts = [int(x) for x in row["order_counts"].split()]
            result.append({
                "time": t,
                "phase": phase,
                "blocks": sum(counts[9:]),
            })
    return result

def read_pressure(path):
    result = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            try:
                t = dt(row["timestamp"])
                pressure = float(row["memory_pressure_pct"])
            except (KeyError, ValueError):
                continue
            if 0 <= pressure <= 100:
                result.append((t, pressure))
    return result

def nearest_pressure(t, pressure_rows):
    if not pressure_rows:
        return None
    nearest = min(
        pressure_rows,
        key=lambda x: abs((x[0] - t).total_seconds())
    )
    if abs((nearest[0] - t).total_seconds()) > MAX_MATCH_SECONDS:
        return None
    return nearest[1]

print("FragTune V2 — strict offline recorded-data evaluation")
print("Read-only. No kernel writes.")
print("Thresholds are experimental and not production-validated.")

for pid, buddy_file, monitor_file in RUNS:
    print(f"\n=== Workload PID {pid} ===")

    if not buddy_file.exists() or not monitor_file.exists():
        print("Required input file missing; skipped.")
        continue

    boundaries = get_boundaries(read_events(pid))
    buddy = read_buddy(buddy_file, boundaries)
    pressure_rows = read_pressure(monitor_file)

    baseline_blocks = [
        x["blocks"] for x in buddy if x["phase"] == "BASELINE"
    ]
    if not baseline_blocks:
        print("No baseline samples; cannot evaluate.")
        continue

    baseline = sum(baseline_blocks) / len(baseline_blocks)
    print(f"Baseline blocks: {baseline:.2f}")

    hits = 0
    maximum = 0
    matched = 0
    qualifying_samples = 0

    for sample in buddy:
        pressure = nearest_pressure(sample["time"], pressure_rows)

        if pressure is None:
            hits = 0
            print(
                f"{sample['time'].strftime('%H:%M:%S')} "
                f"{sample['phase']:<20} "
                "pressure=UNMATCHED; streak reset"
            )
            continue

        matched += 1
        drop = (baseline - sample["blocks"]) / baseline * 100

        qualifies = (
            sample["phase"] == "ALLOCATING_AND_HELD"
            and pressure >= PRESSURE_LIMIT
            and drop >= DROP_LIMIT
        )

        if qualifies:
            hits += 1
            qualifying_samples += 1
            maximum = max(maximum, hits)
        else:
            hits = 0

        print(
            f"{sample['time'].strftime('%H:%M:%S')} "
            f"{sample['phase']:<20} "
            f"blocks={sample['blocks']:>4} "
            f"drop={drop:>6.2f}% "
            f"pressure={pressure:>5.2f}% "
            f"streak={hits}"
        )

    print(f"Matched samples: {matched}/{len(buddy)}")
    print(f"Qualifying samples: {qualifying_samples}")
    print(f"Maximum consecutive qualifying samples: {maximum}")
    print(
        "Trigger result:",
        "MET" if maximum >= REQUIRED_HITS else "NOT MET"
    )

print("\nEvaluation complete. No settings were changed.")
