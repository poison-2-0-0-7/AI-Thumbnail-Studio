"""
redesign_specification.py
=========================

Module 5 — Thumbnail Redesign Specification Engine for the AI Thumbnail Studio.

Responsibility
--------------
Consumes the multi-modal analytical report produced by Module 4
(:class:`ThumbnailIntelligence`) and transforms it into a structured,
deterministic-first, content-grounded redesign blueprint
(:class:`RedesignSpecification`).

This specification is subsequently consumed by Module 6 (Prompt Compiler)
to assemble generative prompt packages for local image synthesis (Module 7).

Key Guarantees
--------------
1. 100% Deterministic Execution (Zero LLM/VLM calls, zero hallucinations).
2. Pure CPU execution (0 MB VRAM footprint).
3. Zero new dependencies.
4. Grounded in source visual evidence (never invents fictional people or objects).
5. Outer safety boundary: ``generate_redesign_specification`` never raises
   unhandled exceptions.
6. Decoupled persistence: filesystem write failures do not invalidate
   in-memory results.

Public API
----------
- :func:`generate_redesign_specification` — Primary entry point & outer safety boundary.
- :func:`save_redesign_specification`     — Atomic JSON persistence helper.
- :func:`load_cached_redesign_specification` — Read cached JSON redesign spec.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from loguru import logger

# ---------------------------------------------------------------------------
# Project-level path bootstrap
# ---------------------------------------------------------------------------

_MODULES_DIR: Path = Path(__file__).resolve().parent
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

from config import (  # noqa: E402
    BRIGHTNESS_TARGET_RANGE,
    CLUTTER_HIGH_THRESHOLD,
    CLUTTER_REDUCTION_FACTOR,
    COLOR_TEMPERATURE_FLIP_KEYWORDS,
    CONTRAST_TARGET_RANGE,
    DEFAULT_REDESIGN_SPEC_DIR,
    LOG_DIR,
    MIN_NEGATIVE_SPACE_RATIO,
    MIN_SUBJECT_AREA_RATIO,
    MODULE5_LOG_PATH,
    REDESIGN_SPEC_FILENAME_TEMPLATE,
    RULE_OF_THIRDS_LOW_THRESHOLD,
    SATURATION_TARGET_RANGE,
)
from models import (  # noqa: E402
    BoundingBox,
    ColorDirection,
    ColorProfile,
    CompositionAnalysis,
    DetectedObject,
    FaceAnalysis,
    GeminiReasoning,
    LayoutDirection,
    ObjectDirective,
    OCRResult,
    RedesignSpecification,
    SubjectTreatment,
    TextOverlaySpec,
    ThumbnailIntelligence,
    VideoMetadata,
)

# ---------------------------------------------------------------------------
# Logging Configuration
# ---------------------------------------------------------------------------

_LOG_FORMAT: str = "{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {name} | {message}"


def _configure_logger() -> None:
    """Attach a rotating file sink for Module 5 to the Loguru logger."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.add(
        str(MODULE5_LOG_PATH),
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


class RedesignSpecificationError(Exception):
    """Base exception for all internal errors in Module 5."""


class RedesignInputError(RedesignSpecificationError):
    """Raised on invalid or malformed ThumbnailIntelligence input."""


class AnalysisPersistenceError(RedesignSpecificationError):
    """Raised when the redesign specification report cannot be written to disk."""


# ---------------------------------------------------------------------------
# Strategy Functions
# ---------------------------------------------------------------------------


