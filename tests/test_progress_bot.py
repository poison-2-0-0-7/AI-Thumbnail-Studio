"""
test_progress_bot.py
====================
Pytest suite for Bot 3 (Progress Bot - On-Demand).
Tests on-demand /progress command across RUNNING, PAUSED, and IDLE states, and verifies automatic push notifications are disabled.
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.control import ControlStateManager
from modules.telegram import ProgressBot, TelegramClient


@pytest.fixture
def mock_client() -> MagicMock:
    client = MagicMock(spec=TelegramClient)
    client.is_configured = True
    client.get_me.return_value = {"id": 333, "username": "TestProgressBot", "is_bot": True}
    client.send_message.return_value = {"message_id": 801, "ok": True}
    client.get_updates.return_value = []
    return client


@pytest.fixture
def setup_progress(mock_client: MagicMock) -> tuple[ProgressBot, ControlStateManager]:
    mgr = ControlStateManager()
    bot = ProgressBot(
        token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        control_manager=mgr,
        client=mock_client,
    )
    return bot, mgr


class TestProgressBot:

    def test_01_no_automatic_push_notifications(self, setup_progress: tuple, mock_client: MagicMock) -> None:
        """Requirement 6: Progress Bot does NOT push automatically."""
        bot, mgr = setup_progress
        mock_client.reset_mock()

        mgr.start()
        mgr.update_stage("Downloading Thumbnail", creator_name="TestCreator")
        mgr.update_stage("Qwen Vision Analysis", creator_name="TestCreator")

        bot.notify_stage_progress(creator_name="TestCreator", stage_name="ASSET_GENERATION")

        assert mock_client.send_message.call_count == 0

    def test_02_progress_works_while_idle(self, setup_progress: tuple, mock_client: MagicMock) -> None:
        """Requirement 10: /progress works while IDLE."""
        bot, mgr = setup_progress
        mock_client.reset_mock()
        mock_client.get_updates.return_value = [
            {"update_id": 1, "message": {"chat": {"id": 123456789}, "text": "/progress"}}
        ]

        count = bot.poll_once()
        assert count == 1
        mock_client.send_message.assert_called_once()
        text = mock_client.send_message.call_args[1]["text"]
        assert "PIPELINE PROGRESS" in text
        assert "IDLE" in text

    def test_03_progress_works_while_running(self, setup_progress: tuple, mock_client: MagicMock) -> None:
        """Requirement 7 & 8: /progress returns current real state while RUNNING."""
        bot, mgr = setup_progress
        mgr.start()
        mgr.set_target_drafts(10)
        mgr.update_stage("Generating Thumbnail", creator_name="AwesomeChannel", video_title="Cool Tech")

        mock_client.reset_mock()
        mock_client.get_updates.return_value = [
            {"update_id": 2, "message": {"chat": {"id": 123456789}, "text": "/progress"}}
        ]

        count = bot.poll_once()
        assert count == 1
        text = mock_client.send_message.call_args[1]["text"]
        assert "PIPELINE PROGRESS" in text
        assert "AwesomeChannel" in text
        assert "Generating Thumbnail" in text
        assert "Titan Drafts:" in text

    def test_04_progress_works_while_paused(self, setup_progress: tuple, mock_client: MagicMock) -> None:
        """Requirement 9: /progress works while PAUSED."""
        bot, mgr = setup_progress
        mgr.start()
        mgr.request_pause()
        mgr.acknowledge_paused()
        mgr.update_stage("Qwen Vision Analysis", creator_name="PausedCreator")

        mock_client.reset_mock()
        mock_client.get_updates.return_value = [
            {"update_id": 3, "message": {"chat": {"id": 123456789}, "text": "/progress"}}
        ]

        count = bot.poll_once()
        assert count == 1
        text = mock_client.send_message.call_args[1]["text"]
        assert "PIPELINE PAUSED" in text
        assert "PausedCreator" in text
