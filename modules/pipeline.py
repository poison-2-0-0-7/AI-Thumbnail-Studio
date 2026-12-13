from __future__ import annotations

import json
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

from loguru import logger

from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_CSV_PATH,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    ACTIVE_GENERATION_ENGINE,
    is_p5_active,
    DEFAULT_FETCH_WORKERS,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GEMINI_WORKERS,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_MAX_GENERATION_ATTEMPTS,
    DEFAULT_OUTREACH_WORKERS,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_VISION_WORKERS,
    EMAIL_PROVIDER,
    FETCH_QUEUE_MAX_SIZE,
    GEMINI_MAX_RETRIES,
    GEMINI_MINIMIZE_WINDOW,
    GEMINI_QUEUE_MAX_SIZE,
    OUTREACH_QUEUE_MAX_SIZE,
    VISION_QUEUE_MAX_SIZE,
)
from modules.artifact_lifecycle import cleanup_creator_artifacts
from modules.csv_reader import Creator, load_all_creators, remove_creator_by_video_id
from modules.email_drafter import (
    DEFAULT_TOKEN_PATH,
    create_email_draft,
    create_gmail_draft,
    create_titan_draft,
    save_email_draft_result,
)
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    EmailDraftResult,
    GeminiPromptPackage,
    PersonalizedMessageInput,
    PersonalizedMessageResult,
    ThumbnailData,
    VideoMetadata,
)
from modules.personalized_message import (
    generate_deterministic_fallback_message,
    generate_personalized_message,
    save_personalized_message,
)
from modules.qwen_thumbnail_prompt import process_qwen_prompt
from modules.source_asset_extractor import process_asset_extraction
from modules.thumbnail_downloader import process_thumbnail
from modules.image_generation_concurrency import get_generation_concurrency_tracker
from modules.thumbnail_generation_controller import run_controlled_generation
from modules.youtube_metadata import extract_video_id, process_video
from modules.source_image_policy_gate import (
    SourcePolicyGateResult,
    SourceRiskState,
    classify_source_image_risk,
)
from modules.generation_safety_gate import (
    evaluate_pre_submission_entity_gate,
    GateDecision,
)
from modules.production_cmd_ui import get_production_cmd_ui, reset_production_cmd_ui


@dataclass
class VideoResult:
    video_id: str
    creator_email: str
    video_url: str
    m1_status: bool = True
    m2_status: bool = False
    m3_status: bool = False
    qwen_status: bool = False
    asset_extraction_status: bool = False
    gemini_status: bool = False
    n8_status: bool = False
    n9_status: bool = False
    skip_drafts: bool = False
    failed_stage: Optional[str] = None
    failure_category: Optional[str] = None
    error_message: Optional[str] = None
    exception_details: Optional[str] = None
    prompt_package_path: Optional[str] = None
    prompt_package: Optional[GeminiPromptPackage] = None
    asset_manifest: Optional[AssetManifest] = None
    asset_manifest_path: Optional[str] = None
    generated_thumbnail_path: Optional[str] = None
    before_after_path: Optional[str] = None
    youtube_mockup_path: Optional[str] = None
    controller_result: Optional[ControllerExecutionResult] = None
    personalized_message_result: Optional[PersonalizedMessageResult] = None
    email_draft_result: Optional[EmailDraftResult] = None
    is_human_review: bool = False
    human_review_manifest_path: Optional[str] = None
    gate_result: Optional[SourcePolicyGateResult] = None
    creator_status: Optional[str] = None
    channel_name: Optional[str] = None
    entity_gate_result: Optional[Dict[str, Any]] = None
    generation_only: bool = False
    execution_mode: Optional[str] = None

    @property
    def is_success(self) -> bool:
        return (
            self.m1_status
            and self.m2_status
            and self.m3_status
            and self.qwen_status
            and (self.gemini_status or self.is_human_review)
            and (self.n8_status or self.generation_only)
            and (self.n9_status or self.skip_drafts or self.generation_only)
        )


@dataclass
class PipelineSummary:
    total_creators: int = 0
    successful_creators: int = 0
    failed_creators: int = 0
    human_review_creators: int = 0
    total_drafts_created: int = 0
    results: list[VideoResult] = field(default_factory=list)
    duration_seconds: float = 0.0

    @property
    def downstream_attempted(self) -> int:
        return sum(1 for r in self.results if r.m1_status and r.creator_email)

    @property
    def downstream_succeeded(self) -> int:
        return sum(1 for r in self.results if r.is_success)

    @property
    def downstream_failed(self) -> int:
        return max(0, self.downstream_attempted - self.downstream_succeeded)

    @property
    def downstream_success_rate(self) -> float:
        if self.downstream_attempted == 0:
            return 0.0
        return round((self.downstream_succeeded / self.downstream_attempted) * 100.0, 1)


@dataclass
class VideoTask:
    creator: Creator
    video_id: str
    v_result: VideoResult
    task_index: int = 0
    metadata: Optional[VideoMetadata] = None
    thumb_data: Optional[ThumbnailData] = None
    prompt_pkg: Optional[GeminiPromptPackage] = None
    asset_manifest: Optional[AssetManifest] = None
    controller_res: Optional[ControllerExecutionResult] = None
    personalized_msg_res: Optional[PersonalizedMessageResult] = None
    email_draft_res: Optional[EmailDraftResult] = None
    is_human_review: bool = False
    gate_result: Optional[SourcePolicyGateResult] = None
    t_start: float = field(default_factory=time.perf_counter)


# Global mock cache for thread-safe matching of sequential mock side_effects in tests
_MOCK_CACHE_LOCK = threading.Lock()
_MOCK_RESULTS_CACHE: dict[str, dict[str, Any]] = {}


def _reset_mock_results_cache() -> None:
    with _MOCK_CACHE_LOCK:
        _MOCK_RESULTS_CACHE.clear()


def _resolve_stage_result(task_video_id: str, stage_key: str, get_fn: Any, max_depth: int = 5) -> Any:
    """
    Ensure thread-safe matching when unit tests patch stage functions with sequential list side_effects.
    Guaranteed bounded loop to prevent infinite recursion.
    """
    for _ in range(max_depth):
        with _MOCK_CACHE_LOCK:
            stage_cache = _MOCK_RESULTS_CACHE.setdefault(stage_key, {})
            if task_video_id in stage_cache:
                return stage_cache.pop(task_video_id)

        res = get_fn()
        res_vid = (
            getattr(res, "video_id", None)
            or getattr(res, "recipient_email", None)
            or (getattr(res, "metadata", None) and getattr(res.metadata, "video_id", None))
        )

        with _MOCK_CACHE_LOCK:
            stage_cache = _MOCK_RESULTS_CACHE.setdefault(stage_key, {})
            if res_vid == task_video_id or not res_vid:
                return res
            stage_cache[res_vid] = res
            if task_video_id in stage_cache:
                return stage_cache.pop(task_video_id)

    return res





def _resolve_canary_execution(execution_mode: Optional[str]):
    """Resolve canary execution scope and effective mode without duplicating setup."""
    from contextlib import nullcontext
    from modules.generation_canary_policy import (
        CANARY_EXECUTION_MODE,
        canary_execution_scope,
        get_active_canary_run_id,
        is_canary_execution_mode,
        is_canary_mode_active,
    )

    is_canary = is_canary_mode_active(mode=execution_mode)
    scope_cm = (
        canary_execution_scope()
        if (is_canary_execution_mode(execution_mode) and get_active_canary_run_id() is None)
        else nullcontext()
    )
    eff_mode = CANARY_EXECUTION_MODE if is_canary else execution_mode
    return scope_cm, is_canary, eff_mode


def run_concurrent_pipeline(
    csv_path: Path | str = DEFAULT_CSV_PATH,
    limit: Optional[int] = None,
    video_id_filter: Optional[Union[str, Sequence[str], Set[str]]] = None,
    dry_run: bool = False,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Optional[Path] = None,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    skip_drafts: bool = False,
    force_fallback_personalization: bool = False,
    token_path: Optional[Union[Path, str]] = None,
    mock_draft_id: Optional[str] = None,
    fetch_workers: int = DEFAULT_FETCH_WORKERS,
    vision_workers: int = DEFAULT_VISION_WORKERS,
    gemini_workers: int = DEFAULT_GEMINI_WORKERS,
    outreach_workers: int = DEFAULT_OUTREACH_WORKERS,
    results_bot: Optional[Any] = None,
    preserve_csv: bool = False,
    execution_mode: Optional[str] = None,
) -> PipelineSummary:
    """
    Execute the hybrid concurrent producer-consumer pipeline across creators in ``csv_path``.
    """
    scope_cm, is_canary, eff_mode = _resolve_canary_execution(execution_mode)
    with scope_cm:
        return _run_concurrent_pipeline_impl(
            csv_path=csv_path,
            limit=limit,
            video_id_filter=video_id_filter,
            dry_run=dry_run,
            force_refresh=force_refresh,
            package_dir=package_dir,
            assets_dir=assets_dir,
            generated_dir=generated_dir,
            qa_dir=qa_dir,
            browser_profile_dir=browser_profile_dir,
            debug_dir=debug_dir,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
            max_attempts=max_attempts,
            skip_drafts=skip_drafts,
            force_fallback_personalization=force_fallback_personalization,
            token_path=token_path,
            mock_draft_id=mock_draft_id,
            fetch_workers=fetch_workers,
            vision_workers=vision_workers,
            gemini_workers=gemini_workers,
            outreach_workers=outreach_workers,
            results_bot=results_bot,
            preserve_csv=preserve_csv,
            is_canary=is_canary,
            effective_mode=eff_mode,
        )


