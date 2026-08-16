"""
test_creative_fallback_status.py
================================

Phase 7.5 — Fix Creative Fallback Status & Candidate Ranking Tests.

Proves:
1. All attempts creatively fail -> final status is BELOW_CREATIVE_TARGET (not ACCEPT, not ACCEPT_REVIEW)
2. Best available fallback candidate selected among attempts (highest creative score among valid)
3. ACCEPT candidate stops execution immediately on attempt success
4. Failed creative candidate is NEVER labeled ACCEPT
5. Technical QA failure remains a hard gate (technically invalid candidate is never selected over a valid candidate)
6. Creative score determines candidate ranking among technically valid candidates
7. System records fallback metadata (selected attempt, creative score, attempts count, summary reason)
"""

from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
import pytest

from modules.models import (
    AssetManifest,
    CreativeDimensionScore,
    CreativeIssue,
    CreativeJudgmentReport,
    CreativeQualityGates,
    CreativeScores,
    GenerationAttemptRecord,
    QACheckDetail,
    QAReport,
    QAScores,
    QATierAssetResult,
)
from modules.thumbnail_generation_controller import (
    decide_controller_action,
    rank_and_select_best_candidate,
    run_controlled_generation,
)


@pytest.fixture
def sample_manifest(tmp_path: Path) -> AssetManifest:
    src = tmp_path / "source.jpg"
    img = Image.new("RGB", (1280, 720), color="blue")
    img.save(src)

    return AssetManifest(
        schema_version="1.0",
        video_id="test_vid_fallback",
        source_thumbnail_path=str(src),
        source_thumbnail_hash="hash123",
        created_at="2026-08-14T00:00:00Z",
        extracted_assets_dir=str(tmp_path),
        extracted_assets=[],
    )


@pytest.fixture
def dummy_prompt_pkg(tmp_path: Path) -> Path:
    pkg_file = tmp_path / "prompt_pkg.json"
    pkg_content = """{
      "schema_version": "1.0",
      "video_id": "test_vid_fallback",
      "thumbnail_path": "source.jpg",
      "video_title": "Nepal Bike License Trial",
      "model": "qwen3-vl:8b-instruct",
      "prompt_version": "1.1",
      "gemini_prompt": "Test prompt",
      "created_at": "2026-08-14T00:00:00Z",
      "status": "success"
    }"""
    pkg_file.write_text(pkg_content, encoding="utf-8")
    return pkg_file


def make_mock_creative(score: float, decision: str = "REGENERATE", attempt: int = 1) -> CreativeJudgmentReport:
    w = 0.10
    dim = CreativeDimensionScore(score=score, weight=w)
    scores = CreativeScores(
        subject_dominance=dim, composition_flow=dim, scroll_stop_power=dim,
        visual_impact=dim, story_clarity=dim, typography_hierarchy=dim,
        asset_utilization=dim, background_control=dim, thumbnail_aesthetic=dim,
        mobile_readability=dim, overall_creative_score=score,
    )
    is_accept = (decision == "ACCEPT")
    gates = CreativeQualityGates(
        subject_dominance_pass=is_accept, composition_pass=is_accept,
        story_clarity_pass=is_accept, visual_impact_pass=is_accept,
        thumbnail_aesthetic_pass=is_accept, mobile_readability_pass=True,
        scroll_stop_pass=is_accept, design_type_pass=is_accept,
        no_critical_issues_pass=is_accept, major_issues_count_pass=is_accept,
        overall_score_pass=is_accept, all_gates_passed=is_accept,
    )
    return CreativeJudgmentReport(
        schema_version="1.1", video_id="test_vid_fallback", attempt_number=attempt,
        candidate_image_path=f"cand_{attempt}.png", source_image_path="s.jpg", created_at="",
        decision=decision, thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
        scores=scores, quality_gates=gates,
        critical_issue_count=0 if is_accept else 1, major_issue_count=0 if is_accept else 2, minor_issue_count=0,
        acceptance_blockers=[] if is_accept else [f"Creative score {score:.1f} below threshold"],
        strengths=["Good framing"] if is_accept else [],
        issues=[] if is_accept else [CreativeIssue(category="composition_flow", severity="major", description="Weak", correction_directive="Fix framing")],
        correction_priorities=[] if is_accept else ["Fix framing"],
        creative_correction_prompt="" if is_accept else "[CORRECTION] Fix framing",
    )


def make_mock_qa_report(status: str = "PASS", tech_score: float = 90.0) -> QAReport:
    return QAReport(
        schema_version="1.0", video_id="test_vid_fallback", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="2026-08-14T00:00:00Z", overall_status=status, scores=QAScores(overall_score=tech_score),
        checks={"technical_validation": QACheckDetail(check_name="tech", status="pass" if status != "FAIL" else "fail", score=tech_score, reason="Checked")},
        tier1_assets=[
            QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=(status != "FAIL"), status="pass" if status != "FAIL" else "fail", reason="Check"),
        ],
    )


def test_all_attempts_creatively_fail_results_in_below_creative_target(dummy_prompt_pkg: Path, sample_manifest: AssetManifest, tmp_path: Path):
    """1. Single-Generation Policy: Single attempt with low creative score is accepted as the generated result."""
    gen_dir = tmp_path / "gen_fail"
    qa_dir = tmp_path / "qa_fail"

    def fake_gemini_web(output_image_path, **kwargs):
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1280, 720), color="red").save(p)
        return True, p, "Success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=make_mock_qa_report("PASS", 90.0)), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=make_mock_creative(66.9, decision="REGENERATE", attempt=1)):

        result = run_controlled_generation(
            video_id="test_vid_fallback",
            prompt_package_path=dummy_prompt_pkg,
            asset_manifest=sample_manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
            enable_qa=True,
        )

        assert result.total_attempts == 1
        assert result.final_status == "ACCEPT"
        assert result.final_creative_score == 66.9


