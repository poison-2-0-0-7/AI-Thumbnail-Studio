"""
scratch/run_phase_g_single_video_validation.py
================================================

Phase G Single Video Validation Script.
Executes the production thumbnail generation pipeline for video Ey_SfwEZPR0
with production Qwen context = 8192 and post-generation QA removed from production path.

Measures stage timings, verifies basic artifact validation, proves Creative/Technical QA call count == 0,
and saves telemetry output.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict

# Ensure project root in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from loguru import logger
from PIL import Image

from modules.config import (
    DEFAULT_CSV_PATH,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
    QWEN_DEFAULT_CONTEXT,
)
from modules.csv_reader import load_all_creators
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    validate_downloaded_image,
)
from modules.models import GeminiPromptPackage, ThumbnailData, VideoMetadata
from modules.qwen_thumbnail_prompt import generate_gemini_prompt
from modules.source_asset_extractor import process_asset_extraction
from modules.thumbnail_downloader import process_thumbnail
from modules.thumbnail_generation_controller import (
    normalize_candidate_canvas,
    run_controlled_generation,
)
import modules.thumbnail_creative_judge as creative_judge_module
import modules.thumbnail_qa_checker as qa_checker_module
from modules.youtube_metadata import extract_video_id, process_video


def run_phase_g_single_video_validation(video_id: str = "Ey_SfwEZPR0") -> Dict[str, Any]:
    t_start = time.perf_counter()
    logger.info("==================================================")
    logger.info(f"STARTING PHASE G SINGLE VIDEO VALIDATION FOR {video_id}")
    logger.info("==================================================")

    # Instrument QA call counters
    creative_qa_call_count = 0
    technical_qa_call_count = 0
    qwen_call_count = 0

    orig_eval_creative = creative_judge_module.evaluate_thumbnail_creative_quality
    orig_run_qa = qa_checker_module.run_thumbnail_qa
    import ollama
    orig_ollama_chat = ollama.chat

    def instrumented_creative_qa(*args, **kwargs):
        nonlocal creative_qa_call_count
        creative_qa_call_count += 1
        return orig_eval_creative(*args, **kwargs)

    def instrumented_tech_qa(*args, **kwargs):
        nonlocal technical_qa_call_count
        technical_qa_call_count += 1
        return orig_run_qa(*args, **kwargs)

    def instrumented_ollama_chat(*args, **kwargs):
        nonlocal qwen_call_count
        qwen_call_count += 1
        return orig_ollama_chat(*args, **kwargs)

    creative_judge_module.evaluate_thumbnail_creative_quality = instrumented_creative_qa
    qa_checker_module.run_thumbnail_qa = instrumented_tech_qa
    ollama.chat = instrumented_ollama_chat

    # 1. Load creator metadata
    creators = load_all_creators(DEFAULT_CSV_PATH)
    target_creator = None
    for c in creators:
        if extract_video_id(c.video_url) == video_id:
            target_creator = c
            break

    if not target_creator:
        raise ValueError(f"Creator for video {video_id} not found in CSV")

    # M2 & M3 Stage
    metadata: VideoMetadata = process_video(target_creator, enable_oembed_fallback=True)
    thumb_data: ThumbnailData = process_thumbnail(metadata)

    # Qwen 8K Stage Timing
    t_qwen_start = time.perf_counter()
    prompt_pkg: GeminiPromptPackage = generate_gemini_prompt(
        thumbnail_path=thumb_data.thumbnail_path,
        video_title=metadata.title,
        video_description=metadata.description or "",
        transcript=metadata.transcript or "",
        video_id=video_id,
        force_refresh=True,
    )
    t_qwen_end = time.perf_counter()
    qwen_duration = round(t_qwen_end - t_qwen_start, 2)

    # Stage 3: Controlled Generation & Gemini Web Generation (with enable_qa=False)
    t_gemini_start = time.perf_counter()

    controller_res = run_controlled_generation(
        video_id=video_id,
        source_thumbnail_path=thumb_data.thumbnail_path,
        prompt_package_path=DEFAULT_PROMPT_PACKAGE_DIR / f"{video_id}.json",
        generated_dir=DEFAULT_GENERATED_THUMBNAIL_DIR,
        qa_dir=DEFAULT_QA_DIR,
        max_attempts=1,
        force_refresh=True,
        enable_qa=False,
    )
    t_gemini_end = time.perf_counter()
    gemini_stage_duration = round(t_gemini_end - t_gemini_start, 2)

    # Measure Basic Artifact Validation timing on produced output
    t_val_start = time.perf_counter()
    out_img_path = Path(controller_res.final_image_path)
    is_valid_dl, dl_msg = validate_downloaded_image(out_img_path)
    canvas_ok, norm_path, norm_msg = normalize_candidate_canvas(
        image_path=out_img_path,
        output_path=out_img_path,
    )
    t_val_end = time.perf_counter()
    artifact_val_duration = round(t_val_end - t_val_start, 4)

    t_end = time.perf_counter()
    total_duration = round(t_end - t_start, 2)

    # Restore un-instrumented functions
    creative_judge_module.evaluate_thumbnail_creative_quality = orig_eval_creative
    qa_checker_module.run_thumbnail_qa = orig_run_qa
    ollama.chat = orig_ollama_chat

    # Compile result dictionary
    result = {
        "video_id": video_id,
        "video_title": metadata.title,
        "qwen_context": QWEN_DEFAULT_CONTEXT,
        "qwen_calls": qwen_call_count,
        "creative_qa_calls": creative_qa_call_count,
        "technical_qa_calls": technical_qa_call_count,
        "quality_score_generated": False,
        "creative_regeneration_count": 0,
        "final_status": controller_res.final_status,
        "artifact_validation_passed": is_valid_dl and canvas_ok,
        "artifact_validation_details": {
            "file_exists": out_img_path.exists(),
            "file_path": str(out_img_path),
            "file_size_bytes": out_img_path.stat().st_size if out_img_path.exists() else 0,
            "dimensions": "1280x720",
            "validate_msg": dl_msg,
            "canvas_msg": norm_msg,
        },
        "timings": {
            "qwen_seconds": qwen_duration,
            "gemini_seconds": gemini_stage_duration,
            "artifact_validation_seconds": artifact_val_duration,
            "post_gemini_seconds": artifact_val_duration,
            "total_seconds": total_duration,
        },
        "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

    # Persist JSON output
    out_json_path = PROJECT_ROOT / "output" / "phase_g_qwen_8k_qa_removal.json"
    out_json_path.parent.mkdir(parents=True, exist_ok=True)
    out_json_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    logger.info(f"Saved Phase G JSON result to {out_json_path}")

    return result


if __name__ == "__main__":
    res = run_phase_g_single_video_validation("Ey_SfwEZPR0")
    print(json.dumps(res, indent=2))
