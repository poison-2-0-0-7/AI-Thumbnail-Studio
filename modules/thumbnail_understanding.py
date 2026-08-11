"""
thumbnail_understanding.py
==========================

Module 4 — Thumbnail Understanding Engine for AI Thumbnail Studio.

Extracts objective, diagnostic visual properties, text overlays (OCR),
face/subject candidates, color palettes, composition safe zones, mobile
readability metrics, and rule-based video context from a downloaded thumbnail
and its associated YouTube metadata.

Key design principles:
- Strict analytical scope ("WHAT IS THERE?"). Zero redesign decisions.
- Pure local/offline execution (zero cloud API or Gemini cost).
- Decoupled atomic persistence to ``data/analysis/{video_id}.json``.
- Top-level outer safety boundary guaranteeing ``never-raise``.
"""

from __future__ import annotations

import collections
import datetime
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional, Union

import numpy as np
import torch
from loguru import logger
from PIL import Image

# ---------------------------------------------------------------------------
# Path bootstrap & imports
# ---------------------------------------------------------------------------

_MODULES_DIR = Path(__file__).resolve().parent
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

from config import (  # noqa: E402
    ANALYSIS_FILENAME_TEMPLATE,
    COLOR_PALETTE_SIZE,
    DEFAULT_ANALYSIS_DIR,
    DETECTOR_CONFIDENCE_THRESHOLD,
    DETECTOR_MODEL_DIR,
    DETECTOR_MODEL_NAME,
    MODULE4_LOG_PATH,
    OCR_CONFIDENT_THRESHOLD,
    OCR_LANGUAGES,
    OCR_MIN_CONFIDENCE,
    OCR_MODEL_DIR,
    RULE_OF_THIRDS_TOLERANCE,
    THUMBNAIL_ACCEPTED_IMAGE_FORMATS,
    THUMBNAIL_MIN_FILE_SIZE_BYTES,
    YOUTUBE_BADGE_SAFE_ZONE,
)
from models import (  # noqa: E402
    AnalysisStatus,
    BoundingBox,
    ColorAnalysis,
    ColorTemperature,
    CompositionAnalysis,
    DetectedObject,
    DominantColor,
    EvidenceItem,
    EvidenceSource,
    FaceAnalysis,
    FaceDetail,
    GridZone,
    ImageGeometry,
    MobileReadability,
    ObjectAnalysis,
    OCRAnalysis,
    SubjectCandidate,
    TextRegion,
    ThumbnailData,
    ThumbnailUnderstanding,
    VideoContext,
    VideoMetadata,
)

# Configure logger sink if not already present
try:
    MODULE4_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger.add(MODULE4_LOG_PATH, rotation="10 MB", level="DEBUG")
except Exception:
    pass


# ---------------------------------------------------------------------------
# English Stopwords for Rule-Based Context Extraction
# ---------------------------------------------------------------------------

_ENGLISH_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "about", "above", "after", "again", "against", "all", "am", "an",
        "and", "any", "are", "aren't", "as", "at", "be", "because", "been",
        "before", "being", "below", "between", "both", "but", "by", "can't",
        "cannot", "could", "couldn't", "did", "didn't", "do", "does", "doesn't",
        "doing", "don't", "down", "during", "each", "few", "for", "from",
        "further", "had", "hadn't", "has", "hasn't", "have", "haven't",
        "having", "he", "he'd", "he'll", "he's", "her", "here", "here's",
        "hers", "herself", "him", "himself", "his", "how", "how's", "i",
        "i'd", "i'll", "i'm", "i've", "if", "in", "into", "is", "isn't",
        "it", "it's", "its", "itself", "let's", "me", "more", "most", "mustn't",
        "my", "myself", "no", "nor", "not", "of", "off", "on", "once", "only",
        "or", "other", "ought", "our", "ours", "ourselves", "out", "over",
        "own", "same", "shan't", "she", "she'd", "she'll", "she's", "should",
        "shouldn't", "so", "some", "such", "than", "that", "that's", "the",
        "their", "theirs", "them", "themselves", "then", "there", "there's",
        "these", "they", "they'd", "they'll", "they're", "they've", "this",
        "those", "through", "to", "too", "under", "until", "up", "very", "was",
        "wasn't", "we", "we'd", "we'll", "we're", "we've", "were", "weren't",
        "what", "what's", "when", "when's", "where", "where's", "which",
        "while", "who", "who's", "whom", "why", "why's", "with", "won't",
        "would", "wouldn't", "you", "you'd", "you'll", "you're", "you've",
        "your", "yours", "yourself", "yourselves", "video", "youtube", "subscribe",
        "like", "comment", "channel", "watch", "today", "really", "going", "know",
    }
)


# ---------------------------------------------------------------------------
# Lazy Cached Heavyweight Model Instances
# ---------------------------------------------------------------------------

_OCR_READER = None
_DETECTOR_MODEL = None


def _get_ocr_reader(model_dir: Path = OCR_MODEL_DIR):
    """Lazily load and cache the EasyOCR Reader instance."""
    global _OCR_READER
    if _OCR_READER is None:
        try:
            import easyocr

            model_dir.mkdir(parents=True, exist_ok=True)
            use_gpu = torch.cuda.is_available()
            logger.info("Initializing EasyOCR reader (gpu={gpu})", gpu=use_gpu)
            _OCR_READER = easyocr.Reader(
                OCR_LANGUAGES,
                gpu=use_gpu,
                model_storage_directory=str(model_dir),
                download_enabled=True,
            )
        except Exception as exc:
            logger.warning("Could not initialize EasyOCR: {exc}", exc=exc)
            return None
    return _OCR_READER


