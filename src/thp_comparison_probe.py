#!/usr/bin/env python3
"""Bounded, read-only comparison of ordinary and THP-advised mappings.

The probe never writes a kernel interface or changes a global THP setting. It
creates two fresh anonymous mappings of the same bounded size: the first is
explicitly advised not to use THP and the second is explicitly advised to use
THP. Kernel counters are global, so the results are observations, not proof
that activity was caused solely by this process.
"""

from __future__ import annotations

import argparse
import json
import mmap
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional


DEFAULT_SIZE_MIB = 64
DEFAULT_HOLD_SECONDS = 5.0
MAX_SIZE_MIB = 256
MAX_HOLD_SECONDS = 30.0

MEMINFO = Path("/proc/meminfo")
VMSTAT = Path("/proc/vmstat")
PAGES_COLLAPSED = Path(
    "/sys/kernel/mm/transparent_hugepage/khugepaged/pages_collapsed"
)

MEMINFO_KEYS = (
    "MemAvailable",
    "AnonHugePages",
    "ShmemHugePages",
    "FileHugePages",
)
FOCUS_COUNTERS = (
    "pgfault",
    "compact_stall",
    "compact_success",
    "compact_fail",
    "compact_migrate_scanned",
    "compact_free_scanned",
    "thp_fault_alloc",
    "thp_fault_fallback",
    "thp_collapse_alloc",
    "thp_collapse_alloc_failed",
)
MODES = ("ordinary", "thp")


def bounded_size_mib(value: str) -> int:
    """Parse a mapping size that is deliberately capped for this diagnostic."""
    try:
        size_mib = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("size must be an integer") from exc
    if not 1 <= size_mib <= MAX_SIZE_MIB:
        raise argparse.ArgumentTypeError(
            f"size must be between 1 and {MAX_SIZE_MIB} MiB"
        )
    return size_mib


def bounded_hold_seconds(value: str) -> float:
    """Parse a finite, deliberately capped mapping hold time."""
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("hold time must be a number") from exc
    if not 0.0 <= seconds <= MAX_HOLD_SECONDS:
        raise argparse.ArgumentTypeError(
            f"hold time must be between 0 and {MAX_HOLD_SECONDS} seconds"
        )
    return seconds


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--size-mib",
        type=bounded_size_mib,
        default=DEFAULT_SIZE_MIB,
        help=f"mapping size per phase (1-{MAX_SIZE_MIB}; default: %(default)s)",
    )
    parser.add_argument(
        "--hold-seconds",
        type=bounded_hold_seconds,
        default=DEFAULT_HOLD_SECONDS,
        help=(
            "seconds to keep each populated mapping resident "
            f"(0-{MAX_HOLD_SECONDS}; default: %(default)s)"
        ),
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=Path("logs"),
        help="directory for a new, uniquely named JSON result (default: logs)",
    )
    return parser.parse_args(argv)


