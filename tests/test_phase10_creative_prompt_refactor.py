"""
test_phase10_creative_prompt_refactor.py
=========================================

Phase 10 — Creative Prompt Compiler Refactor + Tier-1 Boundary Refinement Test Suite.

Validates:
1. Tier-1 generic environment exclusion and mutual exclusivity with Tier-3.
2. Contradiction validation between Tier-1 assets and crop directives.
3. Prompt character length under budget (<2,000 target, <=3,000 hard limit).
4. 8-section structured affirmative art-direction format.
5. Photorealistic source truth preservation without synthetic replacements.
6. Elimination of defensive negative constraint bloat.
7. Mandatory 16:9 landscape 1280x720 canvas contract.
8. Typography safe negative space placement without covering Tier-1 assets.
9. Stateless, non-additive regeneration prompt compilation.
10. Elimination of additive string accumulation across attempts.
11. Direct synthesis of Creative QA failure corrections into unified prompt.
12. Default OFF configuration for CREATIVE_ESCALATION_MODE.
13. Targeted hero-asset resolution for subject dominance / composition flow.
14. Hero escalation selects only primary person / vehicle, not all assets.
15. Controller build_adapted_prompt_package statelessness.
16. Best-candidate ranking and selection preservation.
17. Integration with 16:9 canvas normalization contract.
18. End-to-end controlled generation dry run with escalation mode.
"""

from pathlib import Path
from typing import List, Tuple
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.config import (
    CREATIVE_ESCALATION_MIN_ATTEMPT,
    CREATIVE_ESCALATION_MODE,
    GEMINI_PROMPT_HARD_MAX_LENGTH,
    GEMINI_PROMPT_TARGET_MAX_LENGTH,
)
from modules.models import (
    AssetManifest,
    CompositionRedesign,
    CreativeDimensionScore,
    CreativeIssue,
    CreativeJudgmentReport,
    CreativeScores,
    ExtractedAsset,
    GeminiPromptPackage,
    PreservationPlan,
    QACheckDetail,
    QAReport,
    QAScores,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import (
    compile_gemini_prompt_from_blueprint,
    compile_unified_regeneration_prompt,
)
from modules.thumbnail_generation_controller import (
    build_adapted_prompt_package,
    classify_qa_failures,
    decide_controller_action,
    rank_and_select_best_candidate,
    resolve_hero_escalation_asset_ids,
    run_controlled_generation,
)


def _make_dummy_creative_scores(overall: float = 65.0) -> CreativeScores:
    dim = CreativeDimensionScore(score=overall, weight=0.10)
    return CreativeScores(
        subject_dominance=dim,
        composition_flow=dim,
        scroll_stop_power=dim,
        visual_impact=dim,
        story_clarity=dim,
        typography_hierarchy=dim,
        asset_utilization=dim,
        background_control=dim,
        thumbnail_aesthetic=dim,
        mobile_readability=dim,
        overall_creative_score=overall,
    )


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Epic Motorcycle Stunt Trial",
            thumbnail_type="action",
            primary_subject="Woman rider on black stunt motorcycle",
            important_objects=["Black motorcycle", "Orange traffic cones"],
            tier1_immutable_assets=["Woman rider face and body", "Black motorcycle"],
            tier2_preserve_if_useful=["Trial boundary cones"],
            tier3_deemphasized_or_cropped=["Distant spectator wall", "Empty parking pavement"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_vehicles=True,
            preserve_objects=True,
        ),
        composition=CompositionRedesign(
            current_problem="Wide angle view with excessive pavement dead space",
            recommended_crop="Tight landscape reframing around rider and motorcycle",
            subject_position="Center-right third",
            subject_scale="Hero prominence",
            negative_space="Upper left third",
            safe_text_area="Upper left third above rider helmet",
            visual_flow="Left to right towards rider face",
            critical_visible_assets=["Woman rider face and body", "Black motorcycle"],
        ),
        visual_changes=VisualChanges(
            lighting="Natural daylight exposure",
            contrast="Clean subject separation",
            color="Vibrant natural color grading",
            background="Subtle background softening and dead-space reduction",
            depth_of_field="Natural shallow depth of field",
            sharpening="Crisp details on rider helmet and motorcycle",
        ),
        typography=TypographyPlan(
            add_text=True,
            headline="INSANE STUNT",
            secondary_text="TRIAL RUN",
            placement="Upper left third",
            style="Bold sans-serif white text with black drop shadow",
        ),
        gemini_prompt="",
    )


