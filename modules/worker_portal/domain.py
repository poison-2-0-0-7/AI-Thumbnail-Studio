"""
modules/worker_portal/domain.py
===============================
Canonical Domain Entities and Pydantic Models for Worker Portal.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class WorkerRole(str, Enum):
    """Role-Based Access Control tiers for Worker Portal users."""

    WORKER = "WORKER"
    SUPERVISOR = "SUPERVISOR"
    ADMIN = "ADMIN"


class WorkerStatus(str, Enum):
    """Operational status of a registered portal worker."""

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    SUSPENDED = "SUSPENDED"


class JobStatus(str, Enum):
    """Canonical Lifecycle Statuses for a Worker Portal Job."""

    QUEUED = "QUEUED"
    ASSIGNED = "ASSIGNED"
    PROCESSING = "PROCESSING"
    GENERATION_COMPLETE = "GENERATION_COMPLETE"
    QA_FAILED = "QA_FAILED"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RETRY_PENDING = "RETRY_PENDING"
    TITAN_DRAFT_CREATED = "TITAN_DRAFT_CREATED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ReviewDecision(str, Enum):
    """Human worker review decisions for thumbnail inspection."""

    APPROVE = "APPROVE"
    REJECT = "REJECT"
    REQUEST_REGENERATION = "REQUEST_REGENERATION"
    FLAG_ISSUE = "FLAG_ISSUE"


class ArtifactType(str, Enum):
    """Categorized visual and metadata artifacts associated with a job."""

    SOURCE_THUMBNAIL = "SOURCE_THUMBNAIL"
    GENERATED_THUMBNAIL = "GENERATED_THUMBNAIL"
    BEFORE_AFTER_COMPOSITE = "BEFORE_AFTER_COMPOSITE"
    YOUTUBE_MOCKUP = "YOUTUBE_MOCKUP"
    PROMPT_PACKAGE = "PROMPT_PACKAGE"
    METADATA = "METADATA"
    QA_SUMMARY = "QA_SUMMARY"


class IntakeStatus(str, Enum):
    """Canonical lifecycle states for creator intake onboarding."""

    INTAKE_RECEIVED = "INTAKE_RECEIVED"
    VALIDATING = "VALIDATING"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"
    AWAITING_OPERATOR_APPROVAL = "AWAITING_OPERATOR_APPROVAL"
    APPROVED = "APPROVED"
    QUEUED_FOR_PRODUCTION = "QUEUED_FOR_PRODUCTION"
    PRODUCTION_ACTIVE = "PRODUCTION_ACTIVE"
    TITAN_DRAFT_CREATED = "TITAN_DRAFT_CREATED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PortalEventType(str, Enum):
    """Immutable audit trail event types recorded by the Worker Portal."""

    JOB_CREATED = "JOB_CREATED"
    JOB_ASSIGNED = "JOB_ASSIGNED"
    JOB_RELEASED = "JOB_RELEASED"
    JOB_REASSIGNED = "JOB_REASSIGNED"
    GENERATION_STARTED = "GENERATION_STARTED"
    GENERATION_SUCCEEDED = "GENERATION_SUCCEEDED"
    GENERATION_FAILED = "GENERATION_FAILED"
    GEMINI_REFUSED = "GEMINI_REFUSED"
    CHATGPT_FALLBACK_STARTED = "CHATGPT_FALLBACK_STARTED"
    CHATGPT_FALLBACK_SUCCEEDED = "CHATGPT_FALLBACK_SUCCEEDED"
    IMAGE_GUARD_PASSED = "IMAGE_GUARD_PASSED"
    IMAGE_GUARD_REJECTED = "IMAGE_GUARD_REJECTED"
    REVIEW_REQUESTED = "REVIEW_REQUESTED"
    REVIEW_APPROVED = "REVIEW_APPROVED"
    REVIEW_REJECTED = "REVIEW_REJECTED"
    REGENERATION_REQUESTED = "REGENERATION_REQUESTED"
    N8_COMPLETED = "N8_COMPLETED"
    N9_DRAFT_CREATED = "N9_DRAFT_CREATED"
    TITAN_DRAFT_CREATED = "TITAN_DRAFT_CREATED"
    AUTH_LOGIN = "AUTH_LOGIN"
    AUTH_LOGOUT = "AUTH_LOGOUT"
    WORKER_CREATED = "WORKER_CREATED"
    WORKER_UPDATED = "WORKER_UPDATED"
    INTAKE_CREATED = "INTAKE_CREATED"
    INTAKE_VALIDATED = "INTAKE_VALIDATED"
    INTAKE_VALIDATION_FAILED = "INTAKE_VALIDATION_FAILED"
    INTAKE_DUPLICATE_DETECTED = "INTAKE_DUPLICATE_DETECTED"
    INTAKE_APPROVED = "INTAKE_APPROVED"
    INTAKE_REJECTED = "INTAKE_REJECTED"
    INTAKE_CANCELLED = "INTAKE_CANCELLED"
    INTAKE_ADMITTED_TO_PRODUCTION = "INTAKE_ADMITTED_TO_PRODUCTION"


# ---------------------------------------------------------------------------
# Domain Models
# ---------------------------------------------------------------------------


class Worker(BaseModel):
    """Worker identity and authorization record."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    worker_id: str = Field(default_factory=lambda: f"worker_{uuid.uuid4().hex[:12]}")
    name: str
    email: str
    role: WorkerRole = WorkerRole.WORKER
    status: WorkerStatus = WorkerStatus.ACTIVE
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    last_active_at: Optional[str] = None

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        s = v.strip().lower()
        if "@" not in s or "." not in s.split("@")[-1]:
            raise ValueError(f"Invalid email address: {v}")
        return s


