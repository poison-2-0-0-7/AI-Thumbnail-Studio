"""
scratch/verify_phase_n1_prompts.py
===================================
Verifies that Phase N.1 full-bleed prompt requirements and reference border prohibitions
are properly present across all 8 fixed validation set videos.
"""

from pathlib import Path
from modules.models import RedesignBlueprint, SourceAnalysis, CompositionRedesign, VisualChanges, TypographyPlan, PreservationPlan
from modules.qwen_thumbnail_prompt import compile_gemini_creative_redesign_prompt

VALIDATION_VIDEOS = [
    "eWzsmjA1vOo",
    "I-bnBd5lCew",
    "Ey_SfwEZPR0",
    "2zC2viCb_Ck",
    "0EyJaqz8xyw",
    "O0Y-oLarao4",
    "vIWkN-2J0ic",
    "k9Tdx6ddOPQ",
]

def verify_all_prompts():
    print("==================================================")
    print("PHASE N.1 PROMPT COMPILATION VERIFICATION (8 VIDEOS)")
    print("==================================================\n")

    for vid in VALIDATION_VIDEOS:
        bp = RedesignBlueprint(
            schema_version="1.3",
            source=SourceAnalysis(
                video_id=vid,
                title=f"Sample Video Title for {vid}",
                primary_subject="Sample Subject",
                tier1_immutable_assets=["Sample Hero"],
            ),
            composition=CompositionRedesign(
                current_problem="Needs reframing",
                recommended_crop="Tight crop",
                subject_position="Center",
                subject_scale="Dominant",
                negative_space="Top",
                visual_flow="Left to right",
            ),
            visual_changes=VisualChanges(
                lighting="Cinematic",
                contrast="High",
                color="Vibrant",
                background="Softened",
                depth_of_field="Shallow",
                sharpening="Sharp",
            ),
            typography=TypographyPlan(add_text=False),
            preservation=PreservationPlan(),
            gemini_prompt="",
        )

        prompt = compile_gemini_creative_redesign_prompt(
            blueprint=bp,
            title=f"Sample Video Title for {vid}",
            transcript_summary="Sample video transcript context.",
        )

        assert "FULL-BLEED CANVAS — ABSOLUTE REQUIREMENT" in prompt
        assert "DO NOT create rounded corners" in prompt
        assert "Do not reproduce any border, frame, rounded-corner treatment" in prompt
        assert "1280x720 16:9 widescreen landscape" in prompt
        print(f"[{vid}] PASS — Length: {len(prompt)} chars | Full-bleed section verified.")

    print("\nALL 8 VALIDATION SET PROMPTS VERIFIED SUCCESSFULLY.")

if __name__ == "__main__":
    verify_all_prompts()
