"""
run_phase19_batch_validation.py
===============================
Phase 19.0 — 10-Video Blind Production Validation.

Executes the unmodified Phase 18 production pipeline on 10 diverse videos:
1. 0EyJaqz8xyw (Automotive / Parking crash)
2. Ey_SfwEZPR0 (Action / Motorcycle Figure-8 trial)
3. 2zC2viCb_Ck (Action / Fun field game)
4. eWzsmjA1vOo (Vlog / Grocery shopping shock bill)
5. vIWkN-2J0ic (Vlog / Calisthenics transformation)
6. I-bnBd5lCew (Tutorial / Forearms & wrist workout)
7. O0Y-oLarao4 (Tutorial / V-Taper home workout)
8. k9Tdx6ddOPQ (Miscellaneous / Acoustic music cover)
9. dQw4w9WgXcQ (Miscellaneous / 80s music performance)
10. jNQXAC9IVRw (Vlog / Zoo travel landmark)

Saves all outputs to output/phase19_validation/<video_id>/ and copies to brain artifacts.
"""

import json
from pathlib import Path
import shutil
import time
from typing import Dict, List

from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    STRATEGY_GEMINI_AUTONOMOUS,
)
from modules.csv_reader import Creator
from modules.models import ControllerExecutionResult, GeminiPromptPackage, VideoMetadata
from modules.qwen_thumbnail_prompt import process_qwen_prompt
from modules.source_asset_extractor import extract_source_assets
from modules.thumbnail_downloader import process_thumbnail
from modules.thumbnail_generation_controller import run_controlled_generation
from modules.youtube_metadata import process_video


TEST_VIDEOS: List[Dict[str, str]] = [
    {
        "video_id": "0EyJaqz8xyw",
        "category": "Automotive / Incident",
        "url": "https://www.youtube.com/watch?v=0EyJaqz8xyw",
    },
    {
        "video_id": "Ey_SfwEZPR0",
        "category": "Action / Driving Trial",
        "url": "https://www.youtube.com/watch?v=Ey_SfwEZPR0",
    },
    {
        "video_id": "2zC2viCb_Ck",
        "category": "Action / Sports Field Game",
        "url": "https://www.youtube.com/watch?v=2zC2viCb_Ck",
    },
    {
        "video_id": "eWzsmjA1vOo",
        "category": "Vlog / Lifestyle",
        "url": "https://www.youtube.com/watch?v=eWzsmjA1vOo",
    },
    {
        "video_id": "vIWkN-2J0ic",
        "category": "Vlog / Fitness Journey",
        "url": "https://www.youtube.com/watch?v=vIWkN-2J0ic",
    },
    {
        "video_id": "I-bnBd5lCew",
        "category": "Tutorial / Fitness",
        "url": "https://www.youtube.com/watch?v=I-bnBd5lCew",
    },
    {
        "video_id": "O0Y-oLarao4",
        "category": "Tutorial / Educational Workout",
        "url": "https://www.youtube.com/watch?v=O0Y-oLarao4",
    },
    {
        "video_id": "k9Tdx6ddOPQ",
        "category": "Miscellaneous / Acoustic Cover",
        "url": "https://www.youtube.com/watch?v=k9Tdx6ddOPQ",
    },
    {
        "video_id": "dQw4w9WgXcQ",
        "category": "Miscellaneous / Music Video",
        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    },
    {
        "video_id": "jNQXAC9IVRw",
        "category": "Vlog / Landmark Travel",
        "url": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
    },
]


