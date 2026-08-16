"""
run_phase11_validation.py
=========================
Phase 11 Live Creative Validation runner for Video 1 (Ey_SfwEZPR0) and Video 2 (0EyJaqz8xyw).

1. Re-runs Qwen prompt compiler to produce fresh Phase 10 blueprints and concise prompts.
2. Executes live Gemini Web controlled generation pipeline via run_controlled_generation with creative_escalation_mode=True.
3. Captures all attempt images, actual dimensions, prompt lengths, Technical QA reports, Creative QA reports, and escalation triggers.
4. Saves full validation artifacts to output/phase11_validation/video_1 and output/phase11_validation/video_2.
"""

import datetime
import json
from pathlib import Path
import shutil

from PIL import Image

from modules.config import DEFAULT_EXTRACTED_ASSETS_DIR
from modules.models import AssetManifest
from modules.qwen_thumbnail_prompt import generate_gemini_prompt
from modules.thumbnail_generation_controller import run_controlled_generation


def prepare_and_run_video(video_id: str, folder_name: str, title: str):
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    phase8_dir = root_dir / "output" / "phase8_validation" / folder_name
    val_dir = root_dir / "output" / "phase11_validation" / folder_name
    val_dir.mkdir(parents=True, exist_ok=True)

    src_thumb = val_dir / "original.jpg"
    if not src_thumb.exists() and (phase8_dir / "original.jpg").exists():
        shutil.copy2(phase8_dir / "original.jpg", src_thumb)

    # Check for existing asset manifest in data/extracted_assets/{video_id}/manifest.json if present
    manifest_path = DEFAULT_EXTRACTED_ASSETS_DIR / video_id / "manifest.json"
    asset_manifest = None
    if manifest_path.exists():
        try:
            asset_manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
            print(f"Loaded asset manifest for {video_id} with {len(asset_manifest.assets)} assets.")
        except Exception as e:
            print(f"Failed to parse manifest for {video_id}: {e}")

    # Step 1: Generate fresh Phase 10 prompt package via Qwen
    print(f"\n==================================================")
    print(f"STEP 1: GENERATING PHASE 10 QWEN BLUEPRINT & PROMPT FOR {video_id}")
    print(f"==================================================")
    prompt_pkg = generate_gemini_prompt(
        thumbnail_path=src_thumb,
        video_title=title,
        video_id=video_id,
        package_dir=val_dir,
        force_refresh=True,
    )
    prompt_pkg_path = val_dir / f"{video_id}.json"
    prompt_pkg_path.write_text(prompt_pkg.model_dump_json(indent=2), encoding="utf-8")
    print(f"Generated prompt package: {prompt_pkg_path}")
    print(f"Prompt length: {len(prompt_pkg.gemini_prompt)} chars")
    print(f"Prompt content:\n{prompt_pkg.gemini_prompt}\n")

    # Step 2: Execute live controlled generation pipeline
    print(f"\n==================================================")
    print(f"STEP 2: RUNNING LIVE CONTROLLED GENERATION FOR {folder_name.upper()} ({video_id})")
    print(f"==================================================")
    gen_dir = val_dir / "generated"
    qa_dir = val_dir / "qa"
    gen_dir.mkdir(parents=True, exist_ok=True)
    qa_dir.mkdir(parents=True, exist_ok=True)

    result = run_controlled_generation(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        prompt_package_path=prompt_pkg_path,
        asset_manifest=asset_manifest,
        generated_dir=gen_dir,
        qa_dir=qa_dir,
        max_attempts=3,
        force_refresh=True,
        dry_run=False,
        creative_escalation_mode=True,
    )

    # Save summary report
    summary_path = val_dir / "validation_summary.json"
    summary_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")

    # Copy final thumbnail to top level
    if Path(result.final_image_path).exists():
        shutil.copy2(result.final_image_path, val_dir / "final.png")

    print(f"\n==================================================")
    print(f"VALIDATION EXECUTION SUMMARY FOR {video_id}")
    print(f"==================================================")
    print(f"Total Attempts : {result.total_attempts}")
    print(f"Selected Attempt: Attempt {result.selected_attempt}")
    print(f"Final Status   : {result.final_status}")
    print(f"Final Tech Score: {result.final_score:.0f}/100 ({result.final_qa_status})")
    creat_score_str = f"{result.final_creative_score:.1f}/100" if result.final_creative_score is not None else "N/A"
    print(f"Final Creative Score: {creat_score_str} ({result.final_creative_decision})")
    print(f"Design Type    : {result.final_design_type}")
    print(f"Summary Reason : {result.summary_reason}")

    # Inspect all attempt records
    for att in result.attempts:
        att_img = Path(att.output_image_path)
        dims = "N/A"
        if att_img.exists():
            w, h = Image.open(att_img).size
            dims = f"{w}x{h}"
        tech_str = f"{att.qa_score:.0f}/100" if att.qa_score is not None else "N/A"
        creat_str = f"{att.creative_score:.1f}/100" if att.creative_score is not None else "N/A"
        prompt_len = len(Path(att.prompt_package_path).read_text(encoding="utf-8")) if Path(att.prompt_package_path).exists() else "N/A"
        print(f"\n  [Attempt {att.attempt_number}]")
        print(f"    - Image Path : {att.output_image_path} ({dims})")
        print(f"    - Tech QA    : {att.qa_status} ({tech_str})")
        print(f"    - Creative QA: {att.creative_decision} ({creat_str})")
        print(f"    - Design Type: {att.thumbnail_design_type}")
        print(f"    - Action     : {att.action_taken}")
        print(f"    - Reason     : {att.decision_reason}")
        print(f"    - Failures   : {att.failure_categories}")
        if att.prompt_correction:
            print(f"    - Correction Directive: {att.prompt_correction[:120]}...")


if __name__ == "__main__":
    print("Starting Phase 11 Live Creative Validation...")
    prepare_and_run_video(
        video_id="Ey_SfwEZPR0",
        folder_name="video_1",
        title="Bike license trial nepal | trial 8 test | bike trial pass kasari garne | motorcycle trial tips",
    )
    prepare_and_run_video(
        video_id="0EyJaqz8xyw",
        folder_name="video_2",
        title="Accident in Nepal motorcycle trial track",
    )
    print("\nPhase 11 Live Creative Validation completed for both videos.")
