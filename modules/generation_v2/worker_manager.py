"""
modules/generation_v2/worker_manager.py
=======================================

Worker Manager for Generation Engine V2.
Guarantees:
- 4 isolated workers (W1..W4) each bound to 1 Gemini account.
- Dedicated browser profile per worker.
- Active heartbeat tracking and lease monitoring.
- Guaranteed slot release in finally blocks.
- Automatic crash recovery and thread respawning.
"""

from __future__ import annotations

import datetime
from pathlib import Path
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    PROJECT_ROOT,
)
from modules.generation_v2.models import GenerationJob, JobState, StageResult
from modules.generation_v2.queue import AuthoritativeQueue
from modules.generation_v2.recovery_engine import RecoveryEngine
from modules.generation_v2.stages.creative_brief import CreativeBriefStage
from modules.generation_v2.stages.gemini_submission import GeminiSubmissionStage
from modules.generation_v2.stages.generation_monitor import GenerationMonitoringStage
from modules.generation_v2.stages.image_extraction import ImageExtractionStage
from modules.generation_v2.stages.output_validation import OutputValidationStage
from modules.generation_v2.stages.prompt_preparation import ImagePromptPreparationStage
from modules.generation_v2.stages.session_preparation import SessionPreparationStage
from modules.generation_v2.stages.thumbnail_attachment import ThumbnailAttachmentStage
from modules.generation_v2.stages.video_analysis import VideoAnalysisStage
from modules.generation_v2.stages.worker_acquisition import WorkerAcquisitionStage, WORKER_ACCOUNT_MAP


