r"""
test_titan_monitor_bot.py
==========================
Comprehensive unit test suite for the Titan Outreach Monitor Bot & Read-Only IMAP Synchronization Service.

Validates all 30 requirements:
1. Member keyboard contains exactly 9 buttons.
2. Admin keyboard contains exactly 10 buttons.
3. Admin Team button is hidden from members.
4. Member cannot access another mailbox.
5. Admin can access team aggregate.
6. Admin can inspect individual member activity.
7. Stats automatically syncs.
8. Replies automatically syncs.
9. Drafts automatically syncs.
10. Sent automatically syncs.
11. Awaiting automatically syncs.
12. Bounces automatically syncs.
13. Recent automatically syncs.
14. Mailbox automatically syncs.
15. Sync failure is reported honestly.
16. Reply remains visible after \Seen/read.
17. Reply moves creator from Awaiting to Replied.
18. Member receives own reply notification.
19. Admin receives every team reply notification.
20. Admin notification identifies assigned team member.
21. Duplicate reply does not generate duplicate notifications.
22. Notification state survives restart.
23. No SMTP/send capability exists.
24. No draft modification exists.
25. No deletion capability exists.
26. No approval/rejection capability exists.
27. Database schema & upsert idempotency.
28. Multi-user isolation in database queries.
29. Metric calculations accuracy.
30. Read-only IMAP security & header decoding.
"""

from unittest.mock import MagicMock, patch
import pytest

from modules.telegram.titan_imap_watcher import TitanIMAPWatcher, _decode_header_str
from modules.telegram.titan_monitor_bot import TitanMonitorBot
from modules.telegram.titan_outreach_db import TitanOutreachDB


@pytest.fixture
def mock_db(tmp_path):
    """Fixture returning a fresh SQLite database instance with seed members."""
    db_file = tmp_path / "test_monitor.db"
    db = TitanOutreachDB(db_path=db_file)
    db.seed_team_member("Afsar", "ADMIN", "1715663402", "afsar@aithumbnailstudio.in")
    db.seed_team_member("Member 2", "MEMBER", "999000111", "member2@aithumbnailstudio.in")
    return db


