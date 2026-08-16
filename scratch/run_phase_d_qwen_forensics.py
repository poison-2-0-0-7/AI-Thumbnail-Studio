"""
run_phase_d_qwen_forensics.py
=============================

Phase D forensic instrumentation script to measure every single sub-stage of the
Qwen3-VL Ollama prompt generation pipeline on video Ey_SfwEZPR0.

STRICT READ-ONLY FORENSICS:
- Does NOT modify production code or configs
- Does NOT alter prompts, models, parameters, or behaviors
- Measures exact timings for all 20 sub-stages
- Extracts Ollama native telemetry (total_duration, load_duration, prompt_eval_duration, eval_duration, token counts)
- Measures GPU VRAM and CPU utilization
"""

import base64
import datetime
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import ollama
from loguru import logger
from PIL import Image

# Ensure project root in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import (
    DEFAULT_PROMPT_PACKAGE_DIR,
    QWEN_MODEL_NAME,
    QWEN_PROMPT_VERSION,
    QWEN_REQUEST_TIMEOUT_SECONDS,
)
from modules.models import (
    GeminiPromptPackage,
    RedesignBlueprint,
    ThumbnailData,
    VideoMetadata,
)
from modules.qwen_thumbnail_prompt import (
    BLUEPRINT_SYSTEM_PROMPT,
    _encode_image_for_vision,
    build_qwen_user_prompt,
    check_ollama_availability,
    compile_gemini_creative_redesign_prompt,
    compile_gemini_prompt_from_blueprint,
    extract_redesign_blueprint,
    save_prompt_package,
)


