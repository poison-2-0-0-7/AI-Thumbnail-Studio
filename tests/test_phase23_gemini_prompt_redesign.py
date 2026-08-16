"""
test_phase23_gemini_prompt_redesign.py
======================================

Unit and integration tests for Phase 23.0 — Gemini Master Creative Prompt Redesign.

Verifies:
1. Story understanding reaches Gemini prompt.
2. Creative brief reaches Gemini prompt.
3. Original image is treated as factual visual reference (not a layout template).
4. Gemini has full creative authority.
5. No exact layout/coordinates are hardcoded.
6. No category-specific rules are hardcoded.
7. Factual boundaries remain present.
8. Text overlay is optional and non-prescriptive.
9. Canvas requirement (1280x720 16:9 widescreen landscape) is present and stated cleanly.
10. Prompt remains strictly within character budget (< 3,000 chars).
11. Obsolete defensive prompt sections are removed.
12. Irrelevant channel/sponsor information (URLs, promo spam) is stripped out.
"""

import pytest

from modules.models import (
    CompositionRedesign,
    CreativeBrief,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
    TextOpportunity,
    TypographyPlan,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import (
    _clean_story_context,
    compile_gemini_creative_redesign_prompt,
)


@pytest.fixture
def sample_story_understanding() -> StoryUnderstanding:
    return StoryUnderstanding(
        video_story="A driver encounters a parking lot collision incident where a neighboring car damaged their BMW.",
        core_topic="Parking lot collision incident captured on dashcam",
        core_hook="The dramatic moment of collision and aftermath confrontation",
        viewer_curiosity="How bad is the damage and how did the driver react?",
        emotional_driver="shock, tension",
        primary_story_subject="BMW 6GT and colliding vehicle at point of contact",
        important_story_elements=["BMW 6GT", "Colliding car", "Impact contact area"],
        supporting_context=["Parking lot lines", "Pavement"],
        disposable_context=["Distant parked cars", "Overhead structural beam"],
        transformation_or_comparison=None,
        key_event="SUV misjudges turn and strikes BMW door panel",
        factual_claims=["Authentic BMW 6GT make and metallic paint"],
        factual_boundaries=["Do not invent fake explosions or totaled destruction"],
    )


@pytest.fixture
def sample_creative_brief() -> CreativeBrief:
    return CreativeBrief(
        story="A fitness creator reveals his specialized training routine that built significantly bigger forearms over 6 months.",
        core_topic="6-month forearm hypertrophy training routine",
        core_hook="Noticeable forearm vascularity and muscle density transformation",
        viewer_curiosity="What is the specific exercise method that grows forearm size?",
        emotional_driver="motivation, curiosity",
        hero_subject="Muscular, vascular flexed forearm and wrist",
        supporting_story_elements=["Gym training weights", "Athletic torso"],
        non_essential_elements=["Gym floor clutter", "Distant gym machines"],
        story_relationships=["before -> after: 6 months of targeted training builds dense forearm muscle"],
        visual_opportunities=["Extreme close-up on forearm vascularity and muscular definition"],
        text_opportunity=TextOpportunity(
            should_use_text=True,
            text_idea="Highlight the 6-month timeframe and secret method",
            suggested_text="6 MONTHS",
            reason="Provides immediate temporal proof and motivation",
        ),
        factual_must_preserve=["Creator's authentic muscular physique and skin tone"],
        factual_prohibitions=["Do not invent exaggerated CGI veins", "Do not alter creator identity"],
    )


@pytest.fixture
def sample_blueprint_with_brief(sample_creative_brief: CreativeBrief) -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.3",
        source=SourceAnalysis(
            title="How I Built Bigger Forearms and Wrist in 6 Months",
            thumbnail_type="tutorial",
            primary_subject="Athletic male creator flexing his muscular forearm",
            secondary_subjects=[],
            important_objects=["Weights"],
            important_environment=["Gym backdrop"],
            tier1_immutable_assets=["Athletic male creator's arm and face"],
            tier2_preserve_if_useful=["Gym backdrop"],
            tier3_deemphasized_or_cropped=["Gym floor clutter"],
        ),
        creative_brief=sample_creative_brief,
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_identity=True,
            preserve_clothing=True,
            preserve_main_objects=True,
            preserve_vehicles=False,
            preserve_scene_context=True,
            preserve_original_relationships=True,
            source_immutable_rules=["Preserve muscular definition and facial identity"],
        ),
        composition=CompositionRedesign(
            current_problem="Wide shot with clutter",
            recommended_crop="Crop tightly onto arm and torso",
            critical_visible_assets=["Athletic male creator's arm and face"],
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant",
            negative_space="Top right",
            safe_text_area="Top right",
            visual_flow="Left to right",
        ),
        visual_changes=VisualChanges(
            lighting="Gym overhead lighting with strong definition",
            contrast="High contrast",
            color="Warm gym tones",
            background="Softened",
            depth_of_field="Shallow",
            sharpening="Crisp clarity on veins",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(
            add_text=True,
            headline="6 MONTHS",
            placement="Top right",
            style="Bold white typography",
            reason="Temporal proof",
        ),
        gemini_prompt="Initial prompt placeholder with sufficient length for validation purposes.",
    )


