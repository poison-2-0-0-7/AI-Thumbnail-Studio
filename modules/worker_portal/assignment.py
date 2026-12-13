"""
modules/worker_portal/assignment.py
===================================
Worker Assignment and Work Distribution Manager.
Enforces thread-safe job claiming, voluntary release, supervisor reassignment, and stale lease cleanup.
"""

from __future__ import annotations

from datetime import datetime, timezone
import threading
from typing import Optional

from modules.worker_portal.domain import (
    Job,
    JobStatus,
    PortalEventType,
    Worker,
    WorkerRole,
    WorkerStatus,
)
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.state_machine import JobStateMachine


class AssignmentConflictError(Exception):
    """Raised when a worker attempts to claim a job already assigned to another worker."""

    pass


class AssignmentManager:
    """Thread-safe assignment orchestrator for Worker Portal jobs."""

    def __init__(self, db: WorkerPortalDB) -> None:
        self.db = db
        self._lock = threading.Lock()

    def claim_job(self, worker: Worker, job_id: str) -> Job:
        """
        Thread-safely claim an available job for a worker.
        Idempotent if worker already holds the claim.
        """
        if worker.status != WorkerStatus.ACTIVE:
            raise ValueError(f"Worker '{worker.worker_id}' is inactive; cannot claim jobs.")

        with self._lock:
            job = self.db.get_job(job_id)
            if not job:
                raise ValueError(f"Job not found: {job_id}")

            # Idempotency check: Already assigned to this worker
            if job.assigned_worker_id == worker.worker_id:
                return job

            # Conflict check: Assigned to someone else
            if job.assigned_worker_id is not None and job.assigned_worker_id != worker.worker_id:
                raise AssignmentConflictError(
                    f"Job '{job_id}' is already claimed by worker '{job.assigned_worker_id}'."
                )

            now_iso = datetime.now(timezone.utc).isoformat()
            target_status = JobStatus.ASSIGNED if job.status == JobStatus.QUEUED else job.status

            if job.status != target_status:
                JobStateMachine.validate_transition(job.status, target_status)

            updated = job.model_copy(
                update={
                    "assigned_worker_id": worker.worker_id,
                    "assigned_at": now_iso,
                    "status": target_status,
                }
            )
            saved_job = self.db.update_job(updated)

            self.db.record_event(
                event_type=PortalEventType.JOB_ASSIGNED,
                job_id=job.job_id,
                video_id=job.video_id,
                actor_id=worker.worker_id,
                actor_role=worker.role,
                payload={"assigned_to": worker.worker_id, "previous_status": job.status.value},
            )
            return saved_job

    def release_job(self, worker: Worker, job_id: str) -> Job:
        """
        Release a job claim back to the unassigned queue.
        Workers can only release their own jobs; Supervisors/Admins can release any job.
        """
        with self._lock:
            job = self.db.get_job(job_id)
            if not job:
                raise ValueError(f"Job not found: {job_id}")

            if job.assigned_worker_id is None:
                return job  # Already unassigned

            if worker.role not in (WorkerRole.ADMIN, WorkerRole.SUPERVISOR) and job.assigned_worker_id != worker.worker_id:
                raise PermissionError(
                    f"Worker '{worker.worker_id}' cannot release job claimed by '{job.assigned_worker_id}'."
                )

            target_status = JobStatus.QUEUED if job.status == JobStatus.ASSIGNED else job.status
            if job.status != target_status:
                JobStateMachine.validate_transition(job.status, target_status)

            prev_worker = job.assigned_worker_id
            updated = job.model_copy(
                update={
                    "assigned_worker_id": None,
                    "assigned_at": None,
                    "status": target_status,
                }
            )
            saved_job = self.db.update_job(updated)

            self.db.record_event(
                event_type=PortalEventType.JOB_RELEASED,
                job_id=job.job_id,
                video_id=job.video_id,
                actor_id=worker.worker_id,
                actor_role=worker.role,
                payload={"released_by": worker.worker_id, "previous_assignee": prev_worker},
            )
            return saved_job

    def reassign_job(self, supervisor: Worker, job_id: str, target_worker: Worker) -> Job:
        """Supervisor/Admin explicitly reassigns a job to another worker."""
        if supervisor.role not in (WorkerRole.ADMIN, WorkerRole.SUPERVISOR):
            raise PermissionError("Only Supervisors or Admins can reassign jobs.")

        if target_worker.status != WorkerStatus.ACTIVE:
            raise ValueError(f"Target worker '{target_worker.worker_id}' is inactive.")

        with self._lock:
            job = self.db.get_job(job_id)
            if not job:
                raise ValueError(f"Job not found: {job_id}")

            now_iso = datetime.now(timezone.utc).isoformat()
            prev_worker = job.assigned_worker_id
            updated = job.model_copy(
                update={
                    "assigned_worker_id": target_worker.worker_id,
                    "assigned_at": now_iso,
                }
            )
            saved_job = self.db.update_job(updated)

            self.db.record_event(
                event_type=PortalEventType.JOB_REASSIGNED,
                job_id=job.job_id,
                video_id=job.video_id,
                actor_id=supervisor.worker_id,
                actor_role=supervisor.role,
                payload={"reassigned_by": supervisor.worker_id, "from_worker": prev_worker, "to_worker": target_worker.worker_id},
            )
            return saved_job
