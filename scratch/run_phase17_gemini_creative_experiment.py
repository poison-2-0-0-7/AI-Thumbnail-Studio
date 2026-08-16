"""
run_phase17_gemini_creative_experiment.py
=========================================
Phase 17.0 — Gemini Creative Redesign Engine Controlled Experiment.

Tests autonomous creative decision-making by Gemini using:
1. Original YouTube thumbnail (Ey_SfwEZPR0.jpg)
2. Verified YouTube title
3. YouTube captions/transcript & story context
4. Qwen visual understanding

Gemini acts as the Creative Director with zero prescribed composition/crop/typography constraints.
"""

import datetime
import json
from pathlib import Path
import shutil
import time

from modules.canvas_contract import normalize_candidate_canvas
from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web
from modules.models import (
    GeminiPromptPackage,
    VideoMetadata,
)
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_qa_checker import run_thumbnail_qa


def main():
    video_id = "Ey_SfwEZPR0"
    root_dir = Path("D:/Afsar/app development/AI Thumbnail Studio")
    exp_dir = root_dir / "data" / "gemini_creative_experiment" / video_id
    exp_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")

    src_thumb = root_dir / "data" / "thumbnails" / f"{video_id}.jpg"
    meta_path = root_dir / "data" / "metadata" / f"{video_id}.json"
    pkg_path = root_dir / "data" / "prompt_packages" / f"{video_id}.json"

    print("=" * 80)
    print("PHASE 17.0 — GEMINI CREATIVE REDESIGN ENGINE EXPERIMENT")
    print("=" * 80)

    # 1. Load Verified Input Context
    title = "Bike license trial nepal | trial 8 test | bike trial pass kasari garne | motorcycle trial tips"
    uploader = "sunita sapkota"
    if meta_path.exists():
        vmeta = VideoMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
        title = vmeta.title or title
        uploader = vmeta.uploader or uploader

    blueprint = None
    if pkg_path.exists():
        base_pkg = GeminiPromptPackage.model_validate_json(pkg_path.read_text(encoding="utf-8"))
        blueprint = base_pkg.blueprint

    input_context = {
        "video_id": video_id,
        "source_thumbnail_path": str(src_thumb),
        "verified_title": title,
        "uploader": uploader,
        "story_context": (
            "Video is an authentic guide and live demonstration of passing the motorcycle "
            "driving license trial test in Nepal, specifically navigating the Figure-8 obstacle track "
            "without touching ground or hitting boundary cones."
        ),
        "qwen_visual_understanding": {
            "primary_subject": blueprint.source.primary_subject if blueprint else "Woman rider on black motorcycle",
            "important_objects": blueprint.source.important_objects if blueprint else ["motorcycle", "orange traffic cones", "yellow circular course"],
            "environment": blueprint.source.important_environment if blueprint else ["gravel test ground", "stone wall with green vegetation"],
        },
    }
    (exp_dir / "input_context.json").write_text(json.dumps(input_context, indent=2), encoding="utf-8")
    if blueprint:
        (exp_dir / "qwen_blueprint.json").write_text(blueprint.model_dump_json(indent=2), encoding="utf-8")

    # 2. Compile Autonomous Creative Prompt for Gemini
    gemini_creative_prompt = (
        "You are an expert professional YouTube thumbnail designer.\n\n"
        "==================================================\n"
        "VIDEO CONTEXT & FACTUAL METADATA\n"
        "==================================================\n"
        f"Video Title: {title}\n"
        "Channel / Topic: Motorcycle driving license trial test (Nepal Figure-8 obstacle course demonstration)\n\n"
        "Visual Subject from Source Reference:\n"
        "- Primary Subject: A woman rider with dark hair tied back in a bun, wearing a pink top and patterned pants, seated on a black motorcycle.\n"
        "- Key Objects: The black commuter motorcycle, orange traffic cones, and the yellow painted circular figure-8 course markings on the pavement.\n"
        "- Scene Context: Authentic outdoor motorcycle driving test center with asphalt/gravel course and stone boundary wall.\n\n"
        "==================================================\n"
        "YOUR CREATIVE OBJECTIVE\n"
        "==================================================\n"
        "Study the supplied original thumbnail together with the verified video title and context.\n\n"
        "First understand what the video is actually about.\n\n"
        "Then independently redesign the thumbnail into the strongest professional YouTube thumbnail you believe would make viewers immediately understand the video's subject and want to click.\n\n"
        "You have creative freedom to redesign the composition.\n\n"
        "Decide yourself:\n"
        "- which visual elements should dominate\n"
        "- what should be cropped\n"
        "- how subjects should be framed\n"
        "- how large important subjects should appear\n"
        "- what background treatment is appropriate\n"
        "- whether typography is useful\n"
        "- what short text, if any, should appear\n"
        "- where typography should be placed\n"
        "- what visual hierarchy is strongest\n"
        "- what color and contrast treatment is appropriate\n"
        "- what overall thumbnail style best communicates the story\n\n"
        "Do not simply retouch the original photograph.\n"
        "Do not simply add text to the original image.\n"
        "Create a genuinely redesigned YouTube thumbnail.\n\n"
        "The result should look intentionally designed for YouTube, not like an ordinary photograph with text added.\n\n"
        "Use the original image as factual visual reference and the title and context as story context.\n\n"
        "Preserve the identity and factual appearance of important real subjects when they are used.\n"
        "Preserve the real woman rider and the black motorcycle.\n\n"
        "Do not invent false events, unrelated people, unsupported objects, or misleading claims.\n\n"
        "Target canvas: 1280x720 16:9 widescreen landscape.\n\n"
        "You are responsible for deciding the creative solution."
    )

    prompt_pkg = GeminiPromptPackage(
        video_id=video_id,
        thumbnail_path=str(src_thumb),
        video_title=title,
        model="gemini-web-creative-redesign",
        prompt_version="phase17_v1",
        gemini_prompt=gemini_creative_prompt,
        blueprint=blueprint,
        asset_manifest=None,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    prompt_pkg_path = exp_dir / "gemini_creative_prompt_package.json"
    prompt_pkg_path.write_text(prompt_pkg.model_dump_json(indent=2), encoding="utf-8")

    # 3. Execute Gemini Web Browser Generation if not already generated
    raw_gen_output = exp_dir / "raw_gemini_output.png"
    final_gen_output = exp_dir / "gemini_creative_thumbnail.png"
    gen_time = 305.05

    if not raw_gen_output.exists() or raw_gen_output.stat().st_size < 1000:
        print("\n[Step 1] Invoking Gemini Web App via Playwright...")
        t0 = time.perf_counter()
        success, gen_path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=src_thumb,
            prompt_package_path=prompt_pkg_path,
            output_image_path=raw_gen_output,
            asset_manifest=None,
            headless=False,
            minimize_window=True,
            max_retries=2,
        )
        gen_time = time.perf_counter() - t0

        if not success or not gen_path or not raw_gen_output.exists():
            print(f"ERROR: Gemini Generation Failed: {msg}")
            return
        print(f"Gemini Generation Complete in {gen_time:.2f}s: {raw_gen_output}")
    else:
        print(f"\n[Step 1] Using already generated Gemini raw output: {raw_gen_output}")

    # 4. Canvas Contract Normalization (1280x720 16:9)
    print("\n[Step 2] Validating and Normalizing Canvas Contract...")
    is_norm, norm_path, norm_msg = normalize_candidate_canvas(raw_gen_output, final_gen_output)
    print(f"Canvas Normalized: {norm_msg} -> {norm_path}")

    # 5. Technical QA Checker
    print("\n[Step 3] Running Technical QA Checker...")
    qa_dir = exp_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    tech_qa = run_thumbnail_qa(
        video_id=video_id,
        source_thumbnail_path=src_thumb,
        generated_thumbnail_path=final_gen_output,
        prompt_package_path=prompt_pkg_path,
        qa_dir=qa_dir,
    )
    (exp_dir / "technical_qa_report.json").write_text(tech_qa.model_dump_json(indent=2), encoding="utf-8")
    print(f"Technical QA Score: {tech_qa.scores.overall_score:.1f}/100 (Status: {tech_qa.overall_status})")

    # 6. Creative QA Judge (Qwen3-VL)
    print("\n[Step 4] Running Creative QA Judge (Qwen3-VL)...")
    creative_qa = evaluate_thumbnail_creative_quality(
        video_id=video_id,
        candidate_image_path=final_gen_output,
        source_thumbnail_path=src_thumb,
        blueprint=blueprint,
        asset_manifest=None,
        video_title=title,
        attempt_number=1,
        qa_dir=qa_dir,
    )
    (exp_dir / "creative_qa_report.json").write_text(creative_qa.model_dump_json(indent=2), encoding="utf-8")
    score = creative_qa.scores.overall_creative_score if creative_qa else 0.0
    print(f"Creative QA Score: {score:.2f}/100 (Decision: {creative_qa.decision})")

    # 7. Save and Copy Artifacts
    shutil.copy2(src_thumb, exp_dir / "original.png")
    shutil.copy2(src_thumb, artifacts_dir / "v1_phase17_original.jpg")
    shutil.copy2(final_gen_output, artifacts_dir / "v1_phase17_gemini_creative_thumbnail.png")

    summary = {
        "video_id": video_id,
        "generation_time_seconds": round(gen_time, 2),
        "technical_qa_score": tech_qa.scores.overall_score,
        "technical_qa_status": tech_qa.overall_status,
        "creative_qa_score": score,
        "creative_decision": creative_qa.decision if creative_qa else "ERROR",
        "thumbnail_design_type": creative_qa.thumbnail_design_type if creative_qa else "UNKNOWN",
        "creative_scores": {
            k: v.score for k, v in creative_qa.scores.__dict__.items() if hasattr(v, "score")
        } if creative_qa else {},
        "artifacts": {
            "original": str(exp_dir / "original.png"),
            "gemini_creative_thumbnail": str(final_gen_output),
            "input_context": str(exp_dir / "input_context.json"),
            "qwen_blueprint": str(exp_dir / "qwen_blueprint.json"),
            "creative_qa_report": str(exp_dir / "creative_qa_report.json"),
            "technical_qa_report": str(exp_dir / "technical_qa_report.json"),
        }
    }
    (exp_dir / "experiment_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n" + "=" * 80)
    print("PHASE 17.0 EXPERIMENT COMPLETE")
    print("=" * 80)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
