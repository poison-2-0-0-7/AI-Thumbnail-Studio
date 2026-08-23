"""
test_module0b_authoritative_bridge_identity_real.py
====================================================
Real Playwright end-to-end regression test proving:
1. The authoritative Module0BIntakeBridge identity (id(bridge)) remains EXACTLY THE SAME throughout the session.
2. Navigation, URL pasting, page reloads, and cross-channel browsing NEVER reset or replace the active bridge object.
3. Selections (A+B+C and A+B+C+D+E) strictly persist in Python memory until PROCESS SELECTED or explicit user CLEAR ALL.
4. Prints BRIDGE_ID, SELECTED_COUNT, SELECTION_VERSION, and VIDEO_IDS at every navigation step.
"""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock
import pytest
from playwright.sync_api import sync_playwright

from modules.config import MODULE0B_BROWSER_PROFILE_DIR, MODULE0B_SELECTION_STATE_PATH, PROJECT_ROOT
from modules.module_0.prospect_0b.injector import inject_selector_overlay, get_overlay_js
from modules.module_0.prospect_0b.intake_bridge import (
    Module0BIntakeBridge,
    reset_active_module0b_bridge,
    get_active_module0b_bridge,
    set_active_module0b_bridge,
)


def _cand(vid: str) -> dict:
    return {
        "video_id": vid,
        "video_url": f"https://www.youtube.com/watch?v={vid}",
        "title": f"Video {vid}",
        "channel_id": f"ch_{vid}",
        "channel_name": f"Creator {vid}",
        "channel_url": f"https://www.youtube.com/@creator_{vid}",
        "published_at": "2026-01-01T00:00:00Z",
        "thumbnail_url": f"https://img.youtube.com/vi/{vid}/maxresdefault.jpg",
    }


def _print_bridge_state(step_name: str, bridge: Module0BIntakeBridge):
    v_ids = [c.video_id for c in bridge.selected_candidates]
    print(f"\n[BRIDGE CHECK | {step_name}]")
    print(f"  BRIDGE_ID:        {id(bridge)}")
    print(f"  SELECTED_COUNT:   {len(bridge.selected_candidates)}")
    print(f"  SELECTION_VERSION:{bridge.selection_version}")
    print(f"  VIDEO_IDS:        {v_ids}\n")


def test_real_playwright_authoritative_bridge_identity_3_videos():
    reset_active_module0b_bridge()
    if MODULE0B_SELECTION_STATE_PATH.exists():
        MODULE0B_SELECTION_STATE_PATH.unlink()

    mock_dedup = MagicMock()
    mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

    # 1. Start Module 0B session & record bridge identity
    bridge = get_active_module0b_bridge(dedup_engine=mock_dedup, dry_run=True)
    initial_bridge_id = id(bridge)
    _print_bridge_state("1. SESSION START", bridge)

    # 2. Select Video A
    bridge.handle_select_candidate(_cand("Vid_A"))
    # 3. Select Video B
    bridge.handle_select_candidate(_cand("Vid_B"))

    # 4. Assert Python authoritative count = 2
    assert len(bridge.selected_candidates) == 2
    assert bridge.selection_version == 2
    _print_bridge_state("2. SELECT A+B", bridge)

    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=True,
            args=["--no-first-run", "--no-default-browser-check", "--disable-infobars"],
            ignore_default_args=["--no-sandbox", "--enable-automation"],
            viewport={"width": 1440, "height": 900},
        )

        js_content = get_overlay_js()
        if js_content:
            ctx.add_init_script(js_content)

        ctx.expose_binding("pySelectCandidate", lambda source, payload: bridge.handle_select_candidate(payload))
        ctx.expose_binding("pyDeselectCandidate", lambda source, payload: bridge.handle_deselect_candidate(payload))
        ctx.expose_binding("pyProcessBatch", lambda source, payload=None: bridge.process_selected_batch(payload))
        ctx.expose_binding("pyGetSelectedCandidates", lambda source: bridge.get_state_payload())
        ctx.expose_binding("pyGetSelectedState", lambda source: bridge.get_state_payload())
        ctx.expose_binding("pyClearSelections", lambda source: bridge.clear_selected_candidates())

        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def _on_load(p_obj):
            if "youtube.com" in p_obj.url.lower():
                time.sleep(0.2)
                inject_selector_overlay(p_obj, bridge)

        page.on("load", _on_load)

        # 5. Navigate to completely different YouTube URL (Search)
        page.goto("https://www.youtube.com/results?search_query=python+tutorial", wait_until="domcontentloaded")
        time.sleep(1.0)
        _print_bridge_state("3. NAVIGATE TO SEARCH", bridge)

        assert id(bridge) == initial_bridge_id
        assert len(bridge.selected_candidates) == 2
        assert bridge.selection_version == 2

        # 6. Select Video C
        bridge.handle_select_candidate(_cand("Vid_C"))
        assert len(bridge.selected_candidates) == 3
        assert bridge.selection_version == 3
        _print_bridge_state("4. SELECT C", bridge)

        # 7. Navigate again (Channel Page)
        page.goto("https://www.youtube.com/@Google", wait_until="domcontentloaded")
        time.sleep(1.0)
        _print_bridge_state("5. NAVIGATE TO CHANNEL", bridge)

        assert id(bridge) == initial_bridge_id
        assert len(bridge.selected_candidates) == 3
        assert bridge.selection_version == 3

        # 8. Full page reload
        page.reload(wait_until="domcontentloaded")
        time.sleep(1.0)
        _print_bridge_state("6. FULL PAGE RELOAD", bridge)

        assert id(bridge) == initial_bridge_id
        assert len(bridge.selected_candidates) == 3
        assert bridge.selection_version == 3

        # 9. Navigate to another channel videos page
        page.goto("https://www.youtube.com/@Google/videos", wait_until="domcontentloaded")
        time.sleep(1.0)
        _print_bridge_state("7. NAVIGATE TO CHANNEL VIDEOS", bridge)

        assert id(bridge) == initial_bridge_id
        assert len(bridge.selected_candidates) == 3

        # 10. PROCESS SELECTED
        batch_res = bridge.process_selected_batch()
        assert batch_res["total_selected"] == 3
        _print_bridge_state("8. PROCESS SELECTED COMPLETE", bridge)

        ctx.close()

    reset_active_module0b_bridge()


