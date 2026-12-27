
import time

# A small, controlled memory workload: 128 MiB
SIZE_MB = 128
CHUNK_SIZE = 1024 * 1024
memory = []

print(f"Allocating {SIZE_MB} MiB of memory...")

try:
    for _ in range(SIZE_MB):
        chunk = bytearray(CHUNK_SIZE)
        chunk[0] = 1
        chunk[-1] = 1
        memory.append(chunk)

    print("Allocation complete.")
    print("Holding memory for 15 seconds...")
    time.sleep(15)

finally:
    memory.clear()
    del memory
    print("Memory released.")

print("Workload finished.")
