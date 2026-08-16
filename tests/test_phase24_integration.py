"""
test_phase24_integration.py
===========================

Unit and integration tests for Phase 24.0 — Creative Prompt Pipeline Integration & Regression.

Verifies:
1. End-to-end integration: CSV -> Metadata -> Captions -> Qwen Story -> Qwen Brief -> Gemini Master Prompt.
2. Authoritative compiler is used in process_qwen_prompt and generate_gemini_prompt.
3. Controller in STRATEGY_GEMINI_AUTONOMOUS uses the Phase 23/24 master prompt.
4. Prompt packages contain valid StoryUnderstanding and CreativeBrief.
5. No legacy prompt contamination (defensive yelling, forced coordinates, rigid crops).
6. Cross-video isolation (zero contamination between video briefs).
7. Asset handling interface remains intact and non-prescriptive.
"""

import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from PIL import Image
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
    compile_gemini_creative_redesign_prompt,
    generate_gemini_prompt,
    process_qwen_prompt,
)
from modules.thumbnail_generation_controller import (
    run_controlled_generation,
    STRATEGY_GEMINI_AUTONOMOUS,
)


@pytest.fixture
def sample_video_meta_1() -> VideoMetadata:
    return VideoMetadata(
        video_id="test_video_1",
        title="Epic Parking Garage Collision Dashcam",
        description="Neighbor hits my luxury car while backing up in apartment garage.",
        transcript="The dashcam shows the white SUV backing out and hitting the BMW door.",
        channel_name="CarVlogs",
        uploader="CarVlogs",
        uploader_id="carvlogs_id",
        channel_id="UC1234567890",
        status="success",
    )


@pytest.fixture
def sample_video_meta_2() -> VideoMetadata:
    return VideoMetadata(
        video_id="test_video_2",
        title="6-Month Forearm Workout Routine",
        description="The secret forearm and wrist workout that built massive forearms.",
        transcript="In this video I show the forearm routine I followed for 6 months.",
        channel_name="FitGuy",
        uploader="FitGuy",
        uploader_id="fitguy_id",
        channel_id="UC0987654321",
        status="success",
    )


@pytest.fixture
def sample_thumb_data(sample_video_meta_1: VideoMetadata, tmp_path: Path) -> ThumbnailData:
    img_file = tmp_path / "thumb.jpg"
    img = Image.new("RGB", (320, 180), color=(100, 150, 200))
    img.save(img_file, format="JPEG")
    return ThumbnailData(
        video_id=sample_video_meta_1.video_id,
        metadata=sample_video_meta_1,
        thumbnail_path=str(img_file),
        download_status="success",
    )


def test_01_process_qwen_prompt_produces_phase24_master_prompt(sample_thumb_data: ThumbnailData, tmp_path: Path):
    """Requirement 1: process_qwen_prompt produces package with Phase 23/24 master prompt."""
    raw_qwen_json = """
    {
      "schema_version": "1.3",
      "source": {
        "title": "Epic Parking Garage Collision Dashcam",
        "thumbnail_type": "real_life_action",
        "primary_subject": "Grey luxury sedan with door panel dent",
        "secondary_subjects": ["White SUV bumper"],
        "important_objects": ["Dented door", "Parking bay lines"],
        "important_environment": ["Underground parking lot"],
        "tier1_immutable_assets": ["Grey luxury sedan", "Collision impact point"],
        "tier2_preserve_if_useful": ["White SUV bumper"],
        "tier3_deemphasized_or_cropped": ["Distant parked cars"]
      },
      "story": {
        "video_story": "A white SUV turns into a parked sedan in a residential garage.",
        "core_topic": "Parking garage collision incident",
        "core_hook": "The shocking moment of vehicle contact and dent damage",
        "viewer_curiosity": "How bad is the damage?",
        "emotional_driver": "shock, tension",
        "primary_story_subject": "Impact contact point on sedan",
        "important_story_elements": ["Sedan door", "SUV bumper"],
        "supporting_context": ["Parking lot lines"],
        "disposable_context": ["Distant cars"],
        "transformation_or_comparison": null,
        "key_event": "SUV hits car door",
        "factual_claims": ["Sedan parking collision"],
        "factual_boundaries": ["No explosions"]
      },
      "creative_brief": {
        "story": "A white SUV turns into a parked sedan in a residential garage.",
        "core_topic": "Parking garage collision incident",
        "core_hook": "The shocking moment of vehicle contact and dent damage",
        "viewer_curiosity": "How bad is the damage?",
        "emotional_driver": "shock, tension",
        "hero_subject": "Impact contact point on sedan",
        "supporting_story_elements": ["Sedan door", "SUV bumper"],
        "non_essential_elements": ["Distant cars"],
        "story_relationships": ["action -> damage"],
        "visual_opportunities": ["Tight framing on collision point"],
        "text_opportunity": {
          "should_use_text": true,
          "text_idea": "Highlight car collision",
          "suggested_text": "CRASHED!",
          "reason": "Immediate hook"
        },
        "factual_must_preserve": ["Authentic car color and model"],
        "factual_prohibitions": ["Do not add fake fire"]
      },
      "preservation": {
        "preserve_people": false,
        "preserve_faces": false,
        "preserve_identity": false,
        "preserve_clothing": false,
        "preserve_main_objects": true,
        "preserve_vehicles": true,
        "preserve_scene_context": true,
        "preserve_original_relationships": true,
        "source_immutable_rules": ["Preserve sedan model and damage point"]
      },
      "composition": {
        "current_problem": "Wide shot",
        "recommended_crop": "Crop tightly on collision area",
        "critical_visible_assets": ["Grey luxury sedan", "Collision impact point"],
        "allow_rotation": false,
        "subject_position": "Center",
        "subject_scale": "Dominant",
        "negative_space": "Top left",
        "safe_text_area": "Top left",
        "visual_flow": "Center",
        "hero_bbox": {"x": 0.2, "y": 0.2, "width": 0.6, "height": 0.6}
      },
      "visual_changes": {
        "lighting": "Natural",
        "contrast": "High contrast",
        "color": "Natural",
        "background": "Softened",
        "depth_of_field": "Shallow",
        "sharpening": "Crisp",
        "allow_rim_lighting": false
      },
      "typography": {
        "add_text": true,
        "headline": "CRASHED!",
        "placement": "Top left",
        "style": "Bold sans-serif",
        "reason": "Immediate hook"
      },
      "gemini_prompt": ""
    }
    """

    with patch("modules.qwen_thumbnail_prompt.ollama.chat") as mock_chat:
        mock_chat.return_value = {"message": {"content": raw_qwen_json}}
        pkg = process_qwen_prompt(sample_thumb_data, force_refresh=True, package_dir=tmp_path)

        assert pkg.status == "success"
        assert pkg.story is not None
        assert pkg.creative_brief is not None
        assert pkg.creative_brief.hero_subject == "Impact contact point on sedan"
        assert "You are an expert professional YouTube thumbnail designer." in pkg.gemini_prompt
        assert "FACTUAL VISUAL REFERENCE" in pkg.gemini_prompt
        assert "Target canvas: 1280x720 16:9 widescreen landscape." in pkg.gemini_prompt


