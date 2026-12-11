"""
layout_manager.py
=================
Dynamic side-by-side window layout calculation for Email Research Queue workspace.
Splits screen into:
- Left side (~70% width, full usable height): Playwright Chrome Browser
- Right side (~30% width, full usable height): Tkinter Email Research Controller
"""

from __future__ import annotations

import sys
from typing import Dict, Tuple
from loguru import logger


def get_screen_resolution() -> Tuple[int, int]:
    """
    Detects primary monitor screen resolution (width, height) in pixels.
    Uses ctypes on Windows for DPI-aware physical pixels.
    Thread-safe guarantee: NEVER creates a Tk root from non-main or worker threads.
    """
    if sys.platform == "win32":
        try:
            import ctypes
            user32 = ctypes.windll.user32
            # Set Process DPI Awareness so GetSystemMetrics returns actual screen pixels
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass
            w = user32.GetSystemMetrics(0)
            h = user32.GetSystemMetrics(1)
            if w > 0 and h > 0:
                return w, h
        except Exception as exc:
            logger.debug(f"[LAYOUT_MANAGER] ctypes GetSystemMetrics failed: {exc}")

    # Fallback to tkinter ONLY if executing on the main thread
    import threading
    if threading.current_thread() is threading.main_thread():
        try:
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
            w = root.winfo_screenwidth()
            h = root.winfo_screenheight()
            root.destroy()
            del root
            if w > 0 and h > 0:
                return w, h
        except Exception as exc:
            logger.debug(f"[LAYOUT_MANAGER] Tkinter screen metrics failed: {exc}")

    # Default fallback for headless/server/worker environments
    return 1920, 1080


def calculate_workspace_layout(
    screen_width: int,
    screen_height: int,
    browser_ratio: float = 0.70,
    taskbar_padding: int = 40,
) -> Tuple[Dict[str, int], Dict[str, int]]:
    """
    Calculates non-overlapping side-by-side window geometries for Browser (Left) and Controller (Right).

    Args:
        screen_width: Total screen width in pixels.
        screen_height: Total screen height in pixels.
        browser_ratio: Percentage of screen width allocated to browser (default 0.70 = 70%).
        taskbar_padding: Vertical pixel offset reserved for taskbar/dock (default 40px).

    Returns:
        Tuple of (browser_geometry, controller_geometry)
        where each geometry dict contains: {'x': int, 'y': int, 'width': int, 'height': int}
    """
    # Enforce minimum sane screen bounds for small displays
    effective_w = max(screen_width, 800)
    effective_h = max(screen_height, 600)

    usable_height = max(500, effective_h - taskbar_padding)

    # Initial split calculation
    browser_w = int(effective_w * browser_ratio)

    # Small screen safeguard: ensure controller has at least 320px width
    if effective_w - browser_w < 320:
        browser_w = max(480, effective_w - 320)

    controller_w = effective_w - browser_w

    browser_geometry = {
        "x": 0,
        "y": 0,
        "width": browser_w,
        "height": usable_height,
    }

    controller_geometry = {
        "x": browser_w,
        "y": 0,
        "width": controller_w,
        "height": usable_height,
    }

    return browser_geometry, controller_geometry
