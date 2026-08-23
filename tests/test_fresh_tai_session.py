"""
test_fresh_tai_session.py
=========================
Comprehensive test suite verifying fresh TAI session start lifecycle & same-session persistence:
1. Existing creators.csv with old rows resets to header-only on new TAI session.
2. Existing module_0b_selections.json resets to selected_count == 0.
3. Existing email_research_queue.json resets and does not carry old creators.
4. SELECT A immediately writes A to creators.csv.
5. SELECT A + B + C writes exactly A, B, C to creators.csv.
6. Refresh / overlay reinjection preserves selections in active session.
7. SPA navigation / bridge state check preserves selections in active session.
8. Closing TAI and starting new TAI resets previous selections.
9. Emails from previous session do not leak into new TAI session.
10. PROCESS SELECTED hands off ONLY current session selections to Email Research Queue.
11. Running standalone email-research command does NOT wipe creators.csv.
12. Module 0B immediate SELECT/DESELECT behavior remains intact.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest
import pandas as pd

from modules.csv_reader import add_creator_by_video_url
from modules.email_research_queue.queue_manager import EmailResearchQueueManager
from modules.email_research_queue.service import EmailResearchQueueService
from modules.module_0.prospect_0b.intake_bridge import (
    Module0BIntakeBridge,
    reset_active_module0b_bridge,
    reset_tai_session_state,
)


def test_01_existing_creators_csv_resets_on_new_tai_session(tmp_path):
    """TEST 1: Existing creators.csv with 10 old rows -> start new TAI session -> creators.csv contains ONLY header."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    # Populate 10 old rows
    rows = [{"email": f"old{i}@domain.com", "video_url": f"https://www.youtube.com/watch?v=oldvid{i:02d}"} for i in range(10)]
    df = pd.DataFrame(rows)
    df.to_csv(csv_p, index=False)

    assert len(pd.read_csv(csv_p)) == 10

    # Trigger fresh session reset
    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    # Verify reset to header-only
    res_df = pd.read_csv(csv_p)
    assert len(res_df) == 0
    assert list(res_df.columns) == ["email", "video_url"]


def test_02_existing_module_0b_selections_json_resets_to_zero(tmp_path):
    """TEST 2: Existing module_0b_selections.json with old selections -> start new TAI -> selected_count == 0."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    state_payload = {
        "version": 5,
        "selected_count": 2,
        "selected_candidates": [
            {"video_id": "vid01", "video_url": "https://www.youtube.com/watch?v=vid01"},
            {"video_id": "vid02", "video_url": "https://www.youtube.com/watch?v=vid02"},
        ],
    }
    state_p.write_text(json.dumps(state_payload), encoding="utf-8")

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    restored_state = json.loads(state_p.read_text(encoding="utf-8"))
    assert restored_state["selected_count"] == 0
    assert restored_state["selected_candidates"] == []


def test_03_existing_email_research_queue_json_resets(tmp_path):
    """TEST 3: Existing email_research_queue.json with old items -> start new TAI -> queue does not contain old creators."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    queue_payload = {
        "version": 1,
        "queue": [
            {"video_id": "old01", "status": "COMPLETED", "email": "old@domain.com"},
            {"video_id": "old02", "status": "REJECTED"},
        ],
    }
    queue_p.write_text(json.dumps(queue_payload), encoding="utf-8")

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    restored_queue = json.loads(queue_p.read_text(encoding="utf-8"))
    assert len(restored_queue["queue"]) == 0


def test_04_select_a_writes_immediately_to_creators_csv(tmp_path):
    """TEST 4: Start new TAI -> SELECT A -> A immediately appears in creators.csv."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    bridge = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)
    bridge.handle_select_candidate({
        "video_id": "vid_A_001",
        "video_url": "https://www.youtube.com/watch?v=vid_A_001",
        "title": "Video A",
    })

    df = pd.read_csv(csv_p)
    assert len(df) == 1
    assert "vid_A_001" in df["video_url"].iloc[0]


def test_05_select_a_b_c_writes_exactly_all_three(tmp_path):
    """TEST 5: SELECT A + B + C -> creators.csv contains exactly A/B/C."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    bridge = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)
    for vid in ["vid_A_001", "vid_B_002", "vid_C_003"]:
        bridge.handle_select_candidate({
            "video_id": vid,
            "video_url": f"https://www.youtube.com/watch?v={vid}",
        })

    df = pd.read_csv(csv_p)
    assert len(df) == 3
    urls = list(df["video_url"])
    assert any("vid_A_001" in u for u in urls)
    assert any("vid_B_002" in u for u in urls)
    assert any("vid_C_003" in u for u in urls)


