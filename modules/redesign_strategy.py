"""
redesign_strategy.py
====================

Module 5 — Redesign Strategy Engine for AI Thumbnail Studio.

Consumes the structured visual and contextual diagnostic facts provided by
Module 4 (ThumbnailUnderstanding) and formulates a structured, provider-independent
redesign strategy (RedesignStrategy).

Key design principles:
- Strict strategic scope ("WHAT SHOULD CHANGE?"). Zero prompt generation, zero Gemini calls.
- Pure local/offline execution (zero cloud API or LLM cost).
- Full evidence traceability: every decision references the M4 evidence that caused it.
- Contextual & Evidence-Driven: No rigid universal templates or forced 25% subject sizing.
- Evidence-driven text placement: Selects optimal low-conflict grid zones based on M4 subject/face positions.
- Color character preservation: Protects existing palette/temperature unless chromatic dissonance is measured.
- Identity preservation: Preserves recognizable facial appearance without naming, identifying, or inferring person identity.
- Explicit distinction between Visual Facts and Design Intents.
- Decoupled atomic persistence to data/redesign_strategies/{video_id}.json.
- Top-level outer safety boundary guaranteeing never-raise.
"""

from __future__ import annotations

import datetime
import os
import sys
import time
from pathlib import Path
from typing import Optional

from loguru import logger

# ---------------------------------------------------------------------------
# Path bootstrap & imports
# ---------------------------------------------------------------------------

_MODULES_DIR = Path(__file__).resolve().parent
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

from config import (  # noqa: E402
    DEFAULT_STRATEGY_DIR,
    MODULE5_LOG_PATH,
    STRATEGY_FILENAME_TEMPLATE,
    TARGET_CONTRAST_RATIO,
    TARGET_MOBILE_CLARITY_SCORE,
    TARGET_NEGATIVE_SPACE_RATIO,
    TARGET_SUBJECT_AREA_RATIO,
    TARGET_TEXT_READABILITY_SCORE,
)
from models import (  # noqa: E402
    AnalysisStatus,
    BackgroundStrategy,
    ColorStrategy,
    ColorTemperature,
    CompositionStrategy,
    DesignIntent,
    GridZone,
    MobileStrategy,
    RedesignStrategy,
    StrategicAction,
    StrategyDecision,
    StrategyPriority,
    StrategyStatus,
    SubjectCandidate,
    SubjectStrategy,
    TextStrategy,
    ThumbnailUnderstanding,
)

# Configure logger sink if not already present
try:
    MODULE5_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger.add(MODULE5_LOG_PATH, rotation="10 MB", level="DEBUG")
except Exception:
    pass


# ---------------------------------------------------------------------------
# Helper Functions for Strategy Reasoning
# ---------------------------------------------------------------------------


def _select_primary_subject(understanding: ThumbnailUnderstanding) -> SubjectStrategy:
    """Select the optimal focal subject candidate and formulate evidence-driven subject strategy."""
    cands = understanding.object_analysis.subject_candidates
    faces = understanding.face_analysis

    if not cands:
        if faces.has_face and faces.primary_face:
            p_ratio = round(faces.primary_face.prominence_ratio, 4)
            return SubjectStrategy(
                chosen_primary_subject="creator_face",
                subject_type="face",
                target_canvas_area_ratio=p_ratio if p_ratio >= 0.15 else TARGET_SUBJECT_AREA_RATIO,
                preserve_facial_identity=True,
                framing_recommendation="Position creator face in prominent grid zone with high contrast while preserving recognizable visual appearance",
            )
        return SubjectStrategy(
            chosen_primary_subject=None,
            subject_type=None,
            target_canvas_area_ratio=TARGET_SUBJECT_AREA_RATIO,
            preserve_facial_identity=False,
            framing_recommendation="Introduce a clear focal subject centered on vertical rule-of-thirds power line",
        )

    # Composite candidate score: 0.5 * prominence + 0.3 * centrality + 0.2 * confidence
    scored = []
    for c in cands:
        score = 0.5 * c.prominence_area_ratio + 0.3 * c.centrality_score + 0.2 * c.confidence
        scored.append((score, c))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_cand = scored[0][1]

    preserve_face = faces.has_face or top_cand.candidate_type == "face"
    cand_prom = round(top_cand.prominence_area_ratio, 4)

    return SubjectStrategy(
        chosen_primary_subject=top_cand.label,
        subject_type=top_cand.candidate_type,
        target_canvas_area_ratio=cand_prom if cand_prom >= 0.15 else TARGET_SUBJECT_AREA_RATIO,
        preserve_facial_identity=preserve_face,
        framing_recommendation=f"Feature {top_cand.label} as primary focal subject with clear edge separation",
    )


