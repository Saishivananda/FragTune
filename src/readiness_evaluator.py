#!/usr/bin/env python3
"""Evaluate FragTune telemetry readiness without enabling kernel writes."""

from controller_v6 import _valid_score

REQUIRED_PROC_FILES = ("meminfo", "buddyinfo", "vmstat")
REQUIRED_SCORE_SIGNALS = (
    "pressure_pct",
    "high_order_loss_pct",
    "low_order_share_pct",
    "thp_demand_score",
    "compaction_cost_score",
)


def score_signals_from_snapshot(snapshot):
    """Extract score inputs from live telemetry, preserving unavailable data."""
    return {
        name: getattr(snapshot, name, None)
        for name in REQUIRED_SCORE_SIGNALS
    }


def evaluate_readiness(report, score_signals=None):
    """
    Evaluate telemetry and score-input readiness from a capability report.

    This is a diagnostic only. It never enables kernel actuation.
    """
    proc = report.get("proc", {})
    missing_proc = [
        name for name in REQUIRED_PROC_FILES
        if not proc.get(name, {}).get("read_ok", False)
    ]

    counter_count = report.get("vmstat_compact_thp_counter_count", 0)
    telemetry_ready = not missing_proc and counter_count > 0

    signals = score_signals or {}
    missing_signals = [
        name for name in REQUIRED_SCORE_SIGNALS
        if not _valid_score(signals.get(name))
    ]

    score_ready = telemetry_ready and not missing_signals

    return {
        "telemetry_ready": telemetry_ready,
        "missing_proc_files": missing_proc,
        "vmstat_counters_available": counter_count > 0,
        "vmstat_counter_count": counter_count,
        "score_inputs_ready": score_ready,
        "missing_score_signals": missing_signals,
        "controller_mode": "SHADOW_READY" if score_ready else "OBSERVE_ONLY",
        "kernel_actuation_ready": bool(
            score_ready
            and report.get("is_root", False)
            and report.get("compaction_proactiveness", {}).get(
                "writable_by_process", False
            )
        ),
        "kernel_actuation_enabled": False,
    }


def main():
    from capability_detector import detect_capabilities
    from telemetry_adapter import collect_snapshot

    report = detect_capabilities()
    snapshot = collect_snapshot()
    readiness = evaluate_readiness(
        report,
        score_signals_from_snapshot(snapshot),
    )

    print("=== FragTune Readiness Evaluation ===")
    print("Telemetry ready:", readiness["telemetry_ready"])
    print("Missing /proc files:", readiness["missing_proc_files"])
    print("vmstat counters available:",
          readiness["vmstat_counters_available"])
    print("vmstat counter count:", readiness["vmstat_counter_count"])
    print("V6 score inputs ready:", readiness["score_inputs_ready"])
    print("Missing score signals:", readiness["missing_score_signals"])
    print("Telemetry collection errors:", snapshot.errors or "None")
    print("Controller mode:", readiness["controller_mode"])
    print("Kernel actuation ready:",
          readiness["kernel_actuation_ready"])
    print("Kernel actuation enabled:",
          readiness["kernel_actuation_enabled"])


if __name__ == "__main__":
    main()
