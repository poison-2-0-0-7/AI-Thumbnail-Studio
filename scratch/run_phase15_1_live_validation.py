"""
run_phase15_1_live_validation.py
================================
Executes Phase 15.1 live validation on Ey_SfwEZPR0 with coherent hero asset extraction.
"""

import json
from pathlib import Path
import shutil

from modules.models import AssetManifest, GeminiPromptPackage, NativeCompositorParams, VideoMetadata
from modules.native_thumbnail_compositor import compose_native_thumbnail
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_qa_checker import run_thumbnail_qa


def main():
    video_id = "Ey_SfwEZPR0"
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    prompt_pkg_path = root_dir / "data" / "prompt_packages" / f"{video_id}.json"
    manifest_path = root_dir / "data" / "extracted_assets" / video_id / "manifest.json"
    out_dir = root_dir / "data" / "compositions" / video_id
    qa_dir = root_dir / "output" / "phase15_1_validation" / video_id / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print("PHASE 15.1 — COHERENT HERO ASSET COMPOSITION VALIDATION")
    print("=" * 70)

    blueprint = None
    if prompt_pkg_path.exists():
        pkg = GeminiPromptPackage.model_validate_json(prompt_pkg_path.read_text(encoding="utf-8"))
        blueprint = pkg.blueprint
        print("Loaded Qwen RedesignBlueprint.")

    manifest = None
    if manifest_path.exists():
        manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        print(f"Loaded AssetManifest ({len(manifest.assets)} assets).")

    # Native Compositor Parameters
    params = NativeCompositorParams(
        background_mode="BACKGROUND_BLUR",
        background_blur_radius=18.0,
        background_dim_factor=0.78,
        hero_scale_factor=1.0,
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

    # 1. Execute Native Composition
    native_thumb_path, meta = compose_native_thumbnail(
        video_id=video_id,
        source_image_path=src_thumb,
        blueprint=blueprint,
        manifest=manifest,
        params=params,
        output_dir=out_dir,
    )
    print(f"\nNative Thumbnail Composited: {native_thumb_path}")
    print(f"Canvas Dimensions: {meta.canvas_dimensions}")
    print(f"Hero Scale: {meta.hero_scale:.4f}")
    print(f"Background Mode: {meta.background_mode}")
    print(f"Cutout Used: {meta.cutout_used}")
    print(f"Preserved Tier-1: {meta.preserved_tier1_assets}")

    # 2. Technical QA
    print("\nRunning Technical QA...")
    tech_qa = run_thumbnail_qa(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        generated_thumbnail_path=native_thumb_path,
        prompt_package_path=prompt_pkg_path if prompt_pkg_path.exists() else None,
        qa_dir=qa_dir,
    )
    print(f"Technical QA Status: {tech_qa.overall_status}, Score: {tech_qa.scores.overall_score:.1f}/100")

    # 3. Creative QA (Creative Judge)
    print("\nRunning Creative QA Judge (Qwen3-VL)...")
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

    # 4. Copy Artifacts
    artifact_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")
    shutil.copy2(native_thumb_path, artifact_dir / "v1_phase15_1_native_thumbnail.png")

    summary = {
        "video_id": video_id,
        "technical_score": tech_qa.scores.overall_score,
        "technical_status": tech_qa.overall_status,
        "creative_score": creative_qa.overall_score if hasattr(creative_qa, "overall_score") else creative_qa.scores.overall_creative_score,
        "creative_decision": creative_qa.decision if creative_qa else None,
        "thumbnail_design_type": creative_qa.thumbnail_design_type if creative_qa else None,
        "scores": {
            k: v.score for k, v in creative_qa.scores.__dict__.items() if hasattr(v, "score")
        } if creative_qa else {},
        "strengths": creative_qa.strengths if creative_qa else [],
        "issues": [f"{i.issue_type}: {i.description}" for i in creative_qa.issues] if creative_qa else [],
    }

    (qa_dir / "phase15_1_live_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n" + "=" * 70)
    print("PHASE 15.1 LIVE VALIDATION SUMMARY")
    print("=" * 70)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