def _select_text_target_zone(understanding: ThumbnailUnderstanding) -> tuple[Optional[GridZone], str]:
    """
    Select an evidence-driven target grid zone for text overlay placement.

    Uses detected subject candidate bounding boxes, faces, OCR locations, and negative space
    to identify a clean, low-conflict region avoiding the YouTube duration badge safe zone (bottom-right).
    Does NOT blindly default to top-left.
    """
    occupied_zones = set()

    # Collect zones occupied by faces
    if understanding.face_analysis.has_face:
        for f in understanding.face_analysis.all_faces:
            occupied_zones.add(f.grid_zone)

    # Collect zones occupied by objects / subjects
    if understanding.object_analysis.has_objects:
        for obj in understanding.object_analysis.detected_objects:
            occupied_zones.add(obj.grid_zone)
        for cand in understanding.object_analysis.subject_candidates:
            center_x = cand.bbox.center_x
            center_y = cand.bbox.center_y
            col = "left" if center_x < 0.33 else ("right" if center_x > 0.67 else "center")
            row = "top" if center_y < 0.33 else ("bottom" if center_y > 0.67 else "center")
            cand_zone_str = f"{row}-{col}"
            try:
                occupied_zones.add(GridZone(cand_zone_str))
            except ValueError:
                pass

    # Exclude occupied zones and bottom-right (YouTube duration badge safe zone)
    excluded_zones = occupied_zones | {GridZone.BOTTOM_RIGHT}

    # Candidate zone evaluation order prioritizing clean top/outer zones
    candidate_order = [
        GridZone.TOP_LEFT,
        GridZone.TOP_RIGHT,
        GridZone.TOP_CENTER,
        GridZone.CENTER_LEFT,
        GridZone.CENTER_RIGHT,
        GridZone.BOTTOM_LEFT,
        GridZone.BOTTOM_CENTER,
    ]

    clean_zones = [z for z in candidate_order if z not in excluded_zones]

    if clean_zones:
        target_zone = clean_zones[0]
        rec = f"Reposition text overlay into unoccupied {target_zone.value} negative space to eliminate subject overlap"
        return target_zone, rec

    return None, "Resolve text placement using available negative space"


def _formulate_preserve_actions(understanding: ThumbnailUnderstanding) -> list[StrategyDecision]:
    """Formulate PRESERVE actions for valuable existing visual assets."""
    actions: list[StrategyDecision] = []

    # Preserve Face Identity (preserving recognizable visual appearance WITHOUT biometric identification or person naming)
    if understanding.face_analysis.has_face and understanding.face_analysis.primary_face:
        p_face = understanding.face_analysis.primary_face
        actions.append(
            StrategyDecision(
                action=StrategicAction.PRESERVE,
                category="subject",
                target_element="creator_face",
                recommendation="Preserve creator facial appearance, expression, and pose (maintaining recognizable visual appearance without identity naming)",
                rationale="Detected human face is a key visual focal anchor for creator recognition",
                evidence_claims=[
                    f"Detected {understanding.face_analysis.face_count} human face(s) occupying {p_face.prominence_ratio:.1%} canvas area",
                    f"Face grid zone: {p_face.grid_zone.value}",
                ],
                priority=StrategyPriority.CRITICAL,
                confidence=p_face.confidence,
            )
        )

    # Preserve High-Confidence Text Overlay
    if understanding.ocr_analysis.has_text and understanding.ocr_analysis.is_high_confidence:
        text_str = understanding.ocr_analysis.full_extracted_text
        actions.append(
            StrategyDecision(
                action=StrategicAction.PRESERVE,
                category="text",
                target_element="text_overlay",
                recommendation=f"Preserve core text message content: '{text_str}'",
                rationale="High-confidence OCR text conveys core video value proposition",
                evidence_claims=[
                    f"Extracted visible text overlay: '{text_str}'",
                    f"Average OCR confidence: {understanding.ocr_analysis.average_confidence:.2f}",
                ],
                priority=StrategyPriority.HIGH,
                confidence=understanding.ocr_analysis.average_confidence,
            )
        )

    # Preserve High-Confidence Objects
    for obj in understanding.object_analysis.detected_objects:
        if obj.confidence >= 0.60:
            actions.append(
                StrategyDecision(
                    action=StrategicAction.PRESERVE,
                    category="object",
                    target_element=obj.label,
                    recommendation=f"Preserve key detected prop: '{obj.label}'",
                    rationale=f"High detection confidence ({obj.confidence:.2f}) indicates an intentional prop",
                    evidence_claims=[f"Detected prop/object: '{obj.label}' in {obj.grid_zone.value}"],
                    priority=StrategyPriority.MEDIUM,
                    confidence=obj.confidence,
                )
            )

    return actions


