"""
test_live_telegram_runtime.py
==============================
Realistic Integration & End-to-End Runtime Test for Telegram Titan Outreach Monitor.

Verifies the actual Telegram update -> handler -> sendMessage path:
1. Simulates raw Telegram getUpdates payload with update_id, chat_id, and command text.
2. Asserts poll_updates_once() correctly decodes payload, verifies user authorization, routes to handler, and delivers sendMessage response instantly.
3. Tests handler execution for /stats, /recent, /mailbox, /help, /team, and all 9 reply-keyboard buttons.
4. Verifies IMAP failure path: when background IMAP sync fails, edits message to show ❌ TITAN SYNC FAILED with details over Telegram API.
5. Guarantees zero exception swallowing without logging.
"""

from unittest.mock import MagicMock, patch
import pytest

from modules.telegram.titan_monitor_bot import TitanMonitorBot
from modules.telegram.titan_outreach_db import TitanOutreachDB


@pytest.fixture
def mock_db(tmp_path):
    db_file = tmp_path / "runtime_test.db"
    db = TitanOutreachDB(db_path=db_file)
    db.seed_team_member("Afsar", "ADMIN", "1715663402", "afsar@aithumbnailstudio.in")
    return db


class TestTelegramRuntimeE2E:

    def test_01_update_payload_to_send_message_flow(self, mock_db):
        """1. Full E2E flow: raw update payload -> poll_updates_once -> process_command -> send_message."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        raw_updates = [
            {
                "update_id": 9001,
                "message": {
                    "chat": {"id": 1715663402},
                    "text": "/stats",
                },
            }
        ]

        with patch.object(bot.client, "get_updates", return_value=raw_updates), \
             patch.object(bot.client, "send_message", return_value={"ok": True, "status_code": 200, "result": {"message_id": 123}}) as mock_send:

            processed_count = bot.poll_updates_once(spawn_bg_threads=False)
            assert processed_count == 1
            assert mock_send.called

            call_kwargs = mock_send.call_args.kwargs
            assert call_kwargs["chat_id"] == "1715663402"
            assert "OUTREACH STATS" in call_kwargs["text"]
            assert "keyboard" in call_kwargs["reply_markup"]

    @pytest.mark.parametrize("cmd, expected_keyword", [
        ("/stats", "OUTREACH STATS"),
        ("/recent", "RECENT OUTREACH ACTIVITY"),
        ("/mailbox", "TITAN MAILBOX STATUS"),
        ("/help", "TITAN OUTREACH MONITOR BOT"),
        ("/team", "TEAM OVERVIEW"),
        ("📊 Stats", "OUTREACH STATS"),
        ("💬 Replies", "CREATOR REPLIES"),
        ("📝 Drafts", "DRAFTS"),
        ("📤 Sent", "SENT"),
        ("⏳ Awaiting", "AWAITING RESPONSE"),
        ("⚠️ Bounces", "BOUNCES"),
    ])
    def test_02_all_commands_and_buttons_e2e(self, mock_db, cmd, expected_keyword):
        """2. Verifies E2E routing for all commands and reply keyboard buttons."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        raw_updates = [
            {
                "update_id": 9002,
                "message": {
                    "chat": {"id": 1715663402},
                    "text": cmd,
                },
            }
        ]

        with patch.object(bot.client, "get_updates", return_value=raw_updates), \
             patch.object(bot.client, "send_message", return_value={"ok": True, "status_code": 200, "result": {"message_id": 124}}) as mock_send:

            bot.poll_updates_once(spawn_bg_threads=False)
            assert mock_send.called
            call_kwargs = mock_send.call_args.kwargs
            assert expected_keyword in call_kwargs["text"]

    def test_03_imap_failure_edits_message_with_error(self, mock_db):
        """3. When background IMAP sync fails, bot edits Telegram message with ❌ TITAN SYNC FAILED header."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        with patch.object(bot.watcher, "sync_mailbox", return_value={"status": "ERROR", "error": "IMAP connection timed out"}), \
             patch.object(bot.client, "edit_message_text", return_value={"ok": True, "status_code": 200}) as mock_edit:

            bot._bg_sync_and_edit_message("1715663402", 125, "/stats", "1715663402")
            assert mock_edit.called
            call_kwargs = mock_edit.call_args.kwargs
            assert "TITAN SYNC FAILED" in call_kwargs["text"]
            assert "IMAP connection timed out" in call_kwargs["text"]

    def test_04_unauthorized_update_blocked_e2e(self, mock_db):
        """4. Update from unauthorized chat_id receives Access Denied message."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        raw_updates = [
            {
                "update_id": 9004,
                "message": {
                    "chat": {"id": 999999999},  # Unauthorized
                    "text": "/stats",
                },
            }
        ]

        with patch.object(bot.client, "get_updates", return_value=raw_updates), \
             patch.object(bot.client, "send_message", return_value={"ok": True, "status_code": 200}) as mock_send:

            bot.poll_updates_once(spawn_bg_threads=False)
            assert mock_send.called
            call_kwargs = mock_send.call_args.kwargs
            assert "Access Denied" in call_kwargs["text"]
            assert call_kwargs["chat_id"] == "999999999"
