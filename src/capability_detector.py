#!/usr/bin/env python3
"""Read-only capability detection for FragTune."""

import os
import platform
from pathlib import Path


PROC_PATHS = {
    "meminfo": Path("/proc/meminfo"),
    "buddyinfo": Path("/proc/buddyinfo"),
    "vmstat": Path("/proc/vmstat"),
}

THP_PATHS = {
    "thp_enabled": Path(
        "/sys/kernel/mm/transparent_hugepage/enabled"
    ),
    "thp_defrag": Path(
        "/sys/kernel/mm/transparent_hugepage/defrag"
    ),
    "thp_shmem_enabled": Path(
        "/sys/kernel/mm/transparent_hugepage/shmem_enabled"
    ),
}

COMPACTION_ROOT = Path("/sys/kernel/mm")
PROACTIVENESS_PATH = Path("/proc/sys/vm/compaction_proactiveness")


def inspect_file(path):
    """Inspect a file without writing to it."""
    result = {
        "exists": path.exists(),
        "readable": False,
        "writable_by_process": False,
        "read_ok": False,
        "error": None,
        "preview": None,
    }

    if not result["exists"]:
        return result

    result["readable"] = os.access(path, os.R_OK)
    result["writable_by_process"] = os.access(path, os.W_OK)

    if result["readable"] and path.is_file():
        try:
            content = path.read_text(encoding="utf-8").strip()
            result["read_ok"] = True
            result["preview"] = content[:180]
        except OSError as exc:
            result["error"] = str(exc)

    return result


def find_compaction_interfaces():
    """Find matching sysfs names; do not infer support from names alone."""
    found = []

    if not COMPACTION_ROOT.is_dir():
        return found

    try:
        for path in COMPACTION_ROOT.rglob("*"):
            if (
                "compact" in path.name.lower()
                or "proact" in path.name.lower()
            ):
                found.append({
                    "path": str(path),
                    "is_file": path.is_file(),
                    "readable": os.access(path, os.R_OK),
                    "writable_by_process": os.access(path, os.W_OK),
                })
                if len(found) >= 100:
                    break
    except OSError:
        pass

    return found


def detect_capabilities():
    """Return read-only observations about the current Linux environment."""
    proc = {
        name: inspect_file(path)
        for name, path in PROC_PATHS.items()
    }
    thp = {
        name: inspect_file(path)
        for name, path in THP_PATHS.items()
    }
    proactiveness = inspect_file(PROACTIVENESS_PATH)

    interfaces = find_compaction_interfaces()

    vmstat = proc["vmstat"]
    counter_names = []
    if vmstat["read_ok"] and vmstat["preview"] is not None:
        try:
            content = PROC_PATHS["vmstat"].read_text(encoding="utf-8")
            counter_names = [
                line.split()[0]
                for line in content.splitlines()
                if len(line.split()) == 2
                and line.split()[0].startswith(("compact_", "thp_"))
            ]
        except OSError:
            pass

    return {
        "kernel_release": platform.release(),
        "system": platform.system(),
        "is_root": os.geteuid() == 0 if hasattr(os, "geteuid") else False,
        "proc": proc,
        "thp": thp,
        "compaction_proactiveness": proactiveness,
        "compaction_interfaces": interfaces,
        "compaction_interface_search": (
            "MATCHES_FOUND" if interfaces else "NO_MATCHES_FOUND"
        ),
        "vmstat_compact_thp_counter_count": len(counter_names),
        "vmstat_compact_thp_counters": counter_names,
        "actuation_enabled": False,
    }


def main():
    report = detect_capabilities()

    print("=== FragTune Read-Only Capability Report ===")
    print("Kernel:", report["kernel_release"])
    print("System:", report["system"])
    print("Root privileges:", report["is_root"])
    print("Kernel actuation enabled:", report["actuation_enabled"])

    print("\n=== /proc telemetry ===")
    for name, item in report["proc"].items():
        print(
            f"{name}: exists={item['exists']} "
            f"readable={item['readable']} "
            f"read_ok={item['read_ok']} "
            f"writable_by_process={item['writable_by_process']}"
        )
        if item["error"]:
            print("  error:", item["error"])

    print("\n=== THP interfaces ===")
    for name, item in report["thp"].items():
        print(
            f"{name}: exists={item['exists']} "
            f"readable={item['readable']} "
            f"writable_by_process={item['writable_by_process']}"
        )
        if item["preview"] is not None:
            print("  value:", item["preview"])
        if item["error"]:
            print("  error:", item["error"])

    item = report["compaction_proactiveness"]
    print("\n=== Compaction actuator interface ===")
    print(
        f"{PROACTIVENESS_PATH}: exists={item['exists']} "
        f"readable={item['readable']} "
        f"writable_by_process={item['writable_by_process']}"
    )
    if item["preview"] is not None:
        print("  value:", item["preview"])

    print("\n=== Compaction-related sysfs search ===")
    print(report["compaction_interface_search"])
    for item in report["compaction_interfaces"]:
        print(
            f"{item['path']} "
            f"(file={item['is_file']}, "
            f"readable={item['readable']}, "
            f"writable_by_process={item['writable_by_process']})"
        )

    print("\n=== /proc/vmstat counters ===")
    print("Counter count:", report["vmstat_compact_thp_counter_count"])
    print(", ".join(report["vmstat_compact_thp_counters"]))

    print("\nNo kernel interfaces were written to.")
    print("No matching sysfs path does not prove compaction is unsupported.")


if __name__ == "__main__":
    main()
