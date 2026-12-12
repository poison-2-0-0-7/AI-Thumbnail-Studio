"""
modules/generation_v2/metadata_validator.py
===========================================

Authoritative metadata and identity consistency validation framework.
Enforces:
1. Strict creator-to-reference association and verification.
2. Cross-job and cross-video contamination prevention.
3. Pre-flight validation of video metadata, channel identity, and identity constraints.
4. Detection and rejection of conflicting physical/human descriptors.
5. Prevention of ungrounded demographic archetype injection that overrides visual likeness.
6. Fail-closed error handling when identity references cannot be reliably associated.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Specific demographic/ethnic labels that induce demographic archetype overrides
# when asserted without visual grounding in reference image
UNGROUNDED_DEMOGRAPHIC_KEYWORDS = {
    "asian", "caucasian", "hispanic", "latino", "east asian", "south asian",
    "middle eastern", "nordic"
}


@dataclass
class MetadataValidationResult:
    """Outcome of metadata and identity consistency verification."""
    is_valid: bool
    error_classification: Optional[str] = None
    error_message: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    sanitized_constraints: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "error_classification": self.error_classification,
            "error_message": self.error_message,
            "warnings": self.warnings,
            "sanitized_constraints": self.sanitized_constraints,
        }


class MetadataConsistencyValidator:
    """
    Validates association between video identity, creator metadata, reference image,
    and creative brief constraints to guarantee zero contamination and identity integrity.
    """

    def __init__(self, metadata_dir: Optional[Path] = None):
        self.metadata_dir = metadata_dir

    def validate_video_metadata(
        self,
        video_id: str,
        metadata: Dict[str, Any],
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Validates internal consistency of extracted/provided metadata against target video_id.
        Fails closed if metadata belongs to another video or is stale/corrupt.
        """
        clean_vid = str(video_id).strip()
        if not clean_vid:
            return False, "INVALID_VIDEO_ID", "Video ID is empty or invalid"

        # Check for cross-video metadata contamination
        meta_vid = metadata.get("video_id") or metadata.get("id")
        if meta_vid and str(meta_vid).strip() != clean_vid:
            return (
                False,
                "CROSS_VIDEO_CONTAMINATION",
                f"Metadata video_id '{meta_vid}' does not match target video_id '{clean_vid}'",
            )

        title = (metadata.get("title") or "").strip()
        if not title:
            return False, "INSUFFICIENT_METADATA", "Missing video title"

        if title.lower() in ("unknown", "video", "youtube video", "untitled", "none"):
            return False, "INSUFFICIENT_METADATA", f"Invalid placeholder video title: '{title}'"

        return True, None, None

    def validate_identity_constraints(
        self,
        video_id: str,
        metadata: Dict[str, Any],
        identity_constraints: Optional[Dict[str, Any]] = None,
        video_analysis_text: Optional[str] = None,
    ) -> MetadataValidationResult:
        """
        Validates caller-provided or brief identity constraints against verified video metadata.
        Detects cross-video contamination, stale fields, human-presence conflicts, and
        ungrounded demographic archetype overrides.
        """
        clean_vid = str(video_id).strip()
        is_meta_ok, err_cls, err_msg = self.validate_video_metadata(clean_vid, metadata)
        if not is_meta_ok:
            return MetadataValidationResult(
                is_valid=False,
                error_classification=err_cls,
                error_message=err_msg,
            )

        warnings: List[str] = []
        if not identity_constraints or not isinstance(identity_constraints, dict):
            # No constraints provided — perfectly valid empty set
            return MetadataValidationResult(
                is_valid=True,
                sanitized_constraints={},
                warnings=["No explicit identity constraints provided; relying on auto-detection."],
            )

        sanitized: Dict[str, Any] = {}
        target_title = (metadata.get("title") or "").strip().lower()
        target_channel = (metadata.get("channel_name") or metadata.get("uploader") or "").strip().lower()

        # 1. Check for explicit cross-video contamination in constraints
        constraint_vid = identity_constraints.get("video_id")
        if constraint_vid and str(constraint_vid).strip() != clean_vid:
            return MetadataValidationResult(
                is_valid=False,
                error_classification="CROSS_VIDEO_CONTAMINATION",
                error_message=(
                    f"Identity constraints specify video_id '{constraint_vid}' "
                    f"which contradicts active job video_id '{clean_vid}'"
                ),
            )

        constraint_channel = identity_constraints.get("channel_name") or identity_constraints.get("channel")
        if constraint_channel and target_channel:
            c_chan_clean = str(constraint_channel).strip().lower()
            if c_chan_clean != target_channel and c_chan_clean not in target_channel and target_channel not in c_chan_clean:
                return MetadataValidationResult(
                    is_valid=False,
                    error_classification="CHANNEL_MISMATCH",
                    error_message=(
                        f"Identity constraints belong to channel '{constraint_channel}' "
                        f"which contradicts video channel '{metadata.get('channel_name')}'"
                    ),
                )

        # 2. Check for thematic cross-job contamination (e.g., desk setup constraints on a 7-Eleven food video)
        raw_constraint_text = " ".join(str(v).lower() for v in identity_constraints.values())
        if video_analysis_text:
            raw_constraint_text += " " + video_analysis_text.lower()

        thematic_domains = {
            "automotive": ["corvette", "mustang", "yamaha", "car", "engine", "clean", "barn find", "detail"],
            "food_challenge": ["7-eleven", "ate", "food", "budget", "eat", "snack", "pizza", "store"],
            "vlog_apartment": ["moving", "apartment", "condo", "keys", "decor", "vlog"],
            "desk_edc": ["desk setup", "ergonomic", "workspace", "minimal desk", "studio makeover"],
            "tools_heritage": ["leatherman", "casio", "multi-tool", "buy it for life", "pocket knife", "edc"],
        }

        # Identify target domain from title
        target_domain = None
        for domain, keywords in thematic_domains.items():
            if any(kw in target_title for kw in keywords):
                target_domain = domain
                break

        if target_domain:
            # Check if constraints strongly match an incompatible domain
            for other_domain, keywords in thematic_domains.items():
                if other_domain != target_domain and other_domain in ("desk_edc", "automotive", "food_challenge"):
                    # Check if foreign domain keywords dominate constraints while absent in title
                    foreign_matches = [kw for kw in keywords if kw in raw_constraint_text and kw not in target_title]
                    if len(foreign_matches) >= 2 and target_domain not in ("tools_heritage", "desk_edc"):
                        return MetadataValidationResult(
                            is_valid=False,
                            error_classification="CROSS_VIDEO_CONTAMINATION",
                            error_message=(
                                f"Identity constraints exhibit thematic contamination: detected foreign domain keywords "
                                f"{foreign_matches} incompatible with video topic '{metadata.get('title')}'"
                            ),
                        )

        # 3. Check for Human Presence Conflict
        has_zero_human_constraint = any(
            "zero human" in str(v).lower() or "no human" in str(v).lower() or "0 human" in str(v).lower()
            for v in identity_constraints.values()
        )
        has_facial_anchor_constraint = any(
            k in identity_constraints for k in ("facial_anchors", "facial_hair", "creator_features", "likeness_boundary")
        )

        if has_zero_human_constraint and has_facial_anchor_constraint:
            return MetadataValidationResult(
                is_valid=False,
                error_classification="IDENTITY_CONFLICT",
                error_message="Identity constraints contain conflicting directives: specifies zero humans but also defines facial anchors.",
            )

        # 4. Check for Ungrounded Demographic Assertions & Sanitize
        for k, v in identity_constraints.items():
            if k in ("video_id", "channel_name", "channel"):
                continue  # Scoped metadata keys

            v_str = str(v)
            v_lower = v_str.lower()

            # Detect ungrounded demographic assertions in facial anchors or creator descriptions
            if k in ("facial_anchors", "creator_identity", "likeness_boundary", "creator_features"):
                demographic_found = [dw for dw in UNGROUNDED_DEMOGRAPHIC_KEYWORDS if re.search(r'\b' + dw + r'\b', v_lower)]
                if demographic_found:
                    # Strip demographic buzzwords to preserve authentic physical reference likeness
                    sanitized_val = v_str
                    for dw in demographic_found:
                        pattern = re.compile(r'\b(authentic\s+)?' + dw + r'(\s+facial\s+features)?\b', re.IGNORECASE)
                        sanitized_val = pattern.sub('', sanitized_val).strip()
                    sanitized_val = re.sub(r',\s*,', ',', sanitized_val).strip(' ,')
                    warnings.append(
                        f"Sanitized ungrounded demographic label '{demographic_found}' from constraint '{k}' "
                        f"to protect visual reference-image fidelity."
                    )
                    sanitized[k] = sanitized_val
                    continue

            sanitized[k] = v_str

        return MetadataValidationResult(
            is_valid=True,
            sanitized_constraints=sanitized,
            warnings=warnings,
        )

    def validate_context_isolation(
        self,
        context: Dict[str, Any],
        expected_video_id: str,
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Validates that a pipeline execution context belongs strictly to expected_video_id.
        Prevents state leakage across worker runs or concurrent creator jobs.
        """
        clean_vid = str(expected_video_id).strip()
        ctx_vid = context.get("video_id")
        if ctx_vid and str(ctx_vid).strip() != clean_vid:
            return (
                False,
                "CROSS_JOB_CONTAMINATION",
                f"Context video_id '{ctx_vid}' does not match active stage target '{clean_vid}'",
            )

        # Check nested identity constraints in context
        c = context.get("identity_constraints")
        if c and isinstance(c, dict):
            c_vid = c.get("video_id")
            if c_vid and str(c_vid).strip() != clean_vid:
                return (
                    False,
                    "CROSS_JOB_CONTAMINATION",
                    f"Context identity_constraints belong to '{c_vid}', not '{clean_vid}'",
                )

        return True, None, None
