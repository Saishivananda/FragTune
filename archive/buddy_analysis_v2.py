from pathlib import Path
import os

PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
FIRST_HIGH_ORDER = 4

print("===== FragTune Buddy Analysis V2 =====")
print("Page size:", PAGE_SIZE, "bytes")

for line in Path("/proc/buddyinfo").read_text().splitlines():
    parts = line.split()
    if len(parts) < 5 or "zone" not in parts:
        continue

    zone = parts[3]
    try:
        blocks = [int(value) for value in parts[4:]]
    except ValueError:
        continue

    total_pages = sum(
        count * (2 ** order)
        for order, count in enumerate(blocks)
    )

    high_order_pages = sum(
        count * (2 ** order)
        for order, count in enumerate(blocks)
        if order >= FIRST_HIGH_ORDER
    )

    if total_pages == 0:
        share = 0.0
    else:
        share = high_order_pages / total_pages * 100

    print(f"\nZone: {zone}")
    print("Total free pages:", f"{total_pages:,}")
    print("Pages in orders 4 and above:", f"{high_order_pages:,}")
    print("High-order free-memory share:", f"{share:.2f}%")

print("\nExploratory measure only; not a standard fragmentation index.")
