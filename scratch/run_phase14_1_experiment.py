"""
run_phase14_1_experiment.py
===========================
Executes Phase 14.1 Autonomous Creative Redesign on Ey_SfwEZPR0 using Gemini Web.
"""

import json
from pathlib import Path
import shutil
import sys
import time

from PIL import Image

from modules.canvas_contract import normalize_candidate_canvas
from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web
from modules.models import VideoMetadata
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_qa_checker import run_thumbnail_qa


def run_autonomous_experiment():
    video_id = "Ey_SfwEZPR0"
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    out_dir = root_dir / "output" / "phase14_1_experiment" / video_id
    qa_dir = out_dir / "qa"
    out_dir.mkdir(parents=True, exist_ok=True)
    qa_dir.mkdir(parents=True, exist_ok=True)

    video_title = "Bike license trial nepal | trial 8 test | bike trial pass kasari garne | motorcycle trial tips"
    uploader = "sunita sapkota"
    story_context = (
        "Video Context: Real motorcycle driving license 'Figure 8' practical test in Nepal. "
        "A woman rider navigates a black motorcycle through the circular trial course marked by cones and painted lines to pass her license exam."
    )

    # Autonomous Creative Prompt: Gives Gemini full creative director authority without prescribing crop, layout, or colors
    autonomous_prompt = f"""You are the lead Creative Director designing a high-CTR, professional YouTube thumbnail for this video.

VIDEO CONTEXT:
- Title: "{video_title}"
- Channel: "{uploader}"
- Topic: {story_context}

CREATIVE BRIEF & OBJECTIVE:
Design the strongest, most compelling professional YouTube thumbnail possible based on this video.
Do NOT simply output the original photograph with minor tweaks. The result must feel like an intentionally designed, high-impact YouTube thumbnail that commands attention on mobile and desktop feeds.

CREATIVE FREEDOM (You decide all visual design choices):
- Decide what the thumbnail should communicate and which visual moment to emphasize.
- Decide how to compose and frame the scene (feel free to crop aggressively, scale the hero subject, or adjust visual balance).
- Decide the visual hierarchy between the rider, motorcycle, track, and background.
- Decide how to treat the background (simplify, soften, darken, or de-clutter to make the hero pop).
- Decide whether text is useful. If so, choose short, punchy, ultra-readable wording (1-4 words) and place it cleanly where it does not cover faces or key action.
- Decide the lighting, contrast, and color grading to create maximum scroll-stopping visual impact.

AUTHENTICITY & FACTUAL FIDELITY:
- The supplied source photo is the visual truth for the woman rider and black motorcycle. Preserve her authentic face, identity, clothing, and motorcycle likeness.
- Do not invent fake people, different motorcycles, or unrelated fantasy elements. Keep the scene grounded in the authentic license trial event.

CANVAS SPECIFICATION:
- Output MUST be a 16:9 LANDSCAPE YouTube thumbnail canvas (1280x720).
"""

    print("=" * 70)
    print("PHASE 14.1 — AUTONOMOUS CREATIVE GEMINI RECREATION")
    print("=" * 70)
    print(f"Video ID     : {video_id}")
    print(f"Source Image : {src_thumb}")
    print(f"Prompt Length: {len(autonomous_prompt)} characters")
    print("-" * 70)
    print("AUTONOMOUS PROMPT:")
    print(autonomous_prompt)
    print("=" * 70)

    from datetime import datetime, timezone
    from modules.models import GeminiPromptPackage

    # Construct prompt package with autonomous prompt
    pkg_path = out_dir / "autonomous_prompt_package.json"
    pkg = GeminiPromptPackage(
        video_id=video_id,
        thumbnail_path=str(src_thumb),
        video_title=video_title,
        gemini_prompt=autonomous_prompt,
        created_at=datetime.now(timezone.utc).isoformat(),
        has_transcript=True,
    )
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    # 1. Generate via Gemini Web
    gen_img_path = out_dir / "attempt_001.png"
    print("\nLaunching Gemini Web browser automation...")
    success, actual_path, err = generate_thumbnail_via_gemini_web(
        thumbnail_path=src_thumb,
        prompt_package_path=pkg_path,
        output_image_path=gen_img_path,
        asset_reference_mode="source_only",
        max_retries=1,
    )

    if not success or not actual_path or not Path(actual_path).exists():
        print(f"ERROR: Gemini generation failed: {err}")
        return

    print(f"\nGemini successfully generated: {actual_path}")

    # 2. Normalize Canvas Contract (1280x720 16:9)
    actual_path = gen_img_path
    if not actual_path.exists():
        print("ERROR: attempt_001.png does not exist")
        return

    success_norm, norm_path, norm_msg = normalize_candidate_canvas(
        image_path=actual_path,
        output_path=gen_img_path,
    )
    print(f"Canvas Normalized: {norm_path} (Success: {success_norm}, Message: {norm_msg})")

    # 3. Technical QA
    print("\nRunning Technical QA...")
    tech_qa = run_thumbnail_qa(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        generated_thumbnail_path=norm_path,
        blueprint=None,
        output_dir=qa_dir,
    )
    print(f"Technical QA Status: {tech_qa.overall_status}, Score: {tech_qa.scores.overall_score:.1f}/100")

    # 4. Creative QA (Creative Judge)
    print("\nRunning Creative QA Judge...")
    meta = VideoMetadata(
        video_id=video_id,
        title=video_title,
        uploader=uploader,
        status="success",
        duration=70,
        view_count=70000,
        like_count=200,
    )
    creative_qa = evaluate_thumbnail_creative_quality(
        video_id=video_id,
        source_image_path=src_thumb,
        candidate_image_path=norm_path,
        video_metadata=meta,
        attempt_number=1,
    )

    # 5. Copy artifacts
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
    run_autonomous_experiment()
