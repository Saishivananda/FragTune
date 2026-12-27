"""Opt-in interval signal estimators for FragTune V6.

Computes:
1. thp_demand_score (0..100): from /proc/vmstat PMD THP fault & collapse
   interval deltas (reset-safe, bounded).
2. compaction_cost_score (0..100): from tracefs compaction stall duration
   (mm_compaction_begin / mm_compaction_end) when running with tracefs access,
   falling back to None (fail-closed) when tracefs is inaccessible.
"""

from __future__ import annotations

import math

import re
import time
import uuid
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from signal_audit import parse_vmstat


TRACING_ROOT = Path("/sys/kernel/tracing")
COMPACTION_EVENTS = TRACING_ROOT / "events" / "compaction"
TRACE_PIPE = TRACING_ROOT / "trace"
TRACING_ON = TRACING_ROOT / "tracing_on"

# Matches standard Linux ftrace lines like:
#   <...>-1234 [001] ..... 12345.678901: mm_compaction_begin: ...
_TRACE_RE = re.compile(
    r"^\s*.*?-(\d+)\s+\[\d+\]\s+\S+\s+(\d+\.\d+):\s+(mm_compaction_begin|mm_compaction_end):"
)


def compute_thp_demand_score(
    prev_vmstat: Optional[dict[str, Optional[int]]],
    curr_vmstat: Optional[dict[str, Optional[int]]],
) -> Optional[float]:
    """Compute bounded 0..100 THP demand score from interval vmstat deltas.

    Combines THP fault fallback pressure and collapse failure pressure,
    plus a small activity term when THP faults/collapses are actively occurring.
    Returns None if inputs are missing or any counter decreased (reset).
    """
    if prev_vmstat is None or curr_vmstat is None:
        return None

    keys = (
        "thp_fault_alloc",
        "thp_fault_fallback",
        "thp_collapse_alloc",
        "thp_collapse_alloc_failed",
    )
    deltas: dict[str, int] = {}
    for k in keys:
        old = prev_vmstat.get(k)
        new = curr_vmstat.get(k)
        if old is None or new is None or new < old:
            return None
        deltas[k] = new - old

    fault_total = deltas["thp_fault_alloc"] + deltas["thp_fault_fallback"]
    collapse_total = deltas["thp_collapse_alloc"] + deltas["thp_collapse_alloc_failed"]
    total_events = fault_total + collapse_total

    if total_events == 0:
        return 0.0

    failures = deltas["thp_fault_fallback"] + deltas["thp_collapse_alloc_failed"]
    failure_ratio_pct = (failures / total_events) * 100.0
    # Cap activity boost at 25 points (e.g. >= 50 THP events/interval -> 25 pts)
    activity_boost = min(25.0, (total_events / 50.0) * 25.0)
    score = min(100.0, max(0.0, failure_ratio_pct * 0.75 + activity_boost))
    return round(score, 2)


def parse_compaction_stall_seconds(trace_text: str) -> Optional[float]:
    """Sum complete per-task compaction durations; reject incomplete intervals.

    This is aggregate compaction elapsed time, not workload stall attribution.
    """
    total = 0.0
    opened: dict[int, float] = {}
    for line in trace_text.splitlines():
        match = _TRACE_RE.match(line)
        if not match:
            if "mm_compaction_begin:" in line or "mm_compaction_end:" in line:
                return None
            continue
        pid, ts, event = int(match.group(1)), float(match.group(2)), match.group(3)
        if event == "mm_compaction_begin":
            if pid in opened:
                return None
            opened[pid] = ts
        else:
            if pid not in opened or ts < opened[pid]:
                return None
            total += ts - opened.pop(pid)
    return None if opened else total