def read_key_values(path: Path) -> dict[str, int]:
    """Read space-separated kernel key/value data without raising on failure."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}

    values: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            values[parts[0].rstrip(":")] = int(parts[1])
        except ValueError:
            continue
    return values


def read_nonnegative_scalar(path: Path) -> Optional[int]:
    """Read a single non-negative integer such as khugepaged/pages_collapsed."""
    try:
        value = int(path.read_text(encoding="utf-8").strip())
    except (OSError, UnicodeError, ValueError):
        return None
    return value if value >= 0 else None


def snapshot() -> dict[str, Any]:
    """Take a read-only snapshot of the relevant global counters and memory."""
    vmstat = read_key_values(VMSTAT)
    meminfo = read_key_values(MEMINFO)
    return {
        "meminfo_kib": {key: meminfo.get(key) for key in MEMINFO_KEYS},
        "vmstat": {
            key: value
            for key, value in vmstat.items()
            if key.startswith(("compact_", "thp_")) or key == "pgfault"
        },
        "khugepaged_pages_collapsed": read_nonnegative_scalar(PAGES_COLLAPSED),
    }


def numeric_deltas(
    before: dict[str, int], after: dict[str, int]
) -> dict[str, Optional[int]]:
    """Return after-minus-before deltas, preserving unavailable data as None."""
    return {
        key: (
            after[key] - before[key]
            if key in before and key in after
            else None
        )
        for key in sorted(set(before) | set(after))
    }


def snapshot_deltas(
    before: dict[str, Any], after: dict[str, Any]
) -> dict[str, Any]:
    """Calculate deltas for one phase without assuming a counter is present."""
    pages_before = before["khugepaged_pages_collapsed"]
    pages_after = after["khugepaged_pages_collapsed"]
    return {
        "vmstat": numeric_deltas(before["vmstat"], after["vmstat"]),
        "meminfo_kib": numeric_deltas(
            {
                key: value
                for key, value in before["meminfo_kib"].items()
                if value is not None
            },
            {
                key: value
                for key, value in after["meminfo_kib"].items()
                if value is not None
            },
        ),
        "khugepaged_pages_collapsed": (
            pages_after - pages_before
            if pages_before is not None and pages_after is not None
            else None
        ),
    }


def advice_for_mode(mode: str) -> tuple[int, str]:
    """Return the per-mapping advice for a supported comparison phase."""
    if mode == "ordinary":
        attribute = "MADV_NOHUGEPAGE"
    elif mode == "thp":
        attribute = "MADV_HUGEPAGE"
    else:
        raise ValueError(f"unsupported comparison mode: {mode}")

    if not hasattr(mmap, attribute):
        raise RuntimeError(f"{attribute} is unavailable in this Python build")
    if not hasattr(mmap.mmap, "madvise"):
        raise RuntimeError("mmap.madvise is unavailable in this Python build")
    return getattr(mmap, attribute), attribute


def touch_mapping(region: mmap.mmap) -> None:
    """Fault in the complete mapping one base page at a time."""
    for offset in range(0, len(region), mmap.PAGESIZE):
        region[offset] = 1


def run_phase(mode: str, size_mib: int, hold_seconds: float) -> dict[str, Any]:
    """Run one bounded comparison phase and always release its mapping."""
    expected_advice = {
        "ordinary": "MADV_NOHUGEPAGE",
        "thp": "MADV_HUGEPAGE",
    }.get(mode, "unavailable")
    phase: dict[str, Any] = {
        "mode": mode,
        "advice": expected_advice,
        "size_mib": size_mib,
        "hold_seconds": hold_seconds,
        "status": "FAILED_SAFELY",
        "before": snapshot(),
    }

    try:
        advice, phase["advice"] = advice_for_mode(mode)
        with mmap.mmap(
            -1,
            size_mib * 1024 * 1024,
            flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
            prot=mmap.PROT_READ | mmap.PROT_WRITE,
        ) as region:
            region.madvise(advice)
            touch_mapping(region)
            if hold_seconds:
                time.sleep(hold_seconds)
            phase["during"] = snapshot()
            phase["during_deltas"] = snapshot_deltas(
                phase["before"], phase["during"]
            )
            phase["status"] = "COMPLETED"
    except (OSError, ValueError, RuntimeError) as exc:
        phase["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        phase["after_release"] = snapshot()
        phase["release_deltas"] = snapshot_deltas(
            phase["before"], phase["after_release"]
        )

    return phase


def _format(value: Optional[int]) -> str:
    return "unavailable" if value is None else str(value)


def show_phase(phase: dict[str, Any]) -> None:
    """Print a compact human-readable phase result."""
    print(f"\n===== {phase['mode'].upper()} ({phase['advice']}) =====")
    print("status:", phase["status"])
    print("before meminfo (KiB):", phase["before"]["meminfo_kib"])

    during = phase.get("during")
    if during is not None:
        print("during meminfo (KiB):", during["meminfo_kib"])
        deltas = phase["during_deltas"]
        print("before -> during deltas:")
        for counter in FOCUS_COUNTERS:
            print(f"  {counter}: {_format(deltas['vmstat'].get(counter))}")
        print(
            "  khugepaged_pages_collapsed:",
            _format(deltas["khugepaged_pages_collapsed"]),
        )
    else:
        print("error:", phase.get("error", "phase did not produce a sample"))

    print("after-release meminfo (KiB):", phase["after_release"]["meminfo_kib"])


def write_new_result(log_dir: Path, result: dict[str, Any]) -> Path:
    """Write one new result file with exclusive creation; never replace a log."""
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    for sequence in range(1000):
        suffix = "" if sequence == 0 else f"_{sequence}"
        path = log_dir / f"thp_comparison_{stamp}_{os.getpid()}{suffix}.json"
        try:
            with path.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2, sort_keys=True)
                handle.write("\n")
            return path
        except FileExistsError:
            continue
    raise RuntimeError("could not reserve a new result filename")


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    print("FragTune ordinary-vs-THP comparison probe")
    print(f"Per-phase mapping size: {args.size_mib} MiB")
    print(f"Per-phase hold time: {args.hold_seconds} seconds")
    print("No sysfs or kernel-interface settings will be written.")
    print("Kernel counters are global; unrelated activity can affect deltas.")

    phases = [
        run_phase(mode, args.size_mib, args.hold_seconds)
        for mode in MODES
    ]
    for phase in phases:
        show_phase(phase)

    result = {
        "probe": "fragtune ordinary-vs-thp comparison",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "kernel_interfaces_written": False,
        "configuration": {
            "size_mib": args.size_mib,
            "hold_seconds": args.hold_seconds,
            "phase_order": list(MODES),
        },
        "phases": phases,
    }
    try:
        result_path = write_new_result(args.log_dir, result)
    except OSError as exc:
        print(f"Result not saved: {type(exc).__name__}: {exc}")
        return 1

    print("\nJSON result saved (exclusive create):", result_path)
    return 0 if all(phase["status"] == "COMPLETED" for phase in phases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
