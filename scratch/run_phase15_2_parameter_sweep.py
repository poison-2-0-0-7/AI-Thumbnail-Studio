"""
run_phase15_2_parameter_sweep.py
================================
Executes Phase 15.2 parameter sweep for Hero Scale and Composition Optimization on Ey_SfwEZPR0.
"""

import json
from pathlib import Path
import shutil
import time

from PIL import Image

from modules.models import (
    AssetManifest,
    GeminiPromptPackage,
    NativeCompositorParams,
    VideoMetadata,
)
from modules.native_thumbnail_compositor import compose_native_thumbnail
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality


def main():
    video_id = "Ey_SfwEZPR0"
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    prompt_pkg_path = root_dir / "data" / "prompt_packages" / f"{video_id}.json"
    manifest_path = root_dir / "data" / "extracted_assets" / video_id / "manifest.json"
    opt_dir = root_dir / "data" / "compositions" / video_id / "optimization"
    qa_dir = root_dir / "output" / "phase15_2_validation" / video_id / "qa"
    opt_dir.mkdir(parents=True, exist_ok=True)
    qa_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 75)
    print("PHASE 15.2 — HERO SCALE + COMPOSITION PARAMETER SWEEP")
    print("=" * 75)

    blueprint = None
    if prompt_pkg_path.exists():
        pkg = GeminiPromptPackage.model_validate_json(prompt_pkg_path.read_text(encoding="utf-8"))
        blueprint = pkg.blueprint

    manifest = None
    if manifest_path.exists():
        manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))

    meta_path = root_dir / "data" / "metadata" / f"{video_id}.json"
    video_title = "Bike license trial nepal"
    if meta_path.exists():
        vmeta = VideoMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
        video_title = vmeta.title

    # Define candidate sweep configurations
    configurations = [
        {
            "id": "cand_01_baseline",
            "name": "Scale 1.00 (Baseline) + Center-Left",
            "scale": 1.00,
            "offset": (0, 0),
            "bg_mode": "BACKGROUND_BLUR",
            "font_size": 76,
        },
        {
            "id": "cand_02_scale_115",
            "name": "Scale 1.15 + Offset (+60px, 0)",
            "scale": 1.15,
            "offset": (60, 0),
            "bg_mode": "BACKGROUND_BLUR",
            "font_size": 76,
        },
        {
            "id": "cand_03_scale_130",
            "name": "Scale 1.30 + Offset (+120px, 10px)",
            "scale": 1.30,
            "offset": (120, 10),
            "bg_mode": "BACKGROUND_BLUR",
            "font_size": 78,
        },
        {
            "id": "cand_04_scale_145",
            "name": "Scale 1.45 + Offset (+150px, 15px)",
            "scale": 1.45,
            "offset": (150, 15),
            "bg_mode": "BACKGROUND_BLUR",
            "font_size": 80,
        },
        {
            "id": "cand_05_scale_130_darken",
            "name": "Scale 1.30 + Offset (+120px, 10px) + Darken BG",
            "scale": 1.30,
            "offset": (120, 10),
            "bg_mode": "BACKGROUND_DARKEN",
            "font_size": 78,
        },
        {
            "id": "cand_06_scale_130_original",
            "name": "Scale 1.30 + Offset (+120px, 10px) + Original BG",
            "scale": 1.30,
            "offset": (120, 10),
            "bg_mode": "BACKGROUND_ORIGINAL",
            "font_size": 78,
        },
    ]

    results = []
    artifact_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")

    for i, cfg in enumerate(configurations, 1):
        cand_id = cfg["id"]
        cand_out_dir = opt_dir / cand_id
        cand_out_dir.mkdir(parents=True, exist_ok=True)

        params = NativeCompositorParams(
            background_mode=cfg["bg_mode"],
            background_blur_radius=18.0,
            background_dim_factor=0.78,
            hero_scale_factor=cfg["scale"],
            hero_position_offset=cfg["offset"],
            headline_text="BIKE LICENSE TRIAL",
            headline_font_name="impact",
            headline_font_size=cfg["font_size"],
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

        # 1. Render Candidate
        print(f"\n[{i}/{len(configurations)}] Rendering {cfg['name']}...")
        img_path, meta = compose_native_thumbnail(
            video_id=video_id,
            source_image_path=src_thumb,
            blueprint=blueprint,
            manifest=manifest,
            params=params,
            output_dir=cand_out_dir,
        )

        # Copy candidate image to artifact directory for inspection
        cand_art_path = artifact_dir / f"v1_phase15_2_{cand_id}.png"
        shutil.copy2(img_path, cand_art_path)

        # 2. Run Creative QA Judge
        cand_qa_dir = qa_dir / cand_id
        cand_qa_dir.mkdir(parents=True, exist_ok=True)
        print(f"  Evaluating with Creative QA Judge...")
        creative_qa = evaluate_thumbnail_creative_quality(
            video_id=video_id,
            candidate_image_path=img_path,
            source_thumbnail_path=src_thumb,
            blueprint=blueprint,
            asset_manifest=manifest,
            video_title=video_title,
            attempt_number=i,
            qa_dir=cand_qa_dir,
        )

        score = creative_qa.scores.overall_creative_score if creative_qa else 0.0
        print(f"  Creative QA Score: {score:.2f}/100 (Decision: {creative_qa.decision})")

        rec = {
            "candidate_id": cand_id,
            "name": cfg["name"],
            "hero_scale": cfg["scale"],
            "hero_offset": cfg["offset"],
            "background_mode": cfg["bg_mode"],
            "hero_effective_scale": meta.hero_scale,
            "creative_score": score,
            "decision": creative_qa.decision if creative_qa else "ERROR",
            "scores": {
                k: v.score for k, v in creative_qa.scores.__dict__.items() if hasattr(v, "score")
            } if creative_qa else {},
            "image_path": str(img_path),
        }
        results.append(rec)

    # Save summary
    summary_path = opt_dir / "parameter_sweep_summary.json"
    summary_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print("\n" + "=" * 75)
    print("PHASE 15.2 PARAMETER SWEEP SUMMARY")
    print("=" * 75)
    sorted_results = sorted(results, key=lambda x: x["creative_score"], reverse=True)
    for r in sorted_results:
        print(f"Candidate: {r['candidate_id']:<25} | Score: {r['creative_score']:>5.2f} | Scale: {r['hero_scale']:>4.2f} | Offset: {str(r['hero_offset']):<10} | BG: {r['background_mode']}")
    print("=" * 75)


if __name__ == "__main__":
    main()
