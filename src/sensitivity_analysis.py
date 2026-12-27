#!/usr/bin/env python3
"""Weight and threshold sensitivity analysis over recorded FragTune monitor CSVs.

Replays recorded controller_v6_observe_*.csv logs through AdaptivePolicy with
weights and thresholds perturbed by +/-20%, matching the run's starting mode
(MEDIUM when --apply was used, LOW otherwise), and writes docs/sensitivity.md.
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
from typing import Any, Optional

from controller_v6 import (
    AdaptivePolicy,
    COST_BRAKE_THRESHOLD,
    DOWN_HIGH,
    DOWN_MEDIUM,
    Telemetry,
    UP_HIGH,
    UP_MEDIUM,
    WEIGHTS,
)


def _parse_opt(val: Any) -> Optional[float]:
    if val is None or not str(val).strip():
        return None
    try:
        num = float(str(val).strip())
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def load_monitor_telemetry(csv_path: Path) -> tuple[list[Telemetry], str]:
    """Return (samples, inferred_initial_mode) from a recorded monitor CSV."""
    with csv_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    samples: list[Telemetry] = []
    initial_mode = "LOW"
    if rows:
        first_status = (rows[0].get("actuator_status") or "").strip()
        first_mode = (rows[0].get("mode") or "LOW").strip()
        if first_status != "DISABLED" and first_mode in AdaptivePolicy.MODES:
            initial_mode = first_mode
    for r in rows:
        samples.append(Telemetry(
            pressure_pct=_parse_opt(r.get("memory_pressure_pct")),
            high_order_loss_pct=_parse_opt(r.get("high_order_loss_pct")),
            low_order_share_pct=_parse_opt(r.get("low_order_free_pages_pct")),
            thp_demand_score=_parse_opt(r.get("thp_demand_score")),
            compaction_cost_score=_parse_opt(r.get("compaction_cost_score")),
        ))
    return samples, initial_mode


def _normalized_weights(overrides: dict[str, float]) -> dict[str, float]:
    w = dict(WEIGHTS)
    w.update(overrides)
    total = sum(w.values())
    return {k: v / total for k, v in w.items()}


def sensitivity_configs() -> list[tuple[str, dict[str, Any]]]:
    return [
        ("baseline", {}),
        ("pressure_weight_+20%", {"weights": _normalized_weights({"pressure": WEIGHTS["pressure"] * 1.2})}),
        ("pressure_weight_-20%", {"weights": _normalized_weights({"pressure": WEIGHTS["pressure"] * 0.8})}),
        ("loss_weight_+20%", {"weights": _normalized_weights({"high_order_loss": WEIGHTS["high_order_loss"] * 1.2})}),
        ("loss_weight_-20%", {"weights": _normalized_weights({"high_order_loss": WEIGHTS["high_order_loss"] * 0.8})}),
        ("thresholds_+20%", {
            "up_medium": UP_MEDIUM * 1.2,
            "down_medium": DOWN_MEDIUM * 1.2,
            "up_high": UP_HIGH * 1.2,
            "down_high": DOWN_HIGH * 1.2,
        }),
        ("thresholds_-20%", {
            "up_medium": UP_MEDIUM * 0.8,
            "down_medium": DOWN_MEDIUM * 0.8,
            "up_high": UP_HIGH * 0.8,
            "down_high": DOWN_HIGH * 0.8,
        }),
        ("cost_brake_+20%", {"cost_brake_threshold": COST_BRAKE_THRESHOLD * 1.2}),
        ("cost_brake_-20%", {"cost_brake_threshold": COST_BRAKE_THRESHOLD * 0.8}),
    ]


def ablation_configs() -> list[tuple[str, dict[str, Any]]]:
    """Drop-one-signal ablation configs (re-normalizing remaining weights to 1.0)."""
    return [
        ("drop_pressure", {"weights": _normalized_weights({"pressure": 0.0})}),
        ("drop_high_order_loss", {"weights": _normalized_weights({"high_order_loss": 0.0})}),
        ("drop_low_order_share", {"weights": _normalized_weights({"low_order_share": 0.0})}),
        ("drop_thp_demand", {"weights": _normalized_weights({"thp_demand": 0.0})}),
        ("drop_compaction_cost_brake", {"cost_brake_threshold": 101.0}),
    ]


def run_sensitivity(
    log_dir: Path,
    pattern: str = "controller_v6_observe_*.csv",
    include_ablation: bool = True,
) -> dict[str, Any]:
    csvs = sorted(log_dir.glob(pattern))
    results: list[dict[str, Any]] = []
    configs = sensitivity_configs() + (ablation_configs() if include_ablation else [])
    evaluated_files = 0
    skipped_files = 0

    for csv_path in csvs:
        samples, initial_mode = load_monitor_telemetry(csv_path)
        valid_count = sum(
            1 for s in samples
            if None not in (s.pressure_pct, s.high_order_loss_pct, s.low_order_share_pct, s.thp_demand_score, s.compaction_cost_score)
        )
        if valid_count == 0:
            skipped_files += 1
            continue
        evaluated_files += 1
        baseline_modes: Optional[list[str]] = None
        for label, kwargs in configs:
            policy = AdaptivePolicy(initial_mode=initial_mode, **kwargs)
            changes = 0
            modes: dict[str, int] = {}
            trace: list[str] = []
            for s in samples:
                res = policy.update(s)
                if res["state"] == "MODE_CHANGED":
                    changes += 1
                modes[res["mode"]] = modes.get(res["mode"], 0) + 1
                trace.append(res["mode"])
            if label == "baseline":
                baseline_modes = trace
            diff_samples = (
                sum(1 for a, b in zip(trace, baseline_modes) if a != b)
                if baseline_modes is not None
                else 0
            )
            results.append({
                "file": csv_path.name,
                "initial_mode": initial_mode,
                "total_samples": len(samples),
                "valid_samples": valid_count,
                "perturbation": label,
                "mode_changes": changes,
                "mode_counts": modes,
                "samples_differing_from_baseline": diff_samples,
            })
    return {
        "pattern": pattern,
        "total_csvs_matched": len(csvs),
        "evaluated_csvs": evaluated_files,
        "skipped_csvs_missing_interval_signals": skipped_files,
        "rows": results,
    }


def _aggregate_by_perturbation(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        p = r["perturbation"]
        if p not in agg:
            agg[p] = {
                "perturbation": p,
                "files": 0,
                "total_samples": 0,
                "valid_samples": 0,
                "mode_changes": 0,
                "differing_samples": 0,
                "LOW": 0,
                "MEDIUM": 0,
                "HIGH": 0,
            }
        e = agg[p]
        e["files"] += 1
        e["total_samples"] += r.get("total_samples", 0)
        e["valid_samples"] += r.get("valid_samples", 0)
        e["mode_changes"] += r.get("mode_changes", 0)
        e["differing_samples"] += r.get("samples_differing_from_baseline", 0)
        mc = r.get("mode_counts", {})
        for m in ("LOW", "MEDIUM", "HIGH"):
            e[m] += mc.get(m, 0)
    return list(agg.values())


def render_markdown(report: dict[str, Any] | list[dict[str, Any]]) -> str:
    if isinstance(report, list):
        rows = report
        meta = {"pattern": "controller_v6_observe_*.csv", "total_csvs_matched": 0, "evaluated_csvs": 0, "skipped_csvs_missing_interval_signals": 0}
    else:
        rows = report.get("rows", [])
        meta = report

    lines = [
        "# FragTune Weight, Threshold & Signal-Ablation Sensitivity Analysis",
        "",
        f"Replays recorded `{meta['pattern']}` logs (matched `{meta['total_csvs_matched']}` files: "
        f"`{meta['evaluated_csvs']}` with all 5 valid V6 inputs, `{meta['skipped_csvs_missing_interval_signals']}` "
        "skipped because pre-T1 static/read-only runs omitted `--enable-interval-signals`).",
        "",
        "## Aggregate Summary (+/-20% Perturbations & Drop-One-Signal Ablation)",
        "",
        "| Perturbation / Ablation | Files | Valid Samples | Total Mode Changes | LOW | MEDIUM | HIGH | Differing vs Baseline |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    agg = _aggregate_by_perturbation(rows)
    if not agg:
        lines.append("| *(none)* | 0 | 0 | 0 | 0 | 0 | 0 | 0 (0.0%) |")
    else:
        for a in agg:
            tot = max(1, a["total_samples"])
            pct = 100.0 * a["differing_samples"] / tot
            lines.append(
                f"| `{a['perturbation']}` | {a['files']} | {a['valid_samples']} | {a['mode_changes']} | "
                f"{a['LOW']} | {a['MEDIUM']} | {a['HIGH']} | {a['differing_samples']} ({pct:.1f}%) |"
            )

    lines.extend([
        "",
        "## Per-Log Replay Details",
        "",
        "| Log File | Start Mode | Valid Samples | Perturbation | Mode Changes | Mode Counts |",
        "| --- | --- | ---: | --- | ---: | --- |",
    ])
    if not rows:
        lines.append("| *(none)* | - | 0 | baseline | 0 | No recorded CSVs had all 5 valid inputs |")
    else:
        for r in rows:
            lines.append(
                f"| `{r['file']}` | {r['initial_mode']} | {r['valid_samples']} | `{r['perturbation']}` | "
                f"{r['mode_changes']} | `{r['mode_counts']}` |"
            )
    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", type=Path, default=Path(__file__).resolve().parent.parent / "logs")
    parser.add_argument("--pattern", default="controller_v6_observe_*.csv", help="glob pattern for monitor CSVs")
    parser.add_argument("--out-file", type=Path, default=Path(__file__).resolve().parent.parent / "docs" / "sensitivity.md")
    args = parser.parse_args(argv)

    report = run_sensitivity(args.log_dir, pattern=args.pattern)
    md = render_markdown(report)
    args.out_file.parent.mkdir(parents=True, exist_ok=True)
    args.out_file.write_text(md, encoding="utf-8")
    print(f"Sensitivity report written to {args.out_file} ({len(report['rows'])} rows across {report['evaluated_csvs']} evaluated CSVs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
