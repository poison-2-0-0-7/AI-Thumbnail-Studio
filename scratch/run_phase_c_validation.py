"""
run_phase_c_validation.py
=========================
Controlled Single-Video Gemini Performance Validation runner for Ey_SfwEZPR0.
Measures and records every stage and sub-stage timing according to Phase C requirements.
"""

import datetime
import json
import os
import sys
import time
from pathlib import Path
from PIL import Image
from loguru import logger

from modules.pipeline import run_pipeline

VIDEO_ID = "Ey_SfwEZPR0"
OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
SUMMARY_JSON = OUTPUT_DIR / "phase_c_validation_summary.json"

def main():
    logger.info("==================================================")
    logger.info(f"STARTING PHASE C SINGLE-VIDEO VALIDATION FOR {VIDEO_ID}")
    logger.info("==================================================")

    t_start_total = time.perf_counter()

    summary = run_pipeline(
        video_id_filter=VIDEO_ID,
        force_refresh=True,
        headless=False,
    )

    t_end_total = time.perf_counter()
    total_runtime_s = round(t_end_total - t_start_total, 2)

    logger.info("==================================================")
    logger.info(f"PHASE C VALIDATION COMPLETED IN {total_runtime_s:.2f}s ({total_runtime_s/60:.2f} min)")
    logger.info("==================================================")

    if not summary.results:
        logger.error("Pipeline did not return any results!")
        sys.exit(1)

    v_res = summary.results[0]
    c_res = v_res.controller_result

    # Image validation
    img_path = Path(v_res.generated_thumbnail_path) if v_res.generated_thumbnail_path else None
    img_valid = False
    img_width, img_height = 0, 0
    img_format = None
    img_size_bytes = 0
    aspect_ratio_str = "N/A"

    if img_path and img_path.exists():
        try:
            img_size_bytes = img_path.stat().st_size
            with Image.open(img_path) as im:
                img_width, img_height = im.size
                img_format = im.format
                # Check aspect ratio
                ar = img_width / img_height if img_height > 0 else 0
                if abs(ar - (16.0 / 9.0)) < 0.05:
                    aspect_ratio_str = "16:9"
                else:
                    aspect_ratio_str = f"{ar:.2f}:1"
                img_valid = (img_width == 1280 and img_height == 720 and img_size_bytes > 10000)
        except Exception as e:
            logger.error(f"Image validation exception: {e}")
            img_valid = False

    data = {
        "video_id": VIDEO_ID,
        "total_runtime_seconds": total_runtime_s,
        "is_success": v_res.is_success,
        "m1_status": v_res.m1_status,
        "m2_status": v_res.m2_status,
        "m3_status": v_res.m3_status,
        "qwen_status": v_res.qwen_status,
        "asset_extraction_status": v_res.asset_extraction_status,
        "gemini_status": v_res.gemini_status,
        "generated_thumbnail_path": str(img_path) if img_path else None,
        "image_validation": {
            "exists": img_path.exists() if img_path else False,
            "readable": img_valid,
            "width": img_width,
            "height": img_height,
            "aspect_ratio": aspect_ratio_str,
            "format": img_format,
            "size_bytes": img_size_bytes,
            "no_corruption": img_valid,
            "correct_location": str(img_path) == str(Path("data/generated_thumbnails") / f"{VIDEO_ID}.png"),
        },
        "controller_result": c_res.model_dump() if c_res else None,
        "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

    SUMMARY_JSON.write_text(json.dumps(data, indent=2), encoding="utf-8")
    logger.info(f"Saved Phase C validation summary to {SUMMARY_JSON}")

if __name__ == "__main__":
    main()
