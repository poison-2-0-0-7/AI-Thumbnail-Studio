"""
inspect_phase12_visuals.py
==========================
Generates and inspects Pre-Gemini compositions for Video 1 (Ey_SfwEZPR0) and Video 2 (0EyJaqz8xyw).
"""

import json
from pathlib import Path
import shutil

from PIL import Image

from modules.models import AssetManifest, GeminiPromptPackage
from modules.pre_gemini_composition import generate_pre_gemini_composition


def inspect_video(video_id: str, folder_name: str):
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    val_dir = root_dir / "output" / "phase11_validation" / folder_name
    src_thumb = val_dir / "original.jpg"

    pkg_path = val_dir / f"{video_id}.json"
    manifest_path = root_dir / "data" / "extracted_assets" / video_id / "manifest.json"

    blueprint = None
    if pkg_path.exists():
        try:
            pkg = GeminiPromptPackage.model_validate_json(pkg_path.read_text(encoding="utf-8"))
            blueprint = pkg.blueprint
        except Exception as e:
            print(f"Failed to load package: {e}")

    manifest = None
    if manifest_path.exists():
        try:
            manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"Failed to load manifest: {e}")

    out_dir = root_dir / "data" / "compositions" / video_id
    comp_img, meta = generate_pre_gemini_composition(
        video_id=video_id,
        source_image_path=src_thumb,
        blueprint=blueprint,
        manifest=manifest,
        output_dir=out_dir,
    )

    # Copy to artifact directory for inspection
    artifact_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")
    v_prefix = "v1" if folder_name == "video_1" else "v2"
    shutil.copy2(comp_img, artifact_dir / f"{v_prefix}_phase12_composition.png")

    print(f"\n==================================================")
    print(f"PRE-GEMINI COMPOSITION FOR {folder_name.upper()} ({video_id})")
    print(f"==================================================")
    print(f"Source Dimensions : {meta.source_dimensions}")
    print(f"Crop Rectangle    : {meta.crop_rectangle} (w={meta.crop_rectangle[2]-meta.crop_rectangle[0]}, h={meta.crop_rectangle[3]-meta.crop_rectangle[1]})")
    print(f"Output Dimensions : {meta.output_dimensions}")
    print(f"Hero BBox         : {meta.hero_bbox}")
    print(f"Hero Area Ratio   : {meta.hero_area_ratio:.4f}")
    print(f"Preserved Tier 1  : {meta.preserved_tier1_assets}")
    print(f"Removed Tier 3    : {meta.removed_tier3_regions}")
    print(f"Negative Space    : {meta.negative_space_region}")
    print(f"Composition Status: {meta.composition_status}")
    print(f"Composition Path  : {meta.composition_path}")


if __name__ == "__main__":
    inspect_video("Ey_SfwEZPR0", "video_1")
    inspect_video("0EyJaqz8xyw", "video_2")
