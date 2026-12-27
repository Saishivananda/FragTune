
import csv
import os
import time
from datetime import datetime
from pathlib import Path

SIZE_MB = 128
CHUNK_SIZE = 1024 * 1024

EVENTS_FILE = (
    Path.home()
    / "FragTune"
    / "logs"
    / "workload_v3_events.csv"
)

memory = []


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def record_phase(phase, details=""):
    EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    exists = EVENTS_FILE.exists() and EVENTS_FILE.stat().st_size > 0

    with EVENTS_FILE.open("a", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["timestamp", "pid", "phase", "details"]
        )
        if not exists:
            writer.writeheader()

        writer.writerow({
            "timestamp": timestamp(),
            "pid": os.getpid(),
            "phase": phase,
            "details": details,
        })

    print(f"{timestamp()} | PHASE={phase} | PID={os.getpid()}")


try:
    record_phase("BASELINE", "No workload allocation yet")
    time.sleep(5)

    record_phase("ALLOCATING", f"Allocating and touching {SIZE_MB} MiB")
    print(f"Allocating {SIZE_MB} MiB...")

    for _ in range(SIZE_MB):
        chunk = bytearray(CHUNK_SIZE)
        chunk[0] = 1
        chunk[-1] = 1
        memory.append(chunk)

    record_phase("ALLOCATED_AND_HELD", f"Holding {SIZE_MB} MiB")
    print("Holding allocation for 15 seconds...")
    time.sleep(15)

    record_phase("RELEASING", "Clearing allocated memory")
    memory.clear()
    del memory
    memory = []

    record_phase("RELEASED", "Allocation released")
    time.sleep(5)

    record_phase("COMPLETE", "Workload finished")
    print("Workload complete.")

finally:
    memory.clear()
    print("Phase events saved to:", EVENTS_FILE)
