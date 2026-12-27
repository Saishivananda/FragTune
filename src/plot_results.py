#!/usr/bin/env python3
"""Generate evaluation figures (SVG, with optional matplotlib PNG) from real logs.

Reads paired-trials JSON and adaptive monitor CSVs from logs/ and writes:
  - docs/figures/four_arm_comparison.svg
  - docs/figures/adaptive_timeseries.svg
Prints a clear "no data yet" message when paired-trial data is absent.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Optional


DEFAULT_LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
DEFAULT_FIG_DIR = Path(__file__).resolve().parent.parent / "docs" / "figures"


def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def render_four_arm_svg(by_arm: dict[str, dict[str, Any]], out_path: Path) -> None:
    """Render a grouped bar chart SVG comparing the four policies."""
    arms = [a for a in ("static-0", "static-default", "static-80", "adaptive") if a in by_arm and by_arm[a].get("trial_count", 0) > 0]
    w, h = 760, 320
    pad_l, pad_r, pad_t, pad_b = 60, 20, 45, 55
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    lats = [(by_arm[a].get("latency_ms") or {}).get("median") or 0.0 for a in arms]
    thps = [((by_arm[a].get("thp_success_rate") or {}).get("median") or 0.0) * 100.0 for a in arms]
    cpus = [(by_arm[a].get("compaction_cpu_seconds") or {}).get("median") or 0.0 for a in arms]

    max_lat = max([1.0] + lats)
    max_cpu = max([0.1] + cpus)
    group_w = plot_w / max(1, len(arms))
    bar_w = max(12.0, (group_w - 24.0) / 3.0)

    bars = []
    for idx, arm in enumerate(arms):
        gx = pad_l + idx * group_w + 12.0
        vals = [
            (thps[idx] / 100.0, f"{thps[idx]:.0f}%", "#22c55e"),
            (lats[idx] / max_lat, f"{lats[idx]:.1f}ms", "#38bdf8"),
            (cpus[idx] / max_cpu, f"{cpus[idx]:.2f}s", "#f59e0b"),
        ]
        for b_idx, (norm, label, color) in enumerate(vals):
            bh = max(2.0, norm * plot_h)
            x = gx + b_idx * (bar_w + 4.0)
            y = pad_t + plot_h - bh
            bars.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{color}" rx="2"/>')
            bars.append(f'<text x="{x + bar_w/2:.1f}" y="{y - 4:.1f}" fill="#e2e8f0" font-size="9" text-anchor="middle">{label}</text>')
        bars.append(f'<text x="{gx + bar_w*1.5 + 4:.1f}" y="{h - 24}" fill="#cbd5e1" font-size="11" text-anchor="middle">{arm}</text>')

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" style="background:#0f172a;font-family:sans-serif">'
        f'<text x="{w/2:.0f}" y="24" fill="#f8fafc" font-size="14" font-weight="bold" text-anchor="middle">Four-Arm Evaluation: THP Success (Green), Latency (Blue), Compaction CPU (Amber)</text>'
        f'<line x1="{pad_l}" y1="{pad_t+plot_h}" x2="{w-pad_r}" y2="{pad_t+plot_h}" stroke="#475569"/>'
        + "".join(bars)
        + "</svg>\n"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")


def render_adaptive_timeseries_svg(csv_path: Path, out_path: Path) -> bool:
    """Render score, mode, and actuator proactiveness over time from a monitor CSV."""
    with csv_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    points = []
    for r in rows:
        t = _safe_float(r.get("elapsed_seconds"))
        if t is None:
            continue
        points.append({
            "t": t,
            "score": _safe_float(r.get("score")),
            "mode": (r.get("mode") or "LOW").strip(),
            "sysctl": _safe_float(r.get("actuator_value")),
        })
    if len(points) < 2:
        return False

    w, h = 760, 280
    pad_l, pad_r, pad_t, pad_b = 50, 20, 40, 45
    pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
    t_min, t_max = points[0]["t"], max(points[-1]["t"], points[0]["t"] + 1.0)

    def xy(t: float, v: float) -> tuple[float, float]:
        x = pad_l + ((t - t_min) / (t_max - t_min)) * pw
        y = pad_t + ph - (min(100.0, max(0.0, v)) / 100.0) * ph
        return x, y

    score_pts = [(p["t"], p["score"]) for p in points if p["score"] is not None]
    score_d = " ".join(f"{'M' if i == 0 else 'L'}{xy(t, s)[0]:.1f},{xy(t, s)[1]:.1f}" for i, (t, s) in enumerate(score_pts))
    sys_pts = [(p["t"], p["sysctl"]) for p in points if p["sysctl"] is not None]
    sys_d = " ".join(f"{'M' if i == 0 else 'L'}{xy(t, s)[0]:.1f},{xy(t, s)[1]:.1f}" for i, (t, s) in enumerate(sys_pts))

    mode_map = {"LOW": 15.0, "MEDIUM": 50.0, "HIGH": 85.0}
    mode_d = " ".join(f"{'M' if i == 0 else 'L'}{xy(p['t'], mode_map.get(p['mode'], 15.0))[0]:.1f},{xy(p['t'], mode_map.get(p['mode'], 15.0))[1]:.1f}" for i, p in enumerate(points))

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" style="background:#0f172a;font-family:sans-serif">'
        f'<text x="{w/2:.0f}" y="22" fill="#f8fafc" font-size="13" font-weight="bold" text-anchor="middle">Adaptive Controller Trace ({csv_path.name}): Score (Amber), Mode (Green), Sysctl (Cyan)</text>'
        f'<line x1="{pad_l}" y1="{pad_t+ph}" x2="{w-pad_r}" y2="{pad_t+ph}" stroke="#475569"/>'
        f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t+ph}" stroke="#475569"/>'
        f'<path d="{mode_d}" fill="none" stroke="#22c55e" stroke-width="2" stroke-dasharray="3 3"/>'
        + (f'<path d="{sys_d}" fill="none" stroke="#38bdf8" stroke-width="2"/>' if sys_d else "")
        + (f'<path d="{score_d}" fill="none" stroke="#f59e0b" stroke-width="2.2"/>' if score_d else "")
        + f'<text x="{pad_l}" y="{h-14}" fill="#94a3b8" font-size="10">0s</text>'
        + f'<text x="{w-pad_r}" y="{h-14}" fill="#94a3b8" font-size="10" text-anchor="end">{t_max:.0f}s</text>'
        + "</svg>\n"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")
    return True


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_FIG_DIR)
    args = parser.parse_args(argv)

    paired_files = sorted(args.log_dir.glob("paired_trials_*.json"))
    if not paired_files:
        print("no data yet: no paired_trials_*.json found in", args.log_dir)
    else:
        payload = json.loads(paired_files[-1].read_text(encoding="utf-8"))
        by_arm = (payload.get("comparison") or {}).get("by_arm")
        if not by_arm:
            print("no data yet: paired_trials JSON does not contain 4-arm comparison data")
        else:
            out_bar = args.out_dir / "four_arm_comparison.svg"
            render_four_arm_svg(by_arm, out_bar)
            print("Saved:", out_bar)

    monitor_files = sorted(args.log_dir.glob("controller_v6_observe_*.csv"))
    if not monitor_files:
        print("no data yet: no controller_v6_observe_*.csv found in", args.log_dir)
    else:
        out_ts = args.out_dir / "adaptive_timeseries.svg"
        if render_adaptive_timeseries_svg(monitor_files[-1], out_ts):
            print("Saved:", out_ts)
        else:
            print("no data yet: monitor CSV has fewer than 2 valid rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
