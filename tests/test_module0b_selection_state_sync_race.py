"""
test_module0b_selection_state_sync_race.py
============================================
Comprehensive regression test suite for Module 0B Selection-State Synchronization & Race Condition Fix.

Covers:
A. Python Authoritative State Tests (bridge fixtures, selection_version increments, get_state_payload)
B. JavaScript V8 Selection Engine Tests (direct Playwright V8 execution of selector_overlay.js:
   stale version rejection, version matching, version advancing, out-of-order RPC responses,
   rapid selection races, and explicit deselect stale response rejection).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from modules.models import CandidateVideo
from modules.module_0.dedup import CandidateDeduplicationEngine
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge
from modules.module_0.prospect_0b.injector import get_overlay_js, inject_selector_overlay


@pytest.fixture
def bridge(tmp_path: Path) -> Module0BIntakeBridge:
    dedup = CandidateDeduplicationEngine(
        csv_path=tmp_path / "creators.csv",
        prospects_db_path=tmp_path / "prospects.json",
        rejected_db_path=tmp_path / "rejected_prospects.json",
    )
    return Module0BIntakeBridge(dedup_engine=dedup, csv_path=tmp_path / "creators.csv", dry_run=True)


def _cand_payload(vid: str) -> dict:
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


# ==============================================================================
# A. PYTHON AUTHORITATIVE STATE TESTS
# ==============================================================================
class TestPythonAuthoritativeState:
    """Unit tests for Module0BIntakeBridge selection memory & monotonic version increments."""

    def test_initial_state_is_empty_version_0(self, bridge: Module0BIntakeBridge):
        state = bridge.get_state_payload()
        assert state["version"] == 0
        assert state["authoritative_selected_count"] == 0
        assert state["selected_candidates"] == []

    def test_select_single_candidate_advances_version(self, bridge: Module0BIntakeBridge):
        res = bridge.handle_select_candidate(_cand_payload("v1"))
        assert res["status"] == "success"
        assert res["version"] == 1
        assert res["authoritative_selected_count"] == 1
        assert len(bridge.selected_candidates) == 1

        state = bridge.get_state_payload()
        assert state["version"] == 1
        assert state["authoritative_selected_count"] == 1

    def test_select_5_candidates_advances_version_monotonically(self, bridge: Module0BIntakeBridge):
        for i in range(1, 6):
            res = bridge.handle_select_candidate(_cand_payload(f"vid_{i}"))
            assert res["version"] == i
            assert res["authoritative_selected_count"] == i

        assert len(bridge.selected_candidates) == 5
        assert bridge.selection_version == 5

    def test_duplicate_select_does_not_advance_version(self, bridge: Module0BIntakeBridge):
        r1 = bridge.handle_select_candidate(_cand_payload("v1"))
        assert r1["version"] == 1
        assert r1["authoritative_selected_count"] == 1

        # Re-select same video ID
        r2 = bridge.handle_select_candidate(_cand_payload("v1"))
        assert r2["version"] == 1
        assert r2["authoritative_selected_count"] == 1
        assert len(bridge.selected_candidates) == 1

    def test_deselect_candidate_advances_version(self, bridge: Module0BIntakeBridge):
        bridge.handle_select_candidate(_cand_payload("v1"))
        bridge.handle_select_candidate(_cand_payload("v2"))
        assert bridge.selection_version == 2

        des_res = bridge.handle_deselect_candidate(_cand_payload("v1"))
        assert des_res["status"] == "success"
        assert des_res["version"] == 3
        assert des_res["authoritative_selected_count"] == 1
        assert [c.video_id for c in bridge.selected_candidates] == ["v2"]

    def test_clear_all_candidates_advances_version(self, bridge: Module0BIntakeBridge):
        for i in range(1, 4):
            bridge.handle_select_candidate(_cand_payload(f"v{i}"))
        assert bridge.selection_version == 3

        clr_res = bridge.clear_selected_candidates()
        assert clr_res["status"] == "success"
        assert clr_res["version"] == 4
        assert clr_res["authoritative_selected_count"] == 0
        assert len(bridge.selected_candidates) == 0


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
class TestJavaScriptSelectionStateEngine:
    """Direct V8 JavaScript execution tests for selector_overlay.js state versioning."""

    @pytest.fixture
    async def js_page(self):
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.evaluate(get_overlay_js())
            yield page
            await browser.close()

    async def test_js_stale_payload_discarded(self, js_page):
        """Verify JavaScript syncFromPayloads discards stale payload (version 1 < local version 5)."""
        cands_5 = [_cand_payload(v) for v in ["A", "B", "C", "D", "E"]]
        await js_page.evaluate("""(cands) => {
            window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'TEST_INIT');
        }""", cands_5)

        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5
        assert await js_page.evaluate("window.__taiSelectedVideoIds.size") == 5

        # Execute syncFromPayloads with stale version 1 payload
        stale_payload = {
            "version": 1,
            "selected_candidates": [_cand_payload("A")],
        }
        await js_page.evaluate("(payload) => window.__taiSyncFromPayloads(payload, 'TEST_STALE')", stale_payload)

        # PROVE THAT STALE PAYLOAD WAS REJECTED AND STATE WAS NOT CLEARED OR OVERWRITTEN!
        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5
        assert await js_page.evaluate("window.__taiSelectedVideoIds.size") == 5
        js_vids = await js_page.evaluate("Array.from(window.__taiSelectedVideoIds)")
        assert js_vids == ["A", "B", "C", "D", "E"]

    async def test_js_equal_version_accepted(self, js_page):
        """Verify JavaScript syncFromPayloads accepts matching version payload (version 5 == local version 5)."""
        cands_5 = [_cand_payload(v) for v in ["A", "B", "C", "D", "E"]]
        await js_page.evaluate("""(cands) => {
            window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'TEST_INIT');
        }""", cands_5)

        await js_page.evaluate("""(cands) => {
            window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'TEST_EQUAL');
        }""", cands_5)

        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

    async def test_js_newer_version_accepted(self, js_page):
        """Verify JavaScript syncFromPayloads accepts newer version payload (version 6 > local version 5)."""
        cands_5 = [_cand_payload(v) for v in ["A", "B", "C", "D", "E"]]
        await js_page.evaluate("""(cands) => {
            window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'TEST_INIT');
        }""", cands_5)

        cands_6 = [_cand_payload(v) for v in ["A", "B", "C", "D", "E", "F"]]
        await js_page.evaluate("""(cands) => {
            window.__taiSyncFromPayloads({ version: 6, selected_candidates: cands }, 'TEST_ADVANCE');
        }""", cands_6)

        assert await js_page.evaluate("window.__taiSelectionVersion") == 6
        assert await js_page.evaluate("window.__taiCandidates.length") == 6
        assert await js_page.evaluate("Array.from(window.__taiSelectedVideoIds)") == ["A", "B", "C", "D", "E", "F"]

    async def test_js_rapid_select_with_stale_and_latest_response(self, js_page):
        """Verify rapid selection A->B->C->D->E produces version 5 and rejects stale version 1 response."""
        await js_page.evaluate("(cand) => window.__taiSyncFromPayloads({ version: 1, selected_candidates: [cand] }, 'INIT')", _cand_payload("A"))
        assert await js_page.evaluate("window.__taiSelectionVersion") == 1

        for vid in ["B", "C", "D", "E"]:
            await js_page.evaluate("""(meta) => {
                window.__taiSelectionVersion += 1;
                window.__taiSelectedVideoIds.add(meta.video_id);
                window.__taiCandidates.push(meta);
            }""", _cand_payload(vid))

        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

        # Simulate stale Python response (version 1) arriving
        await js_page.evaluate("(stale) => window.__taiSyncFromPayloads(stale, 'STALE_RPC')", {
            "version": 1,
            "selected_candidates": [_cand_payload("A")],
        })

        # MUST NOT MUTATE STATE!
        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

        # Simulate latest Python response (version 5) arriving
        await js_page.evaluate("(latest) => window.__taiSyncFromPayloads(latest, 'LATEST_RPC')", {
            "version": 5,
            "selected_candidates": [_cand_payload(v) for v in ["A", "B", "C", "D", "E"]],
        })

        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5
        assert await js_page.evaluate("Array.from(window.__taiSelectedVideoIds)") == ["A", "B", "C", "D", "E"]

    async def test_js_out_of_order_rpc_responses(self, js_page):
        """Verify out-of-order RPC responses (1, 3, 2, 5, 4) in JS V8 produce correct final version 5 state."""
        cands_5 = [_cand_payload(v) for v in ["A", "B", "C", "D", "E"]]
        await js_page.evaluate("""(cands) => {
            window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'LOCAL_OPT');
        }""", cands_5)

        # Incoming out of order responses
        await js_page.evaluate("window.__taiSyncFromPayloads({ version: 1, selected_candidates: [] }, 'RPC_1')")
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

        await js_page.evaluate("window.__taiSyncFromPayloads({ version: 3, selected_candidates: [] }, 'RPC_3')")
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

        await js_page.evaluate("window.__taiSyncFromPayloads({ version: 2, selected_candidates: [] }, 'RPC_2')")
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

        await js_page.evaluate("(cands) => window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'RPC_5')", cands_5)
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

        await js_page.evaluate("window.__taiSyncFromPayloads({ version: 4, selected_candidates: [] }, 'RPC_4')")
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

    async def test_js_explicit_deselect_with_stale_response(self, js_page):
        """Verify explicit DESELECT advances version to 6 and discards stale version 5 response."""
        cands_5 = [_cand_payload(v) for v in ["A", "B", "C", "D", "E"]]
        await js_page.evaluate("(cands) => window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'INIT')", cands_5)

        # DESELECT C: local version becomes 6
        await js_page.evaluate("""() => {
            window.__taiSelectionVersion += 1;
            window.__taiSelectedVideoIds.delete('C');
            window.__taiCandidates = window.__taiCandidates.filter(c => c.video_id !== 'C');
        }""")

        assert await js_page.evaluate("window.__taiSelectionVersion") == 6
        assert await js_page.evaluate("window.__taiCandidates.length") == 4
        assert "C" not in await js_page.evaluate("Array.from(window.__taiSelectedVideoIds)")

        # Old version 5 response arrives containing C
        stale_v5 = {
            "version": 5,
            "selected_candidates": cands_5,
        }
        await js_page.evaluate("(stale) => window.__taiSyncFromPayloads(stale, 'STALE_V5')", stale_v5)

        # Old response MUST NOT restore C!
        assert await js_page.evaluate("window.__taiSelectionVersion") == 6
        assert await js_page.evaluate("window.__taiCandidates.length") == 4
        assert "C" not in await js_page.evaluate("Array.from(window.__taiSelectedVideoIds)")
        assert await js_page.evaluate("Array.from(window.__taiSelectedVideoIds)") == ["A", "B", "D", "E"]

    def test_rpc_get_selected_returns_versioned_payload(self, bridge: Module0BIntakeBridge):
        """TEST A: pyGetSelectedCandidates / get_state_payload returns versioned state payload."""
        bridge.handle_select_candidate(_cand_payload("cand1"))
        bridge.handle_select_candidate(_cand_payload("cand2"))
        state = bridge.get_state_payload()
        assert "version" in state
        assert state["version"] == bridge.selection_version == 2
        assert state["authoritative_selected_count"] == 2
        assert len(state["selected_candidates"]) == 2

    def test_navigation_sync_preserves_version(self, bridge: Module0BIntakeBridge):
        """TEST B: Re-hydration call retrieves active bridge state with current version."""
        bridge.handle_select_candidate(_cand_payload("nav1"))
        bridge.handle_select_candidate(_cand_payload("nav2"))
        mock_page = MagicMock()
        inject_selector_overlay(mock_page, bridge)
        mock_page.evaluate.assert_any_call(
            "(payload) => { if (typeof window.__taiSyncFromPayloads === 'function') { window.__taiSyncFromPayloads(payload, 'PYTHON_INJECTOR'); return true; } return false; }",
            bridge.get_state_payload(),
        )
        assert bridge.get_state_payload()["version"] == 2

    def test_reinjection_uses_active_bridge(self, bridge: Module0BIntakeBridge):
        """TEST C: Re-injection uses active bridge state, avoiding empty version 0 state."""
        bridge.handle_select_candidate(_cand_payload("active1"))
        mock_page = MagicMock()
        inject_selector_overlay(mock_page, bridge)
        payload = bridge.get_state_payload()
        assert payload["authoritative_selected_count"] == 1
        assert payload["version"] == 1

    async def test_stale_sync_still_discarded(self, js_page):
        """TEST D: Browser version 5 discards incoming stale version 3 payload."""
        cands_5 = [_cand_payload(v) for v in ["A", "B", "C", "D", "E"]]
        await js_page.evaluate("(cands) => window.__taiSyncFromPayloads({ version: 5, selected_candidates: cands }, 'INIT')", cands_5)
        stale_v3 = {"version": 3, "selected_candidates": [_cand_payload("X")]}
        await js_page.evaluate("(stale) => window.__taiSyncFromPayloads(stale, 'STALE_V3')", stale_v3)
        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

    async def test_out_of_order_responses_sequential(self, js_page):
        """TEST E: Out-of-order versions (1, 4, 2, 5, 3) resolve to version 5."""
        versions = [1, 4, 2, 5, 3]
        for v in versions:
            cands = [_cand_payload(f"cand_v{v}")] * v
            await js_page.evaluate("(payload) => window.__taiSyncFromPayloads(payload, 'OUT_OF_ORDER')", {"version": v, "selected_candidates": cands})
        assert await js_page.evaluate("window.__taiSelectionVersion") == 5
        assert await js_page.evaluate("window.__taiCandidates.length") == 5

    def test_selection_survives_navigation(self, bridge: Module0BIntakeBridge):
        """TEST F: Repeated navigation/re-injection preserves active candidate list."""
        for v in ["navA", "navB", "navC"]:
            bridge.handle_select_candidate(_cand_payload(v))
        for _ in range(5):
            mock_page = MagicMock()
            inject_selector_overlay(mock_page, bridge)
        assert len(bridge.selected_candidates) == 3
        assert [c.video_id for c in bridge.selected_candidates] == ["navA", "navB", "navC"]
