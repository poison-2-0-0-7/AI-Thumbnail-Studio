"""
test_thumbnail_generation_controller.py
=======================================

Comprehensive test suite for Phase 5 & Phase 6.2 — Intelligent QA & Creative-Driven Generation Controller.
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
    CreativeDimensionScore,
    CreativeIssue,
    CreativeJudgmentReport,
    CreativeQualityGates,
    CreativeScores,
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


@pytest.fixture
def sample_creative_report_accept() -> CreativeJudgmentReport:
    scores = CreativeScores(
        subject_dominance=CreativeDimensionScore(score=85.0, weight=0.20, positive_observations=["Hero scale"]),
        composition_flow=CreativeDimensionScore(score=85.0, weight=0.20, positive_observations=["Dynamic framing"]),
        scroll_stop_power=CreativeDimensionScore(score=82.0, weight=0.12, positive_observations=["High impact"]),
        visual_impact=CreativeDimensionScore(score=82.0, weight=0.12, positive_observations=["Great contrast"]),
        story_clarity=CreativeDimensionScore(score=88.0, weight=0.11, positive_observations=["Clear action"]),
        typography_hierarchy=CreativeDimensionScore(score=90.0, weight=0.09, positive_observations=["Bold headline"]),
        asset_utilization=CreativeDimensionScore(score=90.0, weight=0.08, positive_observations=["Tier 1 utilized"]),
        background_control=CreativeDimensionScore(score=80.0, weight=0.04, positive_observations=["Clean background"]),
        thumbnail_aesthetic=CreativeDimensionScore(score=84.0, weight=0.02, positive_observations=["Professional look"]),
        mobile_readability=CreativeDimensionScore(score=85.0, weight=0.02, positive_observations=["Readable on mobile"]),
        overall_creative_score=85.3,
    )
    quality_gates = CreativeQualityGates(
        subject_dominance_pass=True,
        composition_pass=True,
        story_clarity_pass=True,
        visual_impact_pass=True,
        thumbnail_aesthetic_pass=True,
        mobile_readability_pass=True,
        scroll_stop_pass=True,
        design_type_pass=True,
        no_critical_issues_pass=True,
        major_issues_count_pass=True,
        overall_score_pass=True,
        all_gates_passed=True,
    )
    return CreativeJudgmentReport(
        schema_version="1.1",
        video_id="test_vid_ctrl",
        attempt_number=1,
        candidate_image_path="cand.png",
        source_image_path="src.jpg",
        created_at="2026-08-14T00:00:00Z",
        decision="ACCEPT",
        thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
        scores=scores,
        quality_gates=quality_gates,
        critical_issue_count=0,
        major_issue_count=0,
        minor_issue_count=0,
        acceptance_blockers=[],
        strengths=["Great framing"],
        issues=[],
        correction_priorities=[],
        creative_correction_prompt=None,
    )


@pytest.fixture
def sample_creative_report_regenerate() -> CreativeJudgmentReport:
    scores = CreativeScores(
        subject_dominance=CreativeDimensionScore(score=65.0, weight=0.20, negative_observations=["Small subject"]),
        composition_flow=CreativeDimensionScore(score=48.0, weight=0.20, negative_observations=["Dead pavement space"]),
        scroll_stop_power=CreativeDimensionScore(score=52.0, weight=0.12, negative_observations=["Low stopping power"]),
        visual_impact=CreativeDimensionScore(score=50.0, weight=0.12, negative_observations=["Flat contrast"]),
        story_clarity=CreativeDimensionScore(score=70.0, weight=0.11),
        typography_hierarchy=CreativeDimensionScore(score=85.0, weight=0.09),
        asset_utilization=CreativeDimensionScore(score=60.0, weight=0.08),
        background_control=CreativeDimensionScore(score=40.0, weight=0.04),
        thumbnail_aesthetic=CreativeDimensionScore(score=30.0, weight=0.02),
        mobile_readability=CreativeDimensionScore(score=85.0, weight=0.02),
        overall_creative_score=58.9,
    )
    quality_gates = CreativeQualityGates(
        subject_dominance_pass=False,
        composition_pass=False,
        story_clarity_pass=False,
        visual_impact_pass=False,
        thumbnail_aesthetic_pass=False,
        mobile_readability_pass=True,
        scroll_stop_pass=False,
        design_type_pass=False,
        no_critical_issues_pass=True,
        major_issues_count_pass=False,
        overall_score_pass=False,
        all_gates_passed=False,
    )
    issues = [
        CreativeIssue(category="composition_flow", severity="major", description="Dead pavement space", correction_directive="Crop dead pavement outside course"),
        CreativeIssue(category="subject_dominance", severity="major", description="Subject only 45% frame", correction_directive="Scale rider up to 60%"),
    ]
    return CreativeJudgmentReport(
        schema_version="1.1",
        video_id="test_vid_ctrl",
        attempt_number=1,
        candidate_image_path="cand.png",
        source_image_path="src.jpg",
        created_at="2026-08-14T00:00:00Z",
        decision="REGENERATE",
        thumbnail_design_type="EDITED_PHOTOGRAPH_WITH_TEXT",
        scores=scores,
        quality_gates=quality_gates,
        critical_issue_count=0,
        major_issue_count=2,
        minor_issue_count=0,
        acceptance_blockers=["subject_dominance (65.0) < 75.0", "composition_flow (48.0) < 75.0"],
        strengths=["Readable text"],
        issues=issues,
        correction_priorities=["Crop dead pavement", "Scale rider up"],
        creative_correction_prompt="[CREATIVE ART DIRECTION CORRECTION (ATTEMPT 2)]\n1. COMPOSITION FLOW: Crop dead pavement.\n2. SUBJECT DOMINANCE: Scale rider up.",
    )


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
    source_lim = [f for f in failures if f[0] == "SOURCE_LIMITATION"][0]
    assert source_lim[2] is False


def test_classify_creative_issues_integration(
    sample_blueprint: RedesignBlueprint,
    sample_manifest: AssetManifest,
    sample_creative_report_regenerate: CreativeJudgmentReport,
):
    """Verify creative judge issues are categorized as actionable failure items."""
    qa = QAReport(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path="src.jpg",
        generated_thumbnail_path="gen.png",
        created_at="2026-08-14T00:00:00Z",
        overall_status="PASS",
        scores=QAScores(overall_score=90.0),
    )
    failures = classify_qa_failures(
        qa_report=qa,
        creative_report=sample_creative_report_regenerate,
        blueprint=sample_blueprint,
        manifest=sample_manifest,
    )
    categories = [f[0] for f in failures]
    assert "CREATIVE_EDITED_PHOTO_LOOK" in categories
    assert "CREATIVE_COMPOSITION_FLOW" in categories
    assert "CREATIVE_SUBJECT_DOMINANCE" in categories


# ---------------------------------------------------------------------------
# 2. Unified Decision Matrix Tests
# ---------------------------------------------------------------------------


def test_decide_action_tech_pass_creative_accept(sample_creative_report_accept: CreativeJudgmentReport):
    """Verify Tech PASS + Creative ACCEPT produces ACCEPT."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="PASS", scores=QAScores(overall_score=85.0),
    )
    action, reason = decide_controller_action(1, 3, qa, [], creative_report=sample_creative_report_accept)
    assert action == "ACCEPT"


