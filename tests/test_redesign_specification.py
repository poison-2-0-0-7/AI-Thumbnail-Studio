"""
test_redesign_specification.py
==============================

Pytest suite for Module 5 (Thumbnail Redesign Specification Engine).

100% deterministic, offline execution with zero external ML/GPU/Ollama dependencies.
File-system operations use pytest's ``tmp_path`` fixture for complete isolation.

Coverage groups:
    - TestInputValidation: Valid, None, error status, empty video_id
    - TestColorDirectionStrategy: Brightness, contrast, saturation, temperature flip, preservation
    - TestSubjectTreatmentStrategy: Small subject crop_tighter, large subject, power thirds, object fallback, no subject
    - TestTextOverlayStrategy: Inclusion, opposite-third placement, avoid zones, clutter exclusion
    - TestObjectDirectivesAndPreservation: Preserve, remove, include, elements_to_preserve aggregation
    - TestLayoutDirectionStrategy: Clutter reduction, negative space expansion, focal zone
    - TestDegradedPipelineHandling: reasoning=None, ocr failed, faces failed
    - TestPersistence: Atomic write, tmp cleanup, cache hit/miss, decoupled persistence failure
    - TestSafetyBoundary: Outer safety boundary, never-raise guarantee
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Path bootstrap
# ---------------------------------------------------------------------------

_MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

from config import (  # noqa: E402
    BRIGHTNESS_TARGET_RANGE,
    CLUTTER_HIGH_THRESHOLD,
    CLUTTER_REDUCTION_FACTOR,
    COLOR_TEMPERATURE_FLIP_KEYWORDS,
    CONTRAST_TARGET_RANGE,
    DEFAULT_REDESIGN_SPEC_DIR,
    MIN_NEGATIVE_SPACE_RATIO,
    MIN_SUBJECT_AREA_RATIO,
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
    FaceDetail,
    GeminiReasoning,
    LayoutDirection,
    ObjectDirective,
    OCRResult,
    RedesignSpecification,
    SubjectTreatment,
    TextOverlaySpec,
    TextRegion,
    ThumbnailIntelligence,
    VideoMetadata,
)
from redesign_specification import (  # noqa: E402
    AnalysisPersistenceError,
    RedesignInputError,
    RedesignSpecificationError,
    _aggregate_elements_to_preserve,
    _compute_color_direction,
    _compute_layout_direction,
    _compute_object_directives,
    _compute_subject_treatment,
    _compute_text_overlay_spec,
    generate_redesign_specification,
    load_cached_redesign_specification,
    save_redesign_specification,
)

# ---------------------------------------------------------------------------
# Test Fixtures & Sample Data Helpers
# ---------------------------------------------------------------------------

VALID_VIDEO_ID = "dQw4w9WgXcQ"


_SENTINEL = object()


def _make_sample_intelligence(
    video_id: str = VALID_VIDEO_ID,
    thumbnail_path: str = "data/thumbnails/dQw4w9WgXcQ.jpg",
    ocr: Optional[OCRResult] = None,
    faces: Optional[FaceAnalysis] = None,
    objects: Optional[list[DetectedObject]] = None,
    colors: Optional[ColorProfile] = None,
    composition: Optional[CompositionAnalysis] = None,
    reasoning: Any = _SENTINEL,
    status: str = "success",
    error_message: Optional[str] = None,
) -> ThumbnailIntelligence:
    """Return a complete, valid ThumbnailIntelligence object for testing."""
    actual_reasoning = (
        GeminiReasoning(
            ctr_potential_score=0.85,
            curiosity_gap_score=0.78,
            emotional_impact="High tension",
            visual_storytelling_notes="Clear focal face on right side.",
            content_mismatch_detected=False,
            strengths=["Strong focal face"],
            weaknesses=[],
            redesign_recommendations=["Maintain subject contrast"],
            elements_to_preserve=["Creator facial expression", "laptop"],
            duration_seconds=0.01,
        )
        if reasoning is _SENTINEL
        else reasoning
    )

    return ThumbnailIntelligence(
        video_id=video_id,
        thumbnail_path=thumbnail_path,
        ocr=ocr
        or OCRResult(
            visible_text="IMPOSSIBLE CHALLENGE",
            text_regions=[
                TextRegion(
                    text="IMPOSSIBLE CHALLENGE",
                    confidence=0.95,
                    bbox=BoundingBox(x_min=0.1, y_min=0.1, x_max=0.5, y_max=0.25),
                )
            ],
            word_count=2,
            text_coverage_ratio=0.10,
            average_confidence=0.95,
            engine_available=True,
            duration_seconds=0.01,
        ),
        faces=faces
        or FaceAnalysis(
            face_count=1,
            faces=[
                FaceDetail(
                    bbox=BoundingBox(x_min=0.60, y_min=0.20, x_max=0.90, y_max=0.80),
                    detection_confidence=0.95,
                    is_largest=True,
                    position_label="right-third",
                )
            ],
            has_face=True,
            engine_available=True,
            duration_seconds=0.01,
        ),
        objects=objects
        if objects is not None
        else [
            DetectedObject(
                label="laptop",
                confidence=0.88,
                bbox=BoundingBox(x_min=0.1, y_min=0.6, x_max=0.4, y_max=0.9),
            )
        ],
        colors=colors
        or ColorProfile(
            dominant_colors=["#ff0000", "#111111", "#ffffff"],
            brightness=0.52,
            contrast=0.60,
            saturation=0.65,
            warm_or_cool="warm",
            harmony_score=0.80,
            duration_seconds=0.01,
        ),
        composition=composition
        or CompositionAnalysis(
            rule_of_thirds_score=0.85,
            subject_placement="right-third",
            negative_space_ratio=0.40,
            clutter_score=0.30,
            visual_hierarchy_score=0.75,
            text_overlaps_subject=False,
            balance_score=0.80,
            symmetry_score=0.40,
            duration_seconds=0.01,
        ),
        reasoning=actual_reasoning,
        status=status,
        partial_failure_reasons=[],
        error_message=error_message,
        total_duration_seconds=0.05,
        analyzed_at="2026-08-11T12:00:00Z",
    )


# ---------------------------------------------------------------------------
# TestInputValidation
# ---------------------------------------------------------------------------


class TestInputValidation:
    """Verification of input validation, health checks, and error propagation."""

    def test_valid_intelligence_produces_success_spec(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence()
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert isinstance(spec, RedesignSpecification)
        assert spec.status == "success"
        assert spec.video_id == VALID_VIDEO_ID
        assert spec.source_thumbnail_path == intel.thumbnail_path
        assert spec.error_message is None
        assert spec.duration_seconds >= 0.0
        assert spec.source_ctr_potential_score == 0.85
        assert spec.source_curiosity_gap_score == 0.78
        assert spec.source_content_mismatch_detected is False

    def test_none_intelligence_returns_error_spec(self, tmp_path: Path) -> None:
        spec = generate_redesign_specification(None, output_dir=tmp_path)  # type: ignore

        assert isinstance(spec, RedesignSpecification)
        assert spec.status == "error"
        assert spec.error_message == "ThumbnailIntelligence input is None"

    def test_error_status_intelligence_propagates_error(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence(
            status="error",
            error_message="Image unreadable or corrupted",
        )
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert spec.status == "error"
        assert spec.error_message == "Image unreadable or corrupted"

    def test_empty_video_id_handled_gracefully(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence()
        object.__setattr__(intel, "video_id", "")
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert spec.status == "error"
        assert "Invalid or empty video_id" in str(spec.error_message)


# ---------------------------------------------------------------------------
# TestColorDirectionStrategy
# ---------------------------------------------------------------------------


class TestColorDirectionStrategy:
    """Verification of deterministic color transformation, clamping, and temperature rules."""

    def test_underexposed_image_brightness_boosted(self) -> None:
        colors = ColorProfile(brightness=0.20, contrast=0.50, saturation=0.50, warm_or_cool="neutral")
        cd = _compute_color_direction(colors, None)

        assert cd.target_brightness == 0.55
        assert "Brighten underexposed" in cd.rationale

    def test_overexposed_image_brightness_reduced(self) -> None:
        colors = ColorProfile(brightness=0.88, contrast=0.50, saturation=0.50, warm_or_cool="neutral")
        cd = _compute_color_direction(colors, None)

        assert cd.target_brightness == 0.60
        assert "Dim overexposed" in cd.rationale

    def test_low_contrast_image_contrast_boosted(self) -> None:
        colors = ColorProfile(brightness=0.50, contrast=0.25, saturation=0.50, warm_or_cool="neutral")
        cd = _compute_color_direction(colors, None)

        assert cd.target_contrast == 0.65
        assert "Boost contrast" in cd.rationale

    def test_high_contrast_image_contrast_smoothed(self) -> None:
        colors = ColorProfile(brightness=0.50, contrast=0.90, saturation=0.50, warm_or_cool="neutral")
        cd = _compute_color_direction(colors, None)

        assert cd.target_contrast == 0.70
        assert "Smooth excessive contrast" in cd.rationale

    def test_low_saturation_image_saturation_boosted(self) -> None:
        colors = ColorProfile(brightness=0.50, contrast=0.50, saturation=0.18, warm_or_cool="neutral")
        cd = _compute_color_direction(colors, None)

        assert cd.target_saturation == 0.55
        assert "Increase color vibrancy" in cd.rationale

    def test_high_saturation_image_saturation_moderated(self) -> None:
        colors = ColorProfile(brightness=0.50, contrast=0.50, saturation=0.85, warm_or_cool="neutral")
        cd = _compute_color_direction(colors, None)

        assert cd.target_saturation == 0.60
        assert "Moderate oversaturated" in cd.rationale

    def test_temperature_flip_triggered_by_weakness_keywords(self) -> None:
        colors_warm = ColorProfile(brightness=0.50, contrast=0.50, saturation=0.50, warm_or_cool="warm")
        reasoning_warm_issue = GeminiReasoning(
            ctr_potential_score=0.5,
            curiosity_gap_score=0.5,
            emotional_impact="neutral",
            visual_storytelling_notes="",
            content_mismatch_detected=False,
            weaknesses=["Visual palette is too warm with reddish tint"],
        )
        cd_warm = _compute_color_direction(colors_warm, reasoning_warm_issue)
        assert cd_warm.warm_or_cool == "cool"

        colors_cool = ColorProfile(brightness=0.50, contrast=0.50, saturation=0.50, warm_or_cool="cool")
        reasoning_cool_issue = GeminiReasoning(
            ctr_potential_score=0.5,
            curiosity_gap_score=0.5,
            emotional_impact="neutral",
            visual_storytelling_notes="",
            content_mismatch_detected=False,
            weaknesses=["Image feels too cool and uninviting"],
        )
        cd_cool = _compute_color_direction(colors_cool, reasoning_cool_issue)
        assert cd_cool.warm_or_cool == "warm"

        colors_neutral = ColorProfile(brightness=0.50, contrast=0.50, saturation=0.50, warm_or_cool="neutral")
        reasoning_washed = GeminiReasoning(
            ctr_potential_score=0.5,
            curiosity_gap_score=0.5,
            emotional_impact="neutral",
            visual_storytelling_notes="",
            content_mismatch_detected=False,
            weaknesses=["Colors look washed out"],
        )
        cd_neutral = _compute_color_direction(colors_neutral, reasoning_washed)
        assert cd_neutral.warm_or_cool == "warm"

    def test_balanced_colors_preserved(self) -> None:
        colors = ColorProfile(brightness=0.52, contrast=0.60, saturation=0.55, warm_or_cool="cool")
        reasoning_fine = GeminiReasoning(
            ctr_potential_score=0.8,
            curiosity_gap_score=0.8,
            emotional_impact="Intrigue",
            visual_storytelling_notes="Nice contrast",
            content_mismatch_detected=False,
            weaknesses=["Typography slightly small"],
        )
        cd = _compute_color_direction(colors, reasoning_fine)

        assert cd.target_brightness == 0.52
        assert cd.target_contrast == 0.60
        assert cd.target_saturation == 0.55
        assert cd.warm_or_cool == "cool"
        assert "Preserve natural cool" in cd.rationale


# ---------------------------------------------------------------------------
# TestSubjectTreatmentStrategy
# ---------------------------------------------------------------------------


class TestSubjectTreatmentStrategy:
    """Verification of subject resolution, scale thresholding, crop_tighter, and power thirds."""

    def test_small_subject_triggers_crop_tighter(self) -> None:
        faces = FaceAnalysis(
            face_count=1,
            faces=[
                FaceDetail(
                    bbox=BoundingBox(x_min=0.60, y_min=0.30, x_max=0.70, y_max=0.40),
                    detection_confidence=0.9,
                    is_largest=True,
                )
            ],
            has_face=True,
        )
        # area = 0.10 * 0.10 = 0.01 (< 0.15)
        st = _compute_subject_treatment(faces, [], None, None)

        assert st.has_subject is True
        assert st.crop_tighter is True
        assert "Scale up primary subject by 50%" in st.rationale
        assert st.target_bbox is not None
        assert st.target_position_label == "right-third"

    def test_large_subject_maintains_crop_tighter_false(self) -> None:
        faces = FaceAnalysis(
            face_count=1,
            faces=[
                FaceDetail(
                    bbox=BoundingBox(x_min=0.55, y_min=0.15, x_max=0.95, y_max=0.85),
                    detection_confidence=0.95,
                    is_largest=True,
                )
            ],
            has_face=True,
        )
        # area = 0.40 * 0.70 = 0.28 (>= 0.15)
        st = _compute_subject_treatment(faces, [], None, None)

        assert st.has_subject is True
        assert st.crop_tighter is False
        assert "Maintain strong subject framing" in st.rationale

    def test_subject_repositioned_to_nearest_power_third(self) -> None:
        # Left-positioned face
        faces_left = FaceAnalysis(
            face_count=1,
            faces=[
                FaceDetail(
                    bbox=BoundingBox(x_min=0.05, y_min=0.20, x_max=0.35, y_max=0.70),
                    detection_confidence=0.9,
                    is_largest=True,
                )
            ],
            has_face=True,
        )
        st_left = _compute_subject_treatment(faces_left, [], None, None)
        assert st_left.target_position_label == "left-third"
        assert st_left.target_bbox is not None
        cx_left = (st_left.target_bbox.x_min + st_left.target_bbox.x_max) / 2.0
        assert cx_left == pytest.approx(1.0 / 3.0, abs=0.05)

        # Right-positioned face
        faces_right = FaceAnalysis(
            face_count=1,
            faces=[
                FaceDetail(
                    bbox=BoundingBox(x_min=0.65, y_min=0.20, x_max=0.95, y_max=0.70),
                    detection_confidence=0.9,
                    is_largest=True,
                )
            ],
            has_face=True,
        )
        st_right = _compute_subject_treatment(faces_right, [], None, None)
        assert st_right.target_position_label == "right-third"
        assert st_right.target_bbox is not None
        cx_right = (st_right.target_bbox.x_min + st_right.target_bbox.x_max) / 2.0
        assert cx_right == pytest.approx(2.0 / 3.0, abs=0.05)

    def test_subject_resolved_from_object_when_no_faces(self) -> None:
        faces_empty = FaceAnalysis(face_count=0, faces=[], has_face=False)
        obj1 = DetectedObject(
            label="supercar",
            confidence=0.92,
            bbox=BoundingBox(x_min=0.55, y_min=0.30, x_max=0.95, y_max=0.80),
        )
        st = _compute_subject_treatment(faces_empty, [obj1], None, None)

        assert st.has_subject is True
        assert st.target_position_label == "right-third"
        assert "supercar" in st.rationale

    def test_no_subject_detected_defaults_to_center(self) -> None:
        faces_empty = FaceAnalysis(face_count=0, faces=[], has_face=False)
        st = _compute_subject_treatment(faces_empty, [], None, None)

        assert st.has_subject is False
        assert st.target_bbox is None
        assert st.target_position_label == "center"
        assert st.crop_tighter is False
        assert "No dominant face or focal object detected" in st.rationale


# ---------------------------------------------------------------------------
# TestTextOverlayStrategy
# ---------------------------------------------------------------------------


class TestTextOverlayStrategy:
    """Verification of text inclusion, opposite-third placement, and avoid zones."""

    def test_text_included_when_ocr_text_present(self) -> None:
        ocr = OCRResult(visible_text="10X YOUR PRODUCTIVITY")
        st = SubjectTreatment(
            has_subject=True,
            target_bbox=BoundingBox(x_min=0.55, y_min=0.2, x_max=0.85, y_max=0.8),
            target_position_label="right-third",
        )
        comp = CompositionAnalysis(clutter_score=0.30, text_overlaps_subject=False)

        tos = _compute_text_overlay_spec(ocr, st, comp, None)

        assert tos.include_text is True
        assert tos.placement_zone is not None
        # Right subject -> text in top-left
        assert tos.placement_zone.x_min == 0.05
        assert tos.placement_zone.x_max == 0.50
        assert "top-left safe zone" in tos.rationale

    def test_text_relocated_to_opposite_third_of_left_subject(self) -> None:
        ocr = OCRResult(visible_text="INSANE CODING SPEED")
        st = SubjectTreatment(
            has_subject=True,
            target_bbox=BoundingBox(x_min=0.15, y_min=0.2, x_max=0.45, y_max=0.8),
            target_position_label="left-third",
        )
        comp = CompositionAnalysis(clutter_score=0.30, text_overlaps_subject=False)

        tos = _compute_text_overlay_spec(ocr, st, comp, None)

        assert tos.include_text is True
        assert tos.placement_zone is not None
        # Left subject -> text in top-right
        assert tos.placement_zone.x_min == 0.50
        assert tos.placement_zone.x_max == 0.95
        assert "top-right safe zone" in tos.rationale

    def test_subject_and_youtube_badge_added_to_avoid_zones(self) -> None:
        ocr = OCRResult(visible_text="TEST TEXT")
        subj_box = BoundingBox(x_min=0.60, y_min=0.20, x_max=0.90, y_max=0.80)
        st = SubjectTreatment(
            has_subject=True,
            target_bbox=subj_box,
            target_position_label="right-third",
        )

        tos = _compute_text_overlay_spec(ocr, st, None, None)

        assert len(tos.avoid_zones) >= 2
        # YouTube duration badge
        assert any(
            az.x_min == 0.75 and az.y_min == 0.80 and az.x_max == 1.0 and az.y_max == 1.0
            for az in tos.avoid_zones
        )
        # Subject target bbox
        assert any(az == subj_box for az in tos.avoid_zones)

    def test_text_excluded_when_clutter_extreme_and_overlapping(self) -> None:
        ocr = OCRResult(visible_text="TOO MUCH CLUTTER EVERYWHERE")
        st = SubjectTreatment(
            has_subject=True,
            target_bbox=BoundingBox(x_min=0.55, y_min=0.2, x_max=0.85, y_max=0.8),
            target_position_label="right-third",
        )
        comp = CompositionAnalysis(clutter_score=0.85, text_overlaps_subject=True)

        tos = _compute_text_overlay_spec(ocr, st, comp, None)

        assert tos.include_text is False
        assert tos.placement_zone is None
        assert "Exclude cluttered overlay text" in tos.rationale

    def test_text_excluded_when_no_ocr_text(self) -> None:
        ocr = OCRResult(visible_text="")
        st = SubjectTreatment(has_subject=True, target_position_label="center")

        tos = _compute_text_overlay_spec(ocr, st, None, None)

        assert tos.include_text is False
        assert tos.placement_zone is None
        assert "No existing text detected" in tos.rationale


# ---------------------------------------------------------------------------
# TestObjectDirectivesAndPreservation
# ---------------------------------------------------------------------------


class TestObjectDirectivesAndPreservation:
    """Verification of preserve/include/remove directives and elements_to_preserve aggregation."""

    def test_primary_subject_marked_preserve(self) -> None:
        subj_bbox = BoundingBox(x_min=0.60, y_min=0.20, x_max=0.90, y_max=0.80)
        obj1 = DetectedObject(
            label="person",
            confidence=0.94,
            bbox=BoundingBox(x_min=0.58, y_min=0.18, x_max=0.92, y_max=0.82),
        )

        directives = _compute_object_directives([obj1], subj_bbox, clutter_score=0.30, reasoning=None)

        assert len(directives) == 1
        assert directives[0].action == "preserve"
        assert directives[0].label == "person"
        assert "Preserve core visual subject" in directives[0].rationale

    def test_reasoning_elements_to_preserve_marked_preserve(self) -> None:
        obj_trophy = DetectedObject(
            label="trophy",
            confidence=0.85,
            bbox=BoundingBox(x_min=0.10, y_min=0.60, x_max=0.30, y_max=0.90),
        )
        reasoning = GeminiReasoning(
            ctr_potential_score=0.8,
            curiosity_gap_score=0.8,
            emotional_impact="Excitement",
            visual_storytelling_notes="",
            content_mismatch_detected=False,
            elements_to_preserve=["Gold trophy award"],
        )

        directives = _compute_object_directives([obj_trophy], None, clutter_score=0.40, reasoning=reasoning)

        assert len(directives) == 1
        assert directives[0].action == "preserve"
        assert directives[0].label == "trophy"

    def test_clutter_objects_marked_remove(self) -> None:
        obj_chair = DetectedObject(
            label="chair",
            confidence=0.75,
            bbox=BoundingBox(x_min=0.05, y_min=0.70, x_max=0.25, y_max=0.95),
        )

        directives = _compute_object_directives([obj_chair], None, clutter_score=0.75, reasoning=None)

        assert len(directives) == 1
        assert directives[0].action == "remove"
        assert "Remove secondary object" in directives[0].rationale

    def test_neutral_objects_marked_include(self) -> None:
        obj_laptop = DetectedObject(
            label="laptop",
            confidence=0.88,
            bbox=BoundingBox(x_min=0.10, y_min=0.60, x_max=0.40, y_max=0.90),
        )

        directives = _compute_object_directives([obj_laptop], None, clutter_score=0.30, reasoning=None)

        assert len(directives) == 1
        assert directives[0].action == "include"
        assert "Include supporting contextual object" in directives[0].rationale

    def test_elements_to_preserve_aggregation_deduplicates(self) -> None:
        faces = FaceAnalysis(face_count=1, faces=[FaceDetail(bbox=BoundingBox(x_min=0, y_min=0, x_max=1, y_max=1), detection_confidence=0.9)], has_face=True)
        directives = [
            ObjectDirective(label="laptop", action="preserve"),
            ObjectDirective(label="coffee mug", action="include"),
        ]
        reasoning = GeminiReasoning(
            ctr_potential_score=0.8,
            curiosity_gap_score=0.8,
            emotional_impact="neutral",
            visual_storytelling_notes="",
            content_mismatch_detected=False,
            elements_to_preserve=["laptop", "Blue neon sign"],
        )

        preserved = _aggregate_elements_to_preserve(faces, directives, reasoning)

        assert "Creator facial expression" in preserved
        assert "laptop" in preserved
        assert "Blue neon sign" in preserved
        assert "coffee mug" not in preserved
        assert len(preserved) == len(set(preserved))


# ---------------------------------------------------------------------------
# TestLayoutDirectionStrategy
# ---------------------------------------------------------------------------


class TestLayoutDirectionStrategy:
    """Verification of clutter reduction, negative space expansion, and focal zone."""

    def test_cluttered_image_reduces_target_clutter_score(self) -> None:
        comp = CompositionAnalysis(clutter_score=0.80, negative_space_ratio=0.30)
        st = SubjectTreatment(has_subject=True, target_position_label="right-third")

        ld = _compute_layout_direction(comp, st)

        assert ld.target_clutter_score == round(0.80 * CLUTTER_REDUCTION_FACTOR, 4)
        assert "Reduce visual clutter" in ld.rationale

    def test_low_negative_space_expands_target_negative_space(self) -> None:
        comp = CompositionAnalysis(clutter_score=0.30, negative_space_ratio=0.15)
        st = SubjectTreatment(has_subject=True, target_position_label="right-third")

        ld = _compute_layout_direction(comp, st)

        assert ld.target_negative_space_ratio >= 0.30
        assert "Expand negative space" in ld.rationale

    def test_focal_zone_anchored_to_subject_power_third(self) -> None:
        subj_bbox = BoundingBox(x_min=0.55, y_min=0.20, x_max=0.85, y_max=0.80)
        st = SubjectTreatment(
            has_subject=True,
            target_bbox=subj_bbox,
            target_position_label="right-third",
        )
        comp = CompositionAnalysis(clutter_score=0.30, negative_space_ratio=0.40)

        ld = _compute_layout_direction(comp, st)

        assert ld.focal_zone == subj_bbox
        assert "Focal zone anchored to primary right-third" in ld.rationale


# ---------------------------------------------------------------------------
# TestDegradedPipelineHandling
# ---------------------------------------------------------------------------


class TestDegradedPipelineHandling:
    """Verification of resilience when Module 4 stages degraded or reasoning is None."""

    def test_partial_intelligence_without_reasoning_succeeds(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence(reasoning=None)
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert spec.status == "success"
        assert spec.source_ctr_potential_score == 0.5
        assert spec.source_curiosity_gap_score == 0.5
        assert spec.source_content_mismatch_detected is False
        assert spec.color_direction is not None
        assert spec.subject_treatment.has_subject is True

    def test_partial_intelligence_without_ocr_succeeds(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence(
            ocr=OCRResult(visible_text="", engine_available=False)
        )
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert spec.status == "success"
        assert spec.text_overlay.include_text is False

    def test_partial_intelligence_without_faces_succeeds(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence(
            faces=FaceAnalysis(face_count=0, faces=[], has_face=False, engine_available=False)
        )
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert spec.status == "success"
        # Falls back to laptop object
        assert spec.subject_treatment.has_subject is True


# ---------------------------------------------------------------------------
# TestPersistence
# ---------------------------------------------------------------------------


class TestPersistence:
    """Verification of atomic JSON persistence and cache loading."""

    def test_save_redesign_spec_atomic_write(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence()
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        dest = save_redesign_specification(spec, output_dir=tmp_path)
        assert dest.exists()
        assert dest.name == f"{VALID_VIDEO_ID}.json"

        loaded = RedesignSpecification.model_validate_json(dest.read_text(encoding="utf-8"))
        assert loaded.video_id == VALID_VIDEO_ID
        assert loaded.status == "success"

    def test_save_redesign_spec_cleans_up_tmp_on_error(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence()
        spec = generate_redesign_specification(intel, output_dir=tmp_path)

        with patch("pathlib.Path.replace", side_effect=OSError("Disk write protected")):
            with pytest.raises(AnalysisPersistenceError, match="Could not persist"):
                save_redesign_specification(spec, output_dir=tmp_path)

        tmp_file = tmp_path / f"{VALID_VIDEO_ID}.tmp"
        assert not tmp_file.exists()

    def test_load_cached_redesign_spec_hit_and_miss(self, tmp_path: Path) -> None:
        assert load_cached_redesign_specification(VALID_VIDEO_ID, output_dir=tmp_path) is None

        intel = _make_sample_intelligence()
        spec = generate_redesign_specification(intel, output_dir=tmp_path)
        save_redesign_specification(spec, output_dir=tmp_path)

        cached = load_cached_redesign_specification(VALID_VIDEO_ID, output_dir=tmp_path)
        assert cached is not None
        assert cached.video_id == VALID_VIDEO_ID

        # Corrupt cache file
        corrupted_file = tmp_path / f"{VALID_VIDEO_ID}.json"
        corrupted_file.write_text("CORRUPTED NOT JSON", encoding="utf-8")
        assert load_cached_redesign_specification(VALID_VIDEO_ID, output_dir=tmp_path) is None

    def test_persistence_failure_does_not_void_in_memory_result(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence()

        with patch(
            "redesign_specification.save_redesign_specification",
            side_effect=AnalysisPersistenceError("Read-only filesystem"),
        ):
            spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert spec.status == "success"
        assert spec.video_id == VALID_VIDEO_ID


# ---------------------------------------------------------------------------
# TestSafetyBoundary
# ---------------------------------------------------------------------------


class TestSafetyBoundary:
    """Verification of outer safety boundary and never-raise guarantee."""

    def test_outer_safety_boundary_catches_unhandled_exception(self, tmp_path: Path) -> None:
        intel = _make_sample_intelligence()

        with patch(
            "redesign_specification._compute_color_direction",
            side_effect=ZeroDivisionError("Unexpected mathematical crash"),
        ):
            spec = generate_redesign_specification(intel, output_dir=tmp_path)

        assert spec.status == "error"
        assert "Unhandled internal failure" in str(spec.error_message)

    def test_generate_redesign_spec_never_raises(self) -> None:
        res = generate_redesign_specification(None)  # type: ignore
        assert res.status == "error"
        assert isinstance(res, RedesignSpecification)
