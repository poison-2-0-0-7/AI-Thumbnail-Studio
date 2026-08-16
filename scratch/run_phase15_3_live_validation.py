"""
run_phase15_3_live_validation.py
================================
Executes Phase 15.3 live validation on Ey_SfwEZPR0 with Clean Background Plate and Alpha Matte.
"""

import json
from pathlib import Path
import shutil

from modules.models import (
    AssetManifest,
    GeminiPromptPackage,
    NativeCompositorParams,
    VideoMetadata,
)
from modules.native_thumbnail_compositor import compose_native_thumbnail
from modules.source_asset_extractor import extract_source_assets
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_qa_checker import run_thumbnail_qa


def main():
    video_id = "Ey_SfwEZPR0"
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    prompt_pkg_path = root_dir / "data" / "prompt_packages" / f"{video_id}.json"
    out_dir = root_dir / "data" / "compositions" / video_id
    qa_dir = root_dir / "output" / "phase15_3_validation" / video_id / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 75)
    print("PHASE 15.3 — CLEAN BACKGROUND PLATE + HERO ALPHA MATTE VALIDATION")
    print("=" * 75)

    blueprint = None
    if prompt_pkg_path.exists():
        pkg = GeminiPromptPackage.model_validate_json(prompt_pkg_path.read_text(encoding="utf-8"))
        blueprint = pkg.blueprint

    # 1. Re-extract source assets with refined corner-pruned GrabCut
    print("\n[Step 1] Extracting Cleaned Hero Asset...")
    manifest = extract_source_assets(
        thumbnail_path=src_thumb,
        blueprint=blueprint,
        video_id=video_id,
        force_refresh=True,
    )
    print(f"Asset extraction complete ({len(manifest.assets)} assets).")

    # 2. Execute Native Composition with Clean Background Plate
    print("\n[Step 2] Compositing Native Thumbnail with Clean Background Plate...")
    params = NativeCompositorParams(
        background_mode="BACKGROUND_BLUR",
        background_blur_radius=18.0,
        background_dim_factor=0.78,
        hero_scale_factor=1.15,
        hero_position_offset=(60, 0),
        headline_text="BIKE LICENSE TRIAL",
        headline_font_name="impact",
        headline_font_size=76,
        headline_color="#FFFFFF",
        stroke_color="#000000",
        stroke_width=5,
        shadow_offset=(5, 5),
        shadow_color="#000000",
        text_placement_anchor="top_right",
        add_text_backing_box=False,
        contrast_factor=1.18,
        brightness_factor=1.03,
        saturation_factor=1.22,
        sharpness_factor=1.30,
        add_vignette=True,
        vignette_strength=0.28,
    )

    native_thumb_path, meta = compose_native_thumbnail(
        video_id=video_id,
        source_image_path=src_thumb,
        blueprint=blueprint,
        manifest=manifest,
        params=params,
        output_dir=out_dir,
    )
    print(f"Native Thumbnail Generated: {native_thumb_path}")
    print(f"Hero Scale: {meta.hero_scale:.4f}, Offset: {params.hero_position_offset}")
    print(f"Background Mode: {meta.background_mode}")
    print(f"Cutout Used: {meta.cutout_used}")

    # 3. Technical QA
    print("\n[Step 3] Running Technical QA Checker...")
    tech_qa = run_thumbnail_qa(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        generated_thumbnail_path=native_thumb_path,
        prompt_package_path=prompt_pkg_path if prompt_pkg_path.exists() else None,
        qa_dir=qa_dir,
    )
    print(f"Technical QA Status: {tech_qa.overall_status}, Score: {tech_qa.scores.overall_score:.1f}/100")

    # 4. Creative QA (Qwen3-VL Judge)
    print("\n[Step 4] Running Creative QA Judge (Qwen3-VL)...")
    meta_path = root_dir / "data" / "metadata" / f"{video_id}.json"
    video_title = "Bike license trial nepal"
    if meta_path.exists():
        vmeta = VideoMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
        video_title = vmeta.title

    creative_qa = evaluate_thumbnail_creative_quality(
        video_id=video_id,
        candidate_image_path=native_thumb_path,
        source_thumbnail_path=src_thumb,
        blueprint=blueprint,
        asset_manifest=manifest,
        video_title=video_title,
        attempt_number=1,
        qa_dir=qa_dir,
    )

    score = creative_qa.scores.overall_creative_score if creative_qa else 0.0
    print(f"\nCreative QA Complete: Score = {score:.2f}/100 (Decision: {creative_qa.decision})")

    # 5. Copy validation images to artifacts directory
    art_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")
    clean_bg_plate_path = out_dir / "clean_background_plate.png"
    if clean_bg_plate_path.exists():
        shutil.copy2(clean_bg_plate_path, art_dir / "v1_phase15_3_clean_background_plate.png")
    shutil.copy2(native_thumb_path, art_dir / "v1_phase15_3_native_thumbnail.png")
    cutout_src = root_dir / "data" / "extracted_assets" / video_id / "tier1" / "interaction_001.png"
    if cutout_src.exists():
        shutil.copy2(cutout_src, art_dir / "v1_phase15_3_hero_cutout.png")

    summary = {
        "video_id": video_id,
        "hero_scale": params.hero_scale_factor,
        "hero_offset": params.hero_position_offset,
        "background_mode": params.background_mode,
        "technical_qa_score": tech_qa.scores.overall_score,
        "technical_qa_status": tech_qa.overall_status,
        "creative_qa_score": score,
        "creative_decision": creative_qa.decision if creative_qa else None,
        "scores": {
            k: v.score for k, v in creative_qa.scores.__dict__.items() if hasattr(v, "score")
        } if creative_qa else {},
    }
    (qa_dir / "phase15_3_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n" + "=" * 75)
    print("PHASE 15.3 VALIDATION SUMMARY")
    print("=" * 75)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
