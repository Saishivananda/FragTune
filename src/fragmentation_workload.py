#!/usr/bin/env python3
"""Bounded fragmentation-inducing workload for FragTune evaluation.

Default mode: allocates bounded anonymous chunks, frees every second chunk to
create non-contiguous holes, then performs MADV_HUGEPAGE allocations.

Stress mode (--stress): intended ONLY for a snapshotted test VM with swap off.
Allocates one large anonymous mmap sized to a fraction of MemAvailable
(default 0.85, max 0.90), touches every 4 KiB page with MADV_NOHUGEPAGE, frees
alternating 4 KiB pages with MADV_DONTNEED to fragment free memory at 4 KiB
granularity, then requests MADV_HUGEPAGE memory while enforcing a hard abort if
MemAvailable falls below 10% of MemTotal. All memory is released in finally.
"""

from __future__ import annotations

import argparse
import json
import math
import mmap
import os
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from signal_audit import parse_vmstat


PAGE_SIZE = 4096
MAX_HOLD_SECONDS = 30.0
MIN_STRESS_MEM_AVAILABLE_MIB = 512
MAX_STRESS_FRACTION = 0.90
DEFAULT_STRESS_FRACTION = 0.85
DEFAULT_MIXED_FRACTION = 0.60
MAX_QUIET_SECONDS = 30.0
MAX_MIXED_CYCLES = 10
ABORT_AVAILABLE_RATIO = 0.10
MEMINFO_PATH = Path("/proc/meminfo")
DEFAULT_LOG_DIR = Path(__file__).resolve().parent.parent / "logs"


def bounded_hold_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("hold_seconds must be a number") from exc
    if not math.isfinite(seconds) or not 0.0 <= seconds <= MAX_HOLD_SECONDS:
        raise argparse.ArgumentTypeError(
            f"hold_seconds must be between 0 and {MAX_HOLD_SECONDS}"
        )
    return seconds


def bounded_stress_fraction(value: str) -> float:
    try:
        frac = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("stress-fraction must be a number") from exc
    if not math.isfinite(frac) or not 0.10 <= frac <= MAX_STRESS_FRACTION:
        raise argparse.ArgumentTypeError(
            f"stress-fraction must be between 0.10 and {MAX_STRESS_FRACTION}"
        )
    return frac


def read_meminfo_kib(meminfo_path: Path = MEMINFO_PATH) -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        for line in meminfo_path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                try:
                    values[parts[0].rstrip(":")] = int(parts[1])
                except ValueError:
                    continue
    except OSError:
        return {}
    return values


def _check_stress_preflight(meminfo_path: Path = MEMINFO_PATH) -> tuple[int, int]:
    """Validate swap=0 and MemAvailable >= 512 MiB; return (total_mib, avail_mib)."""
    info = read_meminfo_kib(meminfo_path)
    total_kib = info.get("MemTotal")
    avail_kib = info.get("MemAvailable")
    swap_total_kib = info.get("SwapTotal")
    if total_kib is None or avail_kib is None or swap_total_kib is None:
        raise RuntimeError("Cannot read MemTotal, MemAvailable, and SwapTotal from /proc/meminfo")
    if swap_total_kib > 0:
        raise RuntimeError(
            f"Refusing --stress: swap is enabled (SwapTotal={swap_total_kib} KiB). "
            "Run only on a snapshotted test VM with swap off."
        )
    avail_mib = avail_kib // 1024
    total_mib = total_kib // 1024
    if avail_mib < MIN_STRESS_MEM_AVAILABLE_MIB:
        raise RuntimeError(
            f"Refusing --stress: MemAvailable ({avail_mib} MiB) < {MIN_STRESS_MEM_AVAILABLE_MIB} MiB"
        )
    return total_mib, avail_mib


def _below_abort_threshold(mem_total_mib: int, meminfo_path: Path = MEMINFO_PATH) -> bool:
    info = read_meminfo_kib(meminfo_path)
    avail_kib = info.get("MemAvailable")
    if avail_kib is None:
        return True
    avail_mib = avail_kib / 1024.0
    return avail_mib < (mem_total_mib * ABORT_AVAILABLE_RATIO)