def _compute_color_direction(
    colors: Optional[ColorProfile],
    reasoning: Optional[GeminiReasoning],
) -> ColorDirection:
    """
    Formulate deterministic color adjustments and target color temperature.

    Compares source brightness, contrast, and saturation against target ranges
    and evaluates reasoning weaknesses for color temperature cast issues.
    """
    if colors is None:
        return ColorDirection(
            target_brightness=0.55,
            target_contrast=0.65,
            target_saturation=0.55,
            warm_or_cool="warm",
            rationale="Default color baseline applied in absence of color profile.",
        )

    # 1. Brightness Adjustment
    if colors.brightness < BRIGHTNESS_TARGET_RANGE[0]:
        target_brightness = 0.55
        b_rationale = "Brighten underexposed thumbnail for mobile visibility and clarity."
    elif colors.brightness > BRIGHTNESS_TARGET_RANGE[1]:
        target_brightness = 0.60
        b_rationale = "Dim overexposed highlights to restore visual depth and subject definition."
    else:
        target_brightness = round(float(colors.brightness), 4)
        b_rationale = "Maintain balanced perceptual luminance."

    # 2. Contrast Adjustment
    if colors.contrast < CONTRAST_TARGET_RANGE[0]:
        target_contrast = 0.65
        c_rationale = "Boost contrast to create clear separation between subject and background."
    elif colors.contrast > CONTRAST_TARGET_RANGE[1]:
        target_contrast = 0.70
        c_rationale = "Smooth excessive contrast harshness."
    else:
        target_contrast = round(float(colors.contrast), 4)
        c_rationale = "Maintain optimal dynamic contrast range."

    # 3. Saturation Adjustment
    if colors.saturation < SATURATION_TARGET_RANGE[0]:
        target_saturation = 0.55
        s_rationale = "Increase color vibrancy to improve visual punch on mobile feeds."
    elif colors.saturation > SATURATION_TARGET_RANGE[1]:
        target_saturation = 0.60
        s_rationale = "Moderate oversaturated tones to prevent color clipping artifacts."
    else:
        target_saturation = round(float(colors.saturation), 4)
        s_rationale = "Maintain natural, appealing color saturation."

    # 4. Color Temperature Adjustment
    has_temp_issue = False
    if reasoning and reasoning.weaknesses:
        for weakness in reasoning.weaknesses:
            w_lower = weakness.lower()
            if any(kw in w_lower for kw in COLOR_TEMPERATURE_FLIP_KEYWORDS):
                has_temp_issue = True
                break

    target_temp: Literal["warm", "cool", "neutral"]
    if has_temp_issue:
        if colors.warm_or_cool == "warm":
            target_temp = "cool"
            t_rationale = "Shift from excessively warm tone to cool tone to correct color cast."
        elif colors.warm_or_cool == "cool":
            target_temp = "warm"
            t_rationale = "Shift from overly cool tone to warm tone to increase viewer engagement."
        else:
            target_temp = "warm"
            t_rationale = "Warm up washed out neutral palette to increase viewer attraction."
    else:
        target_temp = colors.warm_or_cool
        t_rationale = f"Preserve natural {colors.warm_or_cool} color temperature."

    combined_rationale = f"{b_rationale} {c_rationale} {s_rationale} {t_rationale}".strip()

    return ColorDirection(
        target_brightness=target_brightness,
        target_contrast=target_contrast,
        target_saturation=target_saturation,
        warm_or_cool=target_temp,
        rationale=combined_rationale,
    )


