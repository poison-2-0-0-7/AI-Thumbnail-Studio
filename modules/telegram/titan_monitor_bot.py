"""
titan_monitor_bot.py
====================

Read-Only Telegram Titan Outreach Monitor Bot with Instant Caching & IST Formatting.

Master Requirements Enforcement:
--------------------------------
1. Timezone: Asia/Kolkata (IST) human-friendly timestamps ("Today, 12:25 PM", "Yesterday, 8:42 PM").
2. Instant UX: Sub-second cached response with non-blocking background refresh & in-place message edit.
3. Help Command: Zero IMAP traffic, instant response.
4. Stats: Displays 💬 Unread Replies count (excluding read replies).
5. Replies: Displays ONLY currently UNREAD creator replies ("1. Name — Time").
6. Drafts: Extremely minimal ("Total: N\n\n1. Name\n2. Name").
7. Sent: Displays ONLY emails sent within rolling 24-hour window ("1. Name — Time").
8. Awaiting: Displays COUNT ONLY ("Total: 480").
9. Recent: Contains EXACTLY 2 Drafts + 2 Sent + 2 Replies.
10. Mailbox: IST formatted timestamp ("Last successful sync: Today, 12:25 PM").
11. Security: Strictly READ-ONLY (Zero SMTP, zero write, zero delete).
"""

from __future__ import annotations

import html
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.config import (
    TELEGRAM_CHAT_ID,
    TELEGRAM_MONITOR_BOT_TOKEN,
    TELEGRAM_MONITOR_ENABLED,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
    TITAN_MONITOR_POLL_INTERVAL_SECONDS,
)
from modules.telegram.client import TelegramClient
from modules.telegram.time_utils import format_ist_timestamp, format_telegram_datetime
from modules.telegram.titan_imap_watcher import TitanIMAPWatcher
from modules.telegram.titan_outreach_db import TitanOutreachDB

SYNC_STALE_THRESHOLD_SECONDS = 30.0