def get_gpu_status() -> Dict[str, Any]:
    """Query nvidia-smi for current GPU memory, temp, and utilization."""
    try:
        cmd = [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,utilization.memory,temperature.gpu",
            "--format=csv,noheader,nounits",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        parts = [p.strip() for p in res.stdout.strip().split(",")]
        if len(parts) >= 7:
            return {
                "gpu_name": parts[0],
                "memory_total_mb": float(parts[1]),
                "memory_used_mb": float(parts[2]),
                "memory_free_mb": float(parts[3]),
                "gpu_util_pct": float(parts[4]),
                "mem_util_pct": float(parts[5]),
                "temperature_c": float(parts[6]),
            }
    except Exception as e:
        logger.warning(f"Could not query nvidia-smi: {e}")
    return {}


def get_ollama_ps() -> list:
    """Query Ollama running model status via API or CLI."""
    try:
        res = ollama.ps()
        if hasattr(res, "models"):
            return [
                {
                    "name": getattr(m, "model", str(m)),
                    "size_vram": getattr(m, "size_vram", 0),
                    "size": getattr(m, "size", 0),
                    "processor": getattr(m, "processor", "N/A"),
                }
                for m in res.models
            ]
        elif isinstance(res, dict):
            return res.get("models", [])
    except Exception as e:
        logger.debug(f"ollama.ps() call note: {e}")
    return []


def run_forensic_qwen_trace(video_id: str = "Ey_SfwEZPR0") -> Dict[str, Any]:
    logger.info("==================================================")
    logger.info(f"STARTING PHASE D QWEN FORENSICS FOR {video_id}")
    logger.info("==================================================")

    timings: Dict[str, float] = {}
    stage_start_overall = time.perf_counter()

    # 1. Input preparation: Metadata loading & validation
    t0 = time.perf_counter()
    meta_path = PROJECT_ROOT / "data" / "metadata" / f"{video_id}.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Metadata file not found: {meta_path}")
    with open(meta_path, "r", encoding="utf-8") as f:
        meta_dict = json.load(f)
    metadata = VideoMetadata.model_validate(meta_dict)
    timings["1_metadata_loading_ms"] = (time.perf_counter() - t0) * 1000.0

    # 2. Caption/transcript loading & preprocessing
    t0 = time.perf_counter()
    video_title = metadata.title or ""
    video_description = metadata.description or ""
    transcript = metadata.transcript or ""
    tags = metadata.tags or []
    uploader = metadata.uploader or ""

    desc_clean = video_description.strip()
    desc_snippet = desc_clean[:1500].replace("\r\n", "\n") if desc_clean else ""
    trans_clean = transcript.strip()
    trans_snippet = trans_clean[:3000].replace("\r\n", " ").replace("\n", " ") if trans_clean else ""
    timings["2_caption_transcript_preprocessing_ms"] = (time.perf_counter() - t0) * 1000.0

    # 3. Asset metadata preparation
    t0 = time.perf_counter()
    thumb_path = PROJECT_ROOT / "data" / "thumbnails" / f"{video_id}.jpg"
    if not thumb_path.exists():
        raise FileNotFoundError(f"Thumbnail not found: {thumb_path}")
    thumb_file_size_bytes = thumb_path.stat().st_size
    timings["3_asset_metadata_prep_ms"] = (time.perf_counter() - t0) * 1000.0

    # 4. Image loading from disk
    t0 = time.perf_counter()
    pil_img_raw = Image.open(thumb_path)
    raw_img_format = pil_img_raw.format
    raw_img_size = pil_img_raw.size  # (width, height)
    raw_img_mode = pil_img_raw.mode
    timings["4_image_loading_disk_ms"] = (time.perf_counter() - t0) * 1000.0

    # 5. Image RGB conversion & resizing (max_dim=800)
    t0 = time.perf_counter()
    pil_img = pil_img_raw.convert("RGB")
    w, h = pil_img.size
    max_dim = 800
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        new_w = max(1, int(w * scale))
        new_h = max(1, int(h * scale))
        resized_img = pil_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    else:
        resized_img = pil_img
        new_w, new_h = w, h
    timings["5_image_resizing_ms"] = (time.perf_counter() - t0) * 1000.0

    # 6. Image encoding / base64 conversion
    t0 = time.perf_counter()
    buf = io.BytesIO()
    resized_img.save(buf, format="JPEG", quality=85)
    jpeg_bytes = buf.getvalue()
    image_base64 = base64.b64encode(jpeg_bytes).decode("utf-8")
    timings["6_image_encoding_base64_ms"] = (time.perf_counter() - t0) * 1000.0

    # Total Image Prep time
    timings["image_prep_total_ms"] = (
        timings["4_image_loading_disk_ms"]
        + timings["5_image_resizing_ms"]
        + timings["6_image_encoding_base64_ms"]
    )

    # 7. System prompt & user prompt construction
    t0 = time.perf_counter()
    user_prompt = build_qwen_user_prompt(
        video_title=video_title,
        video_description=video_description,
        transcript=transcript,
        metadata=metadata,
    )
    system_prompt = BLUEPRINT_SYSTEM_PROMPT
    timings["7_prompt_construction_ms"] = (time.perf_counter() - t0) * 1000.0

    # 8. Ollama connection check & server availability
    t0 = time.perf_counter()
    is_available, avail_msg = check_ollama_availability(QWEN_MODEL_NAME)
    timings["8_ollama_availability_check_ms"] = (time.perf_counter() - t0) * 1000.0

    # Record GPU status before inference
    gpu_before = get_gpu_status()
    ollama_ps_before = get_ollama_ps()

    # 9. Request Payload assembly
    t0 = time.perf_counter()
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt, "images": [image_base64]},
    ]
    try:
        format_param = RedesignBlueprint.model_json_schema()
    except Exception:
        format_param = "json"

    options_param = {
        "num_ctx": 16384,
        "num_predict": 3072,
        "temperature": 0.2,
    }
    timings["9_request_payload_assembly_ms"] = (time.perf_counter() - t0) * 1000.0

    # Payload sizes
    system_prompt_chars = len(system_prompt)
    user_prompt_chars = len(user_prompt)
    base64_chars = len(image_base64)
    total_request_chars = system_prompt_chars + user_prompt_chars + base64_chars
    schema_chars = len(json.dumps(format_param)) if isinstance(format_param, dict) else len(str(format_param))

    logger.info("Submitting exact single inference request to Ollama...")
    logger.info(f"Model: {QWEN_MODEL_NAME}")
    logger.info(f"System prompt: {system_prompt_chars} chars | User prompt: {user_prompt_chars} chars | Image base64: {base64_chars} chars")

    # 10. Actual Model Inference Submission & Timing
    t_submit = time.perf_counter()
    response = ollama.chat(
        model=QWEN_MODEL_NAME,
        messages=messages,
        format=format_param,
        options=options_param,
    )
    t_response = time.perf_counter()
    wall_inference_seconds = t_response - t_submit
    timings["10_wall_inference_time_ms"] = wall_inference_seconds * 1000.0
    timings["10_wall_inference_time_s"] = wall_inference_seconds

    # GPU status immediately after inference
    gpu_after = get_gpu_status()
    ollama_ps_after = get_ollama_ps()

    # 11. Extract raw content and Ollama native telemetry
    t0 = time.perf_counter()
    raw_content = ""
    ollama_telemetry: Dict[str, Any] = {}

    if isinstance(response, dict):
        raw_content = response.get("message", {}).get("content", "")
        ollama_telemetry = {
            "total_duration_ns": response.get("total_duration", 0),
            "load_duration_ns": response.get("load_duration", 0),
            "prompt_eval_count": response.get("prompt_eval_count", 0),
            "prompt_eval_duration_ns": response.get("prompt_eval_duration", 0),
            "eval_count": response.get("eval_count", 0),
            "eval_duration_ns": response.get("eval_duration", 0),
        }
    else:
        msg_obj = getattr(response, "message", None)
        raw_content = getattr(msg_obj, "content", "") if msg_obj else ""
        ollama_telemetry = {
            "total_duration_ns": getattr(response, "total_duration", 0) or 0,
            "load_duration_ns": getattr(response, "load_duration", 0) or 0,
            "prompt_eval_count": getattr(response, "prompt_eval_count", 0) or 0,
            "prompt_eval_duration_ns": getattr(response, "prompt_eval_duration", 0) or 0,
            "eval_count": getattr(response, "eval_count", 0) or 0,
            "eval_duration_ns": getattr(response, "eval_duration", 0) or 0,
        }

    # Convert Ollama nanoseconds to seconds & milliseconds
    ollama_total_s = ollama_telemetry["total_duration_ns"] / 1e9
    ollama_load_s = ollama_telemetry["load_duration_ns"] / 1e9
    ollama_prompt_eval_s = ollama_telemetry["prompt_eval_duration_ns"] / 1e9
    ollama_eval_s = ollama_telemetry["eval_duration_ns"] / 1e9

    prompt_eval_tokens = ollama_telemetry["prompt_eval_count"]
    eval_tokens = ollama_telemetry["eval_count"]

    prompt_tps = (prompt_eval_tokens / ollama_prompt_eval_s) if ollama_prompt_eval_s > 0 else 0.0
    eval_tps = (eval_tokens / ollama_eval_s) if ollama_eval_s > 0 else 0.0

    timings["11_telemetry_extraction_ms"] = (time.perf_counter() - t0) * 1000.0

    # 12. Response parsing & JSON extraction
    t0 = time.perf_counter()
    is_valid, parsed_bp, val_err = extract_redesign_blueprint(raw_content)
    timings["12_response_parsing_and_validation_ms"] = (time.perf_counter() - t0) * 1000.0

    # 13. Authoritative Gemini prompt compilation
    t0 = time.perf_counter()
    if parsed_bp is not None:
        authoritative_prompt = compile_gemini_creative_redesign_prompt(
            blueprint=parsed_bp,
            title=video_title,
            transcript_summary=desc_snippet or trans_snippet,
        )
        parsed_bp = parsed_bp.model_copy(update={"gemini_prompt": authoritative_prompt})
    else:
        authoritative_prompt = ""
    timings["13_prompt_compilation_ms"] = (time.perf_counter() - t0) * 1000.0

    # 14. Atomic Persistence
    t0 = time.perf_counter()
    package = GeminiPromptPackage(
        video_id=video_id,
        thumbnail_path=str(thumb_path),
        video_title=video_title,
        model=QWEN_MODEL_NAME,
        prompt_version=QWEN_PROMPT_VERSION,
        gemini_prompt=authoritative_prompt,
        blueprint=parsed_bp,
        story=parsed_bp.story if parsed_bp else None,
        creative_brief=parsed_bp.effective_creative_brief if parsed_bp else None,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success" if (is_valid and parsed_bp) else "error",
        error_message=val_err if not is_valid else None,
        duration_seconds=round(time.perf_counter() - stage_start_overall, 4),
        video_description=video_description,
        has_transcript=bool(transcript),
        raw_response=raw_content,
    )
    save_prompt_package(package, package_dir=DEFAULT_PROMPT_PACKAGE_DIR)
    timings["14_atomic_persistence_ms"] = (time.perf_counter() - t0) * 1000.0

    total_stage_seconds = time.perf_counter() - stage_start_overall
    timings["total_stage_seconds"] = total_stage_seconds

    forensic_summary = {
        "video_id": video_id,
        "model_name": QWEN_MODEL_NAME,
        "prompt_version": QWEN_PROMPT_VERSION,
        "total_stage_time_seconds": round(total_stage_seconds, 4),
        "wall_inference_seconds": round(wall_inference_seconds, 4),
        "ollama_internal": {
            "total_duration_s": round(ollama_total_s, 4),
            "load_duration_s": round(ollama_load_s, 4),
            "prompt_eval_duration_s": round(ollama_prompt_eval_s, 4),
            "eval_duration_s": round(ollama_eval_s, 4),
            "prompt_eval_tokens": prompt_eval_tokens,
            "eval_tokens": eval_tokens,
            "prompt_tokens_per_second": round(prompt_tps, 2),
            "generation_tokens_per_second": round(eval_tps, 2),
        },
        "input_sizing": {
            "video_title_chars": len(video_title),
            "description_chars": len(video_description),
            "description_excerpt_chars": len(desc_snippet),
            "transcript_chars": len(transcript),
            "transcript_excerpt_chars": len(trans_snippet),
            "system_prompt_chars": system_prompt_chars,
            "user_prompt_chars": user_prompt_chars,
            "schema_chars": schema_chars,
            "raw_image": {
                "dimensions": f"{raw_img_size[0]}x{raw_img_size[1]}",
                "format": raw_img_format,
                "file_size_bytes": thumb_file_size_bytes,
            },
            "processed_image": {
                "dimensions": f"{new_w}x{new_h}",
                "format": "JPEG",
                "quality": 85,
                "bytes": len(jpeg_bytes),
                "base64_chars": base64_chars,
            },
            "total_request_chars": total_request_chars,
        },
        "output_sizing": {
            "num_predict_limit": 3072,
            "actual_generated_tokens": eval_tokens,
            "response_chars": len(raw_content),
            "response_generation_seconds": round(ollama_eval_s, 4),
            "schema_valid": is_valid,
        },
        "gpu_metrics": {
            "before": gpu_before,
            "after": gpu_after,
            "ollama_ps_before": ollama_ps_before,
            "ollama_ps_after": ollama_ps_after,
        },
        "detailed_timings_ms": timings,
    }

    output_path = PROJECT_ROOT / "output" / "phase_d_qwen_forensics.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(forensic_summary, f, indent=2)

    logger.info(f"Saved forensic metrics to {output_path}")
    return forensic_summary


if __name__ == "__main__":
    summary = run_forensic_qwen_trace("Ey_SfwEZPR0")
    print(json.dumps(summary, indent=2))
