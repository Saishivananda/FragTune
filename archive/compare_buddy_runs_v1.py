import csv
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from statistics import mean

RUNS = [
    {
        "name": "Run 1",
        "buddy": Path("logs/buddy_monitor_20261015_150302.csv"),
        "pid": "6221",
    },
    {
        "name": "Run 2",
        "buddy": Path("logs/buddy_monitor_20261015_151358.csv"),
        "pid": "6428",
    },
]

EVENTS_FILE = Path("logs/workload_v4_events.csv")
TARGET_ORDER = 9

def load_events(pid):
    events = []
    with EVENTS_FILE.open(newline="") as f:
        for row in csv.reader(f):
            if len(row) >= 3 and row[1] == pid:
                events.append((datetime.fromisoformat(row[0]), row[2]))
    return sorted(events)

def assign_phase(timestamp, events):
    phase = "PRE_WORKLOAD"
    for event_time, event_phase in events:
        if event_time <= timestamp:
            phase = event_phase
        else:
            break
    return phase

def summarize(run):
    events = load_events(run["pid"])
    groups = defaultdict(list)

    with run["buddy"].open(newline="") as f:
        for row in csv.DictReader(f):
            timestamp = datetime.fromisoformat(row["timestamp"])
            phase = assign_phase(timestamp, events)
            counts = [int(x) for x in row["order_counts"].split()]

            # Actual free blocks at order 9 or above.
            actual_blocks = sum(counts[TARGET_ORDER:])

            # Theoretical order-9 equivalents from order 9 and above.
            equivalent_blocks = sum(
                count * (2 ** (order - TARGET_ORDER))
                for order, count in enumerate(counts)
                if order >= TARGET_ORDER
            )

            groups[(row["zone"], phase)].append({
                "pages": int(row["total_free_pages"]),
                "share": float(row["high_order_share_pct"]),
                "actual": actual_blocks,
                "equivalent": equivalent_blocks,
            })

    return groups

print("===== FragTune Buddy Run Comparison V1 =====")
print("Target order: 9 (2 MiB)")
print("Actual blocks and theoretical equivalents are distinct metrics.")

all_results = {}
for run in RUNS:
    if not run["buddy"].exists():
        raise SystemExit(f"Missing file: {run['buddy']}")
    all_results[run["name"]] = summarize(run)

    print(f"\n--- {run['name']} | PID {run['pid']} ---")
    for phase in ["BASELINE", "ALLOCATING", "ALLOCATED_AND_HELD",
                  "RELEASING", "RELEASED"]:
        rows = all_results[run["name"]].get(("Normal", phase), [])
        if not rows:
            continue
        print(
            f"{phase:22} n={len(rows)} "
            f"free pages={mean(r['pages'] for r in rows):,.0f} "
            f"actual order>=9 blocks={mean(r['actual'] for r in rows):.2f} "
            f"equivalent blocks={mean(r['equivalent'] for r in rows):.2f} "
            f"high-order share={mean(r['share'] for r in rows):.2f}%"
        )

    normal = all_results[run["name"]]
    baseline = normal.get(("Normal", "BASELINE"), [])
    held = normal.get(("Normal", "ALLOCATED_AND_HELD"), [])
    released = normal.get(("Normal", "RELEASED"), [])

    if baseline and held:
        base = mean(r["equivalent"] for r in baseline)
        hold = mean(r["equivalent"] for r in held)
        print(f"Equivalent-block change at hold: {hold - base:+.2f} "
              f"({(hold - base) / base * 100:+.2f}%)")

        if released:
            release = mean(r["equivalent"] for r in released)
            print(f"Release vs baseline: {release - base:+.2f} "
                  f"({(release - base) / base * 100:+.2f}%)")

print("\nReport complete. Existing experiment files were not modified.")
