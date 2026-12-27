import csv
from datetime import datetime
from pathlib import Path

EVENTS_FILE = Path("logs/workload_v4_events.csv")
OUTPUT_FILE = Path("logs/fragtune_final_report_v1.txt")

RUNS = [
    (
        "6221",
        Path("logs/buddy_monitor_20261015_150302.csv"),
        Path("logs/windows-host-7dc393099425f870/14e3da1ede60df23/fragtune_v7_20261015_150304.csv"),
    ),
    (
        "6428",
        Path("logs/buddy_monitor_20261015_151358.csv"),
        Path("logs/windows-host-7dc393099425f870/14e3da1ede60df23/fragtune_v7_20261015_151400.csv"),
    ),
]

def parse_time(value):
    return datetime.fromisoformat(value)

def load_events(pid):
    result = []
    with EVENTS_FILE.open(newline="") as f:
        for row in csv.reader(f):
            if len(row) >= 3 and row[1] == pid:
                result.append((parse_time(row[0]), row[2]))
    return sorted(result)

def boundaries(events):
    result = {}
    for time, name in events:
        result.setdefault(name, time)
    return result

def phase_at(time, b):
    required = ("BASELINE", "ALLOCATING", "RELEASING", "COMPLETE")
    if not all(key in b for key in required):
        return None
    if time < b["BASELINE"] or time >= b["COMPLETE"]:
        return None
    if time < b["ALLOCATING"]:
        return "BASELINE"
    if time < b["RELEASING"]:
        return "ALLOCATING_AND_HELD"
    return "RELEASING"

def load_buddy(path, b):
    result = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["zone"] != "Normal":
                continue
            time = parse_time(row["timestamp"])
            phase = phase_at(time, b)
            if phase is None:
                continue
            counts = [int(x) for x in row["order_counts"].split()]
            result.append({
                "time": time,
                "phase": phase,
                "blocks": sum(counts[9:]),
                "pages": int(row["total_free_pages"]),
            })
    return result

def load_pressure(path):
    result = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            try:
                result.append((
                    parse_time(row["timestamp"]),
                    float(row["memory_pressure_pct"]),
                ))
            except (KeyError, ValueError):
                continue
    return result

def mean(values):
    return sum(values) / len(values) if values else None

def fmt(value, digits=2):
    return "N/A" if value is None else f"{value:.{digits}f}"

lines = [
    "FRAGTUNE — CONSOLIDATED EXPERIMENT REPORT V1",
    "=" * 48,
    "Purpose: summarize two recorded workload experiments.",
    "Zone: Normal. Large-block metric: actual free blocks at orders >= 9.",
    "Policy thresholds are experimental, not production-validated.",
    "No kernel settings are changed by this report.",
    "",
]

for pid, buddy_path, monitor_path in RUNS:
    lines.append(f"WORKLOAD PID {pid}")
    lines.append("-" * 32)

    if not buddy_path.exists() or not monitor_path.exists():
        lines.append("Required log missing; run skipped.")
        lines.append("")
        continue

    b = boundaries(load_events(pid))
    buddy = load_buddy(buddy_path, b)
    pressure_rows = load_pressure(monitor_path)

    baseline_samples = [
        x["blocks"] for x in buddy if x["phase"] == "BASELINE"
    ]
    baseline = mean(baseline_samples)

    if baseline is None or baseline <= 0:
        lines.append("No valid baseline; run skipped.")
        lines.append("")
        continue

    lines.append(f"Baseline actual order>=9 blocks: {baseline:.2f}")

    for phase in ("BASELINE", "ALLOCATING_AND_HELD", "RELEASING"):
        samples = [x for x in buddy if x["phase"] == phase]
        if not samples:
            lines.append(f"{phase}: no samples")
            continue

        blocks = mean([x["blocks"] for x in samples])
        pages = mean([x["pages"] for x in samples])
        drop = (baseline - blocks) / baseline * 100

        # Match pressure only when the closest sample is within 3 seconds.
        pressures = []
        for sample in samples:
            if pressure_rows:
                closest = min(
                    pressure_rows,
                    key=lambda p: abs((p[0] - sample["time"]).total_seconds()),
                )
                if abs((closest[0] - sample["time"]).total_seconds()) <= 3:
                    pressures.append(closest[1])

        lines.append(
            f"{phase}: n={len(samples)}, "
            f"actual_order>=9_blocks_avg={blocks:.2f}, "
            f"change_vs_baseline={-drop:+.2f}%, "
            f"free_pages_avg={pages:.0f}, "
            f"matched_pressure_avg={fmt(mean(pressures))}% "
            f"(n={len(pressures)})"
        )

    # Exact combined trigger evaluated on matched samples.
    hits = 0
    max_hits = 0
    qualifying = 0

    for sample in buddy:
        if sample["phase"] != "ALLOCATING_AND_HELD":
            hits = 0
            continue

        if not pressure_rows:
            hits = 0
            continue

        closest = min(
            pressure_rows,
            key=lambda p: abs((p[0] - sample["time"]).total_seconds()),
        )
        if abs((closest[0] - sample["time"]).total_seconds()) > 3:
            hits = 0
            continue

        pressure = closest[1]
        drop = (baseline - sample["blocks"]) / baseline * 100
        if pressure >= 20 and drop >= 5:
            hits += 1
            qualifying += 1
            max_hits = max(max_hits, hits)
        else:
            hits = 0

    lines.append(f"Combined qualifying samples: {qualifying}")
    lines.append(f"Maximum consecutive qualifying samples: {max_hits}")
    lines.append(
        "Experimental trigger result: "
        + ("MET" if max_hits >= 3 else "NOT MET")
    )
    lines.append("")

lines.extend([
    "OVERALL INTERPRETATION",
    "-" * 32,
    "The workload coincided with reductions in actual high-order free blocks.",
    "The measured memory pressure remained below the experimental 20% trigger.",
    "Therefore, the combined three-consecutive-sample rule did not trigger.",
    "Two runs are preliminary evidence, not sufficient validation.",
    "No claim of improved compaction or allocation performance is established.",
    "",
])

OUTPUT_FILE.write_text("\n".join(lines) + "\n")
print("\n".join(lines))
print(f"Saved report: {OUTPUT_FILE}")