def _get_detector_model(model_dir: Path = DETECTOR_MODEL_DIR):
    """Lazily load and cache the Ultralytics YOLO detector."""
    global _DETECTOR_MODEL
    if _DETECTOR_MODEL is None:
        try:
            from ultralytics import YOLO

            model_dir.mkdir(parents=True, exist_ok=True)
            model_path = model_dir / DETECTOR_MODEL_NAME
            logger.info("Loading YOLO detector: {name}", name=DETECTOR_MODEL_NAME)
            _DETECTOR_MODEL = YOLO(str(model_path) if model_path.exists() else DETECTOR_MODEL_NAME)
        except Exception as exc:
            logger.warning("Could not initialize YOLO detector: {exc}", exc=exc)
            return None
    return _DETECTOR_MODEL


# ---------------------------------------------------------------------------
# Spatial & Grid Helpers
# ---------------------------------------------------------------------------


def _classify_grid_zone(center_x: float, center_y: float) -> GridZone:
    """Classify normalized (center_x, center_y) into one of 9 grid zones."""
    if center_y < 0.333:
        if center_x < 0.333:
            return GridZone.TOP_LEFT
        elif center_x > 0.666:
            return GridZone.TOP_RIGHT
        else:
            return GridZone.TOP_CENTER
    elif center_y > 0.666:
        if center_x < 0.333:
            return GridZone.BOTTOM_LEFT
        elif center_x > 0.666:
            return GridZone.BOTTOM_RIGHT
        else:
            return GridZone.BOTTOM_CENTER
    else:
        if center_x < 0.333:
            return GridZone.CENTER_LEFT
        elif center_x > 0.666:
            return GridZone.CENTER_RIGHT
        else:
            return GridZone.CENTER


def _compute_iou(b1: BoundingBox, b2: BoundingBox) -> float:
    """Compute Intersection over Union between two normalized bounding boxes."""
    x_left = max(b1.x_min, b2.x_min)
    y_top = max(b1.y_min, b2.y_min)
    x_right = min(b1.x_max, b2.x_max)
    y_bottom = min(b1.y_max, b2.y_max)

    if x_right < x_left or y_bottom < y_top:
        return 0.0

    intersection_area = (x_right - x_left) * (y_bottom - y_top)
    b1_area = b1.area
    b2_area = b2.area
    union_area = b1_area + b2_area - intersection_area

    if union_area <= 0.0:
        return 0.0
    return intersection_area / union_area


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 1 — Image Geometry & Validation
# ---------------------------------------------------------------------------


def _validate_and_load_image(image_path: Path) -> tuple[ImageGeometry, Image.Image, np.ndarray]:
    """Validate image existence, format, dimensions, and sharpness."""
    if not image_path.exists():
        raise FileNotFoundError(f"Thumbnail image file does not exist: {image_path}")

    file_size = image_path.stat().st_size
    if file_size < THUMBNAIL_MIN_FILE_SIZE_BYTES:
        raise ValueError(f"Thumbnail file size ({file_size} bytes) is below minimum acceptable threshold")

    try:
        pil_img = Image.open(image_path)
        img_format = str(pil_img.format).upper() if pil_img.format else "UNKNOWN"
        pil_img = pil_img.convert("RGB")
    except Exception as exc:
        raise ValueError(f"Cannot decode image file {image_path}: {exc}") from exc

    width, height = pil_img.size
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid image dimensions: {width}x{height}")

    aspect_ratio = float(width) / float(height)
    is_standard_16_9 = 1.70 <= aspect_ratio <= 1.85

    # NumPy array
    img_np = np.asarray(pil_img, dtype=np.uint8)

    # Sharpness via Laplacian variance
    # Grayscale conversion: Y = 0.299 R + 0.587 G + 0.114 B
    gray = (
        0.299 * img_np[:, :, 0]
        + 0.587 * img_np[:, :, 1]
        + 0.114 * img_np[:, :, 2]
    )
    # Discrete Laplacian approximation
    laplacian = (
        np.roll(gray, 1, axis=0)
        + np.roll(gray, -1, axis=0)
        + np.roll(gray, 1, axis=1)
        + np.roll(gray, -1, axis=1)
        - 4 * gray
    )
    # Exclude boundary rolling artifacts
    lap_var = float(np.var(laplacian[1:-1, 1:-1]))
    sharpness_score = min(1.0, max(0.0, lap_var / 500.0))

    geometry = ImageGeometry(
        width=width,
        height=height,
        aspect_ratio=round(aspect_ratio, 4),
        format=img_format,
        file_size_bytes=file_size,
        sharpness_score=round(sharpness_score, 4),
        is_standard_16_9=is_standard_16_9,
    )
    return geometry, pil_img, img_np


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 2 — OCR Text Extraction
# ---------------------------------------------------------------------------


