"""
test_thumbnail_understanding.py
================================

Pytest test suite for Module 4 (Thumbnail Understanding Engine).

Behavioral tests validating:
- Image validation & geometry
- OCR text extraction & confidence filtering
- Face & object detection & subject candidate emission
- Color palettes, luminance, contrast, saturation, temperature
- Rule-of-thirds, negative space, clutter, text overlap, YouTube duration badge safe zones
- Mobile readability & clarity metrics
- Rule-based video context extraction & evidence separation
- Multi-tier graceful degradation & top-level never-raise safety boundary
- Atomic JSON persistence and cache loading
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image, ImageDraw

# ---------------------------------------------------------------------------
# Path bootstrap
# ---------------------------------------------------------------------------

_MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

from models import (  # noqa: E402
    AnalysisStatus,
    ColorTemperature,
    EvidenceSource,
    GridZone,
    ThumbnailData,
    ThumbnailUnderstanding,
    VideoMetadata,
)
from thumbnail_understanding import (  # noqa: E402
    _classify_grid_zone,
    _compute_iou,
    _compute_mobile_readability,
    _detect_faces_raw,
    _extract_video_context,
    _run_color_analysis,
    _run_composition_analysis,
    _validate_and_load_image,
    load_cached_understanding,
    save_understanding,
    understand_thumbnail,
    understand_thumbnail_from_parts,
)

# ---------------------------------------------------------------------------
# Test Helpers & Fixtures
# ---------------------------------------------------------------------------

VALID_VIDEO_ID = "dQw4w9WgXcQ"


def _create_synthetic_thumbnail(
    path: Path,
    width: int = 1280,
    height: int = 720,
    bg_color: tuple[int, int, int] = (220, 120, 30),  # Warm orange
    add_text: bool = False,
    text: str = "EXTREME SPEED",
) -> Path:
    """Create a valid synthetic 16:9 thumbnail image for testing."""
    img = Image.new("RGB", (width, height), color=bg_color)
    draw = ImageDraw.Draw(img)

    if add_text:
        # Draw contrasting banner and text shape
        draw.rectangle([50, 50, 500, 200], fill=(20, 20, 20))
        draw.text((80, 100), text, fill=(255, 255, 255))

    # Save to disk
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="JPEG", quality=95)
    return path


def _make_sample_metadata(
    video_id: str = VALID_VIDEO_ID,
    title: str = "10 Extreme Coding Secrets That Changed My Career",
    transcript: str = "In this video we talk about extreme coding productivity, python architecture, and software performance.",
    uploader: str = "TechMaster",
) -> VideoMetadata:
    """Return a valid VideoMetadata instance."""
    return VideoMetadata(
        video_id=video_id,
        title=title,
        uploader=uploader,
        uploader_id=uploader,
        channel_id="UC1234567890",
        description="A deep dive into extreme software architecture and python performance secrets.",
        duration=600,
        tags=["python", "coding", "software", "architecture"],
        categories=["Science & Technology", "Education"],
        transcript=transcript,
    )


# ---------------------------------------------------------------------------
# TestInputValidation
# ---------------------------------------------------------------------------


class TestInputValidation:
    """Validation of input models, image decoding, aspect ratio, and corrupt files."""

    def test_valid_thumbnail_produces_success_package(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "valid.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert isinstance(res, ThumbnailUnderstanding)
        assert res.video_id == VALID_VIDEO_ID
        assert res.status in (AnalysisStatus.SUCCESS, AnalysisStatus.PARTIAL)
        assert res.image_geometry.width == 1280
        assert res.image_geometry.height == 720
        assert res.image_geometry.is_standard_16_9 is True
        assert res.duration_seconds >= 0.0

    def test_none_thumbnail_data_returns_error_package(self, tmp_path: Path) -> None:
        res = understand_thumbnail(None, analysis_dir=tmp_path)  # type: ignore

        assert isinstance(res, ThumbnailUnderstanding)
        assert res.status == AnalysisStatus.ERROR
        assert "ThumbnailData input is None or invalid" in str(res.error_message)

    def test_missing_image_file_returns_error_package(self, tmp_path: Path) -> None:
        meta = _make_sample_metadata()
        missing_path = tmp_path / "non_existent.jpg"
        data = ThumbnailData(metadata=meta, thumbnail_path=str(missing_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.status == AnalysisStatus.ERROR
        assert "does not exist" in str(res.error_message)

    def test_corrupted_image_file_returns_error_package(self, tmp_path: Path) -> None:
        corrupted = tmp_path / "corrupt.jpg"
        corrupted.write_bytes(b"CORRUPTED_NOT_AN_IMAGE_DATA_PADDING_BYTES" * 50)

        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(corrupted))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.status == AnalysisStatus.ERROR
        assert "Cannot decode" in str(res.error_message)

    def test_non_standard_aspect_ratio_flagged_correctly(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "square.jpg", width=800, height=800)
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.image_geometry.is_standard_16_9 is False
        assert abs(res.image_geometry.aspect_ratio - 1.0) < 0.01

    def test_image_dimensions_format_and_sharpness(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "sharpness.jpg", width=1920, height=1080)
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.image_geometry.width == 1920
        assert res.image_geometry.height == 1080
        assert res.image_geometry.format == "JPEG"
        assert 0.0 <= res.image_geometry.sharpness_score <= 1.0


# ---------------------------------------------------------------------------
# TestOCRAnalysis
# ---------------------------------------------------------------------------


class TestOCRAnalysis:
    """Verification of OCR extraction, confidence filtering, and reading order."""

    def test_ocr_extraction_with_mocked_results(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "ocr_test.jpg", add_text=True)
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        mock_results = [
            ([[50, 50], [300, 50], [300, 150], [50, 150]], "EXTREME", 0.95),
            ([[50, 160], [300, 160], [300, 250], [50, 250]], "CODING", 0.92),
        ]

        with patch("thumbnail_understanding._get_ocr_reader") as mock_reader_getter:
            mock_reader = MagicMock()
            mock_reader.readtext.return_value = mock_results
            mock_reader_getter.return_value = mock_reader

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.ocr_analysis.has_text is True
        assert len(res.ocr_analysis.detected_regions) == 2
        assert "EXTREME CODING" in res.ocr_analysis.full_extracted_text
        assert res.ocr_analysis.is_high_confidence is True
        assert res.ocr_analysis.detected_regions[0].reading_order == 1
        assert res.ocr_analysis.detected_regions[1].reading_order == 2

    def test_ocr_low_confidence_filtering(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "low_conf.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        # 0.15 is below OCR_MIN_CONFIDENCE (0.30)
        mock_results = [
            ([[50, 50], [200, 50], [200, 100], [50, 100]], "NOISE", 0.15),
        ]

        with patch("thumbnail_understanding._get_ocr_reader") as mock_reader_getter:
            mock_reader = MagicMock()
            mock_reader.readtext.return_value = mock_results
            mock_reader_getter.return_value = mock_reader

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.ocr_analysis.has_text is False
        assert len(res.ocr_analysis.detected_regions) == 0

    def test_ocr_no_text_thumbnail(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "no_text.jpg", add_text=False)
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._get_ocr_reader") as mock_reader_getter:
            mock_reader = MagicMock()
            mock_reader.readtext.return_value = []
            mock_reader_getter.return_value = mock_reader

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.ocr_analysis.has_text is False
        assert res.ocr_analysis.full_extracted_text == ""
        assert res.ocr_analysis.total_text_area_ratio == 0.0

    def test_ocr_stage_failure_degrades_gracefully(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "ocr_fail.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._run_ocr", side_effect=RuntimeError("EasyOCR failure")):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.status == AnalysisStatus.PARTIAL
        assert res.ocr_analysis.has_text is False


# ---------------------------------------------------------------------------
# TestFaceAnalysis
# ---------------------------------------------------------------------------


class TestFaceAnalysis:
    """Verification of face detection, prominence ranking, and privacy guardrails."""

    def test_single_face_detection_and_prominence(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "single_face.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._detect_faces_raw", return_value=[(100, 100, 200, 200)]):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.face_analysis.has_face is True
        assert res.face_analysis.face_count == 1
        assert res.face_analysis.primary_face is not None
        assert res.face_analysis.dominant_face_prominence > 0.0

    def test_multiple_faces_detection_and_ranking(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "multi_face.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        # Larger face: 300x300 at (100,100), Smaller face: 100x100 at (600,200)
        with patch("thumbnail_understanding._detect_faces_raw", return_value=[(600, 200, 100, 100), (100, 100, 300, 300)]):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.face_analysis.has_face is True
        assert res.face_analysis.face_count == 2
        assert res.face_analysis.primary_face is not None
        # Primary face should be the larger one (300x300 at x=100)
        assert res.face_analysis.primary_face.bbox.x_min < 0.15

    def test_no_face_thumbnail(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "no_face.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._detect_faces_raw", return_value=[]):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.face_analysis.has_face is False
        assert res.face_analysis.face_count == 0
        assert res.face_analysis.primary_face is None

    def test_face_detection_failure_degrades_gracefully(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "face_fail.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._run_face_detection", side_effect=RuntimeError("Face detector crashed")):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.status == AnalysisStatus.PARTIAL
        assert res.face_analysis.has_face is False

    def test_face_privacy_guardrails_no_biometric_names(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "privacy.jpg")
        meta = _make_sample_metadata(uploader="MrBeast")
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._detect_faces_raw", return_value=[(100, 100, 200, 200)]):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.face_analysis.has_face is True
        # Verify no creator name in FaceDetail attributes
        face = res.face_analysis.primary_face
        assert face is not None
        assert not hasattr(face, "name")
        assert not hasattr(face, "identity")


# ---------------------------------------------------------------------------
# TestObjectDetectionAndCandidates
# ---------------------------------------------------------------------------


class TestObjectDetectionAndCandidates:
    """Verification of YOLOv8-Nano detection, subject candidate generation, and thresholds."""

    def test_subject_candidates_populated_without_executive_designation(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "obj_test.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        mock_box = MagicMock()
        mock_box.conf = [0.88]
        mock_box.cls = [0]
        mock_box.xyxy = [[100, 100, 400, 500]]

        mock_results = MagicMock()
        mock_results.boxes = [mock_box]
        mock_results.names = {0: "person"}

        with patch("thumbnail_understanding._get_detector_model") as mock_det_getter:
            mock_detector = MagicMock()
            mock_detector.return_value = [mock_results]
            mock_det_getter.return_value = mock_detector

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.object_analysis.has_objects is True
        assert len(res.object_analysis.subject_candidates) >= 1
        top_candidate = res.object_analysis.subject_candidates[0]
        assert top_candidate.label == "person"
        assert top_candidate.prominence_area_ratio > 0.0
        assert top_candidate.centrality_score >= 0.0
        assert top_candidate.confidence == 0.88

    def test_object_rejection_below_threshold(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "reject_obj.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        # Confidence 0.25 is below DETECTOR_CONFIDENCE_THRESHOLD (0.40)
        mock_box = MagicMock()
        mock_box.conf = [0.25]
        mock_box.cls = [0]
        mock_box.xyxy = [[100, 100, 400, 500]]

        mock_results = MagicMock()
        mock_results.boxes = [mock_box]
        mock_results.names = {0: "person"}

        with patch("thumbnail_understanding._get_detector_model") as mock_det_getter, \
             patch("thumbnail_understanding._detect_faces_raw", return_value=[]):
            mock_detector = MagicMock()
            mock_detector.return_value = [mock_results]
            mock_det_getter.return_value = mock_detector

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.object_analysis.has_objects is False
        assert len(res.object_analysis.detected_objects) == 0

    def test_no_objects_detected(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "no_obj.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        mock_results = MagicMock()
        mock_results.boxes = []
        mock_results.names = {}

        with patch("thumbnail_understanding._get_detector_model") as mock_det_getter, \
             patch("thumbnail_understanding._detect_faces_raw", return_value=[]):
            mock_detector = MagicMock()
            mock_detector.return_value = [mock_results]
            mock_det_getter.return_value = mock_detector

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.object_analysis.has_objects is False

    def test_object_detection_failure_degrades_gracefully(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "det_fail.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._run_object_detection", side_effect=RuntimeError("YOLO crashed")):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.status == AnalysisStatus.PARTIAL
        assert res.object_analysis.has_objects is False


# ---------------------------------------------------------------------------
# TestColorAndLighting
# ---------------------------------------------------------------------------


class TestColorAndLighting:
    """Verification of color palette, brightness, contrast, saturation, and temperature."""

    def test_warm_color_temperature_classification(self, tmp_path: Path) -> None:
        # Pure warm orange image (255, 120, 20)
        img_path = _create_synthetic_thumbnail(tmp_path / "warm.jpg", bg_color=(255, 120, 20))
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.color_analysis.color_temperature == ColorTemperature.WARM
        assert len(res.color_analysis.dominant_palette) > 0
        assert res.color_analysis.mean_brightness > 0.30
        assert res.color_analysis.mean_saturation > 0.30

    def test_cool_color_temperature_classification(self, tmp_path: Path) -> None:
        # Pure cool blue image (20, 100, 255)
        img_path = _create_synthetic_thumbnail(tmp_path / "cool.jpg", bg_color=(20, 100, 255))
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.color_analysis.color_temperature == ColorTemperature.COOL

    def test_neutral_color_temperature_classification(self, tmp_path: Path) -> None:
        # Neutral gray image (128, 128, 128)
        img_path = _create_synthetic_thumbnail(tmp_path / "neutral.jpg", bg_color=(128, 128, 128))
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.color_analysis.color_temperature == ColorTemperature.NEUTRAL

    def test_brightness_contrast_saturation_calculations(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "metrics.jpg", bg_color=(200, 50, 50))
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)
        col = res.color_analysis

        assert 0.0 <= col.mean_brightness <= 1.0
        assert 0.0 <= col.contrast_ratio <= 1.0
        assert 0.0 <= col.mean_saturation <= 1.0
        assert 0.0 <= col.foreground_background_contrast <= 1.0


# ---------------------------------------------------------------------------
# TestComposition
# ---------------------------------------------------------------------------


class TestComposition:
    """Verification of rule of thirds, negative space, clutter, and safe zones."""

    def test_youtube_badge_conflict_detected_when_element_in_bottom_right(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "badge_conflict.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        # Mock OCR text in bottom-right corner [0.80, 0.85, 0.95, 0.95]
        mock_results = [
            ([[1024, 600], [1200, 600], [1200, 700], [1024, 700]], "BADGE OVERLAP", 0.90),
        ]

        with patch("thumbnail_understanding._get_ocr_reader") as mock_reader_getter:
            mock_reader = MagicMock()
            mock_reader.readtext.return_value = mock_results
            mock_reader_getter.return_value = mock_reader

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.composition_analysis.youtube_badge_conflict_detected is True

    def test_negative_space_ratio_calculation(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "empty_scene.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert 0.0 <= res.composition_analysis.negative_space_ratio <= 1.0
        assert 0.0 <= res.composition_analysis.clutter_index <= 1.0

    def test_clutter_index_and_edge_density(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "clutter.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)
        comp = res.composition_analysis

        assert 0.0 <= comp.edge_density <= 1.0
        assert 0.0 <= comp.clutter_index <= 1.0

    def test_text_subject_overlap_detection(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "overlap.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        # Mock OCR text overlay overlapping a face at (100, 100, 200, 200)
        mock_ocr = [
            ([[110, 110], [250, 110], [250, 180], [110, 180]], "OVERLAP TEXT", 0.90),
        ]

        with patch("thumbnail_understanding._get_ocr_reader") as mock_ocr_getter, \
             patch("thumbnail_understanding._detect_faces_raw", return_value=[(100, 100, 200, 200)]):
            mock_reader = MagicMock()
            mock_reader.readtext.return_value = mock_ocr
            mock_ocr_getter.return_value = mock_reader

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.composition_analysis.text_subject_overlap_detected is True
        assert res.composition_analysis.text_subject_overlap_ratio > 0.05


# ---------------------------------------------------------------------------
# TestMobileReadability
# ---------------------------------------------------------------------------


class TestMobileReadability:
    """Verification of deterministic mobile readability and clarity composite metrics."""

    def test_mobile_metrics_are_concrete_and_bounded(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "mobile.jpg", add_text=True)
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)
        mob = res.mobile_readability

        assert 0.0 <= mob.subject_area_ratio <= 1.0
        assert 0.0 <= mob.foreground_background_contrast <= 1.0
        assert 0.0 <= mob.text_area_ratio <= 1.0
        assert 0.0 <= mob.text_readability_score <= 1.0
        assert 0.0 <= mob.mobile_clarity_score <= 1.0


# ---------------------------------------------------------------------------
# TestVideoContext
# ---------------------------------------------------------------------------


class TestVideoContext:
    """Verification of rule-based context extraction, keyword frequency, and missing transcripts."""

    def test_deterministic_keyword_extraction(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "context.jpg")
        meta = _make_sample_metadata(
            title="10 Extreme Coding Secrets",
            transcript="python python python architecture architecture software",
        )
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)
        ctx = res.video_context

        assert ctx.verified_title == "10 Extreme Coding Secrets"
        assert ctx.has_transcript is True
        assert ctx.transcript_word_count == 6
        assert len(ctx.top_thematic_keywords) > 0
        top_kws = [k for k, _ in ctx.top_thematic_keywords]
        assert "python" in top_kws

    def test_missing_transcript_handled_gracefully(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "no_transcript.jpg")
        meta = _make_sample_metadata(transcript="")
        object.__setattr__(meta, "transcript", None)
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)
        ctx = res.video_context

        assert ctx.has_transcript is False
        assert ctx.transcript_word_count == 0
        assert ctx.transcript_words_per_minute is None


# ---------------------------------------------------------------------------
# TestEvidenceSeparation
# ---------------------------------------------------------------------------


class TestEvidenceSeparation:
    """Verification of strict evidence source attribution."""

    def test_evidence_trail_contains_proper_sources(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "evidence.jpg", add_text=True)
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)
        sources = {item.source for item in res.evidence_trail}

        assert EvidenceSource.VISUAL in sources
        assert EvidenceSource.VIDEO_METADATA in sources
        assert EvidenceSource.TRANSCRIPT in sources

    def test_transcript_entity_not_claimed_as_visual_object(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "segregation.jpg")
        meta = _make_sample_metadata(transcript="The video shows a rare diamond and golden trophy.")
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding._get_detector_model") as mock_det_getter, \
             patch("thumbnail_understanding._detect_faces_raw", return_value=[]):
            mock_detector = MagicMock()
            mock_detector.return_value = [MagicMock(boxes=[])]
            mock_det_getter.return_value = mock_detector

            res = understand_thumbnail(data, analysis_dir=tmp_path)

        # "diamond" / "trophy" in transcript must NOT appear in object_analysis
        detected_labels = [o.label for o in res.object_analysis.detected_objects]
        assert "diamond" not in detected_labels
        assert "trophy" not in detected_labels
        assert res.video_context.has_transcript is True


# ---------------------------------------------------------------------------
# TestPersistenceAndSafety
# ---------------------------------------------------------------------------


class TestPersistenceAndSafety:
    """Verification of atomic persistence, cache loading, and top-level safety boundary."""

    def test_atomic_persistence_and_cache_hit(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "persist.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res1 = understand_thumbnail(data, analysis_dir=tmp_path)
        dest_json = tmp_path / f"{VALID_VIDEO_ID}.json"
        assert dest_json.exists()

        # Cache hit
        res2 = understand_thumbnail(data, analysis_dir=tmp_path)
        assert res1.video_id == res2.video_id
        assert res1.analyzed_at == res2.analyzed_at

    def test_cache_miss_returns_none(self, tmp_path: Path) -> None:
        cached = load_cached_understanding("non_existent_id", analysis_dir=tmp_path)
        assert cached is None

    def test_corrupt_cache_triggers_reanalysis(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "corrupt_cache.jpg")
        dest_json = tmp_path / f"{VALID_VIDEO_ID}.json"
        dest_json.write_text("CORRUPTED_NOT_JSON", encoding="utf-8")

        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res = understand_thumbnail(data, analysis_dir=tmp_path)
        assert res.status in (AnalysisStatus.SUCCESS, AnalysisStatus.PARTIAL)

    def test_persistence_failure_retains_in_memory_result(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "persist_fail.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        with patch("thumbnail_understanding.save_understanding", side_effect=OSError("Disk full")):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.status in (AnalysisStatus.SUCCESS, AnalysisStatus.PARTIAL)
        assert res.video_id == VALID_VIDEO_ID

    def test_deterministic_repeated_analysis(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "repeat.jpg")
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(img_path))

        res1 = understand_thumbnail(data, analysis_dir=tmp_path, force_refresh=True)
        res2 = understand_thumbnail(data, analysis_dir=tmp_path, force_refresh=True)

        assert res1.image_geometry == res2.image_geometry
        assert res1.color_analysis == res2.color_analysis
        assert res1.video_context == res2.video_context

    def test_top_level_never_raise_safety_boundary(self, tmp_path: Path) -> None:
        meta = _make_sample_metadata()
        data = ThumbnailData(metadata=meta, thumbnail_path=str(tmp_path / "crash.jpg"))

        with patch("thumbnail_understanding._validate_and_load_image", side_effect=ZeroDivisionError("Fatal crash")):
            res = understand_thumbnail(data, analysis_dir=tmp_path)

        assert res.status == AnalysisStatus.ERROR
        assert "Fatal crash" in str(res.error_message)

    def test_understand_thumbnail_from_parts_helper(self, tmp_path: Path) -> None:
        img_path = _create_synthetic_thumbnail(tmp_path / "parts.jpg")
        meta = _make_sample_metadata()

        res = understand_thumbnail_from_parts(meta, img_path, analysis_dir=tmp_path)
        assert res.video_id == VALID_VIDEO_ID
        assert res.status in (AnalysisStatus.SUCCESS, AnalysisStatus.PARTIAL)