class GenerationWorker(threading.Thread):
    """Dedicated worker thread for an isolated worker slot."""

    def __init__(
        self,
        worker_id: str,
        queue: AuthoritativeQueue,
        recovery_engine: RecoveryEngine,
        shutdown_event: threading.Event,
        stage_executor: Optional[Any] = None,
        on_job_completed: Optional[Callable[[GenerationJob], None]] = None,
        on_stage_progress: Optional[Callable[[GenerationJob, str, int], None]] = None,
        custom_stages: Optional[List[Any]] = None,
    ):
        super().__init__(name=f"GenerationWorker-{worker_id}", daemon=True)
        self.worker_id = worker_id
        self.queue = queue
        self.recovery_engine = recovery_engine
        self.shutdown_event = shutdown_event
        self.on_job_completed = on_job_completed
        self.on_stage_progress = on_stage_progress
        self.last_heartbeat = time.time()
        self.current_job_id: Optional[str] = None
        self.is_busy = False

        account_info = WORKER_ACCOUNT_MAP.get(worker_id, ("ACCOUNT_1", ACCOUNT_1_PROFILE_DIR))
        self.account_id = account_info[0]
        self.profile_dir = account_info[1]

        # Initialize default stages if not injected
        self.stages = custom_stages or [
            WorkerAcquisitionStage(),
            SessionPreparationStage(),
            VideoAnalysisStage(),
            CreativeBriefStage(),
            ThumbnailAttachmentStage(),
            ImagePromptPreparationStage(),
            GeminiSubmissionStage(),
            GenerationMonitoringStage(),
            ImageExtractionStage(),
            OutputValidationStage(),
        ]

        # Stage to state mapping
        self.stage_state_map = {
            "WorkerAcquisition": (JobState.PREPARING, 10),
            "SessionPreparation": (JobState.PREPARING, 20),
            "VideoAnalysis": (JobState.ANALYZING, 35),
            "CreativeBrief": (JobState.BRIEFING, 45),
            "ThumbnailAttachment": (JobState.ATTACHING, 55),
            "ImagePromptPreparation": (JobState.ATTACHING, 65),
            "GeminiSubmission": (JobState.SUBMITTING, 75),
            "GenerationMonitoring": (JobState.GENERATING, 85),
            "ImageExtraction": (JobState.EXTRACTING, 92),
            "OutputValidation": (JobState.VALIDATING, 98),
        }

    def run(self) -> None:
        logger.info(f"[WORKER][START] Worker {self.worker_id} started (Account: {self.account_id})")
        while not self.shutdown_event.is_set():
            self.last_heartbeat = time.time()
            job = self.queue.claim_next_job(self.worker_id, timeout=0.2)
            if not job:
                continue

            self.is_busy = True
            self.current_job_id = job.video_id
            logger.info(f"[WORKER][JOB_CLAIMED] {self.worker_id} claimed video_id={job.video_id}")

            try:
                self._execute_job(job)
            except Exception as unhandled:
                logger.error(f"[WORKER][CRASH] {self.worker_id} crashed during job {job.video_id}: {unhandled}")
                dec = self.recovery_engine.evaluate_recovery(job, str(unhandled), explicit_category="WORKER_CRASH")
                if dec.should_retry:
                    self.queue.requeue_job(job.video_id, reason=dec.recovery_message)
                else:
                    self.queue.release_claim(
                        self.worker_id,
                        terminal_state=dec.target_state,
                        reason=dec.recovery_message,
                        error_classification="WORKER_CRASH",
                    )
            finally:
                self.is_busy = False
                self.current_job_id = None
                self.queue.release_claim(self.worker_id)
                self.last_heartbeat = time.time()

        logger.info(f"[WORKER][STOPPED] Worker {self.worker_id} stopped.")

    def _execute_job(self, job: GenerationJob) -> None:
        """Executes all 10 stages sequentially for the claimed job."""
        context: Dict[str, Any] = {
            "video_id": job.video_id,
            "video_title": job.video_title,
            "channel_name": job.channel_name,
            "video_url": job.video_url,
            "thumbnail_path": job.thumbnail_path,
            "worker_id": self.worker_id,
            "account_id": self.account_id,
            "browser_profile_dir": str(self.profile_dir),
            "fallback_metadata": job.metadata.get("fallback_metadata"),
            "output_image_path": str(PROJECT_ROOT / "data" / "qa" / job.video_id / f"{job.video_id}_raw.png"),
            "canonical_destination_path": str(PROJECT_ROOT / "data" / "generated_thumbnails" / f"{job.video_id}.png"),
        }

        # Inject mock or live gemini_client if present in metadata
        if "gemini_client" in job.metadata:
            context["gemini_client"] = job.metadata["gemini_client"]

        job_failed = False
        fail_reason = ""
        fail_category = None

        for stage in self.stages:
            if self.shutdown_event.is_set():
                self.queue.cancel_job(job.video_id, reason="Application shutdown")
                return

            self.last_heartbeat = time.time()

            # State machine transition to matching state
            if stage.stage_name in self.stage_state_map:
                target_st, pct = self.stage_state_map[stage.stage_name]
                if self.queue.state_machine.can_transition(job.state, target_st):
                    self.queue.state_machine.transition(job, target_st, reason=f"Entering {stage.stage_name}")
                if self.on_stage_progress:
                    self.on_stage_progress(job, stage.stage_name, pct)

            # Execute stage
            res: StageResult = stage.execute(context)
            job.stage_history.append(res)

            if not res.success:
                job_failed = True
                fail_reason = res.error_message or f"{stage.stage_name} failed"
                fail_category = res.error_classification
                break

            # Propagate output data forward into context
            context.update(res.output_data)
            if "creative_brief" in res.output_data:
                job.creative_brief = res.output_data["creative_brief"]
            if "video_analysis_text" in res.output_data:
                job.video_analysis_text = res.output_data["video_analysis_text"]
            if "validated_artifact_path" in res.output_data:
                job.validated_artifact_path = Path(res.output_data["validated_artifact_path"])
                job.generated_image_path = job.validated_artifact_path

        # Handle terminal outcome
        if job_failed:
            dec = self.recovery_engine.evaluate_recovery(job, fail_reason, explicit_category=fail_category)
            if dec.should_retry:
                logger.info(f"[WORKER][RETRYING] video_id={job.video_id} reason={dec.recovery_message}")
                self.queue.requeue_job(job.video_id, reason=dec.recovery_message)
            else:
                logger.error(f"[WORKER][FAILED] video_id={job.video_id} reason={dec.recovery_message}")
                self.queue.state_machine.transition(
                    job,
                    dec.target_state,
                    reason=dec.recovery_message,
                    error_classification=dec.category.value,
                )
        else:
            # Full pipeline SUCCESS
            self.queue.state_machine.transition(job, JobState.COMPLETED, reason="All 10 stages completed successfully")
            if self.on_stage_progress:
                self.on_stage_progress(job, "OutputValidation", 100)
            if self.on_job_completed:
                try:
                    self.on_job_completed(job)
                except Exception as comp_exc:
                    logger.debug(f"[WORKER] Completion callback note: {comp_exc}")


