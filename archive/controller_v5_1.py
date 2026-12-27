#!/usr/bin/env python3
"""FragTune V5: workload-aware, read-only recommendation controller."""

import csv
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

INTERVAL = 5
BASELINE_SAMPLES = 5
BASELINE_MAX_RANGE_PCT = 2.0
CONFIRM_SAMPLES = 3
PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0
EVENT_MAX_AGE_SECONDS = 90

ROOT = Path.home() / "FragTune"
EVENTS_PATH = ROOT / "logs" / "workload_v5_events.csv"
LOG_PATH = ROOT / "logs" / "controller_v5_1.csv"

PHASES = {
    "BASELINE",
    "ALLOCATING",
    "ALLOCATED_AND_HELD",
    "RELEASING",
    "RELEASED",
    "COMPLETE",
}


def now():
    return datetime.now(timezone.utc)


def read_pressure():
    values = {}
    with open("/proc/meminfo", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0] in (
                "MemTotal:", "MemAvailable:"
            ):
                values[parts[0]] = int(parts[1])

    total = values.get("MemTotal:")
    available = values.get("MemAvailable:")
    if total is None or available is None or total <= 0:
        return None

    available = min(max(available, 0), total)
    return (total - available) / total * 100.0


def read_order9_blocks():
    with open("/proc/buddyinfo", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 5 or parts[3] != "Normal":
                continue

            counts = [int(x) for x in parts[4:]]
            if len(counts) < 10:
                return None

            return sum(counts[9:])
    return None


def read_workload_phase():
    """Return the latest phase only if its event timestamp is fresh."""
    if not EVENTS_PATH.exists():
        return "UNKNOWN", "", "EVENT_LOG_MISSING"

    try:
        with EVENTS_PATH.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        if not rows:
            return "UNKNOWN", "", "EVENT_LOG_EMPTY"

        event = rows[-1]
        phase = event.get("phase", "")
        stamp = event.get("timestamp", "")
        pid = event.get("pid", "")

        event_time = datetime.fromisoformat(stamp)
        if event_time.tzinfo is None:
            return "UNKNOWN", pid, "EVENT_TIMEZONE_MISSING"

        age = (now() - event_time.astimezone(timezone.utc)).total_seconds()

        if phase not in PHASES:
            return "UNKNOWN", pid, "UNKNOWN_PHASE"
        if age < -5:
            return "UNKNOWN", pid, "EVENT_FROM_FUTURE"
        if age > EVENT_MAX_AGE_SECONDS:
            return "IDLE", pid, "LAST_EVENT_STALE"

        if phase == "COMPLETE":
            return "IDLE", pid, "EXPERIMENT_COMPLETE"

        return phase, pid, "FRESH_EVENT"

    except (OSError, ValueError, csv.Error):
        return "UNKNOWN", "", "EVENT_READ_ERROR"


class WorkloadAwarePolicy:
    def __init__(self):
        self.samples = []
        self.baseline = None
        self.streak = 0
        self.workload_pid = None

    def update(self, pressure, blocks, phase, event_status, workload_pid=""):
        if self.workload_pid is None:
            self.workload_pid = workload_pid
        elif workload_pid != self.workload_pid:
            self.workload_pid = workload_pid
            self.samples.clear()
            self.baseline = None
            self.streak = 0

        result = {
            "state": "",
            "reason": "",
            "baseline": self.baseline,
            "drop_pct": None,
            "streak": self.streak,
            "confirmed": False,
        }

        if pressure is None or blocks is None or pressure < 0 or blocks < 0:
            self.samples.clear()
            self.streak = 0
            result.update(
                state="INVALID_SAMPLE",
                reason="Missing or invalid memory measurement",
                streak=0,
            )
            return result

        # Baseline collection requires a fresh, explicitly valid phase.
        # Stale, missing, or unknown event data must never establish a baseline.
        if self.baseline is None:
            if event_status != "FRESH_EVENT":
                self.samples.clear()
                self.streak = 0
                result.update(
                    state="WAITING_FOR_VALID_EVENT",
                    reason=f"Cannot establish baseline: {event_status}",
                    streak=0,
                )
                return result

            if phase != "BASELINE":
                self.samples.clear()
                result.update(
                    state="WAITING_FOR_BASELINE_PHASE",
                    reason=f"Baseline unavailable during phase {phase}",
                    streak=0,
                )
                self.streak = 0
                return result

            self.samples.append(float(blocks))
            result["streak"] = 0

            if len(self.samples) < BASELINE_SAMPLES:
                result.update(
                    state="COLLECTING_BASELINE",
                    reason=f"Collecting stable baseline ({len(self.samples)}/{BASELINE_SAMPLES})",
                )
                return result

            candidate = mean(self.samples)
            variation = (
                (max(self.samples) - min(self.samples)) / candidate * 100
                if candidate > 0 else float("inf")
            )
            self.samples.clear()

            if candidate <= 0 or variation > BASELINE_MAX_RANGE_PCT:
                result.update(
                    state="BASELINE_UNSTABLE",
                    reason=f"Baseline range {variation:.2f}% exceeds limit",
                )
                return result

            self.baseline = candidate
            result.update(
                state="BASELINE_READY",
                reason=f"Stable baseline accepted; range {variation:.2f}%",
                baseline=self.baseline,
                drop_pct=0.0,
            )
            return result

        drop = (
            (self.baseline - blocks) / self.baseline * 100
            if self.baseline > 0 else 0.0
        )
        result["drop_pct"] = drop

        if phase != "ALLOCATED_AND_HELD":
            self.streak = 0
            result.update(
                state="OBSERVE_ONLY",
                reason=f"Policy evaluated only during ALLOCATED_AND_HELD; phase={phase}",
                streak=0,
            )
            return result

        if event_status != "FRESH_EVENT":
            self.streak = 0
            result.update(
                state="OBSERVE_ONLY",
                reason=f"Workload event is not trustworthy: {event_status}",
                streak=0,
            )
            return result

        if pressure < PRESSURE_THRESHOLD:
            self.streak = 0
            result.update(
                state="OBSERVE_ONLY",
                reason=f"Pressure {pressure:.2f}% below {PRESSURE_THRESHOLD:.1f}%",
                streak=0,
            )
            return result

        if drop < BLOCK_DROP_THRESHOLD:
            self.streak = 0
            result.update(
                state="OBSERVE_ONLY",
                reason=f"Block drop {drop:.2f}% below {BLOCK_DROP_THRESHOLD:.1f}%",
                streak=0,
            )
            return result

        self.streak += 1
        result.update(
            state="REVIEW_HIGHER_TARGET",
            reason="Pressure and block-drop thresholds met during allocation hold",
            streak=self.streak,
            confirmed=self.streak >= CONFIRM_SAMPLES,
        )
        return result


def main():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    policy = WorkloadAwarePolicy()

    try:
        setting = Path(
            "/proc/sys/vm/compaction_proactiveness"
        ).read_text(encoding="utf-8").strip()
    except OSError:
        setting = "unavailable"

    fields = [
        "timestamp", "workload_phase", "workload_pid", "event_status",
        "pressure_pct", "order9_blocks", "baseline_blocks", "drop_pct",
        "current_setting", "state", "reason", "qualifying_streak",
        "confirmed", "action",
    ]

    new_file = not LOG_PATH.exists() or LOG_PATH.stat().st_size == 0

    print("========== FragTune Controller V5 ==========")
    print("Mode: READ-ONLY / RECOMMENDATION ONLY")
    print(f"Current kernel setting: {setting}")
    print(f"Workload events: {EVENTS_PATH}")
    print(f"Log: {LOG_PATH}")
    print("No kernel settings will be changed. Ctrl+C stops the controller.")

    try:
        with LOG_PATH.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            if new_file:
                writer.writeheader()

            while True:
                try:
                    pressure = read_pressure()
                    blocks = read_order9_blocks()
                except (OSError, ValueError):
                    pressure, blocks = None, None

                phase, workload_pid, event_status = read_workload_phase()
                result = policy.update(
                    pressure, blocks, phase, event_status, workload_pid
                )
                stamp = now().astimezone().isoformat()

                print(
                    f"Phase={phase} | event={event_status} | PID={workload_pid or 'N/A'}"
                )
                print(
                    f"Pressure={pressure if pressure is not None else 'N/A'}%"
                    f" | order>=9 blocks={blocks if blocks is not None else 'N/A'}"
                    f" | baseline={result['baseline']}"
                    f" | drop={result['drop_pct']}"
                )
                print(
                    f"State={result['state']} | reason={result['reason']}"
                    f" | streak={result['streak']}"
                    f" | confirmed={result['confirmed']}"
                )
                print("Action: NO_KERNEL_WRITE\n")

                writer.writerow({
                    "timestamp": stamp,
                    "workload_phase": phase,
                    "workload_pid": workload_pid,
                    "event_status": event_status,
                    "pressure_pct": pressure,
                    "order9_blocks": blocks,
                    "baseline_blocks": result["baseline"],
                    "drop_pct": result["drop_pct"],
                    "current_setting": setting,
                    "state": result["state"],
                    "reason": result["reason"],
                    "qualifying_streak": result["streak"],
                    "confirmed": result["confirmed"],
                    "action": "NO_KERNEL_WRITE",
                })
                f.flush()
                time.sleep(INTERVAL)

    except KeyboardInterrupt:
        print("\nController stopped. No kernel settings were changed.")
        print(f"Log: {LOG_PATH}")


if __name__ == "__main__":
    main()
