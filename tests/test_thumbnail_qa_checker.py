"""
test_thumbnail_qa_checker.py
============================

Unit and regression test suite for Phase 4 — Post-Generation Thumbnail Quality & Fidelity QA.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest
from PIL import Image

from modules.models import (
    AssetManifest,
    CompositionRedesign,
    ExtractedAsset,
    GeminiPromptPackage,
    PreservationPlan,
    QAReport,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.thumbnail_qa_checker import (
    evaluate_composition_and_layout,
    evaluate_hallucination_risk,
    evaluate_tier1_and_tier2_assets,
    evaluate_typography_and_ocr,
    format_human_readable_report,
    run_thumbnail_qa,
    validate_generated_image_technical,
)
from test_thumbnail_qa import main as cli_main


# ---------------------------------------------------------------------------
# Test Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def valid_candidate_image(tmp_path: Path) -> Path:
    """Create a 1280x720 valid PNG image with non-blank content."""
    p = tmp_path / "valid_gen.png"
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    img[:] = (120, 120, 120)
    cv2.rectangle(img, (200, 200), (600, 600), (0, 0, 255), -1)
    cv2.rectangle(img, (700, 100), (1100, 400), (0, 255, 0), -1)
    cv2.imwrite(str(p), img)
    return p


@pytest.fixture
def sample_manifest(tmp_path: Path) -> AssetManifest:
    """Create a sample manifest with Tier 1 and Tier 2 assets."""
    assets = [
        ExtractedAsset(
            asset_id="person_001",
            type="person",
            tier=1,
            description="Hero rider",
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
            asset_id="object_001",
            type="object",
            tier=1,
            description="Orange traffic cones",
            status="extracted",
            method="orange_color_region_crop",
            dimensions=(300, 200),
        ),
        ExtractedAsset(
            asset_id="face_001",
            type="face",
            tier=1,
            description="Hero face",
            status="extracted",
            method="face_detection_crop",
            dimensions=(30, 30),
        ),
        ExtractedAsset(
            asset_id="person_002",
            type="person",
            tier=2,
            description="Distant spectator",
            status="extracted",
            method="segmentation",
            dimensions=(30, 60),
        ),
        ExtractedAsset(
            asset_id="clutter_001",
            type="other",
            tier=3,
            description="Empty foreground asphalt",
            status="extracted",
            method="crop",
            dimensions=(100, 100),
        ),
    ]
    return AssetManifest(
        schema_version="1.0",
        video_id="test_vid_qa",
        source_thumbnail_path=str(tmp_path / "source.jpg"),
        source_thumbnail_hash="abcdef",
        created_at="2026-08-14T00:00:00Z",
        assets=assets,
    )


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    """Create a sample typed RedesignBlueprint."""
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
            current_problem="Original frame too wide",
            recommended_crop="Tighten frame",
            subject_position="center_left",
            subject_scale="Hero subject occupying 40% of frame",
            negative_space="Top right",
            visual_flow="Left to right",
            safe_text_area="Top center",
            critical_visible_assets=["Woman rider", "Black motorcycle"],
        ),
        visual_changes=VisualChanges(
            lighting="Natural daylight balance.",
            contrast="Clean contrast.",
            color="Natural vibrant cones.",
            background="Subtle background blur.",
            depth_of_field="Natural lens separation.",
            sharpening="Crisp handlebar focus.",
        ),
        typography=TypographyPlan(add_text=True, headline="BIKE LICENSE TRIAL"),
        allowed_changes=["Tighten frame"],
        forbidden_changes=["No AI faces"],
        forbidden_transformations=["different motorcycle"],
        gemini_prompt="Gemini prompt",
    )


# ---------------------------------------------------------------------------
# 1. Technical Output Validation Tests
# ---------------------------------------------------------------------------


def test_validate_generated_image_technical_success(valid_candidate_image: Path):
    """Verify technical validation passes for a valid 16:9 image."""
    is_valid, score, reason, details = validate_generated_image_technical(valid_candidate_image)
    assert is_valid is True
    assert score == 100.0
    assert details["width"] == 1280
    assert details["height"] == 720
    assert details["aspect_ratio"] == 1.7778


def test_validate_generated_image_missing(tmp_path: Path):
    """Verify validation fails cleanly for a missing file."""
    is_valid, score, reason, _ = validate_generated_image_technical(tmp_path / "nonexistent.png")
    assert is_valid is False
    assert score == 0.0
    assert "does not exist" in reason


def test_validate_generated_image_blank_rejection(tmp_path: Path):
    """Verify solid color blank images are rejected."""
    blank_p = tmp_path / "blank.png"
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    cv2.imwrite(str(blank_p), img)

    is_valid, score, reason, _ = validate_generated_image_technical(blank_p, min_size_bytes=100)
    assert is_valid is False
    assert "blank" in reason.lower()


def test_validate_generated_image_aspect_ratio_tolerance(tmp_path: Path):
    """Verify non-16:9 aspect ratio (e.g. 1:1 square) fails canvas contract validation."""
    img_p = tmp_path / "non_standard_ratio.png"
    img = np.ones((720, 720, 3), dtype=np.uint8) * 100  # 1:1 square ratio
    img[100:300, 100:300] = (200, 50, 50)
    cv2.imwrite(str(img_p), img)

    is_valid, score, reason, details = validate_generated_image_technical(img_p, min_size_bytes=100)
    assert is_valid is False
    assert score == 0.0
    assert details["aspect_ratio"] == 1.0
    assert "Canvas contract violation" in reason


# ---------------------------------------------------------------------------
# 2. Asset Presence & Fidelity Tests
# ---------------------------------------------------------------------------


def test_evaluate_tier1_assets_all_present(sample_manifest: AssetManifest):
    """Verify Tier 1 assets pass when candidate detections contain matching classes."""
    candidate_data = {
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [100, 100, 300, 500]},
            {"name": "motorcycle", "conf": 0.85, "bbox": [80, 200, 400, 600]},
        ],
        "faces": [{"conf": 0.88, "bbox": [150, 120, 250, 220], "embedding": np.ones(512)}],
        "cones": [{"name": "cone", "conf": 0.80, "bbox": [500, 400, 600, 550]}],
        "yellow_markings": [],
    }

    t1_results, t2_results, t1_score, id_score = evaluate_tier1_and_tier2_assets(
        manifest=sample_manifest,
        candidate_data=candidate_data,
    )

    assert len(t1_results) == 4
    for r in t1_results:
        assert r.status == "pass"
    assert t1_score >= 80.0


def test_evaluate_tier1_assets_missing_vehicle_fails(sample_manifest: AssetManifest):
    """Verify missing critical vehicle flags Tier 1 failure."""
    candidate_data = {
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [100, 100, 300, 500]},
        ],
        "faces": [],
        "cones": [{"name": "cone", "conf": 0.80, "bbox": [500, 400, 600, 550]}],
        "yellow_markings": [],
    }

    t1_results, _, t1_score, _ = evaluate_tier1_and_tier2_assets(
        manifest=sample_manifest,
        candidate_data=candidate_data,
    )

    veh_res = [r for r in t1_results if r.type == "vehicle"][0]
    assert veh_res.status == "fail"
    assert veh_res.present is False
    assert t1_score < 100.0


def test_evaluate_tier2_and_tier3_missing_not_penalized(sample_manifest: AssetManifest):
    """Verify missing Tier 2 or Tier 3 assets does not penalize Tier 1 fidelity score."""
    candidate_data = {
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [100, 100, 300, 500]},
            {"name": "motorcycle", "conf": 0.85, "bbox": [80, 200, 400, 600]},
        ],
        "faces": [{"conf": 0.88, "bbox": [150, 120, 250, 220], "embedding": np.ones(512)}],
        "cones": [{"name": "cone", "conf": 0.80, "bbox": [500, 400, 600, 550]}],
        "yellow_markings": [],
    }

    t1_results, t2_results, t1_score, _ = evaluate_tier1_and_tier2_assets(
        manifest=sample_manifest,
        candidate_data=candidate_data,
    )

    assert t1_score >= 80.0
    assert not any(r.asset_id == "clutter_001" for r in t1_results + t2_results)


# ---------------------------------------------------------------------------
# 3. Typography & OCR Tests
# ---------------------------------------------------------------------------


def test_evaluate_typography_and_ocr_matching_text(sample_blueprint: RedesignBlueprint):
    """Verify exact or fuzzy matching OCR text passes with 100 score."""
    ocr_results = [
        {"text": "BIKE LICENSE TRIAL", "confidence": 0.95, "bbox": [800, 200, 1200, 300]}
    ]

    chk, score = evaluate_typography_and_ocr(sample_blueprint, ocr_results)
    assert chk.status == "pass"
    assert score == 100.0
    assert "BIKE LICENSE TRIAL" in chk.details["detected_text"]


def test_evaluate_typography_and_ocr_forbidden_text_warning(sample_blueprint: RedesignBlueprint):
    """Verify forbidden hallucinated words (e.g. FAILED) trigger review status."""
    ocr_results = [
        {"text": "BIKE LICENSE TRIAL FAILED", "confidence": 0.80, "bbox": [800, 200, 1200, 300]}
    ]

    chk, score = evaluate_typography_and_ocr(sample_blueprint, ocr_results)
    assert chk.status == "review"
    assert "failed" in chk.details["forbidden_words"]
    assert score <= 50.0


def test_evaluate_typography_and_ocr_missing_required_text(sample_blueprint: RedesignBlueprint):
    """Verify missing required text triggers review status."""
    chk, score = evaluate_typography_and_ocr(sample_blueprint, ocr_results=[])
    assert chk.status == "review"
    assert score < 50.0


# ---------------------------------------------------------------------------
# 4. Composition & Hallucination Tests
# ---------------------------------------------------------------------------


def test_evaluate_composition_balanced_layout(sample_blueprint: RedesignBlueprint):
    """Verify balanced subject coverage yields high composition score."""
    candidate_data = {
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [200, 150, 600, 600]},
        ]
    }
    tech_details = {"width": 1280, "height": 720, "aspect_ratio": 1.7778}

    chk, score = evaluate_composition_and_layout(sample_blueprint, candidate_data, tech_details)
    assert chk.status == "pass"
    assert score >= 90.0


def test_evaluate_hallucination_risk_crowd(sample_manifest: AssetManifest):
    """Verify unexpected crowd triggers high hallucination risk."""
    candidate_data = {
        "yolo": [{"name": "person", "conf": 0.8, "bbox": [i * 100, 100, i * 100 + 80, 400]} for i in range(8)]
    }

    risk, reason = evaluate_hallucination_risk(sample_manifest, candidate_data)
    assert risk == "high"
    assert "crowd hallucination" in reason.lower()


# ---------------------------------------------------------------------------
# 5. End-to-End QA Pipeline & Decision Matrix Tests
# ---------------------------------------------------------------------------


def test_run_thumbnail_qa_pass_threshold(
    valid_candidate_image: Path, sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest, tmp_path: Path
):
    """Verify end-to-end QA produces PASS report when all checks succeed."""
    pkg = GeminiPromptPackage(
        video_id="test_vid_qa",
        thumbnail_path=str(valid_candidate_image),
        video_title="Bike license trial",
        gemini_prompt="Authoritative prompt",
        created_at="2026-08-14T00:00:00Z",
        blueprint=sample_blueprint,
    )
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(pkg.model_dump_json(), encoding="utf-8")

    man_file = tmp_path / "manifest.json"
    man_file.write_text(sample_manifest.model_dump_json(), encoding="utf-8")

    mock_dets = {
        "img_bgr": np.zeros((720, 1280, 3), dtype=np.uint8),
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [200, 150, 500, 600]},
            {"name": "motorcycle", "conf": 0.85, "bbox": [150, 250, 650, 700]},
        ],
        "faces": [{"conf": 0.88, "bbox": [250, 170, 350, 270], "embedding": np.ones(512)}],
        "cones": [{"name": "cone", "conf": 0.80, "bbox": [700, 400, 800, 550]}],
        "yellow_markings": [{"name": "yellow_marking", "conf": 0.85, "bbox": [500, 300, 900, 450]}],
        "ocr": [{"text": "BIKE LICENSE TRIAL", "confidence": 0.90, "bbox": [700, 100, 1100, 200]}],
    }

    with patch("modules.thumbnail_qa_checker.extract_candidate_detections", return_value=mock_dets):
        report = run_thumbnail_qa(
            video_id="test_vid_qa",
            generated_thumbnail_path=valid_candidate_image,
            source_thumbnail_path=valid_candidate_image,
            prompt_package_path=pkg_file,
            manifest_path=man_file,
            qa_dir=tmp_path / "qa",
            generate_visualization=True,
        )

        assert report.video_id == "test_vid_qa"
        assert report.overall_status == "PASS"
        assert report.scores.overall_score >= 75.0
        assert (tmp_path / "qa" / "test_vid_qa" / "qa_report.json").exists()


def test_format_human_readable_report(
    valid_candidate_image: Path, sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest, tmp_path: Path
):
    """Verify human readable terminal summary formatting."""
    pkg = GeminiPromptPackage(
        video_id="test_vid_qa",
        thumbnail_path=str(valid_candidate_image),
        video_title="Bike license trial",
        gemini_prompt="Authoritative prompt",
        created_at="2026-08-14T00:00:00Z",
        blueprint=sample_blueprint,
    )
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(pkg.model_dump_json(), encoding="utf-8")
    man_file = tmp_path / "manifest.json"
    man_file.write_text(sample_manifest.model_dump_json(), encoding="utf-8")

    report = run_thumbnail_qa(
        video_id="test_vid_qa",
        generated_thumbnail_path=valid_candidate_image,
        prompt_package_path=pkg_file,
        manifest_path=man_file,
        qa_dir=tmp_path / "qa",
        generate_visualization=False,
    )

    formatted = format_human_readable_report(report)
    assert "THUMBNAIL QUALITY & FIDELITY QA REPORT" in formatted
    assert "Target Video ID : test_vid_qa" in formatted
    assert "OVERALL STATUS" in formatted


def test_run_thumbnail_qa_fail_on_missing_tier1(
    valid_candidate_image: Path, sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest, tmp_path: Path
):
    """Verify missing critical Tier 1 entity causes overall FAIL status."""
    pkg = GeminiPromptPackage(
        video_id="test_vid_fail",
        thumbnail_path=str(valid_candidate_image),
        video_title="Bike license trial",
        gemini_prompt="Authoritative prompt",
        created_at="2026-08-14T00:00:00Z",
        blueprint=sample_blueprint,
    )
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(pkg.model_dump_json(), encoding="utf-8")
    man_file = tmp_path / "manifest.json"
    man_file.write_text(sample_manifest.model_dump_json(), encoding="utf-8")

    mock_dets = {
        "img_bgr": np.zeros((720, 1280, 3), dtype=np.uint8),
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [200, 150, 500, 600]},
        ],
        "faces": [],
        "cones": [],
        "yellow_markings": [],
        "ocr": [],
    }

    with patch("modules.thumbnail_qa_checker.extract_candidate_detections", return_value=mock_dets):
        report = run_thumbnail_qa(
            video_id="test_vid_fail",
            generated_thumbnail_path=valid_candidate_image,
            source_thumbnail_path=valid_candidate_image,
            prompt_package_path=pkg_file,
            manifest_path=man_file,
            qa_dir=tmp_path / "qa",
            generate_visualization=False,
        )

        assert report.overall_status == "FAIL"
        assert len(report.failures) > 0
        assert any("missing" in f.lower() for f in report.failures)


def test_face_similarity_low_res_confidence(sample_manifest: AssetManifest):
    """Verify low-resolution face match assigns review/lower confidence gracefully."""
    candidate_data = {
        "yolo": [],
        "faces": [{"conf": 0.70, "bbox": [100, 100, 200, 200], "embedding": np.zeros(512)}],
        "cones": [],
        "yellow_markings": [],
    }

    t1_results, _, _, id_score = evaluate_tier1_and_tier2_assets(
        manifest=sample_manifest,
        candidate_data=candidate_data,
    )

    assert id_score > 0.0


def test_qa_report_json_serialization_roundtrip(
    valid_candidate_image: Path, sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest, tmp_path: Path
):
    """Verify QAReport JSON export and import matches schema exactly."""
    pkg = GeminiPromptPackage(
        video_id="test_vid_qa",
        thumbnail_path=str(valid_candidate_image),
        video_title="Bike license trial",
        gemini_prompt="Authoritative prompt",
        created_at="2026-08-14T00:00:00Z",
        blueprint=sample_blueprint,
    )
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(pkg.model_dump_json(), encoding="utf-8")
    man_file = tmp_path / "manifest.json"
    man_file.write_text(sample_manifest.model_dump_json(), encoding="utf-8")

    report = run_thumbnail_qa(
        video_id="test_vid_qa",
        generated_thumbnail_path=valid_candidate_image,
        prompt_package_path=pkg_file,
        manifest_path=man_file,
        qa_dir=tmp_path / "qa",
        generate_visualization=False,
    )

    json_path = tmp_path / "qa" / "test_vid_qa" / "qa_report.json"
    assert json_path.exists()
    loaded_report = QAReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    assert loaded_report.video_id == report.video_id
    assert loaded_report.scores.overall_score == report.scores.overall_score


def test_face_similarity_strong_pass(sample_manifest: AssetManifest, tmp_path: Path):
    """Verify strong face similarity (>= 0.65) achieves PASS status."""
    cand_emb = np.ones(512)
    candidate_data = {
        "yolo": [],
        "faces": [{"conf": 0.95, "bbox": [100, 100, 200, 200], "embedding": cand_emb}],
        "cones": [],
        "yellow_markings": [],
    }
    src_file = tmp_path / "src_face.jpg"
    cv2.imwrite(str(src_file), np.zeros((100, 100, 3), dtype=np.uint8))

    with patch("modules.thumbnail_qa_checker.get_insightface_app") as mock_app:
        mock_face = MagicMock()
        mock_face.normed_embedding = cand_emb
        mock_face.bbox = [10, 10, 100, 100]  # High-res source face
        mock_app.return_value.get.return_value = [mock_face]

        t1_results, _, _, id_score = evaluate_tier1_and_tier2_assets(
            manifest=sample_manifest,
            candidate_data=candidate_data,
            source_img_path=src_file,
        )

        face_res = [r for r in t1_results if r.type == "face"][0]
        assert face_res.status == "pass"
        assert id_score >= 90.0


def test_face_similarity_borderline_review(sample_manifest: AssetManifest, tmp_path: Path):
    """Verify borderline face similarity (0.35 - 0.50) produces REVIEW."""
    src_emb = np.zeros(512)
    src_emb[0] = 1.0
    cand_emb = np.zeros(512)
    cand_emb[0] = 0.45
    cand_emb[1] = np.sqrt(1 - 0.45**2)  # Dot product = 0.45

    candidate_data = {
        "yolo": [],
        "faces": [{"conf": 0.80, "bbox": [100, 100, 200, 200], "embedding": cand_emb}],
        "cones": [],
        "yellow_markings": [],
    }
    src_file = tmp_path / "src_face.jpg"
    cv2.imwrite(str(src_file), np.zeros((100, 100, 3), dtype=np.uint8))

    with patch("modules.thumbnail_qa_checker.get_insightface_app") as mock_app:
        mock_face = MagicMock()
        mock_face.normed_embedding = src_emb
        mock_face.bbox = [10, 10, 30, 30]  # Low-res source face (20x20)
        mock_app.return_value.get.return_value = [mock_face]

        t1_results, _, _, id_score = evaluate_tier1_and_tier2_assets(
            manifest=sample_manifest,
            candidate_data=candidate_data,
            source_img_path=src_file,
        )

        face_res = [r for r in t1_results if r.type == "face"][0]
        assert face_res.status == "review"
        assert id_score < 80.0
        assert "low-resolution" in face_res.reason


def test_face_similarity_very_low_fail_on_high_res_source(sample_manifest: AssetManifest, tmp_path: Path):
    """Verify very low similarity (< 0.35) on high-res source produces FAIL."""
    src_emb = np.zeros(512)
    src_emb[0] = 1.0
    cand_emb = np.zeros(512)
    cand_emb[1] = 1.0  # Dot product = 0.0

    candidate_data = {
        "yolo": [],
        "faces": [{"conf": 0.85, "bbox": [100, 100, 200, 200], "embedding": cand_emb}],
        "cones": [],
        "yellow_markings": [],
    }
    src_file = tmp_path / "src_face.jpg"
    cv2.imwrite(str(src_file), np.zeros((100, 100, 3), dtype=np.uint8))

    with patch("modules.thumbnail_qa_checker.get_insightface_app") as mock_app:
        mock_face = MagicMock()
        mock_face.normed_embedding = src_emb
        mock_face.bbox = [10, 10, 150, 150]  # Clear high-res source face
        mock_app.return_value.get.return_value = [mock_face]

        t1_results, _, _, id_score = evaluate_tier1_and_tier2_assets(
            manifest=sample_manifest,
            candidate_data=candidate_data,
            source_img_path=src_file,
        )

        face_res = [r for r in t1_results if r.type == "face"][0]
        assert face_res.status == "fail"
        assert id_score <= 30.0


def test_tier1_hard_gate_overrides_high_technical_score(
    valid_candidate_image: Path, sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest, tmp_path: Path
):
    """Verify missing critical Tier 1 motorcycle forces overall FAIL regardless of 100% technical/typo score."""
    pkg = GeminiPromptPackage(
        video_id="test_vid_gate",
        thumbnail_path=str(valid_candidate_image),
        video_title="Bike license trial",
        gemini_prompt="Authoritative prompt",
        created_at="2026-08-14T00:00:00Z",
        blueprint=sample_blueprint,
    )
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(pkg.model_dump_json(), encoding="utf-8")
    man_file = tmp_path / "manifest.json"
    man_file.write_text(sample_manifest.model_dump_json(), encoding="utf-8")

    # Motorcycle is completely absent
    mock_dets = {
        "img_bgr": np.zeros((720, 1280, 3), dtype=np.uint8),
        "yolo": [
            {"name": "person", "conf": 0.95, "bbox": [200, 150, 500, 600]},
        ],
        "faces": [{"conf": 0.95, "bbox": [250, 170, 350, 270], "embedding": np.ones(512)}],
        "cones": [{"name": "cone", "conf": 0.90, "bbox": [700, 400, 800, 550]}],
        "yellow_markings": [{"name": "yellow_marking", "conf": 0.90, "bbox": [500, 300, 900, 450]}],
        "ocr": [{"text": "BIKE LICENSE TRIAL", "confidence": 0.95, "bbox": [700, 100, 1100, 200]}],
    }

    with patch("modules.thumbnail_qa_checker.extract_candidate_detections", return_value=mock_dets):
        report = run_thumbnail_qa(
            video_id="test_vid_gate",
            generated_thumbnail_path=valid_candidate_image,
            source_thumbnail_path=valid_candidate_image,
            prompt_package_path=pkg_file,
            manifest_path=man_file,
            qa_dir=tmp_path / "qa",
            generate_visualization=False,
        )

        assert report.overall_status == "FAIL"
        assert report.scores.overall_score <= 49.0
        assert any("vehicle_001" in f for f in report.failures)


def test_hallucination_forbidden_transformation_warning(sample_manifest: AssetManifest, sample_blueprint: RedesignBlueprint):
    """Verify forbidden transformation check flags high hallucination risk when violated."""
    candidate_data = {
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [100, 100, 200, 400]},
            {"name": "car", "conf": 0.85, "bbox": [300, 200, 600, 500]},
            {"name": "truck", "conf": 0.80, "bbox": [700, 200, 900, 500]},
            {"name": "bus", "conf": 0.80, "bbox": [950, 200, 1200, 500]},
        ]
    }

    risk, reason = evaluate_hallucination_risk(sample_manifest, candidate_data, blueprint=sample_blueprint)
    assert risk in ("medium", "high")


def test_cli_runner_main(valid_candidate_image: Path, sample_blueprint: RedesignBlueprint, sample_manifest: AssetManifest, tmp_path: Path):
    """Verify test_thumbnail_qa CLI runner executes cleanly."""
    pkg = GeminiPromptPackage(
        video_id="test_cli_vid",
        thumbnail_path=str(valid_candidate_image),
        video_title="Bike license trial",
        gemini_prompt="Authoritative prompt",
        created_at="2026-08-14T00:00:00Z",
        blueprint=sample_blueprint,
    )
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(pkg.model_dump_json(), encoding="utf-8")
    man_file = tmp_path / "manifest.json"
    man_file.write_text(sample_manifest.model_dump_json(), encoding="utf-8")

    mock_dets = {
        "img_bgr": np.zeros((720, 1280, 3), dtype=np.uint8),
        "yolo": [
            {"name": "person", "conf": 0.90, "bbox": [200, 150, 500, 600]},
            {"name": "motorcycle", "conf": 0.85, "bbox": [150, 250, 650, 700]},
        ],
        "faces": [{"conf": 0.88, "bbox": [250, 170, 350, 270], "embedding": np.ones(512)}],
        "cones": [{"name": "cone", "conf": 0.80, "bbox": [700, 400, 800, 550]}],
        "yellow_markings": [{"name": "yellow_marking", "conf": 0.85, "bbox": [500, 300, 900, 450]}],
        "ocr": [{"text": "BIKE LICENSE TRIAL", "confidence": 0.90, "bbox": [700, 100, 1100, 200]}],
    }

    with patch("modules.thumbnail_qa_checker.extract_candidate_detections", return_value=mock_dets):
        exit_code = cli_main([
            "--video-id", "test_cli_vid",
            "--generated-path", str(valid_candidate_image),
            "--prompt-package", str(pkg_file),
            "--manifest-path", str(man_file),
            "--qa-dir", str(tmp_path / "qa"),
            "--no-vis",
        ])
        assert exit_code == 0

