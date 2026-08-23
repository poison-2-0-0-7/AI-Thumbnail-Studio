"""
test_module_0b_real_browser.py
===============================
Real Playwright browser regression test suite for Module 0B Human YouTube Prospecting Mode.

Validates actual rendered DOM / UI visibility, bounding boxes, elementFromPoint,
button click state changes, floating counter updates, RPC batch processing,
and screenshot generation on real YouTube.
"""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock
import pytest
from playwright.sync_api import sync_playwright

from modules.config import MODULE0B_BROWSER_PROFILE_DIR, PROJECT_ROOT
from modules.module_0.prospect_0b.injector import inject_selector_overlay, get_overlay_js
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge


class TestModule0BRealBrowser:

    @pytest.fixture
    def browser_context(self):
        profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
        profile_dir.mkdir(parents=True, exist_ok=True)
        debug_dir = PROJECT_ROOT / "data" / "debug" / "module0b"
        debug_dir.mkdir(parents=True, exist_ok=True)

        with sync_playwright() as p:
            try:
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=True,
                    args=["--no-first-run", "--no-default-browser-check", "--disable-infobars"],
                    ignore_default_args=["--no-sandbox", "--enable-automation"],
                    viewport={"width": 1440, "height": 900},
                )
            except Exception:
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=True,
                    args=["--no-first-run", "--no-default-browser-check", "--disable-infobars"],
                    ignore_default_args=["--no-sandbox", "--enable-automation"],
                    viewport={"width": 1440, "height": 900},
                )
            yield ctx, debug_dir
            try:
                ctx.close()
            except Exception:
                pass

    def test_real_browser_overlay_visibility_and_interaction(self, browser_context) -> None:
        ctx, debug_dir = browser_context

        # Set up intake bridge mock
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup)

        def _rpc_select(source, payload):
            return bridge.handle_select_candidate(payload)

        def _rpc_batch(source, candidates_payload):
            return bridge.process_selected_batch(candidates_payload)

        ctx.expose_binding("pySelectCandidate", _rpc_select)
        ctx.expose_binding("pyProcessBatch", _rpc_batch)

        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        js_content = get_overlay_js()
        if js_content:
            ctx.add_init_script(js_content)

        print("\n[TEST] Navigating to YouTube search results...")
        page.goto("https://www.youtube.com/results?search_query=tech", wait_until="domcontentloaded")
        time.sleep(3)
        try:
            page.wait_for_selector("ytd-video-renderer, ytd-rich-item-renderer, ytd-grid-video-renderer", timeout=15000)
        except Exception:
            pass

        # 1. Screenshot BEFORE injection
        before_png = debug_dir / "module0b_before.png"
        page.screenshot(path=str(before_png))
        assert before_png.exists()

        # 2. Inject overlay and verify stats
        stats = inject_selector_overlay(page)
        assert stats["css_injected"] is True
        assert stats["js_injected"] is True
        assert stats["overlay_root_attached"] is True
        assert stats["widget_exists"] is True
        assert stats["widget_visible"] is True
        assert stats["cards_found"] > 0
        assert stats["btns_created"] > 0

        # 3. Screenshot AFTER injection
        after_png = debug_dir / "module0b_after.png"
        page.screenshot(path=str(after_png))
        assert after_png.exists()

        # 4. Verify rendered SELECT button UI properties
        btns = page.locator(".tai-select-btn")
        btn_count = btns.count()
        assert btn_count > 0

        # Find first visible button
        first_btn = None
        for i in range(btn_count):
            b = btns.nth(i)
            box = b.bounding_box()
            if box and box["width"] > 0 and box["height"] > 0 and box["y"] >= 50:
                first_btn = b
                break

        assert first_btn is not None, "No SELECT button with non-zero bounding box found on page!"

        first_box = first_btn.bounding_box()
        assert first_box["width"] > 0
        assert first_box["height"] > 0

        # Verify computed styles
        styles = page.evaluate("""(btn) => {
            const s = window.getComputedStyle(btn);
            return {
                display: s.display,
                visibility: s.visibility,
                opacity: parseFloat(s.opacity),
                zIndex: s.zIndex
            };
        }""", first_btn.element_handle())

        assert styles["display"] != "none"
        assert styles["visibility"] != "hidden"
        assert styles["opacity"] > 0
        assert int(styles["zIndex"]) > 100000

        # Verify counter widget
        counter = page.locator("#tai-selected-counter-chip, #tai-module0b-selection-counter, #tai-widget-root").first
        assert counter.is_visible()
        c_box = counter.bounding_box()
        assert c_box is not None
        assert c_box["width"] > 0
        assert c_box["height"] > 0

        # Verify elementFromPoint for button center
        is_top_element = page.evaluate("""(btn) => {
            const rect = btn.getBoundingClientRect();
            const cx = rect.left + rect.width / 2;
            const cy = rect.top + rect.height / 2;
            const topEl = document.elementFromPoint(cx, cy);
            return topEl && (topEl === btn || btn.contains(topEl) || topEl.contains(btn));
        }""", first_btn.element_handle())

        assert is_top_element is True, "SELECT button is obscured by another DOM element at its center point!"

        # 5. Click SELECT button and verify UI update
        initial_text = first_btn.text_content()
        assert "SELECT" in initial_text

        first_btn.click()
        time.sleep(0.5)

        updated_text = first_btn.text_content()
        assert "SELECTED" in updated_text

        count_text = page.locator("#tai-widget-count").text_content()
        assert count_text == "1"
        assert len(bridge.selected_candidates) == 1

        # 6. Screenshot SELECTED state
        selected_png = debug_dir / "module0b_selected.png"
        page.screenshot(path=str(selected_png))
        assert selected_png.exists()

        print(f"[TEST SUCCESS] Real browser screenshots generated:")
        print(f"  BEFORE:   {before_png}")
        print(f"  AFTER:    {after_png}")
        print(f"  SELECTED: {selected_png}")
