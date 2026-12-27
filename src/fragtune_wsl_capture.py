#!/usr/bin/env python3
"""Capture a safe, visual FragTune V7 demonstration on WSL/Linux.

The capture uses a bounded anonymous-memory workload, records both the
workload and the kernel proactiveness value, runs the real V7 monitor, and
creates an SVG evidence chart without third-party dependencies.  Defaults are
sized dynamically for small WSL instances; they never use the multi-GiB load
levels of the original experimental capture script.
"""

from __future__ import annotations

import argparse
import csv
import mmap
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional


PROJECT_DIR = Path(__file__).resolve().parent
REPO_ROOT = PROJECT_DIR.parent
LOG_ROOT = REPO_ROOT / "logs" / "live_demo_capture"
KNOB = Path("/proc/sys/vm/compaction_proactiveness")
MEMINFO = Path("/proc/meminfo")
CHUNK_MIB = 32


def meminfo_mib() -> dict[str, int]:
    values: dict[str, int] = {}
    for line in MEMINFO.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                values[parts[0][:-1]] = int(parts[1]) // 1024
            except ValueError:
                continue
    return values


def available_mib() -> int:
    value = meminfo_mib().get("MemAvailable")
    if value is None:
        raise RuntimeError("MemAvailable is unavailable")
    return value