def _compute_subject_treatment(
    faces: Optional[FaceAnalysis],
    objects: list[DetectedObject],
    comp: Optional[CompositionAnalysis],
    reasoning: Optional[GeminiReasoning],
) -> SubjectTreatment:
    """
    Determine primary subject resolution, scaling, crop_tighter flag, and target placement.

    Resolves primary subject from faces (first priority) or dominant YOLO object
    (second priority), evaluating area scale and rule-of-thirds power points.
    """
    orig_bbox: Optional[BoundingBox] = None
    subject_kind = "none"

    if faces and faces.faces:
        largest_face = next((f for f in faces.faces if f.is_largest), faces.faces[0])
        orig_bbox = largest_face.bbox
        subject_kind = "face"
    elif objects:
        largest_obj = max(
            objects,
            key=lambda o: (o.bbox.x_max - o.bbox.x_min) * (o.bbox.y_max - o.bbox.y_min),
        )
        orig_bbox = largest_obj.bbox
        subject_kind = f"object ({largest_obj.label})"

    if orig_bbox is None:
        return SubjectTreatment(
            has_subject=False,
            target_bbox=None,
            target_position_label="center",
            crop_tighter=False,
            rationale="No dominant face or focal object detected. Default to balanced center framing.",
        )

    orig_w = orig_bbox.x_max - orig_bbox.x_min
    orig_h = orig_bbox.y_max - orig_bbox.y_min
    orig_area = orig_w * orig_h
    orig_cx = (orig_bbox.x_min + orig_bbox.x_max) / 2.0
    orig_cy = (orig_bbox.y_min + orig_bbox.y_max) / 2.0

    # Subject Scaling & Crop Tighter Logic
    if orig_area < MIN_SUBJECT_AREA_RATIO:
        crop_tighter = True
        target_w = min(0.45, max(0.30, orig_w * 1.50))
        target_h = min(0.85, max(0.55, orig_h * 1.50))
        scale_rationale = (
            "Scale up primary subject by 50% and crop tighter to create instant mobile focal point."
        )
    else:
        crop_tighter = False
        target_w = max(orig_w, 0.30)
        target_h = max(orig_h, 0.55)
        scale_rationale = "Maintain strong subject framing and natural proportion."

    # Power-Third Placement Logic
    if orig_cx > 0.5:
        target_position_label = "right-third"
        target_cx = 2.0 / 3.0
    else:
        target_position_label = "left-third"
        target_cx = 1.0 / 3.0

    target_cy = min(0.60, max(0.40, orig_cy))

    x_min = max(0.0, target_cx - target_w / 2.0)
    x_max = min(1.0, target_cx + target_w / 2.0)
    y_min = max(0.0, target_cy - target_h / 2.0)
    y_max = min(1.0, target_cy + target_h / 2.0)

    target_bbox = BoundingBox(
        x_min=round(x_min, 4),
        y_min=round(y_min, 4),
        x_max=round(x_max, 4),
        y_max=round(y_max, 4),
    )

    rot_score = comp.rule_of_thirds_score if comp is not None else 0.5
    if rot_score < RULE_OF_THIRDS_LOW_THRESHOLD:
        pos_rationale = (
            f"Reposition primary {subject_kind} to {target_position_label} "
            f"power-third intersection to optimize visual hierarchy."
        )
    else:
        pos_rationale = f"Anchor primary {subject_kind} firmly in {target_position_label}."

    combined_rationale = f"{scale_rationale} {pos_rationale}".strip()

    return SubjectTreatment(
        has_subject=True,
        target_bbox=target_bbox,
        target_position_label=target_position_label,
        crop_tighter=crop_tighter,
        rationale=combined_rationale,
    )


def _compute_text_overlay_spec(
    ocr: Optional[OCRResult],
    subject_treatment: SubjectTreatment,
    comp: Optional[CompositionAnalysis],
    reasoning: Optional[GeminiReasoning],
) -> TextOverlaySpec:
    """
    Formulate spatial safe zones and placement for typography overlay.

    Ensures text safe zone sits on the opposite third of the primary subject
    and adds the subject box + YouTube bottom-right timestamp badge to avoid_zones.
    """
    avoid_zones: list[BoundingBox] = []

    # Mandatory Avoid Zone 1: YouTube Bottom-Right Duration Badge
    avoid_zones.append(
        BoundingBox(x_min=0.75, y_min=0.80, x_max=1.0, y_max=1.0)
    )

    # Mandatory Avoid Zone 2: Primary Subject Target Bounding Box
    if subject_treatment.has_subject and subject_treatment.target_bbox is not None:
        avoid_zones.append(subject_treatment.target_bbox)

    clutter_score = comp.clutter_score if comp is not None else 0.0
    text_overlaps = comp.text_overlaps_subject if comp is not None else False

    has_ocr_text = bool(ocr and ocr.visible_text and ocr.visible_text.strip())

    if has_ocr_text:
        if clutter_score > 0.75 and text_overlaps:
            include_text = False
            rationale = (
                "Exclude cluttered overlay text that severely collides with the primary subject "
                "to prioritize visual punch."
            )
            placement_zone = None
        else:
            include_text = True
            if subject_treatment.target_position_label == "right-third":
                placement_zone = BoundingBox(x_min=0.05, y_min=0.10, x_max=0.50, y_max=0.45)
                rationale = (
                    "Retain concise text overlay positioned in top-left safe zone "
                    "opposite the right-anchored subject."
                )
            elif subject_treatment.target_position_label == "left-third":
                placement_zone = BoundingBox(x_min=0.50, y_min=0.10, x_max=0.95, y_max=0.45)
                rationale = (
                    "Retain concise text overlay positioned in top-right safe zone "
                    "opposite the left-anchored subject."
                )
            else:
                placement_zone = BoundingBox(x_min=0.05, y_min=0.10, x_max=0.50, y_max=0.40)
                rationale = "Retain concise text overlay positioned in top-left safe zone."
    else:
        include_text = False
        placement_zone = None
        rationale = "No existing text detected; prioritize clean visual storytelling without added typography."

    return TextOverlaySpec(
        include_text=include_text,
        placement_zone=placement_zone,
        avoid_zones=avoid_zones,
        rationale=rationale.strip(),
    )


