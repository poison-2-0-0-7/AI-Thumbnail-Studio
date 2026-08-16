import os
import sys
import time
from pathlib import Path
import psutil

profile_dir = Path("D:/Afsar/app development/AI Thumbnail Studio/data/browser_profile").resolve()
norm_pdir = str(profile_dir).lower().replace("/", "\\")

def cleanup_profile_processes(pdir: Path, timeout: float = 10.0):
    norm = str(pdir).lower().replace("/", "\\")
    procs = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmdline = proc.info.get("cmdline") or []
            cmd_str = " ".join(cmdline).lower().replace("/", "\\")
            if norm in cmd_str:
                procs.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass

    print(f"Found {len(procs)} profile processes to terminate.")
    for p in procs:
        try:
            print(f"Terminating PID {p.pid}...")
            p.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    # Wait for termination
    gone, alive = psutil.wait_procs(procs, timeout=timeout)
    for p in alive:
        try:
            print(f"Force killing stubborn PID {p.pid}...")
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    # Verify lock release
    lock_file = pdir / "lockfile"
    if lock_file.exists():
        try:
            with open(lock_file, "r+b") as f:
                print("Lockfile is now openable/unlocked!")
        except Exception as exc:
            print(f"Lockfile still locked: {exc}")

cleanup_profile_processes(profile_dir)
