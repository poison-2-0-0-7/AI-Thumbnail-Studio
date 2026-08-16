"""
run_phase8_validation.py
========================
Executes full production controller for Video 1 and Video 2 under Phase 8 Controlled Production Validation.
Captures all attempt artifacts, Technical QA, Creative QA, dimensions, corrections, and final output status.
"""

import json
from pathlib import Path
import shutil

from PIL import Image

from modules.models import AssetManifest
from modules.thumbnail_generation_controller import run_controlled_generation


def run_validation_for_video(video_id: str, folder_name: str):
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    val_dir = root_dir / "output" / "phase8_validation" / folder_name
    src_thumb = val_dir / "original.jpg"
    prompt_pkg = val_dir / "prompt_package.json"

    # Check for existing asset manifest in data/extracted_assets/{video_id}/manifest.json if present
    manifest_path = root_dir / "data" / "extracted_assets" / video_id / "manifest.json"
    asset_manifest = None
    if manifest_path.exists():
        try:
            asset_manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    if asset_manifest is None:
        asset_manifest = AssetManifest(
            schema_version="1.0",
            video_id=video_id,
            source_thumbnail_path=str(src_thumb),
            source_thumbnail_hash="hash_val",
            created_at="2026-08-14T00:00:00Z",
            extracted_assets=[],
        )

    gen_dir = val_dir / "generated"
    qa_dir = val_dir / "qa"

    print(f"\n==================================================")
    print(f"RUNNING PRODUCTION CONTROLLER FOR {folder_name.upper()} ({video_id})")
    print(f"==================================================")

    result = run_controlled_generation(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        prompt_package_path=prompt_pkg,
        asset_manifest=asset_manifest,
        generated_dir=gen_dir,
        qa_dir=qa_dir,
        max_attempts=3,
        force_refresh=True,
        dry_run=False,
    )

    # Save summary report in validation folder
    (val_dir / "validation_summary.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")

    # Copy final thumbnail to top level
    if Path(result.final_image_path).exists():
        shutil.copy2(result.final_image_path, val_dir / "final.png")

    print(f"\nCompleted {folder_name} validation execution.")
    print(f"Total Attempts : {result.total_attempts}")
    print(f"Selected Attempt: Attempt {result.selected_attempt}")
    print(f"Final Status   : {result.final_status}")
    print(f"Final Tech Score: {result.final_score:.0f}/100 ({result.final_qa_status})")
    print(f"Final Creative Score: {result.final_creative_score:.1f}/100 ({result.final_creative_decision})")
    print(f"Summary Reason : {result.summary_reason}")

    # Log individual attempts breakdown
    for att in result.attempts:
        att_img = Path(att.output_image_path)
        dims = "N/A"
        if att_img.exists():
            w, h = Image.open(att_img).size
            dims = f"{w}x{h}"
        print(f"\n  Attempt {att.attempt_number}:")
        print(f"    - Image Path : {att.output_image_path}")
        print(f"    - Dimensions : {dims}")
        tech_str = f"{att.qa_score:.0f}/100" if att.qa_score is not None else "N/A"
        creat_str = f"{att.creative_score:.1f}/100" if att.creative_score is not None else "N/A"
        print(f"    - Tech QA    : {att.qa_status} ({tech_str})")
        print(f"    - Creative QA: {att.creative_decision} ({creat_str})")
        print(f"    - Action     : {att.action_taken}")
        print(f"    - Reason     : {att.decision_reason}")
        if att.prompt_correction:
            print(f"    - Correction : {att.prompt_correction.strip()[:150]}...")


if __name__ == "__main__":
    run_validation_for_video("Ey_SfwEZPR0", "video_1")
    run_validation_for_video("0EyJaqz8xyw", "video_2")
