"""
run_phase18_live_validation.py
==============================
Live Production Validation of Phase 18.0 Integration on Ey_SfwEZPR0.

Executes the integrated production pipeline with:
- Strategy: GEMINI_AUTONOMOUS (default primary)
- Input: Original thumbnail + verified title + transcript + Qwen understanding
- Full Technical QA & Creative QA
- Saves all artifacts to output/phase18_live_validation/
"""

import datetime
import json
from pathlib import Path
import shutil
import time

from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
    STRATEGY_GEMINI_AUTONOMOUS,
)
from modules.models import ControllerExecutionResult, GeminiPromptPackage, VideoMetadata
from modules.qwen_thumbnail_prompt import process_qwen_prompt
from modules.source_asset_extractor import extract_source_assets
from modules.thumbnail_downloader import process_thumbnail
from modules.thumbnail_generation_controller import run_controlled_generation
from modules.youtube_metadata import process_video
from modules.csv_reader import Creator


def main():
    video_id = "Ey_SfwEZPR0"
    video_url = "https://www.youtube.com/watch?v=Ey_SfwEZPR0"
    creator_email = "Test@gmail.com"

    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    out_dir = root_dir / "output" / "phase18_live_validation" / video_id
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")

    print("=" * 80)
    print("PHASE 18.0 — LIVE PRODUCTION VALIDATION ON Ey_SfwEZPR0")
    print("=" * 80)

    # 1. Metadata Extractor
    creator = Creator(email=creator_email, video_url=video_url)
    metadata: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
    print(f"Metadata: Title='{metadata.title}', Uploader='{metadata.uploader}'")

    # 2. Thumbnail Downloader
    thumb_data = process_thumbnail(metadata)
    src_thumb = Path(thumb_data.thumbnail_path)
    print(f"Source Thumbnail: {src_thumb}")

    # 3. Qwen Prompt & Blueprint
    pkg_dir = root_dir / "data" / "prompt_packages"
    prompt_pkg: GeminiPromptPackage = process_qwen_prompt(thumb_data, force_refresh=False, package_dir=pkg_dir)
    print(f"Qwen Blueprint: PrimarySubject='{prompt_pkg.blueprint.source.primary_subject if prompt_pkg.blueprint else 'N/A'}'")

    # 4. Asset Extraction
    manifest_dir = root_dir / "data" / "extracted_assets"
    manifest = extract_source_assets(
        thumbnail_path=src_thumb,
        blueprint=prompt_pkg.blueprint,
        video_id=video_id,
        force_refresh=False,
        assets_dir=manifest_dir,
    )
    print(f"Asset Manifest: {len(manifest.assets)} assets")

    # 5. Execute Phase 18 Controlled Generation with GEMINI_AUTONOMOUS strategy
    t0 = time.perf_counter()
    res: ControllerExecutionResult = run_controlled_generation(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        prompt_package_path=pkg_dir / f"{video_id}.json",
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

    print("\n" + "=" * 80)
    print("PHASE 18.0 LIVE CONTROLLER EXECUTION COMPLETE")
    print("=" * 80)
    print(f"Final Status: {res.final_status}")
    print(f"Final Tech QA: {res.final_score:.1f}/100 ({res.final_qa_status})")
    print(f"Final Creative QA: {res.final_creative_score:.1f}/100 ({res.final_creative_decision}) [{res.final_design_type}]")
    print(f"Final Image: {res.final_image_path}")
    print(f"Duration: {dur}s")

    # Save and export artifacts
    shutil.copy2(src_thumb, out_dir / "01_original.jpg")
    if Path(res.final_image_path).exists():
        shutil.copy2(res.final_image_path, out_dir / "02_final_integrated_thumbnail.png")
        shutil.copy2(res.final_image_path, artifacts_dir / "v1_phase18_integrated_thumbnail.png")
        shutil.copy2(src_thumb, artifacts_dir / "v1_phase18_original.jpg")

    summary = {
        "video_id": video_id,
        "strategy": STRATEGY_GEMINI_AUTONOMOUS,
        "duration_seconds": dur,
        "final_status": res.final_status,
        "technical_qa_score": res.final_score,
        "technical_qa_status": res.final_qa_status,
        "creative_qa_score": res.final_creative_score,
        "creative_decision": res.final_creative_decision,
        "thumbnail_design_type": res.final_design_type,
        "summary_reason": res.summary_reason,
        "final_image_path": res.final_image_path,
        "attempts": [a.model_dump() for a in res.attempts],
    }
    (out_dir / "phase18_execution_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
