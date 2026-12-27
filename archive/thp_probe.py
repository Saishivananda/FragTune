import mmap
import time
from pathlib import Path

SIZE_MIB = 64
PAGE_SIZE = mmap.PAGESIZE
VMSTAT = Path("/proc/vmstat")
MEMINFO = Path("/proc/meminfo")
THP_STATS = Path(
    "/sys/kernel/mm/transparent_hugepage/khugepaged/pages_collapsed"
)

def read_values(path):
    values = {}
    try:
        for line in path.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2:
                try:
                    values[parts[0].rstrip(":")] = int(parts[1])
                except ValueError:
                    pass
    except OSError:
        pass
    return values

def snapshot():
    vm = read_values(VMSTAT)
    mem = read_values(MEMINFO)
    return {
        "vmstat": {
            k: v for k, v in vm.items()
            if k.startswith(("compact_", "thp_"))
        },
        "meminfo": {
            k: mem.get(k) for k in (
                "MemAvailable", "AnonHugePages",
                "ShmemHugePages", "FileHugePages"
            )
        },
        "pages_collapsed": read_values(THP_STATS).get("pages_collapsed"),
    }

def show(label, data):
    print(f"\n===== {label} =====")
    print("meminfo:", data["meminfo"])
    print("khugepaged pages_collapsed:", data["pages_collapsed"])
    print("compact/thp counters:")
    for key, value in sorted(data["vmstat"].items()):
        print(f"  {key}: {value}")

def main():
    print("FragTune THP probe — bounded, read-only kernel configuration")
    print(f"Mapping size: {SIZE_MIB} MiB")
    print("No sysfs settings will be written.")
    print("This is a diagnostic, not a guaranteed compaction test.")

    before = snapshot()
    show("BEFORE", before)

    try:
        with mmap.mmap(
            -1, SIZE_MIB * 1024 * 1024,
            flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
            prot=mmap.PROT_READ | mmap.PROT_WRITE,
        ) as region:
            if not hasattr(mmap, "MADV_HUGEPAGE"):
                print("MADV_HUGEPAGE unavailable; stopping.")
                return

            region.madvise(mmap.MADV_HUGEPAGE)
            print("\nMADV_HUGEPAGE advice applied to this mapping.")

            # Touch one byte per base page to populate the mapping.
            for offset in range(0, len(region), PAGE_SIZE):
                region[offset] = 1

            print("Mapping touched; holding it for 10 seconds.")
            time.sleep(10)

            during = snapshot()
            show("DURING MAPPING", during)

    except (OSError, ValueError) as exc:
        print(f"Probe failed safely: {type(exc).__name__}: {exc}")
        return

    after = snapshot()
    show("AFTER RELEASE", after)

    print("\n===== COUNTER DELTAS: BEFORE -> DURING =====")
    keys = sorted(set(before["vmstat"]) | set(during["vmstat"]))
    for key in keys:
        a = before["vmstat"].get(key)
        b = during["vmstat"].get(key)
        if a is None or b is None:
            print(f"{key}: unavailable")
        else:
            print(f"{key}: {b - a}")

if __name__ == "__main__":
    main()
