"""
run_phase13_validation.py
=========================
Executes Phase 13.0 live Gemini generation on Ey_SfwEZPR0 using the pre-composed 1280x720 source image.
"""

import json
from pathlib import Path
import shutil
import sys

from PIL import Image

from modules.config import DEFAULT_COMPOSITION_DIR, PRE_GEMINI_COMPOSITION_ENABLED
from modules.models import AssetManifest, GeminiPromptPackage
from modules.pre_gemini_composition import generate_pre_gemini_composition
from modules.thumbnail_generation_controller import run_controlled_generation


def run_phase13_test():
    video_id = "Ey_SfwEZPR0"
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    pkg_path = root_dir / "data" / "prompt_packages" / f"{video_id}.json"
    manifest_path = root_dir / "data" / "extracted_assets" / video_id / "manifest.json"

    out_dir = root_dir / "output" / "phase13_validation" / "video_1"
    qa_dir = out_dir / "qa"
    out_dir.mkdir(parents=True, exist_ok=True)
    qa_dir.mkdir(parents=True, exist_ok=True)

    # 1. Ensure Pre-Gemini Composition is up to date
    blueprint = None
    if pkg_path.exists():
        pkg = GeminiPromptPackage.model_validate_json(pkg_path.read_text(encoding="utf-8"))
        blueprint = pkg.blueprint

    manifest = None
    if manifest_path.exists():
        manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))

    comp_dir = root_dir / "data" / "compositions" / video_id
    comp_img_path, comp_meta = generate_pre_gemini_composition(
        video_id=video_id,
        source_image_path=src_thumb,
        blueprint=blueprint,
        manifest=manifest,
        output_dir=comp_dir,
    )
    print(f"[Phase 13] Pre-Gemini Composition verified at: {comp_img_path}")
    print(f"[Phase 13] Crop: {comp_meta.crop_rectangle}, HeroRatio: {comp_meta.hero_area_ratio:.4f}")

    # Copy composition to output dir
    shutil.copy2(comp_img_path, out_dir / "source_composition.png")
    shutil.copy2(comp_dir / "composition_metadata.json", out_dir / "composition_metadata.json")

    # 2. Run Controlled Generation with Gemini Web
    print(f"\n[Phase 13] Launching Gemini Web Generation for {video_id}...")
    success, summary = run_controlled_generation(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        prompt_package_path=pkg_path,
        generated_dir=out_dir,
        qa_dir=qa_dir,
        force_refresh=True,
    )

    print("\n" + "=" * 70)
    print("[Phase 13] GENERATION SUMMARY")
    print("=" * 70)
    print(f"Success: {success}")
    print(f"Summary: {json.dumps(summary, indent=2)}")

    # Copy final image to artifact directory
    final_img_path = Path(summary.get("final_image_path", "")) if summary else None
    artifact_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")
    if final_img_path and final_img_path.exists():
        shutil.copy2(final_img_path, artifact_dir / "v1_phase13_final.png")
        shutil.copy2(comp_img_path, artifact_dir / "v1_phase13_pre_composition.png")
        print(f"\nSaved artifacts: v1_phase13_final.png and v1_phase13_pre_composition.png")


if __name__ == "__main__":
    run_phase13_test()
