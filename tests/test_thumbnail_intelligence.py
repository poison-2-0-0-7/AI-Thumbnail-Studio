"""
test_thumbnail_intelligence.py
==============================

Pytest suite for Module 4 (Thumbnail Intelligence Engine).

All external ML engines (EasyOCR, InsightFace, YOLO) and local network
services (Ollama HTTP) are mocked with ``unittest.mock.patch`` for 100%
offline, deterministic execution. File-system operations use pytest's
``tmp_path`` fixture for complete isolation.

Coverage targets:
    - TestImageValidation: Format, decodability, size, dimensions, corrupted bytes
    - TestOCRStage: Bounding boxes, reading order, confidence filtering, coverage
    - TestFaceAnalysisStage: Faces, largest face, spatial labels, head pose, unsupported attrs=None
    - TestObjectDetectionStage: Labels, confidence, bbox normalization, fallbacks
    - TestColorAnalysisStage: 5-color palette, brightness, contrast, saturation, temp, harmony
    - TestCompositionStage: Rule of thirds, placement, negative space, clutter, IoU collision, balance
    - TestQwenVLReasoningStage: Prompt assembly, visual primacy, JSON parsing, clamping, retries, 404
    - TestPipelineOrchestration: Success, partial degradation, terminal errors, outer safety net
    - TestPersistence: Atomic write, cache hit/miss, decoupled persistence failure
    - TestLiveIntegration: Live Ollama test (marked @pytest.mark.integration)
"""

from __future__ import annotations

import io
import json
import random
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

# ---------------------------------------------------------------------------
# Path bootstrap
# ---------------------------------------------------------------------------

_MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

from config import (  # noqa: E402
    ANALYSIS_FILENAME_TEMPLATE,
    COLOR_PALETTE_SIZE,
    DEFAULT_ANALYSIS_DIR,
    FACE_MIN_CONFIDENCE,
    OCR_MIN_CONFIDENCE,
    OLLAMA_MODEL,
    REASONING_TRANSCRIPT_CHAR_LIMIT,
    THUMBNAIL_MIN_FILE_SIZE_BYTES,
    YOLO_MIN_CONFIDENCE,
)
from models import (  # noqa: E402
    BoundingBox,
    ColorProfile,
    CompositionAnalysis,
    DetectedObject,
    FaceAnalysis,
    FaceDetail,
    GeminiReasoning,
    IntelligenceStatus,
    OCRResult,
    TextRegion,
    ThumbnailData,
    ThumbnailIntelligence,
    VideoMetadata,
)
from thumbnail_intelligence import (  # noqa: E402
    AnalysisPersistenceError,
    ColorAnalysisError,
    CompositionError,
    FaceAnalysisError,
    ImageValidationError,
    OCRError,
    ObjectDetectionError,
    ReasoningError,
    ReasoningMalformedResponseError,
    ReasoningTimeoutError,
    ThumbnailIntelligenceError,
    _ImageContext,
    _dispatch_ollama_request,
    _extract_json_dict,
    _prepare_reasoning_context,
    _release_gpu_memory,
    _resolve_device,
    _run_ai_reasoning,
    _run_ai_reasoning_safe,
    _run_color_analysis,
    _run_color_analysis_safe,
    _run_composition_analysis,
    _run_composition_analysis_safe,
    _run_face_analysis,
    _run_face_analysis_safe,
    _run_ocr,
    _run_ocr_safe,
    _run_object_detection,
    _run_object_detection_safe,
    _validate_and_open_image,
    analyze_thumbnail,
    load_cached_intelligence,
    save_intelligence,
)

# ---------------------------------------------------------------------------
# Test Fixtures & Helpers
# ---------------------------------------------------------------------------

VALID_VIDEO_ID = "dQw4w9WgXcQ"


def _make_valid_jpeg(
    path: Path,
    width: int = 1280,
    height: int = 720,
    color: tuple[int, int, int] = (200, 50, 50),
) -> Path:
    """Create a valid JPEG file on disk that exceeds THUMBNAIL_MIN_FILE_SIZE_BYTES."""
    img = Image.new("RGB", (width, height), color=color)
    img.save(path, format="JPEG", quality=85)
    return path


def _make_valid_png(path: Path, width: int = 1280, height: int = 720) -> Path:
    """Create a valid PNG file on disk exceeding THUMBNAIL_MIN_FILE_SIZE_BYTES."""
    img = Image.new("RGB", (width, height))
    pixels = [(i % 256, (i * 2) % 256, (i * 3) % 256) for i in range(width * height)]
    img.putdata(pixels)
    img.save(path, format="PNG")
    return path


def _make_metadata(
    video_id: str = VALID_VIDEO_ID,
    title: str = "10 Extreme Coding Challenges That Broke Me",
    description: str = "We attempted the hardest algorithms on earth.",
    transcript: str = "Welcome back everyone. Today we are solving impossible puzzles.",
    categories: list[str] | None = None,
    tags: list[str] | None = None,
) -> VideoMetadata:
    """Create a valid VideoMetadata object for test inputs."""
    return VideoMetadata(
        video_id=video_id,
        title=title,
        uploader="CodeMaster",
        uploader_id="@codemaster",
        channel_id="UC1234567890abcdef",
        description=description,
        transcript=transcript,
        categories=categories or ["Science & Technology"],
        tags=tags or ["coding", "python", "challenge"],
        status="success",
    )


def _make_sample_ocr_result() -> OCRResult:
    """Return a representative OCRResult for testing."""
    return OCRResult(
        visible_text="IMPOSSIBLE CODING CHALLENGE",
        text_regions=[
            TextRegion(
                text="IMPOSSIBLE",
                confidence=0.95,
                bbox=BoundingBox(x_min=0.1, y_min=0.1, x_max=0.5, y_max=0.25),
            ),
            TextRegion(
                text="CODING CHALLENGE",
                confidence=0.92,
                bbox=BoundingBox(x_min=0.1, y_min=0.3, x_max=0.6, y_max=0.45),
            ),
        ],
        word_count=3,
        text_coverage_ratio=0.15,
        average_confidence=0.935,
        engine_available=True,
        duration_seconds=0.5,
    )


def _make_sample_face_analysis() -> FaceAnalysis:
    """Return a representative FaceAnalysis for testing."""
    return FaceAnalysis(
        face_count=1,
        faces=[
            FaceDetail(
                bbox=BoundingBox(x_min=0.65, y_min=0.2, x_max=0.95, y_max=0.8),
                detection_confidence=0.96,
                is_largest=True,
                emotion=None,
                emotion_confidence=None,
                smile_detected=None,
                eye_direction=None,
                head_pose="frontal",
                position_label="right-third",
            )
        ],
        has_face=True,
        engine_available=True,
        duration_seconds=0.4,
    )


def _make_sample_objects() -> list[DetectedObject]:
    """Return representative DetectedObjects."""
    return [
        DetectedObject(
            label="laptop",
            confidence=0.89,
            bbox=BoundingBox(x_min=0.1, y_min=0.5, x_max=0.4, y_max=0.9),
        )
    ]


