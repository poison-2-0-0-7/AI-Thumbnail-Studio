"""
test_thumbnail_creative_judge.py
================================

Unit and isolation test suite for Phase 6.1.1 Calibrated Creative Thumbnail Quality Judge.
All Ollama / network calls are mocked to ensure deterministic, fast, offline execution.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from modules.config import (
    CREATIVE_DIMENSION_WEIGHTS,
    CREATIVE_EDITED_PHOTO_SCORE_CAP,
    CREATIVE_GATE_THRESHOLDS,
    CREATIVE_PASS_SCORE_THRESHOLD,
    CREATIVE_REVIEW_SCORE_THRESHOLD,
)
from modules.models import (
    AssetManifest,
    CompositionRedesign,
    CreativeDimensionScore,
    CreativeIssue,
    CreativeJudgmentReport,
    CreativeScores,
    ExtractedAsset,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.thumbnail_creative_judge import (
    build_creative_judge_user_prompt,
    compile_creative_correction_prompt,
    evaluate_thumbnail_creative_quality,
    extract_creative_judgment_report,
)


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Bike license trial in Nepal",
            thumbnail_type="real_life_action",
            primary_subject="Woman riding motorcycle",
            important_objects=["Orange traffic cones"],
            tier1_immutable_assets=["Woman rider", "Black motorcycle"],
            tier2_preserve_if_useful=["Instructor"],
            tier3_deemphasized_or_cropped=["Irrelevant pedestrians", "Empty pavement"],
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
            recommended_crop="Tighten frame onto rider and motorcycle",
            subject_position="center_left",
            subject_scale="Hero subject occupying 55% frame",
            negative_space="Top right",
            visual_flow="Left to right",
            safe_text_area="Top right quadrant",
            critical_visible_assets=["Woman rider", "Black motorcycle"],
        ),
        visual_changes=VisualChanges(
            lighting="Natural contrast",
            contrast="Crisp",
            color="Vibrant",
            background="Subtle background blur",
            depth_of_field="Natural",
            sharpening="Sharp",
        ),
        typography=TypographyPlan(add_text=True, headline="BIKE LICENSE TRIAL", placement="top-right"),
        allowed_changes=["Tighten frame"],
        forbidden_changes=["No AI faces"],
        forbidden_transformations=["different motorcycle"],
        gemini_prompt="Authoritative Gemini prompt with full context.",
    )


@pytest.fixture
def valid_creative_json() -> str:
    return json.dumps({
        "schema_version": "1.1",
        "thumbnail_design_type": "PROFESSIONAL_YOUTUBE_THUMBNAIL",
        "scores": {
            "subject_dominance": {
                "score": 85.0,
                "positive_observations": ["Hero subject is large and commands 55% frame"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "composition_flow": {
                "score": 82.0,
                "positive_observations": ["Strong diagonal flow with zero dead space"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "scroll_stop_power": {
                "score": 84.0,
                "positive_observations": ["High contrast focal lock"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "visual_impact": {
                "score": 80.0,
                "positive_observations": ["High contrast between bike and asphalt"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "story_clarity": {
                "score": 90.0,
                "positive_observations": ["Instant comprehension of trial test"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "typography_hierarchy": {
                "score": 88.0,
                "positive_observations": ["Clean headline in top-right safe zone"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "asset_utilization": {
                "score": 92.0,
                "positive_observations": ["All Tier-1 assets prominently featured"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "background_control": {
                "score": 78.0,
                "positive_observations": ["Background is de-emphasized"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "thumbnail_aesthetic": {
                "score": 84.0,
                "positive_observations": ["Bespoke YouTube thumbnail feel"],
                "negative_observations": [],
                "actionable_fix": None
            },
            "mobile_readability": {
                "score": 86.0,
                "positive_observations": ["Silhouette holds up at 120px"],
                "negative_observations": [],
                "actionable_fix": None
            }
        },
        "strengths": ["Excellent hero subject scaling", "Punchy typography"],
        "issues": [],
        "correction_priorities": []
    })


def test_weights_sum_to_one():
    """Verify calibrated dimension weights sum to exactly 1.0."""
    total_weight = sum(CREATIVE_DIMENSION_WEIGHTS.values())
    assert abs(total_weight - 1.0) < 1e-6
    assert len(CREATIVE_DIMENSION_WEIGHTS) == 10
    # Core visual structure (subject + composition) must be 40% of score
    assert CREATIVE_DIMENSION_WEIGHTS["subject_dominance"] == 0.20
    assert CREATIVE_DIMENSION_WEIGHTS["composition_flow"] == 0.20


def test_valid_creative_json_extraction_all_gates_pass(valid_creative_json: str, sample_blueprint: RedesignBlueprint):
    """Test extracting a valid CreativeJudgmentReport where all gates pass -> ACCEPT."""
    is_valid, report, err = extract_creative_judgment_report(
        raw_text=valid_creative_json,
        video_id="Ey_SfwEZPR0",
        candidate_path="data/generated_thumbnails/Ey_SfwEZPR0.png",
        source_path="data/thumbnails/Ey_SfwEZPR0.jpg",
        blueprint=sample_blueprint,
    )
    assert is_valid is True
    assert report is not None
    assert err is None
    assert report.decision == "ACCEPT"
    assert report.thumbnail_design_type == "PROFESSIONAL_YOUTUBE_THUMBNAIL"
    assert report.scores.overall_creative_score >= 80.0
    assert report.quality_gates is not None
    assert report.quality_gates.all_gates_passed is True
    assert len(report.acceptance_blockers) == 0


def test_weak_composition_triggers_regenerate(sample_blueprint: RedesignBlueprint):
    """Verify weak composition (<75) fails hard gate and triggers REGENERATE even if overall score is high."""
    weak_comp_json = json.dumps({
        "thumbnail_design_type": "PROFESSIONAL_YOUTUBE_THUMBNAIL",
        "scores": {
            "subject_dominance": {"score": 85.0},
            "composition_flow": {"score": 65.0},  # Fails gate (threshold 75.0)
            "scroll_stop_power": {"score": 80.0},
            "visual_impact": {"score": 80.0},
            "story_clarity": {"score": 90.0},
            "typography_hierarchy": {"score": 95.0},
            "asset_utilization": {"score": 90.0},
            "background_control": {"score": 80.0},
            "thumbnail_aesthetic": {"score": 80.0},
            "mobile_readability": {"score": 90.0},
        },
        "issues": [
            {
                "category": "composition_flow",
                "severity": "major",
                "description": "Excessive dead pavement space",
                "correction_directive": "Crop dead space on right"
            }
        ]
    })
    is_valid, report, _ = extract_creative_judgment_report(
        raw_text=weak_comp_json,
        video_id="test_vid",
        candidate_path="cand.png",
        source_path="src.jpg",
        blueprint=sample_blueprint,
    )
    assert is_valid is True
    assert report is not None
    assert report.decision == "REGENERATE"
    assert report.quality_gates.composition_pass is False
    assert any("composition_flow" in b for b in report.acceptance_blockers)


def test_weak_subject_dominance_triggers_regenerate(sample_blueprint: RedesignBlueprint):
    """Verify weak subject dominance (<75) fails hard gate and triggers REGENERATE."""
    weak_sub_json = json.dumps({
        "thumbnail_design_type": "PROFESSIONAL_YOUTUBE_THUMBNAIL",
        "scores": {
            "subject_dominance": {"score": 68.0},  # Fails gate (threshold 75.0)
            "composition_flow": {"score": 80.0},
            "scroll_stop_power": {"score": 80.0},
            "visual_impact": {"score": 80.0},
            "story_clarity": {"score": 95.0},
            "typography_hierarchy": {"score": 98.0},
            "asset_utilization": {"score": 85.0},
            "background_control": {"score": 80.0},
            "thumbnail_aesthetic": {"score": 80.0},
            "mobile_readability": {"score": 95.0},
        },
        "issues": [
            {
                "category": "subject_dominance",
                "severity": "major",
                "description": "Subject only occupies 35% of frame",
                "correction_directive": "Scale rider up by 25%"
            }
        ]
    })
    is_valid, report, _ = extract_creative_judgment_report(
        raw_text=weak_sub_json,
        video_id="test_vid",
        candidate_path="cand.png",
        source_path="src.jpg",
        blueprint=sample_blueprint,
    )
    assert is_valid is True
    assert report is not None
    assert report.decision == "REGENERATE"
    assert report.quality_gates.subject_dominance_pass is False
    assert any("subject_dominance" in b for b in report.acceptance_blockers)


def test_weak_scroll_stop_triggers_regenerate(sample_blueprint: RedesignBlueprint):
    """Verify weak scroll stop (<70) fails hard gate and triggers REGENERATE."""
    weak_scroll_json = json.dumps({
        "thumbnail_design_type": "PROFESSIONAL_YOUTUBE_THUMBNAIL",
        "scores": {
            "subject_dominance": {"score": 80.0},
            "composition_flow": {"score": 80.0},
            "scroll_stop_power": {"score": 62.0},  # Fails gate (threshold 70.0)
            "visual_impact": {"score": 80.0},
            "story_clarity": {"score": 90.0},
            "typography_hierarchy": {"score": 90.0},
            "asset_utilization": {"score": 85.0},
            "background_control": {"score": 80.0},
            "thumbnail_aesthetic": {"score": 80.0},
            "mobile_readability": {"score": 90.0},
        },
        "issues": [
            {
                "category": "scroll_stop_power",
                "severity": "major",
                "description": "Lacks stopping power in busy mobile feed",
                "correction_directive": "Enhance visual contrast and hero scaling"
            }
        ]
    })
    is_valid, report, _ = extract_creative_judgment_report(
        raw_text=weak_scroll_json,
        video_id="test_vid",
        candidate_path="cand.png",
        source_path="src.jpg",
        blueprint=sample_blueprint,
    )
    assert is_valid is True
    assert report is not None
    assert report.decision == "REGENERATE"
    assert report.quality_gates.scroll_stop_pass is False


def test_edited_photograph_with_text_capped_at_74(sample_blueprint: RedesignBlueprint):
    """Verify EDITED_PHOTOGRAPH_WITH_TEXT classification caps overall score at 74.0 and triggers REGENERATE."""
    edited_photo_json = json.dumps({
        "thumbnail_design_type": "EDITED_PHOTOGRAPH_WITH_TEXT",
        "scores": {
            "subject_dominance": {"score": 80.0},
            "composition_flow": {"score": 80.0},
            "scroll_stop_power": {"score": 80.0},
            "visual_impact": {"score": 80.0},
            "story_clarity": {"score": 90.0},
            "typography_hierarchy": {"score": 95.0},
            "asset_utilization": {"score": 90.0},
            "background_control": {"score": 80.0},
            "thumbnail_aesthetic": {"score": 80.0},
            "mobile_readability": {"score": 90.0},
        },
        "issues": []
    })
    is_valid, report, _ = extract_creative_judgment_report(
        raw_text=edited_photo_json,
        video_id="test_vid",
        candidate_path="cand.png",
        source_path="src.jpg",
        blueprint=sample_blueprint,
    )
    assert is_valid is True
    assert report is not None
    assert report.scores.overall_creative_score <= CREATIVE_EDITED_PHOTO_SCORE_CAP
    assert report.scores.overall_creative_score == 74.0
    assert report.decision == "REGENERATE"
    assert report.quality_gates.design_type_pass is False


def test_raw_photograph_rejected(sample_blueprint: RedesignBlueprint):
    """Verify RAW_PHOTOGRAPH classification fails design gate and triggers REGENERATE."""
    raw_photo_json = json.dumps({
        "thumbnail_design_type": "RAW_PHOTOGRAPH",
        "scores": {k: {"score": 85.0} for k in CREATIVE_DIMENSION_WEIGHTS},
        "issues": []
    })
    is_valid, report, _ = extract_creative_judgment_report(
        raw_text=raw_photo_json,
        video_id="test_vid",
        candidate_path="cand.png",
        source_path="src.jpg",
        blueprint=sample_blueprint,
    )
    assert is_valid is True
    assert report is not None
    assert report.decision == "REGENERATE"
    assert report.quality_gates.design_type_pass is False


def test_multiple_major_issues_trigger_regenerate(sample_blueprint: RedesignBlueprint):
    """Verify 2 or more major issues triggers REGENERATE even if scores pass numeric thresholds."""
    multi_major_json = json.dumps({
        "thumbnail_design_type": "PROFESSIONAL_YOUTUBE_THUMBNAIL",
        "scores": {k: {"score": 82.0} for k in CREATIVE_DIMENSION_WEIGHTS},
        "issues": [
            {
                "category": "subject_dominance",
                "severity": "major",
                "description": "Subject needs tighter framing",
                "correction_directive": "Scale up subject"
            },
            {
                "category": "composition_flow",
                "severity": "major",
                "description": "Dead space on right",
                "correction_directive": "Crop dead space"
            }
        ]
    })
    is_valid, report, _ = extract_creative_judgment_report(
        raw_text=multi_major_json,
        video_id="test_vid",
        candidate_path="cand.png",
        source_path="src.jpg",
        blueprint=sample_blueprint,
    )
    assert is_valid is True
    assert report is not None
    assert report.major_issue_count == 2
    assert report.quality_gates.major_issues_count_pass is False
    assert report.decision == "REGENERATE"


def test_compile_creative_correction_prompt_priority_ordering(sample_blueprint: RedesignBlueprint):
    """Verify compile_creative_correction_prompt prioritizes composition & subject over typography."""
    issues = [
        CreativeIssue(category="typography_hierarchy", severity="major", description="Minor text adjustment", correction_directive="Adjust font size"),
        CreativeIssue(category="composition_flow", severity="major", description="Dead pavement space", correction_directive="Crop dead space on right"),
        CreativeIssue(category="subject_dominance", severity="major", description="Subject too small", correction_directive="Scale rider by 25%"),
    ]
    prompt_block = compile_creative_correction_prompt(
        issues=issues,
        blueprint=sample_blueprint,
        attempt_number=1,
    )
    assert prompt_block is not None
    # Composition flow must appear before typography
    comp_idx = prompt_block.find("COMPOSITION FLOW")
    sub_idx = prompt_block.find("SUBJECT DOMINANCE")
    typo_idx = prompt_block.find("TYPOGRAPHY HIERARCHY")
    assert comp_idx != -1 and sub_idx != -1 and typo_idx != -1
    assert comp_idx < typo_idx
    assert sub_idx < typo_idx
    assert "PRESERVATION MANDATE" in prompt_block


def test_dry_run_mode(tmp_path: Path):
    """Verify evaluate_thumbnail_creative_quality executes cleanly in dry_run mode with all gates passing."""
    from PIL import Image

    cand_path = tmp_path / "cand_1280x720.png"
    Image.new("RGB", (1280, 720), color="green").save(cand_path)

    report = evaluate_thumbnail_creative_quality(
        video_id="Ey_SfwEZPR0",
        candidate_image_path=cand_path,
        source_thumbnail_path="fake_src.jpg",
        dry_run=True,
    )
    assert report is not None
    assert report.decision == "ACCEPT"
    assert report.scores.overall_creative_score > 80.0
    assert report.quality_gates.all_gates_passed is True
    assert report.video_id == "Ey_SfwEZPR0"


def test_mocked_ollama_evaluation(tmp_path: Path, sample_blueprint: RedesignBlueprint, valid_creative_json: str):
    """Verify end-to-end evaluation flow with mocked Ollama chat call."""
    from PIL import Image

    src_file = tmp_path / "src.jpg"
    Image.new("RGB", (640, 480), color="blue").save(src_file)

    cand_file = tmp_path / "cand.png"
    Image.new("RGB", (1280, 720), color="green").save(cand_file)

    fake_ollama_response = {
        "message": {
            "content": f"```json\n{valid_creative_json}\n```"
        }
    }

    with patch("modules.thumbnail_creative_judge.check_ollama_availability", return_value=(True, "OK")), \
         patch("modules.thumbnail_creative_judge.ollama.chat", return_value=fake_ollama_response) as mock_chat:

        report = evaluate_thumbnail_creative_quality(
            video_id="Ey_SfwEZPR0",
            candidate_image_path=cand_file,
            source_thumbnail_path=src_file,
            blueprint=sample_blueprint,
            qa_dir=tmp_path / "qa",
            force_refresh=True,
        )

        assert report is not None
        assert report.decision == "ACCEPT"
        assert report.scores.subject_dominance.score == 85.0
        mock_chat.assert_called_once()

        saved_report_file = tmp_path / "qa" / "Ey_SfwEZPR0" / "creative_qa_report.json"
        assert saved_report_file.exists()
