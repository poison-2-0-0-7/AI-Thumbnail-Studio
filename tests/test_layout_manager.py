"""
test_layout_manager.py
======================
Unit & regression tests for workspace side-by-side window geometry layout calculation:
1. Controller geometry calculation.
2. Browser geometry calculation.
3. Browser/controller regions do not overlap.
4. Small-screen fallback.
"""

from __future__ import annotations

import pytest
from modules.email_research_queue.layout_manager import (
    calculate_workspace_layout,
    get_screen_resolution,
)


def test_01_layout_calculation_1920x1080():
    """1. Test standard 1920x1080 screen layout (70% browser, 30% controller)."""
    b_geom, c_geom = calculate_workspace_layout(1920, 1080, browser_ratio=0.70, taskbar_padding=40)

    # Browser on left
    assert b_geom["x"] == 0
    assert b_geom["y"] == 0
    assert b_geom["width"] == 1344
    assert b_geom["height"] == 1040

    # Controller on right
    assert c_geom["x"] == 1344
    assert c_geom["y"] == 0
    assert c_geom["width"] == 576
    assert c_geom["height"] == 1040

    # Zero overlap check
    assert b_geom["x"] + b_geom["width"] <= c_geom["x"]
    assert b_geom["width"] + c_geom["width"] == 1920


def test_02_layout_calculation_1536x864():
    """2. Test 1536x864 screen layout."""
    b_geom, c_geom = calculate_workspace_layout(1536, 864, browser_ratio=0.70, taskbar_padding=40)

    assert b_geom["x"] == 0
    assert b_geom["width"] == 1075
    assert c_geom["x"] == 1075
    assert c_geom["width"] == 461

    # Zero overlap check
    assert b_geom["x"] + b_geom["width"] <= c_geom["x"]
    assert b_geom["width"] + c_geom["width"] == 1536


def test_03_browser_and_controller_regions_do_not_overlap():
    """3. Verify browser and controller regions NEVER overlap across resolutions."""
    test_resolutions = [(1280, 720), (1366, 768), (1536, 864), (1920, 1080), (2560, 1440), (3840, 2160)]

    for w, h in test_resolutions:
        b_geom, c_geom = calculate_workspace_layout(w, h)
        # Horizontally non-overlapping condition
        assert b_geom["x"] + b_geom["width"] <= c_geom["x"]
        # Vertically matching usable height
        assert b_geom["height"] == c_geom["height"]
        assert b_geom["height"] <= h


def test_04_small_screen_fallback():
    """4. Small-screen fallback enforces minimum width for controller."""
    # Screen width 1024px: 70% would give 716px browser, 308px controller.
    # Safeguard enforces controller gets at least 320px.
    b_geom, c_geom = calculate_workspace_layout(1024, 768, browser_ratio=0.70)

    assert c_geom["width"] >= 320
    assert b_geom["width"] + c_geom["width"] == 1024
    assert b_geom["x"] + b_geom["width"] == c_geom["x"]


def test_05_get_screen_resolution_returns_valid_dimensions():
    """5. get_screen_resolution returns positive integer tuple."""
    w, h = get_screen_resolution()
    assert isinstance(w, int) and w > 0
    assert isinstance(h, int) and h > 0
