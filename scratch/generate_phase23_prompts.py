"""
generate_phase23_prompts.py
===========================

Compiles the EXACT final Phase 23 Gemini Master Prompts for all 8 fixed validation videos.
Offline generation only — NO Gemini API calls, NO thumbnail generation, NO TAI execution.
"""

from pathlib import Path
from modules.csv_reader import load_all_creators
from modules.youtube_metadata import load_cached_metadata, extract_video_id
from modules.models import (
    CreativeBrief,
    PreservationPlan,
    CompositionRedesign,
    VisualChanges,
    TypographyPlan,
    RedesignBlueprint,
    SourceAnalysis,
)
from modules.qwen_thumbnail_prompt import compile_gemini_creative_redesign_prompt
import sys
sys.path.insert(0, ".")
sys.path.insert(0, "scratch")

from generate_phase22_briefs import build_brief_for_video



def build_source_analysis_for_video(vid: str, meta) -> SourceAnalysis:
    title = meta.title if meta else ""
    if vid == "eWzsmjA1vOo":
        return SourceAnalysis(
            title=title,
            thumbnail_type="vlog",
            primary_subject="Mother and daughter reacting with shocked expressions at billing counter",
            secondary_subjects=["Supermarket cashier", "Shopping cart"],
            important_objects=["Grocery billing receipt", "Shopping cart with groceries"],
            important_environment=["Supermarket checkout counter and grocery store aisle"],
            tier1_immutable_assets=["Mother's face and expression", "Daughter's face and expression"],
            tier2_preserve_if_useful=["Grocery cart items", "Store checkout register"],
            tier3_deemphasized_or_cropped=["Distant aisle shoppers", "Ceiling store signage"],
        )
    elif vid == "I-bnBd5lCew":
        return SourceAnalysis(
            title=title,
            thumbnail_type="tutorial",
            primary_subject="Muscular athletic male creator flexing forearm and wrist",
            secondary_subjects=[],
            important_objects=["Gym training dumbbell", "Wrist roller equipment"],
            important_environment=["Commercial gym setting with weight racks"],
            tier1_immutable_assets=["Creator's forearm, hand, and torso physique"],
            tier2_preserve_if_useful=["Gym weight racks"],
            tier3_deemphasized_or_cropped=["Gym floor clutter", "Distant gym machines"],
        )
    elif vid == "Ey_SfwEZPR0":
        return SourceAnalysis(
            title=title,
            thumbnail_type="real_life_action",
            primary_subject="Woman rider in helmet on black commuter motorcycle cornering on yellow track",
            secondary_subjects=["Track invigilator observing trial"],
            important_objects=["Black commuter motorcycle", "Orange traffic cones", "Yellow painted track markings"],
            important_environment=["Official motorcycle license test trial ground in Nepal"],
            tier1_immutable_assets=["Woman rider and helmet", "Black motorcycle"],
            tier2_preserve_if_useful=["Yellow figure-8 painted boundary lines", "Track cones"],
            tier3_deemphasized_or_cropped=["Perimeter fence spectators", "Background trees"],
        )
    elif vid == "2zC2viCb_Ck":
        return SourceAnalysis(
            title=title,
            thumbnail_type="entertainment",
            primary_subject="Group of laughing family/friends playing party table game",
            secondary_subjects=["Active player attempting challenge move"],
            important_objects=["Party game cups / props", "Living room game table"],
            important_environment=["Bright family living room interior"],
            tier1_immutable_assets=["Participants' laughing facial expressions and identities"],
            tier2_preserve_if_useful=["Game table and props"],
            tier3_deemphasized_or_cropped=["Background room decor", "Ceiling lights"],
        )
    elif vid == "0EyJaqz8xyw":
        return SourceAnalysis(
            title=title,
            thumbnail_type="real_life_action",
            primary_subject="Grey BMW 6GT luxury sedan with side-impact dent damage",
            secondary_subjects=["Neighbor's white SUV at angle of collision"],
            important_objects=["Grey BMW 6GT door panel", "Neighbor SUV front bumper", "Parking bay yellow lines"],
            important_environment=["Underground concrete residential parking garage"],
            tier1_immutable_assets=["Grey BMW 6GT", "Point of collision contact damage"],
            tier2_preserve_if_useful=["Neighbor's white SUV bumper", "Parking bay markings"],
            tier3_deemphasized_or_cropped=["Distant parked cars", "Ceiling concrete pipes"],
        )
    elif vid == "O0Y-oLarao4":
        return SourceAnalysis(
            title=title,
            thumbnail_type="tutorial",
            primary_subject="Athletic male trainer demonstrating wide V-taper lat spread and broad shoulders",
            secondary_subjects=[],
            important_objects=["Home pull-up bar", "Resistance training band"],
            important_environment=["Clean home workout room interior"],
            tier1_immutable_assets=["Trainer's muscular back, lats, and shoulder physique"],
            tier2_preserve_if_useful=["Home pull-up bar"],
            tier3_deemphasized_or_cropped=["Home room furniture", "Distant wall items"],
        )
    elif vid == "vIWkN-2J0ic":
        return SourceAnalysis(
            title=title,
            thumbnail_type="transformation",
            primary_subject="Ripped calisthenics athlete performing dynamic bodyweight hold on outdoor bar",
            secondary_subjects=[],
            important_objects=["Outdoor calisthenics pull-up bar / rings"],
            important_environment=["Outdoor calisthenics workout park with natural lighting"],
            tier1_immutable_assets=["Athlete's muscular physique, vascularity, and face"],
            tier2_preserve_if_useful=["Outdoor calisthenics bar"],
            tier3_deemphasized_or_cropped=["Distant park trees", "Empty lawn"],
        )
    else: # k9Tdx6ddOPQ
        return SourceAnalysis(
            title=title,
            thumbnail_type="music_performance",
            primary_subject="Female singer at studio vocal microphone with acoustic guitar",
            secondary_subjects=[],
            important_objects=["Acoustic guitar", "Studio vocal condenser microphone"],
            important_environment=["Atmospheric music studio with warm moody lighting"],
            tier1_immutable_assets=["Singer's emotive face, hairstyle, and acoustic guitar"],
            tier2_preserve_if_useful=["Studio microphone and pop filter"],
            tier3_deemphasized_or_cropped=["Microphone stand base", "Distant studio wall acoustic foam"],
        )


