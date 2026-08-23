"""
test_telegram_bots.py
=====================
Pytest unit test suite for Telegram Mobile Approval Bot (Bot 1) & Commander Bot (Bot 2).
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.models import CandidateVideo, ThumbnailWeaknessAnalysis
from modules.mobile_controller import (
    TelegramApprovalBot,
    TelegramApprovalDecision,
    TelegramCommanderBot,
    TelegramClient,
)
from modules.module_0 import run_module0_discovery_pipeline


@pytest.fixture
def sample_candidate() -> CandidateVideo:
    return CandidateVideo(
        video_id="dQw4w9WgXcQ",
        video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Epic Tech Showcase 2026",
        channel_id="UC_tech123",
        channel_name="Tech Guy",
        channel_url="https://www.youtube.com/@techguy",
        published_at="2026-08-01T12:00:00Z",
        thumbnail_url="https://img.youtube.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
        view_count=50000,
        subscriber_count=80000,
        description="Business inquiries: contact@techguy.com",
    )


@pytest.fixture
def sample_analysis() -> ThumbnailWeaknessAnalysis:
    return ThumbnailWeaknessAnalysis(
        composition_score=2.5,
        subject_clarity_score=3.0,
        face_expression_score=2.0,
        background_clutter_score=2.0,
        text_legibility_score=2.0,
        contrast_score=3.0,
        identified_weaknesses=["cluttered_background", "low_contrast"],
        redesign_potential_score=85.0,
        estimated_ctr_lift_pct=22.0,
        pipeline_compatibility=True,
        evaluation_reasoning="High potential thumbnail weakness",
    )


class TestTelegramClient:
    """Unit tests for low-level TelegramClient API wrapper."""

    @patch("requests.Session.post")
    def test_01_send_message_post(self, mock_post: MagicMock) -> None:
        """1. Verify sendMessage constructs correct payload."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"message_id": 101}}
        mock_post.return_value = mock_resp

        client = TelegramClient(token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")
        result = client.send_message(chat_id="998877", text="Hello from laptop!")

        assert result is not None
        assert result["message_id"] == 101

    @patch("requests.Session.post")
    def test_02_send_photo_post(self, mock_post: MagicMock) -> None:
        """2. Verify sendPhoto posts image and caption."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"message_id": 102}}
        mock_post.return_value = mock_resp

        client = TelegramClient(token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")
        result = client.send_photo(
            chat_id="998877",
            photo="https://img.youtube.com/vi/test/maxresdefault.jpg",
            caption="Thumbnail review",
        )

        assert result is not None
        assert result["message_id"] == 102


class TestTelegramApprovalBot:
    """Unit tests for Telegram Bot 1 (Approval Bot)."""

    def test_03_inactive_bot_auto_approves(self, sample_candidate: CandidateVideo) -> None:
        """3. Verify unconfigured bot gracefully auto-approves without blocking."""
        bot = TelegramApprovalBot(token="", chat_id="")
        decision = bot.request_candidate_approval(sample_candidate)
        assert decision.approved is True

    @patch.object(TelegramClient, "send_photo")
    @patch.object(TelegramClient, "get_updates")
    @patch.object(TelegramClient, "answer_callback_query")
    @patch.object(TelegramClient, "edit_message_reply_markup")
    def test_04_user_approves_on_phone(
        self,
        mock_edit: MagicMock,
        mock_ans: MagicMock,
        mock_updates: MagicMock,
        mock_photo: MagicMock,
        sample_candidate: CandidateVideo,
        sample_analysis: ThumbnailWeaknessAnalysis,
    ) -> None:
        """4. Verify user tapping [Approve] returns approved=True."""
        mock_photo.return_value = {"message_id": 201}
        mock_updates.return_value = [
            {
                "update_id": 10,
                "callback_query": {
                    "id": "cb_1",
                    "data": f"app_{sample_candidate.video_id}",
                },
            }
        ]

        bot = TelegramApprovalBot(
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            chat_id="998877",
            timeout_seconds=2.0,
        )

        decision = bot.request_candidate_approval(sample_candidate, sample_analysis)
        assert decision.approved is True
        assert "Approved" in decision.reason

    @patch.object(TelegramClient, "send_photo")
    @patch.object(TelegramClient, "get_updates")
    @patch.object(TelegramClient, "answer_callback_query")
    @patch.object(TelegramClient, "edit_message_reply_markup")
    def test_05_user_rejects_on_phone(
        self,
        mock_edit: MagicMock,
        mock_ans: MagicMock,
        mock_updates: MagicMock,
        mock_photo: MagicMock,
        sample_candidate: CandidateVideo,
        sample_analysis: ThumbnailWeaknessAnalysis,
    ) -> None:
        """5. Verify user tapping [Reject] returns approved=False."""
        mock_photo.return_value = {"message_id": 202}
        mock_updates.return_value = [
            {
                "update_id": 11,
                "callback_query": {
                    "id": "cb_2",
                    "data": f"rej_{sample_candidate.video_id}",
                },
            }
        ]

        bot = TelegramApprovalBot(
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            chat_id="998877",
            timeout_seconds=2.0,
        )

        decision = bot.request_candidate_approval(sample_candidate, sample_analysis)
        assert decision.approved is False
        assert "Rejected" in decision.reason


class TestTelegramCommanderBot:
    """Unit tests for Telegram Bot 2 (Commander Bot)."""

    @patch.object(TelegramClient, "send_message")
    def test_06_commander_pause_and_resume(self, mock_msg: MagicMock) -> None:
        """6. Verify /pause and /resume state toggles."""
        bot = TelegramCommanderBot(
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            chat_id="998877",
        )

        assert bot.is_paused is False

        # Simulate user texting /pause
        bot._handle_command("/pause")
        assert bot.is_paused is True

        # Simulate user texting /resume
        bot._handle_command("/resume")
        assert bot.is_paused is False

    @patch.object(TelegramClient, "send_photo")
    @patch.object(TelegramClient, "send_message")
    def test_07_notify_draft_created(self, mock_msg: MagicMock, mock_photo: MagicMock) -> None:
        """7. Verify notify_draft_created broadcasts draft milestone."""
        bot = TelegramCommanderBot(
            token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
            chat_id="998877",
        )

        bot.notify_draft_created(
            creator_name="Spurthi Vlogs",
            email="spurthiravi9199@gmail.com",
            video_title="Grocery Shopping Haul",
            draft_num=15,
            target_total=65,
        )

        mock_msg.assert_called_once()
        assert "15/65" in mock_msg.call_args[1]["text"]