def _run_ocr(image_np: np.ndarray, model_dir: Path = OCR_MODEL_DIR) -> OCRAnalysis:
    """Extract visible text using EasyOCR."""
    reader = _get_ocr_reader(model_dir)
    if reader is None:
        return OCRAnalysis(has_text=False)

    height, width = image_np.shape[:2]
    try:
        results = reader.readtext(image_np)
    except Exception as exc:
        logger.warning("EasyOCR extraction failed: {exc}", exc=exc)
        return OCRAnalysis(has_text=False)

    detected_regions: list[TextRegion] = []
    text_snippets: list[str] = []

    for item in results:
        # EasyOCR returns (bbox_points, text, confidence)
        if len(item) < 3:
            continue
        bbox_pts, raw_text, conf = item[0], str(item[1]).strip(), float(item[2])
        if not raw_text or conf < OCR_MIN_CONFIDENCE:
            continue

        # Compute normalized bounding box
        xs = [pt[0] for pt in bbox_pts]
        ys = [pt[1] for pt in bbox_pts]
        x_min = max(0.0, min(1.0, min(xs) / width))
        x_max = max(0.0, min(1.0, max(xs) / width))
        y_min = max(0.0, min(1.0, min(ys) / height))
        y_max = max(0.0, min(1.0, max(ys) / height))

        bbox = BoundingBox(
            x_min=round(x_min, 4),
            y_min=round(y_min, 4),
            x_max=round(x_max, 4),
            y_max=round(y_max, 4),
        )
        font_scale = round(bbox.height, 4)

        detected_regions.append(
            TextRegion(
                text=raw_text,
                bbox=bbox,
                confidence=round(conf, 4),
                reading_order=0,  # Sorted below
                approximate_font_scale=font_scale,
            )
        )
        text_snippets.append(raw_text)

    if not detected_regions:
        return OCRAnalysis(has_text=False)

    # Sort in reading order: top-to-bottom, left-to-right
    detected_regions.sort(key=lambda r: (round(r.bbox.y_min, 2), r.bbox.x_min))
    for idx, reg in enumerate(detected_regions):
        object.__setattr__(reg, "reading_order", idx + 1)

    total_text_area = sum(r.bbox.area for r in detected_regions)
    avg_conf = sum(r.confidence for r in detected_regions) / len(detected_regions)
    full_text = " ".join(r.text for r in detected_regions)

    return OCRAnalysis(
        has_text=True,
        detected_regions=detected_regions,
        full_extracted_text=full_text,
        total_text_area_ratio=round(min(1.0, total_text_area), 4),
        average_confidence=round(avg_conf, 4),
        is_high_confidence=avg_conf >= OCR_CONFIDENT_THRESHOLD,
    )


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 3 — Face & Person Analysis
# ---------------------------------------------------------------------------


def _detect_faces_raw(image_np: np.ndarray) -> list[tuple[int, int, int, int]]:
    """
    Low-level face bounding box detector returning [(x, y, w, h), ...].
    Uses OpenCV Haar cascades or OpenCV face detection when available.
    """
    try:
        import cv2

        height, width = image_np.shape[:2]
        gray = cv2.cvtColor(image_np, cv2.COLOR_RGB2GRAY)

        if hasattr(cv2, "CascadeClassifier"):
            cascade_path = getattr(cv2, "data", None)
            if cascade_path and hasattr(cascade_path, "haarcascades"):
                xml_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
            else:
                xml_path = "haarcascade_frontalface_default.xml"

            if os.path.exists(xml_path):
                face_cascade = cv2.CascadeClassifier(xml_path)
                raw_faces = face_cascade.detectMultiScale(
                    gray,
                    scaleFactor=1.1,
                    minNeighbors=5,
                    minSize=(int(height * 0.08), int(height * 0.08)),
                )
                if len(raw_faces) > 0:
                    return [(int(x), int(y), int(w), int(h)) for x, y, w, h in raw_faces]
    except Exception as exc:
        logger.warning("Low-level face detection raw failed: {exc}", exc=exc)

    return []


def _run_face_detection(image_np: np.ndarray) -> FaceAnalysis:
    """Detect human faces without identifying or naming individuals."""
    height, width = image_np.shape[:2]
    faces: list[FaceDetail] = []

    try:
        raw_faces = _detect_faces_raw(image_np)
        for x, y, w, h in raw_faces:
            x_min = max(0.0, min(1.0, x / width))
            y_min = max(0.0, min(1.0, y / height))
            x_max = max(0.0, min(1.0, (x + w) / width))
            y_max = max(0.0, min(1.0, (y + h) / height))

            bbox = BoundingBox(
                x_min=round(x_min, 4),
                y_min=round(y_min, 4),
                x_max=round(x_max, 4),
                y_max=round(y_max, 4),
            )
            prominence = round(bbox.area, 4)
            grid_zone = _classify_grid_zone(bbox.center_x, bbox.center_y)

            faces.append(
                FaceDetail(
                    bbox=bbox,
                    confidence=0.85,
                    prominence_ratio=prominence,
                    grid_zone=grid_zone,
                    approximate_expression=None,
                    approximate_pose="frontal",
                )
            )
    except Exception as exc:
        logger.warning("Face detection stage warning: {exc}", exc=exc)

    if not faces:
        return FaceAnalysis(has_face=False, face_count=0)

    # Sort faces by prominence area descending
    faces.sort(key=lambda f: f.prominence_ratio, reverse=True)
    primary_face = faces[0]

    return FaceAnalysis(
        has_face=True,
        face_count=len(faces),
        primary_face=primary_face,
        all_faces=faces,
        dominant_face_prominence=primary_face.prominence_ratio,
    )


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 4 — Object Detection & Subject Candidates
# ---------------------------------------------------------------------------