def test_decide_action_tech_pass_creative_regenerate(sample_creative_report_regenerate: CreativeJudgmentReport):
    """Verify Tech PASS + Creative REGENERATE produces ACCEPT in Single-Generation Policy (Creative QA is evaluation only)."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="PASS", scores=QAScores(overall_score=90.0),
    )
    failures = [("CREATIVE_COMPOSITION_FLOW", "Dead pavement", True)]
    action, reason = decide_controller_action(1, 3, qa, failures, creative_report=sample_creative_report_regenerate)
    assert action == "ACCEPT"
    assert "Creative QA evaluated" in reason


def test_decide_action_tech_review_source_limitation_creative_accept(sample_creative_report_accept: CreativeJudgmentReport):
    """Verify Tech REVIEW (source limitation) + Creative ACCEPT produces ACCEPT_REVIEW without regenerating."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="REVIEW", scores=QAScores(overall_score=74.0),
    )
    failure_items = [
        ("SOURCE_LIMITATION", "Source face was 24x27 px", False),
        ("IDENTITY_LOW_CONFIDENCE", "Similarity 0.47", False),
    ]
    action, reason = decide_controller_action(1, 3, qa, failure_items, creative_report=sample_creative_report_accept)
    assert action == "ACCEPT_REVIEW"
    assert "Creative QA evaluated" in reason


