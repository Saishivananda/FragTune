#!/usr/bin/env python3
"""Unified Terminal Controller CLI for FragTune.

Provides both subcommand and interactive menu access to capability detection,
readiness evaluation, live telemetry inspection, bounded V6/V7 monitoring,
read-only experiments/audits, log analysis, and the web dashboard.
All existing safety boundaries and fail-closed defaults are preserved.
"""

from __future__ import annotations

import argparse
import glob
import sys
from pathlib import Path
from typing import Optional

from baseline_tracker import HighOrderBaselineTracker
from capability_detector import detect_capabilities, main as capability_main
from controller_v6 import AdaptivePolicy
from controller_v6_monitor import bounded_change_interval as monitor_bounded_change_interval, bounded_duration as monitor_bounded_duration, bounded_interval as monitor_bounded_interval, run_monitor
from controller_v7 import AdaptivePolicyV7
from controller_v7_monitor import _bounded_low_floor as monitor_bounded_low_floor
from proactiveness_actuator import (
    ActuationError,
    DEFAULT_PATH as SYSCTL_PATH,
    DEFAULT_STATE_PATH as ACTUATOR_STATE_PATH,
    restore_from_state_file,
)
from readiness_evaluator import evaluate_readiness, main as readiness_main, score_signals_from_snapshot
from signal_audit import bounded_duration as audit_bounded_duration, bounded_interval as audit_bounded_interval, collect_audit, write_result
from telemetry_adapter import collect_snapshot_with_baseline, to_controller_telemetry


PROJECT_DIR = Path(__file__).resolve().parent
REPO_ROOT = PROJECT_DIR.parent
DEFAULT_LOG_DIR = REPO_ROOT / "logs"


def print_status_snapshot(tracker: Optional[HighOrderBaselineTracker] = None, policy: Optional[AdaptivePolicy] = None) -> dict:
    """Collect and print a single live telemetry + V6 policy snapshot."""
    if tracker is None:
        tracker = HighOrderBaselineTracker(window_size=5)
    if policy is None:
        policy = AdaptivePolicy()

    report = detect_capabilities()
    snapshot, baseline = collect_snapshot_with_baseline(tracker)
    readiness = evaluate_readiness(report, score_signals_from_snapshot(snapshot))
    result = policy.update(to_controller_telemetry(snapshot))

    print("=== FragTune Live Status ===")
    print(f"Kernel: {report['kernel_release']} (root={report['is_root']})")
    print(f"Memory pressure (%): {snapshot.pressure_pct}")
    print(f"Low-order free-page share (%): {snapshot.low_order_share_pct}")
    print(f"Aggregate order-9+ blocks (all zones): {snapshot.high_order_blocks}")
    print(f"Baseline state: {baseline.state} (baseline={baseline.baseline_blocks}, change_pct={baseline.change_pct})")
    print(f"High-order loss (%): {snapshot.high_order_loss_pct}")
    print(f"THP demand score: {snapshot.thp_demand_score} (unavailable: global counters only)")
    print(f"Compaction cost score: {snapshot.compaction_cost_score} (unavailable: global counters only)")
    print(f"V6 weighted score: {result['score']}")
    print(f"V6 mode: {result['mode']} | state: {result['state']} | streak: {result['transition_streak']}")
    print(f"V6 decision reason: {result['reason']}")
    print(f"V6 action: {result['action']}")
    print(f"Missing score signals: {readiness['missing_score_signals']}")
    proact = report.get("compaction_proactiveness", {})
    print(
        f"Sysctl {SYSCTL_PATH}: value={proact.get('preview')} "
        f"writable={proact.get('writable_by_process')}"
    )
    if snapshot.errors:
        print(f"Telemetry errors: {'; '.join(snapshot.errors)}")
    return {
        "report": report,
        "snapshot": snapshot,
        "baseline": baseline,
        "readiness": readiness,
        "policy_result": result,
    }


def cmd_capabilities(_args: argparse.Namespace) -> int:
    capability_main()
    pagetype = Path("/proc/pagetypeinfo")
    print(f"\n/proc/pagetypeinfo: exists={pagetype.exists()} readable={pagetype.exists() and os_access_read(pagetype)}")
    return 0


def os_access_read(path: Path) -> bool:
    import os
    return os.access(path, os.R_OK)


