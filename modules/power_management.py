"""
power_management.py
===================
Windows sleep prevention utility for autonomous production runs.
Uses Windows kernel32 APIs (SetThreadExecutionState) with safe non-Windows fallback.
"""

from __future__ import annotations

import ctypes
import sys
from contextlib import contextmanager
from typing import Iterator

from loguru import logger

# Windows Execution State Flags
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

_sleep_prevented: bool = False


def prevent_system_sleep(include_display: bool = False) -> bool:
    """
    Prevent Windows system from entering automatic sleep during production runs.
    """
    global _sleep_prevented
    if sys.platform == "win32":
        try:
            flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            if include_display:
                flags |= ES_DISPLAY_REQUIRED
            res = ctypes.windll.kernel32.SetThreadExecutionState(flags)
            if res != 0:
                _sleep_prevented = True
                logger.info("[POWER] Windows system sleep prevention ACTIVATED.")
                return True
            else:
                logger.warning("[POWER] SetThreadExecutionState returned 0.")
                return False
        except Exception as exc:
            logger.warning(f"[POWER] Failed to activate sleep prevention: {exc}")
            return False
    return False


def restore_system_sleep() -> bool:
    """
    Restore normal Windows sleep state.
    """
    global _sleep_prevented
    if sys.platform == "win32":
        try:
            res = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            _sleep_prevented = False
            logger.info("[POWER] Windows system sleep state RESTORED.")
            return res != 0
        except Exception as exc:
            logger.warning(f"[POWER] Failed to restore sleep state: {exc}")
            return False
    _sleep_prevented = False
    return False


def is_sleep_prevented() -> bool:
    """Returns True if system sleep is currently prevented."""
    return _sleep_prevented


@contextmanager
def prevent_sleep_context(include_display: bool = False) -> Iterator[None]:
    """Context manager for temporary sleep prevention."""
    prevent_system_sleep(include_display=include_display)
    try:
        yield
    finally:
        restore_system_sleep()
