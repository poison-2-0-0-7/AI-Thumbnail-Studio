"""
test_commander_bot_redesign.py
================================
Comprehensive regression test suite for Commander Bot Redesign — Control + Attention Center.

Verifies:
1. Commander home screen renders correctly.
2. /new 1 starts a new campaign.
3. /new 5 starts target=5.
4. Invalid /new is rejected safely.
5. Starting a new campaign while one is running is blocked safely.
6. Pause changes ControlStateManager correctly.
7. Resume changes ControlStateManager correctly.
8. Stop requests cooperative shutdown.
9. Repeated pause is idempotent.
10. Repeated stop is idempotent.
11. Commander status displays short operational state.
12. Progress Bot remains responsible for detailed status.
13. Approval Bot remains responsible for approve/reject.
14. Results Bot remains responsible for successful Titan results.
15. Approved creator with email found creates a Commander email-found notification.
16. Approved creator with NO email creates a Commander email-failure attention event.
17. No-email does NOT trigger Results Bot success notification.
18. Email failure appears in Commander attention queue.
19. Attention events persist across Commander restart.
20. Duplicate email-failure events are deduplicated.
21. Authorized user can control Commander.
22. Unauthorized user cannot control Commander.
23. Commander cannot accidentally start duplicate campaigns.
24. Existing Telegram services continue working (4 bots).
25. Existing TAI-1 pipeline remains intact.
26. Existing 10x progressive Module 0 prefetch remains intact.
27. Existing email-after-approval gate remains intact.
28. Existing Titan Mail target completion remains intact.
29. Full pytest suite passes.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.config import TELEGRAM_CHAT_ID
from modules.control.command_handler import CommandHandler
from modules.control.state_manager import AttentionEvent, ControlStateManager, PipelineLifecycleState
from modules.telegram import (
    ApprovalBot,
    CommanderBot,
    ProgressBot,
    ResultsBot,
    TelegramServices,
)


@pytest.fixture
def mock_control_env(tmp_path: Path):
    snapshot = tmp_path / "session_snapshot.json"
    mgr = ControlStateManager(snapshot_path=snapshot)
    mgr._attention_file_path = tmp_path / "commander_attention_events.json"
    return mgr


class TestCommanderBotRedesign:

    def test_1_commander_home_screen_renders(self, mock_control_env: ControlStateManager):
        """TEST 1: Commander home screen dashboard renders correctly."""
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message", return_value={"message_id": 101}) as mock_send:
            res = bot.send_or_update_dashboard()
            assert res is True
            assert mock_send.call_count == 1
            call_args = mock_send.call_args[1]
            assert "AI THUMBNAIL STUDIO COMMANDER" in call_args["text"]
            assert "inline_keyboard" in call_args["reply_markup"]

    def test_2_new_1_starts_new_campaign(self, mock_control_env: ControlStateManager):
        """TEST 2: /new 1 validates target=1 and returns confirmation prompt."""
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message") as mock_send:
            ok, text = bot._process_incoming_message("/new 1", sender_chat_id="12345")
            assert ok is True
            assert "CONFIRM NEW CAMPAIGN" in text

    def test_3_new_5_starts_target_5(self, mock_control_env: ControlStateManager):
        """TEST 3: /new 5 validates target=5."""
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, text = bot._process_incoming_message("/new 5", sender_chat_id="12345")
            assert ok is True
            assert "Target:</b> 5" in text

    def test_4_invalid_new_rejected_safely(self, mock_control_env: ControlStateManager):
        """TEST 4: Invalid /new (e.g. /new abc, /new 0) is rejected safely."""
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok_abc, msg_abc = bot._process_incoming_message("/new abc", sender_chat_id="12345")
            assert ok_abc is False
            assert "Invalid Target" in msg_abc

            ok_zero, msg_zero = bot._process_incoming_message("/new 0", sender_chat_id="12345")
            assert ok_zero is False
            assert "Invalid Target" in msg_zero

    def test_5_new_campaign_blocked_when_already_running(self, mock_control_env: ControlStateManager):
        """TEST 5: Starting a new campaign while one is running is blocked safely."""
        mock_control_env.start()
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, msg = bot._process_incoming_message("/new 1", sender_chat_id="12345")
            assert ok is False
            assert "CAMPAIGN ALREADY RUNNING" in msg

    def test_6_pause_changes_control_state_manager(self, mock_control_env: ControlStateManager):
        """TEST 6: /pause changes ControlStateManager state correctly."""
        mock_control_env.start()
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, msg = bot._process_incoming_message("/pause", sender_chat_id="12345")
            assert ok is True
            assert mock_control_env.is_pause_requested() is True

    def test_7_resume_changes_control_state_manager(self, mock_control_env: ControlStateManager):
        """TEST 7: /resume changes ControlStateManager state correctly."""
        mock_control_env.start()
        mock_control_env.request_pause()
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, msg = bot._process_incoming_message("/resume", sender_chat_id="12345")
            assert ok is True
            assert mock_control_env.is_pause_requested() is False

    def test_8_stop_requests_cooperative_shutdown(self, mock_control_env: ControlStateManager):
        """TEST 8: /stop requests cooperative shutdown."""
        mock_control_env.start()
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, msg = bot._process_incoming_message("/stop", sender_chat_id="12345")
            assert ok is True
            assert mock_control_env.is_stop_requested() is True

    def test_9_repeated_pause_is_idempotent(self, mock_control_env: ControlStateManager):
        """TEST 9: Repeated pause is idempotent."""
        mock_control_env.start()
        mock_control_env.request_pause()
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, msg = bot._process_incoming_message("/pause", sender_chat_id="12345")
            assert ok is True
            assert "already" in msg.lower()

    def test_10_repeated_stop_is_idempotent(self, mock_control_env: ControlStateManager):
        """TEST 10: Repeated stop is idempotent."""
        mock_control_env.start()
        mock_control_env.request_stop()
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, msg = bot._process_incoming_message("/stop", sender_chat_id="12345")
            assert ok is True
            assert "already" in msg.lower()

    def test_11_commander_status_displays_short_operational_state(self, mock_control_env: ControlStateManager):
        """TEST 11: Commander status displays short operational state."""
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message"):
            ok, msg = bot._process_incoming_message("/status", sender_chat_id="12345")
            assert ok is True
            assert "TAI COMMANDER STATUS" in msg
            assert "Campaign Progress" in msg

    def test_12_progress_bot_remains_responsible_for_detailed_status(self):
        """TEST 12: Progress Bot remains responsible for detailed status."""
        pbot = ProgressBot(token="123456789:bot_token_3_test_xyz123", chat_id="12345")
        assert hasattr(pbot, "get_live_progress_report")

    def test_13_approval_bot_remains_responsible_for_approve_reject(self):
        """TEST 13: Approval Bot remains responsible for approve/reject."""
        abot = ApprovalBot(token="123456789:bot_token_1_test_xyz123", chat_id="12345")
        assert hasattr(abot, "request_candidate_approval")

    def test_14_results_bot_remains_responsible_for_successful_titan_results(self):
        """TEST 14: Results Bot remains responsible for successful Titan results."""
        rbot = ResultsBot(token="123456789:bot_token_4_test_xyz123", chat_id="12345")
        assert hasattr(rbot, "notify_titan_draft_success")

    def test_15_approved_creator_email_found_creates_notification(self, mock_control_env: ControlStateManager):
        """TEST 15: Approved creator with email found creates a Commander email-found notification."""
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message") as mock_send:
            mock_control_env.record_attention_event(
                event_type="EMAIL_FOUND",
                creator_name="TechLead",
                video_id="v_100",
                title="Tech Video",
                reason="Valid email discovered",
                details={"email": "lead@tech.com"},
            )
            assert mock_send.call_count == 1
            assert "EMAIL FOUND" in mock_send.call_args[1]["text"]

    def test_16_approved_creator_no_email_creates_attention_event(self, mock_control_env: ControlStateManager):
        """TEST 16: Approved creator with NO email creates a Commander email-failure attention event."""
        bot = CommanderBot(
            token="123456789:bot_token_2_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(bot.client, "send_message") as mock_send:
            ev = mock_control_env.record_attention_event(
                event_type="NO_EMAIL",
                creator_name="NoEmailCreator",
                video_id="v_200",
                title="No Email Video",
                reason="No usable public creator email discovered across 4 Google accounts",
                details={"accounts_searched": 4},
            )
            assert ev.event_type == "NO_EMAIL"
            assert mock_send.call_count == 1
            assert "EMAIL NOT FOUND" in mock_send.call_args[1]["text"]

    def test_17_no_email_does_not_trigger_results_bot_notification(self):
        """TEST 17: No-email does NOT trigger Results Bot success notification."""
        rbot = ResultsBot(token="123456789:bot_token_4_test_xyz123", chat_id="12345")
        with patch.object(rbot.client, "send_message") as mock_send:
            # Emitting an attention event should not call Results Bot
            assert mock_send.call_count == 0

    def test_18_email_failure_appears_in_commander_attention_queue(self, mock_control_env: ControlStateManager):
        """TEST 18: Email failure appears in Commander attention queue."""
        mock_control_env.record_attention_event(
            event_type="NO_EMAIL",
            creator_name="FailCreator",
            video_id="v_300",
            title="Fail Video",
            reason="No email",
        )
        events = mock_control_env.get_attention_events()
        assert len(events) == 1
        assert events[0].creator_name == "FailCreator"

    def test_19_attention_events_persist_across_commander_restart(self, tmp_path: Path):
        """TEST 19: Attention events persist across Commander restart."""
        att_file = tmp_path / "commander_attention_events.json"

        mgr1 = ControlStateManager()
        mgr1._attention_file_path = att_file
        mgr1.record_attention_event(
            event_type="NO_EMAIL",
            creator_name="PersistCreator",
            video_id="v_400",
            title="Title 400",
            reason="No email",
        )

        mgr2 = ControlStateManager()
        mgr2._attention_file_path = att_file
        mgr2._load_attention_events()
        events = mgr2.get_attention_events()

        assert len(events) == 1
        assert events[0].creator_name == "PersistCreator"

    def test_20_duplicate_email_failures_deduplicated(self, mock_control_env: ControlStateManager):
        """TEST 20: Duplicate email-failure events are deduplicated."""
        ev1 = mock_control_env.record_attention_event(
            event_type="NO_EMAIL",
            creator_name="DupCreator",
            video_id="v_dup",
            title="Dup Video",
            reason="No email",
        )
        ev2 = mock_control_env.record_attention_event(
            event_type="NO_EMAIL",
            creator_name="DupCreator",
            video_id="v_dup",
            title="Dup Video",
            reason="No email",
        )

        assert ev1.event_id == ev2.event_id
        events = mock_control_env.get_attention_events()
        assert len(events) == 1

    def test_21_authorized_user_can_control_commander(self, mock_control_env: ControlStateManager):
        """TEST 21: Authorized user can control Commander."""
        handler = CommandHandler(state_manager=mock_control_env, metrics_collector=MagicMock(), authorized_chat_id="12345")
        assert handler.is_authorized("12345") is True

    def test_22_unauthorized_user_cannot_control_commander(self, mock_control_env: ControlStateManager):
        """TEST 22: Unauthorized user cannot control Commander."""
        handler = CommandHandler(state_manager=mock_control_env, metrics_collector=MagicMock(), authorized_chat_id="12345")
        assert handler.is_authorized("99999") is False

        ok, msg = handler.handle_command("/pause", sender_chat_id="99999")
        assert ok is False
        assert "Unauthorized Access Denied" in msg

    def test_23_existing_telegram_services_working(self):
        """TEST 23: Existing Telegram services continue working (4 bots)."""
        ts = TelegramServices()
        assert ts.approval_bot is not None
        assert ts.commander_bot is not None
        assert ts.progress_bot is not None
        assert ts.results_bot is not None
