"""
modules/generation_v2/stages/creative_brief.py
==============================================

Stage 4: Creative Brief Generation Stage.
Synthesizes grounded creative brief adhering strictly to STRICT_THUMBNAIL_ORIGINALITY_RULE.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from modules.generation_v2.brief_engine import CreativeBriefEngine
from modules.generation_v2.stages.base import BaseStage


class CreativeBriefStage(BaseStage):
    """Generates authoritative creative brief from video metadata and analysis."""

    def __init__(self, timeout_seconds: float = 15.0, brief_engine: Optional[CreativeBriefEngine] = None):
        super().__init__(stage_name="CreativeBrief", timeout_seconds=timeout_seconds)
        self.brief_engine = brief_engine or CreativeBriefEngine()

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        video_id = context.get("video_id")
        if not video_id:
            return {}, "MISSING_VIDEO_ID", "Video ID is required in stage context", False

        # Validate context isolation before execution
        is_isolated, iso_cls, iso_err = self.brief_engine.metadata_validator.validate_context_isolation(
            context=context,
            expected_video_id=video_id,
        )
        if not is_isolated:
            return {}, iso_cls or "CROSS_JOB_CONTAMINATION", iso_err or "Context isolation violation", False

        video_title = context.get("video_title") or ""
        channel_name = context.get("channel_name") or ""
        fallback_meta = context.get("fallback_metadata")
        analysis_text = context.get("video_analysis_text")
        identity_constraints = context.get("identity_constraints")

        # 1. Extract metadata
        meta = self.brief_engine.extract_metadata(
            video_id=video_id,
            video_title=video_title,
            channel_name=channel_name,
            fallback_metadata=fallback_meta,
        )

        # 2. Synthesize brief
        res = self.brief_engine.synthesize_brief(
            video_id=video_id,
            metadata=meta,
            video_analysis_text=analysis_text,
            identity_constraints=identity_constraints,
        )

        if not res.success:
            return (
                {"metadata": meta},
                res.failure_classification or "INSUFFICIENT_METADATA",
                res.failure_reason or "Failed to synthesize creative brief",
                False,
            )

        output = {
            "creative_brief": res.creative_brief,
            "brief_source": res.source,
            "metadata_used": res.metadata_used,
        }
        return output, None, None, False
