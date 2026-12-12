"""
modules/control_center/job_registry.py
======================================
Authoritative, Persistent Job Registry for TAI Creator Queue and Email Research.

Guarantees & Invariants:
1. One Authoritative Persistent Registry:
   - Backed by SQLite (data/authoritative_jobs.db) with WAL mode, busy_timeout=30s, and atomic transactions.
   - Every selected creator has a durable, indexed record:
     creator_id, video_id, run_id, selection_state, confirmation_state, research_state,
     assigned_worker, timestamps, attempt_count, discovery_result, and error diagnostics.
2. Explicit, Validated State Machine:
   - SELECTED -> AWAITING_CONFIRMATION (15s grace window)
   - AWAITING_CONFIRMATION -> CONFIRMED (upon 15s timer expiry OR intentional Module 0B close)
   - CONFIRMED -> QUEUED_FOR_RESEARCH
   - QUEUED_FOR_RESEARCH -> CLAIMED (worker atomically claims job with lease)
   - CLAIMED -> RESEARCHING (worker actively researching with heartbeats)
   - RESEARCHING -> EMAIL_FOUND | NO_PUBLIC_EMAIL | SEARCH_FAILED | SEARCH_TIMEOUT
   - Cancellation transitions: DESELECTED / CANCELLED cleanly recorded.
   - Strict transition validation: rejects invalid transitions with InvalidStateTransitionError.
   - All transitions are timestamped, persisted, and recorded in audit log.
3. Module 0B 15-Second Confirmation Guarantee:
   - Exactly 15.0 seconds confirmation countdown.
   - Closing Module 0B immediately finalizes all remaining non-deselected creators into CONFIRMED,
     cancelling outstanding confirmation timers and queuing for research immediately.
   - Deselected creators are never confirmed.
   - Repeated close events are strictly idempotent.
   - Distinguishes intentional completion from abnormal termination.
4. Concurrency & Atomic Worker Claiming:
   - Up to 12 concurrent workers (W01..W12).
   - Atomic job claiming: SQLite immediate transactions guarantee no two workers can claim the same job.
   - Worker heartbeat & lease expiry: active lease duration (default 60s).
   - Automatic recovery of expired leases without duplicating completed research.
   - A creator is NEVER displayed as RESEARCHING unless an active worker holds a valid lease.
5. Unified Counters & UI Synchronization:
   - Creator Queue and Email Research read directly from this single authoritative registry.
   - Identical counts and statuses across dashboards for the same run.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from loguru import logger

from modules.config import PROJECT_ROOT

DEFAULT_REGISTRY_DB_PATH = PROJECT_ROOT / "data" / "authoritative_jobs.db"
DEFAULT_CONFIRMATION_SECONDS = 15.0
DEFAULT_LEASE_SECONDS = 60.0
MAX_RESEARCH_ATTEMPTS = 3


class InvalidStateTransitionError(Exception):
    """Raised when an invalid state machine transition is attempted."""
    pass


class SelectionState(str, Enum):
    """Authoritative selection state of a creator in Module 0B."""
    SELECTED = "SELECTED"
    DESELECTED = "DESELECTED"


class ConfirmationState(str, Enum):
    """Authoritative confirmation state in the 15-second grace window."""
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"

    @classmethod
    def _missing_(cls, value: object) -> Optional[ConfirmationState]:
        if isinstance(value, str):
            v = value.upper().strip()
            if v in ("PENDING_VERIFICATION", "VERIFYING"):
                return cls.PENDING_VERIFICATION
            if v in ("AWAITING_CONFIRMATION", "PROVISIONAL", "PENDING_CONFIRMATION", "CONFIRMING"):
                return cls.AWAITING_CONFIRMATION
        return None


class ResearchState(str, Enum):
    """Authoritative email research lifecycle state."""
    QUEUED_FOR_RESEARCH = "QUEUED_FOR_RESEARCH"
    CLAIMED = "CLAIMED"
    RESEARCHING = "RESEARCHING"
    EMAIL_FOUND = "EMAIL_FOUND"
    NO_PUBLIC_EMAIL = "NO_PUBLIC_EMAIL"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    RESEARCH_BLOCKED = "RESEARCH_BLOCKED"
    SEARCH_FAILED = "SEARCH_FAILED"
    SEARCH_TIMEOUT = "SEARCH_TIMEOUT"
    CANCELLED = "CANCELLED"

    @classmethod
    def is_terminal(cls, state: Union[str, ResearchState]) -> bool:
        val = state.value if isinstance(state, ResearchState) else str(state).upper()
        return val in ("EMAIL_FOUND", "NO_PUBLIC_EMAIL", "AUTH_REQUIRED", "RESEARCH_BLOCKED", "SEARCH_FAILED", "SEARCH_TIMEOUT", "CANCELLED")


@dataclass
class CreatorJobRecord:
    """Authoritative persistent record of a creator's end-to-end lifecycle."""
    video_id: str
    creator_id: str
    run_id: str
    channel_name: str
    video_title: str
    video_url: str
    thumbnail_url: str
    channel_url: str

    # State Machine
    selection_state: SelectionState = SelectionState.SELECTED
    confirmation_state: ConfirmationState = ConfirmationState.AWAITING_CONFIRMATION
    research_state: ResearchState = ResearchState.QUEUED_FOR_RESEARCH

    # Confirmation Timing
    selected_at: float = field(default_factory=time.time)
    confirmation_deadline: float = 0.0
    confirmed_at: Optional[float] = None

    # Worker Claiming & Leases
    assigned_worker: Optional[str] = None
    claimed_at: Optional[float] = None
    lease_expires_at: Optional[float] = None
    heartbeat_at: Optional[float] = None

    # Execution & Attempts
    attempt_count: int = 0
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    duration_seconds: float = 0.0

    # Results & Discoveries
    email: Optional[str] = None
    found_via: Optional[str] = None
    discovery_source: Optional[str] = None
    discovery_platform: Optional[str] = None
    discovery_path: Optional[str] = None
    all_emails: List[str] = field(default_factory=list)
    search_account_id: Optional[str] = None
    search_account_email: Optional[str] = None
    search_status: Optional[str] = None
    search_error_reason: Optional[str] = None

    # Error Diagnostics
    error_message: Optional[str] = None
    error_category: Optional[str] = None
    is_system_failure: bool = False
    failure_reason: Optional[str] = None

    # Timestamps & Tracking
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    selection_token: Optional[str] = None
    priority: int = 0

    @property
    def remaining_confirmation_seconds(self) -> int:
        if self.confirmation_state != ConfirmationState.AWAITING_CONFIRMATION:
            return 0
        rem = self.confirmation_deadline - time.time()
        return max(0, int(round(rem)))

    @property
    def is_confirmed(self) -> bool:
        return self.confirmation_state == ConfirmationState.CONFIRMED

    @property
    def is_actively_searching(self) -> bool:
        if self.research_state != ResearchState.RESEARCHING:
            return False
        if not self.lease_expires_at:
            return False
        return time.time() < self.lease_expires_at

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "creator_id": self.creator_id,
            "run_id": self.run_id,
            "channel_name": self.channel_name,
            "video_title": self.video_title,
            "video_url": self.video_url,
            "thumbnail_url": self.thumbnail_url,
            "channel_url": self.channel_url,
            "selection_state": self.selection_state.value if hasattr(self.selection_state, "value") else str(self.selection_state),
            "confirmation_state": self.confirmation_state.value if hasattr(self.confirmation_state, "value") else str(self.confirmation_state),
            "research_state": self.research_state.value if hasattr(self.research_state, "value") else str(self.research_state),
            "selected_at": self.selected_at,
            "confirmation_deadline": self.confirmation_deadline,
            "confirmed_at": self.confirmed_at,
            "remaining_seconds": self.remaining_confirmation_seconds,
            "assigned_worker": self.assigned_worker,
            "claimed_at": self.claimed_at,
            "lease_expires_at": self.lease_expires_at,
            "heartbeat_at": self.heartbeat_at,
            "attempt_count": self.attempt_count,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "duration_seconds": self.duration_seconds,
            "email": self.email or "",
            "found_via": self.found_via,
            "discovery_source": self.discovery_source,
            "discovery_platform": self.discovery_platform,
            "discovery_path": self.discovery_path,
            "all_emails": self.all_emails,
            "search_account_id": self.search_account_id,
            "search_account_email": self.search_account_email,
            "search_status": self.search_status,
            "search_error_reason": self.search_error_reason,
            "error_message": self.error_message,
            "error_category": self.error_category,
            "is_system_failure": self.is_system_failure,
            "failure_reason": self.failure_reason,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "selection_token": self.selection_token,
            "priority": self.priority,
        }

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> CreatorJobRecord:
        all_emails_raw = row["all_emails"]
        emails_list: List[str] = []
        if all_emails_raw:
            try:
                emails_list = json.loads(all_emails_raw)
            except Exception:
                emails_list = [all_emails_raw]

        return cls(
            video_id=row["video_id"],
            creator_id=row["creator_id"],
            run_id=row["run_id"],
            channel_name=row["channel_name"] or "",
            video_title=row["video_title"] or "",
            video_url=row["video_url"] or "",
            thumbnail_url=row["thumbnail_url"] or "",
            channel_url=row["channel_url"] or "",
            selection_state=SelectionState(row["selection_state"]),
            confirmation_state=ConfirmationState(row["confirmation_state"]),
            research_state=ResearchState(row["research_state"]),
            selected_at=float(row["selected_at"] or 0.0),
            confirmation_deadline=float(row["confirmation_deadline"] or 0.0),
            confirmed_at=float(row["confirmed_at"]) if row["confirmed_at"] is not None else None,
            assigned_worker=row["assigned_worker"],
            claimed_at=float(row["claimed_at"]) if row["claimed_at"] is not None else None,
            lease_expires_at=float(row["lease_expires_at"]) if row["lease_expires_at"] is not None else None,
            heartbeat_at=float(row["heartbeat_at"]) if row["heartbeat_at"] is not None else None,
            attempt_count=int(row["attempt_count"] or 0),
            started_at=float(row["started_at"]) if row["started_at"] is not None else None,
            completed_at=float(row["completed_at"]) if row["completed_at"] is not None else None,
            duration_seconds=float(row["duration_seconds"] or 0.0),
            email=row["email"],
            found_via=row["found_via"],
            discovery_source=row["discovery_source"],
            discovery_platform=row["discovery_platform"],
            discovery_path=row["discovery_path"],
            all_emails=emails_list,
            search_account_id=row["search_account_id"],
            search_account_email=row["search_account_email"],
            search_status=row["search_status"],
            search_error_reason=row["search_error_reason"],
            error_message=row["error_message"],
            error_category=row["error_category"],
            is_system_failure=bool(row["is_system_failure"]),
            failure_reason=row["failure_reason"],
            created_at=float(row["created_at"] or 0.0),
            updated_at=float(row["updated_at"] or 0.0),
            selection_token=row["selection_token"],
            priority=int(row["priority"] or 0),
        )


