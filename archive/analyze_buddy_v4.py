import csv
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from statistics import mean

buddy_file = Path("logs/buddy_monitor_20261015_151358.csv")
events_file = Path("logs/workload_v4_events.csv")
TARGET_ORDER = 9

events = []
with events_file.open(newline="") as f:
    for row in csv.reader(f):
        if len(row) >= 3 and row[1] == "6428":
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

        counts = [int(x) for x in row["order_counts"].split()]
        equivalent = sum(
            n * (2 ** (order - TARGET_ORDER))
            for order, n in enumerate(counts)
            if order >= TARGET_ORDER
        )

        groups[(row["zone"], phase)].append({
            "equivalent": equivalent,
            "pages": int(row["total_free_pages"]),
            "share": float(row["high_order_share_pct"])
        })

print("===== FragTune Buddy Phase Analysis V3 =====")
print("Target order:", TARGET_ORDER, "(2 MiB)")
print("Metric: theoretical order-9-equivalent blocks")

phases = [
    "PRE_WORKLOAD", "BASELINE", "ALLOCATING",
    "ALLOCATED_AND_HELD", "RELEASING", "RELEASED",
    "COMPLETE"
]

for zone in sorted({z for z, _ in groups}):
    print(f"\nZone: {zone}")
    for phase in phases:
        rows = groups.get((zone, phase), [])
        if not rows:
            continue

        values = [r["equivalent"] for r in rows]
        print(
            f"{phase:22} n={len(rows):2} "
            f"equivalent blocks avg={mean(values):.2f} "
            f"range={min(values)}-{max(values)} "
            f"free pages avg={mean(r['pages'] for r in rows):,.0f} "
            f"high-order share avg={mean(r['share'] for r in rows):.2f}%"
        )
