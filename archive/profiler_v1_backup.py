
import hashlib
import json
import os
import platform
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path.home() / "FragTune"
CONFIG = Path.home() / ".config" / "fragtune"
PROFILES = PROJECT / "profiles"
LOGS = PROJECT / "logs"

CONFIG.mkdir(parents=True, exist_ok=True)
PROFILES.mkdir(parents=True, exist_ok=True)
LOGS.mkdir(parents=True, exist_ok=True)

HOST_ID_FILE = CONFIG / "host_id"


def read_text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def stable_id(value):
    # Do not store raw hardware or OS identifiers in profile paths.
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def get_host_identity():
    # Prefer the Windows host identity when running under WSL.
    version = read_text("/proc/version").lower()
    is_wsl = "microsoft" in version or bool(os.environ.get("WSL_INTEROP"))

    if is_wsl:
        try:
            result = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-Command",
                    "(Get-ItemProperty "
                    "'HKLM:\\SOFTWARE\\Microsoft\\Cryptography').MachineGuid"
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=True
            )
            machine_guid = result.stdout.strip()
            if machine_guid:
                return "windows-host-" + stable_id(machine_guid), "WSL2"
        except (OSError, subprocess.SubprocessError):
            pass

    # Native Linux machine ID, if available.
    machine_id = read_text("/etc/machine-id")
    if machine_id:
        return "linux-host-" + stable_id(machine_id), (
            "WSL2-unverified" if is_wsl else "Linux"
        )

    # Stable fallback for this user's FragTune installation.
    if not HOST_ID_FILE.exists():
        HOST_ID_FILE.write_text(str(uuid.uuid4()))

    fallback_id = HOST_ID_FILE.read_text().strip()
    return "local-" + stable_id(fallback_id), (
        "WSL2-unverified" if is_wsl else "Linux-unverified"
    )


def get_memory():
    values = {}
    for line in read_text("/proc/meminfo").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                values[parts[0].rstrip(":")] = int(parts[1])
            except ValueError:
                pass
    return {
        "total_kb": values.get("MemTotal"),
        "available_kb": values.get("MemAvailable")
    }


def get_capabilities():
    return {
        "buddy_info": os.access("/proc/buddyinfo", os.R_OK),
        "pagetypeinfo_readable": os.access(
            "/proc/pagetypeinfo", os.R_OK
        ),
        "vmstat": os.access("/proc/vmstat", os.R_OK),
        "compaction_proactiveness_readable": os.access(
            "/proc/sys/vm/compaction_proactiveness", os.R_OK
        ),
        "compaction_proactiveness_writable": os.access(
            "/proc/sys/vm/compaction_proactiveness", os.W_OK
        ),
        "thp_enabled": os.path.exists(
            "/sys/kernel/mm/transparent_hugepage/enabled"
        ),
        "thp_defrag": os.path.exists(
            "/sys/kernel/mm/transparent_hugepage/defrag"
        )
    }


def main():
    host_id, environment = get_host_identity()

    distro = {}
    for line in read_text("/etc/os-release").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            distro[key] = value.strip('"')

    distro_name = os.environ.get(
        "WSL_DISTRO_NAME", distro.get("ID", "unknown")
    )

    # Each Linux environment gets its own profile under the host.
    environment_key = stable_id(
        environment + "|" + distro_name + "|" + platform.node()
    )

    profile_dir = PROFILES / host_id / environment_key
    log_dir = LOGS / host_id / environment_key

    profile_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    profile_file = profile_dir / "profile.json"
    is_new = not profile_file.exists()

    profile = {
        "host_id": host_id,
        "environment_id": environment_key,
        "environment": environment,
        "hostname": platform.node(),
        "distribution": distro_name,
        "kernel_version": platform.release(),
        "architecture": platform.machine(),
        "memory": get_memory(),
        "capabilities": get_capabilities(),
        "first_registered_utc": None,
        "last_seen_utc": datetime.now(timezone.utc).isoformat()
    }

    if not is_new:
        try:
            old_profile = json.loads(profile_file.read_text())
            profile["first_registered_utc"] = (
                old_profile.get("first_registered_utc")
            )
        except (OSError, json.JSONDecodeError):
            pass

    if not profile["first_registered_utc"]:
        profile["first_registered_utc"] = (
            datetime.now(timezone.utc).isoformat()
        )

    profile_file.write_text(json.dumps(profile, indent=2))

    print("\n========== FragTune Profiler ==========")
    print("Registration:", "NEW PROFILE" if is_new else "EXISTING PROFILE")
    print("Host ID:", host_id)
    print("Environment ID:", environment_key)
    print("Environment:", environment)
    print("Hostname:", platform.node())
    print("Distribution:", distro_name)
    print("Kernel:", platform.release())
    print("Memory:", profile["memory"])
    print("\nCapabilities:")
    for name, available in profile["capabilities"].items():
        print(f"  {name}: {available}")

    print("\nProfile:", profile_file)
    print("Log directory:", log_dir)
    print("========================================")


if __name__ == "__main__":
    main()