def _compute_layout_direction(
    comp: Optional[CompositionAnalysis],
    subject_treatment: SubjectTreatment,
) -> LayoutDirection:
    """
    Formulate target negative space, target clutter score, and focal zone.

    Enforces target negative space expansion when overcrowded and clutter reduction
    when clutter exceeds threshold.
    """
    orig_neg = comp.negative_space_ratio if comp is not None else 0.35
    orig_clutter = comp.clutter_score if comp is not None else 0.30

    if orig_neg < MIN_NEGATIVE_SPACE_RATIO:
        target_neg = round(float(min(0.45, max(0.30, orig_neg * 1.30))), 4)
        neg_rationale = (
            f"Expand negative space from {orig_neg:.0%} to {target_neg:.0%} "
            f"to reduce visual crowding."
        )
    else:
        target_neg = round(float(orig_neg), 4)
        neg_rationale = f"Maintain healthy {target_neg:.0%} negative space ratio."

    if orig_clutter > CLUTTER_HIGH_THRESHOLD:
        target_clutter = round(float(orig_clutter * CLUTTER_REDUCTION_FACTOR), 4)
        clutter_rationale = (
            f"Reduce visual clutter from {orig_clutter:.2f} down to {target_clutter:.2f} "
            f"by removing peripheral background elements."
        )
    else:
        target_clutter = round(float(orig_clutter), 4)
        clutter_rationale = f"Maintain clean clutter score of {target_clutter:.2f}."

    if subject_treatment.has_subject and subject_treatment.target_bbox is not None:
        focal_zone = subject_treatment.target_bbox
    else:
        focal_zone = BoundingBox(x_min=0.25, y_min=0.20, x_max=0.75, y_max=0.80)

    combined_rationale = (
        f"{neg_rationale} {clutter_rationale} "
        f"Focal zone anchored to primary {subject_treatment.target_position_label}."
    ).strip()

    return LayoutDirection(
        target_negative_space_ratio=target_neg,
        target_clutter_score=target_clutter,
        focal_zone=focal_zone,
        rationale=combined_rationale,
    )


