import time
import os

SIZE_MB = 128
CHUNK_SIZE = 1024 * 1024
memory = []

def phase(name):
    print(f"\nPHASE={name}, PID={os.getpid()}")
    time.sleep(5)

try:
    phase("BASELINE")

    print(f"Allocating {SIZE_MB} MiB...")
    for _ in range(SIZE_MB):
        chunk = bytearray(CHUNK_SIZE)
        chunk[0] = 1
        chunk[-1] = 1
        memory.append(chunk)

    phase("ALLOCATED_AND_HELD")

    print("Holding allocation...")
    time.sleep(15)

    phase("RELEASING")
    memory.clear()
    del memory
    memory = []

    phase("RELEASED")

finally:
    memory.clear()
    print("Workload complete.")
