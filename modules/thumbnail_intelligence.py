"""
thumbnail_intelligence.py
=========================

Module 4 — Thumbnail Intelligence Engine for the AI Thumbnail Studio.

Responsibility
--------------
Receives a verified :class:`ThumbnailData` object produced by Module 3
(containing :class:`VideoMetadata` and the local thumbnail image path) and
executes a rigorous 7-stage multi-modal analysis pipeline:
  1. Image Validation (hard-gate; format, decodability, dimensions)
  2. OCR / Typography Detection (EasyOCR)
  3. Face Analysis (InsightFace buffalo_l)
  4. Object Detection (Ultralytics YOLOv11n)
  5. Color Analysis (Pillow + NumPy + colorsys)
  6. Composition Analysis (Rule of thirds, negative space, clutter, IoU balance)
  7. AI Vision-Language Reasoning (Ollama qwen3-vl:8b with visual primacy)

Produces a frozen :class:`ThumbnailIntelligence` report, persists it
atomically to ``data/analysis/{video_id}.json``, and returns it to the caller.

Public API
----------
- :func:`analyze_thumbnail`        — Primary entry point & outer safety boundary.
- :func:`save_intelligence`        — Atomic JSON persistence helper.
- :func:`load_cached_intelligence` — Read cached JSON intelligence report.
"""

from __future__ import annotations

import base64
import colorsys
import gc
import json
import math
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

import numpy as np
from PIL import Image, UnidentifiedImageError
import requests
from loguru import logger
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

# ---------------------------------------------------------------------------
# Project-level imports
# ---------------------------------------------------------------------------

_MODULES_DIR: Path = Path(__file__).resolve().parent
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

