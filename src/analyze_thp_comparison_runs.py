#!/usr/bin/env python3
"""Read-only, repeated-run analysis for FragTune THP comparison JSON logs.

The input counters are global kernel observations. This analyzer therefore
describes recorded differences only; it does not attribute counter changes to
FragTune or establish an actuation benefit. It never writes a result file.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path
from typing import Any, Iterable, Optional


MODES = ("ordinary", "thp")
DEFAULT_LOG_DIRECTORY = Path(__file__).resolve().parent.parent / "logs"
METRICS = {
    "AnonHugePages during mapping (KiB)": (
        "during", "meminfo_kib", "AnonHugePages",
    ),
    "thp_fault_alloc delta during phase": (
        "during_deltas", "vmstat", "thp_fault_alloc",
    ),
    "thp_fault_fallback delta during phase": (
        "during_deltas", "vmstat", "thp_fault_fallback",
    ),
    "compact_stall delta during phase": (
        "during_deltas", "vmstat", "compact_stall",
    ),
    "compact_success delta during phase": (
        "during_deltas", "vmstat", "compact_success",
    ),
    "khugepaged pages_collapsed delta during phase": (
        "during_deltas", "khugepaged_pages_collapsed",
    ),
}
MEMORY_AVAILABLE = ("before", "meminfo_kib", "MemAvailable")


def finite_number(value: Any) -> Optional[float]:
    """Return finite numeric data, treating missing or malformed values as absent."""
    if isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


def value_at(record: dict[str, Any], path: tuple[str, ...]) -> Optional[float]:
    """Safely obtain a finite number from a nested result record."""
    current: Any = record
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return finite_number(current)


def summarize(values: Iterable[Optional[float]]) -> Optional[dict[str, float | int]]:
    """Describe finite values, returning None when no measurement is available."""
    collected = [value for value in values if value is not None]
    if not collected:
        return None
    return {
        "count": len(collected),
        "median": statistics.median(collected),
        "minimum": min(collected),
        "maximum": max(collected),
    }


def normalize_result(path: Path, payload: Any) -> tuple[Optional[dict[str, Any]], str]:
    """Validate one read-only probe record before including it in a comparison."""
    if not isinstance(payload, dict):
        return None, "top-level JSON value is not an object"
    if payload.get("kernel_interfaces_written") is not False:
        return None, "kernel_interfaces_written is not explicitly false"

    config = payload.get("configuration")
    if not isinstance(config, dict):
        return None, "configuration is missing or invalid"
    size_mib = finite_number(config.get("size_mib"))
    hold_seconds = finite_number(config.get("hold_seconds"))
    if (
        size_mib is None
        or size_mib <= 0
        or not size_mib.is_integer()
        or hold_seconds is None
        or hold_seconds < 0
    ):
        return None, "configuration size_mib or hold_seconds is invalid"

    phases = payload.get("phases")
    if not isinstance(phases, list):
        return None, "phases is missing or invalid"
    by_mode = {}
    for phase in phases:
        if not isinstance(phase, dict):
            return None, "phase is not an object"
        mode = phase.get("mode")
        if mode not in MODES or mode in by_mode:
            return None, "expected one ordinary and one thp phase"
        if phase.get("status") != "COMPLETED":
            return None, f"{mode} phase was not completed"
        by_mode[mode] = phase
    if set(by_mode) != set(MODES):
        return None, "expected one ordinary and one thp phase"

    return {
        "path": str(path),
        "created_at": payload.get("created_at"),
        "configuration": {
            "size_mib": int(size_mib),
            "hold_seconds": hold_seconds,
        },
        "phases": by_mode,
    }, ""


def analyze_payloads(
    records: Iterable[tuple[Path, Any]],
) -> dict[str, Any]:
    """Analyze already-loaded JSON records without file-system side effects."""
    accepted = []
    skipped = []
    for path, payload in records:
        normalized, reason = normalize_result(path, payload)
        if normalized is None:
            skipped.append({"path": str(path), "reason": reason})
        else:
            accepted.append(normalized)

    grouped: dict[tuple[int, float], list[dict[str, Any]]] = {}
    for result in accepted:
        config = result["configuration"]
        key = (config["size_mib"], config["hold_seconds"])
        grouped.setdefault(key, []).append(result)

    groups = []
    for (size_mib, hold_seconds), runs in sorted(grouped.items()):
        metrics = {}
        for label, path in METRICS.items():
            ordinary = [
                value_at(run["phases"]["ordinary"], path) for run in runs
            ]
            thp = [value_at(run["phases"]["thp"], path) for run in runs]
            paired = [
                thp_value - ordinary_value
                for ordinary_value, thp_value in zip(ordinary, thp)
                if ordinary_value is not None and thp_value is not None
            ]
            metrics[label] = {
                "ordinary": summarize(ordinary),
                "thp": summarize(thp),
                "thp_minus_ordinary": summarize(paired),
            }

        groups.append({
            "configuration": {
                "size_mib": size_mib,
                "hold_seconds": hold_seconds,
            },
            "run_count": len(runs),
            "run_paths": [run["path"] for run in runs],
            "environment": {
                "ordinary_before_memavailable_kib": summarize(
                    value_at(run["phases"]["ordinary"], MEMORY_AVAILABLE)
                    for run in runs
                ),
                "thp_before_memavailable_kib": summarize(
                    value_at(run["phases"]["thp"], MEMORY_AVAILABLE)
                    for run in runs
                ),
            },
            "metrics": metrics,
        })

    return {
        "accepted_run_count": len(accepted),
        "skipped": skipped,
        "groups": groups,
    }


def analyze_paths(paths: Iterable[Path]) -> dict[str, Any]:
    """Load and analyze JSON paths, retaining read/parse failures as skipped."""
    records = []
    skipped = []
    for path in paths:
        try:
            with path.open(encoding="utf-8") as handle:
                records.append((path, json.load(handle)))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            skipped.append({
                "path": str(path),
                "reason": f"{type(exc).__name__}: {exc}",
            })
    analysis = analyze_payloads(records)
    analysis["skipped"] = skipped + analysis["skipped"]
    return analysis


def format_summary(summary: Optional[dict[str, float | int]]) -> str:
    """Format a statistic summary without concealing unavailable values."""
    if summary is None:
        return "unavailable"
    return (
        f"n={summary['count']}, median={float(summary['median']):.2f}, "
        f"min={float(summary['minimum']):.2f}, "
        f"max={float(summary['maximum']):.2f}"
    )


def render_analysis(analysis: dict[str, Any]) -> str:
    """Render a human-readable analysis without writing an output artifact."""
    lines = [
        "FragTune repeated THP comparison analysis (read-only)",
        (
            f"Accepted runs: {analysis['accepted_run_count']}; "
            f"skipped: {len(analysis['skipped'])}"
        ),
    ]
    for skipped in analysis["skipped"]:
        lines.append(f"  skipped {skipped['path']}: {skipped['reason']}")

    for group in analysis["groups"]:
        config = group["configuration"]
        lines.extend((
            "",
            (
                f"Configuration: {config['size_mib']} MiB, "
                f"{config['hold_seconds']:.2f}s hold "
                f"(runs={group['run_count']})"
            ),
            (
                "  MemAvailable before ordinary phase (KiB): "
                f"{format_summary(group['environment']['ordinary_before_memavailable_kib'])}"
            ),
            (
                "  MemAvailable before THP phase (KiB): "
                f"{format_summary(group['environment']['thp_before_memavailable_kib'])}"
            ),
        ))
        for label, metric in group["metrics"].items():
            lines.extend((
                f"  {label}:",
                f"    ordinary: {format_summary(metric['ordinary'])}",
                f"    THP: {format_summary(metric['thp'])}",
                (
                    "    THP minus ordinary: "
                    f"{format_summary(metric['thp_minus_ordinary'])}"
                ),
            ))

    lines.extend((
        "",
        (
            "Interpretation: phase counters are global observations and may "
            "include unrelated activity. Different configurations are not "
            "combined. This report does not establish causality, fragmentation, "
            "controller effectiveness, or actuation readiness."
        ),
        "No logs or kernel interfaces were written.",
    ))
    return "\n".join(lines)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        type=Path,
        nargs="*",
        help="specific THP comparison JSON files to analyze",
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
    paths = args.paths or sorted(args.log_dir.glob("thp_comparison_*.json"))
    if not paths:
        print("No THP comparison JSON files found; nothing was written.")
        return 1

    analysis = analyze_paths(paths)
    print(render_analysis(analysis))
    return 0 if analysis["accepted_run_count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
