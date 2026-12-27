import csv
from pathlib import Path
from datetime import datetime
from statistics import mean

base = Path.home() / "FragTune"
log_dir = base / "logs/windows-host-7dc393099425f870/14e3da1ede60df23"
events_file = base / "logs/workload_v4_events.csv"

runs = [
    ("Run 1", "fragtune_v7_20261015_140507.csv", "5620"),
    ("Run 2", "fragtune_v7_20261015_141036.csv", "5754"),
]

with events_file.open(newline="") as f:
    all_events = list(csv.DictReader(f))

def parse_time(value):
    return datetime.fromisoformat(value)

def phase_at(timestamp, events):
    phase = "BEFORE_FIRST_EVENT"
    for event in events:
        if parse_time(event["timestamp"]) <= timestamp:
            phase = event["phase"]
        else:
            break
    return phase

print("===== FragTune Baseline Comparison =====")

for label, filename, pid in runs:
    path = log_dir / filename
    events = sorted(
        [e for e in all_events if e["pid"] == pid],
        key=lambda e: parse_time(e["timestamp"])
    )

    with path.open(newline="") as f:
        samples = list(csv.DictReader(f))

    groups = {}
    for row in samples:
        phase = phase_at(parse_time(row["timestamp"]), events)
        groups.setdefault(phase, []).append(row)

    print(f"\n{label}: {filename} | PID {pid} | {len(samples)} samples")

    for phase in ("BASELINE", "ALLOCATED_AND_HELD", "RELEASED"):
        rows = groups.get(phase, [])
        if not rows:
            print(f"  {phase}: no samples")
            continue

        pressure = [float(r["memory_pressure_pct"]) for r in rows]
        indicator = [
            float(r["fragmentation_indicator_pct"]) for r in rows
        ]

        print(
            f"  {phase}: n={len(rows)}, "
            f"pressure_avg={mean(pressure):.2f}%, "
            f"indicator_avg={mean(indicator):.2f}%"
        )

print("\nInterpretation: exploratory baseline comparison only.")
print("The indicator is not a standard fragmentation percentage.")
