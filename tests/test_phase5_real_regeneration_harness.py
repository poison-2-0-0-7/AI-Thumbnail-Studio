"""
test_phase5_real_regeneration_harness.py
========================================

Unit and isolation tests for Phase 5.1 Real Regeneration Proof harness.
Ensures quota protection, test-mode isolation, failure triggering, and candidate selection.
Mocks all browser/external calls so NO Gemini quota is ever used during pytest.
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
    ExtractedAsset,
    GeminiPromptPackage,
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
from test_phase5_real_regeneration import (
    create_attempt1_controlled_failure_package,
    run_real_regeneration_proof,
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
        gemini_prompt="Authoritative Gemini prompt with full context.",
    )


@pytest.fixture
def sample_prompt_package(sample_blueprint: RedesignBlueprint) -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id="Ey_SfwEZPR0",
        thumbnail_path="data/thumbnails/Ey_SfwEZPR0.jpg",
        video_title="Bike license trial",
        gemini_prompt="Authoritative Gemini prompt with full context.",
        blueprint=sample_blueprint,
        created_at="2026-08-14T00:00:00Z",
    )


def test_quota_safety_gate_aborts_without_confirmation(capsys):
    """Verify script aborts before any generation if --confirm-real-gemini is not provided."""
    with patch("test_phase5_real_regeneration.generate_thumbnail_via_gemini_web") as mock_gemini:
        success, res = run_real_regeneration_proof(
            video_id="Ey_SfwEZPR0",
            confirm_real_gemini=False,
            dry_run=False,
        )
        assert success is False
        assert res is None
        mock_gemini.assert_not_called()
        captured = capsys.readouterr()
        assert "WARNING:" in captured.out
        assert "THIS TEST WILL USE GEMINI WEB" in captured.out
        assert "ABORTED" in captured.out
        assert "--confirm-real-gemini" in captured.out


def test_create_attempt1_controlled_failure_package(sample_prompt_package: GeminiPromptPackage, tmp_path: Path):
    """Verify Attempt 1 package appends text-omission directive while preserving blueprint and metadata."""
    out_p = tmp_path / "attempt1_pkg.json"
    pkg1 = create_attempt1_controlled_failure_package(sample_prompt_package, out_p)

    assert out_p.exists()
    assert "[TEST HARNESS DIRECTIVE - ATTEMPT 1 ONLY]" in pkg1.gemini_prompt
    assert "DO NOT include any text overlays" in pkg1.gemini_prompt
    assert pkg1.video_id == "Ey_SfwEZPR0"
    assert pkg1.blueprint.typography.headline == "BIKE LICENSE TRIAL"


def test_dry_run_mode(sample_prompt_package: GeminiPromptPackage, tmp_path: Path, capsys):
    """Verify dry_run executes two simulated attempts without network calls."""
    pkg_dir = tmp_path / "prompt_packages"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    base_pkg_path = pkg_dir / "Ey_SfwEZPR0.json"
    base_pkg_path.write_text(sample_prompt_package.model_dump_json(), encoding="utf-8")

    thumb_dir = tmp_path / "thumbnails"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    src_thumb = thumb_dir / "Ey_SfwEZPR0.jpg"
    src_thumb.write_bytes(b"fake_thumbnail_image")

    success, res = run_real_regeneration_proof(
        video_id="Ey_SfwEZPR0",
        confirm_real_gemini=False,
        dry_run=True,
        prompt_package_dir=pkg_dir,
        thumbnails_dir=thumb_dir,
        generated_dir=tmp_path / "gen",
        qa_dir=tmp_path / "qa",
    )
    assert success is True
    assert res is not None
    assert res.total_attempts == 2
    assert res.selected_attempt == 2
    assert res.final_status == "ACCEPT"
    assert res.final_score == 92.0


def test_mocked_two_attempt_regeneration_proof(
    sample_prompt_package: GeminiPromptPackage,
    sample_blueprint: RedesignBlueprint,
    tmp_path: Path,
):
    """
    Test the complete 2-attempt regeneration flow with mocks:
    - Attempt 1: Gemini generates text-free image -> QA detects TEXT_MISSING (Score 65, REVIEW) -> Controller decides REGENERATE.
    - Controller compiles targeted prompt correction with headline.
    - Attempt 2: Gemini generates image with headline -> QA passes (Score 90, PASS) -> Controller selects Attempt 2.
    """
    pkg_dir = tmp_path / "prompt_packages"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    base_pkg_path = pkg_dir / "Ey_SfwEZPR0.json"
    base_pkg_path.write_text(sample_prompt_package.model_dump_json(), encoding="utf-8")

    thumb_dir = tmp_path / "thumbnails"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    src_thumb = thumb_dir / "Ey_SfwEZPR0.jpg"
    src_thumb.write_bytes(b"fake_thumbnail_image")

    gen_dir = tmp_path / "generated"
    qa_dir = tmp_path / "qa"

    def fake_gemini_web(output_image_path, **kwargs):
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(img).save(p)
        return True, p, "OK"

    # Attempt 1 QA: TEXT_MISSING
    qa_attempt1 = QAReport(
        schema_version="1.0", video_id="Ey_SfwEZPR0", source_thumbnail_path=str(src_thumb),
        generated_thumbnail_path=str(gen_dir / "Ey_SfwEZPR0" / "attempt_001.png"),
        created_at="2026-08-14T00:00:00Z", overall_status="REVIEW",
        scores=QAScores(overall_score=65.0, typography_score=40.0),
        checks={
            "technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid"),
            "typography_ocr": QACheckDetail(check_name="typo", status="review", score=40.0, reason="No text detected via OCR"),
        },
        tier1_assets=[
            QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=True, status="pass", reason="OK"),
        ],
    )

    # Attempt 2 QA: PASS (Headline present)
    qa_attempt2 = QAReport(
        schema_version="1.0", video_id="Ey_SfwEZPR0", source_thumbnail_path=str(src_thumb),
        generated_thumbnail_path=str(gen_dir / "Ey_SfwEZPR0" / "attempt_002.png"),
        created_at="2026-08-14T00:00:00Z", overall_status="PASS",
        scores=QAScores(overall_score=90.0, typography_score=100.0),
        checks={
            "technical_validation": QACheckDetail(check_name="tech", status="pass", score=100.0, reason="Valid"),
            "typography_ocr": QACheckDetail(check_name="typo", status="pass", score=100.0, reason="Matched BIKE LICENSE TRIAL"),
        },
        tier1_assets=[
            QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=True, status="pass", reason="OK"),
        ],
    )

    with patch("test_phase5_real_regeneration.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web) as mock_gemini, \
         patch("test_phase5_real_regeneration.run_thumbnail_qa", side_effect=[qa_attempt1, qa_attempt2]) as mock_qa:

        success, result = run_real_regeneration_proof(
            video_id="Ey_SfwEZPR0",
            confirm_real_gemini=True,
            max_attempts=2,
            prompt_package_dir=pkg_dir,
            thumbnails_dir=thumb_dir,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
        )

        assert success is True
        assert result is not None
        assert result.total_attempts == 2
        assert result.selected_attempt == 2
        assert result.final_status == "ACCEPT"
        assert result.final_score == 90.0
        assert mock_gemini.call_count == 2
        assert mock_qa.call_count == 2

        # Verify artifacts
        assert (gen_dir / "Ey_SfwEZPR0" / "attempt_001.png").exists()
        assert (gen_dir / "Ey_SfwEZPR0" / "attempt_002.png").exists()
        assert (gen_dir / "Ey_SfwEZPR0.png").exists()
        assert (qa_dir / "Ey_SfwEZPR0" / "attempt_001" / "qa_report.json").exists()
        assert (qa_dir / "Ey_SfwEZPR0" / "attempt_002" / "qa_report.json").exists()
        assert (qa_dir / "Ey_SfwEZPR0" / "controller_summary.json").exists()