def _compute_object_directives(
    objects: list[DetectedObject],
    primary_subject_bbox: Optional[BoundingBox],
    clutter_score: float,
    reasoning: Optional[GeminiReasoning],
) -> list[ObjectDirective]:
    """
    Assign deterministic actions ('preserve', 'include', 'remove') to detected objects.

    Preserves primary subjects and elements listed in reasoning.elements_to_preserve;
    removes peripheral clutter items when clutter is high or confidence is marginal;
    includes supporting contextual objects.
    """
    directives: list[ObjectDirective] = []

    preserve_list: list[str] = (
        [item.strip().lower() for item in reasoning.elements_to_preserve if item and item.strip()]
        if (reasoning and reasoning.elements_to_preserve)
        else []
    )

    for obj in objects:
        label = obj.label
        label_lower = label.lower()
        conf = obj.confidence

        is_explicit_preserve = any(
            label_lower in p or p in label_lower for p in preserve_list
        )

        is_primary_subject = False
        if primary_subject_bbox is not None:
            # Check intersection/IoU with primary subject bbox
            ix_min = max(obj.bbox.x_min, primary_subject_bbox.x_min)
            iy_min = max(obj.bbox.y_min, primary_subject_bbox.y_min)
            ix_max = min(obj.bbox.x_max, primary_subject_bbox.x_max)
            iy_max = min(obj.bbox.y_max, primary_subject_bbox.y_max)
            iw = max(0.0, ix_max - ix_min)
            ih = max(0.0, iy_max - iy_min)
            inter_area = iw * ih
            obj_area = (obj.bbox.x_max - obj.bbox.x_min) * (obj.bbox.y_max - obj.bbox.y_min)
            if obj_area > 0 and (inter_area / obj_area) > 0.50:
                is_primary_subject = True

        if is_explicit_preserve or is_primary_subject:
            action: Literal["include", "remove", "preserve"] = "preserve"
            rationale = (
                f"Preserve core visual subject '{label}' (confidence: {conf:.2f}) "
                f"as primary composition anchor."
            )
        elif clutter_score > CLUTTER_HIGH_THRESHOLD or conf < 0.45:
            action = "remove"
            rationale = (
                f"Remove secondary object '{label}' (confidence: {conf:.2f}) "
                f"to declutter composition."
            )
        else:
            action = "include"
            rationale = f"Include supporting contextual object '{label}' (confidence: {conf:.2f})."

        directives.append(
            ObjectDirective(
                label=label,
                action=action,
                rationale=rationale,
            )
        )

    return directives


def _aggregate_elements_to_preserve(
    faces: Optional[FaceAnalysis],
    object_directives: list[ObjectDirective],
    reasoning: Optional[GeminiReasoning],
) -> list[str]:
    """Compile verified list of critical visual assets that must survive redesign."""
    preserved: list[str] = []

    # 1. Add elements from Module 4 AI reasoning
    if reasoning and reasoning.elements_to_preserve:
        for item in reasoning.elements_to_preserve:
            clean_item = item.strip()
            if clean_item and clean_item not in preserved:
                preserved.append(clean_item)

    # 2. Add creator face if present
    if faces and faces.has_face:
        face_label = "Creator facial expression"
        if face_label not in preserved:
            preserved.insert(0, face_label)

    # 3. Add preserved objects
    for directive in object_directives:
        if directive.action == "preserve":
            if directive.label not in preserved:
                preserved.append(directive.label)

    return preserved


# ---------------------------------------------------------------------------
# Persistence Helpers
# ---------------------------------------------------------------------------


