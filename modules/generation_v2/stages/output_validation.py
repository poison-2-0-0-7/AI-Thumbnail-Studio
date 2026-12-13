"""
modules/generation_v2/stages/output_validation.py
=================================================

Stage 10: Output Validation Stage.
Enforces technical integrity, non-blank verification, dimension thresholds,
aspect-ratio tolerance (16:9 ±1%), and duplicate-source rejection.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PIL import Image

from modules.generation_v2.quality_scorer import CTR_DISCLAIMER, CommercialQualityScorer, TechnicalValidationResult
from modules.generation_v2.stages.base import BaseStage
from modules.thumbnail_downloader import is_generated_duplicate_of_source, validate_image

# Default validation policy constants
DEFAULT_TARGET_ASPECT_RATIO = 16.0 / 9.0
DEFAULT_ASPECT_RATIO_TOLERANCE = 0.01  # ±1.0%
DEFAULT_MIN_WIDTH = 64
DEFAULT_MIN_HEIGHT = 64


class OutputValidationStage(BaseStage):
    """Validates technical integrity, pixel variance, dimensions, aspect ratio, and originality of generated thumbnail."""

    def __init__(
        self,
        timeout_seconds: float = 15.0,
        target_aspect_ratio: Optional[float] = DEFAULT_TARGET_ASPECT_RATIO,
        aspect_ratio_tolerance: float = DEFAULT_ASPECT_RATIO_TOLERANCE,
        min_width: int = DEFAULT_MIN_WIDTH,
        min_height: int = DEFAULT_MIN_HEIGHT,
    ):
        super().__init__(stage_name="OutputValidation", timeout_seconds=timeout_seconds)
        self.target_aspect_ratio = target_aspect_ratio
        self.aspect_ratio_tolerance = aspect_ratio_tolerance
        self.min_width = min_width
        self.min_height = min_height

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        extracted_path_raw = context.get("extracted_image_path") or context.get("output_image_path")
        if not extracted_path_raw:
            return {}, "MISSING_IMAGE_PATH", "No image path to validate", False

        img_path = Path(extracted_path_raw)
        if not img_path.exists() or img_path.stat().st_size == 0:
            return {}, "MISSING_IMAGE", f"Image file does not exist: {img_path}", False

        # 1. Validate image format & minimum variance (non-blank)
        try:
            validate_image(img_path, min_std=5.0)
        except Exception as val_err:
            img_path.unlink(missing_ok=True)
            return {}, "INVALID_OUTPUT", f"Generated image validation failed: {val_err}", True

        # 2. Validate dimensions and aspect ratio within configured tolerance
        try:
            with Image.open(img_path) as img:
                width, height = img.size
        except Exception as dim_err:
            img_path.unlink(missing_ok=True)
            return {}, "INVALID_OUTPUT", f"Failed to read image dimensions: {dim_err}", True

        if width < self.min_width or height < self.min_height:
            img_path.unlink(missing_ok=True)
            return (
                {},
                "INVALID_DIMENSIONS",
                f"Image dimensions {width}x{height} below minimum required {self.min_width}x{self.min_height}",
                False,
            )

        if height == 0:
            img_path.unlink(missing_ok=True)
            return {}, "INVALID_DIMENSIONS", "Image height is 0", False

        aspect_ratio = float(width) / float(height)

        if self.target_aspect_ratio is not None:
            lower_bound = self.target_aspect_ratio * (1.0 - self.aspect_ratio_tolerance)
            upper_bound = self.target_aspect_ratio * (1.0 + self.aspect_ratio_tolerance)
            if not (lower_bound <= aspect_ratio <= upper_bound):
                img_path.unlink(missing_ok=True)
                deviation_pct = ((aspect_ratio - self.target_aspect_ratio) / self.target_aspect_ratio) * 100.0
                return (
                    {},
                    "INVALID_ASPECT_RATIO",
                    f"Image aspect ratio {aspect_ratio:.4f} ({width}x{height}, deviation {deviation_pct:+.2f}%) "
                    f"exceeds tolerance ±{self.aspect_ratio_tolerance * 100:.1f}% for target ratio {self.target_aspect_ratio:.4f} "
                    f"(allowed range: [{lower_bound:.4f}, {upper_bound:.4f}])",
                    False,
                )

        # 3. Check duplicate vs original thumbnail
        src_path_raw = context.get("thumbnail_path")
        if src_path_raw:
            src_path = Path(src_path_raw)
            if src_path.exists():
                try:
                    if is_generated_duplicate_of_source(src_path, img_path):
                        img_path.unlink(missing_ok=True)
                        return (
                            {},
                            "DUPLICATE_SOURCE",
                            "Generated thumbnail is an exact duplicate of the source thumbnail",
                            False,
                        )
                except Exception:
                    pass

        # 4. Promote to canonical artifact destination without modifying image bytes
        canonical_dest = context.get("canonical_destination_path")
        if canonical_dest:
            canonical_path = Path(canonical_dest)
            canonical_path.parent.mkdir(parents=True, exist_ok=True)
            if canonical_path.resolve() != img_path.resolve():
                shutil.copy2(img_path, canonical_path)
            final_path = canonical_path
        else:
            final_path = img_path

        # 5. Compute SHA-256 integrity checksum over the exact preserved bytes
        sha256_checksum = hashlib.sha256(final_path.read_bytes()).hexdigest()

        # 6. Construct strictly isolated technical validation result
        tech_validation = TechnicalValidationResult(
            is_valid=True,
            width=width,
            height=height,
            aspect_ratio=round(aspect_ratio, 4),
            is_non_blank=True,
            sha256=sha256_checksum,
            duplicate_of_source=False,
            details={
                "aspect_ratio_tolerance": self.aspect_ratio_tolerance,
                "file_size_bytes": final_path.stat().st_size,
            },
        )

        # 7. Optional commercial quality assessment (isolated from technical validation)
        commercial_eval = None
        if context.get("evaluate_commercial_quality"):
            scorer = CommercialQualityScorer()
            eval_params = context.get("commercial_eval_params") or {}
            score = scorer.evaluate(**eval_params)
            commercial_eval = score.to_dict()

        output = {
            "validated_artifact_path": str(final_path),
            "file_size_bytes": final_path.stat().st_size,
            "sha256": sha256_checksum,
            "validation_passed": True,
            "width": width,
            "height": height,
            "aspect_ratio": round(aspect_ratio, 4),
            "technical_validation": tech_validation.to_dict(),
            "commercial_evaluation": commercial_eval,
            "commercial_disclaimer": CTR_DISCLAIMER,
        }
        return output, None, None, False