def test_decide_action_tech_review_source_limitation_creative_regenerate(sample_creative_report_regenerate: CreativeJudgmentReport):
    """Verify Tech REVIEW + Creative REGENERATE produces ACCEPT_REVIEW in Single-Generation Policy."""
    qa = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="REVIEW", scores=QAScores(overall_score=74.0),
    )
    failure_items = [
        ("SOURCE_LIMITATION", "Source face was 24x27 px", False),
        ("CREATIVE_COMPOSITION_FLOW", "Dead pavement", True),
    ]
    action, reason = decide_controller_action(1, 3, qa, failure_items, creative_report=sample_creative_report_regenerate)
    assert action == "ACCEPT_REVIEW"
    assert "Creative QA evaluated" in reason



# ---------------------------------------------------------------------------
# 3. Prompt Correction Generation Tests
# ---------------------------------------------------------------------------


def test_build_prompt_correction_tier1_and_creative(
    sample_blueprint: RedesignBlueprint,
    sample_creative_report_regenerate: CreativeJudgmentReport,
):
    """Verify failure-specific targeted corrections combine technical and creative directives."""
    failures = [
        ("TIER1_MISSING", "Tier-1 vehicle_001 missing", True),
        ("CREATIVE_COMPOSITION_FLOW", "Dead pavement", True),
    ]
    correction = build_prompt_correction(
        failure_items=failures,
        blueprint=sample_blueprint,
        attempt_number=1,
        creative_report=sample_creative_report_regenerate,
    )
    assert "REGENERATION CORRECTION (ATTEMPT 2)" in correction
    assert "CRITICAL SOURCE PRESERVATION" in correction
    assert "CREATIVE ART DIRECTION CORRECTION" in correction
    assert "PRESERVATION MANDATE" in correction


# ---------------------------------------------------------------------------
# 4. Candidate Ranking & Selection Tests
# ---------------------------------------------------------------------------


def test_rank_creative_accept_beats_creative_regenerate(
    sample_creative_report_accept: CreativeJudgmentReport,
    sample_creative_report_regenerate: CreativeJudgmentReport,
):
    """Verify candidate with Creative ACCEPT beats candidate with Creative REGENERATE."""
    att1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="att1.png",
        qa_status="PASS", qa_score=90.0, creative_score=58.9, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="", created_at="",
    )
    att2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="", output_image_path="att2.png",
        qa_status="PASS", qa_score=88.0, creative_score=85.3, creative_decision="ACCEPT",
        action_taken="ACCEPT", decision_reason="", created_at="",
    )

    qa1 = QAReport(schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="", created_at="", overall_status="PASS", scores=QAScores(overall_score=90.0))
    qa2 = QAReport(schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="", created_at="", overall_status="PASS", scores=QAScores(overall_score=88.0))

    best_idx, best_rec = rank_and_select_best_candidate(
        attempts=[att1, att2],
        qa_reports={1: qa1, 2: qa2},
        creative_reports={1: sample_creative_report_regenerate, 2: sample_creative_report_accept},
    )
    assert best_idx == 2
    assert best_rec.output_image_path == "att2.png"


# ---------------------------------------------------------------------------
# 5. End-to-End Simulation Tests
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
    assert res.final_creative_decision == "ACCEPT"


def test_controlled_generation_synthetic_creative_two_attempts(
    dummy_prompt_pkg: Path,
    sample_manifest: AssetManifest,
    sample_creative_report_regenerate: CreativeJudgmentReport,
    tmp_path: Path,
):
    """
    Single-Generation Policy: Even when Creative Judge reports REGENERATE (Score 58.9),
    the single successfully generated and technically valid artifact is ACCEPTED without regeneration.
    """
    gen_dir = tmp_path / "gen"
    qa_dir = tmp_path / "qa"

    def fake_gemini_web(output_image_path, **kwargs):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        img[:] = (100, 100, 100)
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(img).save(p)
        return True, p, "Success"

    qa_pass = QAReport(
        schema_version="1.0", video_id="test_vid_ctrl", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="2026-08-14T00:00:00Z", overall_status="PASS", scores=QAScores(overall_score=90.0),
        checks={"technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid")},
        tier1_assets=[
            QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=True, status="pass", reason="Motorcycle verified"),
        ],
    )

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=qa_pass), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=sample_creative_report_regenerate):

        result = run_controlled_generation(
            video_id="test_vid_ctrl",
            prompt_package_path=dummy_prompt_pkg,
            asset_manifest=sample_manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
            enable_qa=True,
        )

        # In Single Generation Policy: 1 attempt only, accepted with creative score recorded
        assert result.total_attempts == 1
        assert result.selected_attempt == 1
        assert result.final_status == "ACCEPT"
        assert result.final_creative_score == 58.9
        assert result.final_creative_decision == "REGENERATE"
        assert (gen_dir / "test_vid_ctrl.png").exists()
        assert (gen_dir / "test_vid_ctrl" / "attempt_001.png").exists()
        assert (qa_dir / "test_vid_ctrl" / "attempt_001" / "creative_qa_report.json").exists()