def _run_object_detection(
    image_np: np.ndarray,
    face_analysis: FaceAnalysis,
    model_dir: Path = DETECTOR_MODEL_DIR,
) -> ObjectAnalysis:
    """Detect objects via YOLOv8-Nano and formulate evidence-based subject candidates."""
    detector = _get_detector_model(model_dir)
    detected_objects: list[DetectedObject] = []
    subject_candidates: list[SubjectCandidate] = []

    height, width = image_np.shape[:2]

    # Convert faces into SubjectCandidates
    for f in face_analysis.all_faces:
        centrality = round(
            1.0 - 2.0 * math.sqrt((f.bbox.center_x - 0.5) ** 2 + (f.bbox.center_y - 0.5) ** 2),
            4,
        )
        subject_candidates.append(
            SubjectCandidate(
                label="face",
                candidate_type="face",
                bbox=f.bbox,
                prominence_area_ratio=f.prominence_ratio,
                centrality_score=max(0.0, centrality),
                contrast_separation=0.60,
                confidence=f.confidence,
            )
        )

    if detector is not None:
        try:
            device = 0 if torch.cuda.is_available() else "cpu"
            results = detector(
                image_np,
                conf=DETECTOR_CONFIDENCE_THRESHOLD,
                device=device,
                verbose=False,
            )
            if results and len(results) > 0:
                boxes = results[0].boxes
                names = results[0].names
                for box in boxes:
                    conf_val = box.conf[0]
                    conf = float(conf_val.item()) if hasattr(conf_val, "item") else float(conf_val)
                    if conf < DETECTOR_CONFIDENCE_THRESHOLD:
                        continue
                    cls_val = box.cls[0]
                    cls_id = int(cls_val.item()) if hasattr(cls_val, "item") else int(cls_val)
                    label = str(names.get(cls_id, f"object_{cls_id}")).lower()

                    xyxy_raw = box.xyxy[0]
                    if hasattr(xyxy_raw, "tolist"):
                        xyxy = xyxy_raw.tolist()
                    else:
                        xyxy = list(xyxy_raw)

                    x_min = max(0.0, min(1.0, xyxy[0] / width))
                    y_min = max(0.0, min(1.0, xyxy[1] / height))
                    x_max = max(0.0, min(1.0, xyxy[2] / width))
                    y_max = max(0.0, min(1.0, xyxy[3] / height))

                    bbox = BoundingBox(
                        x_min=round(x_min, 4),
                        y_min=round(y_min, 4),
                        x_max=round(x_max, 4),
                        y_max=round(y_max, 4),
                    )
                    prominence = round(bbox.area, 4)
                    grid_zone = _classify_grid_zone(bbox.center_x, bbox.center_y)

                    detected_objects.append(
                        DetectedObject(
                            label=label,
                            confidence=round(conf, 4),
                            bbox=bbox,
                            prominence_ratio=prominence,
                            grid_zone=grid_zone,
                        )
                    )

                    # Add to subject candidates
                    centrality = round(
                        1.0 - 2.0 * math.sqrt((bbox.center_x - 0.5) ** 2 + (bbox.center_y - 0.5) ** 2),
                        4,
                    )
                    cand_type = "person" if label == "person" else "object"
                    subject_candidates.append(
                        SubjectCandidate(
                            label=label,
                            candidate_type=cand_type,
                            bbox=bbox,
                            prominence_area_ratio=prominence,
                            centrality_score=max(0.0, centrality),
                            contrast_separation=0.50,
                            confidence=round(conf, 4),
                        )
                    )
        except Exception as exc:
            logger.warning("Object detection stage warning: {exc}", exc=exc)

    has_objects = len(detected_objects) > 0 or len(subject_candidates) > 0

    # Sort subject candidates by prominence descending
    subject_candidates.sort(key=lambda c: c.prominence_area_ratio, reverse=True)

    return ObjectAnalysis(
        has_objects=has_objects,
        detected_objects=detected_objects,
        subject_candidates=subject_candidates,
    )


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 5 — Color & Lighting Diagnostics
# ---------------------------------------------------------------------------


def _run_color_analysis(pil_img: Image.Image, image_np: np.ndarray) -> ColorAnalysis:
    """Compute dominant palette, brightness, contrast, saturation, and temperature."""
    # Resize to small thumbnail for fast color clustering
    small_img = pil_img.resize((160, 90), Image.Resampling.BILINEAR)
    small_np = np.asarray(small_img, dtype=np.float32)

    # 1. Luminance Y = 0.299 R + 0.587 G + 0.114 B
    y_channel = (
        0.299 * small_np[:, :, 0]
        + 0.587 * small_np[:, :, 1]
        + 0.114 * small_np[:, :, 2]
    ) / 255.0
    mean_brightness = float(np.mean(y_channel))
    # Normalized contrast ratio: stddev / 0.5
    contrast_ratio = min(1.0, float(np.std(y_channel)) / 0.5)

    # 2. Saturation in HSV space
    r = small_np[:, :, 0] / 255.0
    g = small_np[:, :, 1] / 255.0
    b = small_np[:, :, 2] / 255.0
    c_max = np.maximum(np.maximum(r, g), b)
    c_min = np.minimum(np.minimum(r, g), b)
    delta = c_max - c_min

    saturation = np.where(c_max > 0.0, delta / np.maximum(c_max, 1e-6), 0.0)
    mean_saturation = float(np.mean(saturation))

    # 3. Color Temperature (Hue classification)
    # Hue calculation in [0, 360)
    hue = np.zeros_like(c_max)
    mask_r = (c_max == r) & (delta > 0)
    mask_g = (c_max == g) & (delta > 0)
    mask_b = (c_max == b) & (delta > 0)

    hue[mask_r] = 60.0 * (((g[mask_r] - b[mask_r]) / delta[mask_r]) % 6)
    hue[mask_g] = 60.0 * (((b[mask_g] - r[mask_g]) / delta[mask_g]) + 2)
    hue[mask_b] = 60.0 * (((r[mask_b] - g[mask_b]) / delta[mask_b]) + 4)

    # Warm: [0, 60] or [330, 360]
    warm_mask = ((hue <= 60.0) | (hue >= 330.0)) & (saturation > 0.15)
    # Cool: [150, 270]
    cool_mask = ((hue >= 150.0) & (hue <= 270.0)) & (saturation > 0.15)

    warm_ratio = float(np.mean(warm_mask))
    cool_ratio = float(np.mean(cool_mask))

    if warm_ratio > 0.35 and cool_ratio > 0.25:
        color_temp = ColorTemperature.BIMODAL
    elif warm_ratio > 0.35:
        color_temp = ColorTemperature.WARM
    elif cool_ratio > 0.35:
        color_temp = ColorTemperature.COOL
    else:
        color_temp = ColorTemperature.NEUTRAL

    # 4. Foreground / Background Contrast
    # Center 50% box vs Outer 50% perimeter
    h_small, w_small = y_channel.shape
    center_y_start, center_y_end = int(h_small * 0.25), int(h_small * 0.75)
    center_x_start, center_x_end = int(w_small * 0.25), int(w_small * 0.75)

    center_lum = float(np.mean(y_channel[center_y_start:center_y_end, center_x_start:center_x_end]))
    outer_mask = np.ones_like(y_channel, dtype=bool)
    outer_mask[center_y_start:center_y_end, center_x_start:center_x_end] = False
    outer_lum = float(np.mean(y_channel[outer_mask]))

    fg_bg_contrast = min(1.0, max(0.0, abs(center_lum - outer_lum)))

    # 5. Dominant Palette via Quantization
    quantized = pil_img.resize((100, 56)).convert("P", palette=Image.Palette.ADAPTIVE, colors=COLOR_PALETTE_SIZE)
    palette_bytes = quantized.getpalette()[: COLOR_PALETTE_SIZE * 3]
    quant_np = np.asarray(quantized)
    unique_indices, counts = np.unique(quant_np, return_counts=True)
    total_pixels = int(np.sum(counts))

    # Sort indices by frequency descending
    sorted_order = np.argsort(-counts)
    dominant_palette: list[DominantColor] = []
    for idx_pos in sorted_order[:COLOR_PALETTE_SIZE]:
        color_idx = int(unique_indices[idx_pos])
        count = int(counts[idx_pos])
        r_val = palette_bytes[color_idx * 3]
        g_val = palette_bytes[color_idx * 3 + 1]
        b_val = palette_bytes[color_idx * 3 + 2]
        hex_str = f"#{r_val:02x}{g_val:02x}{b_val:02x}".upper()
        cov = count / total_pixels
        dominant_palette.append(
            DominantColor(
                r=r_val,
                g=g_val,
                b=b_val,
                hex_code=hex_str,
                coverage_ratio=round(cov, 4),
            )
        )

    return ColorAnalysis(
        dominant_palette=dominant_palette,
        mean_brightness=round(mean_brightness, 4),
        contrast_ratio=round(contrast_ratio, 4),
        mean_saturation=round(mean_saturation, 4),
        color_temperature=color_temp,
        foreground_background_contrast=round(fg_bg_contrast, 4),
    )


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 6 — Composition & Spatial Safe Zones
# ---------------------------------------------------------------------------