def _make_sample_color_profile() -> ColorProfile:
    """Return representative ColorProfile."""
    return ColorProfile(
        dominant_colors=["#ff0000", "#111111", "#ffffff", "#002244", "#333333"],
        brightness=0.52,
        contrast=0.68,
        saturation=0.74,
        warm_or_cool="warm",
        harmony_score=0.82,
        duration_seconds=0.05,
    )


def _make_sample_composition() -> CompositionAnalysis:
    """Return representative CompositionAnalysis."""
    return CompositionAnalysis(
        rule_of_thirds_score=0.88,
        subject_placement="right-third",
        negative_space_ratio=0.45,
        clutter_score=0.32,
        visual_hierarchy_score=0.75,
        text_overlaps_subject=False,
        balance_score=0.85,
        symmetry_score=0.42,
        duration_seconds=0.01,
    )


# ---------------------------------------------------------------------------
# TestImageValidation
# ---------------------------------------------------------------------------


class TestImageValidation:
    """Rigorous verification of Stage 1 image validation hard-gate."""

    def test_valid_jpeg_passes_validation(self, tmp_path: Path) -> None:
        img_path = _make_valid_jpeg(tmp_path / "valid.jpg", width=1280, height=720)
        ctx = _validate_and_open_image(img_path)
        assert isinstance(ctx, _ImageContext)
        assert ctx.width == 1280
        assert ctx.height == 720
        assert ctx.format == "JPEG"
        assert ctx.aspect_ratio == 1.7778
        assert ctx.file_size_bytes >= THUMBNAIL_MIN_FILE_SIZE_BYTES

    def test_valid_png_passes_validation(self, tmp_path: Path) -> None:
        img_path = _make_valid_png(tmp_path / "valid.png", width=640, height=360)
        ctx = _validate_and_open_image(img_path)
        assert ctx.width == 640
        assert ctx.height == 360
        assert ctx.format == "PNG"
        assert ctx.aspect_ratio == 1.7778

    def test_missing_file_raises_validation_error(self, tmp_path: Path) -> None:
        missing = tmp_path / "does_not_exist.jpg"
        with pytest.raises(ImageValidationError, match="does not exist"):
            _validate_and_open_image(missing)

    def test_zero_byte_file_raises_validation_error(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty.jpg"
        empty.write_bytes(b"")
        with pytest.raises(ImageValidationError, match="below minimum threshold"):
            _validate_and_open_image(empty)

    def test_corrupted_image_bytes_raises_validation_error(self, tmp_path: Path) -> None:
        corrupt = tmp_path / "corrupt.jpg"
        corrupt.write_bytes(b"A" * 2048)  # >1KB but invalid image data
        with pytest.raises(ImageValidationError, match="Corrupt or unreadable"):
            _validate_and_open_image(corrupt)

    def test_unsupported_format_raises_validation_error(self, tmp_path: Path) -> None:
        bmp_path = tmp_path / "unsupported.bmp"
        img = Image.new("RGB", (200, 200), color=(0, 0, 255))
        img.save(bmp_path, format="BMP")
        with pytest.raises(ImageValidationError, match="Unsupported image format"):
            _validate_and_open_image(bmp_path)

    def test_image_dimensions_extracted_accurately(self, tmp_path: Path) -> None:
        img_path = _make_valid_jpeg(tmp_path / "dim_test.jpg", width=1920, height=1080)
        ctx = _validate_and_open_image(img_path)
        assert ctx.width == 1920
        assert ctx.height == 1080
        assert ctx.aspect_ratio == 1.7778

    def test_image_too_small_dimensions_raises_validation_error(self, tmp_path: Path) -> None:
        small_path = tmp_path / "too_small.jpg"
        img = Image.new("RGB", (32, 32))
        pixels = [(i % 256, (i * 3) % 256, (i * 7) % 256) for i in range(32 * 32)]
        img.putdata(pixels)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=95)
        raw_bytes = buf.getvalue()
        if len(raw_bytes) < THUMBNAIL_MIN_FILE_SIZE_BYTES:
            raw_bytes += b" " * (THUMBNAIL_MIN_FILE_SIZE_BYTES - len(raw_bytes) + 10)
        small_path.write_bytes(raw_bytes)

        with pytest.raises(ImageValidationError, match="below minimum threshold"):
            _validate_and_open_image(small_path)


# ---------------------------------------------------------------------------
# TestOCRStage
# ---------------------------------------------------------------------------


class TestOCRStage:
    """Rigorous verification of Stage 2 OCR extraction and text metrics."""

    @patch("thumbnail_intelligence._get_ocr_reader")
    def test_ocr_detects_text_and_computes_reading_order(self, mock_get_reader: MagicMock) -> None:
        mock_reader = MagicMock()
        mock_reader.readtext.return_value = [
            ([[100, 400], [400, 400], [400, 500], [100, 500]], "BOTTOM LINE", 0.90),
            ([[100, 100], [300, 100], [300, 200], [100, 200]], "TOP LINE", 0.95),
        ]
        mock_get_reader.return_value = mock_reader

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_ocr(img_arr, 1280, 720)

        assert result.engine_available is True
        assert len(result.text_regions) == 2
        assert result.text_regions[0].text == "TOP LINE"
        assert result.text_regions[1].text == "BOTTOM LINE"
        assert result.visible_text == "TOP LINE BOTTOM LINE"
        assert result.word_count == 4
        assert result.average_confidence == 0.925
        assert result.text_coverage_ratio > 0.0

    @patch("thumbnail_intelligence._get_ocr_reader")
    def test_ocr_empty_image_returns_empty_result(self, mock_get_reader: MagicMock) -> None:
        mock_reader = MagicMock()
        mock_reader.readtext.return_value = []
        mock_get_reader.return_value = mock_reader

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_ocr(img_arr, 1280, 720)

        assert result.engine_available is True
        assert result.visible_text == ""
        assert result.text_regions == []
        assert result.word_count == 0
        assert result.average_confidence == 0.0
        assert result.text_coverage_ratio == 0.0

    @patch("thumbnail_intelligence._get_ocr_reader")
    def test_ocr_confidence_filtering(self, mock_get_reader: MagicMock) -> None:
        mock_reader = MagicMock()
        mock_reader.readtext.return_value = [
            ([[10, 10], [100, 10], [100, 50], [10, 50]], "KEPT TEXT", 0.80),
            ([[10, 60], [100, 60], [100, 100], [10, 100]], "DROPPED NOISE", 0.20),
        ]
        mock_get_reader.return_value = mock_reader

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_ocr(img_arr, 1280, 720)

        assert len(result.text_regions) == 1
        assert result.text_regions[0].text == "KEPT TEXT"
        assert result.visible_text == "KEPT TEXT"

    @patch("thumbnail_intelligence._get_ocr_reader")
    def test_ocr_coverage_ratio_calculation(self, mock_get_reader: MagicMock) -> None:
        mock_reader = MagicMock()
        mock_reader.readtext.return_value = [
            ([[0, 0], [640, 0], [640, 360], [0, 360]], "HALF FRAME", 0.90)
        ]
        mock_get_reader.return_value = mock_reader

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_ocr(img_arr, 1280, 720)

        assert 0.20 <= result.text_coverage_ratio <= 0.30

    @patch("thumbnail_intelligence._get_ocr_reader")
    def test_ocr_engine_failure_returns_safe_default(self, mock_get_reader: MagicMock) -> None:
        mock_get_reader.side_effect = RuntimeError("CUDA Out of Memory in EasyOCR")

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        reasons: list[str] = []
        result = _run_ocr_safe(img_arr, 1280, 720, reasons)

        assert result.engine_available is False
        assert result.visible_text == ""
        assert len(reasons) == 1
        assert "OCR engine failed" in reasons[0]