def bounded_positive(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 600:
        raise argparse.ArgumentTypeError("value must be between 1 and 600 seconds")
    return number


def bounded_load(value: str) -> int:
    number = int(value)
    if not 64 <= number <= 1024:
        raise argparse.ArgumentTypeError("max-load-mib must be between 64 and 1024")
    return number


def choose_load_mib(maximum: Optional[int]) -> tuple[int, int]:
    """Return (load, reserve), retaining headroom for a small WSL VM."""
    info = meminfo_mib()
    total = info.get("MemTotal", 0)
    available = info.get("MemAvailable", 0)
    reserve = max(256, min(512, total // 3))
    safe_load = min(512, max(0, available - reserve))
    if maximum is not None:
        safe_load = min(safe_load, maximum)
    safe_load = (safe_load // CHUNK_MIB) * CHUNK_MIB
    if safe_load < 64:
        raise RuntimeError(
            f"Insufficient headroom: MemAvailable={available} MiB, required reserve={reserve} MiB"
        )
    return safe_load, reserve


def _phase(elapsed: float, idle_seconds: int, load_seconds: int) -> str:
    if elapsed < idle_seconds:
        return "idle"
    if elapsed < idle_seconds + load_seconds:
        return "bounded load"
    return "recovery"


def capture(args: argparse.Namespace) -> Path:
    if os.geteuid() != 0:
        raise RuntimeError("Live V7 capture requires sudo because it uses --apply")
    if not KNOB.is_file() or not os.access(KNOB, os.W_OK):
        raise RuntimeError(f"{KNOB} is not writable")

    load_mib, reserve_mib = choose_load_mib(args.max_load_mib)
    original = int(KNOB.read_text(encoding="ascii").strip())
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    output = LOG_ROOT / stamp
    output.mkdir(parents=True, exist_ok=False)
    duration = args.idle_seconds + args.load_seconds + args.recovery_seconds
    controller_log = output / "controller.txt"
    blocks: list[mmap.mmap] = []
    started = time.monotonic()

    command = [
        sys.executable, "-u", str(PROJECT_DIR / "controller_v7_monitor.py"),
        "--apply", "--enable-interval-signals",
        "--duration-seconds", str(duration),
        "--interval-seconds", str(args.interval_seconds),
        "--min-change-interval-seconds", str(args.min_change_interval_seconds),
        "--low-floor", str(original),
        "--log-dir", str(output),
    ]
    process: Optional[subprocess.Popen] = None

    with (output / "kernel.csv").open("x", newline="", encoding="utf-8", buffering=1) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=("elapsed_seconds", "phase", "allocated_mib", "available_mib", "proactiveness"),
        )
        writer.writeheader()

        def record(phase: str) -> None:
            writer.writerow({
                "elapsed_seconds": round(time.monotonic() - started, 2),
                "phase": phase,
                "allocated_mib": len(blocks) * CHUNK_MIB,
                "available_mib": available_mib(),
                "proactiveness": int(KNOB.read_text(encoding="ascii").strip()),
            })

        with controller_log.open("x", encoding="utf-8") as output_log:
            process = subprocess.Popen(command, cwd=str(PROJECT_DIR), stdout=output_log, stderr=subprocess.STDOUT)
            try:
                while process.poll() is None:
                    elapsed = time.monotonic() - started
                    phase = _phase(elapsed, args.idle_seconds, args.load_seconds)
                    if phase == "bounded load":
                        target = min(load_mib, int(load_mib * (elapsed - args.idle_seconds) / args.load_seconds))
                        while len(blocks) * CHUNK_MIB < target and available_mib() >= reserve_mib + CHUNK_MIB:
                            block = mmap.mmap(-1, CHUNK_MIB * 1024 * 1024, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
                            if hasattr(mmap, "MADV_NOHUGEPAGE"):
                                block.madvise(mmap.MADV_NOHUGEPAGE)
                            for offset in range(0, len(block), mmap.PAGESIZE):
                                block[offset] = 1
                            blocks.append(block)
                    elif phase == "recovery":
                        while blocks:
                            blocks.pop().close()
                    record(phase)
                    time.sleep(1.0)
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=15)
                while blocks:
                    blocks.pop().close()
                if int(KNOB.read_text(encoding="ascii").strip()) != original:
                    KNOB.write_text(f"{original}\n", encoding="ascii")
                record("complete")

    if process.returncode not in (0, -15):
        raise RuntimeError(f"V7 monitor exited with status {process.returncode}; see {controller_log}")
    render(output, load_mib, reserve_mib)
    return output


def _points(rows: list[dict[str, str]], field: str) -> list[tuple[float, float]]:
    points = []
    for row in rows:
        try:
            points.append((float(row["elapsed_seconds"]), float(row[field])))
        except (KeyError, TypeError, ValueError):
            continue
    return points


def _polyline(points: list[tuple[float, float]], x_max: float, y_max: float, top: float, height: float) -> str:
    if not points:
        return ""
    return " ".join(
        f"{55 + (x / max(x_max, 1)) * 860:.1f},{top + height - (y / max(y_max, 1)) * height:.1f}"
        for x, y in points
    )


def render(output: Path, load_mib: Optional[int] = None, reserve_mib: Optional[int] = None) -> None:
    """Create a standalone SVG evidence chart from an existing capture folder."""
    with (output / "kernel.csv").open(newline="", encoding="utf-8") as file:
        kernel_rows = list(csv.DictReader(file))
    controller_files = sorted(output.glob("controller_v7_observe_*.csv"))
    controller_rows: list[dict[str, str]] = []
    if controller_files:
        with controller_files[-1].open(newline="", encoding="utf-8") as file:
            controller_rows = list(csv.DictReader(file))

    load = _points(kernel_rows, "allocated_mib")
    knob = _points(kernel_rows, "proactiveness")
    score = []
    for row in controller_rows:
        try:
            score.append((float(row["elapsed_seconds"]), float(row["score"])))
        except (KeyError, TypeError, ValueError):
            continue
    x_max = max([x for x, _ in load + knob + score] or [1])
    load_max = max([y for _, y in load] or [load_mib or 1])
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="960" height="570" viewBox="0 0 960 570">
<style>text{{font-family:system-ui,sans-serif;fill:#e2e8f0}} .sub{{fill:#94a3b8;font-size:12px}} .axis{{stroke:#334155}} .grid{{stroke:#1e293b}} .line{{fill:none;stroke-width:3}}</style>
<rect width="960" height="570" fill="#0b1120"/><text x="55" y="34" font-size="22" font-weight="700">FragTune V7 — WSL Live Capture</text>
<text class="sub" x="55" y="55">Bounded load: {load_mib if load_mib is not None else 'recorded'} MiB · Reserve: {reserve_mib if reserve_mib is not None else 'recorded'} MiB · real controller and sysctl readback</text>
'''
    panels = [("Workload allocation (MiB)", load, load_max, "#38bdf8", 85), ("V7 controller score", score, 100, "#f59e0b", 245), ("vm.compaction_proactiveness", knob, 80, "#22c55e", 405)]
    for title, points, maximum, color, top in panels:
        svg += f'<text x="55" y="{top - 10}" font-size="14">{title}</text><line class="axis" x1="55" y1="{top + 105}" x2="915" y2="{top + 105}"/>'
        for fraction in (0.0, 0.5, 1.0):
            y = top + 105 - fraction * 105
            value = maximum * fraction
            svg += f'<line class="grid" x1="55" y1="{y:.1f}" x2="915" y2="{y:.1f}"/><text class="sub" x="48" y="{y + 4:.1f}" text-anchor="end">{value:.0f}</text>'
        if points:
            svg += f'<polyline class="line" stroke="{color}" points="{_polyline(points, x_max, maximum, top, 105)}"/>'
        else:
            svg += f'<text class="sub" x="60" y="{top + 55}">No samples recorded</text>'
    svg += f'<text class="sub" x="55" y="545">Elapsed seconds (0–{x_max:.0f}) · Saved from {output.name}</text></svg>'
    (output / "evidence.svg").write_text(svg, encoding="utf-8")


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle-seconds", type=bounded_positive, default=15)
    parser.add_argument("--load-seconds", type=bounded_positive, default=45)
    parser.add_argument("--recovery-seconds", type=bounded_positive, default=15)
    parser.add_argument("--interval-seconds", type=bounded_positive, default=2)
    parser.add_argument("--min-change-interval-seconds", type=bounded_positive, default=10)
    parser.add_argument("--max-load-mib", type=bounded_load)
    parser.add_argument("--render", type=Path, help="regenerate evidence.svg from a capture directory")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    if args.render:
        render(args.render)
        print(args.render / "evidence.svg")
        return 0
    output = capture(args)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
