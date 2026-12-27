import csv
import time
from datetime import datetime
from pathlib import Path

PROJECT = Path.home() / "FragTune"
MEMINFO = Path("/proc/meminfo")
BUDDYINFO = Path("/proc/buddyinfo")
VMSTAT = Path("/proc/vmstat")
PROACTIVENESS = Path("/proc/sys/vm/compaction_proactiveness")

INTERVAL = 5
CONFIRM_SAMPLES = 3

# Experimental thresholds only; not validated for production use.
PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0

LOG_DIR = PROJECT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "controller_v2.csv"


def read_text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def read_meminfo():
    result = {}
    for line in read_text(MEMINFO).splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                result[parts[0].rstrip(":")] = int(parts[1])
            except ValueError:
                pass
    return result


def memory_pressure(mem):
    total = mem.get("MemTotal", 0)
    available = mem.get("MemAvailable", 0)

    if total <= 0 or available < 0:
        return None

    available = min(available, total)
    return round((total - available) / total * 100, 2)


def normal_order9_blocks():
    for line in read_text(BUDDYINFO).splitlines():
        parts = line.split()

        if len(parts) < 15 or parts[0] != "Node" or parts[2] != "zone":
            continue

        if parts[3] != "Normal":
            continue

        try:
            counts = [int(value) for value in parts[4:]]
            if len(counts) <= 9:
                return None
            return sum(counts[9:])
        except ValueError:
            return None

    return None


def read_vmstat():
    result = {}
    for line in read_text(VMSTAT).splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                result[parts[0]] = int(parts[1])
            except ValueError:
                pass
    return result


def choose_recommendation(pressure, blocks, baseline_blocks):
    if pressure is None or blocks is None or baseline_blocks is None:
        return "OBSERVE_ONLY", "Required metric unavailable"

    if baseline_blocks <= 0 or blocks < 0:
        return "OBSERVE_ONLY", "Invalid buddy-block measurements"

    drop = (baseline_blocks - blocks) / baseline_blocks * 100

    if pressure >= PRESSURE_THRESHOLD and drop >= BLOCK_DROP_THRESHOLD:
        return "REVIEW_HIGHER_TARGET", "Experimental conditions met"

    return "OBSERVE_ONLY", "Experimental conditions not met"


def save_row(row):
    exists = LOG_FILE.exists() and LOG_FILE.stat().st_size > 0

    with LOG_FILE.open("a", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=row.keys())
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def main():
    current = read_text(PROACTIVENESS)
    if not current.isdigit():
        print("Cannot read compaction_proactiveness; stopping.")
        return

    print("========== FragTune Controller V2 ==========")
    print("Mode: READ-ONLY / RECOMMENDATION ONLY")
    print("Current kernel setting:", current)
    print("Log:", LOG_FILE)
    print("Ctrl+C stops the controller.")
    print("No kernel settings will be changed.")

    baseline_blocks = None
    candidate = None
    consecutive = 0
    previous_vmstat = None

    try:
        while True:
            mem = read_meminfo()
            pressure = memory_pressure(mem)
            blocks = normal_order9_blocks()
            vmstat = read_vmstat()

            if blocks is not None and baseline_blocks is None:
                baseline_blocks = blocks

            recommendation, reason = choose_recommendation(
                pressure, blocks, baseline_blocks
            )

            if recommendation == candidate:
                consecutive += 1
            else:
                candidate = recommendation
                consecutive = 1

            confirmed = (
                recommendation == "REVIEW_HIGHER_TARGET"
                and consecutive >= CONFIRM_SAMPLES
            )

            compact_success_delta = ""
            if previous_vmstat is not None:
                before = previous_vmstat.get("compact_success")
                after = vmstat.get("compact_success")
                if before is not None and after is not None:
                    compact_success_delta = max(0, after - before)

            row = {
                "timestamp": datetime.now().astimezone().isoformat(
                    timespec="seconds"
                ),
                "memory_pressure_pct": pressure,
                "normal_order9_blocks": blocks,
                "baseline_order9_blocks": baseline_blocks,
                "compaction_proactiveness": current,
                "compact_success_delta": compact_success_delta,
                "recommendation": recommendation,
                "consecutive_samples": consecutive,
                "confirmed": confirmed,
                "action": "NO_KERNEL_WRITE",
                "reason": reason,
            }
            save_row(row)

            print(
                f"\nPressure={pressure}% | "
                f"Normal order>=9 blocks={blocks} | "
                f"Baseline={baseline_blocks}"
            )
            print(
                f"Recommendation={recommendation} | "
                f"Consecutive={consecutive} | "
                f"Confirmed={confirmed}"
            )
            print("Action: NO_KERNEL_WRITE")

            previous_vmstat = vmstat
            time.sleep(INTERVAL)

    except KeyboardInterrupt:
        print("\nController stopped.")
        print("No kernel settings were changed.")
        print("Log:", LOG_FILE)


if __name__ == "__main__":
    main()