def save_redesign_specification(
    spec: RedesignSpecification,
    output_dir: Path = DEFAULT_REDESIGN_SPEC_DIR,
) -> Path:
    """
    Atomically persist a RedesignSpecification record to disk as JSON.

    Writes to a sibling temporary file (.tmp) before atomically replacing
    the destination file.

    Raises:
        AnalysisPersistenceError: If filesystem write fails.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / REDESIGN_SPEC_FILENAME_TEMPLATE.format(video_id=spec.video_id)
    tmp_path = target.with_suffix(".tmp")

    try:
        tmp_path.write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(target)
        logger.info("Redesign specification persisted: {path}", path=str(target))
        return target
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        logger.warning(
            "Failed to persist redesign spec for video_id={id}: {exc}",
            id=spec.video_id,
            exc=str(exc),
        )
        raise AnalysisPersistenceError(f"Could not persist {target}: {exc}") from exc


def load_cached_redesign_specification(
    video_id: str,
    output_dir: Path = DEFAULT_REDESIGN_SPEC_DIR,
) -> Optional[RedesignSpecification]:
    """Load previously generated redesign specification if present on disk."""
    output_dir = Path(output_dir)
    target = output_dir / REDESIGN_SPEC_FILENAME_TEMPLATE.format(video_id=video_id)
    if not target.exists() or not target.is_file():
        return None
    try:
        return RedesignSpecification.model_validate_json(target.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(
            "Corrupted redesign spec cache for video_id={id}, ignoring: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return None


# ---------------------------------------------------------------------------
# Public API & Final Safety Boundary
# ---------------------------------------------------------------------------


def generate_redesign_specification(
    intelligence: ThumbnailIntelligence,
    metadata: Optional[VideoMetadata] = None,
    output_dir: Path = DEFAULT_REDESIGN_SPEC_DIR,
) -> RedesignSpecification:
    """
    Formulate a structured, deterministic redesign specification for a thumbnail.

    Consumes multi-modal ThumbnailIntelligence from Module 4, applies deterministic
    composition, color, subject, and layout decision rules, atomically persists
    the resulting JSON specification, and returns a frozen RedesignSpecification.

    Guarantees:
        - NEVER raises an unhandled exception (outer safety boundary).
        - 100% deterministic and reproducible (0 AI/LLM calls).
        - 0 MB VRAM / Pure CPU execution.
        - Returns status="error" if the input intelligence is invalid or missing.
        - Returns status="success" even under degraded Module 4 outputs.
        - Returns the valid in-memory record even if disk persistence fails.

    Args:
        intelligence: Verified output from Module 4.
        metadata: Optional creator video metadata from Module 2.
        output_dir: Directory where the output JSON specification is persisted.

    Returns:
        A frozen RedesignSpecification model instance.
    """
    start_time = time.perf_counter()
    video_id = "unknown"
    source_thumbnail_path = ""

    try:
        # --- Stage 1: Input Validation ---
        if intelligence is None:
            duration = round(time.perf_counter() - start_time, 4)
            logger.error("generate_redesign_specification received None input")
            return RedesignSpecification(
                video_id="unknown",
                source_thumbnail_path="",
                color_direction=ColorDirection(),
                subject_treatment=SubjectTreatment(),
                text_overlay=TextOverlaySpec(),
                layout_direction=LayoutDirection(),
                object_directives=[],
                elements_to_preserve=[],
                overall_rationale="",
                source_ctr_potential_score=0.5,
                source_curiosity_gap_score=0.5,
                source_content_mismatch_detected=False,
                status="error",
                error_message="ThumbnailIntelligence input is None",
                duration_seconds=duration,
                generated_at=datetime.now(timezone.utc).isoformat(),
            )

        raw_vid = str(getattr(intelligence, "video_id", "") or "").strip()
        source_thumbnail_path = str(getattr(intelligence, "thumbnail_path", "") or "").strip()

        if not raw_vid:
            duration = round(time.perf_counter() - start_time, 4)
            logger.error("ThumbnailIntelligence has empty video_id")
            return RedesignSpecification(
                video_id="unknown",
                source_thumbnail_path=source_thumbnail_path,
                color_direction=ColorDirection(),
                subject_treatment=SubjectTreatment(),
                text_overlay=TextOverlaySpec(),
                layout_direction=LayoutDirection(),
                object_directives=[],
                elements_to_preserve=[],
                overall_rationale="",
                source_ctr_potential_score=0.5,
                source_curiosity_gap_score=0.5,
                source_content_mismatch_detected=False,
                status="error",
                error_message="Invalid or empty video_id in ThumbnailIntelligence",
                duration_seconds=duration,
                generated_at=datetime.now(timezone.utc).isoformat(),
            )

        video_id = raw_vid

        if intelligence.status == "error":
            duration = round(time.perf_counter() - start_time, 4)
            err_msg = intelligence.error_message or "Module 4 analysis status is error"
            logger.warning(
                "Propagating error status from intelligence for video_id={id}: {msg}",
                id=video_id,
                msg=err_msg,
            )
            return RedesignSpecification(
                video_id=video_id,
                source_thumbnail_path=source_thumbnail_path,
                color_direction=ColorDirection(),
                subject_treatment=SubjectTreatment(),
                text_overlay=TextOverlaySpec(),
                layout_direction=LayoutDirection(),
                object_directives=[],
                elements_to_preserve=[],
                overall_rationale="",
                source_ctr_potential_score=0.5,
                source_curiosity_gap_score=0.5,
                source_content_mismatch_detected=False,
                status="error",
                error_message=err_msg,
                duration_seconds=duration,
                generated_at=datetime.now(timezone.utc).isoformat(),
            )

        logger.info(
            "Starting redesign specification generation for video_id={id}",
            id=video_id,
        )

        # Baseline scores from Module 4
        reasoning = intelligence.reasoning
        source_ctr = reasoning.ctr_potential_score if reasoning else 0.5
        source_curiosity = reasoning.curiosity_gap_score if reasoning else 0.5
        source_mismatch = reasoning.content_mismatch_detected if reasoning else False

        # --- Stage 2: Color Strategy Formulation ---
        color_direction = _compute_color_direction(intelligence.colors, reasoning)

        # --- Stage 3: Subject & Object Treatment ---
        subject_treatment = _compute_subject_treatment(
            faces=intelligence.faces,
            objects=intelligence.objects,
            comp=intelligence.composition,
            reasoning=reasoning,
        )

        clutter_score = (
            intelligence.composition.clutter_score
            if intelligence.composition is not None
            else 0.0
        )
        object_directives = _compute_object_directives(
            objects=intelligence.objects,
            primary_subject_bbox=subject_treatment.target_bbox,
            clutter_score=clutter_score,
            reasoning=reasoning,
        )

        # --- Stage 4: Composition & Text Strategy ---
        text_overlay = _compute_text_overlay_spec(
            ocr=intelligence.ocr,
            subject_treatment=subject_treatment,
            comp=intelligence.composition,
            reasoning=reasoning,
        )

        layout_direction = _compute_layout_direction(
            comp=intelligence.composition,
            subject_treatment=subject_treatment,
        )

        # --- Stage 5: Preservation List & Synthesis ---
        elements_to_preserve = _aggregate_elements_to_preserve(
            faces=intelligence.faces,
            object_directives=object_directives,
            reasoning=reasoning,
        )

        overall_rationale = (
            f"Redesign objective: Optimize thumbnail for high mobile CTR and narrative clarity. "
            f"Subject Strategy: {subject_treatment.rationale} "
            f"Composition: Rebalance layout to achieve {layout_direction.target_negative_space_ratio:.0%} negative space. "
            f"Color: Adjust brightness to {color_direction.target_brightness:.2f} and contrast to {color_direction.target_contrast:.2f} ({color_direction.warm_or_cool} tone). "
            f"Text: {text_overlay.rationale}"
        ).strip()

        duration = round(time.perf_counter() - start_time, 4)

        spec = RedesignSpecification(
            video_id=video_id,
            source_thumbnail_path=source_thumbnail_path,
            color_direction=color_direction,
            subject_treatment=subject_treatment,
            text_overlay=text_overlay,
            layout_direction=layout_direction,
            object_directives=object_directives,
            elements_to_preserve=elements_to_preserve,
            overall_rationale=overall_rationale,
            source_ctr_potential_score=source_ctr,
            source_curiosity_gap_score=source_curiosity,
            source_content_mismatch_detected=source_mismatch,
            status="success",
            error_message=None,
            duration_seconds=duration,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

        # --- Persistence (Decoupled: failure does not invalidate in-memory record) ---
        try:
            save_redesign_specification(spec, output_dir)
        except Exception as exc:
            logger.warning(
                "Persistence failed for video_id={id}, returning valid in-memory record: {exc}",
                id=video_id,
                exc=str(exc),
            )

        logger.info(
            "Redesign specification complete for video_id={id}: status=success, duration={dur:.4f}s",
            id=video_id,
            dur=duration,
        )
        return spec

    except Exception as exc:
        duration = round(time.perf_counter() - start_time, 4)
        logger.critical(
            "Unhandled top-level crash in generate_redesign_specification for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return RedesignSpecification(
            video_id=video_id,
            source_thumbnail_path=source_thumbnail_path,
            color_direction=ColorDirection(),
            subject_treatment=SubjectTreatment(),
            text_overlay=TextOverlaySpec(),
            layout_direction=LayoutDirection(),
            object_directives=[],
            elements_to_preserve=[],
            overall_rationale="",
            source_ctr_potential_score=0.5,
            source_curiosity_gap_score=0.5,
            source_content_mismatch_detected=False,
            status="error",
            error_message=f"Unhandled internal failure in generate_redesign_specification: {exc}",
            duration_seconds=duration,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )
