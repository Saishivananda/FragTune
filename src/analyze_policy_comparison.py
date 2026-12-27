#!/usr/bin/env python3
"""Read-only five-arm comparison analyzer for FragTune monitor CSVs and workload JSONs.

Compares static-0, static-default, static-80, adaptive V6, and adaptive V7
with median, min-max range, THP success rate, compaction CPU cost, and paired
Wilcoxon signed-rank tests against static-default.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import random
import statistics
from pathlib import Path
from typing import Any, Iterable, Optional


ARMS = ("static-0", "static-default", "static-80", "adaptive", "adaptive-v7")


def _finite_float(value: Any) -> Optional[float]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _summarize_numbers(values: Iterable[Optional[float]]) -> Optional[dict[str, float | int]]:
    nums = [v for v in values if v is not None]
    if not nums:
        return None
    return {
        "count": len(nums),
        "median": round(statistics.median(nums), 3),
        "minimum": round(min(nums), 3),
        "maximum": round(max(nums), 3),
    }


def thp_success_rate(alloc: Optional[int], fallback: Optional[int]) -> Optional[float]:
    """Return thp_fault_alloc / (thp_fault_alloc + thp_fault_fallback), or None."""
    if alloc is None or fallback is None or alloc < 0 or fallback < 0:
        return None
    total = alloc + fallback
    if total == 0:
        return None
    return round(alloc / total, 4)


def bootstrap_median_diff_ci(
    a: list[float],
    b: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 42,
) -> Optional[dict[str, float | int]]:
    """Stdlib-only seeded percentile bootstrap 95% CI of median(a_i - b_i)."""
    if len(a) != len(b):
        raise ValueError("Paired samples must have equal length")
    diffs = [x - y for x, y in zip(a, b)]
    n = len(diffs)
    if n == 0:
        return None
    median_diff = round(statistics.median(diffs), 4)
    rng = random.Random(seed)
    boots = sorted(statistics.median(rng.choices(diffs, k=n)) for _ in range(n_boot))
    lo_idx = int(0.025 * (n_boot - 1))
    hi_idx = int(0.975 * (n_boot - 1))
    return {
        "median_diff": median_diff,
        "ci_95_low": round(boots[lo_idx], 4),
        "ci_95_high": round(boots[hi_idx], 4),
        "n_boot": n_boot,
        "seed": seed,
    }


def holm_bonferroni(p_values: list[float]) -> list[float]:
    """Return Holm-Bonferroni step-down adjusted p-values in original order."""
    m = len(p_values)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [1.0] * m
    prev = 0.0
    for rank, orig_idx in enumerate(order):
        raw = float(p_values[orig_idx])
        cand = min(1.0, (m - rank) * raw)
        cand = max(cand, prev)
        prev = cand
        adjusted[orig_idx] = round(cand, 6)
    return adjusted


def exact_wilcoxon_signed_rank(a: list[float], b: list[float]) -> dict[str, Any]:
    """Stdlib-only exact two-sided Wilcoxon signed-rank test on paired samples.

    Drops zero differences for the rank test. Returns exact p-value for n <= 15,
    rank-biserial correlation effect size, and seeded bootstrap 95% CI of the
    median paired difference (a - b).
    """
    if len(a) != len(b):
        raise ValueError("Paired samples must have equal length")
    ci = bootstrap_median_diff_ci(a, b)
    diffs = [x - y for x, y in zip(a, b) if x != y]
    n = len(diffs)
    if n == 0:
        return {
            "test": "wilcoxon_signed_rank",
            "n_nonzero": 0,
            "w_stat": None,
            "p_value": 1.0,
            "rank_biserial": 0.0,
            "median_diff": ci["median_diff"] if ci else 0.0,
            "ci_95_low": ci["ci_95_low"] if ci else 0.0,
            "ci_95_high": ci["ci_95_high"] if ci else 0.0,
            "significant_at_0_05": False,
            "note": "All paired differences are zero; difference is not statistically significant.",
        }

    abs_diffs = sorted((abs(d), i) for i, d in enumerate(diffs))
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs_diffs[j + 1][0] == abs_diffs[i][0]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            ranks[abs_diffs[k][1]] = avg_rank
        i = j + 1

    w_plus = sum(r for d, r in zip(diffs, ranks) if d > 0)
    w_minus = sum(r for d, r in zip(diffs, ranks) if d < 0)
    w_stat = min(w_plus, w_minus)
    total_rank_sum = n * (n + 1) / 2.0
    rank_biserial = round((w_plus - w_minus) / total_rank_sum, 4) if total_rank_sum > 0 else 0.0

    if n <= 15:
        total_outcomes = 1 << n
        extreme = 0
        for signs in itertools.product((-1, 1), repeat=n):
            wp = sum(r for s, r in zip(signs, ranks) if s > 0)
            wm = sum(r for s, r in zip(signs, ranks) if s < 0)
            if min(wp, wm) <= w_stat + 1e-12:
                extreme += 1
        p_value = round(min(1.0, extreme / total_outcomes), 6)
    else:
        # Normal approximation for larger n
        mean_w = n * (n + 1) / 4.0
        std_w = math.sqrt(n * (n + 1) * (2 * n + 1) / 24.0)
        z = (w_stat - mean_w) / std_w if std_w > 0 else 0.0
        p_value = round(min(1.0, math.erfc(abs(z) / math.sqrt(2.0))), 6)

    sig = bool(p_value < 0.05)
    note = (
        f"Significant difference (p={p_value} < 0.05, n={n}, r_rb={rank_biserial})."
        if sig
        else f"Difference is not statistically significant (p={p_value}, n={n}, r_rb={rank_biserial}; minimum n=6 needed for two-sided p<0.05)."
    )
    return {
        "test": "wilcoxon_signed_rank",
        "n_nonzero": n,
        "w_stat": round(w_stat, 3),
        "p_value": p_value,
        "rank_biserial": rank_biserial,
        "median_diff": ci["median_diff"] if ci else None,
        "ci_95_low": ci["ci_95_low"] if ci else None,
        "ci_95_high": ci["ci_95_high"] if ci else None,
        "significant_at_0_05": sig,
        "note": note,
    }


def paired_metric_value(trial: dict[str, Any], metric: str) -> Optional[float]:
    """Extract one paired evaluation metric from a trial dict."""
    ws = trial.get("workload_summary") or {}
    if metric == "latency_ms":
        return _finite_float(ws.get("thp_allocation_latency_ms"))
    if metric == "thp_success_rate":
        return _finite_float(ws.get("thp_success_rate"))
    if metric == "compaction_cpu_seconds":
        return _finite_float(trial.get("compaction_cpu_seconds"))
    return None


def compute_paired_tests(
    by_arm_trials: dict[str, dict[int, dict[str, Any]]],
    baseline_arm: str = "static-default",
) -> list[dict[str, Any]]:
    """Compute paired Wilcoxon, bootstrap 95% CI, effect size, and Holm-Bonferroni correction.

    Tests every non-baseline arm present in by_arm_trials against baseline_arm
    across latency_ms, thp_success_rate, and compaction_cpu_seconds (9 tests
    for 4-arm runs, 12 tests for 5-arm runs).
    """
    base = by_arm_trials.get(baseline_arm, {})
    tests: list[dict[str, Any]] = []
    for arm in ARMS:
        if arm == baseline_arm or not by_arm_trials.get(arm):
            continue
        arm_map = by_arm_trials[arm]
        for metric in ("latency_ms", "thp_success_rate", "compaction_cpu_seconds"):
            a_vals: list[float] = []
            b_vals: list[float] = []
            skipped = 0
            for idx in sorted(set(arm_map) | set(base)):
                ta, tb = arm_map.get(idx), base.get(idx)
                va = paired_metric_value(ta, metric) if ta else None
                vb = paired_metric_value(tb, metric) if tb else None
                if va is None or vb is None:
                    skipped += 1
                else:
                    a_vals.append(va)
                    b_vals.append(vb)
            if not a_vals:
                continue
            res = exact_wilcoxon_signed_rank(a_vals, b_vals)
            tests.append({
                "arm": arm,
                "baseline": baseline_arm,
                "metric": metric,
                "n_pairs": len(a_vals),
                "n_nonzero": res["n_nonzero"],
                "skipped_pairs": skipped,
                "p_value": res["p_value"],
                "significant_at_0_05": res["significant_at_0_05"],
                "median_diff": res["median_diff"],
                "ci_95_low": res["ci_95_low"],
                "ci_95_high": res["ci_95_high"],
                "rank_biserial": res["rank_biserial"],
            })

    if tests:
        adj = holm_bonferroni([t["p_value"] for t in tests])
        for t, p_adj in zip(tests, adj):
            t["p_adjusted_holm"] = p_adj
            t["significant_holm_0_05"] = bool(p_adj < 0.05)
    return tests


def analyze_monitor_csv(path: Path) -> dict[str, Any]:
    """Summarize one controller_v6_observe_*.csv run without writing."""
    if not path.is_file():
        return {"file": path.name, "error": "file not found"}

    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    if not rows:
        return {"file": path.name, "sample_count": 0, "error": "empty CSV"}

    mode_counts: dict[str, int] = {}
    mode_changes = 0
    kernel_writes = 0
    blocked_missing = 0
    pressures: list[Optional[float]] = []
    order9_blocks: list[Optional[float]] = []
    scores: list[Optional[float]] = []
    actuator_values: list[float] = []

    for row in rows:
        mode = (row.get("mode") or "").strip()
        if mode:
            mode_counts[mode] = mode_counts.get(mode, 0) + 1
        if (row.get("state") or "").strip() == "MODE_CHANGED":
            mode_changes += 1
        if (row.get("kernel_interfaces_written") or "").strip().lower() == "true":
            kernel_writes += 1
        if (row.get("actuator_status") or "").strip() == "BLOCKED_MISSING_INPUT":
            blocked_missing += 1
        pressures.append(_finite_float(row.get("memory_pressure_pct")))
        order9_blocks.append(_finite_float(row.get("high_order_blocks_all_zones")))
        scores.append(_finite_float(row.get("score")))
        av = _finite_float(row.get("actuator_value"))
        if av is not None:
            actuator_values.append(av)

    elapsed = [_finite_float(r.get("elapsed_seconds")) for r in rows]
    valid_elapsed = [e for e in elapsed if e is not None]

    return {
        "file": path.name,
        "sample_count": len(rows),
        "duration_seconds": round(max(valid_elapsed), 2) if valid_elapsed else None,
        "mode_counts": mode_counts,
        "mode_changes": mode_changes,
        "kernel_writes": kernel_writes,
        "blocked_missing_samples": blocked_missing,
        "actuator_values_observed": sorted(set(actuator_values)),
        "pressure_pct": _summarize_numbers(pressures),
        "order9_blocks": _summarize_numbers(order9_blocks),
        "score": _summarize_numbers(scores),
    }


def analyze_workload_json(path: Path) -> dict[str, Any]:
    """Summarize one frag_workload_*.json run without writing."""
    if not path.is_file():
        return {"file": path.name, "error": "file not found"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"file": path.name, "error": str(exc)}

    deltas = payload.get("vmstat_deltas", {})
    compact_stall = deltas.get("compact_stall")
    alloc = deltas.get("thp_fault_alloc")
    fallback = deltas.get("thp_fault_fallback")
    return {
        "file": path.name,
        "mode": payload.get("mode", "standard"),
        "configuration": payload.get("configuration", {}),
        "thp_allocation_latency_ms": _finite_float(payload.get("thp_allocation_latency_ms")),
        "total_duration_seconds": _finite_float(payload.get("total_duration_seconds")),
        "thp_fault_alloc": alloc,
        "thp_fault_fallback": fallback,
        "thp_success_rate": thp_success_rate(alloc, fallback),
        "compact_stall": compact_stall,
        "compaction_triggered": bool(isinstance(compact_stall, int) and compact_stall > 0),
        "fallback_observed": bool(isinstance(fallback, int) and fallback > 0),
    }


def format_arm_markdown_table(by_arm: dict[str, dict[str, Any]]) -> str:
    """Format the available evaluation arms as a Markdown table."""
    lines = [
        "| Arm | Trials | THP Success Rate | Latency Median (min-max ms) | Total compact_stall | Compaction CPU Median (s) | Mode Changes | Kernel Writes |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, stats in by_arm.items():
        if not stats or stats.get("trial_count", 0) == 0:
            continue
        lat = stats.get("latency_ms")
        lat_s = f"{lat['median']} ({lat['minimum']}-{lat['maximum']})" if lat else "n/a"
        thp = stats.get("thp_success_rate")
        thp_s = f"{thp['median']*100:.1f}%" if thp else "n/a"
        cpu = stats.get("compaction_cpu_seconds")
        cpu_s = f"{cpu['median']} ({cpu['minimum']}-{cpu['maximum']})" if cpu else "n/a"
        lines.append(
            f"| {arm} | {stats['trial_count']} | {thp_s} | {lat_s} | "
            f"{stats.get('total_compact_stalls', 'n/a')} | {cpu_s} | "
            f"{stats.get('total_mode_changes', 'n/a')} | {stats.get('total_kernel_writes', 'n/a')} |"
        )
    return "\n".join(lines)


def write_arm_csv(
    by_arm: dict[str, dict[str, Any]],
    csv_path: Path,
    paired_tests: Optional[list[dict[str, Any]]] = None,
) -> None:
    """Write arm summary statistics (and optional paired statistical tests) to CSV."""
    fields = (
        "arm", "trial_count", "thp_success_rate_median", "latency_median_ms",
        "latency_min_ms", "latency_max_ms", "total_compact_stalls",
        "compaction_cpu_median_s", "total_mode_changes", "total_kernel_writes",
    )
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for arm, stats in by_arm.items():
            lat = stats.get("latency_ms") or {}
            thp = stats.get("thp_success_rate") or {}
            cpu = stats.get("compaction_cpu_seconds") or {}
            writer.writerow({
                "arm": arm,
                "trial_count": stats.get("trial_count", 0),
                "thp_success_rate_median": thp.get("median"),
                "latency_median_ms": lat.get("median"),
                "latency_min_ms": lat.get("minimum"),
                "latency_max_ms": lat.get("maximum"),
                "total_compact_stalls": stats.get("total_compact_stalls"),
                "compaction_cpu_median_s": cpu.get("median"),
                "total_mode_changes": stats.get("total_mode_changes"),
                "total_kernel_writes": stats.get("total_kernel_writes"),
            })
        if paired_tests:
            raw_writer = csv.writer(handle)
            raw_writer.writerow([])
            raw_writer.writerow([
                "arm", "baseline", "metric", "n_pairs", "median_diff",
                "ci_95_low", "ci_95_high", "rank_biserial",
                "p_value", "p_adjusted_holm", "significant_holm_0_05",
            ])
            for t in paired_tests:
                raw_writer.writerow([
                    t.get("arm"), t.get("baseline"), t.get("metric"), t.get("n_pairs"),
                    t.get("median_diff"), t.get("ci_95_low"), t.get("ci_95_high"),
                    t.get("rank_biserial"), t.get("p_value"), t.get("p_adjusted_holm"),
                    t.get("significant_holm_0_05"),
                ])


def format_paired_tests_markdown(paired_tests: list[dict[str, Any]]) -> str:
    """Format Holm-corrected paired Wilcoxon tests with 95% CI and effect sizes."""
    if not paired_tests:
        return "No paired statistical tests available."
    lines = [
        "| Arm vs static-default | Metric | n | Median Diff [95% Bootstrap CI] | Effect (r_rb) | p (raw) | p (Holm) | Sig (Holm<0.05) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | :---: |",
    ]
    for t in paired_tests:
        ci_s = (
            f"{t['median_diff']:+.4g} [{t['ci_95_low']:+.4g}, {t['ci_95_high']:+.4g}]"
            if t.get("median_diff") is not None
            else "n/a"
        )
        sig_s = "YES" if t.get("significant_holm_0_05") else "no"
        lines.append(
            f"| {t['arm']} | {t['metric']} | {t['n_pairs']} | {ci_s} | "
            f"{t.get('rank_biserial', 'n/a')} | {t['p_value']} | "
            f"{t.get('p_adjusted_holm', 'n/a')} | {sig_s} |"
        )
    return "\n".join(lines)


def analyze_paired_json(path: Path) -> dict[str, Any]:
    """Re-derive Holm-corrected paired tests, 95% CIs, and effect sizes from a paired_trials JSON."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    trials = payload.get("trials", []) or []
    by_arm_trials: dict[str, dict[int, dict[str, Any]]] = {a: {} for a in ARMS}
    for t in trials:
        arm = t.get("trial_type")
        idx = t.get("pair_index")
        if arm in by_arm_trials and isinstance(idx, int):
            by_arm_trials[arm][idx] = t
    tests = compute_paired_tests(by_arm_trials)
    return {
        "file": path.name,
        "by_arm": (payload.get("comparison") or {}).get("by_arm", {}),
        "paired_tests": tests,
        "markdown_tests": format_paired_tests_markdown(tests),
    }


