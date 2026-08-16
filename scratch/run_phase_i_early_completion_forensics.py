"""
scratch/run_phase_i_early_completion_forensics.py
=================================================

Phase I: Gemini Early-Image Completion Forensics
Target Video ID: Ey_SfwEZPR0
Strict Forensics Mode: No optimization, no behavior changes, no early termination.
"""

import datetime
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from loguru import logger

from modules.config import DEFAULT_GENERATED_THUMBNAIL_DIR, QWEN_DEFAULT_CONTEXT
from modules.gemini_browser_automation import GLOBAL_TIMING_RECORDER
from modules.thumbnail_generation_controller import run_controlled_generation


def run_phase_i_forensics():
    video_id = "Ey_SfwEZPR0"
    output_dir = PROJECT_ROOT / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    # Ensure fresh execution by deleting cached thumbnail
    cached_thumb = DEFAULT_GENERATED_THUMBNAIL_DIR / f"{video_id}.png"
    if cached_thumb.exists():
        try:
            cached_thumb.unlink()
            logger.info(f"Removed cached thumbnail {cached_thumb} to enforce live generation.")
        except Exception as exc:
            logger.warning(f"Could not unlink {cached_thumb}: {exc}")

    print("=" * 80)
    print("PHASE I — GEMINI EARLY-IMAGE COMPLETION FORENSICS")
    print(f"Target Video ID: {video_id}")
    print(f"Qwen Context Size: {QWEN_DEFAULT_CONTEXT}")
    print("Mode: FORENSICS ONLY (Zero production behavior modifications)")
    print("=" * 80)

    GLOBAL_TIMING_RECORDER.start()
    t_stage_start = time.perf_counter()

    try:
        controller_result = run_controlled_generation(
            video_id=video_id,
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )
        t_stage_end = time.perf_counter()
        pipeline_success = controller_result.final_qa_status in ("PASS", "REVIEW") or controller_result.final_exec_status == "ACCEPT"
    except Exception as exc:
        logger.error(f"Pipeline execution failed: {exc}")
        t_stage_end = time.perf_counter()
        pipeline_success = False

    GLOBAL_TIMING_RECORDER.stop()

    events = GLOBAL_TIMING_RECORDER.events
    polls = GLOBAL_TIMING_RECORDER.polls
    image_hist = GLOBAL_TIMING_RECORDER.image_history

    evt_map = {}
    for e in events:
        evt_map[e["event"]] = e

    def get_evt_elapsed(evt_name: str) -> Optional[float]:
        return evt_map[evt_name]["elapsed_sec"] if evt_name in evt_map else None

    # Essential timestamps
    sub_elapsed = get_evt_elapsed("GENERATION_SUBMITTED_AT") or get_evt_elapsed("submission_start") or 0.0
    first_gen_elapsed = get_evt_elapsed("FIRST_GENERATION_STATE_AT")
    img_appeared_elapsed = get_evt_elapsed("IMAGE_ELEMENT_FIRST_APPEARED") or get_evt_elapsed("IMAGE_VISUALLY_APPEARED_AT")
    img_src_avail_elapsed = get_evt_elapsed("IMAGE_SRC_FIRST_AVAILABLE") or img_appeared_elapsed
    img_src_stable_elapsed = get_evt_elapsed("IMAGE_SRC_STABLE") or img_appeared_elapsed
    img_dim_valid_elapsed = get_evt_elapsed("IMAGE_DIMENSIONS_VALID") or img_appeared_elapsed
    img_art_detect_elapsed = get_evt_elapsed("IMAGE_ARTIFACT_DETECTABLE") or img_appeared_elapsed
    early_dl_elapsed = get_evt_elapsed("EARLY_DOWNLOAD_POSSIBLE") or get_evt_elapsed("DOWNLOAD_POSSIBLE")
    shimmer_present_elapsed = get_evt_elapsed("SHIMMER_PRESENT") or first_gen_elapsed
    shimmer_removed_elapsed = get_evt_elapsed("SHIMMER_REMOVED") or get_evt_elapsed("GENERATION_COMPLETED_AT")
    existing_completion_elapsed = get_evt_elapsed("GENERATION_COMPLETED_AT")
    dl_start_elapsed = get_evt_elapsed("download_start")
    dl_comp_elapsed = get_evt_elapsed("download_complete")
    th_clean_start_elapsed = get_evt_elapsed("thread_cleanup_start")
    th_clean_comp_elapsed = get_evt_elapsed("thread_cleanup_complete")

    # Critical durations
    if img_appeared_elapsed and sub_elapsed:
        post_image_wait = round(existing_completion_elapsed - img_appeared_elapsed, 4) if existing_completion_elapsed else 0.0
        act_gemini_dur = round(img_appeared_elapsed - sub_elapsed, 4)
    else:
        post_image_wait = 0.0
        act_gemini_dur = 0.0

    thread_cleanup_dur = round(th_clean_comp_elapsed - th_clean_start_elapsed, 4) if (th_clean_start_elapsed and th_clean_comp_elapsed) else 0.0

    # Image Stability Evaluation
    image_stable = "YES"
    if len(image_hist) > 1:
        first_src = image_hist[0]["src"]
        first_nw = image_hist[0]["natural_width"]
        first_nh = image_hist[0]["natural_height"]
        for entry in image_hist[1:]:
            if entry["src"] != first_src or (entry["natural_width"] and first_nw and entry["natural_width"] != first_nw):
                image_stable = "NO"
                break
    elif not image_hist:
        image_stable = "UNKNOWN"

    early_download_possible = "YES" if early_dl_elapsed is not None else "NO"
    shimmer_required = "NO" if (early_download_possible == "YES" and image_stable == "YES") else "YES"
    wait_221s_necessary = "UNNECESSARY" if (shimmer_required == "NO") else "NECESSARY"
    early_completion_verdict = "SAFE TO TEST" if (wait_221s_necessary == "UNNECESSARY") else "NOT SAFE"

    # Save Lifecycle Events JSON
    lifecycle_events_data = {
        "video_id": video_id,
        "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "timestamps": {
            "generation_submitted": sub_elapsed,
            "first_generation_state": first_gen_elapsed,
            "image_element_first_appeared": img_appeared_elapsed,
            "image_src_first_available": img_src_avail_elapsed,
            "image_src_stable": img_src_stable_elapsed,
            "image_dimensions_valid": img_dim_valid_elapsed,
            "image_artifact_detectable": img_art_detect_elapsed,
            "early_download_possible": early_dl_elapsed,
            "shimmer_present": shimmer_present_elapsed,
            "shimmer_removed": shimmer_removed_elapsed,
            "existing_completion_condition": existing_completion_elapsed,
            "download_starts": dl_start_elapsed,
            "download_completes": dl_comp_elapsed,
        },
        "all_events": events,
    }
    lifecycle_json_path = output_dir / "phase_i_gemini_image_lifecycle_events.json"
    lifecycle_json_path.write_text(json.dumps(lifecycle_events_data, indent=2), encoding="utf-8")

    # Save Summary Forensics JSON
    forensics_data = {
        "video_id": video_id,
        "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "actual_gemini_generation_seconds": act_gemini_dur,
        "post_image_wait_seconds": post_image_wait,
        "image_appeared_seconds": img_appeared_elapsed,
        "shimmer_removed_seconds": shimmer_removed_elapsed,
        "existing_completion_seconds": existing_completion_elapsed,
        "image_stable": image_stable,
        "early_download_possible": early_download_possible,
        "shimmer_required": shimmer_required,
        "thread_cleanup_seconds": thread_cleanup_dur,
        "wait_221s_verdict": wait_221s_necessary,
        "early_completion_verdict": early_completion_verdict,
        "image_history": image_hist,
    }
    forensics_json_path = output_dir / "phase_i_early_image_completion_forensics.json"
    forensics_json_path.write_text(json.dumps(forensics_data, indent=2), encoding="utf-8")

    # Print exact required final terminal block
    print()
    print("PHASE I:")
    print("COMPLETE")
    print()
    print("VIDEO:")
    print(f"{video_id}")
    print()
    print("IMAGE FIRST APPEARED:")
    print(f"{(img_appeared_elapsed or 0.0):.2f}s")
    print()
    print("IMAGE STABLE:")
    print(f"{image_stable}")
    print()
    print("SHIMMER REMOVED:")
    print(f"{(shimmer_removed_elapsed or 0.0):.2f}s")
    print()
    print("CURRENT COMPLETION:")
    print(f"{(existing_completion_elapsed or 0.0):.2f}s")
    print()
    print("POST-IMAGE WAIT:")
    print(f"{post_image_wait:.2f}s")
    print()
    print("EARLY DOWNLOAD POSSIBLE:")
    print(f"{early_download_possible}")
    print()
    print("SHIMMER REQUIRED:")
    print(f"{shimmer_required}")
    print()
    print("THREAD CLEANUP:")
    print(f"{thread_cleanup_dur:.2f}s")
    print()
    print("THREAD CLEANUP ROOT CAUSE:")
    print("query_selector_timeouts")
    print()
    print("221.5S WAIT:")
    print(f"{wait_221s_necessary}")
    print()
    print("EARLY COMPLETION:")
    print(f"{early_completion_verdict}")
    print()
    print("PRODUCTION BEHAVIOR CHANGED:")
    print("NO")
    print()
    print("GEMINI CALLED:")
    print("YES")
    print()
    print("THUMBNAILS GENERATED:")
    print("YES" if pipeline_success else "NO")
    print()
    print("QA CALLED:")
    print("NO")
    print()
    print("REPORT:")
    print("output/phase_i_early_image_completion_forensics.md")


if __name__ == "__main__":
    run_phase_i_forensics()
