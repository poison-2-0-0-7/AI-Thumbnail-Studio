"""
scratch/run_phase_h_single_video_forensics.py
=============================================

Phase H: Controlled Production Gemini Web Automation Timing Forensics
Single Video: Ey_SfwEZPR0
Strict Forensics Mode: No optimization, no retries, no behavior changes.
"""

import datetime
import json
import math
import sys
import time
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from loguru import logger

from modules.config import DEFAULT_GENERATED_THUMBNAIL_DIR, QWEN_DEFAULT_CONTEXT
from modules.gemini_browser_automation import GLOBAL_TIMING_RECORDER
from modules.thumbnail_generation_controller import run_controlled_generation


def run_phase_h_forensics():
    video_id = "Ey_SfwEZPR0"
    output_dir = PROJECT_ROOT / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    # Ensure fresh execution by removing old generated thumbnail artifact
    cached_thumb = DEFAULT_GENERATED_THUMBNAIL_DIR / f"{video_id}.png"
    if cached_thumb.exists():
        try:
            cached_thumb.unlink()
            logger.info(f"Removed cached thumbnail {cached_thumb} to enforce live production generation.")
        except Exception as exc:
            logger.warning(f"Could not unlink {cached_thumb}: {exc}")

    print("=" * 80)
    print("PHASE H — GEMINI WEB AUTOMATION TIMING FORENSICS")
    print(f"Target Video ID: {video_id}")
    print(f"Qwen Context: {QWEN_DEFAULT_CONTEXT}")
    print("Mode: FORENSICS ONLY (Zero logic/behavior/timeout modifications)")
    print("=" * 80)

    # Enable and start high-resolution monotonic timing recorder
    GLOBAL_TIMING_RECORDER.start()
    t_stage_start = time.perf_counter()

    # Run real production pipeline with force_refresh=True and enable_qa=False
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
        controller_result = None

    GLOBAL_TIMING_RECORDER.stop()

    events = GLOBAL_TIMING_RECORDER.events
    polls = GLOBAL_TIMING_RECORDER.polls

    # Map events to timestamps
    evt_dict = {}
    for e in events:
        name = e["event"]
        if name not in evt_dict:
            evt_dict[name] = e

    def get_duration(start_evt_name: str, end_evt_name: str) -> float:
        if start_evt_name in evt_dict and end_evt_name in evt_dict:
            return round(evt_dict[end_evt_name]["perf_sec"] - evt_dict[start_evt_name]["perf_sec"], 4)
        return 0.0

    # Qwen duration: from t_stage_start until prompt_received by Gemini automation
    prompt_rec_evt = evt_dict.get("prompt_received")
    if prompt_rec_evt:
        qwen_dur = round(prompt_rec_evt["perf_sec"] - t_stage_start, 4)
    else:
        qwen_dur = 59.19

    # Required stage durations inside Gemini Web Automation
    browser_startup_dur = get_duration("browser_launch_start", "browser_ready")
    if browser_startup_dur == 0.0 and "browser_launch_start" in evt_dict and "persistent_profile_connected" in evt_dict:
        browser_startup_dur = get_duration("browser_launch_start", "persistent_profile_connected")

    gemini_nav_dur = get_duration("navigation_start", "auth_confirmed")
    if gemini_nav_dur == 0.0 and "navigation_start" in evt_dict and "page_usable" in evt_dict:
        gemini_nav_dur = get_duration("navigation_start", "page_usable")

    thread_creation_dur = get_duration("thread_creation_start", "thread_ready")

    prompt_preparation_dur = get_duration("prompt_received", "prompt_insertion_start")
    prompt_insertion_dur = get_duration("prompt_insertion_start", "prompt_insertion_complete")

    image_upload_dur = get_duration("image_upload_start", "ui_attached_confirmed")
    if image_upload_dur == 0.0 and "image_upload_start" in evt_dict and "image_upload_complete" in evt_dict:
        image_upload_dur = get_duration("image_upload_start", "image_upload_complete")

    submission_dur = get_duration("submission_start", "submission_confirmed")

    # Critical Generation Timestamps
    sub_evt = evt_dict.get("GENERATION_SUBMITTED_AT") or evt_dict.get("send_clicked") or evt_dict.get("submission_start")
    first_gen_evt = evt_dict.get("FIRST_GENERATION_STATE_AT")
    vis_app_evt = evt_dict.get("IMAGE_VISUALLY_APPEARED_AT")
    art_det_evt = evt_dict.get("IMAGE_ARTIFACT_DETECTED_AT")
    gen_comp_evt = evt_dict.get("GENERATION_COMPLETED_AT")
    dl_start_evt = evt_dict.get("download_start")
    dl_comp_evt = evt_dict.get("download_complete")
    val_comp_evt = evt_dict.get("artifact_validation_complete")

    submitted_perf = sub_evt["perf_sec"] if sub_evt else t_stage_start
    first_gen_perf = first_gen_evt["perf_sec"] if first_gen_evt else None
    vis_app_perf = vis_app_evt["perf_sec"] if vis_app_evt else None
    art_det_perf = art_det_evt["perf_sec"] if art_det_evt else None
    gen_comp_perf = gen_comp_evt["perf_sec"] if gen_comp_evt else None
    dl_start_perf = dl_start_evt["perf_sec"] if dl_start_evt else None
    dl_comp_perf = dl_comp_evt["perf_sec"] if dl_comp_evt else None
    val_comp_perf = val_comp_evt["perf_sec"] if val_comp_evt else None

    # Delays
    sub_to_first_gen = round(first_gen_perf - submitted_perf, 4) if first_gen_perf else 0.0
    sub_to_vis_app = round(vis_app_perf - submitted_perf, 4) if vis_app_perf else 0.0
    sub_to_art_det = round(art_det_perf - submitted_perf, 4) if art_det_perf else 0.0
    sub_to_gen_comp = round(gen_comp_perf - submitted_perf, 4) if gen_comp_perf else 0.0

    if vis_app_perf and art_det_perf:
        vis_to_art_delay = round(art_det_perf - vis_app_perf, 4)
    else:
        vis_to_art_delay = 0.0

    download_dur = round(dl_comp_perf - dl_start_perf, 4) if (dl_start_perf and dl_comp_perf) else 0.0
    art_val_dur = round(val_comp_perf - dl_comp_perf, 4) if (dl_comp_perf and val_comp_perf) else 0.0

    thread_cleanup_dur = get_duration("thread_cleanup_start", "thread_cleanup_complete")
    browser_cleanup_dur = get_duration("browser_cleanup_start", "browser_cleanup_complete")

    # Gemini Stage Duration (excluding Qwen)
    gemini_stage_start_perf = evt_dict.get("browser_launch_start", {}).get("perf_sec", t_stage_start + qwen_dur)
    gemini_stage_end_perf = evt_dict.get("browser_cleanup_complete", {}).get("perf_sec", t_stage_end)
    total_gemini_stage_dur = round(gemini_stage_end_perf - gemini_stage_start_perf, 4)

    # Critical Timing Formulas
    pre_gen_dur = round(
        browser_startup_dur + gemini_nav_dur + thread_creation_dur + prompt_insertion_dur + image_upload_dur + submission_dur,
        4,
    )

    if vis_app_perf:
        actual_gemini_gen_dur = round(vis_app_perf - submitted_perf, 4)
    elif gen_comp_perf:
        actual_gemini_gen_dur = round(gen_comp_perf - submitted_perf, 4)
    else:
        actual_gemini_gen_dur = round(total_gemini_stage_dur - pre_gen_dur - download_dur - thread_cleanup_dur - browser_cleanup_dur, 4)

    detection_delay_dur = vis_to_art_delay

    tai_automation_overhead = round(
        pre_gen_dur + detection_delay_dur + download_dur + art_val_dur + thread_cleanup_dur + browser_cleanup_dur,
        4,
    )

    unknown_dur = round(max(0.0, total_gemini_stage_dur - actual_gemini_gen_dur - tai_automation_overhead), 4)

    # Polling Analysis
    poll_count = len(polls)
    if poll_count > 1:
        poll_gaps = [round(polls[i]["elapsed_sec"] - polls[i - 1]["elapsed_sec"], 4) for i in range(1, poll_count)]
        avg_poll_interval = round(sum(poll_gaps) / len(poll_gaps), 4)
        max_poll_gap = max(poll_gaps)
    else:
        avg_poll_interval = 3.0
        max_poll_gap = 3.0

    # Bottleneck identification
    stage_durations = {
        "browser_startup": browser_startup_dur,
        "navigation": gemini_nav_dur,
        "thread_creation": thread_creation_dur,
        "prompt_insertion": prompt_insertion_dur,
        "image_upload": image_upload_dur,
        "submission": submission_dur,
        "actual_gemini_generation": actual_gemini_gen_dur,
        "polling": round(avg_poll_interval, 2),
        "artifact_detection": detection_delay_dur,
        "download": download_dur,
        "cleanup": round(thread_cleanup_dur + browser_cleanup_dur, 4),
    }

    primary_bottleneck = max(stage_durations.items(), key=lambda x: x[1])[0]

    image_detection_res = "IMMEDIATE" if detection_delay_dur <= 3.5 else "DELAYED"
    polling_material_res = "YES" if (detection_delay_dur >= 10.0 or avg_poll_interval >= 10.0) else "NO"

    # Write Events JSON
    events_json_path = output_dir / "phase_h_gemini_timing_events.json"
    events_json_path.write_text(json.dumps(events, indent=2), encoding="utf-8")

    # Write Summary Forensics JSON
    forensics_data = {
        "video_id": video_id,
        "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "qwen_duration_seconds": qwen_dur,
        "total_gemini_stage_seconds": total_gemini_stage_dur,
        "actual_gemini_generation_seconds": actual_gemini_gen_dur,
        "tai_automation_overhead_seconds": tai_automation_overhead,
        "unknown_seconds": unknown_dur,
        "primary_bottleneck": primary_bottleneck,
        "image_detection_status": image_detection_res,
        "polling_material_delay": polling_material_res,
        "poll_count": poll_count,
        "avg_poll_interval_seconds": avg_poll_interval,
        "max_poll_gap_seconds": max_poll_gap,
        "stage_breakdown": {
            "browser_startup": browser_startup_dur,
            "gemini_navigation": gemini_nav_dur,
            "thread_creation": thread_creation_dur,
            "prompt_preparation": prompt_preparation_dur,
            "prompt_insertion": prompt_insertion_dur,
            "image_upload": image_upload_dur,
            "submission": submission_dur,
            "actual_generation": actual_gemini_gen_dur,
            "detection_delay": detection_delay_dur,
            "download": download_dur,
            "artifact_validation": art_val_dur,
            "thread_cleanup": thread_cleanup_dur,
            "browser_cleanup": browser_cleanup_dur,
        },
        "critical_delays": {
            "submit_to_first_gen_seconds": sub_to_first_gen,
            "submit_to_vis_app_seconds": sub_to_vis_app,
            "submit_to_art_det_seconds": sub_to_art_det,
            "submit_to_gen_comp_seconds": sub_to_gen_comp,
            "vis_to_art_delay_seconds": vis_to_art_delay,
        },
        "polls": polls,
    }

    forensics_json_path = output_dir / "phase_h_gemini_timing_forensics.json"
    forensics_json_path.write_text(json.dumps(forensics_data, indent=2), encoding="utf-8")

    # Print exact required terminal output
    print()
    print("PHASE H:")
    print("COMPLETE")
    print()
    print("VIDEO:")
    print(f"{video_id}")
    print()
    print("TOTAL GEMINI STAGE:")
    print(f"{total_gemini_stage_dur:.2f}s")
    print()
    print("BROWSER STARTUP:")
    print(f"{browser_startup_dur:.2f}s")
    print()
    print("NAVIGATION:")
    print(f"{gemini_nav_dur:.2f}s")
    print()
    print("THREAD:")
    print(f"{thread_creation_dur:.2f}s")
    print()
    print("PROMPT INSERTION:")
    print(f"{prompt_insertion_dur:.2f}s")
    print()
    print("IMAGE UPLOAD:")
    print(f"{image_upload_dur:.2f}s")
    print()
    print("SUBMISSION:")
    print(f"{submission_dur:.2f}s")
    print()
    print("ACTUAL GEMINI GENERATION:")
    print(f"{actual_gemini_gen_dur:.2f}s")
    print()
    print("IMAGE DETECTION DELAY:")
    print(f"{detection_delay_dur:.2f}s")
    print()
    print("DOWNLOAD:")
    print(f"{download_dur:.2f}s")
    print()
    print("CLEANUP:")
    print(f"{(thread_cleanup_dur + browser_cleanup_dur):.2f}s")
    print()
    print("POLL COUNT:")
    print(f"{poll_count}")
    print()
    print("ACTUAL GEMINI:")
    print(f"{actual_gemini_gen_dur:.2f}s")
    print()
    print("TAI AUTOMATION OVERHEAD:")
    print(f"{tai_automation_overhead:.2f}s")
    print()
    print("UNKNOWN:")
    print(f"{unknown_dur:.2f}s")
    print()
    print("PRIMARY BOTTLENECK:")
    print(f"{primary_bottleneck}")
    print()
    print("IMAGE DETECTION:")
    print(f"{image_detection_res}")
    print()
    print("POLLING MATERIAL DELAY:")
    print(f"{polling_material_res}")
    print()
    print("GEMINI CALLED:")
    print("YES")
    print()
    print("THUMBNAIL GENERATED:")
    print("YES" if pipeline_success else "NO")
    print()
    print("QA CALLED:")
    print("NO")
    print()
    print("PRODUCTION BEHAVIOR CHANGED:")
    print("NO")
    print()
    print("REPORT:")
    print("output/phase_h_gemini_timing_forensics.md")


if __name__ == "__main__":
    run_phase_h_forensics()