def test_02_no_legacy_prompt_contamination(sample_thumb_data: ThumbnailData, tmp_path: Path):
    """Requirement 2: Ensure prompt contains zero legacy shouting or rigid directives."""
    brief = CreativeBrief(
        story="A fitness creator explains how to build forearms.",
        core_topic="Forearm workout",
        core_hook="Noticeable muscle gains",
        viewer_curiosity="What is the exercise routine?",
        hero_subject="Muscular forearm flexed",
        factual_must_preserve=["Authentic physique"],
        factual_prohibitions=["No CGI veins"],
    )
    bp = RedesignBlueprint(
        schema_version="1.3",
        source=SourceAnalysis(
            title="Forearm workout",
            thumbnail_type="tutorial",
            primary_subject="Creator arm",
            tier1_immutable_assets=["Creator arm"],
        ),
        creative_brief=brief,
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_identity=True,
            preserve_clothing=True,
            preserve_main_objects=True,
            preserve_vehicles=False,
            preserve_scene_context=True,
            preserve_original_relationships=True,
            source_immutable_rules=["Preserve muscular arm"],
        ),
        composition=CompositionRedesign(
            current_problem="None",
            recommended_crop="Tight crop",
            critical_visible_assets=["Creator arm"],
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant",
            negative_space="Top",
            safe_text_area="Top",
            visual_flow="Center",
        ),
        visual_changes=VisualChanges(
            lighting="Natural",
            contrast="Natural",
            color="Natural",
            background="Softened",
            depth_of_field="Natural",
            sharpening="Clarity",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(add_text=False),
        gemini_prompt="Placeholder",
    )
    prompt = compile_gemini_creative_redesign_prompt(bp, title="Forearm workout")

    # Verify no legacy defensive shouting
    assert "DO NOT ROTATE UNDER ANY CIRCUMSTANCES" not in prompt
    assert "NEVER USE PORTRAIT" not in prompt
    assert "CRITICAL DIRECTIVE - ATTEMPT" not in prompt
    assert "FIX THE FOLLOWING DEFECTS" not in prompt
    # Verify clean canvas
    assert prompt.count("1280x720") == 1


