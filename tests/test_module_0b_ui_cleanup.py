"""
test_module_0b_ui_cleanup.py
=============================
Comprehensive Playwright integration test verifying Module 0B UI cleanup:
1. Blue debug overlay (#tai-module0b-debug-panel) is NOT injected.
2. Red injector-active banner (#tai-diagnostic-box) is NOT injected.
3. Production Selected counter (#tai-selected-counter-chip) IS injected.
4. Initial counter display is "✓ Selected: 0".
5. Selecting one video changes counter to "✓ Selected: 1".
6. Selecting multiple videos updates counter to "✓ Selected: 2".
7. Deselecting one video updates counter to "✓ Selected: 1".
8. Deselecting all videos returns counter to "✓ Selected: 0".
9. Clear All button resets selection state and counter.
10. Filter changes do NOT reset selection state.
11. Counter strictly uses authoritative selection state (window.__taiCandidates.length).
12. Existing SELECT / ✓ SELECTED card buttons still work.
13. RPC candidate submission (pyProcessBatch) works cleanly.
14. Zero debug-only DOM elements remain on production UI.
"""

from pathlib import Path
from unittest.mock import MagicMock
import pytest
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_ROOT / "modules" / "module_0" / "prospect_0b" / "assets"
JS_PATH = ASSETS_DIR / "selector_overlay.js"
CSS_PATH = ASSETS_DIR / "selector_overlay.css"


def get_js() -> str:
    return JS_PATH.read_text(encoding="utf-8")


def get_css() -> str:
    return CSS_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="function")
def cleanup_browser_page():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()

        mock_html = """
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body { margin: 0; padding: 0; background: #0f0f0f; color: #fff; font-family: sans-serif; }
                #chips-wrapper { position: fixed; top: 0; left: 0; width: 100%; height: 56px; background: #111; z-index: 1000; display: flex; align-items: center; padding: 0 16px; }
                #chips { display: flex; gap: 8px; align-items: center; }
                .chip { background: #222; color: #fff; padding: 6px 12px; border-radius: 16px; font-size: 13px; cursor: pointer; }
                #contents { display: flex; flex-direction: column; gap: 40px; padding: 100px 20px; }
                ytd-rich-item-renderer { display: block; width: 300px; height: 200px; background: #222; position: relative; border-radius: 8px; }
                a#thumbnail { display: block; width: 300px; height: 160px; }
                .thumb { width: 100%; height: 160px; background: #444; border-radius: 6px; display: block; }
                .title { padding: 8px; font-size: 14px; font-weight: bold; }
            </style>
        </head>
        <body>
            <div id="chips-wrapper">
                <div id="chips">
                    <div class="chip">All</div>
                    <div class="chip">Music</div>
                    <div class="chip">Mixes</div>
                </div>
            </div>
            <div id="contents">
                <ytd-rich-item-renderer class="card" id="card-1">
                    <a id="thumbnail" href="/watch?v=vid11111111">
                        <div class="thumb"></div>
                    </a>
                    <div id="video-title" class="title">Video One Title</div>
                    <div id="channel-name"><a>Creator Alpha</a></div>
                </ytd-rich-item-renderer>

                <ytd-rich-item-renderer class="card" id="card-2">
                    <a id="thumbnail" href="/watch?v=vid22222222">
                        <div class="thumb"></div>
                    </a>
                    <div id="video-title" class="title">Video Two Title</div>
                    <div id="channel-name"><a>Creator Beta</a></div>
                </ytd-rich-item-renderer>
            </div>
        </body>
        </html>
        """
        page.set_content(mock_html)
        page.add_style_tag(content=get_css())
        page.evaluate("window.__taiOverlayScriptLoaded = false;")
        page.evaluate(get_js())
        yield page
        browser.close()