def _formulate_improvement_actions(
    understanding: ThumbnailUnderstanding,
    subject_strat: SubjectStrategy,
) -> list[StrategyDecision]:
    """Formulate IMPROVE actions based on measured M4 weaknesses."""
    actions: list[StrategyDecision] = []

    # Luminance Contrast & Separation (Preserving color character unless chromatic problem is measured)
    if understanding.color_analysis.contrast_ratio < 0.40 or understanding.color_analysis.foreground_background_contrast < 0.30:
        actions.append(
            StrategyDecision(
                action=StrategicAction.IMPROVE,
                category="color",
                target_element="luminance_contrast",
                recommendation="Increase foreground-to-background luminance contrast and edge separation while preserving overall color character",
                rationale="Low measured contrast weakens subject-background separation and reduces mobile impact",
                evidence_claims=[
                    f"Measured contrast ratio: {understanding.color_analysis.contrast_ratio:.2f}",
                    f"Foreground-background contrast delta: {understanding.color_analysis.foreground_background_contrast:.2f}",
                ],
                priority=StrategyPriority.HIGH,
                confidence=0.90,
            )
        )

    # Mobile Readability & Clarity
    if understanding.mobile_readability.mobile_clarity_score < TARGET_MOBILE_CLARITY_SCORE:
        actions.append(
            StrategyDecision(
                action=StrategicAction.IMPROVE,
                category="mobile",
                target_element="mobile_clarity",
                recommendation=f"Boost small-viewport mobile clarity score from {understanding.mobile_readability.mobile_clarity_score:.2f} to target {TARGET_MOBILE_CLARITY_SCORE:.2f}",
                rationale="Low composite clarity score degrades thumbnail legibility on mobile feed viewports",
                evidence_claims=[
                    f"Measured mobile clarity score: {understanding.mobile_readability.mobile_clarity_score:.2f}",
                    f"Subject area ratio: {understanding.mobile_readability.subject_area_ratio:.2f}",
                ],
                priority=StrategyPriority.HIGH,
                confidence=0.88,
            )
        )

    # Text Readability
    if understanding.ocr_analysis.has_text and understanding.mobile_readability.text_readability_score < TARGET_TEXT_READABILITY_SCORE:
        actions.append(
            StrategyDecision(
                action=StrategicAction.IMPROVE,
                category="text",
                target_element="text_readability",
                recommendation="Increase font scale and outline drop-shadow contrast for text overlay",
                rationale="Measured text readability score is below acceptable mobile legibility threshold",
                evidence_claims=[
                    f"Measured text readability score: {understanding.mobile_readability.text_readability_score:.2f}",
                    f"Total text area ratio: {understanding.ocr_analysis.total_text_area_ratio:.2f}",
                ],
                priority=StrategyPriority.HIGH,
                confidence=0.85,
            )
        )

    return actions


