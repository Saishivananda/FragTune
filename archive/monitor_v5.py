
import csv
import os
import time
from datetime import datetime

MEMINFO = "/proc/meminfo"
VMSTAT = "/proc/vmstat"
BUDDYINFO = "/proc/buddyinfo"

THP_ENABLED = "/sys/kernel/mm/transparent_hugepage/enabled"
THP_DEFRAG = "/sys/kernel/mm/transparent_hugepage/defrag"
PROACTIVENESS = "/proc/sys/vm/compaction_proactiveness"

CSV_FILE = "fr agtune_log.csv".replace(" ", "")
INTERVAL = 5

TRACKED = [
    "compact_migrate_scanned",
    "compact_free_scanned",
    "compact_isolated",
    "compact_stall",
    "compact_fail",
    "compact_success",
    "thp_collapse_alloc",
    "thp_collapse_alloc_failed",
    "thp_fault_alloc",
    "thp_fault_fallback",
    "thp_migration_success",
    "thp_migration_fail",
]

def read_text(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""

def read_meminfo():
    values = {}
    for line in read_text(MEMINFO).splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                values[parts[0][:-1]] = int(parts[1])
            except ValueError:
                pass
    return values

def read_counters():
    values = {}
    for line in read_text(VMSTAT).splitlines():
        parts = line.split()
        if len(parts) == 2 and (
            parts[0].startswith("compact_") or
            parts[0].startswith("thp_")
        ):
            try:
                values[parts[0]] = int(parts[1])
            except ValueError:
                pass
    return values

def read_buddy_blocks():
    for line in read_text(BUDDYINFO).splitlines():
        parts = line.split()
        if len(parts) > 4 and parts[3] == "Normal":
            try:
                return [int(x) for x in parts[4:]]
            except ValueError:
                pass
    return []

def fragmentation_indicator(blocks):
    # Preliminary indicator, NOT a true fragmentation percentage.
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

def save_row(row):
    exists = os.path.exists(CSV_FILE) and os.path.getsize(CSV_FILE) > 0

    with open(CSV_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if not exists:
            writer.writeheader()
        writer.writerow(row)

def main():
    previous = None
    print("FragTune V5 started. Press Ctrl+C to stop.")
    print("CSV file:", os.path.abspath(CSV_FILE))

    try:
        while True:
            # Capture one sample of each data source.
            mem = read_meminfo()
            counters = read_counters()
            blocks = read_buddy_blocks()

            deltas = {}
            for name in TRACKED:
                if previous is None:
                    deltas[name] = ""
                elif name not in counters or name not in previous:
                    deltas[name] = ""
                else:
                    difference = counters[name] - previous[name]
                    deltas[name] = difference if difference >= 0 else ""

            enabled = read_text(THP_ENABLED)
            defrag = read_text(THP_DEFRAG)
            proactiveness = read_text(PROACTIVENESS)

            row = {
                "timestamp": datetime.now().astimezone().isoformat(
                    timespec="seconds"
                ),
                "fragmentation_indicator_pct":
                    fragmentation_indicator(blocks),
                "memory_pressure_pct": memory_pressure(mem),
                "mem_total_kb": mem.get("MemTotal", ""),
                "mem_available_kb": mem.get("MemAvailable", ""),
                "normal_free_blocks_by_order": " ".join(map(str, blocks)),
                "thp_enabled": enabled,
                "thp_defrag": defrag,
                "compaction_proactiveness": proactiveness,
            }

            for name in TRACKED:
                row[name + "_delta"] = deltas[name]

            save_row(row)

            print("\n========== FragTune V5 ==========")
            print("Time:", row["timestamp"])
            print("Fragmentation indicator:",
                  row["fragmentation_indicator_pct"], "%")
            print("Memory pressure:",
                  row["memory_pressure_pct"], "%")
            print("Memory available:",
                  row["mem_available_kb"], "KB")
            print("THP enabled:", enabled)
            print("THP defrag:", defrag)
            print("Proactiveness:", proactiveness)

            if previous is None:
                print("Counter deltas: baseline sample; next sample will show changes.")
            else:
                print("Compaction changes:")
                for name in TRACKED[:6]:
                    print(f"  {name}: {deltas[name]}")
                print("THP changes:")
                for name in TRACKED[6:]:
                    print(f"  {name}: {deltas[name]}")

            print("CSV saved:", CSV_FILE)
            print("=================================")

            previous = counters
            time.sleep(INTERVAL)

    except KeyboardInterrupt:
        print("\nFragTune V5 stopped.")
        print("Log saved to:", os.path.abspath(CSV_FILE))

if __name__ == "__main__":
    main()
