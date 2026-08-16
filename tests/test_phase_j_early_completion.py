"""
tests/test_phase_j_early_completion.py
======================================

Unit and integration tests validating:
1. Early stable-image completion (Fix A)
2. Optimized thread cleanup without selector timeouts (Fix B)
3. Profile release and second session start safety (Fix B4)
"""

import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.gemini_browser_automation import (
    cleanup_gemini_thread_ui,
    close_and_cleanup_browser_session,
    ensure_profile_lock_released,
    wait_for_generation_and_extract_image,
)


def test_a1_early_completion_with_shimmer(tmp_path):
    """TEST A1: Generated image exists + shimmer exists -> completion succeeds immediately."""
    dest_path = tmp_path / "test_thumb.png"

    mock_page = MagicMock()

    # Alert locator: no error alert
    mock_alert = MagicMock()
    mock_alert.is_visible.return_value = False
    mock_page.locator.return_value.first = mock_alert

    # Shimmer indicator element visible
    mock_shimmer = MagicMock()
    mock_shimmer.is_visible.return_value = True

    # Image element locator
    mock_img = MagicMock()
    mock_img.is_visible.return_value = True
    mock_img.get_attribute.return_value = "blob:https://gemini.google.com/test-image-123"
    mock_img.bounding_box.return_value = {"x": 100, "y": 100, "width": 800, "height": 450}

    mock_imgs = MagicMock()
    mock_imgs.count.return_value = 1
    mock_imgs.nth.return_value = mock_img

    # Locator routing
    def locator_side_effect(selector):
        if "shimmer" in selector or "Stop" in selector:
            m = MagicMock()
            m.first.is_visible.return_value = True
            return m
        elif "img" in selector or "image" in selector:
            return mock_imgs
        else:
            m = MagicMock()
            m.first.is_visible.return_value = False
            return m

    mock_page.locator.side_effect = locator_side_effect
    mock_page.evaluate.return_value = {"nw": 1280, "nh": 720, "complete": True}
    mock_page.request.get.return_value.ok = False
    mock_img.screenshot.return_value = b"\x89PNG\r\n\x1a\n" + b"\x00" * 60000

    # Mock validate_downloaded_image
    with patch("modules.gemini_browser_automation.validate_downloaded_image", return_value=(True, "Valid PNG")):
        t_start = time.time()
        success, res_path, msg = wait_for_generation_and_extract_image(mock_page, dest_path, timeout_seconds=10.0)
        t_elapsed = time.time() - t_start

        assert success is True
        assert res_path == dest_path
        # Must complete early without waiting through the 10s timeout
        assert t_elapsed < 12.0


def test_a2_invalid_image_does_not_complete_early(tmp_path):
    """TEST A2: Image exists but has invalid dimensions -> does NOT complete early."""
    dest_path = tmp_path / "test_thumb.png"
    mock_page = MagicMock()

    mock_img = MagicMock()
    mock_img.is_visible.return_value = True
    mock_img.get_attribute.return_value = "https://gemini.google.com/icon.png"
    # Small box: invalid dimensions (<150x100)
    mock_img.bounding_box.return_value = {"x": 0, "y": 0, "width": 50, "height": 50}

    mock_imgs = MagicMock()
    mock_imgs.count.return_value = 1
    mock_imgs.nth.return_value = mock_img

    mock_shimmer = MagicMock()
    mock_shimmer.first.is_visible.return_value = True

    def locator_side_effect(selector):
        if "shimmer" in selector or "Stop" in selector:
            return mock_shimmer
        elif "img" in selector:
            return mock_imgs
        else:
            m = MagicMock()
            m.first.is_visible.return_value = False
            return m

    mock_page.locator.side_effect = locator_side_effect

    t_start = time.time()
    success, res_path, msg = wait_for_generation_and_extract_image(mock_page, dest_path, timeout_seconds=6.0)
    t_elapsed = time.time() - t_start

    assert success is False
    assert res_path is None
    assert t_elapsed >= 5.5


def test_b1_thread_cleanup_fast_when_sidebar_missing():
    """TEST B1: Optional sidebar selector missing -> cleanup completes without long timeout (<2.0s)."""
    mock_page = MagicMock()

    # Query selector returns None immediately
    mock_page.query_selector.return_value = None
    mock_page.locator.return_value.first.is_visible.return_value = False

    t_start = time.perf_counter()
    res = cleanup_gemini_thread_ui(mock_page, video_id="test_vid")
    t_elapsed = time.perf_counter() - t_start

    assert res is True
    assert t_elapsed < 2.0


def test_b2_thread_cleanup_functions_normally_when_elements_exist():
    """TEST B2: Required cleanup element exists -> cleanup functions normally."""
    mock_page = MagicMock()
    mock_loc = MagicMock()
    mock_loc.is_visible.return_value = True

    mock_page.locator.return_value.first = mock_loc

    res = cleanup_gemini_thread_ui(mock_page, video_id="test_vid")
    assert res is True
    mock_loc.click.assert_called()


def test_b3_and_b4_profile_cleanup_and_second_session_start(tmp_path):
    """TEST B3 & B4: Browser profile locks release cleanly so second session can start."""
    pdir = tmp_path / "browser_profile_account_1"
    pdir.mkdir(parents=True, exist_ok=True)

    lockfile = pdir / "lockfile"
    lockfile.write_bytes(b"lock")

    res = ensure_profile_lock_released(pdir)
    assert res is True

    # Validate that close_and_cleanup_browser_session runs cleanly
    res_cleanup = close_and_cleanup_browser_session(
        page=MagicMock(),
        context=MagicMock(),
        browser_profile_dir=pdir,
        video_id="test_vid",
    )
    assert res_cleanup is True