def run_single_video(item: Dict[str, str], root_dir: Path, artifacts_dir: Path) -> Dict:
    v_id = item["video_id"]
    cat = item["category"]
    url = item["url"]

    print("\n" + "=" * 80)
    print(f"PROCESSING [{cat}] VIDEO: {v_id} ({url})")
    print("=" * 80)

    out_dir = root_dir / "output" / "phase19_validation" / v_id
    out_dir.mkdir(parents=True, exist_ok=True)
    pkg_dir = root_dir / "data" / "prompt_packages"
    manifest_dir = root_dir / "data" / "extracted_assets"

    t0 = time.perf_counter()

    # 1. Metadata
    creator = Creator(email=f"{v_id}@example.com", video_url=url)
    metadata: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
    print(f"[{v_id}] Title: '{metadata.title}' (Uploader: {metadata.uploader})")

    # 2. Thumbnail
    thumb_data = process_thumbnail(metadata)
    src_thumb = Path(thumb_data.thumbnail_path)

    # 3. Qwen Prompt Package
    prompt_pkg: GeminiPromptPackage = process_qwen_prompt(thumb_data, force_refresh=False, package_dir=pkg_dir)
    print(f"[{v_id}] Qwen Blueprint primary subject: '{prompt_pkg.blueprint.source.primary_subject if prompt_pkg.blueprint else 'N/A'}'")

    # 4. Asset Manifest (Background indexing)
    manifest = extract_source_assets(
        thumbnail_path=src_thumb,
        blueprint=prompt_pkg.blueprint,
        video_id=v_id,
        force_refresh=False,
        assets_dir=manifest_dir,
    )

    # 5. Execute Controlled Generation with GEMINI_AUTONOMOUS
    res: ControllerExecutionResult = run_controlled_generation(
        video_id=v_id,
        source_thumbnail_path=src_thumb,
        prompt_package_path=pkg_dir / f"{v_id}.json",
        asset_manifest=manifest,
        assets_dir=manifest_dir,
        generated_dir=out_dir / "generated",
        qa_dir=out_dir / "qa",
        browser_profile_dir=DEFAULT_BROWSER_PROFILE_DIR,
        debug_dir=DEFAULT_GEMINI_DEBUG_DIR,
        max_attempts=2,
        force_refresh=True,
        dry_run=False,
        headless=False,
        minimize_window=True,
        pipeline_strategy=STRATEGY_GEMINI_AUTONOMOUS,
    )

    dur = round(time.perf_counter() - t0, 2)
    print(f"[{v_id}] Controller Complete in {dur}s: Status={res.final_status}, TechQA={res.final_score:.1f}, CreativeQA={res.final_creative_score if res.final_creative_score is not None else 0.0:.1f} ({res.final_creative_decision})")

    # Copy files
    shutil.copy2(src_thumb, out_dir / "01_original.jpg")
    shutil.copy2(src_thumb, artifacts_dir / f"phase19_{v_id}_original.jpg")
    if Path(res.final_image_path).exists():
        shutil.copy2(res.final_image_path, out_dir / "02_final_thumbnail.png")
        shutil.copy2(res.final_image_path, artifacts_dir / f"phase19_{v_id}_final.png")

    summary_entry = {
        "video_id": v_id,
        "category": cat,
        "title": metadata.title,
        "attempts": res.total_attempts,
        "selected_attempt": res.selected_attempt,
        "technical_qa_score": res.final_score,
        "technical_qa_status": res.final_qa_status,
        "creative_qa_score": res.final_creative_score,
        "creative_decision": res.final_creative_decision,
        "thumbnail_design_type": res.final_design_type,
        "final_status": res.final_status,
        "final_image_path": res.final_image_path,
        "duration_seconds": dur,
        "attempts_detail": [a.model_dump() for a in res.attempts],
    }

    (out_dir / "video_summary.json").write_text(json.dumps(summary_entry, indent=2), encoding="utf-8")
    return summary_entry


def main():
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    artifacts_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")
    master_out_dir = root_dir / "output" / "phase19_validation"
    master_out_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 80)
    print("PHASE 19.0 — 10-VIDEO BLIND PRODUCTION VALIDATION RUN")
    print(f"Total Videos: {len(TEST_VIDEOS)}")
    print("=" * 80)

    results = []
    t_start = time.perf_counter()

    for idx, item in enumerate(TEST_VIDEOS, 1):
        print(f"\n>>> VIDEO {idx}/{len(TEST_VIDEOS)}: {item['video_id']} ({item['category']})")
        try:
            entry = run_single_video(item, root_dir, artifacts_dir)
            results.append(entry)
        except Exception as exc:
            print(f"ERROR on {item['video_id']}: {exc}")
            results.append({
                "video_id": item["video_id"],
                "category": item["category"],
                "error": str(exc),
                "final_status": "FATAL_ERROR",
            })

    total_dur = round(time.perf_counter() - t_start, 2)
    master_summary = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_videos": len(TEST_VIDEOS),
        "total_duration_seconds": total_dur,
        "results": results,
    }

    (master_out_dir / "phase19_10_videos_master_summary.json").write_text(
        json.dumps(master_summary, indent=2), encoding="utf-8"
    )

    print("\n" + "=" * 80)
    print("PHASE 19.0 BATCH RUN FINISHED")
    print(f"Total Time: {total_dur}s ({total_dur / 60:.1f} min)")
    print("=" * 80)


if __name__ == "__main__":
    main()
