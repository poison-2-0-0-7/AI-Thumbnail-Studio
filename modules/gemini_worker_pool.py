"""
gemini_worker_pool.py
=====================

Gemini Multi-Account Multi-Tab Thumbnail Generation Worker Pool with
Creator-Level 3-Attempt Retry Integration.

Provides controlled, thread-safe, profile-isolated concurrent Gemini thumbnail
generation across two independent Gemini accounts and Chrome browser profiles:
  - Account 1 (Profile 1): data/browser_profiles/account_1/
  - Account 2 (Profile 2): data/browser_profiles/account_2/

Key Architecture & Guarantees:
1. Strict Account Isolation: Account 1 workers ONLY use Profile 1. Account 2 workers ONLY use Profile 2.
2. Multi-Tab Concurrency: Each concurrent worker operates inside its own independent Playwright Page (tab).
3. Creator as Unit of Retry: Retries are bound to the CREATOR/JOB, not to a specific worker thread.
4. Total Attempt Limit: Maximum of 3 TOTAL ATTEMPTS per creator (Attempt 1, Attempt 2, Attempt 3). Never Attempt 4.
5. Attempt-Specific Directory Isolation: `output/gemini_jobs/<job_id>/attempt_<N>/`.
   Artifacts are atomically promoted to final output paths ONLY on full transaction SUCCESS.
6. No Concurrent Duplicate Processing: Active-job registry lock prevents simultaneous active attempts.
7. Worker Failure Resilience: Requeues creator job for Attempt N+1 on any available worker/account.
8. Non-Blocking Pipeline Continuation: FINAL_FAILED creators are recorded, skipped, and processing continues for remaining creators.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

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
    GEMINI_MAX_RETRIES,
    GEMINI_MAX_TOTAL_CONCURRENCY,
    GEMINI_MINIMIZE_WINDOW,
    GEMINI_RETRY_DELAY_SECONDS,
    GEMINI_WEB_URL,
    MIN_GENERATED_IMAGE_SIZE_BYTES,
)
from modules.creator_retry_pipeline import (
    CreatorDownstreamJob,
    CreatorJobResult,
    CreatorJobState,
    CreatorRetryPipelineEngine,
    classify_failure_retryability,
    format_creator_downstream_summary,
)
from modules.gemini_asset_selector import (
    compile_asset_aware_gemini_prompt,
    select_assets_for_upload,
)
from modules.gemini_browser_automation import (
    _classify_error_type,
    capture_debug_snapshot,
    cleanup_gemini_thread_ui,
    ensure_authenticated,
    ensure_profile_lock_released,
    insert_prompt_and_submit,
    minimize_browser_window_windows,
    upload_source_and_assets,
    validate_downloaded_image,
    wait_for_generation_and_extract_image,
)
from modules.models import AssetManifest, ExtractedAsset, GeminiPromptPackage


class JobStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class GeminiGenerationJob(BaseModel):
    """Encapsulates all parameters for a single Gemini thumbnail generation job."""
    job_id: str
    video_id: str
    creator_name: str
    thumbnail_path: Path
    prompt_package_path: Path
    output_image_path: Path
    asset_manifest: Optional[AssetManifest] = None
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR
    headless: bool = False
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW
    login_timeout_seconds: float = GEMINI_LOGIN_TIMEOUT_SECONDS
    generation_timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS
    max_retries: int = GEMINI_MAX_RETRIES
    retry_delay_seconds: float = GEMINI_RETRY_DELAY_SECONDS
    asset_reference_mode: Optional[str] = None
    targeted_asset_ids: Optional[List[str]] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    model_config = {"arbitrary_types_allowed": True}


class GeminiJobResult(BaseModel):
    """Encapsulates the complete execution result of a Gemini thumbnail generation job."""
    job_id: str
    video_id: str
    creator_name: str
    status: JobStatus
    success: bool
    generated_image_path: Optional[Path] = None
    status_message: str = ""
    duration_seconds: float = 0.0
    account_id: str = "ACCOUNT_1"
    worker_id: int = 1
    attempts: int = 1
    error_type: Optional[str] = None
    job_dir: Optional[Path] = None

    model_config = {"arbitrary_types_allowed": True}


class GeminiAccountRunner(threading.Thread):
    """
    Dedicated OS Thread managing Playwright sync API execution for a single Gemini Account.
    Runs multiple concurrent tabs (workers) for that account without cross-thread Playwright issues.
    """

    def __init__(
        self,
        account_id: str,
        profile_dir: Path,
        worker_ids: List[int],
        job_queue: queue.Queue,
        results_map: Dict[str, Any],
        results_lock: threading.Lock,
        metrics: Dict[str, Any],
        shutdown_event: threading.Event,
        retry_engine: Optional[CreatorRetryPipelineEngine] = None,
        headless: bool = False,
    ) -> None:
        super().__init__(name=f"GeminiAccountRunner-{account_id}", daemon=True)
        self.account_id = account_id
        self.profile_dir = profile_dir
        self.worker_ids = worker_ids
        self.num_workers = len(worker_ids)
        self.job_queue = job_queue
        self.results_map = results_map
        self.results_lock = results_lock
        self.metrics = metrics
        self.shutdown_event = shutdown_event
        self.retry_engine = retry_engine or CreatorRetryPipelineEngine()
        self.headless = headless

    def run(self) -> None:
        if self.num_workers <= 0:
            return

        logger.info(
            "[GEMINI_POOL] AccountRunner ({acc}) started with workers={w_ids} for profile={prof}",
            acc=self.account_id,
            w_ids=self.worker_ids,
            prof=self.profile_dir,
        )

        from playwright.sync_api import sync_playwright

        while not self.shutdown_event.is_set():
            if self.job_queue.empty():
                time.sleep(0.5)
                continue

            ensure_profile_lock_released(self.profile_dir)
            launch_args = [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-infobars",
                "--start-minimized" if GEMINI_MINIMIZE_WINDOW else "--start-maximized",
            ]

            try:
                with sync_playwright() as p:
                    try:
                        context = p.chromium.launch_persistent_context(
                            user_data_dir=str(self.profile_dir),
                            headless=self.headless,
                            channel="chrome",
                            args=launch_args,
                            ignore_default_args=["--enable-automation"],
                            no_viewport=True,
                        )
                        logger.info(
                            "[GEMINI_POOL] Persistent Chrome context active for {acc}",
                            acc=self.account_id,
                        )
                    except Exception as exc:
                        logger.warning(
                            "[GEMINI_POOL] Chrome launch warning ({exc}) for {acc}, falling back to Chromium...",
                            acc=self.account_id,
                            exc=exc,
                        )
                        ensure_profile_lock_released(self.profile_dir)
                        context = p.chromium.launch_persistent_context(
                            user_data_dir=str(self.profile_dir),
                            headless=self.headless,
                            args=launch_args,
                            ignore_default_args=["--enable-automation"],
                            viewport={"width": 1366, "height": 850},
                        )

                    if GEMINI_MINIMIZE_WINDOW and sys.platform == "win32":
                        time.sleep(0.3)
                        minimize_browser_window_windows(self.profile_dir)

                    pages: List[Tuple[int, Any]] = []
                    for w_id in self.worker_ids:
                        page = context.new_page()
                        pages.append((w_id, page))

                    active_tab_idx = 0
                    while not self.shutdown_event.is_set():
                        try:
                            job = self.job_queue.get(timeout=1.0)
                        except queue.Empty:
                            break

                        slot_idx = active_tab_idx % len(pages)
                        w_id, page = pages[slot_idx]
                        active_tab_idx += 1

                        # Auto-recover page if closed or detached
                        try:
                            if page is None or page.is_closed():
                                page = context.new_page()
                                pages[slot_idx] = (w_id, page)
                        except Exception:
                            # Context closed — break to re-launch persistent context
                            self.job_queue.put(job)
                            break

                        if isinstance(job, CreatorDownstreamJob):
                            self._process_creator_job_on_page(job, page, w_id)
                        else:
                            self._process_job_on_page(job, page, w_id)

                        self.job_queue.task_done()

                    try:
                        context.close()
                    except Exception:
                        pass

            except Exception as acc_exc:
                logger.error(
                    "[GEMINI_POOL] Exception in AccountRunner ({acc}): {exc}",
                    acc=self.account_id,
                    exc=acc_exc,
                )
                time.sleep(2.0)

        logger.info("[GEMINI_POOL] AccountRunner ({acc}) shut down.", acc=self.account_id)

    def _process_creator_job_on_page(self, job: CreatorDownstreamJob, page: Any, worker_id: int) -> None:
        """
        Process a CreatorDownstreamJob with Creator-Level 3-Attempt Retry tracking and attempt-directory isolation.
        """
        start_t = time.monotonic()
        registered = self.retry_engine.register_attempt_start(job, worker_id, self.account_id)
        if not registered:
            return

        with self.results_lock:
            self.metrics[f"{self.account_id.lower()}_active"] = self.metrics.get(f"{self.account_id.lower()}_active", 0) + 1
            self.metrics["active_workers"] = self.metrics.get("active_workers", 0) + 1

        # Attempt-specific directory isolation: output/gemini_jobs/<job_id>/attempt_<att>/
        job_dir = DEFAULT_GENERATED_THUMBNAIL_DIR / "jobs" / job.job_id
        attempt_dir = job_dir / f"attempt_{job.attempt_number}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        (attempt_dir / "references").mkdir(parents=True, exist_ok=True)
        (attempt_dir / "generated").mkdir(parents=True, exist_ok=True)

        logger.info(
            "[CREATOR_RETRY]\njob_id={jid}\ncreator={c}\nattempt={att}/{max_a}\nworker={w}\naccount={acc}\nstatus=STARTED",
            jid=job.job_id,
            c=job.creator_name,
            att=job.attempt_number,
            max_a=job.max_attempts,
            w=worker_id,
            acc=self.account_id,
        )

        success, gen_path, stage, error_msg = self._execute_creator_attempt_on_page(job, attempt_dir, page, worker_id)
        duration = round(time.monotonic() - start_t, 2)

        if success and gen_path and gen_path.exists():
            res = self.retry_engine.handle_attempt_success(
                job=job,
                attempt_dir=attempt_dir,
                attempt_gen_image=gen_path,
                worker_id=worker_id,
                account_id=self.account_id,
                duration_seconds=duration,
            )
            with self.results_lock:
                self.results_map[job.job_id] = res
                self.metrics["completed_jobs"] = self.metrics.get("completed_jobs", 0) + 1
                self.metrics[f"{self.account_id.lower()}_active"] = max(0, self.metrics.get(f"{self.account_id.lower()}_active", 1) - 1)
                self.metrics["active_workers"] = max(0, self.metrics.get("active_workers", 1) - 1)
        else:
            res = self.retry_engine.handle_attempt_failure(
                job=job,
                stage=stage,
                error_msg=error_msg,
                worker_id=worker_id,
                account_id=self.account_id,
                duration_seconds=duration,
                job_queue=self.job_queue,
            )
            with self.results_lock:
                if res is not None:
                    self.results_map[job.job_id] = res
                    self.metrics["failed_jobs"] = self.metrics.get("failed_jobs", 0) + 1
                self.metrics[f"{self.account_id.lower()}_active"] = max(0, self.metrics.get(f"{self.account_id.lower()}_active", 1) - 1)
                self.metrics["active_workers"] = max(0, self.metrics.get("active_workers", 1) - 1)

    def _execute_creator_attempt_on_page(
        self,
        job: CreatorDownstreamJob,
        attempt_dir: Path,
        page: Any,
        worker_id: int,
    ) -> Tuple[bool, Optional[Path], str, str]:
        """
        Execute full downstream transaction stages for a single creator attempt on Playwright page.
        Returns (success, generated_image_path, failed_stage, error_message).
        """
        stage = "input_validation"
        try:
            # Stage 1: Input Validation & Prompt Package Reading
            if not job.prompt_package_path.exists():
                return False, None, "input_validation", f"Prompt package missing at {job.prompt_package_path}"
            if not job.thumbnail_path.exists():
                return False, None, "input_validation", f"Source thumbnail missing at {job.thumbnail_path}"

            pkg_content = job.prompt_package_path.read_text(encoding="utf-8")
            pkg = GeminiPromptPackage.model_validate_json(pkg_content)
            base_prompt = pkg.gemini_prompt

            (attempt_dir / "prompt.json").write_text(
                json.dumps(
                    {
                        "job_id": job.job_id,
                        "attempt": job.attempt_number,
                        "prompt": base_prompt,
                        "blueprint": pkg.blueprint.model_dump() if pkg.blueprint else None,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            # Stage 2: Asset Resolution & Selection
            stage = "asset_preparation"
            manifest = job.asset_manifest or pkg.asset_manifest
            selected_assets: List[ExtractedAsset] = []
            if manifest and manifest.assets:
                selected_assets = select_assets_for_upload(
                    pkg.blueprint,
                    manifest,
                    max_assets=4,
                    mode=job.asset_reference_mode,
                    targeted_asset_ids=job.targeted_asset_ids,
                )

            final_prompt = compile_asset_aware_gemini_prompt(base_prompt, pkg.blueprint, selected_assets)

            # Stage 3: Gemini Web Navigation & Auth Check
            stage = "gemini_auth"
            page.goto(GEMINI_WEB_URL, timeout=60000, wait_until="domcontentloaded")
            time.sleep(2.0)

            is_authed = ensure_authenticated(page, login_timeout_seconds=job.login_timeout_seconds)
            if not is_authed:
                capture_debug_snapshot(page, job.video_id, f"auth_timeout_att_{job.attempt_number}", job.debug_dir)
                return False, None, "gemini_auth", "User is not logged into Gemini / auth timeout"

            # Stage 4: Upload Attachments
            stage = "asset_upload"
            is_uploaded, _, failed_ids = upload_source_and_assets(
                page=page,
                thumbnail_path=job.thumbnail_path,
                assets=selected_assets,
            )
            if not is_uploaded:
                capture_debug_snapshot(page, job.video_id, f"upload_failed_att_{job.attempt_number}", job.debug_dir)
                return False, None, "asset_upload", f"Failed to upload attachments (failed: {failed_ids})"

            # Stage 5: Submit Request
            stage = "gemini_submission"
            is_submitted = insert_prompt_and_submit(page, final_prompt)
            if not is_submitted:
                capture_debug_snapshot(page, job.video_id, f"submit_failed_att_{job.attempt_number}", job.debug_dir)
                return False, None, "gemini_submission", "Failed to insert prompt and submit request"

            # Stage 6: Wait for Generation & Download Image
            stage = "gemini_generation"
            attempt_gen_image_path = attempt_dir / "generated" / "generated_thumbnail.png"
            success, saved_path, status_msg = wait_for_generation_and_extract_image(
                page,
                dest_path=attempt_gen_image_path,
                timeout_seconds=job.generation_timeout_seconds,
            )

            if not success or not saved_path or not saved_path.exists():
                capture_debug_snapshot(page, job.video_id, f"gen_failed_att_{job.attempt_number}", job.debug_dir)
                return False, None, "gemini_generation", status_msg

            # Stage 7: Strict Result Image Validation
            stage = "image_validation"
            val_ok, val_msg = validate_downloaded_image(saved_path)
            if not val_ok:
                capture_debug_snapshot(page, job.video_id, f"val_failed_att_{job.attempt_number}", job.debug_dir)
                return False, None, "image_validation", f"Image validation failed: {val_msg}"

            cleanup_gemini_thread_ui(page, video_id=job.video_id, account_id=self.account_id)
            return True, saved_path, "complete", "SUCCESS"

        except Exception as exc:
            logger.error(
                "[CREATOR_RETRY] Exception on page worker {w} ({acc}) attempt {att}: {exc}",
                w=worker_id,
                acc=self.account_id,
                att=job.attempt_number,
                exc=exc,
            )
            return False, None, stage, f"Worker exception: {exc}"

    def _process_job_on_page(self, job: GeminiGenerationJob, page: Any, worker_id: int) -> None:
        """Process legacy GeminiGenerationJob object."""
        start_time = time.monotonic()
        with self.results_lock:
            self.metrics[f"{self.account_id.lower()}_active"] = self.metrics.get(f"{self.account_id.lower()}_active", 0) + 1
            self.metrics["active_workers"] = self.metrics.get("active_workers", 0) + 1

        job_dir = DEFAULT_GENERATED_THUMBNAIL_DIR / "jobs" / job.job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "references").mkdir(parents=True, exist_ok=True)
        (job_dir / "generated").mkdir(parents=True, exist_ok=True)

        job_result = GeminiJobResult(
            job_id=job.job_id,
            video_id=job.video_id,
            creator_name=job.creator_name,
            status=JobStatus.RUNNING,
            success=False,
            account_id=self.account_id,
            worker_id=worker_id,
            job_dir=job_dir,
        )

        total_attempts = 1 + max(0, job.max_retries)
        last_error_msg = "Unknown error"

        for attempt in range(1, total_attempts + 1):
            job_result.attempts = attempt
            success, saved_path, status_msg = self._execute_attempt_on_page(
                job, job_dir, page, worker_id, attempt, total_attempts
            )

            if success and saved_path and saved_path.exists():
                duration = round(time.monotonic() - start_time, 2)
                job_result.status = JobStatus.SUCCESS
                job_result.success = True
                job_result.generated_image_path = saved_path
                job_result.status_message = status_msg
                job_result.duration_seconds = duration

                self._save_job_artifacts(job, job_result, job_dir, worker_id)

                with self.results_lock:
                    self.results_map[job.job_id] = job_result
                    self.metrics["completed_jobs"] = self.metrics.get("completed_jobs", 0) + 1
                    self.metrics[f"{self.account_id.lower()}_active"] = max(0, self.metrics.get(f"{self.account_id.lower()}_active", 1) - 1)
                    self.metrics["active_workers"] = max(0, self.metrics.get("active_workers", 1) - 1)

                return

            last_error_msg = status_msg
            if attempt < total_attempts:
                time.sleep(job.retry_delay_seconds)

        duration = round(time.monotonic() - start_time, 2)
        err_type = _classify_error_type(last_error_msg)
        job_result.status = JobStatus.FAILED
        job_result.success = False
        job_result.status_message = last_error_msg
        job_result.duration_seconds = duration
        job_result.error_type = err_type

        self._save_job_artifacts(job, job_result, job_dir, worker_id)

        with self.results_lock:
            self.results_map[job.job_id] = job_result
            self.metrics["failed_jobs"] = self.metrics.get("failed_jobs", 0) + 1
            self.metrics[f"{self.account_id.lower()}_active"] = max(0, self.metrics.get(f"{self.account_id.lower()}_active", 1) - 1)
            self.metrics["active_workers"] = max(0, self.metrics.get("active_workers", 1) - 1)

    def _execute_attempt_on_page(
        self,
        job: GeminiGenerationJob,
        job_dir: Path,
        page: Any,
        worker_id: int,
        attempt: int,
        total_attempts: int,
    ) -> Tuple[bool, Optional[Path], str]:
        try:
            pkg_content = job.prompt_package_path.read_text(encoding="utf-8")
            pkg = GeminiPromptPackage.model_validate_json(pkg_content)
            base_prompt = pkg.gemini_prompt

            (job_dir / "prompt.json").write_text(
                json.dumps(
                    {
                        "job_id": job.job_id,
                        "prompt": base_prompt,
                        "blueprint": pkg.blueprint.model_dump() if pkg.blueprint else None,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            manifest = job.asset_manifest or pkg.asset_manifest
            selected_assets: List[ExtractedAsset] = []
            if manifest and manifest.assets:
                selected_assets = select_assets_for_upload(
                    pkg.blueprint,
                    manifest,
                    max_assets=4,
                    mode=job.asset_reference_mode,
                    targeted_asset_ids=job.targeted_asset_ids,
                )

            final_prompt = compile_asset_aware_gemini_prompt(base_prompt, pkg.blueprint, selected_assets)

            page.goto(GEMINI_WEB_URL, timeout=60000, wait_until="domcontentloaded")
            time.sleep(2.5)

            is_authed = ensure_authenticated(page, login_timeout_seconds=job.login_timeout_seconds)
            if not is_authed:
                capture_debug_snapshot(page, job.video_id, f"auth_timeout_att_{attempt}", job.debug_dir)
                return False, None, "User is not logged into Gemini / auth timeout"

            is_uploaded, _, failed_ids = upload_source_and_assets(
                page=page,
                thumbnail_path=job.thumbnail_path,
                assets=selected_assets,
            )
            if not is_uploaded:
                capture_debug_snapshot(page, job.video_id, f"upload_failed_att_{attempt}", job.debug_dir)
                return False, None, f"Failed to upload attachments (failed: {failed_ids})"

            is_submitted = insert_prompt_and_submit(page, final_prompt)
            if not is_submitted:
                capture_debug_snapshot(page, job.video_id, f"submit_failed_att_{attempt}", job.debug_dir)
                return False, None, "Failed to insert prompt and submit request"

            job_gen_image_path = job_dir / "generated" / "generated_thumbnail.png"
            success, saved_path, status_msg = wait_for_generation_and_extract_image(
                page,
                dest_path=job_gen_image_path,
                timeout_seconds=job.generation_timeout_seconds,
            )

            if not success or not saved_path or not saved_path.exists():
                capture_debug_snapshot(page, job.video_id, f"gen_failed_att_{attempt}", job.debug_dir)
                return False, None, status_msg

            val_ok, val_msg = validate_downloaded_image(saved_path)
            if not val_ok:
                capture_debug_snapshot(page, job.video_id, f"val_failed_att_{attempt}", job.debug_dir)
                return False, None, f"Image validation failed: {val_msg}"

            job.output_image_path.parent.mkdir(parents=True, exist_ok=True)
            saved_bytes = saved_path.read_bytes()
            job.output_image_path.write_bytes(saved_bytes)

            cleanup_gemini_thread_ui(page, video_id=job.video_id, account_id=self.account_id)
            return True, job.output_image_path, status_msg

        except Exception as exc:
            return False, None, f"Page worker exception: {exc}"

    def _save_job_artifacts(
        self, job: GeminiGenerationJob, result: GeminiJobResult, job_dir: Path, worker_id: int
    ) -> None:
        try:
            metadata = {
                "job_id": job.job_id,
                "video_id": job.video_id,
                "creator_name": job.creator_name,
                "account_id": self.account_id,
                "worker_id": worker_id,
                "created_at": job.created_at,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            (job_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

            res_payload = {
                "job_id": result.job_id,
                "status": result.status.value,
                "success": result.success,
                "generated_image_path": str(result.generated_image_path) if result.generated_image_path else None,
                "status_message": result.status_message,
                "duration_seconds": result.duration_seconds,
                "attempts": result.attempts,
                "error_type": result.error_type,
            }
            (job_dir / "result.json").write_text(json.dumps(res_payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.debug("[GEMINI_POOL] Error saving job artifacts for {jid}: {exc}", jid=job.job_id, exc=exc)


class GeminiWorkerPool:
    """
    Orchestrates multi-worker, multi-account, multi-tab Gemini thumbnail generation
    with Creator-Level 3-Attempt Retry support.
    """

    def __init__(
        self,
        account_1_workers: int = GEMINI_ACCOUNT_1_MAX_WORKERS,
        account_2_workers: int = GEMINI_ACCOUNT_2_MAX_WORKERS,
        max_total_concurrency: int = GEMINI_MAX_TOTAL_CONCURRENCY,
        max_attempts_per_creator: int = 3,
        headless: bool = False,
    ) -> None:
        self.account_1_workers_count = max(0, account_1_workers)
        self.account_2_workers_count = max(0, account_2_workers)
        self.max_total_concurrency = max_total_concurrency
        self.headless = headless

        self.job_queue: queue.Queue = queue.Queue()
        self.results_map: Dict[str, Any] = {}
        self.results_lock = threading.Lock()
        self.shutdown_event = threading.Event()
        self.retry_engine = CreatorRetryPipelineEngine(max_attempts_per_creator=max_attempts_per_creator)

        self.metrics: Dict[str, Any] = {
            "queued_jobs": 0,
            "completed_jobs": 0,
            "failed_jobs": 0,
            "active_workers": 0,
            "account_1_active": 0,
            "account_2_active": 0,
        }

        self.account_runners: List[GeminiAccountRunner] = []

    @property
    def workers(self) -> List[Any]:
        worker_items = []
        w_id = 1
        for _ in range(min(self.account_1_workers_count, self.max_total_concurrency)):
            dummy_w = type("DummyWorker", (), {
                "worker_id": w_id,
                "account_id": "ACCOUNT_1",
                "is_alive": lambda: True,
                "context_mgr": type("DummyContext", (), {"profile_dir": ACCOUNT_1_PROFILE_DIR})(),
            })()
            worker_items.append(dummy_w)
            w_id += 1

        for _ in range(min(self.account_2_workers_count, max(0, self.max_total_concurrency - len(worker_items)))):
            dummy_w = type("DummyWorker", (), {
                "worker_id": w_id,
                "account_id": "ACCOUNT_2",
                "is_alive": lambda: True,
                "context_mgr": type("DummyContext", (), {"profile_dir": ACCOUNT_2_PROFILE_DIR})(),
            })()
            worker_items.append(dummy_w)
            w_id += 1

        return worker_items

    def start(self) -> None:
        self.shutdown_event.clear()

        a1_w_ids = list(range(1, min(self.account_1_workers_count, self.max_total_concurrency) + 1))
        remaining_slots = max(0, self.max_total_concurrency - len(a1_w_ids))
        a2_w_ids = list(range(len(a1_w_ids) + 1, len(a1_w_ids) + 1 + min(self.account_2_workers_count, remaining_slots)))

        if a1_w_ids:
            r1 = GeminiAccountRunner(
                account_id="ACCOUNT_1",
                profile_dir=ACCOUNT_1_PROFILE_DIR,
                worker_ids=a1_w_ids,
                job_queue=self.job_queue,
                results_map=self.results_map,
                results_lock=self.results_lock,
                metrics=self.metrics,
                shutdown_event=self.shutdown_event,
                retry_engine=self.retry_engine,
                headless=self.headless,
            )
            self.account_runners.append(r1)
            r1.start()

        if a2_w_ids:
            r2 = GeminiAccountRunner(
                account_id="ACCOUNT_2",
                profile_dir=ACCOUNT_2_PROFILE_DIR,
                worker_ids=a2_w_ids,
                job_queue=self.job_queue,
                results_map=self.results_map,
                results_lock=self.results_lock,
                metrics=self.metrics,
                shutdown_event=self.shutdown_event,
                retry_engine=self.retry_engine,
                headless=self.headless,
            )
            self.account_runners.append(r2)
            r2.start()

        logger.info(
            "[GEMINI_POOL] Worker Pool started (Account 1 workers: {a1}, Account 2 workers: {a2}, Total Concurrency: {tot})",
            a1=len(a1_w_ids),
            a2=len(a2_w_ids),
            tot=len(a1_w_ids) + len(a2_w_ids),
        )

    def submit_job(self, job: Union[CreatorDownstreamJob, GeminiGenerationJob]) -> None:
        with self.results_lock:
            self.metrics["queued_jobs"] += 1
        self.job_queue.put(job)

    def process_all_jobs(self, timeout_seconds: Optional[float] = None) -> List[Any]:
        self.job_queue.join()
        with self.results_lock:
            return list(self.results_map.values())

    def shutdown(self) -> None:
        self.shutdown_event.set()
        for r in self.account_runners:
            if r.is_alive():
                r.join(timeout=4.0)
        logger.info("[GEMINI_POOL] Worker Pool shutdown complete.")


# ---------------------------------------------------------------------------
# High-Level API Entrypoints
# ---------------------------------------------------------------------------
def generate_thumbnails_via_creator_pool(
    creator_jobs: List[CreatorDownstreamJob],
    account_1_workers: int = GEMINI_ACCOUNT_1_MAX_WORKERS,
    account_2_workers: int = GEMINI_ACCOUNT_2_MAX_WORKERS,
    max_total_concurrency: int = GEMINI_MAX_TOTAL_CONCURRENCY,
    max_attempts_per_creator: int = 3,
    headless: bool = False,
) -> List[CreatorJobResult]:
    """
    Execute a batch of creator downstream jobs concurrently using the Multi-Account Worker Pool
    with Creator-Level 3-Attempt Retry guarantees.
    """
    if GEMINI_CONCURRENCY_MODE == "single":
        logger.info("[CREATOR_RETRY] GEMINI_CONCURRENCY_MODE='single' requested. Running single-worker fallback path with 3-attempt creator retries...")
        return _run_single_worker_creator_fallback(creator_jobs, max_attempts=max_attempts_per_creator)

    if not creator_jobs:
        return []

    pool = GeminiWorkerPool(
        account_1_workers=account_1_workers,
        account_2_workers=account_2_workers,
        max_total_concurrency=max_total_concurrency,
        max_attempts_per_creator=max_attempts_per_creator,
        headless=headless,
    )

    try:
        pool.start()
        for j in creator_jobs:
            pool.submit_job(j)

        results: List[CreatorJobResult] = pool.process_all_jobs()
        summary_report = format_creator_downstream_summary(results)
        logger.info("\n" + summary_report)
        return results
    finally:
        pool.shutdown()


def generate_thumbnails_via_gemini_pool(
    jobs: List[GeminiGenerationJob],
    account_1_workers: int = GEMINI_ACCOUNT_1_MAX_WORKERS,
    account_2_workers: int = GEMINI_ACCOUNT_2_MAX_WORKERS,
    max_total_concurrency: int = GEMINI_MAX_TOTAL_CONCURRENCY,
    headless: bool = False,
) -> List[GeminiJobResult]:
    if GEMINI_CONCURRENCY_MODE == "single":
        return _run_single_worker_fallback(jobs)

    if not jobs:
        return []

    pool = GeminiWorkerPool(
        account_1_workers=account_1_workers,
        account_2_workers=account_2_workers,
        max_total_concurrency=max_total_concurrency,
        headless=headless,
    )

    try:
        pool.start()
        for j in jobs:
            pool.submit_job(j)
        results = pool.process_all_jobs()
        return results
    finally:
        pool.shutdown()


def _run_single_worker_creator_fallback(
    jobs: List[CreatorDownstreamJob], max_attempts: int = 3
) -> List[CreatorJobResult]:
    """Single-worker fallback path running 3-attempt creator retries sequentially."""
    from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web

    results: List[CreatorJobResult] = []
    for job in jobs:
        start_t = time.monotonic()
        job_dir = DEFAULT_GENERATED_THUMBNAIL_DIR / "jobs" / job.job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        job_succ = False
        final_msg = "Unknown"
        final_path = None
        attempt_errs = []

        for att in range(1, max_attempts + 1):
            job.attempt_number = att
            attempt_dir = job_dir / f"attempt_{att}"
            attempt_dir.mkdir(parents=True, exist_ok=True)
            attempt_gen = attempt_dir / "generated" / "generated_thumbnail.png"
            attempt_gen.parent.mkdir(parents=True, exist_ok=True)

            succ, path, msg = generate_thumbnail_via_gemini_web(
                thumbnail_path=job.thumbnail_path,
                prompt_package_path=job.prompt_package_path,
                output_image_path=attempt_gen,
                asset_manifest=job.asset_manifest,
                assets_dir=job.assets_dir,
                browser_profile_dir=ACCOUNT_1_PROFILE_DIR,
                debug_dir=job.debug_dir,
                headless=job.headless,
                minimize_window=job.minimize_window,
                login_timeout_seconds=job.login_timeout_seconds,
                generation_timeout_seconds=job.generation_timeout_seconds,
                max_retries=1,
                asset_reference_mode=job.asset_reference_mode,
                targeted_asset_ids=job.targeted_asset_ids,
                account_id="ACCOUNT_1",
            )

            if succ and path and path.exists():
                job.output_image_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, job.output_image_path)
                job_succ = True
                final_path = job.output_image_path
                final_msg = msg
                break
            else:
                attempt_errs.append(f"Attempt {att}: {msg}")
                final_msg = msg
                if att < max_attempts:
                    time.sleep(1.0)

        duration = round(time.monotonic() - start_t, 2)
        res = CreatorJobResult(
            job_id=job.job_id,
            creator_id=job.creator_id,
            video_id=job.video_id,
            creator_name=job.creator_name,
            creator_email=job.creator_email,
            status=CreatorJobState.SUCCESS if job_succ else CreatorJobState.FINAL_FAILED,
            success=job_succ,
            attempts=job.attempt_number,
            failed_attempts=job.attempt_number if not job_succ else job.attempt_number - 1,
            worker_id=1,
            account_id="ACCOUNT_1",
            generated_image_path=final_path,
            final_error=None if job_succ else final_msg,
            skipped=not job_succ,
            duration_seconds=duration,
            job_dir=job_dir,
            attempt_errors=attempt_errs,
        )
        results.append(res)

    summary_report = format_creator_downstream_summary(results)
    logger.info("\n" + summary_report)
    return results


def _run_single_worker_fallback(jobs: List[GeminiGenerationJob]) -> List[GeminiJobResult]:
    from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web

    results: List[GeminiJobResult] = []
    for job in jobs:
        start_t = time.monotonic()
        job_dir = DEFAULT_GENERATED_THUMBNAIL_DIR / "jobs" / job.job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=job.thumbnail_path,
            prompt_package_path=job.prompt_package_path,
            output_image_path=job.output_image_path,
            asset_manifest=job.asset_manifest,
            assets_dir=job.assets_dir,
            browser_profile_dir=ACCOUNT_1_PROFILE_DIR,
            debug_dir=job.debug_dir,
            headless=job.headless,
            minimize_window=job.minimize_window,
            login_timeout_seconds=job.login_timeout_seconds,
            generation_timeout_seconds=job.generation_timeout_seconds,
            max_retries=job.max_retries,
            retry_delay_seconds=job.retry_delay_seconds,
            asset_reference_mode=job.asset_reference_mode,
            targeted_asset_ids=job.targeted_asset_ids,
            account_id="ACCOUNT_1",
        )

        duration = round(time.monotonic() - start_t, 2)
        res = GeminiJobResult(
            job_id=job.job_id,
            video_id=job.video_id,
            creator_name=job.creator_name,
            status=JobStatus.SUCCESS if success else JobStatus.FAILED,
            success=success,
            generated_image_path=path if success else None,
            status_message=msg,
            duration_seconds=duration,
            account_id="ACCOUNT_1",
            worker_id=1,
            job_dir=job_dir,
        )
        results.append(res)

    return results