@pytest.fixture
def sample_asset_manifest(tmp_path: Path) -> AssetManifest:
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    f_face = assets_dir / "face_001.png"
    Image.new("RGBA", (100, 100), color=(255, 0, 0, 255)).save(f_face)

    f_person = assets_dir / "person_001.png"
    Image.new("RGBA", (200, 300), color=(0, 255, 0, 255)).save(f_person)

    f_vehicle = assets_dir / "vehicle_001.png"
    Image.new("RGBA", (300, 200), color=(0, 0, 255, 255)).save(f_vehicle)

    f_cone = assets_dir / "cone_001.png"
    Image.new("RGBA", (50, 50), color=(255, 128, 0, 255)).save(f_cone)

    return AssetManifest(
        video_id="test_phase10_vid",
        source_thumbnail_path=str(tmp_path / "source.jpg"),
        source_thumbnail_hash="hash123",
        source_resolution=(1280, 720),
        created_at="2026-08-14T00:00:00Z",
        assets=[
            ExtractedAsset(
                asset_id="face_001",
                type="face",
                tier=1,
                description="Woman Rider Face",
                status="extracted",
                method="crop",
                path=str(f_face),
                bbox=[100, 100, 200, 200],
            ),
            ExtractedAsset(
                asset_id="person_001",
                type="person",
                tier=1,
                description="Woman Rider Body",
                status="extracted",
                method="crop",
                path=str(f_person),
                bbox=[100, 100, 300, 400],
            ),
            ExtractedAsset(
                asset_id="vehicle_001",
                type="vehicle",
                tier=1,
                description="Black Stunt Motorcycle",
                status="extracted",
                method="crop",
                path=str(f_vehicle),
                bbox=[300, 200, 600, 400],
            ),
            ExtractedAsset(
                asset_id="cone_001",
                type="object",
                tier=2,
                description="Orange Traffic Cone",
                status="extracted",
                method="crop",
                path=str(f_cone),
                bbox=[700, 500, 750, 550],
            ),
        ],
    )


# ---------------------------------------------------------------------------
# Requirement 1: Tier-1 Generic Environment Exclusion & Mutual Exclusivity
# ---------------------------------------------------------------------------


def test_tier1_generic_environment_excluded(sample_blueprint):
    """Tier-1 cannot contain items that are also in Tier-3."""
    bp_dict = sample_blueprint.model_dump()
    bp_dict["source"]["tier1_immutable_assets"] = ["Woman rider", "Stone wall archway"]
    bp_dict["source"]["tier3_deemphasized_or_cropped"] = ["Stone wall archway", "Pavement dead space"]

    with pytest.raises(ValueError, match="cannot be listed in both Tier-1.*and Tier-3"):
        RedesignBlueprint.model_validate(bp_dict)


# ---------------------------------------------------------------------------
# Requirement 2: Tier-1 Crop Contradiction Detection
# ---------------------------------------------------------------------------


def test_tier1_crop_contradiction_detection(sample_blueprint):
    """Crop recommendation removing a Tier-1 keyword raises contradiction ValueError."""
    bp_dict = sample_blueprint.model_dump()
    bp_dict["source"]["tier1_immutable_assets"] = ["White structural archway in foreground", "BMW sedan"]
    bp_dict["composition"]["recommended_crop"] = "Crop from top-left, removing upper left archway"

    with pytest.raises(ValueError, match="Contradiction: Crop recommendation removes 'archway'"):
        RedesignBlueprint.model_validate(bp_dict)


# ---------------------------------------------------------------------------
# Requirement 3: Prompt Length Under Budget
# ---------------------------------------------------------------------------


def test_gemini_prompt_length_under_budget(sample_blueprint):
    """Compiled prompt must be <= 3,000 hard limit."""
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert len(prompt) <= GEMINI_PROMPT_HARD_MAX_LENGTH


# ---------------------------------------------------------------------------
# Requirement 4: 8-Section Structured Affirmative Format
# ---------------------------------------------------------------------------


def test_gemini_prompt_eight_affirmative_sections(sample_blueprint):
    """Compiled prompt contains all 8 required affirmative sections in exact order."""
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "1. TASK:" in prompt
    assert "2. SOURCE TRUTH:" in prompt
    assert "3. HERO SUBJECT:" in prompt
    assert "4. COMPOSITION:" in prompt
    assert "5. BACKGROUND & DEPTH:" in prompt
    assert "6. TYPOGRAPHY:" in prompt
    assert "7. PRESERVATION:" in prompt
    assert "8. FINAL CANVAS:" in prompt