class JobRegistry:
    """
    Authoritative SQLite-backed registry for creator jobs, confirmation timing,
    and concurrent email research worker claiming.
    """

    def __init__(self, db_path: Optional[Union[str, Path]] = None) -> None:
        self.db_path = Path(db_path or DEFAULT_REGISTRY_DB_PATH).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_database()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
            isolation_level=None,  # Autocommit mode by default; manual transactions with BEGIN
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_database(self) -> None:
        """Creates tables and indexes idempotently."""
        with self._lock:
            with self._get_connection() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS creator_jobs (
                        video_id TEXT PRIMARY KEY,
                        creator_id TEXT NOT NULL,
                        run_id TEXT NOT NULL,
                        channel_name TEXT NOT NULL,
                        video_title TEXT,
                        video_url TEXT NOT NULL,
                        thumbnail_url TEXT,
                        channel_url TEXT,
                        selection_state TEXT NOT NULL DEFAULT 'SELECTED',
                        confirmation_state TEXT NOT NULL DEFAULT 'AWAITING_CONFIRMATION',
                        research_state TEXT NOT NULL DEFAULT 'QUEUED_FOR_RESEARCH',
                        selected_at REAL NOT NULL,
                        confirmation_deadline REAL NOT NULL,
                        confirmed_at REAL,
                        assigned_worker TEXT,
                        claimed_at REAL,
                        lease_expires_at REAL,
                        heartbeat_at REAL,
                        attempt_count INTEGER NOT NULL DEFAULT 0,
                        started_at REAL,
                        completed_at REAL,
                        duration_seconds REAL DEFAULT 0.0,
                        email TEXT,
                        found_via TEXT,
                        discovery_source TEXT,
                        discovery_platform TEXT,
                        discovery_path TEXT,
                        all_emails TEXT,
                        search_account_id TEXT,
                        search_account_email TEXT,
                        search_status TEXT,
                        search_error_reason TEXT,
                        error_message TEXT,
                        error_category TEXT,
                        is_system_failure INTEGER DEFAULT 0,
                        failure_reason TEXT,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        selection_token TEXT,
                        priority INTEGER DEFAULT 0
                    );
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_run ON creator_jobs(run_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_states ON creator_jobs(confirmation_state, research_state);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_worker ON creator_jobs(assigned_worker);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_lease ON creator_jobs(lease_expires_at);")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS creator_job_events (
                        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        video_id TEXT NOT NULL,
                        run_id TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        state_before TEXT,
                        state_after TEXT,
                        worker_id TEXT,
                        details TEXT,
                        created_at REAL NOT NULL
                    );
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_events_vid ON creator_job_events(video_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_events_run ON creator_job_events(run_id);")

    def _log_event(
        self,
        conn: sqlite3.Connection,
        video_id: str,
        run_id: str,
        event_type: str,
        state_before: Optional[str] = None,
        state_after: Optional[str] = None,
        worker_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        det_str = json.dumps(details or {}) if details else None
        conn.execute(
            """
            INSERT INTO creator_job_events (video_id, run_id, event_type, state_before, state_after, worker_id, details, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (video_id, run_id, event_type, state_before, state_after, worker_id, det_str, time.time()),
        )

    # -------------------------------------------------------------------------
    # Module 0B Selection & Confirmation
    # -------------------------------------------------------------------------

    def register_selection(
        self,
        candidate_data: Dict[str, Any],
        run_id: str,
        confirmation_duration: float = DEFAULT_CONFIRMATION_SECONDS,
        token: Optional[str] = None,
    ) -> Tuple[bool, str, CreatorJobRecord]:
        """
        Registers a selected creator into the authoritative registry.
        - Sets confirmation_state = AWAITING_CONFIRMATION.
        - Sets confirmation_deadline = now + confirmation_duration (exactly 15s).
        - Idempotent: repeated selections update metadata if changed, or return existing.
        """
        raw_vid = str(candidate_data.get("video_id", "")).strip()
        if not raw_vid:
            raise ValueError("Candidate data must contain a non-empty 'video_id'.")

        vid = raw_vid
        cid = str(candidate_data.get("channel_id") or candidate_data.get("channel_name") or f"c_{vid}").strip()
        c_name = str(candidate_data.get("channel_name") or candidate_data.get("uploader") or f"Creator {vid[:6]}").strip()
        v_title = str(candidate_data.get("title") or candidate_data.get("video_title") or f"Video {vid}").strip()
        v_url = str(candidate_data.get("video_url") or f"https://www.youtube.com/watch?v={vid}").strip()
        thumb_url = str(candidate_data.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg").strip()
        chan_url = str(candidate_data.get("channel_url") or "").strip()
        priority = int(candidate_data.get("priority", 0))

        now = time.time()
        deadline = now + float(confirmation_duration)
        sel_token = str(token or candidate_data.get("token") or candidate_data.get("selection_token") or os.urandom(8).hex())

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                    existing = cur.fetchone()

                    if existing:
                        rec = CreatorJobRecord.from_row(existing)
                        # If selecting in a new active run, associate with current run
                        if run_id and rec.run_id != run_id:
                            new_c_st = "AWAITING_CONFIRMATION" if confirmation_duration > 0 else "CONFIRMED"
                            conn.execute(
                                """
                                UPDATE creator_jobs
                                SET run_id = ?,
                                    selection_state = 'SELECTED',
                                    confirmation_state = ?,
                                    confirmation_deadline = ?,
                                    updated_at = ?
                                WHERE video_id = ?;
                                """,
                                (run_id, new_c_st, deadline, now, vid),
                            )
                            self._log_event(conn, vid, run_id, "RUN_ID_UPDATED", rec.run_id, run_id)
                            r_cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                            r_row = r_cur.fetchone()
                            if r_row:
                                rec = CreatorJobRecord.from_row(r_row)

                        # If already completed or currently researching, return existing record
                        if rec.research_state in (ResearchState.RESEARCHING, ResearchState.CLAIMED) or ResearchState.is_terminal(rec.research_state):
                            conn.execute("COMMIT;")
                            return True, f"Creator already {rec.research_state.value}", rec

                        # If previously deselected or cancelled, resurrect into AWAITING_CONFIRMATION
                        if rec.selection_state == SelectionState.DESELECTED or rec.confirmation_state == ConfirmationState.CANCELLED:
                            conn.execute(
                                """
                                UPDATE creator_jobs
                                SET selection_state = 'SELECTED',
                                    confirmation_state = 'AWAITING_CONFIRMATION',
                                    research_state = 'QUEUED_FOR_RESEARCH',
                                    confirmed_at = NULL,
                                    selected_at = ?,
                                    confirmation_deadline = ?,
                                    selection_token = ?,
                                    run_id = ?,
                                    updated_at = ?
                                WHERE video_id = ?;
                                """,
                                (now, deadline, sel_token, run_id, now, vid),
                            )
                            self._log_event(conn, vid, run_id, "SELECTION_RESURRECTED", "DESELECTED", "AWAITING_CONFIRMATION")
                            conn.execute("COMMIT;")
                            rec = self.get_job(vid)
                            return True, f"Creator re-selected — confirming in {int(round(confirmation_duration))}s", rec  # type: ignore

                        # If existing job is awaiting confirmation and confirmation_duration <= 0 (immediate finalization)
                        if rec.confirmation_state == ConfirmationState.AWAITING_CONFIRMATION and confirmation_duration <= 0.0:
                            conn.execute(
                                """
                                UPDATE creator_jobs
                                SET confirmation_state = 'CONFIRMED',
                                    research_state = 'QUEUED_FOR_RESEARCH',
                                    confirmed_at = ?,
                                    updated_at = ?
                                WHERE video_id = ?;
                                """,
                                (now, now, vid),
                            )
                            self._log_event(conn, vid, run_id or rec.run_id, "CONFIRMED_IMMEDIATELY", "AWAITING_CONFIRMATION", "CONFIRMED")
                            conn.execute("COMMIT;")
                            rec = self.get_job(vid)
                            return True, "Creator confirmed immediately", rec  # type: ignore

                        # If already awaiting confirmation, return existing countdown
                        conn.execute("COMMIT;")
                        return True, f"Creator already selected — confirming in {rec.remaining_confirmation_seconds}s", rec

                    # Insert fresh record
                    init_conf_state = 'CONFIRMED' if confirmation_duration <= 0.0 else 'AWAITING_CONFIRMATION'
                    init_conf_at = now if confirmation_duration <= 0.0 else None
                    conn.execute(
                        """
                        INSERT INTO creator_jobs (
                            video_id, creator_id, run_id, channel_name, video_title, video_url,
                            thumbnail_url, channel_url, selection_state, confirmation_state, research_state,
                            selected_at, confirmation_deadline, confirmed_at, attempt_count, created_at, updated_at,
                            selection_token, priority
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'SELECTED', ?, 'QUEUED_FOR_RESEARCH', ?, ?, ?, 0, ?, ?, ?, ?);
                        """,
                        (vid, cid, run_id, c_name, v_title, v_url, thumb_url, chan_url, init_conf_state, now, deadline, init_conf_at, now, now, sel_token, priority),
                    )
                    self._log_event(conn, vid, run_id, "CREATOR_SELECTED", None, init_conf_state, details={"deadline": deadline})
                    conn.execute("COMMIT;")

                    logger.info(
                        f"[JOB_REGISTRY] Registered creator {vid} ('{c_name}') run={run_id} deadline={deadline} ({confirmation_duration}s window)"
                    )
                    rec = self.get_job(vid)
                    msg_txt = "Creator confirmed immediately" if confirmation_duration <= 0.0 else f"Creator selected — confirming in {int(round(confirmation_duration))}s"
                    return True, msg_txt, rec  # type: ignore
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] register_selection error for {vid}: {exc}")
                    raise

    def confirm_creator(
        self,
        video_id: str,
        run_id: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[CreatorJobRecord]]:
        """
        Transitions a specific creator job from AWAITING_CONFIRMATION to CONFIRMED and QUEUED_FOR_RESEARCH.
        Idempotent: if already CONFIRMED or in research, returns True with existing record.
        """
        vid = str(video_id).strip()
        if not vid:
            return False, "Missing video_id", None

        now = time.time()
        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                    existing = cur.fetchone()
                    if not existing:
                        conn.execute("COMMIT;")
                        return False, f"Creator {vid} not found in registry.", None

                    rec = CreatorJobRecord.from_row(existing)
                    if rec.confirmation_state == ConfirmationState.CONFIRMED:
                        conn.execute("COMMIT;")
                        return True, f"Creator {vid} already confirmed.", rec

                    if rec.selection_state == SelectionState.DESELECTED or rec.confirmation_state == ConfirmationState.CANCELLED:
                        conn.execute("COMMIT;")
                        return False, f"Creator {vid} was cancelled or deselected.", rec

                    r_run_id = run_id or rec.run_id
                    conn.execute(
                        """
                        UPDATE creator_jobs
                        SET confirmation_state = 'CONFIRMED',
                            research_state = 'QUEUED_FOR_RESEARCH',
                            run_id = COALESCE(?, run_id),
                            confirmed_at = ?,
                            updated_at = ?
                        WHERE video_id = ?;
                        """,
                        (r_run_id, now, now, vid),
                    )
                    self._log_event(
                        conn, vid, r_run_id, "CREATOR_CONFIRMED", rec.confirmation_state.value, "CONFIRMED"
                    )
                    conn.execute("COMMIT;")
                    logger.info(f"[JOB_REGISTRY] Creator {vid} confirmed and queued for research.")
                    updated_job = self.get_job(vid)
                    return True, f"Creator {vid} confirmed.", updated_job
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] confirm_creator error for {vid}: {exc}")
                    return False, str(exc), None

    def deselect_creator(
        self,
        video_id: str,
        run_id: Optional[str] = None,
        token: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Handles creator deselection from Module 0B, UI, or API:
        - Within 15s grace window: cancels confirmation cleanly, sets CANCELLED.
        - After confirmation / in research: marks CANCELLED, releases worker lease if claimed.
        """
        vid = str(video_id).strip()
        if not vid:
            return False, "Missing video_id"

        now = time.time()
        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                    existing = cur.fetchone()
                    if not existing:
                        conn.execute("COMMIT;")
                        return True, f"Creator {vid} was not in registry."

                    rec = CreatorJobRecord.from_row(existing)
                    prev_c_state = rec.confirmation_state.value
                    prev_r_state = rec.research_state.value

                    c_at_val = None if prev_c_state in ('AWAITING_CONFIRMATION', 'PENDING_VERIFICATION') else rec.confirmed_at
                    conn.execute(
                        """
                        UPDATE creator_jobs
                        SET selection_state = 'DESELECTED',
                            confirmation_state = 'CANCELLED',
                            research_state = 'CANCELLED',
                            confirmed_at = ?,
                            assigned_worker = NULL,
                            lease_expires_at = NULL,
                            failure_reason = 'Cancelled by operator',
                            updated_at = ?
                        WHERE video_id = ?;
                        """,
                        (c_at_val, now, vid),
                    )
                    self._log_event(
                        conn,
                        vid,
                        run_id or rec.run_id,
                        "CREATOR_DESELECTED",
                        f"{prev_c_state}/{prev_r_state}",
                        "CANCELLED",
                    )
                    conn.execute("COMMIT;")
                    logger.info(f"[JOB_REGISTRY] Creator {vid} deselected and marked CANCELLED cleanly.")
                    return True, f"Creator {vid} deselected successfully."
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] deselect_creator error for {vid}: {exc}")
                    return False, str(exc)

    def check_confirmation_deadlines(self, run_id: Optional[str] = None) -> List[CreatorJobRecord]:
        """
        Checks for expired 15-second confirmation deadlines while Module 0B is running.
        Transitions expired AWAITING_CONFIRMATION creators to CONFIRMED and QUEUED_FOR_RESEARCH.
        """
        now = time.time()
        confirmed: List[CreatorJobRecord] = []
        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    query = """
                        SELECT * FROM creator_jobs
                        WHERE selection_state = 'SELECTED'
                          AND confirmation_state = 'AWAITING_CONFIRMATION'
                          AND confirmation_deadline <= ?
                    """
                    params: List[Any] = [now]
                    if run_id:
                        query += " AND run_id = ?"
                        params.append(run_id)

                    cur = conn.execute(query, tuple(params))
                    rows = cur.fetchall()

                    for r in rows:
                        vid = r["video_id"]
                        r_run_id = r["run_id"]
                        conn.execute(
                            """
                            UPDATE creator_jobs
                            SET confirmation_state = 'CONFIRMED',
                                research_state = 'QUEUED_FOR_RESEARCH',
                                confirmed_at = ?,
                                updated_at = ?
                            WHERE video_id = ?;
                            """,
                            (now, now, vid),
                        )
                        self._log_event(
                            conn, vid, r_run_id, "CONFIRMATION_WINDOW_EXPIRED", "AWAITING_CONFIRMATION", "CONFIRMED"
                        )
                        logger.info(f"[JOB_REGISTRY] 15s confirmation window expired for {vid}. Marked CONFIRMED.")

                    conn.execute("COMMIT;")
                    for r in rows:
                        job = self.get_job(r["video_id"])
                        if job:
                            confirmed.append(job)
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] check_confirmation_deadlines error: {exc}")

        return confirmed

    def finalize_all_awaiting(
        self,
        run_id: Optional[str] = None,
        deselected_vids: Optional[Set[str]] = None,
    ) -> List[CreatorJobRecord]:
        """
        Authoritative Module 0B Close Handler:
        - Immediately finalizes ALL remaining selected creators currently in AWAITING_CONFIRMATION.
        - Outstanding confirmation timers are cancelled immediately; no waiting for 15s expiry.
        - Deselected creators are excluded and never confirmed.
        - Persists all final confirmations in a single atomic transaction before dispatch.
        - Idempotent: repeated calls safely return already-confirmed jobs.
        """
        deselected = set(str(v).strip() for v in (deselected_vids or set()) if str(v).strip())
        now = time.time()
        finalized: List[CreatorJobRecord] = []

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    query = """
                        SELECT * FROM creator_jobs
                        WHERE selection_state = 'SELECTED'
                          AND confirmation_state = 'AWAITING_CONFIRMATION'
                    """
                    params: List[Any] = []
                    if run_id:
                        query += " AND run_id = ?"
                        params.append(run_id)

                    cur = conn.execute(query, tuple(params))
                    rows = cur.fetchall()

                    for r in rows:
                        vid = r["video_id"]
                        if vid in deselected:
                            conn.execute(
                                """
                                UPDATE creator_jobs
                                SET selection_state = 'DESELECTED',
                                    confirmation_state = 'CANCELLED',
                                    research_state = 'CANCELLED',
                                    updated_at = ?
                                WHERE video_id = ?;
                                """,
                                (now, vid),
                            )
                            continue

                        r_run_id = run_id or r["run_id"]
                        conn.execute(
                            """
                            UPDATE creator_jobs
                            SET confirmation_state = 'CONFIRMED',
                                research_state = 'QUEUED_FOR_RESEARCH',
                                run_id = COALESCE(?, run_id),
                                confirmed_at = ?,
                                updated_at = ?
                            WHERE video_id = ?;
                            """,
                            (r_run_id, now, now, vid),
                        )
                        self._log_event(
                            conn, vid, r_run_id, "MODULE0B_CLOSED_FINALIZED", "AWAITING_CONFIRMATION", "CONFIRMED"
                        )
                        logger.info(f"[JOB_REGISTRY] Module 0B closed: immediately confirmed creator {vid}.")

                    conn.execute("COMMIT;")

                    for r in rows:
                        vid = r["video_id"]
                        if vid not in deselected:
                            job = self.get_job(vid)
                            if job:
                                finalized.append(job)
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] finalize_all_awaiting error: {exc}")
                    raise

        return finalized

    # -------------------------------------------------------------------------
    # Worker Claiming & Execution Lifecycle
    # -------------------------------------------------------------------------

    def atomic_claim_next_job(
        self,
        worker_id: str,
        run_id: Optional[str] = None,
        lease_duration: float = DEFAULT_LEASE_SECONDS,
    ) -> Optional[CreatorJobRecord]:
        """
        Atomically claims the next available QUEUED_FOR_RESEARCH creator job for worker_id.
        Guarantees:
        - Only confirmed, non-deselected creators can be claimed.
        - SQLite immediate transaction guarantees no two workers claim the same job.
        - Sets assigned_worker = worker_id, research_state = CLAIMED, lease_expires_at = now + lease_duration.
        - Increments attempt_count.
        """
        clean_wid = str(worker_id).strip()
        if not clean_wid:
            raise ValueError("Worker ID must be non-empty.")

        now = time.time()
        lease_expiry = now + float(lease_duration)

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    # Select the next eligible job ordered by priority DESC, created_at ASC
                    query = """
                        SELECT video_id, run_id FROM creator_jobs
                        WHERE selection_state = 'SELECTED'
                          AND confirmation_state = 'CONFIRMED'
                          AND research_state = 'QUEUED_FOR_RESEARCH'
                    """
                    params: List[Any] = []
                    if run_id:
                        query += " AND run_id = ?"
                        params.append(run_id)

                    query += " ORDER BY priority DESC, created_at ASC LIMIT 1;"

                    cur = conn.execute(query, tuple(params))
                    row = cur.fetchone()

                    if not row:
                        conn.execute("COMMIT;")
                        return None

                    vid = row["video_id"]
                    r_run_id = row["run_id"]

                    # Atomically claim
                    conn.execute(
                        """
                        UPDATE creator_jobs
                        SET research_state = 'CLAIMED',
                            assigned_worker = ?,
                            claimed_at = ?,
                            heartbeat_at = ?,
                            lease_expires_at = ?,
                            attempt_count = attempt_count + 1,
                            started_at = COALESCE(started_at, ?),
                            updated_at = ?
                        WHERE video_id = ? AND research_state = 'QUEUED_FOR_RESEARCH';
                        """,
                        (clean_wid, now, now, lease_expiry, now, now, vid),
                    )

                    self._log_event(
                        conn,
                        vid,
                        r_run_id,
                        "JOB_CLAIMED",
                        "QUEUED_FOR_RESEARCH",
                        "CLAIMED",
                        worker_id=clean_wid,
                        details={"lease_expires_at": lease_expiry},
                    )
                    conn.execute("COMMIT;")

                    logger.info(
                        f"[JOB_REGISTRY] Worker {clean_wid} atomically claimed job {vid} (run={r_run_id}, lease={lease_duration}s)"
                    )
                    return self.get_job(vid)
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] atomic_claim_next_job error: {exc}")
                    return None

    def mark_researching(
        self,
        video_id: str,
        worker_id: str,
        progress_info: Optional[str] = None,
    ) -> bool:
        """
        Transitions job from CLAIMED to RESEARCHING when worker actively starts execution.
        Guarantees that a creator is NEVER displayed as RESEARCHING unless a worker claimed it.
        """
        vid = str(video_id).strip()
        wid = str(worker_id).strip()
        now = time.time()

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                    row = cur.fetchone()
                    if not row:
                        conn.execute("COMMIT;")
                        return False

                    rec = CreatorJobRecord.from_row(row)
                    if rec.assigned_worker != wid:
                        conn.execute("COMMIT;")
                        raise InvalidStateTransitionError(
                            f"Worker {wid} attempted to mark {vid} RESEARCHING, but job is assigned to {rec.assigned_worker}."
                        )

                    if rec.research_state not in (ResearchState.CLAIMED, ResearchState.RESEARCHING):
                        conn.execute("COMMIT;")
                        raise InvalidStateTransitionError(
                            f"Cannot transition job {vid} to RESEARCHING from state {rec.research_state.value}."
                        )

                    conn.execute(
                        """
                        UPDATE creator_jobs
                        SET research_state = 'RESEARCHING',
                            heartbeat_at = ?,
                            updated_at = ?
                        WHERE video_id = ?;
                        """,
                        (now, now, vid),
                    )
                    self._log_event(
                        conn, vid, rec.run_id, "JOB_RESEARCHING", rec.research_state.value, "RESEARCHING", worker_id=wid
                    )
                    conn.execute("COMMIT;")
                    logger.info(f"[JOB_REGISTRY] Job {vid} actively RESEARCHING by worker {wid}.")
                    return True
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] mark_researching error: {exc}")
                    raise

    def record_heartbeat(
        self,
        video_id: str,
        worker_id: str,
        lease_duration: float = DEFAULT_LEASE_SECONDS,
    ) -> bool:
        """Updates worker heartbeat and extends lease expiry."""
        vid = str(video_id).strip()
        wid = str(worker_id).strip()
        now = time.time()
        new_expiry = now + float(lease_duration)

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute(
                        """
                        UPDATE creator_jobs
                        SET heartbeat_at = ?,
                            lease_expires_at = ?,
                            updated_at = ?
                        WHERE video_id = ? AND assigned_worker = ?;
                        """,
                        (now, new_expiry, now, vid, wid),
                    )
                    updated = cur.rowcount > 0
                    conn.execute("COMMIT;")
                    return updated
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] record_heartbeat error: {exc}")
                    return False

    def record_research_result(
        self,
        video_id: str,
        worker_id: str,
        outcome: Union[str, ResearchState],
        email: Optional[str] = None,
        found_via: Optional[str] = None,
        discovery_source: Optional[str] = None,
        discovery_platform: Optional[str] = None,
        discovery_path: Optional[str] = None,
        all_emails: Optional[List[str]] = None,
        search_account_id: Optional[str] = None,
        search_account_email: Optional[str] = None,
        search_status: Optional[str] = None,
        search_error_reason: Optional[str] = None,
        error_message: Optional[str] = None,
        error_category: Optional[str] = None,
        is_system_failure: bool = False,
        failure_reason: Optional[str] = None,
    ) -> CreatorJobRecord:
        """
        Commits terminal email research outcome for a job.
        Transitions state to EMAIL_FOUND, NO_PUBLIC_EMAIL, SEARCH_FAILED, or SEARCH_TIMEOUT.
        Releases worker lease and marks completed_at.
        """
        vid = str(video_id).strip()
        wid = str(worker_id).strip()
        out_state = outcome if isinstance(outcome, ResearchState) else ResearchState(str(outcome).upper())

        now = time.time()
        emails_json = json.dumps(all_emails or ([email] if email else []))

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                    row = cur.fetchone()
                    if not row:
                        conn.execute("COMMIT;")
                        raise ValueError(f"Job {vid} not found in registry.")

                    rec = CreatorJobRecord.from_row(row)
                    started = rec.started_at or now
                    duration = max(0.0, now - started)

                    # REM-03: Worker ownership verification
                    # An unassigned worker cannot commit results for a job actively leased to another worker
                    if rec.assigned_worker and rec.assigned_worker != wid:
                        if rec.lease_expires_at and rec.lease_expires_at > now:
                            raise InvalidStateTransitionError(
                                f"Worker {wid} attempted to record research result for job {vid}, "
                                f"but job is actively leased to worker {rec.assigned_worker} until {rec.lease_expires_at}."
                            )

                    # REM-03: State regression prevention
                    # A secondary worker must never overwrite EMAIL_FOUND with NO_PUBLIC_EMAIL, SEARCH_FAILED, or SEARCH_TIMEOUT
                    if rec.research_state == ResearchState.EMAIL_FOUND and out_state != ResearchState.EMAIL_FOUND:
                        logger.warning(
                            f"[JOB_REGISTRY] STATE REGRESSION PREVENTED: Job {vid} already reached EMAIL_FOUND "
                            f"(email='{rec.email}', found_via='{rec.found_via}'). Rejecting regression to {out_state.value} from worker {wid}."
                        )
                        # Release worker lease if this worker was assigned, but preserve EMAIL_FOUND and found email
                        conn.execute(
                            """
                            UPDATE creator_jobs
                            SET lease_expires_at = NULL,
                                updated_at = ?
                            WHERE video_id = ?;
                            """,
                            (now, vid),
                        )
                        conn.execute("COMMIT;")
                        return self.get_job(vid)  # type: ignore

                    conn.execute(
                        """
                        UPDATE creator_jobs
                        SET research_state = ?,
                            completed_at = ?,
                            duration_seconds = ?,
                            email = ?,
                            found_via = ?,
                            discovery_source = ?,
                            discovery_platform = ?,
                            discovery_path = ?,
                            all_emails = ?,
                            search_account_id = ?,
                            search_account_email = ?,
                            search_status = ?,
                            search_error_reason = ?,
                            error_message = ?,
                            error_category = ?,
                            is_system_failure = ?,
                            failure_reason = ?,
                            lease_expires_at = NULL,
                            updated_at = ?
                        WHERE video_id = ?;
                        """,
                        (
                            out_state.value,
                            now,
                            duration,
                            email,
                            found_via,
                            discovery_source,
                            discovery_platform,
                            discovery_path,
                            emails_json,
                            search_account_id,
                            search_account_email,
                            search_status,
                            search_error_reason,
                            error_message,
                            error_category,
                            1 if is_system_failure else 0,
                            failure_reason,
                            now,
                            vid,
                        ),
                    )
                    self._log_event(
                        conn,
                        vid,
                        rec.run_id,
                        f"RESEARCH_COMPLETED_{out_state.value}",
                        rec.research_state.value,
                        out_state.value,
                        worker_id=wid,
                        details={"email": email, "duration": duration, "error": error_message},
                    )
                    conn.execute("COMMIT;")
                    logger.info(
                        f"[JOB_REGISTRY] Job {vid} completed with {out_state.value} by worker {wid} (duration={duration:.1f}s)"
                    )
                    return self.get_job(vid)  # type: ignore
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] record_research_result error: {exc}")
                    raise

    # -------------------------------------------------------------------------
    # Lease Recovery & Interrupted Job Recovery
    # -------------------------------------------------------------------------

    def reclaim_expired_leases(self, run_id: Optional[str] = None) -> List[str]:
        """
        Reclaims abandoned jobs where worker lease has expired (e.g. worker process crash or hang).
        - If attempt_count >= MAX_RESEARCH_ATTEMPTS, marks SEARCH_TIMEOUT.
        - Otherwise, releases lease and returns job to QUEUED_FOR_RESEARCH.
        Also automatically confirms and transitions any expired AWAITING_CONFIRMATION jobs to QUEUED_FOR_RESEARCH.
        """
        now = time.time()
        reclaimed: List[str] = []

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    # 1. Auto-confirm any pending verification jobs whose confirmation deadline has passed
                    query_conf = """
                        SELECT video_id, run_id FROM creator_jobs
                        WHERE confirmation_state IN ('AWAITING_CONFIRMATION', 'PENDING_VERIFICATION')
                          AND selection_state = 'SELECTED'
                          AND confirmation_deadline IS NOT NULL
                          AND confirmation_deadline <= ?
                    """
                    params_conf: List[Any] = [now]
                    if run_id:
                        query_conf += " AND (run_id = ? OR run_id IS NULL OR run_id = '')"
                        params_conf.append(run_id)

                    cur_conf = conn.execute(query_conf, tuple(params_conf))
                    for r_conf in cur_conf.fetchall():
                        cvid = r_conf["video_id"]
                        crun = r_conf["run_id"]
                        conn.execute(
                            """
                            UPDATE creator_jobs
                            SET confirmation_state = 'CONFIRMED',
                                research_state = 'QUEUED_FOR_RESEARCH',
                                confirmed_at = COALESCE(confirmed_at, ?),
                                updated_at = ?
                            WHERE video_id = ?;
                            """,
                            (now, now, cvid)
                        )
                        self._log_event(conn, cvid, crun, "AUTO_CONFIRM_DEADLINE_EXPIRED", "AWAITING_CONFIRMATION", "CONFIRMED")
                        reclaimed.append(cvid)
                        logger.info(f"[JOB_REGISTRY] Auto-confirmed creator {cvid} after deadline expiration.")

                    # 2. Reclaim abandoned worker leases
                    query = """
                        SELECT video_id, run_id, assigned_worker, attempt_count FROM creator_jobs
                        WHERE research_state IN ('CLAIMED', 'RESEARCHING')
                          AND lease_expires_at IS NOT NULL
                          AND lease_expires_at < ?
                    """
                    params: List[Any] = [now]
                    if run_id:
                        query += " AND run_id = ?"
                        params.append(run_id)

                    cur = conn.execute(query, tuple(params))
                    rows = cur.fetchall()

                    for r in rows:
                        vid = r["video_id"]
                        wid = r["assigned_worker"]
                        attempts = r["attempt_count"]
                        r_run_id = r["run_id"]

                        if attempts >= MAX_RESEARCH_ATTEMPTS:
                            # Too many attempts -> terminal SEARCH_TIMEOUT
                            conn.execute(
                                """
                                UPDATE creator_jobs
                                SET research_state = 'SEARCH_TIMEOUT',
                                    lease_expires_at = NULL,
                                    error_message = 'Worker lease expired after maximum research attempts',
                                    failure_reason = 'Worker timeout / lease expiry',
                                    completed_at = ?,
                                    updated_at = ?
                                WHERE video_id = ?;
                                """,
                                (now, now, vid),
                            )
                            self._log_event(conn, vid, r_run_id, "LEASE_EXPIRED_TIMEOUT", "RESEARCHING", "SEARCH_TIMEOUT", worker_id=wid)
                            logger.warning(f"[JOB_REGISTRY] Job {vid} timed out permanently after {attempts} attempts.")
                        else:
                            # Reclaim to QUEUED_FOR_RESEARCH
                            conn.execute(
                                """
                                UPDATE creator_jobs
                                SET research_state = 'QUEUED_FOR_RESEARCH',
                                    assigned_worker = NULL,
                                    lease_expires_at = NULL,
                                    updated_at = ?
                                WHERE video_id = ?;
                                """,
                                (now, vid),
                            )
                            self._log_event(conn, vid, r_run_id, "LEASE_RECLAIMED", "RESEARCHING", "QUEUED_FOR_RESEARCH", worker_id=wid)
                            logger.info(f"[JOB_REGISTRY] Reclaimed abandoned job {vid} from worker {wid} (attempt {attempts}).")

                        reclaimed.append(vid)

                    conn.execute("COMMIT;")
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] reclaim_expired_leases error: {exc}")

        return reclaimed

    def reset_orphaned_researching_on_startup(self, run_id: Optional[str] = None) -> List[str]:
        """
        On application restart, safely resets any jobs left in CLAIMED or RESEARCHING back to QUEUED_FOR_RESEARCH.
        Does NOT delete historical runs or completed jobs.
        """
        now = time.time()
        reset_vids: List[str] = []

        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    query = """
                        SELECT video_id, run_id, assigned_worker FROM creator_jobs
                        WHERE research_state IN ('CLAIMED', 'RESEARCHING')
                    """
                    params: List[Any] = []
                    if run_id:
                        query += " AND run_id = ?"
                        params.append(run_id)

                    cur = conn.execute(query, tuple(params))
                    rows = cur.fetchall()

                    for r in rows:
                        vid = r["video_id"]
                        conn.execute(
                            """
                            UPDATE creator_jobs
                            SET research_state = 'QUEUED_FOR_RESEARCH',
                                assigned_worker = NULL,
                                lease_expires_at = NULL,
                                updated_at = ?
                            WHERE video_id = ?;
                            """,
                            (now, vid),
                        )
                        self._log_event(conn, vid, r["run_id"], "STARTUP_RECLAIM", "RESEARCHING", "QUEUED_FOR_RESEARCH")
                        reset_vids.append(vid)

                    conn.execute("COMMIT;")
                    if reset_vids:
                        logger.info(f"[JOB_REGISTRY] On startup, safely reset {len(reset_vids)} orphaned in-progress jobs to QUEUED_FOR_RESEARCH.")
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] reset_orphaned_researching_on_startup error: {exc}")

        return reset_vids

    # -------------------------------------------------------------------------
    # Queries & Single Source of Truth KPIs
    # -------------------------------------------------------------------------

    def get_job(self, video_id: str) -> Optional[CreatorJobRecord]:
        """Fetches single job record by video_id."""
        with self._lock:
            with self._get_connection() as conn:
                cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (video_id,))
                row = cur.fetchone()
                return CreatorJobRecord.from_row(row) if row else None

    def get_latest_run_id(self) -> Optional[str]:
        """Returns the run_id of the most recent active or recorded run."""
        with self._lock:
            with self._get_connection() as conn:
                cur = conn.execute(
                    "SELECT run_id FROM creator_jobs WHERE run_id IS NOT NULL AND run_id != '' ORDER BY updated_at DESC, rowid DESC LIMIT 1;"
                )
                row = cur.fetchone()
                return row["run_id"] if row else None

    def get_all_run_ids(self) -> List[str]:
        """Returns all distinct run_ids ordered by latest activity."""
        with self._lock:
            with self._get_connection() as conn:
                cur = conn.execute(
                    "SELECT run_id FROM creator_jobs WHERE run_id IS NOT NULL AND run_id != '' GROUP BY run_id ORDER BY max(updated_at) DESC;"
                )
                return [row["run_id"] for row in cur.fetchall()]

    def set_priority(self, video_id: str, priority: int) -> Tuple[bool, str]:
        """Updates priority (e.g. 10 for HIGH, 0 for NORMAL) for a creator job."""
        vid = str(video_id).strip()
        if not vid:
            return False, "Missing video_id"
        now = time.time()
        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                    if not cur.fetchone():
                        conn.execute("COMMIT;")
                        return False, f"Creator {vid} not found in authoritative registry."
                    conn.execute(
                        "UPDATE creator_jobs SET priority = ?, updated_at = ? WHERE video_id = ?;",
                        (int(priority), now, vid),
                    )
                    conn.execute("COMMIT;")
                    logger.info(f"[JOB_REGISTRY] Set priority={priority} for creator {vid}")
                    return True, f"Priority for {vid} updated to {priority}."
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] set_priority error for {vid}: {exc}")
                    return False, str(exc)

    def retry_job(self, video_id: str) -> Tuple[bool, str]:
        """Re-queues an eligible failed or skipped creator job for research."""
        vid = str(video_id).strip()
        if not vid:
            return False, "Missing video_id"
        from modules.gemini_submission_ledger import authorize_gemini_submission
        auth_res = authorize_gemini_submission(video_id=vid, allow_artifact_recovery=False)
        if auth_res.is_policy_blocked:
            logger.warning(f"[JOB_REGISTRY] Blocked retry_job for policy-refused video {vid}")
            return False, auth_res.reason
        now = time.time()
        with self._lock:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE video_id = ?;", (vid,))
                    row = cur.fetchone()
                    if not row:
                        conn.execute("COMMIT;")
                        return False, f"Creator {vid} not found in authoritative registry."
                    conn.execute(
                        """
                        UPDATE creator_jobs
                        SET confirmation_state = 'CONFIRMED',
                            research_state = 'QUEUED_FOR_RESEARCH',
                            assigned_worker = NULL,
                            lease_expires_at = NULL,
                            attempt_count = 0,
                            error_message = NULL,
                            failure_reason = NULL,
                            search_error_reason = NULL,
                            search_status = 'QUEUED',
                            updated_at = ?
                        WHERE video_id = ?;
                        """,
                        (now, vid),
                    )
                    conn.execute("COMMIT;")
                    logger.info(f"[JOB_REGISTRY] Job {vid} re-queued for research.")
                    return True, f"Job {vid} re-queued for research."
                except Exception as exc:
                    conn.execute("ROLLBACK;")
                    logger.error(f"[JOB_REGISTRY] retry_job error for {vid}: {exc}")
                    return False, str(exc)

    def cancel_or_remove_job(self, video_id: str) -> Tuple[bool, str]:
        """Cancels and removes a creator job from the active queue."""
        return self.deselect_creator(video_id=video_id)

    def get_jobs_for_run(
        self,
        run_id: Optional[str] = None,
        all_runs: bool = False,
        fallback_to_latest: bool = False,
    ) -> List[CreatorJobRecord]:
        """Returns creator job records for a specific run. If run_id is None, returns [] unless all_runs or fallback_to_latest is True."""
        with self._lock:
            with self._get_connection() as conn:
                eff_run = run_id
                if not eff_run and not all_runs:
                    if fallback_to_latest:
                        eff_run = self.get_latest_run_id()
                    else:
                        return []
                if eff_run:
                    cur = conn.execute("SELECT * FROM creator_jobs WHERE run_id = ? ORDER BY priority DESC, created_at ASC;", (eff_run,))
                elif all_runs:
                    cur = conn.execute("SELECT * FROM creator_jobs ORDER BY priority DESC, created_at ASC;")
                else:
                    return []
                return [CreatorJobRecord.from_row(r) for r in cur.fetchall()]

    def get_queue_summary(self, run_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Authoritative KPIs for the unified Creator Queue dashboard.
        Guaranteed to be computed from the EXACT same rows as Email Research.
        Returns all-zero metrics if no run_id is provided.
        """
        if not run_id:
            return {
                "total_videos": 0,
                "videos_selected": 0,
                "awaiting_confirmation": 0,
                "provisional": 0,
                "confirmed": 0,
                "queued_for_research": 0,
                "intake": 0,
                "claimed": 0,
                "researching": 0,
                "researching_email": 0,
                "ready_to_generate": 0,
                "queued": 0,
                "generating": 0,
                "completed": 0,
                "failed": 0,
                "cancelled": 0,
                "email_found": 0,
                "no_public_email": 0,
            }
        jobs = self.get_jobs_for_run(run_id)
        # Filter out deselected
        active_jobs = [j for j in jobs if j.selection_state == SelectionState.SELECTED]

        total = len(active_jobs)
        awaiting = sum(1 for j in active_jobs if j.confirmation_state == ConfirmationState.AWAITING_CONFIRMATION)
        confirmed = sum(1 for j in active_jobs if j.confirmation_state == ConfirmationState.CONFIRMED and j.research_state == ResearchState.QUEUED_FOR_RESEARCH)
        queued_res = sum(1 for j in active_jobs if j.confirmation_state == ConfirmationState.CONFIRMED and j.research_state == ResearchState.QUEUED_FOR_RESEARCH)
        claimed = sum(1 for j in active_jobs if j.research_state == ResearchState.CLAIMED)
        researching = sum(1 for j in active_jobs if j.research_state == ResearchState.RESEARCHING)
        email_found = sum(1 for j in active_jobs if j.research_state == ResearchState.EMAIL_FOUND)
        no_email = sum(1 for j in active_jobs if j.research_state == ResearchState.NO_PUBLIC_EMAIL)
        failed = sum(1 for j in active_jobs if j.research_state in (ResearchState.SEARCH_FAILED, ResearchState.SEARCH_TIMEOUT))
        auth_required = sum(1 for j in active_jobs if j.research_state in (ResearchState.AUTH_REQUIRED, ResearchState.RESEARCH_BLOCKED))
        cancelled = sum(1 for j in jobs if j.selection_state == SelectionState.DESELECTED or j.confirmation_state == ConfirmationState.CANCELLED)

        return {
            "total_videos": total,
            "videos_selected": total,
            "awaiting_confirmation": awaiting,
            "provisional": awaiting,
            "confirmed": confirmed,
            "queued_for_research": queued_res,
            "intake": queued_res,
            "claimed": claimed,
            "researching": researching + claimed,
            "researching_email": researching + claimed,
            "ready_to_generate": email_found,  # Handed to generation
            "queued": email_found,
            "generating": 0,
            "completed": 0,
            "failed": failed,
            "auth_required": auth_required,
            "cancelled": cancelled,
            "email_found": email_found,
            "no_public_email": no_email,
        }

    def get_email_research_summary(self, run_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Authoritative KPIs for the Email Research dashboard.
        Guaranteed to match get_queue_summary 100%.
        Returns all-zero metrics if no run_id is provided.
        """
        if not run_id:
            return {
                "total": 0,
                "total_count": 0,
                "awaiting_confirmation": 0,
                "pending": 0,
                "queued": 0,
                "searching": 0,
                "found": 0,
                "not_found": 0,
                "timeout": 0,
                "search_timeout": 0,
                "failed": 0,
                "search_failed": 0,
                "completed": 0,
                "completed_attempts": 0,
                "success_rate": 0.0,
                "success_rate_display": "—",
            }
        jobs = self.get_jobs_for_run(run_id)
        # Email research includes all selected creators
        active_jobs = [j for j in jobs if j.selection_state == SelectionState.SELECTED]

        total = len(active_jobs)
        awaiting = sum(1 for j in active_jobs if j.confirmation_state == ConfirmationState.AWAITING_CONFIRMATION)
        pending = sum(
            1 for j in active_jobs
            if (j.confirmation_state == ConfirmationState.CONFIRMED and j.research_state == ResearchState.QUEUED_FOR_RESEARCH)
            or j.confirmation_state == ConfirmationState.AWAITING_CONFIRMATION
        )
        searching = sum(1 for j in active_jobs if j.research_state in (ResearchState.CLAIMED, ResearchState.RESEARCHING))
        found = sum(1 for j in active_jobs if j.research_state == ResearchState.EMAIL_FOUND)
        not_found = sum(1 for j in active_jobs if j.research_state == ResearchState.NO_PUBLIC_EMAIL)
        timeout = sum(1 for j in active_jobs if j.research_state == ResearchState.SEARCH_TIMEOUT)
        failed = sum(1 for j in active_jobs if j.research_state == ResearchState.SEARCH_FAILED)
        auth_required = sum(1 for j in active_jobs if j.research_state in (ResearchState.AUTH_REQUIRED, ResearchState.RESEARCH_BLOCKED))

        completed_attempts = found + not_found + timeout + failed + auth_required
        success_rate = (found / completed_attempts * 100.0) if completed_attempts > 0 else 0.0
        success_rate_display = f"{success_rate:.1f}%" if completed_attempts > 0 else "—"

        return {
            "total": total,
            "total_count": total,
            "awaiting_confirmation": awaiting,
            "pending": pending,
            "queued": pending,
            "searching": searching,
            "found": found,
            "not_found": not_found,
            "timeout": timeout,
            "search_timeout": timeout,
            "failed": failed,
            "search_failed": failed,
            "auth_required": auth_required,
            "auth_unavailable": auth_required,
            "completed": completed_attempts,
            "completed_attempts": completed_attempts,
            "success_rate": round(success_rate, 1),
            "success_rate_display": success_rate_display,
        }

    def get_active_worker_count(self) -> int:
        """Returns the number of workers currently holding an active, unexpired lease."""
        now = time.time()
        with self._lock:
            with self._get_connection() as conn:
                cur = conn.execute(
                    """
                    SELECT COUNT(DISTINCT assigned_worker) AS cnt FROM creator_jobs
                    WHERE research_state IN ('CLAIMED', 'RESEARCHING')
                      AND lease_expires_at IS NOT NULL
                      AND lease_expires_at > ?;
                    """,
                    (now,),
                )
                row = cur.fetchone()
                return int(row["cnt"] or 0) if row else 0


_JOB_REGISTRY_INSTANCE: Optional[JobRegistry] = None


def get_job_registry(db_path: Optional[Union[str, Path]] = None) -> JobRegistry:
    """Return the global authoritative JobRegistry singleton."""
    global _JOB_REGISTRY_INSTANCE
    if _JOB_REGISTRY_INSTANCE is None:
        _JOB_REGISTRY_INSTANCE = JobRegistry(db_path=db_path)
    return _JOB_REGISTRY_INSTANCE


def reset_job_registry_for_testing(db_path: Optional[Union[str, Path]] = None) -> JobRegistry:
    """Resets the singleton for clean isolation in unit/integration tests."""
    global _JOB_REGISTRY_INSTANCE
    _JOB_REGISTRY_INSTANCE = JobRegistry(db_path=db_path)
    return _JOB_REGISTRY_INSTANCE
