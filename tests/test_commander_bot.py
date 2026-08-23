"""
test_commander_bot.py
=====================
Comprehensive pytest test suite for Bot 2 (Commander Bot).
Tests authorization, /pause and /resume commands, approval notifications, deduplication, and shared ControlStateManager integration.
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.control import CommandHandler, ControlStateManager, PipelineLifecycleState
from modules.models import CandidateVideo
from modules.telegram import CommanderBot, TelegramClient


@pytest.fixture
def mock_client() -> MagicMock:
    client = MagicMock(spec=TelegramClient)
    client.is_configured = True
    client.get_me.return_value = {"id": 111, "username": "TestCommanderBot", "is_bot": True}
    client.send_message.return_value = {"message_id": 999, "ok": True}
    client.send_photo.return_value = {"message_id": 1000, "ok": True}
    client.get_updates.return_value = []
    return client


@pytest.fixture
def setup_commander(mock_client: MagicMock) -> tuple[CommanderBot, ControlStateManager]:
    mgr = ControlStateManager()
    mgr.start()
    bot = CommanderBot(
        token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        control_manager=mgr,
        client=mock_client,
        poll_interval_seconds=0.01,
    )
    return bot, mgr


class TestCommanderBot:

    def test_01_exposes_only_pause_and_resume(self, setup_commander: tuple) -> None:
        """Requirement 3: Commander exposes only /pause and /resume."""
        bot, mgr = setup_commander

        # Authorized /pause
        ok, res = bot._process_incoming_message("/pause", sender_chat_id="123456789")
        assert ok is True
        assert mgr.is_pause_requested() is True

        # Authorized /resume
        ok, res = bot._process_incoming_message("/resume", sender_chat_id="123456789")
        assert ok is True

        # Disabled/Invalid commands
        for disabled in ["/stats", "tai--10", "/foo_bar"]:
            ok, res = bot._process_incoming_message(disabled, sender_chat_id="123456789")
            assert ok is False
            assert "Command Not Allowed" in res or "disabled" in res or "Unknown" in res

    def test_02_sends_exactly_one_notification_after_approval(self, setup_commander: tuple, mock_client: MagicMock) -> None:
        """Requirement 1 & 13: Commander sends exactly one notification after approval, prevents duplicates."""
        bot, mgr = setup_commander
        mock_client.reset_mock()

        cand = CandidateVideo(
            video_id="v123",
            channel_name="CodeMaster",
            title="Python Tutorial",
            video_url="https://youtube.com/watch?v=v123",
            channel_id="ch123",
            channel_url="https://youtube.com/channel/ch123",
            published_at="2026-08-01",
            thumbnail_url="https://img.youtube.com/vi/v123/hqdefault.jpg",
        )
        mgr.set_waiting_approval(candidate=cand)

        # Trigger approval
        mgr.approve_candidate(video_id="v123")

        assert mock_client.send_message.call_count == 1
        text = mock_client.send_message.call_args[1]["text"]
        assert "CREATOR APPROVED" in text
        assert "CodeMaster" in text
        assert "Python Tutorial" in text

        # Attempt duplicate approval
        mock_client.reset_mock()
        mgr.emit_approval_event("APPROVE", {"video_id": "v123", "channel_name": "CodeMaster", "title": "Python Tutorial"})
        assert mock_client.send_message.call_count == 0  # Deduplicated!

    def test_03_no_automatic_stage_notifications(self, setup_commander: tuple, mock_client: MagicMock) -> None:
        """Requirement 2: Commander does not send automatic stage notifications."""
        bot, mgr = setup_commander
        mock_client.reset_mock()

        mgr.update_stage("Downloading Thumbnail")
        mgr.update_stage("Qwen Vision Analysis")
        mgr.update_stage("Generating Thumbnail")

        assert mock_client.send_message.call_count == 0

    def test_04_unauthorized_rejection(self, setup_commander: tuple) -> None:
        """Verify unauthorized users are rejected."""
        bot, mgr = setup_commander
        ok, res = bot._process_incoming_message("/pause", sender_chat_id="999888777")
        assert ok is False
        assert mgr.is_pause_requested() is False