# ---------------------------------------------------------------------------
# TestFaceAnalysisStage
# ---------------------------------------------------------------------------


class TestFaceAnalysisStage:
    """Rigorous verification of Stage 3 InsightFace analysis."""

    @patch("thumbnail_intelligence._get_face_app")
    def test_face_detection_single_face_attributes(self, mock_get_app: MagicMock) -> None:
        mock_app = MagicMock()
        face = MagicMock()
        face.bbox = np.array([640, 100, 1200, 600])
        face.det_score = 0.94
        face.pose = np.array([5.0, 2.0, 1.0])
        mock_app.get.return_value = [face]
        mock_get_app.return_value = mock_app

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_face_analysis(img_arr, 1280, 720)

        assert result.engine_available is True
        assert result.face_count == 1
        assert result.has_face is True
        f = result.faces[0]
        assert f.is_largest is True
        assert f.detection_confidence == 0.94
        assert f.position_label == "right-third"
        assert f.head_pose == "frontal"
        assert f.emotion is None
        assert f.emotion_confidence is None
        assert f.smile_detected is None
        assert f.eye_direction is None

    @patch("thumbnail_intelligence._get_face_app")
    def test_face_detection_multiple_faces_identifies_largest(self, mock_get_app: MagicMock) -> None:
        mock_app = MagicMock()
        f_small = MagicMock()
        f_small.bbox = np.array([50, 50, 100, 100])
        f_small.det_score = 0.85
        f_small.pose = None

        f_large = MagicMock()
        f_large.bbox = np.array([200, 200, 600, 600])
        f_large.det_score = 0.95
        f_large.pose = np.array([0, 45, 0])

        mock_app.get.return_value = [f_small, f_large]
        mock_get_app.return_value = mock_app

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_face_analysis(img_arr, 1280, 720)

        assert result.face_count == 2
        assert result.faces[0].is_largest is True
        assert result.faces[0].detection_confidence == 0.95
        assert result.faces[0].head_pose == "profile"
        assert result.faces[1].is_largest is False

    @patch("thumbnail_intelligence._get_face_app")
    def test_face_detection_no_faces_returns_empty_list(self, mock_get_app: MagicMock) -> None:
        mock_app = MagicMock()
        mock_app.get.return_value = []
        mock_get_app.return_value = mock_app

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_face_analysis(img_arr, 1280, 720)

        assert result.face_count == 0
        assert result.faces == []
        assert result.has_face is False

    @patch("thumbnail_intelligence._get_face_app")
    def test_face_position_label_left_center_right(self, mock_get_app: MagicMock) -> None:
        mock_app = MagicMock()
        f_left = MagicMock()
        f_left.bbox = np.array([50, 100, 200, 300])  # center_x ~ 125/1280 = 0.097 (< 1/3)
        f_left.det_score = 0.9
        f_left.pose = None

        f_center = MagicMock()
        f_center.bbox = np.array([500, 100, 700, 300])  # center_x ~ 600/1280 = 0.468 (1/3-2/3)
        f_center.det_score = 0.9
        f_center.pose = None

        f_right = MagicMock()
        f_right.bbox = np.array([1000, 100, 1200, 300])  # center_x ~ 1100/1280 = 0.859 (> 2/3)
        f_right.det_score = 0.9
        f_right.pose = None

        mock_app.get.return_value = [f_left, f_center, f_right]
        mock_get_app.return_value = mock_app

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        result = _run_face_analysis(img_arr, 1280, 720)

        labels = {f.position_label for f in result.faces}
        assert "left-third" in labels
        assert "center" in labels
        assert "right-third" in labels

    def test_unsupported_face_attributes_set_to_none(self) -> None:
        detail = FaceDetail(
            bbox=BoundingBox(x_min=0.1, y_min=0.1, x_max=0.5, y_max=0.5),
            detection_confidence=0.9,
            is_largest=True,
            emotion=None,
            emotion_confidence=None,
            smile_detected=None,
            eye_direction=None,
            head_pose=None,
            position_label="center",
        )
        assert detail.emotion is None
        assert detail.emotion_confidence is None
        assert detail.smile_detected is None
        assert detail.eye_direction is None

    @patch("thumbnail_intelligence._get_face_app")
    def test_face_engine_failure_returns_safe_default(self, mock_get_app: MagicMock) -> None:
        mock_get_app.side_effect = Exception("InsightFace runtime initialization failed")

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        reasons: list[str] = []
        result = _run_face_analysis_safe(img_arr, 1280, 720, reasons)

        assert result.engine_available is False
        assert result.face_count == 0
        assert len(reasons) == 1
        assert "Face analysis failed" in reasons[0]


# ---------------------------------------------------------------------------
# TestObjectDetectionStage
# ---------------------------------------------------------------------------


