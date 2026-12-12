"""
modules/generation_v2/stages/image_extraction.py
================================================

Stage 9: Image Extraction Stage.
Extracts the generated image artifact from the browser session to a local PNG file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.generation_v2.stages.base import BaseStage


class ImageExtractionStage(BaseStage):
    """Extracts raw generated image artifact from Gemini web session."""

    def __init__(self, timeout_seconds: float = 30.0):
        super().__init__(stage_name="ImageExtraction", timeout_seconds=timeout_seconds)

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        dest_path_raw = context.get("output_image_path")
        if not dest_path_raw:
            return {}, "MISSING_DESTINATION_PATH", "Output image path not provided", False

        dest_path = Path(dest_path_raw)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        client = context.get("gemini_client")
        if client and hasattr(client, "extract_image"):
            try:
                ok, saved_path, err_msg = client.extract_image(dest_path=dest_path, timeout_seconds=self.timeout_seconds)
                if not ok or not saved_path or not Path(saved_path).exists():
                    if "GENERATION_EXECUTION_ERROR" in str(err_msg) or "encountering an error" in str(err_msg).lower():
                        return {}, "GENERATION_EXECUTION_ERROR", f"Gemini execution error: {err_msg}", False
                    return {}, "MISSING_IMAGE", f"Failed to extract image: {err_msg}", True
                dest_path = Path(saved_path)
            except Exception as e:
                return {}, "IMAGE_EXTRACTION_ERROR", f"Extraction error: {e}", True

        output = {
            "extracted_image_path": str(dest_path),
            "file_size_bytes": dest_path.stat().st_size if dest_path.exists() else 0,
        }
        return output, None, None, False