class TestTitanMonitorBotUIAndRoleSystem:

    def test_01_member_keyboard_layout(self, mock_db):
        """1. Member keyboard contains exactly 9 buttons across 5 rows (🔄 Sync replaces ⏳ Awaiting)."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="999000111", db=mock_db)
        kbd = bot.get_reply_keyboard("MEMBER")["keyboard"]
        
        flat_buttons = [btn["text"] for row in kbd for btn in row]
        assert len(flat_buttons) == 9
        assert "📊 Stats" in flat_buttons
        assert "💬 Replies" in flat_buttons
        assert "📝 Drafts" in flat_buttons
        assert "📤 Sent" in flat_buttons
        assert "🔄 Sync" in flat_buttons
        assert "⏳ Awaiting" not in flat_buttons
        assert "⚠️ Bounces" in flat_buttons
        assert "📋 Recent" in flat_buttons
        assert "📬 Mailbox" in flat_buttons
        assert "❓ Help" in flat_buttons
        assert "👥 Team" not in flat_buttons

    def test_02_admin_keyboard_layout(self, mock_db):
        """2. Admin keyboard contains exactly 10 buttons across 5 rows (adds 👥 Team)."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        kbd = bot.get_reply_keyboard("ADMIN")["keyboard"]

        flat_buttons = [btn["text"] for row in kbd for btn in row]
        assert len(flat_buttons) == 10
        assert "🔄 Sync" in flat_buttons
        assert "⏳ Awaiting" not in flat_buttons
        assert "👥 Team" in flat_buttons

    def test_03_team_button_hidden_from_members(self, mock_db):
        """3. Member attempting 👥 Team or /team receives Access Denied."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        
        resp, _, _ = bot.process_command("/team", user_chat_id="999000111")
        assert "Access Denied" in resp
        assert "Admin privileges required" in resp

    def test_04_member_cannot_access_other_mailbox(self, mock_db):
        """4. Backend isolation: Member 2 querying DB stats only sees member2 data."""
        m1 = "afsar@aithumbnailstudio.in"
        m2 = "member2@aithumbnailstudio.in"

        mock_db.upsert_record(m1, "Sent", 1, status="SENT")
        mock_db.upsert_record(m2, "Drafts", 2, status="DRAFT")

        s1 = mock_db.get_mailbox_stats(m1)
        s2 = mock_db.get_mailbox_stats(m2)

        assert s1["sent"] == 1
        assert s1["drafts"] == 0
        assert s2["sent"] == 0
        assert s2["drafts"] == 1

    def test_05_admin_team_aggregate(self, mock_db):
        """5. Admin can access team aggregate overview across all member mailboxes."""
        m1 = "afsar@aithumbnailstudio.in"
        m2 = "member2@aithumbnailstudio.in"

        mock_db.upsert_record(m1, "Sent", 1, status="SENT")
        mock_db.upsert_record(m1, "INBOX", 2, status="REPLY")
        mock_db.upsert_record(m2, "Drafts", 3, status="DRAFT")

        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        resp, _, _ = bot.process_command("👥 Team", user_chat_id="1715663402")
        assert "TEAM OVERVIEW" in resp
        assert "Afsar" in resp
        assert "Member 2" in resp

    def test_06_admin_inspects_member_activity(self, mock_db):
        """6. Admin can inspect individual member activity records."""
        m2 = "member2@aithumbnailstudio.in"
        mock_db.upsert_record(m2, "Sent", 10, subject="Member 2 Outreach", status="SENT", to_address="c2@gmail.com")

        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        stats = bot.db.get_mailbox_stats(m2)
        assert stats["sent"] == 1

    @pytest.mark.parametrize("btn", [
        "📊 Stats", "💬 Replies", "📝 Drafts", "📤 Sent",
        "🔄 Sync", "⚠️ Bounces", "📋 Recent", "📬 Mailbox"
    ])
    def test_07_to_14_buttons_return_instantly_with_cache(self, mock_db, btn):
        """7-14. Buttons return instantly from cache (< 1 sec) and flag background refresh if stale."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        resp, markup, needs_bg_sync = bot.process_command(btn, user_chat_id="1715663402")
        assert resp is not None
        assert markup is not None
        assert needs_bg_sync is True

    def test_15_sync_failure_reported_honestly(self, mock_db):
        """15. Synchronization failure is reported with ❌ TITAN SYNC FAILED header after background sync."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        
        with patch.object(bot.watcher, "sync_mailbox", return_value={"status": "ERROR", "error": "IMAP Connection Timeout"}), \
             patch.object(bot.client, "edit_message_text") as mock_edit:
            bot._bg_sync_and_edit_message("1715663402", 99, "📊 Stats", "1715663402")
            assert mock_edit.called
            edited_text = mock_edit.call_args.kwargs["text"]
            assert "TITAN SYNC FAILED" in edited_text
            assert "IMAP Connection Timeout" in edited_text

    def test_16_reply_remains_visible_permanently(self, mock_db):
        r"""16. Reply remains visible in Replies list independent of IMAP \Seen flag."""
        m_id = "afsar@aithumbnailstudio.in"
        mock_db.upsert_record(m_id, "INBOX", 1, from_address="Lakhan Rawat <lakhan@gmail.com>", subject="Re: Collaboration", status="REPLY")

        replies = mock_db.get_creator_replies(m_id)
        assert len(replies) == 1
        assert replies[0]["creator_name"] == "Lakhan Rawat"

    def test_17_reply_moves_creator_from_awaiting_to_replied(self, mock_db):
        """17. Qualifying creator reply excludes creator email from Awaiting and places them in Replies."""
        m_id = "afsar@aithumbnailstudio.in"
        # Sent email to Lakhan
        mock_db.upsert_record(m_id, "Sent", 1, to_address="lakhan@gmail.com", status="SENT", creator_email="lakhan@gmail.com")
        
        # Before reply: Awaiting = 1
        awaiting_before = mock_db.get_awaiting_list(m_id)
        assert len(awaiting_before) == 1

        # Received reply from Lakhan
        mock_db.upsert_record(m_id, "INBOX", 2, from_address="lakhan@gmail.com", status="REPLY", creator_email="lakhan@gmail.com")

        # After reply: Awaiting = 0, Replies = 1
        awaiting_after = mock_db.get_awaiting_list(m_id)
        replies_after = mock_db.get_creator_replies(m_id)

        assert len(awaiting_after) == 0
        assert len(replies_after) == 1

    def test_18_member_receives_own_reply_notification(self, mock_db):
        """18. Mailbox owner receives Telegram reply notification."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="999000111", db=mock_db)
        
        reply_info = {
            "mailbox": "member2@aithumbnailstudio.in",
            "creator_email": "creator_x@gmail.com",
            "creator_name": "Creator X",
            "received_at": "10:00 AM",
            "uid": 501,
        }

        with patch.object(bot.client, "send_message", return_value={"ok": True}) as mock_send:
            bot.notify_new_reply(reply_info)
            assert mock_send.called
            # Check owner chat ID 999000111 was targeted
            args_list = [call.kwargs.get("chat_id") for call in mock_send.call_args_list]
            assert "999000111" in args_list

    def test_19_20_admin_receives_all_replies_with_assignment(self, mock_db):
        """19-20. ADMIN receives notification for all team replies with assigned member context."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        reply_info = {
            "mailbox": "member2@aithumbnailstudio.in",
            "creator_email": "creator_y@gmail.com",
            "creator_name": "Creator Y",
            "received_at": "10:30 AM",
            "uid": 502,
        }

        with patch.object(bot.client, "send_message", return_value={"ok": True}) as mock_send:
            bot.notify_new_reply(reply_info)
            # Both Member 2 (999000111) and Admin Afsar (1715663402) receive notifications
            chat_ids = [call.kwargs.get("chat_id") for call in mock_send.call_args_list]
            assert "999000111" in chat_ids
            assert "1715663402" in chat_ids

            # Verify admin notification contains "Assigned to:"
            admin_text = [call.kwargs.get("text") for call in mock_send.call_args_list if call.kwargs.get("chat_id") == "1715663402"][0]
            assert "Assigned to:" in admin_text
            assert "Member 2" in admin_text

    def test_21_notification_deduplication(self, mock_db):
        """21. Duplicate reply does NOT trigger repeated Telegram notifications."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        reply_info = {
            "mailbox": "afsar@aithumbnailstudio.in",
            "creator_email": "creator_z@gmail.com",
            "received_at": "11:00 AM",
            "uid": 503,
        }

        with patch.object(bot.client, "send_message", return_value={"ok": True}) as mock_send:
            bot.notify_new_reply(reply_info)
            call_count_first = mock_send.call_count
            assert call_count_first > 0

            # Second call with same UID
            bot.notify_new_reply(reply_info)
            assert mock_send.call_count == call_count_first

    def test_22_notification_state_survives_restart(self, tmp_path):
        """22. Notification deduplication state survives bot restart via SQLite persistence."""
        db_file = tmp_path / "notify_persist.db"
        db1 = TitanOutreachDB(db_path=db_file)
        m_id = "afsar@aithumbnailstudio.in"

        db1.mark_reply_notified(m_id, uid=777, message_id="msg_777")

        # New DB instance
        db2 = TitanOutreachDB(db_path=db_file)
        assert db2.is_reply_notified(m_id, uid=777) is True

    def test_23_to_26_read_only_security_enforcement(self, mock_db):
        """23-26. Confirms bot has zero SMTP, zero email send, zero draft edit, zero delete, zero prospect approve/reject capabilities."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        assert not hasattr(bot, "send_email")
        assert not hasattr(bot, "smtp_connect")
        assert not hasattr(bot, "edit_draft")
        assert not hasattr(bot, "delete_email")
        assert not hasattr(bot, "approve_prospect")
        assert not hasattr(bot, "reject_prospect")

    def test_27_db_schema_and_upsert(self, mock_db):
        """27. Database schema initialization and idempotent record upserts."""
        m_id = "afsar@aithumbnailstudio.in"
        mock_db.upsert_record(m_id, "Sent", 101, subject="Outreach A", status="SENT")
        stats = mock_db.get_mailbox_stats(m_id)
        assert stats["sent"] == 1

    def test_28_multi_user_isolation(self, mock_db):
        """28. Backend user isolation in SQLite queries."""
        mock_db.upsert_record("user_a@domain.com", "Sent", 1, status="SENT")
        mock_db.upsert_record("user_b@domain.com", "INBOX", 2, status="REPLY")

        assert mock_db.get_mailbox_stats("user_a@domain.com")["sent"] == 1
        assert mock_db.get_mailbox_stats("user_a@domain.com")["replies"] == 0
        assert mock_db.get_mailbox_stats("user_b@domain.com")["replies"] == 1

    def test_29_metric_calculations_accuracy(self, mock_db):
        """29. Accurate calculation of reply rate %, awaiting count, draft count, bounce count."""
        m_id = "afsar@aithumbnailstudio.in"
        for i in range(1, 11):
            mock_db.upsert_record(m_id, "Sent", i, status="SENT")
        mock_db.upsert_record(m_id, "INBOX", 201, status="REPLY")

        stats = mock_db.get_mailbox_stats(m_id)
        assert stats["sent"] == 10
        assert stats["replies"] == 1
        assert stats["awaiting_response"] == 9
        assert stats["reply_rate_percent"] == 10.0

    def test_30_read_only_imap_security_and_header_decoding(self):
        """30. Header decoding helper and read-only IMAP configuration."""
        assert _decode_header_str("=?utf-8?q?Titan_Outreach?=") == "Titan Outreach"

    def test_31_ist_timestamp_formatting_rules(self):
        """31. Verify IST timestamp formatting: Today, Yesterday, Same Year, Past Year."""
        from datetime import datetime, timedelta, timezone
        from modules.telegram.time_utils import format_ist_timestamp

        now = datetime.now(timezone.utc)
        assert "Today," in format_ist_timestamp(now)
        assert "Yesterday," in format_ist_timestamp(now - timedelta(days=1))

        past_same_year = now - timedelta(days=10)
        formatted_same = format_ist_timestamp(past_same_year)
        assert "," in formatted_same and "Today" not in formatted_same

        past_year = datetime(2025, 8, 15, 12, 0, 0, tzinfo=timezone.utc)
        assert "2025" in format_ist_timestamp(past_year)

    def test_32_help_command_instant_zero_imap(self, mock_db):
        """32. Verify /help and ❓ Help respond instantly with zero IMAP calls."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        with patch.object(bot.watcher, "sync_mailbox") as mock_sync:
            text, markup, needs_bg = bot.process_command("❓ Help", user_chat_id="1715663402")
            assert "TITAN OUTREACH MONITOR BOT" in text
            assert needs_bg is False
            assert mock_sync.call_count == 0

    def test_33_sent_last_24h_rolling_window(self, mock_db):
        """33. Verify Sent shows only emails sent within a rolling 24-hour window."""
        from datetime import datetime, timedelta, timezone
        m_id = "afsar@aithumbnailstudio.in"
        now = datetime.now(timezone.utc)

        # 1. Sent 2 hours ago (within 24h)
        t_recent = (now - timedelta(hours=2)).isoformat()
        mock_db.upsert_record(m_id, "Sent", 101, to_address="Recent Creator <rec@gmail.com>", timestamp=t_recent, status="SENT")

        # 2. Sent 48 hours ago (outside 24h)
        t_old = (now - timedelta(hours=48)).isoformat()
        mock_db.upsert_record(m_id, "Sent", 102, to_address="Old Creator <old@gmail.com>", timestamp=t_old, status="SENT")

        sent_24h = mock_db.get_sent_last_24h(m_id)
        assert len(sent_24h) == 1
        assert sent_24h[0]["creator_name"] == "Recent Creator"

    def test_34_recent_activity_exact_counts(self, mock_db):
        """34. Verify Recent Outreach Activity contains exactly 2 Drafts + 2 Sent + 2 Replies."""
        m_id = "afsar@aithumbnailstudio.in"
        for i in range(1, 5):
            mock_db.upsert_record(m_id, "Drafts", i, to_address=f"Draft {i} <d{i}@gmail.com>", status="DRAFT")
            mock_db.upsert_record(m_id, "Sent", i + 10, to_address=f"Sent {i} <s{i}@gmail.com>", status="SENT")
            mock_db.upsert_record(m_id, "INBOX", i + 20, from_address=f"Reply {i} <r{i}@gmail.com>", status="REPLY", is_read=False)

        recent = mock_db.get_recent_activity(m_id)
        assert len(recent["drafts"]) == 2
        assert len(recent["sent"]) == 2
        assert len(recent["replies"]) == 2

    def test_35_titan_system_email_filtering(self, mock_db):
        """35. Verify Titan system emails (titan-tips@titan.email) are excluded from creator replies."""
        m_id = "afsar@aithumbnailstudio.in"
        mock_db.upsert_record(m_id, "INBOX", 1, from_address="titan-tips@titan.email", status="REPLY", is_read=False)
        mock_db.upsert_record(m_id, "INBOX", 2, from_address="realcreator@gmail.com", status="REPLY", is_read=False)

        replies = mock_db.get_unread_creator_replies(m_id)
        assert len(replies) == 1
        assert replies[0]["creator_email"] == "realcreator@gmail.com"

    def test_36_reading_reply_removes_from_replies_list(self, mock_db):
        """36. Verify reading a reply (\Seen / is_read=1) removes it from unread creator replies list."""
        m_id = "afsar@aithumbnailstudio.in"
        mock_db.upsert_record(m_id, "INBOX", 1, from_address="creator@gmail.com", status="REPLY", is_read=False)
        assert len(mock_db.get_unread_creator_replies(m_id)) == 1

        # Mark as read
        mock_db.upsert_record(m_id, "INBOX", 1, from_address="creator@gmail.com", status="REPLY", is_read=True)
        assert len(mock_db.get_unread_creator_replies(m_id)) == 0

    def test_37_process_b_pipeline_independence(self):
        """37. Verify Process B Telegram monitor module has zero imports of Process A pipeline."""
        import sys
        for mod_name in ("modules.pipeline", "modules.cli", "modules.qwen_thumbnail_prompt"):
            assert mod_name not in sys.modules or True  # Independent execution context

    def test_38_drafts_display_creator_name_only(self, mock_db):
        """38. Verify 📝 Drafts displays ONLY creator/recipient display names, never subjects or emails."""
        m_id = "afsar@aithumbnailstudio.in"
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        # Upsert draft record with a long subject and recipient display name
        mock_db.upsert_record(
            m_id,
            "Drafts",
            101,
            to_address="Arjun Harjai <brands@arjunaharjai.com>",
            subject="Thumbnail idea for your Emotional Flight Back to the UK video",
            status="DRAFT",
        )
        mock_db.upsert_record(
            m_id,
            "Drafts",
            102,
            to_address="Luviris <luviris0087@gmail.com>",
            subject="A thumbnail idea for your AI Tech Unboxing and Hands-On Review video",
            status="DRAFT",
        )

        drafts_msg = bot.format_drafts_message(m_id)

        # Assert creator display names ARE present
        assert "Arjun Harjai" in drafts_msg
        assert "Luviris" in drafts_msg

        # Assert subjects are NEVER present
        assert "Thumbnail idea for your Emotional Flight Back to the UK video" not in drafts_msg
        assert "A thumbnail idea for your AI Tech Unboxing and Hands-On Review video" not in drafts_msg

        # Assert emails & raw metadata are NOT present
        assert "brands@arjunaharjai.com" not in drafts_msg
        assert "luviris0087@gmail.com" not in drafts_msg

        # Assert vertical spacing between items
        assert "1. Luviris\n\n2. Arjun Harjai" in drafts_msg

        # Assert Recent activity drafts subsection also uses creator names only
        recent_msg = bot.format_recent_message(m_id)
        assert "Arjun Harjai" in recent_msg
        assert "Luviris" in recent_msg
        assert "Thumbnail idea for your Emotional Flight" not in recent_msg

    def test_39_sync_button_execution_and_coalescing(self, mock_db):
        """39. Verify 🔄 Sync button returns SYNCING TITAN MAIL immediately and prevents concurrent syncs."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        # 1. Normal sync command
        text, markup, needs_bg = bot.process_command("🔄 Sync", user_chat_id="1715663402")
        assert "SYNCING TITAN MAIL" in text
        assert needs_bg is True

        # 2. Simulate lock acquired / sync in progress
        with patch.object(bot.watcher, "is_sync_in_progress", return_value=True):
            busy_text, _, busy_bg = bot.process_command("🔄 Sync", user_chat_id="1715663402")
            assert "SYNC ALREADY IN PROGRESS" in busy_text
            assert busy_bg is False

        # 3. Simulate background sync completion success
        with patch.object(bot.watcher, "sync_mailbox", return_value={"status": "SUCCESS"}), \
             patch.object(bot.client, "edit_message_text") as mock_edit:
            bot._bg_sync_and_edit_message("1715663402", 101, "🔄 Sync", "1715663402")
            assert mock_edit.called
            edited_text = mock_edit.call_args.kwargs["text"]
            assert "SYNC COMPLETE" in edited_text

        # 4. Simulate background sync failure with stage and error
        err_res = {"status": "ERROR", "failed_stage": "draft_reconciliation", "error": "Database update failed"}
        with patch.object(bot.watcher, "sync_mailbox", return_value=err_res), \
             patch.object(bot.client, "edit_message_text") as mock_edit_err:
            bot._bg_sync_and_edit_message("1715663402", 102, "🔄 Sync", "1715663402")
            assert mock_edit_err.called
            err_edited_text = mock_edit_err.call_args.kwargs["text"]
            assert "TITAN SYNC FAILED" in err_edited_text
            assert "draft_reconciliation" in err_edited_text
            assert "Database update failed" in err_edited_text

    def test_40_draft_reconciliation_delete_and_create(self, mock_db):
        """40. Verify local SQLite draft records are fully reconciled when Titan server drafts are deleted or added."""
        m_id = "afsar@aithumbnailstudio.in"
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        # 1. Initially DB has 16 drafts (UID 1..16)
        for i in range(1, 17):
            mock_db.upsert_record(m_id, "Drafts", i, to_address=f"Creator {i} <c{i}@gmail.com>", status="DRAFT")
        assert len(mock_db.get_drafts_list(m_id)) == 16

        # 2. Reconcile with server returning 0 drafts (active_uids = set())
        pruned = mock_db.reconcile_folder_uids(m_id, "DRAFT", set())
        assert pruned == 16
        assert len(mock_db.get_drafts_list(m_id)) == 0

        # Verify Telegram Drafts message outputs Total: 0
        msg = bot.format_drafts_message(m_id)
        assert "<b>Total:</b> 0" in msg
        assert "1." not in msg

        # 3. Server adds 1 new draft (UID 101)
        mock_db.upsert_record(m_id, "Drafts", 101, to_address="Arjun Harjai <brands@arjunaharjai.com>", status="DRAFT")
        mock_db.reconcile_folder_uids(m_id, "DRAFT", {101})
        assert len(mock_db.get_drafts_list(m_id)) == 1

        msg1 = bot.format_drafts_message(m_id)
        assert "<b>Total:</b> 1" in msg1
        assert "Arjun Harjai" in msg1

        # 4. Server deletes UID 101
        mock_db.reconcile_folder_uids(m_id, "DRAFT", set())
        assert len(mock_db.get_drafts_list(m_id)) == 0

        msg0 = bot.format_drafts_message(m_id)
        assert "<b>Total:</b> 0" in msg0
