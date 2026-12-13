"""
modules/generation_v2/stages/video_analysis.py
==============================================

Stage 3: Video Analysis Stage.
Analyzes YouTube video content with bounded timeout and non-blocking fallback classification.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from modules.generation_v2.stages.base import BaseStage


class VideoAnalysisStage(BaseStage):
    """
    Performs video content analysis. If video URL cannot yield a transcript,
    cleanly marks context source for metadata fallback without blocking the worker.
    """

    def __init__(self, timeout_seconds: float = 30.0):
        super().__init__(stage_name="VideoAnalysis", timeout_seconds=timeout_seconds)

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        video_id = context.get("video_id")
        video_url = context.get("video_url") or f"https://www.youtube.com/watch?v={video_id}"

        # Check if caller provided cached metadata with transcript
        cached_meta = context.get("fallback_metadata") or {}
        transcript = cached_meta.get("transcript")

        # Allow client hook if provided
        client = context.get("gemini_client")
        analysis_text = None
        analysis_status = "TRANSCRIPT_UNAVAILABLE"

        if client and hasattr(client, "analyze_video_url"):
            try:
                ok, text, status = client.analyze_video_url(
                    video_url=video_url,
                    timeout_seconds=self.timeout_seconds,
                )
                if ok and text:
                    analysis_text = text
                    analysis_status = "VIDEO_ANALYSIS_SUCCESS"
            except Exception:
                analysis_status = "TRANSCRIPT_UNAVAILABLE"

        output = {
            "video_id": video_id,
            "video_url": video_url,
            "video_analysis_text": analysis_text,
            "analysis_status": analysis_status,
            "needs_metadata_fallback": (analysis_text is None),
        }
        return output, None, None, False
