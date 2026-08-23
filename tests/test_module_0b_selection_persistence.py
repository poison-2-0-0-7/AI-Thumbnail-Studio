"""
test_module_0b_selection_persistence.py
=========================================
Comprehensive unit & Playwright integration test suite verifying Module 0B selection persistence across YouTube navigation:
TEST 1: Select 3 -> navigate -> assert 3 persistent selections.
TEST 2: Select 3 -> navigate -> select 2 -> assert 5 persistent selections.
TEST 3: Select 3 -> reinject overlay -> assert 3 persistent selections.
TEST 4: Select 3 -> DOM cards removed -> assert 3 persistent selections.
TEST 5: Select 3 -> infinite scroll / new cards -> assert 3 persistent selections.
TEST 6: Select 3 -> YouTube SPA navigation -> assert 3 persistent selections.
TEST 7: Select same video twice -> assert count unchanged.
TEST 8: Select 3 -> navigate -> deselect 1 explicitly -> assert 2 persistent selections.
TEST 9: Select videos on pages A/B/C -> navigate A/B/C repeatedly -> assert complete set remains.
TEST 10: Clear selection explicitly -> assert 0.
TEST 11: Rehydrate overlay after navigation -> verify previously selected visible video buttons are visually selected.
TEST 12: Verify process_selected_batch receives ALL persisted selections, not only selections from current page.
"""

import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import sync_playwright

