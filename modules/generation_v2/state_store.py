"""
modules/generation_v2/state_store.py
====================================

Dedicated Phase 2 Titan Drafting State Store & SQLite Durability Management.
Implements Revision 4.5 Section 4.2, 4.3, 6.1, and 6.2:
- Dedicated tables: phase2_titan_drafts and phase2_executor_epochs in generation_v2.db
- WAL mode, synchronous=NORMAL default, synchronous=FULL with wal_checkpoint(TRUNCATE) for epoch transitions
- Read-back verification ensuring SQLite state is durably committed before authorization
- Outreach identity formula & compact journal hint (job_key_hash8, callback_id_hash16) disambiguation
- Fail-closed collision halts (JOB_KEY_HASH_COLLISION_HALT, INTENT_IDENTITY_MISMATCH_HALT)
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3
import struct
import time
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Tuple, Union


class Phase2DraftStatus(str, Enum):
    """Authoritative drafting status values for phase2_titan_drafts."""
    INTENT_COMMITTED = "INTENT_COMMITTED"
    APPENDED = "APPENDED"
    COMPLETED = "COMPLETED"
    APPEND_OUTCOME_UNRESOLVED = "APPEND_OUTCOME_UNRESOLVED"
    MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"


class Phase2StateStoreError(Exception):
    """Base error for Phase 2 State Store operations."""
    pass


class JobKeyHashCollisionHalt(Phase2StateStoreError):
    """Raised when multiple active records collide on 64-bit job_key_hash8 hint."""
    pass


class IntentIdentityMismatchHalt(Phase2StateStoreError):
    """Raised when record identity or callback ID fails cryptographic verification."""
    pass


class StateTransitionError(Phase2StateStoreError):
    """Raised when an invalid status transition is requested."""
    pass


class EpochRegressionError(Phase2StateStoreError):
    """Raised when an attempt is made to regress executor epoch."""
    pass


class ReadBackVerificationError(Phase2StateStoreError):
    """Raised when SQLite post-commit read-back fails to match expected committed state."""
    pass


@dataclass(frozen=True)
class EpochRecord:
    """Represents a row in phase2_executor_epochs."""
    id: int
    epoch: int
    monotonic_counter: int
    updated_at_ms: int


@dataclass(frozen=True)
class Phase2DraftRecord:
    """Represents a row in phase2_titan_drafts."""
    outreach_identity_key: str
    intent_seq: int
    executor_epoch: int
    callback_id_hash16: bytes
    status: Phase2DraftStatus
    verified_draft_uid: Optional[str]
    created_at_ms: int
    updated_at_ms: int


def now_utc_ms() -> int:
    """Returns current UTC epoch in milliseconds."""
    return int(time.time() * 1000)


def compute_outreach_identity_key(
    campaign_id: str,
    creator_id: str,
    video_id: str,
) -> str:
    """
    Computes a durable, cross-run outreach identity key scoped to a marketing campaign.
    Formula: SHA256(campaign_id:creator_id:video_id)
    Matches Phase 1 OutboxRecord key formula exactly.
    """
    raw = f"{campaign_id}:{creator_id}:{video_id}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_job_key_hash8(outreach_identity_key: str) -> int:
    """
    Derives 64-bit big-endian unsigned integer lookup hint from outreach_identity_key.
    Formula: uint64_be(SHA256(outreach_identity_key)[0:8])
    """
    digest = hashlib.sha256(outreach_identity_key.encode("utf-8")).digest()[:8]
    return struct.unpack(">Q", digest)[0]


def compute_callback_id_hash16(callback_id: str) -> bytes:
    """
    Derives 16-byte raw digest from callback_id.
    Formula: SHA256(callback_id)[0:16]
    """
    return hashlib.sha256(callback_id.encode("utf-8")).digest()[:16]


def verify_identity_match(
    candidate_identity_key: str,
    candidate_callback_hash16: bytes,
    expected_identity_key: str,
    expected_callback_id: str,
) -> bool:
    """
    Verifies full string identity key and callback hash match per Section 4.3.
    """
    expected_callback_hash16 = compute_callback_id_hash16(expected_callback_id)
    return (
        candidate_identity_key == expected_identity_key
        and candidate_callback_hash16 == expected_callback_hash16
    )


class GenerationV2StateStore:
    """
    Authoritative SQLite state store for Generation V2 dedicated tables in generation_v2.db.
    Enforces WAL mode, synchronous transitions, and read-back verification.
    """

    DDL_EPOCHS = """
    CREATE TABLE IF NOT EXISTS phase2_executor_epochs (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        epoch INTEGER NOT NULL CHECK (epoch >= 1),
        monotonic_counter INTEGER NOT NULL CHECK (monotonic_counter >= 1),
        updated_at_ms INTEGER NOT NULL
    );
    """

    DDL_DRAFTS = """
    CREATE TABLE IF NOT EXISTS phase2_titan_drafts (
        outreach_identity_key TEXT PRIMARY KEY,
        intent_seq INTEGER NOT NULL UNIQUE CHECK (intent_seq >= 1),
        executor_epoch INTEGER NOT NULL CHECK (executor_epoch >= 1),
        callback_id_hash16 BLOB NOT NULL,
        status TEXT NOT NULL CHECK(status IN (
            'INTENT_COMMITTED', 'APPENDED', 'COMPLETED',
            'APPEND_OUTCOME_UNRESOLVED', 'MANUAL_REVIEW_REQUIRED'
        )),
        verified_draft_uid TEXT,
        created_at_ms INTEGER NOT NULL,
        updated_at_ms INTEGER NOT NULL
    );
    """

    VALID_TRANSITIONS = {
        Phase2DraftStatus.INTENT_COMMITTED: {
            Phase2DraftStatus.APPENDED,
            Phase2DraftStatus.APPEND_OUTCOME_UNRESOLVED,
            Phase2DraftStatus.MANUAL_REVIEW_REQUIRED,
        },
        Phase2DraftStatus.APPENDED: {
            Phase2DraftStatus.COMPLETED,
            Phase2DraftStatus.MANUAL_REVIEW_REQUIRED,
        },
        Phase2DraftStatus.APPEND_OUTCOME_UNRESOLVED: {
            Phase2DraftStatus.MANUAL_REVIEW_REQUIRED,
        },
        Phase2DraftStatus.COMPLETED: set(),
        Phase2DraftStatus.MANUAL_REVIEW_REQUIRED: set(),
    }

    def __init__(self, db_path: Union[str, Path] = "data/runtime/generation_v2.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _get_connection(self) -> sqlite3.Connection:
        """Opens a connection configured for WAL mode and foreign keys."""
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,  # Autocommit mode by default; explicit transactions when needed
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    def init_schema(self) -> None:
        """Initializes database schema with strict WAL and table invariants."""
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(self.DDL_EPOCHS)
            conn.execute(self.DDL_DRAFTS)
            conn.execute("COMMIT;")

    # -------------------------------------------------------------------------
    # Epoch Management
    # -------------------------------------------------------------------------

    def get_current_epoch(self) -> Optional[EpochRecord]:
        """Reads current epoch record from phase2_executor_epochs."""
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT id, epoch, monotonic_counter, updated_at_ms FROM phase2_executor_epochs WHERE id = 1;"
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return EpochRecord(
                id=row["id"],
                epoch=row["epoch"],
                monotonic_counter=row["monotonic_counter"],
                updated_at_ms=row["updated_at_ms"],
            )

    def init_epoch(self, initial_epoch: int = 1, initial_counter: int = 1) -> EpochRecord:
        """Initializes the single authoritative epoch row (id=1) if not present."""
        if initial_epoch < 1:
            raise ValueError(f"initial_epoch must be >= 1, got {initial_epoch}")
        if initial_counter < 1:
            raise ValueError(f"initial_counter must be >= 1, got {initial_counter}")

        now_ms = now_utc_ms()
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            cursor = conn.execute(
                "SELECT id, epoch, monotonic_counter, updated_at_ms FROM phase2_executor_epochs WHERE id = 1;"
            )
            row = cursor.fetchone()
            if row is not None:
                conn.execute("COMMIT;")
                return EpochRecord(
                    id=row["id"],
                    epoch=row["epoch"],
                    monotonic_counter=row["monotonic_counter"],
                    updated_at_ms=row["updated_at_ms"],
                )

            conn.execute(
                """
                INSERT INTO phase2_executor_epochs (id, epoch, monotonic_counter, updated_at_ms)
                VALUES (1, ?, ?, ?);
                """,
                (initial_epoch, initial_counter, now_ms),
            )
            conn.execute("COMMIT;")

        current = self.get_current_epoch()
        if current is None:
            raise ReadBackVerificationError("Failed to initialize phase2_executor_epochs row")
        return current

    def advance_epoch(
        self,
        authoritative_epoch: int,
        elevate_durability: bool = True,
    ) -> EpochRecord:
        """
        Advances executor epoch with elevated durability (synchronous=FULL) and read-back verification.
        Implements Revision 4.5 Section 6.1 and 6.2.
        """
        if authoritative_epoch < 1:
            raise ValueError(f"authoritative_epoch must be >= 1, got {authoritative_epoch}")

        now_ms = now_utc_ms()
        with self._get_connection() as conn:
            if elevate_durability:
                conn.execute("PRAGMA synchronous = FULL;")

            conn.execute("BEGIN IMMEDIATE;")
            cursor = conn.execute(
                "SELECT epoch, monotonic_counter FROM phase2_executor_epochs WHERE id = 1;"
            )
            row = cursor.fetchone()
            if row is None:
                # Initialize row
                conn.execute(
                    """
                    INSERT INTO phase2_executor_epochs (id, epoch, monotonic_counter, updated_at_ms)
                    VALUES (1, ?, 1, ?);
                    """,
                    (authoritative_epoch, now_ms),
                )
            else:
                current_epoch = row["epoch"]
                if authoritative_epoch < current_epoch:
                    conn.execute("ROLLBACK;")
                    raise EpochRegressionError(
                        f"Cannot regress epoch from {current_epoch} to {authoritative_epoch}"
                    )
                conn.execute(
                    """
                    UPDATE phase2_executor_epochs
                    SET epoch = ?, monotonic_counter = monotonic_counter + 1, updated_at_ms = ?
                    WHERE id = 1;
                    """,
                    (authoritative_epoch, now_ms),
                )
            conn.execute("COMMIT;")

            if elevate_durability:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

            # Post-commit read-back verification
            cursor = conn.execute(
                "SELECT id, epoch, monotonic_counter, updated_at_ms FROM phase2_executor_epochs WHERE id = 1;"
            )
            read_back = cursor.fetchone()
            if read_back is None or read_back["epoch"] != authoritative_epoch:
                raise ReadBackVerificationError(
                    f"Read-back failed: expected epoch {authoritative_epoch}, got {read_back['epoch'] if read_back else None}"
                )

            # Restore default synchronous mode
            if elevate_durability:
                conn.execute("PRAGMA synchronous = NORMAL;")

            return EpochRecord(
                id=read_back["id"],
                epoch=read_back["epoch"],
                monotonic_counter=read_back["monotonic_counter"],
                updated_at_ms=read_back["updated_at_ms"],
            )

    def reconcile_epoch(
        self,
        authoritative_epoch: int,
        monotonic_counter: int,
    ) -> EpochRecord:
        """
        Reconciles database epoch to match external authoritative state files during crash recovery.
        Elevates durability to FULL and truncates WAL checkpoint.
        """
        if authoritative_epoch < 1 or monotonic_counter < 1:
            raise ValueError("authoritative_epoch and monotonic_counter must be >= 1")

        now_ms = now_utc_ms()
        with self._get_connection() as conn:
            conn.execute("PRAGMA synchronous = FULL;")
            conn.execute("BEGIN IMMEDIATE;")
            cursor = conn.execute("SELECT id FROM phase2_executor_epochs WHERE id = 1;")
            if cursor.fetchone() is None:
                conn.execute(
                    """
                    INSERT INTO phase2_executor_epochs (id, epoch, monotonic_counter, updated_at_ms)
                    VALUES (1, ?, ?, ?);
                    """,
                    (authoritative_epoch, monotonic_counter, now_ms),
                )
            else:
                conn.execute(
                    """
                    UPDATE phase2_executor_epochs
                    SET epoch = ?, monotonic_counter = ?, updated_at_ms = ?
                    WHERE id = 1;
                    """,
                    (authoritative_epoch, monotonic_counter, now_ms),
                )
            conn.execute("COMMIT;")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

            cursor = conn.execute(
                "SELECT id, epoch, monotonic_counter, updated_at_ms FROM phase2_executor_epochs WHERE id = 1;"
            )
            read_back = cursor.fetchone()
            if (
                read_back is None
                or read_back["epoch"] != authoritative_epoch
                or read_back["monotonic_counter"] != monotonic_counter
            ):
                raise ReadBackVerificationError("Reconciliation read-back verification failed")

            conn.execute("PRAGMA synchronous = NORMAL;")

            return EpochRecord(
                id=read_back["id"],
                epoch=read_back["epoch"],
                monotonic_counter=read_back["monotonic_counter"],
                updated_at_ms=read_back["updated_at_ms"],
            )

    # -------------------------------------------------------------------------
    # Titan Drafts Management
    # -------------------------------------------------------------------------

    def record_draft_intent(
        self,
        outreach_identity_key: str,
        intent_seq: int,
        executor_epoch: int,
        callback_id_hash16: bytes,
        now_ms: Optional[int] = None,
    ) -> Phase2DraftRecord:
        """
        Records an initial draft intent in phase2_titan_drafts with status INTENT_COMMITTED.
        """
        if not outreach_identity_key or not isinstance(outreach_identity_key, str):
            raise ValueError("outreach_identity_key must be a non-empty string")
        if intent_seq < 1:
            raise ValueError(f"intent_seq must be >= 1, got {intent_seq}")
        if executor_epoch < 1:
            raise ValueError(f"executor_epoch must be >= 1, got {executor_epoch}")
        if not isinstance(callback_id_hash16, bytes) or len(callback_id_hash16) != 16:
            raise ValueError(f"callback_id_hash16 must be exactly 16 bytes, got {len(callback_id_hash16) if isinstance(callback_id_hash16, bytes) else type(callback_id_hash16)}")

        ts = now_ms if now_ms is not None else now_utc_ms()
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                """
                INSERT INTO phase2_titan_drafts (
                    outreach_identity_key,
                    intent_seq,
                    executor_epoch,
                    callback_id_hash16,
                    status,
                    verified_draft_uid,
                    created_at_ms,
                    updated_at_ms
                ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?);
                """,
                (
                    outreach_identity_key,
                    intent_seq,
                    executor_epoch,
                    callback_id_hash16,
                    Phase2DraftStatus.INTENT_COMMITTED.value,
                    ts,
                    ts,
                ),
            )
            conn.execute("COMMIT;")

        draft = self.get_draft(outreach_identity_key)
        if draft is None:
            raise ReadBackVerificationError(f"Failed to read back recorded draft {outreach_identity_key}")
        return draft

    def update_draft_status(
        self,
        outreach_identity_key: str,
        status: Union[str, Phase2DraftStatus],
        verified_draft_uid: Optional[str] = None,
        now_ms: Optional[int] = None,
    ) -> Phase2DraftRecord:
        """
        Updates drafting status and optional verified_draft_uid following valid transition rules.
        """
        if isinstance(status, str):
            try:
                status = Phase2DraftStatus(status)
            except ValueError:
                raise ValueError(f"Invalid status value: {status}")

        ts = now_ms if now_ms is not None else now_utc_ms()
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            cursor = conn.execute(
                "SELECT * FROM phase2_titan_drafts WHERE outreach_identity_key = ?;",
                (outreach_identity_key,),
            )
            row = cursor.fetchone()
            if row is None:
                conn.execute("ROLLBACK;")
                raise Phase2StateStoreError(f"Draft record not found: {outreach_identity_key}")

            current_status = Phase2DraftStatus(row["status"])
            valid_targets = self.VALID_TRANSITIONS.get(current_status, set())
            if status not in valid_targets:
                conn.execute("ROLLBACK;")
                raise StateTransitionError(
                    f"Illegal transition from {current_status.value} to {status.value} for {outreach_identity_key}"
                )

            # Preserve existing draft UID if not provided, otherwise update
            uid_to_store = verified_draft_uid if verified_draft_uid is not None else row["verified_draft_uid"]

            conn.execute(
                """
                UPDATE phase2_titan_drafts
                SET status = ?, verified_draft_uid = ?, updated_at_ms = ?
                WHERE outreach_identity_key = ?;
                """,
                (status.value, uid_to_store, ts, outreach_identity_key),
            )
            conn.execute("COMMIT;")

        updated = self.get_draft(outreach_identity_key)
        if updated is None or updated.status != status:
            raise ReadBackVerificationError(f"Failed to read back updated draft status for {outreach_identity_key}")
        return updated

    def get_draft(self, outreach_identity_key: str) -> Optional[Phase2DraftRecord]:
        """Fetches draft record by outreach_identity_key."""
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM phase2_titan_drafts WHERE outreach_identity_key = ?;",
                (outreach_identity_key,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return self._row_to_draft(row)

    def get_draft_by_intent_seq(self, intent_seq: int) -> Optional[Phase2DraftRecord]:
        """Fetches draft record by unique intent_seq."""
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM phase2_titan_drafts WHERE intent_seq = ?;",
                (intent_seq,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return self._row_to_draft(row)

    def list_drafts(self, status: Optional[Union[str, Phase2DraftStatus]] = None) -> List[Phase2DraftRecord]:
        """Lists drafts, optionally filtered by status."""
        query = "SELECT * FROM phase2_titan_drafts"
        params: List[Any] = []
        if status is not None:
            status_val = status.value if isinstance(status, Phase2DraftStatus) else status
            query += " WHERE status = ?"
            params.append(status_val)
        query += " ORDER BY intent_seq ASC;"

        with self._get_connection() as conn:
            cursor = conn.execute(query, params)
            return [self._row_to_draft(r) for r in cursor.fetchall()]

    def lookup_by_job_key_hint(
        self,
        job_key_hash8: int,
        expected_identity_key: str,
        expected_callback_id: str,
        candidate_records: Optional[List[Phase2DraftRecord]] = None,
    ) -> Phase2DraftRecord:
        """
        Performs compact hint disambiguation lookup per Section 4.3:
        1. Filters candidate records matching uint64 job_key_hash8.
        2. Detects hash collisions across distinct active identity keys.
        3. Verifies full string identity key and callback hash.
        4. Fails closed with JobKeyHashCollisionHalt or IntentIdentityMismatchHalt.
        """
        if candidate_records is None:
            # Query all drafts
            candidate_records = self.list_drafts()

        # Step 1: Filter candidates matching 64-bit hint
        matched_candidates = [
            r for r in candidate_records
            if compute_job_key_hash8(r.outreach_identity_key) == job_key_hash8
        ]

        if not matched_candidates:
            raise Phase2StateStoreError(f"No draft record matched hint {job_key_hash8}")

        # Step 2: Check for distinct keys matching the same 64-bit hint
        distinct_keys = {r.outreach_identity_key for r in matched_candidates}
        if len(distinct_keys) > 1:
            raise JobKeyHashCollisionHalt(
                f"JOB_KEY_HASH_COLLISION_HALT: Multiple distinct identity keys {distinct_keys} match hint {job_key_hash8}"
            )

        candidate = matched_candidates[0]

        # Step 3: Full string key and callback ID hash verification
        if not verify_identity_match(
            candidate.outreach_identity_key,
            candidate.callback_id_hash16,
            expected_identity_key,
            expected_callback_id,
        ):
            raise IntentIdentityMismatchHalt(
                f"INTENT_IDENTITY_MISMATCH_HALT: Candidate key or callback hash mismatch for {expected_identity_key}"
            )

        return candidate

    @staticmethod
    def _row_to_draft(row: sqlite3.Row) -> Phase2DraftRecord:
        """Converts an SQLite row to a Phase2DraftRecord."""
        return Phase2DraftRecord(
            outreach_identity_key=row["outreach_identity_key"],
            intent_seq=row["intent_seq"],
            executor_epoch=row["executor_epoch"],
            callback_id_hash16=bytes(row["callback_id_hash16"]),
            status=Phase2DraftStatus(row["status"]),
            verified_draft_uid=row["verified_draft_uid"],
            created_at_ms=row["created_at_ms"],
            updated_at_ms=row["updated_at_ms"],
        )