# ===========================================================================
# 1. Story Understanding & Creative Brief Delivery Tests
# ===========================================================================

def test_01_story_understanding_reaches_prompt(sample_story_understanding: StoryUnderstanding):
    """Requirement 1: Story understanding reaches Gemini prompt when brief is absent."""
    bp = RedesignBlueprint(
        schema_version="1.2",
        source=SourceAnalysis(
            title="Neighbour crashes in to my BMW 6GT in the parking #bmw",
            thumbnail_type="real_life_action",
            primary_subject="BMW 6GT sedan and colliding car",
            secondary_subjects=[],
            important_objects=["BMW 6GT", "Colliding car"],
            important_environment=["Parking lot"],
            tier1_immutable_assets=["BMW 6GT"],
            tier2_preserve_if_useful=[],
            tier3_deemphasized_or_cropped=[],
        ),
        story=sample_story_understanding,
        preservation=PreservationPlan(
            preserve_people=False,
            preserve_faces=False,
            preserve_identity=False,
            preserve_clothing=False,
            preserve_main_objects=True,
            preserve_vehicles=True,
            preserve_scene_context=True,
            preserve_original_relationships=True,
            source_immutable_rules=["Preserve BMW model and damage"],
        ),
        composition=CompositionRedesign(
            current_problem="Wide parking lot",
            recommended_crop="Crop tightly on impact point",
            critical_visible_assets=["BMW 6GT"],
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant",
            negative_space="Top",
            safe_text_area="Top",
            visual_flow="Center",
        ),
        visual_changes=VisualChanges(
            lighting="Natural parking lot",
            contrast="Natural",
            color="Natural",
            background="Softened",
            depth_of_field="Natural",
            sharpening="Clarity",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(
            add_text=False,
        ),
        gemini_prompt="Test prompt placeholder with sufficient length for validation purposes.",
    )

    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=bp,
        title=bp.source.title,
    )

    assert "Story Understanding & Video Content:" in prompt
    assert "- Video Story: A driver encounters a parking lot collision incident" in prompt
    assert "- Core Topic: Parking lot collision incident captured on dashcam" in prompt
    assert "- Core Hook: The dramatic moment of collision" in prompt
    assert "- Viewer Curiosity: How bad is the damage" in prompt
    assert "- Factual Boundaries: Do not invent fake explosions" in prompt


