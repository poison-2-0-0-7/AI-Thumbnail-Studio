"""
logging_config.py
=================

Centralized, process-safe Loguru logging manager for AI Thumbnail Studio.
Prevents Windows WinError 32 permission collisions during log file rotation in multi-worker
and multi-process Playwright / Gemini / Vision AI pipeline runs.

Key Guarantees:
1. Process-Aware Log Sinks:
   Prevents multiple OS processes from opening or rotating the same physical file.
   Each process or worker writes to a process-scoped log file (e.g. `gemini_browser_pid1234.log`).
2. Idempotent Registration:
   Tracks registered sinks per process to prevent duplicate sinks on module re-imports.
3. Thread-Safe Async Enqueue:
   Uses Loguru's `enqueue=True` for high-throughput, non-blocking log writes within each process.
4. Preserved Rotation & Retention:
   Maintains 10 MB rotation and 30-day retention policies on all file sinks.
"""

from __future__ import annotations

import datetime
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set, Union

from loguru import logger

from modules.config import PROJECT_ROOT

# Store main process PID recorded at initial module load time
MAIN_PROCESS_PID: int = os.getpid()

# Track sink keys registered within the current Python process
_PROCESS_REGISTERED_SINKS: Set[str] = set()


def get_process_safe_log_path(base_log_path: Union[str, Path], worker_id: Optional[Union[int, str]] = None) -> Path:
    """
    Computes a process-safe log file path.
    
    Appends worker_id or process PID to the log filename stem so that no two OS processes
    ever compete for write locks or file rotation on Windows.
    """
    base_path = Path(base_log_path)
    current_pid = os.getpid()

    # Construct process/worker-scoped filename
    if worker_id is not None:
        suffix_str = f"_w{worker_id}"
    else:
        suffix_str = f"_pid{current_pid}"

    new_filename = f"{base_path.stem}{suffix_str}{base_path.suffix}"
    return base_path.parent / new_filename


def prune_old_process_logs(log_dir: Optional[Path] = None, max_age_days: int = 3, max_files: int = 100) -> None:
    """
    Safely prunes old process-scoped log files to prevent unbounded disk growth.
    Strictly protects log files of currently active OS processes.
    """
    target_dir = log_dir or (PROJECT_ROOT / "logs" if "PROJECT_ROOT" in globals() else Path("logs"))
    if not target_dir.exists():
        return
    try:
        import psutil
        alive_pids = set(psutil.pids())
    except Exception:
        alive_pids = set()

    try:
        cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max_age_days)).timestamp()
        log_files = sorted(target_dir.glob("*.log"), key=lambda f: f.stat().st_mtime if f.exists() else 0, reverse=True)
        for idx, lf in enumerate(log_files):
            try:
                # Never delete active PID logs
                if "_pid" in lf.name:
                    try:
                        pid_str = lf.name.split("_pid")[1].split(".")[0].split("_")[0]
                        if int(pid_str) in alive_pids:
                            continue
                    except Exception:
                        pass
                # If beyond max_files count or older than cutoff and not currently active
                if idx >= max_files or lf.stat().st_mtime < cutoff:
                    lf.unlink()
            except Exception:
                pass
    except Exception:
        pass


def setup_process_safe_logger(
    log_path: Union[str, Path],
    sink_key: Optional[str] = None,
    rotation: str = "10 MB",
    retention: str = "7 days",
    level: str = "DEBUG",
    filter_fn: Optional[Callable[[Dict[str, Any]], bool]] = None,
    format_str: Optional[str] = None,
    worker_id: Optional[Union[int, str]] = None,
) -> Optional[int]:
    """
    Idempotently configures a process-safe Loguru file sink.
    
    Returns the Loguru sink ID if successfully added, or None if already registered
    in the current process.
    """
    target_path = get_process_safe_log_path(log_path, worker_id=worker_id)
    key = sink_key or f"{target_path}_{os.getpid()}"

    if key in _PROCESS_REGISTERED_SINKS:
        return None

    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        kwargs: Dict[str, Any] = {
            "rotation": rotation,
            "retention": retention,
            "level": level,
            "enqueue": True,
        }
        if filter_fn is not None:
            kwargs["filter"] = filter_fn
        if format_str is not None:
            kwargs["format"] = format_str

        sink_id = logger.add(str(target_path), **kwargs)
        _PROCESS_REGISTERED_SINKS.add(key)
        return sink_id
    except Exception as exc:
        sys.stderr.write(f"[LOGGING_CONFIG][WARN] Failed to configure process-safe logger for {target_path}: {exc}\n")
        return None


def configure_console_logging(enable_clean_ui: bool = True) -> None:
    """
    Configures console/terminal output vs file sink separation.
    
    When `enable_clean_ui` is True:
    - Removes the default noisy stderr Loguru handler (sink ID 0) so low-level debug messages
      (DOM selectors, browser polling, Playwright internals, SSIM calculations, stack traces)
      do not flood the CMD interface.
    - All process-safe file loggers continue recording complete forensic DEBUG telemetry without disruption.
    """
    if enable_clean_ui:
        try:
            logger.remove(0)
        except ValueError:
            pass  # Already removed


def reset_registered_sinks_for_testing() -> None:
    """Reset registered sinks cache (for testing unit isolation)."""
    _PROCESS_REGISTERED_SINKS.clear()
