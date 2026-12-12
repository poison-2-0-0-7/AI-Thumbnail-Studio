"""
modules/generation_v2/engine.py
===============================

Authoritative Generation Engine V2.
Primary facade coordinating Authoritative Queue, 4-worker manager,
stage execution, recovery policies, and generation-to-outreach handoff.
"""

from __future__ import annotations

import datetime
from pathlib import Path
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
from loguru import logger

from modules.generation_v2.brief_engine import CreativeBriefEngine
from modules.generation_v2.models import GenerationJob, JobState
from modules.generation_v2.queue import AuthoritativeQueue
from modules.generation_v2.recovery_engine import RecoveryEngine
from modules.generation_v2.state_machine import GenerationStateMachine
from modules.generation_v2.worker_manager import WorkerManager


class GenerationEngineV2:
    """Independent Generation Engine V2 subsystem."""

    def __init__(
        self,
        max_workers: int = 4,
        brief_engine: Optional[CreativeBriefEngine] = None,
        custom_stages: Optional[List[Any]] = None,
    ):
        self.max_workers = max_workers
        self.state_machine = GenerationStateMachine(on_transition=self._handle_state_transition)
        self.queue = AuthoritativeQueue(max_concurrency=max_workers, state_machine=self.state_machine)
        self.recovery_engine = RecoveryEngine()
        self.brief_engine = brief_engine or CreativeBriefEngine()
        self.custom_stages = custom_stages

        self._completion_listeners: List[Callable[[GenerationJob], None]] = []
        self._stage_listeners: List[Callable[[GenerationJob, str, int], None]] = []
        self._transition_listeners: List[Callable[[GenerationJob, JobState, JobState], None]] = []
        self._lock = threading.RLock()

        self.worker_manager = WorkerManager(
            queue=self.queue,
            recovery_engine=self.recovery_engine,
            on_job_completed=self._on_job_completed,
            on_stage_progress=self._on_stage_progress,
            worker_ids=[f"W{i}" for i in range(1, max_workers + 1)],
            custom_stages=self.custom_stages,
        )
        self._is_running = False

    def start(self) -> None:
        """Starts worker manager and queue dispatch."""
        with self._lock:
            if not self._is_running:
                self.worker_manager.start()
                self._is_running = True
                logger.info("[GENERATION_V2] Generation Engine V2 started.")

    def stop(self, timeout: float = 3.0) -> None:
        """Stops worker manager cleanly."""
        with self._lock:
            if self._is_running:
                self.worker_manager.stop(timeout=timeout)
                self._is_running = False
                logger.info("[GENERATION_V2] Generation Engine V2 stopped.")

    def reset(self) -> None:
        """Resets queue and stops active workers for fresh-run isolation."""
        with self._lock:
            self.stop(timeout=1.0)
            self.queue.reset()
            self._is_running = False
            logger.info("[GENERATION_V2] Engine reset for fresh run.")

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
        Admit a creator job to the authoritative V2 generation queue.
        Thread-safe, atomic, and idempotent.
        """
        job, is_new = self.queue.admit_job(
            video_id=video_id,
            video_title=video_title,
            channel_name=channel_name,
            video_url=video_url,
            thumbnail_path=thumbnail_path,
            email=email,
            priority=priority,
            metadata=metadata,
            execution_mode=execution_mode,
            max_attempts=max_attempts,
        )
        return job, is_new

    def get_job(self, video_id: str) -> Optional[GenerationJob]:
        """Retrieves authoritative job record by video_id."""
        return self.queue.get_job(video_id)

    def register_completion_listener(self, cb: Callable[[GenerationJob], None]) -> None:
        """Registers listener invoked when generation completes with validated artifact."""
        with self._lock:
            if cb not in self._completion_listeners:
                self._completion_listeners.append(cb)

    def register_stage_listener(self, cb: Callable[[GenerationJob, str, int], None]) -> None:
        """Registers listener invoked when a job progresses to a new stage."""
        with self._lock:
            if cb not in self._stage_listeners:
                self._stage_listeners.append(cb)

    def register_transition_listener(self, cb: Callable[[GenerationJob, JobState, JobState], None]) -> None:
        """Registers listener invoked on every state transition."""
        with self._lock:
            if cb not in self._transition_listeners:
                self._transition_listeners.append(cb)

    def _handle_state_transition(self, job: GenerationJob, old_st: JobState, new_st: JobState) -> None:
        for cb in list(self._transition_listeners):
            try:
                cb(job, old_st, new_st)
            except Exception as e:
                logger.debug(f"[GENERATION_V2] Transition callback note: {e}")

    def _on_stage_progress(self, job: GenerationJob, stage_name: str, pct: int) -> None:
        for cb in list(self._stage_listeners):
            try:
                cb(job, stage_name, pct)
            except Exception as e:
                logger.debug(f"[GENERATION_V2] Stage callback note: {e}")

    def _on_job_completed(self, job: GenerationJob) -> None:
        """Dispatches verified artifact reference to outreach listeners."""
        logger.info(
            f"[GENERATION_V2][HANDOFF] Generation complete for video_id={job.video_id}. "
            f"Notifying {len(self._completion_listeners)} outreach listeners with artifact: "
            f"{job.validated_artifact_path}"
        )
        for cb in list(self._completion_listeners):
            try:
                cb(job)
            except Exception as e:
                logger.error(f"[GENERATION_V2][HANDOFF_ERROR] Outreach listener exception: {e}")

    def get_telemetry(self) -> Dict[str, Any]:
        """Returns authoritative dashboard telemetry."""
        with self._lock:
            q_stats = self.queue.get_stats()
            w_statuses = self.worker_manager.get_worker_statuses() if self._is_running else {}
            return {
                "is_running": self._is_running,
                "max_concurrency": self.max_workers,
                "active_generations": q_stats.get("active_claims", 0),
                "queued_generations": q_stats.get(JobState.QUEUED.value, 0),
                "completed_generations": q_stats.get(JobState.COMPLETED.value, 0),
                "failed_generations": q_stats.get(JobState.FAILED.value, 0),
                "review_required": q_stats.get(JobState.REVIEW_REQUIRED.value, 0),
                "total_jobs": q_stats.get("total_jobs", 0),
                "workers": w_statuses,
            }


_GLOBAL_ENGINE_V2: Optional[GenerationEngineV2] = None
_GLOBAL_ENGINE_LOCK = threading.Lock()


def get_generation_engine_v2(max_workers: int = 4) -> GenerationEngineV2:
    """Retrieves or initializes the global singleton GenerationEngineV2."""
    global _GLOBAL_ENGINE_V2
    with _GLOBAL_ENGINE_LOCK:
        if _GLOBAL_ENGINE_V2 is None:
            _GLOBAL_ENGINE_V2 = GenerationEngineV2(max_workers=max_workers)
        return _GLOBAL_ENGINE_V2


def reset_generation_engine_v2() -> None:
    """Resets the global singleton GenerationEngineV2 for fresh run isolation."""
    global _GLOBAL_ENGINE_V2
    with _GLOBAL_ENGINE_LOCK:
        if _GLOBAL_ENGINE_V2 is not None:
            _GLOBAL_ENGINE_V2.reset()
            _GLOBAL_ENGINE_V2 = None