def compare_runs(monitor_paths: Iterable[Path], workload_paths: Iterable[Path]) -> dict[str, Any]:
    """Produce a descriptive summary across monitor and workload logs."""
    monitors = [analyze_monitor_csv(p) for p in sorted(monitor_paths)]
    workloads = [analyze_workload_json(p) for p in sorted(workload_paths)]
    stalls_seen = any(w.get("compaction_triggered") for w in workloads)
    fallbacks_seen = any(w.get("fallback_observed") for w in workloads)

    return {
        "monitor_runs": monitors,
        "workload_runs": workloads,
        "summary": {
            "monitor_run_count": len(monitors),
            "workload_run_count": len(workloads),
            "any_compaction_stalls_observed": stalls_seen,
            "any_thp_fallbacks_observed": fallbacks_seen,
            "validation_note": (
                "No compaction stalls or THP fallbacks occurred in recorded workload runs; "
                "controller effectiveness under genuine fragmentation remains unvalidated."
                if not (stalls_seen or fallbacks_seen)
                else "Compaction stalls or THP fallbacks observed; inspect paired static vs adaptive trials."
            ),
            "attribution_note": (
                "VM and tracefs counters are system-wide and cannot prove workload-specific attribution."
            ),
        },
    }


def render_report(report: dict[str, Any]) -> str:
    lines = ["=== FragTune Policy & Workload Comparison Summary ==="]
    for m in report["monitor_runs"]:
        if "error" in m:
            lines.append(f"- {m['file']}: error={m['error']}")
            continue
        lines.append(
            f"- {m['file']}: samples={m['sample_count']}, "
            f"modes={m['mode_counts']}, changes={m['mode_changes']}, "
            f"writes={m['kernel_writes']}, sysctl={m['actuator_values_observed']}"
        )
    for w in report["workload_runs"]:
        if "error" in w:
            lines.append(f"- {w['file']}: error={w['error']}")
            continue
        cfg = w["configuration"]
        size_s = f"{w.get('mode')}({cfg.get('frag_mib')}MiB)" if w.get("mode") in ("stress", "mixed") else f"{cfg.get('total_mib')}MiB"
        lines.append(
            f"- {w['file']}: {size_s}/{cfg.get('thp_mib')}MiB THP, "
            f"latency={w['thp_allocation_latency_ms']}ms, "
            f"alloc={w['thp_fault_alloc']}, fallback={w['thp_fault_fallback']}, "
            f"compact_stall={w['compact_stall']}"
        )
    s = report["summary"]
    lines.append(f"Validation note: {s['validation_note']}")
    lines.append(f"Attribution note: {s['attribution_note']}")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", type=Path, default=Path(__file__).resolve().parent.parent / "logs")
    parser.add_argument("--csv-out", type=Path, default=None, help="Optional path to write latest paired-trial summary + Holm stats CSV")
    args = parser.parse_args(argv)
    report = compare_runs(
        args.log_dir.glob("controller_v*_observe_*.csv"),
        args.log_dir.glob("frag_workload_*.json"),
    )
    print(render_report(report))
    paired_files = sorted(args.log_dir.glob("paired_trials_*.json"))
    if paired_files:
        latest = analyze_paired_json(paired_files[-1])
        print("\n=== Paired Statistical Comparison (Holm-Bonferroni + 95% Bootstrap CI) ===")
        print(f"Source: {latest['file']}")
        print(latest["markdown_tests"])
        if args.csv_out is not None:
            write_arm_csv(latest["by_arm"], args.csv_out, paired_tests=latest["paired_tests"])
            print("CSV written:", args.csv_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
