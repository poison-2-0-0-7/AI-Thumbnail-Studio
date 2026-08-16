import os
import sys
import time
from pathlib import Path
import psutil

profile_dir = Path("D:/Afsar/app development/AI Thumbnail Studio/data/browser_profile").resolve()
norm_pdir = str(profile_dir).lower().replace("/", "\\")

def kill_profile_process_tree(pdir: Path, timeout: float = 5.0):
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

    print(f"Targeting {len(procs)} processes for profile {norm}...")
    for p in procs:
        try:
            # Kill children first then parent
            try:
                for child in p.children(recursive=True):
                    child.kill()
            except Exception:
                pass
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    gone, alive = psutil.wait_procs(procs, timeout=timeout)
    print(f"Gone: {len(gone)}, Alive: {len(alive)}")
    
    # Check lockfile
    lock_file = pdir / "lockfile"
    if lock_file.exists():
        try:
            with open(lock_file, "r+b") as f:
                print("Lockfile is now openable/unlocked!")
        except Exception as exc:
            print(f"Lockfile still locked: {exc}")

kill_profile_process_tree(profile_dir)
