"""
modules/worker_portal/integration_events.py
===========================================
Versioned Event Contract for Pipeline-to-Worker-Portal Integration.
Defines immutable operational event schemas (v1.0) communicating operational facts
without exposing provider secrets, credentials, browser profiles, or DOM internals.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple
import uuid
from pydantic import BaseModel, Field


class PipelineEventType(str, Enum):
    """Canonical integration event types emitted by the generation pipeline."""

    JOB_INGESTED = "PIPELINE_JOB_INGESTED"
    GENERATION_STARTED = "PIPELINE_GENERATION_STARTED"
    PROVIDER_ATTEMPT = "PIPELINE_PROVIDER_ATTEMPT"
    PROVIDER_REFUSAL_DETECTED = "PIPELINE_PROVIDER_REFUSAL_DETECTED"
    FALLBACK_TRIGGERED = "PIPELINE_FALLBACK_TRIGGERED"
    GENERATION_SUCCEEDED = "PIPELINE_GENERATION_SUCCEEDED"
    GENERATION_FAILED = "PIPELINE_GENERATION_FAILED"
    QA_EVALUATED = "PIPELINE_QA_EVALUATED"
    ARTIFACT_PUBLISHED = "PIPELINE_ARTIFACT_PUBLISHED"
    REVIEW_REQUIRED = "PIPELINE_REVIEW_REQUIRED"
    PERSONALIZATION_COMPLETED = "PIPELINE_PERSONALIZATION_COMPLETED"
    TITAN_DRAFTED = "PIPELINE_TITAN_DRAFTED"
    JOB_COMPLETED = "PIPELINE_JOB_COMPLETED"


class PipelineProviderFailureCategory(str, Enum):
    """Safe, generalized provider failure classifications exposed to the operational portal."""

    PROVIDER_REFUSAL = "PROVIDER_REFUSAL"
    NETWORK_ERROR = "NETWORK_ERROR"
    AUTH_ERROR = "AUTH_ERROR"
    UPLOAD_ERROR = "UPLOAD_ERROR"
    TIMEOUT = "TIMEOUT"
    IMAGE_VALIDATION_ERROR = "IMAGE_VALIDATION_ERROR"
    BROWSER_ERROR = "BROWSER_ERROR"
    TRANSIENT_ERROR = "TRANSIENT_ERROR"
    UNKNOWN_ERROR = "UNKNOWN_ERROR"


class PipelineArtifactPayload(BaseModel):
    """Controlled artifact metadata published to the portal."""

    artifact_type: str = Field(description="SOURCE_THUMBNAIL, GENERATED_THUMBNAIL, BEFORE_AFTER_COMPOSITE, YOUTUBE_MOCKUP")
    relative_path: str = Field(description="Safe project-relative path")
    mime_type: str = Field(default="image/png", description="MIME type")
    file_size_bytes: int = Field(default=0, description="File size in bytes")
    dimensions: Optional[Tuple[int, int]] = Field(default=None, description="Width x Height")


class PipelineQAPayload(BaseModel):
    """Controlled IMAGE_GUARD QA evaluation score and status."""

    qa_score: float = Field(default=0.0, description="QA score out of 100")
    qa_status: str = Field(default="UNKNOWN", description="PASS, WARN, FAIL")
    ssim_vs_source: Optional[float] = Field(default=None, description="SSIM divergence score")
    is_genuine_recreation: bool = Field(default=True, description="True if distinct from original source")
    failure_category: Optional[str] = Field(default=None, description="Failure reason if rejected")


class PipelineIntegrationEvent(BaseModel):
    """Versioned immutable event envelope published by generation pipeline."""

    event_id: str = Field(default_factory=lambda: f"evt_pipe_{uuid.uuid4().hex[:12]}")
    event_type: PipelineEventType = Field(description="Canonical event type")
    schema_version: str = Field(default="1.0", description="Contract version")
    occurred_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    source: str = Field(default="generation_pipeline", description="Source subsystem")
    job_id: Optional[str] = Field(default=None, description="Portal Job ID if known")
    video_id: str = Field(description="Target YouTube Video ID")
    creator_email: str = Field(description="Creator contact email")
    channel_name: Optional[str] = Field(default=None, description="YouTube channel / uploader name")
    video_title: Optional[str] = Field(default=None, description="Video title")
    run_id: Optional[str] = Field(default=None, description="Pipeline run ID")
    attempt_id: int = Field(default=1, description="Generation attempt number (1-indexed)")
    provider: Optional[str] = Field(default=None, description="Provider used (e.g. gemini_web, chatgpt_fallback)")
    fallback_occurred: bool = Field(default=False, description="True if ChatGPT fallback was triggered")
    payload: Dict[str, Any] = Field(default_factory=dict, description="Event-specific metadata payload")
    idempotency_key: Optional[str] = Field(default=None, description="Unique key for deduplication")

    def get_effective_idempotency_key(self) -> str:
        """Derive deterministic deduplication key if not explicitly supplied."""
        if self.idempotency_key:
            return self.idempotency_key
        return f"{self.event_type.value}:{self.video_id}:{self.attempt_id}"