def test_06_same_session_youtube_refresh_preserves_selections(tmp_path):
    """TEST 6: SELECT A -> refresh YouTube / reload overlay -> A remains selected in active session."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    bridge = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)
    bridge.handle_select_candidate({
        "video_id": "vid_ref_01",
        "video_url": "https://www.youtube.com/watch?v=vid_ref_01",
    })

    # Simulate page refresh / overlay re-querying bridge state during active session
    st = bridge.get_state_payload()
    assert st["authoritative_selected_count"] == 1
    assert st["selected_candidates"][0]["video_id"] == "vid_ref_01"

    # Verify creators.csv still contains vid_ref_01
    df = pd.read_csv(csv_p)
    assert len(df) == 1
    assert "vid_ref_01" in df["video_url"].iloc[0]


def test_07_same_session_spa_navigation_preserves_selections(tmp_path):
    """TEST 7: SELECT A -> SPA navigation -> A remains selected in active session."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    bridge = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)
    bridge.handle_select_candidate({
        "video_id": "vid_spa_01",
        "video_url": "https://www.youtube.com/watch?v=vid_spa_01",
    })

    # Simulate SPA navigation re-binding bridge instance with same state_path
    reset_active_module0b_bridge()
    restored_bridge = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)
    st = restored_bridge.get_state_payload()
    assert st["authoritative_selected_count"] == 1
    assert st["selected_candidates"][0]["video_id"] == "vid_spa_01"


def test_08_close_tai_and_start_again_resets_previous_selections(tmp_path):
    """TEST 8: Close TAI -> start TAI again -> previous A is gone."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    # Session 1: User selects candidate A
    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)
    bridge1 = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)
    bridge1.handle_select_candidate({
        "video_id": "vid_sess1_01",
        "video_url": "https://www.youtube.com/watch?v=vid_sess1_01",
    })

    assert len(pd.read_csv(csv_p)) == 1

    # Session 2: TAI process starts fresh next day
    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)
    bridge2 = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)

    # Candidate A from Session 1 is gone!
    assert len(pd.read_csv(csv_p)) == 0
    assert bridge2.get_state_payload()["authoritative_selected_count"] == 0


def test_09_previous_session_emails_do_not_leak(tmp_path):
    """TEST 9: Previous session had emails -> start new TAI -> no previous email remains."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    # Session 1 had completed emails
    rows = [{"email": "old_user@domain.com", "video_url": "https://www.youtube.com/watch?v=oldvid99"}]
    pd.DataFrame(rows).to_csv(csv_p, index=False)

    # Start fresh session
    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    df = pd.read_csv(csv_p)
    assert len(df) == 0
    assert "old_user@domain.com" not in df.to_string()


def test_10_process_selected_hands_off_only_current_session_candidates(tmp_path):
    """TEST 10: Current session selects A/B -> PROCESS SELECTED -> Email Research Queue contains exactly A/B."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"
    queue_p = tmp_path / "email_research_queue.json"

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=queue_p)

    bridge = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)
    bridge.handle_select_candidate({"video_id": "FjqSuaSJJbI", "video_url": "https://www.youtube.com/watch?v=FjqSuaSJJbI"})
    bridge.handle_select_candidate({"video_id": "xvT1jH8B9AM", "video_url": "https://www.youtube.com/watch?v=xvT1jH8B9AM"})

    qm = EmailResearchQueueManager(queue_path=queue_p, csv_path=csv_p)
    summary = qm.reconcile_with_csv()

    assert summary.total == 2
    vids = [item.video_id for item in qm.items]
    assert "FjqSuaSJJbI" in vids
    assert "xvT1jH8B9AM" in vids


def test_11_standalone_email_research_command_does_not_wipe_csv(tmp_path):
    """TEST 11: Running `tai email-research` does NOT unexpectedly wipe creators.csv."""
    csv_p = tmp_path / "creators.csv"
    queue_p = tmp_path / "email_research_queue.json"

    # Pre-populate creators.csv with 2 candidates
    add_creator_by_video_url(csv_p, "https://www.youtube.com/watch?v=keep_vid_01")
    add_creator_by_video_url(csv_p, "https://www.youtube.com/watch?v=keep_vid_02")

    assert len(pd.read_csv(csv_p)) == 2

    # Launch Email Research Queue service directly (simulating `tai email-research`)
    service = EmailResearchQueueService(csv_path=csv_p, queue_path=queue_p, headless=True)
    summary = service.initialize_queue()

    # Verify creators.csv was NOT wiped!
    assert len(pd.read_csv(csv_p)) == 2
    assert summary.total == 2

    if service.browser_launcher:
        service.browser_launcher.close_browser()


def test_12_module0b_immediate_select_deselect_behavior(tmp_path):
    """TEST 12: Existing Module 0B immediate SELECT/DESELECT behavior continues to pass."""
    csv_p = tmp_path / "creators.csv"
    state_p = tmp_path / "module_0b_selections.json"

    reset_tai_session_state(csv_path=csv_p, state_path=state_p, queue_path=tmp_path / "queue.json")

    bridge = Module0BIntakeBridge(csv_path=csv_p, state_path=state_p)

    # SELECT vid_1
    res1 = bridge.handle_select_candidate({"video_id": "vid_1_select", "video_url": "https://www.youtube.com/watch?v=vid_1_select"})
    assert res1["authoritative_selected_count"] == 1
    assert len(pd.read_csv(csv_p)) == 1

    # DESELECT vid_1
    res2 = bridge.handle_deselect_candidate({"video_id": "vid_1_select", "video_url": "https://www.youtube.com/watch?v=vid_1_select"})
    assert res2["authoritative_selected_count"] == 0
    assert len(pd.read_csv(csv_p)) == 0
