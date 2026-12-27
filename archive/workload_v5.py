
import csv
import os
import time
from datetime import datetime
from pathlib import Path

SIZE_MB = 128
CHUNK_SIZE = 1024 * 1024
BASELINE_SECONDS = 35
HOLD_SECONDS = 20
RELEASED_SECONDS = 20

EVENTS_FILE = (
    Path.home() / "FragTune" / "logs" / "workload_v5_events.csv"
)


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


memory = []

try:
    record_phase("BASELINE", f"No workload; waiting {BASELINE_SECONDS}s")
    time.sleep(BASELINE_SECONDS)

    record_phase("ALLOCATING", f"Allocating {SIZE_MB} MiB")
    for _ in range(SIZE_MB):
        chunk = bytearray(CHUNK_SIZE)
        chunk[0] = 1
        chunk[-1] = 1
        memory.append(chunk)

    record_phase("ALLOCATED_AND_HELD", f"Holding {SIZE_MB} MiB")
    time.sleep(HOLD_SECONDS)

    record_phase("RELEASING", "Releasing allocation")
    memory.clear()
    del memory
    memory = []

    record_phase("RELEASED", f"Waiting {RELEASED_SECONDS}s after release")
    time.sleep(RELEASED_SECONDS)

    record_phase("COMPLETE", "Experiment finished")
    print("Workload complete.")

finally:
    memory.clear()
    print("Phase events saved to:", EVENTS_FILE)
