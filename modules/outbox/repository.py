"""
modules/outbox/repository.py
============================
Thread-safe SQLite WAL repository for the Durable Outbox Ledger.
Strictly implements TAI Rebuild V3.4.2 specifications:
- Invariant 6: Outbox durability committed to SQLite WAL schema.
- Invariant 13: Atomic drafting lease with concurrency protection.
- Invariant 14: 64-bit UTC integer millisecond timestamps.
- Invariant 15: Lease heartbeat renewal with strict pre-expiration validation.
- Invariant 16: Monotonic lease_epoch and fencing_token gating all state mutations.
- Invariant 18: Atomic conditional recovery query.
- Invariant 19: Authoritative ambiguous append outcome handling (APPEND_OUTCOME_UNRESOLVED).
- Invariant 20 & 21: Positive UID and active mailbox UIDVALIDITY enforcement.
"""

from __future__ import annotations

import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from modules.outbox.models import (
    DraftingSubstate,
    OutboxRecord,
    OutboxStatus,
)


OUTBOX_DDL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS outbox_jobs (
    outreach_identity_key TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL,
    creator_id TEXT NOT NULL,
    video_id TEXT NOT NULL,
    creator_name TEXT NOT NULL,
    channel_email TEXT NOT NULL,
    video_title TEXT NOT NULL,
    video_url TEXT NOT NULL,
    canonical_thumbnail_path TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL,
    sha256_checksum TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'PENDING', 'RELAYED', 'DRAFTING', 'COMPLETED', 'FAILED',
        'APPEND_OUTCOME_UNRESOLVED', 'MANUAL_REVIEW_REQUIRED'
    )),
    lease_epoch INTEGER NOT NULL DEFAULT 0,
    fencing_token TEXT,
    lease_worker_id TEXT,
    lease_token TEXT,
    lease_created_at_ms INTEGER,
    lease_expires_at_ms INTEGER,
    lease_renewed_at_ms INTEGER,
    drafting_substate TEXT CHECK(drafting_substate IN (
        'SUBSTATE_CLAIMED',
        'SUBSTATE_PRE_LOOKUP',
        'SUBSTATE_APPENDING',
        'SUBSTATE_APPEND_ACKNOWLEDGED',
        'SUBSTATE_VERIFYING',
        'SUBSTATE_FINALIZED'
    )),
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    mailbox_name TEXT,
    mailbox_uidvalidity INTEGER,
    verified_draft_uid TEXT,
    reconciliation_attempts INTEGER NOT NULL DEFAULT 0,
    reconciliation_last_checked_at_ms INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_message TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_outbox_identity 
    ON outbox_jobs(outreach_identity_key);

CREATE INDEX IF NOT EXISTS idx_outbox_lease_ms 
    ON outbox_jobs(status, lease_expires_at_ms);

CREATE INDEX IF NOT EXISTS idx_outbox_creator_video 
    ON outbox_jobs(creator_id, video_id);