class ArtifactDescriptor(BaseModel):
    """
    Opaque descriptor for an authorized job artifact.
    Protects physical filesystem paths from client exposure.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    artifact_id: str = Field(default_factory=lambda: f"art_{uuid.uuid4().hex[:16]}")
    job_id: str
    artifact_type: ArtifactType
    mime_type: str = "image/png"
    file_size_bytes: int = 0
    relative_path: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ReviewRecord(BaseModel):
    """Record of a human worker review on a generated thumbnail concept."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    review_id: str = Field(default_factory=lambda: f"rev_{uuid.uuid4().hex[:12]}")
    job_id: str
    worker_id: str
    decision: ReviewDecision
    notes: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class PortalEvent(BaseModel):
    """Immutable audit trail event."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    event_id: str = Field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:16]}")
    event_type: PortalEventType
    job_id: Optional[str] = None
    video_id: Optional[str] = None
    actor_id: Optional[str] = "SYSTEM"
    actor_role: Optional[WorkerRole] = None
    payload: Dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class Job(BaseModel):
    """
    Canonical unit of work displayed and managed in the Worker Portal.
    Bridges pipeline execution outputs with human review and operational actions.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    job_id: str = Field(default_factory=lambda: f"job_{uuid.uuid4().hex[:12]}")
    video_id: str
    creator_email: str
    channel_name: Optional[str] = None
    video_title: Optional[str] = None
    status: JobStatus = JobStatus.QUEUED
    assigned_worker_id: Optional[str] = None
    assigned_at: Optional[str] = None
    run_id: Optional[str] = None
    generation_provider: Optional[str] = None
    fallback_occurred: bool = False
    qa_score: Optional[float] = None
    qa_status: Optional[str] = None
    ssim_vs_source: Optional[float] = None
    personalization_status: Optional[str] = None
    titan_draft_id: Optional[str] = None
    last_error: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class JobFilter(BaseModel):
    """Filter parameters for querying jobs in the Worker Portal."""

    status: Optional[JobStatus] = None
    assigned_worker_id: Optional[str] = None
    unassigned_only: bool = False
    video_id: Optional[str] = None
    search_query: Optional[str] = None
    limit: int = 50
    offset: int = 0


class IntakeRecord(BaseModel):
    """
    Canonical record for creator onboarding and intake management.
    Controls operator approval and admission into the frozen production pipeline.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    intake_id: str = Field(default_factory=lambda: f"intake_{uuid.uuid4().hex[:12]}")
    creator_name: Optional[str] = None
    creator_email: str
    channel_name: Optional[str] = None
    video_id: str
    video_title: Optional[str] = None
    video_url: Optional[str] = None
    source_thumbnail_url: Optional[str] = None
    source_thumbnail_path: Optional[str] = None
    status: IntakeStatus = IntakeStatus.INTAKE_RECEIVED
    validation_passed: Optional[bool] = None
    validation_errors: List[str] = Field(default_factory=list)
    is_duplicate: bool = False
    duplicate_of_intake_id: Optional[str] = None
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    rejected_by: Optional[str] = None
    rejected_at: Optional[str] = None
    rejection_reason: Optional[str] = None
    cancelled_by: Optional[str] = None
    cancelled_at: Optional[str] = None
    cancellation_reason: Optional[str] = None
    linked_job_id: Optional[str] = None
    run_id: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class IntakeFilter(BaseModel):
    """Filter parameters for querying intake records."""

    status: Optional[IntakeStatus] = None
    video_id: Optional[str] = None
    creator_email: Optional[str] = None
    search_query: Optional[str] = None
    limit: int = 50
    offset: int = 0