def _formulate_reposition_actions(understanding: ThumbnailUnderstanding) -> list[StrategyDecision]:
    """Formulate REPOSITION / RESIZE actions for safe zones and overlaps."""
    actions: list[StrategyDecision] = []

    # YouTube Badge Conflict
    if understanding.composition_analysis.youtube_badge_conflict_detected:
        actions.append(
            StrategyDecision(
                action=StrategicAction.REPOSITION,
                category="composition",
                target_element="safe_zone_exclusion",
                recommendation="Shift all text and face elements out of bottom-right exclusion zone [x: 0.75-1.00, y: 0.80-1.00]",
                rationale="Elements in bottom-right corner are obscured by YouTube video duration badge overlay",
                evidence_claims=["YouTube duration badge conflict detected in bottom-right safe zone"],
                priority=StrategyPriority.CRITICAL,
                confidence=1.0,
            )
        )

    # Text-Subject Overlap Conflict (Evidence-driven grid zone selection)
    if understanding.composition_analysis.text_subject_overlap_detected:
        target_zone, text_rec = _select_text_target_zone(understanding)
        actions.append(
            StrategyDecision(
                action=StrategicAction.REPOSITION,
                category="text",
                target_element="text_position",
                recommendation=text_rec,
                rationale=f"Text overlaps foreground subject (IoU={understanding.composition_analysis.text_subject_overlap_ratio:.2f}), creating visual noise",
                evidence_claims=[
                    f"Text-subject overlap detected (ratio={understanding.composition_analysis.text_subject_overlap_ratio:.2f})",
                ],
                priority=StrategyPriority.HIGH,
                confidence=0.92,
            )
        )

    # Primary Subject Prominence Resize (only generated when subject_area_ratio is genuinely insufficient < 0.15)
    if understanding.mobile_readability.subject_area_ratio < 0.15 and understanding.object_analysis.has_objects:
        actions.append(
            StrategyDecision(
                action=StrategicAction.RESIZE,
                category="subject",
                target_element="primary_subject",
                recommendation="Subject prominence is insufficient relative to the measured composition and mobile clarity; increase prominence while preserving the existing visual concept.",
                rationale="Small subject area ratio degrades visual impact on mobile devices",
                evidence_claims=[
                    f"Measured subject area ratio: {understanding.mobile_readability.subject_area_ratio:.2%}",
                ],
                priority=StrategyPriority.HIGH,
                confidence=0.85,
            )
        )

    return actions


def _formulate_removal_actions(understanding: ThumbnailUnderstanding) -> list[StrategyDecision]:
    """Formulate REMOVE actions for clutter or low-confidence noise."""
    actions: list[StrategyDecision] = []

    if understanding.composition_analysis.clutter_index > 0.40:
        actions.append(
            StrategyDecision(
                action=StrategicAction.REMOVE,
                category="composition",
                target_element="background_clutter",
                recommendation="Remove high-frequency peripheral edge clutter and distracting background textures",
                rationale="High clutter index impairs visual focal hierarchy and subject separation",
                evidence_claims=[
                    f"Clutter index: {understanding.composition_analysis.clutter_index:.2f}",
                    f"Edge density: {understanding.composition_analysis.edge_density:.2f}",
                ],
                priority=StrategyPriority.HIGH,
                confidence=0.85,
            )
        )

    return actions


def _formulate_design_intents(
    understanding: ThumbnailUnderstanding,
    subject_strat: SubjectStrategy,
) -> list[DesignIntent]:
    """Formulate explicit strategic creative intents distinct from M4 visual facts."""
    intents: list[DesignIntent] = []

    # Headline Design Intent if no text detected
    if not understanding.ocr_analysis.has_text:
        title_phrases = understanding.video_context.title_key_phrases
        suggested_headline = " ".join(title_phrases[:3]).upper() if title_phrases else "EXPLORE MORE"
        intents.append(
            DesignIntent(
                intent_type="headline_text_addition",
                description=f"Add concise, high-contrast 2-4 word text overlay derived from video title: '{suggested_headline}'",
                rationale="No visible text detected on source thumbnail; adding a bold title-aligned headline boosts CTR",
            )
        )

    # Lighting / Contrast Glow Intent
    intents.append(
        DesignIntent(
            intent_type="rim_lighting_enhancement",
            description="Apply directional rim lighting / backlight glow around primary subject silhouette",
            rationale="Improves subject-background separation and gives thumbnail a premium studio finish",
        )
    )

    return intents


# ---------------------------------------------------------------------------
# Atomic Persistence & Cache Helpers
# ---------------------------------------------------------------------------


