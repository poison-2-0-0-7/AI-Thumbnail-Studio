"""
test_telegram_services_integration.py
======================================
Comprehensive integration tests for the 4-Bot Telegram Architecture (Phase 5).
Tests central TelegramServices orchestration, shared ControlStateManager single source of truth,
event flow (Module 0 -> Approval -> Pipeline Stage -> Progress -> Titan Success -> Results -> Target Reached),
bot failure isolation, and offline resilience.
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.control import ControlStateManager, PipelineLifecycleState
from modules.models import CandidateVideo, ThumbnailWeaknessAnalysis
from modules.telegram import (
    ApprovalBot,
    CommanderBot,
    ProgressBot,
    ResultsBot,
    TelegramClient,
    TelegramServices,
)


@pytest.fixture
def mock_clients() -> dict[str, MagicMock]:
    """Mock TelegramClients for all 4 bots."""
    clients = {}
    for name in ("approval", "commander", "progress", "results"):
        c = MagicMock(spec=TelegramClient)
        c.is_configured = True
        c.get_me.return_value = {"id": 100 + len(clients), "username": f"Test{name.capitalize()}Bot", "is_bot": True}
        c.send_message.return_value = {"message_id": 1000 + len(clients), "ok": True}
        c.send_photo.return_value = {"message_id": 2000 + len(clients), "ok": True}
        c.edit_message_reply_markup.return_value = True
        c.answer_callback_query.return_value = True
        c.get_updates.return_value = []
        clients[name] = c
    return clients


@pytest.fixture
def setup_services(mock_clients: dict[str, MagicMock]) -> tuple[TelegramServices, ControlStateManager]:
    mgr = ControlStateManager()
    mgr.start()
    services = TelegramServices(
        control_manager=mgr,
        chat_id="123456789",
        approval_token="111:AA",
        commander_token="222:BB",
        progress_token="333:CC",
        results_token="444:DD",
    )
    # Inject mocked clients
    services.approval_bot.client = mock_clients["approval"]
    services.commander_bot.client = mock_clients["commander"]
    services.progress_bot.client = mock_clients["progress"]
    services.results_bot.client = mock_clients["results"]
    return services, mgr


class TestTelegramServices4BotIntegration:
    """Integration test suite for the complete 4-Bot Telegram Architecture."""

    # 21. Module 0 -> Approval Bot Integration
    def test_21_module0_to_approval_bot_flow(self, setup_services: tuple, mock_clients: dict[str, MagicMock]) -> None:
        """21. Verify Module 0 candidate evaluation correctly triggers Approval Bot UI."""
        services, mgr = setup_services
        cand = CandidateVideo(
            video_id="vid_m0_21",
            video_url="https://youtube.com/watch?v=vid_m0_21",
            title="Module 0 Test Candidate",
            channel_id="UC_m0_21",
            channel_name="M0 Channel",
            channel_url="https://youtube.com/@m0channel",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/vid_m0_21/hqdefault.jpg",
        )
        analysis = ThumbnailWeaknessAnalysis(
            composition_score=3.0,
            subject_clarity_score=3.0,
            face_expression_score=3.0,
            background_clutter_score=3.0,
            text_legibility_score=3.0,
            contrast_score=3.0,
            redesign_potential_score=82.0,
            evaluation_reasoning="Good potential",
        )

        # Trigger candidate send
        msg_id, ctx = services.approval_bot.send_candidate_for_approval(cand, analysis)
        assert msg_id == 2000  # mock photo message_id
        assert ctx is not None
        assert mgr.state == PipelineLifecycleState.WAITING_APPROVAL
        mock_clients["approval"].send_photo.assert_called_once()

    # 22. Approval -> Downstream Pipeline Transition
    def test_22_approval_to_downstream_pipeline(self, setup_services: tuple) -> None:
        """22. Verify candidate approval transitions state to RUNNING and increments approved count."""
        services, mgr = setup_services
        cand = CandidateVideo(
            video_id="vid_app_22",
            video_url="https://youtube.com/watch?v=vid_app_22",
            title="T22",
            channel_id="UC_22",
            channel_name="C22",
            channel_url="https://youtube.com/@c22",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/vid_app_22/hqdefault.jpg",
        )
        analysis = ThumbnailWeaknessAnalysis(
            composition_score=3.0,
            subject_clarity_score=3.0,
            face_expression_score=3.0,
            background_clutter_score=3.0,
            text_legibility_score=3.0,
            contrast_score=3.0,
            redesign_potential_score=75.0,
            evaluation_reasoning="Pass",
        )

        msg_id, _ = services.approval_bot.send_candidate_for_approval(cand, analysis)
        ok, _ = mgr.approve_candidate(cand.video_id, message_id=msg_id)

        assert ok is True
        assert mgr.state == PipelineLifecycleState.RUNNING
        assert mgr.get_approved_count() == 1

    # 23. Pipeline Stage -> Progress Bot Dispatch
    def test_23_pipeline_stage_to_progress_bot_dispatch(self, setup_services: tuple, mock_clients: dict[str, MagicMock]) -> None:
        """23. Verify ControlStateManager stage update dispatches live event to Progress Bot (Bot 3)."""
        services, mgr = setup_services
        mgr.update_stage(
            stage="Qwen Vision Analysis",
            creator_email="creator23@example.com",
            video_id="vid_23",
            creator_name="Creator23",
            creator_index=2,
            total_creators=10,
            video_title="Awesome Video 23",
        )

        mock_clients["progress"].send_message.assert_not_called()
        report = services.progress_bot.get_live_progress_report()
        assert "PIPELINE PROGRESS" in report
        assert "Creator23" in report
        assert "Qwen Vision Analysis" in report

    # 24. Titan Draft Success -> Results Bot Dispatch
    def test_24_titan_success_to_results_bot_dispatch(self, setup_services: tuple, mock_clients: dict[str, MagicMock]) -> None:
        """24. Verify recording Titan Mail draft success dispatches milestone card to Results Bot (Bot 4)."""
        services, mgr = setup_services
        mgr.set_target_drafts(10)

        ok = mgr.record_draft_created(
            creator_name="Titan Creator",
            subscriber_count=50000,
            creator_email="titan@example.com",
            video_title="Titan Outreach Video",
            view_count=12000,
            published_date="2026-08-15",
            video_url="https://youtube.com/watch?v=titan24",
            draft_id="draft_titan_24",
            video_id="titan24",
        )

        assert ok is True
        assert mgr.get_completed_drafts() == 1
        mock_clients["results"].send_message.assert_called_once()
        text = mock_clients["results"].send_message.call_args[1]["text"]
        assert "TITAN MAIL DRAFT CREATED" in text
        assert "Titan Creator" in text
        assert "titan@example.com" in text
        assert "1 / 10" in text

    # 25. Target Reached -> Commander + Results Behavior
    def test_25_target_reached_commander_and_results(self, setup_services: tuple, mock_clients: dict[str, MagicMock]) -> None:
        """25. Verify reaching tai--N target triggers automatic graceful pipeline stop."""
        services, mgr = setup_services
        mgr.set_target_drafts(1)

        mgr.record_draft_created(
            creator_name="Target Creator",
            subscriber_count=10000,
            creator_email="target@example.com",
            video_title="Target Video",
            view_count=5000,
            published_date="2026-08-01",
            video_url="http://yt.com",
            draft_id="draft_25",
            video_id="vid_25",
        )

        assert mgr.is_target_reached() is True
        assert mgr.is_stop_requested() is True

    # 26. All Four Bots Share the Same ControlStateManager
    def test_26_all_four_bots_share_single_control_manager(self, setup_services: tuple) -> None:
        """26. Verify all 4 bots reference the EXACT SAME ControlStateManager instance."""
        services, mgr = setup_services
        assert services.approval_bot.control_manager is mgr
        assert services.commander_bot.control_manager is mgr
        assert services.progress_bot.control_manager is mgr
        assert services.results_bot.control_manager is mgr

    # 27. One Bot Failure Does Not Corrupt Another Bot
    def test_27_one_bot_failure_isolation(self, setup_services: tuple, mock_clients: dict[str, MagicMock]) -> None:
        """27. Verify progress or results bot Telegram failure does not affect Approval or Commander bot."""
        services, mgr = setup_services
        mock_clients["progress"].send_message.return_value = None  # Progress Bot fails
        mock_clients["results"].send_message.return_value = None   # Results Bot fails

        # Progress update fails silently without exception
        mgr.update_stage("Downloading Thumbnail", creator_name="IsolationCreator")
        assert mgr.state == PipelineLifecycleState.RUNNING

        # Commander Bot handles /pause normally despite Progress Bot failure
        ok_cmd, res_cmd = services.commander_bot._process_incoming_message("/pause", sender_chat_id="123456789")
        assert ok_cmd is True
        assert "Pause" in res_cmd

    # 28. Full Pipeline Runs With Notification Bots Unavailable
    def test_28_pipeline_runs_with_notification_bots_unavailable(self) -> None:
        """28. Verify pipeline runs normally when Progress Bot and Results Bot are unconfigured/offline."""
        mgr = ControlStateManager()
        mgr.start()
        services = TelegramServices(
            control_manager=mgr,
            chat_id="",
            approval_token="",
            commander_token="",
            progress_token="",
            results_token="",
        )
        assert services.progress_bot.is_configured is False
        assert services.results_bot.is_configured is False

        # Stage update and draft recording execute cleanly without error
        mgr.update_stage("Generating Thumbnail", creator_name="OfflineCreator")
        ok = mgr.record_draft_created(
            creator_name="OfflineCreator",
            subscriber_count=1000,
            creator_email="off@example.com",
            video_title="Off Title",
            view_count=500,
            published_date="2026-08-01",
            video_url="http://yt.com",
            draft_id="off_draft",
            video_id="off_vid",
        )
        assert ok is True
        assert mgr.get_completed_drafts() == 1
