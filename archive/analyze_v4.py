
import csv
from datetime import datetime
from pathlib import Path
from statistics import mean

LOG_DIR = Path.home() / "FragTune" / "logs"
EVENTS_FILE = LOG_DIR / "workload_v3_events.csv"
MONITOR_DIR = LOG_DIR / "windows-host-7dc393099425f870" / "14e3da1ede60df23"

def parse_time(value):
    return datetime.fromisoformat(value)

def load_events():
    with EVENTS_FILE.open(newline="") as f:
        events = list(csv.DictReader(f))
    for event in events:
        event["time"] = parse_time(event["timestamp"])
    return events

def load_monitor_files():
    result = []
    for path in MONITOR_DIR.glob("fragtune_v7_*.csv"):
        with path.open(newline="") as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            row["time"] = parse_time(row["timestamp"])
            row["file"] = path.name
            result.append(row)
    return sorted(result, key=lambda r: r["time"])

def main():
    events = load_events()
    samples = load_monitor_files()

    if not events or not samples:
        print("No workload events or monitor samples found.")
        return

    # Group events into executions using the BASELINE marker.
    runs = []
    current = []
    for event in events:
        if event["phase"] == "BASELINE" and current:
            runs.append(current)
            current = []
        current.append(event)
    if current:
        runs.append(current)

    for run_number, run in enumerate(runs, 1):
        start = run[0]["time"]
        end = run[-1]["time"]
        pid = run[0]["pid"]

        matched = [
            s for s in samples
            if start <= s["time"] <= end
        ]

        print(f"\n===== WORKLOAD RUN {run_number} | PID {pid} =====")
        print("Start:", start.isoformat())
        print("End:  ", end.isoformat())
        print("Matched monitor samples:", len(matched))

        if not matched:
            print("No monitor samples overlap this workload.")
            continue

        # Assign each monitor sample to the latest preceding phase event.
        phase_groups = {}
        for sample in matched:
            preceding = [
                e for e in run if e["time"] <= sample["time"]
            ]
            phase = preceding[-1]["phase"] if preceding else "BEFORE_PHASE"
            phase_groups.setdefault(phase, []).append(sample)

        for phase, group in phase_groups.items():
            frag = [
                float(s["fragmentation_indicator_pct"])
                for s in group if s.get("fragmentation_indicator_pct")
            ]
            pressure = [
                float(s["memory_pressure_pct"])
                for s in group if s.get("memory_pressure_pct")
            ]

            print(f"\nPhase: {phase} (samples={len(group)})")
            if frag:
                print(
                    "  Fragmentation indicator min/avg/max:",
                    min(frag), round(mean(frag), 2), max(frag)
                )
            if pressure:
                print(
                    "  Memory pressure min/avg/max:",
                    min(pressure), round(mean(pressure), 2), max(pressure)
                )

            for key in (
                "compact_success_delta",
                "compact_fail_delta",
                "thp_collapse_alloc_delta",
                "thp_collapse_alloc_failed_delta"
            ):
                values = [
                    int(s[key]) for s in group
                    if s.get(key, "").strip().isdigit()
                ]
                print(f"  {key} total: {sum(values)}")

if __name__ == "__main__":
    main()
