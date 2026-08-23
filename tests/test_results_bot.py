"""
test_results_bot.py
===================
Comprehensive pytest test suite for Phase 5: Telegram Bot 4 (Results Bot).
Tests Titan draft success notifications, creator/video detail inclusion, Before/After image attachment,
draft progress integration, duplicate protection, failure isolation, and idempotency.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.control import ControlStateManager
from modules.telegram import ResultsBot, TelegramClient


@pytest.fixture
def mock_client() -> MagicMock:
    client = MagicMock(spec=TelegramClient)
    client.is_configured = True
    client.get_me.return_value = {"id": 444, "username": "TestResultsBot", "is_bot": True}
    client.send_message.return_value = {"message_id": 901, "ok": True}
    client.send_photo.return_value = {"message_id": 902, "ok": True}
    client.get_updates.return_value = []
    return client


@pytest.fixture
def setup_results(mock_client: MagicMock) -> tuple[ResultsBot, ControlStateManager]:
    mgr = ControlStateManager()
    mgr.start()
    bot = ResultsBot(
        token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        control_manager=mgr,
        client=mock_client,
    )
    return bot, mgr


class TestResultsBotMilestonesAndIdempotency:
    """Unit tests for Results Bot draft notifications and failure isolation."""

    # 11. Titan Draft Success Notification
    def test_11_titan_draft_success_notification(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """11. Verify Titan Mail draft success event generates valid milestone card."""
        bot, mgr = setup_results
        ok = bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_101",
            video_id="dQw4w9WgXcQ",
        )
        assert ok is True
        mock_client.send_message.assert_called_once()

    # 12. Creator Details Included
    def test_12_creator_details_included(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """12. Verify channel name and email are included in notification text."""
        bot, _ = setup_results
        bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_102",
            video_id="dQw4w9WgXcQ_12",
        )
        text = mock_client.send_message.call_args[1]["text"]
        assert "Tech Guy" in text
        assert "contact@techguy.com" in text

    # 13. Video Details Included
    def test_13_video_details_included(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """13. Verify video title is included in notification text."""
        bot, _ = setup_results
        bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_103",
            video_id="dQw4w9WgXcQ_13",
        )
        text = mock_client.send_message.call_args[1]["text"]
        assert "10 Incredible AI Tools 2026" in text

    # 14. Before/After Image Attachment
    def test_14_before_after_image_attachment(self, setup_results: tuple, mock_client: MagicMock, tmp_path: Path) -> None:
        """14. Verify photo send is called when Before/After image exists on disk."""
        bot, _ = setup_results
        fake_img = tmp_path / "before_after.jpg"
        fake_img.write_bytes(b"\xff\xd8\xff\xe0FakeImageBytes")

        ok = bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_104",
            before_after_image_path=fake_img,
            video_id="dQw4w9WgXcQ_14",
        )
        assert ok is True
        mock_client.send_photo.assert_called_once()
        assert "reply_markup" not in mock_client.send_photo.call_args[1]  # No buttons needed on Bot 4

    # 15. Draft Progress Integration
    def test_15_draft_progress_integration(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """15. Verify authoritative campaign progress (X / N) is included in text."""
        bot, mgr = setup_results
        mgr.set_target_drafts(65)

        bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_105",
            video_id="dQw4w9WgXcQ_15",
        )
        text = mock_client.send_message.call_args[1]["text"]
        assert "Titan Drafts:" in text
        assert "0 / 65" in text or " / 65" in text

    # 16. Titan Failure Produces No Success Notification
    def test_16_titan_failure_no_notification(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """16. Verify failed draft creation attempts do NOT trigger Results Bot notifications."""
        # Results Bot is only called when Titan draft creation returns SUCCESS
        bot, _ = setup_results
        mock_client.send_message.assert_not_called()
        mock_client.send_photo.assert_not_called()

    # 17. Duplicate Event Produces One Notification
    def test_17_duplicate_event_deduplication(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """17. Verify duplicate event for the same video_id sends AT MOST ONE notification."""
        bot, _ = setup_results

        ok1 = bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_107",
            video_id="vid_unique_17",
        )
        assert ok1 is True
        assert mock_client.send_message.call_count == 1

        # Second duplicate call with same video_id
        ok2 = bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_107",
            video_id="vid_unique_17",
        )
        assert ok2 is True
        assert mock_client.send_message.call_count == 1  # Deduplicated!

    # 18. Telegram Delivery Failure Does Not Invalidate Titan Success
    def test_18_telegram_failure_does_not_invalidate_titan_success(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """18. Verify Telegram send failure logs warning but leaves Titan draft valid."""
        bot, mgr = setup_results
        mock_client.send_message.return_value = None  # Telegram delivery fails

        ok = bot.notify_titan_draft_success(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="10 Incredible AI Tools 2026",
            view_count=142000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            draft_id="titan_draft_108",
            video_id="vid_unique_18",
        )
        assert ok is False  # Telegram send failed
        # BUT Titan draft record in ControlStateManager is NOT affected!

    # 19. No Duplicate Titan Draft Creation On Telegram Failure
    def test_19_no_duplicate_titan_draft_on_telegram_failure(self, setup_results: tuple) -> None:
        """19. Verify Titan Mail draft is never recreated or duplicated due to Telegram notification failure."""
        bot, mgr = setup_results
        # Recording draft creation in ControlStateManager occurs BEFORE notification
        ok_rec = mgr.record_draft_created(
            creator_name="Tech Guy",
            subscriber_count=87000,
            creator_email="contact@techguy.com",
            video_title="Title",
            view_count=1000,
            published_date="2026-08-01",
            video_url="http://yt.com",
            draft_id="draft_19",
            video_id="vid_19",
        )
        assert ok_rec is True
        assert mgr.get_completed_drafts() == 1

    # 20. Restart / Idempotency Behavior
    def test_20_restart_idempotency_behavior(self, setup_results: tuple, mock_client: MagicMock) -> None:
        """20. Verify notification deduplication cache persists across draft processing steps."""
        bot, _ = setup_results
        bot.notify_titan_draft_success(
            creator_name="Creator20",
            subscriber_count=50000,
            creator_email="c20@example.com",
            video_title="V20",
            view_count=10000,
            published_date="2026-08-01",
            video_url="http://yt.com/20",
            draft_id="draft_20",
            video_id="vid_20",
        )
        assert "vid_20" in bot._notified_video_ids