class TitanMonitorBot:
    """Read-Only Telegram Titan Outreach Monitoring & Reporting Bot."""

    def __init__(
        self,
        token: Optional[str] = None,
        chat_id: Optional[Union[str, int]] = None,
        mailbox_email: Optional[str] = None,
        mailbox_password: Optional[str] = None,
        db: Optional[TitanOutreachDB] = None,
    ) -> None:
        self.token = (token or TELEGRAM_MONITOR_BOT_TOKEN).strip()
        self.chat_id = str(chat_id or TELEGRAM_CHAT_ID).strip()
        self.mailbox_email = (mailbox_email or os.getenv("TITAN_EMAIL") or TITAN_EMAIL).strip().lower()
        self.mailbox_password = mailbox_password or os.getenv("TITAN_PASSWORD") or ""

        self.client = TelegramClient(token=self.token)
        self.db = db or TitanOutreachDB()

        # Ensure seed team members exist
        self.db._seed_default_team_members()

        self.watcher = TitanIMAPWatcher(
            mailbox_email=self.mailbox_email,
            mailbox_password=self.mailbox_password,
            db=self.db,
            on_reply_callback=self.notify_new_reply,
        )

        self._running = False
        self._last_offset: Optional[int] = None

    @property
    def is_configured(self) -> bool:
        return bool(self.client.is_configured and self.chat_id and self.mailbox_email)

    def get_reply_keyboard(self, role: str = "MEMBER") -> Dict[str, Any]:
        """
        Generate Telegram reply keyboard layout.
        MEMBER: 9 buttons, 5 rows.
        ADMIN: 10 buttons, 5 rows (includes 👥 Team).
        """
        r_upper = role.upper()
        if r_upper == "ADMIN":
            keyboard = [
                [{"text": "📊 Stats"}, {"text": "💬 Replies"}],
                [{"text": "📝 Drafts"}, {"text": "📤 Sent"}],
                [{"text": "🔄 Sync"}, {"text": "⚠️ Bounces"}],
                [{"text": "📋 Recent"}, {"text": "📬 Mailbox"}],
                [{"text": "👥 Team"}, {"text": "❓ Help"}],
            ]
        else:
            keyboard = [
                [{"text": "📊 Stats"}, {"text": "💬 Replies"}],
                [{"text": "📝 Drafts"}, {"text": "📤 Sent"}],
                [{"text": "🔄 Sync"}, {"text": "⚠️ Bounces"}],
                [{"text": "📋 Recent"}, {"text": "📬 Mailbox"}],
                [{"text": "❓ Help"}],
            ]
        return {"keyboard": keyboard, "resize_keyboard": True}

    def _is_sync_stale(self, mailbox_id: str) -> bool:
        """Check if Titan IMAP synchronization status is older than threshold."""
        sync_info = self.db.get_sync_status(mailbox_id)
        last_sync = sync_info.get("last_sync_at")
        if not last_sync or last_sync == "NEVER":
            return True
        try:
            dt = datetime.fromisoformat(last_sync)
            now = datetime.now(timezone.utc)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (now - dt).total_seconds() > SYNC_STALE_THRESHOLD_SECONDS
        except Exception:
            return True

    def format_stats_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format 📊 Stats message using IST formatting."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        stats = self.db.get_mailbox_stats(m_target)
        m_id = html.escape(stats["mailbox_id"])
        sync_info = self.db.get_sync_status(m_target)
        last_sync_fmt = format_ist_timestamp(sync_info.get("last_sync_at"))

        body = (
            f"📊 <b>OUTREACH STATS</b>\n"
            f"Mailbox: <code>{m_id}</code>\n\n"
            f"📤 <b>Sent:</b> {stats['sent']}\n"
            f"💬 <b>Unread Replies:</b> {stats['unread_replies']}\n"
            f"📝 <b>Drafts:</b> {stats['drafts']}\n"
            f"⏳ <b>Awaiting Response:</b> {stats['awaiting_response']}\n"
            f"⚠️ <b>Bounces:</b> {stats['bounces']}\n"
            f"📈 <b>Reply Rate:</b> {stats['reply_rate_percent']}%\n\n"
            f"🕐 <b>Last synchronized:</b> <code>{html.escape(last_sync_fmt)}</code>"
        )
        if sync_notice:
            body += f"\n\n{sync_notice}"
        return error_header + body

    def format_replies_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format 💬 Replies message showing ONLY currently unread creator replies."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        unread_replies = self.db.get_unread_creator_replies(m_target)

        lines = ["💬 <b>CREATOR REPLIES</b>\n"]

        if not unread_replies:
            lines.append("No unread creator replies.")
        else:
            for idx, r in enumerate(unread_replies, 1):
                name = html.escape(str(r["creator_name"]))
                t_str = html.escape(str(r["reply_time_fmt"]))
                lines.append(f"{idx}. {name} — {t_str}")

        if sync_notice:
            lines.append(f"\n{sync_notice}")

        return error_header + "\n".join(lines)

    def format_drafts_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format 📝 Drafts message with minimal display name listing."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        drafts = self.db.get_drafts_list(m_target)

        lines = [f"📝 <b>DRAFTS</b>\n\n<b>Total:</b> {len(drafts)}"]

        if drafts:
            lines.append("")
            for idx, d in enumerate(drafts, 1):
                name = html.escape(str(d["creator_name"]))
                lines.append(f"{idx}. {name}\n")

        if sync_notice:
            lines.append(f"\n{sync_notice}")

        return error_header + "\n".join(lines)

    def format_sent_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format 📤 Sent message showing ONLY emails sent within rolling 24-hour window."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        sent_items = self.db.get_sent_last_24h(m_target)
        m_id = html.escape(m_target)

        lines = [f"📤 <b>SENT</b>\nMailbox: <code>{m_id}</code>\n\n<b>Total:</b> {len(sent_items)}"]

        if sent_items:
            lines.append("")
            for idx, s in enumerate(sent_items, 1):
                name = html.escape(str(s["creator_name"]))
                t_str = html.escape(str(s["sent_time_fmt"]))
                lines.append(f"{idx}. {name} — {t_str}")

        if sync_notice:
            lines.append(f"\n{sync_notice}")

        return error_header + "\n".join(lines)

    def format_awaiting_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format ⏳ Awaiting message showing COUNT ONLY."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        count = self.db.get_awaiting_count(m_target)
        m_id = html.escape(m_target)

        lines = [
            f"⏳ <b>AWAITING RESPONSE</b>\n",
            f"Mailbox: <code>{m_id}</code>\n",
            f"<b>Total:</b> {count}",
        ]

        if sync_notice:
            lines.append(f"\n{sync_notice}")

        return error_header + "\n".join(lines)

    def format_bounces_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format ⚠️ Bounces message."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        bounces = self.db.get_bounces_list(m_target)
        m_id = html.escape(m_target)

        lines = [f"⚠️ <b>BOUNCES</b>\nMailbox: <code>{m_id}</code>\n\n<b>Total:</b> {len(bounces)}"]

        if not bounces:
            lines.append("\nNo bounced outreach detected.")
        else:
            lines.append("")
            for idx, b in enumerate(bounces, 1):
                name = html.escape(str(b["creator_name"]))
                t_str = html.escape(format_ist_timestamp(b["bounce_time"]))
                lines.append(f"{idx}. {name} — {t_str}")

        if sync_notice:
            lines.append(f"\n{sync_notice}")

        return error_header + "\n".join(lines)

    def format_recent_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format 📋 Recent message with exactly 2 Drafts + 2 Sent + 2 Replies."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        recent_data = self.db.get_recent_activity(m_target)
        m_id = html.escape(m_target)

        lines = [f"📋 <b>RECENT OUTREACH ACTIVITY</b>\nMailbox: <code>{m_id}</code>\n"]

        # 1. Drafts (max 2)
        lines.append("📝 <b>DRAFTS</b>")
        if not recent_data["drafts"]:
            lines.append("None")
        else:
            for idx, d in enumerate(recent_data["drafts"], 1):
                name = html.escape(str(d["creator_name"]))
                t_str = d.get("draft_time_fmt")
                if t_str:
                    lines.append(f"{idx}. {name} — {html.escape(str(t_str))}")
                else:
                    lines.append(f"{idx}. {name}")
        lines.append("")

        # 2. Sent (max 2)
        lines.append("📤 <b>SENT</b>")
        if not recent_data["sent"]:
            lines.append("None")
        else:
            for idx, s in enumerate(recent_data["sent"], 1):
                name = html.escape(str(s["creator_name"]))
                t_str = html.escape(str(s["sent_time_fmt"]))
                lines.append(f"{idx}. {name} — {t_str}")
        lines.append("")

        # 3. Replies (max 2)
        lines.append("💬 <b>REPLIES</b>")
        if not recent_data["replies"]:
            lines.append("None")
        else:
            for idx, r in enumerate(recent_data["replies"], 1):
                name = html.escape(str(r["creator_name"]))
                t_str = html.escape(str(r["reply_time_fmt"]))
                lines.append(f"{idx}. {name} — {t_str}")

        if sync_notice:
            lines.append(f"\n{sync_notice}")

        return error_header + "\n".join(lines)

    def format_mailbox_message(self, mailbox_id: Optional[str] = None, error_header: str = "", sync_notice: str = "") -> str:
        """Format 📬 Mailbox message using IST timestamp formatting."""
        m_target = (mailbox_id or self.mailbox_email).strip().lower()
        sync_info = self.db.get_sync_status(m_target)
        m_id = html.escape(m_target)
        status_text = html.escape(sync_info.get("connection_status", "UNKNOWN"))
        last_sync_fmt = html.escape(format_ist_timestamp(sync_info.get("last_sync_at")))

        icon = "🟢" if status_text in ("CONNECTED", "SUCCESS") else "🔴"

        body = (
            f"📬 <b>TITAN MAILBOX STATUS</b>\n\n"
            f"<b>Email:</b> <code>{m_id}</code>\n"
            f"<b>Status:</b> {icon} {status_text}\n"
            f"<b>IMAP Server:</b> <code>{TITAN_IMAP_HOST}:{TITAN_IMAP_PORT}</code>\n"
            f"<b>Last successful sync:</b> <code>{last_sync_fmt}</code>"
        )
        if sync_notice:
            body += f"\n\n{sync_notice}"
        return error_header + body

    def format_help_message(self) -> str:
        """
        Format ❓ Help user guide message.
        INSTANT: Zero Titan IMAP synchronization.
        """
        return (
            f"🤖 <b>TITAN OUTREACH MONITOR BOT</b>\n\n"
            f"Read-Only Titan Mail outreach monitor for <code>{html.escape(self.mailbox_email)}</code>.\n\n"
            f"<b>Button Guide:</b>\n"
            f"📊 <b>Stats:</b> Overall outreach statistics & unread replies\n"
            f"💬 <b>Replies:</b> Currently unread creator replies\n"
            f"📝 <b>Drafts:</b> Unsent drafts waiting for manual review\n"
            f"📤 <b>Sent:</b> Outreach sent within last 24 hours\n"
            f"🔄 <b>Sync:</b> Force a fresh read-only synchronization with Titan Mail\n"
            f"⚠️ <b>Bounces:</b> Bounced / failed emails\n"
            f"📋 <b>Recent:</b> 2 Drafts + 2 Sent + 2 Replies breakdown\n"
            f"📬 <b>Mailbox:</b> Mailbox connection status (IST time)\n"
            f"👥 <b>Team:</b> Team aggregate overview (Admin only)\n"
            f"❓ <b>Help:</b> Show this user manual\n\n"
            f"🔒 <b>SECURITY MANDATE:</b> This bot is STRICTLY READ-ONLY. It cannot send, modify, or delete emails or drafts."
        )

    def format_team_message(self, error_header: str = "", sync_notice: str = "") -> str:
        """Format 👥 Team overview message (ADMIN ONLY)."""
        overview = self.db.get_team_overview()

        lines = [
            f"👥 <b>TEAM OVERVIEW</b>\n",
            f"📤 <b>Total Sent:</b> {overview['total_sent']}",
            f"💬 <b>Unread Replies:</b> {overview['total_replies']}",
            f"📝 <b>Total Drafts:</b> {overview['total_drafts']}",
            f"⏳ <b>Total Awaiting:</b> {overview['total_awaiting']}",
            f"⚠️ <b>Total Bounces:</b> {overview['total_bounces']}\n",
        ]

        for m in overview["members"]:
            name = html.escape(m["name"])
            role = html.escape(m["role"])
            m_id = html.escape(m["mailbox_id"])
            lines.append(
                f"👤 <b>{name}</b> ({role})\n"
                f"<b>Mailbox:</b> <code>{m_id}</code>\n"
                f"📤 Sent: {m['sent']} | 💬 Unread: {m['unread_replies']} | 📝 Drafts: {m['drafts']} | ⏳ Awaiting: {m['awaiting']} | ⚠️ Bounces: {m['bounces']}\n"
            )

        if sync_notice:
            lines.append(f"\n{sync_notice}")

        return error_header + "\n".join(lines)

    def notify_new_reply(self, reply_info: Dict[str, Any]) -> None:
        """Send deduplicated Telegram reply notifications with IST timestamps."""
        mailbox_id = str(reply_info.get("mailbox", self.mailbox_email)).strip().lower()
        uid = int(reply_info.get("uid", 0))
        msg_id = reply_info.get("message_id")

        if uid > 0 and self.db.is_reply_notified(mailbox_id, uid):
            logger.info(f"[TITAN_BOT] Reply notification for {mailbox_id} UID={uid} already sent, skipping duplicate.")
            return

        c_name = html.escape(str(reply_info.get("creator_name") or reply_info.get("creator_email") or "Unknown Creator"))
        c_email = html.escape(str(reply_info.get("creator_email", "Unknown")))
        rec_at = html.escape(format_ist_timestamp(reply_info.get("received_at")))

        all_members = self.db.get_all_team_members()
        owner = next((m for m in all_members if m["mailbox_id"].strip().lower() == mailbox_id), None)
        owner_name = html.escape(owner["name"]) if owner else "Team Member"
        owner_chat = owner["telegram_chat_id"] if owner else self.chat_id

        # 1. Notify Mailbox Owner
        owner_msg = (
            f"🔔 <b>NEW CREATOR REPLY</b>\n\n"
            f"👤 <b>{c_name}</b>\n"
            f"📧 <code>{c_email}</code>\n"
            f"🕐 <code>{rec_at}</code>\n"
        )
        if owner_chat and self.client.is_configured:
            self.client.send_message(chat_id=owner_chat, text=owner_msg)

        # 2. Notify ADMIN Users
        admin_members = [m for m in all_members if m["role"] == "ADMIN"]
        if not admin_members and self.chat_id:
            admin_members = [{"name": "Afsar", "telegram_chat_id": self.chat_id}]

        for admin in admin_members:
            a_chat = admin["telegram_chat_id"]
            if a_chat and a_chat != owner_chat and self.client.is_configured:
                admin_msg = (
                    f"🔔 <b>NEW CREATOR REPLY</b>\n\n"
                    f"👤 <b>{c_name}</b>\n"
                    f"📧 <code>{c_email}</code>\n\n"
                    f"👥 <b>Assigned to:</b> {owner_name}\n"
                    f"📬 <b>Mailbox:</b> <code>{html.escape(mailbox_id)}</code>\n"
                    f"🕐 <code>{rec_at}</code>\n"
                )
                self.client.send_message(chat_id=a_chat, text=admin_msg)

        if uid > 0:
            self.db.mark_reply_notified(mailbox_id, uid, msg_id)

    def process_command(self, text: str, user_chat_id: str) -> Tuple[Optional[str], Optional[Dict[str, Any]], bool]:
        """
        Process incoming text/command from Telegram user INSTANTLY using SQLite cache.
        Returns tuple: (reply_text, keyboard_reply_markup, needs_bg_refresh: bool).
        """
        logger.info(f"[TELEGRAM_RUNTIME] Update received: chat_id={user_chat_id} text='{text}'")

        user = self.db.get_user_by_chat_id(user_chat_id)

        # Enforce authorized chat check
        if not user and str(user_chat_id).strip() != self.chat_id:
            logger.warning(f"[TELEGRAM_RUNTIME] Authorized: NO (chat_id={user_chat_id} rejected)")
            return (
                "⚠️ <b>Access Denied:</b> You are not authorized to access the Titan Outreach Monitor.",
                None,
                False,
            )

        user_role = user["role"] if user else "ADMIN"
        mailbox_id = user["mailbox_id"] if user else self.mailbox_email
        user_name = user["name"] if user else "Admin"
        logger.info(f"[TELEGRAM_RUNTIME] Authorized: YES (user='{user_name}' role='{user_role}' mailbox='{mailbox_id}')")

        markup = self.get_reply_keyboard(user_role)
        raw_cmd = text.strip()
        clean_text = raw_cmd.lower()
        cmd_token = raw_cmd.split()[0].lower() if raw_cmd.startswith("/") else clean_text

        # /help or ❓ Help is INSTANT with zero IMAP sync
        if cmd_token == "/help" or "help" in clean_text or "❓" in clean_text:
            logger.info("[UI_TRACE] screen=HELP handler=process_command formatter=format_help_message")
            return self.format_help_message(), markup, False

        # Check if background sync is needed for data commands
        is_stale = self._is_sync_stale(mailbox_id)
        sync_notice = "🔄 <i>Updating Titan data...</i>" if is_stale else ""

        if cmd_token in ("/stats", "/start") or "stats" in clean_text or "📊" in clean_text:
            res_text = self.format_stats_message(mailbox_id, sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=STATS handler=process_command data_function=get_mailbox_stats formatter=format_stats_message")
            return res_text, markup, is_stale

        elif cmd_token == "/replies" or "replies" in clean_text or "💬" in clean_text:
            res_text = self.format_replies_message(mailbox_id, sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=REPLIES handler=process_command data_function=get_unread_creator_replies formatter=format_replies_message")
            return res_text, markup, is_stale

        elif cmd_token == "/drafts" or "drafts" in clean_text or "📝" in clean_text:
            res_text = self.format_drafts_message(mailbox_id, sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=DRAFTS handler=process_command data_function=get_drafts_list formatter=format_drafts_message")
            return res_text, markup, is_stale

        elif cmd_token == "/sent" or "sent" in clean_text or "📤" in clean_text:
            res_text = self.format_sent_message(mailbox_id, sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=SENT handler=process_command data_function=get_sent_last_24h formatter=format_sent_message")
            return res_text, markup, is_stale

        elif cmd_token in ("/sync", "sync") or "sync" in clean_text or "🔄" in clean_text:
            if self.watcher.is_sync_in_progress(mailbox_id):
                logger.info(f"[UI_TRACE] screen=SYNC handler=process_command state=ALREADY_IN_PROGRESS")
                return (
                    f"🔄 <b>SYNC ALREADY IN PROGRESS</b>\n\n"
                    f"<b>Mailbox:</b> <code>{html.escape(mailbox_id)}</code>\n\n"
                    f"Please wait for the current synchronization to finish.",
                    markup,
                    False,
                )

            logger.info(f"[UI_TRACE] screen=SYNC handler=process_command state=STARTING_SYNC")
            initial_text = (
                f"🔄 <b>SYNCING TITAN MAIL...</b>\n\n"
                f"<b>Mailbox:</b> <code>{html.escape(mailbox_id)}</code>"
            )
            return initial_text, markup, True

        elif cmd_token == "/bounces" or "bounces" in clean_text or "⚠️" in clean_text:
            res_text = self.format_bounces_message(mailbox_id, sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=BOUNCES handler=process_command data_function=get_bounces_list formatter=format_bounces_message")
            return res_text, markup, is_stale

        elif cmd_token == "/recent" or "recent" in clean_text or "📋" in clean_text:
            res_text = self.format_recent_message(mailbox_id, sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=RECENT handler=process_command data_function=get_recent_activity formatter=format_recent_message")
            return res_text, markup, is_stale

        elif cmd_token == "/mailbox" or "mailbox" in clean_text or "📬" in clean_text:
            res_text = self.format_mailbox_message(mailbox_id, sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=MAILBOX handler=process_command data_function=get_sync_status formatter=format_mailbox_message")
            return res_text, markup, is_stale

        elif cmd_token == "/team" or "team" in clean_text or "👥" in clean_text:
            if user_role != "ADMIN":
                return "⚠️ <b>Access Denied:</b> Admin privileges required to view team metrics.", markup, False
            res_text = self.format_team_message(sync_notice=sync_notice)
            logger.info(f"[UI_TRACE] screen=TEAM handler=process_command data_function=get_team_overview formatter=format_team_message")
            return res_text, markup, is_stale

        else:
            logger.info(f"[TELEGRAM_RUNTIME] Handler matched: Unrecognized ('{raw_cmd}')")
            return f"Unrecognized command '{html.escape(raw_cmd)}'. Tap a button below or type /help.", markup, False

    def _bg_sync_and_edit_message(
        self,
        chat_id: str,
        message_id: int,
        raw_text: str,
        user_chat_id: str,
    ) -> None:
        """
        Background task: Runs IMAP sync and edits the sent Telegram message in-place when done.
        """
        user = self.db.get_user_by_chat_id(user_chat_id)
        mailbox_id = user["mailbox_id"] if user else self.mailbox_email
        user_role = user["role"] if user else "ADMIN"
        markup = self.get_reply_keyboard(user_role)

        logger.info(f"[TELEGRAM_RUNTIME] Background sync starting for message_id={message_id}...")
        sync_res = self.watcher.sync_mailbox()

        raw_cmd = raw_text.strip()
        clean_text = raw_cmd.lower()
        cmd_token = raw_cmd.split()[0].lower() if raw_cmd.startswith("/") else clean_text

        err_header = ""
        if sync_res.get("status") != "SUCCESS":
            failed_stage = sync_res.get("failed_stage", "sync")
            err_msg = sync_res.get("error", "Unknown synchronization error")
            sync_info = self.db.get_sync_status(mailbox_id)
            last_sync_fmt = format_telegram_datetime(sync_info.get("last_sync_at"))
            logger.warning(f"[TELEGRAM_RUNTIME] Background sync FAIL (stage='{failed_stage}' reason='{err_msg}')")
            err_header = (
                f"❌ <b>TITAN SYNC FAILED</b>\n\n"
                f"<b>Mailbox:</b> <code>{html.escape(mailbox_id)}</code>\n"
                f"<b>Stage:</b> <code>{html.escape(str(failed_stage))}</code>\n"
                f"<b>Reason:</b> <code>{html.escape(str(err_msg))}</code>\n\n"
                f"<b>Last successful sync:</b> <code>{html.escape(last_sync_fmt)}</code>\n\n"
                f"⚠️ <i>Data shown below may not be current.</i>\n\n"
            )
        else:
            logger.info("[TELEGRAM_RUNTIME] Background sync SUCCESS — updating Telegram message...")

        # Re-format text with fresh data from DB
        if cmd_token in ("/sync", "sync") or "sync" in clean_text or "🔄" in clean_text:
            if sync_res.get("status") == "SUCCESS":
                sync_info = self.db.get_sync_status(mailbox_id)
                last_sync_fmt = format_telegram_datetime(sync_info.get("last_sync_at"))
                updated_text = (
                    f"✅ <b>SYNC COMPLETE</b>\n\n"
                    f"<b>Mailbox:</b> <code>{html.escape(mailbox_id)}</code>\n"
                    f"<b>Last synchronized:</b> <code>{html.escape(last_sync_fmt)}</code>"
                )
            else:
                failed_stage = sync_res.get("failed_stage", "sync")
                err_msg = sync_res.get("error", "Unknown synchronization error")
                sync_info = self.db.get_sync_status(mailbox_id)
                last_sync_fmt = format_telegram_datetime(sync_info.get("last_sync_at"))
                updated_text = (
                    f"❌ <b>TITAN SYNC FAILED</b>\n\n"
                    f"<b>Mailbox:</b> <code>{html.escape(mailbox_id)}</code>\n"
                    f"<b>Stage:</b> <code>{html.escape(str(failed_stage))}</code>\n"
                    f"<b>Reason:</b> <code>{html.escape(str(err_msg))}</code>\n\n"
                    f"<b>Last successful sync:</b> <code>{html.escape(last_sync_fmt)}</code>\n\n"
                    f"⚠️ <i>Data shown below may not be current.</i>"
                )
        elif cmd_token in ("/stats", "/start") or "stats" in clean_text or "📊" in clean_text:
            updated_text = self.format_stats_message(mailbox_id, err_header)
        elif cmd_token == "/replies" or "replies" in clean_text or "💬" in clean_text:
            updated_text = self.format_replies_message(mailbox_id, err_header)
        elif cmd_token == "/drafts" or "drafts" in clean_text or "📝" in clean_text:
            updated_text = self.format_drafts_message(mailbox_id, err_header)
        elif cmd_token == "/sent" or "sent" in clean_text or "📤" in clean_text:
            updated_text = self.format_sent_message(mailbox_id, err_header)
        elif cmd_token == "/bounces" or "bounces" in clean_text or "⚠️" in clean_text:
            updated_text = self.format_bounces_message(mailbox_id, err_header)
        elif cmd_token == "/recent" or "recent" in clean_text or "📋" in clean_text:
            updated_text = self.format_recent_message(mailbox_id, err_header)
        elif cmd_token == "/mailbox" or "mailbox" in clean_text or "📬" in clean_text:
            updated_text = self.format_mailbox_message(mailbox_id, err_header)
        elif cmd_token == "/team" or "team" in clean_text or "👥" in clean_text:
            updated_text = self.format_team_message(err_header)
        else:
            return

        self.client.edit_message_text(chat_id=chat_id, message_id=message_id, text=updated_text, reply_markup=markup)

    def poll_updates_once(self, spawn_bg_threads: bool = True) -> int:
        """Poll and process a single batch of Telegram updates instantly."""
        if not self.is_configured:
            return 0

        try:
            updates = self.client.get_updates(offset=self._last_offset, limit=50, timeout=2)
        except Exception as exc:
            logger.error(f"[TELEGRAM_RUNTIME] Exception getting updates: {exc}")
            return 0

        count = 0
        for u in updates:
            upd_id = u.get("update_id")
            if upd_id is not None:
                self._last_offset = upd_id + 1

            msg = u.get("message") or u.get("edited_message")
            if not msg:
                continue

            text = msg.get("text", "")
            chat = msg.get("chat", {})
            u_chat_id = str(chat.get("id", ""))

            if text:
                try:
                    resp_text, markup, needs_bg_refresh = self.process_command(text, u_chat_id)
                    if resp_text:
                        send_res = self.client.send_message(chat_id=u_chat_id, text=resp_text, reply_markup=markup)
                        status_code = send_res.get("status_code", 0)
                        is_ok = send_res.get("ok", False)
                        err = send_res.get("error")
                        logger.info(f"[TELEGRAM_RUNTIME] sendMessage: HTTP status={status_code} ok={is_ok} error='{err}'")

                        # If background refresh is needed, trigger non-blocking thread to sync and edit message
                        if spawn_bg_threads and needs_bg_refresh and is_ok and send_res.get("result"):
                            msg_id = send_res["result"].get("message_id")
                            if msg_id:
                                threading.Thread(
                                    target=self._bg_sync_and_edit_message,
                                    args=(u_chat_id, msg_id, text, u_chat_id),
                                    daemon=True,
                                ).start()

                    count += 1
                except Exception as exc:
                    logger.error(f"[TELEGRAM_RUNTIME] Exception processing update text '{text}': {exc}")

        return count
