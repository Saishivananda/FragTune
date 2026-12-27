#!/usr/bin/env python3
"""Read-only Web Dashboard for FragTune.

Serves live telemetry, V6 adaptive policy state, safety/readiness status,
historical monitor logs, and controlled/THP/audit experiment comparisons
using Python's standard library HTTP server and real project data.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import ipaddress
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import replace
from collections import deque
from datetime import datetime
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from analyze_controlled_experiments_v2 import analyze_file as analyze_controlled_file
from analyze_policy_comparison import ARMS, compute_paired_tests
from analyze_thp_comparison_runs import analyze_paths as analyze_thp_files
from baseline_tracker import HighOrderBaselineTracker
from capability_detector import detect_capabilities
import controller_v6 as v6
from controller_v6 import AdaptivePolicy
from controller_v7 import AdaptivePolicyV7
from interval_signals import IntervalSignalEstimator
from readiness_evaluator import evaluate_readiness, score_signals_from_snapshot
from simulator import FragTuneSimulator
from telemetry_adapter import collect_snapshot_with_baseline, to_controller_telemetry


PROJECT_DIR = Path(__file__).resolve().parent
REPO_ROOT = PROJECT_DIR.parent
DEFAULT_LOG_DIR = REPO_ROOT / "logs"
STATIC_DIR = PROJECT_DIR / "dashboard_static"
PAGETYPEINFO_PATH = Path("/proc/pagetypeinfo")


def _safe_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def is_loopback_host(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def policy_config() -> dict[str, Any]:
    """Controller constants served to the UI so it never shows stale weights."""
    return {
        "weights": dict(v6.WEIGHTS),
        "thresholds": {
            "down_medium": v6.DOWN_MEDIUM,
            "up_medium": v6.UP_MEDIUM,
            "down_high": v6.DOWN_HIGH,
            "up_high": v6.UP_HIGH,
        },
        "cost_brake_threshold": v6.COST_BRAKE_THRESHOLD,
        "min_dwell_samples": v6.MIN_DWELL_SAMPLES,
        "actuator_min_change_interval_default_seconds": 60.0,
        "dashboard_actuates": False,
    }


def _paired_metric(trial: dict[str, Any], metric: str) -> Optional[float]:
    ws = trial.get("workload_summary") or {}
    if metric == "latency_ms":
        v = ws.get("thp_allocation_latency_ms")
    elif metric == "thp_success_rate":
        v = ws.get("thp_success_rate")
    elif metric == "compaction_cpu_seconds":
        v = trial.get("compaction_cpu_seconds")
    else:
        return None
    return _safe_float(v)


def summarize_paired_report(payload: dict[str, Any], file_name: str) -> dict[str, Any]:
    """Re-derive per-arm stats and block-paired Wilcoxon tests from one paired_trials JSON."""
    trials = payload.get("trials", []) or []
    by_arm_trials: dict[str, dict[int, dict[str, Any]]] = {a: {} for a in ARMS}
    for t in trials:
        arm = t.get("trial_type")
        idx = t.get("pair_index")
        if arm in by_arm_trials and isinstance(idx, int):
            by_arm_trials[arm][idx] = t

    arms_out: dict[str, Any] = {}
    for arm in ARMS:
        items = list(by_arm_trials[arm].values())
        entry: dict[str, Any] = {"trial_count": len(items)}
        for metric in ("latency_ms", "thp_success_rate", "compaction_cpu_seconds"):
            vals = [v for v in (_paired_metric(t, metric) for t in items) if v is not None]
            entry[metric] = (
                {"count": len(vals), "median": statistics.median(vals),
                 "minimum": min(vals), "maximum": max(vals), "values": vals}
                if vals else None
            )
        stalls = [((t.get("workload_summary") or {}).get("compact_stall")) for t in items]
        stalls = [x for x in stalls if isinstance(x, int)]
        entry["total_compact_stalls"] = sum(stalls) if stalls else None
        blocked = [((t.get("monitor_summary") or {}).get("blocked_missing_samples")) for t in items]
        samples = [((t.get("monitor_summary") or {}).get("sample_count")) for t in items]
        entry["blocked_samples"] = sum(b for b in blocked if isinstance(b, int)) if any(isinstance(b, int) for b in blocked) else None
        entry["total_samples"] = sum(c for c in samples if isinstance(c, int)) if any(isinstance(c, int) for c in samples) else None
        writes = [((t.get("monitor_summary") or {}).get("kernel_writes")) for t in items]
        entry["kernel_writes"] = sum(w for w in writes if isinstance(w, int)) if any(isinstance(w, int) for w in writes) else None
        arms_out[arm] = entry

    tests = compute_paired_tests(by_arm_trials, baseline_arm="static-default")
    completed_arms = [arm for arm in ARMS if arms_out[arm]["trial_count"] > 0]
    missing_arms = [arm for arm in ARMS if arm not in completed_arms]

    cmp_ = payload.get("comparison", {}) or {}
    warnings = list(cmp_.get("warnings", []) or [])
    plan = payload.get("plan", {}) or {}
    n_tests = len(tests)
    return {
        "file": file_name,
        "timestamp": payload.get("timestamp"),
        "kernel_release": cmp_.get("kernel_release") or plan.get("kernel_release"),
        "workload_mode": plan.get("workload_mode"),
        "stress_fraction": plan.get("stress_fraction"),
        "low_floor": plan.get("low_floor"),
        "min_change_interval_seconds": plan.get("min_change_interval_seconds"),
        "monitor_duration_seconds": plan.get("monitor_duration_seconds"),
        "initial_compaction_proactiveness": cmp_.get("initial_compaction_proactiveness"),
        "pairs": max((len(v) for v in by_arm_trials.values()), default=0),
        "arms": arms_out,
        "completed_arms": completed_arms,
        "missing_arms": missing_arms,
        "tests": tests,
        "warnings": warnings,
        "caveats": [
            f"{n_tests} two-sided paired Wilcoxon signed-rank tests vs static-default with Holm-Bonferroni correction and seeded 95% bootstrap CIs.",
            "Counters are system-wide (WSL2/VM); trials are not isolated from other host activity unless reset between trials.",
            "Results are exploratory, not a validated claim of adaptive benefit.",
        ],
    }


class DashboardState:
    """Thread-safe state holding live tracker, V6 policy, and recent samples."""

    def __init__(self, log_dir: Path = DEFAULT_LOG_DIR, history_limit: int = 120, enable_interval_signals: bool = False):
        self.log_dir = Path(log_dir)
        self.tracker = HighOrderBaselineTracker(window_size=5)
        self.policy = AdaptivePolicy()
        self.policy_v7 = AdaptivePolicyV7()
        self.history: deque[dict[str, Any]] = deque(maxlen=history_limit)
        self._lock = threading.Lock()
        self.estimator = IntervalSignalEstimator() if enable_interval_signals else None
        self._last_sample = None
        self._cached = None
        self._closed = False
        self._analysis_cache: dict[str, tuple[Any, Any]] = {}
        self.simulator = FragTuneSimulator(history_limit=history_limit)
        self._verification_process = None
        self._controller_process = None
        self._controller_started_at = None
        self._controller_original_value = None
        self._controller_stop_requested = False
        self._controller_log_path = self.log_dir / "dashboard_live_controller.txt"

    def controller_status(self):
        with self._lock:
            proc = self._controller_process
            code = proc.poll() if proc else None
            running = proc is not None and code is None
            last = None
            files = sorted((p for p in self.log_dir.glob("controller_v7_observe_*.csv") if p.stat().st_mtime >= self._controller_started_at), key=lambda p: p.stat().st_mtime_ns) if proc and self._controller_started_at and self.log_dir.is_dir() else []
            if files:
                try:
                    with files[-1].open(newline="", encoding="utf-8") as f:
                        for row in csv.DictReader(f):
                            last = row
                except OSError:
                    pass
            try:
                value = Path("/proc/sys/vm/compaction_proactiveness").read_text(encoding="ascii").strip()
            except OSError:
                value = None
            return {"running": running, "exit_code": code, "started": proc is not None,
                    "privileged": bool(getattr(os, "geteuid", lambda: -1)() == 0),
                    "kernel_value": value, "original_value": self._controller_original_value,
                    "restored": (value == self._controller_original_value if proc and not running and value is not None and self._controller_original_value is not None else None),
                    "stop_requested": self._controller_stop_requested, "last_sample": last}

    def start_controller(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Dashboard closed")
            if getattr(os, "geteuid", lambda: -1)() != 0:
                raise ValueError("Restart the dashboard with sudo to enable live actuation")
            if self._controller_process and self._controller_process.poll() is None:
                raise ValueError("Live controller is already running")
            if self._verification_process and self._verification_process.poll() is None:
                raise ValueError("Wait for the running verification workload to finish")
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self._controller_original_value = Path("/proc/sys/vm/compaction_proactiveness").read_text(encoding="ascii").strip()
            self._controller_stop_requested = False
            self._controller_started_at = time.time()
            with self._controller_log_path.open("a", encoding="utf-8") as log:
                self._controller_process = subprocess.Popen(
                    [sys.executable, "-u", str(PROJECT_DIR / "controller_v7_monitor.py"), "--apply", "--enable-interval-signals", "--duration-seconds", "300", "--interval-seconds", "5", "--min-change-interval-seconds", "60", "--log-dir", str(self.log_dir)],
                    cwd=str(REPO_ROOT), stdout=log, stderr=subprocess.STDOUT,
                )

    def stop_controller(self):
        with self._lock:
            proc = self._controller_process
            if not proc or proc.poll() is not None:
                return
            self._controller_stop_requested = True
            proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Controller is still stopping; check dashboard_live_controller.txt")

    def verification_status(self):
        with self._lock:
            proc = self._verification_process
            code = proc.poll() if proc else None
            return {"status": "idle" if proc is None else ("running" if code is None else ("completed" if code == 0 else "failed")), "exit_code": code}

    def start_verification(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Dashboard closed")
            if self._verification_process and self._verification_process.poll() is None:
                raise ValueError("A verification workload is already running")
            if sys.platform != "linux":
                raise ValueError("Live verification requires Linux or WSL")
            self._verification_process = subprocess.Popen(
                [sys.executable, str(PROJECT_DIR / "fragmentation_workload.py"), "--total-mib", "512", "--thp-mib", "128", "--verification-hold", "--log-dir", str(self.log_dir)],
                cwd=str(REPO_ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return {"status": "running"}

    def sim_state(self, advance: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dashboard closed")
            if advance and self.simulator.running:
                return self.simulator.step(self.simulator.speed)
            return self.simulator.state()

    def sim_control(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dashboard closed")
            return self.simulator.configure(payload)

    def _cached_by_mtime(self, key: str, pattern: str, compute):
        """Recompute an analysis only when matching log files changed (name, mtime, size)."""
        if not self.log_dir.is_dir():
            return compute()
        sig = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(self.log_dir.glob(pattern)))
        with self._lock:
            hit = self._analysis_cache.get(key)
            if hit is not None and hit[0] == sig:
                return hit[1]
        value = compute()
        with self._lock:
            self._analysis_cache[key] = (sig, value)
        return value

    def close(self):
        self.stop_controller()
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self.estimator is not None:
                self.estimator.close()

    def sample_overview(self) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("Dashboard closed")
            now = time.monotonic()
            if self._last_sample is not None and now - self._last_sample < 5.0:
                return self._cached
            if self._last_sample is not None and now - self._last_sample > 15.0:
                self.policy.transition_streak = 0
                self.policy.pending_mode = None
                if self.estimator is not None:
                    self.estimator.prev_vmstat = None
                    self.estimator.prev_time = None
            report = detect_capabilities()
            snapshot, baseline = collect_snapshot_with_baseline(self.tracker)
            if self.estimator is not None:
                thp, cost = self.estimator.sample()
                snapshot = replace(snapshot, thp_demand_score=thp, compaction_cost_score=cost)
            readiness = evaluate_readiness(report, score_signals_from_snapshot(snapshot))
            policy_sample = to_controller_telemetry(snapshot)
            if not readiness["telemetry_ready"]:
                policy_sample = replace(policy_sample, pressure_pct=None)
            policy_result = self.policy.update(policy_sample)
            stall_rate = getattr(self.estimator, "last_compact_stall_rate", None) if self.estimator is not None else None
            fallback_rate = getattr(self.estimator, "last_thp_fallback_rate", None) if self.estimator is not None else None
            policy_v7_result = self.policy_v7.update(
                policy_sample,
                compact_stall_rate=stall_rate if isinstance(stall_rate, (int, float)) and not isinstance(stall_rate, bool) else None,
                thp_fallback_rate=fallback_rate if isinstance(fallback_rate, (int, float)) and not isinstance(fallback_rate, bool) else None,
            )

            timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
            point = {
                "timestamp": timestamp,
                "pressure_pct": snapshot.pressure_pct,
                "low_order_share_pct": snapshot.low_order_share_pct,
                "high_order_blocks": snapshot.high_order_blocks,
                "high_order_loss_pct": snapshot.high_order_loss_pct,
                "baseline_state": baseline.state,
                "baseline_blocks": baseline.baseline_blocks,
                "score": policy_result["score"],
                "mode": policy_result["mode"],
                "state": policy_result["state"],
                "action": policy_result["action"],
            }
            self.history.append(point)

            pagetype_info = {
                "path": str(PAGETYPEINFO_PATH),
                "exists": PAGETYPEINFO_PATH.exists(),
                "readable_by_process": os.access(PAGETYPEINFO_PATH, os.R_OK),
            }

            self._last_sample = now
            self._cached = {
                "generated_at": timestamp,
                "environment": {
                    "kernel_release": report["kernel_release"],
                    "system": report["system"],
                    "is_root": report["is_root"],
                    "thp_enabled": report.get("thp", {}).get("thp_enabled", {}).get("preview"),
                    "thp_defrag": report.get("thp", {}).get("thp_defrag", {}).get("preview"),
                    "compaction_proactiveness": report.get("compaction_proactiveness", {}),
                    "pagetypeinfo": pagetype_info,
                    "vmstat_compact_thp_counter_count": report.get("vmstat_compact_thp_counter_count", 0),
                },
                "readiness": readiness,
                "interval_signals": {
                    "enabled": self.estimator is not None,
                    "tracefs_active": bool(self.estimator and self.estimator.tracefs_active),
                },
                "telemetry": {
                    "pressure_pct": snapshot.pressure_pct,
                    "low_order_share_pct": snapshot.low_order_share_pct,
                    "high_order_blocks": snapshot.high_order_blocks,
                    "high_order_loss_pct": snapshot.high_order_loss_pct,
                    "thp_demand_score": snapshot.thp_demand_score,
                    "compaction_cost_score": snapshot.compaction_cost_score,
                    "free_blocks_by_order": snapshot.free_blocks_by_order,
                    "baseline": {
                        "state": baseline.state,
                        "baseline_blocks": baseline.baseline_blocks,
                        "change_pct": baseline.change_pct,
                        "samples_collected": getattr(baseline, "samples_collected", None),
                    },
                    "errors": list(snapshot.errors),
                },
                "policy": policy_result,
                "policy_v7": policy_v7_result,
                "policy_detail": {
                    "pending_mode": self.policy.pending_mode,
                    "dwell_progress": self.policy.transition_streak,
                    "min_dwell_samples": self.policy.min_dwell_samples,
                    "v7_pending_mode": self.policy_v7.pending_mode,
                    "v7_dwell_progress": self.policy_v7.transition_streak,
                    "v7_up_dwell_samples": self.policy_v7.up_dwell_samples,
                    "v7_down_dwell_samples": self.policy_v7.down_dwell_samples,
                    "cost_brake_active": (
                        snapshot.compaction_cost_score is not None
                        and snapshot.compaction_cost_score >= self.policy.cost_brake_threshold
                    ),
                    "cost_brake_threshold": self.policy.cost_brake_threshold,
                    "actuator_status": "DASHBOARD_READ_ONLY",
                },
                "live_history": list(self.history),
            }
            return self._cached

    def list_logs(self) -> dict[str, list[str]]:
        if not self.log_dir.is_dir():
            return {"monitor": [], "controlled": [], "thp": [], "audit": [], "workloads": [], "paired": []}
        return {
            "monitor": sorted(
                p.name for p in self.log_dir.glob("controller_v*_observe_*.csv")
            ),
            "controlled": sorted(p.name for p in self.log_dir.glob("controlled_experiment_*.csv")),
            "thp": sorted(p.name for p in self.log_dir.glob("thp_comparison_*.json")),
            "audit": sorted(p.name for p in self.log_dir.glob("signal_audit_*.json")),
            "workloads": sorted(p.name for p in self.log_dir.glob("frag_workload_*.json")),
            "paired": sorted(p.name for p in self.log_dir.glob("paired_trials_*.json")),
        }

    def latest_live_capture(self) -> Optional[dict[str, Any]]:
        """Return a compact summary of the newest WSL live-demo capture."""
        root = self.log_dir / "live_demo_capture"
        if not root.is_dir():
            return None
        candidates = sorted((p for p in root.iterdir() if p.is_dir() and (p / "kernel.csv").is_file()), key=lambda p: p.name)
        if not candidates:
            return None
        folder = candidates[-1]
        try:
            with (folder / "kernel.csv").open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        except OSError:
            return None
        if not rows:
            return None
        last = rows[-1]
        peak_load = max((_safe_float(row.get("allocated_mib")) or 0 for row in rows), default=0)
        min_available = min((_safe_float(row.get("available_mib")) or 0 for row in rows), default=0)
        controller_files = sorted(folder.glob("controller_v7_observe_*.csv"))
        controller_samples = 0
        mode_changes = 0
        if controller_files:
            try:
                with controller_files[-1].open(newline="", encoding="utf-8") as handle:
                    controller_rows = list(csv.DictReader(handle))
                controller_samples = len(controller_rows)
                mode_changes = sum(1 for row in controller_rows if row.get("state") == "MODE_CHANGED")
            except OSError:
                pass
        return {
            "capture": folder.name,
            "peak_load_mib": round(peak_load),
            "min_available_mib": round(min_available),
            "final_proactiveness": _safe_float(last.get("proactiveness")),
            "controller_samples": controller_samples,
            "mode_changes": mode_changes,
            "has_evidence_svg": (folder / "evidence.svg").is_file(),
        }

    def latest_live_capture_svg(self) -> Optional[Path]:
        capture = self.latest_live_capture()
        if not capture or not capture["has_evidence_svg"]:
            return None
        path = self.log_dir / "live_demo_capture" / str(capture["capture"]) / "evidence.svg"
        return path if path.is_file() else None

    def read_monitor_log(self, filename: str) -> dict[str, Any]:
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            raise ValueError("Invalid log filename")
        path = self.log_dir / filename
        if (
            not path.is_file()
            or not (filename.startswith("controller_v6_observe_") or filename.startswith("controller_v7_observe_"))
            or path.suffix != ".csv"
        ):
            raise FileNotFoundError(f"Monitor log not found: {filename}")
        rows = []
        with path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                rows.append({
                    "timestamp": row.get("timestamp"),
                    "elapsed_seconds": _safe_float(row.get("elapsed_seconds")),
                    "memory_pressure_pct": _safe_float(row.get("memory_pressure_pct")),
                    "low_order_free_pages_pct": _safe_float(row.get("low_order_free_pages_pct")),
                    "high_order_blocks_all_zones": _safe_float(row.get("high_order_blocks_all_zones")),
                    "high_order_baseline_state": row.get("high_order_baseline_state"),
                    "high_order_loss_pct": _safe_float(row.get("high_order_loss_pct")),
                    "thp_demand_score": _safe_float(row.get("thp_demand_score")),
                    "compaction_cost_score": _safe_float(row.get("compaction_cost_score")),
                    "score": _safe_float(row.get("score")),
                    "mode": row.get("mode"),
                    "state": row.get("state"),
                    "action": row.get("action"),
                    "reason": row.get("reason"),
                    "transition_streak": _safe_float(row.get("transition_streak")),
                    "actuator_mode": row.get("actuator_mode") or None,
                    "actuator_value": _safe_float(row.get("actuator_value")),
                    "actuator_status": row.get("actuator_status") or None,
                    "kernel_interfaces_written": (row.get("kernel_interfaces_written") or "").strip().lower() == "true",
                })
        return {"file": filename, "row_count": len(rows), "rows": rows}

    def controlled_analysis(self) -> dict[str, Any]:
        if not self.log_dir.is_dir():
            return {"runs": []}
        return self._cached_by_mtime("controlled", "controlled_experiment_*.csv", self._controlled_compute)

    def _controlled_compute(self) -> dict[str, Any]:
        runs = []
        for path in sorted(self.log_dir.glob("controlled_experiment_*.csv")):
            result = analyze_controlled_file(path)
            with path.open(newline="", encoding="utf-8") as handle:
                header = next(csv.reader(handle), [])
            scope = "all_zones" if "aggregate_free_blocks_by_order" in header else "legacy_normal_only"
            result["scope"] = scope
            result["file_name"] = path.name
            runs.append(result)
        return {"runs": runs}

    def thp_analysis(self) -> dict[str, Any]:
        if not self.log_dir.is_dir():
            return {"groups": [], "rejected": []}
        return self._cached_by_mtime(
            "thp", "thp_comparison_*.json",
            lambda: analyze_thp_files(sorted(self.log_dir.glob("thp_comparison_*.json"))),
        )

    def audit_analysis(self) -> dict[str, Any]:
        if not self.log_dir.is_dir():
            return {"audits": []}
        audits = []
        for path in sorted(self.log_dir.glob("signal_audit_*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            audits.append({
                "file": path.name,
                "kernel_interfaces_written": payload.get("kernel_interfaces_written"),
                "interval_count": len(payload.get("intervals", [])),
                "overall": payload.get("overall"),
                "limitations": payload.get("limitations", []),
            })
        return {"audits": audits}

    def workload_analysis(self) -> dict[str, Any]:
        if not self.log_dir.is_dir():
            return {"workloads": []}
        workloads = []
        for path in sorted(self.log_dir.glob("frag_workload_*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            workloads.append({
                "file": path.name,
                "mode": payload.get("mode", "standard"),
                "timestamp": payload.get("timestamp"),
                "configuration": payload.get("configuration", {}),
                "thp_allocation_latency_ms": payload.get("thp_allocation_latency_ms"),
                "total_duration_seconds": payload.get("total_duration_seconds"),
                "vmstat_deltas": payload.get("vmstat_deltas", {}),
            })
        return {"workloads": workloads}

    def paired_analysis(self) -> dict[str, Any]:
        def compute() -> dict[str, Any]:
            reports = []
            skipped = []
            for path in sorted(self.log_dir.glob("paired_trials_*.json")):
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    reports.append(summarize_paired_report(payload, path.name))
                except (OSError, json.JSONDecodeError, TypeError, ValueError, KeyError) as exc:
                    skipped.append({"file": path.name, "error": type(exc).__name__})
            return {"reports": reports, "skipped": skipped}
        if not self.log_dir.is_dir():
            return {"reports": [], "skipped": []}
        return self._cached_by_mtime("paired", "paired_trials_*.json", compute)

    @staticmethod
    def paired_csv(report: dict[str, Any]) -> str:
        import io
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["arm", "trials", "thp_success_median", "latency_median_ms", "latency_min_ms",
                    "latency_max_ms", "compact_stalls", "cpu_median_s", "kernel_writes", "blocked_samples", "total_samples"])
        for arm, a in report["arms"].items():
            lat = a.get("latency_ms") or {}
            thp = a.get("thp_success_rate") or {}
            cpu = a.get("compaction_cpu_seconds") or {}
            w.writerow([arm, a["trial_count"], thp.get("median"), lat.get("median"), lat.get("minimum"),
                        lat.get("maximum"), a.get("total_compact_stalls"), cpu.get("median"),
                        a.get("kernel_writes"), a.get("blocked_samples"), a.get("total_samples")])
        w.writerow([])
        w.writerow(["arm", "baseline", "metric", "n_pairs", "median_diff", "ci_95_low", "ci_95_high",
                    "rank_biserial", "p_value", "p_adjusted_holm", "significant_holm_0_05", "significant_at_0_05"])
        for t in report["tests"]:
            w.writerow([t["arm"], t["baseline"], t["metric"], t["n_pairs"],
                        t.get("median_diff"), t.get("ci_95_low"), t.get("ci_95_high"),
                        t.get("rank_biserial"), t["p_value"], t.get("p_adjusted_holm"),
                        t.get("significant_holm_0_05"), t["significant_at_0_05"]])
        return buf.getvalue()


class FragTuneRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler serving static HTML and read-only JSON telemetry APIs."""

    def __init__(self, *args, state: DashboardState, static_dir: Path, **kwargs):
        self.state = state
        self.static_dir = static_dir
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args) -> None:
        return

    def _security_headers(self) -> None:
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def _send_json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK, etag: bool = False) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        tag = None
        if etag and status == HTTPStatus.OK:
            tag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
            if self.headers.get("If-None-Match") == tag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", tag)
                self._security_headers()
                self.end_headers()
                return
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if tag:
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text: str, content_type: str, filename: str) -> None:
        body = text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html_path: Path) -> None:
        if not html_path.is_file():
            self._send_json({"error": "Dashboard UI file missing"}, HTTPStatus.NOT_FOUND)
            return
        body = html_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_svg(self, svg_path: Path) -> None:
        body = svg_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/svg+xml")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path

        if route in ("/", "/index.html"):
            self._send_html(self.static_dir / "index.html")
            return
        if route == "/verification":
            self._send_html(self.static_dir / "verification.html")
            return
        if route == "/api/overview":
            self._send_json(self.state.sample_overview())
            return
        if route == "/api/verification/status":
            self._send_json(self.state.verification_status())
            return
        if route == "/api/controller/status":
            self._send_json(self.state.controller_status())
            return
        if route == "/api/sim/state":
            query = parse_qs(parsed.query)
            advance = query.get("advance", ["0"])[0].lower() in ("1", "true", "yes")
            self._send_json(self.state.sim_state(advance=advance))
            return
        if route == "/api/logs":
            self._send_json(self.state.list_logs())
            return
        if route == "/api/capture/latest":
            self._send_json({"capture": self.state.latest_live_capture()})
            return
        if route == "/api/capture/latest/evidence.svg":
            path = self.state.latest_live_capture_svg()
            if path is None:
                self._send_json({"error": "No live-capture SVG found"}, HTTPStatus.NOT_FOUND)
            else:
                self._send_svg(path)
            return
        if route == "/api/logs/monitor":
            query = parse_qs(parsed.query)
            filename = query.get("file", [""])[0]
            try:
                self._send_json(self.state.read_monitor_log(filename))
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            return
        if route == "/healthz":
            self._send_json({"status": "ok", "read_only": True})
            return
        if route == "/api/config":
            self._send_json(policy_config(), etag=True)
            return
        if route == "/api/analysis/controlled":
            self._send_json(self.state.controlled_analysis(), etag=True)
            return
        if route == "/api/analysis/thp":
            self._send_json(self.state.thp_analysis(), etag=True)
            return
        if route == "/api/analysis/audit":
            self._send_json(self.state.audit_analysis(), etag=True)
            return
        if route == "/api/analysis/workloads":
            self._send_json(self.state.workload_analysis(), etag=True)
            return
        if route == "/api/analysis/paired":
            query = parse_qs(parsed.query)
            fmt = query.get("format", ["json"])[0]
            data = self.state.paired_analysis()
            if fmt in ("csv", "json-download"):
                if not data["reports"]:
                    self._send_json({"error": "No paired_trials_*.json found"}, HTTPStatus.NOT_FOUND)
                    return
                report = data["reports"][-1]
                if fmt == "csv":
                    self._send_text(self.state.paired_csv(report), "text/csv; charset=utf-8", "fragtune_paired_summary.csv")
                else:
                    self._send_text(json.dumps(report, indent=2), "application/json; charset=utf-8", "fragtune_paired_summary.json")
                return
            self._send_json(data, etag=True)
            return
        self._send_json({"error": f"Unknown endpoint: {route}"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path
        if route in ("/api/verification/start", "/api/controller/start", "/api/controller/stop"):
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            try:
                request_host = urlparse(f"http://{host}").hostname
            except ValueError:
                request_host = None
            if (not request_host or not is_loopback_host(request_host)
                    or origin not in (f"http://{host}", f"https://{host}")
                    or not self.headers.get("Content-Type", "").startswith("application/json")):
                self._send_json({"error": "Same-origin JSON request required"}, HTTPStatus.FORBIDDEN)
                return
            try:
                if route == "/api/controller/start":
                    if not is_loopback_host(self.server.server_address[0]):
                        raise ValueError("Live actuation requires a loopback-only dashboard")
                    self.state.start_controller()
                    self._send_json(self.state.controller_status())
                elif route == "/api/controller/stop":
                    self.state.stop_controller()
                    self._send_json(self.state.controller_status())
                else:
                    self._send_json(self.state.start_verification())
            except (ValueError, RuntimeError, OSError) as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
            return
        if route != "/api/sim/control":
            self._send_json({"error": f"Unknown endpoint: {route}"}, HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json({"error": "Invalid Content-Length"}, HTTPStatus.BAD_REQUEST)
            return
        if length < 0 or length > 16384:
            self._send_json({"error": "Request body too large"}, HTTPStatus.BAD_REQUEST)
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "Invalid JSON body"}, HTTPStatus.BAD_REQUEST)
            return
        if not isinstance(payload, dict):
            self._send_json({"error": "JSON body must be an object"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            self._send_json(self.state.sim_control(payload))
        except (TypeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)


class DashboardHTTPServer(ThreadingHTTPServer):
    def server_close(self):
        try:
            super().server_close()
        finally:
            if hasattr(self, "state"):
                self.state.close()


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    log_dir: Path = DEFAULT_LOG_DIR,
    static_dir: Path = STATIC_DIR,
    enable_interval_signals: bool = False,
    allow_remote: bool = False,
) -> tuple[ThreadingHTTPServer, DashboardState]:
    if not allow_remote and not is_loopback_host(host):
        raise ValueError(
            f"Refusing to bind the unauthenticated dashboard to non-loopback host {host!r}; "
            "pass --allow-remote to override (the dashboard has no authentication)."
        )
    state = DashboardState(log_dir=log_dir, enable_interval_signals=enable_interval_signals)
    handler = partial(FragTuneRequestHandler, state=state, static_dir=static_dir)
    try:
        server = DashboardHTTPServer((host, port), handler)
    except BaseException:
        state.close()
        raise
    server.state = state
    return server, state


def serve_dashboard(host: str = "127.0.0.1", port: int = 8765, log_dir: Path = DEFAULT_LOG_DIR, enable_interval_signals: bool = False, allow_remote: bool = False) -> None:
    server, _ = create_server(host=host, port=port, log_dir=log_dir, enable_interval_signals=enable_interval_signals, allow_remote=allow_remote)
    actual_host, actual_port = server.server_address
    print(f"FragTune Web Dashboard listening at http://{actual_host}:{actual_port}")
    print("The dashboard observes telemetry; the live V7 controller may be started explicitly from the dashboard. " + ("Private tracefs instrumentation is enabled if available." if enable_interval_signals else "Interval instrumentation is disabled."))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down FragTune dashboard.")
    finally:
        server.server_close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    parser.add_argument("--enable-interval-signals", action="store_true", help="Opt-in experimental interval scores and private tracefs instrumentation")
    parser.add_argument("--allow-remote", action="store_true", help="allow binding a non-loopback host (dashboard is unauthenticated)")
    args = parser.parse_args(argv)
    try:
        serve_dashboard(host=args.host, port=args.port, log_dir=args.log_dir, enable_interval_signals=args.enable_interval_signals, allow_remote=args.allow_remote)
    except ValueError as exc:
        print(exc)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
