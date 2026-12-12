"""
modules/generation_v2/stages/prompt_preparation.py
==================================================

Stage 6: Image Prompt Preparation Stage.
Compiles single-pass image redesign prompt incorporating creative brief and originality rules.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from modules.generation_v2.metadata_validator import MetadataConsistencyValidator
from modules.generation_v2.stages.base import BaseStage
from modules.qwen_thumbnail_prompt import STRICT_THUMBNAIL_ORIGINALITY_RULE


class ImagePromptPreparationStage(BaseStage):
    """Compiles the finalized single-pass prompt for Gemini Web image generation."""

    def __init__(self, timeout_seconds: float = 10.0):
        super().__init__(stage_name="ImagePromptPreparation", timeout_seconds=timeout_seconds)

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        brief = context.get("creative_brief")
        if not brief:
            return {}, "MISSING_CREATIVE_BRIEF", "Creative brief is required to prepare prompt", False

        video_title = context.get("video_title") or "Unknown"
        video_id = context.get("video_id")
        identity_constraints = context.get("identity_constraints")

        # 1. Cross-job contamination check on brief title vs stage title
        if video_title and video_title != "Unknown":
            title_match = re.search(r"VIDEO TITLE:\s*(.+)", brief)
            if title_match:
                brief_title = title_match.group(1).strip()
                if brief_title != video_title.strip() and brief_title.lower() != video_title.strip().lower():
                    return (
                        {},
                        "CROSS_JOB_CONTAMINATION",
                        f"Creative brief title '{brief_title}' contradicts context video title '{video_title}'",
                        False,
                    )

        # 2. Cross-job contamination check on identity_constraints video_id
        if video_id and identity_constraints and isinstance(identity_constraints, dict):
            c_vid = identity_constraints.get("video_id")
            if c_vid and str(c_vid).strip() != str(video_id).strip():
                return (
                    {},
                    "CROSS_JOB_CONTAMINATION",
                    f"Identity constraints video_id '{c_vid}' contradicts context video_id '{video_id}'",
                    False,
                )

        # 3. Sanitize ungrounded demographic assertions from constraints
        sanitized_constraints = identity_constraints
        if identity_constraints and isinstance(identity_constraints, dict):
            val = MetadataConsistencyValidator()
            val_res = val.validate_identity_constraints(
                video_id=video_id or "unknown",
                metadata={"title": video_title},
                identity_constraints=identity_constraints,
            )
            if not val_res.is_valid:
                return {}, val_res.error_classification or "IDENTITY_CONFLICT", val_res.error_message, False
            sanitized_constraints = val_res.sanitized_constraints

        prompt_parts = [
            "Generate a professional, high-CTR, 16:9 YouTube thumbnail based on this attached reference image and creative brief.",
            "",
            f"VIDEO TITLE: {video_title}",
            "",
            "CREATIVE BRIEF & DIRECTIVES:",
            brief,
        ]

        if sanitized_constraints and isinstance(sanitized_constraints, dict):
            prompt_parts.extend([
                "",
                "SPECIFIC IDENTITY CONSTRAINTS & LOCKS:",
                *[f"- {k.upper()}: {v}" for k, v in sanitized_constraints.items()],
            ])

        prompt_parts.extend([
            "",
            "CRITICAL IDENTITY & COMPOSITION DIRECTIVES:",
            "- OBJECT ACCURACY: Preserve the exact generation, make, model, and body style of vehicles or products featured in the reference/brief. Never substitute adjacent models or classic/modern generations.",
            "- CREATOR PRESERVATION: If a person is present, preserve their authentic facial structure, hairstyle, and identifiable features from the reference thumbnail. Do NOT substitute with generic stock archetypes.",
            "- UNCERTAINTY RULE: If specific identity is unknown, create a plausible generic object rather than guessing an incorrect specific brand/model.",
            "",
            "OUTPUT SPECIFICATIONS:",
            "- 16:9 widescreen composition.",
            "- High dynamic range, crisp subject lighting, rich color grading.",
            "- Clean visual focal point with zero AI clutter or artifacts.",
            "- Strictly obey all anti-invention rules above.",
        ])

        final_prompt = "\n".join(prompt_parts)

        output = {
            "image_prompt": final_prompt,
            "prompt_length": len(final_prompt),
        }
        return output, None, None, False
