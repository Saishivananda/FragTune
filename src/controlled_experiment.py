import csv
import json
import time
from datetime import datetime
from pathlib import Path

from fragmentation_metrics import (
    low_order_free_pages_pct,
    blocks_at_or_above_order,
)
from baseline_tracker import HighOrderBaselineTracker
from buddy_zones import aggregate_buddyinfo, parse_buddy_zones

MEMINFO = Path("/proc/meminfo")
VMSTAT = Path("/proc/vmstat")
BUDDYINFO = Path("/proc/buddyinfo")

ALLOCATION_MIB = 256
INTERVAL_SECONDS = 5
BASELINE_SECONDS = 30
WORKLOAD_SECONDS = 30
RECOVERY_SECONDS = 30
PAGE_SIZE = 4096

TRACKED_COUNTERS = [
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


def before_deadline(deadline, now=None):
    """Return True only while the monotonic phase deadline has not passed."""
    if now is None:
        now = time.monotonic()
    return now < deadline


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def read_text(path):
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def parse_key_values(text):
    values = {}
    if text is None:
        return values
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                values[parts[0].rstrip(":")] = int(parts[1])
            except ValueError:
                pass
    return values


def read_normal_buddy_blocks():
    text = read_text(BUDDYINFO)
    if text is None:
        return None

    for line in text.splitlines():
        parts = line.split()
        if len(parts) > 4 and parts[0] == "Node" and parts[3] == "Normal":
            try:
                blocks = [int(value) for value in parts[4:]]
            except ValueError:
                return None
            if blocks and all(value >= 0 for value in blocks):
                return blocks
            return None
    return None




def parse_buddy_zones_from_text(text):
    """Expose validated per-zone buddy counts for logging and tests."""
    return parse_buddy_zones(text)

def collect_sample():
    mem = parse_key_values(read_text(MEMINFO))
    counters = parse_key_values(read_text(VMSTAT))
    buddy_text = read_text(BUDDYINFO)
    zones = parse_buddy_zones_from_text(buddy_text)
    blocks = aggregate_buddyinfo(buddy_text)

    total = mem.get("MemTotal")
    available = mem.get("MemAvailable")
    if total and available is not None and 0 <= available <= total:
        pressure = round((total - available) / total * 100, 2)
    else:
        pressure = ""

    if blocks is not None and len(blocks) > 9:
        low_share = low_order_free_pages_pct(blocks, 9)
        high_blocks = blocks_at_or_above_order(blocks, 9)
        block_string = " ".join(map(str, blocks))
    else:
        low_share = ""
        high_blocks = ""
        block_string = ""

    return {
        "timestamp": timestamp(),
        "memory_pressure_pct": pressure,
        "mem_total_kb": total if total is not None else "",
        "mem_available_kb": available if available is not None else "",
        "low_order_free_pages_pct": low_share,
        "blocks_at_or_above_order_9": high_blocks,
        "aggregate_free_blocks_by_order": block_string,
        "free_blocks_by_zone_json": (
            json.dumps({f"node{node}:{zone}": counts for (node, zone), counts in zones.items()}, sort_keys=True)
            if zones is not None else ""
        ),
        "buddy_blocks": blocks,
        "counters": counters,
    }


def main():
    log_dir = Path.home() / "FragTune" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    csv_path = log_dir / f"controlled_experiment_{stamp}.csv"

    fields = [
        "timestamp",
        "elapsed_seconds",
        "record_type",
        "phase",
        "event",
        "memory_pressure_pct",
        "mem_total_kb",
        "mem_available_kb",
        "low_order_free_pages_pct",
        "blocks_at_or_above_order_9",
        "aggregate_free_blocks_by_order",
        "free_blocks_by_zone_json",
        "baseline_state",
        "baseline_blocks",
        "high_order_change_pct",
    ]
    fields += [name + "_delta" for name in TRACKED_COUNTERS]

    tracker = HighOrderBaselineTracker(window_size=5)
    previous_counters = None
    memory = None
    experiment_start = time.monotonic()
    next_sample = experiment_start

    print("FragTune controlled experiment (read-only kernel telemetry)")
    print(f"Allocation limit: {ALLOCATION_MIB} MiB")
    print("Phases: BASELINE 30s -> WORKLOAD 30s -> RECOVERY 30s")
    print(f"Sampling interval target: {INTERVAL_SECONDS}s")
    print(f"CSV: {csv_path}")
    print("No kernel settings will be changed.")
    print("Press Ctrl+C to stop safely.")

    def write_event(writer, file, phase, event):
        row = {
            "timestamp": timestamp(),
            "elapsed_seconds": round(time.monotonic() - experiment_start, 3),
            "record_type": "EVENT",
            "phase": phase,
            "event": event,
        }
        writer.writerow(row)
        file.flush()
        print(f"{row['timestamp']} | EVENT={event} | PHASE={phase}")

    try:
        with csv_path.open("x", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            file.flush()

            for phase, duration in (
                ("BASELINE", BASELINE_SECONDS),
                ("WORKLOAD", WORKLOAD_SECONDS),
                ("RECOVERY", RECOVERY_SECONDS),
            ):
                phase_start = time.monotonic()
                phase_deadline = phase_start + duration
                write_event(writer, file, phase, "PHASE_START")

                if phase == "WORKLOAD":
                    write_event(writer, file, phase, "ALLOCATION_START")
                    memory = bytearray(ALLOCATION_MIB * 1024 * 1024)
                    for offset in range(0, len(memory), PAGE_SIZE):
                        memory[offset] = 1
                    write_event(writer, file, phase, "ALLOCATION_TOUCHED")

                if phase == "RECOVERY":
                    write_event(writer, file, phase, "RELEASE_START")
                    if memory is not None:
                        del memory
                        memory = None
                    write_event(writer, file, phase, "RELEASE_COMPLETE")

                print(f"\n{timestamp()} | PHASE={phase}")

                while before_deadline(phase_deadline):
                    now = time.monotonic()
                    if now < next_sample:
                        time.sleep(next_sample - now)

                    # Recheck after sleeping; do not sample beyond the deadline.
                    if not before_deadline(phase_deadline):
                        break

                    sample = collect_sample()
                    counters = sample.pop("counters")
                    blocks = sample.pop("buddy_blocks")
                    baseline = tracker.update(blocks if blocks is not None else [])

                    row = {
                        **sample,
                        "elapsed_seconds": round(
                            time.monotonic() - experiment_start, 3
                        ),
                        "record_type": "SAMPLE",
                        "phase": phase,
                        "event": "",
                        "baseline_state": baseline.state,
                        "baseline_blocks": (
                            baseline.baseline_blocks
                            if baseline.baseline_blocks is not None
                            else ""
                        ),
                        "high_order_change_pct": (
                            baseline.change_pct
                            if baseline.change_pct is not None
                            else ""
                        ),
                    }

                    for name in TRACKED_COUNTERS:
                        if previous_counters is None:
                            row[name + "_delta"] = ""
                        elif name in counters and name in previous_counters:
                            delta = counters[name] - previous_counters[name]
                            row[name + "_delta"] = delta if delta >= 0 else ""
                        else:
                            row[name + "_delta"] = ""

                    writer.writerow(row)
                    file.flush()
                    previous_counters = counters

                    print(
                        f"{row['timestamp']} | {phase} | "
                        f"t={row['elapsed_seconds']}s | "
                        f"pressure={row['memory_pressure_pct']}% | "
                        f"order9+={row['blocks_at_or_above_order_9']} | "
                        f"low-share={row['low_order_free_pages_pct']}% | "
                        f"baseline={row['baseline_state']} "
                        f"change={row['high_order_change_pct']}"
                    )

                    next_sample += INTERVAL_SECONDS
                    if next_sample <= time.monotonic():
                        # Do not create a burst of catch-up samples.
                        next_sample = time.monotonic() + INTERVAL_SECONDS

                write_event(writer, file, phase, "PHASE_END")

    except KeyboardInterrupt:
        print("\nInterrupted; releasing the workload.")
    finally:
        if memory is not None:
            del memory
            memory = None
        print("Workload memory released.")
        print("CSV saved:", csv_path)


if __name__ == "__main__":
    main()
