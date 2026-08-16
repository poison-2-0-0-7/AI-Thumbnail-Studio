import sys
from pathlib import Path
import psutil

profile_dir = Path("D:/Afsar/app development/AI Thumbnail Studio/data/browser_profile").resolve()
norm_pdir = str(profile_dir).lower().replace("/", "\\")

print(f"Checking processes for profile dir: {norm_pdir}")
found_procs = []
for proc in psutil.process_iter(["pid", "name", "cmdline"]):
    try:
        cmdline = proc.info.get("cmdline") or []
        cmd_str = " ".join(cmdline).lower().replace("/", "\\")
        if norm_pdir in cmd_str:
            found_procs.append((proc.info["pid"], proc.info["name"], cmd_str))
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        pass

print(f"Found {len(found_procs)} processes using this profile:")
for pid, name, cmd in found_procs:
    print(f"  PID {pid} ({name}): {cmd[:120]}")

lock_file = profile_dir / "lockfile"
print(f"Lockfile exists: {lock_file.exists()}")
if lock_file.exists():
    try:
        # Try exclusive write to see if it's locked by another process
        with open(lock_file, "r+b") as f:
            print("Successfully opened lockfile with read/write access (not locked by active handle).")
    except Exception as exc:
        print(f"Could NOT open lockfile: {exc}")
