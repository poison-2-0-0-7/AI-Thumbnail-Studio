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

import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set, Union

from loguru import logger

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


def setup_process_safe_logger(
    log_path: Union[str, Path],
    sink_key: Optional[str] = None,
    rotation: str = "10 MB",
    retention: str = "30 days",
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


def reset_registered_sinks_for_testing() -> None:
    """Reset registered sinks cache (for testing unit isolation)."""
    _PROCESS_REGISTERED_SINKS.clear()