def _run_composition_analysis(
    geometry: ImageGeometry,
    ocr: OCRAnalysis,
    faces: FaceAnalysis,
    objects: ObjectAnalysis,
    image_np: np.ndarray,
) -> CompositionAnalysis:
    """Analyze rule of thirds, negative space, text-subject overlap, and safe zones."""
    all_bboxes: list[BoundingBox] = []
    for f in faces.all_faces:
        all_bboxes.append(f.bbox)
    for obj in objects.detected_objects:
        all_bboxes.append(obj.bbox)
    for reg in ocr.detected_regions:
        all_bboxes.append(reg.bbox)

    # 1. Primary Focal Point (Center of mass)
    if objects.subject_candidates:
        top_cand = objects.subject_candidates[0]
        focal_x, focal_y = top_cand.bbox.center_x, top_cand.bbox.center_y
    elif faces.primary_face:
        focal_x, focal_y = faces.primary_face.bbox.center_x, faces.primary_face.bbox.center_y
    elif ocr.detected_regions:
        focal_x, focal_y = ocr.detected_regions[0].bbox.center_x, ocr.detected_regions[0].bbox.center_y
    else:
        focal_x, focal_y = 0.50, 0.50

    grid_zone = _classify_grid_zone(focal_x, focal_y)

    # Rule of thirds alignment: x near 0.333 or 0.666
    rule_of_thirds = (
        abs(focal_x - 0.333) <= RULE_OF_THIRDS_TOLERANCE
        or abs(focal_x - 0.666) <= RULE_OF_THIRDS_TOLERANCE
    )

    # 2. Negative Space Ratio (fraction of canvas unoccluded by bounding boxes)
    total_occluded_area = min(1.0, sum(b.area for b in all_bboxes))
    negative_space_ratio = max(0.0, min(1.0, 1.0 - total_occluded_area))

    # 3. Edge Density & Clutter Index
    # Grayscale edge detection
    gray = (
        0.299 * image_np[:, :, 0]
        + 0.587 * image_np[:, :, 1]
        + 0.114 * image_np[:, :, 2]
    )
    gx = np.abs(np.roll(gray, 1, axis=1) - np.roll(gray, -1, axis=1))
    gy = np.abs(np.roll(gray, 1, axis=0) - np.roll(gray, -1, axis=0))
    edge_mag = gx + gy
    edge_density = float(np.mean(edge_mag > 40.0))
    clutter_index = min(1.0, max(0.0, 0.50 * edge_density + 0.50 * (1.0 - negative_space_ratio)))

    # 4. Text-Subject Overlap Detection
    text_overlap_detected = False
    max_overlap_ratio = 0.0

    subject_boxes = [c.bbox for c in objects.subject_candidates]
    for reg in ocr.detected_regions:
        for s_box in subject_boxes:
            iou = _compute_iou(reg.bbox, s_box)
            if iou > 0.05:
                text_overlap_detected = True
                max_overlap_ratio = max(max_overlap_ratio, iou)

    # 5. YouTube Duration Badge Conflict
    # Exclusion zone: [x: 0.75-1.00, y: 0.80-1.00]
    badge_box = BoundingBox(
        x_min=YOUTUBE_BADGE_SAFE_ZONE[0],
        y_min=YOUTUBE_BADGE_SAFE_ZONE[1],
        x_max=YOUTUBE_BADGE_SAFE_ZONE[2],
        y_max=YOUTUBE_BADGE_SAFE_ZONE[3],
    )
    badge_conflict = False
    for b in all_bboxes:
        if _compute_iou(b, badge_box) > 0.0:
            badge_conflict = True
            break

    return CompositionAnalysis(
        primary_focal_point=(round(focal_x, 4), round(focal_y, 4)),
        primary_grid_zone=grid_zone,
        rule_of_thirds_aligned=rule_of_thirds,
        negative_space_ratio=round(negative_space_ratio, 4),
        clutter_index=round(clutter_index, 4),
        edge_density=round(edge_density, 4),
        text_subject_overlap_detected=text_overlap_detected,
        text_subject_overlap_ratio=round(max_overlap_ratio, 4),
        youtube_badge_conflict_detected=badge_conflict,
    )


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 7 — Mobile Readability Diagnostics
# ---------------------------------------------------------------------------


