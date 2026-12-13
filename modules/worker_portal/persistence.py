"""
modules/worker_portal/persistence.py
====================================
SQLite Database Persistence Layer for Worker Portal.
Manages durable records for workers, jobs, reviews, artifacts, and immutable events.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional
import uuid

from loguru import logger

from modules.worker_portal.domain import (
    ArtifactDescriptor,
    ArtifactType,
    IntakeFilter,
    IntakeRecord,
    IntakeStatus,
    Job,
    JobFilter,
    JobStatus,
    PortalEvent,
    PortalEventType,
    ReviewDecision,
    ReviewRecord,
    Worker,
    WorkerRole,
    WorkerStatus,
)

DEFAULT_PORTAL_DB_PATH = Path("data/worker_portal.db")


def _hash_password(password: str, salt: Optional[str] = None) -> tuple[str, str]:
    """Generate SHA-256 password hash with salt."""
    if not salt:
        salt = uuid.uuid4().hex
    hasher = hashlib.sha256()
    hasher.update((salt + password).encode("utf-8"))
    return hasher.hexdigest(), salt


class WorkerPortalDB:
    """Manages SQLite storage and transactions for the Worker Portal."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or DEFAULT_PORTAL_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        """Create tables, constraints, and indexes idempotently."""
        with self._get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workers (
                    worker_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'WORKER',
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    created_at TEXT NOT NULL,
                    last_active_at TEXT
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    video_id TEXT NOT NULL UNIQUE,
                    creator_email TEXT NOT NULL,
                    channel_name TEXT,
                    video_title TEXT,
                    status TEXT NOT NULL DEFAULT 'QUEUED',
                    assigned_worker_id TEXT,
                    assigned_at TEXT,
                    run_id TEXT,
                    generation_provider TEXT,
                    fallback_occurred INTEGER DEFAULT 0,
                    qa_score REAL,
                    qa_status TEXT,
                    ssim_vs_source REAL,
                    personalization_status TEXT,
                    titan_draft_id TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (assigned_worker_id) REFERENCES workers(worker_id)
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_assigned ON jobs(assigned_worker_id);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reviews (
                    review_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    worker_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    notes TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id),
                    FOREIGN KEY (worker_id) REFERENCES workers(worker_id)
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reviews_job ON reviews(job_id);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    artifact_type TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT 'image/png',
                    file_size_bytes INTEGER NOT NULL DEFAULT 0,
                    relative_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id)
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_artifacts_job ON artifacts(job_id);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS portal_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    job_id TEXT,
                    video_id TEXT,
                    actor_id TEXT NOT NULL DEFAULT 'SYSTEM',
                    actor_role TEXT,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    timestamp TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_events_job ON portal_events(job_id);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    worker_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY (worker_id) REFERENCES workers(worker_id)
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS intakes (
                    intake_id TEXT PRIMARY KEY,
                    creator_name TEXT,
                    creator_email TEXT NOT NULL,
                    channel_name TEXT,
                    video_id TEXT NOT NULL,
                    video_title TEXT,
                    video_url TEXT,
                    source_thumbnail_url TEXT,
                    source_thumbnail_path TEXT,
                    status TEXT NOT NULL DEFAULT 'INTAKE_RECEIVED',
                    validation_passed INTEGER,
                    validation_errors_json TEXT NOT NULL DEFAULT '[]',
                    is_duplicate INTEGER DEFAULT 0,
                    duplicate_of_intake_id TEXT,
                    approved_by TEXT,
                    approved_at TEXT,
                    rejected_by TEXT,
                    rejected_at TEXT,
                    rejection_reason TEXT,
                    cancelled_by TEXT,
                    cancelled_at TEXT,
                    cancellation_reason TEXT,
                    linked_job_id TEXT,
                    run_id TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_intakes_video ON intakes(video_id);
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_intakes_creator ON intakes(creator_email);
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_intakes_status ON intakes(status);
                """
            )

    # -----------------------------------------------------------------------
    # Worker Operations
    # -----------------------------------------------------------------------

    def create_worker(
        self,
        name: str,
        email: str,
        password: str,
        role: WorkerRole = WorkerRole.WORKER,
        worker_id: Optional[str] = None,
    ) -> Worker:
        """Register a new worker with hashed password."""
        w_id = worker_id or f"worker_{uuid.uuid4().hex[:12]}"
        pwd_hash, salt = _hash_password(password)
        now_iso = datetime.now(timezone.utc).isoformat()
        worker = Worker(
            worker_id=w_id,
            name=name,
            email=email,
            role=role,
            status=WorkerStatus.ACTIVE,
            created_at=now_iso,
            last_active_at=now_iso,
        )
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO workers (worker_id, name, email, password_hash, salt, role, status, created_at, last_active_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    worker.worker_id,
                    worker.name,
                    worker.email,
                    pwd_hash,
                    salt,
                    worker.role.value,
                    worker.status.value,
                    worker.created_at,
                    worker.last_active_at,
                ),
            )
        return worker

    def verify_worker_password(self, email: str, password: str) -> Optional[Worker]:
        """Validate worker credentials and return Worker entity if valid."""
        clean_email = email.strip().lower()
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM workers WHERE LOWER(email) = ? AND status = 'ACTIVE';",
                (clean_email,),
            ).fetchone()
            if not row:
                return None
            expected_hash, _ = _hash_password(password, salt=row["salt"])
            if expected_hash == row["password_hash"]:
                # Update last active timestamp
                now_iso = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    "UPDATE workers SET last_active_at = ? WHERE worker_id = ?;",
                    (now_iso, row["worker_id"]),
                )
                return Worker(
                    worker_id=row["worker_id"],
                    name=row["name"],
                    email=row["email"],
                    role=WorkerRole(row["role"]),
                    status=WorkerStatus(row["status"]),
                    created_at=row["created_at"],
                    last_active_at=now_iso,
                )
        return None

    def get_worker(self, worker_id: str) -> Optional[Worker]:
        """Fetch worker by ID."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM workers WHERE worker_id = ?;", (worker_id,)).fetchone()
            if not row:
                return None
            return Worker(
                worker_id=row["worker_id"],
                name=row["name"],
                email=row["email"],
                role=WorkerRole(row["role"]),
                status=WorkerStatus(row["status"]),
                created_at=row["created_at"],
                last_active_at=row["last_active_at"],
            )

    def list_workers(self) -> List[Worker]:
        """List all registered workers."""
        with self._get_connection() as conn:
            rows = conn.execute("SELECT * FROM workers ORDER BY created_at ASC;").fetchall()
            return [
                Worker(
                    worker_id=r["worker_id"],
                    name=r["name"],
                    email=r["email"],
                    role=WorkerRole(r["role"]),
                    status=WorkerStatus(r["status"]),
                    created_at=r["created_at"],
                    last_active_at=r["last_active_at"],
                )
                for r in rows
            ]

    # -----------------------------------------------------------------------
    # Job Operations
    # -----------------------------------------------------------------------

    def create_job(
        self,
        video_id: str,
        creator_email: str,
        channel_name: Optional[str] = None,
        video_title: Optional[str] = None,
        status: JobStatus = JobStatus.QUEUED,
        job_id: Optional[str] = None,
    ) -> Job:
        """Create a new job record."""
        j_id = job_id or f"job_{uuid.uuid4().hex[:12]}"
        now_iso = datetime.now(timezone.utc).isoformat()
        job = Job(
            job_id=j_id,
            video_id=video_id,
            creator_email=creator_email,
            channel_name=channel_name,
            video_title=video_title,
            status=status,
            created_at=now_iso,
            updated_at=now_iso,
        )
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, video_id, creator_email, channel_name, video_title,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    job.job_id,
                    job.video_id,
                    job.creator_email,
                    job.channel_name,
                    job.video_title,
                    job.status.value,
                    job.created_at,
                    job.updated_at,
                ),
            )
        return job

    def get_job(self, job_id: str) -> Optional[Job]:
        """Fetch job by job_id."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?;", (job_id,)).fetchone()
            if not row:
                return None
            return self._row_to_job(row)

    def get_job_by_video_id(self, video_id: str) -> Optional[Job]:
        """Fetch job by YouTube video_id."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE video_id = ?;", (video_id,)).fetchone()
            if not row:
                return None
            return self._row_to_job(row)

    def update_job(self, job: Job) -> Job:
        """Persist updated job fields."""
        now_iso = datetime.now(timezone.utc).isoformat()
        updated_job = job.model_copy(update={"updated_at": now_iso})
        with self._get_connection() as conn:
            conn.execute(
                """
                UPDATE jobs SET
                    channel_name = ?,
                    video_title = ?,
                    status = ?,
                    assigned_worker_id = ?,
                    assigned_at = ?,
                    run_id = ?,
                    generation_provider = ?,
                    fallback_occurred = ?,
                    qa_score = ?,
                    qa_status = ?,
                    ssim_vs_source = ?,
                    personalization_status = ?,
                    titan_draft_id = ?,
                    last_error = ?,
                    updated_at = ?
                WHERE job_id = ?;
                """,
                (
                    updated_job.channel_name,
                    updated_job.video_title,
                    updated_job.status.value,
                    updated_job.assigned_worker_id,
                    updated_job.assigned_at,
                    updated_job.run_id,
                    updated_job.generation_provider,
                    1 if updated_job.fallback_occurred else 0,
                    updated_job.qa_score,
                    updated_job.qa_status,
                    updated_job.ssim_vs_source,
                    updated_job.personalization_status,
                    updated_job.titan_draft_id,
                    updated_job.last_error,
                    updated_job.updated_at,
                    updated_job.job_id,
                ),
            )
        return updated_job

    def list_jobs(self, filter_params: Optional[JobFilter] = None) -> List[Job]:
        """Query jobs with filtering and pagination."""
        f = filter_params or JobFilter()
        clauses: List[str] = []
        params: List[Any] = []

        if f.status:
            clauses.append("status = ?")
            params.append(f.status.value)
        if f.assigned_worker_id:
            clauses.append("assigned_worker_id = ?")
            params.append(f.assigned_worker_id)
        if f.unassigned_only:
            clauses.append("assigned_worker_id IS NULL")
        if f.video_id:
            clauses.append("video_id = ?")
            params.append(f.video_id)
        if f.search_query:
            clauses.append("(video_id LIKE ? OR creator_email LIKE ? OR channel_name LIKE ? OR video_title LIKE ?)")
            q = f"%{f.search_query}%"
            params.extend([q, q, q, q])

        where_stmt = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT * FROM jobs {where_stmt} ORDER BY created_at DESC LIMIT ? OFFSET ?;"
        params.extend([f.limit, f.offset])

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_job(r) for r in rows]

    def _row_to_job(self, row: sqlite3.Row) -> Job:
        return Job(
            job_id=row["job_id"],
            video_id=row["video_id"],
            creator_email=row["creator_email"],
            channel_name=row["channel_name"],
            video_title=row["video_title"],
            status=JobStatus(row["status"]),
            assigned_worker_id=row["assigned_worker_id"],
            assigned_at=row["assigned_at"],
            run_id=row["run_id"],
            generation_provider=row["generation_provider"],
            fallback_occurred=bool(row["fallback_occurred"]),
            qa_score=row["qa_score"],
            qa_status=row["qa_status"],
            ssim_vs_source=row["ssim_vs_source"],
            personalization_status=row["personalization_status"],
            titan_draft_id=row["titan_draft_id"],
            last_error=row["last_error"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # -----------------------------------------------------------------------
    # Review Operations
    # -----------------------------------------------------------------------

    def create_review(
        self,
        job_id: str,
        worker_id: str,
        decision: ReviewDecision,
        notes: Optional[str] = None,
    ) -> ReviewRecord:
        """Record a human review."""
        rev = ReviewRecord(
            job_id=job_id,
            worker_id=worker_id,
            decision=decision,
            notes=notes,
        )
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO reviews (review_id, job_id, worker_id, decision, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    rev.review_id,
                    rev.job_id,
                    rev.worker_id,
                    rev.decision.value,
                    rev.notes,
                    rev.created_at,
                ),
            )
        return rev

    def get_reviews_for_job(self, job_id: str) -> List[ReviewRecord]:
        """Fetch all reviews submitted for a job."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM reviews WHERE job_id = ? ORDER BY created_at ASC;",
                (job_id,),
            ).fetchall()
            return [
                ReviewRecord(
                    review_id=r["review_id"],
                    job_id=r["job_id"],
                    worker_id=r["worker_id"],
                    decision=ReviewDecision(r["decision"]),
                    notes=r["notes"],
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    # -----------------------------------------------------------------------
    # Artifact Operations
    # -----------------------------------------------------------------------

    def register_artifact(
        self,
        job_id: str,
        artifact_type: ArtifactType,
        relative_path: str,
        file_size_bytes: int = 0,
        mime_type: str = "image/png",
    ) -> ArtifactDescriptor:
        """Register a visual or metadata artifact descriptor."""
        art = ArtifactDescriptor(
            job_id=job_id,
            artifact_type=artifact_type,
            relative_path=relative_path,
            file_size_bytes=file_size_bytes,
            mime_type=mime_type,
        )
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO artifacts (artifact_id, job_id, artifact_type, mime_type, file_size_bytes, relative_path, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    art.artifact_id,
                    art.job_id,
                    art.artifact_type.value,
                    art.mime_type,
                    art.file_size_bytes,
                    art.relative_path,
                    art.created_at,
                ),
            )
        return art

    def get_artifacts_for_job(self, job_id: str) -> List[ArtifactDescriptor]:
        """Fetch all artifacts registered for a job."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE job_id = ? ORDER BY created_at ASC;",
                (job_id,),
            ).fetchall()
            return [
                ArtifactDescriptor(
                    artifact_id=r["artifact_id"],
                    job_id=r["job_id"],
                    artifact_type=ArtifactType(r["artifact_type"]),
                    mime_type=r["mime_type"],
                    file_size_bytes=r["file_size_bytes"],
                    relative_path=r["relative_path"],
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def get_artifact(self, artifact_id: str) -> Optional[ArtifactDescriptor]:
        """Fetch single artifact by ID."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE artifact_id = ?;",
                (artifact_id,),
            ).fetchone()
            if not row:
                return None
            return ArtifactDescriptor(
                artifact_id=row["artifact_id"],
                job_id=row["job_id"],
                artifact_type=ArtifactType(row["artifact_type"]),
                mime_type=row["mime_type"],
                file_size_bytes=row["file_size_bytes"],
                relative_path=row["relative_path"],
                created_at=row["created_at"],
            )

    # -----------------------------------------------------------------------
    # Event / Audit Operations
    # -----------------------------------------------------------------------

    def record_event(
        self,
        event_type: PortalEventType,
        job_id: Optional[str] = None,
        video_id: Optional[str] = None,
        actor_id: Optional[str] = "SYSTEM",
        actor_role: Optional[WorkerRole] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> PortalEvent:
        """Append an immutable event to the audit trail."""
        event = PortalEvent(
            event_type=event_type,
            job_id=job_id,
            video_id=video_id,
            actor_id=actor_id,
            actor_role=actor_role,
            payload=payload or {},
        )
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO portal_events (event_id, event_type, job_id, video_id, actor_id, actor_role, payload_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    event.event_id,
                    event.event_type.value,
                    event.job_id,
                    event.video_id,
                    event.actor_id,
                    event.actor_role.value if event.actor_role else None,
                    json.dumps(event.payload),
                    event.timestamp,
                ),
            )
        return event

    def get_events_for_job(self, job_id: str) -> List[PortalEvent]:
        """Fetch audit timeline for a specific job."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM portal_events WHERE job_id = ? ORDER BY timestamp ASC;",
                (job_id,),
            ).fetchall()
            return [
                PortalEvent(
                    event_id=r["event_id"],
                    event_type=PortalEventType(r["event_type"]),
                    job_id=r["job_id"],
                    video_id=r["video_id"],
                    actor_id=r["actor_id"],
                    actor_role=WorkerRole(r["actor_role"]) if r["actor_role"] else None,
                    payload=json.loads(r["payload_json"]),
                    timestamp=r["timestamp"],
                )
                for r in rows
            ]

    # -----------------------------------------------------------------------
    # Session Management
    # -----------------------------------------------------------------------

    def create_session(self, worker_id: str, duration_hours: int = 24, ttl_hours: Optional[int] = None) -> str:
        """Create a new authenticated session token."""
        effective_hours = ttl_hours if ttl_hours is not None else duration_hours
        token = f"tok_{uuid.uuid4().hex}"
        now_dt = datetime.now(timezone.utc)
        expires_dt = now_dt.timestamp() + (effective_hours * 3600)
        expires_iso = datetime.fromtimestamp(expires_dt, tz=timezone.utc).isoformat()
        now_iso = now_dt.isoformat()

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO sessions (token, worker_id, created_at, expires_at)
                VALUES (?, ?, ?, ?);
                """,
                (token, worker_id, now_iso, expires_iso),
            )
        return token

    def get_session_worker(self, token: str) -> Optional[Worker]:
        """Validate bearer token and return active Worker entity."""
        if not token:
            return None
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._get_connection() as conn:
            row = conn.execute(
                """
                SELECT w.* FROM sessions s
                JOIN workers w ON s.worker_id = w.worker_id
                WHERE s.token = ? AND s.expires_at > ? AND w.status = 'ACTIVE';
                """,
                (token, now_iso),
            ).fetchone()
            if not row:
                return None
            # Update last active
            conn.execute(
                "UPDATE workers SET last_active_at = ? WHERE worker_id = ?;",
                (now_iso, row["worker_id"]),
            )
            return Worker(
                worker_id=row["worker_id"],
                name=row["name"],
                email=row["email"],
                role=WorkerRole(row["role"]),
                status=WorkerStatus(row["status"]),
                created_at=row["created_at"],
                last_active_at=now_iso,
            )

    def delete_session(self, token: str) -> bool:
        """Invalidate session token."""
        if not token:
            return False
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM sessions WHERE token = ?;", (token,))
            return cursor.rowcount > 0

    # -----------------------------------------------------------------------
    # Dashboard Aggregations
    # -----------------------------------------------------------------------

    def get_dashboard_counts(self, worker_id: Optional[str] = None) -> Dict[str, int]:
        """Aggregate high-level job counts for operational dashboard."""
        with self._get_connection() as conn:
            total_jobs = conn.execute("SELECT COUNT(*) as c FROM jobs;").fetchone()["c"]
            queued = conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status = 'QUEUED';").fetchone()["c"]
            processing = conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status = 'PROCESSING';").fetchone()["c"]
            review_required = conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status = 'READY_FOR_REVIEW';").fetchone()["c"]
            failed = conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status = 'FAILED';").fetchone()["c"]
            completed = conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status = 'COMPLETED';").fetchone()["c"]

            assigned_to_me = 0
            if worker_id:
                assigned_to_me = conn.execute(
                    "SELECT COUNT(*) as c FROM jobs WHERE assigned_worker_id = ?;",
                    (worker_id,),
                ).fetchone()["c"]

            return {
                "total_jobs": total_jobs,
                "assigned_to_me": assigned_to_me,
                "queued": queued,
                "processing": processing,
                "review_required": review_required,
                "failed": failed,
                "completed": completed,
            }

    # -----------------------------------------------------------------------
    # Intake Operations
    # -----------------------------------------------------------------------

    def _row_to_intake(self, row: sqlite3.Row) -> IntakeRecord:
        """Convert a database row to an IntakeRecord domain entity."""
        return IntakeRecord(
            intake_id=row["intake_id"],
            creator_name=row["creator_name"],
            creator_email=row["creator_email"],
            channel_name=row["channel_name"],
            video_id=row["video_id"],
            video_title=row["video_title"],
            video_url=row["video_url"],
            source_thumbnail_url=row["source_thumbnail_url"],
            source_thumbnail_path=row["source_thumbnail_path"],
            status=IntakeStatus(row["status"]),
            validation_passed=bool(row["validation_passed"]) if row["validation_passed"] is not None else None,
            validation_errors=json.loads(row["validation_errors_json"]) if row["validation_errors_json"] else [],
            is_duplicate=bool(row["is_duplicate"]),
            duplicate_of_intake_id=row["duplicate_of_intake_id"],
            approved_by=row["approved_by"],
            approved_at=row["approved_at"],
            rejected_by=row["rejected_by"],
            rejected_at=row["rejected_at"],
            rejection_reason=row["rejection_reason"],
            cancelled_by=row["cancelled_by"],
            cancelled_at=row["cancelled_at"],
            cancellation_reason=row["cancellation_reason"],
            linked_job_id=row["linked_job_id"],
            run_id=row["run_id"],
            metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else {},
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create_intake(
        self,
        video_id: str,
        creator_email: str,
        creator_name: Optional[str] = None,
        channel_name: Optional[str] = None,
        video_title: Optional[str] = None,
        video_url: Optional[str] = None,
        source_thumbnail_url: Optional[str] = None,
        source_thumbnail_path: Optional[str] = None,
        status: IntakeStatus = IntakeStatus.INTAKE_RECEIVED,
        metadata: Optional[Dict[str, Any]] = None,
        intake_id: Optional[str] = None,
    ) -> IntakeRecord:
        """Create and persist a new intake record."""
        i_id = intake_id or f"intake_{uuid.uuid4().hex[:12]}"
        now_iso = datetime.now(timezone.utc).isoformat()
        intake = IntakeRecord(
            intake_id=i_id,
            creator_name=creator_name,
            creator_email=creator_email,
            channel_name=channel_name,
            video_id=video_id,
            video_title=video_title,
            video_url=video_url,
            source_thumbnail_url=source_thumbnail_url,
            source_thumbnail_path=source_thumbnail_path,
            status=status,
            metadata=metadata or {},
            created_at=now_iso,
            updated_at=now_iso,
        )
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO intakes (
                    intake_id, creator_name, creator_email, channel_name, video_id,
                    video_title, video_url, source_thumbnail_url, source_thumbnail_path,
                    status, validation_passed, validation_errors_json, is_duplicate,
                    duplicate_of_intake_id, approved_by, approved_at, rejected_by, rejected_at,
                    rejection_reason, cancelled_by, cancelled_at, cancellation_reason,
                    linked_job_id, run_id, metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    intake.intake_id,
                    intake.creator_name,
                    intake.creator_email,
                    intake.channel_name,
                    intake.video_id,
                    intake.video_title,
                    intake.video_url,
                    intake.source_thumbnail_url,
                    intake.source_thumbnail_path,
                    intake.status.value,
                    1 if intake.validation_passed else (0 if intake.validation_passed is False else None),
                    json.dumps(intake.validation_errors),
                    1 if intake.is_duplicate else 0,
                    intake.duplicate_of_intake_id,
                    intake.approved_by,
                    intake.approved_at,
                    intake.rejected_by,
                    intake.rejected_at,
                    intake.rejection_reason,
                    intake.cancelled_by,
                    intake.cancelled_at,
                    intake.cancellation_reason,
                    intake.linked_job_id,
                    intake.run_id,
                    json.dumps(intake.metadata),
                    intake.created_at,
                    intake.updated_at,
                ),
            )
        return intake

    def get_intake(self, intake_id: str) -> Optional[IntakeRecord]:
        """Fetch an intake record by ID."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM intakes WHERE intake_id = ?;", (intake_id,)).fetchone()
            if not row:
                return None
            return self._row_to_intake(row)

    def get_intake_by_video_id(self, video_id: str) -> Optional[IntakeRecord]:
        """Fetch latest intake record by video ID."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM intakes WHERE video_id = ? ORDER BY created_at DESC LIMIT 1;",
                (video_id,),
            ).fetchone()
            if not row:
                return None
            return self._row_to_intake(row)

    def list_intakes(self, filter_params: Optional[IntakeFilter] = None) -> List[IntakeRecord]:
        """List intake records with optional filtering."""
        query = "SELECT * FROM intakes WHERE 1=1"
        params: List[Any] = []

        if filter_params:
            if filter_params.status:
                query += " AND status = ?"
                params.append(filter_params.status.value)
            if filter_params.video_id:
                query += " AND video_id = ?"
                params.append(filter_params.video_id)
            if filter_params.creator_email:
                query += " AND LOWER(creator_email) = ?"
                params.append(filter_params.creator_email.strip().lower())
            if filter_params.search_query:
                q = f"%{filter_params.search_query.strip()}%"
                query += " AND (video_id LIKE ? OR creator_email LIKE ? OR channel_name LIKE ? OR video_title LIKE ?)"
                params.extend([q, q, q, q])

            query += " ORDER BY created_at DESC LIMIT ? OFFSET ?;"
            params.extend([filter_params.limit, filter_params.offset])
        else:
            query += " ORDER BY created_at DESC;"

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_intake(r) for r in rows]

    def update_intake(self, intake: IntakeRecord) -> IntakeRecord:
        """Update an existing intake record."""
        now_iso = datetime.now(timezone.utc).isoformat()
        updated = intake.model_copy(update={"updated_at": now_iso})
        with self._get_connection() as conn:
            conn.execute(
                """
                UPDATE intakes SET
                    creator_name = ?,
                    creator_email = ?,
                    channel_name = ?,
                    video_id = ?,
                    video_title = ?,
                    video_url = ?,
                    source_thumbnail_url = ?,
                    source_thumbnail_path = ?,
                    status = ?,
                    validation_passed = ?,
                    validation_errors_json = ?,
                    is_duplicate = ?,
                    duplicate_of_intake_id = ?,
                    approved_by = ?,
                    approved_at = ?,
                    rejected_by = ?,
                    rejected_at = ?,
                    rejection_reason = ?,
                    cancelled_by = ?,
                    cancelled_at = ?,
                    cancellation_reason = ?,
                    linked_job_id = ?,
                    run_id = ?,
                    metadata_json = ?,
                    updated_at = ?
                WHERE intake_id = ?;
                """,
                (
                    updated.creator_name,
                    updated.creator_email,
                    updated.channel_name,
                    updated.video_id,
                    updated.video_title,
                    updated.video_url,
                    updated.source_thumbnail_url,
                    updated.source_thumbnail_path,
                    updated.status.value,
                    1 if updated.validation_passed else (0 if updated.validation_passed is False else None),
                    json.dumps(updated.validation_errors),
                    1 if updated.is_duplicate else 0,
                    updated.duplicate_of_intake_id,
                    updated.approved_by,
                    updated.approved_at,
                    updated.rejected_by,
                    updated.rejected_at,
                    updated.rejection_reason,
                    updated.cancelled_by,
                    updated.cancelled_at,
                    updated.cancellation_reason,
                    updated.linked_job_id,
                    updated.run_id,
                    json.dumps(updated.metadata),
                    updated.updated_at,
                    updated.intake_id,
                ),
            )
        return updated


