"""
prompt_compiler.py
==================

Module 6 — Thumbnail Prompt Compiler Engine for the AI Thumbnail Studio.

Responsibility
--------------
Consumes the structured redesign blueprint produced by Module 5
(:class:`RedesignSpecification`) and optional verified creator context
(:class:`VideoMetadata`), and compiles them deterministically into a complete,
generative-model-agnostic prompt package (:class:`PromptPackage`).

This package is subsequently consumed by Module 7 (Image Generation Engine).

Key Guarantees
--------------
1. 100% Deterministic Compilation (Zero LLM/VLM calls, zero hallucinations).
2. Pure CPU execution (0 MB VRAM footprint).
3. Zero new dependencies.
4. Source-grounded instructions (preserves source subject identity, never invents
   fictional people, objects, props, or headline copy).
5. Outer safety boundary: ``compile_prompt_package`` never raises unhandled exceptions.
6. Decoupled persistence: filesystem write failures do not invalidate in-memory results.

Public API
----------
- :func:`compile_prompt_package`     — Primary entry point & outer safety boundary.
- :func:`save_prompt_package`        — Atomic JSON persistence helper.
- :func:`load_cached_prompt_package` — Read cached JSON prompt package.
"""

from __future__ import annotations

import hashlib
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
    BASE_NEGATIVE_PROMPT_TERMS,
    BASE_QUALITY_TAGS,
    BASE_RENDERING_CONSTRAINTS,
    DEFAULT_ASPECT_RATIO,
    DEFAULT_GENERATION_HEIGHT,
    DEFAULT_GENERATION_WIDTH,
    DEFAULT_GUIDANCE_SCALE,
    DEFAULT_INFERENCE_STEPS,
    DEFAULT_MIN_RESOLUTION_PX,
    DEFAULT_MODEL_NAME,
    DEFAULT_NEGATIVE_PROMPT_WEIGHT,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_SAMPLER,
    DEFAULT_STYLE_PRESET,
    LOG_DIR,
    MODULE6_LOG_PATH,
    PROMPT_PACKAGE_FILENAME_TEMPLATE,
    SEED_HASH_MODULUS,
)
from models import (  # noqa: E402
    BoundingBox,
    ColorDirection,
    GenerationParameters,
    LayoutDirection,
    ModelSettings,
    ObjectDirective,
    PromptPackage,
    QualityParameters,
    RedesignSpecification,
    SubjectTreatment,
    TextOverlaySpec,
    VideoMetadata,
)

# ---------------------------------------------------------------------------
# Logging Configuration
# ---------------------------------------------------------------------------

_LOG_FORMAT: str = "{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {name} | {message}"


