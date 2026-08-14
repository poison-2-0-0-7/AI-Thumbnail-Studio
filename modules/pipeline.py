"""
pipeline.py
===========

Production orchestration pipeline for AI Thumbnail Studio.
Executes M1 (CSV) -> M2 (YouTube Metadata) -> M3 (Thumbnail Downloader)
-> Qwen3-VL (Ollama Gemini Prompt) -> Gemini Web App Image Generation
sequentially across all creators in the CSV.

Does not duplicate stage logic; invokes public module APIs directly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from loguru import logger

from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_CSV_PATH,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_MAX_GENERATION_ATTEMPTS,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    GEMINI_MAX_RETRIES,
    GEMINI_MINIMIZE_WINDOW,
)
from modules.csv_reader import Creator, load_all_creators
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    validate_downloaded_image,
)
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    GeminiPromptPackage,
    ThumbnailData,
    VideoMetadata,
)
from modules.qwen_thumbnail_prompt import process_qwen_prompt
from modules.source_asset_extractor import process_asset_extraction
from modules.thumbnail_downloader import process_thumbnail
from modules.thumbnail_generation_controller import run_controlled_generation
from modules.youtube_metadata import extract_video_id, process_video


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
    failed_stage: Optional[str] = None
    error_message: Optional[str] = None
    prompt_package_path: Optional[str] = None
    prompt_package: Optional[GeminiPromptPackage] = None
    asset_manifest: Optional[AssetManifest] = None
    asset_manifest_path: Optional[str] = None
    generated_thumbnail_path: Optional[str] = None
    controller_result: Optional[ControllerExecutionResult] = None

    @property
    def is_success(self) -> bool:
        return (
            self.m1_status
            and self.m2_status
            and self.m3_status
            and self.qwen_status
            and self.gemini_status
        )


@dataclass
class PipelineSummary:
    total_creators: int = 0
    successful_creators: int = 0
    failed_creators: int = 0
    results: list[VideoResult] = field(default_factory=list)
    duration_seconds: float = 0.0


def run_pipeline(
    csv_path: Path | str = DEFAULT_CSV_PATH,
    limit: Optional[int] = None,
    video_id_filter: Optional[str] = None,
    dry_run: bool = False,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Path = DEFAULT_BROWSER_PROFILE_DIR,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
) -> PipelineSummary:
    """
    Run the sequential M1 -> M2 -> M3 -> Qwen3-VL -> Phase 2 Asset Extraction -> Phase 5 Controlled Generation & QA pipeline across creators in ``csv_path``.
    """
    t_start = time.perf_counter()
    summary = PipelineSummary()

    creators: list[Creator] = load_all_creators(csv_path)
    if not creators:
        logger.warning("No valid creators loaded from {path}", path=csv_path)
        summary.duration_seconds = round(time.perf_counter() - t_start, 4)
        return summary

    if video_id_filter:
        clean_filter = video_id_filter.strip()
        creators = [
            c for c in creators
            if extract_video_id(c.video_url) == clean_filter
        ]

    if limit is not None and limit > 0:
        creators = creators[:limit]

    summary.total_creators = len(creators)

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
            )
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        v_result = VideoResult(
            video_id=v_id,
            creator_email=creator.email,
            video_url=creator.video_url,
        )

        output_image_path = generated_dir / f"{v_id}.png"
        prompt_pkg_path = package_dir / f"{v_id}.json"

        if dry_run:
            v_result.m2_status = True
            v_result.m3_status = True
            v_result.qwen_status = True
            v_result.asset_extraction_status = True
            v_result.gemini_status = True
            v_result.prompt_package_path = str(prompt_pkg_path)
            v_result.generated_thumbnail_path = str(output_image_path)
            summary.results.append(v_result)
            summary.successful_creators += 1
            continue

        # M2: YouTube Metadata & Transcript
        try:
            metadata: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
            if metadata.status == "error":
                v_result.failed_stage = "M2"
                v_result.error_message = metadata.error_message or "Metadata extraction failed"
                summary.results.append(v_result)
                summary.failed_creators += 1
                continue
            v_result.m2_status = True
        except Exception as exc:
            v_result.failed_stage = "M2"
            v_result.error_message = str(exc)
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        # M3: Thumbnail Downloader
        try:
            thumb_data: ThumbnailData = process_thumbnail(metadata)
            v_result.m3_status = True
        except Exception as exc:
            v_result.failed_stage = "M3"
            v_result.error_message = str(exc)
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        # Qwen Multimodal AI Stage
        try:
            prompt_pkg: GeminiPromptPackage = process_qwen_prompt(
                thumb_data,
                force_refresh=force_refresh,
                package_dir=package_dir,
            )
            if prompt_pkg.status == "error" or not prompt_pkg.gemini_prompt:
                v_result.failed_stage = "Qwen"
                v_result.error_message = prompt_pkg.error_message or "Prompt generation failed"
                summary.results.append(v_result)
                summary.failed_creators += 1
                continue

            v_result.qwen_status = True
            v_result.prompt_package = prompt_pkg
            v_result.prompt_package_path = str(prompt_pkg_path)

        except Exception as exc:
            v_result.failed_stage = "Qwen"
            v_result.error_message = str(exc)
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

        # Phase 2: Real Source Asset Extraction Stage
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
            logger.warning("[video_id={vid}] Asset extraction error (non-fatal): {exc}", vid=v_id, exc=exc)
            v_result.asset_extraction_status = False

        # Phase 5: Intelligent QA-Driven Controlled Generation Stage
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
            )

            v_result.controller_result = controller_res
            v_result.generated_thumbnail_path = controller_res.final_image_path

            if controller_res.final_status in ("ACCEPT", "ACCEPT_REVIEW"):
                v_result.gemini_status = True
                summary.results.append(v_result)
                summary.successful_creators += 1
            else:
                v_result.failed_stage = "Gemini"
                v_result.error_message = f"Controlled generation failed ({controller_res.summary_reason})"
                summary.results.append(v_result)
                summary.failed_creators += 1

        except Exception as exc:
            logger.exception(
                "CONTROLLED GENERATION FAILED\n"
                "video_id={vid}\n"
                "error_type={err_type}\n"
                "error_message={msg}",
                vid=v_id,
                err_type=type(exc).__name__,
                msg=str(exc),
            )
            v_result.failed_stage = "Gemini"
            v_result.error_message = str(exc)
            summary.results.append(v_result)
            summary.failed_creators += 1
            continue

    summary.duration_seconds = round(time.perf_counter() - t_start, 4)
    return summary
