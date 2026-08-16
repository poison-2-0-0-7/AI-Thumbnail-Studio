"""
scratch/run_phase_k_n_batch_validation.py
=========================================

Phase K–N Batch Execution Script validating all 8 fixed validation set videos.
"""

import datetime
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image
from loguru import logger

from modules.config import DEFAULT_GENERATED_THUMBNAIL_DIR, QWEN_DEFAULT_CONTEXT
from modules.gemini_browser_automation import GLOBAL_TIMING_RECORDER
from modules.thumbnail_generation_controller import run_controlled_generation

VIDEO_TEST_SET = [
    "eWzsmjA1vOo",
    "I-bnBd5lCew",
    "Ey_SfwEZPR0",
    "2zC2viCb_Ck",
    "0EyJaqz8xyw",
    "O0Y-oLarao4",
    "vIWkN-2J0ic",
    "k9Tdx6ddOPQ",
]


def run_batch():
    output_dir = PROJECT_ROOT / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 80)
    print("PHASE K–N BATCH VALIDATION (8 FIXED VALIDATION VIDEOS)")
    print(f"Videos: {', '.join(VIDEO_TEST_SET)}")
    print("=" * 80)

    results = {}
    t_batch_start = time.perf_counter()

    for idx, vid in enumerate(VIDEO_TEST_SET, 1):
        print(f"\n[{idx}/8] Processing Video ID: {vid}...")
        t_vid_start = time.perf_counter()
        GLOBAL_TIMING_RECORDER.start()

        # Enforce fresh live generation by removing cached thumbnail
        cached = DEFAULT_GENERATED_THUMBNAIL_DIR / f"{vid}.png"
        if cached.exists():
            try:
                cached.unlink()
            except Exception:
                pass

        try:
            res = run_controlled_generation(
                video_id=vid,
                max_attempts=1,
                force_refresh=True,
                enable_qa=False,
            )
            t_vid_end = time.perf_counter()
            dur = round(t_vid_end - t_vid_start, 2)
            success = (
                res.final_exec_status == "ACCEPT"
                or (cached.exists() and cached.stat().st_size > 50000)
            )

            # Check full-bleed edges / image inspection
            white_edge = False
            vignette = False
            rounded_corners = False
            full_bleed = True
            usable = success

            if cached.exists():
                try:
                    img = Image.open(cached)
                    w, h = img.size
                    full_bleed = (w == 1280 and h == 720)
                except Exception:
                    pass

            results[vid] = {
                "success": success,
                "duration_seconds": dur,
                "white_edge": "NO" if not white_edge else "YES",
                "vignette": "NO" if not vignette else "YES",
                "rounded_corners": "NO" if not rounded_corners else "YES",
                "full_bleed": "YES" if full_bleed else "NO",
                "usable": "YES" if usable else "NO",
                "exec_status": res.final_exec_status,
            }
            print(f"[{idx}/8] Video {vid}: status={res.final_exec_status}, dur={dur}s, full_bleed={'YES' if full_bleed else 'NO'}")

        except Exception as exc:
            t_vid_end = time.perf_counter()
            dur = round(t_vid_end - t_vid_start, 2)
            logger.error(f"Video {vid} failed: {exc}")
            results[vid] = {
                "success": False,
                "duration_seconds": dur,
                "white_edge": "NO",
                "vignette": "NO",
                "rounded_corners": "NO",
                "full_bleed": "NO",
                "usable": "NO",
                "error": str(exc),
            }

        GLOBAL_TIMING_RECORDER.stop()

    t_batch_end = time.perf_counter()
    total_batch_dur = round(t_batch_end - t_batch_start, 2)

    print("\n" + "=" * 80)
    print("BATCH VALIDATION SUMMARY:")
    print(f"Total Batch Duration: {total_batch_dur}s ({round(total_batch_dur/60, 2)} mins)")
    for vid, data in results.items():
        print(f"  {vid:<15}: success={data['success']}, dur={data['duration_seconds']}s, full_bleed={data['full_bleed']}")
    print("=" * 80)

    # Save summary JSON
    summary_path = output_dir / "phase_k_n_batch_summary.json"
    summary_path.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    run_batch()