def bounded_quiet_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("quiet-seconds must be a number") from exc
    if not math.isfinite(seconds) or not 0.0 <= seconds <= MAX_QUIET_SECONDS:
        raise argparse.ArgumentTypeError(
            f"quiet-seconds must be between 0 and {MAX_QUIET_SECONDS}"
        )
    return seconds


def bounded_cycles(value: str) -> int:
    try:
        cycles = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("cycles must be an integer") from exc
    if not 1 <= cycles <= MAX_MIXED_CYCLES:
        raise argparse.ArgumentTypeError(f"cycles must be between 1 and {MAX_MIXED_CYCLES}")
    return cycles


def _validate_stress_params(stress_fraction: float, hold_seconds: float) -> None:
    if (
        isinstance(stress_fraction, bool)
        or not isinstance(stress_fraction, (int, float))
        or not math.isfinite(stress_fraction)
        or not 0.10 <= stress_fraction <= MAX_STRESS_FRACTION
    ):
        raise ValueError(f"stress_fraction must be between 0.10 and {MAX_STRESS_FRACTION}")
    if (
        isinstance(hold_seconds, bool)
        or not isinstance(hold_seconds, (int, float))
        or not math.isfinite(hold_seconds)
        or not 0.0 <= hold_seconds <= MAX_HOLD_SECONDS
    ):
        raise ValueError(f"hold_seconds must be between 0 and {MAX_HOLD_SECONDS}")


def _collect_vmstat_deltas(
    before_vmstat: dict[str, Optional[int]],
    after_vmstat: dict[str, Optional[int]],
) -> dict[str, Optional[int]]:
    deltas: dict[str, Optional[int]] = {}
    for k in (
        "thp_fault_alloc",
        "thp_fault_fallback",
        "compact_stall",
        "compact_success",
        "compact_fail",
        "compact_migrate_scanned",
        "compact_free_scanned",
    ):
        old = before_vmstat.get(k)
        new = after_vmstat.get(k)
        deltas[k] = (new - old) if (old is not None and new is not None and new >= old) else None
    return deltas


def _save_workload_log(result: dict[str, Any], log_dir: Optional[Path]) -> None:
    if log_dir is None:
        return
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    out = log_path / f"frag_workload_{stamp}_{os.getpid()}.json"
    with out.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(result, indent=2))
    result["log_file"] = str(out)


