"""
modules/generation_v2/queue.py
==============================

Authoritative Generation Job Queue for Generation Engine V2.
Guarantees:
- Single authoritative source of truth.
- Atomic & idempotent job admission.
- Strict FIFO dispatch ordered by (-priority, admitted_at).
- Max concurrency bounded to 4.
- Zero duplicate job claims across workers.
- Thread-safe state tracking.
"""

from __future__ import annotations

import datetime
import threading
import time
from typing import Callable, Dict, List, Optional, Set, Tuple
from loguru import logger

from modules.generation_v2.models import GenerationJob, JobState
from modules.generation_v2.state_machine import GenerationStateMachine, InvalidStateTransitionError


class AuthoritativeQueue:
    """Thread-safe priority FIFO queue with atomic claim and bounded concurrency."""

    def __init__(
        self,
        max_concurrency: int = 4,
        state_machine: Optional[GenerationStateMachine] = None,
    ):
        self.max_concurrency = max_concurrency
        self._lock = threading.RLock()
        self._work_available = threading.Condition(self._lock)
        self.state_machine = state_machine or GenerationStateMachine()

        # Authoritative registries
        self._jobs: Dict[str, GenerationJob] = {}  # video_id -> GenerationJob
        self._active_claims: Dict[str, str] = {}    # worker_id -> video_id
        self._worker_claims_inv: Dict[str, str] = {} # video_id -> worker_id

    def admit_job(
        self,
        video_id: str,
        video_title: str,
        channel_name: str,
        video_url: str = "",
        thumbnail_path: Optional[Any] = None,
        email: Optional[str] = None,
        priority: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
        execution_mode: str = "BACKGROUND",
        max_attempts: int = 2,
    ) -> Tuple[GenerationJob, bool]:
        """
        Atomically and idempotently admit a generation job.
        Returns:
            (GenerationJob, is_new: bool)
        If the job was already admitted and is not terminal, returns existing job.
        If already completed, returns existing completed job.
        """
        clean_vid = str(video_id).strip()
        from modules.gemini_submission_ledger import authorize_gemini_submission
        qa_hint = (metadata or {}).get("qa_dir") if isinstance(metadata, dict) else None
        auth_res = authorize_gemini_submission(video_id=clean_vid, qa_dir=qa_hint, allow_artifact_recovery=True)
        if auth_res.is_policy_blocked:
            raise RuntimeError(auth_res.reason)

        with self._lock:
            existing = self._jobs.get(clean_vid)
            if existing is not None:
                # Idempotency guarantee: do not re-admit existing active or completed jobs
                logger.info(
                    f"[QUEUE][IDEMPOTENT_ADMISSION] Job for video_id={clean_vid} already present "
                    f"in state={existing.state.value}. Preserving."
                )
                return existing, False

            job = GenerationJob(
                video_id=clean_vid,
                video_title=video_title,
                channel_name=channel_name,
                video_url=video_url,
                thumbnail_path=thumbnail_path,
                email=email,
                priority=priority,
                execution_mode=execution_mode,
                max_attempts=max_attempts,
                metadata=metadata or {},
            )

            # Validated transitions: CREATED -> ADMITTED -> QUEUED
            self.state_machine.transition(job, JobState.ADMITTED, reason="Admitted to Authoritative Queue")
            self.state_machine.transition(job, JobState.QUEUED, reason="Enqueued for worker dispatch")

            self._jobs[clean_vid] = job
            self._work_available.notify_all()

            logger.info(
                f"[QUEUE][ADMITTED] video_id={clean_vid} priority={priority} "
                f"total_jobs={len(self._jobs)} queued={self.get_queued_count()}"
            )
            return job, True

    def claim_next_job(
        self,
        worker_id: str,
        timeout: Optional[float] = None,
    ) -> Optional[GenerationJob]:
        """
        Atomically claim the next eligible job for worker_id according to priority and FIFO.
        Blocks up to timeout seconds if timeout is provided.
        Returns None if queue is empty or max concurrency is reached.
        """
        deadline = time.time() + timeout if timeout is not None else None

        with self._lock:
            while True:
                # Invariant: worker cannot double-claim
                if worker_id in self._active_claims:
                    current_vid = self._active_claims[worker_id]
                    return self._jobs.get(current_vid)

                # Invariant: active concurrency must not exceed max_concurrency
                if len(self._active_claims) >= self.max_concurrency:
                    if timeout is None or timeout <= 0:
                        return None
                    remaining = deadline - time.time()
                    if remaining <= 0:
                        return None
                    self._work_available.wait(timeout=min(remaining, 0.1))
                    continue

                # Find eligible queued jobs
                eligible = [
                    j for j in self._jobs.values()
                    if j.state == JobState.QUEUED and j.video_id not in self._worker_claims_inv
                ]

                if eligible:
                    # Sort: highest priority first (-priority), then earliest admitted_at (FIFO)
                    eligible.sort(key=lambda j: (-j.priority, j.admitted_at or j.created_at))
                    job = eligible[0]

                    # Atomic state transition
                    self.state_machine.transition(
                        job,
                        JobState.CLAIMED,
                        reason=f"Claimed by worker {worker_id}",
                    )
                    job.worker_id = worker_id
                    self._active_claims[worker_id] = job.video_id
                    self._worker_claims_inv[job.video_id] = worker_id

                    logger.info(
                        f"[QUEUE][CLAIMED] video_id={job.video_id} by worker={worker_id} "
                        f"active_concurrency={len(self._active_claims)}/{self.max_concurrency}"
                    )
                    return job

                # No eligible jobs right now
                if timeout is None or timeout <= 0:
                    return None

                remaining = deadline - time.time()
                if remaining <= 0:
                    return None

                self._work_available.wait(timeout=min(remaining, 0.1))

    def release_claim(
        self,
        worker_id: str,
        terminal_state: Optional[JobState] = None,
        reason: Optional[str] = None,
        error_classification: Optional[str] = None,
    ) -> Optional[GenerationJob]:
        """
        Atomically release worker's claimed job and transition it to terminal state.
        Guarantees slot is freed.
        """
        with self._lock:
            vid = self._active_claims.pop(worker_id, None)
            if not vid:
                return None

            self._worker_claims_inv.pop(vid, None)
            job = self._jobs.get(vid)

            if job:
                job.worker_id = None
                if terminal_state and terminal_state != job.state:
                    self.state_machine.transition(
                        job,
                        terminal_state,
                        reason=reason,
                        error_classification=error_classification,
                    )

            self._work_available.notify_all()
            logger.info(
                f"[QUEUE][RELEASED] worker={worker_id} video_id={vid} "
                f"state={job.state.value if job else 'UNKNOWN'} active={len(self._active_claims)}"
            )
            return job

    def requeue_job(
        self,
        video_id: str,
        reason: Optional[str] = None,
    ) -> bool:
        """
        Requeue a failed or released job for another attempt if attempt < max_attempts.
        """
        with self._lock:
            job = self._jobs.get(video_id)
            if not job:
                return False

            # Free worker claim if still attached
            w_id = self._worker_claims_inv.pop(video_id, None)
            if w_id:
                self._active_claims.pop(w_id, None)

            if job.attempt < job.max_attempts:
                job.attempt += 1
                job.worker_id = None
                self.state_machine.transition(
                    job,
                    JobState.QUEUED,
                    reason=f"Requeued for attempt {job.attempt}: {reason or 'Retry'}",
                )
                self._work_available.notify_all()
                logger.info(f"[QUEUE][REQUEUED] video_id={video_id} attempt={job.attempt}")
                return True
            else:
                logger.warning(
                    f"[QUEUE][MAX_ATTEMPTS_EXCEEDED] video_id={video_id} "
                    f"attempt={job.attempt}/{job.max_attempts}"
                )
                return False

    def cancel_job(self, video_id: str, reason: str = "Application shutdown") -> bool:
        """Cancel a job regardless of current state."""
        with self._lock:
            job = self._jobs.get(video_id)
            if not job or job.state.is_terminal:
                return False

            w_id = self._worker_claims_inv.pop(video_id, None)
            if w_id:
                self._active_claims.pop(w_id, None)

            self.state_machine.transition(job, JobState.CANCELLED, reason=reason)
            self._work_available.notify_all()
            return True

    def get_job(self, video_id: str) -> Optional[GenerationJob]:
        with self._lock:
            return self._jobs.get(video_id)

    def get_queued_jobs(self) -> List[GenerationJob]:
        with self._lock:
            return [j for j in self._jobs.values() if j.state == JobState.QUEUED]

    def get_active_jobs(self) -> List[GenerationJob]:
        with self._lock:
            return [j for j in self._jobs.values() if j.state.is_active]

    def get_queued_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.state == JobState.QUEUED)

    def get_active_count(self) -> int:
        with self._lock:
            return len(self._active_claims)

    def get_stats(self) -> Dict[str, int]:
        with self._lock:
            stats = {s.value: 0 for s in JobState}
            for j in self._jobs.values():
                stats[j.state.value] += 1
            stats["active_claims"] = len(self._active_claims)
            stats["total_jobs"] = len(self._jobs)
            return stats

    def reset(self) -> None:
        """Reset queue state for fresh run isolation."""
        with self._lock:
            self._jobs.clear()
            self._active_claims.clear()
            self._worker_claims_inv.clear()
            self._work_available.notify_all()
            logger.info("[QUEUE] Authoritative queue reset.")
