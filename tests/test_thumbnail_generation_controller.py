"""
test_thumbnail_generation_controller.py
=======================================

Comprehensive test suite for Phase 5 — Intelligent QA-Driven Generation Controller.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from modules.models import (
    AssetManifest,
    CompositionRedesign,
    ControllerExecutionResult,
    ExtractedAsset,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    PreservationPlan,
    QACheckDetail,
    QAReport,
    QAScores,
    QATierAssetResult,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.thumbnail_generation_controller import (
    build_adapted_prompt_package,
    build_prompt_correction,
    classify_qa_failures,
    decide_controller_action,
    format_controller_terminal_summary,
    rank_and_select_best_candidate,
    run_controlled_generation,
)


# ---------------------------------------------------------------------------
# Test Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Bike license trial in Nepal",
            thumbnail_type="real_life_action",
            primary_subject="Woman riding motorcycle",
            important_objects=["Orange traffic cones"],
            tier1_immutable_assets=["Woman rider", "Black motorcycle", "Orange traffic cones"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_vehicles=True,
            preserve_objects=True,
        ),
        composition=CompositionRedesign(
            composition_type="rule_of_thirds",
            current_problem="Wide shot",
            recommended_crop="Tighten frame",
            subject_position="center_left",
            subject_scale="Hero subject",
            negative_space="Top right",
            visual_flow="Left to right",
            safe_text_area="Top center",
            critical_visible_assets=["Woman rider", "Black motorcycle"],
        ),
        visual_changes=VisualChanges(
            lighting="Daylight",
            contrast="Crisp",
            color="Vibrant",
            background="Subtle blur",
            depth_of_field="Natural",
            sharpening="Sharp",
        ),
        typography=TypographyPlan(add_text=True, headline="BIKE LICENSE TRIAL"),
        allowed_changes=["Tighten frame"],
        forbidden_changes=["No AI faces"],
        forbidden_transformations=["different motorcycle"],
        gemini_prompt="Original Authoritative Prompt for Gemini",
    )


@pytest.fixture
def sample_manifest(tmp_path: Path) -> AssetManifest:
    assets = [
        ExtractedAsset(
            asset_id="person_001",
            type="person",
            tier=1,
            description="Woman rider",
            status="extracted",
            method="segmentation",
            dimensions=(100, 200),
        ),
        ExtractedAsset(
            asset_id="vehicle_001",
            type="vehicle",
            tier=1,
            description="Black motorcycle",
            status="extracted",
            method="crop",
            dimensions=(200, 250),
        ),
        ExtractedAsset(
            asset_id="face_001",
            type="face",
            tier=1,
            description="Rider face",
            status="extracted",
            method="face_detection_crop",
            dimensions=(24, 27),
        ),
    ]
    return AssetManifest(
        schema_version="1.0",
        video_id="test_vid_ctrl",
        source_thumbnail_path=str(tmp_path / "source.jpg"),
        source_thumbnail_hash="abcdef",
        created_at="2026-08-14T00:00:00Z",
        assets=assets,
    )


@pytest.fixture
def dummy_prompt_pkg(tmp_path: Path, sample_blueprint: RedesignBlueprint) -> Path:
    pkg = GeminiPromptPackage(
        video_id="test_vid_ctrl",
        thumbnail_path=str(tmp_path / "source.jpg"),
        video_title="Bike license trial",
        gemini_prompt="Original Gemini Prompt",
        blueprint=sample_blueprint,
        created_at="2026-08-14T00:00:00Z",
    )
    p = tmp_path / "pkg.json"
    p.write_text(pkg.model_dump_json(), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 1. Failure Classification Tests
# ---------------------------------------------------------------------------


def test_classify_pass_report(sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest):
    """Verify clean QA report yields zero failure categories."""
    qa = QAReport(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path="src.jpg",
        generated_thumbnail_path="gen.png",
        created_at="2026-08-14T00:00:00Z",
        overall_status="PASS",
        scores=QAScores(overall_score=95.0),
        checks={
            "technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid image"),
            "typography_ocr": QACheckDetail(check_name="typo", status="pass", score=100.0, reason="Matched headline"),
            "composition_layout": QACheckDetail(check_name="comp", status="pass", score=90.0, reason="Balanced layout"),
        },
        tier1_assets=[
            QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=True, status="pass", reason="Verified"),
        ],
    )

    failures = classify_qa_failures(qa, blueprint=sample_blueprint, manifest=sample_manifest)
    assert len(failures) == 0


def test_classify_low_res_source_face_limitation(sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest):
    """Verify borderline face similarity on low-res source crop is classified as SOURCE_LIMITATION (non-actionable)."""
    qa = QAReport(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path="src.jpg",
        generated_thumbnail_path="gen.png",
        created_at="2026-08-14T00:00:00Z",
        overall_status="REVIEW",
        scores=QAScores(overall_score=74.0, identity_score=68.0),
        checks={
            "technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid image"),
            "typography_ocr": QACheckDetail(check_name="typo", status="pass", score=100.0, reason="Matched headline"),
        },
        tier1_assets=[
            QATierAssetResult(
                asset_id="face_001",
                type="face",
                tier=1,
                description="Face",
                present=True,
                similarity=0.47,
                status="review",
                reason="Borderline facial similarity (0.47); source face was low-resolution (24x27 px)",
            ),
        ],
    )

    failures = classify_qa_failures(qa, blueprint=sample_blueprint, manifest=sample_manifest)
    categories = [f[0] for f in failures]
    assert "SOURCE_LIMITATION" in categories
    assert "IDENTITY_LOW_CONFIDENCE" in categories
    # Must be marked non-actionable
    source_lim = [f for f in failures if f[0] == "SOURCE_LIMITATION"][0]
    assert source_lim[2] is False


def test_classify_missing_tier1_and_missing_text(sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest):
    """Verify missing vehicle and missing headline are categorized as actionable failures."""
    qa = QAReport(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path="src.jpg",
        generated_thumbnail_path="gen.png",
        created_at="2026-08-14T00:00:00Z",
        overall_status="FAIL",
        scores=QAScores(overall_score=42.0),
        checks={
            "technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid image"),
            "typography_ocr": QACheckDetail(check_name="typo", status="review", score=45.0, reason="No text detected via OCR"),
        },
        tier1_assets=[
            QATierAssetResult(asset_id="vehicle_001", type="vehicle", tier=1, description="Motorcycle", present=False, status="fail", reason="Missing"),
        ],
    )

    failures = classify_qa_failures(qa, blueprint=sample_blueprint, manifest=sample_manifest)
    categories = {f[0]: f[2] for f in failures}
    assert categories.get("TIER1_MISSING") is True
    assert categories.get("TEXT_MISSING") is True


# ---------------------------------------------------------------------------
# 2. Decision Matrix Tests
# ---------------------------------------------------------------------------


def test_decide_action_pass():
    """Verify PASS status produces ACCEPT."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="PASS", scores=QAScores(overall_score=85.0),
    )
    action, reason = decide_controller_action(1, 3, qa, [])
    assert action == "ACCEPT"


