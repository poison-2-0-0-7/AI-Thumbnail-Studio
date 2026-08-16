"""
evaluate_phase14_1.py
=====================
Normalizes and evaluates the Phase 14.1 generated candidate.
"""

import json
from pathlib import Path
import shutil

from modules.canvas_contract import normalize_candidate_canvas
from modules.models import VideoMetadata
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_qa_checker import run_thumbnail_qa


def main():
    video_id = "Ey_SfwEZPR0"
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    out_dir = root_dir / "output" / "phase14_1_experiment" / video_id
    qa_dir = out_dir / "qa"
    gen_img_path = out_dir / "attempt_001.png"

    print("=" * 70)
    print("PHASE 14.1 EVALUATION")
    print("=" * 70)
    print(f"Generated Image: {gen_img_path}")

    # 1. Normalize Canvas
    success_norm, norm_path, norm_msg = normalize_candidate_canvas(
        image_path=gen_img_path,
        output_path=gen_img_path,
    )
    print(f"Canvas Normalized: {norm_path} (Success: {success_norm}, Message: {norm_msg})")

    pkg_path = out_dir / "autonomous_prompt_package.json"

    # 2. Technical QA
    print("\nRunning Technical QA...")
    tech_qa = run_thumbnail_qa(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        generated_thumbnail_path=norm_path,
        prompt_package_path=pkg_path if pkg_path.exists() else None,
        qa_dir=qa_dir,
    )
    print(f"Technical QA Status: {tech_qa.overall_status}, Score: {tech_qa.scores.overall_score:.1f}/100")

    # 3. Creative QA
    print("\nRunning Creative QA Judge (Qwen3-VL)...")
    meta_path = root_dir / "data" / "metadata" / f"{video_id}.json"
    if meta_path.exists():
        meta = VideoMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
    else:
        meta = VideoMetadata(
            video_id=video_id,
            title="Bike license trial nepal",
            uploader="sunita sapkota",
            uploader_id="@sunitasapkota53",
            channel_id="UCf3qvN5XqGRDRip_SBCjdGg",
            status="success",
            duration=70,
            view_count=70000,
            like_count=200,
        )
    creative_qa = evaluate_thumbnail_creative_quality(
        video_id=video_id,
        candidate_image_path=norm_path,
        source_thumbnail_path=src_thumb,
        video_title=meta.title if meta else "Bike license trial nepal",
        attempt_number=1,
        qa_dir=qa_dir,
    )

    # 4. Copy artifacts
    artifact_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")
    shutil.copy2(norm_path, artifact_dir / "v1_phase14_1_autonomous_final.png")
    shutil.copy2(src_thumb, artifact_dir / "v1_phase14_1_original.jpg")

    summary = {
        "video_id": video_id,
        "technical_score": tech_qa.scores.overall_score,
        "technical_status": tech_qa.overall_status,
        "creative_score": creative_qa.scores.overall_score if creative_qa else None,
        "creative_decision": creative_qa.decision if creative_qa else None,
        "thumbnail_design_type": creative_qa.thumbnail_design_type if creative_qa else None,
        "scores": {
            k: v.score for k, v in creative_qa.scores.__dict__.items() if hasattr(v, "score")
        } if creative_qa else {},
        "actionable_feedback": [
            f"{k}: {v.actionable_fix}" for k, v in creative_qa.scores.__dict__.items() if hasattr(v, "actionable_fix") and v.actionable_fix
        ] if creative_qa else [],
    }

    (out_dir / "experiment_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n" + "=" * 70)
    print("PHASE 14.1 EXPERIMENT RESULTS")
    print("=" * 70)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
