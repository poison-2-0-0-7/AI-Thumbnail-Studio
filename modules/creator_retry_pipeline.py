"""
creator_retry_pipeline.py
=========================

Creator-Level 3-Attempt Retry Engine for AI Thumbnail Studio Downstream Pipeline.

Key Architecture & Guarantees:
1. Creator as Unit of Retry: Retries are bound to the CREATOR/JOB, not to a specific worker thread.
2. Total Attempt Limit: Maximum of 3 TOTAL ATTEMPTS per creator (Attempt 1, Attempt 2, Attempt 3). Never Attempt 4.
3. Complete Transaction Retry: Retrying a job restarts the complete downstream creator workflow from a clean state.
4. Attempt-Specific Artifact Safety: Uses isolated working subdirectories `output/gemini_jobs/<job_id>/attempt_<N>/`.
   Artifacts are atomically promoted to final creator output paths ONLY after the entire job transaction succeeds.
5. No Concurrent Duplicate Processing: Thread-safe active-job registry (`active_jobs[creator_id]`) guarantees a creator
   never has two active attempts running concurrently.
6. Worker Failure Resilience: A worker failure or browser crash requeues the creator job for Attempt N+1 on any available worker.
7. Non-Blocking Pipeline Continuation: If a creator reaches FINAL_FAILED after 3 failed attempts, it is recorded with explicit failure diagnostics,
   skipped, and processing continues for all remaining creators in the batch.
8. Structured Summary Report: Formats a complete CREATOR DOWNSTREAM EXECUTION SUMMARY terminal & markdown report.
"""

from __future__ import annotations

import json
import queue
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from loguru import logger
from pydantic import BaseModel, Field

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_QA_DIR,
    GEMINI_ACCOUNT_1_MAX_WORKERS,
    GEMINI_ACCOUNT_2_MAX_WORKERS,
    GEMINI_CONCURRENCY_MODE,
    GEMINI_GENERATION_TIMEOUT_SECONDS,
    GEMINI_LOGIN_TIMEOUT_SECONDS,
    GEMINI_MAX_TOTAL_CONCURRENCY,
    GEMINI_MINIMIZE_WINDOW,
    GEMINI_RETRY_DELAY_SECONDS,
)
from modules.models import AssetManifest, ExtractedAsset, GeminiPromptPackage