class TestObjectDetectionStage:
    """Rigorous verification of Stage 4 YOLO object detection."""

    @patch("thumbnail_intelligence._get_yolo_model")
    def test_object_detection_extracts_labels_and_bboxes(self, mock_get_yolo: MagicMock) -> None:
        mock_model = MagicMock()
        box1 = MagicMock()
        box1.xyxy = [MagicMock()]
        box1.xyxy[0].tolist.return_value = [100.0, 200.0, 500.0, 600.0]
        box1.conf = [0.88]
        box1.cls = [0]

        box2 = MagicMock()
        box2.xyxy = [MagicMock()]
        box2.xyxy[0].tolist.return_value = [700.0, 300.0, 1100.0, 700.0]
        box2.conf = [0.75]
        box2.cls = [1]

        res = MagicMock()
        res.boxes = [box1, box2]
        res.names = {0: "person", 1: "laptop"}
        mock_model.predict.return_value = [res]
        mock_get_yolo.return_value = mock_model

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        objects = _run_object_detection(img_arr, 1280, 720)

        assert len(objects) == 2
        assert objects[0].label == "person"
        assert objects[0].confidence == 0.88
        assert objects[0].bbox.x_min == pytest.approx(100.0 / 1280, abs=1e-4)
        assert objects[1].label == "laptop"

    @patch("thumbnail_intelligence._get_yolo_model")
    def test_object_detection_confidence_thresholding(self, mock_get_yolo: MagicMock) -> None:
        mock_model = MagicMock()
        mock_model.predict.return_value = []
        mock_get_yolo.return_value = mock_model

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        _run_object_detection(img_arr, 1280, 720)
        mock_model.predict.assert_called_once_with(img_arr, conf=YOLO_MIN_CONFIDENCE, verbose=False)

    @patch("thumbnail_intelligence._get_yolo_model")
    def test_object_detection_no_objects_returns_empty_list(self, mock_get_yolo: MagicMock) -> None:
        mock_model = MagicMock()
        res = MagicMock()
        res.boxes = []
        mock_model.predict.return_value = [res]
        mock_get_yolo.return_value = mock_model

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        objects = _run_object_detection(img_arr, 1280, 720)
        assert objects == []

    @patch("thumbnail_intelligence._get_yolo_model")
    def test_object_detection_failure_returns_empty_list(self, mock_get_yolo: MagicMock) -> None:
        mock_get_yolo.side_effect = Exception("YOLO weights file missing")

        img_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        reasons: list[str] = []
        objects = _run_object_detection_safe(img_arr, 1280, 720, reasons)

        assert objects == []
        assert len(reasons) == 1
        assert "Object detection failed" in reasons[0]


# ---------------------------------------------------------------------------
# TestColorAnalysisStage
# ---------------------------------------------------------------------------


class TestColorAnalysisStage:
    """Rigorous verification of Stage 5 color palette, luminance, and harmony analysis."""

    def test_color_dominant_palette_hex_generation(self) -> None:
        img = Image.new("RGB", (500, 100))
        # 5 distinct horizontal stripes
        palette_colors = [
            (255, 0, 0),
            (0, 255, 0),
            (0, 0, 255),
            (255, 255, 0),
            (0, 255, 255),
        ]
        for i, col in enumerate(palette_colors):
            for x in range(i * 100, (i + 1) * 100):
                for y in range(100):
                    img.putpixel((x, y), col)

        profile = _run_color_analysis(img)

        assert len(profile.dominant_colors) == COLOR_PALETTE_SIZE
        for hex_color in profile.dominant_colors:
            assert hex_color.startswith("#")
            assert len(hex_color) == 7

    def test_color_brightness_and_contrast_bounds(self) -> None:
        img = Image.new("RGB", (300, 200), color=(128, 128, 128))
        profile = _run_color_analysis(img)

        assert 0.0 <= profile.brightness <= 1.0
        assert 0.0 <= profile.contrast <= 1.0
        assert 0.0 <= profile.saturation <= 1.0
        assert 0.0 <= profile.harmony_score <= 1.0

    def test_color_saturation_and_temperature_classification(self) -> None:
        # 1. Warm red image
        warm_img = Image.new("RGB", (200, 200), color=(255, 30, 30))
        warm_profile = _run_color_analysis(warm_img)
        assert warm_profile.warm_or_cool == "warm"

        # 2. Cool blue image
        cool_img = Image.new("RGB", (200, 200), color=(30, 30, 255))
        cool_profile = _run_color_analysis(cool_img)
        assert cool_profile.warm_or_cool == "cool"

        # 3. Low saturation grayscale image -> neutral
        neutral_img = Image.new("RGB", (200, 200), color=(120, 120, 120))
        neutral_profile = _run_color_analysis(neutral_img)
        assert neutral_profile.warm_or_cool == "neutral"

    def test_color_harmony_calculation(self) -> None:
        mono_img = Image.new("RGB", (200, 200), color=(0, 150, 255))
        profile = _run_color_analysis(mono_img)
        assert profile.harmony_score >= 0.8

    def test_color_failure_returns_safe_default(self) -> None:
        bad_img = MagicMock()
        bad_img.resize.side_effect = RuntimeError("Memory error in PIL resize")

        reasons: list[str] = []
        profile = _run_color_analysis_safe(bad_img, reasons)

        assert isinstance(profile, ColorProfile)
        assert profile.dominant_colors == []
        assert len(reasons) == 1
        assert "Color analysis failed" in reasons[0]


# ---------------------------------------------------------------------------
# TestCompositionStage
# ---------------------------------------------------------------------------


class TestCompositionStage:
    """Rigorous verification of Stage 6 composition and geometric calculations."""

    def test_composition_rule_of_thirds_calculation(self) -> None:
        # Position face in left third: center at (0.2, 0.33)
        face_bbox = BoundingBox(x_min=0.1, y_min=0.2333, x_max=0.3, y_max=0.4333)
        faces = FaceAnalysis(
            face_count=1,
            faces=[
                FaceDetail(
                    bbox=face_bbox,
                    detection_confidence=0.9,
                    is_largest=True,
                    position_label="left-third",
                )
            ],
            has_face=True,
        )
        ocr = OCRResult()
        objects: list[DetectedObject] = []
        gray = np.zeros((720, 1280), dtype=np.uint8)

        comp = _run_composition_analysis(ocr, faces, objects, gray, 1280, 720)
        assert comp.rule_of_thirds_score >= 0.70
        assert comp.subject_placement == "left-third"

    def test_composition_subject_placement_from_face_or_object(self) -> None:
        faces = FaceAnalysis()
        obj1 = DetectedObject(
            label="car",
            confidence=0.8,
            bbox=BoundingBox(x_min=0.7, y_min=0.3, x_max=0.9, y_max=0.7),
        )
        ocr = OCRResult()
        gray = np.zeros((720, 1280), dtype=np.uint8)

        comp = _run_composition_analysis(ocr, faces, [obj1], gray, 1280, 720)
        assert comp.subject_placement == "right-third"

    def test_composition_negative_space_and_clutter_score(self) -> None:
        faces = _make_sample_face_analysis()
        ocr = _make_sample_ocr_result()
        objects = _make_sample_objects()
        gray = np.zeros((720, 1280), dtype=np.uint8)

        comp = _run_composition_analysis(ocr, faces, objects, gray, 1280, 720)
        assert 0.0 <= comp.negative_space_ratio <= 1.0
        assert 0.0 <= comp.clutter_score <= 1.0
        assert 0.0 <= comp.visual_hierarchy_score <= 1.0

    def test_composition_text_overlaps_subject_iou_flag(self) -> None:
        faces = FaceAnalysis(
            face_count=1,
            faces=[
                FaceDetail(
                    bbox=BoundingBox(x_min=0.4, y_min=0.4, x_max=0.8, y_max=0.8),
                    detection_confidence=0.9,
                    is_largest=True,
                )
            ],
            has_face=True,
        )
        # Text overlapping subject [0.5, 0.5, 0.7, 0.7]
        ocr_overlap = OCRResult(
            text_regions=[
                TextRegion(
                    text="OVERLAP",
                    confidence=0.9,
                    bbox=BoundingBox(x_min=0.5, y_min=0.5, x_max=0.7, y_max=0.7),
                )
            ]
        )
        gray = np.zeros((720, 1280), dtype=np.uint8)

        comp_overlap = _run_composition_analysis(ocr_overlap, faces, [], gray, 1280, 720)
        assert comp_overlap.text_overlaps_subject is True

        # Text not overlapping subject [0.0, 0.0, 0.3, 0.3]
        ocr_no_overlap = OCRResult(
            text_regions=[
                TextRegion(
                    text="NO OVERLAP",
                    confidence=0.9,
                    bbox=BoundingBox(x_min=0.0, y_min=0.0, x_max=0.3, y_max=0.3),
                )
            ]
        )
        comp_no_overlap = _run_composition_analysis(ocr_no_overlap, faces, [], gray, 1280, 720)
        assert comp_no_overlap.text_overlaps_subject is False

    def test_composition_balance_and_symmetry_bounds(self) -> None:
        faces = _make_sample_face_analysis()
        ocr = _make_sample_ocr_result()
        gray = np.zeros((720, 1280), dtype=np.uint8)

        comp = _run_composition_analysis(ocr, faces, [], gray, 1280, 720)
        assert 0.0 <= comp.balance_score <= 1.0
        assert 0.0 <= comp.symmetry_score <= 1.0

    def test_composition_failure_returns_safe_default(self) -> None:
        reasons: list[str] = []
        comp = _run_composition_analysis_safe(
            None,  # type: ignore
            None,  # type: ignore
            [],
            None,  # type: ignore
            1280,
            720,
            reasons,
        )
        assert isinstance(comp, CompositionAnalysis)
        assert len(reasons) == 1
        assert "Composition analysis failed" in reasons[0]


