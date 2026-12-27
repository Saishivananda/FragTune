
import time
import re

VMSTAT = "/proc/vmstat"
MEMINFO = "/proc/meminfo"
BUDDYINFO = "/proc/buddyinfo"
THP_ENABLED = "/sys/kernel/mm/transparent_hugepage/enabled"
THP_DEFRAG = "/sys/kernel/mm/transparent_hugepage/defrag"
PROACTIVENESS = "/proc/sys/vm/compaction_proactiveness"

def read_text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError as e:
        return f"ERROR: {e}"

def read_values(path, prefix=None):
    result = {}
    data = read_text(path)

    for line in data.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            if prefix is None or parts[0].startswith(prefix):
                result[parts[0]] = int(parts[1])

    return result

def buddy_blocks():
    data = read_text(BUDDYINFO)

    for line in data.splitlines():
        parts = line.split()
        if len(parts) > 4 and parts[3] == "Normal":
            return [int(x) for x in parts[4:]]
    return []

def fragmentation_indicator(blocks):
    if not blocks or sum(blocks) == 0:
        return 0.0

    # Preliminary indicator: share of free blocks below order 4.
    return round(sum(blocks[:4]) / sum(blocks) * 100, 2)


def memory_pressure():
    data = read_text(MEMINFO)
    values = {}

    for line in data.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                values[parts[0][:-1]] = int(parts[1])
            except ValueError:
                pass

    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", 0)

    if total <= 0:
        return 0.0

    available = min(available, total)
    return round((total - available) / total * 100, 2)

def main():
    previous = None

    while True:
        blocks = buddy_blocks()
        vm = read_values(VMSTAT, "compact_")
        mem = read_values(MEMINFO)

        print("\n========== FragTune V3 ==========")
        print("Free blocks by order:", blocks)
        print("Fragmentation indicator:",
              fragmentation_indicator(blocks), "%")
        print("Memory pressure indicator:", memory_pressure(), "%")

        print("\nTHP configuration")
        print("Enabled:", read_text(THP_ENABLED).strip())
        print("Defrag:", read_text(THP_DEFRAG).strip())

        print("\nCompaction activity since previous sample")
        if previous is None:
            print("Collecting first sample; deltas appear in 5 seconds.")
        else:
            for name in [
                "compact_migrate_scanned",
                "compact_free_scanned",
                "compact_stall",
                "compact_fail",
                "compact_success"
            ]:
                delta = vm.get(name, 0) - previous.get(name, 0)
                if delta < 0:
                    print(name + ": counter reset")
                else:
                    print(f"{name}: +{delta}")

        print("\nCurrent proactiveness:",
              read_text(PROACTIVENESS).strip())
        print("=================================")

        previous = vm
        time.sleep(5)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nFragTune stopped.")
