
import csv
import os
import time
from datetime import datetime
from pathlib import Path

import profiler
from fragmentation_metrics import (
    low_order_free_pages_pct,
    blocks_at_or_above_order,
)

MEMINFO = "/proc/meminfo"
VMSTAT = "/proc/vmstat"
BUDDYINFO = "/proc/buddyinfo"

THP_ENABLED = "/sys/kernel/mm/transparent_hugepage/enabled"
THP_DEFRAG = "/sys/kernel/mm/transparent_hugepage/defrag"
PROACTIVENESS = "/proc/sys/vm/compaction_proactiveness"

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
            parts[0].startswith("compact_")
            or parts[0].startswith("thp_")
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
    # Preliminary indicator, NOT a standard Linux fragmentation percentage.
    if not blocks or sum(blocks) == 0:
        return 0.0
    return round(sum(blocks[:4]) / sum(blocks) * 100, 2)


def memory_pressure(mem):
    total = mem.get("MemTotal", 0)
    available = min(mem.get("MemAvailable", 0), total)
    if total <= 0:
        return 0.0
    return round((total - available) / total * 100, 2)


def main():
    # Use exactly the same identity logic as profiler.py.
    host_id, environment = profiler.get_host_identity()

    distro = {}
    for line in profiler.read_text("/etc/os-release").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            distro[key] = value.strip('"')

    distro_name = os.environ.get(
        "WSL_DISTRO_NAME", distro.get("ID", "unknown")
    )

    environment_key = profiler.stable_id(
        environment + "|" + distro_name + "|" + profiler.platform.node()
    )

    log_dir = (
        Path.home()
        / "FragTune"
        / "logs"
        / host_id
        / environment_key
    )
    log_dir.mkdir(parents=True, exist_ok=True)

    # A separate file for every run; never append to an old experiment.
    run_stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    csv_file = log_dir / f"fragtune_v7_{run_stamp}.csv"

    previous = None

    print("========== FragTune V7 ==========")
    print("Host ID:", host_id)
    print("Environment:", environment)
    print("Environment ID:", environment_key)
    print("CSV file:", csv_file)
    print("Sampling interval:", INTERVAL, "seconds")
    print("Press Ctrl+C to stop.")
    print("=================================")

    try:
        while True:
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
                "host_id": host_id,
                "environment_id": environment_key,
                "fragmentation_indicator_pct":
                    fragmentation_indicator(blocks),
                "low_order_free_pages_pct":
                    low_order_free_pages_pct(blocks, 9) if blocks else "",
                "blocks_at_or_above_order_9":
                    blocks_at_or_above_order(blocks, 9) if blocks else "",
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

            with csv_file.open("a", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=row.keys())
                if f.tell() == 0:
                    writer.writeheader()
                writer.writerow(row)

            print("\n========== FragTune V7 Sample ==========")
            print("Time:", row["timestamp"])
            print("Fragmentation indicator:",
                  row["fragmentation_indicator_pct"], "%")
            print("Memory pressure:", row["memory_pressure_pct"], "%")
            print("Memory available:", row["mem_available_kb"], "KB")
            print("THP enabled:", enabled)
            print("THP defrag:", defrag)
            print("Proactiveness:", proactiveness)

            if previous is None:
                print("Counter deltas: baseline sample.")
            else:
                print("Compaction changes:")
                for name in TRACKED[:6]:
                    print(f"  {name}: {deltas[name]}")
                print("THP changes:")
                for name in TRACKED[6:]:
                    print(f"  {name}: {deltas[name]}")

            print("CSV saved:", csv_file)
            print("========================================")

            previous = counters
            time.sleep(INTERVAL)

    except KeyboardInterrupt:
        print("\nFragTune V7 stopped.")
        print("Log saved to:", csv_file)


if __name__ == "__main__":
    main()