def _run_concurrent_pipeline_impl(
    csv_path: Path | str = DEFAULT_CSV_PATH,
    limit: Optional[int] = None,
    video_id_filter: Optional[Union[str, Sequence[str], Set[str]]] = None,
    dry_run: bool = False,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Optional[Path] = None,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    skip_drafts: bool = False,
    force_fallback_personalization: bool = False,
    token_path: Optional[Union[Path, str]] = None,
    mock_draft_id: Optional[str] = None,
    fetch_workers: int = DEFAULT_FETCH_WORKERS,
    vision_workers: int = DEFAULT_VISION_WORKERS,
    gemini_workers: int = DEFAULT_GEMINI_WORKERS,
    outreach_workers: int = DEFAULT_OUTREACH_WORKERS,
    results_bot: Optional[Any] = None,
    preserve_csv: bool = False,
    is_canary: bool = False,
    effective_mode: Optional[str] = None,
) -> PipelineSummary:
    if is_canary:
        skip_drafts = True
        max_retries = 0
        max_attempts = 1
        preserve_csv = True

    t_start = time.perf_counter()
    summary = PipelineSummary()
    _reset_mock_results_cache()
    effective_preserve_csv = preserve_csv or os.getenv("TAI_PRESERVE_CSV", "false").lower() in ("true", "1", "yes")

    # Centralized Runtime Readiness Gate (Fail-Closed across CLI & Control Center)
    if not dry_run:
        from modules.control_center.readiness_manager import get_readiness_manager, PipelineReadinessError
        try:
            get_readiness_manager().assert_pipeline_ready(
                stage_or_workflow="generation_only_canary" if is_canary else None
            )
        except PipelineReadinessError as r_err:
            logger.error(f"[PIPELINE] Centralized Readiness Gate rejected pipeline execution: {r_err}")
            summary.duration_seconds = round(time.perf_counter() - t_start, 4)
            return summary

    creators: list[Creator] = load_all_creators(csv_path)
    if not creators:
        logger.warning("No valid creators loaded from {path}", path=csv_path)
        summary.duration_seconds = round(time.perf_counter() - t_start, 4)
        return summary

    if video_id_filter:
        if isinstance(video_id_filter, str):
            if "," in video_id_filter:
                clean_filter_set = {v.strip() for v in video_id_filter.split(",") if v.strip()}
            else:
                clean_filter_set = {video_id_filter.strip()}
        else:
            clean_filter_set = {str(v).strip() for v in video_id_filter if str(v).strip()}
        creators = [
            c for c in creators
            if extract_video_id(c.video_url) in clean_filter_set
        ]

    if limit is not None and limit > 0:
        creators = creators[:limit]

    summary.total_creators = len(creators)
    if summary.total_creators == 0:
        summary.duration_seconds = round(time.perf_counter() - t_start, 4)
        return summary

    # Initial Validation & Ingestion
    valid_tasks: list[VideoTask] = []
    for idx, creator in enumerate(creators, start=1):
        try:
            v_id = extract_video_id(creator.video_url)
            v_result = VideoResult(
                video_id=v_id,
                creator_email=creator.email,
                video_url=creator.video_url,
                skip_drafts=skip_drafts,
                generation_only=is_canary,
                execution_mode=effective_mode,
            )
            task = VideoTask(creator=creator, video_id=v_id, v_result=v_result, task_index=idx)
            valid_tasks.append(task)
        except Exception as exc:
            v_result = VideoResult(
                video_id="unknown",
                creator_email=creator.email,
                video_url=creator.video_url,
                failed_stage="M1",
                error_message=f"Invalid URL: {exc}",
                skip_drafts=skip_drafts,
                generation_only=is_canary,
                execution_mode=effective_mode,
            )
            summary.results.append(v_result)
            summary.failed_creators += 1

    if not valid_tasks:
        summary.duration_seconds = round(time.perf_counter() - t_start, 4)
        return summary

    ui = None
    try:
        ui = reset_production_cmd_ui(total_creators=len(valid_tasks))
        for t in valid_tasks:
            ui.register_creator(t.video_id, t.task_index)
        ui.start(total_creators=len(valid_tasks))
    except Exception:
        ui = None

    logger.info(
        f"\n[ORCHESTRATOR][CONCURRENCY]\ntotal_creators={len(valid_tasks)}\nmax_workers={gemini_workers}"
    )

    # Stage Queues
    fetch_q: queue.Queue[Optional[VideoTask]] = queue.Queue(maxsize=FETCH_QUEUE_MAX_SIZE)
    vision_q: queue.Queue[Optional[VideoTask]] = queue.Queue(maxsize=VISION_QUEUE_MAX_SIZE)
    gemini_q: queue.Queue[Optional[VideoTask]] = queue.Queue(maxsize=GEMINI_QUEUE_MAX_SIZE)
    outreach_q: queue.Queue[Optional[VideoTask]] = queue.Queue(maxsize=OUTREACH_QUEUE_MAX_SIZE)
    results_q: queue.Queue[VideoTask] = queue.Queue()

    # Dry run short-circuit
    if dry_run:
        for task in valid_tasks:
            v_id = task.video_id
            if ui:
                ui.on_creator_started(v_id, "PREPARING")
                ui.on_gemini_account_acquired(v_id, "ACCOUNT_1")
                ui.on_gemini_success(v_id, "ACCOUNT_1", 1.0)
                ui.on_gemini_account_released(v_id, "ACCOUNT_1")
                ui.on_qa_result(v_id, passed=True, score=100.0)
                if not is_canary:
                    ui.on_n8_personalization(v_id, success=True)
            output_image_path = generated_dir / f"{v_id}.png"
            prompt_pkg_path = package_dir / f"{v_id}.json"
            ba_path = qa_dir / v_id / f"{v_id}_before_after.png"
            yt_path = qa_dir / v_id / f"{v_id}_youtube_mockup.png"

            v_res = task.v_result
            v_res.m2_status = True
            v_res.m3_status = True
            v_res.qwen_status = True
            v_res.asset_extraction_status = True
            v_res.gemini_status = True
            v_res.n8_status = False if is_canary else True
            v_res.n9_status = False if is_canary else True
            v_res.prompt_package_path = str(prompt_pkg_path)
            v_res.generated_thumbnail_path = str(output_image_path)
            v_res.before_after_path = str(ba_path)
            v_res.youtube_mockup_path = str(yt_path)

            if not is_canary:
                mock_msg_res = PersonalizedMessageResult(
                    video_id=v_id,
                    email=task.creator.email,
                    uploader="Dry Run Creator",
                    video_title="Dry Run Title",
                    status="SUCCESS",
                    subject_line="Quick thumbnail idea for Dry Run Title",
                    message_body="Dry run message body\n\nBest regards,\nAfsar\nAI Thumbnail Studio\naithumbnailstudio.in",
                    personalization_signals_used=["creator_name", "video_title"],
                    generated_thumbnail_image_path=str(output_image_path),
                    before_after_image_path=str(ba_path),
                    youtube_mockup_image_path=str(yt_path),
                    created_at="2026-08-17T00:00:00Z",
                )
                v_res.personalized_message_result = mock_msg_res

            if not skip_drafts and not is_canary:
                effective_mock_id = mock_draft_id or f"dry-run-draft-{v_id}"
                if ui:
                    ui.on_n9_draft_result(v_id, success=True, draft_id=effective_mock_id)
                v_res.email_draft_result = EmailDraftResult(
                    video_id=v_id,
                    recipient_email=task.creator.email,
                    subject_line=mock_msg_res.subject_line,
                    status="SUCCESS",
                    draft_id=effective_mock_id,
                    generated_thumbnail_attached=True,
                    original_thumbnail_attached=False,
                    before_after_attached=True,
                    youtube_mockup_attached=True,
                    created_at="2026-08-17T00:00:00Z",
                )
                summary.total_drafts_created += 1

                if not effective_preserve_csv:
                    logger.info(
                        f"[CSV_LIFECYCLE] Titan draft confirmed\n"
                        f"video_id={v_id}\n"
                        f"draft_id={effective_mock_id}\n"
                        f"Removing creator from creators.csv..."
                    )
                    try:
                        removed = remove_creator_by_video_id(csv_path, v_id)
                        if removed:
                            logger.info(
                                f"[CSV_LIFECYCLE] Successfully removed creator from creators.csv\n"
                                f"video_id={v_id}\n"
                                f"draft_id={effective_mock_id}"
                            )
                            cleanup_creator_artifacts(v_id)
                        else:
                            logger.error(
                                f"[CSV_LIFECYCLE][ERROR] Failed to remove creator from creators.csv\n"
                                f"video_id={v_id}\n"
                                f"draft_id={effective_mock_id}\n"
                                f"error=CSV removal returned False"
                            )
                    except Exception as csv_exc:
                        logger.error(
                            f"[CSV_LIFECYCLE][ERROR] Failed to remove creator from creators.csv\n"
                            f"video_id={v_id}\n"
                            f"draft_id={effective_mock_id}\n"
                            f"error={csv_exc}"
                        )
                else:
                    logger.info(f"[CSV_LIFECYCLE] Preserving creator in creators.csv (effective_preserve_csv=True) video_id={v_id}")

            if ui:
                ui.on_creator_completed(v_id, success=True)
            summary.results.append(v_res)
            summary.successful_creators += 1

        summary.duration_seconds = round(time.perf_counter() - t_start, 4)
        if ui:
            ui.stop()
        return summary

    # Worker stage handlers
    def _fetch_worker():
        while True:
            task = fetch_q.get()
            if task is None:
                fetch_q.task_done()
                break
            v_id = task.video_id
            if ui:
                ui.on_creator_started(v_id, "FETCHING")
            logger.info(f"[ORCHESTRATOR][FETCH][{v_id}] STAGE START stage=M2 recipient={task.creator.email}")
            current_stage = "M2"
            try:
                metadata: VideoMetadata = process_video(task.creator, enable_oembed_fallback=True)
                if metadata.status == "error":
                    logger.error(f"[ORCHESTRATOR][FETCH][{v_id}] STAGE FAILURE stage=M2 error={metadata.error_message}")
                    task.v_result.failed_stage = "M2"
                    task.v_result.failure_category = "EMAIL_DISCOVERY_FAILED"
                    task.v_result.error_message = metadata.error_message or "Metadata extraction failed"
                    if ui:
                        ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                    results_q.put(task)
                    fetch_q.task_done()
                    continue
                task.metadata = metadata
                task.v_result.m2_status = True
                c_name = metadata.uploader or (metadata.channel_metadata.channel_name if metadata.channel_metadata else None)
                task.v_result.channel_name = c_name
                if ui and c_name:
                    ui.set_creator_channel_name(v_id, c_name)
                logger.info(f"[ORCHESTRATOR][FETCH][{v_id}] STAGE SUCCESS stage=M2")

                logger.info(f"[ORCHESTRATOR][FETCH][{v_id}] STAGE START stage=M3")
                current_stage = "M3"
                if ui:
                    ui.on_creator_started(v_id, "PREPARING")
                thumb_data: ThumbnailData = process_thumbnail(metadata)
                if not thumb_data or not thumb_data.thumbnail_path:
                    logger.error(f"[ORCHESTRATOR][FETCH][{v_id}] STAGE FAILURE stage=M3 error=Downloaded thumbnail missing")
                    task.v_result.failed_stage = "M3"
                    task.v_result.failure_category = "EMAIL_DISCOVERY_FAILED"
                    task.v_result.error_message = "Downloaded thumbnail missing"
                    if ui:
                        ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                    results_q.put(task)
                    fetch_q.task_done()
                    continue
                task.thumb_data = thumb_data
                task.v_result.m3_status = True
                logger.info(f"[ORCHESTRATOR][FETCH][{v_id}] STAGE SUCCESS stage=M3")
                vision_q.put(task)
            except Exception as exc:
                logger.error(f"[ORCHESTRATOR][FETCH][{v_id}] STAGE FAILURE error={exc}")
                task.v_result.failed_stage = task.v_result.failed_stage or current_stage
                task.v_result.failure_category = "EMAIL_DISCOVERY_FAILED"
                task.v_result.error_message = str(exc)
                if ui:
                    ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                results_q.put(task)
            finally:
                fetch_q.task_done()

    def _vision_worker():
        while True:
            task = vision_q.get()
            if task is None:
                vision_q.task_done()
                break
            v_id = task.video_id
            if ui:
                ui.on_creator_started(v_id, "PREPARING")
            logger.info(f"[ORCHESTRATOR][PREPARATION][{v_id}] STAGE START stage=Prompt/Assets")
            try:
                # Canonical concept-based prompt generation (Phase 5.8: zero API/vision calls)
                prompt_pkg: GeminiPromptPackage = process_qwen_prompt(
                    task.thumb_data,
                    force_refresh=force_refresh,
                    package_dir=package_dir,
                )
                if prompt_pkg.status == "error" or not prompt_pkg.gemini_prompt:
                    logger.error(f"[ORCHESTRATOR][PROMPT][{v_id}] STAGE FAILURE stage=Prompt error={prompt_pkg.error_message}")
                    task.v_result.failed_stage = "Prompt"
                    task.v_result.failure_category = "PROMPT_GENERATION_FAILED"
                    task.v_result.error_message = prompt_pkg.error_message or "Prompt generation failed"
                    if ui:
                        ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                    results_q.put(task)
                    vision_q.task_done()
                    continue
                task.prompt_pkg = prompt_pkg
                task.v_result.qwen_status = True
                task.v_result.prompt_package = prompt_pkg
                task.v_result.prompt_package_path = str(package_dir / f"{v_id}.json")
                logger.info(f"[ORCHESTRATOR][PROMPT][{v_id}] STAGE SUCCESS stage=Prompt")

                # P2 Asset Extraction
                manifest: AssetManifest = process_asset_extraction(
                    task.thumb_data,
                    prompt_pkg.blueprint,
                    force_refresh=force_refresh,
                    assets_dir=assets_dir,
                )
                task.asset_manifest = manifest
                task.v_result.asset_extraction_status = True
                task.v_result.asset_manifest_path = str(assets_dir / v_id / "manifest.json")
                logger.info(f"[ORCHESTRATOR][P2][{v_id}] STAGE SUCCESS stage=P2")

                # --- SOURCE IMAGE POLICY GATE (Phase 5.6.9: Direct to Gemini Web) ---
                c_name = getattr(task.creator, "name", None) or (task.metadata.uploader if task.metadata else None) or (task.creator.email.split("@")[0] if task.creator and task.creator.email else None)
                gate_result = classify_source_image_risk(
                    thumbnail_path=Path(task.thumb_data.thumbnail_path) if task.thumb_data else None,
                    metadata=task.metadata,
                    blueprint=prompt_pkg.blueprint if prompt_pkg else None,
                    creator_name=c_name,
                )
                task.gate_result = gate_result
                task.v_result.gate_result = gate_result

                if gate_result.risk_state == SourceRiskState.SOURCE_UNSUPPORTED:
                    logger.error(f"[POLICY_GATE][UNSUPPORTED] video_id={v_id} reason={gate_result.reason}")
                    task.v_result.failed_stage = "SourceGate"
                    task.v_result.failure_category = "SOURCE_UNSUPPORTED"
                    task.v_result.error_message = gate_result.reason
                    if ui:
                        ui.on_creator_completed(v_id, success=False, error_msg=gate_result.reason)
                    results_q.put(task)
                else:
                    if ui:
                        ui.on_creator_started(v_id, "GEMINI_QUEUED")
                    get_generation_concurrency_tracker().record_queued(v_id)
                    gemini_q.put(task)
            except Exception as exc:
                logger.error(f"[ORCHESTRATOR][VISION][{v_id}] STAGE FAILURE error={exc}")
                task.v_result.failed_stage = "Qwen"
                task.v_result.failure_category = "PROMPT_GENERATION_FAILED"
                task.v_result.error_message = str(exc)
                if ui:
                    ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                results_q.put(task)
            finally:
                vision_q.task_done()

    def _gemini_worker():
        while True:
            task = gemini_q.get()
            if task is None:
                gemini_q.task_done()
                break
            v_id = task.video_id
            tracker = get_generation_concurrency_tracker()
            logger.info(
                f"\n[ORCHESTRATOR][WORKER_START]\nvideo_id={v_id}\nworker_id={threading.current_thread().name}\nactive={tracker.active_generations + 1}\nmax={gemini_workers}"
            )
            if getattr(task, "is_human_review", False):
                logger.warning(f"[GEMINI_WORKER][BYPASS_PREVENTED] video_id={v_id} is marked HUMAN_REVIEW_REQUIRED. Skipping Gemini Web generation.")
                if is_canary:
                    results_q.put(task)
                else:
                    outreach_q.put(task)
                gemini_q.task_done()
                continue
            logger.info(f"[ORCHESTRATOR][GEMINI][{v_id}] STAGE START stage=P5_RECREATION (active_engine={ACTIVE_GENERATION_ENGINE})")
            try:
                c_name = getattr(task.creator, "name", None) or getattr(task.creator, "channel_name", None) or (task.metadata.uploader if task.metadata else None)
                controller_res: ControllerExecutionResult = _resolve_stage_result(
                    v_id,
                    "P5",
                    lambda: run_controlled_generation(
                        video_id=v_id,
                        source_thumbnail_path=task.thumb_data.thumbnail_path,
                        prompt_package_path=task.v_result.prompt_package_path,
                        asset_manifest=task.asset_manifest,
                        assets_dir=assets_dir,
                        generated_dir=generated_dir,
                        qa_dir=qa_dir,
                        browser_profile_dir=browser_profile_dir,
                        debug_dir=debug_dir,
                        max_attempts=max_attempts,
                        force_refresh=force_refresh,
                        dry_run=dry_run,
                        headless=headless,
                        minimize_window=minimize_window,
                        max_retries=max_retries,
                        video_title=getattr(task.metadata, "title", None),
                        creator_name=c_name,
                    ),
                )
                task.controller_res = controller_res
                task.v_result.controller_result = controller_res
                task.v_result.generated_thumbnail_path = controller_res.final_image_path
                task.v_result.before_after_path = controller_res.before_after_image_path
                task.v_result.youtube_mockup_path = controller_res.youtube_mockup_image_path

                if controller_res.final_status in ("ACCEPT", "ACCEPT_REVIEW") and controller_res.final_image_path:
                    task.v_result.gemini_status = True
                    logger.info(f"[ORCHESTRATOR][GEMINI][{v_id}] STAGE SUCCESS stage=P5_RECREATION")
                    if is_canary:
                        logger.info(f"[ORCHESTRATOR][CANARY_MODE][{v_id}] Generation complete; skipping outreach queue (N.8/N.9 prohibited).")
                        results_q.put(task)
                    else:
                        outreach_q.put(task)
                else:
                    if controller_res.creator_status == "PUBLIC_FIGURE_GATE_EXCLUDED":
                        failed_stage_name = "EntityGate"
                        task.v_result.creator_status = "PUBLIC_FIGURE_GATE_EXCLUDED"
                        task.v_result.failure_category = "PUBLIC_FIGURE_GATE_EXCLUDED"
                    elif controller_res.creator_status == "REVIEW_REQUIRED":
                        failed_stage_name = "EntityGate"
                        task.v_result.creator_status = "REVIEW_REQUIRED"
                        task.v_result.failure_category = "REVIEW_REQUIRED"
                        task.v_result.is_human_review = True
                    else:
                        is_factual_qa_failure = (
                            "Factual Compliance" in str(controller_res.summary_reason)
                            or "FACTUAL" in str(controller_res.summary_reason)
                        )
                        failed_stage_name = "P5_FACTUAL_QA" if is_factual_qa_failure else "P5_RECREATION"
                        task.v_result.creator_status = controller_res.creator_status or "SKIPPED_PROVIDER_FAILURE"
                        err_reason = str(controller_res.summary_reason)
                        if is_factual_qa_failure:
                            task.v_result.failure_category = "FACTUAL_COMPLIANCE_FAILURE"
                        elif "GENERATION_REFUSED" in err_reason or "refusal" in err_reason.lower() or "policy" in err_reason.lower():
                            task.v_result.failure_category = "GENERATION_REFUSED"
                        else:
                            task.v_result.failure_category = "THUMBNAIL_GENERATION_FAILED"
                    logger.error(f"[ORCHESTRATOR][GEMINI][{v_id}] STAGE FAILURE stage={failed_stage_name} error={controller_res.summary_reason}")
                    task.v_result.failed_stage = failed_stage_name
                    task.v_result.error_message = f"Controlled generation failed ({controller_res.summary_reason})"
                    if ui:
                        ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                    results_q.put(task)
            except Exception as exc:
                logger.error(f"[ORCHESTRATOR][GEMINI][{v_id}] STAGE FAILURE error={exc}")
                task.v_result.failed_stage = "Gemini"
                task.v_result.failure_category = "THUMBNAIL_GENERATION_FAILED"
                task.v_result.error_message = str(exc)
                if ui:
                    ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                results_q.put(task)
            finally:
                gemini_q.task_done()

    def _outreach_worker():
        while True:
            task = outreach_q.get()
            if task is None:
                outreach_q.task_done()
                break
            v_id = task.video_id
            if is_canary:
                from modules.generation_canary_policy import record_canary_rejection
                record_canary_rejection(
                    "outreach_execution",
                    "Rejected outreach worker execution during GENERATION_ONLY_CANARY mode.",
                    video_id=v_id,
                )
                task.v_result.n8_status = False
                task.v_result.n9_status = False
                results_q.put(task)
                outreach_q.task_done()
                continue
            if ui:
                ui.on_creator_started(v_id, "N8")
            logger.info(f"[ORCHESTRATOR][OUTREACH][{v_id}] STAGE START stage=N.8")
            try:
                # Human review required branch: persist review manifest
                if getattr(task, "is_human_review", False):
                    qa_subdir = qa_dir / v_id
                    qa_subdir.mkdir(parents=True, exist_ok=True)
                    gate_res = getattr(task, "gate_result", None)
                    review_manifest = {
                        "video_id": v_id,
                        "creator_name": task.creator.email.split("@")[0] if task.creator and task.creator.email else "Creator",
                        "creator_email": task.creator.email if task.creator else "",
                        "status": "HUMAN_REVIEW_REQUIRED",
                        "risk_state": gate_res.risk_state.value if gate_res else "SOURCE_PUBLIC_FIGURE_RISK",
                        "entity_name": getattr(gate_res, "entity_name", None),
                        "reason": getattr(gate_res, "reason", "Public figure source image risk detected"),
                        "evidence": getattr(gate_res, "evidence", []),
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                    manifest_p = qa_subdir / "human_review_manifest.json"
                    manifest_p.write_text(json.dumps(review_manifest, indent=2), encoding="utf-8")
                    task.v_result.human_review_manifest_path = str(manifest_p)
                    logger.info(f"[ORCHESTRATOR][HUMAN_REVIEW][{v_id}] Saved review manifest to {manifest_p}")

                msg_input = PersonalizedMessageInput(
                    video_id=v_id,
                    email=task.creator.email,
                    video_url=task.creator.video_url,
                    video_metadata=task.metadata,
                    prompt_package=task.prompt_pkg,
                    redesign_blueprint=task.prompt_pkg.blueprint if task.prompt_pkg else None,
                    story_understanding=task.prompt_pkg.story if task.prompt_pkg else None,
                    source_analysis=task.prompt_pkg.blueprint.source if (task.prompt_pkg and task.prompt_pkg.blueprint) else None,
                    creative_brief=task.prompt_pkg.effective_creative_brief if task.prompt_pkg else None,
                    controller_result=task.controller_res,
                )
                try:
                    msg_res: PersonalizedMessageResult = _resolve_stage_result(
                        v_id,
                        "N.8",
                        lambda: generate_personalized_message(
                            msg_input,
                            force_fallback=force_fallback_personalization,
                        ),
                    )
                except Exception as n8_err:
                    logger.warning(
                        f"[ORCHESTRATOR][OUTREACH][{v_id}] N.8 generation exception ({n8_err}). "
                        f"Preserving successful thumbnail and applying deterministic outreach fallback."
                    )
                    msg_res = generate_deterministic_fallback_message(
                        msg_input,
                        reason=f"N.8 exception recovered: {n8_err}",
                    )

                if msg_res.video_id != v_id:
                    raise ValueError(f"PersonalizedMessageResult video_id '{msg_res.video_id}' mismatch with '{v_id}'")
                if msg_res.email != task.creator.email:
                    raise ValueError(f"PersonalizedMessageResult email '{msg_res.email}' mismatch with '{task.creator.email}'")
                if not msg_res.message_body or not msg_res.message_body.strip():
                    raise ValueError("PersonalizedMessageResult message_body is empty")

                save_personalized_message(msg_res, output_dir=qa_dir / v_id)
                task.v_result.personalized_message_result = msg_res
                task.v_result.n8_status = True
                if ui:
                    ui.on_n8_personalization(v_id, success=True)
                logger.info(f"[ORCHESTRATOR][OUTREACH][{v_id}] STAGE SUCCESS stage=N.8")

                if skip_drafts:
                    task.v_result.n9_status = True
                    logger.info(f"[ORCHESTRATOR][N.9][{v_id}] STAGE SKIPPED stage=N.9 reason=skip_drafts")
                else:
                    eff_email_provider = (
                        os.getenv("TAI_EMAIL_PROVIDER")
                        or os.getenv("EMAIL_PROVIDER")
                        or EMAIL_PROVIDER
                        or "gmail"
                    ).lower().strip()
                    logger.info(f"[ORCHESTRATOR][N.9][{v_id}] STAGE START stage=N.9 provider={eff_email_provider}")
                    effective_mock_id = mock_draft_id
                    if getattr(task, "is_human_review", False) and not effective_mock_id:
                        effective_mock_id = f"review_hold_{v_id}_{int(time.time())}"
                    if ui:
                        ui.on_creator_started(v_id, "N9")
                    if eff_email_provider == "titan":
                        draft_fn = lambda: create_titan_draft(
                            input_data=msg_res,
                            mock_draft_id=effective_mock_id,
                            qa_dir=qa_dir,
                        )
                    else:
                        draft_fn = lambda: create_gmail_draft(
                            input_data=msg_res,
                            mock_draft_id=effective_mock_id,
                            qa_dir=qa_dir,
                        )

                    draft_res: EmailDraftResult = _resolve_stage_result(
                        v_id,
                        "N.9",
                        draft_fn,
                    )
                    if draft_res.video_id != v_id:
                        raise ValueError(f"EmailDraftResult video_id '{draft_res.video_id}' mismatch with '{v_id}'")
                    if draft_res.recipient_email != task.creator.email:
                        raise ValueError(f"EmailDraftResult recipient_email '{draft_res.recipient_email}' mismatch with '{task.creator.email}'")

                    save_email_draft_result(draft_res, output_dir=qa_dir / v_id)
                    task.v_result.email_draft_result = draft_res

                    if draft_res.status in ("SUCCESS", "PARTIAL") and draft_res.draft_id:
                        task.v_result.n9_status = True
                        if ui:
                            ui.on_n9_draft_result(v_id, success=True, draft_id=draft_res.draft_id)
                        logger.info(f"[ORCHESTRATOR][N.9][{v_id}] STAGE SUCCESS stage=N.9 draft_id={draft_res.draft_id}")
                    else:
                        task.v_result.n9_status = False
                        task.v_result.failed_stage = "N.9"
                        err_msg = draft_res.error_message or "Email draft creation failed"
                        task.v_result.failure_category = "TITAN_DRAFT_CREATION_FAILED"
                        task.v_result.error_message = err_msg
                        if ui:
                            ui.on_n9_draft_result(v_id, success=False)
                        logger.error(f"[ORCHESTRATOR][N.9][{v_id}] STAGE FAILURE stage=N.9 error={task.v_result.error_message}")

                results_q.put(task)
            except Exception as exc:
                logger.error(f"[ORCHESTRATOR][OUTREACH][{v_id}] STAGE FAILURE error={exc}")
                task.v_result.failed_stage = task.v_result.failed_stage or "N.8/N.9"
                task.v_result.failure_category = "OUTREACH_FAILED"
                task.v_result.error_message = str(exc)
                if ui:
                    ui.on_creator_completed(v_id, success=False, error_msg=task.v_result.error_message)
                results_q.put(task)
            finally:
                outreach_q.task_done()

    # Start Worker Pools
    fetch_executor = ThreadPoolExecutor(max_workers=fetch_workers, thread_name_prefix="FetchPool")
    vision_executor = ThreadPoolExecutor(max_workers=vision_workers, thread_name_prefix="VisionPool")
    gemini_executor = ThreadPoolExecutor(max_workers=gemini_workers, thread_name_prefix="GeminiPool")
    outreach_executor = ThreadPoolExecutor(max_workers=outreach_workers, thread_name_prefix="OutreachPool")

    for _ in range(fetch_workers):
        fetch_executor.submit(_fetch_worker)
    for _ in range(vision_workers):
        vision_executor.submit(_vision_worker)
    for _ in range(gemini_workers):
        gemini_executor.submit(_gemini_worker)
    for _ in range(outreach_workers):
        outreach_executor.submit(_outreach_worker)

    # Enqueue valid tasks into fetch_q
    for idx, task in enumerate(valid_tasks, start=1):
        fetch_q.put(task)
        logger.info(
            f"\n[ORCHESTRATOR][QUEUE]\nsubmitted video_id={task.video_id}\nqueued={len(valid_tasks) - idx}\nactive={get_generation_concurrency_tracker().active_generations}"
        )

    # Enqueue sentinels for fetch_q
    for _ in range(fetch_workers):
        fetch_q.put(None)

    # Coordinator thread to propagate sentinels down stage queues as pools complete
    def _coordinator():
        fetch_executor.shutdown(wait=True)
        for _ in range(vision_workers):
            vision_q.put(None)

        vision_executor.shutdown(wait=True)
        for _ in range(gemini_workers):
            gemini_q.put(None)

        gemini_executor.shutdown(wait=True)
        for _ in range(outreach_workers):
            outreach_q.put(None)

        outreach_executor.shutdown(wait=True)

    coord_thread = threading.Thread(target=_coordinator, daemon=True)
    coord_thread.start()

    # Main thread collects results
    num_to_collect = len(valid_tasks)
    collected_tasks: list[VideoTask] = []
    for _ in range(num_to_collect):
        completed_task = results_q.get()
        collected_tasks.append(completed_task)

    coord_thread.join()

    # Sort tasks by task_index to preserve exact CSV creator input order
    collected_tasks.sort(key=lambda t: t.task_index)

    for task in collected_tasks:
        v_res = task.v_result
        v_id = task.video_id
        task_elapsed = round(time.perf_counter() - task.t_start, 2)
        summary.results.append(v_res)
        if getattr(v_res, "is_human_review", False):
            summary.human_review_creators += 1
            if v_res.email_draft_result and v_res.email_draft_result.draft_id:
                summary.total_drafts_created += 1
            if ui:
                ui.on_creator_completed(v_id, success=True)
            logger.info(f"[CSV_LIFECYCLE] Preserving HUMAN_REVIEW_REQUIRED creator in creators.csv video_id={v_id}")
        elif v_res.is_success:
            summary.successful_creators += 1
            if v_res.email_draft_result and v_res.email_draft_result.draft_id:
                summary.total_drafts_created += 1
            if ui:
                ui.on_creator_completed(v_id, success=True)

            logger.info(
                f"\n[ORCHESTRATOR][WORKER_COMPLETE]\nvideo_id={v_id}\nelapsed={task_elapsed}s\nactive={get_generation_concurrency_tracker().active_generations}\ncompleted={summary.successful_creators}"
            )

            # CSV Removal for confirmed SUCCESS
            if not effective_preserve_csv:
                logger.info(
                    f"[CSV_LIFECYCLE] Creator transaction SUCCESS video_id={v_id}\n"
                    f"Removing creator from creators.csv..."
                )
                try:
                    removed = remove_creator_by_video_id(csv_path, v_id)
                    if removed:
                        logger.info(f"[CSV_LIFECYCLE] Successfully removed SUCCESS creator from creators.csv video_id={v_id}")
                        cleanup_creator_artifacts(v_id)
                    else:
                        logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove SUCCESS creator from creators.csv video_id={v_id}")
                except Exception as csv_exc:
                    logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove SUCCESS creator from creators.csv video_id={v_id}: {csv_exc}")
            else:
                logger.info(f"[CSV_LIFECYCLE] Preserving SUCCESS creator in creators.csv (effective_preserve_csv=True) video_id={v_id}")
        else:
            summary.failed_creators += 1
            if ui:
                ui.on_creator_completed(v_id, success=False, error_msg=v_res.error_message)

            logger.warning(
                f"\n[ORCHESTRATOR][WORKER_FAILED]\nvideo_id={v_id}\nelapsed={task_elapsed}s\nactive={get_generation_concurrency_tracker().active_generations}\nfailed={summary.failed_creators}"
            )

            # CSV Removal for confirmed FINAL_FAILURE
            if not effective_preserve_csv:
                logger.info(
                    f"[CSV_LIFECYCLE] Creator transaction FINAL_FAILURE video_id={v_id} stage={v_res.failed_stage}\n"
                    f"Removing creator from creators.csv..."
                )
                try:
                    removed = remove_creator_by_video_id(csv_path, v_id)
                    if removed:
                        logger.info(f"[CSV_LIFECYCLE] Successfully removed FINAL_FAILURE creator from creators.csv video_id={v_id}")
                    else:
                        logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove FINAL_FAILURE creator from creators.csv video_id={v_id}")
                except Exception as csv_exc:
                    logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove FINAL_FAILURE creator from creators.csv video_id={v_id}: {csv_exc}")
            else:
                logger.info(f"[CSV_LIFECYCLE] Preserving FINAL_FAILURE creator in creators.csv (effective_preserve_csv=True) video_id={v_id}")

    summary.duration_seconds = round(time.perf_counter() - t_start, 4)

    try:
        remaining_pending = load_all_creators(csv_path)
        if len(remaining_pending) == 0:
            logger.info("[PENDING_CSV] remaining=0 status=COMPLETE")
        else:
            logger.info(f"[PENDING_CSV] remaining={len(remaining_pending)} status=IN_PROGRESS")
    except Exception:
        pass

    if results_bot:
        try:
            for task in collected_tasks:
                v_res = task.v_result
                c_name = task.creator.name if task.creator else "Creator"
                v_title = task.creator.video_title if task.creator and task.creator.video_title else "YouTube Video"
                if v_res.is_success:
                    results_bot.notify_creator_completed(
                        creator_name=c_name,
                        video_title=v_title,
                        video_id=task.video_id,
                        creator_email=task.creator.email if task.creator else None,
                        before_after_image_path=v_res.before_after_path or v_res.generated_thumbnail_path,
                        draft_id=v_res.email_draft_result.draft_id if v_res.email_draft_result else None,
                    )
                elif v_res.failed_stage:
                    results_bot.notify_creator_final_failed(
                        creator_name=c_name,
                        video_title=v_title,
                        video_id=task.video_id,
                        failed_stage=v_res.failed_stage,
                        reason=v_res.error_message or "Pipeline failure",
                    )
            results_bot.notify_batch_completed(
                total_creators=summary.total_creators,
                successful_count=summary.successful_creators,
                retried_count=0,
                final_failed_count=summary.failed_creators,
                duration_seconds=summary.duration_seconds,
            )
        except Exception as bot_exc:
            logger.debug(f"[PIPELINE] ResultsBot notification exception: {bot_exc}")

    if ui:
        ui.stop()

    return summary


def run_pipeline(
    csv_path: Path | str = DEFAULT_CSV_PATH,
    limit: Optional[int] = None,
    video_id_filter: Optional[Union[str, Sequence[str], Set[str]]] = None,
    dry_run: bool = False,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Optional[Path] = None,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    skip_drafts: bool = False,
    force_fallback_personalization: bool = False,
    token_path: Optional[Union[Path, str]] = None,
    mock_draft_id: Optional[str] = None,
    concurrent: bool = True,
    fetch_workers: int = DEFAULT_FETCH_WORKERS,
    vision_workers: int = DEFAULT_VISION_WORKERS,
    gemini_workers: int = DEFAULT_GEMINI_WORKERS,
    outreach_workers: int = DEFAULT_OUTREACH_WORKERS,
    results_bot: Optional[Any] = None,
    preserve_csv: bool = False,
    execution_mode: Optional[str] = None,
) -> PipelineSummary:
    """
    Run the M1 -> M2 -> M3 -> Qwen3-VL -> Phase 2 Asset Extraction -> Phase 5 Controlled Generation & QA -> N.8 Personalization -> N.9 Gmail Draft pipeline across creators in ``csv_path``.
    """

    if concurrent:
        return run_concurrent_pipeline(
            csv_path=csv_path,
            limit=limit,
            video_id_filter=video_id_filter,
            dry_run=dry_run,
            force_refresh=force_refresh,
            package_dir=package_dir,
            assets_dir=assets_dir,
            generated_dir=generated_dir,
            qa_dir=qa_dir,
            browser_profile_dir=browser_profile_dir,
            debug_dir=debug_dir,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
            max_attempts=max_attempts,
            skip_drafts=skip_drafts,
            force_fallback_personalization=force_fallback_personalization,
            token_path=token_path,
            mock_draft_id=mock_draft_id,
            fetch_workers=fetch_workers,
            vision_workers=vision_workers,
            gemini_workers=gemini_workers,
            outreach_workers=outreach_workers,
            results_bot=results_bot,
            preserve_csv=preserve_csv,
            execution_mode=execution_mode,
        )

    scope_cm, is_canary, eff_mode = _resolve_canary_execution(execution_mode)
    with scope_cm:
        if is_canary:
            skip_drafts = True
            max_retries = 0
            max_attempts = 1
            preserve_csv = True
        return _run_sequential_pipeline_impl(
            csv_path=csv_path,
            limit=limit,
            video_id_filter=video_id_filter,
            dry_run=dry_run,
            force_refresh=force_refresh,
            package_dir=package_dir,
            assets_dir=assets_dir,
            generated_dir=generated_dir,
            qa_dir=qa_dir,
            browser_profile_dir=browser_profile_dir,
            debug_dir=debug_dir,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
            max_attempts=max_attempts,
            skip_drafts=skip_drafts,
            force_fallback_personalization=force_fallback_personalization,
            token_path=token_path,
            mock_draft_id=mock_draft_id,
            preserve_csv=preserve_csv,
            is_canary=is_canary,
            effective_mode=eff_mode,
        )


def _run_sequential_pipeline_impl(
    csv_path: Path | str = DEFAULT_CSV_PATH,
    limit: Optional[int] = None,
    video_id_filter: Optional[Union[str, Sequence[str], Set[str]]] = None,
    dry_run: bool = False,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Optional[Path] = None,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    skip_drafts: bool = False,
    force_fallback_personalization: bool = False,
    token_path: Optional[Union[Path, str]] = None,
    mock_draft_id: Optional[str] = None,
    preserve_csv: bool = False,
    is_canary: bool = False,
    effective_mode: Optional[str] = None,
) -> PipelineSummary:
    # Sequential Fallback
    t_start = time.perf_counter()
    summary = PipelineSummary()
    effective_preserve_csv = preserve_csv or os.getenv("TAI_PRESERVE_CSV", "false").lower() in ("true", "1", "yes")

    if not dry_run:
        if is_canary:
            from modules.control_center.readiness_manager import get_readiness_manager, PipelineReadinessError
            try:
                get_readiness_manager().assert_pipeline_ready(stage_or_workflow="generation_only_canary")
            except PipelineReadinessError as r_err:
                logger.error(f"[PIPELINE] Centralized Readiness Gate rejected canary execution: {r_err}")
                summary.duration_seconds = round(time.perf_counter() - t_start, 4)
                return summary
        else:
            from modules.auth_preflight import is_preflight_passed, run_production_auth_preflight
            if not is_preflight_passed():
                preflight = run_production_auth_preflight(interactive=False)
                if not preflight.passed:
                    logger.error("[PIPELINE] Authentication preflight failed. Halting before creator processing.")
                    summary.duration_seconds = round(time.perf_counter() - t_start, 4)
                    return summary

    creators: list[Creator] = load_all_creators(csv_path)
    if not creators:
        logger.warning("No valid creators loaded from {path}", path=csv_path)
        summary.duration_seconds = round(time.perf_counter() - t_start, 4)
        return summary

    if video_id_filter:
        if isinstance(video_id_filter, str):
            if "," in video_id_filter:
                clean_filter_set = {v.strip() for v in video_id_filter.split(",") if v.strip()}
            else:
                clean_filter_set = {video_id_filter.strip()}
        else:
            clean_filter_set = {str(v).strip() for v in video_id_filter if str(v).strip()}
        creators = [
            c for c in creators
            if extract_video_id(c.video_url) in clean_filter_set
        ]

    if limit is not None and limit > 0:
        creators = creators[:limit]

    summary.total_creators = len(creators)

    ui = None
    try:
        ui = reset_production_cmd_ui(total_creators=len(creators))
        ui.start(total_creators=len(creators))
    except Exception:
        ui = None

    for idx, creator in enumerate(creators, start=1):
        try:
            v_id = extract_video_id(creator.video_url)
        except Exception as exc:
            v_result = VideoResult(
                video_id="unknown",
                creator_email=creator.email,
                video_url=creator.video_url,
                failed_stage="M1",
                error_message=f"Invalid URL: {exc}",
                skip_drafts=skip_drafts,
                generation_only=is_canary,
                execution_mode=effective_mode,
            )
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        v_result = VideoResult(
            video_id=v_id,
            creator_email=creator.email,
            video_url=creator.video_url,
            skip_drafts=skip_drafts,
            generation_only=is_canary,
            execution_mode=effective_mode,
        )

        if ui:
            ui.register_creator(v_id, idx)
            ui.on_creator_started(v_id, "PREPARING")

        output_image_path = generated_dir / f"{v_id}.png"
        prompt_pkg_path = package_dir / f"{v_id}.json"
        ba_path = qa_dir / v_id / f"{v_id}_before_after.png"
        yt_path = qa_dir / v_id / f"{v_id}_youtube_mockup.png"

        logger.info(f"[ORCHESTRATOR] PIPELINE START video_id={v_id} recipient={creator.email}")

        if dry_run:
            if ui:
                ui.on_gemini_account_acquired(v_id, "ACCOUNT_1")
                ui.on_gemini_success(v_id, "ACCOUNT_1", 1.0)
                ui.on_gemini_account_released(v_id, "ACCOUNT_1")
                ui.on_qa_result(v_id, passed=True, score=100.0)
                if not is_canary:
                    ui.on_n8_personalization(v_id, success=True)
            v_result.m2_status = True
            v_result.m3_status = True
            v_result.qwen_status = True
            v_result.asset_extraction_status = True
            v_result.gemini_status = True
            v_result.n8_status = False if is_canary else True
            v_result.n9_status = False if is_canary else True
            v_result.prompt_package_path = str(prompt_pkg_path)
            v_result.generated_thumbnail_path = str(output_image_path)
            v_result.before_after_path = str(ba_path)
            v_result.youtube_mockup_path = str(yt_path)

            if not is_canary:
                mock_msg_res = PersonalizedMessageResult(
                    video_id=v_id,
                    email=creator.email,
                    uploader="Dry Run Creator",
                    video_title="Dry Run Title",
                    status="SUCCESS",
                    subject_line="Quick thumbnail idea for Dry Run Title",
                    message_body="Dry run message body\n\nBest regards,\nAfsar\nAI Thumbnail Studio\naithumbnailstudio.in",
                    personalization_signals_used=["creator_name", "video_title"],
                    generated_thumbnail_image_path=str(output_image_path),
                    before_after_image_path=str(ba_path),
                    youtube_mockup_image_path=str(yt_path),
                    created_at="2026-08-17T00:00:00Z",
                )
                v_result.personalized_message_result = mock_msg_res

            if not skip_drafts and not is_canary:
                effective_mock_id = mock_draft_id or f"dry-run-draft-{v_id}"
                if ui:
                    ui.on_n9_draft_result(v_id, success=True, draft_id=effective_mock_id)
                v_result.email_draft_result = EmailDraftResult(
                    video_id=v_id,
                    recipient_email=creator.email,
                    subject_line=mock_msg_res.subject_line,
                    status="SUCCESS",
                    draft_id=effective_mock_id,
                    generated_thumbnail_attached=True,
                    original_thumbnail_attached=False,
                    before_after_attached=True,
                    youtube_mockup_attached=True,
                    created_at="2026-08-17T00:00:00Z",
                )
                summary.total_drafts_created += 1

            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=SUCCESS (DRY RUN)")
            if ui:
                ui.on_creator_completed(v_id, success=True)
            summary.results.append(v_result)
            summary.successful_creators += 1
            continue

        # M2: YouTube Metadata & Transcript
        logger.info(f"[ORCHESTRATOR] STAGE START stage=M2 video_id={v_id}")
        try:
            metadata: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
            if metadata.status == "error":
                logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=M2 video_id={v_id} error={metadata.error_message}")
                v_result.failed_stage = "M2"
                v_result.error_message = metadata.error_message or "Metadata extraction failed"
                logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
                summary.results.append(v_result)
                summary.failed_creators += 1
                continue
            v_result.m2_status = True
            c_name = metadata.uploader or (metadata.channel_metadata.channel_name if metadata.channel_metadata else None)
            v_result.channel_name = c_name
            if ui and c_name:
                ui.set_creator_channel_name(v_id, c_name)
            logger.info(f"[ORCHESTRATOR] STAGE SUCCESS stage=M2 video_id={v_id}")
        except Exception as exc:
            logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=M2 video_id={v_id} error={exc}")
            v_result.failed_stage = "M2"
            v_result.error_message = str(exc)
            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        # M3: Thumbnail Downloader
        logger.info(f"[ORCHESTRATOR] STAGE START stage=M3 video_id={v_id}")
        try:
            thumb_data: ThumbnailData = process_thumbnail(metadata)
            if not thumb_data or not thumb_data.thumbnail_path:
                logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=M3 video_id={v_id} error=Downloaded thumbnail missing")
                v_result.failed_stage = "M3"
                v_result.error_message = "Downloaded thumbnail missing"
                logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
                summary.results.append(v_result)
                summary.failed_creators += 1
                continue
            v_result.m3_status = True
            logger.info(f"[ORCHESTRATOR] STAGE SUCCESS stage=M3 video_id={v_id}")
        except Exception as exc:
            logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=M3 video_id={v_id} error={exc}")
            v_result.failed_stage = "M3"
            v_result.error_message = str(exc)
            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        # Qwen Multimodal AI Stage
        logger.info(f"[ORCHESTRATOR] STAGE START stage=Qwen video_id={v_id}")
        try:
            prompt_pkg: GeminiPromptPackage = process_qwen_prompt(
                thumb_data,
                force_refresh=force_refresh,
                package_dir=package_dir,
            )
            if prompt_pkg.status == "error" or not prompt_pkg.gemini_prompt:
                logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=Qwen video_id={v_id} error={prompt_pkg.error_message}")
                v_result.failed_stage = "Qwen"
                v_result.error_message = prompt_pkg.error_message or "Prompt generation failed"
                logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
                summary.results.append(v_result)
                summary.failed_creators += 1
                continue

            v_result.qwen_status = True
            v_result.prompt_package = prompt_pkg
            v_result.prompt_package_path = str(prompt_pkg_path)
            logger.info(f"[ORCHESTRATOR] STAGE SUCCESS stage=Qwen video_id={v_id}")

        except Exception as exc:
            logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=Qwen video_id={v_id} error={exc}")
            v_result.failed_stage = "Qwen"
            v_result.error_message = str(exc)
            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        # Phase 2: Real Source Asset Extraction Stage
        logger.info(f"[ORCHESTRATOR] STAGE START stage=P2 video_id={v_id}")
        try:
            manifest: AssetManifest = process_asset_extraction(
                thumb_data,
                prompt_pkg.blueprint,
                force_refresh=force_refresh,
                assets_dir=assets_dir,
            )
            v_result.asset_extraction_status = True
            v_result.asset_manifest = manifest
            v_result.asset_manifest_path = str(assets_dir / v_id / "manifest.json")
            logger.info(f"[ORCHESTRATOR] STAGE SUCCESS stage=P2 video_id={v_id}")
        except Exception as exc:
            logger.warning(f"[ORCHESTRATOR] STAGE WARNING stage=P2 video_id={v_id} error={exc}")
            v_result.asset_extraction_status = False

        # Phase 5: P5 Creative Recreation Engine & Factual Compliance Audit Stage
        logger.info(f"[ORCHESTRATOR] STAGE START stage=P5_RECREATION (active_engine={ACTIVE_GENERATION_ENGINE}) video_id={v_id}")
        try:
            controller_res: ControllerExecutionResult = run_controlled_generation(
                video_id=v_id,
                source_thumbnail_path=thumb_data.thumbnail_path,
                prompt_package_path=v_result.prompt_package_path,
                asset_manifest=v_result.asset_manifest,
                assets_dir=assets_dir,
                generated_dir=generated_dir,
                qa_dir=qa_dir,
                browser_profile_dir=browser_profile_dir,
                debug_dir=debug_dir,
                max_attempts=max_attempts,
                force_refresh=force_refresh,
                dry_run=dry_run,
                headless=headless,
                minimize_window=minimize_window,
                max_retries=max_retries,
                video_title=vid_title,
                creator_name=vid_creator,
            )

            v_result.controller_result = controller_res
            v_result.generated_thumbnail_path = controller_res.final_image_path
            v_result.before_after_path = controller_res.before_after_image_path
            v_result.youtube_mockup_path = controller_res.youtube_mockup_image_path

            if controller_res.final_status in ("ACCEPT", "ACCEPT_REVIEW") and controller_res.final_image_path:
                v_result.gemini_status = True
                logger.info(f"[ORCHESTRATOR] STAGE SUCCESS stage=P5_RECREATION video_id={v_id}")
            else:
                if controller_res.creator_status == "PUBLIC_FIGURE_GATE_EXCLUDED":
                    failed_stage_name = "EntityGate"
                    v_result.creator_status = "PUBLIC_FIGURE_GATE_EXCLUDED"
                    v_result.failure_category = "PUBLIC_FIGURE_GATE_EXCLUDED"
                elif controller_res.creator_status == "REVIEW_REQUIRED":
                    failed_stage_name = "EntityGate"
                    v_result.creator_status = "REVIEW_REQUIRED"
                    v_result.failure_category = "REVIEW_REQUIRED"
                    v_result.is_human_review = True
                else:
                    is_factual_qa_failure = (
                        "Factual Compliance" in str(controller_res.summary_reason)
                        or "FACTUAL" in str(controller_res.summary_reason)
                    )
                    failed_stage_name = "P5_FACTUAL_QA" if is_factual_qa_failure else "P5_RECREATION"
                    v_result.creator_status = controller_res.creator_status or "SKIPPED_PROVIDER_FAILURE"
                    err_reason = str(controller_res.summary_reason)
                    if is_factual_qa_failure:
                        v_result.failure_category = "FACTUAL_COMPLIANCE_FAILURE"
                    elif "GENERATION_REFUSED" in err_reason or "refusal" in err_reason.lower() or "policy" in err_reason.lower():
                        v_result.failure_category = "GENERATION_REFUSED"
                    else:
                        v_result.failure_category = "THUMBNAIL_GENERATION_FAILED"
                logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage={failed_stage_name} video_id={v_id} error={controller_res.summary_reason}")
                v_result.failed_stage = failed_stage_name
                v_result.error_message = f"Controlled generation failed ({controller_res.summary_reason})"
                logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
                summary.results.append(v_result)
                summary.failed_creators += 1
                continue

        except Exception as exc:
            logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=P5_RECREATION video_id={v_id} error={exc}")
            v_result.failed_stage = "P5_RECREATION"
            v_result.error_message = str(exc)
            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        if is_canary:
            logger.info(
                f"[ORCHESTRATOR][CANARY_MODE][{v_id}] Generation complete; skipping N.8 (personalization) "
                "and N.9 (draft creation) under GENERATION_ONLY_CANARY."
            )
            if v_result.is_success:
                summary.successful_creators += 1
                if ui:
                    ui.on_creator_completed(v_id, success=True)
            else:
                summary.failed_creators += 1
                if ui:
                    ui.on_creator_completed(v_id, success=False, error_msg=v_result.error_message)
            summary.results.append(v_result)
            continue

        # Stage N.8: Outreach Personalization Stage
        logger.info(f"[ORCHESTRATOR] STAGE START stage=N.8 video_id={v_id}")
        try:
            msg_input = PersonalizedMessageInput(
                video_id=v_id,
                email=creator.email,
                video_url=creator.video_url,
                video_metadata=metadata,
                prompt_package=prompt_pkg,
                redesign_blueprint=prompt_pkg.blueprint if prompt_pkg else None,
                story_understanding=prompt_pkg.story if prompt_pkg else None,
                source_analysis=prompt_pkg.blueprint.source if (prompt_pkg and prompt_pkg.blueprint) else None,
                creative_brief=prompt_pkg.effective_creative_brief if prompt_pkg else None,
                controller_result=controller_res,
            )
            msg_res: PersonalizedMessageResult = generate_personalized_message(
                msg_input,
                force_fallback=force_fallback_personalization,
            )

            # Validate N.8 contract and recipient isolation
            if msg_res.video_id != v_id:
                raise ValueError(f"PersonalizedMessageResult video_id '{msg_res.video_id}' mismatch with '{v_id}'")
            if msg_res.email != creator.email:
                raise ValueError(f"PersonalizedMessageResult email '{msg_res.email}' mismatch with '{creator.email}'")
            if not msg_res.message_body or not msg_res.message_body.strip():
                raise ValueError("PersonalizedMessageResult message_body is empty")

            save_personalized_message(msg_res, output_dir=qa_dir / v_id)
            v_result.personalized_message_result = msg_res
            v_result.n8_status = True
            logger.info(f"[ORCHESTRATOR] STAGE SUCCESS stage=N.8 video_id={v_id}")
        except Exception as exc:
            logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=N.8 video_id={v_id} error={exc}")
            v_result.failed_stage = "N.8"
            v_result.error_message = str(exc)
            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        # Stage N.9: Draft Creation Stage
        if skip_drafts:
            v_result.n9_status = True
            logger.info(f"[ORCHESTRATOR] STAGE SKIPPED stage=N.9 video_id={v_id} reason=skip_drafts")
        else:
            eff_email_provider = (
                os.getenv("TAI_EMAIL_PROVIDER")
                or os.getenv("EMAIL_PROVIDER")
                or EMAIL_PROVIDER
                or "gmail"
            ).lower().strip()
            logger.info(f"[ORCHESTRATOR] STAGE START stage=N.9 video_id={v_id} provider={eff_email_provider}")
            try:
                if eff_email_provider == "titan":
                    draft_res: EmailDraftResult = create_titan_draft(
                        input_data=msg_res,
                        mock_draft_id=mock_draft_id,
                        qa_dir=qa_dir,
                    )
                else:
                    draft_res: EmailDraftResult = create_gmail_draft(
                        input_data=msg_res,
                        mock_draft_id=mock_draft_id,
                        qa_dir=qa_dir,
                    )

                # Validate N.9 contract and recipient isolation
                if draft_res.video_id != v_id:
                    raise ValueError(f"EmailDraftResult video_id '{draft_res.video_id}' mismatch with '{v_id}'")
                if draft_res.recipient_email != creator.email:
                    raise ValueError(f"EmailDraftResult recipient_email '{draft_res.recipient_email}' mismatch with '{creator.email}'")

                save_email_draft_result(draft_res, output_dir=qa_dir / v_id)
                v_result.email_draft_result = draft_res

                if draft_res.status in ("SUCCESS", "PARTIAL") and draft_res.draft_id:
                    v_result.n9_status = True
                    summary.total_drafts_created += 1
                    logger.info(f"[ORCHESTRATOR] STAGE SUCCESS stage=N.9 video_id={v_id}")
                    logger.info(f"[ORCHESTRATOR] DRAFT CREATED draft_id={draft_res.draft_id} recipient={creator.email} video_id={v_id}")

                    if not effective_preserve_csv:
                        logger.info(
                            f"[CSV_LIFECYCLE] Titan draft confirmed\n"
                            f"video_id={v_id}\n"
                            f"draft_id={draft_res.draft_id}\n"
                            f"Removing creator from creators.csv..."
                        )
                        try:
                            removed = remove_creator_by_video_id(csv_path, v_id)
                            if removed:
                                logger.info(
                                    f"[CSV_LIFECYCLE] Successfully removed creator from creators.csv\n"
                                    f"video_id={v_id}\n"
                                    f"draft_id={draft_res.draft_id}"
                                )
                                cleanup_creator_artifacts(v_id)
                            else:
                                logger.error(
                                    f"[CSV_LIFECYCLE][ERROR] Failed to remove creator from creators.csv\n"
                                    f"video_id={v_id}\n"
                                    f"draft_id={draft_res.draft_id}\n"
                                    f"error=CSV removal returned False"
                                )
                        except Exception as csv_exc:
                            logger.error(
                                f"[CSV_LIFECYCLE][ERROR] Failed to remove creator from creators.csv\n"
                                f"video_id={v_id}\n"
                                f"draft_id={draft_res.draft_id}\n"
                                f"error={csv_exc}"
                            )
                    else:
                        logger.info(f"[CSV_LIFECYCLE] Preserving creator in creators.csv (effective_preserve_csv=True) video_id={v_id}")
                else:
                    v_result.n9_status = False
                    v_result.failed_stage = "N.9"
                    v_result.error_message = draft_res.error_message or "Email draft creation failed"
                    logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=N.9 video_id={v_id} error={v_result.error_message}")
            except Exception as exc:
                logger.error(f"[ORCHESTRATOR] STAGE FAILURE stage=N.9 video_id={v_id} error={exc}")
                v_result.n9_status = False
                v_result.failed_stage = "N.9"
                v_result.error_message = str(exc)

        if v_result.is_success:
            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=SUCCESS")
            summary.successful_creators += 1
            if v_result.email_draft_result and v_result.email_draft_result.draft_id:
                summary.total_drafts_created += 1
            if ui:
                ui.on_creator_completed(v_id, success=True)

            # CSV Removal for confirmed SUCCESS
            if not effective_preserve_csv:
                logger.info(
                    f"[CSV_LIFECYCLE] Creator transaction SUCCESS video_id={v_id}\n"
                    f"Removing creator from creators.csv..."
                )
                try:
                    removed = remove_creator_by_video_id(csv_path, v_id)
                    if removed:
                        logger.info(f"[CSV_LIFECYCLE] Successfully removed SUCCESS creator from creators.csv video_id={v_id}")
                        cleanup_creator_artifacts(v_id)
                    else:
                        logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove SUCCESS creator from creators.csv video_id={v_id}")
                except Exception as csv_exc:
                    logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove SUCCESS creator from creators.csv video_id={v_id}: {csv_exc}")
            else:
                logger.info(f"[CSV_LIFECYCLE] Preserving SUCCESS creator in creators.csv (effective_preserve_csv=True) video_id={v_id}")
        else:
            logger.info(f"[ORCHESTRATOR] PIPELINE COMPLETE video_id={v_id} status=FAILED")
            summary.failed_creators += 1
            if ui:
                ui.on_creator_completed(v_id, success=False, error_msg=v_result.error_message)

            # CSV Removal for confirmed FINAL_FAILURE
            if not effective_preserve_csv:
                logger.info(
                    f"[CSV_LIFECYCLE] Creator transaction FINAL_FAILURE video_id={v_id} stage={v_result.failed_stage}\n"
                    f"Removing creator from creators.csv..."
                )
                try:
                    removed = remove_creator_by_video_id(csv_path, v_id)
                    if removed:
                        logger.info(f"[CSV_LIFECYCLE] Successfully removed FINAL_FAILURE creator from creators.csv video_id={v_id}")
                    else:
                        logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove FINAL_FAILURE creator from creators.csv video_id={v_id}")
                except Exception as csv_exc:
                    logger.error(f"[CSV_LIFECYCLE][ERROR] Failed to remove FINAL_FAILURE creator from creators.csv video_id={v_id}: {csv_exc}")
            else:
                logger.info(f"[CSV_LIFECYCLE] Preserving FINAL_FAILURE creator in creators.csv (effective_preserve_csv=True) video_id={v_id}")

        summary.results.append(v_result)

    summary.duration_seconds = round(time.perf_counter() - t_start, 4)

    try:
        remaining_pending = load_all_creators(csv_path)
        if len(remaining_pending) == 0:
            logger.info("[PENDING_CSV] remaining=0 status=COMPLETE")
        else:
            logger.info(f"[PENDING_CSV] remaining={len(remaining_pending)} status=IN_PROGRESS")
    except Exception:
        pass

    if ui:
        ui.stop()

    return summary


def process_single_creator(
    creator: Creator,
    dry_run: bool = False,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Optional[Path] = None,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    skip_drafts: bool = False,
    force_fallback_personalization: bool = False,
    token_path: Optional[Union[Path, str]] = None,
    mock_draft_id: Optional[str] = None,
    execution_mode: Optional[str] = None,
) -> VideoResult:
    """
    Execute downstream processing (M2 -> M3 -> Qwen -> Gemini -> N.8 -> N.9) for a single Creator.
    """
    scope_cm, is_canary, eff_mode = _resolve_canary_execution(execution_mode)
    with scope_cm:
        return _process_single_creator_impl(
            creator=creator,
            dry_run=dry_run,
            force_refresh=force_refresh,
            package_dir=package_dir,
            assets_dir=assets_dir,
            generated_dir=generated_dir,
            qa_dir=qa_dir,
            browser_profile_dir=browser_profile_dir,
            debug_dir=debug_dir,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
            max_attempts=max_attempts,
            skip_drafts=skip_drafts,
            force_fallback_personalization=force_fallback_personalization,
            token_path=token_path,
            mock_draft_id=mock_draft_id,
            is_canary=is_canary,
            effective_mode=eff_mode,
        )


def _process_single_creator_impl(
    creator: Creator,
    dry_run: bool = False,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Optional[Path] = None,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    skip_drafts: bool = False,
    force_fallback_personalization: bool = False,
    token_path: Optional[Union[Path, str]] = None,
    mock_draft_id: Optional[str] = None,
    is_canary: bool = False,
    effective_mode: Optional[str] = None,
) -> VideoResult:
    if is_canary:
        skip_drafts = True
        max_retries = 0
        max_attempts = 1

    try:
        v_id = extract_video_id(creator.video_url)
    except Exception as exc:
        return VideoResult(
            video_id="unknown",
            creator_email=creator.email,
            video_url=creator.video_url,
            failed_stage="M1",
            error_message=f"Invalid URL: {exc}",
            skip_drafts=skip_drafts,
            generation_only=is_canary,
            execution_mode=effective_mode,
        )

    v_result = VideoResult(
        video_id=v_id,
        creator_email=creator.email,
        video_url=creator.video_url,
        skip_drafts=skip_drafts,
        generation_only=is_canary,
        execution_mode=effective_mode,
    )

    output_image_path = generated_dir / f"{v_id}.png"
    prompt_pkg_path = package_dir / f"{v_id}.json"
    ba_path = qa_dir / v_id / f"{v_id}_before_after.png"
    yt_path = qa_dir / v_id / f"{v_id}_youtube_mockup.png"

    logger.info(f"[ORCHESTRATOR] SINGLE PROCESS START video_id={v_id} recipient={creator.email}")

    from modules.gemini_submission_ledger import authorize_gemini_submission
    auth_res = authorize_gemini_submission(video_id=v_id, qa_dir=qa_dir / v_id, allow_artifact_recovery=True)
    if auth_res.is_policy_blocked:
        logger.warning(f"[ORCHESTRATOR][POLICY_INTERLOCK][{v_id}] {auth_res.reason}")
        v_result.failed_stage = "PolicyRefusalInterlock"
        v_result.creator_status = "POLICY_BLOCKED_PUBLIC_FIGURE"
        v_result.failure_category = "POLICY_BLOCKED_PUBLIC_FIGURE"
        v_result.error_message = auth_res.reason
        return v_result

    if dry_run:
        v_result.m2_status = True
        v_result.m3_status = True
        v_result.qwen_status = True
        v_result.asset_extraction_status = True
        v_result.gemini_status = True
        v_result.n8_status = False if is_canary else True
        v_result.n9_status = False if is_canary else True
        v_result.prompt_package_path = str(prompt_pkg_path)
        v_result.generated_thumbnail_path = str(output_image_path)
        v_result.before_after_path = str(ba_path)
        v_result.youtube_mockup_path = str(yt_path)

        if not is_canary:
            mock_msg_res = PersonalizedMessageResult(
                video_id=v_id,
                email=creator.email,
                uploader="Dry Run Creator",
                video_title="Dry Run Title",
                status="SUCCESS",
                subject_line="Quick thumbnail idea for Dry Run Title",
                message_body="Dry run message body\n\nBest,\nAfsar\nAI Thumbnail Studio",
                personalization_signals_used=["creator_name", "video_title"],
                generated_thumbnail_image_path=str(output_image_path),
                before_after_image_path=str(ba_path),
                youtube_mockup_image_path=str(yt_path),
                created_at="2026-08-17T00:00:00Z",
            )
            v_result.personalized_message_result = mock_msg_res

        if not skip_drafts and not is_canary:
            effective_mock_id = mock_draft_id or f"dry-run-draft-{v_id}"
            v_result.email_draft_result = EmailDraftResult(
                video_id=v_id,
                recipient_email=creator.email,
                subject_line=mock_msg_res.subject_line,
                status="SUCCESS",
                draft_id=effective_mock_id,
                generated_thumbnail_attached=True,
                original_thumbnail_attached=False,
                before_after_attached=True,
                youtube_mockup_attached=True,
                created_at="2026-08-17T00:00:00Z",
            )

        logger.info(f"[ORCHESTRATOR] SINGLE PROCESS COMPLETE video_id={v_id} status=SUCCESS (DRY RUN)")
        return v_result

    # M2: YouTube Metadata
    try:
        metadata: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
        if metadata.status == "error":
            v_result.failed_stage = "M2"
            v_result.error_message = metadata.error_message or "Metadata extraction failed"
            return v_result
        v_result.m2_status = True
        v_result.channel_name = metadata.uploader or (metadata.channel_metadata.channel_name if metadata.channel_metadata else None)
    except Exception as exc:
        v_result.failed_stage = "M2"
        v_result.error_message = str(exc)
        return v_result

    # M3: Thumbnail Downloader
    try:
        thumb_data: ThumbnailData = process_thumbnail(metadata)
        if not thumb_data or not thumb_data.thumbnail_path:
            v_result.failed_stage = "M3"
            v_result.error_message = "Downloaded thumbnail missing"
            return v_result
        v_result.m3_status = True
    except Exception as exc:
        v_result.failed_stage = "M3"
        v_result.error_message = str(exc)
        return v_result

    # Qwen Stage
    try:
        prompt_pkg: GeminiPromptPackage = process_qwen_prompt(
            thumb_data,
            force_refresh=force_refresh,
            package_dir=package_dir,
        )
        if prompt_pkg.status == "error" or not prompt_pkg.gemini_prompt:
            v_result.failed_stage = "Qwen"
            v_result.error_message = prompt_pkg.error_message or "Prompt generation failed"
            return v_result

        v_result.qwen_status = True
        v_result.prompt_package = prompt_pkg
        v_result.prompt_package_path = str(prompt_pkg_path)
    except Exception as exc:
        v_result.failed_stage = "Qwen"
        v_result.error_message = str(exc)
        return v_result

    # Phase 2 Asset Extraction
    try:
        manifest: AssetManifest = process_asset_extraction(
            thumb_data,
            prompt_pkg.blueprint,
            force_refresh=force_refresh,
            assets_dir=assets_dir,
        )
        v_result.asset_extraction_status = True
        v_result.asset_manifest = manifest
        v_result.asset_manifest_path = str(assets_dir / v_id / "manifest.json")
    except Exception as exc:
        v_result.asset_extraction_status = False

    # Controlled Generation
    try:
        vid_title = getattr(metadata, "title", None) or (prompt_pkg.video_title if prompt_pkg else None) or v_id
        vid_creator = (
            getattr(creator, "name", None)
            or getattr(creator, "channel_name", None)
            or (metadata.uploader if metadata else None)
            or "Unknown"
        )

        controller_res: ControllerExecutionResult = run_controlled_generation(
            video_id=v_id,
            source_thumbnail_path=thumb_data.thumbnail_path,
            prompt_package_path=v_result.prompt_package_path,
            asset_manifest=v_result.asset_manifest,
            assets_dir=assets_dir,
            generated_dir=generated_dir,
            qa_dir=qa_dir,
            browser_profile_dir=browser_profile_dir,
            debug_dir=debug_dir,
            max_attempts=max_attempts,
            force_refresh=force_refresh,
            dry_run=dry_run,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
            video_title=vid_title,
            creator_name=vid_creator,
        )
        v_result.controller_result = controller_res
        v_result.generated_thumbnail_path = controller_res.final_image_path
        v_result.before_after_path = controller_res.before_after_image_path
        v_result.youtube_mockup_path = controller_res.youtube_mockup_image_path

        if controller_res.final_status in ("ACCEPT", "ACCEPT_REVIEW") and controller_res.final_image_path:
            v_result.gemini_status = True
        else:
            if controller_res.creator_status == "PUBLIC_FIGURE_GATE_EXCLUDED":
                v_result.failed_stage = "EntityGate"
                v_result.creator_status = "PUBLIC_FIGURE_GATE_EXCLUDED"
                v_result.failure_category = "PUBLIC_FIGURE_GATE_EXCLUDED"
            elif controller_res.creator_status == "REVIEW_REQUIRED":
                v_result.failed_stage = "EntityGate"
                v_result.creator_status = "REVIEW_REQUIRED"
                v_result.failure_category = "REVIEW_REQUIRED"
                v_result.is_human_review = True
            else:
                v_result.failed_stage = "Gemini"
                v_result.creator_status = controller_res.creator_status or "SKIPPED_PROVIDER_FAILURE"
            v_result.error_message = f"Controlled generation failed ({controller_res.summary_reason})"
            return v_result
    except Exception as exc:
        v_result.failed_stage = "Gemini"
        v_result.error_message = str(exc)
        return v_result

    if is_canary:
        logger.info(
            f"[ORCHESTRATOR][CANARY_MODE][{v_id}] Single-creator generation finished; "
            "skipping N.8/N.9 in GENERATION_ONLY_CANARY mode."
        )
        return v_result

    # N.8 Outreach Personalization
    try:
        msg_input = PersonalizedMessageInput(
            video_id=v_id,
            email=creator.email,
            video_url=creator.video_url,
            video_metadata=metadata,
            prompt_package=prompt_pkg,
            redesign_blueprint=prompt_pkg.blueprint if prompt_pkg else None,
            story_understanding=prompt_pkg.story if prompt_pkg else None,
            source_analysis=prompt_pkg.blueprint.source if (prompt_pkg and prompt_pkg.blueprint) else None,
            creative_brief=prompt_pkg.effective_creative_brief if prompt_pkg else None,
            controller_result=controller_res,
        )
        msg_res: PersonalizedMessageResult = generate_personalized_message(
            msg_input,
            force_fallback=force_fallback_personalization,
        )
        save_personalized_message(msg_res, output_dir=qa_dir / v_id)
        v_result.personalized_message_result = msg_res
        v_result.n8_status = True
    except Exception as exc:
        v_result.failed_stage = "N.8"
        v_result.error_message = str(exc)
        return v_result

    # N.9 Draft Creation
    if skip_drafts:
        v_result.n9_status = True
    else:
        eff_email_provider = (
            os.getenv("TAI_EMAIL_PROVIDER")
            or os.getenv("EMAIL_PROVIDER")
            or EMAIL_PROVIDER
            or "gmail"
        ).lower().strip()
        try:
            if eff_email_provider == "titan":
                draft_res: EmailDraftResult = create_titan_draft(
                    input_data=msg_res,
                    mock_draft_id=mock_draft_id,
                    qa_dir=qa_dir,
                )
            else:
                draft_res: EmailDraftResult = create_gmail_draft(
                    input_data=msg_res,
                    mock_draft_id=mock_draft_id,
                    qa_dir=qa_dir,
                )
            save_email_draft_result(draft_res, output_dir=qa_dir / v_id)
            v_result.email_draft_result = draft_res

            if draft_res.status in ("SUCCESS", "PARTIAL"):
                v_result.n9_status = True
            else:
                v_result.n9_status = False
                v_result.failed_stage = "N.9"
                v_result.error_message = draft_res.error_message or "Email draft creation failed"
        except Exception as exc:
            v_result.n9_status = False
            v_result.failed_stage = "N.9"
            v_result.error_message = str(exc)

    return v_result