def test_format_controller_terminal_summary():
    """Verify terminal summary formatter produces clean readable output including creative metrics."""
    rec = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="test.png",
        qa_status="PASS", qa_score=90.0, creative_score=85.3, creative_decision="ACCEPT",
        thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL", failure_categories=[],
        action_taken="ACCEPT", decision_reason="All checks passed", created_at="",
    )
    result = ControllerExecutionResult(
        schema_version="1.0", video_id="test_vid", final_status="ACCEPT",
        selected_attempt=1, total_attempts=1, final_score=90.0, final_qa_status="PASS",
        final_creative_score=85.3, final_creative_decision="ACCEPT",
        final_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL", final_image_path="test.png",
        attempts=[rec], summary_reason="All checks passed", created_at="", completed_at="",
    )
    text = format_controller_terminal_summary(result)
    assert "ACCEPT" in text
    assert "85.3" in text
    assert "PROFESSIONAL_YOUTUBE_THUMBNAIL" in text


# ---------------------------------------------------------------------------
# 6. Safety & Blocker Regression Tests (Phase 6.2.1)
# ---------------------------------------------------------------------------


def test_rank_best_candidate_fallback_when_attempt2_regresses():
    """
    TEST 1: Verify Attempt 1 remains selected if Attempt 2 regresses in creative quality.
    Scenario:
    Attempt 1: Technical PASS (score 90), Creative REGENERATE (score 78.0)
    Attempt 2: Technical PASS (score 92), Creative REGENERATE (score 61.0)
    Expected: Attempt 1 selected (never replace a better candidate with a later worse candidate).
    """
    att1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="att1.png",
        qa_status="PASS", qa_score=90.0, creative_score=78.0, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="Creative deficiencies", created_at="",
    )
    att2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="", output_image_path="att2.png",
        qa_status="PASS", qa_score=92.0, creative_score=61.0, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="Creative deficiencies", created_at="",
    )

    qa1 = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="PASS", scores=QAScores(overall_score=90.0),
    )
    qa2 = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="PASS", scores=QAScores(overall_score=92.0),
    )

    def make_creative_rep(score: float, decision: str = "REGENERATE") -> CreativeJudgmentReport:
        w = 0.10
        dim = CreativeDimensionScore(score=score, weight=w)
        scores = CreativeScores(
            subject_dominance=dim, composition_flow=dim, scroll_stop_power=dim,
            visual_impact=dim, story_clarity=dim, typography_hierarchy=dim,
            asset_utilization=dim, background_control=dim, thumbnail_aesthetic=dim,
            mobile_readability=dim, overall_creative_score=score,
        )
        gates = CreativeQualityGates(
            subject_dominance_pass=score >= 75, composition_pass=score >= 75,
            story_clarity_pass=score >= 75, visual_impact_pass=score >= 70,
            thumbnail_aesthetic_pass=score >= 75, mobile_readability_pass=score >= 70,
            scroll_stop_pass=score >= 70, design_type_pass=True,
            no_critical_issues_pass=True, major_issues_count_pass=True,
            overall_score_pass=score >= 80, all_gates_passed=(score >= 80),
        )
        return CreativeJudgmentReport(
            schema_version="1.1", video_id="v", attempt_number=1,
            candidate_image_path="c.png", source_image_path="s.jpg", created_at="",
            decision=decision, thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
            scores=scores, quality_gates=gates,
            critical_issue_count=0, major_issue_count=1 if decision == "REGENERATE" else 0,
            minor_issue_count=0, acceptance_blockers=["Score below threshold"] if decision == "REGENERATE" else [],
            strengths=[], issues=[], correction_priorities=[], creative_correction_prompt=None,
        )

    crep1 = make_creative_rep(78.0, "REGENERATE")
    crep2 = make_creative_rep(61.0, "REGENERATE")

    best_idx, best_rec = rank_and_select_best_candidate(
        attempts=[att1, att2],
        qa_reports={1: qa1, 2: qa2},
        creative_reports={1: crep1, 2: crep2},
    )
    assert best_idx == 1
    assert best_rec.output_image_path == "att1.png"
    assert best_rec.creative_score == 78.0