def _configure_logger() -> None:
    """Attach a rotating file sink for Module 6 to the Loguru logger."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.add(
        str(MODULE6_LOG_PATH),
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


class PromptCompilerError(Exception):
    """Base exception for all internal errors in Module 6."""


class PromptCompilerInputError(PromptCompilerError):
    """Raised on invalid or malformed RedesignSpecification input."""


class PromptPackagePersistenceError(PromptCompilerError):
    """Raised when the prompt package cannot be written to disk."""


# ---------------------------------------------------------------------------
# Sub-Compilers & Helper Functions
# ---------------------------------------------------------------------------


def _compute_deterministic_seed(video_id: str) -> int:
    """Derive a stable 32-bit unsigned integer seed from the video_id."""
    clean_id = str(video_id).strip()
    digest = hashlib.sha256(clean_id.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % SEED_HASH_MODULUS


def _compile_subject_instructions(
    subject_treatment: Optional[SubjectTreatment],
    elements_to_preserve: list[str],
) -> str:
    """
    Compile deterministic subject framing, positioning, and identity preservation instructions.

    Enforces creator subject preservation without inventing unverified biometric attributes
    or substituting celebrities.
    """
    if subject_treatment and subject_treatment.has_subject:
        # 1. Framing and Scale
        if subject_treatment.crop_tighter:
            framing = (
                "Prominent medium-close framing scaled up to anchor the composition "
                "(cropped tighter by 50% for instant mobile feed visibility)."
            )
        else:
            framing = "Balanced primary subject framing maintaining natural proportions."

        # 2. Grid Positioning
        pos_label = subject_treatment.target_position_label or "center"
        placement = f"Anchor the primary subject along the {pos_label} vertical power grid line."

        # 3. Bounding Box Coordinates (if present)
        bbox_clause = ""
        if subject_treatment.target_bbox is not None:
            tb = subject_treatment.target_bbox
            bbox_clause = (
                f"Target subject placement zone: [x_min: {tb.x_min:.2f}, "
                f"y_min: {tb.y_min:.2f}, x_max: {tb.x_max:.2f}, y_max: {tb.y_max:.2f}]."
            )

        # 4. Identity Preservation
        preservation = (
            "Preserve the source subject's visual identity, recognizable facial features, "
            "expression, and appearance. Do not replace the subject with another person. "
            "Do not introduce additional people. Do not identify or name the subject."
        )

        parts = [framing, placement, bbox_clause, preservation]
        return " ".join(p for p in parts if p).strip()

    return (
        "No dominant human subject detected. Compose a balanced scene focusing on contextual "
        "environment and focal objects centered within the frame."
    )


def _compile_background_instructions(
    layout_direction: Optional[LayoutDirection],
    color_direction: Optional[ColorDirection],
    metadata: Optional[VideoMetadata],
) -> str:
    """
    Compile background composition, depth-of-field, and luminance separation directives.

    Incorporates verified thematic context from metadata when available without inventing
    unsupported props or scene elements.
    """
    # 1. Clutter & Depth of Field
    target_clutter = layout_direction.target_clutter_score if layout_direction else 0.30
    target_neg = layout_direction.target_negative_space_ratio if layout_direction else 0.35

    if target_clutter < 0.50 or target_neg >= 0.30:
        bg_style = (
            "Clean, uncluttered background with subtle atmospheric depth-of-field blur "
            "isolating the foreground subject."
        )
    else:
        bg_style = "Contextual environment providing clear narrative backing without distracting clutter."

    # 2. Foreground/Background Separation
    target_contrast = color_direction.target_contrast if color_direction else 0.50
    separation = ""
    if target_contrast >= 0.60:
        separation = "Ensure distinct luminance separation between foreground subject and background layer."

    # 3. Thematic Context from Metadata (if present and verified)
    thematic_context = ""
    if metadata and metadata.categories:
        clean_cats = [c.strip() for c in metadata.categories if c and c.strip()]
        if clean_cats:
            thematic_context = f"Thematic context: {', '.join(clean_cats)}."

    parts = [bg_style, separation, thematic_context]
    return " ".join(p for p in parts if p).strip()


def _compile_typography_instructions(text_overlay: Optional[TextOverlaySpec]) -> str:
    """
    Compile spatial safe-zone guidance and styling for text overlay.

    Never invents new headline copy; guides spatial placement and avoid zones for existing text.
    """
    if text_overlay and text_overlay.include_text:
        # 1. Placement Zone
        if text_overlay.placement_zone is not None:
            pz = text_overlay.placement_zone
            placement = (
                f"Position bold, high-contrast overlay text strictly within the designated safe zone: "
                f"[x_min: {pz.x_min:.2f}, y_min: {pz.y_min:.2f}, x_max: {pz.x_max:.2f}, y_max: {pz.y_max:.2f}]."
            )
        else:
            placement = (
                "Position bold, high-contrast overlay text within designated safe zone opposite the primary subject."
            )

        # 2. Avoid Zones
        avoid_subject = "Strictly avoid placing typography over the primary subject area."
        avoid_youtube = (
            "Strictly avoid placing typography within the YouTube duration badge safe zone "
            "(bottom-right: [x: 0.75-1.00, y: 0.80-1.00])."
        )

        # 3. Styling & Legibility
        styling = (
            "Render with clean, bold typography, maximum luminance contrast against background, "
            "and thick drop shadow or backing card for mobile legibility."
        )

        # 4. Anti-Hallucination Copy Constraint
        copy_constraint = (
            "Do not invent new text copy or headlines; only position existing text elements within the safe zone."
        )

        parts = [placement, avoid_subject, avoid_youtube, styling, copy_constraint]
        return " ".join(parts).strip()

    return (
        "Do not render any text overlay, headlines, captions, or typography on the canvas. "
        "Keep the composition purely visual."
    )


def _compile_composition_instructions(
    layout_direction: Optional[LayoutDirection],
    subject_treatment: Optional[SubjectTreatment],
) -> str:
    """
    Compile 16:9 canvas dimensions, rule-of-thirds power intersections, and negative space targets.
    """
    canvas = "Widescreen 16:9 canvas (1280x720)."

    pos_label = (
        subject_treatment.target_position_label
        if (subject_treatment and subject_treatment.has_subject)
        else "center"
    )
    grid = f"Align visual hierarchy with rule-of-thirds power intersections. Primary focal zone anchored at {pos_label}."

    target_neg = layout_direction.target_negative_space_ratio if layout_direction else 0.35
    neg_space = (
        f"Maintain approximately {target_neg:.0%} clean negative space around focal elements "
        f"to ensure visual clarity at small mobile scales."
    )

    if pos_label in ("left-third", "right-third"):
        balance = (
            f"Establish clean visual balance with the primary subject anchored on the {pos_label} "
            f"and supporting context on the opposite side."
        )
    else:
        balance = "Establish balanced visual hierarchy centered on primary focal elements."

    parts = [canvas, grid, neg_space, balance]
    return " ".join(parts).strip()


def _compile_lighting_instructions(color_direction: Optional[ColorDirection]) -> str:
    """Compile key lighting, rim lighting, and fill light instructions from color direction."""
    target_brightness = color_direction.target_brightness if color_direction else 0.55
    target_contrast = color_direction.target_contrast if color_direction else 0.65

    if target_brightness >= 0.55:
        key_light = "Bright, vibrant commercial-style key lighting illuminating the subject with clear edge separation."
    else:
        key_light = "Balanced, natural directional lighting with controlled highlight roll-off."

    if target_contrast >= 0.65:
        rim_light = (
            "High-contrast dynamic rim lighting and deep shadow definition to create visual punch "
            "across dark and light mode feeds."
        )
    else:
        rim_light = "Smooth, even fill lighting minimizing harsh shadows."

    return f"{key_light} {rim_light}".strip()


def _compile_color_instructions(color_direction: Optional[ColorDirection]) -> str:
    """Compile color temperature, grading, and saturation instructions from color direction."""
    tone = color_direction.warm_or_cool if color_direction else "neutral"
    target_sat = color_direction.target_saturation if color_direction else 0.55

    if tone == "warm":
        temp_inst = "Warm-toned color grading with rich golden hour and vibrant amber accents."
    elif tone == "cool":
        temp_inst = "Cool-toned color grading with crisp cyan and deep blue accents."
    else:
        temp_inst = "Natural, color-neutral grading with balanced chromatic harmony."

    if target_sat >= 0.55:
        sat_inst = "Punchy, saturated color palette tuned for high mobile CTR without color clipping artifacts."
    else:
        sat_inst = "Controlled, natural saturation preserving realistic skin tones and material textures."

    return f"{temp_inst} {sat_inst}".strip()


def _compile_object_placement(object_directives: list[ObjectDirective]) -> list[str]:
    """
    Format object directives into uppercase-prefixed PRESERVE, INCLUDE, and REMOVE statements.
    """
    directives: list[str] = []
    for d in object_directives:
        label = d.label.strip()
        if not label:
            continue
        if d.action == "preserve":
            directives.append(
                f"PRESERVE: '{label}' — Maintain recognizable visual identity and core placement "
                f"as a primary compositional element."
            )
        elif d.action == "include":
            directives.append(
                f"INCLUDE: '{label}' — Retain as supporting contextual foreground/midground element."
            )
        elif d.action == "remove":
            directives.append(
                f"REMOVE: '{label}' — Eliminate peripheral clutter item to streamline visual focus."
            )
    return directives


def _compile_positive_prompt(
    subject_inst: str,
    bg_inst: str,
    lighting_inst: str,
    color_inst: str,
    comp_inst: str,
    elements_to_preserve: list[str],
    quality_tags: list[str],
) -> str:
    """Assemble a unified, information-dense master positive prompt."""
    header = "Professional YouTube thumbnail, 16:9 widescreen composition."

    preservation_clause = ""
    clean_elements = [e.strip() for e in elements_to_preserve if e and e.strip()]
    if clean_elements:
        preservation_clause = f"Preserving source elements: {', '.join(clean_elements)}."

    quality_clause = ", ".join(quality_tags) if quality_tags else ""

    parts = [
        header,
        subject_inst,
        bg_inst,
        lighting_inst,
        color_inst,
        comp_inst,
        preservation_clause,
        quality_clause,
    ]
    return " ".join(p for p in parts if p).strip()


def _compile_negative_prompt(object_directives: list[ObjectDirective]) -> str:
    """
    Assemble a unified negative prompt combining base defects, clutter exclusions,
    and anti-hallucination guardrails.
    """
    base_terms = ", ".join(BASE_NEGATIVE_PROMPT_TERMS)

    removed_labels = [
        d.label.strip()
        for d in object_directives
        if d.action == "remove" and d.label.strip()
    ]
    clutter_clause = f"unwanted clutter: {', '.join(removed_labels)}" if removed_labels else ""

    anti_hallucination_clause = (
        "unsupported text, invented props, celebrity substitution, cropped faces, "
        "visual noise, dark underexposed corners, oversaturated clipping"
    )

    parts = [base_terms, clutter_clause, anti_hallucination_clause]
    return ", ".join(p for p in parts if p).strip()


def _compile_rendering_constraints() -> list[str]:
    """Assemble standardized rendering constraints and canvas safe boundaries."""
    constraints = list(BASE_RENDERING_CONSTRAINTS)
    constraints.append("Canvas dimensions: 1280x720 pixels (16:9 aspect ratio).")
    constraints.append(
        "Do not place key subject elements or critical details inside the bottom-right "
        "timestamp zone (x: 0.75-1.00, y: 0.80-1.00)."
    )
    return constraints


def _compile_safety_constraints() -> list[str]:
    """
    Assemble standardized safety constraints respecting source creator preservation.
    """
    return [
        "Do not depict unverified or non-source individuals; preserve only the verified source subject "
        "without naming or biometric identification.",
        "Do not reproduce copyrighted characters, logos, or branded imagery.",
        "Do not include graphic violence, gore, or sexual content.",
        "Do not include misleading medical, financial, or safety claims in any rendered text.",
    ]


# ---------------------------------------------------------------------------
# Persistence Helpers
# ---------------------------------------------------------------------------


def save_prompt_package(
    package: PromptPackage,
    output_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
) -> Path:
    """
    Atomically persist a PromptPackage record to disk as JSON.

    Writes to a sibling temporary file (.tmp) before atomically replacing
    the destination file.

    Raises:
        PromptPackagePersistenceError: If filesystem write fails.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / PROMPT_PACKAGE_FILENAME_TEMPLATE.format(video_id=package.video_id)
    tmp_path = target.with_suffix(".tmp")

    try:
        tmp_path.write_text(package.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(target)
        logger.info("Prompt package persisted: {path}", path=str(target))
        return target
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        logger.warning(
            "Failed to persist prompt package for video_id={id}: {exc}",
            id=package.video_id,
            exc=str(exc),
        )
        raise PromptPackagePersistenceError(f"Could not persist {target}: {exc}") from exc


def load_cached_prompt_package(
    video_id: str,
    output_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
) -> Optional[PromptPackage]:
    """Load previously compiled prompt package if present on disk."""
    output_dir = Path(output_dir)
    target = output_dir / PROMPT_PACKAGE_FILENAME_TEMPLATE.format(video_id=video_id)
    if not target.exists() or not target.is_file():
        return None
    try:
        return PromptPackage.model_validate_json(target.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(
            "Corrupted prompt package cache for video_id={id}, ignoring: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return None


# ---------------------------------------------------------------------------
# Public API & Final Safety Boundary
# ---------------------------------------------------------------------------


def compile_prompt_package(
    spec: RedesignSpecification,
    metadata: Optional[VideoMetadata] = None,
    output_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
) -> PromptPackage:
    """
    Compile a structured, deterministic generative prompt package from a RedesignSpecification.

    Translates redesign strategy, spatial safe zones, subject treatment, and colorimetric targets
    into a provider-neutral PromptPackage.

    Guarantees:
        - NEVER raises an unhandled exception (outer safety boundary).
        - 100% deterministic and reproducible (0 AI/LLM calls).
        - 0 MB VRAM / Pure CPU execution.
        - Preserves source creator identity without inventing unverified attributes.
        - Returns status="error" if the input specification is invalid or missing.
        - Returns the valid in-memory record even if disk persistence fails.

    Args:
        spec: Verified redesign specification from Module 5.
        metadata: Optional creator video metadata from Module 2.
        output_dir: Directory where the output JSON prompt package is persisted.

    Returns:
        A frozen PromptPackage model instance.
    """
    start_time = time.perf_counter()
    video_id = "unknown"

    try:
        # --- Stage 1: Input Validation ---
        if spec is None:
            duration = round(time.perf_counter() - start_time, 4)
            logger.error("compile_prompt_package received None input")
            return PromptPackage(
                video_id="unknown",
                positive_prompt="",
                negative_prompt="",
                subject_instructions="",
                background_instructions="",
                typography_instructions="",
                composition_instructions="",
                lighting_instructions="",
                color_instructions="",
                object_placement=[],
                rendering_constraints=_compile_rendering_constraints(),
                safety_constraints=_compile_safety_constraints(),
                generation_parameters=GenerationParameters(),
                quality_parameters=QualityParameters(),
                model_settings=ModelSettings(),
                status="error",
                error_message="RedesignSpecification input is None",
                duration_seconds=duration,
                generated_at=datetime.now(timezone.utc).isoformat(),
            )

        raw_vid = str(getattr(spec, "video_id", "") or "").strip()
        if not raw_vid:
            duration = round(time.perf_counter() - start_time, 4)
            logger.error("RedesignSpecification has empty video_id")
            return PromptPackage(
                video_id="unknown",
                positive_prompt="",
                negative_prompt="",
                subject_instructions="",
                background_instructions="",
                typography_instructions="",
                composition_instructions="",
                lighting_instructions="",
                color_instructions="",
                object_placement=[],
                rendering_constraints=_compile_rendering_constraints(),
                safety_constraints=_compile_safety_constraints(),
                generation_parameters=GenerationParameters(),
                quality_parameters=QualityParameters(),
                model_settings=ModelSettings(),
                status="error",
                error_message="Invalid or empty video_id in RedesignSpecification",
                duration_seconds=duration,
                generated_at=datetime.now(timezone.utc).isoformat(),
            )

        video_id = raw_vid

        if spec.status == "error":
            duration = round(time.perf_counter() - start_time, 4)
            err_msg = spec.error_message or "Module 5 specification status is error"
            logger.warning(
                "Propagating error status from specification for video_id={id}: {msg}",
                id=video_id,
                msg=err_msg,
            )
            return PromptPackage(
                video_id=video_id,
                positive_prompt="",
                negative_prompt="",
                subject_instructions="",
                background_instructions="",
                typography_instructions="",
                composition_instructions="",
                lighting_instructions="",
                color_instructions="",
                object_placement=[],
                rendering_constraints=_compile_rendering_constraints(),
                safety_constraints=_compile_safety_constraints(),
                generation_parameters=GenerationParameters(
                    seed=_compute_deterministic_seed(video_id)
                ),
                quality_parameters=QualityParameters(),
                model_settings=ModelSettings(),
                status="error",
                error_message=err_msg,
                duration_seconds=duration,
                generated_at=datetime.now(timezone.utc).isoformat(),
            )

        logger.info(
            "Starting prompt compilation for video_id={id}",
            id=video_id,
        )

        # --- Stage 2: Sub-Instruction Compilation ---
        subject_instructions = _compile_subject_instructions(
            subject_treatment=spec.subject_treatment,
            elements_to_preserve=spec.elements_to_preserve,
        )

        background_instructions = _compile_background_instructions(
            layout_direction=spec.layout_direction,
            color_direction=spec.color_direction,
            metadata=metadata,
        )

        typography_instructions = _compile_typography_instructions(
            text_overlay=spec.text_overlay
        )

        composition_instructions = _compile_composition_instructions(
            layout_direction=spec.layout_direction,
            subject_treatment=spec.subject_treatment,
        )

        lighting_instructions = _compile_lighting_instructions(
            color_direction=spec.color_direction
        )

        color_instructions = _compile_color_instructions(
            color_direction=spec.color_direction
        )

        object_placement = _compile_object_placement(
            object_directives=spec.object_directives
        )

        # --- Stage 3: Unified Master Prompt Synthesis ---
        quality_tags = list(BASE_QUALITY_TAGS)

        positive_prompt = _compile_positive_prompt(
            subject_inst=subject_instructions,
            bg_inst=background_instructions,
            lighting_inst=lighting_instructions,
            color_inst=color_instructions,
            comp_inst=composition_instructions,
            elements_to_preserve=spec.elements_to_preserve,
            quality_tags=quality_tags,
        )

        negative_prompt = _compile_negative_prompt(
            object_directives=spec.object_directives
        )

        # --- Stage 4: Parameter & Constraint Models ---
        seed = _compute_deterministic_seed(video_id)

        generation_parameters = GenerationParameters(
            width=DEFAULT_GENERATION_WIDTH,
            height=DEFAULT_GENERATION_HEIGHT,
            aspect_ratio=DEFAULT_ASPECT_RATIO,
            seed=seed,
            guidance_scale=DEFAULT_GUIDANCE_SCALE,
            inference_steps=DEFAULT_INFERENCE_STEPS,
            sampler=DEFAULT_SAMPLER,
            num_candidates=1,
            strategy_pack=None,
        )

        quality_parameters = QualityParameters(
            quality_tags=quality_tags,
            min_resolution_px=DEFAULT_MIN_RESOLUTION_PX,
            upscale_requested=False,
        )

        model_settings = ModelSettings(
            model_name=DEFAULT_MODEL_NAME,
            style_preset=DEFAULT_STYLE_PRESET,
            negative_prompt_weight=DEFAULT_NEGATIVE_PROMPT_WEIGHT,
        )

        rendering_constraints = _compile_rendering_constraints()
        safety_constraints = _compile_safety_constraints()

        duration = round(time.perf_counter() - start_time, 4)

        package = PromptPackage(
            video_id=video_id,
            positive_prompt=positive_prompt,
            negative_prompt=negative_prompt,
            subject_instructions=subject_instructions,
            background_instructions=background_instructions,
            typography_instructions=typography_instructions,
            composition_instructions=composition_instructions,
            lighting_instructions=lighting_instructions,
            color_instructions=color_instructions,
            object_placement=object_placement,
            rendering_constraints=rendering_constraints,
            safety_constraints=safety_constraints,
            generation_parameters=generation_parameters,
            quality_parameters=quality_parameters,
            model_settings=model_settings,
            status="success",
            error_message=None,
            duration_seconds=duration,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

        # --- Persistence (Decoupled: failure does not invalidate in-memory record) ---
        try:
            save_prompt_package(package, output_dir)
        except Exception as exc:
            logger.warning(
                "Persistence failed for video_id={id}, returning valid in-memory record: {exc}",
                id=video_id,
                exc=str(exc),
            )

        logger.info(
            "Prompt compilation complete for video_id={id}: status=success, duration={dur:.4f}s",
            id=video_id,
            dur=duration,
        )
        return package

    except Exception as exc:
        duration = round(time.perf_counter() - start_time, 4)
        logger.critical(
            "Unhandled top-level crash in compile_prompt_package for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return PromptPackage(
            video_id=video_id,
            positive_prompt="",
            negative_prompt="",
            subject_instructions="",
            background_instructions="",
            typography_instructions="",
            composition_instructions="",
            lighting_instructions="",
            color_instructions="",
            object_placement=[],
            rendering_constraints=_compile_rendering_constraints(),
            safety_constraints=_compile_safety_constraints(),
            generation_parameters=GenerationParameters(),
            quality_parameters=QualityParameters(),
            model_settings=ModelSettings(),
            status="error",
            error_message=f"Unhandled internal failure in compile_prompt_package: {exc}",
            duration_seconds=duration,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )
