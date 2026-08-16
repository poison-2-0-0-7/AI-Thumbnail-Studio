"""
scratch/run_phase26_live_validation.py
======================================

Phase 26.0 — Controlled Live Gemini Validation (8 Videos).

Executes live Gemini generation for the fixed 8-video validation dataset:
- Generation Policy: Exactly ONE FIRST-GENERATION ATTEMPT per video (no retries/regeneration loop).
- Prompt: Authoritative Phase 23/24/25 Master Creative Redesign Prompt.
- Technical QA: Non-blocking evaluation & normalization to 1280x720.
- Creative QA: Non-blocking evaluation (Creative Judge).
- Outputs saved to output/phase26_live_validation/<video_id>/ and copied to artifact directory.
"""

import json
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Dict, List

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.canvas_contract import normalize_candidate_canvas
from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_PROMPT_PACKAGE_DIR,
    GEMINI_MAX_RETRIES,
    GEMINI_MINIMIZE_WINDOW,
)
from modules.csv_reader import Creator
from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web
from modules.models import (
    CompositionRedesign,
    CreativeBrief,
    CreativeJudgmentReport,
    GeminiPromptPackage,
    PreservationPlan,
    QAReport,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
    ThumbnailData,
    TypographyPlan,
    VideoMetadata,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import compile_gemini_creative_redesign_prompt, save_prompt_package
from modules.source_asset_extractor import extract_source_assets
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_downloader import process_thumbnail
from modules.thumbnail_qa_checker import run_thumbnail_qa
from modules.youtube_metadata import extract_video_id, process_video
from scratch.generate_phase23_prompts import build_brief_for_video, build_source_analysis_for_video

VALIDATION_VIDEOS: List[Dict[str, str]] = [
    {"video_id": "eWzsmjA1vOo", "name": "Grocery Shopping Bill / Mummy Shock", "url": "https://www.youtube.com/watch?v=eWzsmjA1vOo"},
    {"video_id": "I-bnBd5lCew", "name": "Bigger Forearms and Wrist in 6 Months", "url": "https://www.youtube.com/watch?v=I-bnBd5lCew"},
    {"video_id": "Ey_SfwEZPR0", "name": "Bike License Trial Nepal", "url": "https://www.youtube.com/watch?v=Ey_SfwEZPR0"},
    {"video_id": "2zC2viCb_Ck", "name": "Funny Game / Family", "url": "https://www.youtube.com/watch?v=2zC2viCb_Ck&pp=0gcJCaMLAYcqIYzv"},
    {"video_id": "0EyJaqz8xyw", "name": "Neighbour Crashes Into BMW", "url": "https://www.youtube.com/watch?v=0EyJaqz8xyw"},
    {"video_id": "O0Y-oLarao4", "name": "V-Taper at Home", "url": "https://www.youtube.com/watch?v=O0Y-oLarao4&pp=ugUEEgJlbg%3D%3D"},
    {"video_id": "vIWkN-2J0ic", "name": "How Calisthenics Got Me Jacked", "url": "https://www.youtube.com/watch?v=vIWkN-2J0ic&pp=ugUEEgJlbg%3D%3D"},
    {"video_id": "k9Tdx6ddOPQ", "name": "Paro Cover / Acoustic Guitar", "url": "https://www.youtube.com/watch?v=k9Tdx6ddOPQ&list=RDk9Tdx6ddOPQ&start_radio=1&pp=oAcB"},
]


def run_video_live_validation(item: Dict[str, str], out_base_dir: Path, artifacts_dir: Path) -> Dict:
    vid = item["video_id"]
    name = item["name"]
    url = item["url"]

    print("\n" + "=" * 80)
    print(f"PHASE 26.0 LIVE GENERATION: [{vid}] {name}")
    print("=" * 80)

    v_dir = out_base_dir / vid
    v_dir.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()

    # 1. Metadata Extraction
    creator = Creator(email=f"{vid}@example.com", video_url=url)
    meta: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
    print(f"[{vid}] Title: {meta.title}")

    # 2. Thumbnail Download
    thumb_data: ThumbnailData = process_thumbnail(meta)
    src_thumb = Path(thumb_data.thumbnail_path)
    shutil.copy2(src_thumb, v_dir / "01_original.jpg")
    try:
        shutil.copy2(src_thumb, artifacts_dir / f"phase26_{vid}_original.jpg")
    except Exception:
        pass

    # 3. Build Story Understanding, Creative Brief, & Blueprint
    brief: CreativeBrief = build_brief_for_video(vid, meta)
    source: SourceAnalysis = build_source_analysis_for_video(vid, meta)

    bp = RedesignBlueprint(
        schema_version="1.3",
        source=source,
        story=StoryUnderstanding(
            video_story=brief.story,
            core_topic=brief.core_topic,
            core_hook=brief.core_hook,
            viewer_curiosity=brief.viewer_curiosity,
            emotional_driver=brief.emotional_driver,
            primary_story_subject=brief.hero_subject,
            important_story_elements=brief.supporting_story_elements,
            supporting_context=[],
            disposable_context=brief.non_essential_elements,
            transformation_or_comparison=None,
            key_event=brief.story_relationships[0] if brief.story_relationships else brief.core_hook,
            factual_claims=brief.factual_must_preserve,
            factual_boundaries=brief.factual_prohibitions,
        ),
        creative_brief=brief,
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_identity=True,
            preserve_clothing=True,
            preserve_main_objects=True,
            preserve_vehicles=True,
            preserve_scene_context=True,
            preserve_original_relationships=True,
            source_immutable_rules=[f"Preserve authentic {item}" for item in source.tier1_immutable_assets],
        ),
        composition=CompositionRedesign(
            current_problem="Original framing has excess clutter and lack of focus.",
            recommended_crop="Tighten framing onto hero subject and core action.",
            critical_visible_assets=source.tier1_immutable_assets,
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant 65% canvas",
            negative_space="Safe margin for optional headline",
            safe_text_area="Top or bottom margin",
            visual_flow="Center focal point",
        ),
        visual_changes=VisualChanges(
            lighting="High-clarity YouTube thumbnail lighting",
            contrast="High contrast",
            color="Vibrant, natural color grading",
            background="Softened clutter with preserved context",
            depth_of_field="Cinematic shallow depth of field",
            sharpening="Crisp edge clarity on hero subjects",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(
            add_text=brief.text_opportunity.should_use_text if brief.text_opportunity else False,
            headline=brief.text_opportunity.suggested_text if (brief.text_opportunity and brief.text_opportunity.suggested_text) else None,
            placement=brief.text_opportunity.reason if brief.text_opportunity else None,
            style="Bold, clean modern typography",
            reason="High CTR viewer curiosity driver",
        ),
        gemini_prompt="",
    )

    # 4. Compile Phase 23/24 Master Prompt
    gemini_prompt = compile_gemini_creative_redesign_prompt(
        blueprint=bp,
        title=meta.title,
        transcript_summary=(meta.transcript or meta.description or ""),
    )
    bp = bp.model_copy(update={"gemini_prompt": gemini_prompt})

    pkg = GeminiPromptPackage(
        video_id=vid,
        thumbnail_path=str(src_thumb),
        video_title=meta.title,
        model="qwen3-vl:8b-instruct",
        prompt_version="phase26_master",
        gemini_prompt=gemini_prompt,
        blueprint=bp,
        story=bp.story,
        creative_brief=bp.creative_brief,
        created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        status="success",
        video_description=meta.description,
        has_transcript=bool(meta.transcript),
    )
    pkg_path = v_dir / "prompt_package.json"
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    # 5. Asset Manifest
    manifest_dir = PROJECT_ROOT / "data" / "extracted_assets"
    manifest = extract_source_assets(
        thumbnail_path=src_thumb,
        blueprint=bp,
        video_id=vid,
        force_refresh=False,
        assets_dir=manifest_dir,
    )

    # 6. Execute Exactly ONE Attempt via Gemini Web App (or reuse if raw image already downloaded)
    attempt_raw_path = v_dir / "02_raw_gemini_attempt1.png"
    final_img_path = v_dir / "02_final_thumbnail.png"

    if attempt_raw_path.exists() and attempt_raw_path.stat().st_size > 10000:
        print(f"[{vid}] Reusing existing downloaded raw image: {attempt_raw_path}")
        success = True
        gen_path = attempt_raw_path
        gen_msg = "Reusing existing download"
    else:
        print(f"[{vid}] Sending Master Prompt ({len(gemini_prompt)} chars) to Gemini Web App...")
        success, gen_path, gen_msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=src_thumb,
            prompt_package_path=pkg_path,
            output_image_path=attempt_raw_path,
            asset_manifest=manifest,
            assets_dir=manifest_dir,
            browser_profile_dir=DEFAULT_BROWSER_PROFILE_DIR,
            debug_dir=DEFAULT_GEMINI_DEBUG_DIR,
            headless=False,
            minimize_window=GEMINI_MINIMIZE_WINDOW,
            max_retries=GEMINI_MAX_RETRIES,
            asset_reference_mode="direct",
        )

    dur = round(time.perf_counter() - t_start, 2)

    tech_score = 0.0
    tech_status = "FAIL"
    creative_score = 0.0
    creative_decision = "REJECT"
    design_type = "UNKNOWN"
    norm_status = "NOT_NORMALIZED"

    if success and gen_path and Path(gen_path).exists():
        print(f"[{vid}] Gemini generation succeeded: {gen_path}")
        # Technical QA: Canvas normalization
        norm_success, norm_path, norm_msg = normalize_candidate_canvas(
            image_path=Path(gen_path),
            output_path=final_img_path,
        )
        norm_status = norm_msg if norm_success else "NORMALIZATION_FAILED"


        # Technical QA Checker
        qa_report: QAReport = run_thumbnail_qa(
            video_id=vid,
            source_thumbnail_path=src_thumb,
            generated_thumbnail_path=final_img_path if norm_success else Path(gen_path),
            prompt_package_path=pkg_path,
            qa_dir=v_dir / "qa",
        )
        tech_score = qa_report.scores.overall_score
        tech_status = qa_report.overall_status

        # Creative QA Judge
        creative_report: CreativeJudgmentReport = evaluate_thumbnail_creative_quality(
            video_id=vid,
            candidate_image_path=final_img_path if norm_success else Path(gen_path),
            source_thumbnail_path=src_thumb,
            blueprint=bp,
            video_title=meta.title,
            qa_dir=v_dir / "qa",
        )
        creative_score = creative_report.scores.overall_creative_score
        creative_decision = creative_report.decision
        design_type = creative_report.thumbnail_design_type




        print(f"[{vid}] Technical QA: Score={tech_score:.1f}, Status={tech_status}, Canvas={norm_status}")
        print(f"[{vid}] Creative QA: Score={creative_score:.1f}, Decision={creative_decision}, Type={design_type}")

        # Copy to artifacts
        try:
            shutil.copy2(final_img_path if norm_success else Path(gen_path), artifacts_dir / f"phase26_{vid}_final.png")
        except Exception:
            pass

    else:
        print(f"[{vid}] Gemini generation failed: {gen_msg}")

    record = {
        "video_id": vid,
        "name": name,
        "title": meta.title,
        "generation_success": success,
        "technical_score": tech_score,
        "technical_status": tech_status,
        "normalization_status": norm_status,
        "creative_score": creative_score,
        "creative_decision": creative_decision,
        "design_type": design_type,
        "final_image_path": str(final_img_path) if final_img_path.exists() else None,
        "duration_seconds": dur,
        "error_message": gen_msg if not success else None,
    }

    (v_dir / "evaluation_summary.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def main():
    root_dir = PROJECT_ROOT
    out_dir = root_dir / "output" / "phase26_live_validation"
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")

    print("=" * 80)
    print("PHASE 26.0 — CONTROLLED LIVE GEMINI VALIDATION (8 VIDEOS)")
    print("=" * 80)

    results = []
    for item in VALIDATION_VIDEOS:
        res = run_video_live_validation(item, out_dir, artifacts_dir)
        results.append(res)
        # 5 second breathing interval between video runs
        time.sleep(5)

    summary_file = out_dir / "all_videos_summary.json"
    summary_file.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print("\n" + "=" * 80)
    print("PHASE 26.0 ALL 8 VIDEOS COMPLETED")
    print("=" * 80)


if __name__ == "__main__":
    main()
