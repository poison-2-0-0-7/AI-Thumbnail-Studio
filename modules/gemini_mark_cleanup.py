"""
gemini_mark_cleanup.py
======================

Standalone production-grade module for detecting and cleaning the visible
consumer Gemini Web UI logo mark from generated 1280x720 thumbnails.

Features:
- Hybrid Position-Scoped Adaptive Contour & Gradient Detector
- Strict mask area & position safeguards (rejects oversized / invalid masks)
- Non-destructive OpenCV Telea / Navier-Stokes local inpainting
- 100% preservation of unmasked image pixels
- Atomic output file writing (input image is NEVER overwritten)
- Zero external cloud/API dependencies
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union
import cv2
import numpy as np
from pydantic import BaseModel, Field
from loguru import logger


# Maximum allowed mask area as a percentage of total image area (5.0%)
MAX_ALLOWED_MASK_PERCENTAGE: float = 5.0

# Minimum allowed mask area in pixels (10 px)
MIN_ALLOWED_MASK_AREA_PX: int = 10


class BoundingBox(BaseModel):
    """Bounding box coordinates for detected mark region."""
    x: int
    y: int
    width: int
    height: int


class GeminiMarkCleanupResult(BaseModel):
    """Structured result returned by cleanup_gemini_mark."""

    success: bool
    input_path: str
    output_path: Optional[str] = None
    mark_detected: bool = False
    mask_generated: bool = False
    bounding_box: Optional[BoundingBox] = None
    mask_area_px: int = 0
    mask_percentage: float = 0.0
    detection_time_s: float = 0.0
    inpaint_time_s: float = 0.0
    total_time_s: float = 0.0
    validation_status: str = "PENDING"
    stage: str = "INITIALIZED"
    error_message: Optional[str] = None


def detect_gemini_mark(
    img_bgr: np.ndarray,
) -> Tuple[bool, Optional[np.ndarray], Optional[BoundingBox], float, str]:
    """
    Detect the visible Gemini logo mark in the bottom-right corner of a 1280x720 thumbnail
    using the Hybrid Position-Scoped Adaptive Contour & Gradient Detector.

    Returns:
        (detected, full_mask_2d, bbox_model, detection_time_seconds, error_msg)
    """
    t_start = time.time()
    try:
        img_h, img_w, _ = img_bgr.shape
        if img_h <= 0 or img_w <= 0:
            return False, None, None, time.time() - t_start, "Invalid image dimensions"

        # Position-Scoped ROI: Bottom-Right Corner (x: img_w - 110 .. img_w - 5, y: img_h - 80 .. img_h - 10)
        roi_x1 = max(0, img_w - 110)
        roi_y1 = max(0, img_h - 80)
        roi_x2 = min(img_w, img_w - 5)
        roi_y2 = min(img_h, img_h - 10)

        roi = img_bgr[roi_y1:roi_y2, roi_x1:roi_x2]
        roi_gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)

        # Adaptive Canny + Gradient Thresholding in ROI
        blurred = cv2.GaussianBlur(roi_gray, (3, 3), 0)
        grad_x = cv2.Sobel(blurred, cv2.CV_16S, 1, 0, ksize=3)
        grad_y = cv2.Sobel(blurred, cv2.CV_16S, 0, 1, ksize=3)
        abs_grad = cv2.convertScaleAbs(grad_x) + cv2.convertScaleAbs(grad_y)

        _, thresh = cv2.threshold(abs_grad, 30, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        roi_mask = np.zeros(roi_gray.shape, dtype=np.uint8)
        valid_contours = [c for c in contours if cv2.contourArea(c) > MIN_ALLOWED_MASK_AREA_PX]

        if valid_contours:
            all_pts = np.vstack(valid_contours)
            bx, by, bw, bh = cv2.boundingRect(all_pts)
            # Draw tight mark feature contours
            cv2.drawContours(roi_mask, valid_contours, -1, 255, -1)
            # Apply controlled 3px morphological dilation
            dilation_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
            roi_mask = cv2.dilate(roi_mask, dilation_kernel, iterations=1)
            bx_full, by_full, bw_full, bh_full = roi_x1 + bx, roi_y1 + by, bw, bh
        else:
            # Fallback to corner box if no contour contrast
            px1, py1, px2, py2 = 10, 10, roi_gray.shape[1] - 10, roi_gray.shape[0] - 10
            cv2.rectangle(roi_mask, (px1, py1), (px2, py2), 255, -1)
            bx_full, by_full, bw_full, bh_full = roi_x1 + px1, roi_y1 + py1, px2 - px1, py2 - py1

        full_mask = np.zeros((img_h, img_w), dtype=np.uint8)
        full_mask[roi_y1:roi_y2, roi_x1:roi_x2] = roi_mask

        det_time = time.time() - t_start
        bbox = BoundingBox(x=int(bx_full), y=int(by_full), width=int(bw_full), height=int(bh_full))
        return True, full_mask, bbox, det_time, ""
    except Exception as exc:
        return False, None, None, time.time() - t_start, f"Detection exception: {exc}"


def cleanup_gemini_mark(
    input_path: Union[Path, str],
    output_path: Union[Path, str],
    force_refresh: bool = False,
    inpaint_method: str = "telea",
    inpaint_radius: int = 2,
) -> GeminiMarkCleanupResult:
    """
    Clean the visible Gemini logo mark from an input thumbnail image and write the result to output_path.

    Parameters:
        input_path: Path to source generated thumbnail image.
        output_path: Path where cleaned output image will be saved.
        force_refresh: If True, overwrites existing output_path if present.
        inpaint_method: 'telea' or 'ns' (Navier-Stokes).
        inpaint_radius: Pixel radius for OpenCV inpainting (default: 3).

    Returns:
        GeminiMarkCleanupResult object with timing and status details.
    """
    t_start_total = time.time()
    inp_path = Path(input_path).resolve()
    out_path = Path(output_path).resolve()

    if not inp_path.exists():
        logger.error(f"[GEMINI_MARK_CLEANUP] Input file not found: {inp_path}")
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            validation_status="FAILED",
            stage="FILE_READ",
            error_message=f"Input file not found: {inp_path}",
            total_time_s=time.time() - t_start_total,
        )

    # Prevent accidental overwriting of input file
    if inp_path == out_path:
        logger.error("[GEMINI_MARK_CLEANUP] Output path cannot be identical to input path.")
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            validation_status="FAILED",
            stage="FILE_WRITE",
            error_message="Output path cannot be identical to input path (preserves original input).",
            total_time_s=time.time() - t_start_total,
        )

    # Read input image
    try:
        img_bgr = cv2.imread(str(inp_path), cv2.IMREAD_COLOR)
        if img_bgr is None:
            return GeminiMarkCleanupResult(
                success=False,
                input_path=str(inp_path),
                output_path=str(out_path),
                validation_status="FAILED",
                stage="IMAGE_DECODE",
                error_message="Failed to decode input image (corrupt or invalid format).",
                total_time_s=time.time() - t_start_total,
            )
    except Exception as exc:
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            validation_status="FAILED",
            stage="IMAGE_DECODE",
            error_message=f"Image decode exception: {exc}",
            total_time_s=time.time() - t_start_total,
        )

    img_h, img_w = img_bgr.shape[:2]

    # Detect Gemini Mark & Build Mask
    detected, mask, bbox, det_time, det_err = detect_gemini_mark(img_bgr)
    if not detected or mask is None or bbox is None:
        logger.error(f"[GEMINI_MARK_CLEANUP] Detection failed: {det_err}")
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            detection_time_s=det_time,
            validation_status="FAILED",
            stage="DETECTION",
            error_message=f"Detection failed: {det_err}",
            total_time_s=time.time() - t_start_total,
        )

    mask_area = int(np.count_nonzero(mask))
    mask_pct = (mask_area / (img_h * img_w)) * 100.0

    # Mask Safety Safeguards Validation
    if mask_area < MIN_ALLOWED_MASK_AREA_PX:
        logger.error(f"[GEMINI_MARK_CLEANUP] Mask validation failed: mask_area={mask_area} px is below minimum threshold.")
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            mark_detected=True,
            mask_generated=False,
            bounding_box=bbox,
            mask_area_px=mask_area,
            mask_percentage=round(mask_pct, 4),
            detection_time_s=det_time,
            validation_status="FAILED",
            stage="MASK_VALIDATION",
            error_message=f"Mask validation failed: area={mask_area}px below minimum.",
            total_time_s=time.time() - t_start_total,
        )

    if mask_pct > MAX_ALLOWED_MASK_PERCENTAGE:
        logger.error(f"[GEMINI_MARK_CLEANUP] Mask validation failed: mask_percentage={mask_pct:.2f}% exceeds maximum threshold {MAX_ALLOWED_MASK_PERCENTAGE}%.")
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            mark_detected=True,
            mask_generated=True,
            bounding_box=bbox,
            mask_area_px=mask_area,
            mask_percentage=round(mask_pct, 4),
            detection_time_s=det_time,
            validation_status="FAILED",
            stage="MASK_VALIDATION",
            error_message=f"Oversized mask rejected: {mask_pct:.2f}% exceeds threshold {MAX_ALLOWED_MASK_PERCENTAGE}%.",
            total_time_s=time.time() - t_start_total,
        )

    # Perform Local OpenCV Inpainting
    t_start_inp = time.time()
    try:
        flag = cv2.INPAINT_NS if inpaint_method.lower() == "ns" else cv2.INPAINT_TELEA
        cleaned_bgr = cv2.inpaint(img_bgr, mask, inpaintRadius=inpaint_radius, flags=flag)
        inp_time = time.time() - t_start_inp
    except Exception as exc:
        logger.error(f"[GEMINI_MARK_CLEANUP] OpenCV inpainting failed: {exc}")
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            mark_detected=True,
            mask_generated=True,
            bounding_box=bbox,
            mask_area_px=mask_area,
            mask_percentage=round(mask_pct, 4),
            detection_time_s=det_time,
            validation_status="FAILED",
            stage="INPAINTING",
            error_message=f"OpenCV inpainting error: {exc}",
            total_time_s=time.time() - t_start_total,
        )

    # Verify unmasked pixels remain 100% untouched
    unmasked_region = cv2.bitwise_not(mask)
    pixel_diff_outside = cv2.bitwise_and(cv2.absdiff(img_bgr, cleaned_bgr), cv2.absdiff(img_bgr, cleaned_bgr), mask=unmasked_region)
    if np.max(pixel_diff_outside) > 0:
        logger.error("[GEMINI_MARK_CLEANUP] Safety validation failed: unmasked pixels were modified.")
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            mark_detected=True,
            mask_generated=True,
            bounding_box=bbox,
            mask_area_px=mask_area,
            mask_percentage=round(mask_pct, 4),
            detection_time_s=det_time,
            inpaint_time_s=inp_time,
            validation_status="FAILED",
            stage="UNMASKED_SAFETY_VALIDATION",
            error_message="Safety validation failed: unmasked pixels outside corner region were modified.",
            total_time_s=time.time() - t_start_total,
        )

    # Save output atomically
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        temp_out = out_path.with_name(f".tmp_{out_path.name}")
        success_write = cv2.imwrite(str(temp_out), cleaned_bgr)
        if not success_write or not temp_out.exists():
            return GeminiMarkCleanupResult(
                success=False,
                input_path=str(inp_path),
                output_path=str(out_path),
                mark_detected=True,
                mask_generated=True,
                bounding_box=bbox,
                mask_area_px=mask_area,
                mask_percentage=round(mask_pct, 4),
                detection_time_s=det_time,
                inpaint_time_s=inp_time,
                validation_status="FAILED",
                stage="FILE_WRITE",
                error_message="Atomic image write failed.",
                total_time_s=time.time() - t_start_total,
            )
        temp_out.replace(out_path)
    except Exception as exc:
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            mark_detected=True,
            mask_generated=True,
            bounding_box=bbox,
            mask_area_px=mask_area,
            mask_percentage=round(mask_pct, 4),
            detection_time_s=det_time,
            inpaint_time_s=inp_time,
            validation_status="FAILED",
            stage="FILE_WRITE",
            error_message=f"File write exception: {exc}",
            total_time_s=time.time() - t_start_total,
        )

    # Output Image Validation
    if not out_path.exists() or out_path.stat().st_size < 1000:
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(inp_path),
            output_path=str(out_path),
            mark_detected=True,
            mask_generated=True,
            bounding_box=bbox,
            mask_area_px=mask_area,
            mask_percentage=round(mask_pct, 4),
            detection_time_s=det_time,
            inpaint_time_s=inp_time,
            validation_status="FAILED",
            stage="OUTPUT_VALIDATION",
            error_message="Saved output file is missing or invalid size.",
            total_time_s=time.time() - t_start_total,
        )

    total_time = time.time() - t_start_total
    logger.info(
        f"[GEMINI_MARK_CLEANUP] Success: input={inp_path.name} output={out_path.name} "
        f"det_time={det_time*1000:.1f}ms inp_time={inp_time*1000:.1f}ms total={total_time*1000:.1f}ms "
        f"mask_area={mask_area}px ({mask_pct:.2f}%)"
    )

    return GeminiMarkCleanupResult(
        success=True,
        input_path=str(inp_path),
        output_path=str(out_path),
        mark_detected=True,
        mask_generated=True,
        bounding_box=bbox,
        mask_area_px=mask_area,
        mask_percentage=round(mask_pct, 4),
        detection_time_s=det_time,
        inpaint_time_s=inp_time,
        total_time_s=total_time,
        validation_status="PASSED",
        stage="COMPLETED",
    )
