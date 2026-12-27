import csv
import statistics

filename = "experiment_002.csv"

with open(filename, newline="") as f:
    rows = list(csv.DictReader(f))

print("\n========== Experiment 002 ==========")
print("Number of samples:", len(rows))

metrics = {
    "fragmentation_indicator_pct": "Fragmentation indicator (%)",
    "memory_pressure_pct": "Memory pressure (%)",
    "mem_available_kb": "Available memory (KB)",
}

for column, label in metrics.items():
    values = []

    for row in rows:
        try:
            values.append(float(row[column]))
        except (ValueError, KeyError):
            pass

    if values:
        print(f"\n{label}")
        print(f"  Minimum: {min(values):.2f}")
        print(f"  Maximum: {max(values):.2f}")
        print(f"  Average: {statistics.mean(values):.2f}")

print("\n====================================")
