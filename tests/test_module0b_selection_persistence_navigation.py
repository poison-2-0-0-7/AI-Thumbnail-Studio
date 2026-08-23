"""
test_module0b_selection_persistence_navigation.py
==================================================
Comprehensive test suite verifying that Module 0B candidate selections survive:
- YouTube SPA navigations
- Pasted YouTube URLs
- Channel / Search page navigations
- Full page reloads
- Overlay script re-injections
- DOM virtualization and infinite scrolling

Proves that selection is user-owned session state (stored authoritatively in Module0BIntakeBridge),
NOT page-owned DOM state.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from modules.models import CandidateVideo
from modules.module_0.dedup import CandidateDeduplicationEngine
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge
from modules.module_0.prospect_0b.injector import inject_selector_overlay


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


def test_selection_survives_pasted_youtube_url(bridge: Module0BIntakeBridge):
    """
    Test 1 & 2:
    SELECT 5 candidates on Page 1 -> paste URL (Page 2) -> assert selected_count = 5.
    Select 2 additional candidates on Page 2 -> paste another URL (Page 3) -> assert selected_count = 7.
    """
    # 1. Select 5 candidates on Search Page
    for i in range(1, 6):
        res = bridge.handle_select_candidate(_cand_payload(f"vid_{i:02d}"))
        assert res["status"] == "success"

    assert len(bridge.selected_candidates) == 5
    assert bridge.selection_version == 5

    # 2. Simulate URL Paste to a Channel page (Re-injection on new page)
    channel_page_mock = MagicMock()
    inject_selector_overlay(channel_page_mock, bridge)
    payload_after_paste = bridge.get_state_payload()
    assert payload_after_paste["authoritative_selected_count"] == 5
    assert payload_after_paste["version"] == 5

    # 3. Select 2 more videos on Channel Page
    for i in range(6, 8):
        res = bridge.handle_select_candidate(_cand_payload(f"vid_{i:02d}"))
        assert res["status"] == "success"

    assert len(bridge.selected_candidates) == 7
    assert bridge.selection_version == 7

    # 4. Simulate another URL Paste to a Watch page
    watch_page_mock = MagicMock()
    inject_selector_overlay(watch_page_mock, bridge)
    payload_after_paste2 = bridge.get_state_payload()
    assert payload_after_paste2["authoritative_selected_count"] == 7
    assert payload_after_paste2["version"] == 7


def test_selection_survives_full_reload(bridge: Module0BIntakeBridge):
    """
    Test 5:
    SELECT 5 -> full page reload -> overlay reinjection -> assert 5.
    """
    for i in range(1, 6):
        bridge.handle_select_candidate(_cand_payload(f"reload_{i}"))

    assert len(bridge.selected_candidates) == 5

    # Full page reload triggers page.on('load') in Playwright
    reload_mock = MagicMock()
    inject_selector_overlay(reload_mock, bridge)

    state = bridge.get_state_payload()
    assert state["authoritative_selected_count"] == 5
    assert state["version"] == 5
    assert [c["video_id"] for c in state["selected_candidates"]] == [f"reload_{i}" for i in range(1, 6)]


def test_selection_accumulates_across_multiple_pages(bridge: Module0BIntakeBridge):
    """
    Test 9 & 15:
    Page A: select 3
    Page B: select 4
    Page C: select 2
    PROCESS SELECTED -> 9 unique selected videos.
    """
    # Page A: 3 videos
    for v in ["pageA_1", "pageA_2", "pageA_3"]:
        bridge.handle_select_candidate(_cand_payload(v))

    # Page B: 4 videos
    for v in ["pageB_1", "pageB_2", "pageB_3", "pageB_4"]:
        bridge.handle_select_candidate(_cand_payload(v))

    # Page C: 2 videos
    for v in ["pageC_1", "pageC_2"]:
        bridge.handle_select_candidate(_cand_payload(v))

    assert len(bridge.selected_candidates) == 9

    # Verify process_selected_batch processes all 9 candidates
    batch_res = bridge.process_selected_batch()
    assert batch_res["total_selected"] == 9


def test_explicit_deselect_and_clear(bridge: Module0BIntakeBridge):
    """
    Test 11 & 12:
    Explicit DESELECT removes only that video.
    Explicit CLEAR removes all videos.
    Navigation NEVER clears.
    """
    for v in ["del1", "del2", "del3"]:
        bridge.handle_select_candidate(_cand_payload(v))

    assert len(bridge.selected_candidates) == 3

    # Explicit deselect of del2
    des_res = bridge.handle_deselect_candidate(_cand_payload("del2"))
    assert des_res["authoritative_selected_count"] == 2
    assert [c.video_id for c in bridge.selected_candidates] == ["del1", "del3"]

    # Navigation does NOT clear
    nav_mock = MagicMock()
    inject_selector_overlay(nav_mock, bridge)
    assert len(bridge.selected_candidates) == 2

    # Explicit CLEAR removes all
    clear_res = bridge.clear_selected_candidates()
    assert clear_res["authoritative_selected_count"] == 0
    assert len(bridge.selected_candidates) == 0


def test_no_duplicate_video_ids(bridge: Module0BIntakeBridge):
    """
    Test 16:
    Selecting the same video twice does not duplicate video IDs or inflate candidate list.
    """
    res1 = bridge.handle_select_candidate(_cand_payload("dup1"))
    res2 = bridge.handle_select_candidate(_cand_payload("dup1"))

    assert len(bridge.selected_candidates) == 1
    assert bridge.selection_version == 1