def main():
    creators_csv = Path("data/creators.csv")
    creators = load_all_creators(creators_csv)
    metadata_dir = Path("data/metadata")
    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    prompts_file = output_dir / "phase23_all_gemini_prompts.txt"

    prompts_by_video = []

    print("=" * 70)
    print("PHASE 23.0 — GEMINI MASTER CREATIVE PROMPT GENERATION (8 VIDEOS)")
    print("=" * 70)

    for c in creators:
        vid = extract_video_id(c.video_url)
        meta = load_cached_metadata(vid, metadata_dir)
        title = meta.title if meta else c.channel_name
        transcript = meta.transcript if meta else None

        brief = build_brief_for_video(vid, meta)
        source = build_source_analysis_for_video(vid, meta)

        blueprint = RedesignBlueprint(
            schema_version="1.3",
            source=source,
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
                placement="Upper third negative space",
                style="Bold, legible modern sans-serif",
                reason=brief.text_opportunity.reason if brief.text_opportunity else None,
            ),
            gemini_prompt="Initial placeholder prompt",
        )

        prompt = compile_gemini_creative_redesign_prompt(
            blueprint=blueprint,
            title=title,
            transcript_summary=transcript,
        )

        prompts_by_video.append({
            "video_id": vid,
            "title": title,
            "prompt": prompt,
            "length": len(prompt),
        })

        safe_title = title.encode("ascii", "replace").decode("ascii")
        print(f"\n[VIDEO {vid}] {safe_title}")
        print(f"Prompt Length: {len(prompt)} characters (Budget: < 5000 chars)")
        print("-" * 70)

    # Save all prompts to output/phase23_all_gemini_prompts.txt
    with open(prompts_file, "w", encoding="utf-8") as f:
        f.write("=" * 80 + "\n")
        f.write("PHASE 23.0 — ALL 8 GEMINI MASTER CREATIVE PROMPTS\n")
        f.write("=" * 80 + "\n\n")
        for item in prompts_by_video:
            f.write("=" * 80 + "\n")
            f.write(f"VIDEO ID: {item['video_id']}\n")
            f.write(f"VIDEO TITLE: {item['title']}\n")
            f.write(f"PROMPT CHARACTER COUNT: {item['length']}\n")
            f.write("=" * 80 + "\n\n")
            f.write(item["prompt"])
            f.write("\n\n" + "-" * 80 + "\n\n")

    print(f"\nAll 8 prompts successfully written to: {prompts_file}")
    return prompts_by_video


if __name__ == "__main__":
    main()
