"""Read-only telemetry adapter for FragTune V6."""

from dataclasses import dataclass
import math
from typing import Optional

from buddy_zones import aggregate_buddyinfo, parse_buddy_zones

from fragmentation_metrics import (
    low_order_free_pages_pct,
    blocks_at_or_above_order,
)

MEMINFO = "/proc/meminfo"
VMSTAT = "/proc/vmstat"
BUDDYINFO = "/proc/buddyinfo"


@dataclass
class TelemetrySnapshot:
    pressure_pct: Optional[float]
    low_order_share_pct: Optional[float]
    high_order_blocks: Optional[int]
    # A baseline-relative availability loss, not a fragmentation percentage.
    # It is populated only by collect_snapshot_with_baseline after a stable
    # positive baseline has been established.
    high_order_loss_pct: Optional[float] = None
    thp_demand_score: Optional[float] = None
    compaction_cost_score: Optional[float] = None
    errors: tuple = ()
    free_blocks_by_order: Optional[list] = None


def _read_text(path):
    try:
        with open(path, encoding="utf-8") as file:
            return file.read()
    except OSError:
        return None


def _parse_key_values(text):
    values = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            values[parts[0].rstrip(":")] = int(parts[1])
        except ValueError:
            continue
    return values


def _parse_normal_buddy_blocks(text):
    """Return the first Normal-zone counts for historical callers/tests."""
    zones = parse_buddy_zones(text)
    if zones is None:
        return None
    return next(
        (counts for (node, zone), counts in zones.items() if zone == "Normal"),
        None,
    )


def _parse_aggregate_buddy_blocks(text):
    """Return system-wide order counts; zone-specific allocability is unknown."""
    return aggregate_buddyinfo(text)


def collect_snapshot():
    """Collect one read-only sample. Unavailable metrics remain None."""
    errors = []

    mem_text = _read_text(MEMINFO)
    buddy_text = _read_text(BUDDYINFO)
    vmstat_text = _read_text(VMSTAT)

    pressure = None
    low_share = None
    high_blocks = None
    blocks = None

    if mem_text is None:
        errors.append("Cannot read /proc/meminfo")
    else:
        mem = _parse_key_values(mem_text)
        total = mem.get("MemTotal")
        available = mem.get("MemAvailable")

        if (
            total is not None
            and available is not None
            and total > 0
            and 0 <= available <= total
        ):
            pressure = round((total - available) / total * 100, 2)
        else:
            errors.append("Invalid or missing memory totals")

    if buddy_text is None:
        errors.append("Cannot read /proc/buddyinfo")
    else:
        blocks = _parse_aggregate_buddy_blocks(buddy_text)
        if blocks is None or len(blocks) <= 9:
            errors.append("Buddy-zone data unavailable, inconsistent, or invalid")
        else:
            low_share = low_order_free_pages_pct(blocks, 9)
            high_blocks = blocks_at_or_above_order(blocks, 9)

    if vmstat_text is None:
        errors.append("Cannot read /proc/vmstat")
    else:
        # Parse to validate accessibility and format. Counter activity
        # alone is not enough to calculate demand or compaction cost.
        _parse_key_values(vmstat_text)

    return TelemetrySnapshot(
        pressure_pct=pressure,
        low_order_share_pct=low_share,
        high_order_blocks=high_blocks,
        high_order_loss_pct=None,
        thp_demand_score=None,
        compaction_cost_score=None,
        errors=tuple(errors),
        free_blocks_by_order=blocks if buddy_text is not None else None,
    )


def _finite_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def high_order_availability_loss_pct(baseline_result):
    """Return a bounded loss score from one validated baseline result.

    The score is the percentage loss of free order-9+ buddy blocks relative to
    a stable positive baseline. It is deliberately unavailable while warming
    up, after a reset, or when the result is malformed. A decline in this
    proxy is not physical-fragmentation proof and does not enable actuation.
    """
    if not getattr(baseline_result, "ready", False):
        return None

    baseline = getattr(baseline_result, "baseline_blocks", None)
    current = getattr(baseline_result, "current_blocks", None)
    if (
        not _finite_number(baseline)
        or baseline <= 0
        or not isinstance(current, int)
        or isinstance(current, bool)
        or current < 0
    ):
        return None

    return round(max(0.0, (float(baseline) - current) / baseline * 100), 2)


def to_controller_telemetry(snapshot):
    """Build V6 input; unsupported signals deliberately remain missing."""
    from controller_v6 import Telemetry

    return Telemetry(
        pressure_pct=snapshot.pressure_pct,
        high_order_loss_pct=snapshot.high_order_loss_pct,
        low_order_share_pct=snapshot.low_order_share_pct,
        thp_demand_score=snapshot.thp_demand_score,
        compaction_cost_score=snapshot.compaction_cost_score,
    )


if __name__ == "__main__":
    snapshot = collect_snapshot()

    print("FragTune read-only telemetry snapshot")
    print("Memory pressure (%):", snapshot.pressure_pct)
    print("Low-order free-page share across zones (%):", snapshot.low_order_share_pct)
    print("Aggregate free blocks at order 9+ across zones:", snapshot.high_order_blocks)
    print("THP demand score:", snapshot.thp_demand_score)
    print("Compaction cost score:", snapshot.compaction_cost_score)
    print("Errors:", snapshot.errors or "None")

    telemetry = to_controller_telemetry(snapshot)
    from controller_v6 import AdaptivePolicy

    result = AdaptivePolicy().update(telemetry)
    print("V6 result:", result)


def collect_snapshot_with_baseline(tracker):
    """
    Collect live telemetry and update a supplied baseline tracker.

    A stable baseline can produce a bounded high-order availability-loss
    proxy. THP demand and compaction cost remain unavailable, so V6 still
    remains in observe-only mode and never triggers kernel actions.
    """
    from dataclasses import replace
    from baseline_tracker import HighOrderBaselineTracker

    if not isinstance(tracker, HighOrderBaselineTracker):
        raise TypeError("tracker must be a HighOrderBaselineTracker")

    snapshot = collect_snapshot()
    blocks = snapshot.free_blocks_by_order
    baseline_result = tracker.update(blocks if blocks is not None else [])

    return replace(
        snapshot,
        high_order_loss_pct=high_order_availability_loss_pct(baseline_result),
        errors=snapshot.errors + (
            () if baseline_result.ready or
            baseline_result.state == "WARMING_UP"
            else (baseline_result.reason,)
        ),
    ), baseline_result
