import csv
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from statistics import mean

buddy_file = Path("logs/buddy_monitor_20261015_150302.csv")
events_file = Path("logs/workload_v4_events.csv")

events = []
with events_file.open(newline="") as f:
    for row in csv.reader(f):
        if len(row) < 3 or row[1] != "6221":
            continue
        events.append((datetime.fromisoformat(row[0]), row[2]))

events.sort()
groups = defaultdict(list)

with buddy_file.open(newline="") as f:
    for row in csv.DictReader(f):
        timestamp = datetime.fromisoformat(row["timestamp"])
        phase = "PRE_WORKLOAD"

        for event_time, event_phase in events:
            if event_time <= timestamp:
                phase = event_phase
            else:
                break

        groups[(row["zone"], phase)].append(row)

print("===== FragTune Buddy Phase Analysis V1 =====")
print("Samples are assigned using the most recent workload event.")
print("High-order share is exploratory, not a standard fragmentation index.")

for zone in sorted({key[0] for key in groups}):
    print(f"\nZone: {zone}")
    for phase in [
        "PRE_WORKLOAD", "BASELINE", "ALLOCATING",
        "ALLOCATED_AND_HELD", "RELEASING", "RELEASED",
        "COMPLETE"
    ]:
        rows = groups.get((zone, phase), [])
        if not rows:
            continue

        shares = [float(r["high_order_share_pct"]) for r in rows]
        free_pages = [int(r["total_free_pages"]) for r in rows]

        print(
            f"{phase:22} n={len(rows):2} "
            f"high-order share avg={mean(shares):6.2f}% "
            f"range={min(shares):.2f}-{max(shares):.2f}% "
            f"free pages avg={mean(free_pages):,.0f}"
        )
