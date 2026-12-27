import csv
from pathlib import Path
from statistics import mean

LOG_DIR = Path.home() / "FragTune" / "logs"
files = sorted(LOG_DIR.rglob("fragtune_v7_*.csv"))

if not files:
    print("No FragTune V7 CSV files found.")
    raise SystemExit(1)

for path in files:
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        continue

    fragmentation = [
        float(r["fragmentation_indicator_pct"])
        for r in rows if r.get("fragmentation_indicator_pct")
    ]
    pressure = [
        float(r["memory_pressure_pct"])
        for r in rows if r.get("memory_pressure_pct")
    ]

    print(f"\nFILE: {path.name}")
    print("Samples:", len(rows))

    if fragmentation:
        print(
            "Fragmentation indicator min/avg/max:",
            min(fragmentation),
            round(mean(fragmentation), 2),
            max(fragmentation)
        )

    if pressure:
        print(
            "Memory pressure min/avg/max:",
            min(pressure),
            round(mean(pressure), 2),
            max(pressure)
        )

    for key in (
        "compact_success_delta",
        "compact_fail_delta",
        "thp_collapse_alloc_delta",
        "thp_collapse_alloc_failed_delta"
    ):
        values = [
            int(r[key]) for r in rows
            if r.get(key, "").strip().isdigit()
        ]
        print(f"{key}: total recorded delta = {sum(values)}")