def cmd_readiness(_args: argparse.Namespace) -> int:
    readiness_main()
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    print_status_snapshot()
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    policy_name = getattr(args, "policy", "v6")
    low_floor = getattr(args, "low_floor", None)
    if policy_name == "v6" and low_floor is not None:
        print("--low-floor requires --policy v7.", file=sys.stderr)
        return 2
    policy_options = {}
    if policy_name == "v7":
        policy_options = {
            "policy": AdaptivePolicyV7(),
            "log_prefix": "controller_v7_observe",
            "floor_at_original": True,
            "low_floor": low_floor,
        }
        print("FragTune V7 monitor (fast-up / slow-down, LOW >= host default)")
    try:
        run_monitor(
            duration=args.duration_seconds,
            interval=args.interval_seconds,
            log_dir=args.log_dir,
            apply=args.apply,
            enable_interval_signals=getattr(args, "enable_interval_signals", False),
            min_change_interval_seconds=getattr(args, "min_change_interval_seconds", 60.0),
            **policy_options,
        )
        return 0
    except ActuationError as exc:
        print(f"Actuation safety check blocked start: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nMonitoring stopped by user.")
        return 0


def cmd_audit(args: argparse.Namespace) -> int:
    audit = collect_audit(
        duration_seconds=args.duration_seconds,
        interval_seconds=args.interval_seconds,
    )
    path = write_result(args.log_dir, audit)
    print(f"Signal audit completed ({len(audit['intervals'])} intervals). Saved: {path}")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    from thp_comparison_probe import main as probe_main
    argv = [
        "--size-mib", str(args.size_mib),
        "--hold-seconds", str(args.hold_seconds),
        "--log-dir", str(args.log_dir),
    ]
    return probe_main(argv)


def cmd_analyze(args: argparse.Namespace) -> int:
    from analyze_controlled_experiments_v2 import main as analyze_ctrl_main
    from analyze_thp_comparison_runs import main as analyze_thp_main
    from analyze_policy_comparison import main as analyze_pol_main

    log_dir = Path(args.log_dir)
    ctrl_files = sorted(glob.glob(str(log_dir / "controlled_experiment_*.csv")))
    thp_files = sorted(glob.glob(str(log_dir / "thp_comparison_*.json")))

    if ctrl_files:
        print("=== Controlled Experiment Analysis (V2) ===")
        analyze_ctrl_main(ctrl_files)
    else:
        print("No controlled_experiment_*.csv files found.")

    if thp_files:
        print("\n=== Paired THP Comparison Analysis ===")
        analyze_thp_main(thp_files)
    else:
        print("No thp_comparison_*.json files found.")
    print("\n=== Policy & Workload Comparison ===")
    analyze_pol_main(["--log-dir", str(log_dir)])
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    from dashboard import serve_dashboard
    try:
        serve_dashboard(host=args.host, port=args.port, log_dir=args.log_dir, enable_interval_signals=getattr(args, "enable_interval_signals", False), allow_remote=getattr(args, "allow_remote", False))
    except ValueError as exc:
        print(exc)
        return 2
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    try:
        res = restore_from_state_file(
            sysctl_path=args.sysctl_path,
            state_path=args.state_path,
        )
    except ActuationError as exc:
        print(f"Restore failed: {exc}", file=sys.stderr)
        return 2
    print(f"Restored {args.sysctl_path} to {res['value']} (status={res['status']}).")
    return 0