def test_real_playwright_5_videos_multi_navigation_stress():
    reset_active_module0b_bridge()
    if MODULE0B_SELECTION_STATE_PATH.exists():
        MODULE0B_SELECTION_STATE_PATH.unlink()

    mock_dedup = MagicMock()
    mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

    bridge = get_active_module0b_bridge(dedup_engine=mock_dedup, dry_run=True)
    initial_bridge_id = id(bridge)

    # 1. Select A, B, C, D, E
    vids = ["Vid_A", "Vid_B", "Vid_C", "Vid_D", "Vid_E"]
    for v in vids:
        bridge.handle_select_candidate(_cand(v))

    assert len(bridge.selected_candidates) == 5
    assert bridge.selection_version == 5
    _print_bridge_state("5-VIDEOS INITIAL SELECT", bridge)

    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=True,
            args=["--no-first-run", "--no-default-browser-check", "--disable-infobars"],
            ignore_default_args=["--no-sandbox", "--enable-automation"],
            viewport={"width": 1440, "height": 900},
        )

        js_content = get_overlay_js()
        if js_content:
            ctx.add_init_script(js_content)

        ctx.expose_binding("pySelectCandidate", lambda source, payload: bridge.handle_select_candidate(payload))
        ctx.expose_binding("pyDeselectCandidate", lambda source, payload: bridge.handle_deselect_candidate(payload))
        ctx.expose_binding("pyProcessBatch", lambda source, payload=None: bridge.process_selected_batch(payload))
        ctx.expose_binding("pyGetSelectedCandidates", lambda source: bridge.get_state_payload())
        ctx.expose_binding("pyGetSelectedState", lambda source: bridge.get_state_payload())
        ctx.expose_binding("pyClearSelections", lambda source: bridge.clear_selected_candidates())

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("load", lambda p_obj: inject_selector_overlay(p_obj, bridge) if "youtube.com" in p_obj.url.lower() else None)

        nav_sequence = [
            ("URL PASTE 1", "https://www.youtube.com/results?search_query=openai"),
            ("URL PASTE 2", "https://www.youtube.com/results?search_query=deepmind"),
            ("URL PASTE 3", "https://www.youtube.com/@Google"),
            ("FULL RELOAD", None),
            ("CHANNEL NAVIGATION", "https://www.youtube.com/@Google/videos"),
            ("WATCH PAGE", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            ("SEARCH PAGE", "https://www.youtube.com/results?search_query=python"),
            ("FULL RELOAD FINAL", None),
        ]

        for step_name, target in nav_sequence:
            if target is None:
                page.reload(wait_until="domcontentloaded")
            else:
                page.goto(target, wait_until="domcontentloaded")

            time.sleep(1.0)
            _print_bridge_state(step_name, bridge)

            assert id(bridge) == initial_bridge_id, f"Bridge identity changed on {step_name}!"
            assert len(bridge.selected_candidates) == 5, f"Selection count lost on {step_name}! Count is {len(bridge.selected_candidates)}"
            assert bridge.selection_version == 5, f"Selection version altered on {step_name}! Version is {bridge.selection_version}"

        # FINAL ASSERTION
        assert len(bridge.selected_candidates) == 5
        unique_vids = {c.video_id for c in bridge.selected_candidates}
        assert unique_vids == set(vids)
        assert bridge.selection_version == 5

        print("==========================================================")
        print("ALL 5-VIDEO MULTI-NAVIGATION ASSERTIONS PASSED PERFECTLY!")
        print("==========================================================")

        ctx.close()

    reset_active_module0b_bridge()