# ---------------------------------------------------------------------------
# TestQwenVLReasoningStage
# ---------------------------------------------------------------------------


class TestQwenVLReasoningStage:
    """Rigorous verification of Stage 7 AI reasoning with Qwen3-VL and visual primacy."""

    def test_prompt_assembly_with_full_context(self) -> None:
        metadata = _make_metadata()
        ocr = _make_sample_ocr_result()
        faces = _make_sample_face_analysis()
        objects = _make_sample_objects()
        colors = _make_sample_color_profile()
        comp = _make_sample_composition()

        prompt = _prepare_reasoning_context(metadata, ocr, faces, objects, colors, comp)

        assert "10 Extreme Coding Challenges That Broke Me" in prompt
        assert "IMPOSSIBLE CODING CHALLENGE" in prompt
        assert "laptop" in prompt
        assert "Treat the following computer-vision findings as supporting evidence" in prompt
        assert "OUTPUT SCHEMA" in prompt

    def test_prompt_assembly_handles_missing_transcript_gracefully(self) -> None:
        metadata = _make_metadata(transcript=None)
        prompt = _prepare_reasoning_context(
            metadata,
            _make_sample_ocr_result(),
            _make_sample_face_analysis(),
            [],
            _make_sample_color_profile(),
            _make_sample_composition(),
        )
        assert "Transcript: Not available" in prompt

    def test_prompt_assembly_handles_missing_description_gracefully(self) -> None:
        metadata = _make_metadata(description=None)
        prompt = _prepare_reasoning_context(
            metadata,
            _make_sample_ocr_result(),
            _make_sample_face_analysis(),
            [],
            _make_sample_color_profile(),
            _make_sample_composition(),
        )
        assert "Description: Not available" in prompt

    @patch("thumbnail_intelligence._dispatch_ollama_request")
    def test_successful_ollama_response_hydrates_gemini_reasoning(
        self, mock_dispatch: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        mock_dispatch.return_value = {
            "ctr_potential_score": 0.88,
            "curiosity_gap_score": 0.79,
            "emotional_impact": "High tension and curiosity",
            "visual_storytelling_notes": "Bold expression with clear contrast.",
            "content_mismatch_detected": False,
            "mismatch_explanation": None,
            "strengths": ["Bold focal face", "High contrast"],
            "weaknesses": ["Typography slightly crowded"],
            "redesign_recommendations": ["Increase margin around headline text"],
            "elements_to_preserve": ["Creator facial expression"],
        }

        reasoning = _run_ai_reasoning(str(img_path), "test prompt")
        assert reasoning is not None
        assert isinstance(reasoning, GeminiReasoning)
        assert reasoning.ctr_potential_score == 0.88
        assert reasoning.curiosity_gap_score == 0.79
        assert reasoning.emotional_impact == "High tension and curiosity"
        assert reasoning.content_mismatch_detected is False
        assert reasoning.mismatch_explanation is None
        assert "Bold focal face" in reasoning.strengths
        assert "Creator facial expression" in reasoning.elements_to_preserve

    @patch("thumbnail_intelligence._dispatch_ollama_request")
    def test_score_clamping_enforces_unit_range(
        self, mock_dispatch: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        mock_dispatch.return_value = {
            "ctr_potential_score": 1.45,  # Above 1.0 -> clamp to 1.0
            "curiosity_gap_score": -0.25,  # Below 0.0 -> clamp to 0.0
            "emotional_impact": "Shock",
            "visual_storytelling_notes": "Notes",
            "content_mismatch_detected": True,
            "mismatch_explanation": "Exaggerated graphic",
            "strengths": [],
            "weaknesses": [],
            "redesign_recommendations": [],
            "elements_to_preserve": [],
        }

        reasoning = _run_ai_reasoning(str(img_path), "test prompt")
        assert reasoning is not None
        assert reasoning.ctr_potential_score == 1.0
        assert reasoning.curiosity_gap_score == 0.0
        assert reasoning.content_mismatch_detected is True
        assert reasoning.mismatch_explanation == "Exaggerated graphic"

    @patch("thumbnail_intelligence.time.sleep", return_value=None)
    @patch("thumbnail_intelligence.requests.post")
    def test_malformed_json_triggers_tenacity_retry(
        self, mock_post: MagicMock, mock_sleep: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")

        resp_bad = MagicMock()
        resp_bad.status_code = 200
        resp_bad.ok = True
        resp_bad.json.return_value = {"message": {"content": "INVALID NOT JSON {{"}}

        resp_good = MagicMock()
        resp_good.status_code = 200
        resp_good.ok = True
        resp_good.json.return_value = {
            "message": {
                "content": json.dumps(
                    {
                        "ctr_potential_score": 0.8,
                        "curiosity_gap_score": 0.8,
                        "emotional_impact": "Wonder",
                        "visual_storytelling_notes": "Story",
                        "content_mismatch_detected": False,
                    }
                )
            }
        }

        mock_post.side_effect = [resp_bad, resp_good]
        reasoning = _run_ai_reasoning(str(img_path), "test prompt")

        assert reasoning is not None
        assert reasoning.ctr_potential_score == 0.8
        assert mock_post.call_count == 2

    @patch("thumbnail_intelligence.time.sleep", return_value=None)
    @patch("thumbnail_intelligence.requests.post")
    def test_timeout_triggers_retry_and_degrades_to_none(
        self, mock_post: MagicMock, mock_sleep: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        import requests

        mock_post.side_effect = requests.Timeout("Connection timed out")

        reasons: list[str] = []
        reasoning = _run_ai_reasoning_safe(str(img_path), "test prompt", reasons)

        assert reasoning is None
        assert len(reasons) == 1
        assert "AI reasoning failed" in reasons[0]

    @patch("thumbnail_intelligence.time.sleep", return_value=None)
    @patch("thumbnail_intelligence.requests.post")
    def test_connection_error_degrades_to_none_with_partial_status(
        self, mock_post: MagicMock, mock_sleep: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        import requests

        mock_post.side_effect = requests.ConnectionError("Ollama daemon unreachable")

        reasons: list[str] = []
        reasoning = _run_ai_reasoning_safe(str(img_path), "test prompt", reasons)

        assert reasoning is None
        assert len(reasons) == 1
        assert "AI reasoning failed" in reasons[0]

    @patch("thumbnail_intelligence.requests.post")
    def test_http_404_model_not_found_fails_immediately_without_retry(
        self, mock_post: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        resp = MagicMock()
        resp.status_code = 404
        resp.ok = False
        mock_post.return_value = resp

        reasons: list[str] = []
        reasoning = _run_ai_reasoning_safe(str(img_path), "test prompt", reasons)

        assert reasoning is None
        assert mock_post.call_count == 1
        assert "not found (HTTP 404)" in reasons[0]

    @patch("thumbnail_intelligence.requests.post")
    def test_ollama_payload_includes_think_false_and_num_ctx(
        self, mock_post: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        resp = MagicMock()
        resp.status_code = 200
        resp.ok = True
        resp.json.return_value = {
            "message": {
                "content": json.dumps(
                    {
                        "ctr_potential_score": 0.85,
                        "curiosity_gap_score": 0.75,
                        "emotional_impact": "Curiosity",
                        "visual_storytelling_notes": "Good",
                        "content_mismatch_detected": False,
                    }
                )
            }
        }
        mock_post.return_value = resp

        reasoning = _run_ai_reasoning(str(img_path), "test prompt")
        assert reasoning is not None

        mock_post.assert_called_once()
        payload = mock_post.call_args[1]["json"]
        assert payload["think"] is False
        assert payload["format"] == "json"
        assert payload["stream"] is False
        assert payload["options"]["num_ctx"] == 4096
        assert payload["options"]["num_predict"] == 1024
        assert payload["options"]["temperature"] == 0.2

    @patch("thumbnail_intelligence.requests.post")
    def test_thinking_fallback_extracts_valid_json_when_content_empty(
        self, mock_post: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        resp = MagicMock()
        resp.status_code = 200
        resp.ok = True
        resp.json.return_value = {
            "message": {
                "content": "",
                "thinking": json.dumps(
                    {
                        "ctr_potential_score": 0.91,
                        "curiosity_gap_score": 0.82,
                        "emotional_impact": "Excitement",
                        "visual_storytelling_notes": "Dynamic composition with clear focal point.",
                        "content_mismatch_detected": False,
                        "mismatch_explanation": None,
                        "strengths": ["Clear typography", "Vibrant colors"],
                        "weaknesses": ["Slight clutter"],
                        "redesign_recommendations": ["Increase negative space"],
                        "elements_to_preserve": ["Focal face"],
                    }
                ),
            }
        }
        mock_post.return_value = resp

        reasoning = _run_ai_reasoning(str(img_path), "test prompt")
        assert reasoning is not None
        assert reasoning.ctr_potential_score == 0.91
        assert reasoning.curiosity_gap_score == 0.82
        assert reasoning.emotional_impact == "Excitement"
        assert "Clear typography" in reasoning.strengths
        assert "Focal face" in reasoning.elements_to_preserve

    @patch("thumbnail_intelligence.requests.post")
    def test_natural_language_thinking_rejected_when_content_empty(
        self, mock_post: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        resp = MagicMock()
        resp.status_code = 200
        resp.ok = True
        resp.json.return_value = {
            "message": {
                "content": "",
                "thinking": (
                    "The thumbnail features high emotional contrast and strong visual presence. "
                    "The creator's expression suggests surprise."
                ),
            }
        }
        mock_post.return_value = resp

        with pytest.raises(ReasoningMalformedResponseError, match="Failed to extract valid JSON"):
            _run_ai_reasoning(str(img_path), "test prompt")

    @patch("thumbnail_intelligence.requests.post")
    def test_thinking_fallback_when_content_contains_invalid_json(
        self, mock_post: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        resp = MagicMock()
        resp.status_code = 200
        resp.ok = True
        resp.json.return_value = {
            "message": {
                "content": "MALFORMED NOT JSON {",
                "thinking": json.dumps(
                    {
                        "ctr_potential_score": 0.77,
                        "curiosity_gap_score": 0.65,
                        "emotional_impact": "Intrigue",
                        "visual_storytelling_notes": "Strong focus",
                        "content_mismatch_detected": False,
                    }
                ),
            }
        }
        mock_post.return_value = resp

        reasoning = _run_ai_reasoning(str(img_path), "test prompt")
        assert reasoning is not None
        assert reasoning.ctr_potential_score == 0.77
        assert reasoning.curiosity_gap_score == 0.65
        assert reasoning.emotional_impact == "Intrigue"

    @patch("thumbnail_intelligence.requests.post")
    def test_neither_content_nor_thinking_valid_raises_malformed_error(
        self, mock_post: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        resp = MagicMock()
        resp.status_code = 200
        resp.ok = True
        resp.json.return_value = {
            "message": {
                "content": "NOT JSON A",
                "thinking": "NOT JSON B",
            }
        }
        mock_post.return_value = resp

        with pytest.raises(ReasoningMalformedResponseError, match="Failed to extract valid JSON"):
            _run_ai_reasoning(str(img_path), "test prompt")

    @patch("thumbnail_intelligence.requests.post")
    def test_raw_thinking_text_never_persisted_into_thumbnail_intelligence(
        self, mock_post: MagicMock, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "thumb.jpg")
        resp = MagicMock()
        resp.status_code = 200
        resp.ok = True
        resp.json.return_value = {
            "message": {
                "content": "",
                "thinking": json.dumps(
                    {
                        "ctr_potential_score": 0.88,
                        "curiosity_gap_score": 0.78,
                        "emotional_impact": "Curiosity",
                        "visual_storytelling_notes": "Visual narrative note",
                        "content_mismatch_detected": False,
                        "strengths": ["Bold contrast"],
                    }
                ),
            }
        }
        mock_post.return_value = resp

        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))
        with patch("thumbnail_intelligence._run_ocr_safe", return_value=_make_sample_ocr_result()):
            with patch("thumbnail_intelligence._run_face_analysis_safe", return_value=_make_sample_face_analysis()):
                with patch("thumbnail_intelligence._run_object_detection_safe", return_value=[]):
                    intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "success"
        assert intelligence.reasoning is not None
        assert intelligence.reasoning.ctr_potential_score == 0.88

        persisted_file = tmp_path / "analysis" / f"{VALID_VIDEO_ID}.json"
        assert persisted_file.exists()
        persisted_text = persisted_file.read_text(encoding="utf-8")
        assert "thinking" not in json.loads(persisted_text)["reasoning"]
        assert "<think>" not in persisted_text

    def test_json_extraction_from_markdown_fences_and_surrounding_text(self) -> None:
        # Standard clean JSON
        assert _extract_json_dict('{"a": 1}') == {"a": 1}

        # ```json code fence
        assert _extract_json_dict('```json\n{"b": 2}\n```') == {"b": 2}

        # ``` code fence
        assert _extract_json_dict('```\n{"c": 3}\n```') == {"c": 3}

        # Surrounding natural language
        assert _extract_json_dict('Here is the requested output:\n{"d": 4}\nHope this helps!') == {"d": 4}

        # Invalid JSON
        assert _extract_json_dict("Just plain text with no json") is None
        assert _extract_json_dict("{ invalid json syntax ") is None
        assert _extract_json_dict("") is None
        assert _extract_json_dict(None) is None  # type: ignore


# ---------------------------------------------------------------------------
# TestPipelineOrchestration
# ---------------------------------------------------------------------------


class TestPipelineOrchestration:
    """Rigorous verification of full pipeline orchestration, degradation, and safety boundary."""

    @patch("thumbnail_intelligence._run_ai_reasoning_safe")
    @patch("thumbnail_intelligence._run_object_detection_safe")
    @patch("thumbnail_intelligence._run_face_analysis_safe")
    @patch("thumbnail_intelligence._run_ocr_safe")
    def test_full_pipeline_success_produces_success_status(
        self,
        mock_ocr: MagicMock,
        mock_face: MagicMock,
        mock_obj: MagicMock,
        mock_reason: MagicMock,
        tmp_path: Path,
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "full_success.jpg")
        mock_ocr.return_value = _make_sample_ocr_result()
        mock_face.return_value = _make_sample_face_analysis()
        mock_obj.return_value = _make_sample_objects()
        mock_reason.return_value = GeminiReasoning(
            ctr_potential_score=0.85,
            curiosity_gap_score=0.75,
            emotional_impact="Curiosity",
            visual_storytelling_notes="Great visual tension",
            content_mismatch_detected=False,
            strengths=["Contrast"],
        )

        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))
        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "success"
        assert intelligence.partial_failure_reasons == []
        assert intelligence.error_message is None
        assert intelligence.reasoning is not None
        assert intelligence.total_duration_seconds >= 0.0
        assert intelligence.analyzed_at is not None

    @patch("thumbnail_intelligence._run_ocr_safe")
    @patch("thumbnail_intelligence._run_face_analysis_safe")
    @patch("thumbnail_intelligence._run_object_detection_safe")
    @patch("thumbnail_intelligence._run_ai_reasoning_safe")
    def test_full_pipeline_ocr_failure_produces_partial_status(
        self,
        mock_reason: MagicMock,
        mock_obj: MagicMock,
        mock_face: MagicMock,
        mock_ocr: MagicMock,
        tmp_path: Path,
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "ocr_fail.jpg")
        mock_face.return_value = _make_sample_face_analysis()
        mock_obj.return_value = _make_sample_objects()
        mock_reason.return_value = None

        def _fail_ocr(img, w, h, reasons):
            reasons.append("OCR engine failed: simulated easyocr crash")
            return OCRResult(engine_available=False)

        mock_ocr.side_effect = _fail_ocr

        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))
        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "partial"
        assert intelligence.ocr.engine_available is False
        assert any("OCR engine failed" in r for r in intelligence.partial_failure_reasons)

    @patch("thumbnail_intelligence._run_ocr_safe")
    @patch("thumbnail_intelligence._run_face_analysis_safe")
    @patch("thumbnail_intelligence._run_object_detection_safe")
    @patch("thumbnail_intelligence._run_ai_reasoning_safe")
    def test_full_pipeline_face_failure_produces_partial_status(
        self,
        mock_reason: MagicMock,
        mock_obj: MagicMock,
        mock_face: MagicMock,
        mock_ocr: MagicMock,
        tmp_path: Path,
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "face_fail.jpg")
        mock_ocr.return_value = _make_sample_ocr_result()
        mock_obj.return_value = _make_sample_objects()
        mock_reason.return_value = None

        def _fail_face(img, w, h, reasons):
            reasons.append("Face analysis failed: simulated insightface error")
            return FaceAnalysis(engine_available=False)

        mock_face.side_effect = _fail_face

        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))
        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "partial"
        assert intelligence.faces.engine_available is False
        assert any("Face analysis failed" in r for r in intelligence.partial_failure_reasons)

    @patch("thumbnail_intelligence._run_ocr_safe")
    @patch("thumbnail_intelligence._run_face_analysis_safe")
    @patch("thumbnail_intelligence._run_object_detection_safe")
    @patch("thumbnail_intelligence._run_ai_reasoning_safe")
    def test_full_pipeline_reasoning_failure_produces_partial_status(
        self,
        mock_reason: MagicMock,
        mock_obj: MagicMock,
        mock_face: MagicMock,
        mock_ocr: MagicMock,
        tmp_path: Path,
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "reason_fail.jpg")
        mock_ocr.return_value = _make_sample_ocr_result()
        mock_face.return_value = _make_sample_face_analysis()
        mock_obj.return_value = _make_sample_objects()

        def _fail_reason(p, prompt, reasons):
            reasons.append("AI reasoning failed: Ollama daemon connection error")
            return None

        mock_reason.side_effect = _fail_reason

        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))
        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "partial"
        assert intelligence.reasoning is None
        assert any("AI reasoning failed" in r for r in intelligence.partial_failure_reasons)

    def test_full_pipeline_validation_failure_produces_error_status(
        self, tmp_path: Path
    ) -> None:
        missing_path = tmp_path / "non_existent_thumb.jpg"
        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(missing_path))

        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "error"
        assert intelligence.error_message is not None
        assert "does not exist" in intelligence.error_message
        assert intelligence.reasoning is None

    @patch("thumbnail_intelligence._validate_and_open_image")
    def test_analyze_thumbnail_outer_safety_boundary_catches_unhandled_crash(
        self, mock_val: MagicMock, tmp_path: Path
    ) -> None:
        mock_val.side_effect = ZeroDivisionError("Unforeseen arithmetic crash in pipeline")

        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path="some_path.jpg")
        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "error"
        assert "Unhandled internal failure" in str(intelligence.error_message)

    def test_analyze_thumbnail_never_raises_on_any_internal_error(self) -> None:
        res = analyze_thumbnail(None)  # type: ignore
        assert res.status == "error"
        assert isinstance(res, ThumbnailIntelligence)

    def test_total_duration_and_analyzed_at_populated(self, tmp_path: Path) -> None:
        img_path = _make_valid_jpeg(tmp_path / "timed.jpg")
        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))

        with patch("thumbnail_intelligence._run_ai_reasoning_safe", return_value=None):
            with patch("thumbnail_intelligence._run_ocr_safe", return_value=OCRResult()):
                with patch("thumbnail_intelligence._run_face_analysis_safe", return_value=FaceAnalysis()):
                    with patch("thumbnail_intelligence._run_object_detection_safe", return_value=[]):
                        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.total_duration_seconds >= 0.0
        assert "T" in intelligence.analyzed_at

    @patch("thumbnail_intelligence._run_ai_reasoning_safe")
    @patch("thumbnail_intelligence._run_face_analysis_safe")
    @patch("thumbnail_intelligence._run_ocr_safe")
    def test_partial_failure_reasons_accumulates_all_substage_errors(
        self,
        mock_ocr: MagicMock,
        mock_face: MagicMock,
        mock_reason: MagicMock,
        tmp_path: Path,
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "multi_fail.jpg")

        def _fail_ocr(img, w, h, reasons):
            reasons.append("OCR failure")
            return OCRResult(engine_available=False)

        def _fail_face(img, w, h, reasons):
            reasons.append("Face failure")
            return FaceAnalysis(engine_available=False)

        def _fail_reason(p, prompt, reasons):
            reasons.append("Reasoning failure")
            return None

        mock_ocr.side_effect = _fail_ocr
        mock_face.side_effect = _fail_face
        mock_reason.side_effect = _fail_reason

        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))
        intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path / "analysis")

        assert intelligence.status == "partial"
        assert len(intelligence.partial_failure_reasons) == 3
        assert "OCR failure" in intelligence.partial_failure_reasons
        assert "Face failure" in intelligence.partial_failure_reasons
        assert "Reasoning failure" in intelligence.partial_failure_reasons