def interactive_menu() -> int:
    """Interactive terminal menu for FragTune."""
    tracker = HighOrderBaselineTracker(window_size=5)
    policy = AdaptivePolicy()

    menu = (
        "\n=== FragTune Terminal Controller ===\n"
        "1. Detect Linux capabilities\n"
        "2. Check readiness & missing signals\n"
        "3. View live telemetry & V6 policy decision\n"
        "4. Run bounded V6 live monitor (30s, 5s interval, read-only)\n"
        "5. Run read-only THP/compaction signal audit (15s, 5s interval)\n"
        "6. Run paired THP comparison probe (64 MiB, 2s hold)\n"
        "7. Analyze existing controlled & THP logs\n"
        "8. Start web dashboard (http://127.0.0.1:8765)\n"
        "9. Run bounded V7 live monitor (30s, 5s interval, read-only)\n"
        "0. Exit\n"
    )
    while True:
        print(menu)
        try:
            choice = input("Select option [0-9]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting FragTune CLI.")
            return 0

        if choice == "0":
            return 0
        if choice == "1":
            cmd_capabilities(argparse.Namespace())
        elif choice == "2":
            cmd_readiness(argparse.Namespace())
        elif choice == "3":
            print_status_snapshot(tracker=tracker, policy=policy)
        elif choice == "4":
            cmd_monitor(argparse.Namespace(
                duration_seconds=30.0,
                interval_seconds=5.0,
                log_dir=DEFAULT_LOG_DIR,
                apply=False,
            ))
        elif choice == "5":
            cmd_audit(argparse.Namespace(
                duration_seconds=15.0,
                interval_seconds=5.0,
                log_dir=DEFAULT_LOG_DIR,
            ))
        elif choice == "6":
            cmd_probe(argparse.Namespace(
                size_mib=64,
                hold_seconds=2.0,
                log_dir=DEFAULT_LOG_DIR,
            ))
        elif choice == "7":
            cmd_analyze(argparse.Namespace(log_dir=DEFAULT_LOG_DIR))
        elif choice == "8":
            print("Starting web dashboard at http://127.0.0.1:8765 (Ctrl+C to stop)...")
            try:
                cmd_dashboard(argparse.Namespace(
                    host="127.0.0.1",
                    port=8765,
                    log_dir=DEFAULT_LOG_DIR,
                ))
            except KeyboardInterrupt:
                print("\nDashboard stopped.")
        elif choice == "9":
            cmd_monitor(argparse.Namespace(
                duration_seconds=30.0,
                interval_seconds=5.0,
                log_dir=DEFAULT_LOG_DIR,
                apply=False,
                policy="v7",
            ))
        else:
            print("Invalid selection. Choose 0 through 9.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fragtune_cli.py",
        description="FragTune Unified Terminal Controller",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("capabilities", help="Inspect Linux /proc, /sys, and sysctl capabilities")
    sub.add_parser("readiness", help="Evaluate V6 telemetry and actuation readiness")
    sub.add_parser("status", help="Collect one live telemetry snapshot and V6 decision")

    p_mon = sub.add_parser("monitor", help="Run bounded V6 or V7 live monitor (default: V6)")
    p_mon.add_argument("--policy", choices=("v6", "v7"), default="v6",
                       help="Select the adaptive policy; V7 uses fast-up/slow-down")
    p_mon.add_argument("--low-floor", type=monitor_bounded_low_floor, default=None,
                       help="V7 only: optional LOW floor (0 to 80; default host startup value)")
    p_mon.add_argument("--duration-seconds", type=monitor_bounded_duration, default=60.0)
    p_mon.add_argument("--interval-seconds", type=monitor_bounded_interval, default=5.0)
    p_mon.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    p_mon.add_argument("--apply", action="store_true", help="Opt-in bounded sysctl actuation (requires root)")
    p_mon.add_argument("--enable-interval-signals", action="store_true", help="Opt-in interval THP-demand and tracefs compaction-cost signals")
    p_mon.add_argument("--min-change-interval-seconds", type=monitor_bounded_change_interval, default=60.0, help="Minimum seconds between sysctl writes (5 to 3600; default 60)")

    p_aud = sub.add_parser("audit", help="Run bounded read-only /proc/vmstat signal audit")
    p_aud.add_argument("--duration-seconds", type=audit_bounded_duration, default=30.0)
    p_aud.add_argument("--interval-seconds", type=audit_bounded_interval, default=5.0)
    p_aud.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)

    from thp_comparison_probe import bounded_hold_seconds as probe_bounded_hold, bounded_size_mib as probe_bounded_size
    p_prb = sub.add_parser("probe", help="Run bounded paired ordinary-vs-THP probe")
    p_prb.add_argument("--size-mib", type=probe_bounded_size, default=64)
    p_prb.add_argument("--hold-seconds", type=probe_bounded_hold, default=5.0)
    p_prb.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)

    p_ana = sub.add_parser("analyze", help="Analyze controlled experiment CSVs and THP probe JSONs")
    p_ana.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)

    p_dash = sub.add_parser("dashboard", help="Launch the FragTune web dashboard")
    p_dash.add_argument("--host", default="127.0.0.1")
    p_dash.add_argument("--allow-remote", action="store_true", help="allow non-loopback host (dashboard is unauthenticated)")
    p_dash.add_argument("--port", type=int, default=8765)
    p_dash.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    p_dash.add_argument("--enable-interval-signals", action="store_true", help="Show live interval THP-demand and tracefs compaction-cost scores")

    p_res = sub.add_parser("restore", help="Restore vm.compaction_proactiveness from persisted crash-recovery state file")
    p_res.add_argument("--state-path", type=Path, default=ACTUATOR_STATE_PATH)
    p_res.add_argument("--sysctl-path", type=Path, default=SYSCTL_PATH)

    sub.add_parser("interactive", help="Launch interactive terminal menu")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None or args.command == "interactive":
        return interactive_menu()

    dispatch = {
        "capabilities": cmd_capabilities,
        "readiness": cmd_readiness,
        "status": cmd_status,
        "monitor": cmd_monitor,
        "audit": cmd_audit,
        "probe": cmd_probe,
        "analyze": cmd_analyze,
        "dashboard": cmd_dashboard,
        "restore": cmd_restore,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