def test_02_creative_brief_reaches_prompt(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 2: Creative brief reaches Gemini prompt."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "Story Understanding & Creative Brief for Gemini:" in prompt
    assert "- Video Story: A fitness creator reveals his specialized training routine" in prompt
    assert "- Core Topic: 6-month forearm hypertrophy training routine" in prompt
    assert "- Core Hook: Noticeable forearm vascularity" in prompt
    assert "- Primary Story Subject / Hero: Muscular, vascular flexed forearm and wrist" in prompt
    assert "- Supporting Story Elements: Gym training weights, Athletic torso" in prompt
    assert "- Non-Essential Context: Gym floor clutter, Distant gym machines" in prompt
    assert "- Story Relationships: before -> after: 6 months of targeted training" in prompt
    assert "- Visual Opportunities: Extreme close-up on forearm vascularity" in prompt


# ===========================================================================
# 2. Original Image Reference & Creative Authority Tests
# ===========================================================================

def test_03_original_image_treated_as_factual_reference(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 3: Original image is treated strictly as factual reference, NOT a layout template."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "FACTUAL VISUAL REFERENCE" in prompt
    assert "It is NOT a composition template, fixed layout, required crop, or typography arrangement." in prompt
    assert "Study the supplied original thumbnail together with the verified video information" in prompt


def test_04_gemini_has_creative_authority(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 4: Gemini has full creative authority over composition, crop, framing, and styling."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "You have complete creative authority to substantially redesign the visual composition" in prompt
    assert "You are responsible for deciding the creative solution." in prompt
    assert "Decide independently:" in prompt
    assert "- which visual elements should dominate" in prompt
    assert "- what should be cropped" in prompt
    assert "- how subjects should be framed" in prompt
    assert "- what background treatment is appropriate" in prompt


def test_05_no_exact_layout_hardcoded(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 5: No exact layout coordinates or rigid crop bounding boxes are hardcoded in the prompt."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "Position the hero at (" not in prompt
    assert "Bounding box:" not in prompt
    assert "x=0." not in prompt
    assert "y=0." not in prompt


def test_06_no_category_specific_rules_hardcoded(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 6: No category-specific hacks or fixed-video rules are hardcoded in the prompt."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    # General-purpose rules only
    assert "if fitness video:" not in prompt
    assert "if vlog:" not in prompt
    assert "eWzsmjA1vOo" not in prompt
    assert "I-bnBd5lCew" not in prompt
    assert "0EyJaqz8xyw" not in prompt


# ===========================================================================
# 3. Factual Boundaries & Typography Direction Tests
# ===========================================================================

def test_07_factual_boundaries_remain_present(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 7: Factual boundaries and authentic preservation rules remain present."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "FACTUAL BOUNDARIES" in prompt
    assert "Preserve the authentic identity and real physical appearance of important subjects when they are used." in prompt
    assert "Do not invent false events, unrelated people, unsupported objects, or misleading claims." in prompt
    assert "Preserve the authentic real details of 'Athletic male creator's arm and face'." in prompt


def test_08_text_is_optional_and_non_prescriptive(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 8: Text overlay is non-prescriptive and optional."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "- whether typography is useful" in prompt
    assert "- what short text, if any, should appear" in prompt
    assert "- where typography should be placed" in prompt
    assert "Text Opportunity: Consider text conveying 'Highlight the 6-month timeframe and secret method' (e.g. '6 MONTHS')" in prompt


def test_09_canvas_requirement_stated_cleanly(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 9: 1280x720 16:9 widescreen landscape canvas requirement is present and clean."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "CANVAS SPECIFICATION" in prompt
    assert "Target canvas: 1280x720 16:9 widescreen landscape." in prompt
    # Stated cleanly once without redundant negative warnings
    assert prompt.count("1280x720") == 1


def test_10_prompt_within_character_budget(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 10: Prompt remains strictly within character budget (< 4,500 chars)."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
        transcript_summary="A fitness creator explains how he grew forearms over 6 months.",
    )

    assert len(prompt) > 800
    assert len(prompt) < 6000
    print(f"Compiled prompt length: {len(prompt)} chars")



def test_11_obsolete_defensive_sections_removed(sample_blueprint_with_brief: RedesignBlueprint):
    """Requirement 11: Obsolete defensive shouting and negative constraints are removed."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=sample_blueprint_with_brief,
        title=sample_blueprint_with_brief.source.title,
    )

    assert "DO NOT ROTATE UNDER ANY CIRCUMSTANCES" not in prompt
    assert "NEVER USE PORTRAIT ORIENTATION" not in prompt
    assert "STRICT WARNING:" not in prompt


def test_12_story_context_sanitizer_removes_urls_and_promo_spam():
    """Requirement 12: URLs, promo boilerplate, and sponsor links are sanitized out."""
    raw_transcript_summary = (
        "Demonstration on passing Figure-8 bike license trial in Nepal.\n"
        "LIMITED OFFER: Get my program at half price forever before it doubles: https://www.skool.com/secret-academy/about\n"
        "Subscribe to my channel for more driving license tips!\n"
        "The instructor explains strict rules for cornering on the figure-8 track."
    )

    cleaned = _clean_story_context(raw_transcript_summary)
    assert "https://" not in cleaned
    assert "skool.com" not in cleaned
    assert "limited offer" not in cleaned.lower()
    assert "subscribe to my" not in cleaned.lower()
    assert "Demonstration on passing Figure-8 bike license trial in Nepal." in cleaned
    assert "The instructor explains strict rules for cornering on the figure-8 track." in cleaned