"""


class OutboxRepository:
    """
    SQLite WAL repository implementing durable outbox operations.
    Thread-safe connection lifecycle with 30s busy timeout.
    """

    def __init__(self, db_path: str = "data/runtime/outbox.db"):
        self.db_path = str(Path(db_path).resolve())
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.init_db()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init_db(self) -> None:
        """Initializes database schema and WAL mode."""
        with sqlite3.connect(self.db_path, timeout=30.0) as conn:
            conn.executescript(OUTBOX_DDL)

    def insert_job(self, record: OutboxRecord) -> bool:
        """
        Inserts a newly completed thumbnail into the outbox ledger.
        Fails if outreach_identity_key already exists.
        """
        sql = """
        INSERT INTO outbox_jobs (
            outreach_identity_key, campaign_id, creator_id, video_id,
            creator_name, channel_email, video_title, video_url,
            canonical_thumbnail_path, file_size_bytes, sha256_checksum,
            status, lease_epoch, fencing_token, lease_worker_id, lease_token,
            lease_created_at_ms, lease_expires_at_ms, lease_renewed_at_ms,
            drafting_substate, retry_count, max_retries, mailbox_name,
            mailbox_uidvalidity, verified_draft_uid, reconciliation_attempts,
            reconciliation_last_checked_at_ms, created_at, updated_at, error_message
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?
        )
        """
        try:
            with self.get_connection() as conn:
                conn.execute(sql, (
                    record.outreach_identity_key, record.campaign_id, record.creator_id, record.video_id,
                    record.creator_name, record.channel_email, record.video_title, record.video_url,
                    record.canonical_thumbnail_path, record.file_size_bytes, record.sha256_checksum,
                    record.status, record.lease_epoch, record.fencing_token, record.lease_worker_id, record.lease_token,
                    record.lease_created_at_ms, record.lease_expires_at_ms, record.lease_renewed_at_ms,
                    record.drafting_substate, record.retry_count, record.max_retries, record.mailbox_name,
                    record.mailbox_uidvalidity, record.verified_draft_uid, record.reconciliation_attempts,
                    record.reconciliation_last_checked_at_ms, record.created_at, record.updated_at, record.error_message
                ))
            return True
        except sqlite3.IntegrityError:
            return False

    def acquire_drafting_lease(
        self,
        outreach_identity_key: str,
        worker_id: str,
        lease_duration_ms: int = 60000,
        now_ms: Optional[int] = None,
    ) -> Optional[Tuple[str, str, int, int]]:
        """
        Atomically acquires a drafting lease for an outreach identity (Invariants 13, 14, 16).
        Only claims jobs that are PENDING/RELAYED or DRAFTING with lease_expires_at_ms <= now_ms.
        Returns: (lease_token, fencing_token, lease_epoch, lease_expires_at_ms) on success, or None.
        """
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        expires_at_ms = now_ms + lease_duration_ms
        lease_token = f"lease_{uuid.uuid4().hex[:12]}"
        nonce = uuid.uuid4().hex[:8]

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE outbox_jobs
                SET status = 'DRAFTING',
                    drafting_substate = 'SUBSTATE_CLAIMED',
                    lease_epoch = lease_epoch + 1,
                    lease_worker_id = ?,
                    lease_token = ?,
                    lease_created_at_ms = ?,
                    lease_renewed_at_ms = ?,
                    lease_expires_at_ms = ?,
                    fencing_token = 'fence_epoch_' || (lease_epoch + 1) || '_' || ? || '_' || ?,
                    updated_at = datetime('now')
                WHERE outreach_identity_key = ?
                  AND (
                      status IN ('PENDING', 'RELAYED')
                      OR (status = 'DRAFTING' AND lease_expires_at_ms <= ?)
                  )
            """, (
                worker_id, lease_token, now_ms, now_ms, expires_at_ms,
                worker_id, nonce, outreach_identity_key, now_ms
            ))

            if cursor.rowcount == 1:
                cursor.execute("""
                    SELECT lease_token, fencing_token, lease_epoch, lease_expires_at_ms
                    FROM outbox_jobs WHERE outreach_identity_key = ?
                """, (outreach_identity_key,))
                row = cursor.fetchone()
                if row:
                    return (row["lease_token"], row["fencing_token"], int(row["lease_epoch"]), int(row["lease_expires_at_ms"]))
            return None

    def renew_drafting_lease(
        self,
        outreach_identity_key: str,
        worker_id: str,
        lease_token: str,
        fencing_token: str,
        extension_ms: int = 60000,
        now_ms: Optional[int] = None,
    ) -> bool:
        """
        Atomically renews a drafting lease heartbeat (Invariant 15 & 38).
        Strict pre-expiration boundary: requires lease_expires_at_ms > now_ms.
        Bans silent renewals of expired leases.
        """
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        new_expires_at_ms = now_ms + extension_ms

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE outbox_jobs
                SET lease_expires_at_ms = ?,
                    lease_renewed_at_ms = ?,
                    updated_at = datetime('now')
                WHERE outreach_identity_key = ?
                  AND lease_token = ?
                  AND lease_worker_id = ?
                  AND fencing_token = ?
                  AND lease_expires_at_ms > ?
            """, (
                new_expires_at_ms, now_ms, outreach_identity_key,
                lease_token, worker_id, fencing_token, now_ms
            ))
            return cursor.rowcount == 1

    def update_drafting_substate(
        self,
        outreach_identity_key: str,
        fencing_token: str,
        new_substate: str,
        worker_id: Optional[str] = None,
        lease_token: Optional[str] = None,
        now_ms: Optional[int] = None,
    ) -> bool:
        """
        Updates drafting_substate protected by monotonic fencing token and active lease (Invariants 14, 16).
        P1 Correction: Requires unexpired lease ownership (lease_expires_at_ms > now_ms)
        at transaction boundary. Rejects commits from expired or fenced workers.
        """
        if now_ms is None:
            now_ms = int(time.time() * 1000)

        sql = """
            UPDATE outbox_jobs
            SET drafting_substate = ?,
                updated_at = datetime('now')
            WHERE outreach_identity_key = ?
              AND fencing_token = ?
              AND status = 'DRAFTING'
              AND lease_expires_at_ms > ?
        """
        params: List[Any] = [new_substate, outreach_identity_key, fencing_token, now_ms]
        if worker_id is not None:
            sql += " AND lease_worker_id = ?"
            params.append(worker_id)
        if lease_token is not None:
            sql += " AND lease_token = ?"
            params.append(lease_token)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            return cursor.rowcount == 1

    def complete_job(
        self,
        outreach_identity_key: str,
        fencing_token: str,
        verified_draft_uid: str,
        mailbox_name: str,
        mailbox_uidvalidity: int,
        worker_id: Optional[str] = None,
        lease_token: Optional[str] = None,
        now_ms: Optional[int] = None,
    ) -> bool:
        """
        Marks an outreach job COMPLETED with real positive UID (Invariants 20 & 21).
        Requires positive integer UID and active mailbox UIDVALIDITY.
        P1 Correction: Requires valid unexpired lease ownership (lease_expires_at_ms > now_ms)
        and matching monotonic fencing token.
        """
        if now_ms is None:
            now_ms = int(time.time() * 1000)

        # Invariant 20: No surrogate string UIDs (such as "APPEND_OK") permitted!
        try:
            uid_int = int(verified_draft_uid)
        except (ValueError, TypeError):
            raise ValueError(f"Draft UID must be a valid positive integer string, got: {verified_draft_uid}")

        if uid_int <= 0:
            raise ValueError(f"Draft UID must be positive integer, got: {verified_draft_uid}")

        if not mailbox_uidvalidity or mailbox_uidvalidity <= 0:
            raise ValueError(f"Mailbox UIDVALIDITY must be positive integer, got: {mailbox_uidvalidity}")

        sql = """
            UPDATE outbox_jobs
            SET status = 'COMPLETED',
                drafting_substate = 'SUBSTATE_FINALIZED',
                verified_draft_uid = ?,
                mailbox_name = ?,
                mailbox_uidvalidity = ?,
                lease_worker_id = NULL,
                lease_token = NULL,
                lease_expires_at_ms = NULL,
                updated_at = datetime('now')
            WHERE outreach_identity_key = ?
              AND fencing_token = ?
              AND status = 'DRAFTING'
              AND lease_expires_at_ms > ?
        """
        params = [
            str(uid_int), mailbox_name, mailbox_uidvalidity,
            outreach_identity_key, fencing_token, now_ms
        ]
        if worker_id is not None:
            sql += " AND lease_worker_id = ?"
            params.append(worker_id)
        if lease_token is not None:
            sql += " AND lease_token = ?"
            params.append(lease_token)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            return cursor.rowcount == 1

    def mark_ambiguous_outcome(
        self,
        outreach_identity_key: str,
        fencing_token: str,
        error_message: str,
        worker_id: Optional[str] = None,
        lease_token: Optional[str] = None,
        now_ms: Optional[int] = None,
    ) -> bool:
        """
        Transitions to APPEND_OUTCOME_UNRESOLVED on socket drops / timeouts (Invariant 19).
        Authoritative Ambiguous Append Policy: NO automatic APPEND retries permitted.
        P1 Correction: Requires unexpired lease ownership (lease_expires_at_ms > now_ms)
        at transaction boundary.
        """
        if now_ms is None:
            now_ms = int(time.time() * 1000)

        sql = """
            UPDATE outbox_jobs
            SET status = 'APPEND_OUTCOME_UNRESOLVED',
                error_message = ?,
                lease_worker_id = NULL,
                lease_token = NULL,
                lease_expires_at_ms = NULL,
                reconciliation_attempts = reconciliation_attempts + 1,
                reconciliation_last_checked_at_ms = ?,
                updated_at = datetime('now')
            WHERE outreach_identity_key = ?
              AND fencing_token = ?
              AND status = 'DRAFTING'
              AND lease_expires_at_ms > ?
        """
        params = [error_message, now_ms, outreach_identity_key, fencing_token, now_ms]
        if worker_id is not None:
            sql += " AND lease_worker_id = ?"
            params.append(worker_id)
        if lease_token is not None:
            sql += " AND lease_token = ?"
            params.append(lease_token)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            return cursor.rowcount == 1

    def escalate_to_manual_review(
        self,
        outreach_identity_key: str,
        reason: str,
    ) -> bool:
        """
        Escalates exhausted unresolved draft to MANUAL_REVIEW_REQUIRED (Invariant 19).
        Requires explicit, auditable operator confirmation before retry or linkage.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE outbox_jobs
                SET status = 'MANUAL_REVIEW_REQUIRED',
                    error_message = ?,
                    updated_at = datetime('now')
                WHERE outreach_identity_key = ?
                  AND status = 'APPEND_OUTCOME_UNRESOLVED'
            """, (reason, outreach_identity_key))
            return cursor.rowcount == 1

    def recover_expired_lease(
        self,
        outreach_identity_key: str,
        inspected_token: str,
        inspected_epoch: int,
        inspected_fencing: str,
        new_status: str = OutboxStatus.RELAYED.value,
        new_substate: Optional[str] = None,
        now_ms: Optional[int] = None,
    ) -> bool:
        """
        Atomic conditional lease recovery by background sweeper (Invariants 18 & 38).
        Asserts lease_expires_at_ms <= now_ms, matching epoch, token, and fencing token.
        """
        if now_ms is None:
            now_ms = int(time.time() * 1000)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE outbox_jobs
                SET status = ?,
                    drafting_substate = ?,
                    lease_worker_id = NULL,
                    lease_token = NULL,
                    lease_expires_at_ms = NULL,
                    reconciliation_attempts = reconciliation_attempts + 1,
                    reconciliation_last_checked_at_ms = ?,
                    updated_at = datetime('now')
                WHERE outreach_identity_key = ?
                  AND fencing_token = ?
                  AND lease_epoch = ?
                  AND lease_token = ?
                  AND lease_expires_at_ms <= ?
            """, (
                new_status, new_substate, now_ms,
                outreach_identity_key, inspected_fencing,
                inspected_epoch, inspected_token, now_ms
            ))
            return cursor.rowcount == 1

    def get_job(self, outreach_identity_key: str) -> Optional[OutboxRecord]:
        """Fetches an outbox record by identity key."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM outbox_jobs WHERE outreach_identity_key = ?", (outreach_identity_key,))
            row = cursor.fetchone()
            if row:
                return OutboxRecord(**dict(row))
            return None

    def list_jobs(
        self,
        status: Optional[str] = None,
        campaign_id: Optional[str] = None,
    ) -> List[OutboxRecord]:
        """Lists outbox records optionally filtered by status and campaign."""
        query = "SELECT * FROM outbox_jobs WHERE 1=1"
        params: List[Any] = []
        if status:
            query += " AND status = ?"
            params.append(status)
        if campaign_id:
            query += " AND campaign_id = ?"
            params.append(campaign_id)
        query += " ORDER BY created_at ASC"

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, tuple(params))
            return [OutboxRecord(**dict(row)) for row in cursor.fetchall()]
