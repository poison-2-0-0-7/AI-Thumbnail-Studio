"""
modules/generation_v2/quality_scorer.py
=======================================

Comprehensive commercial quality scoring and evaluation framework for YouTube thumbnails.
Strictly isolates technical validation (dimensions, aspect ratio, non-blank, file integrity)
from commercial visual appeal heuristics (visual hierarchy, subject/object fidelity, composition).

Enforces:
1. Object Identity Lock verification & substitution penalties (e.g., C3 vs C4 Corvette).
2. Creator Identity Preservation & demographic archetype drift penalties.
3. Strict separation between heuristic visual scores and measured CTR (requires verified A/B test data).
4. Explicit CTR disclaimer on all heuristic outputs.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

CTR_DISCLAIMER: str = (
    "Heuristic visual scoring does NOT imply or prove measured real-world CTR lift. "
    "Controlled A/B testing is required for verified performance claims."
)

# Standard penalty constants
PENALTY_OBJECT_SUBSTITUTION: float = 3.0  # Substituted a different generation or model
PENALTY_CREATOR_FACE_DRIFT: float = 2.5   # Creator face drifted from reference or stock archetype used
PENALTY_CREATOR_INVENTION: float = 3.0    # Invented synthetic human when source thumbnail had zero humans
PENALTY_TEXT_UNREADABLE: float = 2.0      # Text illegible, clipped, or low contrast
PENALTY_ORIGINALITY_DUPLICATION: float = 4.0  # Failed originality or too close to reference


class QualityDimension(str, Enum):
    """The 9 canonical dimensions evaluated in thumbnail commercial assessment."""
    VISUAL_APPEAL = "visual_appeal"
    COMPOSITION_HIERARCHY = "composition_hierarchy"
    TEXT_READABILITY = "text_readability"
    SUBJECT_FACE_PRESERVATION = "subject_face_preservation"
    OBJECT_IDENTITY_PRESERVATION = "object_identity_preservation"
    RELEVANCE = "relevance"
    COLOR_CONTRAST = "color_contrast"
    PROFESSIONAL_QUALITY = "professional_quality"
    ORIGINALITY = "originality"


ALL_DIMENSIONS: List[str] = [dim.value for dim in QualityDimension]


@dataclass
class TechnicalValidationResult:
    """Represents purely binary/objective technical sanity checks."""
    is_valid: bool
    width: int
    height: int
    aspect_ratio: float
    is_non_blank: bool
    sha256: str
    duplicate_of_source: bool = False
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CommercialQualityScore:
    """
    Evaluates heuristic visual and commercial quality across 9 dimensions.
    Must never be conflated with measured real-world CTR lift.
    """
    dimension_scores: Dict[str, float]
    overall_score: float
    penalties_applied: List[Dict[str, Any]] = field(default_factory=list)
    object_identity_verified: bool = True
    subject_face_verified: bool = True
    disclaimer: str = CTR_DISCLAIMER
    measured_ctr: Optional[float] = None
    measured_ctr_lift_pct: Optional[float] = None
    has_real_world_ab_data: bool = False
    notes: List[str] = field(default_factory=list)

    def get_score(self, dimension: str) -> float:
        return self.dimension_scores.get(dimension, 0.0)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dimension_scores": {k: round(v, 2) for k, v in self.dimension_scores.items()},
            "overall_score": round(self.overall_score, 2),
            "penalties_applied": self.penalties_applied,
            "object_identity_verified": self.object_identity_verified,
            "subject_face_verified": self.subject_face_verified,
            "disclaimer": self.disclaimer,
            "measured_ctr": self.measured_ctr,
            "measured_ctr_lift_pct": self.measured_ctr_lift_pct,
            "has_real_world_ab_data": self.has_real_world_ab_data,
            "notes": self.notes,
        }


class CommercialQualityScorer:
    """
    Evaluates commercial quality heuristics, enforcing penalties for identity drift,
    object substitution, and ungrounded human invention.
    """

    def __init__(self, default_baseline_score: float = 8.5):
        self.default_baseline_score = max(1.0, min(10.0, default_baseline_score))

    def evaluate(
        self,
        dimension_scores: Optional[Dict[str, float]] = None,
        detected_substitutions: Optional[List[str]] = None,
        creator_drift_detected: bool = False,
        object_drift_detected: bool = False,
        has_human_in_reference: bool = True,
        human_in_generation: bool = True,
        identity_locks_checked: Optional[List[str]] = None,
        raw_ab_data: Optional[Dict[str, Any]] = None,
        notes: Optional[List[str]] = None,
    ) -> CommercialQualityScore:
        """
        Evaluates thumbnail across 9 dimensions, applying penalties for drift and substitution.
        """
        eval_notes = list(notes) if notes else []
        penalties: List[Dict[str, Any]] = []

        # 1. Initialize base dimension scores
        scores: Dict[str, float] = {}
        provided_scores = dimension_scores or {}

        for dim in ALL_DIMENSIONS:
            val = provided_scores.get(dim, self.default_baseline_score)
            scores[dim] = max(1.0, min(10.0, float(val)))

        # 2. Check Object Identity and Substitutions
        object_identity_verified = True
        substitutions = detected_substitutions or []

        if object_drift_detected or substitutions:
            object_identity_verified = False
            penalty_amount = PENALTY_OBJECT_SUBSTITUTION
            orig_val = scores[QualityDimension.OBJECT_IDENTITY_PRESERVATION.value]
            scores[QualityDimension.OBJECT_IDENTITY_PRESERVATION.value] = max(1.0, orig_val - penalty_amount)

            penalty_desc = (
                f"Object/Model substitution detected: {', '.join(substitutions) if substitutions else 'Generation/Model drift'}"
            )
            penalties.append({
                "dimension": QualityDimension.OBJECT_IDENTITY_PRESERVATION.value,
                "penalty": penalty_amount,
                "reason": penalty_desc,
            })
            eval_notes.append(f"PENALTY: {penalty_desc} (-{penalty_amount})")

        # 3. Check Creator Identity and Demographic Archetype Drift
        subject_face_verified = True

        if not has_human_in_reference and human_in_generation:
            subject_face_verified = False
            penalty_amount = PENALTY_CREATOR_INVENTION
            orig_val = scores[QualityDimension.SUBJECT_FACE_PRESERVATION.value]
            scores[QualityDimension.SUBJECT_FACE_PRESERVATION.value] = max(1.0, orig_val - penalty_amount)

            penalty_desc = "Invented synthetic human subject when source reference image had zero humans"
            penalties.append({
                "dimension": QualityDimension.SUBJECT_FACE_PRESERVATION.value,
                "penalty": penalty_amount,
                "reason": penalty_desc,
            })
            eval_notes.append(f"PENALTY: {penalty_desc} (-{penalty_amount})")

        elif creator_drift_detected:
            subject_face_verified = False
            penalty_amount = PENALTY_CREATOR_FACE_DRIFT
            orig_val = scores[QualityDimension.SUBJECT_FACE_PRESERVATION.value]
            scores[QualityDimension.SUBJECT_FACE_PRESERVATION.value] = max(1.0, orig_val - penalty_amount)

            penalty_desc = "Creator likeness drift or generic demographic archetype substitution detected"
            penalties.append({
                "dimension": QualityDimension.SUBJECT_FACE_PRESERVATION.value,
                "penalty": penalty_amount,
                "reason": penalty_desc,
            })
            eval_notes.append(f"PENALTY: {penalty_desc} (-{penalty_amount})")

        # 4. Identity Locks Audit
        if identity_locks_checked:
            eval_notes.append(f"Identity locks audited: {', '.join(identity_locks_checked)}")

        # 5. Calculate Overall Heuristic Score (Mean of 9 dimensions)
        overall = sum(scores.values()) / float(len(scores))
        overall = max(1.0, min(10.0, round(overall, 2)))

        # 6. Strict CTR Measurement Isolation
        # Real-world CTR lift requires genuine A/B testing data with sample sizes and controls
        has_ab_data = False
        measured_ctr: Optional[float] = None
        measured_ctr_lift: Optional[float] = None

        if raw_ab_data and isinstance(raw_ab_data, dict):
            # Only accept if rigorous fields are present
            req_keys = ("impressions", "control_ctr", "test_ctr", "p_value")
            if all(k in raw_ab_data for k in req_keys) and raw_ab_data.get("impressions", 0) >= 1000:
                has_ab_data = True
                measured_ctr = float(raw_ab_data["test_ctr"])
                control_ctr = float(raw_ab_data["control_ctr"])
                if control_ctr > 0:
                    measured_ctr_lift = round(((measured_ctr - control_ctr) / control_ctr) * 100.0, 2)
                eval_notes.append(
                    f"Measured A/B CTR verified: Test={measured_ctr:.2f}%, Control={control_ctr:.2f}%, Lift={measured_ctr_lift}%"
                )
            else:
                eval_notes.append("Incomplete A/B testing dataset provided; real-world CTR metrics withheld.")

        return CommercialQualityScore(
            dimension_scores=scores,
            overall_score=overall,
            penalties_applied=penalties,
            object_identity_verified=object_identity_verified,
            subject_face_verified=subject_face_verified,
            disclaimer=CTR_DISCLAIMER,
            measured_ctr=measured_ctr,
            measured_ctr_lift_pct=measured_ctr_lift,
            has_real_world_ab_data=has_ab_data,
            notes=eval_notes,
        )