class WorkerManager:
    """Manages the 4 concurrent workers, health monitoring, and crash recovery."""

    def __init__(
        self,
        queue: AuthoritativeQueue,
        recovery_engine: Optional[RecoveryEngine] = None,
        on_job_completed: Optional[Callable[[GenerationJob], None]] = None,
        on_stage_progress: Optional[Callable[[GenerationJob, str, int], None]] = None,
        worker_ids: Optional[List[str]] = None,
        custom_stages: Optional[List[Any]] = None,
    ):
        self.queue = queue
        self.recovery_engine = recovery_engine or RecoveryEngine()
        self.on_job_completed = on_job_completed
        self.on_stage_progress = on_stage_progress
        self.worker_ids = worker_ids or ["W1", "W2", "W3", "W4"]
        self.custom_stages = custom_stages

        self._shutdown_event = threading.Event()
        self._workers: Dict[str, GenerationWorker] = {}
        self._supervisor_thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()

    def start(self) -> None:
        """Starts all 4 workers and background supervisor."""
        with self._lock:
            self._shutdown_event.clear()
            for w_id in self.worker_ids:
                worker = GenerationWorker(
                    worker_id=w_id,
                    queue=self.queue,
                    recovery_engine=self.recovery_engine,
                    shutdown_event=self._shutdown_event,
                    on_job_completed=self.on_job_completed,
                    on_stage_progress=self.on_stage_progress,
                    custom_stages=self.custom_stages,
                )
                self._workers[w_id] = worker
                worker.start()

            # Start supervisor
            self._supervisor_thread = threading.Thread(
                target=self._supervise_workers,
                name="WorkerSupervisor",
                daemon=True,
            )
            self._supervisor_thread.start()
            logger.info(f"[WORKER_MGR] Started {len(self._workers)} workers and supervisor.")

    def _supervise_workers(self) -> None:
        """Supervises worker threads and recovers crashed workers."""
        while not self._shutdown_event.is_set():
            time.sleep(0.5)
            with self._lock:
                for w_id, worker in list(self._workers.items()):
                    if not worker.is_alive() and not self._shutdown_event.is_set():
                        logger.error(f"[WORKER_MGR] Detected dead worker thread for {w_id}! Resurrecting worker...")
                        # Release any claimed job
                        self.queue.release_claim(w_id, terminal_state=JobState.FAILED, reason="Worker thread crashed")
                        new_worker = GenerationWorker(
                            worker_id=w_id,
                            queue=self.queue,
                            recovery_engine=self.recovery_engine,
                            shutdown_event=self._shutdown_event,
                            on_job_completed=self.on_job_completed,
                            on_stage_progress=self.on_stage_progress,
                            custom_stages=self.custom_stages,
                        )
                        self._workers[w_id] = new_worker
                        new_worker.start()

    def stop(self, timeout: float = 3.0) -> None:
        """Stops all workers cleanly and waits for threads to join."""
        with self._lock:
            self._shutdown_event.set()
            for worker in self._workers.values():
                worker.join(timeout=timeout)
            if self._supervisor_thread and self._supervisor_thread.is_alive():
                self._supervisor_thread.join(timeout=1.0)
            self._workers.clear()
            logger.info("[WORKER_MGR] Stopped all workers.")

    def get_worker_statuses(self) -> Dict[str, Dict[str, Any]]:
        """Returns telemetry snapshot of each worker."""
        with self._lock:
            statuses = {}
            for w_id, w in self._workers.items():
                statuses[w_id] = {
                    "worker_id": w_id,
                    "account_id": w.account_id,
                    "is_alive": w.is_alive(),
                    "is_busy": w.is_busy,
                    "current_job_id": w.current_job_id,
                    "last_heartbeat": w.last_heartbeat,
                }
            return statuses
