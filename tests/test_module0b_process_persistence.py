"""
test_module0b_process_persistence.py
=====================================
Unit & Integration test suite for Module 0B process-restart selection persistence:
1. process succeeds → selections are cleared
2. process raises exception → selections remain
3. process returns failure → selections remain
4. partial batch failure → selections remain
5. persisted JSON remains unchanged after failure
6. successful batch clears persisted JSON
7. restart after failed processing restores the selections
8. explicit CLEAR ALL still works
9. explicit DESELECT still works
10. navigation/F5/restart behavior remains unchanged
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.models import CandidateVideo, CreatorContact
from modules.module_0.prospect_0b.intake_bridge import (
    Module0BIntakeBridge,
    reset_active_module0b_bridge,
    get_active_module0b_bridge,
)


def _cand(vid_id: str) -> dict:
    return {
        "video_id": vid_id,
        "video_url": f"https://www.youtube.com/watch?v={vid_id}",
        "title": f"Title {vid_id}",
        "channel_id": f"ch_{vid_id}",
        "channel_name": f"Creator {vid_id}",
        "channel_url": f"https://www.youtube.com/@creator_{vid_id}",
        "published_at": "2026-01-01T00:00:00Z",
        "thumbnail_url": f"https://img.youtube.com/vi/{vid_id}/maxresdefault.jpg",
    }


@pytest.fixture
def temp_state_path(tmp_path) -> Path:
    return tmp_path / "module_0b_selections_test.json"


@pytest.fixture
def mock_dedup():
    mock = MagicMock()
    mock.is_duplicate.return_value = MagicMock(is_duplicate=False)
    return mock


def test_select_persists_checkpoint(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)

    res = bridge.handle_select_candidate(_cand("Vid_A"))
    assert res["status"] == "success"
    assert temp_state_path.exists()

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 1
    assert data["version"] == 1
    assert len(data["selected_candidates"]) == 1
    assert data["selected_candidates"][0]["video_id"] == "Vid_A"


def test_restart_restores_selection(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge1 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge1.handle_select_candidate(_cand("Vid_A"))
    bridge1.handle_select_candidate(_cand("Vid_B"))
    assert len(bridge1.selected_candidates) == 2

    # Simulate complete process termination & fresh bridge launch
    reset_active_module0b_bridge()
    bridge2 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)

    assert id(bridge2) != id(bridge1)
    assert len(bridge2.selected_candidates) == 2
    assert [c.video_id for c in bridge2.selected_candidates] == ["Vid_A", "Vid_B"]


def test_restart_restores_selection_version(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge1 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge1.handle_select_candidate(_cand("Vid_1"))
    bridge1.handle_select_candidate(_cand("Vid_2"))
    bridge1.handle_select_candidate(_cand("Vid_3"))
    v1 = bridge1.selection_version

    reset_active_module0b_bridge()
    bridge2 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    assert bridge2.selection_version == v1


def test_multiple_selects_persist(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)

    v_ids = ["V1", "V2", "V3", "V4", "V5", "V6"]
    for vid in v_ids:
        bridge.handle_select_candidate(_cand(vid))

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 6
    assert data["version"] == 6
    assert [c["video_id"] for c in data["selected_candidates"]] == v_ids


def test_deselect_persists(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))
    bridge.handle_select_candidate(_cand("V2"))

    bridge.handle_deselect_candidate({"video_id": "V1"})

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 1
    assert data["version"] == 3
    assert [c["video_id"] for c in data["selected_candidates"]] == ["V2"]


def test_clear_all_clears_checkpoint(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))
    bridge.handle_select_candidate(_cand("V2"))

    bridge.clear_selected_candidates()

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 0
    assert len(data["selected_candidates"]) == 0

    reset_active_module0b_bridge()
    bridge2 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    assert len(bridge2.selected_candidates) == 0


def test_duplicate_selection_does_not_duplicate(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))
    res = bridge.handle_select_candidate(_cand("V1"))

    assert res["authoritative_selected_count"] == 1
    assert len(bridge.selected_candidates) == 1

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 1


def test_navigation_does_not_clear_checkpoint(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))

    payload = bridge.get_state_payload()
    assert payload["authoritative_selected_count"] == 1

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 1


def test_url_paste_does_not_clear_checkpoint(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))

    # Simulate URL paste query
    candidates = bridge.get_selected_candidates_payload()
    assert len(candidates) == 1

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 1


def test_reload_does_not_clear_checkpoint(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))

    # Simulate F5 reload re-querying bridge state
    state = bridge.get_state_payload()
    assert state["authoritative_selected_count"] == 1
    assert temp_state_path.exists()


def test_crash_preserves_checkpoint(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge1 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge1.handle_select_candidate(_cand("V1"))
    bridge1.handle_select_candidate(_cand("V2"))

    # Simulated crash: bridge object deleted without calling teardown/clear
    del bridge1
    reset_active_module0b_bridge()

    # Restart
    bridge2 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    assert len(bridge2.selected_candidates) == 2


def test_corrupt_checkpoint_recovery(temp_state_path, mock_dedup):
    temp_state_path.parent.mkdir(parents=True, exist_ok=True)
    temp_state_path.write_text("CORRUPTED_JSON_ANY_GARBAGE{{{{", encoding="utf-8")

    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)

    assert len(bridge.selected_candidates) == 0
    assert bridge.selection_version == 0

    # Verify backup corrupted file was created
    corrupt_backups = list(temp_state_path.parent.glob("*.corrupted_*.json"))
    assert len(corrupt_backups) >= 1


def test_atomic_checkpoint_write(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=True, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))

    # No leftover .tmp files
    tmp_files = list(temp_state_path.parent.glob(".store_tmp_*.json"))
    assert len(tmp_files) == 0


def test_process_succeeds_clears_selections(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))
    bridge.handle_select_candidate(_cand("V2"))

    # Mock email finder to return valid email with CreatorContact model
    bridge.email_finder = MagicMock()
    mock_contact = CreatorContact(
        email="contact@mrbeast.com",
        confidence_score=0.95,
        discovery_source="YOUTUBE_ABOUT",
        discovery_status="FOUND",
    )
    bridge.email_finder.find_public_email.return_value = mock_contact

    res = bridge.process_selected_batch()
    assert res["status"] == "success"
    assert len(bridge.selected_candidates) == 0

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 0


def test_process_raises_exception_selections_remain(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=True)
    bridge.handle_select_candidate(_cand("V1"))

    # Mock email finder to return valid email
    bridge.email_finder = MagicMock()
    mock_contact = MagicMock()
    mock_contact.email = "creator@example.com"
    bridge.email_finder.find_public_email.return_value = mock_contact

    # Patch run_pipeline to raise an exception
    with patch("modules.module_0.prospect_0b.intake_bridge.run_pipeline", side_effect=RuntimeError("Pipeline crash")):
        bridge.process_selected_batch()

    assert len(bridge.selected_candidates) == 1
    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 1


def test_process_returns_failure_selections_remain(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=True)
    bridge.handle_select_candidate(_cand("V1"))

    bridge.email_finder = MagicMock()
    mock_contact = MagicMock()
    mock_contact.email = "creator@example.com"
    bridge.email_finder.find_public_email.return_value = mock_contact

    mock_summary = MagicMock()
    mock_res = MagicMock()
    mock_res.is_success = False
    mock_res.failed_stage = "GEMINI_GEN"
    mock_res.error_message = "Generation failed"
    mock_summary.results = [mock_res]

    with patch("modules.module_0.prospect_0b.intake_bridge.run_pipeline", return_value=mock_summary):
        bridge.process_selected_batch()

    assert len(bridge.selected_candidates) == 1
    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 1


def test_partial_batch_failure_selections_remain(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=True)
    bridge.handle_select_candidate(_cand("V1"))
    bridge.handle_select_candidate(_cand("V2"))

    bridge.email_finder = MagicMock()
    mock_contact = MagicMock()
    mock_contact.email = "creator@example.com"
    bridge.email_finder.find_public_email.return_value = mock_contact

    mock_summary_success = MagicMock(results=[MagicMock(is_success=True, email_draft_result=None)])
    mock_summary_fail = MagicMock(results=[MagicMock(is_success=False, failed_stage="STAGE_X", error_message="Failed")])

    with patch("modules.module_0.prospect_0b.intake_bridge.run_pipeline", side_effect=[mock_summary_success, mock_summary_fail]):
        bridge.process_selected_batch()

    assert len(bridge.selected_candidates) == 2
    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 2


def test_persisted_json_remains_unchanged_after_failure(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=True)
    bridge.handle_select_candidate(_cand("V1"))

    initial_json = temp_state_path.read_text(encoding="utf-8")

    bridge.email_finder = MagicMock()
    bridge.email_finder.find_public_email.side_effect = RuntimeError("Technical error")

    bridge.process_selected_batch()

    after_json = temp_state_path.read_text(encoding="utf-8")
    assert initial_json == after_json


def test_successful_batch_clears_persisted_json(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=False)
    bridge.handle_select_candidate(_cand("V1"))

    bridge.email_finder = MagicMock()
    mock_contact = CreatorContact(
        email="contact@mrbeast.com",
        confidence_score=0.95,
        discovery_source="YOUTUBE_ABOUT",
        discovery_status="FOUND",
    )
    bridge.email_finder.find_public_email.return_value = mock_contact

    bridge.process_selected_batch()

    data = json.loads(temp_state_path.read_text(encoding="utf-8"))
    assert data["selected_count"] == 0
    assert len(data["selected_candidates"]) == 0


def test_restart_after_failed_processing_restores_selections(temp_state_path, mock_dedup):
    reset_active_module0b_bridge()
    bridge1 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=True)
    bridge1.handle_select_candidate(_cand("V1"))
    bridge1.handle_select_candidate(_cand("V2"))

    bridge1.email_finder = MagicMock()
    bridge1.email_finder.find_public_email.side_effect = RuntimeError("Failure")
    bridge1.process_selected_batch()

    # Process restart
    reset_active_module0b_bridge()
    bridge2 = Module0BIntakeBridge(dedup_engine=mock_dedup, state_path=temp_state_path, dry_run=False, run_downstream=True)
    assert len(bridge2.selected_candidates) == 2
    assert [c.video_id for c in bridge2.selected_candidates] == ["V1", "V2"]
