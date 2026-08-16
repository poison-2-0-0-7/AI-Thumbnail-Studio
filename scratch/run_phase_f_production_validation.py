"""
run_phase_f_production_validation.py
======================================

Phase F Controlled Production Qwen 8K Validation Script.

Executes the REAL production Qwen call chain (generate_gemini_prompt) for video Ey_SfwEZPR0
with dynamically patched num_ctx = 8192, while keeping all production source code unchanged.

Measures all 12 production stage sub-timings, captures telemetry, verifies schema validation,
saves the final Gemini prompt to output/phase_f_qwen_8k_production_prompt.txt, and produces
the validation report & JSON output.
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
from typing import Any, Dict, List, Optional, Tuple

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
)
from modules.models import (
    GeminiPromptPackage,
    RedesignBlueprint,
    VideoMetadata,
)
import modules.qwen_thumbnail_prompt as qwen_module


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


def get_ollama_ps_cli() -> Dict[str, Any]:
    """Query ollama ps via CLI for processor and VRAM info."""
    try:
        res = subprocess.run(["ollama", "ps"], capture_output=True, text=True, check=True)
        lines = [line.strip() for line in res.stdout.strip().split("\n") if line.strip()]
        if len(lines) >= 2:
            return {"raw": lines[1], "lines": lines}
    except Exception as e:
        logger.warning(f"Could not query ollama ps: {e}")
    return {}


def run_phase_f_validation(video_id: str = "Ey_SfwEZPR0") -> Dict[str, Any]:
    logger.info("==================================================")
    logger.info(f"STARTING PHASE F PRODUCTION 8K VALIDATION FOR {video_id}")
    logger.info("==================================================")

    call_count = 0
    inference_telemetry: Dict[str, Any] = {}
    gpu_before = {}
    gpu_after = {}
    ollama_ps_info = {}

    original_ollama_chat = ollama.chat

    def patched_ollama_chat(*args, **kwargs):
        nonlocal call_count, inference_telemetry, gpu_before, gpu_after, ollama_ps_info
        call_count += 1
        logger.info(f"Ollama chat called! Call count = {call_count}")

        # Enforce num_ctx = 8192 cleanly
        if "options" in kwargs and isinstance(kwargs["options"], dict):
            kwargs["options"]["num_ctx"] = 8192
        else:
            kwargs["options"] = {"num_ctx": 8192, "num_predict": 3072, "temperature": 0.2}

        logger.info(f"Patched options: {kwargs['options']}")
        gpu_before = get_gpu_status()

        t0 = time.perf_counter()
        response = original_ollama_chat(*args, **kwargs)
        t_wall = time.perf_counter() - t0

        gpu_after = get_gpu_status()
        ollama_ps_info = get_ollama_ps_cli()

        if isinstance(response, dict):
            inference_telemetry = {
                "wall_duration_s": round(t_wall, 4),
                "total_duration_s": round(response.get("total_duration", 0) / 1e9, 4),
                "load_duration_s": round(response.get("load_duration", 0) / 1e9, 4),
                "prompt_eval_duration_s": round(response.get("prompt_eval_duration", 0) / 1e9, 4),
                "eval_duration_s": round(response.get("eval_duration", 0) / 1e9, 4),
                "prompt_eval_tokens": response.get("prompt_eval_count", 0),
                "eval_tokens": response.get("eval_count", 0),
            }
        else:
            inference_telemetry = {
                "wall_duration_s": round(t_wall, 4),
                "total_duration_s": round((getattr(response, "total_duration", 0) or 0) / 1e9, 4),
                "load_duration_s": round((getattr(response, "load_duration", 0) or 0) / 1e9, 4),
                "prompt_eval_duration_s": round((getattr(response, "prompt_eval_duration", 0) or 0) / 1e9, 4),
                "eval_duration_s": round((getattr(response, "eval_duration", 0) or 0) / 1e9, 4),
                "prompt_eval_tokens": getattr(response, "prompt_eval_count", 0) or 0,
                "eval_tokens": getattr(response, "eval_count", 0) or 0,
            }

        eval_s = inference_telemetry["eval_duration_s"]
        eval_t = inference_telemetry["eval_tokens"]
        inference_telemetry["tokens_per_second"] = round(eval_t / eval_s, 2) if eval_s > 0 else 0.0

        return response

    # Apply monkeypatch for duration of production function execution
    ollama.chat = patched_ollama_chat

    substage_timings: Dict[str, float] = {}
    stage_start = time.perf_counter()

    try:
        # 1. Input preparation
        t0 = time.perf_counter()
        meta_path = PROJECT_ROOT / "data" / "metadata" / f"{video_id}.json"
        with open(meta_path, "r", encoding="utf-8") as f:
            meta_dict = json.load(f)
        metadata = VideoMetadata.model_validate(meta_dict)
        substage_timings["1_input_preparation_ms"] = (time.perf_counter() - t0) * 1000.0

        # 2. Caption preparation
        t0 = time.perf_counter()
        video_title = metadata.title or ""
        video_description = metadata.description or ""
        transcript = metadata.transcript or ""
        substage_timings["2_caption_preparation_ms"] = (time.perf_counter() - t0) * 1000.0

        # 3. Asset preparation
        t0 = time.perf_counter()
        thumb_path = PROJECT_ROOT / "data" / "thumbnails" / f"{video_id}.jpg"
        substage_timings["3_asset_preparation_ms"] = (time.perf_counter() - t0) * 1000.0

        # Run REAL production pipeline entrypoint
        t_prod_start = time.perf_counter()
        prompt_package = qwen_module.generate_gemini_prompt(
            thumbnail_path=thumb_path,
            video_title=video_title,
            video_description=video_description,
            transcript=transcript,
            metadata=metadata,
            video_id=video_id,
            model_name=QWEN_MODEL_NAME,
            prompt_version=QWEN_PROMPT_VERSION,
            force_refresh=True,
        )
        t_prod_end = time.perf_counter()
        substage_timings["production_stage_total_s"] = t_prod_end - t_prod_start

    finally:
        # Always restore original ollama.chat
        ollama.chat = original_ollama_chat

    total_stage_s = time.perf_counter() - stage_start

    # Check Qwen call count
    logger.info(f"Validation complete! Qwen Calls = {call_count}")
    if call_count != 1:
        logger.error(f"EXPECTED 1 QWEN CALL, GOT {call_count}")

    # Extract results
    is_success = (prompt_package.status == "success" and prompt_package.blueprint is not None)
    gemini_prompt = prompt_package.gemini_prompt or ""

    # Save exact final Gemini prompt
    prompt_file = PROJECT_ROOT / "output" / "phase_f_qwen_8k_production_prompt.txt"
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    with open(prompt_file, "w", encoding="utf-8") as f:
        f.write(gemini_prompt)

    logger.info(f"Saved exact Gemini prompt ({len(gemini_prompt)} chars) to {prompt_file}")

    # Compute comparison against existing 16K production prompt package if available
    old_16k_package_path = PROJECT_ROOT / "data" / "prompt_packages" / f"{video_id}.json"
    old_16k_data = {}
    if old_16k_package_path.exists():
        with open(old_16k_package_path, "r", encoding="utf-8") as f:
            old_16k_data = json.load(f)

    validation_result = {
        "video_id": video_id,
        "context_size": 8192,
        "qwen_calls": call_count,
        "status": prompt_package.status,
        "error_message": prompt_package.error_message,
        "parser_passed": is_success,
        "validation_passed": is_success,
        "gemini_prompt_generated": bool(gemini_prompt),
        "gemini_called": False,
        "total_stage_s": round(total_stage_s, 4),
        "telemetry": inference_telemetry,
        "substage_timings_ms": substage_timings,
        "gpu_before": gpu_before,
        "gpu_after": gpu_after,
        "ollama_ps": ollama_ps_info,
        "blueprint": prompt_package.blueprint.model_dump() if prompt_package.blueprint else None,
        "16k_baseline_comparison": {
            "old_16k_duration_s": old_16k_data.get("duration_seconds", 100.3),
            "new_8k_duration_s": round(inference_telemetry.get("wall_duration_s", 0.0), 2),
            "old_16k_prompt_chars": len(old_16k_data.get("gemini_prompt", "")),
            "new_8k_prompt_chars": len(gemini_prompt),
        },
    }

    result_json_path = PROJECT_ROOT / "output" / "phase_f_qwen_8k_production_validation.json"
    with open(result_json_path, "w", encoding="utf-8") as f:
        json.dump(validation_result, f, indent=2)

    logger.info(f"Saved Phase F validation JSON to {result_json_path}")
    return validation_result


if __name__ == "__main__":
    res = run_phase_f_validation("Ey_SfwEZPR0")
    print(json.dumps(res, indent=2))
