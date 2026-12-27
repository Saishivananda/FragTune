import csv
import os
import statistics

filename = "fragtune_log.csv"

if not os.path.exists(filename):
    print("Error: fragtune_log.csv was not found.")
    raise SystemExit(1)

with open(filename, newline="") as f:
    rows = list(csv.DictReader(f))

if not rows:
    print("No measurements found.")
    raise SystemExit(1)

columns = [
    "fragmentation_indicator_pct",
    "memory_pressure_pct",
    "mem_available_kb",
]

print("\n========== FragTune Analysis ==========")
print("Total recorded samples:", len(rows))

for column in columns:
    values = []

    for row in rows:
        try:
            values.append(float(row[column]))
        except (KeyError, ValueError):
            pass

    if not values:
        print(f"\n{column}: No valid data")
        continue

    print(f"\n{column}")
    print(f"  Minimum: {min(values):.2f}")
    print(f"  Maximum: {max(values):.2f}")
    print(f"  Average: {statistics.mean(values):.2f}")

print("\n=======================================")
