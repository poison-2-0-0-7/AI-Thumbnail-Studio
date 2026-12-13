"""
modules/worker_portal/service.py
================================
Service API and Application Orchestrator for Worker Portal.
Exposes boundary-safe operations for web/API consumers without leaking pipeline internals.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from modules.worker_portal.artifact_service import ArtifactService
from modules.worker_portal.assignment import AssignmentManager
from modules.worker_portal.domain import (
    ArtifactDescriptor,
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
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.rbac import Permission, RBACManager
from modules.worker_portal.state_machine import JobStateMachine

if TYPE_CHECKING:
    from modules.intake.service import IntakeService


class WorkerPortalService:
    """Central API and Service interface for Worker Portal operations."""

    def __init__(
        self,
        db: Optional[WorkerPortalDB] = None,
        artifact_service: Optional[ArtifactService] = None,
        assignment_manager: Optional[AssignmentManager] = None,
        intake_service: Optional[IntakeService] = None,
    ) -> None:
        self.db = db or WorkerPortalDB()
        self.artifacts = artifact_service or ArtifactService(self.db)
        self.assignment = assignment_manager or AssignmentManager(self.db)
        if intake_service is not None:
            self.intake = intake_service
        else:
            from modules.intake.service import IntakeService
            self.intake = IntakeService(db=self.db)

    # -----------------------------------------------------------------------
    # Authentication & Profile
    # -----------------------------------------------------------------------

    def authenticate(self, email: str, password: str) -> Optional[Worker]:
        """Authenticate worker and record login event."""
        worker = self.db.verify_worker_password(email, password)
        if worker:
            self.db.record_event(
                event_type=PortalEventType.AUTH_LOGIN,
                actor_id=worker.worker_id,
                actor_role=worker.role,
                payload={"email": email},
            )
        return worker

    def get_worker(self, worker_id: str) -> Optional[Worker]:
        """Retrieve worker by ID."""
        return self.db.get_worker(worker_id)

    # -----------------------------------------------------------------------
    # Job Operations
    # -----------------------------------------------------------------------

    def list_jobs(self, actor: Worker, filter_params: Optional[JobFilter] = None) -> List[Job]:
        """List jobs with role-checked filtering."""
        RBACManager.verify_permission(actor, Permission.JOB_VIEW)
        return self.db.list_jobs(filter_params)

    def get_job_detail(
        self,
        actor: Worker,
        job_id: str,
    ) -> Tuple[Job, List[ArtifactDescriptor], List[ReviewRecord], List[PortalEvent]]:
        """Retrieve comprehensive detail bundle for a single job."""
        RBACManager.verify_permission(actor, Permission.JOB_VIEW)
        job = self.db.get_job(job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")

        artifacts = self.db.get_artifacts_for_job(job_id)
        reviews = self.db.get_reviews_for_job(job_id)
        events = self.db.get_events_for_job(job_id)
        return job, artifacts, reviews, events

    def claim_job(self, actor: Worker, job_id: str) -> Job:
        """Claim a job for the authenticated worker."""
        RBACManager.verify_permission(actor, Permission.JOB_CLAIM)
        return self.assignment.claim_job(actor, job_id)

    def release_job(self, actor: Worker, job_id: str) -> Job:
        """Release a claimed job back to the general pool."""
        RBACManager.verify_permission(actor, Permission.JOB_RELEASE)
        return self.assignment.release_job(actor, job_id)

    def reassign_job(self, supervisor: Worker, job_id: str, target_worker: Worker) -> Job:
        """Supervisor explicitly reassigns a job."""
        RBACManager.verify_permission(supervisor, Permission.JOB_REASSIGN)
        return self.assignment.reassign_job(supervisor, job_id, target_worker)

    # -----------------------------------------------------------------------
    # Human Review & Actions
    # -----------------------------------------------------------------------

    def submit_review(
        self,
        actor: Worker,
        job_id: str,
        decision: ReviewDecision,
        notes: Optional[str] = None,
    ) -> Tuple[Job, ReviewRecord]:
        """
        Submit an authorized human review decision on a job.
        Updates job status according to deterministic state machine.
        """
        job = self.db.get_job(job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")

        if not RBACManager.can_review_job(actor, job):
            raise PermissionError(f"Worker '{actor.worker_id}' is not authorized to review job '{job_id}'.")

        # Determine target state based on review decision
        if decision == ReviewDecision.APPROVE:
            target_status = JobStatus.APPROVED
            event_type = PortalEventType.REVIEW_APPROVED
        elif decision == ReviewDecision.REJECT:
            target_status = JobStatus.REJECTED
            event_type = PortalEventType.REVIEW_REJECTED
        elif decision == ReviewDecision.REQUEST_REGENERATION:
            target_status = JobStatus.RETRY_PENDING
            event_type = PortalEventType.REGENERATION_REQUESTED
        else:  # FLAG_ISSUE maintains current review state
            target_status = job.status
            event_type = PortalEventType.REVIEW_REQUESTED

        if job.status != target_status:
            JobStateMachine.validate_transition(job.status, target_status)

        # Record review record
        review = self.db.create_review(
            job_id=job.job_id,
            worker_id=actor.worker_id,
            decision=decision,
            notes=notes,
        )

        # Update job status
        updated_job = job.model_copy(update={"status": target_status})
        saved_job = self.db.update_job(updated_job)

        # Record event
        self.db.record_event(
            event_type=event_type,
            job_id=job.job_id,
            video_id=job.video_id,
            actor_id=actor.worker_id,
            actor_role=actor.role,
            payload={"decision": decision.value, "notes": notes, "review_id": review.review_id},
        )

        return saved_job, review

    def request_regeneration(
        self,
        actor: Worker,
        job_id: str,
        reason: str,
    ) -> Job:
        """
        Worker or Supervisor requests controlled pipeline regeneration.
        Transitions job to RETRY_PENDING without invoking generative models directly.
        """
        RBACManager.verify_permission(actor, Permission.JOB_REGENERATE)
        job = self.db.get_job(job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")

        JobStateMachine.validate_transition(job.status, JobStatus.RETRY_PENDING)
        updated_job = job.model_copy(
            update={"status": JobStatus.RETRY_PENDING, "last_error": f"Regeneration requested: {reason}"}
        )
        saved_job = self.db.update_job(updated_job)

        self.db.record_event(
            event_type=PortalEventType.REGENERATION_REQUESTED,
            job_id=job.job_id,
            video_id=job.video_id,
            actor_id=actor.worker_id,
            actor_role=actor.role,
            payload={"reason": reason},
        )
        return saved_job

    # -----------------------------------------------------------------------
    # Pipeline Ingestion Bridge (Non-Invasive Sync)
    # -----------------------------------------------------------------------

    def sync_from_pipeline_run(
        self,
        video_id: str,
        creator_email: str,
        channel_name: Optional[str] = None,
        video_title: Optional[str] = None,
        run_id: Optional[str] = None,
        generation_provider: Optional[str] = None,
        fallback_occurred: bool = False,
        qa_score: Optional[float] = None,
        qa_status: Optional[str] = None,
        ssim_vs_source: Optional[float] = None,
        personalization_status: Optional[str] = None,
        titan_draft_id: Optional[str] = None,
        is_success: bool = True,
        error_message: Optional[str] = None,
    ) -> Job:
        """
        Non-invasively ingest or update job state produced by the Phase 5.8 production pipeline.
        """
        existing = self.db.get_job_by_video_id(video_id)
        target_status = JobStatus.READY_FOR_REVIEW if is_success else JobStatus.FAILED
        if titan_draft_id and is_success:
            target_status = JobStatus.COMPLETED

        if existing:
            updated = existing.model_copy(
                update={
                    "channel_name": channel_name or existing.channel_name,
                    "video_title": video_title or existing.video_title,
                    "status": target_status,
                    "run_id": run_id or existing.run_id,
                    "generation_provider": generation_provider or existing.generation_provider,
                    "fallback_occurred": fallback_occurred,
                    "qa_score": qa_score if qa_score is not None else existing.qa_score,
                    "qa_status": qa_status or existing.qa_status,
                    "ssim_vs_source": ssim_vs_source if ssim_vs_source is not None else existing.ssim_vs_source,
                    "personalization_status": personalization_status or existing.personalization_status,
                    "titan_draft_id": titan_draft_id or existing.titan_draft_id,
                    "last_error": error_message or existing.last_error,
                }
            )
            saved_job = self.db.update_job(updated)
        else:
            saved_job = self.db.create_job(
                video_id=video_id,
                creator_email=creator_email,
                channel_name=channel_name,
                video_title=video_title,
                status=target_status,
            )
            updated = saved_job.model_copy(
                update={
                    "run_id": run_id,
                    "generation_provider": generation_provider,
                    "fallback_occurred": fallback_occurred,
                    "qa_score": qa_score,
                    "qa_status": qa_status,
                    "ssim_vs_source": ssim_vs_source,
                    "personalization_status": personalization_status,
                    "titan_draft_id": titan_draft_id,
                    "last_error": error_message,
                }
            )
            saved_job = self.db.update_job(updated)

        # Register standard artifacts on disk
        self.artifacts.register_pipeline_artifacts(saved_job.job_id, video_id)

        # Record event
        event_type = PortalEventType.GENERATION_SUCCEEDED if is_success else PortalEventType.GENERATION_FAILED
        self.db.record_event(
            event_type=event_type,
            job_id=saved_job.job_id,
            video_id=video_id,
            actor_id="PIPELINE_ORCHESTRATOR",
            payload={
                "provider": generation_provider,
                "fallback_occurred": fallback_occurred,
                "qa_score": qa_score,
                "titan_draft_id": titan_draft_id,
            },
        )
        return saved_job
