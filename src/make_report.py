#!/usr/bin/env python3
"""Regenerate FragTune figures, sensitivity/ablation report, and summary tables from logs/.

Read-only with respect to logs/: never modifies or fabricates log files.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Optional

from analyze_policy_comparison import (
    analyze_paired_json,
    format_arm_markdown_table,
)
import plot_results
import sensitivity_analysis


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOG_DIR = REPO_ROOT / "logs"
DEFAULT_DOCS_DIR = REPO_ROOT / "docs"


def generate_all(
    log_dir: Path = DEFAULT_LOG_DIR,
    docs_dir: Path = DEFAULT_DOCS_DIR,
    sensitivity_pattern: str = "controller_v6_observe_20261124_*.csv",
) -> dict[str, Any]:
    """Regenerate SVG figures, sensitivity.md, and paired summary tables from logs/."""
    figs_dir = docs_dir / "figures"
    figs_dir.mkdir(parents=True, exist_ok=True)
    plot_results.main(["--log-dir", str(log_dir), "--out-dir", str(figs_dir)])

    # Fall back to all monitor CSVs if the 20261124 pattern has no matches (e.g. in tests)
    pat = sensitivity_pattern
    if not list(log_dir.glob(pat)):
        pat = "controller_v*_observe_*.csv"
    sens_path = docs_dir / "sensitivity.md"
    sensitivity_analysis.main([
        "--log-dir", str(log_dir),
        "--pattern", pat,
        "--out-file", str(sens_path),
    ])

    paired_files = sorted(log_dir.glob("paired_trials_*.json"))
    paired_summary: Optional[dict[str, Any]] = None
    if paired_files:
        latest = paired_files[-1]
        paired_summary = analyze_paired_json(latest)
        summary_md = docs_dir / "paired_summary.md"
        lines = [
            f"# Latest Paired Evaluation Summary (`{latest.name}`)",
            "",
            "## Per-Arm Metrics",
            "",
            format_arm_markdown_table(paired_summary["by_arm"]),
            "",
            "## Paired Statistical Tests vs `static-default` (Holm-Bonferroni + 95% Bootstrap CI)",
            "",
            paired_summary["markdown_tests"],
            "",
        ]
        summary_md.write_text("\n".join(lines), encoding="utf-8")

    return {
        "figures_dir": str(figs_dir),
        "sensitivity_md": str(sens_path),
        "paired_summary": paired_summary,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    parser.add_argument("--docs-dir", type=Path, default=DEFAULT_DOCS_DIR)
    parser.add_argument("--sensitivity-pattern", default="controller_v6_observe_20261124_*.csv")
    args = parser.parse_args(argv)

    res = generate_all(
        log_dir=args.log_dir,
        docs_dir=args.docs_dir,
        sensitivity_pattern=args.sensitivity_pattern,
    )
    if res["paired_summary"]:
        ps = res["paired_summary"]
        print("=== Regenerated Paired Tables ===")
        print(format_arm_markdown_table(ps["by_arm"]))
        print()
        print(ps["markdown_tests"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
