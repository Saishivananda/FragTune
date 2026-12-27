import csv
import statistics
from pathlib import Path
from counter_delta_analysis import (
    find_counter_delta_columns,
    summarize_deltas,
)

files = sorted(Path("logs").glob("controlled_experiment_*.csv"))

if len(files) < 2:
    raise SystemExit("Need at least two experiment CSV files.")

metrics = [
    "memory_pressure_pct",
    "blocks_at_or_above_order_9",
    "low_order_free_pages_pct",
]

print("FragTune controlled experiment comparison")
print("=" * 58)

for path in files:
    with path.open(newline="") as f:
        all_rows = list(csv.DictReader(f))

    # EVENT rows document phase transitions; analyze SAMPLE rows only.
    # New logs distinguish SAMPLE and EVENT records. Historical logs
    # predate record_type and contain only measurement rows.
    rows = [
        row for row in all_rows
        if (
            row.get("record_type") == "SAMPLE"
            or (
                not row.get("record_type", "").strip()
                and row.get("memory_pressure_pct", "").strip()
            )
        )
    ]

    print(f"\nRun: {path.name}")

    for phase in ("BASELINE", "WORKLOAD", "RECOVERY"):
        phase_rows = [r for r in rows if r["phase"] == phase]
        print(f"\n  {phase} (n={len(phase_rows)})")

        for metric in metrics:
            values = [
                float(r[metric])
                for r in phase_rows
                if r.get(metric, "").strip()
            ]
            if values:
                print(
                    f"    {metric}: "
                    f"median={statistics.median(values):.2f}, "
                    f"min={min(values):.2f}, max={max(values):.2f}"
                )

    baseline = [
        float(r["blocks_at_or_above_order_9"])
        for r in rows
        if r["phase"] == "BASELINE"
        and r["blocks_at_or_above_order_9"].strip()
    ]
    workload = [
        float(r["blocks_at_or_above_order_9"])
        for r in rows
        if r["phase"] == "WORKLOAD"
        and r["blocks_at_or_above_order_9"].strip()
    ]
    recovery = [
        float(r["blocks_at_or_above_order_9"])
        for r in rows
        if r["phase"] == "RECOVERY"
        and r["blocks_at_or_above_order_9"].strip()
    ]

    if baseline and workload and recovery:
        b = statistics.median(baseline)
        w = statistics.median(workload)
        r = statistics.median(recovery)

        print("\n  Baseline-relative comparison")
        print(f"    Workload change: {(w - b) / b * 100:.2f}%")
        print(f"    Recovery change: {(r - b) / b * 100:.2f}%")


    # Counter deltas compare with the preceding sample and may cross phases.
    counter_columns = find_counter_delta_columns(rows)

    if counter_columns:
        print("\n  Counter-delta diagnostics")
        for phase in ("BASELINE", "WORKLOAD", "RECOVERY"):
            phase_rows = [row for row in rows if row.get("phase") == phase]
            print(f"    {phase}:")

            for key in counter_columns:
                summary = summarize_deltas(phase_rows, key)

                if summary["recorded"] or summary["missing"]:
                    print(
                        f"      {key}: recorded={summary['recorded']}, "
                        f"positive={summary['positive']}, "
                        f"zero={summary['zero']}, "
                        f"negative={summary['negative']}, "
                        f"missing={summary['missing']}, "
                        f"recorded_delta_sum={summary['recorded_delta_sum']}"
                    )
    else:
        print("\n  Counter-delta diagnostics: no counter-delta columns found")

print("\nInterpretation: these are descriptive results across the available runs,")
print("not proof of fragmentation or compaction effectiveness.")
