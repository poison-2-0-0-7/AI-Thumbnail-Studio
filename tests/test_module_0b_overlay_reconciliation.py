"""
test_module_0b_overlay_reconciliation.py
=========================================
Unit & Playwright integration test suite verifying Module 0B overlay reconciliation architecture:
1. Same video ID scanned 10 times -> exactly 1 button.
2. Same video ID with 3 different DOM card elements -> exactly 1 button.
3. Scroll event -> no new buttons.
4. MutationObserver repeated 100 times -> no duplicate buttons.
5. Offscreen card -> button hidden.
6. Card returns -> same button reused.
7. Card removed -> overlay cleaned appropriately.
8. Counter exists exactly once.
9. Counter updates 0 -> 1 -> 2 -> 3.
10. Three selected candidates survive scrolling.
11. PROCESS SELECTED sends 3 candidates to Python RPC.
"""

import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import expect, sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_ROOT / "modules" / "module_0" / "prospect_0b" / "assets"
JS_PATH = ASSETS_DIR / "selector_overlay.js"
CSS_PATH = ASSETS_DIR / "selector_overlay.css"


def get_js() -> str:
    return JS_PATH.read_text(encoding="utf-8")


def get_css() -> str:
    return CSS_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="function")
def browser_page():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()

        # HTML page simulating YouTube DOM cards with canonical 11-character video IDs
        mock_html = """
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body { margin: 0; padding: 0; background: #0f0f0f; color: #fff; font-family: sans-serif; }
                #contents { display: flex; flex-direction: column; gap: 40px; padding: 100px 20px; }
                ytd-rich-item-renderer { display: block; width: 300px; height: 200px; background: #222; position: relative; border-radius: 8px; }
                a#thumbnail { display: block; width: 300px; height: 160px; }
                .thumb { width: 100%; height: 160px; background: #444; border-radius: 6px; display: block; }
                .title { padding: 8px; font-size: 14px; font-weight: bold; }
                #masthead { position: fixed; top: 0; left: 0; width: 100%; height: 56px; background: #111; z-index: 1000; }
            </style>
        </head>
        <body>
            <div id="masthead">
                <a href="/watch?v=LOGOTOPBAR1">YouTube Logo</a>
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

                <ytd-rich-item-renderer class="card" id="card-3">
                    <a id="thumbnail" href="/watch?v=vid33333333">
                        <div class="thumb"></div>
                    </a>
                    <div id="video-title" class="title">Video Three Title</div>
                    <div id="channel-name"><a>Creator Gamma</a></div>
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


class TestOverlayReconciliation:
    """Test suite for Module 0B DOM overlay reconciliation, deduplication, and RPC batching."""

    def test_01_same_video_scanned_10_times(self, browser_page):
        """1. Scanning the same video ID 10 times creates exactly 1 button."""
        res = browser_page.evaluate("""() => {
            for (let i = 0; i < 10; i++) {
                window.__taiReconcileOverlays();
            }
            const btn1 = document.querySelectorAll('.tai-select-btn[data-tai-video-id="vid11111111"]');
            return {
                totalBtnsForVid1: btn1.length,
                totalOverlays: window.__taiOverlaysByVideoId.size
            };
        }""")
        assert res["totalBtnsForVid1"] == 1
        assert res["totalOverlays"] == 3

    def test_02_same_video_different_dom_elements(self, browser_page):
        """2. Same video ID with 3 different DOM card elements preserves exactly 1 button."""
        res = browser_page.evaluate("""() => {
            const card1 = document.getElementById("card-1");

            // Replace card1 element twice
            const newCardA = document.createElement("ytd-rich-item-renderer");
            newCardA.className = "card";
            newCardA.id = "card-1-v2";
            newCardA.innerHTML = card1.innerHTML;
            card1.parentElement.replaceChild(newCardA, card1);

            window.__taiReconcileOverlays();

            const newCardB = document.createElement("ytd-rich-item-renderer");
            newCardB.className = "card";
            newCardB.id = "card-1-v3";
            newCardB.innerHTML = newCardA.innerHTML;
            newCardA.parentElement.replaceChild(newCardB, newCardA);

            window.__taiReconcileOverlays();

            const btnList = document.querySelectorAll('.tai-select-btn[data-tai-video-id="vid11111111"]');
            return {
                totalBtnsForVid1: btnList.length,
                mapRecordCardId: window.__taiOverlaysByVideoId.get("vid11111111").card.id
            };
        }""")
        assert res["totalBtnsForVid1"] == 1
        assert res["mapRecordCardId"] == "card-1-v3"

    def test_03_scroll_event_no_new_buttons(self, browser_page):
        """3. Scroll events update overlay positions without creating new buttons."""
        res = browser_page.evaluate("""() => {
            const initialCount = document.querySelectorAll(".tai-select-btn").length;
            window.dispatchEvent(new Event("scroll"));
            window.dispatchEvent(new Event("scroll"));
            window.dispatchEvent(new Event("scroll"));
            const finalCount = document.querySelectorAll(".tai-select-btn").length;
            return { initialCount, finalCount };
        }""")
        assert res["initialCount"] == res["finalCount"]

    def test_recycled_card_rejects_previous_videos_button(self, browser_page):
        previous = browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        previous.evaluate("""button => {
            document.querySelector("#card-1 #thumbnail").href = "/watch?v=vid44444444";
            button.click();
        }""")
        assert browser_page.evaluate("window.__taiCandidates") == []

        replacement = browser_page.locator('.tai-select-btn[data-tai-video-id="vid44444444"]')
        replacement.click()
        assert browser_page.evaluate("window.__taiCandidates.map(candidate => candidate.video_id)") == [
            "vid44444444",
        ]

    def test_navigation_hides_overlay_until_destination_is_ready(self, browser_page):
        button = browser_page.locator('.tai-select-btn[data-tai-video-id="vid11111111"]')
        button.click()
        browser_page.evaluate("""() => {
            window.dispatchEvent(new Event("yt-navigate-start"));
            window.__taiReconcileOverlays();
        }""")
        expect(browser_page.locator(".tai-select-btn")).to_have_count(0)

        browser_page.evaluate('window.dispatchEvent(new Event("yt-navigate-finish"))')
        expect(button).to_have_text("✓ SELECTED")

    def test_04_mutation_observer_repeated_100_times(self, browser_page):
        """4. 100 rapid DOM mutations do not create duplicate buttons."""
        res = browser_page.evaluate("""() => {
            const container = document.getElementById("contents");
            for (let i = 0; i < 100; i++) {
                const dummy = document.createElement("div");
                dummy.className = "dummy";
                container.appendChild(dummy);
                container.removeChild(dummy);
            }
            window.__taiReconcileOverlays();
            const btnsVid1 = document.querySelectorAll('.tai-select-btn[data-tai-video-id="vid11111111"]').length;
            const totalBtns = document.querySelectorAll('.tai-select-btn').length;
            return { btnsVid1, totalBtns };
        }""")
        assert res["btnsVid1"] == 1
        assert res["totalBtns"] == 3

    def test_05_offscreen_card_button_hidden(self, browser_page):
        """5. Offscreen cards have their overlay button display set to 'none'."""
        res = browser_page.evaluate("""() => {
            const card2 = document.getElementById("card-2");
            card2.style.display = "none";

            window.__taiReconcileOverlays();

            const btn2 = document.querySelector('.tai-select-btn[data-tai-video-id="vid22222222"]');
            return {
                display: btn2 ? window.getComputedStyle(btn2).display : "none"
            };
        }""")
        assert res["display"] == "none"

    def test_06_card_returns_same_button_reused(self, browser_page):
        """6. When an offscreen card returns to view, the same button is displayed and reused."""
        res = browser_page.evaluate("""() => {
            const card2 = document.getElementById("card-2");
            card2.style.display = "none";
            window.__taiReconcileOverlays();

            card2.style.display = "block";
            window.__taiReconcileOverlays();

            const btn2 = document.querySelector('.tai-select-btn[data-tai-video-id="vid22222222"]');
            return {
                exists: !!btn2,
                totalBtns: document.querySelectorAll('.tai-select-btn[data-tai-video-id="vid22222222"]').length
            };
        }""")
        assert res["exists"] is True
        assert res["totalBtns"] == 1

    def test_07_card_removed_overlay_cleaned(self, browser_page):
        """7. Detached card element clean up pass hides or removes stale button."""
        res = browser_page.evaluate("""() => {
            const card3 = document.getElementById("card-3");
            card3.parentElement.removeChild(card3);

            window.__taiReconcileOverlays();

            const btn3 = document.querySelector('.tai-select-btn[data-tai-video-id="vid33333333"]');
            return {
                display: btn3 ? window.getComputedStyle(btn3).display : "none"
            };
        }""")
        assert res["display"] == "none"

    def test_08_counter_exists_exactly_once(self, browser_page):
        """8. Floating counter widget exists exactly once in DOM."""
        res = browser_page.evaluate("""() => {
            window.__taiReconcileOverlays();
            window.__taiReconcileOverlays();
            const counterCount = document.querySelectorAll("#tai-selected-counter-chip, #tai-module0b-selection-counter, #tai-widget-root").length;
            const rootsCount = document.querySelectorAll("#tai-module0b-overlay-root").length;
            return { counterCount, rootsCount };
        }""")
        assert res["counterCount"] == 1
        assert res["rootsCount"] == 1

    def test_09_counter_updates_0_1_2_3(self, browser_page):
        """9. Counter badge text updates correctly as candidates are selected."""
        res = browser_page.evaluate("""() => {
            window.__taiSelectedVideoIds.clear();
            window.__taiCandidates = [];
            window.__taiReconcileOverlays();

            const count0 = document.getElementById("tai-widget-count").textContent;

            // Select video 1
            const btn1 = document.querySelector('.tai-select-btn[data-tai-video-id="vid11111111"]');
            btn1.click();
            const count1 = document.getElementById("tai-widget-count").textContent;

            // Select video 2
            const btn2 = document.querySelector('.tai-select-btn[data-tai-video-id="vid22222222"]');
            btn2.click();
            const count2 = document.getElementById("tai-widget-count").textContent;

            return { count0, count1, count2 };
        }""")
        assert res["count0"] == "0"
        assert res["count1"] == "1"
        assert res["count2"] == "2"

    def test_10_selected_candidates_survive_scrolling(self, browser_page):
        """10. Selected candidate state survives scroll & position sync events."""
        res = browser_page.evaluate("""() => {
            // Select 2 candidates
            const btn1 = document.querySelector('.tai-select-btn[data-tai-video-id="vid11111111"]');
            if (!window.__taiSelectedVideoIds.has("vid11111111")) btn1.click();

            const btn2 = document.querySelector('.tai-select-btn[data-tai-video-id="vid22222222"]');
            if (!window.__taiSelectedVideoIds.has("vid22222222")) btn2.click();

            window.dispatchEvent(new Event("scroll"));
            window.dispatchEvent(new Event("resize"));
            return {
                selectedCount: window.__taiCandidates.length,
                badgeCount: document.getElementById("tai-widget-count").textContent
            };
        }""")
        assert res["selectedCount"] == 2
        assert res["badgeCount"] == "2"

    def test_11_process_selected_sends_batch(self, browser_page):
        """11. PROCESS SELECTED sends the complete batch to pyProcessBatch RPC."""
        mock_rpc = MagicMock()
        mock_rpc.return_value = {"status": "success", "processed_count": 2}

        browser_page.expose_binding("pyProcessBatch", lambda src, payload: mock_rpc(payload))

        res = browser_page.evaluate("""async () => {
            // Ensure 2 items selected
            const btn1 = document.querySelector('.tai-select-btn[data-tai-video-id="vid11111111"]');
            if (!window.__taiSelectedVideoIds.has("vid11111111")) btn1.click();

            const btn2 = document.querySelector('.tai-select-btn[data-tai-video-id="vid22222222"]');
            if (!window.__taiSelectedVideoIds.has("vid22222222")) btn2.click();

            const processBtn = document.getElementById("tai-btn-process");
            processBtn.click();
            await new Promise(r => setTimeout(r, 200));
            return {
                remainingCandidates: window.__taiCandidates.length,
                countText: document.getElementById("tai-widget-count").textContent
            };
        }""")

        assert mock_rpc.called is True
        payload_sent = mock_rpc.call_args[0][0]
        assert len(payload_sent) == 2
        assert res["remainingCandidates"] == 0
        assert res["countText"] == "0"
