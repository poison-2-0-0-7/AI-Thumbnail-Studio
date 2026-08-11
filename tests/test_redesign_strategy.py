"""
test_redesign_strategy.py
==========================

Pytest unit test suite for Module 5 (Redesign Strategy Engine).

Behavioral tests validating:
- Strategy generation from valid complete M4 input
- Strategic action decisions (PRESERVE, IMPROVE, REMOVE, REPOSITION, RESIZE)
- Sub-strategies (Subject, Text, Composition, Color, Background, Mobile)
- Evidence traceability and confidence/priority scoring
- Architectural corrections:
  * No blind fixed 25% subject directives on large subjects
  * Evidence-driven text target placement (e.g. TOP_RIGHT when subject is left)
  * Color character preservation without unneeded temperature changes
  * Identity preservation without person naming or identity inference
  * Intact evidence traceability across all decisions
- Edge cases: no-face, no-object, missing OCR, missing transcript, partial M4, M4 error
- Fact vs Intent separation (zero unsupported visual facts invented)
- Deterministic repeated execution
- Atomic JSON persistence and cache hit/miss
- Top-level never-raise safety boundary
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Path bootstrap
# ---------------------------------------------------------------------------

_MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"
if str(_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULES_DIR))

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
    RedesignStrategy,
    StrategicAction,
    StrategyPriority,
    StrategyStatus,
    SubjectCandidate,
    TextRegion,
    ThumbnailUnderstanding,
    VideoContext,
)
from redesign_strategy import (  # noqa: E402
    generate_redesign_strategy,
    load_cached_strategy,
    save_strategy,
)

VALID_VIDEO_ID = "dQw4w9WgXcQ"


# ---------------------------------------------------------------------------
# Test Helpers & Fixtures
# ---------------------------------------------------------------------------


def _make_sample_understanding(
    video_id: str = VALID_VIDEO_ID,
    status: AnalysisStatus = AnalysisStatus.SUCCESS,
    has_text: bool = True,
    has_face: bool = True,
    has_objects: bool = True,
    has_transcript: bool = True,
    overlap_detected: bool = False,
    badge_conflict: bool = False,
    low_contrast: bool = False,
    high_clutter: bool = False,
) -> ThumbnailUnderstanding:
    """Construct a synthetic ThumbnailUnderstanding object for M5 testing."""
    geometry = ImageGeometry(
        width=1280,
        height=720,
        aspect_ratio=1.7778,
        format="JPEG",
        file_size_bytes=150000,
        sharpness_score=0.85,
        is_standard_16_9=True,
    )

    regions = []
    if has_text:
        regions.append(
            TextRegion(
                text="EXTREME SPEED",
                bbox=BoundingBox(x_min=0.05, y_min=0.05, x_max=0.45, y_max=0.25),
                confidence=0.92,
                reading_order=1,
                approximate_font_scale=0.20,
            )
        )

    ocr = OCRAnalysis(
        has_text=has_text,
        detected_regions=regions,
        full_extracted_text="EXTREME SPEED" if has_text else "",
        total_text_area_ratio=0.08 if has_text else 0.0,
        average_confidence=0.92 if has_text else 0.0,
        is_high_confidence=has_text,
    )

    faces = []
    if has_face:
        faces.append(
            FaceDetail(
                bbox=BoundingBox(x_min=0.10, y_min=0.10, x_max=0.35, y_max=0.45),
                confidence=0.88,
                prominence_ratio=0.0875,
                grid_zone=GridZone.TOP_LEFT,
                approximate_expression="smiling",
                approximate_pose="frontal",
            )
        )

    face_analysis = FaceAnalysis(
        has_face=has_face,
        face_count=len(faces),
        primary_face=faces[0] if faces else None,
        all_faces=faces,
        dominant_face_prominence=faces[0].prominence_ratio if faces else 0.0,
    )

    objects = []
    candidates = []
    if has_objects:
        obj_bbox = BoundingBox(x_min=0.40, y_min=0.30, x_max=0.80, y_max=0.90)
        objects.append(
            DetectedObject(
                label="person",
                confidence=0.85,
                bbox=obj_bbox,
                prominence_ratio=0.24,
                grid_zone=GridZone.CENTER_RIGHT,
            )
        )
        candidates.append(
            SubjectCandidate(
                label="person",
                candidate_type="person",
                bbox=obj_bbox,
                prominence_area_ratio=0.24,
                centrality_score=0.75,
                contrast_separation=0.55,
                confidence=0.85,
            )
        )

    object_analysis = ObjectAnalysis(
        has_objects=has_objects,
        detected_objects=objects,
        subject_candidates=candidates,
    )

    colors = ColorAnalysis(
        dominant_palette=[
            DominantColor(r=220, g=120, b=30, hex_code="#DC781E", coverage_ratio=0.40),
            DominantColor(r=20, g=20, b=20, hex_code="#141414", coverage_ratio=0.30),
        ],
        mean_brightness=0.45,
        contrast_ratio=0.25 if low_contrast else 0.65,
        mean_saturation=0.50,
        color_temperature=ColorTemperature.WARM,
        foreground_background_contrast=0.20 if low_contrast else 0.55,
    )

    comp = CompositionAnalysis(
        primary_focal_point=(0.60, 0.60),
        primary_grid_zone=GridZone.CENTER_RIGHT,
        rule_of_thirds_aligned=True,
        negative_space_ratio=0.15 if high_clutter else 0.40,
        clutter_index=0.55 if high_clutter else 0.15,
        edge_density=0.45 if high_clutter else 0.10,
        text_subject_overlap_detected=overlap_detected,
        text_subject_overlap_ratio=0.12 if overlap_detected else 0.0,
        youtube_badge_conflict_detected=badge_conflict,
    )

    mobile = MobileReadability(
        subject_area_ratio=0.24 if has_objects else 0.0,
        foreground_background_contrast=0.20 if low_contrast else 0.55,
        text_area_ratio=0.08 if has_text else 0.0,
        text_readability_score=0.85 if has_text else 1.0,
        mobile_clarity_score=0.45 if (low_contrast or high_clutter) else 0.78,
    )

    context = VideoContext(
        verified_title="10 Extreme Coding Secrets That Changed My Career",
        channel_name="TechMaster",
        categories=["Science & Technology"],
        tags=["python", "coding"],
        has_transcript=has_transcript,
        transcript_word_count=500 if has_transcript else 0,
        top_thematic_keywords=[("python", 15), ("coding", 12)] if has_transcript else [],
        title_key_phrases=["Extreme", "Coding", "Secrets"],
    )

    evidence = [
        EvidenceItem(claim="Thumbnail resolution 1280x720", source=EvidenceSource.VISUAL, confidence=1.0),
        EvidenceItem(claim="Verified video title", source=EvidenceSource.VIDEO_METADATA, confidence=1.0),
    ]

    return ThumbnailUnderstanding(
        video_id=video_id,
        source_thumbnail_path="/tmp/test_thumb.jpg",
        image_geometry=geometry,
        ocr_analysis=ocr,
        face_analysis=face_analysis,
        object_analysis=object_analysis,
        color_analysis=colors,
        composition_analysis=comp,
        mobile_readability=mobile,
        video_context=context,
        evidence_trail=evidence,
        status=status,
        error_message="M4 failed" if status == AnalysisStatus.ERROR else None,
        duration_seconds=0.15,
        analyzed_at="2026-08-12T00:00:00Z",
    )


# ---------------------------------------------------------------------------
# TestRedesignStrategy
# ---------------------------------------------------------------------------


class TestRedesignStrategy:
    """Comprehensive test suite for Module 5 Redesign Strategy Engine."""

    def test_valid_complete_m4_input(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding()
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert isinstance(strat, RedesignStrategy)
        assert strat.video_id == VALID_VIDEO_ID
        assert strat.status == StrategyStatus.SUCCESS
        assert strat.overall_confidence > 0.0
        assert len(strat.primary_redesign_goals) > 0

    def test_preserve_decisions(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(has_face=True, has_text=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        actions = [a.action for a in strat.preserve_actions]
        assert StrategicAction.PRESERVE in actions
        targets = [a.target_element for a in strat.preserve_actions]
        assert "creator_face" in targets
        assert "text_overlay" in targets

    def test_improvement_decisions(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(low_contrast=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        imp_actions = [a for a in strat.improvement_actions if a.action == StrategicAction.IMPROVE]
        assert len(imp_actions) > 0
        categories = [a.category for a in imp_actions]
        assert "color" in categories or "mobile" in categories

    def test_remove_decisions(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(high_clutter=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        rem_actions = [a for a in strat.removal_actions if a.action == StrategicAction.REMOVE]
        assert len(rem_actions) > 0
        assert rem_actions[0].target_element == "background_clutter"

    def test_reposition_decisions(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(badge_conflict=True, overlap_detected=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        repo_actions = [a for a in strat.reposition_actions if a.action == StrategicAction.REPOSITION]
        assert len(repo_actions) >= 1
        targets = [a.target_element for a in repo_actions]
        assert "safe_zone_exclusion" in targets or "text_position" in targets

    def test_resize_decisions(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding()
        # Set small subject area ratio
        object.__setattr__(m4.mobile_readability, "subject_area_ratio", 0.05)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)

        res_actions = [a for a in strat.resize_actions if a.action == StrategicAction.RESIZE]
        assert len(res_actions) > 0
        assert res_actions[0].target_element == "primary_subject"

    def test_sub_strategies_populated(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding()
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.subject_strategy.chosen_primary_subject == "person"
        assert strat.text_strategy.has_text_to_preserve is True
        assert strat.composition_strategy.badge_safe_zone_enforced is True
        assert len(strat.color_strategy.target_dominant_palette) > 0
        assert strat.mobile_strategy.target_mobile_clarity_score == 0.70

    def test_evidence_traceability(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(badge_conflict=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        all_actions = strat.preserve_actions + strat.improvement_actions + strat.reposition_actions + strat.removal_actions
        for a in all_actions:
            assert isinstance(a.evidence_claims, list)
            assert len(a.evidence_claims) > 0

    def test_decision_priority_and_confidence(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(badge_conflict=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        for a in strat.reposition_actions:
            if a.target_element == "safe_zone_exclusion":
                assert a.priority == StrategyPriority.CRITICAL
                assert a.confidence == 1.0

    def test_no_face_input(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(has_face=False)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.SUCCESS
        face_actions = [a for a in strat.preserve_actions if a.target_element == "creator_face"]
        assert len(face_actions) == 0

    def test_no_object_input(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(has_objects=False)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.SUCCESS
        assert strat.subject_strategy.chosen_primary_subject is not None

    def test_missing_ocr(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(has_text=False)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.SUCCESS
        assert strat.text_strategy.has_text_to_preserve is False
        intent_types = [di.intent_type for di in strat.design_intents]
        assert "headline_text_addition" in intent_types

    def test_missing_transcript(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(has_transcript=False)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.SUCCESS

    def test_partial_m4_input(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(status=AnalysisStatus.PARTIAL)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.PARTIAL

    def test_m4_error_input(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(status=AnalysisStatus.ERROR)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.ERROR
        assert "Cannot formulate strategy" in str(strat.error_message)

    def test_empty_candidate_list(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(has_objects=False, has_face=False)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.SUCCESS
        assert strat.subject_strategy.chosen_primary_subject is None

    def test_no_unsupported_facts_invented(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding(has_objects=False)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        all_claims = []
        for a in strat.preserve_actions + strat.improvement_actions + strat.reposition_actions:
            all_claims.extend(a.evidence_claims)

        joined_claims = " ".join(all_claims).lower()
        assert "laptop" not in joined_claims
        assert "phone" not in joined_claims

    def test_deterministic_repeated_execution(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding()
        strat1 = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)
        strat2 = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)

        assert strat1.subject_strategy == strat2.subject_strategy
        assert strat1.color_strategy == strat2.color_strategy
        assert strat1.primary_redesign_goals == strat2.primary_redesign_goals

    def test_atomic_persistence_and_cache_hit(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding()
        strat1 = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        dest_json = tmp_path / f"{VALID_VIDEO_ID}.json"
        assert dest_json.exists()

        strat2 = generate_redesign_strategy(m4, strategy_dir=tmp_path)
        assert strat1.video_id == strat2.video_id
        assert strat1.generated_at == strat2.generated_at

    def test_top_level_never_raise_safety_boundary(self, tmp_path: Path) -> None:
        m4 = _make_sample_understanding()

        with patch("redesign_strategy._select_primary_subject", side_effect=ZeroDivisionError("Fatal strategy error")):
            strat = generate_redesign_strategy(m4, strategy_dir=tmp_path)

        assert strat.status == StrategyStatus.ERROR
        assert "Fatal strategy error" in str(strat.error_message)

    # -----------------------------------------------------------------------
    # Architectural Correction Tests (A - E)
    # -----------------------------------------------------------------------

    def test_correction_large_subject_no_blind_25_percent_directive(self, tmp_path: Path) -> None:
        """A: A thumbnail with a large subject (e.g. 40% area) must NOT receive a RESIZE directive."""
        m4 = _make_sample_understanding()
        object.__setattr__(m4.mobile_readability, "subject_area_ratio", 0.40)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)

        res_directives = [a for a in strat.resize_actions if "25%" in a.recommendation or "occupy at least 25%" in a.recommendation]
        assert len(res_directives) == 0

    def test_correction_right_side_negative_space_text_target(self, tmp_path: Path) -> None:
        """B: A thumbnail with subject on left side (occupying top-left/center-left) must target top-right, NOT top-left."""
        m4 = _make_sample_understanding(overlap_detected=True)
        left_bbox = BoundingBox(x_min=0.05, y_min=0.05, x_max=0.45, y_max=0.85)
        left_cand = SubjectCandidate(
            label="person",
            candidate_type="person",
            bbox=left_bbox,
            prominence_area_ratio=0.32,
            centrality_score=0.40,
            contrast_separation=0.60,
            confidence=0.90,
        )
        object.__setattr__(m4.object_analysis, "subject_candidates", [left_cand])
        object.__setattr__(m4.object_analysis, "detected_objects", [
            DetectedObject(label="person", confidence=0.90, bbox=left_bbox, prominence_ratio=0.32, grid_zone=GridZone.TOP_LEFT)
        ])
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)

        assert strat.text_strategy.target_grid_zone == GridZone.TOP_RIGHT

    def test_correction_color_character_preservation(self, tmp_path: Path) -> None:
        """C: A thumbnail with warm colors and good separation should preserve color character without temperature change directive."""
        m4 = _make_sample_understanding(low_contrast=False)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)

        assert strat.color_strategy.preserve_color_character is True
        assert strat.color_strategy.target_color_temperature is None

    def test_correction_identity_preservation_no_person_naming(self, tmp_path: Path) -> None:
        """D: Identity preservation must never produce a person name or identity claim."""
        m4 = _make_sample_understanding(has_face=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)

        face_actions = [a for a in strat.preserve_actions if a.target_element == "creator_face"]
        assert len(face_actions) > 0
        rec = face_actions[0].recommendation
        claims = " ".join(face_actions[0].evidence_claims)

        forbidden = ["john", "pete", "mrbeast", "pewdiepie", "name", "ssn", "biometric"]
        for word in forbidden:
            assert word not in rec.lower()
            assert word not in claims.lower()

    def test_correction_evidence_traceability_intact(self, tmp_path: Path) -> None:
        """E: Evidence traceability remains intact across all strategic recommendations."""
        m4 = _make_sample_understanding(overlap_detected=True, badge_conflict=True)
        strat = generate_redesign_strategy(m4, strategy_dir=tmp_path, force_refresh=True)

        all_actions = strat.preserve_actions + strat.improvement_actions + strat.reposition_actions + strat.removal_actions
        assert len(all_actions) > 0
        for action in all_actions:
            assert len(action.evidence_claims) > 0
            assert any("detected" in claim.lower() or "measured" in claim.lower() or "extracted" in claim.lower() or "zone" in claim.lower() or "conflict" in claim.lower() for claim in action.evidence_claims)