def test_decide_action_source_limitation_accept_review():
    """Verify REVIEW solely due to SOURCE_LIMITATION produces ACCEPT_REVIEW without regenerating."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="REVIEW", scores=QAScores(overall_score=74.0),
    )
    failure_items = [
        ("SOURCE_LIMITATION", "Source face was 24x27 px", False),
        ("IDENTITY_LOW_CONFIDENCE", "Similarity 0.47", False),
    ]
    action, reason = decide_controller_action(1, 3, qa, failure_items)
    assert action == "ACCEPT_REVIEW"
    assert "source image limitation" in reason.lower()


def test_decide_action_actionable_review_triggers_regenerate():
    """Verify REVIEW with actionable missing text triggers REGENERATE when attempts remain."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="REVIEW", scores=QAScores(overall_score=68.0),
    )
    failure_items = [("TEXT_MISSING", "Headline missing", True)]
    action, reason = decide_controller_action(1, 3, qa, failure_items)
    assert action == "REGENERATE"
    assert "attempting regeneration 2/3" in reason


def test_decide_action_critical_fail_max_attempts_stops():
    """Verify FAIL on final attempt produces STOP_FAIL."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="FAIL", scores=QAScores(overall_score=40.0),
    )
    failure_items = [("TIER1_MISSING", "Motorcycle missing", True)]
    action, reason = decide_controller_action(3, 3, qa, failure_items)
    assert action == "STOP_FAIL"


# ---------------------------------------------------------------------------
# 3. Prompt Correction Generation Tests
# ---------------------------------------------------------------------------


def test_build_prompt_correction_tier1_and_text(sample_blueprint: RedesignBlueprint):
    """Verify failure-specific targeted corrections are compiled cleanly."""
    failures = [
        ("TIER1_MISSING", "Tier-1 vehicle_001 missing", True),
        ("TEXT_MISSING", "Required headline missing", True),
    ]
    correction = build_prompt_correction(failures, blueprint=sample_blueprint, attempt_number=1)
    assert "REGENERATION CORRECTION (ATTEMPT 2)" in correction
    assert "CRITICAL SOURCE PRESERVATION" in correction
    assert "BIKE LICENSE TRIAL" in correction


def test_build_adapted_prompt_package(tmp_path: Path, sample_blueprint: RedesignBlueprint):
    """Verify adapted prompt package preserves original prompt and appends corrections."""
    pkg = GeminiPromptPackage(
        video_id="test_vid",
        thumbnail_path="src.jpg",
        video_title="Title",
        gemini_prompt="Original Authoritative Prompt",
        blueprint=sample_blueprint,
        created_at="2026-08-14T00:00:00Z",
    )
    failures = [("HALLUCINATION_RISK", "Extra people", True)]
    out_pkg_p = tmp_path / "adapted_pkg.json"

    adapted, corr = build_adapted_prompt_package(pkg, failures, attempt_number=1, out_pkg_path=out_pkg_p)
    assert "Original Authoritative Prompt" in adapted.gemini_prompt
    assert "STRICT ENTITY BOUNDARIES" in adapted.gemini_prompt
    assert out_pkg_p.exists()


# ---------------------------------------------------------------------------
# 4. Candidate Ranking & Selection Tests
# ---------------------------------------------------------------------------


def test_rank_pass_beats_review():
    """Verify PASS candidate beats REVIEW candidate."""
    att1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="att1.png",
        qa_status="REVIEW", qa_score=74.0, action_taken="ACCEPT_REVIEW", decision_reason="", created_at="",
    )
    att2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="", output_image_path="att2.png",
        qa_status="PASS", qa_score=82.0, action_taken="ACCEPT", decision_reason="", created_at="",
    )

    qa1 = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="REVIEW", scores=QAScores(overall_score=74.0, asset_fidelity_score=80.0, identity_score=68.0),
    )
    qa2 = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="PASS", scores=QAScores(overall_score=82.0, asset_fidelity_score=90.0, identity_score=85.0),
    )

    best_idx, best_rec = rank_and_select_best_candidate([att1, att2], {1: qa1, 2: qa2})
    assert best_idx == 2
    assert best_rec.output_image_path == "att2.png"


def test_rank_valid_tier1_beats_higher_score_missing_tier1():
    """Verify candidate with valid Tier 1 beats invalid candidate with higher raw technical score."""
    # Attempt 1: Valid Tier-1, Score 75 (REVIEW)
    att1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="att1.png",
        qa_status="REVIEW", qa_score=74.0, action_taken="ACCEPT_REVIEW", decision_reason="", created_at="",
    )
    # Attempt 2: Missing Tier-1 vehicle, Score 85 (FAIL)
    att2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="", output_image_path="att2.png",
        qa_status="FAIL", qa_score=85.0, action_taken="REGENERATE", decision_reason="", created_at="",
    )

    qa1 = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="REVIEW", scores=QAScores(overall_score=74.0),
        tier1_assets=[QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Bike", present=True, status="pass", reason="OK")],
    )
    qa2 = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="FAIL", scores=QAScores(overall_score=85.0),
        tier1_assets=[QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Bike", present=False, status="fail", reason="Missing")],
    )

    best_idx, _ = rank_and_select_best_candidate([att1, att2], {1: qa1, 2: qa2})
    assert best_idx == 1  # Hard gate mandates Attempt 1 must win


# ---------------------------------------------------------------------------
# 5. End-to-End Controlled Generation Simulation Tests
# ---------------------------------------------------------------------------


def test_controlled_generation_dry_run(dummy_prompt_pkg: Path, sample_manifest: AssetManifest, tmp_path: Path):
    """Verify dry run mode executes without calling generation."""
    res = run_controlled_generation(
        video_id="test_vid_ctrl",
        prompt_package_path=dummy_prompt_pkg,
        asset_manifest=sample_manifest,
        generated_dir=tmp_path / "gen",
        qa_dir=tmp_path / "qa",
        dry_run=True,
    )
    assert res.final_status == "ACCEPT"
    assert res.total_attempts == 1


def test_controlled_generation_synthetic_two_attempts(
    dummy_prompt_pkg: Path, sample_manifest: AssetManifest, tmp_path: Path
):
    """
    Simulate a 2-attempt regeneration:
    Attempt 1: QA FAIL (missing motorcycle) -> triggers REGENERATE with prompt correction.
    Attempt 2: QA PASS (motorcycle present) -> triggers ACCEPT.
    """
    gen_dir = tmp_path / "gen"
    qa_dir = tmp_path / "qa"

    # Helper to generate dummy image on disk
    def fake_gemini_web(output_image_path, **kwargs):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        img[:] = (100, 100, 100)
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(img).save(p)
        return True, p, "Success"

    # Mock QA Checker for 2 attempts
    qa_attempt1 = QAReport(
        schema_version="1.0", video_id="test_vid_ctrl", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="2026-08-14T00:00:00Z", overall_status="FAIL", scores=QAScores(overall_score=45.0),
        checks={"technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid")},
        tier1_assets=[
            QATierAssetResult(asset_id="vehicle_001", type="vehicle", tier=1, description="Motorcycle", present=False, status="fail", reason="Motorcycle missing"),
        ],
    )

    qa_attempt2 = QAReport(
        schema_version="1.0", video_id="test_vid_ctrl", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="2026-08-14T00:00:00Z", overall_status="PASS", scores=QAScores(overall_score=88.0),
        checks={"technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid")},
        tier1_assets=[
            QATierAssetResult(asset_id="vehicle_001", type="vehicle", tier=1, description="Motorcycle", present=True, status="pass", reason="Motorcycle verified"),
        ],
    )

    qa_side_effects = [qa_attempt1, qa_attempt2]

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", side_effect=qa_side_effects):

        result = run_controlled_generation(
            video_id="test_vid_ctrl",
            prompt_package_path=dummy_prompt_pkg,
            asset_manifest=sample_manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
        )

        assert result.total_attempts == 2
        assert result.selected_attempt == 2
        assert result.final_status == "ACCEPT"
        assert result.final_score == 88.0
        assert (gen_dir / "test_vid_ctrl.png").exists()
        assert (gen_dir / "test_vid_ctrl" / "attempt_001.png").exists()
        assert (gen_dir / "test_vid_ctrl" / "attempt_002.png").exists()


def test_controlled_generation_source_limitation_no_regeneration(
    dummy_prompt_pkg: Path, sample_manifest: AssetManifest, tmp_path: Path
):
    """
    Verify that when the only issue is low-resolution source face (similarity 0.47),
    the controller stops at Attempt 1 and returns ACCEPT_REVIEW without calling Attempt 2.
    """
    gen_dir = tmp_path / "gen"
    qa_dir = tmp_path / "qa"

    def fake_gemini_web(output_image_path, **kwargs):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(img).save(p)
        return True, p, "Success"

    qa_report_review = QAReport(
        schema_version="1.0", video_id="test_vid_ctrl", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="2026-08-14T00:00:00Z", overall_status="REVIEW", scores=QAScores(overall_score=74.0, identity_score=68.0),
        checks={
            "technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid"),
            "typography_ocr": QACheckDetail(check_name="typo", status="pass", score=100.0, reason="Headline matched"),
        },
        tier1_assets=[
            QATierAssetResult(
                asset_id="face_001", type="face", tier=1, description="Face", present=True, similarity=0.47,
                status="review", reason="Borderline facial similarity (0.47); source face was low-resolution (24x27 px)",
            ),
        ],
    )

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web) as mock_gen, \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=qa_report_review):

        result = run_controlled_generation(
            video_id="test_vid_ctrl",
            prompt_package_path=dummy_prompt_pkg,
            asset_manifest=sample_manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
        )

        assert result.total_attempts == 1
        assert result.selected_attempt == 1
        assert result.final_status == "ACCEPT_REVIEW"
        assert mock_gen.call_count == 1


def test_decide_action_hallucination_high_regenerates():
    """Verify high hallucination risk triggers REGENERATE."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="FAIL", scores=QAScores(overall_score=50.0, hallucination_risk="high"),
    )
    failure_items = [("HALLUCINATION_RISK", "Crowd detected", True)]
    action, reason = decide_controller_action(1, 3, qa, failure_items)
    assert action == "REGENERATE"


