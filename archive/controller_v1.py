
import csv
import os
import time
from datetime import datetime
from pathlib import Path

PROJECT = Path.home() / "FragTune"
PROACTIVENESS = Path("/proc/sys/vm/compaction_proactiveness")
MEMINFO = Path("/proc/meminfo")
BUDDYINFO = Path("/proc/buddyinfo")

# Safe defaults: never change the kernel in dry-run mode.
DRY_RUN = True
INTERVAL = 5
CONFIRM_SAMPLES = 3

# Prototype policy thresholds; these need experimental validation.
LOW_PRESSURE = 15.0
HIGH_PRESSURE = 30.0
LOW_FRAGMENTATION = 30.0
HIGH_FRAGMENTATION = 60.0

# Conservative test range for the prototype.
POLICY_VALUES = {
    "LOW": 10,
    "MEDIUM": 20,
    "HIGH": 30,
}

LOG_DIR = PROJECT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "controller_v1.csv"


def read_text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def memory_pressure():
    values = {}
    for line in read_text(MEMINFO).splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                values[parts[0].rstrip(":")] = int(parts[1])
            except ValueError:
                pass

    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", 0)

    if total <= 0:
        return None

    return round((total - min(available, total)) / total * 100, 2)


def fragmentation_indicator():
    # Preliminary indicator only, NOT a standard fragmentation percentage.
    for line in read_text(BUDDYINFO).splitlines():
        parts = line.split()
        if len(parts) > 4 and parts[3] == "Normal":
            try:
                blocks = [int(x) for x in parts[4:]]
                total = sum(blocks)
                if total:
                    return round(sum(blocks[:4]) / total * 100, 2)
            except ValueError:
                pass
    return None


def choose_policy(pressure, fragmentation):
    if pressure is None or fragmentation is None:
        return "MEDIUM", "Metrics unavailable; use conservative policy"

    if pressure >= HIGH_PRESSURE and fragmentation >= HIGH_FRAGMENTATION:
        return "HIGH", "High pressure and high preliminary indicator"

    if pressure <= LOW_PRESSURE and fragmentation <= LOW_FRAGMENTATION:
        return "LOW", "Low pressure and low preliminary indicator"

    return "MEDIUM", "Mixed or intermediate measurements"


def save_decision(row):
    exists = LOG_FILE.exists() and LOG_FILE.stat().st_size > 0

    with LOG_FILE.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def main():
    if not PROACTIVENESS.exists():
        print("Kernel control unavailable: proactiveness setting not found.")
        return

    current_value = read_text(PROACTIVENESS)
    if not current_value.isdigit():
        print("Cannot read a valid proactiveness value.")
        return

    current_value = int(current_value)
    candidate = None
    consecutive = 0

    print("========== FragTune Controller V1 ==========")
    print("Mode:", "DRY RUN (no kernel changes)" if DRY_RUN else "LIVE")
    print("Initial kernel value:", current_value)
    print("Decision log:", LOG_FILE)
    print("Press Ctrl+C to stop.")

    try:
        while True:
            pressure = memory_pressure()
            fragmentation = fragmentation_indicator()
            policy, reason = choose_policy(pressure, fragmentation)
            target = POLICY_VALUES[policy]

            if policy == candidate:
                consecutive += 1
            else:
                candidate = policy
                consecutive = 1

            confirmed = consecutive >= CONFIRM_SAMPLES
            action = "OBSERVE_ONLY"

            if confirmed and target != current_value:
                if DRY_RUN:
                    action = f"DRY_RUN: would set {target}"
                else:
                    # Live mode is intentionally not enabled in V1.
                    action = "LIVE MODE BLOCKED: safety review required"

            row = {
                "timestamp": datetime.now().astimezone().isoformat(
                    timespec="seconds"
                ),
                "memory_pressure_pct": pressure,
                "fragmentation_indicator_pct": fragmentation,
                "policy": policy,
                "target_value": target,
                "current_kernel_value": read_text(PROACTIVENESS),
                "candidate_samples": consecutive,
                "confirmed": confirmed,
                "action": action,
                "reason": reason,
            }
            save_decision(row)

            print(
                f"\nPressure={pressure}% | "
                f"Indicator={fragmentation}%"
            )
            print(
                f"Policy={policy} | target={target} | "
                f"confirmed={confirmed}"
            )
            print("Reason:", reason)
            print("Action:", action)

            time.sleep(INTERVAL)

    except KeyboardInterrupt:
        print("\nController stopped.")
        print("No kernel settings were changed by this version.")
        print("Decision log:", LOG_FILE)


if __name__ == "__main__":
    main()