def save_strategy(
    strategy: RedesignStrategy,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> Path:
    """Save RedesignStrategy to JSON atomically using temporary file replacement."""
    strategy_dir.mkdir(parents=True, exist_ok=True)
    filename = STRATEGY_FILENAME_TEMPLATE.format(video_id=strategy.video_id)
    dest_path = strategy_dir / filename
    tmp_path = dest_path.with_suffix(".tmp")

    try:
        tmp_path.write_text(strategy.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(dest_path)
        logger.debug("Persisted redesign strategy to {path}", path=dest_path)
        return dest_path
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        logger.warning("Failed to persist redesign strategy to {path}: {exc}", path=dest_path, exc=exc)
        raise


def load_cached_strategy(
    video_id: str,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> Optional[RedesignStrategy]:
    """Load cached RedesignStrategy if valid; returns None on miss or corruption."""
    clean_id = str(video_id).strip()
    if not clean_id:
        return None

    filename = STRATEGY_FILENAME_TEMPLATE.format(video_id=clean_id)
    dest_path = strategy_dir / filename

    if not dest_path.exists():
        return None

    try:
        content = dest_path.read_text(encoding="utf-8")
        cached = RedesignStrategy.model_validate_json(content)
        logger.debug("Cache hit for redesign strategy video_id={id}: {path}", id=clean_id, path=dest_path)
        return cached
    except Exception as exc:
        logger.warning("Corrupted or incompatible cached strategy for video_id={id}: {exc}", id=clean_id, exc=exc)
        return None


# ---------------------------------------------------------------------------
# Top-Level Public API: generate_redesign_strategy
# ---------------------------------------------------------------------------


def generate_redesign_strategy(
    understanding: ThumbnailUnderstanding,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
    force_refresh: bool = False,
) -> RedesignStrategy:
    """
    Generate evidence-based strategic redesign package from Module 4 diagnostic facts.

    Guarantees outer safety boundary (never raises an unhandled exception).
    """
    t_start = time.perf_counter()

    # Input health check
    if understanding is None or not isinstance(understanding, ThumbnailUnderstanding):
        return RedesignStrategy(
            video_id="unknown",
            source_thumbnail_path="",
            subject_strategy=SubjectStrategy(),
            text_strategy=TextStrategy(),
            composition_strategy=CompositionStrategy(),
            color_strategy=ColorStrategy(),
            background_strategy=BackgroundStrategy(),
            mobile_strategy=MobileStrategy(),
            status=StrategyStatus.ERROR,
            error_message="ThumbnailUnderstanding input is None or invalid",
            duration_seconds=0.0,
            generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    video_id = understanding.video_id
    thumbnail_path = understanding.source_thumbnail_path

    # Handle M4 failure input
    if understanding.status == AnalysisStatus.ERROR:
        return RedesignStrategy(
            video_id=video_id,
            source_thumbnail_path=thumbnail_path,
            subject_strategy=SubjectStrategy(),
            text_strategy=TextStrategy(),
            composition_strategy=CompositionStrategy(),
            color_strategy=ColorStrategy(),
            background_strategy=BackgroundStrategy(),
            mobile_strategy=MobileStrategy(),
            status=StrategyStatus.ERROR,
            error_message=f"Cannot formulate strategy from failed M4 understanding: {understanding.error_message}",
            duration_seconds=round(time.perf_counter() - t_start, 4),
            generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    # Cache check
    if not force_refresh:
        cached = load_cached_strategy(video_id, strategy_dir)
        if cached is not None:
            return cached

    logger.info("Generating redesign strategy for video_id={id}", id=video_id)

    try:
        # Formulate Sub-Strategies
        subject_strat = _select_primary_subject(understanding)
        target_text_zone, _ = _select_text_target_zone(understanding)

        text_strat = TextStrategy(
            has_text_to_preserve=understanding.ocr_analysis.has_text and understanding.ocr_analysis.is_high_confidence,
            text_content_to_preserve=understanding.ocr_analysis.full_extracted_text if understanding.ocr_analysis.has_text else "",
            reposition_needed=understanding.composition_analysis.text_subject_overlap_detected or understanding.composition_analysis.youtube_badge_conflict_detected,
            target_grid_zone=target_text_zone,
            avoid_youtube_badge=True,
            contrast_enhancement_needed=understanding.mobile_readability.text_readability_score < TARGET_TEXT_READABILITY_SCORE,
        )

        comp_strat = CompositionStrategy(
            target_rule_of_thirds_alignment=True,
            target_negative_space_ratio=TARGET_NEGATIVE_SPACE_RATIO,
            clutter_reduction_needed=understanding.composition_analysis.clutter_index > 0.40,
            badge_safe_zone_enforced=True,
        )

        palette_hexes = [c.hex_code for c in understanding.color_analysis.dominant_palette]

        # Preserve color character unless a measured chromatic problem (e.g. BIMODAL dissonance) exists
        has_color_problem = understanding.color_analysis.color_temperature == ColorTemperature.BIMODAL
        color_strat = ColorStrategy(
            preserve_color_character=not has_color_problem,
            target_color_temperature=understanding.color_analysis.color_temperature if has_color_problem else None,
            contrast_boost_needed=understanding.color_analysis.contrast_ratio < TARGET_CONTRAST_RATIO or understanding.color_analysis.foreground_background_contrast < 0.30,
            target_contrast_ratio=TARGET_CONTRAST_RATIO,
            target_dominant_palette=palette_hexes,
        )

        bg_strat = BackgroundStrategy(
            simplify_background=understanding.composition_analysis.clutter_index > 0.40,
            increase_depth_separation=understanding.color_analysis.foreground_background_contrast < 0.30,
            background_treatment="Clean contextual background with directional depth blur and high subject separation",
        )

        mob_strat = MobileStrategy(
            target_subject_area_ratio=TARGET_SUBJECT_AREA_RATIO,
            target_text_readability_score=TARGET_TEXT_READABILITY_SCORE,
            target_mobile_clarity_score=TARGET_MOBILE_CLARITY_SCORE,
        )

        # Formulate Strategic Decisions
        preserve_actions = _formulate_preserve_actions(understanding)
        improvement_actions = _formulate_improvement_actions(understanding, subject_strat)
        reposition_actions = _formulate_reposition_actions(understanding)
        removal_actions = _formulate_removal_actions(understanding)
        resize_actions = [a for a in reposition_actions if a.action == StrategicAction.RESIZE]
        reposition_actions = [a for a in reposition_actions if a.action == StrategicAction.REPOSITION]

        design_intents = _formulate_design_intents(understanding, subject_strat)

        # Primary Redesign Goals (Prioritized high-level directives for M6)
        all_actions = preserve_actions + improvement_actions + reposition_actions + removal_actions + resize_actions
        critical_and_high = [a for a in all_actions if a.priority in (StrategyPriority.CRITICAL, StrategyPriority.HIGH)]
        goals = [a.recommendation for a in critical_and_high[:5]]
        if not goals:
            goals = ["Maintain strong existing thumbnail visual presentation while boosting mobile clarity"]

        duration = round(time.perf_counter() - t_start, 4)
        status = StrategyStatus.PARTIAL if understanding.status == AnalysisStatus.PARTIAL else StrategyStatus.SUCCESS

        # Overall Confidence
        action_confs = [a.confidence for a in all_actions]
        avg_conf = sum(action_confs) / len(action_confs) if action_confs else 0.85

        strategy = RedesignStrategy(
            video_id=video_id,
            source_thumbnail_path=thumbnail_path,
            preserve_actions=preserve_actions,
            improvement_actions=improvement_actions,
            removal_actions=removal_actions,
            reposition_actions=reposition_actions,
            resize_actions=resize_actions,
            subject_strategy=subject_strat,
            text_strategy=text_strat,
            composition_strategy=comp_strat,
            color_strategy=color_strat,
            background_strategy=bg_strat,
            mobile_strategy=mob_strat,
            design_intents=design_intents,
            primary_redesign_goals=goals,
            overall_confidence=round(avg_conf, 4),
            status=status,
            error_message=None,
            duration_seconds=duration,
            generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

        # Atomic Persistence
        try:
            save_strategy(strategy, strategy_dir)
        except Exception as exc:
            logger.warning("Persistence warning for redesign strategy video_id={id}: {exc}", id=video_id, exc=exc)

        logger.info(
            "Redesign strategy generated for video_id={id} in {dur:.3f}s (status={status})",
            id=video_id,
            dur=duration,
            status=status.value,
        )
        return strategy

    except Exception as exc:
        duration = round(time.perf_counter() - t_start, 4)
        logger.error("Unhandled exception during redesign strategy generation for video_id={id}: {exc}", id=video_id, exc=exc)
        return RedesignStrategy(
            video_id=video_id,
            source_thumbnail_path=thumbnail_path,
            subject_strategy=SubjectStrategy(),
            text_strategy=TextStrategy(),
            composition_strategy=CompositionStrategy(),
            color_strategy=ColorStrategy(),
            background_strategy=BackgroundStrategy(),
            mobile_strategy=MobileStrategy(),
            status=StrategyStatus.ERROR,
            error_message=str(exc),
            duration_seconds=duration,
            generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
