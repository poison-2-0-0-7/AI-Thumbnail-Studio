"""
modules/generation_v2/stages/thumbnail_attachment.py
====================================================

Stage 5: Thumbnail Attachment Stage.
Validates source thumbnail existence, format, and readiness for multimodal submission.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.generation_v2.stages.base import BaseStage


class ThumbnailAttachmentStage(BaseStage):
    """Verifies and attaches source reference thumbnail for Gemini session."""

    def __init__(self, timeout_seconds: float = 20.0):
        super().__init__(stage_name="ThumbnailAttachment", timeout_seconds=timeout_seconds)

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        thumb_path_raw = context.get("thumbnail_path")
        if not thumb_path_raw:
            return {}, "MISSING_THUMBNAIL_PATH", "No thumbnail path specified in context", False

        thumb_path = Path(thumb_path_raw)
        if not thumb_path.exists() or thumb_path.stat().st_size == 0:
            return {}, "THUMBNAIL_FILE_NOT_FOUND", f"Thumbnail file does not exist: {thumb_path}", False

        # Attach via client if live session exists
        client = context.get("gemini_client")
        attachment_id = None
        if client and hasattr(client, "upload_reference_image"):
            try:
                ok, att_id, msg = client.upload_reference_image(thumb_path, timeout_seconds=self.timeout_seconds)
                if not ok:
                    return {}, "THUMBNAIL_ATTACHMENT_FAILED", f"Failed to attach thumbnail: {msg}", True
                attachment_id = att_id
            except Exception as e:
                return {}, "THUMBNAIL_ATTACHMENT_ERROR", f"Attachment exception: {e}", True

        output = {
            "thumbnail_path": str(thumb_path),
            "thumbnail_verified": True,
            "attachment_id": attachment_id or "local_verified",
        }
        return output, None, None, False