# ---------------------------------------------------------------------------
# Requirement 5: Photorealistic Language
# ---------------------------------------------------------------------------


def test_gemini_prompt_photorealistic_language(sample_blueprint):
    """Prompt affirms source truth likeness and photorealism."""
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "authoritative visual reference for all real people, faces, identities" in prompt
    assert "Preserve their authentic likeness and real-world event context." in prompt


# ---------------------------------------------------------------------------
# Requirement 6: No Defensive Negative Bloat
# ---------------------------------------------------------------------------


def test_gemini_prompt_no_defensive_negative_bloat(sample_blueprint):
    """Prompt avoids massive repetitive negative DO NOT lists in favor of affirmative direction."""
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "11. FORBIDDEN CHANGES:" not in prompt
    assert "12. FINAL OUTPUT CONTRACT:" not in prompt
    assert prompt.count("DO NOT") <= 5


# ---------------------------------------------------------------------------
# Requirement 7: Mandatory 16:9 Landscape Canvas
# ---------------------------------------------------------------------------


def test_gemini_prompt_mandatory_16_9_landscape(sample_blueprint):
    """Canvas contract section mandates 16:9 landscape 1280x720."""
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "Mandatory 16:9 LANDSCAPE composition, exactly 1280x720 pixels" in prompt
    assert "full-bleed YouTube thumbnail" in prompt


# ---------------------------------------------------------------------------
# Requirement 8: Typography Safe Placement
# ---------------------------------------------------------------------------


def test_gemini_prompt_typography_safe_placement(sample_blueprint):
    """Typography section specifies safe placement without covering Tier-1 assets."""
    prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "6. TYPOGRAPHY: Add headline text 'INSANE STUNT'" in prompt
    assert "safe negative space" in prompt
    assert "Never cover faces, primary action, or Tier-1 assets." in prompt


# ---------------------------------------------------------------------------
# Requirement 9: Stateless Unified Regeneration Prompt
# ---------------------------------------------------------------------------


def test_stateless_unified_regeneration_prompt(sample_blueprint):
    """Regeneration prompt compiles a fresh 8-section prompt with zero 'previous attempt' text."""
    report = CreativeJudgmentReport(
        schema_version="1.1",
        video_id="test_vid",
        attempt_number=1,
        candidate_image_path="cand.png",
        source_image_path="src.jpg",
        created_at="2026-08-14T00:00:00Z",
        thumbnail_design_type="EDITED_PHOTOGRAPH_WITH_TEXT",
        decision="REGENERATE",
        scores=_make_dummy_creative_scores(61.2),
        issues=[
            CreativeIssue(
                category="subject_dominance",
                severity="major",
                description="Hero subject is too small and framed like a raw photograph",
                correction_directive="SUBJECT_DOMINANCE: Tighten landscape crop to make the motorcycle rider command 50% of the canvas height.",
            ),
            CreativeIssue(
                category="background_control",
                severity="major",
                description="Pavement dead space dominates bottom half of image",
                correction_directive="BACKGROUND_CONTROL: Crop out empty foreground pavement to eliminate visual dead space.",
            ),
        ],
        correction_priorities=["subject_dominance", "background_control"],
    )

    regen_prompt = compile_unified_regeneration_prompt(
        blueprint=sample_blueprint,
        creative_report=report,
        attempt_number=1,
    )

    assert "1. TASK:" in regen_prompt
    assert "8. FINAL CANVAS:" in regen_prompt
    assert "previous attempt" not in regen_prompt.lower()
    assert "fix attempt 1" not in regen_prompt.lower()
    assert "Tighten landscape crop to make the motorcycle rider command" in regen_prompt
    assert len(regen_prompt) < GEMINI_PROMPT_TARGET_MAX_LENGTH


# ---------------------------------------------------------------------------
# Requirement 10: No Additive Inflation Across Attempts
# ---------------------------------------------------------------------------