def _compute_mobile_readability(
    geometry: ImageGeometry,
    ocr: OCRAnalysis,
    objects: ObjectAnalysis,
    colors: ColorAnalysis,
    comp: CompositionAnalysis,
) -> MobileReadability:
    """Compute concrete small-screen viewport legibility and clarity scores."""
    # Largest subject candidate area ratio
    subject_area = (
        max((c.prominence_area_ratio for c in objects.subject_candidates), default=0.0)
    )

    fg_bg_contrast = colors.foreground_background_contrast
    text_area_ratio = ocr.total_text_area_ratio

    # Text Readability Score
    if not ocr.has_text:
        text_readability = 1.0
    else:
        max_font = max((r.approximate_font_scale for r in ocr.detected_regions), default=0.0)
        font_score = min(1.0, max_font / 0.08)
        char_count = len(ocr.full_extracted_text)
        length_penalty = max(0.0, 1.0 - (char_count / 50.0))
        text_readability = max(
            0.0,
            min(1.0, font_score * (0.50 + 0.50 * colors.contrast_ratio) * length_penalty),
        )

    # Mobile Clarity Composite Score
    mobile_clarity = (
        0.35 * min(1.0, subject_area / 0.25)
        + 0.35 * fg_bg_contrast
        + 0.30 * (1.0 - comp.clutter_index)
    )
    mobile_clarity = min(1.0, max(0.0, mobile_clarity))

    return MobileReadability(
        subject_area_ratio=round(subject_area, 4),
        foreground_background_contrast=round(fg_bg_contrast, 4),
        text_area_ratio=round(text_area_ratio, 4),
        text_readability_score=round(text_readability, 4),
        mobile_clarity_score=round(mobile_clarity, 4),
    )


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 8 — Video Context & Transcript Extraction
# ---------------------------------------------------------------------------


def _extract_video_context(metadata: VideoMetadata) -> VideoContext:
    """Deterministic rule-based keyword and metadata extraction without LLMs."""
    title = str(metadata.title).strip()
    channel = str(metadata.uploader).strip()
    categories = list(metadata.categories) if metadata.categories else []
    tags = list(metadata.tags) if metadata.tags else []

    has_transcript = metadata.transcript is not None and len(str(metadata.transcript).strip()) > 0
    transcript_text = str(metadata.transcript).strip() if has_transcript else ""

    words = transcript_text.split() if has_transcript else []
    word_count = len(words)

    duration_sec = metadata.duration
    wpm = None
    if duration_sec and duration_sec > 0 and word_count > 0:
        wpm = round((word_count / duration_sec) * 60.0, 2)

    # Extract keywords via frequency analysis
    corpus = f"{title} {' '.join(tags)} {transcript_text[:10000]}".lower()
    raw_tokens = re.findall(r"\b[a-z]{3,20}\b", corpus)
    filtered_tokens = [t for t in raw_tokens if t not in _ENGLISH_STOPWORDS]

    counts = collections.Counter(filtered_tokens)
    top_keywords = counts.most_common(10)

    # Extract title key phrases (words >= 4 chars or uppercase phrases)
    title_phrases = [
        w.strip(",.!?\"'") for w in title.split() if len(w) >= 4 and w.lower() not in _ENGLISH_STOPWORDS
    ][:6]

    return VideoContext(
        verified_title=title,
        channel_name=channel,
        categories=categories,
        tags=tags,
        has_transcript=has_transcript,
        transcript_word_count=word_count,
        transcript_duration_seconds=duration_sec,
        transcript_words_per_minute=wpm,
        top_thematic_keywords=top_keywords,
        title_key_phrases=title_phrases,
    )


# ---------------------------------------------------------------------------
# Sub-Pipeline: Stage 9 — Evidence Attribution
# ---------------------------------------------------------------------------


def _build_evidence_trail(
    geometry: ImageGeometry,
    ocr: OCRAnalysis,
    faces: FaceAnalysis,
    objects: ObjectAnalysis,
    colors: ColorAnalysis,
    comp: CompositionAnalysis,
    context: VideoContext,
) -> list[EvidenceItem]:
    """Compile structured evidence items with explicit source attribution."""
    items: list[EvidenceItem] = []

    # Visual Geometry Evidence
    items.append(
        EvidenceItem(
            claim=f"Thumbnail resolution {geometry.width}x{geometry.height} ({geometry.format})",
            source=EvidenceSource.VISUAL,
            confidence=1.0,
        )
    )

    # OCR Evidence
    if ocr.has_text:
        items.append(
            EvidenceItem(
                claim=f"Extracted visible text overlay: '{ocr.full_extracted_text}'",
                source=EvidenceSource.OCR,
                confidence=ocr.average_confidence,
            )
        )

    # Face & Object Visual Evidence
    if faces.has_face:
        items.append(
            EvidenceItem(
                claim=f"Detected {faces.face_count} human face(s) occupying {faces.dominant_face_prominence:.1%} canvas area",
                source=EvidenceSource.VISUAL,
                confidence=faces.primary_face.confidence if faces.primary_face else 0.85,
            )
        )

    for obj in objects.detected_objects[:4]:
        items.append(
            EvidenceItem(
                claim=f"Detected prop/object: '{obj.label}' in {obj.grid_zone.value}",
                source=EvidenceSource.VISUAL,
                confidence=obj.confidence,
            )
        )

    # Color Evidence
    items.append(
        EvidenceItem(
            claim=f"Color temperature evaluated as '{colors.color_temperature.value}' (mean brightness: {colors.mean_brightness:.2f})",
            source=EvidenceSource.VISUAL,
            confidence=0.90,
        )
    )

    # Video Metadata Evidence
    items.append(
        EvidenceItem(
            claim=f"Verified video title: '{context.verified_title}'",
            source=EvidenceSource.VIDEO_METADATA,
            confidence=1.0,
        )
    )

    # Transcript Evidence
    if context.has_transcript:
        top_kws = ", ".join(f"{k}({c})" for k, c in context.top_thematic_keywords[:4])
        items.append(
            EvidenceItem(
                claim=f"Verified transcript ({context.transcript_word_count} words); top keywords: {top_kws}",
                source=EvidenceSource.TRANSCRIPT,
                confidence=1.0,
            )
        )

    return items


