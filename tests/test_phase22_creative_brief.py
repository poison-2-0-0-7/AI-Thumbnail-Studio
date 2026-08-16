"""
test_phase22_creative_brief.py
==============================

Unit and integration tests for Phase 22.0 — Qwen Creative Brief Architecture.

Validates:
1. Complete creative brief data model can be represented and validated (all 13 fields).
2. Missing optional information degrades gracefully.
3. Factual boundary preservation (factual_must_preserve and factual_prohibitions).
4. Story / hook separation (story, core_topic, core_hook, viewer_curiosity).
5. Hero identification (hero_subject is distinct from raw Tier-1 preservation list).
6. Supporting vs non-essential context separation.
7. Text opportunity analysis (non-prescriptive, does not force rigid font/styling).
8. Creative freedom preservation (no exact coordinates, crop rectangles, or rigid layout forced).
9. Generalized behavior (arbitrary topics, no hardcoded validation-video logic).
10. Backward compatibility with legacy blueprints and packages.
"""

from __future__ import annotations

import json
import pytest

from modules.models import (
    CompositionRedesign,
    CreativeBrief,
    GeminiPromptPackage,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
    TextOpportunity,
    ThumbnailData,
    TypographyPlan,
    VideoMetadata,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import (
    build_qwen_user_prompt,
    compile_gemini_creative_redesign_prompt,
    compile_gemini_prompt_from_blueprint,
    extract_redesign_blueprint,
    generate_gemini_prompt,
)


@pytest.fixture
def sample_complete_creative_brief_dict() -> dict:
    return {
        "story": "A driver parks their BMW in a residential lot when a neighboring SUV misjudges a turn and collides into the side door.",
        "core_topic": "Parking lot collision incident captured on dashcam",
        "core_hook": "The shocking moment of impact and aftermath confrontation",
        "viewer_curiosity": "How bad is the damage and how did the neighbor react?",
        "emotional_driver": "shock, frustration, tension",
        "hero_subject": "Impact contact point between the neighbor's vehicle and the BMW 6GT door",
        "supporting_story_elements": [
            "BMW 6GT side profile",
            "Neighbor's colliding SUV bumper",
            "Parking bay line markings",
        ],
        "non_essential_elements": [
            "Distant background parked cars",
            "Empty asphalt margins",
            "Overhead parking structure beams",
        ],
        "story_relationships": [
            "action -> consequence: neighbor misjudges turn causing dented BMW door panel",
            "problem -> evidence: dashcam footage captures undisputed collision angle",
        ],
        "visual_opportunities": [
            "Dramatic close-up emphasizing the precise point of vehicle contact",
            "Dynamic tension highlighting the fresh dent damage against pristine paint",
        ],
        "text_opportunity": {
            "should_use_text": True,
            "text_idea": "Highlight the parking collision event",
            "suggested_text": "HE HIT MY BMW!",
            "reason": "Reinforces the emotional confrontation hook without cluttering vehicle detail",
        },
        "factual_must_preserve": [
            "BMW 6GT vehicle model and authentic metallic paint color",
            "Real accident contact location",
        ],
        "factual_prohibitions": [
            "Do not invent catastrophic explosions or fake totaled damage",
            "Do not alter vehicle makes",
        ],
    }


@pytest.fixture
def sample_complete_blueprint_v13_dict(sample_complete_creative_brief_dict: dict) -> dict:
    return {
        "schema_version": "1.3",
        "source": {
            "title": "Neighbour crashes in to my BMW 6GT in the parking #bmw",
            "thumbnail_type": "real_life_action",
            "primary_subject": "Grey BMW 6GT sedan with impact on driver-side door",
            "secondary_subjects": ["Neighbor's white SUV at angle of contact"],
            "important_objects": ["Dented door panel", "Tire track marks"],
            "important_environment": ["Underground concrete residential parking garage"],
            "tier1_immutable_assets": ["Grey BMW 6GT", "Impact contact point"],
            "tier2_preserve_if_useful": ["Neighbor's white SUV bumper", "Parking bay markings"],
            "tier3_deemphasized_or_cropped": ["Distant parked cars", "Concrete ceiling pipes"],
            "existing_text": None,
            "uncertainties": [],
        },
        "story": {
            "video_story": "A driver parks their BMW in a residential lot when a neighboring SUV misjudges a turn and collides into the side door.",
            "core_topic": "Parking lot collision incident captured on dashcam",
            "core_hook": "The shocking moment of impact and aftermath confrontation",
            "viewer_curiosity": "How bad is the damage and how did the neighbor react?",
            "emotional_driver": "shock, frustration",
            "primary_story_subject": "Impact point between BMW 6GT and neighbor SUV",
            "important_story_elements": ["BMW 6GT door", "SUV bumper"],
            "supporting_context": ["Parking bay"],
            "disposable_context": ["Distant parked cars"],
            "transformation_or_comparison": None,
            "key_event": "Side-impact collision in parking bay",
            "factual_claims": ["BMW 6GT parking collision"],
            "factual_boundaries": ["No fake explosions"],
        },
        "creative_brief": sample_complete_creative_brief_dict,
        "preservation": {
            "preserve_people": True,
            "preserve_faces": True,
            "preserve_identity": True,
            "preserve_clothing": True,
            "preserve_main_objects": True,
            "preserve_vehicles": True,
            "preserve_scene_context": True,
            "preserve_original_relationships": True,
            "source_immutable_rules": ["Preserve authentic BMW model and damage location"],
            "notes": "Authentic collision footage documentation",
        },
        "composition": {
            "current_problem": "Original framing is too wide with excess ceiling pipes and empty concrete floor.",
            "recommended_crop": "Tighten framing onto the BMW and colliding SUV impact zone.",
            "critical_visible_assets": ["Grey BMW 6GT", "Impact contact point"],
            "allow_rotation": False,
            "subject_position": "Center",
            "subject_scale": "Dominant 65% canvas",
            "negative_space": "Top left for optional title text",
            "safe_text_area": "Top left",
            "visual_flow": "Left-to-right toward impact point",
            "hero_bbox": {"x": 0.20, "y": 0.20, "width": 0.60, "height": 0.60},
            "hero_asset_ids": ["bmw_6gt", "impact_point"],
        },
        "visual_changes": {
            "lighting": "Enhance garage ambient contrast on vehicle panels",
            "contrast": "Deepen contrast between car reflection and concrete floor",
            "color": "Accurate paint luster without fake neon saturation",
            "background": "Gently soften background parked cars and ceiling pipes",
            "depth_of_field": "Subtle lens blur on background pillars",
            "sharpening": "Crisp edge clarity on BMW body lines and dent detail",
            "allow_rim_lighting": False,
        },
        "typography": {
            "add_text": True,
            "headline": "PARKING CRASH",
            "secondary_text": "ON DASHCAM",
            "placement": "Top left negative space",
            "style": "Bold red and white sans-serif with dark shadow",
            "reason": "Clarifies the dashcam collision context",
        },
        "allowed_changes": ["Reframe onto collision zone", "Soften background garage"],
        "forbidden_changes": ["Change car models", "Invent fake explosion"],
        "forbidden_transformations": ["Rotation", "Artificial rim glow"],
        "gemini_prompt": "Create a high-impact YouTube thumbnail showing the BMW 6GT and neighbor SUV at the moment of parking contact.",
    }


def test_complete_creative_brief_representation(sample_complete_creative_brief_dict: dict):
    """1. Verify complete CreativeBrief model can be instantiated and validated."""
    brief = CreativeBrief.model_validate(sample_complete_creative_brief_dict)
    assert brief.story.startswith("A driver parks their BMW")
    assert brief.core_topic == "Parking lot collision incident captured on dashcam"
    assert brief.core_hook.startswith("The shocking moment")
    assert brief.viewer_curiosity.startswith("How bad is the damage")
    assert brief.emotional_driver == "shock, frustration, tension"
    assert "Impact contact point" in brief.hero_subject
    assert len(brief.supporting_story_elements) == 3
    assert len(brief.non_essential_elements) == 3
    assert len(brief.story_relationships) == 2
    assert len(brief.visual_opportunities) == 2
    assert brief.text_opportunity is not None
    assert brief.text_opportunity.should_use_text is True
    assert brief.text_opportunity.suggested_text == "HE HIT MY BMW!"
    assert len(brief.factual_must_preserve) == 2
    assert len(brief.factual_prohibitions) == 2


def test_missing_optional_information_handling():
    """2. Verify missing optional fields (emotional_driver, text_opportunity, etc.) degrade gracefully."""
    minimal_dict = {
        "story": "A guitarist performs an acoustic fingerstyle arrangement of a popular song in a music studio.",
        "core_topic": "Acoustic fingerstyle guitar cover",
        "core_hook": "Intimate musical performance with skilled fingerpicking technique",
        "viewer_curiosity": "How does the acoustic version sound?",
        "hero_subject": "Musician playing acoustic guitar",
        "supporting_story_elements": ["Guitar fretboard", "Studio microphone"],
        "non_essential_elements": ["Studio acoustic foam wall"],
        "factual_must_preserve": ["Authentic performer identity", "Acoustic guitar model"],
        "factual_prohibitions": ["Do not turn into cartoon or CGI"],
    }
    brief = CreativeBrief.model_validate(minimal_dict)
    assert brief.emotional_driver is None
    assert brief.story_relationships == []
    assert brief.visual_opportunities == []
    assert brief.text_opportunity is None
    assert len(brief.factual_must_preserve) == 2


def test_factual_boundary_preservation(sample_complete_creative_brief_dict: dict):
    """3. Verify factual boundaries and must-preserves are strictly recorded."""
    brief = CreativeBrief.model_validate(sample_complete_creative_brief_dict)
    assert any("BMW 6GT" in item for item in brief.factual_must_preserve)
    assert any("explosions" in item.lower() for item in brief.factual_prohibitions)


def test_story_and_hook_separation(sample_complete_creative_brief_dict: dict):
    """4. Verify story, core topic, hook, and viewer curiosity are cleanly distinguished."""
    brief = CreativeBrief.model_validate(sample_complete_creative_brief_dict)
    assert brief.story != brief.core_topic
    assert brief.core_hook != brief.viewer_curiosity
    assert "dashcam" in brief.core_topic.lower()
    assert "shocking" in brief.core_hook.lower()
    assert "how bad" in brief.viewer_curiosity.lower()


def test_hero_identification_distinct_from_tier1_union(sample_complete_blueprint_v13_dict: dict):
    """5. Verify hero subject is specific visual priority, not a generic union of all Tier-1 elements."""
    bp = RedesignBlueprint.model_validate(sample_complete_blueprint_v13_dict)
    brief = bp.creative_brief
    assert brief is not None

    # Tier-1 contains both vehicle and contact point
    assert len(bp.source.tier1_immutable_assets) >= 2
    # Hero subject explicitly identifies the focal collision contact
    assert "Impact contact point" in brief.hero_subject


def test_supporting_vs_non_essential_context(sample_complete_creative_brief_dict: dict):
    """6. Verify supporting context is cleanly separated from non-essential clutter."""
    brief = CreativeBrief.model_validate(sample_complete_creative_brief_dict)
    assert "BMW 6GT side profile" in brief.supporting_story_elements
    assert "Distant background parked cars" in brief.non_essential_elements
    assert not set(brief.supporting_story_elements).intersection(set(brief.non_essential_elements))


def test_text_opportunity_non_prescriptive():
    """7. Verify TextOpportunity model is non-prescriptive and conveys concept/idea."""
    opp = TextOpportunity(
        should_use_text=True,
        text_idea="Highlight the rapid 6-month forearm transformation",
        suggested_text="6 MONTHS",
        reason="Provides immediate temporal context for the muscle growth result",
    )
    assert opp.should_use_text is True
    assert "6-month" in opp.text_idea
    assert opp.suggested_text == "6 MONTHS"


def test_creative_freedom_preservation_in_brief(sample_complete_creative_brief_dict: dict):
    """8. Verify CreativeBrief does not prescribe rigid coordinates or forced compositions."""
    brief = CreativeBrief.model_validate(sample_complete_creative_brief_dict)

    # Brief contains high-level opportunities, NOT mandatory pixel coordinates
    for opp in brief.visual_opportunities:
        assert "x=" not in opp and "y=" not in opp
        assert "pixels" not in opp.lower()


def test_no_hardcoded_behavior_across_arbitrary_domains():
    """9. Verify CreativeBrief operates cleanly across arbitrary gaming, cooking, or education topics."""
    gaming_brief = {
        "story": "Two siblings compete in an intense blindfolded cooking challenge with funny unexpected kitchen fails.",
        "core_topic": "Blindfolded family kitchen competition",
        "core_hook": "Hilarious cooking blunders and sibling rivalry",
        "viewer_curiosity": "Who will make the messiest dish and who will win?",
        "emotional_driver": "humor, laughter, suspense",
        "hero_subject": "Contestants wearing blindfolds holding cooking utensils with chaotic expressions",
        "supporting_story_elements": ["Messy kitchen counter", "Whisk and bowl"],
        "non_essential_elements": ["Kitchen cabinets", "Background refrigerator"],
        "story_relationships": ["challenge -> outcome: blindfolded cooking creates hilarious dessert"],
        "visual_opportunities": ["Capture mid-action flour spill with expressive facial reactions"],
        "text_opportunity": {
            "should_use_text": True,
            "text_idea": "Blindfolded cooking challenge",
            "suggested_text": "BLINDFOLD COOKING!",
            "reason": "Instantly establishes the game premise",
        },
        "factual_must_preserve": ["Authentic contestant faces and identities"],
        "factual_prohibitions": ["Do not invent professional chef setting"],
    }
    brief = CreativeBrief.model_validate(gaming_brief)
    assert brief.core_topic == "Blindfolded family kitchen competition"
    assert brief.emotional_driver == "humor, laughter, suspense"


def test_extract_redesign_blueprint_with_creative_brief(sample_complete_blueprint_v13_dict: dict):
    """10. Verify extract_redesign_blueprint extracts creative_brief and populates effective_creative_brief."""
    raw_json = json.dumps(sample_complete_blueprint_v13_dict)
    is_valid, blueprint, err = extract_redesign_blueprint(raw_json)

    assert is_valid is True
    assert blueprint is not None
    assert err is None
    assert blueprint.creative_brief is not None
    assert blueprint.effective_creative_brief is not None
    assert blueprint.effective_creative_brief.core_topic == "Parking lot collision incident captured on dashcam"


def test_backward_compatibility_synthesizes_creative_brief_from_story(sample_complete_blueprint_v13_dict: dict):
    """11. Verify legacy blueprints with only 'story' automatically synthesize effective_creative_brief."""
    legacy_dict = dict(sample_complete_blueprint_v13_dict)
    legacy_dict.pop("creative_brief", None)
    legacy_dict["schema_version"] = "1.2"

    raw_json = json.dumps(legacy_dict)
    is_valid, blueprint, err = extract_redesign_blueprint(raw_json)

    assert is_valid is True
    assert blueprint is not None
    assert blueprint.creative_brief is None
    assert blueprint.effective_creative_brief is not None
    assert blueprint.effective_creative_brief.story.startswith("A driver parks their BMW")
    assert blueprint.effective_creative_brief.core_topic == "Parking lot collision incident captured on dashcam"


def test_compile_gemini_creative_redesign_prompt_formats_brief(sample_complete_blueprint_v13_dict: dict):
    """12. Verify compile_gemini_creative_redesign_prompt includes Structured Creative Brief."""
    bp = RedesignBlueprint.model_validate(sample_complete_blueprint_v13_dict)
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=bp,
        title=bp.source.title,
    )

    assert "Creative Brief for Gemini:" in prompt
    assert "- Video Story: A driver parks their BMW" in prompt
    assert "- Core Topic: Parking lot collision incident captured on dashcam" in prompt
    assert "- Core Hook: The shocking moment of impact" in prompt
    assert "- Primary Story Subject / Hero: Impact contact point" in prompt
    assert "- Supporting Story Elements: BMW 6GT side profile" in prompt
    assert "- Non-Essential Context: Distant background parked cars" in prompt
    assert "- Story Relationships: action -> consequence" in prompt
    assert "- Visual Opportunities: Dramatic close-up" in prompt
    assert "- Text Opportunity: Consider text conveying 'Highlight the parking collision event'" in prompt
    assert "- Factual Must-Preserve: BMW 6GT vehicle model" in prompt
    assert "- Factual Prohibitions: Do not invent catastrophic explosions" in prompt