# ---------------------------------------------------------------------------
# TestPersistence
# ---------------------------------------------------------------------------


class TestPersistence:
    """Rigorous verification of atomic JSON persistence and cache loading."""

    def test_save_intelligence_writes_valid_json_atomically(self, tmp_path: Path) -> None:
        intelligence = ThumbnailIntelligence(
            video_id=VALID_VIDEO_ID,
            thumbnail_path=str(tmp_path / "thumb.jpg"),
            ocr=_make_sample_ocr_result(),
            faces=_make_sample_face_analysis(),
            objects=_make_sample_objects(),
            colors=_make_sample_color_profile(),
            composition=_make_sample_composition(),
            reasoning=None,
            status="success",
            analyzed_at="2026-08-11T12:00:00Z",
        )

        dest = save_intelligence(intelligence, analysis_dir=tmp_path)
        assert dest.exists()
        assert dest.name == f"{VALID_VIDEO_ID}.json"

        loaded = ThumbnailIntelligence.model_validate_json(dest.read_text(encoding="utf-8"))
        assert loaded.video_id == VALID_VIDEO_ID
        assert loaded.status == "success"

    def test_save_intelligence_cleans_up_tmp_on_oserror(self, tmp_path: Path) -> None:
        intelligence = ThumbnailIntelligence(
            video_id=VALID_VIDEO_ID,
            thumbnail_path="thumb.jpg",
            ocr=OCRResult(),
            faces=FaceAnalysis(),
            objects=[],
            colors=ColorProfile(),
            composition=CompositionAnalysis(),
            status="success",
            analyzed_at="2026-08-11T12:00:00Z",
        )

        with patch("pathlib.Path.replace", side_effect=OSError("Disk write protected")):
            with pytest.raises(AnalysisPersistenceError, match="Could not persist"):
                save_intelligence(intelligence, analysis_dir=tmp_path)

        tmp_file = tmp_path / f"{VALID_VIDEO_ID}.tmp"
        assert not tmp_file.exists()

    def test_load_cached_intelligence_hit_and_miss(self, tmp_path: Path) -> None:
        assert load_cached_intelligence(VALID_VIDEO_ID, analysis_dir=tmp_path) is None

        intel = ThumbnailIntelligence(
            video_id=VALID_VIDEO_ID,
            thumbnail_path="thumb.jpg",
            ocr=OCRResult(),
            faces=FaceAnalysis(),
            objects=[],
            colors=ColorProfile(),
            composition=CompositionAnalysis(),
            status="success",
            analyzed_at="2026-08-11T12:00:00Z",
        )
        save_intelligence(intel, analysis_dir=tmp_path)

        cached = load_cached_intelligence(VALID_VIDEO_ID, analysis_dir=tmp_path)
        assert cached is not None
        assert cached.video_id == VALID_VIDEO_ID

        corrupted_file = tmp_path / f"{VALID_VIDEO_ID}.json"
        corrupted_file.write_text("NOT VALID JSON", encoding="utf-8")
        assert load_cached_intelligence(VALID_VIDEO_ID, analysis_dir=tmp_path) is None

    def test_persistence_failure_does_not_invalidate_in_memory_result(
        self, tmp_path: Path
    ) -> None:
        img_path = _make_valid_jpeg(tmp_path / "valid.jpg")
        tdata = ThumbnailData(metadata=_make_metadata(), thumbnail_path=str(img_path))

        with patch(
            "thumbnail_intelligence.save_intelligence",
            side_effect=AnalysisPersistenceError("Read-only fs"),
        ):
            with patch("thumbnail_intelligence._run_ai_reasoning_safe", return_value=None):
                with patch("thumbnail_intelligence._run_ocr_safe", return_value=OCRResult()):
                    with patch("thumbnail_intelligence._run_face_analysis_safe", return_value=FaceAnalysis()):
                        with patch("thumbnail_intelligence._run_object_detection_safe", return_value=[]):
                            intelligence = analyze_thumbnail(tdata, analysis_dir=tmp_path)

        assert intelligence.status in ("success", "partial")
        assert intelligence.video_id == VALID_VIDEO_ID


# ---------------------------------------------------------------------------
# TestLiveIntegration (Optional Live External Test)
# ---------------------------------------------------------------------------


class TestLiveIntegration:
    """Live Ollama test; skipped during standard offline test runs."""

    @pytest.mark.integration
    def test_live_ollama_qwen_vl_inference(self, tmp_path: Path) -> None:
        img_path = _make_valid_jpeg(tmp_path / "live_test.jpg")
        metadata = _make_metadata()
        prompt = _prepare_reasoning_context(
            metadata,
            _make_sample_ocr_result(),
            _make_sample_face_analysis(),
            _make_sample_objects(),
            _make_sample_color_profile(),
            _make_sample_composition(),
        )

        reasoning = _run_ai_reasoning(str(img_path), prompt)
        assert reasoning is not None
        assert 0.0 <= reasoning.ctr_potential_score <= 1.0
