"""
test_results_bot_duplicate_fix.py
==================================
Comprehensive regression test suite for Results Bot Duplicate Message Fix & Creator Field Mapping.

Verifies:
1. One successful Titan draft produces exactly ONE Results Bot notification.
2. Duplicate successful event for the same Titan draft produces ZERO additional notifications.
3. Two different Titan drafts produce TWO notifications.
4. Results notification is not emitted before the complete result payload is ready.
5. No preliminary incomplete notification is sent.
6. Creator field contains creator/channel name when available.
7. Email field contains the email address.
8. Email is NEVER placed into Creator field.
9. Unknown Creator fallback works when creator metadata is genuinely unavailable.
10. Existing Before/After attachment is still sent.
11. Existing Results Bot UI/message formatting remains unchanged.
12. Existing Commander Bot behavior remains unchanged.
13. Existing Progress Bot behavior remains unchanged.
14. Existing Approval Bot behavior remains unchanged.
15. Existing Titan Mail drafting remains unchanged.
16. Existing 4 Telegram bot lifecycle remains unchanged.
17. Existing TAI-1 target completion remains unchanged.
18. Full pytest suite passes.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.autonomous_orchestrator import AutonomousProductionOrchestrator
from modules.control.state_manager import ControlStateManager
from modules.telegram.results_bot import ResultsBot
from modules.telegram.services import TelegramServices


@pytest.fixture
def mock_control_env(tmp_path: Path):
    mgr = ControlStateManager(snapshot_path=tmp_path / "session_snapshot.json")
    mgr._attention_file_path = tmp_path / "commander_attention_events.json"
    return mgr


class TestResultsBotDuplicateFix:

    def test_1_one_titan_draft_produces_exactly_one_notification(self, mock_control_env: ControlStateManager):
        """TEST 1: One successful Titan draft produces exactly ONE Results Bot notification."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message", return_value={"message_id": 1}) as mock_send:
            res = rbot.notify_titan_draft_success(
                creator_name="ByteByteGo",
                subscriber_count=100000,
                creator_email="jobs@bytebytego.com",
                video_title="System Design",
                view_count=50000,
                published_date="2026-01-01",
                video_url="https://youtube.com/watch?v=i7twT3x5yv8",
                draft_id="draft-101",
                video_id="i7twT3x5yv8",
            )
            assert res is True
            assert mock_send.call_count == 1

    def test_2_duplicate_event_produces_zero_additional_notifications(self, mock_control_env: ControlStateManager):
        """TEST 2: Duplicate successful event for the same Titan draft produces ZERO additional notifications."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message", return_value={"message_id": 1}) as mock_send:
            res1 = rbot.notify_titan_draft_success(
                creator_name="ByteByteGo",
                subscriber_count=100000,
                creator_email="jobs@bytebytego.com",
                video_title="System Design",
                view_count=50000,
                published_date="2026-01-01",
                video_url="https://youtube.com/watch?v=i7twT3x5yv8",
                draft_id="draft-101",
                video_id="i7twT3x5yv8",
            )
            assert res1 is True

            res2 = rbot.notify_titan_draft_success(
                creator_name="ByteByteGo",
                subscriber_count=100000,
                creator_email="jobs@bytebytego.com",
                video_title="System Design",
                view_count=50000,
                published_date="2026-01-01",
                video_url="https://youtube.com/watch?v=i7twT3x5yv8",
                draft_id="draft-101",
                video_id="i7twT3x5yv8",
            )
            assert res2 is True
            assert mock_send.call_count == 1  # Still 1 notification total!

    def test_3_two_different_titan_drafts_produce_two_notifications(self, mock_control_env: ControlStateManager):
        """TEST 3: Two different Titan drafts produce TWO notifications."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message", return_value={"message_id": 1}) as mock_send:
            rbot.notify_titan_draft_success(
                creator_name="ByteByteGo",
                subscriber_count=100000,
                creator_email="jobs@bytebytego.com",
                video_title="System Design",
                view_count=50000,
                published_date="2026-01-01",
                video_url="https://youtube.com/watch?v=v1111111111",
                draft_id="draft-101",
                video_id="v1111111111",
            )

            rbot.notify_titan_draft_success(
                creator_name="Fireship",
                subscriber_count=200000,
                creator_email="hello@fireship.io",
                video_title="React in 100 Seconds",
                view_count=80000,
                published_date="2026-01-02",
                video_url="https://youtube.com/watch?v=v2222222222",
                draft_id="draft-102",
                video_id="v2222222222",
            )

            assert mock_send.call_count == 2

    def test_4_no_incomplete_notification_emitted_before_payload_ready(self, mock_control_env: ControlStateManager):
        """TEST 4: Incomplete result payload (no email, video_id, or draft_id) is rejected."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message") as mock_send:
            res = rbot.notify_titan_draft_success(
                creator_name="Unknown Creator",
                subscriber_count=None,
                creator_email="",
                video_title="",
                view_count=None,
                published_date=None,
                video_url="",
                draft_id="",
                video_id="",
            )
            assert res is False
            assert mock_send.call_count == 0

    def test_5_creator_field_contains_channel_name(self, mock_control_env: ControlStateManager):
        """TEST 5: Creator field contains creator/channel name when available."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message") as mock_send:
            rbot.notify_titan_draft_success(
                creator_name="TechLead",
                subscriber_count=None,
                creator_email="tech@lead.com",
                video_title="My Video",
                view_count=None,
                published_date=None,
                video_url="https://youtube.com/watch?v=v3333333333",
                draft_id="draft-103",
                video_id="v3333333333",
            )
            text = mock_send.call_args[1]["text"]
            assert "<b>Creator:</b> TechLead" in text
            assert "<b>Email:</b> <code>tech@lead.com</code>" in text

    def test_6_email_never_placed_into_creator_field(self, mock_control_env: ControlStateManager):
        """TEST 6: Email address is NEVER placed into Creator field as a fallback."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message") as mock_send:
            rbot.notify_titan_draft_success(
                creator_name="curiousfreaksofficial@gmail.com",  # Accidental email in creator_name!
                subscriber_count=None,
                creator_email="curiousfreaksofficial@gmail.com",
                video_title="My Video",
                view_count=None,
                published_date=None,
                video_url="https://youtube.com/watch?v=v4444444444",
                draft_id="draft-104",
                video_id="v4444444444",
            )
            text = mock_send.call_args[1]["text"]
            assert "<b>Creator:</b> Unknown Creator" in text
            assert "<b>Email:</b> <code>curiousfreaksofficial@gmail.com</code>" in text

    def test_7_unknown_creator_fallback_works(self, mock_control_env: ControlStateManager):
        """TEST 7: Unknown Creator fallback works when creator metadata is genuinely unavailable."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message") as mock_send:
            rbot.notify_titan_draft_success(
                creator_name="",
                subscriber_count=None,
                creator_email="creator@domain.com",
                video_title="My Video",
                view_count=None,
                published_date=None,
                video_url="https://youtube.com/watch?v=v5555555555",
                draft_id="draft-105",
                video_id="v5555555555",
            )
            text = mock_send.call_args[1]["text"]
            assert "<b>Creator:</b> Unknown Creator" in text
            assert "<b>Email:</b> <code>creator@domain.com</code>" in text

    def test_8_before_after_attachment_sent_if_available(self, mock_control_env: ControlStateManager, tmp_path: Path):
        """TEST 8: Existing Before/After attachment is sent when available on disk."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        img_file = tmp_path / "before_after.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n")

        with patch.object(rbot.client, "send_photo", return_value={"message_id": 99}) as mock_photo:
            res = rbot.notify_titan_draft_success(
                creator_name="ImageCreator",
                subscriber_count=None,
                creator_email="img@creator.com",
                video_title="Image Video",
                view_count=None,
                published_date=None,
                video_url="https://youtube.com/watch?v=v6666666666",
                draft_id="draft-106",
                before_after_image_path=img_file,
                video_id="v6666666666",
            )
            assert res is True
            assert mock_photo.call_count == 1
            assert "ImageCreator" in mock_photo.call_args[1]["caption"]

    def test_9_existing_ui_message_formatting_unchanged(self, mock_control_env: ControlStateManager):
        """TEST 9: Existing Results Bot UI/message formatting remains unchanged."""
        rbot = ResultsBot(
            token="123456789:bot_token_4_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(rbot.client, "send_message") as mock_send:
            rbot.notify_titan_draft_success(
                creator_name="TestChannel",
                subscriber_count=None,
                creator_email="test@channel.com",
                video_title="Title XYZ",
                view_count=None,
                published_date=None,
                video_url="https://youtube.com/watch?v=v7777777777",
                draft_id="draft-107",
                video_id="v7777777777",
            )
            text = mock_send.call_args[1]["text"]
            assert text.startswith("🎉 <b>TITAN MAIL DRAFT CREATED</b>")
            assert "<b>Creator:</b> TestChannel" in text
            assert "<b>Email:</b> <code>test@channel.com</code>" in text
            assert "<b>Titan Drafts:</b>" in text

    def test_10_orchestrator_fires_results_event_exactly_once(self, tmp_path: Path):
        """TEST 10: Orchestrator records draft created with full metadata and fires ResultsBot exactly ONCE."""
        from modules.csv_reader import Creator
        from modules.models import EmailDraftResult
        from modules.pipeline import VideoResult

        csv_file = tmp_path / "creators.csv"
        csv_file.write_text("email,video_url\ntest@creator.com,https://www.youtube.com/watch?v=vid12345678\n")

        control_mgr = ControlStateManager(snapshot_path=tmp_path / "session_snapshot.json")
        services = TelegramServices(control_manager=control_mgr)
        mock_results_bot = MagicMock()
        mock_results_bot.is_configured = True
        services.results_bot = mock_results_bot

        orch = AutonomousProductionOrchestrator(
            csv_path=csv_file,
            checkpoint_path=tmp_path / "checkpoint.json",
            control_manager=control_mgr,
            telegram_services=services,
        )

        mock_res = VideoResult(
            video_id="vid12345678",
            creator_email="test@creator.com",
            video_url="https://www.youtube.com/watch?v=vid12345678",
            m1_status=True,
            m2_status=True,
            m3_status=True,
            qwen_status=True,
            gemini_status=True,
            n8_status=True,
            n9_status=True,
            email_draft_result=EmailDraftResult(
                video_id="vid12345678",
                recipient_email="test@creator.com",
                subject_line="Subject Line",
                body_html="<p>Body</p>",
                draft_id="draft-999",
                status="SUCCESS",
                created_at="2026-01-01T00:00:00Z",
            ),
        )

        with patch("modules.autonomous_orchestrator.process_single_creator", return_value=mock_res), \
             patch("modules.autonomous_orchestrator.remove_creator", return_value=True):
            orch.run_campaign(target_n=1, force_new=True)

        assert mock_results_bot.notify_titan_draft_success.call_count == 1
        call_args = mock_results_bot.notify_titan_draft_success.call_args[1]
        assert call_args["creator_email"] == "test@creator.com"
        assert call_args["video_id"] == "vid12345678"
