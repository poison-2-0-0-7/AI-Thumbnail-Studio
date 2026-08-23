"""
test_module0b_email_research_integration.py
=============================================
Integration tests verifying the handoff between Module 0B batch synchronization
and the Email Research Queue Controller:

1. Module 0B batch synchronization succeeds → Email Research Queue startup is invoked exactly once.
2. Zero selected candidates → Email Research Queue is not started.
3. CSV synchronization failure → Email Research Queue is not started.
4. Existing Email Research Queue startup remains functional.
5. Existing Module 0B immediate SELECT/Deselect CSV behavior remains unchanged.
6. Existing channel-home URL safety tests remain unchanged and pass.
7. No email discovery occurs during individual SELECT operations.
8. Email Research starts only after the batch/export completion.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.email_research_queue.service import launch_email_research_controller
from modules.email_research_queue.url_resolver import is_valid_channel_home_url, resolve_channel_home_url
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge, reset_active_module0b_bridge


@pytest.fixture(autouse=True)
def cleanup_bridge():
    reset_active_module0b_bridge()
    yield
    reset_active_module0b_bridge()


def test_01_module0b_batch_sync_succeeds_invokes_email_research(tmp_path: Path):
    """1. Module 0B batch synchronization succeeds → Email Research Queue startup is invoked exactly once."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

    with patch("modules.email_research_queue.launch_email_research_controller") as mock_launch:
        bridge = Module0BIntakeBridge(csv_path=csv_file, launch_email_research=True, dry_run=True)
        bridge.handle_select_candidate({
            "video_id": "v_batch_001",
            "video_url": "https://www.youtube.com/watch?v=v_batch_001",
            "channel_url": "https://www.youtube.com/@channel001",
            "channel_name": "Channel 001",
        })

        summary = bridge.process_selected_batch()

        assert summary["status"] == "success"
        assert summary["newly_exported"] == 1
        mock_launch.assert_called_once_with(csv_path=csv_file, headless=True)


def test_02_zero_selected_candidates_does_not_start_email_research(tmp_path: Path):
    """2. Zero selected candidates → Email Research Queue is not started."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

    with patch("modules.email_research_queue.launch_email_research_controller") as mock_launch:
        bridge = Module0BIntakeBridge(csv_path=csv_file, launch_email_research=True, dry_run=True)
        summary = bridge.process_selected_batch()

        assert summary["status"] == "empty"
        mock_launch.assert_not_called()


def test_03_csv_sync_failure_does_not_start_email_research(tmp_path: Path):
    """3. CSV synchronization failure → Email Research Queue is not started."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

    with patch("modules.email_research_queue.launch_email_research_controller") as mock_launch:
        with patch("modules.csv_reader.add_creator_by_video_url", side_effect=RuntimeError("CSV Disk Write Error")):
            bridge = Module0BIntakeBridge(csv_path=csv_file, launch_email_research=True, dry_run=True)
            bridge.handle_select_candidate({
                "video_id": "v_fail_001",
                "video_url": "https://www.youtube.com/watch?v=v_fail_001",
            })

            # Process batch encounters exception
            with pytest.raises(RuntimeError):
                bridge.process_selected_batch()

            mock_launch.assert_not_called()


def test_04_existing_email_research_queue_startup_remains_functional(tmp_path: Path):
    """4. Existing Email Research Queue startup remains functional."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\nhttps://www.youtube.com/@channeltest,https://www.youtube.com/watch?v=v_test,,PENDING\n", encoding="utf-8")

    with patch("modules.email_research_queue.controller_ui.EmailResearchControllerCLI.start") as mock_cli_start:
        launched = launch_email_research_controller(csv_path=csv_file, headless=True, no_gui=True)
        assert launched is True
        mock_cli_start.assert_called_once()


def test_05_immediate_select_deselect_csv_behavior_unchanged(tmp_path: Path):
    """5. Existing Module 0B immediate SELECT/Deselect CSV behavior remains unchanged."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

    bridge = Module0BIntakeBridge(csv_path=csv_file, launch_email_research=False, dry_run=True)
    payload = {
        "video_id": "v_imm_001",
        "video_url": "https://www.youtube.com/watch?v=v_imm_001",
    }

    # Immediate SELECT writes row
    bridge.handle_select_candidate(payload)
    assert "v_imm_001" in csv_file.read_text(encoding="utf-8")

    # Immediate DESELECT removes row
    bridge.handle_deselect_candidate(payload)
    assert "v_imm_001" not in csv_file.read_text(encoding="utf-8")


def test_06_channel_home_url_safety_guards_pass():
    """6. Existing channel-home URL safety tests remain unchanged and pass."""
    assert is_valid_channel_home_url("https://www.youtube.com/@somehandle") is True
    assert is_valid_channel_home_url("https://www.youtube.com/channel/UC1234567890123456789012") is True
    assert is_valid_channel_home_url("https://www.youtube.com/watch?v=12345678901") is False

    # Invalid channel home resolution should not return a watch URL
    res = resolve_channel_home_url({"video_url": "https://www.youtube.com/watch?v=invalid_id_999"})
    assert not is_valid_channel_home_url(res)
    assert "/watch" not in res


def test_07_no_email_discovery_during_individual_select(tmp_path: Path):
    """7. No email discovery occurs during individual SELECT operations."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

    with patch("modules.email_research_queue.launch_email_research_controller") as mock_launch:
        bridge = Module0BIntakeBridge(csv_path=csv_file, launch_email_research=True, dry_run=True)
        
        # Individual SELECT must NOT invoke email research queue launcher
        bridge.handle_select_candidate({
            "video_id": "v_select_only",
            "video_url": "https://www.youtube.com/watch?v=v_select_only",
        })

        mock_launch.assert_not_called()


def test_08_email_research_starts_only_after_batch_export_completion(tmp_path: Path):
    """8. Email Research starts only after the batch/export completion."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

    call_order = []

    def mock_add_csv(*args, **kwargs):
        call_order.append("CSV_WRITE")

    def mock_launch_queue(*args, **kwargs):
        call_order.append("EMAIL_RESEARCH_LAUNCH")
        return True

    with patch("modules.csv_reader.add_creator_by_video_url", side_effect=mock_add_csv):
        with patch("modules.email_research_queue.launch_email_research_controller", side_effect=mock_launch_queue):
            bridge = Module0BIntakeBridge(csv_path=csv_file, launch_email_research=True, dry_run=True)
            bridge.handle_select_candidate({
                "video_id": "v_order_001",
                "video_url": "https://www.youtube.com/watch?v=v_order_001",
            })

            # Clear call order from SELECT
            call_order.clear()

            bridge.process_selected_batch()

            # Verify exact call sequence: CSV_WRITE must happen BEFORE EMAIL_RESEARCH_LAUNCH
            assert call_order == ["CSV_WRITE", "EMAIL_RESEARCH_LAUNCH"]
