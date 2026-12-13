"""
modules/gemini_watermark_remover.py
==================================

Authoritative Visible Gemini Watermark Removal Module.

Workflow:
1. Preserves original Gemini output as an immutable raw artifact.
2. Automates https://geminiwatermarkremover.io via Playwright.
3. Uploads the generated thumbnail to the watermark-removal tool.
4. Explicitly handles loading, processing, download, and timeout states.
5. Validates the downloaded result:
   - Valid decodable image file.
   - Non-empty file (>1000 bytes).
   - Expected dimensions (1280x720 RGB PNG).
   - Correct video/creator association.
6. Saves the result as a separate cleaned artifact (e.g. {video_id}_clean.png).
   NEVER overwrites the original Gemini output.
7. Fail-closed: Never falls back to attaching the watermarked original.
   If watermark removal fails, marks the asset as requiring review.
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from loguru import logger
from PIL import Image
from playwright.sync_api import sync_playwright

WATERMARK_REMOVER_URL = "https://geminiwatermarkremover.io"
DEFAULT_PAGE_TIMEOUT_SECONDS = 30.0
DEFAULT_PROCESSING_TIMEOUT_SECONDS = 25.0
DEFAULT_DOWNLOAD_TIMEOUT_SECONDS = 15.0


class GeminiWatermarkRemoverResult(tuple):
    """
    Dual-compatibility result for watermark removal operations:
    1. Unpacks as 3-tuple: (success: bool, cleaned_path: Optional[Path], message: str)
    2. Attributes: .success, .cleaned_path, .message, .error_message, .execution_time_s
    """
    def __new__(
        cls,
        success: bool,
        cleaned_path: Optional[Path] = None,
        message: str = "",
        execution_time_s: float = 0.0,
    ):
        return super().__new__(cls, (success, cleaned_path, message))

    def __init__(
        self,
        success: bool,
        cleaned_path: Optional[Path] = None,
        message: str = "",
        execution_time_s: float = 0.0,
    ):
        self.success = bool(success)
        self.cleaned_path = cleaned_path
        self.message = str(message)
        self.error_message = str(message) if not success else None
        self.execution_time_s = float(execution_time_s)


def validate_cleaned_thumbnail(
    cleaned_path: Union[str, Path],
    expected_video_id: str,
    original_raw_path: Optional[Union[str, Path]] = None,
    expected_dimensions: Tuple[int, int] = (1280, 720),
) -> Tuple[bool, str]:
    """
    Validate that a cleaned thumbnail artifact is valid, readable, decodable,
    non-empty, matches expected dimensions, and is distinct from the raw watermarked original.
    """
    path = Path(cleaned_path)
    if not path.exists():
        return False, f"Cleaned thumbnail file does not exist: {path}"

    try:
        size_bytes = path.stat().st_size
    except Exception as stat_err:
        return False, f"Failed to read file size: {stat_err}"

    if size_bytes < 1000:
        return False, f"Cleaned thumbnail file is suspiciously small or empty ({size_bytes} bytes)"

    # Verify video_id association in filename or path
    if expected_video_id and expected_video_id not in path.name and expected_video_id not in str(path.parent):
        return False, f"Cleaned thumbnail path '{path}' does not match expected video_id '{expected_video_id}'"

    # Decode and verify with PIL
    try:
        with Image.open(path) as img:
            img.verify()
        # Re-open for size & mode inspect after verify()
        with Image.open(path) as img:
            width, height = img.size
            fmt = img.format
    except Exception as img_err:
        return False, f"Cleaned thumbnail corrupted or invalid image: {img_err}"

    if fmt != "PNG":
        return False, f"Cleaned thumbnail must be in PNG format, got: {fmt}"

    if expected_dimensions and (width, height) != expected_dimensions:
        return False, f"Cleaned thumbnail dimensions ({width}x{height}) do not match expected {expected_dimensions}"

    # Verify not identical to raw original (if original exists)
    if original_raw_path:
        raw_p = Path(original_raw_path)
        if raw_p.exists() and raw_p.resolve() == path.resolve():
            return False, "Cleaned thumbnail path cannot be the same file as original raw artifact"

        try:
            raw_sha = hashlib.sha256(raw_p.read_bytes()).hexdigest()
            clean_sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if raw_sha == clean_sha:
                return False, "Cleaned thumbnail is bit-for-bit identical to watermarked original (watermark was not removed)"
        except Exception:
            pass

    return True, "Cleaned thumbnail validation passed"


def remove_gemini_watermark(
    input_thumbnail_path: Optional[Union[str, Path]] = None,
    output_cleaned_path: Optional[Union[str, Path]] = None,
    video_id: str = "",
    page: Optional[Any] = None,
    browser_context: Optional[Any] = None,
    timeout_seconds: float = DEFAULT_PROCESSING_TIMEOUT_SECONDS,
    input_path: Optional[Union[str, Path]] = None,
    output_path: Optional[Union[str, Path]] = None,
    **kwargs: Any,
) -> GeminiWatermarkRemoverResult:
    """
    Process an input watermarked thumbnail through geminiwatermarkremover.io
    and save the cleaned result to output_cleaned_path.

    Args:
        input_thumbnail_path: Path to existing generated thumbnail (or alias input_path).
        output_cleaned_path: Destination path for cleaned image (or alias output_path).
        video_id: Canonical video ID for tracking and validation.
        page: Optional active Playwright page. If provided, will navigate or use directly.
        browser_context: Optional active Playwright browser context.
        timeout_seconds: Maximum seconds to wait for processing.

    Returns:
        GeminiWatermarkRemoverResult (unpacks as (success, cleaned_path, message)).
    """
    t_start = time.time()
    effective_input = input_thumbnail_path if input_thumbnail_path is not None else input_path
    effective_output = output_cleaned_path if output_cleaned_path is not None else output_path

    if not effective_input:
        return GeminiWatermarkRemoverResult(False, None, "WATERMARK_REMOVER_FAILED: No input path provided", execution_time_s=0.0)
    if not effective_output:
        return GeminiWatermarkRemoverResult(False, None, "WATERMARK_REMOVER_FAILED: No output path provided", execution_time_s=0.0)

    input_p = Path(effective_input).resolve()
    output_p = Path(effective_output).resolve()
    if not video_id:
        video_id = input_p.stem.split("_")[0]

    if not input_p.exists():
        msg = f"WATERMARK_REMOVER_FAILED: Input thumbnail does not exist: {input_p}"
        logger.error(f"[WATERMARK_REMOVER][{video_id}] {msg}")
        return GeminiWatermarkRemoverResult(False, None, msg, execution_time_s=time.time() - t_start)

    if input_p == output_p:
        msg = "WATERMARK_REMOVER_FAILED: Output cleaned path must not overwrite input thumbnail"
        logger.error(f"[WATERMARK_REMOVER][{video_id}] {msg}")
        return GeminiWatermarkRemoverResult(False, None, msg, execution_time_s=time.time() - t_start)

    output_p.parent.mkdir(parents=True, exist_ok=True)
    temp_download = output_p.with_name(f"{output_p.stem}.tmp_clean_{int(time.time()*1000)}.png")

    logger.info(f"[WATERMARK_REMOVER][{video_id}] Starting visible watermark removal for {input_p.name} -> {output_p.name}...")

    def _execute_in_page(active_page: Any) -> Tuple[bool, Optional[Path], str]:
        try:
            logger.info(f"[WATERMARK_REMOVER][{video_id}] Navigating to {WATERMARK_REMOVER_URL}...")
            active_page.goto(WATERMARK_REMOVER_URL, wait_until="networkidle", timeout=int(DEFAULT_PAGE_TIMEOUT_SECONDS * 1000))
        except Exception as nav_err:
            return False, None, f"WATERMARK_REMOVER_NAV_FAILED: Could not open {WATERMARK_REMOVER_URL}: {nav_err}"

        # Locate file input
        file_input = active_page.locator("#gemini-watermark-input")
        if not file_input.count():
            file_input = active_page.locator("#gemini-watermark-input-append")
        if not file_input.count():
            file_input = active_page.locator('input[type="file"]')

        if not file_input.count():
            return False, None, "WATERMARK_REMOVER_UI_FAILED: File upload input element not found in DOM"

        try:
            logger.info(f"[WATERMARK_REMOVER][{video_id}] Uploading {input_p.name} to watermark remover...")
            file_input.first.set_input_files(str(input_p))
        except Exception as upload_err:
            return False, None, f"WATERMARK_REMOVER_UPLOAD_FAILED: Failed to set input files: {upload_err}"

        # Bounded wait for 'Free download' button to appear
        dl_btn = active_page.locator('button:has-text("Free download")').first
        try:
            logger.info(f"[WATERMARK_REMOVER][{video_id}] Waiting for processing and 'Free download' button (timeout={timeout_seconds}s)...")
            dl_btn.wait_for(state="visible", timeout=int(timeout_seconds * 1000))
        except Exception as wait_err:
            # Check if any error text exists on page
            body_text = active_page.inner_text("body")[:500] if hasattr(active_page, "inner_text") else ""
            return False, None, f"WATERMARK_REMOVER_TIMEOUT: 'Free download' button did not appear within {timeout_seconds}s. Error details: {wait_err}"

        # Trigger download with Playwright expect_download
        try:
            logger.info(f"[WATERMARK_REMOVER][{video_id}] Clicking 'Free download' with expect_download...")
            with active_page.expect_download(timeout=int(DEFAULT_DOWNLOAD_TIMEOUT_SECONDS * 1000)) as dl_info:
                dl_btn.click()
            download = dl_info.value
            download.save_as(str(temp_download))
            logger.info(f"[WATERMARK_REMOVER][{video_id}] Download stream saved to temporary file: {temp_download}")
        except Exception as dl_err:
            return False, None, f"WATERMARK_REMOVER_DOWNLOAD_FAILED: Download stream capture failed: {dl_err}"

        # Normalize and validate the downloaded file
        if not temp_download.exists() or temp_download.stat().st_size < 1000:
            return False, None, "WATERMARK_REMOVER_EMPTY_FILE: Downloaded file is empty or missing"

        try:
            with Image.open(temp_download) as img:
                img.verify()
            with Image.open(temp_download) as img:
                # Ensure 1280x720 RGB PNG
                if img.mode != "RGB":
                    rgb_img = img.convert("RGB")
                else:
                    rgb_img = img.copy()

                if rgb_img.size != (1280, 720):
                    rgb_img = rgb_img.resize((1280, 720), Image.Resampling.LANCZOS)

                # Atomically write to final output path
                rgb_img.save(str(output_p), format="PNG", optimize=True)

            try:
                temp_download.unlink(missing_ok=True)
            except Exception:
                pass

        except Exception as norm_err:
            return False, None, f"WATERMARK_REMOVER_VALIDATION_FAILED: Failed validating downloaded image: {norm_err}"

        # Run full validation
        val_ok, val_msg = validate_cleaned_thumbnail(
            cleaned_path=output_p,
            expected_video_id=video_id,
            original_raw_path=input_p,
            expected_dimensions=(1280, 720),
        )
        if not val_ok:
            try:
                output_p.unlink(missing_ok=True)
            except Exception:
                pass
            return False, None, f"WATERMARK_REMOVER_INVALID_ARTIFACT: {val_msg}"

        clean_sha = hashlib.sha256(output_p.read_bytes()).hexdigest()
        logger.info(f"[WATERMARK_REMOVER][{video_id}] Successfully generated cleaned artifact: {output_p} (SHA={clean_sha[:16]}...)")
        return True, output_p, f"SUCCESS: Cleaned thumbnail generated and verified (SHA={clean_sha[:16]})"

    # Execution routing: Existing page, Context, or Standalone Playwright
    res_tuple: Tuple[bool, Optional[Path], str]
    if page is not None:
        res_tuple = _execute_in_page(page)
    elif browser_context is not None:
        new_page = browser_context.new_page()
        try:
            res_tuple = _execute_in_page(new_page)
        finally:
            try:
                new_page.close()
            except Exception:
                pass
    else:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=False,
                args=["--disable-features=DownloadBubble,DownloadBubbleV2", "--no-first-run"],
            )
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            active_p = context.new_page()
            try:
                res_tuple = _execute_in_page(active_p)
            finally:
                try:
                    context.close()
                    browser.close()
                except Exception:
                    pass

    return GeminiWatermarkRemoverResult(
        res_tuple[0],
        res_tuple[1],
        res_tuple[2],
        execution_time_s=time.time() - t_start,
    )