def test_controlled_generation_stops_at_max_attempts_on_persistent_failure(
    dummy_prompt_pkg: Path,
    sample_manifest: AssetManifest,
    tmp_path: Path,
):
    """
    Verify controller stops deterministically at max_attempts (3) when infrastructure failures persist.
    """
    gen_dir = tmp_path / "gen_max"
    qa_dir = tmp_path / "qa_max"

    mock_gemini = MagicMock(return_value=(False, None, "Download timed out"))

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", mock_gemini):
        result = run_controlled_generation(
            video_id="test_vid_ctrl",
            prompt_package_path=dummy_prompt_pkg,
            asset_manifest=sample_manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
        )

        assert mock_gemini.call_count == 3
        assert result.total_attempts == 3
        assert result.final_status == "FAIL"


def test_decide_action_tech_fail_hard_stopping():
    """
    TEST 3: Verify Technical QA = FAIL results in STOP_FAIL on final attempt and REGENERATE before.
    Also verify Technical FAIL is authoritative even if Creative QA says ACCEPT.
    """
    qa_fail = QAReport(
        schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="", overall_status="FAIL", scores=QAScores(overall_score=35.0),
        failures=["Missing Tier-1 vehicle_001"],
    )

    scores_accept = CreativeScores(
        subject_dominance=CreativeDimensionScore(score=90.0, weight=0.20),
        composition_flow=CreativeDimensionScore(score=90.0, weight=0.20),
        scroll_stop_power=CreativeDimensionScore(score=90.0, weight=0.12),
        visual_impact=CreativeDimensionScore(score=90.0, weight=0.12),
        story_clarity=CreativeDimensionScore(score=90.0, weight=0.11),
        typography_hierarchy=CreativeDimensionScore(score=90.0, weight=0.09),
        asset_utilization=CreativeDimensionScore(score=90.0, weight=0.08),
        background_control=CreativeDimensionScore(score=90.0, weight=0.04),
        thumbnail_aesthetic=CreativeDimensionScore(score=90.0, weight=0.02),
        mobile_readability=CreativeDimensionScore(score=90.0, weight=0.02),
        overall_creative_score=90.0,
    )
    gates_accept = CreativeQualityGates(
        subject_dominance_pass=True, composition_pass=True, story_clarity_pass=True,
        visual_impact_pass=True, thumbnail_aesthetic_pass=True, mobile_readability_pass=True,
        scroll_stop_pass=True, design_type_pass=True, no_critical_issues_pass=True,
        major_issues_count_pass=True, overall_score_pass=True, all_gates_passed=True,
    )
    creative_accept = CreativeJudgmentReport(
        schema_version="1.1", video_id="v", attempt_number=3,
        candidate_image_path="c.png", source_image_path="s.jpg", created_at="",
        decision="ACCEPT", thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
        scores=scores_accept, quality_gates=gates_accept,
        critical_issue_count=0, major_issue_count=0, minor_issue_count=0,
        acceptance_blockers=[], strengths=[], issues=[], correction_priorities=[],
    )

    failures = [("TIER1_MISSING", "Missing Tier-1 vehicle_001", True)]

    # Attempt 1 of 3: Technical FAIL -> must REGENERATE (never ACCEPT)
    act1, reason1 = decide_controller_action(1, 3, qa_fail, failures, creative_report=creative_accept)
    assert act1 == "REGENERATE"
    assert "Critical technical QA failure" in reason1

    # Attempt 3 of 3 (final attempt): Technical FAIL -> must STOP_FAIL (never ACCEPT or ACCEPT_REVIEW)
    act3, reason3 = decide_controller_action(3, 3, qa_fail, failures, creative_report=creative_accept)
    assert act3 == "STOP_FAIL"
    assert "persisted after maximum generation attempts" in reason3


