import csv
from pathlib import Path
from datetime import datetime
from statistics import mean

base = Path.home() / "FragTune"

monitor_file = base / (
    "logs/windows-host-7dc393099425f870/"
    "14e3da1ede60df23/"
    "fragtune_v7_20261015_140507.csv"
)
events_file = base / "logs/workload_v4_events.csv"
output_file = base / "logs/phase_analysis_v5.csv"

TARGET_PID = "5620"

def parse_time(value):
    return datetime.fromisoformat(value)

with monitor_file.open(newline="") as f:
    samples = list(csv.DictReader(f))

with events_file.open(newline="") as f:
    events = [
        row for row in csv.DictReader(f)
        if row["pid"] == TARGET_PID
    ]

if not samples or not events:
    raise SystemExit("ERROR: Missing monitor samples or workload events.")

events.sort(key=lambda row: parse_time(row["timestamp"]))

def phase_at(sample_time):
    phase = "BEFORE_FIRST_EVENT"
    for event in events:
        if parse_time(event["timestamp"]) <= sample_time:
            phase = event["phase"]
        else:
            break
    return phase

grouped = {}
for row in samples:
    timestamp = parse_time(row["timestamp"])
    phase = phase_at(timestamp)
    grouped.setdefault(phase, []).append(row)

fields = [
    "phase", "sample_count",
    "avg_memory_pressure_pct",
    "avg_fragmentation_indicator_pct",
    "min_memory_pressure_pct",
    "max_memory_pressure_pct",
    "min_fragmentation_indicator_pct",
    "max_fragmentation_indicator_pct",
]

report = []
print("===== FragTune Phase Analysis V5 =====")
print("Workload PID:", TARGET_PID)
print("Monitor samples:", len(samples))

for phase, rows in grouped.items():
    pressure = [float(r["memory_pressure_pct"]) for r in rows]
    frag = [float(r["fragmentation_indicator_pct"]) for r in rows]

    result = {
        "phase": phase,
        "sample_count": len(rows),
        "avg_memory_pressure_pct": round(mean(pressure), 2),
        "avg_fragmentation_indicator_pct": round(mean(frag), 2),
        "min_memory_pressure_pct": round(min(pressure), 2),
        "max_memory_pressure_pct": round(max(pressure), 2),
        "min_fragmentation_indicator_pct": round(min(frag), 2),
        "max_fragmentation_indicator_pct": round(max(frag), 2),
    }
    report.append(result)

    print(f"\n{phase} ({len(rows)} samples)")
    print(f"  Average pressure: {result['avg_memory_pressure_pct']}%")
    print(f"  Average preliminary indicator: "
          f"{result['avg_fragmentation_indicator_pct']}%")

with output_file.open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fields)
    writer.writeheader()
    writer.writerows(report)

print("\nReport saved to:", output_file)
print("Note: The indicator is exploratory, not a standard fragmentation percentage.")
