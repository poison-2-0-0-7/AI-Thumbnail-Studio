"""
modules/intake/admission_adapter.py
===================================
Single controlled production admission adapter bridging approved IntakeRecords
with the frozen production pipeline and Worker Portal.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from modules.worker_portal.domain import (
    IntakeRecord,
    IntakeStatus,
    Job,
    JobStatus,
    PortalEventType,
    Worker,
)
from modules.worker_portal.integration_events import (
    PipelineEventType,
    PipelineIntegrationEvent,
)
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.pipeline_adapter import PipelineIntegrationAdapter


class AdmissionError(Exception):
    """Raised when production admission criteria are not satisfied."""

    pass


class IntakeAdmissionAdapter:
    """
    Orchestrates the transactional handoff from approved IntakeRecord
    into the existing certified production pipeline.
    """

    def __init__(self, db: WorkerPortalDB, pipeline_adapter: Optional[PipelineIntegrationAdapter] = None) -> None:
        self.db = db
        self.pipeline_adapter = pipeline_adapter

    def admit_to_production(
        self,
        intake: IntakeRecord,
        actor: Worker,
        run_id: Optional[str] = None,
    ) -> Tuple[IntakeRecord, Job]:
        """
        Admit an approved intake into production queue.
        Enforces idempotency and guarantees EXACTLY ONE production job per intake.
        """
        # 1. State check
        if intake.status not in (IntakeStatus.APPROVED, IntakeStatus.QUEUED_FOR_PRODUCTION):
            raise AdmissionError(f"Cannot admit intake '{intake.intake_id}' with status '{intake.status.value}'. Must be 'APPROVED'.")

        # 2. Check if job already exists (Idempotency)
        existing_job = None
        if intake.linked_job_id:
            existing_job = self.db.get_job(intake.linked_job_id)
        if not existing_job:
            existing_job = self.db.get_job_by_video_id(intake.video_id)

        effective_run_id = run_id or intake.run_id or "run_intake_admission"

        if existing_job:
            # Job already exists -> link and return idempotently
            if intake.linked_job_id != existing_job.job_id or intake.status != IntakeStatus.QUEUED_FOR_PRODUCTION:
                updated_intake = intake.model_copy(update={
                    "linked_job_id": existing_job.job_id,
                    "status": IntakeStatus.QUEUED_FOR_PRODUCTION,
                    "run_id": effective_run_id,
                })
                intake = self.db.update_intake(updated_intake)
            return intake, existing_job

        # 3. Publish ingestion event to production pipeline adapter if available
        if self.pipeline_adapter:
            r = self.pipeline_adapter.publish_event(PipelineIntegrationEvent(
                event_type=PipelineEventType.JOB_INGESTED,
                video_id=intake.video_id,
                creator_email=intake.creator_email,
                channel_name=intake.channel_name,
                video_title=intake.video_title,
                run_id=effective_run_id,
                idempotency_key=f"ingest:{intake.video_id}",
            ))
            if not r.success and not r.is_duplicate:
                raise AdmissionError(f"Production pipeline adapter rejected ingestion for video '{intake.video_id}': {r.error}")

        # 4. Fetch or create the production job in DB
        job = self.db.get_job_by_video_id(intake.video_id)
        if not job:
            job = self.db.create_job(
                video_id=intake.video_id,
                creator_email=intake.creator_email,
                channel_name=intake.channel_name,
                video_title=intake.video_title,
                status=JobStatus.QUEUED,
            )

        # 5. Link intake to production job
        updated_intake = intake.model_copy(update={
            "linked_job_id": job.job_id,
            "status": IntakeStatus.QUEUED_FOR_PRODUCTION,
            "run_id": effective_run_id,
        })
        intake = self.db.update_intake(updated_intake)

        # 6. Record audit event
        self.db.record_event(
            event_type=PortalEventType.INTAKE_ADMITTED_TO_PRODUCTION,
            job_id=job.job_id,
            video_id=intake.video_id,
            actor_id=actor.worker_id,
            actor_role=actor.role,
            payload={
                "intake_id": intake.intake_id,
                "job_id": job.job_id,
                "run_id": effective_run_id,
            },
        )

        return intake, job
