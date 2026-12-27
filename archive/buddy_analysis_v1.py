from pathlib import Path

BUDDYINFO = Path("/proc/buddyinfo")
PAGESIZE = 4096  # Verify against the system page size below.

def analyze_zone(line):
    parts = line.split()
    if len(parts) < 5:
        return

    zone = parts[3]
    try:
        counts = [int(value) for value in parts[4:]]
    except ValueError:
        return

    total_pages = sum(
        count * (2 ** order)
        for order, count in enumerate(counts)
    )
    total_bytes = total_pages * PAGESIZE

    print(f"\nZone: {zone}")
    print(f"Free blocks: {sum(counts):,}")
    print(f"Estimated free memory represented: {total_bytes / (1024**2):.2f} MiB")

    print("Higher-order free blocks:")
    for order, count in enumerate(counts):
        if order >= 4:
            block_kib = (PAGESIZE * (2 ** order)) / 1024
            print(f"  Order {order} ({block_kib:g} KiB): {count}")

    print("Free memory by order:")
    for order, count in enumerate(counts):
        memory_mib = count * PAGESIZE * (2 ** order) / (1024**2)
        print(f"  Order {order}: {memory_mib:.2f} MiB")

print("===== Buddy Allocator Analysis V1 =====")
print("System page size:")
import os
print(f"  {os.sysconf('SC_PAGE_SIZE')} bytes")

for line in BUDDYINFO.read_text().splitlines():
    if "zone" in line:
        analyze_zone(line)

print("\nNote: This is a snapshot of free buddy blocks, not a standard")
print("fragmentation percentage or proof of compaction success.")