@dataclass
class TracefsCompactionSampler:
    """Opt-in private trace instance; never modify global trace settings."""

    tracing_root: Path = TRACING_ROOT
    enabled: bool = False
    instance: Optional[Path] = None

    def start(self) -> bool:
        if self.enabled:
            return True
        if self.instance is not None:
            return False
        path = self.tracing_root / "instances" / ("fragtune-" + uuid.uuid4().hex)
        try:
            path.mkdir()
            self.instance = path
            (path / "tracing_on").write_text("0\n", encoding="ascii")
            # A cross-CPU clock is necessary when a task migrates.
            (path / "trace_clock").write_text("global\n", encoding="ascii")
            for event in ("mm_compaction_begin", "mm_compaction_end"):
                (path / "events" / "compaction" / event / "enable").write_text("1\n", encoding="ascii")
            (path / "trace").write_text("\n", encoding="ascii")
            (path / "tracing_on").write_text("1\n", encoding="ascii")
            self.enabled = True
            return True
        except OSError:
            self.stop()
            return False
        except BaseException:
            self.stop()
            raise

    def sample_cost_score(self, interval_seconds: float) -> Optional[float]:
        if not self.enabled or self.instance is None or isinstance(interval_seconds, bool) or not isinstance(interval_seconds, (int, float)) or not math.isfinite(interval_seconds) or interval_seconds <= 0:
            return None
        path = self.instance
        try:
            (path / "tracing_on").write_text("0\n", encoding="ascii")
            text = (path / "trace").read_text(encoding="utf-8", errors="replace")
            (path / "trace").write_text("\n", encoding="ascii")
            (path / "tracing_on").write_text("1\n", encoding="ascii")
        except OSError:
            self.stop()
            return None
        # ftrace reports retained and total entries; reject lost records.
        counts = re.search(r"entries-in-buffer/entries-written:\s*(\d+)/(\d+)", text)
        if counts is None or counts.group(1) != counts.group(2) or "LOST" in text:
            return None
        if sum(bool(_TRACE_RE.match(line)) for line in text.splitlines()) != int(counts.group(1)):
            return None
        stall_s = parse_compaction_stall_seconds(text)
        if stall_s is None:
            return None
        return round(min(100.0, max(0.0, stall_s / interval_seconds * 500.0)), 2)

    def stop(self) -> None:
        self.enabled = False
        if self.instance is None:
            return
        path = self.instance
        try:
            (path / "tracing_on").write_text("0\n", encoding="ascii")
        except OSError:
            pass
        try:
            path.rmdir()
        except OSError as exc:
            warnings.warn(f"Could not remove private trace instance {path}: {exc}")
        else:
            self.instance = None


class IntervalSignalEstimator:
    """Stateful interval estimator for thp_demand_score & compaction_cost_score."""

    def __init__(self, vmstat_path: Path = Path("/proc/vmstat"), use_tracefs: bool = True):
        self.vmstat_path = Path(vmstat_path)
        self.prev_vmstat: Optional[dict[str, Optional[int]]] = None
        self.prev_time: Optional[float] = None
        self.last_compact_stall_rate: Optional[float] = None
        self.last_thp_fallback_rate: Optional[float] = None
        self.tracefs = TracefsCompactionSampler() if use_tracefs else None
        self.tracefs_active = self.tracefs.start() if self.tracefs is not None else False

    @staticmethod
    def _counter_rate(
        prev_vmstat: Optional[dict[str, Optional[int]]],
        curr_vmstat: Optional[dict[str, Optional[int]]],
        key: str,
        dt: float,
    ) -> Optional[float]:
        if prev_vmstat is None or curr_vmstat is None or dt <= 0:
            return None
        old = prev_vmstat.get(key)
        new = curr_vmstat.get(key)
        if old is None or new is None or new < old:
            return None
        return round((new - old) / dt, 4)

    def sample(self) -> tuple[Optional[float], Optional[float]]:
        now = time.monotonic()
        try:
            curr_vmstat = parse_vmstat(self.vmstat_path.read_text(encoding="utf-8"))
        except OSError:
            curr_vmstat = None

        thp_score = compute_thp_demand_score(self.prev_vmstat, curr_vmstat)
        cost_score: Optional[float] = None
        if self.prev_time is not None:
            dt = max(0.05, now - self.prev_time)
            self.last_compact_stall_rate = self._counter_rate(self.prev_vmstat, curr_vmstat, "compact_stall", dt)
            self.last_thp_fallback_rate = self._counter_rate(self.prev_vmstat, curr_vmstat, "thp_fault_fallback", dt)
            if self.tracefs is not None and self.tracefs_active:
                cost_score = self.tracefs.sample_cost_score(dt)
        else:
            self.last_compact_stall_rate = None
            self.last_thp_fallback_rate = None

        if self.tracefs is not None and self.prev_time is None and self.tracefs_active:
            # Discard tracing before the first vmstat baseline.
            self.tracefs.sample_cost_score(1.0)
        if self.tracefs is not None:
            self.tracefs_active = self.tracefs.enabled
        self.prev_vmstat = curr_vmstat
        self.prev_time = now
        return thp_score, cost_score

    def close(self) -> None:
        if self.tracefs is not None:
            self.tracefs.stop()