def test_candidate_ranking_pure_creative_priority_over_tech_score():
    """
    TEST 4: Verify Candidate ranking gives pure priority to Creative Quality after Technical validity.
    Proves that 40/60 blended score is eliminated and technical score cannot subsidize poor creative quality.
    """
    def make_qa_pass(score: float) -> QAReport:
        return QAReport(
            schema_version="1.0", video_id="v", source_thumbnail_path="", generated_thumbnail_path="",
            created_at="", overall_status="PASS", scores=QAScores(overall_score=score),
            tier1_assets=[QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=True, status="pass", reason="Verified")],
        )

    def make_creative(score: float, decision: str, major_issues: int = 0) -> CreativeJudgmentReport:
        w = 0.10
        dim = CreativeDimensionScore(score=score, weight=w)
        scores = CreativeScores(
            subject_dominance=dim, composition_flow=dim, scroll_stop_power=dim,
            visual_impact=dim, story_clarity=dim, typography_hierarchy=dim,
            asset_utilization=dim, background_control=dim, thumbnail_aesthetic=dim,
            mobile_readability=dim, overall_creative_score=score,
        )
        gates = CreativeQualityGates(
            subject_dominance_pass=score >= 75, composition_pass=score >= 75,
            story_clarity_pass=score >= 75, visual_impact_pass=score >= 70,
            thumbnail_aesthetic_pass=score >= 75, mobile_readability_pass=score >= 70,
            scroll_stop_pass=score >= 70, design_type_pass=True,
            no_critical_issues_pass=True, major_issues_count_pass=(major_issues <= 1),
            overall_score_pass=score >= 80, all_gates_passed=(decision == "ACCEPT"),
        )
        return CreativeJudgmentReport(
            schema_version="1.1", video_id="v", attempt_number=1,
            candidate_image_path="c.png", source_image_path="s.jpg", created_at="",
            decision=decision, thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
            scores=scores, quality_gates=gates,
            critical_issue_count=0, major_issue_count=major_issues, minor_issue_count=0,
            acceptance_blockers=[] if decision == "ACCEPT" else ["Issues"],
            strengths=[], issues=[], correction_priorities=[],
        )

    # Scenario 1: Candidate A (Tech 100, Creative 55, REGENERATE) vs Candidate B (Tech 90, Creative 85, ACCEPT)
    cand_a1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="a1.png",
        qa_status="PASS", qa_score=100.0, creative_score=55.0, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="", created_at="",
    )
    cand_b1 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="", output_image_path="b1.png",
        qa_status="PASS", qa_score=90.0, creative_score=85.0, creative_decision="ACCEPT",
        action_taken="ACCEPT", decision_reason="", created_at="",
    )

    idx1, rec1 = rank_and_select_best_candidate(
        attempts=[cand_a1, cand_b1],
        qa_reports={1: make_qa_pass(100.0), 2: make_qa_pass(90.0)},
        creative_reports={1: make_creative(55.0, "REGENERATE", 2), 2: make_creative(85.0, "ACCEPT", 0)},
    )
    assert idx1 == 2
    assert rec1.output_image_path == "b1.png"

    # Scenario 2 (Stricter same-decision test):
    # Candidate A: Tech 100, Creative 55, REGENERATE
    # Candidate B: Tech 76, Creative 68, REGENERATE
    # (Under old 40/60 blend: A would get 73.0 and B would get 71.2 -> A would incorrectly win)
    # (Under new architecture: Pure creative score 68 > 55 -> B MUST win)
    cand_a2 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="", output_image_path="a2.png",
        qa_status="PASS", qa_score=100.0, creative_score=55.0, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="", created_at="",
    )
    cand_b2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="", output_image_path="b2.png",
        qa_status="PASS", qa_score=76.0, creative_score=68.0, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="", created_at="",
    )

    idx2, rec2 = rank_and_select_best_candidate(
        attempts=[cand_a2, cand_b2],
        qa_reports={1: make_qa_pass(100.0), 2: make_qa_pass(76.0)},
        creative_reports={1: make_creative(55.0, "REGENERATE", 2), 2: make_creative(68.0, "REGENERATE", 2)},
    )
    assert idx2 == 2
    assert rec2.output_image_path == "b2.png"
    assert rec2.creative_score == 68.0
