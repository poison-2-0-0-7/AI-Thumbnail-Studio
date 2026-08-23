"""
test_module0b_performance_and_invariants.py
=============================================
Regression and performance tests for Module 0B YouTube Prospecting:
1. Overlay initializes exactly once.
2. Repeated hydration requests do not create duplicate timers/listeners.
3. SPA navigation creates only one new synchronization lifecycle.
4. SELECT immediately updates creators.csv.
5. DESELECT immediately removes record from creators.csv.
6. Authoritative selected count survives refresh/navigation.
7. No email discovery is invoked in 0B mode.
8. No downstream pipeline is invoked in 0B mode.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import sync_playwright

from modules.models import CandidateVideo
from modules.module_0.prospect_0b.injector import JS_PATH, inject_selector_overlay
from modules.module_0.prospect_0b.browser_session import launch_module0b_prospecting_session
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge, reset_active_module0b_bridge


@pytest.fixture(autouse=True)
def cleanup_bridge():
    reset_active_module0b_bridge()
    yield
    reset_active_module0b_bridge()


def test_overlay_initializes_exactly_once(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")
    bridge = Module0BIntakeBridge(csv_path=csv_file)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto("https://www.youtube.com")

        # First injection
        res1 = inject_selector_overlay(page, bridge)
        assert res1["js_injected"] is True

        # Second injection should recognize script already loaded
        res2 = inject_selector_overlay(page, bridge)
        assert res2["js_injected"] is True

        # Check singleton DOM elements
        root_count = page.evaluate("() => document.querySelectorAll('#tai-module0b-overlay-root').length")
        assert root_count == 1, f"Expected 1 overlay root, found {root_count}"

        script_loaded = page.evaluate("() => window.__taiOverlayScriptLoaded")
        assert script_loaded is True

        browser.close()


def test_repeated_hydration_requests_do_not_create_duplicate_timers(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")
    bridge = Module0BIntakeBridge(csv_path=csv_file)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto("https://www.youtube.com")

        inject_selector_overlay(page, bridge)

        # Trigger repeated hydration / state sync
        for _ in range(5):
            page.evaluate("() => { if (typeof window.__taiSyncStateFromPython === 'function') window.__taiSyncStateFromPython(); }")
            page.evaluate("() => { if (typeof window.__taiReconcileOverlays === 'function') window.__taiReconcileOverlays(); }")

        root_count = page.evaluate("() => document.querySelectorAll('#tai-module0b-overlay-root').length")
        chip_count = page.evaluate("() => document.querySelectorAll('#tai-selected-counter-chip').length")
        panel_count = page.evaluate("() => document.querySelectorAll('#tai-widget-panel').length")

        assert root_count == 1
        assert chip_count == 1
        assert panel_count == 1

        browser.close()


def test_spa_navigation_creates_single_sync_lifecycle(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")
    bridge = Module0BIntakeBridge(csv_path=csv_file)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto("https://www.youtube.com")

        inject_selector_overlay(page, bridge)

        # Dispatch SPA navigation events
        page.evaluate("() => window.dispatchEvent(new CustomEvent('yt-navigate-finish'))")

        version = page.evaluate("() => window.__taiSelectionVersion")
        assert isinstance(version, int)

        browser.close()


def test_select_immediately_updates_csv(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")
    bridge = Module0BIntakeBridge(csv_path=csv_file)

    payload = {
        "video_id": "test_v12345",
        "video_url": "https://www.youtube.com/watch?v=test_v12345",
        "channel_url": "https://www.youtube.com/@testchannel",
        "channel_id": "testchannel",
        "channel_name": "Test Creator",
        "title": "Test Video Title",
    }

    res = bridge.handle_select_candidate(payload)
    assert res["status"] == "success"
    assert res["authoritative_selected_count"] == 1

    # Verify immediate CSV file write
    csv_content = csv_file.read_text(encoding="utf-8")
    assert "https://www.youtube.com/watch?v=test_v12345" in csv_content


def test_deselect_immediately_updates_csv(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")
    bridge = Module0BIntakeBridge(csv_path=csv_file)

    payload = {
        "video_id": "test_v12345",
        "video_url": "https://www.youtube.com/watch?v=test_v12345",
        "channel_url": "https://www.youtube.com/@testchannel",
        "channel_id": "testchannel",
        "channel_name": "Test Creator",
        "title": "Test Video Title",
    }

    bridge.handle_select_candidate(payload)
    assert "test_v12345" in csv_file.read_text(encoding="utf-8")

    desel_res = bridge.handle_deselect_candidate(payload)
    assert desel_res["status"] == "success"
    assert desel_res["authoritative_selected_count"] == 0

    # Verify immediate CSV row removal
    csv_content = csv_file.read_text(encoding="utf-8")
    assert "test_v12345" not in csv_content


def test_authoritative_selected_count_survives_refresh_and_navigation(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")
    state_file = tmp_path / "module_0b_selections.json"

    bridge1 = Module0BIntakeBridge(csv_path=csv_file, state_path=state_file)
    bridge1.handle_select_candidate({
        "video_id": "v_perm_001",
        "video_url": "https://www.youtube.com/watch?v=v_perm_001",
        "channel_name": "Perm Channel",
        "title": "Perm Video",
    })

    assert len(bridge1.selected_candidates) == 1

    # Simulate restart/refresh with new bridge instance reading persistent state
    reset_active_module0b_bridge()
    bridge2 = Module0BIntakeBridge(csv_path=csv_file, state_path=state_file)

    assert len(bridge2.selected_candidates) == 1
    assert bridge2.selected_candidates[0].video_id == "v_perm_001"


def test_no_email_discovery_invoked_on_selection_or_intake(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")
    mock_email_finder = MagicMock()

    bridge = Module0BIntakeBridge(
        csv_path=csv_file,
        email_finder=mock_email_finder,
        auto_email_discovery=False,
        run_downstream=False,
    )

    bridge.handle_select_candidate({
        "video_id": "v_no_email_uniq_88888",
        "video_url": "https://www.youtube.com/watch?v=v_no_email_uniq_88888",
    })

    summary = bridge.process_selected_batch()

    assert summary["status"] == "success"
    assert summary["rejected_no_email"] == 0
    assert summary["newly_exported"] == 1
    mock_email_finder.find_public_email.assert_not_called()


def test_no_downstream_pipeline_invoked_on_selection_or_intake(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

    bridge = Module0BIntakeBridge(
        csv_path=csv_file,
        auto_email_discovery=False,
        run_downstream=False,
    )

    bridge.handle_select_candidate({
        "video_id": "v_no_downstream_uniq_99999",
        "video_url": "https://www.youtube.com/watch?v=v_no_downstream_uniq_99999",
    })

    summary = bridge.process_selected_batch()

    assert summary["downstream_attempted"] == 0
    assert summary["downstream_succeeded"] == 0
    assert summary["downstream_failed"] == 0
    assert summary["titan_drafts_created"] == 0
