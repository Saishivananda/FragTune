#!/usr/bin/env python3
"""Import-safe, read-only analysis of FragTune controlled-experiment CSVs.

This V2 analyzer deliberately leaves the historical ``analyze_experiments.py``
unchanged. It accepts both the current EVENT/SAMPLE schema and older sample-only
logs, ignores malformed numeric fields rather than failing an entire report,
and never writes or replaces an experiment log.
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from pathlib import Path
from typing import Any, Iterable, Optional

from counter_delta_analysis import find_counter_delta_columns, summarize_deltas


PHASES = ("BASELINE", "WORKLOAD", "RECOVERY")
METRICS = (
    "memory_pressure_pct",
    "blocks_at_or_above_order_9",
    "low_order_free_pages_pct",
)
DEFAULT_LOG_DIRECTORY = Path(__file__).resolve().parent.parent / "logs"


def normalized_field(row: dict[str, Any], key: str) -> str:
    """Return a safe stripped field value for normal and partially parsed rows."""
    return str(row.get(key) or "").strip()


def sample_rows(rows: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    """Return measurement rows from either supported historical CSV schema."""
    result = []
    for row in rows:
        record_type = normalized_field(row, "record_type")
        has_measurement = bool(normalized_field(row, "memory_pressure_pct"))
        if record_type == "SAMPLE" or (not record_type and has_measurement):
            result.append(row)
    return result


def finite_values(rows: Iterable[dict[str, str]], key: str) -> list[float]:
    """Parse finite numeric values and treat blanks or malformed values as absent."""
    values = []
    for row in rows:
        raw = row.get(key, "")
        try:
            value = float(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values.append(value)
    return values


def summarize_values(values: Iterable[float]) -> Optional[dict[str, float | int]]:
    """Return descriptive statistics, or None when a metric is unavailable."""
    collected = list(values)
    if not collected:
        return None
    return {
        "count": len(collected),
        "median": statistics.median(collected),
        "minimum": min(collected),
        "maximum": max(collected),
    }


def percent_change(
    baseline: Optional[dict[str, float | int]],
    comparison: Optional[dict[str, float | int]],
) -> Optional[float]:
    """Return the median relative change, handling missing and zero baselines."""
    if baseline is None or comparison is None:
        return None
    baseline_median = float(baseline["median"])
    if baseline_median == 0:
        return None
    return (float(comparison["median"]) - baseline_median) / baseline_median * 100


def analyze_rows(rows: Iterable[dict[str, str]]) -> dict[str, Any]:
    """Analyze one run's rows without performing file system writes."""
    measurements = sample_rows(rows)
    phases: dict[str, dict[str, Any]] = {}

    for phase in PHASES:
        phase_rows = [
            row for row in measurements
            if normalized_field(row, "phase") == phase
        ]
        phases[phase] = {
            "sample_count": len(phase_rows),
            "metrics": {
                metric: summarize_values(finite_values(phase_rows, metric))
                for metric in METRICS
            },
        }

    high_order = "blocks_at_or_above_order_9"
    baseline = phases["BASELINE"]["metrics"][high_order]
    workload = phases["WORKLOAD"]["metrics"][high_order]
    recovery = phases["RECOVERY"]["metrics"][high_order]
    counter_columns = find_counter_delta_columns(measurements)

    return {
        "measurement_count": len(measurements),
        "phases": phases,
        "baseline_relative_high_order_change_pct": {
            "workload": percent_change(baseline, workload),
            "recovery": percent_change(baseline, recovery),
        },
        "counter_deltas": {
            phase: {
                column: summarize_deltas(
                    [
                        row
                        for row in measurements
                        if normalized_field(row, "phase") == phase
                    ],
                    column,
                )
                for column in counter_columns
            }
            for phase in PHASES
        },
    }


def analyze_file(path: Path) -> dict[str, Any]:
    """Read and analyze one CSV, reporting a recoverable error in the result."""
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    except (OSError, UnicodeError, csv.Error) as exc:
        return {"path": str(path), "error": f"{type(exc).__name__}: {exc}"}

    result = analyze_rows(rows)
    result["path"] = str(path)
    return result


def _format_statistic(summary: Optional[dict[str, float | int]]) -> str:
    if summary is None:
        return "unavailable"
    return (
        f"n={summary['count']}, median={float(summary['median']):.2f}, "
        f"min={float(summary['minimum']):.2f}, "
        f"max={float(summary['maximum']):.2f}"
    )


def _format_percent(value: Optional[float]) -> str:
    return "unavailable" if value is None else f"{value:+.2f}%"


def render_analysis(analysis: dict[str, Any]) -> str:
    """Render an analysis dictionary as plain text without side effects."""
    lines = [f"Run: {analysis['path']}"]
    if "error" in analysis:
        lines.append(f"  unable to analyze: {analysis['error']}")
        return "\n".join(lines)

    lines.append(f"  measurement rows: {analysis['measurement_count']}")
    for phase in PHASES:
        phase_data = analysis["phases"][phase]
        lines.append(f"  {phase} (samples={phase_data['sample_count']})")
        for metric in METRICS:
            lines.append(
                f"    {metric}: "
                f"{_format_statistic(phase_data['metrics'][metric])}"
            )

    changes = analysis["baseline_relative_high_order_change_pct"]
    lines.extend(
        (
            "  Baseline-relative median order-9+ block change:",
            f"    WORKLOAD: {_format_percent(changes['workload'])}",
            f"    RECOVERY: {_format_percent(changes['recovery'])}",
        )
    )

    counter_deltas = analysis["counter_deltas"]
    if not any(counter_deltas[phase] for phase in PHASES):
        lines.append("  Counter deltas: no compact_/thp_ delta columns found")
    else:
        lines.append("  Counter deltas (sample-to-sample; may cross phases):")
        for phase in PHASES:
            if not counter_deltas[phase]:
                continue
            lines.append(f"    {phase}:")
            for column, summary in counter_deltas[phase].items():
                lines.append(
                    f"      {column}: recorded={summary['recorded']}, "
                    f"positive={summary['positive']}, zero={summary['zero']}, "
                    f"negative={summary['negative']}, missing={summary['missing']}, "
                    f"sum={summary['recorded_delta_sum']}"
                )
    return "\n".join(lines)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        type=Path,
        nargs="*",
        help="specific controlled-experiment CSV files to analyze",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=DEFAULT_LOG_DIRECTORY,
        help="search this directory when no paths are supplied (default: logs)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    paths = args.paths or sorted(args.log_dir.glob("controlled_experiment_*.csv"))
    if not paths:
        print("No controlled-experiment CSV files found; nothing was written.")
        return 1

    print("FragTune controlled-experiment analysis V2 (read-only)")
    print("Results are descriptive; they do not establish fragmentation or causality.")
    errors = 0
    for path in paths:
        analysis = analyze_file(path)
        print()
        print(render_analysis(analysis))
        errors += "error" in analysis

    print("\nNo experiment logs or kernel interfaces were written.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
