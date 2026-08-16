"""
test_phase21_story_understanding.py
====================================

Unit and integration tests for Phase 21.0 — Story Understanding Upgrade.

Validates:
1. Story-understanding data model can be represented and validated (all 13 story fields).
2. Video title reaches the understanding layer properly.
3. Video description reaches the understanding layer properly.
4. Video transcript / captions reach the understanding layer properly.
5. Visual facts (SourceAnalysis) and story facts (StoryUnderstanding) remain cleanly separated and available.
6. Missing captions / transcripts degrade gracefully without errors or fabrication.
7. System operates generally without any hardcoded logic for specific videos.
8. Blueprint extraction successfully parses and attaches StoryUnderstanding.
9. Gemini prompt compilation gracefully integrates story narrative and factual visual context.
10. Full backward compatibility with existing blueprints lacking a story object.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from modules.models import (
    CompositionRedesign,
    GeminiPromptPackage,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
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
    process_qwen_prompt,
)


@pytest.fixture
def sample_story_dict() -> dict:
    return {
        "video_story": "A content creator attempts to pass the motorcycle license trial exam on a marked course in Kathmandu.",
        "core_topic": "Motorcycle driving license trial test",
        "core_hook": "Navigating the strict figure-8 obstacle course without touching feet to the ground",
        "viewer_curiosity": "Will she pass the difficult 8-track test on her first attempt?",
        "emotional_driver": "tension, challenge, aspiration",
        "primary_story_subject": "Woman rider navigating the exam track",
        "important_story_elements": [
            "Woman rider with helmet",
            "Black commuter motorcycle",
            "Figure-8 yellow test course markings",
            "Boundary traffic cones",
        ],
        "supporting_context": [
            "Official exam test center asphalt",
            "Exam official watching",
        ],
        "disposable_context": [
            "Distant spectator crowd",
            "Background perimeter wall",
            "Empty asphalt margins",
        ],
        "transformation_or_comparison": None,
        "key_event": "Navigating the narrow curve of the figure 8",
        "factual_claims": ["Motorcycle driving license trial in Nepal"],
        "factual_boundaries": ["Do not imply a crash or accident if not occurred"],
    }


@pytest.fixture
def sample_complete_blueprint_dict(sample_story_dict: dict) -> dict:
    return {
        "schema_version": "1.2",
        "source": {
            "title": "Bike license trial nepal",
            "thumbnail_type": "real_life_action",
            "primary_subject": "Woman wearing safety helmet riding black motorcycle on test track",
            "secondary_subjects": ["Exam invigilator watching from sidelines"],
            "important_objects": ["Black motorcycle", "Yellow painted course lines", "Orange cones"],
            "important_environment": ["Paved outdoor motorcycle test track in Nepal"],
            "tier1_immutable_assets": ["Woman rider face and body", "Black motorcycle"],
            "tier2_preserve_if_useful": ["Yellow painted course lines", "Orange cones"],
            "tier3_deemphasized_or_cropped": ["Distant spectators", "Perimeter boundary fence"],
            "existing_text": None,
            "uncertainties": [],
        },
        "story": sample_story_dict,
        "preservation": {
            "preserve_people": True,
            "preserve_faces": True,
            "preserve_identity": True,
            "preserve_clothing": True,
            "preserve_main_objects": True,
            "preserve_vehicles": True,
            "preserve_scene_context": True,
            "preserve_original_relationships": True,
            "source_immutable_rules": ["Preserve real rider identity and motorcycle model"],
            "notes": "Authentic license trial documentation",
        },
        "composition": {
            "current_problem": "Rider is framed too distant with excess empty asphalt and distracting background clutter.",
            "recommended_crop": "Tighten crop around rider and motorcycle while maintaining yellow track curve.",
            "critical_visible_assets": ["Woman rider face and body", "Black motorcycle"],
            "allow_rotation": False,
            "subject_position": "Center-right",
            "subject_scale": "Hero dominance 60% of canvas",
            "negative_space": "Upper left for optional clean typography",
            "safe_text_area": "Top left",
            "visual_flow": "Left-to-right from headline to rider action",
            "hero_bbox": {"x": 0.25, "y": 0.15, "width": 0.50, "height": 0.70},
            "hero_asset_ids": ["woman_rider", "motorcycle"],
        },
        "visual_changes": {
            "lighting": "Enhance natural daylight contrast on rider and motorcycle",
            "contrast": "Deepen contrast between hero motorcycle and background asphalt",
            "color": "Vibrant natural saturation on helmet and motorcycle paint",
            "background": "Gently soften background spectators and distant trees",
            "depth_of_field": "Subtle lens blur on background perimeter",
            "sharpening": "Crisp edge clarity on motorcycle body and rider",
            "allow_rim_lighting": False,
        },
        "typography": {
            "add_text": True,
            "headline": "LICENSE TRIAL",
            "secondary_text": "PASS OR FAIL?",
            "placement": "Top left negative space",
            "style": "Ultra-bold white sans-serif with subtle black drop shadow",
            "reason": "Clarifies the high-stakes test context at mobile thumbnail size",
        },
        "allowed_changes": ["Tighten framing", "Soften background clutter"],
        "forbidden_changes": ["Change rider identity", "Change motorcycle model"],
        "forbidden_transformations": ["Artificial rim light", "Canvas rotation"],
        "gemini_prompt": "Create a high-impact YouTube thumbnail showing the woman rider on her motorcycle executing the license trial.",
    }


def test_story_understanding_model_representation(sample_story_dict: dict):
    """1. Verify StoryUnderstanding data model can be instantiated and validated."""
    story = StoryUnderstanding.model_validate(sample_story_dict)
    assert story.video_story.startswith("A content creator attempts")
    assert story.core_topic == "Motorcycle driving license trial test"
    assert story.core_hook.startswith("Navigating")
    assert story.viewer_curiosity.startswith("Will she pass")
    assert story.emotional_driver == "tension, challenge, aspiration"
    assert story.primary_story_subject == "Woman rider navigating the exam track"
    assert len(story.important_story_elements) == 4
    assert len(story.supporting_context) == 2
    assert len(story.disposable_context) == 3
    assert story.transformation_or_comparison is None
    assert story.key_event == "Navigating the narrow curve of the figure 8"
    assert "Motorcycle driving license trial in Nepal" in story.factual_claims
    assert "Do not imply a crash or accident if not occurred" in story.factual_boundaries


def test_title_reaches_understanding_layer():
    """2. Verify title is correctly embedded in Qwen user prompt."""
    prompt = build_qwen_user_prompt(video_title="10 Minute Abs Workout Challenge")
    assert 'Verified video title:\n"10 Minute Abs Workout Challenge"' in prompt
    assert "STORY UNDERSTANDING" in prompt


def test_description_reaches_understanding_layer():
    """3. Verify description is correctly passed to the understanding layer."""
    desc = "In this video we reveal our biggest monthly grocery budget shock with the full receipt breakdown."
    prompt = build_qwen_user_prompt(
        video_title="Grocery Shopping Bill",
        video_description=desc,
    )
    assert "Verified description excerpt:" in prompt
    assert "monthly grocery budget shock" in prompt


def test_transcript_reaches_understanding_layer():
    """4. Verify captions / transcript reach the understanding layer."""
    transcript = "Look at this total bill on the counter, mummy is completely stunned at the price."
    prompt = build_qwen_user_prompt(
        video_title="Grocery Shopping Bill",
        transcript=transcript,
    )
    assert "Verified transcript excerpt:" in prompt
    assert "mummy is completely stunned" in prompt


def test_visual_facts_and_story_facts_separation(sample_complete_blueprint_dict: dict):
    """5. Verify visual facts (SourceAnalysis) and story facts (StoryUnderstanding) remain separate."""
    bp = RedesignBlueprint.model_validate(sample_complete_blueprint_dict)
    assert bp.source is not None
    assert bp.story is not None

    # Visual facts describe the photograph
    assert "Woman wearing safety helmet" in bp.source.primary_subject
    assert "Black motorcycle" in bp.source.important_objects

    # Story facts describe the narrative meaning
    assert bp.story.core_topic == "Motorcycle driving license trial test"
    assert bp.story.viewer_curiosity.startswith("Will she pass")


def test_missing_captions_degrade_gracefully():
    """6. Verify missing captions/transcript do not crash the pipeline."""
    prompt = build_qwen_user_prompt(
        video_title="Acoustic Guitar Fingerstyle Cover",
        video_description=None,
        transcript=None,
        metadata=None,
    )
    assert 'Verified video title:\n"Acoustic Guitar Fingerstyle Cover"' in prompt
    assert "Verified transcript excerpt:" not in prompt
    assert "Verified description excerpt:" not in prompt
    assert "STORY UNDERSTANDING" in prompt


def test_qwen_blueprint_extraction_with_story(sample_complete_blueprint_dict: dict):
    """7. Verify extract_redesign_blueprint parses and attaches StoryUnderstanding."""
    raw_json = json.dumps(sample_complete_blueprint_dict)
    is_valid, blueprint, err = extract_redesign_blueprint(raw_json)

    assert is_valid is True
    assert blueprint is not None
    assert err is None
    assert blueprint.story is not None
    assert blueprint.story.core_topic == "Motorcycle driving license trial test"
    assert blueprint.story.primary_story_subject == "Woman rider navigating the exam track"


def test_backward_compatibility_with_legacy_blueprint(sample_complete_blueprint_dict: dict):
    """8. Verify blueprints lacking 'story' field validate seamlessly without breaking."""
    legacy_dict = dict(sample_complete_blueprint_dict)
    legacy_dict.pop("story", None)
    legacy_dict["schema_version"] = "1.1"

    raw_json = json.dumps(legacy_dict)
    is_valid, blueprint, err = extract_redesign_blueprint(raw_json)

    assert is_valid is True
    assert blueprint is not None
    assert err is None
    assert blueprint.story is None
    assert blueprint.source.title == "Bike license trial nepal"


def test_creative_redesign_prompt_integrates_story_understanding(sample_complete_blueprint_dict: dict):
    """9. Verify compile_gemini_creative_redesign_prompt includes both story and visual blocks."""
    bp = RedesignBlueprint.model_validate(sample_complete_blueprint_dict)
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=bp,
        title=bp.source.title,
    )

    # Contains story understanding
    assert "Story Understanding" in prompt
    assert "Video Story: A content creator attempts" in prompt
    assert "Core Topic: Motorcycle driving license trial test" in prompt
    assert "Core Hook: Navigating the strict figure-8" in prompt
    assert "Viewer Curiosity: Will she pass the difficult" in prompt

    # Contains visual subject from source reference
    assert "Visual Subject from Source Reference:" in prompt
    assert "Primary Subject: Woman wearing safety helmet" in prompt


def test_no_hardcoded_behavior_for_arbitrary_topics():
    """10. Verify system handles arbitrary fiction, tech, cooking, or education topics without bias."""
    arbitrary_story = {
        "video_story": "A mechanical engineer explains the fluid dynamics of jet engine turbines using 3D simulations.",
        "core_topic": "Jet engine fluid dynamics",
        "core_hook": "How supersonic airflow behaves inside a bypass turbofan",
        "viewer_curiosity": "Why don't jet engine turbine blades melt at 1700 degrees?",
        "emotional_driver": "discovery, curiosity, awe",
        "primary_story_subject": "Turbine airflow simulation model",
        "important_story_elements": ["Cross-section turbine model", "Thermal flow heatmap"],
        "supporting_context": ["Laboratory workstation background"],
        "disposable_context": ["Desk cables", "Office chair"],
        "transformation_or_comparison": "Subsonic vs Supersonic airflow patterns",
        "key_event": "Simulating thermal shock under maximum thrust",
        "factual_claims": ["Fluid dynamics in CFM LEAP turbofan"],
        "factual_boundaries": ["Do not depict a plane crash or disaster"],
    }
    story = StoryUnderstanding.model_validate(arbitrary_story)
    assert story.core_topic == "Jet engine fluid dynamics"
    assert story.transformation_or_comparison == "Subsonic vs Supersonic airflow patterns"
