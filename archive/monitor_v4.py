
import time
import re

MEMINFO = "/proc/meminfo"
VMSTAT = "/proc/vmstat"
BUDDYINFO = "/proc/buddyinfo"
THP_ENABLED = "/sys/kernel/mm/transparent_hugepage/enabled"
THP_DEFRAG = "/sys/kernel/mm/transparent_hugepage/defrag"
PROACTIVENESS = "/proc/sys/vm/compaction_proactiveness"

def read_text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError as e:
        return ""

def read_vm_counters():
    result = {}
    with open(VMSTAT) as f:
        for line in f:
            parts = line.split()
            if len(parts) == 2 and (
                parts[0].startswith("compact_") or
                parts[0].startswith("thp_")
            ):
                try:
                    result[parts[0]] = int(parts[1])
                except ValueError:
                    pass
    return result

def read_meminfo():
    result = {}
    with open(MEMINFO) as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                try:
                    result[parts[0][:-1]] = int(parts[1])
                except ValueError:
                    pass
    return result

def read_buddy_blocks():
    for line in read_text(BUDDYINFO).splitlines():
        parts = line.split()
        if len(parts) > 4 and parts[3] == "Normal":
            return [int(x) for x in parts[4:]]
    return []

def fragmentation_indicator(blocks):
    if not blocks or sum(blocks) == 0:
        return 0.0
    return round(sum(blocks[:4]) / sum(blocks) * 100, 2)

def memory_pressure(mem):
    total = mem.get("MemTotal", 0)
    available = mem.get("MemAvailable", 0)
    if total <= 0:
        return 0.0
    available = min(available, total)
    return round((total - available) / total * 100, 2)

def main():
    previous = None

    try:
        while True:
            blocks = read_buddy_blocks()
            mem = read_meminfo()
            counters = read_vm_counters()

            print("\n========== FragTune V4 ==========")
            print("Free blocks by order:", blocks)
            print("Fragmentation indicator:",
                  fragmentation_indicator(blocks), "%")
            print("Memory pressure indicator:",
                  memory_pressure(mem), "%")

            print("\nTHP configuration")
            print("Enabled:", read_text(THP_ENABLED).strip())
            print("Defrag:", read_text(THP_DEFRAG).strip())

            print("\nCounter changes over 5 seconds")
            if previous is None:
                print("Baseline sample collected; deltas follow.")
            else:
                names = sorted(set(previous) | set(counters))
                for name in names:
                    if not (name.startswith("compact_") or
                            name.startswith("thp_")):
                        continue
                    if name not in previous or name not in counters:
                        print(f"{name}: unavailable in one sample")
                        continue
                    delta = counters[name] - previous[name]
                    if delta < 0:
                        print(f"{name}: counter reset")
                    else:
                        print(f"{name}: +{delta}")

            print("\nCurrent proactiveness:",
                  read_text(PROACTIVENESS).strip())
            print("=================================")

            previous = counters
            time.sleep(5)

    except KeyboardInterrupt:
        print("\nFragTune V4 stopped.")

if __name__ == "__main__":
    main()
