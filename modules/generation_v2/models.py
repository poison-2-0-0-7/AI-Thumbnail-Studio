"""
modules/generation_v2/models.py
================================

Core data models, state enumerations, and stage execution records for Generation Engine V2.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import uuid


class JobState(str, Enum):
    """Authoritative lifecycle states for Generation V2 jobs."""
    CREATED = "CREATED"
    ADMITTED = "ADMITTED"
    QUEUED = "QUEUED"
    CLAIMED = "CLAIMED"
    PREPARING = "PREPARING"
    ANALYZING = "ANALYZING"
    BRIEFING = "BRIEFING"
    ATTACHING = "ATTACHING"
    SUBMITTING = "SUBMITTING"
    GENERATING = "GENERATING"
    EXTRACTING = "EXTRACTING"
    VALIDATING = "VALIDATING"
    COMPLETED = "COMPLETED"

    # Terminal alternatives
    FAILED = "FAILED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    CANCELLED = "CANCELLED"

    @property
    def is_terminal(self) -> bool:
        return self in (
            JobState.COMPLETED,
            JobState.FAILED,
            JobState.REVIEW_REQUIRED,
            JobState.CANCELLED,
        )

    @property
    def is_active(self) -> bool:
        return self in (
            JobState.CLAIMED,
            JobState.PREPARING,
            JobState.ANALYZING,
            JobState.BRIEFING,
            JobState.ATTACHING,
            JobState.SUBMITTING,
            JobState.GENERATING,
            JobState.EXTRACTING,
            JobState.VALIDATING,
        )


class FailureCategory(str, Enum):
    """Categorized failure types for recovery and telemetry."""
    BROWSER_CRASH = "BROWSER_CRASH"
    AUTH_EXPIRED = "AUTH_EXPIRED"
    SUBMISSION_TIMEOUT = "SUBMISSION_TIMEOUT"
    GENERATION_TIMEOUT = "GENERATION_TIMEOUT"
    MISSING_IMAGE = "MISSING_IMAGE"
    INVALID_OUTPUT = "INVALID_OUTPUT"
    DUPLICATE_SOURCE = "DUPLICATE_SOURCE"
    WORKER_CRASH = "WORKER_CRASH"
    APPLICATION_SHUTDOWN = "APPLICATION_SHUTDOWN"
    VIDEO_INACCESSIBLE = "VIDEO_INACCESSIBLE"
    TRANSCRIPT_UNAVAILABLE = "TRANSCRIPT_UNAVAILABLE"
    INSUFFICIENT_METADATA = "INSUFFICIENT_METADATA"
    PROVIDER_REFUSAL = "PROVIDER_REFUSAL"
    GENERATION_EXECUTION_ERROR = "GENERATION_EXECUTION_ERROR"
    PUBLIC_FIGURE_REFUSAL = "PUBLIC_FIGURE_REFUSAL"
    UNKNOWN = "UNKNOWN"


@dataclass
class StageResult:
    """Execution record of an independently executable stage."""
    stage_name: str
    execution_id: str
    success: bool
    input_data: Dict[str, Any] = field(default_factory=dict)
    output_data: Dict[str, Any] = field(default_factory=dict)
    start_time: float = 0.0
    end_time: float = 0.0
    timeout_seconds: float = 0.0
    error_classification: Optional[str] = None
    error_message: Optional[str] = None
    retry_eligibility: bool = False

    @property
    def duration_seconds(self) -> float:
        if self.end_time >= self.start_time:
            return round(self.end_time - self.start_time, 3)
        return 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stage_name": self.stage_name,
            "execution_id": self.execution_id,
            "success": self.success,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_seconds": self.duration_seconds,
            "timeout_seconds": self.timeout_seconds,
            "error_classification": self.error_classification,
            "error_message": self.error_message,
            "retry_eligibility": self.retry_eligibility,
            "input_keys": list(self.input_data.keys()),
            "output_keys": list(self.output_data.keys()),
        }


@dataclass
class GenerationJob:
    """Authoritative representation of a thumbnail generation job."""
    video_id: str
    video_title: str
    channel_name: str
    video_url: str = ""
    thumbnail_path: Optional[Path] = None
    email: Optional[str] = None
    priority: int = 0
    state: JobState = JobState.CREATED
    worker_id: Optional[str] = None
    account_id: Optional[str] = None
    browser_profile_dir: Optional[Path] = None
    created_at: float = field(default_factory=datetime.datetime.now().timestamp)
    admitted_at: Optional[float] = None
    claimed_at: Optional[float] = None
    completed_at: Optional[float] = None
    failed_at: Optional[float] = None
    attempt: int = 1
    max_attempts: int = 2
    generated_image_path: Optional[Path] = None
    validated_artifact_path: Optional[Path] = None
    creative_brief: Optional[str] = None
    video_analysis_text: Optional[str] = None
    error_message: Optional[str] = None
    failure_classification: Optional[str] = None
    execution_mode: str = "BACKGROUND"
    stage_history: List[StageResult] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    job_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])

    def __post_init__(self):
        if not self.video_url and self.video_id:
            self.video_url = f"https://www.youtube.com/watch?v={self.video_id}"
        if self.thumbnail_path and not isinstance(self.thumbnail_path, Path):
            self.thumbnail_path = Path(self.thumbnail_path)
        if self.browser_profile_dir and not isinstance(self.browser_profile_dir, Path):
            self.browser_profile_dir = Path(self.browser_profile_dir)
        if self.generated_image_path and not isinstance(self.generated_image_path, Path):
            self.generated_image_path = Path(self.generated_image_path)
        if self.validated_artifact_path and not isinstance(self.validated_artifact_path, Path):
            self.validated_artifact_path = Path(self.validated_artifact_path)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "video_id": self.video_id,
            "video_title": self.video_title,
            "channel_name": self.channel_name,
            "video_url": self.video_url,
            "thumbnail_path": str(self.thumbnail_path) if self.thumbnail_path else None,
            "email": self.email,
            "priority": self.priority,
            "state": self.state.value,
            "worker_id": self.worker_id,
            "account_id": self.account_id,
            "created_at": self.created_at,
            "admitted_at": self.admitted_at,
            "claimed_at": self.claimed_at,
            "completed_at": self.completed_at,
            "failed_at": self.failed_at,
            "attempt": self.attempt,
            "generated_image_path": str(self.generated_image_path) if self.generated_image_path else None,
            "validated_artifact_path": str(self.validated_artifact_path) if self.validated_artifact_path else None,
            "error_message": self.error_message,
            "failure_classification": self.failure_classification,
            "stage_history": [s.to_dict() for s in self.stage_history],
        }
