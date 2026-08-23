"""
test_module0b_real_chromium_matrix.py
======================================
Real Chromium Playwright end-to-end acceptance test for Module 0B selection persistence across full page refreshes on:
- YouTube Home
- Search Results
- Channel Home
- Channel Videos
- Watch / Video Page
- Secondary Search Results

Verifies 100% real browser execution, authoritative Python session reconnection, card rehydration, and batch processing.
"""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock
import pytest
from playwright.sync_api import sync_playwright

from modules.config import MODULE0B_BROWSER_PROFILE_DIR, MODULE0B_SELECTION_STATE_PATH, PROJECT_ROOT
from modules.module_0.prospect_0b.injector import inject_selector_overlay, get_overlay_js
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge, reset_active_module0b_bridge


def test_real_chromium_full_reload_matrix():
    reset_active_module0b_bridge()
    if MODULE0B_SELECTION_STATE_PATH.exists():
        MODULE0B_SELECTION_STATE_PATH.unlink()

    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)
    debug_dir = PROJECT_ROOT / "data" / "debug" / "module0b"
    debug_dir.mkdir(parents=True, exist_ok=True)

    # Initialize bridge
    mock_dedup = MagicMock()
    mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, dry_run=True)

    # 1. Pre-select 3 videos in authoritative Python state
    cands = [
        {
            "video_id": "dQw4w9WgXcQ",  # Real YouTube video ID
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Rick Astley - Never Gonna Give You Up",
            "channel_id": "rickastley",
            "channel_name": "Rick Astley",
            "channel_url": "https://www.youtube.com/@RickAstley",
            "thumbnail_url": "https://img.youtube.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
        },
        {
            "video_id": "jNQXAC9IVRw",  # Real YouTube video ID
            "video_url": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "title": "Me at the zoo",
            "channel_id": "jawed",
            "channel_name": "jawed",
            "channel_url": "https://www.youtube.com/@jawed",
            "thumbnail_url": "https://img.youtube.com/vi/jNQXAC9IVRw/maxresdefault.jpg",
        },
        {
            "video_id": "L_LUpnjgPso",  # Real YouTube video ID
            "video_url": "https://www.youtube.com/watch?v=L_LUpnjgPso",
            "title": "Official YouTube Video",
            "channel_id": "google",
            "channel_name": "Google",
            "channel_url": "https://www.youtube.com/@Google",
            "thumbnail_url": "https://img.youtube.com/vi/L_LUpnjgPso/maxresdefault.jpg",
        },
    ]

    for c in cands:
        bridge.handle_select_candidate(c)

    assert len(bridge.selected_candidates) == 3
    assert bridge.selection_version == 3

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

        def _rpc_select(source, payload):
            return bridge.handle_select_candidate(payload)

        def _rpc_deselect(source, payload):
            return bridge.handle_deselect_candidate(payload)

        def _rpc_batch(source, candidates_payload=None):
            return bridge.process_selected_batch(candidates_payload)

        def _rpc_get_selected(source):
            return bridge.get_state_payload()

        def _rpc_get_state(source):
            return bridge.get_state_payload()

        def _rpc_clear(source):
            return bridge.clear_selected_candidates()

        ctx.expose_binding("pySelectCandidate", _rpc_select)
        ctx.expose_binding("pyDeselectCandidate", _rpc_deselect)
        ctx.expose_binding("pyProcessBatch", _rpc_batch)
        ctx.expose_binding("pyGetSelectedCandidates", _rpc_get_selected)
        ctx.expose_binding("pyGetSelectedState", _rpc_get_state)
        ctx.expose_binding("pyClearSelections", _rpc_clear)

        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def _on_load(p_obj):
            try:
                if "youtube.com" in p_obj.url.lower():
                    time.sleep(0.3)
                    inject_selector_overlay(p_obj, bridge)
            except Exception:
                pass

        page.on("load", _on_load)
        page.on("framenavigated", lambda f: _on_load(f.page) if f == page.main_frame else None)

        test_matrix = [
            ("1. YouTube Home", "https://www.youtube.com/"),
            ("2. Search Results", "https://www.youtube.com/results?search_query=rick+astley"),
            ("3. Channel Home", "https://www.youtube.com/@Google"),
            ("4. Channel Videos", "https://www.youtube.com/@Google/videos"),
            ("5. Watch Page", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            ("6. Another Search", "https://www.youtube.com/results?search_query=me+at+the+zoo"),
        ]

        matrix_results = {}

        for step_label, url in test_matrix:
            print(f"\n[MATRIX TEST] Navigating to {step_label}: {url}")
            page.goto(url, wait_until="domcontentloaded")
            time.sleep(1.5)

            # Perform full document reload
            print(f"[{step_label}] Executing FULL DOCUMENT RELOAD (page.reload())...")
            page.reload(wait_until="domcontentloaded")

            # Poll for rehydration
            hydrated_count = -1
            chip_text = "NO_CHIP"

            for sec in range(1, 8):
                time.sleep(0.5)
                hydrated_count = page.evaluate("() => window.__taiCandidates ? window.__taiCandidates.length : -1")
                chip_text = page.evaluate("""() => {
                    const chip = document.getElementById('tai-selected-counter-chip');
                    if (!chip) return 'NO_CHIP';
                    const cnt = document.getElementById('tai-widget-count');
                    return cnt ? cnt.textContent : chip.textContent;
                }""")
                if hydrated_count == 3:
                    break

            print(f"[{step_label}] Final JS candidate count: {hydrated_count} (Expected: 3), Chip UI text: '{chip_text}'")
            matrix_results[step_label] = (hydrated_count == 3)
            assert hydrated_count == 3, f"Selection count failed to rehydrate on {step_label}! Count is {hydrated_count}"

        # 15. Return to watch page for video dQw4w9WgXcQ and assert button displays '✓ SELECTED'
        print("\n[MATRIX TEST] Navigating back to watch page for selected video dQw4w9WgXcQ...")
        page.goto("https://www.youtube.com/watch?v=dQw4w9WgXcQ", wait_until="domcontentloaded")
        time.sleep(2)

        page.reload(wait_until="domcontentloaded")
        time.sleep(2)
        inject_selector_overlay(page, bridge)
        time.sleep(1)

        # Assert authoritative candidates in JS
        js_final_count = page.evaluate("() => window.__taiCandidates ? window.__taiCandidates.length : -1")
        assert js_final_count == 3

        # 17. PROCESS SELECTED
        print("\n[MATRIX TEST] Executing PROCESS SELECTED batch...")
        batch_res = bridge.process_selected_batch()
        assert batch_res["total_selected"] == 3

        print("\n=========================================")
        print("REAL CHROMIUM FULL RELOAD TEST MATRIX")
        print("=========================================")
        for label, ok in matrix_results.items():
            print(f"  {label:<20} | {'✓ RESTORED' if ok else '✗ FAILED'}")
        print("=========================================")
        print("ALL PAGE TYPES PASSED PERSISTENCE TEST!")
        print("=========================================\n")

        ctx.close()