def test_decide_action_composition_weak_regenerates():
    """Verify weak composition triggers REGENERATE."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="REVIEW", scores=QAScores(overall_score=65.0, composition_score=60.0),
    )
    failure_items = [("COMPOSITION_WEAK", "Framing off", True)]
    action, reason = decide_controller_action(1, 3, qa, failure_items)
    assert action == "REGENERATE"


def test_controller_max_attempts_exhaustion_stops(
    dummy_prompt_pkg: Path, sample_manifest: AssetManifest, tmp_path: Path
):
    """Verify controller terminates strictly at max_attempts when errors persist."""
    gen_dir = tmp_path / "gen"
    qa_dir = tmp_path / "qa"

    def fake_gemini_web(output_image_path, **kwargs):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(img).save(p)
        return True, p, "Success"

    qa_fail = QAReport(
        schema_version="1.0", video_id="test_vid_ctrl", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="2026-08-14T00:00:00Z", overall_status="FAIL", scores=QAScores(overall_score=40.0),
        checks={"technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid")},
        tier1_assets=[
            QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=False, status="fail", reason="Missing"),
        ],
    )

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web) as mock_gen, \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=qa_fail):

        result = run_controlled_generation(
            video_id="test_vid_ctrl",
            prompt_package_path=dummy_prompt_pkg,
            asset_manifest=sample_manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
        )

        assert result.total_attempts == 3
        assert result.final_status == "FAIL"
        assert mock_gen.call_count == 3


def test_format_controller_terminal_summary():
    """Verify terminal summary formatter produces clean readable output."""
    rec = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="test.png",
        qa_status="PASS", qa_score=90.0, failure_categories=[], action_taken="ACCEPT",
        decision_reason="All checks passed", created_at="",
    )
    result = ControllerExecutionResult(
        schema_version="1.0", video_id="test_vid", final_status="ACCEPT",
        selected_attempt=1, total_attempts=1, final_score=90.0, final_qa_status="PASS",
        final_image_path="test.png", attempts=[rec], summary_reason="All checks passed",
        completed_at="",
    )

    formatted = format_controller_terminal_summary(result)
    assert "THUMBNAIL GENERATION CONTROLLER" in formatted
    assert "Target Video ID  : test_vid" in formatted
    assert "Final Decision   : ACCEPT" in formatted

