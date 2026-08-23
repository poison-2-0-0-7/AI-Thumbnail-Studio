"""
titan_outreach_db.py
====================

SQLite Database Manager for Titan Mail Outreach Monitoring, Team RBAC, and Presentation Layer.

Strict Database & Presentation Guarantees:
------------------------------------------
1. IST Timestamp Formatting: Presentation queries format timestamps in Asia/Kolkata (IST) via time_utils.
2. Unread Creator Replies: Tracks IMAP \\Seen flag via `is_read` column (0 = unread, 1 = read).
3. Rolling 24-Hour Sent Window: `get_sent_last_24h()` returns sent outreach within a rolling 24-hour window.
4. Persistent Awaiting Count: Calculated as sent outreach minus creators who have replied.
5. System Email Exclusion: Reliable filtering of internal/system emails (e.g. titan-tips@titan.email).
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, List, Optional, Union

from loguru import logger

from modules.config import TELEGRAM_CHAT_ID, TITAN_EMAIL

DEFAULT_DB_PATH = Path("data/titan_outreach_monitor.db")
from modules.telegram.time_utils import format_ist_timestamp, parse_to_utc_datetime

SYSTEM_EMAIL_PATTERNS = [
    "titan-tips@titan.email",
    "no-reply",
    "noreply",
    "mailer-daemon",
    "postmaster",
    "google.com",
    "titan.email",
    "support@",
    "info@titan.email",
]


def is_system_email(email_str: Optional[str]) -> bool:
    """Return True if email address or header matches system/internal notifications."""
    if not email_str:
        return False
    s = str(email_str).lower()
    return any(p in s for p in SYSTEM_EMAIL_PATTERNS)


def _extract_name_from_email_header(raw_header: Optional[str]) -> str:
    """Extract clean display name from email header."""
    if not raw_header:
        return "Unknown"

    header_str = str(raw_header).strip()
    if "<" in header_str and ">" in header_str:
        parts = header_str.split("<")
        name_part = parts[0].strip().strip('"\'')
        if name_part:
            return name_part

    if "@" in header_str:
        user_part = header_str.split("@")[0].strip('"\'')
        clean = re.sub(r'[^a-zA-Z0-9_\-\s]', ' ', user_part).strip()
        return clean.capitalize() if clean else "Creator"

    clean = re.sub(r'[^a-zA-Z0-9_\-\s]', '', header_str).strip()
    return clean if clean else "Creator"


class TitanOutreachDB:
    """SQLite Database Manager for Titan Mail Outreach Monitoring & Team RBAC."""

    def __init__(self, db_path: Optional[Union[str, Path]] = None) -> None:
        self.db_path = Path(db_path).resolve() if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        """Create tables and ensure schema migrations."""
        with self._get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS outreach_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mailbox_id TEXT NOT NULL,
                    message_id TEXT,
                    thread_id TEXT,
                    folder TEXT NOT NULL,
                    from_address TEXT,
                    to_address TEXT,
                    subject TEXT,
                    timestamp TEXT,
                    status TEXT NOT NULL,
                    creator_email TEXT,
                    video_id TEXT,
                    uid INTEGER NOT NULL,
                    uidvalidity INTEGER NOT NULL DEFAULT 1,
                    is_read INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(mailbox_id, folder, uid)
                );
                """
            )
            # Schema Migration for is_read if existing DB lacks column
            try:
                conn.execute("ALTER TABLE outreach_records ADD COLUMN is_read INTEGER DEFAULT 0;")
            except Exception:
                pass

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sync_status (
                    mailbox_id TEXT PRIMARY KEY,
                    last_sync_at TEXT NOT NULL,
                    connection_status TEXT NOT NULL,
                    last_error TEXT
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS team_members (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'MEMBER',
                    telegram_chat_id TEXT NOT NULL UNIQUE,
                    mailbox_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sent_notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mailbox_id TEXT NOT NULL,
                    message_id TEXT,
                    uid INTEGER NOT NULL,
                    notified_at TEXT NOT NULL,
                    UNIQUE(mailbox_id, uid)
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS folder_sync_state (
                    mailbox_id TEXT NOT NULL,
                    folder TEXT NOT NULL,
                    uidvalidity INTEGER NOT NULL DEFAULT 1,
                    last_uid INTEGER NOT NULL DEFAULT 0,
                    last_sync_at TEXT NOT NULL,
                    PRIMARY KEY (mailbox_id, folder)
                );
                """
            )
            conn.commit()

        # Seed default Admin and Member if team_members is empty
        self._seed_default_team_members()

    def seed_team_member(
        self,
        name: str,
        role: str,
        telegram_chat_id: str,
        mailbox_id: str,
    ) -> None:
        """Add or update a team member record."""
        now = datetime.now(timezone.utc).isoformat()
        t_id = str(telegram_chat_id).strip()
        m_id = mailbox_id.strip().lower()

        sql = """
        INSERT INTO team_members (name, role, telegram_chat_id, mailbox_id, created_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(telegram_chat_id) DO UPDATE SET
            name=excluded.name,
            role=excluded.role,
            mailbox_id=excluded.mailbox_id;
        """
        try:
            with self._get_connection() as conn:
                conn.execute(sql, (name, role.upper(), t_id, m_id, now))
                conn.commit()
        except Exception as exc:
            logger.error(f"[TITAN_DB] Failed to seed team member {name}: {exc}")

    def _seed_default_team_members(self) -> None:
        """Ensure initial Admin and default Member exist."""
        admin_chat = str(TELEGRAM_CHAT_ID).strip() if TELEGRAM_CHAT_ID else ""
        admin_email = (TITAN_EMAIL or "afsar@aithumbnailstudio.in").strip().lower()

        if admin_chat:
            self.seed_team_member(
                name="Afsar",
                role="ADMIN",
                telegram_chat_id=admin_chat,
                mailbox_id=admin_email,
            )

    def get_user_by_chat_id(self, telegram_chat_id: str) -> Optional[Dict[str, Any]]:
        """Find team member by Telegram chat ID."""
        t_id = str(telegram_chat_id).strip()
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT id, name, role, telegram_chat_id, mailbox_id FROM team_members WHERE telegram_chat_id = ?",
                (t_id,),
            ).fetchone()
            if row:
                return dict(row)

        if t_id and TELEGRAM_CHAT_ID and t_id == str(TELEGRAM_CHAT_ID).strip():
            m_id = (TITAN_EMAIL or "afsar@aithumbnailstudio.in").strip().lower()
            return {
                "id": 1,
                "name": "Afsar",
                "role": "ADMIN",
                "telegram_chat_id": t_id,
                "mailbox_id": m_id,
            }
        return None

    def get_all_team_members(self) -> List[Dict[str, Any]]:
        """Retrieve list of all registered team members."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT id, name, role, telegram_chat_id, mailbox_id FROM team_members ORDER BY id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_record(
        self,
        mailbox_id: str,
        folder: str,
        uid: int,
        uidvalidity: int = 1,
        message_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        from_address: Optional[str] = None,
        to_address: Optional[str] = None,
        subject: Optional[str] = None,
        timestamp: Optional[str] = None,
        status: str = "DRAFT",
        creator_email: Optional[str] = None,
        video_id: Optional[str] = None,
        is_read: bool = False,
    ) -> bool:
        """Atomically insert or update an outreach record."""
        now = datetime.now(timezone.utc).isoformat()
        m_id = mailbox_id.strip().lower()
        read_val = 1 if is_read else 0
        ts_val = timestamp or now

        sql = """
        INSERT INTO outreach_records (
            mailbox_id, message_id, thread_id, folder, from_address, to_address,
            subject, timestamp, status, creator_email, video_id, uid, uidvalidity,
            is_read, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(mailbox_id, folder, uid) DO UPDATE SET
            message_id=excluded.message_id,
            thread_id=excluded.thread_id,
            from_address=excluded.from_address,
            to_address=excluded.to_address,
            subject=excluded.subject,
            timestamp=excluded.timestamp,
            status=excluded.status,
            creator_email=excluded.creator_email,
            video_id=excluded.video_id,
            uidvalidity=excluded.uidvalidity,
            is_read=excluded.is_read,
            updated_at=excluded.updated_at;
        """
        try:
            with self._get_connection() as conn:
                conn.execute(
                    sql,
                    (
                        m_id,
                        message_id,
                        thread_id,
                        folder,
                        from_address,
                        to_address,
                        subject,
                        ts_val,
                        status,
                        creator_email,
                        video_id,
                        uid,
                        uidvalidity,
                        read_val,
                        now,
                        now,
                    ),
                )
                conn.commit()
            return True
        except Exception as exc:
            logger.error(f"[TITAN_DB] Failed to upsert record for {m_id} {folder} UID={uid}: {exc}")
            return False

    def reconcile_folder_uids(
        self,
        mailbox_id: str,
        status_label: str,
        active_uids: Set[int],
    ) -> int:
        """
        Reconcile local SQLite database with remote IMAP server state.
        Deletes any records for (mailbox_id, status_label) whose UID is NOT in active_uids.
        Returns the number of deleted stale records.
        """
        m_id = mailbox_id.strip().lower()
        stat = status_label.strip().upper()

        with self._get_connection() as conn:
            if not active_uids:
                cursor = conn.execute(
                    "DELETE FROM outreach_records WHERE mailbox_id = ? AND status = ?",
                    (m_id, stat),
                )
            else:
                placeholders = ",".join("?" for _ in active_uids)
                params = [m_id, stat] + list(active_uids)
                sql = f"DELETE FROM outreach_records WHERE mailbox_id = ? AND status = ? AND uid NOT IN ({placeholders})"
                cursor = conn.execute(sql, params)
            deleted_count = cursor.rowcount
            conn.commit()

            logger.info(
                f"[TITAN_DB_RECONCILE] mailbox={m_id} status={stat} "
                f"active_server_uids={len(active_uids)} pruned_stale_records={deleted_count}"
            )
            return deleted_count

    def update_sync_status(
        self,
        mailbox_id: str,
        connection_status: str = "CONNECTED",
        last_error: Optional[str] = None,
    ) -> None:
        """Update last synchronization timestamp and connection status for a mailbox."""
        now = datetime.now(timezone.utc).isoformat()
        m_id = mailbox_id.strip().lower()

        sql = """
        INSERT INTO sync_status (mailbox_id, last_sync_at, connection_status, last_error)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(mailbox_id) DO UPDATE SET
            last_sync_at=excluded.last_sync_at,
            connection_status=excluded.connection_status,
            last_error=excluded.last_error;
        """
        try:
            with self._get_connection() as conn:
                conn.execute(sql, (m_id, now, connection_status, last_error))
                conn.commit()
        except Exception as exc:
            logger.error(f"[TITAN_DB] Failed to update sync status for {m_id}: {exc}")

    def get_sync_status(self, mailbox_id: str) -> Dict[str, Any]:
        """Get last synchronization status dictionary for a mailbox."""
        m_id = mailbox_id.strip().lower()
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT last_sync_at, connection_status, last_error FROM sync_status WHERE mailbox_id = ?",
                (m_id,),
            ).fetchone()
            if row:
                return dict(row)
            return {
                "last_sync_at": "NEVER",
                "connection_status": "DISCONNECTED",
                "last_error": None,
            }

    def get_folder_sync_state(self, mailbox_id: str, folder: str) -> Dict[str, Any]:
        """Get last UID and UIDVALIDITY for a specific mailbox folder."""
        m_id = mailbox_id.strip().lower()
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT uidvalidity, last_uid, last_sync_at FROM folder_sync_state WHERE mailbox_id = ? AND folder = ?",
                (m_id, folder),
            ).fetchone()
            if row:
                return dict(row)
            return {"uidvalidity": 1, "last_uid": 0, "last_sync_at": "NEVER"}

    def update_folder_sync_state(
        self,
        mailbox_id: str,
        folder: str,
        uidvalidity: int,
        last_uid: int,
    ) -> None:
        """Update last UID and UIDVALIDITY for a specific mailbox folder."""
        m_id = mailbox_id.strip().lower()
        now = datetime.now(timezone.utc).isoformat()
        sql = """
        INSERT INTO folder_sync_state (mailbox_id, folder, uidvalidity, last_uid, last_sync_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(mailbox_id, folder) DO UPDATE SET
            uidvalidity=excluded.uidvalidity,
            last_uid=excluded.last_uid,
            last_sync_at=excluded.last_sync_at;
        """
        try:
            with self._get_connection() as conn:
                conn.execute(sql, (m_id, folder, uidvalidity, last_uid, now))
                conn.commit()
        except Exception as exc:
            logger.error(f"[TITAN_DB] Failed to update folder sync state for {m_id} {folder}: {exc}")

    def is_reply_notified(self, mailbox_id: str, uid: int) -> bool:
        """Check if notification for a specific reply UID was already sent."""
        m_id = mailbox_id.strip().lower()
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM sent_notifications WHERE mailbox_id = ? AND uid = ?",
                (m_id, uid),
            ).fetchone()
            return bool(row)

    def mark_reply_notified(self, mailbox_id: str, uid: int, message_id: Optional[str] = None) -> bool:
        """Record reply notification timestamp to prevent duplicate alerts."""
        m_id = mailbox_id.strip().lower()
        now = datetime.now(timezone.utc).isoformat()
        sql = """
        INSERT INTO sent_notifications (mailbox_id, message_id, uid, notified_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(mailbox_id, uid) DO NOTHING;
        """
        try:
            with self._get_connection() as conn:
                conn.execute(sql, (m_id, message_id, uid, now))
                conn.commit()
            return True
        except Exception as exc:
            logger.error(f"[TITAN_DB] Error marking reply notified for {m_id} UID={uid}: {exc}")
            return False

    def get_awaiting_count(self, mailbox_id: str) -> int:
        """
        Calculate persistent Awaiting Count:
        Sent outreach creators minus creators who have replied.
        Reading a reply (\Seen) does NOT make a creator appear as awaiting again!
        """
        m_id = mailbox_id.strip().lower()
        with self._get_connection() as conn:
            r_sent = conn.execute(
                "SELECT COUNT(*) FROM outreach_records WHERE mailbox_id = ? AND status = 'SENT'",
                (m_id,),
            ).fetchone()[0]

            r_replies = conn.execute(
                "SELECT COUNT(DISTINCT COALESCE(creator_email, from_address, id)) FROM outreach_records WHERE mailbox_id = ? AND status = 'REPLY'",
                (m_id,),
            ).fetchone()[0]

            r_bounces = conn.execute(
                "SELECT COUNT(*) FROM outreach_records WHERE mailbox_id = ? AND status = 'BOUNCE'",
                (m_id,),
            ).fetchone()[0]

            return max(0, r_sent - r_replies - r_bounces)

    def get_mailbox_stats(self, mailbox_id: str) -> Dict[str, Any]:
        """Compute outreach metrics for a specific mailbox_id."""
        m_id = mailbox_id.strip().lower()

        with self._get_connection() as conn:
            r_drafts = conn.execute(
                "SELECT COUNT(*) FROM outreach_records WHERE mailbox_id = ? AND status = 'DRAFT'",
                (m_id,),
            ).fetchone()[0]

            r_sent = conn.execute(
                "SELECT COUNT(*) FROM outreach_records WHERE mailbox_id = ? AND status = 'SENT'",
                (m_id,),
            ).fetchone()[0]

            # Creator replies (filtering system emails)
            rows_all_replies = conn.execute(
                "SELECT from_address, creator_email, is_read FROM outreach_records WHERE mailbox_id = ? AND status = 'REPLY'",
                (m_id,),
            ).fetchall()
            creator_replies = [r for r in rows_all_replies if not is_system_email(r["creator_email"] or r["from_address"])]
            r_replies_total = len(creator_replies)
            r_unread_replies = sum(1 for r in creator_replies if not r["is_read"])

            r_bounces = conn.execute(
                "SELECT COUNT(*) FROM outreach_records WHERE mailbox_id = ? AND status = 'BOUNCE'",
                (m_id,),
            ).fetchone()[0]

            r_awaiting = self.get_awaiting_count(m_id)
            reply_rate = (r_replies_total / r_sent * 100.0) if r_sent > 0 else 0.0

            return {
                "mailbox_id": m_id,
                "drafts": r_drafts,
                "sent": r_sent,
                "replies": r_unread_replies,
                "unread_replies": r_unread_replies,
                "replies_total": r_replies_total,
                "awaiting_response": r_awaiting,
                "bounces": r_bounces,
                "reply_rate_percent": round(reply_rate, 1),
            }

    def get_bounces_list(self, mailbox_id: str) -> List[Dict[str, Any]]:
        """Retrieve bounced outreach messages."""
        m_id = mailbox_id.strip().lower()
        sql = "SELECT from_address, to_address, creator_email, timestamp, uid FROM outreach_records WHERE mailbox_id = ? AND status = 'BOUNCE' ORDER BY id DESC"
        with self._get_connection() as conn:
            rows = conn.execute(sql, (m_id,)).fetchall()
            result = []
            for r in rows:
                c_name = _extract_name_from_email_header(r["to_address"] or r["creator_email"])
                result.append({
                    "creator_name": c_name,
                    "bounce_time": r["timestamp"],
                    "uid": r["uid"],
                })
            return result

    def get_creator_replies(self, mailbox_id: str) -> List[Dict[str, Any]]:
        """Retrieve creator replies for a mailbox (alias for backward compatibility)."""
        return self.get_unread_creator_replies(mailbox_id)

    def get_awaiting_list(self, mailbox_id: str) -> List[Dict[str, Any]]:
        """Retrieve creators awaiting response (alias for backward compatibility)."""
        m_id = mailbox_id.strip().lower()
        sql = "SELECT to_address, creator_email, timestamp FROM outreach_records WHERE mailbox_id = ? AND status = 'SENT' ORDER BY id DESC"
        with self._get_connection() as conn:
            rows = conn.execute(sql, (m_id,)).fetchall()
            replied_emails = {
                (r["creator_email"] or "").lower()
                for r in conn.execute("SELECT creator_email FROM outreach_records WHERE mailbox_id = ? AND status = 'REPLY'", (m_id,)).fetchall()
            }
            res = []
            for r in rows:
                c_email = (r["creator_email"] or r["to_address"] or "").lower()
                if c_email and c_email not in replied_emails:
                    res.append({
                        "creator_name": _extract_name_from_email_header(r["to_address"]),
                        "sent_time": r["timestamp"],
                    })
            return res

    def get_unread_creator_replies(self, mailbox_id: str) -> List[Dict[str, Any]]:
        """
        Retrieve ONLY unread creator replies for a specific mailbox.
        Excludes Titan/system emails and read (\Seen) replies.
        """
        m_id = mailbox_id.strip().lower()
        sql = """
        SELECT from_address, creator_email, subject, timestamp, uid, is_read
        FROM outreach_records
        WHERE mailbox_id = ? AND status = 'REPLY' AND is_read = 0
        ORDER BY id DESC
        """
        with self._get_connection() as conn:
            rows = conn.execute(sql, (m_id,)).fetchall()
            result = []
            for r in rows:
                c_email = r["creator_email"] or r["from_address"] or ""
                if is_system_email(c_email) or is_system_email(r["from_address"]):
                    continue

                c_name = _extract_name_from_email_header(r["from_address"])
                time_fmt = format_ist_timestamp(r["timestamp"])

                result.append({
                    "creator_name": c_name,
                    "creator_email": c_email,
                    "reply_time_fmt": time_fmt,
                    "raw_timestamp": r["timestamp"],
                    "uid": r["uid"],
                })
            return result

    def get_drafts_list(self, mailbox_id: str) -> List[Dict[str, Any]]:
        """Retrieve unsent Titan drafts showing minimal sender display names."""
        m_id = mailbox_id.strip().lower()
        sql = """
        SELECT to_address, creator_email, subject, timestamp, uid
        FROM outreach_records
        WHERE mailbox_id = ? AND status = 'DRAFT'
        ORDER BY id DESC
        """
        with self._get_connection() as conn:
            rows = conn.execute(sql, (m_id,)).fetchall()
            result = []
            for r in rows:
                raw_recipient = r["to_address"] or r["creator_email"] or ""
                c_name = _extract_name_from_email_header(raw_recipient)
                result.append({
                    "creator_name": c_name,
                    "uid": r["uid"],
                })
            return result

    def get_sent_last_24h(self, mailbox_id: str) -> List[Dict[str, Any]]:
        """
        Retrieve emails sent within a rolling 24-hour window.
        Format: Name — Time (IST).
        """
        m_id = mailbox_id.strip().lower()
        sql = """
        SELECT to_address, creator_email, subject, timestamp, uid
        FROM outreach_records
        WHERE mailbox_id = ? AND status = 'SENT'
        ORDER BY id DESC
        """
        now_utc = datetime.now(timezone.utc)
        with self._get_connection() as conn:
            rows = conn.execute(sql, (m_id,)).fetchall()
            result = []
            for r in rows:
                dt_utc = parse_to_utc_datetime(r["timestamp"])
                # Filter rolling 24h window (86400 seconds)
                if dt_utc and (now_utc - dt_utc).total_seconds() <= 86400:
                    c_name = _extract_name_from_email_header(r["to_address"] or r["creator_email"])
                    time_fmt = format_ist_timestamp(r["timestamp"])
                    result.append({
                        "creator_name": c_name,
                        "sent_time_fmt": time_fmt,
                        "raw_timestamp": r["timestamp"],
                        "uid": r["uid"],
                    })
            return result

    def get_recent_activity(self, mailbox_id: str) -> Dict[str, List[Dict[str, Any]]]:
        """
        Retrieve exactly up to 2 latest Drafts + 2 latest Sent (within 24h) + 2 latest unread creator Replies.
        """
        m_id = mailbox_id.strip().lower()

        # 2 Latest Drafts
        drafts = self.get_drafts_list(m_id)[:2]

        # 2 Latest Sent (strictly within 24h)
        sent = self.get_sent_last_24h(m_id)[:2]

        # 2 Latest Replies (strictly unread creator replies)
        replies = self.get_unread_creator_replies(m_id)[:2]

        return {
            "drafts": drafts,
            "sent": sent,
            "replies": replies,
        }

    def get_team_overview(self) -> Dict[str, Any]:
        """Compute aggregate team outreach metrics across all registered mailboxes."""
        members = self.get_all_team_members()

        total_sent = 0
        total_replies = 0
        total_drafts = 0
        total_awaiting = 0
        total_bounces = 0
        member_stats = []

        for m in members:
            m_id = m["mailbox_id"]
            st = self.get_mailbox_stats(m_id)

            total_sent += st["sent"]
            total_replies += st["unread_replies"]
            total_drafts += st["drafts"]
            total_awaiting += st["awaiting_response"]
            total_bounces += st["bounces"]

            member_stats.append({
                "name": m["name"],
                "role": m["role"],
                "mailbox_id": m_id,
                "sent": st["sent"],
                "unread_replies": st["unread_replies"],
                "drafts": st["drafts"],
                "awaiting": st["awaiting_response"],
                "bounces": st["bounces"],
            })

        return {
            "total_sent": total_sent,
            "total_replies": total_replies,
            "total_drafts": total_drafts,
            "total_awaiting": total_awaiting,
            "total_bounces": total_bounces,
            "members": member_stats,
        }