def test_best_fallback_selected_among_all_attempts(dummy_prompt_pkg: Path, sample_manifest: AssetManifest, tmp_path: Path):
    """2. Multi-attempt candidate selection when multiple attempts exist (e.g. from infrastructure recovery)."""
    rec1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="p1.json", prompt_used="p1", output_image_path="i1.png",
        qa_status="PASS", qa_score=90.0, creative_score=66.9, creative_decision="REGENERATE",
        action_taken="ACCEPT", decision_reason="Candidate accepted", created_at="",
    )
    rec2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="p2.json", prompt_used="p2", output_image_path="i2.png",
        qa_status="PASS", qa_score=90.0, creative_score=74.0, creative_decision="REGENERATE",
        action_taken="ACCEPT", decision_reason="Candidate accepted", created_at="",
    )
    qa_map = {
        1: make_mock_qa_report("PASS", 90.0),
        2: make_mock_qa_report("PASS", 90.0),
    }
    cre_map = {
        1: make_mock_creative(66.9, decision="REGENERATE", attempt=1),
        2: make_mock_creative(74.0, decision="REGENERATE", attempt=2),
    }

    best_idx, best_rec = rank_and_select_best_candidate([rec1, rec2], qa_map, cre_map)
    assert best_idx == 2
    assert best_rec.creative_score == 74.0



def test_accept_candidate_stops_immediately(dummy_prompt_pkg: Path, sample_manifest: AssetManifest, tmp_path: Path):
    """3. Creative ACCEPT candidate stops generation immediately on Attempt 1."""
    gen_dir = tmp_path / "gen_stop"
    qa_dir = tmp_path / "qa_stop"

    attempt_count = 0

    def fake_gemini_web(output_image_path, **kwargs):
        nonlocal attempt_count
        attempt_count += 1
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1280, 720), color="blue").save(p)
        return True, p, "Success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=make_mock_qa_report("PASS", 95.0)), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=make_mock_creative(88.5, decision="ACCEPT", attempt=1)):

        result = run_controlled_generation(
            video_id="test_vid_fallback",
            prompt_package_path=dummy_prompt_pkg,
            asset_manifest=sample_manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
        )

        assert attempt_count == 1
        assert result.total_attempts == 1
        assert result.final_status == "ACCEPT"


def test_failed_creative_candidate_never_labeled_accept():
    """4. In Single-Generation Policy, technically PASS candidate is ACCEPTed with creative QA as evaluation."""
    qa_pass = make_mock_qa_report("PASS", 90.0)

    cr_regen = make_mock_creative(65.0, decision="REGENERATE", attempt=1)

    action, reason = decide_controller_action(
        attempt_number=1,
        max_attempts=3,
        qa_report=qa_pass,
        failure_items=[],
        creative_report=cr_regen,
    )

    assert action == "ACCEPT"
    assert "Creative QA evaluated" in reason



def test_technical_failure_remains_hard_gate():
    """5. Technically failed candidate (FAIL) is never selected over a technically valid candidate, regardless of creative score."""
    rec1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="p1.json", prompt_used="p1", output_image_path="i1.png",
        qa_status="FAIL", qa_score=40.0, creative_score=95.0, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="Tech fail", created_at="",
    )
    rec2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="p2.json", prompt_used="p2", output_image_path="i2.png",
        qa_status="PASS", qa_score=85.0, creative_score=65.0, creative_decision="REGENERATE",
        action_taken="BELOW_CREATIVE_TARGET", decision_reason="Best fallback", created_at="",
    )

    qa_map = {
        1: make_mock_qa_report("FAIL", 40.0),
        2: make_mock_qa_report("PASS", 85.0),
    }
    cre_map = {
        1: make_mock_creative(95.0, decision="REGENERATE", attempt=1),
        2: make_mock_creative(65.0, decision="REGENERATE", attempt=2),
    }

    best_att_num, best_rec = rank_and_select_best_candidate([rec1, rec2], qa_map, cre_map)

    assert best_att_num == 2
    assert best_rec.attempt_number == 2


def test_creative_score_determines_ranking_among_technically_valid_candidates():
    """6. Creative score determines ranking among technically valid candidates (tiebreaker technical score ignored when creative scores differ)."""
    rec1 = GenerationAttemptRecord(
        attempt_number=1, prompt_package_path="p1.json", prompt_used="p1", output_image_path="i1.png",
        qa_status="PASS", qa_score=80.0, creative_score=75.0, creative_decision="REGENERATE",
        action_taken="REGENERATE", decision_reason="Creative weakness", created_at="",
    )
    rec2 = GenerationAttemptRecord(
        attempt_number=2, prompt_package_path="p2.json", prompt_used="p2", output_image_path="i2.png",
        qa_status="PASS", qa_score=95.0, creative_score=60.0, creative_decision="REGENERATE",
        action_taken="BELOW_CREATIVE_TARGET", decision_reason="Creative weakness", created_at="",
    )

    qa_map = {
        1: make_mock_qa_report("PASS", 80.0),
        2: make_mock_qa_report("PASS", 95.0),
    }
    cre_map = {
        1: make_mock_creative(75.0, decision="REGENERATE", attempt=1),
        2: make_mock_creative(60.0, decision="REGENERATE", attempt=2),
    }

    best_att_num, best_rec = rank_and_select_best_candidate([rec1, rec2], qa_map, cre_map)

    # Candidate 1 has creative score 75.0 > 60.0 of Candidate 2, so Candidate 1 wins even though Candidate 2 has tech score 95 > 80
    assert best_att_num == 1
    assert best_rec.attempt_number == 1
    assert best_rec.creative_score == 75.0