def _run_stress_burst_cycle(
    frag_bytes: int,
    thp_bytes: int,
    hold_seconds: float,
    mem_total_mib: int,
    meminfo_path: Path,
) -> tuple[Optional[float], Optional[str]]:
    """Run one 4 KiB MADV_DONTNEED fragmentation + MADV_HUGEPAGE burst with cleanup."""
    frag_map: Optional[mmap.mmap] = None
    thp_map: Optional[mmap.mmap] = None
    thp_alloc_ms: Optional[float] = None
    aborted_reason: Optional[str] = None
    try:
        frag_map = mmap.mmap(-1, frag_bytes, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
        if hasattr(mmap, "MADV_NOHUGEPAGE"):
            frag_map.madvise(mmap.MADV_NOHUGEPAGE)

        check_stride = 1024 * PAGE_SIZE  # check MemAvailable every 4 MiB
        for off in range(0, frag_bytes, PAGE_SIZE):
            if off % check_stride == 0 and _below_abort_threshold(mem_total_mib, meminfo_path):
                aborted_reason = "Aborted: MemAvailable fell below 10% of MemTotal during phase 1"
                break
            frag_map[off] = 1

        if aborted_reason is None:
            dontneed = getattr(mmap, "MADV_DONTNEED", None)
            if dontneed is None:
                raise RuntimeError("MADV_DONTNEED is unavailable on this platform")
            for off in range(0, frag_bytes, 2 * PAGE_SIZE):
                frag_map.madvise(dontneed, off, PAGE_SIZE)

            t_thp_start = time.monotonic()
            thp_map = mmap.mmap(-1, thp_bytes, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
            if hasattr(mmap, "MADV_HUGEPAGE"):
                thp_map.madvise(mmap.MADV_HUGEPAGE)
            for off in range(0, thp_bytes, PAGE_SIZE):
                if off % check_stride == 0 and _below_abort_threshold(mem_total_mib, meminfo_path):
                    aborted_reason = "Aborted: MemAvailable fell below 10% of MemTotal during THP phase"
                    break
                thp_map[off] = 2
            thp_alloc_ms = round((time.monotonic() - t_thp_start) * 1000.0, 2)

            if aborted_reason is None and hold_seconds > 0:
                time.sleep(hold_seconds)
    finally:
        if thp_map is not None:
            try:
                thp_map.close()
            except BufferError:
                pass
        if frag_map is not None:
            try:
                frag_map.close()
            except BufferError:
                pass
    return thp_alloc_ms, aborted_reason


def run_stress_fragmentation_workload(
    stress_fraction: float = DEFAULT_STRESS_FRACTION,
    thp_mib: Optional[int] = None,
    hold_seconds: float = 2.0,
    log_dir: Optional[Path] = DEFAULT_LOG_DIR,
    meminfo_path: Path = MEMINFO_PATH,
) -> dict[str, Any]:
    """Run bounded 4 KiB MADV_DONTNEED stress fragmentation + MADV_HUGEPAGE allocation."""
    _validate_stress_params(stress_fraction, hold_seconds)

    mem_total_mib, mem_avail_mib = _check_stress_preflight(meminfo_path)
    frag_mib = max(64, int(mem_avail_mib * stress_fraction))
    frag_bytes = ((frag_mib * 1024 * 1024) // (2 * PAGE_SIZE)) * (2 * PAGE_SIZE)
    if thp_mib is None:
        # Request more MADV_HUGEPAGE memory than remaining contiguous free space
        thp_mib = max(64, int(mem_avail_mib * 0.50) // 2 * 2)
    thp_bytes = thp_mib * 1024 * 1024

    before_vmstat = _read_vmstat()
    t0 = time.monotonic()
    thp_alloc_ms, aborted_reason = _run_stress_burst_cycle(
        frag_bytes, thp_bytes, hold_seconds, mem_total_mib, meminfo_path
    )
    total_seconds = round(time.monotonic() - t0, 3)
    deltas = _collect_vmstat_deltas(before_vmstat, _read_vmstat())

    result = {
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "stress",
        "kernel_interfaces_written": False,
        "configuration": {
            "stress_fraction": stress_fraction,
            "frag_mib": frag_bytes // (1024 * 1024),
            "thp_mib": thp_mib,
            "hold_seconds": hold_seconds,
            "mem_total_mib": mem_total_mib,
            "mem_available_before_mib": mem_avail_mib,
        },
        "aborted": aborted_reason is not None,
        "aborted_reason": aborted_reason,
        "thp_allocation_latency_ms": thp_alloc_ms,
        "total_duration_seconds": total_seconds,
        "vmstat_deltas": deltas,
        "limitations": [
            "VM counters are system-wide and not attributable solely to this process.",
        ],
    }

    _save_workload_log(result, log_dir)
    return result


def _run_quiet_phase_activity(
    quiet_seconds: float,
    mem_avail_mib: int,
    mem_total_mib: int,
    meminfo_path: Path,
) -> tuple[int, Optional[str]]:
    """Phase A: bounded low-pressure, non-THP memory activity across quiet_seconds."""
    if quiet_seconds <= 0:
        return 0, None
    quiet_mib = min(32, max(8, mem_avail_mib // 64))
    quiet_bytes = quiet_mib * 1024 * 1024
    quiet_map: Optional[mmap.mmap] = None
    aborted_reason: Optional[str] = None
    t_end = time.monotonic() + quiet_seconds
    try:
        quiet_map = mmap.mmap(-1, quiet_bytes, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
        if hasattr(mmap, "MADV_NOHUGEPAGE"):
            quiet_map.madvise(mmap.MADV_NOHUGEPAGE)
        step_pages = 256  # touch 1 MiB at a time while pacing over quiet_seconds
        off = 0
        while time.monotonic() < t_end:
            if _below_abort_threshold(mem_total_mib, meminfo_path):
                aborted_reason = "Aborted: MemAvailable fell below 10% of MemTotal during quiet phase"
                break
            for _ in range(step_pages):
                quiet_map[off] = 1
                off = (off + PAGE_SIZE) % quiet_bytes
            remaining = t_end - time.monotonic()
            if remaining > 0:
                time.sleep(min(0.5, remaining))
    finally:
        if quiet_map is not None:
            try:
                quiet_map.close()
            except BufferError:
                pass
    return quiet_mib, aborted_reason


def run_mixed_fragmentation_workload(
    stress_fraction: float = DEFAULT_MIXED_FRACTION,
    thp_mib: Optional[int] = None,
    quiet_seconds: float = 15.0,
    hold_seconds: float = 1.5,
    cycles: int = 1,
    log_dir: Optional[Path] = DEFAULT_LOG_DIR,
    meminfo_path: Path = MEMINFO_PATH,
) -> dict[str, Any]:
    """Alternate Phase A (quiet non-THP) and Phase B (4 KiB MADV_DONTNEED + MADV_HUGEPAGE burst)."""
    _validate_stress_params(stress_fraction, hold_seconds)
    if (
        isinstance(quiet_seconds, bool)
        or not isinstance(quiet_seconds, (int, float))
        or not math.isfinite(quiet_seconds)
        or not 0.0 <= quiet_seconds <= MAX_QUIET_SECONDS
    ):
        raise ValueError(f"quiet_seconds must be between 0 and {MAX_QUIET_SECONDS}")
    if isinstance(cycles, bool) or not isinstance(cycles, int) or not 1 <= cycles <= MAX_MIXED_CYCLES:
        raise ValueError(f"cycles must be an integer between 1 and {MAX_MIXED_CYCLES}")

    mem_total_mib, mem_avail_mib = _check_stress_preflight(meminfo_path)
    frag_mib = max(64, int(mem_avail_mib * stress_fraction))
    frag_bytes = ((frag_mib * 1024 * 1024) // (2 * PAGE_SIZE)) * (2 * PAGE_SIZE)
    if thp_mib is None:
        thp_mib = max(64, int(mem_avail_mib * 0.40) // 2 * 2)
    thp_bytes = thp_mib * 1024 * 1024

    before_vmstat = _read_vmstat()
    t0 = time.monotonic()
    cycle_records: list[dict[str, Any]] = []
    aborted_reason: Optional[str] = None
    phase_a_mib = 0

    for idx in range(cycles):
        if _below_abort_threshold(mem_total_mib, meminfo_path):
            aborted_reason = "Aborted: MemAvailable fell below 10% of MemTotal before quiet phase"
            break
        phase_a_mib, quiet_abort = _run_quiet_phase_activity(
            quiet_seconds, mem_avail_mib, mem_total_mib, meminfo_path
        )
        if quiet_abort is not None:
            aborted_reason = quiet_abort
            break
        if _below_abort_threshold(mem_total_mib, meminfo_path):
            aborted_reason = "Aborted: MemAvailable fell below 10% of MemTotal during quiet phase"
            break
        burst_ms, burst_abort = _run_stress_burst_cycle(
            frag_bytes, thp_bytes, hold_seconds, mem_total_mib, meminfo_path
        )
        cycle_records.append({
            "cycle": idx,
            "quiet_seconds": quiet_seconds,
            "phase_a_quiet_mib": phase_a_mib,
            "thp_allocation_latency_ms": burst_ms,
            "aborted": burst_abort is not None,
        })
        if burst_abort is not None:
            aborted_reason = burst_abort
            break

    total_seconds = round(time.monotonic() - t0, 3)
    deltas = _collect_vmstat_deltas(before_vmstat, _read_vmstat())
    latencies = [c["thp_allocation_latency_ms"] for c in cycle_records if c["thp_allocation_latency_ms"] is not None]
    agg_latency = round(statistics.median(latencies), 2) if latencies else None

    result = {
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "mixed",
        "kernel_interfaces_written": False,
        "configuration": {
            "stress_fraction": stress_fraction,
            "frag_mib": frag_bytes // (1024 * 1024),
            "thp_mib": thp_mib,
            "quiet_seconds": quiet_seconds,
            "phase_a_quiet_mib": phase_a_mib,
            "hold_seconds": hold_seconds,
            "cycles": cycles,
            "mem_total_mib": mem_total_mib,
            "mem_available_before_mib": mem_avail_mib,
        },
        "cycles": cycle_records,
        "aborted": aborted_reason is not None,
        "aborted_reason": aborted_reason,
        "thp_allocation_latency_ms": agg_latency,
        "total_duration_seconds": total_seconds,
        "vmstat_deltas": deltas,
        "limitations": [
            "VM counters are system-wide and not attributable solely to this process.",
        ],
    }

    _save_workload_log(result, log_dir)
    return result


def run_fragmentation_workload(
    total_mib: int = 512,
    chunk_kib: int = 64,
    thp_mib: int = 128,
    hold_seconds: float = 2.0,
    log_dir: Optional[Path] = DEFAULT_LOG_DIR,
    verification_hold: bool = False,
) -> dict[str, Any]:
    """Run a bounded alternating-hole fragmentation + THP allocation workload."""
    if isinstance(total_mib, bool) or not isinstance(total_mib, int) or not 16 <= total_mib <= 4096:
        raise ValueError("total_mib must be an integer between 16 and 4096")
    if isinstance(chunk_kib, bool) or not isinstance(chunk_kib, int) or not 4 <= chunk_kib <= 1024:
        raise ValueError("chunk_kib must be an integer between 4 and 1024")
    if isinstance(thp_mib, bool) or not isinstance(thp_mib, int) or not 2 <= thp_mib <= 2048:
        raise ValueError("thp_mib must be an integer between 2 and 2048")
    if (
        isinstance(hold_seconds, bool)
        or not isinstance(hold_seconds, (int, float))
        or not math.isfinite(hold_seconds)
        or not 0.0 <= hold_seconds <= (90.0 if verification_hold else MAX_HOLD_SECONDS)
    ):
        raise ValueError(f"hold_seconds must be between 0 and {90 if verification_hold else MAX_HOLD_SECONDS}")

    chunk_bytes = chunk_kib * 1024
    num_chunks = (total_mib * 1024) // chunk_kib
    mappings: list[mmap.mmap] = []
    thp_mapping: Optional[mmap.mmap] = None

    before_vmstat = _read_vmstat()
    t0 = time.monotonic()
    thp_alloc_ms = None

    try:
        # Phase 1: Allocate and touch small chunks to populate physical pages
        for _ in range(num_chunks):
            m = mmap.mmap(-1, chunk_bytes, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
            if hasattr(mmap, "MADV_NOHUGEPAGE"):
                m.madvise(mmap.MADV_NOHUGEPAGE)
            for off in range(0, chunk_bytes, PAGE_SIZE):
                m[off] = 1
            mappings.append(m)

        # Phase 2: Free every second chunk to fragment contiguous regions
        kept: list[mmap.mmap] = []
        for idx, m in enumerate(mappings):
            if idx % 2 == 0:
                m.close()
            else:
                kept.append(m)
        mappings = kept

        # Phase 3: Request THP-advised 2 MiB-aligned allocation & measure latency
        thp_bytes = thp_mib * 1024 * 1024
        t_thp_start = time.monotonic()
        thp_mapping = mmap.mmap(-1, thp_bytes, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
        if hasattr(mmap, "MADV_HUGEPAGE"):
            thp_mapping.madvise(mmap.MADV_HUGEPAGE)
        n_pages = thp_bytes // PAGE_SIZE
        with memoryview(thp_mapping) as mv:
            mv[::PAGE_SIZE] = b"\x02" * n_pages
        thp_alloc_ms = round((time.monotonic() - t_thp_start) * 1000.0, 2)

        if hold_seconds > 0:
            time.sleep(hold_seconds)
    finally:
        if thp_mapping is not None:
            try:
                thp_mapping.close()
            except BufferError:
                pass
        for m in mappings:
            try:
                m.close()
            except BufferError:
                pass

    total_seconds = round(time.monotonic() - t0, 3)
    after_vmstat = _read_vmstat()
    deltas = {}
    for k in (
        "thp_fault_alloc",
        "thp_fault_fallback",
        "compact_stall",
        "compact_success",
        "compact_fail",
        "compact_migrate_scanned",
        "compact_free_scanned",
    ):
        old = before_vmstat.get(k)
        new = after_vmstat.get(k)
        deltas[k] = (new - old) if (old is not None and new is not None and new >= old) else None

    result = {
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "standard",
        "kernel_interfaces_written": False,
        "configuration": {
            "total_mib": total_mib,
            "chunk_kib": chunk_kib,
            "thp_mib": thp_mib,
            "hold_seconds": hold_seconds,
        },
        "thp_allocation_latency_ms": thp_alloc_ms,
        "total_duration_seconds": total_seconds,
        "vmstat_deltas": deltas,
        "limitations": [
            "VM counters are system-wide and not attributable solely to this process.",
        ],
    }

    if log_dir is not None:
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
        out = log_dir / f"frag_workload_{stamp}_{os.getpid()}.json"
        with out.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(result, indent=2))
        result["log_file"] = str(out)

    return result


def _read_vmstat() -> dict[str, Optional[int]]:
    try:
        return parse_vmstat(Path("/proc/vmstat").read_text(encoding="utf-8"))
    except OSError:
        return parse_vmstat(None)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--total-mib", type=int, default=512)
    parser.add_argument("--chunk-kib", type=int, default=64)
    parser.add_argument("--thp-mib", type=int, default=None)
    parser.add_argument("--hold-seconds", type=bounded_hold_seconds, default=2.0)
    parser.add_argument("--verification-hold", action="store_true", help="hold the standard workload for 90 seconds for live telemetry verification")
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--stress",
        action="store_true",
        help="Enable 4 KiB MADV_DONTNEED stress fragmentation mode (requires swap=0 and MemAvailable >= 512 MiB)",
    )
    mode_group.add_argument(
        "--mixed",
        action="store_true",
        help="Alternate quiet low-pressure phases and 4 KiB MADV_DONTNEED + MADV_HUGEPAGE burst phases",
    )
    parser.add_argument(
        "--stress-fraction",
        type=bounded_stress_fraction,
        default=None,
        help=f"Fraction of MemAvailable for stress/mixed mmap (0.10 to {MAX_STRESS_FRACTION})",
    )
    parser.add_argument(
        "--quiet-seconds",
        type=bounded_quiet_seconds,
        default=15.0,
        help=f"Phase A quiet non-THP duration per cycle in --mixed mode (0 to {MAX_QUIET_SECONDS}s, default 15)",
    )
    parser.add_argument(
        "--cycles",
        type=bounded_cycles,
        default=1,
        help=f"Number of quiet+burst cycles in --mixed mode (1 to {MAX_MIXED_CYCLES}, default 1)",
    )
    args = parser.parse_args(argv)

    if args.verification_hold and (args.mixed or args.stress):
        parser.error("--verification-hold is only available for the standard workload")

    if args.mixed:
        res = run_mixed_fragmentation_workload(
            stress_fraction=DEFAULT_MIXED_FRACTION if args.stress_fraction is None else args.stress_fraction,
            thp_mib=args.thp_mib,
            quiet_seconds=args.quiet_seconds,
            hold_seconds=args.hold_seconds,
            cycles=args.cycles,
            log_dir=args.log_dir,
        )
    elif args.stress:
        res = run_stress_fragmentation_workload(
            stress_fraction=DEFAULT_STRESS_FRACTION if args.stress_fraction is None else args.stress_fraction,
            thp_mib=args.thp_mib,
            hold_seconds=args.hold_seconds,
            log_dir=args.log_dir,
        )
    else:
        res = run_fragmentation_workload(
            total_mib=args.total_mib,
            chunk_kib=args.chunk_kib,
            thp_mib=128 if args.thp_mib is None else args.thp_mib,
            hold_seconds=90.0 if args.verification_hold else args.hold_seconds,
            log_dir=args.log_dir,
            verification_hold=args.verification_hold,
        )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