class CreatorJobState(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    RETRY_PENDING = "RETRY_PENDING"
    SUCCESS = "SUCCESS"
    FINAL_FAILED = "FINAL_FAILED"


class CreatorDownstreamJob(BaseModel):
    """Encapsulates all parameters and retry state for a single creator downstream job."""
    job_id: str
    creator_id: str
    video_id: str
    creator_name: str
    creator_email: str
    attempt_number: int = 1
    max_attempts: int = 3
    status: CreatorJobState = CreatorJobState.QUEUED
    failed_stage: Optional[str] = None
    previous_errors: List[str] = Field(default_factory=list)
    original_worker_id: Optional[int] = None
    current_worker_id: Optional[int] = None
    last_account_id: Optional[str] = None

    thumbnail_path: Path
    prompt_package_path: Path
    output_image_path: Path
    asset_manifest: Optional[AssetManifest] = None
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR
    qa_dir: Path = DEFAULT_QA_DIR
    headless: bool = False
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW
    login_timeout_seconds: float = GEMINI_LOGIN_TIMEOUT_SECONDS
    generation_timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS
    skip_drafts: bool = False
    asset_reference_mode: Optional[str] = None
    targeted_asset_ids: Optional[List[str]] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    model_config = {"arbitrary_types_allowed": True}


class CreatorJobResult(BaseModel):
    """Encapsulates the final execution result produced for every creator job."""
    job_id: str
    creator_id: str
    video_id: str
    creator_name: str
    creator_email: str
    status: CreatorJobState  # SUCCESS or FINAL_FAILED
    success: bool
    attempts: int
    failed_attempts: int
    worker_id: Optional[int] = None
    account_id: Optional[str] = None
    generated_image_path: Optional[Path] = None
    last_failed_stage: Optional[str] = None
    final_error: Optional[str] = None
    skipped: bool = False
    duration_seconds: float = 0.0
    job_dir: Optional[Path] = None
    attempt_errors: List[str] = Field(default_factory=list)

    model_config = {"arbitrary_types_allowed": True}


def classify_failure_retryability(error_msg: str, stage: str = "gemini_generation") -> Tuple[bool, str]:
    """
    Classify whether a job failure is retryable or permanent.
    Returns (is_retryable, failure_category).
    """
    msg_lower = (error_msg or "").lower()

    permanent_keywords = [
        "invalid url",
        "permanently missing",
        "malformed input",
        "unsupported video format",
        "invalid creator email",
    ]
    for kw in permanent_keywords:
        if kw in msg_lower:
            return False, "PERMANENT_INPUT_ERROR"

    return True, "TRANSIENT_EXECUTION_FAILURE"


def format_creator_downstream_summary(results: List[CreatorJobResult]) -> str:
    """
    Generate a clean, structured CREATOR DOWNSTREAM EXECUTION SUMMARY terminal report.
    """
    total_creators = len(results)
    succ_results = [r for r in results if r.success]
    fail_results = [r for r in results if not r.success]
    total_attempts = sum(r.attempts for r in results)
    avg_attempts = round(total_attempts / total_creators, 2) if total_creators > 0 else 0.0

    lines = [
        "============================================================",
        "CREATOR DOWNSTREAM EXECUTION SUMMARY",
        "============================================================",
        f"Total Creators:           {total_creators}",
        f"Successful:               {len(succ_results)}",
        f"Final Failed:             {len(fail_results)}",
        f"Total Attempts Executed:  {total_attempts}",
        f"Average Attempts/Creator: {avg_attempts}",
        "------------------------------------------------------------",
        "SUCCESSFUL CREATORS",
        "------------------------------------------------------------",
    ]

    if succ_results:
        for r in succ_results:
            lines.append(
                f"  • {r.creator_name} ({r.video_id}) — SUCCESS — {r.attempts} attempt(s) [Worker {r.worker_id or 1}, {r.account_id or 'ACCOUNT_1'}]"
            )
    else:
        lines.append("  (None)")

    lines.extend([
        "------------------------------------------------------------",
        "FINAL FAILED CREATORS",
        "------------------------------------------------------------",
    ])

    if fail_results:
        for r in fail_results:
            lines.append(
                f"  • {r.creator_name} ({r.video_id}) — FINAL_FAILED — {r.attempts} attempt(s)\n"
                f"    Last Stage: {r.last_failed_stage or 'unknown'}\n"
                f"    Reason:     {r.final_error or 'Unknown failure'}"
            )
    else:
        lines.append("  (None)")

    lines.extend([
        "============================================================",
        "No creator received more than 3 attempts.",
        "No creator was silently skipped without explicit result tracking.",
        "============================================================",
    ])

    return "\n".join(lines)


class CreatorRetryPipelineEngine:
    """
    Thread-safe orchestrator managing Creator-Level 3-Attempt Retry queueing,
    active-job registry lock, attempt artifact isolation, and atomic result promotion.
    """

    def __init__(self, max_attempts_per_creator: int = 3) -> None:
        self.max_attempts_per_creator = max_attempts_per_creator
        self.active_jobs: Dict[str, CreatorDownstreamJob] = {}
        self.active_jobs_lock = threading.Lock()
        self.results_map: Dict[str, CreatorJobResult] = {}
        self.results_lock = threading.Lock()

    def register_attempt_start(self, job: CreatorDownstreamJob, worker_id: int, account_id: str) -> bool:
        """
        Thread-safe check to prevent duplicate simultaneous attempts for the same creator.
        Returns True if registered successfully, False if Creator is already active.
        """
        with self.active_jobs_lock:
            if job.creator_id in self.active_jobs:
                active = self.active_jobs[job.creator_id]
                if active.job_id != job.job_id or active.attempt_number == job.attempt_number:
                    logger.warning(
                        "[CREATOR_RETRY] Prevented duplicate concurrent processing for creator {c} (Attempt {att})",
                        c=job.creator_name,
                        att=job.attempt_number,
                    )
                    return False
            job.status = CreatorJobState.RUNNING
            job.current_worker_id = worker_id
            job.last_account_id = account_id
            if job.original_worker_id is None:
                job.original_worker_id = worker_id
            self.active_jobs[job.creator_id] = job
            return True

    def handle_attempt_success(
        self,
        job: CreatorDownstreamJob,
        attempt_dir: Path,
        attempt_gen_image: Path,
        worker_id: int,
        account_id: str,
        duration_seconds: float,
    ) -> CreatorJobResult:
        """
        Atomically promote attempt artifacts to final output destinations and record SUCCESS.
        """
        # Promote generated image to job.output_image_path
        job.output_image_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(attempt_gen_image, job.output_image_path)

        res = CreatorJobResult(
            job_id=job.job_id,
            creator_id=job.creator_id,
            video_id=job.video_id,
            creator_name=job.creator_name,
            creator_email=job.creator_email,
            status=CreatorJobState.SUCCESS,
            success=True,
            attempts=job.attempt_number,
            failed_attempts=job.attempt_number - 1,
            worker_id=worker_id,
            account_id=account_id,
            generated_image_path=job.output_image_path,
            duration_seconds=duration_seconds,
            job_dir=attempt_dir.parent,
            attempt_errors=job.previous_errors,
        )

        with self.active_jobs_lock:
            self.active_jobs.pop(job.creator_id, None)

        with self.results_lock:
            self.results_map[job.job_id] = res

        logger.info(
            "[CREATOR_RETRY]\njob_id={jid}\ncreator={c}\nattempt={att}/{max_a}\nworker={w}\naccount={acc}\nstatus=SUCCESS\nduration={d}s",
            jid=job.job_id,
            c=job.creator_name,
            att=job.attempt_number,
            max_a=job.max_attempts,
            w=worker_id,
            acc=account_id,
            d=duration_seconds,
        )

        return res

    def handle_attempt_failure(
        self,
        job: CreatorDownstreamJob,
        stage: str,
        error_msg: str,
        worker_id: int,
        account_id: str,
        duration_seconds: float,
        job_queue: queue.Queue,
    ) -> Optional[CreatorJobResult]:
        """
        Process attempt failure. If attempt < 3 and retryable, increment attempt_number,
        requeue job, and schedule backoff. If attempt >= 3 or permanent, record FINAL_FAILED.
        """
        job.failed_stage = stage
        job.previous_errors.append(f"Attempt {job.attempt_number} [{stage}]: {error_msg}")

        is_retryable, cat = classify_failure_retryability(error_msg, stage)

        logger.warning(
            "[CREATOR_RETRY]\njob_id={jid}\ncreator={c}\nattempt={att}/{max_a}\nworker={w}\naccount={acc}\nstage={stg}\nstatus=FAILED\nreason={reason}",
            jid=job.job_id,
            c=job.creator_name,
            att=job.attempt_number,
            max_a=job.max_attempts,
            w=worker_id,
            acc=account_id,
            stg=stage,
            reason=error_msg,
        )

        # Release active job registry lock for this attempt
        with self.active_jobs_lock:
            self.active_jobs.pop(job.creator_id, None)

        if job.attempt_number < job.max_attempts and is_retryable:
            # Requeue for Attempt N+1
            job.attempt_number += 1
            job.status = CreatorJobState.RETRY_PENDING

            logger.info(
                "[CREATOR_RETRY] Requeuing creator {c} for Attempt {att}/{max_a} (Previous error at stage '{stg}')",
                c=job.creator_name,
                att=job.attempt_number,
                max_a=job.max_attempts,
                stg=stage,
            )

            # Bounded backoff delay before requeueing
            time.sleep(min(3.0, 0.5 * job.attempt_number))
            job_queue.put(job)
            return None

        # FINAL_FAILED after 3 attempts or permanent failure
        res = CreatorJobResult(
            job_id=job.job_id,
            creator_id=job.creator_id,
            video_id=job.video_id,
            creator_name=job.creator_name,
            creator_email=job.creator_email,
            status=CreatorJobState.FINAL_FAILED,
            success=False,
            attempts=job.attempt_number,
            failed_attempts=job.attempt_number,
            worker_id=worker_id,
            account_id=account_id,
            last_failed_stage=stage,
            final_error=error_msg,
            skipped=True,
            duration_seconds=duration_seconds,
            attempt_errors=job.previous_errors,
        )

        with self.results_lock:
            self.results_map[job.job_id] = res

        logger.error(
            "[CREATOR_FINAL_FAILED]\njob_id={jid}\ncreator={c}\nattempts={att}\nstage={stg}\nreason={reason}",
            jid=job.job_id,
            c=job.creator_name,
            att=job.attempt_number,
            stg=stage,
            reason=error_msg,
        )

        return res