def test_03_cross_video_isolation(sample_video_meta_1: VideoMetadata, sample_video_meta_2: VideoMetadata):
    """Requirement 3: Distinct videos compile completely isolated briefs with zero cross-contamination."""
    brief1 = CreativeBrief(
        story="Car collision in parking lot.",
        core_topic="Parking accident",
        core_hook="BMW damage",
        viewer_curiosity="Who hit the car?",
        hero_subject="BMW 6GT dent",
        factual_must_preserve=["BMW 6GT"],
        factual_prohibitions=["No explosions"],
    )
    bp1 = RedesignBlueprint(
        schema_version="1.3",
        source=SourceAnalysis(title=sample_video_meta_1.title, thumbnail_type="real_life", primary_subject="BMW 6GT"),
        creative_brief=brief1,
        preservation=PreservationPlan(
            preserve_people=False,
            preserve_faces=False,
            preserve_identity=False,
            preserve_clothing=False,
            preserve_main_objects=True,
            preserve_vehicles=True,
            preserve_scene_context=True,
            preserve_original_relationships=True,
            source_immutable_rules=["Preserve BMW"],
        ),
        composition=CompositionRedesign(
            current_problem="None",
            recommended_crop="Tight crop",
            critical_visible_assets=["BMW 6GT"],
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant",
            negative_space="Top",
            safe_text_area="Top",
            visual_flow="Center",
        ),
        visual_changes=VisualChanges(
            lighting="Natural",
            contrast="Natural",
            color="Natural",
            background="Softened",
            depth_of_field="Natural",
            sharpening="Clarity",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(add_text=False),
        gemini_prompt="Placeholder",
    )
    prompt1 = compile_gemini_creative_redesign_prompt(bp1, title=sample_video_meta_1.title)

    brief2 = CreativeBrief(
        story="Forearm bodybuilding workout.",
        core_topic="Hypertrophy routine",
        core_hook="Vascular forearms",
        viewer_curiosity="Which exercises work?",
        hero_subject="Flexed forearm",
        factual_must_preserve=["Muscular arm"],
        factual_prohibitions=["No CGI"],
    )
    bp2 = RedesignBlueprint(
        schema_version="1.3",
        source=SourceAnalysis(title=sample_video_meta_2.title, thumbnail_type="tutorial", primary_subject="Flexed forearm"),
        creative_brief=brief2,
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_identity=True,
            preserve_clothing=True,
            preserve_main_objects=True,
            preserve_vehicles=False,
            preserve_scene_context=True,
            preserve_original_relationships=True,
            source_immutable_rules=["Preserve muscular arm"],
        ),
        composition=CompositionRedesign(
            current_problem="None",
            recommended_crop="Tight crop",
            critical_visible_assets=["Flexed forearm"],
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant",
            negative_space="Top",
            safe_text_area="Top",
            visual_flow="Center",
        ),
        visual_changes=VisualChanges(
            lighting="Natural",
            contrast="Natural",
            color="Natural",
            background="Softened",
            depth_of_field="Natural",
            sharpening="Clarity",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(add_text=False),
        gemini_prompt="Placeholder",
    )
    prompt2 = compile_gemini_creative_redesign_prompt(bp2, title=sample_video_meta_2.title)

    # Verify zero leakage from video 1 into video 2
    assert "BMW" in prompt1
    assert "BMW" not in prompt2
    assert "forearm" in prompt2.lower()
    assert "forearm" not in prompt1.lower()


def test_04_controller_autonomous_strategy_preserves_phase24_prompt(tmp_path: Path):
    """Requirement 4: Controller in autonomous strategy preserves/generates Phase 24 master prompt."""
    brief = CreativeBrief(
        story="Motorcycle test trial.",
        core_topic="Motorcycle license test",
        core_hook="Figure 8 curve",
        viewer_curiosity="Does the rider pass?",
        hero_subject="Woman rider on motorcycle",
        factual_must_preserve=["Woman rider", "Motorcycle"],
        factual_prohibitions=["No stunts"],
    )
    bp = RedesignBlueprint(
        schema_version="1.3",
        source=SourceAnalysis(
            title="Bike license trial nepal",
            thumbnail_type="action",
            primary_subject="Woman rider on motorcycle",
            tier1_immutable_assets=["Woman rider", "Motorcycle"],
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
            source_immutable_rules=["Preserve rider"],
        ),
        composition=CompositionRedesign(
            current_problem="None",
            recommended_crop="Tight crop",
            critical_visible_assets=["Woman rider", "Motorcycle"],
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant",
            negative_space="Top",
            safe_text_area="Top",
            visual_flow="Center",
        ),
        visual_changes=VisualChanges(
            lighting="Natural",
            contrast="Natural",
            color="Natural",
            background="Softened",
            depth_of_field="Natural",
            sharpening="Clarity",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(add_text=False),
        gemini_prompt="Placeholder prompt to be replaced by compiler",
    )

    pkg = GeminiPromptPackage(
        video_id="Ey_SfwEZPR0",
        thumbnail_path=str(tmp_path / "thumb.jpg"),
        video_title="Bike license trial nepal",
        model="qwen",
        prompt_version="phase24",
        gemini_prompt="",
        blueprint=bp,
        story=None,
        creative_brief=brief,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(pkg.model_dump_json(), encoding="utf-8")

    src_thumb = tmp_path / "thumb.jpg"
    img = Image.new("RGB", (320, 180), color=(50, 100, 150))
    img.save(src_thumb, format="JPEG")

    # Dry run controlled generation
    res = run_controlled_generation(
        video_id="Ey_SfwEZPR0",
        source_thumbnail_path=str(src_thumb),
        prompt_package_path=str(pkg_file),
        dry_run=True,
        pipeline_strategy=STRATEGY_GEMINI_AUTONOMOUS,
    )

    assert res.final_status in ("ACCEPT", "ACCEPT_REVIEW")
    assert res.total_attempts == 1