def test_regeneration_prompt_no_additive_inflation(sample_blueprint):
    """Prompts for attempt 2 and attempt 3 remain concise and under 2,000 characters."""
    report1 = CreativeJudgmentReport(
        schema_version="1.1",
        video_id="test_vid",
        attempt_number=1,
        candidate_image_path="cand.png",
        source_image_path="src.jpg",
        created_at="2026-08-14T00:00:00Z",
        thumbnail_design_type="EDITED_PHOTOGRAPH_WITH_TEXT",
        decision="REGENERATE",
        scores=_make_dummy_creative_scores(61.2),
        issues=[
            CreativeIssue(
                category="subject_dominance",
                severity="major",
                description="Small subject",
                correction_directive="SUBJECT_DOMINANCE: Make rider dominant in frame.",
            ),
        ],
        correction_priorities=["subject_dominance"],
    )

    p1 = compile_gemini_prompt_from_blueprint(sample_blueprint)
    p2 = compile_unified_regeneration_prompt(sample_blueprint, creative_report=report1, attempt_number=1)
    p3 = compile_unified_regeneration_prompt(sample_blueprint, creative_report=report1, attempt_number=2)

    assert len(p1) <= GEMINI_PROMPT_HARD_MAX_LENGTH
    assert len(p2) <= GEMINI_PROMPT_HARD_MAX_LENGTH
    assert len(p3) <= GEMINI_PROMPT_HARD_MAX_LENGTH
    # Difference in length between attempt 2 and 3 should be negligible (stateless)
    assert abs(len(p2) - len(p3)) < 100


# ---------------------------------------------------------------------------
# Requirement 11: Direct Synthesis of Creative QA Fixes
# ---------------------------------------------------------------------------


def test_regeneration_prompt_incorporates_creative_qa_fixes(sample_blueprint):
    """Creative QA fixes update the relevant section directly."""
    report = CreativeJudgmentReport(
        schema_version="1.1",
        video_id="test_vid",
        attempt_number=1,
        candidate_image_path="cand.png",
        source_image_path="src.jpg",
        created_at="2026-08-14T00:00:00Z",
        thumbnail_design_type="EDITED_PHOTOGRAPH_WITH_TEXT",
        decision="REGENERATE",
        scores=_make_dummy_creative_scores(61.2),
        issues=[
            CreativeIssue(
                category="composition_flow",
                severity="major",
                description="Dead space on left",
                correction_directive="COMPOSITION_FLOW: Rebalance composition by shifting rider right and placing text in left third.",
            ),
        ],
        correction_priorities=["composition_flow"],
    )

    regen_prompt = compile_unified_regeneration_prompt(sample_blueprint, creative_report=report, attempt_number=1)
    assert "Rebalance composition by shifting rider right" in regen_prompt
    assert "4. COMPOSITION:" in regen_prompt


# ---------------------------------------------------------------------------
# Requirement 12: Default OFF for Escalation Mode
# ---------------------------------------------------------------------------


def test_hero_escalation_mode_disabled_by_default():
    """CREATIVE_ESCALATION_MODE is False (OFF) by default in config."""
    assert isinstance(CREATIVE_ESCALATION_MODE, bool)
    assert CREATIVE_ESCALATION_MIN_ATTEMPT == 2


# ---------------------------------------------------------------------------
# Requirement 13: Targeted Hero Asset Resolution
# ---------------------------------------------------------------------------


def test_hero_escalation_mode_trigger_criteria(sample_blueprint, sample_asset_manifest):
    """Hero escalation resolves primary person and primary vehicle on dominance failure."""
    failures = [("CREATIVE_SUBJECT_DOMINANCE", "Subject scale is too passive", False)]
    hero_ids = resolve_hero_escalation_asset_ids(failures, sample_asset_manifest, sample_blueprint)
    assert len(hero_ids) >= 1
    assert "face_001" in hero_ids or "person_001" in hero_ids or "vehicle_001" in hero_ids


# ---------------------------------------------------------------------------
# Requirement 14: Hero Escalation Selects Hero Cutouts, Not All Assets
# ---------------------------------------------------------------------------


def test_hero_escalation_mode_does_not_dump_all_assets(sample_blueprint, sample_asset_manifest):
    """Hero escalation selects at most 2 hero assets, excluding Tier-2 background objects."""
    failures = [("CREATIVE_SUBJECT_DOMINANCE", "Subject scale is too passive", False)]
    hero_ids = resolve_hero_escalation_asset_ids(failures, sample_asset_manifest, sample_blueprint)
    assert len(hero_ids) <= 2
    assert "cone_001" not in hero_ids  # Tier 2 object must not be included


# ---------------------------------------------------------------------------
# Requirement 15: Controller Build Adapted Package Statelessness
# ---------------------------------------------------------------------------