# ---------------------------------------------------------------------------
# Atomic Persistence & Cache Helpers
# ---------------------------------------------------------------------------


def save_understanding(
    understanding: ThumbnailUnderstanding,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
) -> Path:
    """
    Save ThumbnailUnderstanding to JSON atomically.
    Writes to ``.tmp`` file first then replaces destination.
    """
    analysis_dir.mkdir(parents=True, exist_ok=True)
    filename = ANALYSIS_FILENAME_TEMPLATE.format(video_id=understanding.video_id)
    dest_path = analysis_dir / filename
    tmp_path = dest_path.with_suffix(".tmp")

    try:
        tmp_path.write_text(understanding.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(dest_path)
        logger.debug("Persisted thumbnail understanding to {path}", path=dest_path)
        return dest_path
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        logger.warning("Failed to persist thumbnail understanding to {path}: {exc}", path=dest_path, exc=exc)
        raise


def load_cached_understanding(
    video_id: str,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
) -> Optional[ThumbnailUnderstanding]:
    """Load cached ThumbnailUnderstanding if valid; returns None on miss or corruption."""
    clean_id = str(video_id).strip()
    if not clean_id:
        return None

    filename = ANALYSIS_FILENAME_TEMPLATE.format(video_id=clean_id)
    dest_path = analysis_dir / filename

    if not dest_path.exists():
        return None

    try:
        content = dest_path.read_text(encoding="utf-8")
        cached = ThumbnailUnderstanding.model_validate_json(content)
        logger.debug("Cache hit for video_id={id}: {path}", id=clean_id, path=dest_path)
        return cached
    except Exception as exc:
        logger.warning("Corrupted or incompatible cached understanding for video_id={id}: {exc}", id=clean_id, exc=exc)
        return None


# ---------------------------------------------------------------------------
# Top-Level Public API: understand_thumbnail
# ---------------------------------------------------------------------------


def understand_thumbnail(
    thumbnail_data: ThumbnailData,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
    force_refresh: bool = False,
) -> ThumbnailUnderstanding:
    """
    Analyze a creator's thumbnail and associated video metadata.

    Guarantees outer safety boundary (never raises an unhandled exception).
    """
    t_start = time.perf_counter()

    # Input health check
    if thumbnail_data is None or not isinstance(thumbnail_data, ThumbnailData):
        return ThumbnailUnderstanding(
            video_id="unknown",
            source_thumbnail_path="",
            image_geometry=ImageGeometry(
                width=0, height=0, aspect_ratio=0.0, format="UNKNOWN",
                file_size_bytes=0, sharpness_score=0.0, is_standard_16_9=False
            ),
            ocr_analysis=OCRAnalysis(has_text=False),
            face_analysis=FaceAnalysis(has_face=False),
            object_analysis=ObjectAnalysis(has_objects=False),
            color_analysis=ColorAnalysis(
                mean_brightness=0.0, contrast_ratio=0.0, mean_saturation=0.0,
                color_temperature=ColorTemperature.NEUTRAL, foreground_background_contrast=0.0
            ),
            composition_analysis=CompositionAnalysis(
                primary_focal_point=(0.5, 0.5), primary_grid_zone=GridZone.CENTER,
                rule_of_thirds_aligned=False, negative_space_ratio=1.0, clutter_index=0.0,
                edge_density=0.0, text_subject_overlap_detected=False,
                text_subject_overlap_ratio=0.0, youtube_badge_conflict_detected=False
            ),
            mobile_readability=MobileReadability(
                subject_area_ratio=0.0, foreground_background_contrast=0.0,
                text_area_ratio=0.0, text_readability_score=0.0, mobile_clarity_score=0.0
            ),
            video_context=VideoContext(verified_title="", channel_name=""),
            status=AnalysisStatus.ERROR,
            error_message="ThumbnailData input is None or invalid",
            duration_seconds=0.0,
            analyzed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    video_id = thumbnail_data.metadata.video_id
    thumbnail_path = Path(thumbnail_data.thumbnail_path)

    # Check cache if not force_refresh
    if not force_refresh:
        cached = load_cached_understanding(video_id, analysis_dir)
        if cached is not None:
            return cached

    logger.info("Executing thumbnail understanding for video_id={id}: {path}", id=video_id, path=thumbnail_path)

    try:
        # Stage 1: Image Geometry & Validation
        geometry, pil_img, img_np = _validate_and_load_image(thumbnail_path)

        partial_status = False

        # Stage 2: OCR Text Extraction
        try:
            ocr_result = _run_ocr(img_np)
        except Exception as exc:
            logger.warning("OCR stage degraded: {exc}", exc=exc)
            ocr_result = OCRAnalysis(has_text=False)
            partial_status = True

        # Stage 3: Face Detection
        try:
            face_result = _run_face_detection(img_np)
        except Exception as exc:
            logger.warning("Face detection stage degraded: {exc}", exc=exc)
            face_result = FaceAnalysis(has_face=False)
            partial_status = True

        # Stage 4: Object Detection & Subject Candidates
        try:
            object_result = _run_object_detection(img_np, face_result)
        except Exception as exc:
            logger.warning("Object detection stage degraded: {exc}", exc=exc)
            object_result = ObjectAnalysis(has_objects=False)
            partial_status = True

        # Stage 5: Color & Lighting
        try:
            color_result = _run_color_analysis(pil_img, img_np)
        except Exception as exc:
            logger.warning("Color analysis stage degraded: {exc}", exc=exc)
            color_result = ColorAnalysis(
                mean_brightness=0.5, contrast_ratio=0.5, mean_saturation=0.5,
                color_temperature=ColorTemperature.NEUTRAL, foreground_background_contrast=0.0
            )
            partial_status = True

        # Stage 6: Composition & Spatial Safe Zones
        try:
            comp_result = _run_composition_analysis(geometry, ocr_result, face_result, object_result, img_np)
        except Exception as exc:
            logger.warning("Composition stage degraded: {exc}", exc=exc)
            comp_result = CompositionAnalysis(
                primary_focal_point=(0.5, 0.5), primary_grid_zone=GridZone.CENTER,
                rule_of_thirds_aligned=False, negative_space_ratio=0.5, clutter_index=0.5,
                edge_density=0.5, text_subject_overlap_detected=False,
                text_subject_overlap_ratio=0.0, youtube_badge_conflict_detected=False
            )
            partial_status = True

        # Stage 7: Mobile Readability
        try:
            mobile_result = _compute_mobile_readability(
                geometry, ocr_result, object_result, color_result, comp_result
            )
        except Exception as exc:
            logger.warning("Mobile readability stage degraded: {exc}", exc=exc)
            mobile_result = MobileReadability(
                subject_area_ratio=0.0, foreground_background_contrast=0.0,
                text_area_ratio=0.0, text_readability_score=0.5, mobile_clarity_score=0.5
            )
            partial_status = True

        # Stage 8: Video Context (Rule-Based)
        try:
            context_result = _extract_video_context(thumbnail_data.metadata)
        except Exception as exc:
            logger.warning("Video context stage degraded: {exc}", exc=exc)
            context_result = VideoContext(
                verified_title=thumbnail_data.metadata.title,
                channel_name=thumbnail_data.metadata.uploader,
            )
            partial_status = True

        # Stage 9: Evidence Attribution
        evidence_trail = _build_evidence_trail(
            geometry, ocr_result, face_result, object_result, color_result, comp_result, context_result
        )

        duration = round(time.perf_counter() - t_start, 4)
        status = AnalysisStatus.PARTIAL if partial_status else AnalysisStatus.SUCCESS

        understanding = ThumbnailUnderstanding(
            video_id=video_id,
            source_thumbnail_path=str(thumbnail_path),
            image_geometry=geometry,
            ocr_analysis=ocr_result,
            face_analysis=face_result,
            object_analysis=object_result,
            color_analysis=color_result,
            composition_analysis=comp_result,
            mobile_readability=mobile_result,
            video_context=context_result,
            evidence_trail=evidence_trail,
            status=status,
            error_message=None,
            duration_seconds=duration,
            analyzed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

        # Stage 10: Atomic Persistence
        try:
            save_understanding(understanding, analysis_dir)
        except Exception as exc:
            logger.warning("Persistence warning for video_id={id}: {exc}", id=video_id, exc=exc)

        logger.info(
            "Thumbnail understanding complete for video_id={id} in {dur:.2f}s (status={status})",
            id=video_id,
            dur=duration,
            status=status.value,
        )
        return understanding

    except Exception as exc:
        duration = round(time.perf_counter() - t_start, 4)
        logger.error("Unhandled exception during thumbnail understanding for video_id={id}: {exc}", id=video_id, exc=exc)
        return ThumbnailUnderstanding(
            video_id=video_id,
            source_thumbnail_path=str(thumbnail_path),
            image_geometry=ImageGeometry(
                width=0, height=0, aspect_ratio=0.0, format="UNKNOWN",
                file_size_bytes=0, sharpness_score=0.0, is_standard_16_9=False
            ),
            ocr_analysis=OCRAnalysis(has_text=False),
            face_analysis=FaceAnalysis(has_face=False),
            object_analysis=ObjectAnalysis(has_objects=False),
            color_analysis=ColorAnalysis(
                mean_brightness=0.0, contrast_ratio=0.0, mean_saturation=0.0,
                color_temperature=ColorTemperature.NEUTRAL, foreground_background_contrast=0.0
            ),
            composition_analysis=CompositionAnalysis(
                primary_focal_point=(0.5, 0.5), primary_grid_zone=GridZone.CENTER,
                rule_of_thirds_aligned=False, negative_space_ratio=1.0, clutter_index=0.0,
                edge_density=0.0, text_subject_overlap_detected=False,
                text_subject_overlap_ratio=0.0, youtube_badge_conflict_detected=False
            ),
            mobile_readability=MobileReadability(
                subject_area_ratio=0.0, foreground_background_contrast=0.0,
                text_area_ratio=0.0, text_readability_score=0.0, mobile_clarity_score=0.0
            ),
            video_context=VideoContext(
                verified_title=thumbnail_data.metadata.title,
                channel_name=thumbnail_data.metadata.uploader,
            ),
            status=AnalysisStatus.ERROR,
            error_message=str(exc),
            duration_seconds=duration,
            analyzed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )


def understand_thumbnail_from_parts(
    metadata: VideoMetadata,
    thumbnail_path: Path | str,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
    force_refresh: bool = False,
) -> ThumbnailUnderstanding:
    """Overload accepting VideoMetadata and thumbnail_path directly."""
    thumbnail_data = ThumbnailData(metadata=metadata, thumbnail_path=str(thumbnail_path))
    return understand_thumbnail(thumbnail_data, analysis_dir=analysis_dir, force_refresh=force_refresh)