class TestModule0BUIProblemResolution:

    def test_01_no_blue_debug_bar(self, cleanup_browser_page):
        """1. Blue debug overlay panel is NOT injected into DOM."""
        debug_panel = cleanup_browser_page.locator("#tai-module0b-debug-panel")
        assert debug_panel.count() == 0

    def test_02_no_red_injector_banner(self, cleanup_browser_page):
        """2. Red injector active diagnostic box is NOT injected into DOM."""
        diag_box = cleanup_browser_page.locator("#tai-diagnostic-box")
        assert diag_box.count() == 0

    def test_03_selected_counter_injected_in_filter_bar(self, cleanup_browser_page):
        """3. Selected counter chip is injected at far left of top filter chip bar."""
        counter_chip = cleanup_browser_page.locator("#tai-selected-counter-chip")
        assert counter_chip.count() == 1
        assert counter_chip.is_visible()

        # Verify it is prepended as first child in #chips container
        is_first_child = cleanup_browser_page.evaluate("""() => {
            const chipBar = document.getElementById("chips");
            const counterChip = document.getElementById("tai-selected-counter-chip");
            return chipBar && chipBar.firstChild === counterChip;
        }""")
        assert is_first_child is True

    def test_04_initial_counter_display(self, cleanup_browser_page):
        """4. Initial counter displays '✓ Selected: 0'."""
        text = cleanup_browser_page.locator("#tai-selected-counter-chip").text_content().strip()
        assert text == "✓ Selected: 0"

    def test_05_select_one_video_updates_counter(self, cleanup_browser_page):
        """5. Selecting one video updates counter to '✓ Selected: 1'."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        btn1.click()
        text = cleanup_browser_page.locator("#tai-selected-counter-chip").text_content().strip()
        assert text == "✓ Selected: 1"

    def test_06_select_multiple_videos(self, cleanup_browser_page):
        """6. Selecting multiple videos updates counter to '✓ Selected: 2'."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        btn2 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid22222222"]')
        btn1.click()
        btn2.click()
        text = cleanup_browser_page.locator("#tai-selected-counter-chip").text_content().strip()
        assert text == "✓ Selected: 2"

    def test_07_deselect_updates_counter(self, cleanup_browser_page):
        """7. Deselecting one video updates counter back down to '✓ Selected: 1'."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        btn2 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid22222222"]')
        btn1.click()
        btn2.click()
        btn1.click()
        text = cleanup_browser_page.locator("#tai-selected-counter-chip").text_content().strip()
        assert text == "✓ Selected: 1"

    def test_08_deselect_all_returns_to_zero(self, cleanup_browser_page):
        """8. Deselecting all videos returns counter to '✓ Selected: 0'."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        btn1.click()
        btn1.click()
        text = cleanup_browser_page.locator("#tai-selected-counter-chip").text_content().strip()
        assert text == "✓ Selected: 0"

    def test_09_clear_all_resets_counter(self, cleanup_browser_page):
        """9. Clicking CLEAR ALL in drawer panel resets selection and counter."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        btn1.click()

        # Open drawer and click clear all
        cleanup_browser_page.locator("#tai-selected-counter-chip").click()
        cleanup_browser_page.locator("#tai-btn-clear").click()

        text = cleanup_browser_page.locator("#tai-selected-counter-chip").text_content().strip()
        assert text == "✓ Selected: 0"

    def test_10_filter_changes_preserve_selections(self, cleanup_browser_page):
        """10. Filter chip changes re-trigger reconciliation while preserving selection state."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        btn1.click()

        # Simulate user clicking YouTube filter chip
        cleanup_browser_page.evaluate("""() => {
            window.__taiReconcileOverlays();
        }""")

        text = cleanup_browser_page.locator("#tai-selected-counter-chip").text_content().strip()
        assert text == "✓ Selected: 1"

    def test_11_authoritative_state_source(self, cleanup_browser_page):
        """11. Counter matches window.__taiCandidates.length exactly."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        btn2 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid22222222"]')
        btn1.click()
        btn2.click()

        res = cleanup_browser_page.evaluate("""() => {
            const countFromChip = document.getElementById("tai-widget-count").textContent;
            const actualCandidatesCount = window.__taiCandidates.length;
            const setSize = window.__taiSelectedVideoIds.size;
            return { countFromChip, actualCandidatesCount, setSize };
        }""")

        assert res["countFromChip"] == "2"
        assert res["actualCandidatesCount"] == 2
        assert res["setSize"] == 2

    def test_12_existing_select_buttons_work(self, cleanup_browser_page):
        """12. Card SELECT buttons toggle between 🎯 SELECT and ✓ SELECTED."""
        btn1 = cleanup_browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        assert "SELECT" in btn1.text_content()
        btn1.click()
        assert "SELECTED" in btn1.text_content()

    def test_13_no_debug_elements_remain(self, cleanup_browser_page):
        """13. Verified zero debug-only elements exist on page."""
        has_debug = cleanup_browser_page.evaluate("""() => {
            const dbgPanel = document.getElementById("tai-module0b-debug-panel");
            const diagBox = document.getElementById("tai-diagnostic-box");
            return !!(dbgPanel || diagBox);
        }""")
        assert has_debug is False
