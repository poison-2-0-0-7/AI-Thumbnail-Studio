"""
run_phase_e_benchmark.py
========================

Phase E controlled benchmark script for evaluating Qwen3-VL context sizes:
- 16,384 (16k)
- 12,288 (12k)
- 8,192 (8k)

For each context size, executes 2 runs (Run 1: initial/cold, Run 2: warm).
Captures all performance telemetry, GPU/CPU metrics, and raw JSON outputs.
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
    QWEN_MODEL_NAME,
    QWEN_PROMPT_VERSION,
)
from modules.models import (
    RedesignBlueprint,
    VideoMetadata,
)
from modules.qwen_thumbnail_prompt import (
    BLUEPRINT_SYSTEM_PROMPT,
    _encode_image_for_vision,
    build_qwen_user_prompt,
    check_ollama_availability,
    extract_redesign_blueprint,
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


def get_ollama_ps_cli() -> Dict[str, Any]:
    """Query ollama ps via CLI for exact processor text (e.g. 100% GPU, 32%/68% CPU/GPU)."""
    try:
        res = subprocess.run(["ollama", "ps"], capture_output=True, text=True, check=True)
        lines = [line.strip() for line in res.stdout.strip().split("\n") if line.strip()]
        if len(lines) >= 2:
            # Header is line 0: NAME ID SIZE PROCESSOR CONTEXT UNTIL
            # Data is line 1
            data_line = lines[1]
            return {"raw": data_line, "lines": lines}
    except Exception as e:
        logger.warning(f"Could not query ollama ps: {e}")
    return {}


def execute_single_run(
    context_size: int,
    run_index: int,
    messages: List[Dict[str, Any]],
    format_param: Any,
    options_base: Dict[str, Any],
    video_id: str = "Ey_SfwEZPR0",
) -> Dict[str, Any]:
    """Execute a single benchmark run with exact telemetry."""
    options = dict(options_base)
    options["num_ctx"] = context_size

    logger.info(f"--- Starting Context={context_size} | Run {run_index} ---")

    gpu_before = get_gpu_status()

    t_start = time.perf_counter()
    response = ollama.chat(
        model=QWEN_MODEL_NAME,
        messages=messages,
        format=format_param,
        options=options,
    )
    t_end = time.perf_counter()
    wall_duration_s = t_end - t_start

    gpu_after = get_gpu_status()
    ps_info = get_ollama_ps_cli()

    # Extract response content and telemetry
    raw_content = ""
    ollama_meta: Dict[str, Any] = {}

    if isinstance(response, dict):
        raw_content = response.get("message", {}).get("content", "")
        ollama_meta = {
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
        ollama_meta = {
            "total_duration_ns": getattr(response, "total_duration", 0) or 0,
            "load_duration_ns": getattr(response, "load_duration", 0) or 0,
            "prompt_eval_count": getattr(response, "prompt_eval_count", 0) or 0,
            "prompt_eval_duration_ns": getattr(response, "prompt_eval_duration", 0) or 0,
            "eval_count": getattr(response, "eval_count", 0) or 0,
            "eval_duration_ns": getattr(response, "eval_duration", 0) or 0,
        }

    total_s = ollama_meta["total_duration_ns"] / 1e9
    load_s = ollama_meta["load_duration_ns"] / 1e9
    prompt_eval_s = ollama_meta["prompt_eval_duration_ns"] / 1e9
    eval_s = ollama_meta["eval_duration_ns"] / 1e9

    prompt_eval_tokens = ollama_meta["prompt_eval_count"]
    eval_tokens = ollama_meta["eval_count"]

    prompt_tps = (prompt_eval_tokens / prompt_eval_s) if prompt_eval_s > 0 else 0.0
    eval_tps = (eval_tokens / eval_s) if eval_s > 0 else 0.0

    # Parse Blueprint
    is_valid, parsed_bp, val_err = extract_redesign_blueprint(raw_content)

    # Save output json
    ctx_label = f"{context_size // 1024}k" if context_size % 1024 == 0 else f"{context_size}"
    out_dir = PROJECT_ROOT / "output" / "phase_e_qwen_benchmark" / ctx_label
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"run{run_index}_output.json"

    # Save full structured payload
    run_output_payload = {
        "context_size": context_size,
        "run_index": run_index,
        "video_id": video_id,
        "is_valid_schema": is_valid,
        "validation_error": val_err,
        "blueprint_json": parsed_bp.model_dump() if parsed_bp else None,
        "raw_response_text": raw_content,
        "metrics": {
            "wall_duration_s": round(wall_duration_s, 4),
            "ollama_total_s": round(total_s, 4),
            "load_s": round(load_s, 4),
            "prompt_eval_s": round(prompt_eval_s, 4),
            "eval_s": round(eval_s, 4),
            "prompt_eval_tokens": prompt_eval_tokens,
            "eval_tokens": eval_tokens,
            "prompt_tokens_per_second": round(prompt_tps, 2),
            "generation_tokens_per_second": round(eval_tps, 2),
        },
        "gpu": {
            "before": gpu_before,
            "after": gpu_after,
            "ollama_ps": ps_info,
        },
    }

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(run_output_payload, f, indent=2)

    logger.info(
        f"Context={context_size} | Run {run_index} Finished: Wall={wall_duration_s:.2f}s | "
        f"Load={load_s:.2f}s | PromptEval={prompt_eval_s:.2f}s ({prompt_tps:.1f} t/s) | "
        f"Gen={eval_s:.2f}s ({eval_tps:.2f} t/s) | Tokens={eval_tokens} | Valid={is_valid}"
    )

    return run_output_payload


def run_phase_e_benchmark(video_id: str = "Ey_SfwEZPR0") -> Dict[str, Any]:
    logger.info("==================================================")
    logger.info(f"STARTING PHASE E CONTEXT BENCHMARK FOR {video_id}")
    logger.info("==================================================")

    # 1. Prepare exact input data (identically shared across all runs)
    meta_path = PROJECT_ROOT / "data" / "metadata" / f"{video_id}.json"
    with open(meta_path, "r", encoding="utf-8") as f:
        meta_dict = json.load(f)
    metadata = VideoMetadata.model_validate(meta_dict)

    thumb_path = PROJECT_ROOT / "data" / "thumbnails" / f"{video_id}.jpg"
    image_base64 = _encode_image_for_vision(thumb_path, max_dim=800)

    user_prompt = build_qwen_user_prompt(
        video_title=metadata.title,
        video_description=metadata.description,
        transcript=metadata.transcript,
        metadata=metadata,
    )
    system_prompt = BLUEPRINT_SYSTEM_PROMPT

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt, "images": [image_base64]},
    ]

    try:
        format_param = RedesignBlueprint.model_json_schema()
    except Exception:
        format_param = "json"

    options_base = {
        "num_predict": 3072,
        "temperature": 0.2,
    }

    contexts = [16384, 12288, 8192]
    all_results: Dict[str, List[Dict[str, Any]]] = {}

    for ctx in contexts:
        ctx_key = str(ctx)
        all_results[ctx_key] = []
        for run_idx in (1, 2):
            res = execute_single_run(
                context_size=ctx,
                run_index=run_idx,
                messages=messages,
                format_param=format_param,
                options_base=options_base,
                video_id=video_id,
            )
            all_results[ctx_key].append(res)
            time.sleep(1.0)  # Brief pause between runs

    # Compute Averages
    summary_table: List[Dict[str, Any]] = []
    for ctx in contexts:
        ctx_key = str(ctx)
        runs = all_results[ctx_key]
        avg_wall = sum(r["metrics"]["wall_duration_s"] for r in runs) / len(runs)
        avg_load = sum(r["metrics"]["load_s"] for r in runs) / len(runs)
        avg_prompt_eval = sum(r["metrics"]["prompt_eval_s"] for r in runs) / len(runs)
        avg_eval_s = sum(r["metrics"]["eval_s"] for r in runs) / len(runs)
        avg_tps = sum(r["metrics"]["generation_tokens_per_second"] for r in runs) / len(runs)
        avg_tokens = sum(r["metrics"]["eval_tokens"] for r in runs) / len(runs)
        avg_vram = sum(r["gpu"]["after"].get("memory_used_mb", 0) for r in runs) / len(runs)

        summary_table.append({
            "context_size": ctx,
            "avg_wall_s": round(avg_wall, 2),
            "avg_load_s": round(avg_load, 2),
            "avg_prompt_eval_s": round(avg_prompt_eval, 2),
            "avg_generation_s": round(avg_eval_s, 2),
            "avg_tokens_per_second": round(avg_tps, 2),
            "avg_output_tokens": round(avg_tokens, 1),
            "avg_vram_mb": round(avg_vram, 1),
            "run1": runs[0]["metrics"],
            "run2": runs[1]["metrics"],
            "run1_ps": runs[0]["gpu"]["ollama_ps"].get("raw", ""),
            "run2_ps": runs[1]["gpu"]["ollama_ps"].get("raw", ""),
        })

    full_benchmark_result = {
        "video_id": video_id,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "summary": summary_table,
        "detailed_runs": all_results,
    }

    json_path = PROJECT_ROOT / "output" / "phase_e_qwen_context_benchmark.json"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(full_benchmark_result, f, indent=2)

    logger.info(f"Saved full benchmark results to {json_path}")
    return full_benchmark_result


if __name__ == "__main__":
    results = run_phase_e_benchmark("Ey_SfwEZPR0")
    print(json.dumps(results["summary"], indent=2))
