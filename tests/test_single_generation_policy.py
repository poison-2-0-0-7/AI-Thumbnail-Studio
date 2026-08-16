"""
tests/test_single_generation_policy.py
======================================

Comprehensive test suite verifying the Single-Generation TAI Policy:
1. Exactly ONE successful Gemini generation per video.
2. Low Creative QA score (e.g. 40, BELOW_CREATIVE_TARGET) NEVER triggers regeneration.
3. Poor design classification (e.g. EDITED_PHOTOGRAPH_WITH_TEXT) NEVER triggers regeneration.
4. Creative QA is EVALUATION-ONLY.
5. Infrastructure failures (download timeout, missing file) can retry delivery up to attempt budget.
6. Once download succeeds and technical QA passes, loop stops immediately.
7. All technical & creative scores are recorded accurately.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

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
    StoryUnderstanding,
    TypographyPlan,
    VisualChanges,
)
from modules.thumbnail_generation_controller import (
    decide_controller_action,
    run_controlled_generation,
)


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.3",
        source=SourceAnalysis(
            video_id="test_vid_001",
            title="Test Video",
            primary_subject="Test Hero",
            tier1_immutable_assets=["hero face"],
            tier2_context_assets=["background"],
            tier3_disposable_assets=["clutter"],
        ),
        story=StoryUnderstanding(
            video_story="Test Story",
            core_topic="Test Topic",
            core_hook="Test Hook",
            viewer_curiosity="Curiosity question",
            emotional_driver="excitement",
            primary_story_subject="Test Hero",
            important_story_elements=["item1"],
            supporting_context=[],
            disposable_context=["clutter"],
            transformation_or_comparison=None,
            key_event="Event",
            factual_claims=["claim1"],
            factual_boundaries=["boundary1"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_identity=True,
            preserve_clothing=True,
            preserve_main_objects=True,
            preserve_vehicles=True,
            preserve_scene_context=True,
            preserve_original_relationships=True,
            source_immutable_rules=["Preserve authentic face"],
        ),
        composition=CompositionRedesign(
            current_problem="Lack of focus",
            recommended_crop="Tighten on hero",
            critical_visible_assets=["hero face"],
            allow_rotation=False,
            subject_position="Center",
            subject_scale="Dominant 65%",
            negative_space="Safe margin",
            safe_text_area="Top",
            visual_flow="Center",
        ),
        visual_changes=VisualChanges(
            lighting="Bright",
            contrast="High",
            color="Vibrant",
            background="Soft",
            depth_of_field="Shallow",
            sharpening="Sharp",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(
            add_text=True,
            headline="TEST HOOK",
            placement="Top",
            style="Bold",
            reason="High CTR",
        ),
        gemini_prompt="You are an expert professional YouTube thumbnail designer.",
    )


@pytest.fixture
def setup_controller_workspace(tmp_path: Path, sample_blueprint: RedesignBlueprint):
    src_thumb = tmp_path / "source.jpg"
    img = Image.new("RGB", (1280, 720), color=(100, 150, 200))
    img.save(src_thumb)

    pkg = GeminiPromptPackage(
        video_id="test_vid_001",
        thumbnail_path=str(src_thumb),
        video_title="Test Video",
        model="qwen3-vl:8b-instruct",
        prompt_version="phase24",
        gemini_prompt=sample_blueprint.gemini_prompt,
        blueprint=sample_blueprint,
        created_at="2026-08-15T00:00:00Z",
        status="success",
    )
    pkg_path = tmp_path / "prompt_pkg.json"
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid_001",
        source_thumbnail_path=str(src_thumb),
        source_thumbnail_hash="abcdef",
        created_at="2026-08-15T00:00:00Z",
        assets=[
            ExtractedAsset(
                asset_id="person_001",
                type="person",
                tier=1,
                description="hero face",
                status="extracted",
                method="crop",
                dimensions=(300, 300),
            )
        ],
    )

    return {
        "src_thumb": src_thumb,
        "pkg_path": pkg_path,
        "manifest": manifest,
        "generated_dir": tmp_path / "generated",
        "qa_dir": tmp_path / "qa",
    }


def make_tech_qa_report(status: str = "PASS", score: float = 85.0) -> QAReport:
    return QAReport(
        schema_version="1.0",
        video_id="test_vid_001",
        source_thumbnail_path="src.jpg",
        generated_thumbnail_path="gen.png",
        created_at="2026-08-15T00:00:00Z",
        overall_status=status,
        scores=QAScores(
            overall_score=score,
            structural_similarity=0.85,
            edge_correlation=0.85,
            histogram_distance=0.1,
            face_preservation_score=0.9,
            vehicle_preservation_score=None,
            ocr_text_fidelity=0.95,
            color_drift_score=0.05,
            hallucination_risk="low",
        ),
        tier1_assets=[
            QATierAssetResult(
                asset_id="person_001",
                tier=1,
                type="person",
                description="hero face",
                present=True,
                status="pass" if status != "FAIL" else "fail",
                source_fidelity_score=0.9,
                reason="Preserved cleanly",
            )
        ],

        checks={"technical": QACheckDetail(check_name="tech", status="pass", score=score, reason="Valid")},
        warnings=[],
        failures=[],
    )


def make_creative_qa_report(decision: str = "ACCEPT", score: float = 90.0, design_type: str = "PROFESSIONAL_YOUTUBE_THUMBNAIL") -> CreativeJudgmentReport:
    dim = CreativeDimensionScore(score=score, weight=0.10, rationales=["Observation"])
    return CreativeJudgmentReport(
        schema_version="1.1",
        video_id="test_vid_001",
        attempt_number=1,
        candidate_image_path="/tmp/cand.png",
        source_image_path="/tmp/src.jpg",
        created_at="2026-08-15T00:00:00Z",
        decision=decision,
        thumbnail_design_type=design_type,
        scores=CreativeScores(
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
            overall_creative_score=score,
        ),
        acceptance_blockers=["Low creative quality"] if decision == "REGENERATE" else [],
    )



def test_01_single_generation_policy_accepts_low_creative_score_without_regeneration(setup_controller_workspace):
    """
    Core Mandate: Low Creative QA score (e.g. 40, BELOW_CREATIVE_TARGET) MUST NOT trigger regeneration.
    Gemini generation call count must be exactly 1.
    """
    ws = setup_controller_workspace

    def fake_gemini_web(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        out_p.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (1280, 720), color=(200, 50, 50))
        img.save(out_p)
        return True, out_p, "Success"

    mock_gemini = MagicMock(side_effect=fake_gemini_web)
    mock_tech_qa = MagicMock(return_value=make_tech_qa_report(status="PASS", score=82.0))
    # Low creative score = 40.0, Decision = REGENERATE
    mock_creative_qa = MagicMock(return_value=make_creative_qa_report(decision="REGENERATE", score=40.0, design_type="EDITED_PHOTOGRAPH_WITH_TEXT"))

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", mock_gemini), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", mock_tech_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", mock_creative_qa):

        result: ControllerExecutionResult = run_controlled_generation(
            video_id="test_vid_001",
            source_thumbnail_path=ws["src_thumb"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["generated_dir"],
            qa_dir=ws["qa_dir"],
            max_attempts=3,  # Attempt budget is 3, but should stop after 1!
            force_refresh=True,
            enable_qa=True,
        )

        # Assertions
        assert mock_gemini.call_count == 1, "Gemini generation must be called exactly once!"
        assert result.total_attempts == 1
        assert result.selected_attempt == 1
        assert result.final_status == "ACCEPT"
        assert result.final_creative_score == 40.0
        assert result.final_creative_decision == "REGENERATE"
        assert Path(result.final_image_path).exists()


def test_02_single_generation_policy_accepts_poor_design_classification_without_regeneration(setup_controller_workspace):
    """
    Poor design classification (EDITED_PHOTOGRAPH_WITH_TEXT) must NOT trigger a second Gemini call.
    """
    ws = setup_controller_workspace

    def fake_gemini_web(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        out_p.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (1280, 720), color=(50, 200, 50))
        img.save(out_p)
        return True, out_p, "Success"

    mock_gemini = MagicMock(side_effect=fake_gemini_web)
    mock_tech_qa = MagicMock(return_value=make_tech_qa_report(status="PASS", score=80.0))
    mock_creative_qa = MagicMock(return_value=make_creative_qa_report(decision="REGENERATE", score=55.0, design_type="EDITED_PHOTOGRAPH_WITH_TEXT"))

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", mock_gemini), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", mock_tech_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", mock_creative_qa):

        result = run_controlled_generation(
            video_id="test_vid_001",
            source_thumbnail_path=ws["src_thumb"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["generated_dir"],
            qa_dir=ws["qa_dir"],
            max_attempts=3,
            force_refresh=True,
            enable_qa=True,
        )

        assert mock_gemini.call_count == 1
        assert result.final_status == "ACCEPT"


def test_03_single_generation_policy_accepts_high_creative_score(setup_controller_workspace):
    """
    High creative score generates exactly 1 attempt and accepts cleanly.
    """
    ws = setup_controller_workspace

    def fake_gemini_web(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        out_p.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (1280, 720), color=(50, 50, 200))
        img.save(out_p)
        return True, out_p, "Success"

    mock_gemini = MagicMock(side_effect=fake_gemini_web)
    mock_tech_qa = MagicMock(return_value=make_tech_qa_report(status="PASS", score=95.0))
    mock_creative_qa = MagicMock(return_value=make_creative_qa_report(decision="ACCEPT", score=94.0))

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", mock_gemini), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", mock_tech_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", mock_creative_qa):

        result = run_controlled_generation(
            video_id="test_vid_001",
            source_thumbnail_path=ws["src_thumb"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["generated_dir"],
            qa_dir=ws["qa_dir"],
            max_attempts=2,
            force_refresh=True,
            enable_qa=True,
        )

        assert mock_gemini.call_count == 1
        assert result.final_status == "ACCEPT"
        assert result.final_creative_score == 94.0


def test_04_infrastructure_failure_retries_delivery_until_success(setup_controller_workspace):
    """
    Infrastructure delivery failures (e.g. download failure on attempt 1) may retry infrastructure,
    and once download succeeds on attempt 2, the loop stops immediately.
    """
    ws = setup_controller_workspace
    call_tracker = {"count": 0}

    def fake_gemini_web_retry(*args, **kwargs):
        call_tracker["count"] += 1
        out_p = Path(kwargs["output_image_path"])
        if call_tracker["count"] == 1:
            # Attempt 1 fails infrastructure / download timeout
            return False, None, "Download timed out after 240s"
        else:
            # Attempt 2 succeeds
            out_p.parent.mkdir(parents=True, exist_ok=True)
            img = Image.new("RGB", (1280, 720), color=(150, 150, 150))
            img.save(out_p)
            return True, out_p, "Success on retry"

    mock_gemini = MagicMock(side_effect=fake_gemini_web_retry)
    mock_tech_qa = MagicMock(return_value=make_tech_qa_report(status="PASS", score=88.0))
    mock_creative_qa = MagicMock(return_value=make_creative_qa_report(decision="ACCEPT", score=85.0))

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", mock_gemini), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", mock_tech_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", mock_creative_qa):

        result = run_controlled_generation(
            video_id="test_vid_001",
            source_thumbnail_path=ws["src_thumb"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["generated_dir"],
            qa_dir=ws["qa_dir"],
            max_attempts=3,
            force_refresh=True,
        )

        assert mock_gemini.call_count == 2
        assert result.total_attempts == 2
        assert result.selected_attempt == 2
        assert result.final_status == "ACCEPT"


def test_05_infrastructure_failure_persisting_stops_with_fail(setup_controller_workspace):
    """
    Persistent infrastructure failure across all attempts yields FAIL.
    """
    ws = setup_controller_workspace
    mock_gemini = MagicMock(return_value=(False, None, "Gemini navigation error"))

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", mock_gemini):
        result = run_controlled_generation(
            video_id="test_vid_001",
            source_thumbnail_path=ws["src_thumb"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["generated_dir"],
            qa_dir=ws["qa_dir"],
            max_attempts=2,
            force_refresh=True,
        )

        assert mock_gemini.call_count == 2
        assert result.final_status == "FAIL"


def test_06_decide_controller_action_is_pure_evaluation_for_creative_qa():
    """
    Unit test on decide_controller_action:
    Creative QA decision 'REGENERATE' or low score NEVER returns 'REGENERATE' when Tech QA is PASS/REVIEW.
    """
    tech_pass = make_tech_qa_report(status="PASS", score=90.0)
    tech_review = make_tech_qa_report(status="REVIEW", score=74.0)
    creative_regen = make_creative_qa_report(decision="REGENERATE", score=40.0)

    # 1. Tech PASS + Creative REGENERATE -> ACCEPT
    act, reason = decide_controller_action(
        attempt_number=1,
        max_attempts=3,
        qa_report=tech_pass,
        failure_items=[("CREATIVE_SCORE_LOW", "Score 40", True)],
        creative_report=creative_regen,
    )
    assert act == "ACCEPT"

    # 2. Tech REVIEW + Creative REGENERATE -> ACCEPT_REVIEW
    act2, reason2 = decide_controller_action(
        attempt_number=1,
        max_attempts=3,
        qa_report=tech_review,
        failure_items=[("CREATIVE_SCORE_LOW", "Score 40", True)],
        creative_report=creative_regen,
    )
    assert act2 == "ACCEPT_REVIEW"
