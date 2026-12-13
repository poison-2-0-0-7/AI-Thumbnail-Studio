"""
modules/worker_portal/pipeline_adapter.py
=========================================
Controlled Pipeline-to-Worker-Portal Integration Adapter.
Provides a clean, durable, idempotent service boundary through which the frozen thumbnail
generation engine publishes operational events, artifacts, and lifecycle state into the portal.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set
from pydantic import BaseModel, Field

from loguru import logger

from modules.worker_portal.artifact_service import ArtifactService
from modules.worker_portal.domain import (
    ArtifactType,
    Job,
    JobStatus,
    PortalEventType,
    Worker,
    WorkerRole,
)
from modules.worker_portal.integration_events import (
    PipelineArtifactPayload,
    PipelineEventType,
    PipelineIntegrationEvent,
    PipelineProviderFailureCategory,
    PipelineQAPayload,
)
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.state_machine import JobStateMachine

if TYPE_CHECKING:
    from modules.worker_portal.service import WorkerPortalService


class IntegrationResult(BaseModel):
    """Result of publishing an integration event."""

    success: bool
    event_id: str
    event_type: str
    job_id: Optional[str] = None
    status: Optional[str] = None
    is_duplicate: bool = False
    error: Optional[str] = None


class PipelineIntegrationAdapter:
    """
    Decoupled adapter bridging generation pipeline events into Worker Portal domain services.
    Ensures thread safety, strict idempotency, safe error isolation, and schema translation.
    """

    def __init__(
        self,
        service: Optional[WorkerPortalService] = None,
        db: Optional[WorkerPortalDB] = None,
        artifacts: Optional[ArtifactService] = None,
        shadow_sink: Optional[Any] = None,
        mode: str = "PORTAL",
    ) -> None:
        self.mode = mode.upper()
        self.shadow_sink = shadow_sink
        self.db = db or WorkerPortalDB()
        self.artifacts = artifacts or ArtifactService(db=self.db)
        if service is not None:
            self.service = service
        else:
            from modules.worker_portal.service import WorkerPortalService
            self.service = WorkerPortalService(db=self.db, artifact_service=self.artifacts)
        self._lock = threading.Lock()
        self._processed_keys: Set[str] = set()

    def publish_event(self, event: PipelineIntegrationEvent) -> IntegrationResult:
        """
        Ingest and process a single pipeline lifecycle event.
        Guarantees idempotency and isolates generation pipeline from portal failures.
        """
        # If in shadow mode or shadow_sink provided, route to shadow sink
        if self.mode == "SHADOW" or self.shadow_sink is not None:
            if self.shadow_sink:
                return self.shadow_sink.capture(event)

        idempotency_key = event.get_effective_idempotency_key()

        with self._lock:
            # 1. Idempotency check
            if idempotency_key in self._processed_keys:
                existing_job = self.db.get_job_by_video_id(event.video_id)
                return IntegrationResult(
                    success=True,
                    event_id=event.event_id,
                    event_type=event.event_type.value,
                    job_id=existing_job.job_id if existing_job else None,
                    status=existing_job.status.value if existing_job else None,
                    is_duplicate=True,
                )

            try:
                # 2. Resolve or create Job entity
                job = self._resolve_job_for_event(event)

                # 3. Process event-specific domain mutation
                updated_job = self._handle_event_mutation(event, job)

                # 4. Record audit event
                self._record_pipeline_event(event, updated_job)

                # 5. Mark key as processed
                self._processed_keys.add(idempotency_key)

                return IntegrationResult(
                    success=True,
                    event_id=event.event_id,
                    event_type=event.event_type.value,
                    job_id=updated_job.job_id,
                    status=updated_job.status.value,
                    is_duplicate=False,
                )

            except Exception as ex:
                logger.error(f"PipelineIntegrationAdapter error processing event '{event.event_id}': {ex}")
                # Error isolation: return failed result without crashing caller
                return IntegrationResult(
                    success=False,
                    event_id=event.event_id,
                    event_type=event.event_type.value,
                    error=str(ex),
                )

    def _resolve_job_for_event(self, event: PipelineIntegrationEvent) -> Job:
        """Fetch existing job by video_id or create a new one."""
        existing = self.db.get_job_by_video_id(event.video_id)
        if existing:
            # Update metadata if newer provided
            updates: Dict[str, Any] = {}
            if event.channel_name and existing.channel_name != event.channel_name:
                updates["channel_name"] = event.channel_name
            if event.video_title and existing.video_title != event.video_title:
                updates["video_title"] = event.video_title
            if event.run_id and existing.run_id != event.run_id:
                updates["run_id"] = event.run_id
            if updates:
                return self.db.update_job(existing.model_copy(update=updates))
            return existing

        # Create new job in QUEUED status
        return self.db.create_job(
            video_id=event.video_id,
            creator_email=event.creator_email,
            channel_name=event.channel_name,
            video_title=event.video_title,
            status=JobStatus.QUEUED,
            job_id=event.job_id,
        )

    def _handle_event_mutation(self, event: PipelineIntegrationEvent, job: Job) -> Job:
        """Apply lifecycle state transitions and attribute updates based on event type."""
        status = job.status
        updates: Dict[str, Any] = {}

        if event.run_id:
            updates["run_id"] = event.run_id
        if event.provider:
            updates["generation_provider"] = event.provider
        if event.fallback_occurred:
            updates["fallback_occurred"] = True

        if event.event_type in (
            PipelineEventType.GENERATION_STARTED,
            PipelineEventType.PROVIDER_ATTEMPT,
        ):
            if status in (JobStatus.QUEUED, JobStatus.FAILED, JobStatus.RETRY_PENDING, JobStatus.ASSIGNED):
                updates["status"] = JobStatus.PROCESSING

        elif event.event_type == PipelineEventType.PROVIDER_REFUSAL_DETECTED:
            # Operational refusal detected: maintain PROCESSING and record fallback state
            updates["fallback_occurred"] = True

        elif event.event_type == PipelineEventType.FALLBACK_TRIGGERED:
            updates["fallback_occurred"] = True
            updates["generation_provider"] = event.payload.get("fallback_provider", "chatgpt_fallback")

        elif event.event_type == PipelineEventType.QA_EVALUATED:
            qa_data = event.payload
            updates["qa_score"] = qa_data.get("qa_score", job.qa_score)
            updates["qa_status"] = qa_data.get("qa_status", job.qa_status)
            updates["ssim_vs_source"] = qa_data.get("ssim_vs_source", job.ssim_vs_source)

            # If QA passed, transition to READY_FOR_REVIEW
            if updates.get("qa_status") in ("PASS", "WARN") and status in (JobStatus.QUEUED, JobStatus.PROCESSING, JobStatus.ASSIGNED):
                updates["status"] = JobStatus.READY_FOR_REVIEW
            elif updates.get("qa_status") == "FAIL":
                updates["last_error"] = f"IMAGE_GUARD rejection: {qa_data.get('failure_category', 'Low QA score')}"

        elif event.event_type == PipelineEventType.ARTIFACT_PUBLISHED:
            art_data = event.payload
            art_type_str = art_data.get("artifact_type")
            rel_path = art_data.get("relative_path")
            if art_type_str and rel_path:
                try:
                    self.db.register_artifact(
                        job_id=job.job_id,
                        artifact_type=ArtifactType(art_type_str),
                        relative_path=rel_path,
                        mime_type=art_data.get("mime_type", "image/png"),
                        file_size_bytes=art_data.get("file_size_bytes", 0),
                    )
                except Exception as ex:
                    logger.warning(f"Artifact registration notice: {ex}")

        elif event.event_type == PipelineEventType.REVIEW_REQUIRED:
            if status in (JobStatus.QUEUED, JobStatus.PROCESSING, JobStatus.ASSIGNED):
                updates["status"] = JobStatus.READY_FOR_REVIEW

        elif event.event_type == PipelineEventType.PERSONALIZATION_COMPLETED:
            updates["personalization_status"] = "COMPLETED"

        elif event.event_type == PipelineEventType.TITAN_DRAFTED:
            updates["titan_draft_id"] = event.payload.get("titan_draft_id")
            updates["status"] = JobStatus.COMPLETED

        elif event.event_type == PipelineEventType.GENERATION_FAILED:
            updates["status"] = JobStatus.FAILED
            updates["last_error"] = (
                event.payload.get("error_message")
                or event.payload.get("reason")
                or event.payload.get("failure_category")
                or "Generation failed fatally"
            )

        if updates:
            return self.db.update_job(job.model_copy(update=updates))
        return job

    def _record_pipeline_event(self, event: PipelineIntegrationEvent, job: Job) -> None:
        """Record integration event in immutable portal audit store with SYSTEM attribution."""
        mapped_type = PortalEventType.GENERATION_STARTED

        if event.event_type == PipelineEventType.JOB_INGESTED:
            mapped_type = PortalEventType.JOB_CREATED
        elif event.event_type == PipelineEventType.PROVIDER_REFUSAL_DETECTED:
            mapped_type = PortalEventType.GEMINI_REFUSED
        elif event.event_type == PipelineEventType.FALLBACK_TRIGGERED:
            mapped_type = PortalEventType.CHATGPT_FALLBACK_STARTED
        elif event.event_type == PipelineEventType.GENERATION_SUCCEEDED:
            mapped_type = PortalEventType.GENERATION_SUCCEEDED
        elif event.event_type == PipelineEventType.GENERATION_FAILED:
            mapped_type = PortalEventType.GENERATION_FAILED
        elif event.event_type == PipelineEventType.QA_EVALUATED:
            qa_status = event.payload.get("qa_status", "PASS")
            mapped_type = PortalEventType.IMAGE_GUARD_PASSED if qa_status in ("PASS", "WARN") else PortalEventType.IMAGE_GUARD_REJECTED
        elif event.event_type == PipelineEventType.REVIEW_REQUIRED:
            mapped_type = PortalEventType.REVIEW_REQUESTED
        elif event.event_type == PipelineEventType.PERSONALIZATION_COMPLETED:
            mapped_type = PortalEventType.N8_COMPLETED
        elif event.event_type in (PipelineEventType.TITAN_DRAFTED, PipelineEventType.JOB_COMPLETED):
            mapped_type = PortalEventType.N9_DRAFT_CREATED

        self.db.record_event(
            job_id=job.job_id,
            event_type=mapped_type,
            actor_id="system:generation_pipeline",
            actor_role=None,
            payload={
                "event_id": event.event_id,
                "event_type": event.event_type.value,
                "attempt_id": event.attempt_id,
                "provider": event.provider,
                "fallback_occurred": event.fallback_occurred,
                "metadata": event.payload,
            },
        )