from config import (  # noqa: E402
    ANALYSIS_FILENAME_TEMPLATE,
    COLOR_PALETTE_SIZE,
    DEFAULT_ANALYSIS_DIR,
    DEFAULT_DEVICE,
    FACE_MIN_CONFIDENCE,
    FACE_MODEL_NAME,
    LOG_DIR,
    MODULE4_LOG_PATH,
    OCR_LANGUAGES,
    OCR_MIN_CONFIDENCE,
    OLLAMA_BASE_URL,
    OLLAMA_MAX_RETRY_ATTEMPTS,
    OLLAMA_MODEL,
    OLLAMA_RETRY_WAIT_MAX_SECONDS,
    OLLAMA_RETRY_WAIT_MIN_SECONDS,
    OLLAMA_TIMEOUT_SECONDS,
    REASONING_TRANSCRIPT_CHAR_LIMIT,
    THUMBNAIL_ACCEPTED_IMAGE_FORMATS,
    THUMBNAIL_MIN_FILE_SIZE_BYTES,
    YOLO_MIN_CONFIDENCE,
    YOLO_MODEL_NAME,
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

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_LOG_FORMAT: str = "{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {name} | {message}"


def _configure_logger() -> None:
    """Attach a rotating file sink for Module 4 to the Loguru logger."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.add(
        str(MODULE4_LOG_PATH),
        rotation="10 MB",
        retention="30 days",
        format=_LOG_FORMAT,
        level="DEBUG",
        enqueue=True,
    )


_configure_logger()

# ---------------------------------------------------------------------------
# Exception Hierarchy
# ---------------------------------------------------------------------------


class ThumbnailIntelligenceError(Exception):
    """Base exception for all internal errors in Module 4."""


class ImageValidationError(ThumbnailIntelligenceError):
    """Raised when the thumbnail image fails existence, format, or decode checks."""


class OCRError(ThumbnailIntelligenceError):
    """Raised on EasyOCR engine initialization or execution failure."""


class FaceAnalysisError(ThumbnailIntelligenceError):
    """Raised on InsightFace engine failure."""


class ObjectDetectionError(ThumbnailIntelligenceError):
    """Raised on YOLO model failure."""


class ColorAnalysisError(ThumbnailIntelligenceError):
    """Raised on color calculation or NumPy array transformation failure."""


class CompositionError(ThumbnailIntelligenceError):
    """Raised on geometric composition calculation failure."""


class ReasoningError(ThumbnailIntelligenceError):
    """Base exception for AI reasoning and Ollama communication failures."""


class ReasoningTimeoutError(ReasoningError):
    """Raised when Ollama request exceeds configured timeout."""


class ReasoningMalformedResponseError(ReasoningError):
    """Raised when Ollama returns non-JSON or schema-invalid output."""


class AnalysisPersistenceError(ThumbnailIntelligenceError):
    """Raised when the analysis report cannot be written to disk."""


# ---------------------------------------------------------------------------
# Resource & GPU Memory Management
# ---------------------------------------------------------------------------


def _resolve_device() -> str:
    """Resolve compute device string ('cuda' or fallback 'cpu')."""
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return DEFAULT_DEVICE


def _release_gpu_memory() -> None:
    """Evict intermediate PyTorch and CUDA cached allocations."""
    try:
        import gc
        import torch

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            if hasattr(torch.cuda, "ipc_collect"):
                torch.cuda.ipc_collect()
    except Exception as exc:
        logger.debug("GPU memory cleanup skipped or non-fatal: {exc}", exc=str(exc))


# ---------------------------------------------------------------------------
# Lazy Singleton Model Loaders
# ---------------------------------------------------------------------------

_ocr_reader: Any = None
_face_app: Any = None
_yolo_model: Any = None


def _get_ocr_reader() -> Any:
    """Lazily load and return the EasyOCR Reader instance."""
    global _ocr_reader
    if _ocr_reader is None:
        import easyocr

        device = _resolve_device()
        use_gpu = device == "cuda"
        _ocr_reader = easyocr.Reader(OCR_LANGUAGES, gpu=use_gpu)
    return _ocr_reader


def _get_face_app() -> Any:
    """Lazily load and return the InsightFace FaceAnalysis application."""
    global _face_app
    if _face_app is None:
        import insightface

        device = _resolve_device()
        providers = (
            ["CUDAExecutionProvider", "CPUExecutionProvider"]
            if device == "cuda"
            else ["CPUExecutionProvider"]
        )
        _face_app = insightface.app.FaceAnalysis(
            name=FACE_MODEL_NAME,
            providers=providers,
        )
        _face_app.prepare(ctx_id=0 if device == "cuda" else -1, det_size=(640, 640))
    return _face_app


def _get_yolo_model() -> Any:
    """Lazily load and return the Ultralytics YOLO model instance."""
    global _yolo_model
    if _yolo_model is None:
        from ultralytics import YOLO

        _yolo_model = YOLO(YOLO_MODEL_NAME)
    return _yolo_model


# ---------------------------------------------------------------------------
# Stage 1: Image Validation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ImageContext:
    image: Image.Image
    width: int
    height: int
    file_size_bytes: int
    format: str
    aspect_ratio: float


def _validate_and_open_image(thumbnail_path: str | Path) -> _ImageContext:
    """
    Validate thumbnail existence, format, byte size, and decode integrity.

    Raises:
        ImageValidationError: If the file is missing, empty, corrupt, or unsupported.
    """
    if not thumbnail_path or not str(thumbnail_path).strip():
        raise ImageValidationError("Thumbnail path is empty or blank")

    p = Path(thumbnail_path)
    if not p.exists() or not p.is_file():
        raise ImageValidationError(f"Thumbnail file does not exist: {thumbnail_path}")

    try:
        size = p.stat().st_size
    except OSError as exc:
        raise ImageValidationError(f"Could not read thumbnail metadata: {exc}") from exc

    if size < THUMBNAIL_MIN_FILE_SIZE_BYTES:
        raise ImageValidationError(
            f"Thumbnail file size ({size} bytes) is below minimum threshold ({THUMBNAIL_MIN_FILE_SIZE_BYTES} bytes)"
        )

    try:
        with Image.open(p) as raw_img:
            fmt = raw_img.format
            if not fmt or fmt.upper() not in THUMBNAIL_ACCEPTED_IMAGE_FORMATS:
                raise ImageValidationError(
                    f"Unsupported image format '{fmt}'. Accepted formats: {sorted(THUMBNAIL_ACCEPTED_IMAGE_FORMATS)}"
                )
            raw_img.load()
            w, h = raw_img.size
            if w <= 0 or h <= 0:
                raise ImageValidationError(f"Invalid image dimensions: {w}x{h}")
            if w < 64 or h < 64:
                raise ImageValidationError(f"Image dimensions ({w}x{h}) below minimum threshold (64x64)")

            rgb_image = raw_img.convert("RGB")
            aspect_ratio = round(w / h, 4)

            return _ImageContext(
                image=rgb_image,
                width=w,
                height=h,
                file_size_bytes=size,
                format=fmt.upper(),
                aspect_ratio=aspect_ratio,
            )
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError(f"Corrupt or unreadable image file '{thumbnail_path}': {exc}") from exc


# ---------------------------------------------------------------------------
# Stage 2: OCR / Text Detection
# ---------------------------------------------------------------------------


def _run_ocr(image_rgb: np.ndarray, width: int, height: int) -> OCRResult:
    """Execute EasyOCR text detection on an RGB image array."""
    start_time = time.perf_counter()
    reader = _get_ocr_reader()
    raw_results = reader.readtext(image_rgb)

    regions: list[TextRegion] = []
    for item in raw_results:
        if len(item) < 3:
            continue
        polygon, text, conf = item[0], item[1], item[2]
        confidence = float(conf)
        if confidence < OCR_MIN_CONFIDENCE:
            continue

        clean_text = str(text).strip()
        if not clean_text:
            continue

        x_coords = [float(pt[0]) for pt in polygon]
        y_coords = [float(pt[1]) for pt in polygon]
        x_min = max(0.0, min(1.0, min(x_coords) / width))
        y_min = max(0.0, min(1.0, min(y_coords) / height))
        x_max = max(0.0, min(1.0, max(x_coords) / width))
        y_max = max(0.0, min(1.0, max(y_coords) / height))

        bbox = BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)
        regions.append(TextRegion(text=clean_text, confidence=round(confidence, 4), bbox=bbox))

    # Sort regions in reading order: top-to-bottom, left-to-right
    regions.sort(key=lambda r: (round(r.bbox.y_min, 2), round(r.bbox.x_min, 2)))

    visible_text = " ".join(r.text for r in regions)
    word_count = len(visible_text.split()) if visible_text else 0
    average_confidence = (
        round(sum(r.confidence for r in regions) / len(regions), 4) if regions else 0.0
    )

    # Compute non-overlapping coverage ratio using an occupancy grid
    grid = np.zeros((72, 128), dtype=bool)
    for r in regions:
        gx1 = int(round(r.bbox.x_min * 128))
        gx2 = max(gx1 + 1, int(round(r.bbox.x_max * 128)))
        gy1 = int(round(r.bbox.y_min * 72))
        gy2 = max(gy1 + 1, int(round(r.bbox.y_max * 72)))
        grid[gy1:gy2, gx1:gx2] = True
    text_coverage_ratio = round(float(np.mean(grid)), 4)

    duration_seconds = round(time.perf_counter() - start_time, 4)
    return OCRResult(
        visible_text=visible_text,
        text_regions=regions,
        word_count=word_count,
        text_coverage_ratio=text_coverage_ratio,
        average_confidence=average_confidence,
        engine_available=True,
        duration_seconds=duration_seconds,
    )


def _run_ocr_safe(
    image_rgb: np.ndarray,
    width: int,
    height: int,
    partial_failure_reasons: list[str],
) -> OCRResult:
    """Safe wrapper for Stage 2 (OCR). Returns safe default on failure."""
    start_time = time.perf_counter()
    try:
        return _run_ocr(image_rgb, width, height)
    except Exception as exc:
        duration = round(time.perf_counter() - start_time, 4)
        msg = f"OCR engine failed: {exc}"
        logger.warning(msg)
        partial_failure_reasons.append(msg)
        return OCRResult(engine_available=False, duration_seconds=duration)


# ---------------------------------------------------------------------------
# Stage 3: Face Analysis
# ---------------------------------------------------------------------------


def _run_face_analysis(image_bgr: np.ndarray, width: int, height: int) -> FaceAnalysis:
    """Execute InsightFace face detection and analysis on a BGR image array."""
    start_time = time.perf_counter()
    app = _get_face_app()
    raw_faces = app.get(image_bgr)

    faces: list[FaceDetail] = []
    face_areas: list[float] = []

    for face in raw_faces:
        det_score = float(getattr(face, "det_score", 0.0))
        if det_score < FACE_MIN_CONFIDENCE:
            continue

        raw_bbox = getattr(face, "bbox", None)
        if raw_bbox is None or len(raw_bbox) < 4:
            continue

        x_min = max(0.0, min(1.0, float(raw_bbox[0]) / width))
        y_min = max(0.0, min(1.0, float(raw_bbox[1]) / height))
        x_max = max(0.0, min(1.0, float(raw_bbox[2]) / width))
        y_max = max(0.0, min(1.0, float(raw_bbox[3]) / height))
        bbox = BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)

        area = (x_max - x_min) * (y_max - y_min)
        face_areas.append(area)

        center_x = (x_min + x_max) / 2.0
        if center_x < 1 / 3:
            position_label = "left-third"
        elif center_x > 2 / 3:
            position_label = "right-third"
        else:
            position_label = "center"

        # Head pose estimation from landmarks / pose vector
        head_pose: Optional[str] = None
        pose = getattr(face, "pose", None)
        if pose is not None and len(pose) >= 3:
            try:
                pitch, yaw, roll = float(pose[0]), float(pose[1]), float(pose[2])
                if abs(yaw) > 30.0:
                    head_pose = "profile"
                elif abs(roll) > 20.0 or abs(pitch) > 25.0:
                    head_pose = "tilted"
                else:
                    head_pose = "frontal"
            except Exception:
                head_pose = None

        faces.append(
            FaceDetail(
                bbox=bbox,
                detection_confidence=round(det_score, 4),
                is_largest=False,
                emotion=None,
                emotion_confidence=None,
                smile_detected=None,
                eye_direction=None,
                head_pose=head_pose,
                position_label=position_label,
            )
        )

    # Sort faces largest-first
    if faces:
        sorted_indices = sorted(range(len(faces)), key=lambda i: face_areas[i], reverse=True)
        sorted_faces: list[FaceDetail] = []
        for rank, idx in enumerate(sorted_indices):
            orig = faces[idx]
            sorted_faces.append(
                FaceDetail(
                    bbox=orig.bbox,
                    detection_confidence=orig.detection_confidence,
                    is_largest=(rank == 0),
                    emotion=None,
                    emotion_confidence=None,
                    smile_detected=None,
                    eye_direction=None,
                    head_pose=orig.head_pose,
                    position_label=orig.position_label,
                )
            )
        faces = sorted_faces

    duration_seconds = round(time.perf_counter() - start_time, 4)
    return FaceAnalysis(
        face_count=len(faces),
        faces=faces,
        has_face=len(faces) > 0,
        engine_available=True,
        duration_seconds=duration_seconds,
    )


def _run_face_analysis_safe(
    image_bgr: np.ndarray,
    width: int,
    height: int,
    partial_failure_reasons: list[str],
) -> FaceAnalysis:
    """Safe wrapper for Stage 3 (Face Analysis). Returns safe default on failure."""
    start_time = time.perf_counter()
    try:
        return _run_face_analysis(image_bgr, width, height)
    except Exception as exc:
        duration = round(time.perf_counter() - start_time, 4)
        msg = f"Face analysis failed: {exc}"
        logger.warning(msg)
        partial_failure_reasons.append(msg)
        return FaceAnalysis(engine_available=False, duration_seconds=duration)


# ---------------------------------------------------------------------------
# Stage 4: Object Detection
# ---------------------------------------------------------------------------


def _run_object_detection(
    image_rgb: np.ndarray,
    width: int,
    height: int,
) -> list[DetectedObject]:
    """Execute YOLO object detection on an RGB image array."""
    model = _get_yolo_model()
    results = model.predict(image_rgb, conf=YOLO_MIN_CONFIDENCE, verbose=False)

    detected_objects: list[DetectedObject] = []
    for res in results:
        boxes = getattr(res, "boxes", [])
        names = getattr(res, "names", {})
        for box in boxes:
            try:
                xyxy = box.xyxy[0].tolist()
                conf = float(box.conf[0])
                cls_id = int(box.cls[0])
                label = str(names.get(cls_id, cls_id))

                x_min = max(0.0, min(1.0, float(xyxy[0]) / width))
                y_min = max(0.0, min(1.0, float(xyxy[1]) / height))
                x_max = max(0.0, min(1.0, float(xyxy[2]) / width))
                y_max = max(0.0, min(1.0, float(xyxy[3]) / height))

                detected_objects.append(
                    DetectedObject(
                        label=label,
                        confidence=round(conf, 4),
                        bbox=BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max),
                    )
                )
            except Exception as exc:
                logger.debug("Failed to parse YOLO detection box: {exc}", exc=str(exc))

    detected_objects.sort(key=lambda o: o.confidence, reverse=True)
    return detected_objects


def _run_object_detection_safe(
    image_rgb: np.ndarray,
    width: int,
    height: int,
    partial_failure_reasons: list[str],
) -> list[DetectedObject]:
    """Safe wrapper for Stage 4 (Object Detection). Returns empty list on failure."""
    try:
        return _run_object_detection(image_rgb, width, height)
    except Exception as exc:
        msg = f"Object detection failed: {exc}"
        logger.warning(msg)
        partial_failure_reasons.append(msg)
        return []


# ---------------------------------------------------------------------------
# Stage 5: Color Analysis
# ---------------------------------------------------------------------------


def _run_color_analysis(image: Image.Image) -> ColorProfile:
    """Extract dominant palette, brightness, contrast, saturation, temperature, and harmony."""
    start_time = time.perf_counter()

    small_img = image.resize((160, 90), Image.Resampling.NEAREST)
    rgb_arr = np.array(small_img.convert("RGB"), dtype=np.float32)

    # 1. Dominant palette extraction via adaptive quantization
    quantized = small_img.quantize(colors=COLOR_PALETTE_SIZE, method=Image.Quantize.MEDIANCUT)
    raw_palette = quantized.getpalette() or []
    palette_bytes = raw_palette[: COLOR_PALETTE_SIZE * 3]

    pixel_counts = np.bincount(np.array(quantized).flatten(), minlength=COLOR_PALETTE_SIZE)
    # Only keep indices that actually have non-zero pixels
    valid_indices = [idx for idx in np.argsort(pixel_counts)[::-1] if pixel_counts[idx] > 0]
    if not valid_indices:
        valid_indices = list(range(min(COLOR_PALETTE_SIZE, len(palette_bytes) // 3)))

    dominant_colors: list[str] = []
    hues_info: list[tuple[float, float, float]] = []

    for idx in valid_indices[:COLOR_PALETTE_SIZE]:
        if idx * 3 + 2 < len(palette_bytes):
            r = palette_bytes[idx * 3]
            g = palette_bytes[idx * 3 + 1]
            b = palette_bytes[idx * 3 + 2]
            dominant_colors.append(f"#{r:02x}{g:02x}{b:02x}")
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            hues_info.append((h * 360.0, s, v))

    # 2. Perceptual luminance (ITU-R BT.601)
    luminance = 0.299 * rgb_arr[:, :, 0] + 0.587 * rgb_arr[:, :, 1] + 0.114 * rgb_arr[:, :, 2]
    mean_lum = float(np.mean(luminance))
    brightness = round(float(np.clip(mean_lum / 255.0, 0.0, 1.0)), 4)

    # 3. Contrast (normalized standard deviation of luminance)
    std_lum = float(np.std(luminance))
    contrast = round(float(np.clip(std_lum / 128.0, 0.0, 1.0)), 4)

    # 4. Saturation
    rgb_norm = rgb_arr / 255.0
    c_max = np.max(rgb_norm, axis=2)
    c_min = np.min(rgb_norm, axis=2)
    delta = c_max - c_min
    sat_map = np.where(c_max > 0, delta / c_max, 0.0)
    saturation = round(float(np.clip(np.mean(sat_map), 0.0, 1.0)), 4)

    # 5. Color temperature (warm, cool, neutral)
    if saturation < 0.15:
        warm_or_cool: Literal["warm", "cool", "neutral"] = "neutral"
    else:
        warm_weight = 0.0
        cool_weight = 0.0
        for h_deg, s_val, v_val in hues_info:
            if s_val < 0.15:
                continue
            weight = s_val * v_val
            if (0.0 <= h_deg <= 60.0) or (300.0 <= h_deg <= 360.0):
                warm_weight += weight
            elif 180.0 <= h_deg < 300.0:
                cool_weight += weight

        if warm_weight > cool_weight * 1.2:
            warm_or_cool = "warm"
        elif cool_weight > warm_weight * 1.2:
            warm_or_cool = "cool"
        else:
            warm_or_cool = "neutral"

    # 6. Harmony score (angular cohesion on 360-degree color wheel)
    sat_hues = [h_deg for h_deg, s_val, _ in hues_info if s_val >= 0.10]
    if len(sat_hues) >= 2:
        angles = [math.radians(a) for a in sat_hues]
        mean_cos = sum(math.cos(a) for a in angles) / len(angles)
        mean_sin = sum(math.sin(a) for a in angles) / len(angles)
        r_len = math.sqrt(mean_cos**2 + mean_sin**2)
        harmony_score = round(float(np.clip(r_len, 0.0, 1.0)), 4)
    else:
        harmony_score = 1.0

    duration_seconds = round(time.perf_counter() - start_time, 4)
    return ColorProfile(
        dominant_colors=dominant_colors,
        brightness=brightness,
        contrast=contrast,
        saturation=saturation,
        warm_or_cool=warm_or_cool,
        harmony_score=harmony_score,
        duration_seconds=duration_seconds,
    )


def _run_color_analysis_safe(
    image: Image.Image,
    partial_failure_reasons: list[str],
) -> ColorProfile:
    """Safe wrapper for Stage 5 (Color Analysis). Returns default on failure."""
    start_time = time.perf_counter()
    try:
        return _run_color_analysis(image)
    except Exception as exc:
        duration = round(time.perf_counter() - start_time, 4)
        msg = f"Color analysis failed: {exc}"
        logger.warning(msg)
        partial_failure_reasons.append(msg)
        return ColorProfile(duration_seconds=duration)


# ---------------------------------------------------------------------------
# Stage 6: Composition Analysis
# ---------------------------------------------------------------------------


def _run_composition_analysis(
    ocr: OCRResult,
    faces: FaceAnalysis,
    objects: list[DetectedObject],
    image_gray: np.ndarray,
    width: int,
    height: int,
) -> CompositionAnalysis:
    """Calculate geometric composition, rule of thirds, clutter, balance, and IoU overlap."""
    start_time = time.perf_counter()

    # 1. Primary Subject Resolution
    primary_bbox: Optional[BoundingBox] = None
    if faces.faces:
        largest_face = next((f for f in faces.faces if f.is_largest), faces.faces[0])
        primary_bbox = largest_face.bbox
    elif objects:
        largest_obj = max(
            objects,
            key=lambda o: (o.bbox.x_max - o.bbox.x_min) * (o.bbox.y_max - o.bbox.y_min),
        )
        primary_bbox = largest_obj.bbox

    # 2. Rule of Thirds & Subject Placement
    if primary_bbox is not None:
        cx = (primary_bbox.x_min + primary_bbox.x_max) / 2.0
        cy = (primary_bbox.y_min + primary_bbox.y_max) / 2.0
        grid_intersections = [(1 / 3, 1 / 3), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 2 / 3)]
        min_dist = min(
            math.sqrt((cx - px) ** 2 + (cy - py) ** 2) for px, py in grid_intersections
        )
        # Max theoretical distance in unit square to nearest third is ~0.4714
        rot_score = max(0.0, min(1.0, 1.0 - (min_dist / 0.4714)))
        rule_of_thirds_score = round(rot_score, 4)

        if cx < 1 / 3:
            subject_placement = "left-third"
        elif cx > 2 / 3:
            subject_placement = "right-third"
        else:
            subject_placement = "center"
    else:
        rule_of_thirds_score = 0.0
        subject_placement = "none-detected"

    # 3. Spatial Occupancy Grid (128x72)
    grid = np.zeros((72, 128), dtype=bool)

    def _mark_box(b: BoundingBox) -> None:
        gx1 = int(round(b.x_min * 128))
        gx2 = max(gx1 + 1, int(round(b.x_max * 128)))
        gy1 = int(round(b.y_min * 72))
        gy2 = max(gy1 + 1, int(round(b.y_max * 72)))
        grid[gy1:gy2, gx1:gx2] = True

    for face in faces.faces:
        _mark_box(face.bbox)
    for obj in objects:
        _mark_box(obj.bbox)
    for region in ocr.text_regions:
        _mark_box(region.bbox)

    occupied_ratio = float(np.mean(grid))
    negative_space_ratio = round(float(np.clip(1.0 - occupied_ratio, 0.0, 1.0)), 4)

    # 4. Clutter Score
    total_elements = len(faces.faces) + len(objects) + len(ocr.text_regions)
    element_density = min(1.0, total_elements / 10.0)
    clutter_score = round(float(np.clip(0.5 * occupied_ratio + 0.5 * element_density, 0.0, 1.0)), 4)

    # 5. Visual Hierarchy Score
    if primary_bbox is not None:
        subject_area = (primary_bbox.x_max - primary_bbox.x_min) * (
            primary_bbox.y_max - primary_bbox.y_min
        )
        if occupied_ratio > 0.0:
            hierarchy_ratio = subject_area / occupied_ratio
            visual_hierarchy_score = round(float(np.clip(hierarchy_ratio, 0.0, 1.0)), 4)
        else:
            visual_hierarchy_score = round(float(np.clip(subject_area, 0.0, 1.0)), 4)
    else:
        visual_hierarchy_score = 0.0

    # 6. Text Overlaps Subject (IoU)
    text_overlaps_subject = False
    if primary_bbox is not None and ocr.text_regions:
        sb = primary_bbox
        s_area = (sb.x_max - sb.x_min) * (sb.y_max - sb.y_min)
        for tr in ocr.text_regions:
            tb = tr.bbox
            ix_min = max(tb.x_min, sb.x_min)
            iy_min = max(tb.y_min, sb.y_min)
            ix_max = min(tb.x_max, sb.x_max)
            iy_max = min(tb.y_max, sb.y_max)
            iw = max(0.0, ix_max - ix_min)
            ih = max(0.0, iy_max - iy_min)
            inter_area = iw * ih
            t_area = (tb.x_max - tb.x_min) * (tb.y_max - tb.y_min)
            union_area = t_area + s_area - inter_area
            iou = inter_area / union_area if union_area > 0 else 0.0
            if iou > 0.01:
                text_overlaps_subject = True
                break

    # 7. Balance Score (Left vs Right Visual Weight)
    left_weight = float(np.sum(grid[:, :64]))
    right_weight = float(np.sum(grid[:, 64:]))
    total_weight = left_weight + right_weight
    if total_weight > 0.0:
        balance = 1.0 - (abs(left_weight - right_weight) / total_weight)
        balance_score = round(float(np.clip(balance, 0.0, 1.0)), 4)
    else:
        balance_score = 1.0

    # 8. Structural Symmetry Score
    try:
        small_gray = np.array(
            Image.fromarray(image_gray).resize((128, 72), Image.Resampling.BILINEAR),
            dtype=np.float32,
        )
        left_half = small_gray[:, :64]
        right_half_flipped = np.fliplr(small_gray[:, 64:])
        diff = np.abs(left_half - right_half_flipped) / 255.0
        symm = 1.0 - float(np.mean(diff))
        symmetry_score = round(float(np.clip(symm, 0.0, 1.0)), 4)
    except Exception:
        symmetry_score = 0.5

    duration_seconds = round(time.perf_counter() - start_time, 4)
    return CompositionAnalysis(
        rule_of_thirds_score=rule_of_thirds_score,
        subject_placement=subject_placement,
        negative_space_ratio=negative_space_ratio,
        clutter_score=clutter_score,
        visual_hierarchy_score=visual_hierarchy_score,
        text_overlaps_subject=text_overlaps_subject,
        balance_score=balance_score,
        symmetry_score=symmetry_score,
        duration_seconds=duration_seconds,
    )


def _run_composition_analysis_safe(
    ocr: OCRResult,
    faces: FaceAnalysis,
    objects: list[DetectedObject],
    image_gray: np.ndarray,
    width: int,
    height: int,
    partial_failure_reasons: list[str],
) -> CompositionAnalysis:
    """Safe wrapper for Stage 6 (Composition Analysis). Returns safe default on failure."""
    start_time = time.perf_counter()
    try:
        return _run_composition_analysis(ocr, faces, objects, image_gray, width, height)
    except Exception as exc:
        duration = round(time.perf_counter() - start_time, 4)
        msg = f"Composition analysis failed: {exc}"
        logger.warning(msg)
        partial_failure_reasons.append(msg)
        return CompositionAnalysis(duration_seconds=duration)


# ---------------------------------------------------------------------------
# Stage 7: AI Vision-Language Reasoning (Ollama / Qwen3-VL)
# ---------------------------------------------------------------------------


def _prepare_reasoning_context(
    metadata: VideoMetadata,
    ocr: OCRResult,
    faces: FaceAnalysis,
    objects: list[DetectedObject],
    colors: ColorProfile,
    composition: CompositionAnalysis,
) -> str:
    """Assemble the structured multi-modal reasoning prompt with visual primacy directive."""
    title = metadata.title if metadata and metadata.title else "Not available"
    description = metadata.description if metadata and metadata.description else "Not available"
    if description != "Not available" and len(description) > 500:
        description_snippet = description[:500] + "..."
    else:
        description_snippet = description

    transcript = metadata.transcript if metadata and metadata.transcript else "Not available"
    if transcript != "Not available" and len(transcript) > REASONING_TRANSCRIPT_CHAR_LIMIT:
        transcript_snippet = (
            transcript[:REASONING_TRANSCRIPT_CHAR_LIMIT] + "... [truncated]"
        )
    else:
        transcript_snippet = transcript

    categories = (
        ", ".join(metadata.categories) if (metadata and metadata.categories) else "Not available"
    )

    ocr_text = ocr.visible_text if ocr.visible_text else "None detected"
    ocr_conf = f"{ocr.average_confidence:.2f}"
    ocr_coverage = f"{ocr.text_coverage_ratio * 100:.1f}"

    face_count = faces.face_count
    if faces.faces:
        primary_face = next((f for f in faces.faces if f.is_largest), faces.faces[0])
        primary_face_pos = primary_face.position_label
        primary_face_pose = primary_face.head_pose or "unknown"
    else:
        primary_face_pos = "none"
        primary_face_pose = "none"

    object_labels = (
        ", ".join([f"{o.label} ({o.confidence:.2f})" for o in objects])
        if objects
        else "None detected"
    )
    dominant_colors = ", ".join(colors.dominant_colors) if colors.dominant_colors else "None"

    return f"""You are an elite YouTube thumbnail strategist and visual intelligence analyst.
Analyze the provided thumbnail image in conjunction with the supporting video metadata and deterministic computer-vision analysis.

=== VIDEO CONTEXT ===
Title: {title}
Description: {description_snippet}
Transcript: {transcript_snippet}
Categories: {categories}

=== SUPPORTING COMPUTER-VISION EVIDENCE ===
[NOTE: Treat the following computer-vision findings as supporting evidence. Verify claims against your direct visual observation of the thumbnail. If CV findings conflict with what you visually observe, prioritize the visual evidence and explain the discrepancy.]
- Visible Text (OCR): "{ocr_text}" (Confidence: {ocr_conf}, Coverage: {ocr_coverage}%)
- Faces Detected: {face_count} (Primary Face Position: {primary_face_pos}, Head Pose: {primary_face_pose})
- Objects Detected: {object_labels}
- Color Profile: Dominant={dominant_colors}, Brightness={colors.brightness:.2f}, Contrast={colors.contrast:.2f}, Saturation={colors.saturation:.2f}, Temp={colors.warm_or_cool}, Harmony={colors.harmony_score:.2f}
- Composition: Subject={composition.subject_placement}, RuleOfThirds={composition.rule_of_thirds_score:.2f}, NegativeSpace={composition.negative_space_ratio * 100:.1f}%, Clutter={composition.clutter_score:.2f}, TextOverlapsSubject={composition.text_overlaps_subject}

=== REQUIRED EVALUATION TASKS ===
1. Click-Through Potential (0.0 to 1.0): Evaluate visual punch, clarity at mobile scale, and curiosity generation.
2. Curiosity Gap (0.0 to 1.0): Assess how effectively the thumbnail creates an unanswered question that demands a click.
3. Emotional Impact: Identify the dominant viewer emotion conveyed.
4. Visual Storytelling: Explain how the visual composition communicates narrative tension or value.
5. Content Mismatch: Compare visual promises against the actual video title, description, and transcript. Detect clickbait or narrative disconnect.
6. Strengths & Weaknesses: Detail specific visual strengths and deficiencies.
7. Redesign Recommendations: Provide concrete, actionable visual adjustments for Module 5.
8. Elements to Preserve: Identify high-performing visual assets that must survive any redesign.

=== OUTPUT SCHEMA ===
You MUST respond with a single, valid JSON object matching this exact structure:
{{
  "ctr_potential_score": float,         // Range 0.0 to 1.0
  "curiosity_gap_score": float,         // Range 0.0 to 1.0
  "emotional_impact": string,           // Concise emotion phrase
  "visual_storytelling_notes": string,  // Analytical paragraph
  "content_mismatch_detected": bool,   // true if visual diverges from video context
  "mismatch_explanation": string|null,  // Detailed explanation or null
  "strengths": [string],                // Array of strengths
  "weaknesses": [string],               // Array of weaknesses
  "redesign_recommendations": [string], // Concrete recommendations
  "elements_to_preserve": [string]      // Elements that should remain
}}"""


def _extract_json_dict(raw_text: str) -> Optional[dict[str, Any]]:
    """
    Safely extract and parse a JSON dictionary from candidate text.

    Handles markdown code fences (```json ... ``` or ``` ... ```) and
    surrounding text by finding outer braces '{' and '}'.
    Returns None if text does not contain a valid JSON dictionary.
    """
    if not raw_text or not isinstance(raw_text, str):
        return None

    clean_content = raw_text.strip()
    if clean_content.startswith("```json"):
        clean_content = clean_content[7:]
    elif clean_content.startswith("```"):
        clean_content = clean_content[3:]
    if clean_content.endswith("```"):
        clean_content = clean_content[:-3]
    clean_content = clean_content.strip()

    # First attempt direct parse
    try:
        parsed = json.loads(clean_content)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    # If direct parse failed, attempt to locate outermost JSON object braces
    start_idx = clean_content.find("{")
    end_idx = clean_content.rfind("}")
    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        bracketed = clean_content[start_idx : end_idx + 1]
        try:
            parsed = json.loads(bracketed)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    return None


def _before_sleep_log(retry_state: RetryCallState) -> None:
    """Log retries for Ollama HTTP communication."""
    logger.warning(
        "Retrying Ollama reasoning call: attempt={attempt}, next_wait={wait:.2f}s, exc={exc}",
        attempt=retry_state.attempt_number,
        wait=retry_state.next_action.sleep if retry_state.next_action else 0.0,
        exc=str(retry_state.outcome.exception()) if retry_state.outcome else "unknown",
    )


@retry(
    stop=stop_after_attempt(OLLAMA_MAX_RETRY_ATTEMPTS),
    wait=wait_exponential(
        min=OLLAMA_RETRY_WAIT_MIN_SECONDS,
        max=OLLAMA_RETRY_WAIT_MAX_SECONDS,
    ),
    retry=retry_if_exception_type(
        (requests.ConnectionError, requests.Timeout, ReasoningMalformedResponseError)
    ),
    before_sleep=_before_sleep_log,
    reraise=True,
)
def _dispatch_ollama_request(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    """Execute HTTP POST to Ollama API and parse JSON response with transient retry logic."""
    try:
        response = requests.post(url, json=payload, timeout=timeout)
    except requests.Timeout as exc:
        raise ReasoningTimeoutError(f"Ollama request timed out after {timeout}s") from exc
    except requests.ConnectionError as exc:
        raise ReasoningError(f"Ollama connection error: {exc}") from exc
    except requests.RequestException as exc:
        raise ReasoningError(f"Ollama request failed: {exc}") from exc

    if response.status_code == 404:
        raise ReasoningError(
            f"Ollama model '{payload.get('model')}' not found (HTTP 404). Pull using: ollama pull {payload.get('model')}"
        )
    if not response.ok:
        raise ReasoningError(f"Ollama returned HTTP status {response.status_code}: {response.text}")

    try:
        data = response.json()
    except Exception as exc:
        raise ReasoningMalformedResponseError(
            f"Invalid JSON received from Ollama endpoint: {exc}"
        ) from exc

    message = data.get("message", {})
    if not isinstance(message, dict):
        raise ReasoningMalformedResponseError(
            f"Empty or invalid message structure in Ollama response: {data}"
        )

    content_candidate = message.get("content", "")
    thinking_candidate = message.get("thinking", "")

    parsed: Optional[dict[str, Any]] = None

    # Priority 1: message.content
    if isinstance(content_candidate, str) and content_candidate.strip():
        parsed = _extract_json_dict(content_candidate)

    # Priority 2: message.thinking as fallback if content is empty or invalid
    if parsed is None and isinstance(thinking_candidate, str) and thinking_candidate.strip():
        parsed = _extract_json_dict(thinking_candidate)

    if parsed is None:
        raise ReasoningMalformedResponseError(
            f"Failed to extract valid JSON from Ollama message content or thinking: {data}"
        )

    return parsed


def _run_ai_reasoning(
    thumbnail_path: str,
    prompt: str,
) -> Optional[GeminiReasoning]:
    """Execute Qwen3-VL multi-modal reasoning through Ollama."""
    start_time = time.perf_counter()
    image_p = Path(thumbnail_path)
    if not image_p.exists() or not image_p.is_file():
        raise ReasoningError(f"Thumbnail image not found for reasoning: {thumbnail_path}")

    try:
        image_bytes = image_p.read_bytes()
        image_b64 = base64.b64encode(image_bytes).decode("utf-8")
    except Exception as exc:
        raise ReasoningError(f"Failed to encode thumbnail image to base64: {exc}") from exc

    url = f"{OLLAMA_BASE_URL.rstrip('/')}/api/chat"
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": [image_b64],
            }
        ],
        "format": "json",
        "stream": False,
        "think": False,
        "options": {
            "temperature": 0.2,
            "num_predict": 1024,
            "num_ctx": 4096,
        },
    }

    parsed = _dispatch_ollama_request(url, payload, timeout=OLLAMA_TIMEOUT_SECONDS)

    try:
        ctr_potential_score = max(0.0, min(1.0, float(parsed.get("ctr_potential_score", 0.5))))
        curiosity_gap_score = max(0.0, min(1.0, float(parsed.get("curiosity_gap_score", 0.5))))
        emotional_impact = str(parsed.get("emotional_impact", "neutral")).strip() or "neutral"
        visual_storytelling_notes = str(parsed.get("visual_storytelling_notes", "")).strip()
        content_mismatch_detected = bool(parsed.get("content_mismatch_detected", False))
        mismatch_explanation = (
            str(parsed.get("mismatch_explanation")).strip()
            if (content_mismatch_detected and parsed.get("mismatch_explanation"))
            else None
        )

        def _extract_str_list(field_name: str) -> list[str]:
            val = parsed.get(field_name, [])
            if isinstance(val, list):
                return [str(item).strip() for item in val if item and str(item).strip()]
            elif isinstance(val, str) and val.strip():
                return [val.strip()]
            return []

        strengths = _extract_str_list("strengths")
        weaknesses = _extract_str_list("weaknesses")
        redesign_recommendations = _extract_str_list("redesign_recommendations")
        elements_to_preserve = _extract_str_list("elements_to_preserve")

        duration_seconds = round(time.perf_counter() - start_time, 4)

        return GeminiReasoning(
            ctr_potential_score=ctr_potential_score,
            curiosity_gap_score=curiosity_gap_score,
            emotional_impact=emotional_impact,
            visual_storytelling_notes=visual_storytelling_notes,
            content_mismatch_detected=content_mismatch_detected,
            mismatch_explanation=mismatch_explanation,
            strengths=strengths,
            weaknesses=weaknesses,
            redesign_recommendations=redesign_recommendations,
            elements_to_preserve=elements_to_preserve,
            duration_seconds=duration_seconds,
        )
    except Exception as exc:
        raise ReasoningMalformedResponseError(
            f"Failed to hydrate GeminiReasoning from parsed JSON: {exc}"
        ) from exc


def _run_ai_reasoning_safe(
    thumbnail_path: str,
    prompt: str,
    partial_failure_reasons: list[str],
) -> Optional[GeminiReasoning]:
    """Safe wrapper for Stage 7 (AI Reasoning). Returns None on failure."""
    try:
        return _run_ai_reasoning(thumbnail_path, prompt)
    except Exception as exc:
        msg = f"AI reasoning failed: {exc}"
        logger.warning(msg)
        partial_failure_reasons.append(msg)
        return None


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def save_intelligence(
    intelligence: ThumbnailIntelligence,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
) -> Path:
    """
    Atomically persist a ThumbnailIntelligence record to disk as JSON.

    Writes to a sibling temporary file (.tmp) before atomically replacing
    the destination file.

    Raises:
        AnalysisPersistenceError: If filesystem write fails.
    """
    analysis_dir = Path(analysis_dir)
    analysis_dir.mkdir(parents=True, exist_ok=True)
    target = analysis_dir / ANALYSIS_FILENAME_TEMPLATE.format(video_id=intelligence.video_id)
    tmp_path = target.with_suffix(".tmp")

    try:
        tmp_path.write_text(intelligence.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(target)
        logger.info("Intelligence report persisted: {path}", path=str(target))
        return target
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        logger.warning(
            "Failed to persist intelligence for video_id={id}: {exc}",
            id=intelligence.video_id,
            exc=str(exc),
        )
        raise AnalysisPersistenceError(f"Could not persist {target}: {exc}") from exc


def load_cached_intelligence(
    video_id: str,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
) -> Optional[ThumbnailIntelligence]:
    """Load previously analyzed intelligence report if present on disk."""
    analysis_dir = Path(analysis_dir)
    target = analysis_dir / ANALYSIS_FILENAME_TEMPLATE.format(video_id=video_id)
    if not target.exists() or not target.is_file():
        return None
    try:
        return ThumbnailIntelligence.model_validate_json(target.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(
            "Corrupted intelligence cache for video_id={id}, ignoring: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return None


# ---------------------------------------------------------------------------
# Public API & Final Safety Boundary
# ---------------------------------------------------------------------------


def analyze_thumbnail(
    thumbnail_data: ThumbnailData,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
) -> ThumbnailIntelligence:
    """
    Execute the complete 7-stage thumbnail intelligence analysis.

    Accepts verified ThumbnailData from Module 3, executes deterministic
    computer-vision stages under fixed model/configuration (validation, OCR,
    face, object, color, composition), performs AI visual reasoning via local
    Ollama Qwen3-VL, atomically persists the resulting JSON intelligence report,
    and returns a frozen ThumbnailIntelligence record.

    Guarantees:
        - NEVER raises an unhandled exception (outer safety boundary).
        - Returns status="error" if the thumbnail image cannot be opened/decoded.
        - Returns status="partial" if one or more sub-stages fail gracefully.
        - Returns status="success" if all stages execute with full fidelity.
        - Returns the valid in-memory record even if disk persistence fails.

    Args:
        thumbnail_data: Verified output from Module 3.
        analysis_dir: Directory where the output JSON report is persisted.

    Returns:
        A frozen ThumbnailIntelligence model instance.
    """
    start_time = time.perf_counter()
    video_id = "unknown"
    thumbnail_path = ""
    partial_failure_reasons: list[str] = []

    try:
        if (
            thumbnail_data
            and thumbnail_data.metadata
            and thumbnail_data.metadata.video_id
        ):
            video_id = thumbnail_data.metadata.video_id
        if thumbnail_data and thumbnail_data.thumbnail_path:
            thumbnail_path = str(thumbnail_data.thumbnail_path)

        logger.info(
            "Starting thumbnail intelligence analysis for video_id={id}, path={path}",
            id=video_id,
            path=thumbnail_path,
        )

        # --- Stage 1: Image Validation (Hard-Gate) ---
        try:
            img_ctx = _validate_and_open_image(thumbnail_path)
        except ImageValidationError as exc:
            duration = round(time.perf_counter() - start_time, 4)
            logger.error("Image validation failed for video_id={id}: {exc}", id=video_id, exc=str(exc))
            return ThumbnailIntelligence(
                video_id=video_id,
                thumbnail_path=thumbnail_path,
                ocr=OCRResult(engine_available=False),
                faces=FaceAnalysis(engine_available=False),
                objects=[],
                colors=ColorProfile(),
                composition=CompositionAnalysis(),
                reasoning=None,
                status=IntelligenceStatus.ERROR.value,
                error_message=str(exc),
                total_duration_seconds=duration,
                analyzed_at=datetime.now(timezone.utc).isoformat(),
            )

        logger.info(
            "Stage 1 Image validation passed for video_id={id}: format={fmt}, size={w}x{h}, bytes={b}",
            id=video_id,
            fmt=img_ctx.format,
            w=img_ctx.width,
            h=img_ctx.height,
            b=img_ctx.file_size_bytes,
        )

        rgb_arr = np.array(img_ctx.image, dtype=np.uint8)
        bgr_arr = rgb_arr[:, :, ::-1].copy()

        # --- Stage 2: OCR Text Detection ---
        ocr_res = _run_ocr_safe(rgb_arr, img_ctx.width, img_ctx.height, partial_failure_reasons)
        _release_gpu_memory()
        logger.info(
            "Stage 2 OCR complete for video_id={id}: {cnt} regions, duration={dur:.2f}s",
            id=video_id,
            cnt=len(ocr_res.text_regions),
            dur=ocr_res.duration_seconds,
        )

        # --- Stage 3: Face Analysis ---
        face_res = _run_face_analysis_safe(bgr_arr, img_ctx.width, img_ctx.height, partial_failure_reasons)
        _release_gpu_memory()
        logger.info(
            "Stage 3 Face analysis complete for video_id={id}: {cnt} faces, duration={dur:.2f}s",
            id=video_id,
            cnt=face_res.face_count,
            dur=face_res.duration_seconds,
        )

        # --- Stage 4: Object Detection ---
        obj_res = _run_object_detection_safe(rgb_arr, img_ctx.width, img_ctx.height, partial_failure_reasons)
        _release_gpu_memory()
        logger.info(
            "Stage 4 Object detection complete for video_id={id}: {cnt} objects",
            id=video_id,
            cnt=len(obj_res),
        )

        # --- Stage 5: Color Profile Calculation ---
        color_res = _run_color_analysis_safe(img_ctx.image, partial_failure_reasons)
        logger.info(
            "Stage 5 Color analysis complete for video_id={id}: palette={p}, temp={t}, duration={dur:.2f}s",
            id=video_id,
            p=color_res.dominant_colors,
            t=color_res.warm_or_cool,
            dur=color_res.duration_seconds,
        )

        # --- Stage 6: Composition Metrics ---
        gray_arr = np.array(img_ctx.image.convert("L"), dtype=np.uint8)
        comp_res = _run_composition_analysis_safe(
            ocr=ocr_res,
            faces=face_res,
            objects=obj_res,
            image_gray=gray_arr,
            width=img_ctx.width,
            height=img_ctx.height,
            partial_failure_reasons=partial_failure_reasons,
        )
        logger.info(
            "Stage 6 Composition complete for video_id={id}: subject={s}, rot={rot:.2f}, duration={dur:.2f}s",
            id=video_id,
            s=comp_res.subject_placement,
            rot=comp_res.rule_of_thirds_score,
            dur=comp_res.duration_seconds,
        )

        # --- Stage 7: AI Vision-Language Reasoning ---
        prompt = _prepare_reasoning_context(
            thumbnail_data.metadata,
            ocr_res,
            face_res,
            obj_res,
            color_res,
            comp_res,
        )
        reasoning_res = _run_ai_reasoning_safe(thumbnail_path, prompt, partial_failure_reasons)
        if reasoning_res is not None:
            logger.info(
                "Stage 7 AI Reasoning complete for video_id={id}: ctr={ctr:.2f}, curiosity={cur:.2f}, duration={dur:.2f}s",
                id=video_id,
                ctr=reasoning_res.ctr_potential_score,
                cur=reasoning_res.curiosity_gap_score,
                dur=reasoning_res.duration_seconds,
            )
        else:
            logger.warning("Stage 7 AI Reasoning degraded for video_id={id}", id=video_id)

        # --- Assembly ---
        status = (
            IntelligenceStatus.PARTIAL.value
            if partial_failure_reasons
            else IntelligenceStatus.SUCCESS.value
        )
        total_duration = round(time.perf_counter() - start_time, 4)

        intelligence = ThumbnailIntelligence(
            video_id=video_id,
            thumbnail_path=thumbnail_path,
            ocr=ocr_res,
            faces=face_res,
            objects=obj_res,
            colors=color_res,
            composition=comp_res,
            reasoning=reasoning_res,
            status=status,
            partial_failure_reasons=partial_failure_reasons,
            error_message=None,
            total_duration_seconds=total_duration,
            analyzed_at=datetime.now(timezone.utc).isoformat(),
        )

        # --- Persistence (Decoupled: failure does not void in-memory result) ---
        try:
            save_intelligence(intelligence, analysis_dir)
        except Exception as exc:
            logger.warning(
                "Persistence failed for video_id={id}, returning valid in-memory record: {exc}",
                id=video_id,
                exc=str(exc),
            )

        logger.info(
            "Thumbnail intelligence analysis completed for video_id={id}: status={st}, total_duration={dur:.2f}s",
            id=video_id,
            st=status,
            dur=total_duration,
        )
        return intelligence

    except Exception as exc:
        duration = round(time.perf_counter() - start_time, 4)
        logger.critical(
            "Unhandled top-level crash in analyze_thumbnail for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return ThumbnailIntelligence(
            video_id=video_id,
            thumbnail_path=thumbnail_path,
            ocr=OCRResult(engine_available=False),
            faces=FaceAnalysis(engine_available=False),
            objects=[],
            colors=ColorProfile(),
            composition=CompositionAnalysis(),
            reasoning=None,
            status=IntelligenceStatus.ERROR.value,
            error_message=f"Unhandled internal failure in analyze_thumbnail: {exc}",
            total_duration_seconds=duration,
            analyzed_at=datetime.now(timezone.utc).isoformat(),
        )
