#!/usr/bin/env python3
"""Replay saved or synthetic telemetry through FragTune V6 in dry-run mode."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any, Optional

from controller_v6 import AdaptivePolicy, Telemetry


SIGNALS = {
    "pressure_pct": "pressure_pct",
    "high_order_loss_pct": "high_order_loss_pct",
    "low_order_share_pct": "low_order_share_pct",
    "thp_demand_score": "thp_demand_score",
    "compaction_cost_score": "compaction_cost_score",
}


def parse_value(raw: Any) -> Optional[float]:
    """Parse a finite number; blank, malformed, and nonfinite values are missing."""
    if raw is None or not str(raw).strip():
        return None
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def load_trace(path: Path) -> list[dict[str, Optional[float]]]:
    """Read one CSV trace using controller signal column names."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("trace has no CSV header")
        missing = sorted(set(SIGNALS) - set(reader.fieldnames))
        if missing:
            raise ValueError("trace lacks required columns: " + ", ".join(missing))
        return [
            {column: parse_value(row.get(column)) for column in SIGNALS}
            for row in reader
        ]


def replay_trace(rows: list[dict[str, Optional[float]]]) -> dict[str, Any]:
    """Replay a trace with fresh state and verify every response is dry-run."""
    policy = AdaptivePolicy()
    outputs = []
    for index, row in enumerate(rows, start=1):
        sample = Telemetry(**row)
        result = policy.update(sample)
        if result.get("action") != "NO_KERNEL_WRITE":
            raise AssertionError("V6 emitted a non-dry-run action")
        outputs.append({
            "sample": index,
            "input": row,
            **result,
        })

    counts: dict[str, int] = {}
    for output in outputs:
        counts[output["mode"]] = counts.get(output["mode"], 0) + 1
    transitions = [
        output for output in outputs if output["state"] == "MODE_CHANGED"
    ]
    missing = sum(output["score"] is None for output in outputs)
    return {
        "sample_count": len(outputs),
        "mode_sample_counts": counts,
        "transition_count": len(transitions),
        "transitions": [
            {
                "sample": output["sample"],
                "mode": output["mode"],
                "reason": output["reason"],
            }
            for output in transitions
        ],
        "missing_or_invalid_sample_count": missing,
        "kernel_writes": 0,
        "outputs": outputs,
    }


def synthetic_traces() -> dict[str, list[dict[str, Optional[float]]]]:
    """Return deterministic policy scenarios, clearly marked as synthetic."""
    def row(value: float, cost: float = 10.0) -> dict[str, float]:
        d = {name: value for name in SIGNALS}
        d["compaction_cost_score"] = cost
        return d

    missing = row(90.0)
    missing["thp_demand_score"] = None
    return {
        "low-and-hysteresis": [row(10), row(40), row(35), row(35)],
        "upward-dwell-and-stepwise-modes": [row(100) for _ in range(6)],
        "downward-dwell-and-stepwise-modes": [
            *[row(100) for _ in range(6)],
            *[row(10) for _ in range(6)],
        ],
        "missing-data-resets-dwell": [
            row(100), row(100), missing, row(100), row(100), row(100),
        ],
    }


def summarize_suite(
    runs: list[tuple[str, dict[str, Any]]],
    source_kind: str,
) -> dict[str, Any]:
    """Summarize named replays without combining distinct traces."""
    return {
        "source_kind": source_kind,
        "run_count": len(runs),
        "runs": [
            {"name": name, **summary}
            for name, summary in runs
        ],
        "kernel_writes": 0,
        "interpretation": (
            "Offline policy behavior only. Scores depend on supplied signals; "
            "synthetic traces are logic checks, not measured Linux evidence."
        ),
    }


def render_report(report: dict[str, Any]) -> str:
    lines = [
        "FragTune V6 offline replay (dry-run)",
        f"Trace type: {report['source_kind']}",
        f"Runs: {report['run_count']}",
    ]
    for run in report["runs"]:
        lines.extend((
            "",
            (
                f"{run['name']}: {run['sample_count']} samples; "
                f"{run['transition_count']} transitions; "
                f"{run['missing_or_invalid_sample_count']} missing/invalid; "
                f"{run['kernel_writes']} kernel writes"
            ),
            f"  mode samples: {run['mode_sample_counts']}",
        ))
        for transition in run["transitions"]:
            lines.append(
                f"  sample {transition['sample']}: {transition['reason']}"
            )
    lines.extend(("", report["interpretation"]))
    return "\n".join(lines)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        type=Path,
        nargs="*",
        help="CSV files with all five V6 signal columns",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print replay details as JSON instead of a compact report",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    if args.paths:
        runs = []
        for path in args.paths:
            rows = load_trace(path)
            runs.append((str(path), replay_trace(rows)))
        report = summarize_suite(runs, "recorded CSV")
    else:
        runs = [
            (name, replay_trace(rows))
            for name, rows in synthetic_traces().items()
        ]
        report = summarize_suite(runs, "synthetic policy scenarios")

    print(json.dumps(report, indent=2) if args.json else render_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
