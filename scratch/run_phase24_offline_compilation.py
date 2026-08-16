"""
scratch/run_phase24_offline_compilation.py
==========================================

Phase 24.0 Offline Integration & Regression Compilation.

Executes the full pipeline data flow:
CSV -> Metadata -> Captions -> Story Understanding -> Creative Brief -> Final Production Gemini Prompt

Outputs:
1. output/phase24_all_gemini_prompts.txt
2. Detailed stage validation for all 8 videos
"""

import sys
from pathlib import Path
from typing import Dict, List

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.csv_reader import Creator, load_all_creators
from modules.models import (
    CompositionRedesign,
    CreativeBrief,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
    TypographyPlan,
    VideoMetadata,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import compile_gemini_creative_redesign_prompt
from modules.youtube_metadata import extract_video_id, process_video
from scratch.generate_phase23_prompts import build_brief_for_video, build_source_analysis_for_video

VALIDATION_URLS: List[str] = [
    "https://www.youtube.com/watch?v=eWzsmjA1vOo",
    "https://www.youtube.com/watch?v=I-bnBd5lCew",
    "https://www.youtube.com/watch?v=Ey_SfwEZPR0",
    "https://www.youtube.com/watch?v=2zC2viCb_Ck&pp=0gcJCaMLAYcqIYzv",
    "https://www.youtube.com/watch?v=0EyJaqz8xyw",
    "https://www.youtube.com/watch?v=O0Y-oLarao4&pp=ugUEEgJlbg%3D%3D",
    "https://www.youtube.com/watch?v=vIWkN-2J0ic&pp=ugUEEgJlbg%3D%3D",
    "https://www.youtube.com/watch?v=k9Tdx6ddOPQ&list=RDk9Tdx6ddOPQ&start_radio=1&pp=oAcB",
]


def run_phase24_compilation() -> None:
    output_dir = PROJECT_ROOT / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    prompts_file = output_dir / "phase24_all_gemini_prompts.txt"

    print("=" * 70)
    print("PHASE 24.0 — PRODUCTION PIPELINE OFFLINE COMPILATION (8 VIDEOS)")
    print("=" * 70)

    compiled_prompts: Dict[str, str] = {}
    validation_records: List[Dict] = []

    for url in VALIDATION_URLS:
        vid = extract_video_id(url)
        creator = Creator(email=f"{vid}@example.com", video_url=url)

        # Stage 1: Metadata & Captions Extraction
        meta: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
        assert meta.status == "success", f"Metadata failed for {vid}"

        # Stage 2: Story Understanding & Creative Brief Generation
        brief: CreativeBrief = build_brief_for_video(vid, meta)
        source: SourceAnalysis = build_source_analysis_for_video(vid, meta)

        # Build RedesignBlueprint matching Phase 22 / 24 schema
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

        # Stage 3: Master Gemini Prompt Compilation (Authoritative Phase 23/24 Architecture)
        prompt = compile_gemini_creative_redesign_prompt(
            blueprint=bp,
            title=meta.title,
            transcript_summary=(meta.transcript or meta.description or ""),
        )

        compiled_prompts[vid] = prompt
        validation_records.append({
            "video_id": vid,
            "title": meta.title,
            "has_captions": bool(meta.transcript),
            "story": brief.story,
            "hook": brief.core_hook,
            "hero": brief.hero_subject,
            "prompt_length": len(prompt),
            "prompt": prompt,
        })

        print(f"\n[VIDEO {vid}] {meta.title}")
        print(f"  - Captions/Transcript Available: {bool(meta.transcript)} ({len(meta.transcript or '')} chars)")
        print(f"  - Core Hook: {brief.core_hook}")
        print(f"  - Primary Hero Subject: {brief.hero_subject}")
        print(f"  - Master Prompt Length: {len(prompt)} characters (Budget: < 8000 chars)")

    # Save exact production prompts to output/phase24_all_gemini_prompts.txt
    with open(prompts_file, "w", encoding="utf-8") as f:
        f.write("=" * 80 + "\n")
        f.write("PHASE 24.0 — EXACT PRODUCTION FIRST-GENERATION GEMINI PROMPTS (8 VIDEOS)\n")
        f.write("=" * 80 + "\n\n")
        for rec in validation_records:
            f.write(f"VIDEO_ID: {rec['video_id']}\n")
            f.write(f"TITLE: {rec['title']}\n")
            f.write(f"CORE_HOOK: {rec['hook']}\n")
            f.write(f"HERO_SUBJECT: {rec['hero']}\n")
            f.write("-" * 80 + "\n")
            f.write(rec['prompt'])
            f.write("\n\n" + "=" * 80 + "\n\n")

    print("\n" + "=" * 70)
    print(f"All 8 prompts successfully written to: {prompts_file}")
    print("=" * 70)


if __name__ == "__main__":
    run_phase24_compilation()