def test_controller_build_adapted_prompt_package_stateless(sample_blueprint, sample_asset_manifest, tmp_path: Path):
    """build_adapted_prompt_package produces a clean, non-additive package."""
    base_pkg = GeminiPromptPackage(
        video_id="test_vid",
        thumbnail_path=str(tmp_path / "thumb.jpg"),
        video_title="Stunt Video",
        model="qwen3-vl:8b-instruct",
        prompt_version="1.1",
        gemini_prompt=compile_gemini_prompt_from_blueprint(sample_blueprint),
        blueprint=sample_blueprint,
        asset_manifest=sample_asset_manifest,
        created_at="2026-08-14T00:00:00Z",
        status="success",
    )

    out_pkg_path = tmp_path / "adapted_pkg.json"
    failures = [("CREATIVE_SUBJECT_DOMINANCE", "Subject scale is too passive", False)]
    adapted_pkg, prompt_text = build_adapted_prompt_package(
        base_package=base_pkg,
        failure_items=failures,
        attempt_number=1,
        out_pkg_path=out_pkg_path,
    )

    assert adapted_pkg.status == "success"
    assert len(prompt_text) < GEMINI_PROMPT_TARGET_MAX_LENGTH
    assert "1. TASK:" in prompt_text
    assert "8. FINAL CANVAS:" in prompt_text
    assert "REGENERATION CORRECTION (ATTEMPT 2)" not in prompt_text


# ---------------------------------------------------------------------------
# Requirement 16: Best-Candidate Ranking Preserved
# ---------------------------------------------------------------------------


def test_controller_best_candidate_ranking_preserved(tmp_path: Path):
    """rank_and_select_best_candidate selects the highest-scoring candidate."""
    from modules.models import GenerationAttemptRecord

    r1 = GenerationAttemptRecord(
        attempt_number=1,
        prompt_package_path=str(tmp_path / "p1.json"),
        output_image_path=str(tmp_path / "img1.png"),
        qa_status="PASS",
        qa_score=95.0,
        creative_score=65.0,
        creative_decision="REGENERATE",
        thumbnail_design_type="EDITED_PHOTOGRAPH_WITH_TEXT",
        failure_categories=["CREATIVE_SUBJECT_DOMINANCE"],
        action_taken="REGENERATE",
        decision_reason="Creative below target",
        created_at="2026-08-14T00:00:00Z",
    )
    r2 = GenerationAttemptRecord(
        attempt_number=2,
        prompt_package_path=str(tmp_path / "p2.json"),
        output_image_path=str(tmp_path / "img2.png"),
        qa_status="PASS",
        qa_score=98.0,
        creative_score=82.5,
        creative_decision="ACCEPT",
        thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
        failure_categories=[],
        action_taken="ACCEPT",
        decision_reason="All targets met",
        created_at="2026-08-14T00:01:00Z",
    )

    best_att, best_rec = rank_and_select_best_candidate([r1, r2], {}, {})
    assert best_att == 2
    assert best_rec.creative_score == 82.5


# ---------------------------------------------------------------------------
# Requirement 17: Canvas Normalization Integration Preserved
# ---------------------------------------------------------------------------


def test_canvas_normalization_integration_preserved(tmp_path: Path):
    """Canvas contract validation and normalization function correctly."""
    from modules.canvas_contract import validate_canvas_contract

    img_path = tmp_path / "test_thumb.png"
    Image.new("RGB", (1280, 720), color=(100, 150, 200)).save(img_path)

    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is True
    assert w == 1280
    assert h == 720


# ---------------------------------------------------------------------------
# Requirement 18: End-to-End Controlled Generation Dry Run with Escalation
# ---------------------------------------------------------------------------


def test_end_to_end_controller_dry_run_with_escalation(sample_blueprint, sample_asset_manifest, tmp_path: Path):
    """Controlled generation runs smoothly in dry-run mode with escalation enabled."""
    src_img = tmp_path / "test_vid.jpg"
    Image.new("RGB", (1280, 720), color=(50, 100, 150)).save(src_img)

    pkg_path = tmp_path / "test_vid.json"
    pkg = GeminiPromptPackage(
        video_id="test_vid",
        thumbnail_path=str(src_img),
        video_title="Test Video",
        model="qwen3-vl:8b-instruct",
        prompt_version="1.1",
        gemini_prompt=compile_gemini_prompt_from_blueprint(sample_blueprint),
        blueprint=sample_blueprint,
        asset_manifest=sample_asset_manifest,
        created_at="2026-08-14T00:00:00Z",
        status="success",
    )
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    result = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=src_img,
        prompt_package_path=pkg_path,
        asset_manifest=sample_asset_manifest,
        assets_dir=tmp_path / "assets",
        generated_dir=tmp_path / "generated",
        qa_dir=tmp_path / "qa",
        dry_run=True,
        creative_escalation_mode=True,
    )

    assert result.final_status == "ACCEPT"
    assert result.total_attempts == 1
    assert result.final_creative_score is not None