from modules.module_0.prospect_0b.injector import get_overlay_css, get_overlay_js, inject_selector_overlay
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestModule0BSelectionPersistence:

    @pytest.fixture(scope="function")
    def bridge(self, tmp_path: Path):
        from modules.module_0.prospect_0b.intake_bridge import reset_active_module0b_bridge
        reset_active_module0b_bridge()
        b = Module0BIntakeBridge(
            run_downstream=False,
            dry_run=True,
            csv_path=tmp_path / "creators.csv",
            state_path=tmp_path / "selections.json",
        )
        b.dedup = MagicMock()
        b.dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        return b

    @pytest.fixture(scope="function")
    def browser_context(self, bridge):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})

            # Expose RPC bindings
            def _rpc_select(source, payload):
                return bridge.handle_select_candidate(payload)

            def _rpc_deselect(source, payload):
                return bridge.handle_deselect_candidate(payload)

            def _rpc_batch(source, candidates_payload=None):
                return bridge.process_selected_batch(candidates_payload)

            def _rpc_get_selected(source):
                return bridge.get_state_payload()

            def _rpc_clear(source):
                return bridge.clear_selected_candidates()

            ctx.expose_binding("pySelectCandidate", _rpc_select)
            ctx.expose_binding("pyDeselectCandidate", _rpc_deselect)
            ctx.expose_binding("pyProcessBatch", _rpc_batch)
            ctx.expose_binding("pyGetSelectedCandidates", _rpc_get_selected)
            ctx.expose_binding("pyClearSelections", _rpc_clear)

            yield ctx
            browser.close()

    def _create_mock_page(self, ctx, page_id="pageA", video_ids=None):
        vids = video_ids or [f"vidA{i}111111" for i in range(1, 4)]
        cards_html = ""
        for i, vid in enumerate(vids, start=1):
            cards_html += f"""
            <ytd-rich-item-renderer class="card" id="card-{page_id}-{i}">
                <a id="thumbnail" href="/watch?v={vid}">
                    <div class="thumb"></div>
                </a>
                <div id="video-title" class="title">Video {vid} Title</div>
                <div id="channel-name"><a>Creator {page_id}</a></div>
            </ytd-rich-item-renderer>
            """

        mock_html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{ margin: 0; padding: 0; background: #0f0f0f; color: #fff; font-family: sans-serif; }}
                #chips {{ display: flex; padding: 10px; background: #222; }}
                #contents {{ display: flex; flex-direction: column; gap: 40px; padding: 100px 20px; }}
                ytd-rich-item-renderer {{ display: block; width: 300px; height: 200px; background: #222; position: relative; border-radius: 8px; }}
                a#thumbnail {{ display: block; width: 300px; height: 160px; }}
                .thumb {{ width: 100%; height: 160px; background: #444; border-radius: 6px; display: block; }}
                .title {{ padding: 8px; font-size: 14px; font-weight: bold; }}
            </style>
        </head>
        <body>
            <div id="chips"></div>
            <div id="contents">
                {cards_html}
            </div>
        </body>
        </html>
        """
        page = ctx.new_page()
        page.set_content(mock_html)
        page.add_style_tag(content=get_overlay_css())
        page.evaluate("window.__taiOverlayScriptLoaded = false;")
        page.evaluate(get_overlay_js())
        return page

    def _click_button(self, page, video_id):
        page.evaluate(
            """async (vid) => {
                const btn = document.querySelector(`.tai-select-btn[data-tai-video-id="${vid}"]`);
                if (btn) {
                    btn.click();
                    await new Promise(r => setTimeout(r, 50));
                }
            }""",
            video_id,
        )
        time.sleep(0.05)

    def test_01_select_3_navigate_assert_3(self, browser_context, bridge):
        """TEST 1: Select 3 -> navigate -> assert 3 persistent selections."""
        page1 = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222", "vid33333333"])
        inject_selector_overlay(page1, bridge)

        self._click_button(page1, "vid11111111")
        self._click_button(page1, "vid22222222")
        self._click_button(page1, "vid33333333")

        assert len(bridge.selected_candidates) == 3

        page2 = self._create_mock_page(browser_context, "p2", ["vid44444444", "vid55555555"])
        inject_selector_overlay(page2, bridge)

        assert len(bridge.selected_candidates) == 3
        js_count = page2.evaluate("window.__taiCandidates ? window.__taiCandidates.length : 0")
        assert js_count == 3

    def test_02_select_3_navigate_select_2_assert_5(self, browser_context, bridge):
        """TEST 2: Select 3 -> navigate -> select 2 -> assert 5 persistent selections."""
        page1 = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222", "vid33333333"])
        inject_selector_overlay(page1, bridge)

        self._click_button(page1, "vid11111111")
        self._click_button(page1, "vid22222222")
        self._click_button(page1, "vid33333333")
        assert len(bridge.selected_candidates) == 3

        page2 = self._create_mock_page(browser_context, "p2", ["vid44444444", "vid55555555"])
        inject_selector_overlay(page2, bridge)

        self._click_button(page2, "vid44444444")
        self._click_button(page2, "vid55555555")

        assert len(bridge.selected_candidates) == 5
        js_count = page2.evaluate("window.__taiCandidates ? window.__taiCandidates.length : 0")
        assert js_count == 5

    def test_03_reinject_overlay_assert_3(self, browser_context, bridge):
        """TEST 3: Select 3 -> reinject overlay -> assert 3 persistent selections."""
        page = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222", "vid33333333"])
        inject_selector_overlay(page, bridge)

        self._click_button(page, "vid11111111")
        self._click_button(page, "vid22222222")
        self._click_button(page, "vid33333333")
        assert len(bridge.selected_candidates) == 3

        for _ in range(5):
            inject_selector_overlay(page, bridge)

        assert len(bridge.selected_candidates) == 3
        js_count = page.evaluate("window.__taiCandidates ? window.__taiCandidates.length : 0")
        assert js_count == 3

    def test_04_dom_cards_removed_assert_3(self, browser_context, bridge):
        """TEST 4: Select 3 -> DOM cards removed -> assert 3 persistent selections."""
        page = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222", "vid33333333"])
        inject_selector_overlay(page, bridge)

        self._click_button(page, "vid11111111")
        self._click_button(page, "vid22222222")
        self._click_button(page, "vid33333333")
        assert len(bridge.selected_candidates) == 3

        page.evaluate("document.getElementById('contents').innerHTML = '';")
        page.evaluate("window.__taiReconcileOverlays();")

        assert len(bridge.selected_candidates) == 3
        js_count = page.evaluate("window.__taiCandidates ? window.__taiCandidates.length : 0")
        assert js_count == 3

    def test_05_infinite_scroll_new_cards_assert_3(self, browser_context, bridge):
        """TEST 5: Select 3 -> infinite scroll / new cards -> assert 3 persistent selections."""
        page = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222", "vid33333333"])
        inject_selector_overlay(page, bridge)

        self._click_button(page, "vid11111111")
        self._click_button(page, "vid22222222")
        self._click_button(page, "vid33333333")
        assert len(bridge.selected_candidates) == 3

        page.evaluate("""() => {
            const contents = document.getElementById('contents');
            const newCard = document.createElement('ytd-rich-item-renderer');
            newCard.className = 'card';
            newCard.innerHTML = '<a id="thumbnail" href="/watch?v=vid99999999"><div class="thumb"></div></a><div id="video-title">Infinite Video</div>';
            contents.appendChild(newCard);
            window.__taiReconcileOverlays();
        }""")

        assert len(bridge.selected_candidates) == 3
        js_count = page.evaluate("window.__taiCandidates ? window.__taiCandidates.length : 0")
        assert js_count == 3

    def test_06_youtube_spa_navigation_assert_3(self, browser_context, bridge):
        """TEST 6: Select 3 -> YouTube SPA navigation -> assert 3 persistent selections."""
        page = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222", "vid33333333"])
        inject_selector_overlay(page, bridge)

        self._click_button(page, "vid11111111")
        self._click_button(page, "vid22222222")
        self._click_button(page, "vid33333333")
        # Simulate SPA pushState and yt-navigate-finish event
        page.evaluate("""() => {
            try { history.pushState({}, 'Search Fitness', '#results?search_query=fitness'); } catch(e) {}
            window.dispatchEvent(new Event('yt-navigate-finish'));
        }""")
        time.sleep(0.4)

        assert len(bridge.selected_candidates) == 3

    def test_07_select_same_video_twice_assert_count_unchanged(self, browser_context, bridge):
        """TEST 7: Select same video twice -> assert count unchanged."""
        page = self._create_mock_page(browser_context, "p1", ["vid11111111"])
        inject_selector_overlay(page, bridge)

        bridge.handle_select_candidate({"video_id": "vid11111111", "title": "Vid 1"})
        bridge.handle_select_candidate({"video_id": "vid11111111", "title": "Vid 1 Duplicate"})

        assert len(bridge.selected_candidates) == 1

    def test_08_select_3_navigate_deselect_1_assert_2(self, browser_context, bridge):
        """TEST 8: Select 3 -> navigate -> deselect 1 explicitly -> assert 2 persistent selections."""
        page1 = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222", "vid33333333"])
        inject_selector_overlay(page1, bridge)

        self._click_button(page1, "vid11111111")
        self._click_button(page1, "vid22222222")
        self._click_button(page1, "vid33333333")
        assert len(bridge.selected_candidates) == 3

        page2 = self._create_mock_page(browser_context, "p2", ["vid11111111", "vid44444444"])
        inject_selector_overlay(page2, bridge)

        self._click_button(page2, "vid11111111")

        assert len(bridge.selected_candidates) == 2
        remaining_ids = [c.video_id for c in bridge.selected_candidates]
        assert "vid11111111" not in remaining_ids
        assert "vid22222222" in remaining_ids
        assert "vid33333333" in remaining_ids

    def test_09_navigate_pages_abc_repeatedly_assert_complete_set(self, browser_context, bridge):
        """TEST 9: Select videos on pages A/B/C -> navigate A/B/C repeatedly -> assert complete set remains."""
        pageA = self._create_mock_page(browser_context, "pA", ["vidA1111111", "vidA2222222"])
        inject_selector_overlay(pageA, bridge)
        self._click_button(pageA, "vidA1111111")
        self._click_button(pageA, "vidA2222222")

        pageB = self._create_mock_page(browser_context, "pB", ["vidB1111111", "vidB2222222"])
        inject_selector_overlay(pageB, bridge)
        self._click_button(pageB, "vidB1111111")
        self._click_button(pageB, "vidB2222222")

        pageC = self._create_mock_page(browser_context, "pC", ["vidC1111111"])
        inject_selector_overlay(pageC, bridge)
        self._click_button(pageC, "vidC1111111")

        assert len(bridge.selected_candidates) == 5

        for p in (pageB, pageA, pageC, pageA):
            inject_selector_overlay(p, bridge)

        assert len(bridge.selected_candidates) == 5

    def test_10_clear_selection_explicitly_assert_0(self, browser_context, bridge):
        """TEST 10: Clear selection explicitly -> assert 0."""
        page = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222"])
        inject_selector_overlay(page, bridge)

        self._click_button(page, "vid11111111")
        self._click_button(page, "vid22222222")
        assert len(bridge.selected_candidates) == 2

        page.evaluate("""() => {
            const counterChip = document.getElementById('tai-selected-counter-chip');
            if (counterChip) counterChip.click();
            const clearBtn = document.getElementById('tai-btn-clear');
            if (clearBtn) clearBtn.click();
        }""")
        time.sleep(0.05)

        assert len(bridge.selected_candidates) == 0
        js_count = page.evaluate("window.__taiCandidates ? window.__taiCandidates.length : 0")
        assert js_count == 0

    def test_11_rehydrate_overlay_after_navigation_button_visually_selected(self, browser_context, bridge):
        """TEST 11: Rehydrate overlay after navigation -> verify previously selected visible video buttons are visually selected."""
        page1 = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222"])
        inject_selector_overlay(page1, bridge)

        self._click_button(page1, "vid11111111")
        assert len(bridge.selected_candidates) == 1

        page2 = self._create_mock_page(browser_context, "p2", ["vid11111111", "vid33333333"])
        inject_selector_overlay(page2, bridge)

        btn_info = page2.evaluate("""() => {
            const btn = document.querySelector('.tai-select-btn[data-tai-video-id="vid11111111"]');
            return {
                text: btn ? btn.textContent.trim() : "",
                hasClass: btn ? btn.classList.contains("tai-selected") : false
            };
        }""")

        assert btn_info["text"] == "✓ SELECTED"
        assert btn_info["hasClass"] is True

    def test_12_process_batch_receives_all_persisted_selections(self, browser_context, bridge):
        """TEST 12: Verify process_selected_batch receives ALL persisted selections, not only selections from current page."""
        page1 = self._create_mock_page(browser_context, "p1", ["vid11111111", "vid22222222"])
        inject_selector_overlay(page1, bridge)
        self._click_button(page1, "vid11111111")

        page2 = self._create_mock_page(browser_context, "p2", ["vid33333333", "vid44444444"])
        inject_selector_overlay(page2, bridge)
        self._click_button(page2, "vid33333333")

        assert len(bridge.selected_candidates) == 2

        bridge.dedup = MagicMock()
        bridge.dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        bridge.email_finder = MagicMock()
        bridge.email_finder.find_public_email.return_value = MagicMock(email="test@example.com")
        bridge.csv_exporter = MagicMock()
        bridge.csv_exporter.export_prospect.return_value = MagicMock(is_duplicate=False, is_success=True)

        res = bridge.process_selected_batch()

        assert res["total_selected"] == 2
        assert res["status"] == "success"

    def test_13_select_immediately_writes_to_csv(self, tmp_path):
        """TEST 13: SELECT A -> creators.csv immediately updated with A and count = 1."""
        csv_p = tmp_path / "creators.csv"
        state_p = tmp_path / "selections.json"
        bridge = Module0BIntakeBridge(run_downstream=False, dry_run=True, csv_path=csv_p, state_path=state_p)

        bridge.handle_select_candidate({"video_id": "vidAAAAA111", "video_url": "https://www.youtube.com/watch?v=vidAAAAA111"})

        assert len(bridge.selected_candidates) == 1
        assert csv_p.exists()
        csv_content = csv_p.read_text(encoding="utf-8")
        assert "vidAAAAA111" in csv_content

    def test_14_deselect_immediately_removes_from_csv(self, tmp_path):
        """TEST 14: SELECT A, SELECT B, DESELECT A -> creators.csv immediately contains B only."""
        csv_p = tmp_path / "creators.csv"
        state_p = tmp_path / "selections.json"
        bridge = Module0BIntakeBridge(run_downstream=False, dry_run=True, csv_path=csv_p, state_path=state_p)

        bridge.handle_select_candidate({"video_id": "vidAAAAA111", "video_url": "https://www.youtube.com/watch?v=vidAAAAA111"})
        bridge.handle_select_candidate({"video_id": "vidBBBBB222", "video_url": "https://www.youtube.com/watch?v=vidBBBBB222"})

        assert len(bridge.selected_candidates) == 2
        csv_content = csv_p.read_text(encoding="utf-8")
        assert "vidAAAAA111" in csv_content
        assert "vidBBBBB222" in csv_content

        bridge.handle_deselect_candidate({"video_id": "vidAAAAA111"})

        assert len(bridge.selected_candidates) == 1
        csv_content_after = csv_p.read_text(encoding="utf-8")
        assert "vidAAAAA111" not in csv_content_after
        assert "vidBBBBB222" in csv_content_after

    def test_15_duplicate_select_does_not_duplicate_csv(self, tmp_path):
        """TEST 15: SELECT A twice -> creators.csv contains A only once and count = 1."""
        csv_p = tmp_path / "creators.csv"
        state_p = tmp_path / "selections.json"
        bridge = Module0BIntakeBridge(run_downstream=False, dry_run=True, csv_path=csv_p, state_path=state_p)

        bridge.handle_select_candidate({"video_id": "vidAAAAA111", "video_url": "https://www.youtube.com/watch?v=vidAAAAA111"})
        bridge.handle_select_candidate({"video_id": "vidAAAAA111", "video_url": "https://www.youtube.com/watch?v=vidAAAAA111"})

        assert len(bridge.selected_candidates) == 1
        lines = [line for line in csv_p.read_text(encoding="utf-8").splitlines() if "vidAAAAA111" in line]
        assert len(lines) == 1

    def test_16_existing_csv_email_data_preserved_on_select(self, tmp_path):
        """TEST 16: Existing creator X with email in creators.csv -> SELECT Y -> X and email remain untouched."""
        csv_p = tmp_path / "creators.csv"
        state_p = tmp_path / "selections.json"
        csv_p.write_text("email,video_url\njohn@example.com,https://www.youtube.com/watch?v=vidEXIST111\n", encoding="utf-8")

        bridge = Module0BIntakeBridge(run_downstream=False, dry_run=True, csv_path=csv_p, state_path=state_p)

        bridge.handle_select_candidate({"video_id": "vidNEW22222", "video_url": "https://www.youtube.com/watch?v=vidNEW22222"})

        assert len(bridge.selected_candidates) == 1
        csv_content = csv_p.read_text(encoding="utf-8")
        assert "john@example.com" in csv_content
        assert "vidEXIST111" in csv_content
        assert "vidNEW22222" in csv_content

    def test_17_existing_csv_email_data_preserved_on_deselect(self, tmp_path):
        """TEST 17: Creator X with email in CSV, Y selected -> DESELECT Y -> X and email remain untouched."""
        csv_p = tmp_path / "creators.csv"
        state_p = tmp_path / "selections.json"
        csv_p.write_text("email,video_url\njohn@example.com,https://www.youtube.com/watch?v=vidEXIST111\n", encoding="utf-8")

        bridge = Module0BIntakeBridge(run_downstream=False, dry_run=True, csv_path=csv_p, state_path=state_p)

        bridge.handle_select_candidate({"video_id": "vidNEW22222", "video_url": "https://www.youtube.com/watch?v=vidNEW22222"})
        bridge.handle_deselect_candidate({"video_id": "vidNEW22222"})

        assert len(bridge.selected_candidates) == 0
        csv_content = csv_p.read_text(encoding="utf-8")
        assert "john@example.com" in csv_content
        assert "vidEXIST111" in csv_content
        assert "vidNEW22222" not in csv_content

    def test_18_external_url_persistence(self, browser_context, bridge):
        """TEST 18: SELECT A -> navigate to external URL (0 cards) -> count remains 1 and state preserved."""
        page = self._create_mock_page(browser_context, "p1", ["vidAAAAA111"])
        inject_selector_overlay(page, bridge)
        self._click_button(page, "vidAAAAA111")

        assert len(bridge.selected_candidates) == 1

        # External page with no YouTube cards
        external_html = "<html><body><h1>External Webpage</h1></body></html>"
        ext_page = browser_context.new_page()
        ext_page.set_content(external_html)
        ext_page.add_style_tag(content=get_overlay_css())
        ext_page.evaluate(get_overlay_js())

        inject_selector_overlay(ext_page, bridge)

        assert len(bridge.selected_candidates) == 1
        js_count = ext_page.evaluate("window.__taiCandidates ? window.__taiCandidates.length : 0")
        assert js_count == 1

    def test_19_bridge_reinitialization_preserves_state_and_csv(self, tmp_path):
        """TEST 19: SELECT A, B -> close bridge -> new bridge instance restores selections & CSV."""
        csv_p = tmp_path / "creators.csv"
        state_p = tmp_path / "selections.json"
        bridge1 = Module0BIntakeBridge(run_downstream=False, dry_run=True, csv_path=csv_p, state_path=state_p)
        bridge1.handle_select_candidate({"video_id": "vidAAAAA111", "video_url": "https://www.youtube.com/watch?v=vidAAAAA111"})
        bridge1.handle_select_candidate({"video_id": "vidBBBBB222", "video_url": "https://www.youtube.com/watch?v=vidBBBBB222"})

        assert len(bridge1.selected_candidates) == 2

        # Instantiate bridge2 with same paths
        from modules.module_0.prospect_0b.intake_bridge import reset_active_module0b_bridge
        reset_active_module0b_bridge()

        bridge2 = Module0BIntakeBridge(run_downstream=False, dry_run=True, csv_path=csv_p, state_path=state_p)
        assert len(bridge2.selected_candidates) == 2
        restored_ids = [c.video_id for c in bridge2.selected_candidates]
        assert "vidAAAAA111" in restored_ids
        assert "vidBBBBB222" in restored_ids

        csv_content = csv_p.read_text(encoding="utf-8")
        assert "vidAAAAA111" in csv_content
        assert "vidBBBBB222" in csv_content

