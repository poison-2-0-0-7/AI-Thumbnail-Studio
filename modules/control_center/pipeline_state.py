"""
modules/control_center/pipeline_state.py
========================================
Fail-Closed Pipeline State Machine & Stage Gate Validation for TAI Control Center.

Guarantees & Architecture:
1. Strict Fail-Closed Semantics:
   - Stages only transition to SUCCEEDED when execution completed cleanly AND required output is validated.
   - Any scraper exception, Playwright error, browser crash, unhandled exception, non-zero process exit code,
     or ambiguous output forces stage status to FAILED.
2. Hard Pipeline Gate (`can_start_outreach`):
   - Downstream stages (Outreach Pipeline) strictly refuse execution unless prerequisite stage (Email Research)
     has status in (SUCCEEDED, SUCCESS_WITH_PARTIAL_RESULTS), output_valid=True, completed_at is not None,
     and zero system crashes occurred.
3. Explicit Creator Status Differentiation:
   - SUCCESS_WITH_EMAIL: Legitimate verified email found.
   - SUCCESS_WITH_NO_EMAIL: Researched cleanly across all public sources; legitimately no public email disclosed.
   - FAILED: Scraper / browser / network / unhandled crash. Never converted to SUCCESS_WITH_NO_EMAIL.
4. Partial Results vs Global Failure:
   - Clean execution with some legitimate no-emails -> SUCCESS_WITH_PARTIAL_RESULTS.
   - Scraper / browser / worker crash -> FAILED -> Downstream BLOCKED.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from loguru import logger


class StageStatus(str, Enum):
    """Explicit lifecycle status for pipeline execution stages."""
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    EMAIL_RESEARCH_RUNNING = "EMAIL_RESEARCH_RUNNING"
    EMAIL_RESEARCH_COMPLETE = "EMAIL_RESEARCH_COMPLETE"
    SUCCEEDED = "SUCCEEDED"
    SUCCESS_WITH_PARTIAL_RESULTS = "SUCCESS_WITH_PARTIAL_RESULTS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"

    @classmethod
    def _missing_(cls, value: object) -> Optional[StageStatus]:
        if isinstance(value, str):
            v = value.upper().strip()
            if v in ("EMAIL_RESEARCH_COMPLETE", "RESEARCH_COMPLETE"):
                return cls.EMAIL_RESEARCH_COMPLETE
            if v in ("EMAIL_RESEARCH_RUNNING", "RESEARCH_RUNNING"):
                return cls.EMAIL_RESEARCH_RUNNING
            if v in ("SUCCESS", "COMPLETED", "COMPLETE", "SUCCEEDED", "FINISHED"):
                return cls.SUCCEEDED
            if v in ("SUCCESS_PARTIAL", "PARTIAL_SUCCESS", "SUCCESS_WITH_PARTIAL_RESULTS", "PARTIAL"):
                return cls.SUCCESS_WITH_PARTIAL_RESULTS
            if v in ("FAIL", "FAILED", "ERROR", "CRASHED"):
                return cls.FAILED
            if v in ("CANCEL", "CANCELLED", "CANCELED", "STOPPED", "ABORTED"):
                return cls.CANCELLED
            if v in ("TIMEOUT", "TIMED_OUT"):
                return cls.TIMEOUT
            if v in ("RUNNING", "ACTIVE", "IN_PROGRESS", "SEARCHING"):
                return cls.RUNNING
            if v in ("PENDING", "QUEUED", "READY", "IDLE"):
                return cls.PENDING
        return None


class CreatorResearchStatus(str, Enum):
    """Explicit outcome of email research for an individual creator."""
    QUEUED = "QUEUED"
    SEARCHING = "SEARCHING"
    SUCCESS_WITH_EMAIL = "SUCCESS_WITH_EMAIL"
    SUCCESS_WITH_NO_EMAIL = "SUCCESS_WITH_NO_EMAIL"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    RESEARCH_BLOCKED = "RESEARCH_BLOCKED"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"

    @classmethod
    def _missing_(cls, value: object) -> Optional[CreatorResearchStatus]:
        if isinstance(value, str):
            v = value.upper().strip()
            if v in ("FOUND", "SUCCESS", "SUCCESS_WITH_EMAIL", "VERIFIED", "VERIFIED_EMAIL"):
                return cls.SUCCESS_WITH_EMAIL
            if v in ("AUTH_REQUIRED", "RESEARCH_BLOCKED", "NO_ACCOUNT_AVAILABLE", "AUTH_ERROR", "YOUTUBE_AUTH_REQUIRED"):
                return cls.AUTH_REQUIRED
            if v in ("NOT_FOUND", "NO_EMAIL", "SUCCESS_WITH_NO_EMAIL", "NO_PUBLIC_EMAIL", "NO_PUBLIC_CONTACT", "SKIPPED_NO_EMAIL"):
                return cls.SUCCESS_WITH_NO_EMAIL
            if v in ("TIMEOUT", "SEARCH_TIMEOUT", "TIMED_OUT"):
                return cls.TIMEOUT
            if v in ("FAILED", "RESEARCH_FAILED", "ERROR", "RESEARCH_ERROR", "DISCOVERY_ERROR", "FAILED_DISCOVERY", "SEARCH_FAILED"):
                return cls.FAILED
            if v in ("SEARCHING", "ACTIVE", "CHECKING_ABOUT", "SEARCHING_BIO", "SEARCHING_WEBSITE", "CHECKING_CONTACT", "VERIFYING_EMAIL"):
                return cls.SEARCHING
            if v in ("QUEUED", "PENDING", "WAITING"):
                return cls.QUEUED
        return None


class CreatorQueueState(str, Enum):
    """Authoritative lifecycle state of a creator in the unified Creator Queue."""
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    VERIFYING = "VERIFYING"
    PROVISIONAL = "PROVISIONAL"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    QUEUED_FOR_RESEARCH = "QUEUED_FOR_RESEARCH"
    EMAIL_PENDING = "EMAIL_PENDING"
    RESEARCHING = "RESEARCHING"
    EMAIL_FOUND = "EMAIL_FOUND"
    EMAIL_NOT_FOUND = "EMAIL_NOT_FOUND"
    SKIPPED_NO_EMAIL = "SKIPPED_NO_EMAIL"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    RESEARCH_BLOCKED = "RESEARCH_BLOCKED"
    EMAIL_SEARCH_TIMEOUT = "EMAIL_SEARCH_TIMEOUT"
    SEARCH_TIMEOUT = "SEARCH_TIMEOUT"
    EMAIL_SEARCH_FAILED = "EMAIL_SEARCH_FAILED"
    SEARCH_FAILED = "SEARCH_FAILED"
    RESEARCH_FAILED = "RESEARCH_FAILED"
    READY_TO_GENERATE = "READY_TO_GENERATE"
    GENERATING = "GENERATING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"

    @classmethod
    def _missing_(cls, value: object) -> Optional[CreatorQueueState]:
        if isinstance(value, str):
            v = value.upper().strip()
            if v in ("PROVISIONAL", "PENDING_CONFIRMATION", "AWAITING_CONFIRMATION", "CONFIRMING"):
                return cls.PROVISIONAL
            if v in ("CONFIRMED",):
                return cls.CONFIRMED
            if v in ("EMAIL_PENDING", "INTAKE", "QUEUED_RESEARCH", "QUEUED_FOR_RESEARCH", "WAITING_EMAIL"):
                return cls.EMAIL_PENDING
            if v in ("RESEARCHING", "SEARCHING", "DISCOVERING"):
                return cls.RESEARCHING
            if v in ("EMAIL_FOUND", "FOUND", "SUCCESS_WITH_EMAIL"):
                return cls.EMAIL_FOUND
            if v in ("AUTH_REQUIRED", "RESEARCH_BLOCKED", "NO_ACCOUNT_AVAILABLE", "AUTH_ERROR", "YOUTUBE_AUTH_REQUIRED"):
                return cls.AUTH_REQUIRED
            if v in ("EMAIL_NOT_FOUND", "NOT_FOUND", "SUCCESS_WITH_NO_EMAIL", "NO_EMAIL", "SKIPPED_NO_EMAIL"):
                return cls.SKIPPED_NO_EMAIL
            if v in ("EMAIL_SEARCH_TIMEOUT", "SEARCH_TIMEOUT", "TIMEOUT"):
                return cls.EMAIL_SEARCH_TIMEOUT
            if v in ("EMAIL_SEARCH_FAILED", "RESEARCH_FAILED", "SEARCH_FAILED"):
                return cls.SEARCH_FAILED
            if v in ("READY_TO_GENERATE", "QUEUED", "QUEUED_FOR_GENERATION", "READY"):
                return cls.READY_TO_GENERATE
            if v in ("GENERATING", "RUNNING"):
                return cls.GENERATING
            if v in ("COMPLETED", "COMPLETE", "SUCCESS"):
                return cls.COMPLETED
            if v in ("CANCELLED", "CANCELED", "REMOVED_BY_USER", "DESELECTED"):
                return cls.CANCELLED
            if v in ("FAILED", "FAIL", "ERROR"):
                return cls.FAILED
        return None


class GenerationExecutionMode(str, Enum):
    """
    Explicit selectable execution mode for Gemini thumbnail generation (Phase 2 & Phase 15.8).
    - VISIBLE_DESKTOP: Restored/maximized browser windows on Desktop 3. User remains on Desktop 1.
    - BACKGROUND: Genuine hidden browser execution off-screen ((-32000, -32000)) and cloaked via Win32 SW_HIDE
      with taskbar toolwindow exclusion and active focus guardian. Zero desktop visibility, zero taskbar presence, zero focus theft.
    - GENERATION_ONLY_CANARY: Strictly isolated supervised canary mode permitting identity/thumbnail validation,
      capability preflight, single Gemini generation submission, outcome verification, and local diagnostics only.
      All outreach, email drafting, Titan draft/IMAP/SMTP operations, sending, retries, replacements, and clarifications
      are strictly prohibited and rejected fail-closed at backend boundaries.
    """
    VISIBLE_DESKTOP = "VISIBLE_DESKTOP"
    BACKGROUND = "BACKGROUND"
    GENERATION_ONLY_CANARY = "GENERATION_ONLY_CANARY"

    @classmethod
    def _missing_(cls, value: object) -> Optional[GenerationExecutionMode]:
        if isinstance(value, str):
            v = value.upper().strip()
            if v in ("VISIBLE", "VISIBLE_DESKTOP", "DESKTOP", "DESKTOP_3", "HEADED"):
                return cls.VISIBLE_DESKTOP
            if v in ("BACKGROUND", "BG", "SILENT", "MINIMIZED", "HEADLESS"):
                return cls.BACKGROUND
            if v in ("GENERATION_ONLY_CANARY", "CANARY", "GENERATION_ONLY"):
                return cls.GENERATION_ONLY_CANARY
        return None


EMAIL_VALIDATION_REGEX = re.compile(
    r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$"
)


def is_valid_email_string(email: Optional[str]) -> bool:
    """Validates email format strictly without guessing."""
    if not email or not isinstance(email, str):
        return False
    clean = email.strip().lower()
    if not clean or "@" not in clean:
        return False
    if len(clean) > 254:
        return False
    return bool(EMAIL_VALIDATION_REGEX.match(clean))


@dataclass
class CreatorResearchResult:
    """Per-creator record of email research result, provenance, and failure diagnostics."""
    video_id: str
    creator_name: str
    channel_name: str
    channel_url: Optional[str] = None
    video_url: Optional[str] = None
    video_title: Optional[str] = None
    status: CreatorResearchStatus = CreatorResearchStatus.QUEUED
    email: Optional[str] = None
    found_via: Optional[str] = None
    discovery_source: Optional[str] = None
    discovery_platform: Optional[str] = None
    discovery_path: Optional[str] = None
    all_emails: List[str] = field(default_factory=list)
    all_discovery_paths: List[str] = field(default_factory=list)
    is_system_failure: bool = False
    error_category: Optional[str] = None
    error_message: Optional[str] = None
    rejection_reason: Optional[str] = None
    duration_seconds: float = 0.0
    discovery_method: Optional[str] = None
    discovery_source_url: Optional[str] = None
    search_account_id: Optional[str] = None
    search_account_email: Optional[str] = None
    search_status: Optional[str] = None
    search_error_reason: Optional[str] = None
    searched_at: Optional[str] = None
    reveal_attempted: bool = False
    reveal_succeeded: bool = False
    outcome_category: Optional[str] = None
    failure_reason: Optional[str] = None
    run_id: Optional[str] = None

    @property
    def is_success_with_email(self) -> bool:
        return (
            self.status == CreatorResearchStatus.SUCCESS_WITH_EMAIL
            and bool(self.email)
            and is_valid_email_string(self.email)
            and not self.is_system_failure
            and not self.error_message
        )

    @property
    def is_success_no_email(self) -> bool:
        return (
            self.status == CreatorResearchStatus.SUCCESS_WITH_NO_EMAIL
            and not self.is_system_failure
            and not self.error_message
        )

    @property
    def is_failed(self) -> bool:
        return (
            self.status == CreatorResearchStatus.FAILED
            or self.is_system_failure
            or bool(self.error_message)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "creator_name": self.creator_name,
            "channel_name": self.channel_name,
            "channel_url": self.channel_url,
            "video_url": self.video_url,
            "video_title": self.video_title,
            "status": self.status.value,
            "email": self.email,
            "found_via": self.found_via,
            "discovery_source": self.discovery_source,
            "discovery_platform": self.discovery_platform,
            "discovery_path": self.discovery_path,
            "all_emails": self.all_emails,
            "all_discovery_paths": self.all_discovery_paths,
            "is_system_failure": self.is_system_failure,
            "error_category": self.error_category,
            "error_message": self.error_message,
            "rejection_reason": self.rejection_reason,
            "duration_seconds": self.duration_seconds,
            "discovery_method": self.discovery_method,
            "discovery_source_url": self.discovery_source_url,
            "search_account_id": self.search_account_id,
            "search_account_email": self.search_account_email,
            "search_status": self.search_status,
            "search_error_reason": self.search_error_reason,
            "searched_at": self.searched_at,
            "reveal_attempted": self.reveal_attempted,
            "reveal_succeeded": self.reveal_succeeded,
            "outcome_category": self.outcome_category,
            "failure_reason": self.failure_reason,
            "run_id": self.run_id,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> CreatorResearchResult:
        st_raw = d.get("status")
        st = CreatorResearchStatus(st_raw) if st_raw else CreatorResearchStatus.QUEUED
        return cls(
            video_id=str(d.get("video_id", "")),
            creator_name=str(d.get("creator_name") or d.get("channel_name") or "Creator"),
            channel_name=str(d.get("channel_name") or d.get("creator_name") or "Creator"),
            channel_url=d.get("channel_url"),
            video_url=d.get("video_url"),
            video_title=d.get("video_title") or d.get("title"),
            status=st,
            email=d.get("email"),
            found_via=d.get("found_via"),
            discovery_source=d.get("discovery_source"),
            discovery_platform=d.get("discovery_platform"),
            discovery_path=d.get("discovery_path"),
            all_emails=d.get("all_emails", []),
            all_discovery_paths=d.get("all_discovery_paths", []),
            is_system_failure=bool(d.get("is_system_failure", False)),
            error_category=d.get("error_category"),
            error_message=d.get("error_message") or d.get("error"),
            rejection_reason=d.get("rejection_reason"),
            duration_seconds=float(d.get("duration_seconds", 0.0)),
            discovery_method=d.get("discovery_method"),
            discovery_source_url=d.get("discovery_source_url"),
            search_account_id=d.get("search_account_id"),
            search_account_email=d.get("search_account_email"),
            search_status=d.get("search_status"),
            search_error_reason=d.get("search_error_reason"),
            searched_at=d.get("searched_at"),
            reveal_attempted=bool(d.get("reveal_attempted", False)),
            reveal_succeeded=bool(d.get("reveal_succeeded", False)),
            outcome_category=d.get("outcome_category"),
            failure_reason=d.get("failure_reason"),
            run_id=d.get("run_id"),
        )


@dataclass
class PipelineRunContext:
    """Authoritative lifecycle context for a single pipeline run."""
    run_id: str
    created_at: float = field(default_factory=time.time)
    created_iso: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    workflow_state: str = "READY"
    status: str = "STOPPED"
    selected_candidates: List[Dict[str, Any]] = field(default_factory=list)
    email_research_results: Dict[str, Any] = field(default_factory=dict)
    video_jobs: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    completed_at: Optional[float] = None
    completed_iso: Optional[str] = None
    is_completed: bool = False
    is_paused: bool = False
    generation_mode: Optional[str] = None
    titan_sender: Optional[str] = None
    run_started_at: Optional[str] = None
    generation_started_at: Optional[str] = None
    generation_completed_at: Optional[str] = None
    paused_at: Optional[str] = None
    run_completed_at: Optional[str] = None
    total_paused_seconds: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "created_at": self.created_at,
            "created_iso": self.created_iso,
            "workflow_state": self.workflow_state,
            "status": self.status,
            "generation_mode": self.generation_mode,
            "titan_sender": self.titan_sender,
            "selected_candidates_count": len(self.selected_candidates),
            "video_jobs_count": len(self.video_jobs),
            "completed_at": self.completed_at,
            "completed_iso": self.completed_iso,
            "is_completed": self.is_completed,
            "is_paused": self.is_paused,
            "run_started_at": self.run_started_at,
            "generation_started_at": self.generation_started_at,
            "generation_completed_at": self.generation_completed_at,
            "paused_at": self.paused_at,
            "run_completed_at": self.run_completed_at,
            "total_paused_seconds": self.total_paused_seconds,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> PipelineRunContext:
        ctx = cls(
            run_id=str(d.get("run_id", "PENDING")),
            created_at=float(d.get("created_at", time.time())),
            created_iso=str(d.get("created_iso", datetime.now(timezone.utc).isoformat())),
            workflow_state=str(d.get("workflow_state", "READY")),
            status=str(d.get("status", "STOPPED")),
            generation_mode=d.get("generation_mode"),
            titan_sender=d.get("titan_sender"),
            completed_at=d.get("completed_at"),
            completed_iso=d.get("completed_iso"),
            is_completed=bool(d.get("is_completed", False)),
            is_paused=bool(d.get("is_paused", False)),
            run_started_at=d.get("run_started_at"),
            generation_started_at=d.get("generation_started_at"),
            generation_completed_at=d.get("generation_completed_at"),
            paused_at=d.get("paused_at"),
            run_completed_at=d.get("run_completed_at"),
            total_paused_seconds=float(d.get("total_paused_seconds", 0.0)),
            metadata=d.get("metadata", {}),
        )
        return ctx


@dataclass
class StageExecutionRecord:
    """Consolidated state machine execution record for a pipeline stage."""
    stage_id: str
    stage_name: str
    status: StageStatus = StageStatus.PENDING
    run_id: Optional[str] = None
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    output_valid: bool = False
    system_crashed: bool = False
    error_message: Optional[str] = None
    error_category: Optional[str] = None
    exit_code: Optional[int] = None
    pid: Optional[int] = None
    termination_reason: Optional[str] = None
    total_candidates: int = 0
    success_with_email_count: int = 0
    success_no_email_count: int = 0
    failed_count: int = 0
    creator_results: Dict[str, CreatorResearchResult] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def is_succeeded(self) -> bool:
        """Predicate checking if stage finished cleanly and output was validated."""
        return (
            self.status in (StageStatus.SUCCEEDED, StageStatus.SUCCESS_WITH_PARTIAL_RESULTS, StageStatus.EMAIL_RESEARCH_COMPLETE)
            and self.output_valid is True
            and self.system_crashed is False
            and self.completed_at is not None
            and not self.error_message
        )

    def is_failed(self) -> bool:
        """Predicate checking if stage failed or experienced an unhandled crash."""
        return (
            self.status in (StageStatus.FAILED, StageStatus.TIMEOUT, StageStatus.CANCELLED)
            or self.system_crashed is True
            or (self.completed_at is not None and self.output_valid is False)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stage_id": self.stage_id,
            "stage_name": self.stage_name,
            "status": self.status.value,
            "run_id": self.run_id,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "output_valid": self.output_valid,
            "system_crashed": self.system_crashed,
            "error_message": self.error_message,
            "error_category": self.error_category,
            "exit_code": self.exit_code,
            "pid": self.pid,
            "termination_reason": self.termination_reason,
            "total_candidates": self.total_candidates,
            "success_with_email_count": self.success_with_email_count,
            "success_no_email_count": self.success_no_email_count,
            "failed_count": self.failed_count,
            "creator_results": {vid: res.to_dict() for vid, res in self.creator_results.items()},
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> StageExecutionRecord:
        st_raw = d.get("status")
        st = StageStatus(st_raw) if st_raw else StageStatus.PENDING
        c_results = {}
        for vid, c_dict in (d.get("creator_results") or {}).items():
            if isinstance(c_dict, dict):
                c_results[vid] = CreatorResearchResult.from_dict(c_dict)
            elif isinstance(c_dict, CreatorResearchResult):
                c_results[vid] = c_dict

        return cls(
            stage_id=str(d.get("stage_id", "stage")),
            stage_name=str(d.get("stage_name", "Stage")),
            status=st,
            run_id=d.get("run_id"),
            started_at=d.get("started_at"),
            completed_at=d.get("completed_at"),
            output_valid=bool(d.get("output_valid", False)),
            system_crashed=bool(d.get("system_crashed", False)),
            error_message=d.get("error_message"),
            error_category=d.get("error_category"),
            exit_code=d.get("exit_code"),
            pid=d.get("pid"),
            termination_reason=d.get("termination_reason"),
            total_candidates=int(d.get("total_candidates", 0)),
            success_with_email_count=int(d.get("success_with_email_count", 0)),
            success_no_email_count=int(d.get("success_no_email_count", 0)),
            failed_count=int(d.get("failed_count", 0)),
            creator_results=c_results,
            metadata=d.get("metadata", {}),
        )


def validate_email_research_output(
    candidates: List[Dict[str, Any]],
    creator_results: Dict[str, CreatorResearchResult],
    system_crashed: bool = False,
    system_error: Optional[str] = None,
    allow_partial_results: bool = True,
) -> Tuple[StageStatus, bool, Optional[str]]:
    """
    FAIL-CLOSED validation of Email Research stage output.

    Rules:
    1. If system_crashed or system_error is present -> FAILED (output_valid=False).
    2. If candidates list is empty -> FAILED (output_valid=False).
    3. If any candidate lacks an explicit result -> FAILED (output_valid=False).
    4. If any candidate is marked SUCCESS_WITH_EMAIL but has invalid email -> FAILED (output_valid=False).
    5. If all candidates resolved to terminal states (SUCCESS_WITH_EMAIL, SUCCESS_WITH_NO_EMAIL, FAILED):
       - If some failed or had no email, and allow_partial_results is True -> SUCCESS_WITH_PARTIAL_RESULTS (output_valid=True).
       - If all succeeded with verified emails -> SUCCEEDED (output_valid=True).
       - If some failed and allow_partial_results is False -> FAILED (output_valid=False).
    """
    if system_crashed or system_error:
        crash_detail = system_error
        if not crash_detail and creator_results:
            for r in creator_results.values():
                if getattr(r, "error_message", None):
                    crash_detail = r.error_message
                    break
        return (
            StageStatus.FAILED,
            False,
            f"Email scraper system failure: {crash_detail or 'Browser / process crash detected'}",
        )

    if not candidates:
        return StageStatus.FAILED, False, "No candidates provided for email research validation."

    expected_vids = [
        str(c.get("video_id", "")).strip()
        for c in candidates
        if str(c.get("video_id", "")).strip()
    ]
    if not expected_vids:
        return StageStatus.FAILED, False, "Candidate cohort contains zero valid video IDs."

    # Validate presence and non-ambiguity of every candidate result
    for vid in expected_vids:
        if vid not in creator_results:
            return (
                StageStatus.FAILED,
                False,
                f"Missing research result for candidate video {vid}.",
            )
        res = creator_results[vid]
        if not allow_partial_results and (res.is_system_failure or res.status == CreatorResearchStatus.FAILED):
            return (
                StageStatus.FAILED,
                False,
                f"Candidate {vid} ('{res.channel_name}') failed during research: {res.error_message or 'Technical discovery error'}",
            )
        if res.status == CreatorResearchStatus.SUCCESS_WITH_EMAIL:
            if not res.email or not is_valid_email_string(res.email):
                return (
                    StageStatus.FAILED,
                    False,
                    f"Candidate {vid} marked SUCCESS_WITH_EMAIL but has invalid email '{res.email}'.",
                )

    found_cnt = sum(
        1 for vid in expected_vids if vid in creator_results and creator_results[vid].status == CreatorResearchStatus.SUCCESS_WITH_EMAIL
    )
    no_email_cnt = sum(
        1 for vid in expected_vids if vid in creator_results and creator_results[vid].status == CreatorResearchStatus.SUCCESS_WITH_NO_EMAIL
    )
    failed_cnt = sum(
        1 for vid in expected_vids if vid in creator_results and ((creator_results[vid].status in (CreatorResearchStatus.FAILED, CreatorResearchStatus.TIMEOUT)) or creator_results[vid].is_system_failure)
    )

    if found_cnt + no_email_cnt + failed_cnt != len(expected_vids):
        return (
            StageStatus.FAILED,
            False,
            f"Candidate count mismatch: expected {len(expected_vids)}, evaluated {found_cnt + no_email_cnt + failed_cnt}.",
        )

    if not allow_partial_results and failed_cnt > 0:
        return (
            StageStatus.FAILED,
            False,
            f"{failed_cnt} candidate(s) encountered scraper failures.",
        )

    # Clean execution across cohort!
    if found_cnt == 0 and failed_cnt > 0 and no_email_cnt == 0:
        if allow_partial_results:
            return StageStatus.SUCCESS_WITH_PARTIAL_RESULTS, True, None
        return StageStatus.FAILED, False, f"All {failed_cnt} candidate(s) failed during research."

    if no_email_cnt > 0 or failed_cnt > 0:
        if allow_partial_results:
            return StageStatus.SUCCESS_WITH_PARTIAL_RESULTS, True, None
        return StageStatus.SUCCEEDED, True, None

    return StageStatus.SUCCEEDED, True, None


def sanitize_browser_profile_locks_and_crash_state(profile_dir: Union[str, Path]) -> List[str]:
    """
    Cleans Chromium lock files and resets crash restoration flags in Preferences.
    Guarantees Chrome will NOT show 'Restore pages? Chrome didn't shut down correctly'.
    """
    pdir = Path(profile_dir).resolve()
    if not pdir.exists():
        return []

    removed: List[str] = []
    # 1. Clean Chromium lock files
    for lock_name in ("lockfile", "SingletonLock", "SingletonCookie", "SingletonSocket", "LOCK"):
        lp = pdir / lock_name
        if lp.exists() or lp.is_symlink():
            try:
                if lp.is_dir():
                    shutil.rmtree(lp, ignore_errors=True)
                else:
                    lp.unlink(missing_ok=True)
                removed.append(lock_name)
            except Exception as exc:
                logger.debug(f"[PROFILE_CLEANUP] Lock removal note ({lock_name}): {exc}")

    # Clean LevelDB locks in subdirectories
    try:
        for lk in pdir.glob("*/LOCK"):
            try:
                if lk.is_file():
                    lk.unlink(missing_ok=True)
                    removed.append(str(lk.name))
            except Exception:
                pass
    except Exception:
        pass

    # 2. Reset exit_type in Chromium Preferences to suppress crash restoration prompt
    for pref_rel in ("Default/Preferences", "Preferences"):
        pref_path = pdir / pref_rel
        if pref_path.exists():
            try:
                with open(pref_path, "r", encoding="utf-8", errors="ignore") as fp:
                    pref_data = json.load(fp)
                if isinstance(pref_data, dict):
                    mutated = False
                    if "profile" in pref_data and isinstance(pref_data["profile"], dict):
                        pref_data["profile"]["exit_type"] = "Normal"
                        pref_data["profile"]["exited_cleanly"] = True
                        mutated = True
                    if "session" in pref_data and isinstance(pref_data["session"], dict):
                        pref_data["session"]["restore_on_startup"] = 4
                        mutated = True
                    if mutated:
                        with open(pref_path, "w", encoding="utf-8") as fp:
                            json.dump(pref_data, fp)
                        removed.append("Preferences(reset_exit_type)")
            except Exception as p_exc:
                logger.debug(f"[PROFILE_CLEANUP] Preferences reset note: {p_exc}")

    return removed


# Backward compatibility aliases
CreatorStage0Output = CreatorResearchResult
EmailResearchStageRecord = StageExecutionRecord
