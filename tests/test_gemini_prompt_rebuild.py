"""
test_gemini_prompt_rebuild.py
=============================

Phase 7.3 — Unit Tests for Rebuilt Gemini Thumbnail Prompt Compiler.

Proves:
1. 16:9 requirement exists (16:9 LANDSCAPE, 1280x720)
2. Source-of-truth instruction exists
3. Tier-1 preservation section exists
4. No "crop from top-left to bottom-right" generic crop language
5. No arbitrary percentage scaling ("scale by 25%", "occupy 55%")
6. No invented props (no "bright grocery bag")
7. No automatic vignette
8. No automatic rim lighting
9. No automatic orange color cast
10. Professional YouTube thumbnail instruction exists
11. Typography is tied to safe composition
12. Portrait output is explicitly forbidden
"""

import pytest

from modules.models import (
    CompositionRedesign,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import compile_gemini_prompt_from_blueprint


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Bike Trial Nepal Test",
            thumbnail_type="action",
            primary_subject="Woman rider on motorcycle",
            important_objects=["Black motorcycle", "Orange traffic cones"],
            tier1_immutable_assets=["Woman rider face and body", "Black motorcycle", "Orange traffic cones"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_vehicles=True,
            preserve_objects=True,
        ),
        composition=CompositionRedesign(
            current_problem="Wide angle view with distant clutter",
            recommended_crop="Tight reframing around rider and motorcycle",
            subject_position="Center-right third",
            subject_scale="Hero prominence",
            negative_space="Upper left third",
            safe_text_area="Upper left third above rider helmet",
            visual_flow="Left to right towards rider face",
            critical_visible_assets=["Woman rider face and body", "Black motorcycle"],
        ),
        visual_changes=VisualChanges(
            lighting="Natural golden hour exposure",
            contrast="Clean subject separation",
            color="Vibrant natural color grading",
            background="Subtle background softening",
            depth_of_field="Natural shallow depth of field",
            sharpening="Crisp details on rider helmet and motorcycle",
        ),
        typography=TypographyPlan(
            add_text=True,
            headline="BIKE TRIAL",
            secondary_text="NEPAL 2026",
            placement="Upper left third",
            style="Bold sans-serif white text with black drop shadow",
        ),
        gemini_prompt="",
    )


def test_16_9_requirement_exists(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "8. FINAL CANVAS:" in prompt or "FINAL CANVAS:" in prompt
    assert "16:9 LANDSCAPE" in prompt
    assert "1280x720" in prompt
    assert "YouTube thumbnail" in prompt


def test_source_of_truth_instruction_exists(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "2. SOURCE TRUTH:" in prompt
    assert "authoritative visual reference for all real people, faces" in prompt


def test_tier1_preservation_exists(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "7. PRESERVATION:" in prompt
    assert "Woman rider face and body" in prompt
    assert "Black motorcycle" in prompt
    assert "Orange traffic cones" in prompt


def test_no_top_left_to_bottom_right_generic_crop_language(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "crop from top-left to bottom-right" not in prompt.lower()
    assert "top-left to bottom-right" not in prompt.lower()


def test_no_arbitrary_percentage_scaling(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "scale by 25%" not in prompt.lower()
    assert "scale subject by 25%" not in prompt.lower()
    assert "occupy 55%" not in prompt.lower()
    assert "occupy 55% of frame area" not in prompt.lower()


def test_no_invented_props(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "bright grocery bag" not in prompt.lower()
    assert "grocery bag" not in prompt.lower()
    assert "Do not replace, redraw, or invent generic people, props" in prompt


def test_no_automatic_vignette(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "vignette" not in prompt.lower() or "do not add" in prompt.lower() or "no vignette" in prompt.lower()


def test_no_automatic_rim_lighting(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "rim lighting" not in prompt.lower() or "no rim lighting" in prompt.lower()


def test_no_automatic_orange_color_cast(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "orange color cast" not in prompt.lower()


def test_professional_youtube_thumbnail_instruction_exists(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "1. TASK: Create a professionally art-directed YouTube thumbnail" in prompt
    assert "feels like an intentionally designed thumbnail, not a raw photograph with text." in prompt


def test_typography_tied_to_safe_composition(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "6. TYPOGRAPHY:" in prompt
    assert "safe negative space" in prompt
    assert "Upper left third" in prompt
    assert "Never cover faces, primary action, or Tier-1 assets" in prompt


def test_portrait_output_explicitly_forbidden(sample_blueprint):
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "8. FINAL CANVAS:" in prompt or "FINAL CANVAS:" in prompt
    assert "poster/card appearance" in prompt or "No portrait" in prompt
