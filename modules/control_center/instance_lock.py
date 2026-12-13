"""
modules/control_center/instance_lock.py
======================================
Authoritative Single Application Instance Ownership & Locking Manager.

Guarantees:
1. Prevents two TAI application instances from controlling the same pipeline simultaneously.
2. Positive detection of genuinely orphaned locks (dead PIDs or stale instances).
3. Idempotent acquire and release.
4. Preserves profiles, configuration, and credentials during lock cleanup.
"""

from __future__ import annotations

import atexit
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from loguru import logger
import psutil

from modules.config import PROJECT_ROOT

_DEFAULT_INSTANCE_LOCK_PATH = PROJECT_ROOT / "data" / ".tai_instance.lock"
INSTANCE_LOCK_PATH = _DEFAULT_INSTANCE_LOCK_PATH
_PYTEST_LOCK_NONCE = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
_OWNED_LOCK_INSTANCE_ID: Optional[str] = None


def _resolve_lock_path(lock_path: Optional[Path] = None) -> Path:
    """
    Resolve active instance lock path.
    Uses explicit override or patched INSTANCE_LOCK_PATH when provided; under pytest without
    an override, isolates to temp storage so test runs never lock out live TAI desktop launches.
    """
    if lock_path is not None:
        return Path(lock_path)
    if INSTANCE_LOCK_PATH != _DEFAULT_INSTANCE_LOCK_PATH:
        return Path(INSTANCE_LOCK_PATH)
    if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("TAI_FORCE_PROD_LOCK"):
        return Path(tempfile.gettempdir()) / "tai_pytest_instance_locks" / _PYTEST_LOCK_NONCE / ".tai_instance.lock"
    return Path(INSTANCE_LOCK_PATH)


class InstanceLockConflictError(Exception):
    """Raised when another live application instance owns the pipeline."""
    def __init__(self, owner_pid: int, app_url: str, message: str = "") -> None:
        self.owner_pid = owner_pid
        self.app_url = app_url
        super().__init__(message or f"Active TAI instance PID {owner_pid} is already running ({app_url}).")


def _is_pid_genuinely_alive(pid: int, expected_created_at: Optional[float] = None) -> bool:
    """Verify that a PID exists, is not a zombie, and matches the creation timestamp if provided."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if not psutil.pid_exists(pid):
        return False
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        if expected_created_at is not None:
            # Check create_time within a 5.0s tolerance to account for clock skew/file IO latency
            p_time = proc.create_time()
            if abs(p_time - expected_created_at) > 10.0 and p_time > expected_created_at:
                # PID was reused by Windows
                return False
        return True
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False


def get_instance_ownership_info(lock_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Return parsed instance ownership data from the lock file if active and alive."""
    p = _resolve_lock_path(lock_path)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        owner_pid = data.get("owner_pid")
        created_at = data.get("process_create_time")
        if owner_pid and _is_pid_genuinely_alive(owner_pid, expected_created_at=created_at):
            return data
        return None
    except Exception:
        return None


def acquire_instance_ownership(
    owner_pid: Optional[int] = None,
    port: int = 8765,
    lock_path: Optional[Path] = None,
    force: bool = False,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Attempt to acquire exclusive single-instance ownership for the TAI Control Center.
    Returns (success: bool, message: str, lock_info: Dict[str, Any]).
    """
    global _OWNED_LOCK_INSTANCE_ID
    p = _resolve_lock_path(lock_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    target_pid = owner_pid or os.getpid()

    # Determine process creation time
    proc_create_time = None
    try:
        proc_create_time = psutil.Process(target_pid).create_time()
    except Exception:
        proc_create_time = time.time()

    if p.exists() and not force:
        try:
            existing = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                cur_owner = existing.get("owner_pid")
                cur_create = existing.get("process_create_time")
                if cur_owner and cur_owner != target_pid and _is_pid_genuinely_alive(cur_owner, expected_created_at=cur_create):
                    msg = f"Another active TAI instance (PID: {cur_owner}) is already controlling the pipeline."
                    logger.info(f"[INSTANCE_LOCK] {msg}")
                    return False, msg, existing
                else:
                    logger.info(f"[INSTANCE_LOCK] Cleaning up stale lock from defunct process PID {cur_owner}.")
                    p.unlink(missing_ok=True)
        except Exception as exc:
            logger.debug(f"[INSTANCE_LOCK] Stale lock read note: {exc}")
            p.unlink(missing_ok=True)

    instance_id = f"TAI-INST-{uuid.uuid4().hex[:8]}"
    lock_data = {
        "instance_id": instance_id,
        "owner_pid": target_pid,
        "pid": target_pid,
        "process_create_time": proc_create_time,
        "port": port,
        "app_url": f"http://127.0.0.1:{port}",
        "acquired_at": time.time(),
        "acquired_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    try:
        # Atomic file write
        tmp_p = p.with_suffix(f".tmp.{target_pid}.{int(time.time()*1000)%10000}")
        tmp_p.write_text(json.dumps(lock_data, indent=2), encoding="utf-8")
        tmp_p.replace(p)
        _OWNED_LOCK_INSTANCE_ID = instance_id
        logger.info(f"[INSTANCE_LOCK] Acquired instance ownership (PID: {target_pid}, Instance: {instance_id}).")
        return True, "Instance ownership acquired successfully.", lock_data
    except Exception as exc:
        logger.error(f"[INSTANCE_LOCK] Failed to acquire instance lock: {exc}")
        return False, f"Failed to acquire instance lock: {exc}", lock_data


def release_instance_ownership(
    owner_pid: Optional[int] = None,
    lock_path: Optional[Path] = None,
    silent: bool = False,
) -> bool:
    """Release application instance ownership lock."""
    global _OWNED_LOCK_INSTANCE_ID
    p = _resolve_lock_path(lock_path)
    if not p.exists():
        _OWNED_LOCK_INSTANCE_ID = None
        return True

    target_pid = owner_pid or os.getpid()
    try:
        existing = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            # Only release if we own it or the owner is defunct
            cur_owner = existing.get("owner_pid")
            cur_inst = existing.get("instance_id")
            if (
                cur_owner == target_pid
                or cur_inst == _OWNED_LOCK_INSTANCE_ID
                or not _is_pid_genuinely_alive(cur_owner)
            ):
                p.unlink(missing_ok=True)
                _OWNED_LOCK_INSTANCE_ID = None
                if not silent:
                    try:
                        logger.info(f"[INSTANCE_LOCK] Released instance ownership lock (PID: {target_pid}).")
                    except Exception:
                        pass
                return True
            else:
                logger.warning(f"[INSTANCE_LOCK] Refusing to release lock owned by active PID {cur_owner}.")
                return False
        else:
            p.unlink(missing_ok=True)
            _OWNED_LOCK_INSTANCE_ID = None
            return True
    except Exception as exc:
        logger.debug(f"[INSTANCE_LOCK] Release note: {exc}")
        p.unlink(missing_ok=True)
        _OWNED_LOCK_INSTANCE_ID = None
        return True


# Auto-cleanup on normal Python exit
@atexit.register
def _auto_release_instance_lock() -> None:
    if _OWNED_LOCK_INSTANCE_ID:
        try:
            release_instance_ownership(silent=True)
        except Exception:
            pass
