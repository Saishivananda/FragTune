import csv
from pathlib import Path
from collections import defaultdict
from statistics import mean

INPUT = Path("logs/buddy_monitor_20261015_150302.csv")
TARGET_ORDER = 9
PAGE_SIZE = 4096
TARGET_BLOCK_MIB = PAGE_SIZE * (2 ** TARGET_ORDER) / (1024 ** 2)

if not INPUT.exists():
    raise SystemExit(f"Input file not found: {INPUT}")

groups = defaultdict(list)

with INPUT.open(newline="") as f:
    for row in csv.DictReader(f):
        counts = [int(x) for x in row["order_counts"].split()]

        # Equivalent number of target-order blocks represented
        # by free blocks at TARGET_ORDER and above.
        equivalent_blocks = sum(
            count * (2 ** (order - TARGET_ORDER))
            for order, count in enumerate(counts)
            if order >= TARGET_ORDER
        )

        groups[row["zone"]].append({
            "timestamp": row["timestamp"],
            "total_pages": int(row["total_free_pages"]),
            "equivalent_blocks": equivalent_blocks,
            "share": float(row["high_order_share_pct"]),
        })

print("===== FragTune Buddy Analysis V2 =====")
print(f"Input: {INPUT}")
print(f"Target order: {TARGET_ORDER} ({TARGET_BLOCK_MIB:.1f} MiB)")
print("Read-only analysis; no kernel settings are changed.")

for zone, rows in sorted(groups.items()):
    print(f"\nZone: {zone}")
    print("Samples:", len(rows))
    print("Average total free pages:",
          f"{mean(r['total_pages'] for r in rows):,.0f}")
    print("Average order-9-equivalent blocks:",
          f"{mean(r['equivalent_blocks'] for r in rows):,.2f}")
    print("Minimum order-9-equivalent blocks:",
          min(r["equivalent_blocks"] for r in rows))
    print("Maximum order-9-equivalent blocks:",
          max(r["equivalent_blocks"] for r in rows))
    print("Average high-order share:",
          f"{mean(r['share'] for r in rows):.2f}%")

    print("\nFirst and last samples:")
    for r in [rows[0], rows[-1]]:
        print(
            r["timestamp"],
            f"order-9-equivalent blocks={r['equivalent_blocks']}",
            f"free pages={r['total_pages']:,}"
        )

print("\nNote: equivalent blocks are theoretical, not guaranteed allocations.")
