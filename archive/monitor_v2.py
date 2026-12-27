
import time
import re

def read_file(path):
    try:
        with open(path) as f:
            return f.read()
    except (OSError, PermissionError):
        return ""

def get_buddy_blocks():
    data = read_file("/proc/buddyinfo")
    blocks = []

    for line in data.splitlines():
        if "zone" not in line:
            continue

        parts = line.split()
        zone = parts[3]
        values = [int(x) for x in parts[4:]]

        if zone == "Normal":
            blocks = values
            break

    return blocks

def fragmentation_score(blocks):
    if not blocks:
        return 0

    total_blocks = sum(blocks)
    if total_blocks == 0:
        return 0

    # Fraction of free blocks that are below order 4
    small_blocks = sum(blocks[:4])
    score = (small_blocks / total_blocks) * 100

    return round(score, 2)

def get_memory():
    data = read_file("/proc/meminfo")
    values = {}

    for line in data.splitlines():
        match = re.match(r"(\w+):\s+(\d+)", line)
        if match:
            values[match.group(1)] = int(match.group(2))

    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", 0)

    pressure = 0
    if total:
        pressure = round((1 - available / total) * 100, 2)

    return total, available, pressure

def get_compaction():
    data = read_file("/proc/vmstat")
    counters = {}

    for line in data.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].startswith("compact_"):
            counters[parts[0]] = int(parts[1])

    return counters

while True:
    blocks = get_buddy_blocks()
    frag = fragmentation_score(blocks)
    total, available, pressure = get_memory()
    counters = get_compaction()

    print("\n========== FragTune V2 ==========")
    print("Free blocks by order:", blocks)
    print(f"Fragmentation indicator: {frag}%")
    print(f"Memory total: {total / 1024:.1f} MB")
    print(f"Memory available: {available / 1024:.1f} MB")
    print(f"Memory pressure indicator: {pressure}%")

    print("\nCompaction counters:")
    for name in [
        "compact_migrate_scanned",
        "compact_free_scanned",
        "compact_stall",
        "compact_fail",
        "compact_success"
    ]:
        print(f"{name}: {counters.get(name, 0)}")

    print("=================================")
    time.sleep(5)

