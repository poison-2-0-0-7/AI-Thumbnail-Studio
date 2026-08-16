"""
prepare_phase8_inputs.py
========================
Pre-generation setup for Phase 8 Controlled Production Validation.
"""

import datetime
import json
from pathlib import Path
import shutil

from modules.models import GeminiPromptPackage, RedesignBlueprint
from modules.qwen_thumbnail_prompt import compile_gemini_prompt_from_blueprint


def prepare_video_inputs(video_id: str, folder_name: str):
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    out_dir = root_dir / "output" / "phase8_validation" / folder_name
    out_dir.mkdir(parents=True, exist_ok=True)

    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    dest_thumb = out_dir / "original.jpg"
    shutil.copy2(src_thumb, dest_thumb)

    pkg_path = root_dir / "data" / "prompt_packages" / f"{video_id}.json"
    pkg_data = json.loads(pkg_path.read_text(encoding="utf-8"))

    # Re-compile gemini_prompt using Phase 7.3 compiler
    bp_dict = pkg_data.get("blueprint")
    bp = RedesignBlueprint.model_validate(bp_dict)
    compiled_prompt = compile_gemini_prompt_from_blueprint(bp)
    bp = bp.model_copy(update={"gemini_prompt": compiled_prompt})

    pkg = GeminiPromptPackage(
        video_id=video_id,
        thumbnail_path=str(dest_thumb),
        video_title=bp.source.title,
        model="qwen3-vl:8b-instruct",
        prompt_version="1.1",
        gemini_prompt=compiled_prompt,
        blueprint=bp,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )

    # Save updated prompt package for production controller
    recompiled_pkg_path = out_dir / "prompt_package.json"
    recompiled_pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    # 1. Video Title
    (out_dir / "video_title.txt").write_text(bp.source.title, encoding="utf-8")

    # 2. Qwen Blueprint
    (out_dir / "blueprint.json").write_text(bp.model_dump_json(indent=2), encoding="utf-8")

    # 3. Tier-1 Asset Metadata
    t1_assets = bp.source.tier1_immutable_assets
    (out_dir / "tier1_assets.json").write_text(json.dumps(t1_assets, indent=2), encoding="utf-8")

    # 4. Creative Art Direction
    art_direction = (
        f"Primary Subject: {bp.source.primary_subject}\n"
        f"Recommended Crop: {bp.composition.recommended_crop}\n"
        f"Subject Position: {bp.composition.subject_position}\n"
        f"Subject Scale: {bp.composition.subject_scale}\n"
        f"Safe Text Area: {bp.composition.safe_text_area}\n"
        f"Typography: {bp.typography.headline if bp.typography else 'None'}"
    )
    (out_dir / "creative_art_direction.txt").write_text(art_direction, encoding="utf-8")

    # 5. Preservation Directives
    preservation = (
        f"Preserve People: {bp.preservation.preserve_people}\n"
        f"Preserve Faces: {bp.preservation.preserve_faces}\n"
        f"Preserve Vehicles: {bp.preservation.preserve_vehicles}\n"
        f"Preserve Main Objects: {bp.preservation.preserve_main_objects}\n"
        f"Source Rules:\n" + "\n".join([f" - {r}" for r in bp.preservation.source_immutable_rules])
    )
    (out_dir / "preservation_directives.txt").write_text(preservation, encoding="utf-8")

    print(f"Pre-generation inputs saved successfully for {video_id} in {out_dir}")


if __name__ == "__main__":
    prepare_video_inputs("Ey_SfwEZPR0", "video_1")
    prepare_video_inputs("0EyJaqz8xyw", "video_2")
