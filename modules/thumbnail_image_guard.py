"""
modules/thumbnail_image_guard.py
================================

Phase 5.8.14 — Normalized Image Content Guard & Same-As-Original Protection.

Detects whether a candidate thumbnail is effectively identical / unchanged from
the source thumbnail, regardless of file format (JPEG vs PNG), dimension scaling,
or compression artifacts.

Evaluates:
1. Standardized RGB decoding and canvas normalization (1280x720).
2. Pixel difference percentage (ignoring minor sub-perceptual compression noise).
3. Structural Similarity Index (SSIM) across color channels.
4. SHA-256 calculation for forensic telemetry.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

import numpy as np
from loguru import logger
from PIL import Image

# Default empirical thresholds from Phase 5.8.13 forensic investigation
DEFAULT_MIN_PIXEL_DIFF_PCT: float = 2.0   # If < 2.0% of pixels differ significantly -> Suspicious/Unchanged
DEFAULT_MAX_SSIM_THRESHOLD: float = 0.985  # If SSIM > 0.985 -> Suspicious/Unchanged
DEFAULT_PIXEL_NOISE_TOLERANCE: float = 10.0 # Per-channel pixel delta tolerance (0-255) for JPEG compression noise


def calculate_image_ssim(arr_x: np.ndarray, arr_y: np.ndarray) -> float:
    """
    Calculate Structural Similarity Index (SSIM) between two normalized RGB float32 arrays.
    """
    mu_x = float(arr_x.mean())
    mu_y = float(arr_y.mean())
    sigma_x = float(arr_x.var())
    sigma_y = float(arr_y.var())
    sigma_xy = float(np.mean((arr_x - mu_x) * (arr_y - mu_y)))

    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2

    numerator = (2.0 * mu_x * mu_y + c1) * (2.0 * sigma_xy + c2)
    denominator = (mu_x ** 2 + mu_y ** 2 + c1) * (sigma_x + sigma_y + c2)

    if denominator == 0.0:
        return 1.0 if numerator == 0.0 else 0.0

    return float(numerator / denominator)


def check_same_as_original(
    source_path: Optional[Union[Path, str]],
    candidate_path: Optional[Union[Path, str]],
    min_pixel_diff_pct: float = DEFAULT_MIN_PIXEL_DIFF_PCT,
    max_ssim_threshold: float = DEFAULT_MAX_SSIM_THRESHOLD,
    pixel_noise_tolerance: float = DEFAULT_PIXEL_NOISE_TOLERANCE,
    video_id: str = "",
    provider: str = "unknown",
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Perform normalized content-level comparison between source thumbnail and candidate image.

    Returns:
        (is_same_as_original: bool, metrics: dict, reason: str)
        where is_same_as_original is True if the candidate is deemed identical/unchanged.
    """
    if source_path is None or candidate_path is None:
        return False, {}, "Missing source or candidate path"

    src_p = Path(source_path)
    cand_p = Path(candidate_path)

    if not src_p.exists() or not cand_p.exists():
        return False, {}, f"Source ({src_p.exists()}) or candidate ({cand_p.exists()}) file does not exist"

    try:
        src_bytes = src_p.read_bytes()
        cand_bytes = cand_p.read_bytes()
        src_sha = hashlib.sha256(src_bytes).hexdigest()
        cand_sha = hashlib.sha256(cand_bytes).hexdigest()

        # Load and decode into RGB
        with Image.open(src_p) as im_s_raw:
            im_src = im_s_raw.convert("RGB")
            src_dims = im_src.size

        with Image.open(cand_p) as im_c_raw:
            im_cand = im_c_raw.convert("RGB")
            cand_dims = im_cand.size

        # Standardize canvas dimensions (1280, 720) for invariant comparison
        target_size = (1280, 720)
        im_src_norm = im_src.resize(target_size, Image.Resampling.LANCZOS)
        im_cand_norm = im_cand.resize(target_size, Image.Resampling.LANCZOS)

        arr_src = np.array(im_src_norm, dtype=np.float32)
        arr_cand = np.array(im_cand_norm, dtype=np.float32)

        # 1. Pixel difference percentage
        channel_diff = np.abs(arr_src - arr_cand)
        significant_diff_mask = np.any(channel_diff > pixel_noise_tolerance, axis=2)
        pixel_diff_pct = float(np.mean(significant_diff_mask) * 100.0)
        mean_pixel_diff = float(np.mean(channel_diff))
        max_pixel_diff = float(np.max(channel_diff))

        # 2. Structural Similarity Index (SSIM)
        ssim_score = calculate_image_ssim(arr_src, arr_cand)

        # 3. Exact raw byte match
        is_byte_identical = (src_sha == cand_sha)

        metrics = {
            "source_sha256": src_sha,
            "candidate_sha256": cand_sha,
            "source_dimensions": f"{src_dims[0]}x{src_dims[1]}",
            "candidate_dimensions": f"{cand_dims[0]}x{cand_dims[1]}",
            "pixel_diff_pct": round(pixel_diff_pct, 3),
            "mean_pixel_diff": round(mean_pixel_diff, 2),
            "max_pixel_diff": round(max_pixel_diff, 2),
            "ssim": round(ssim_score, 4),
            "is_byte_identical": is_byte_identical,
        }

        logger.info(
            f"[IMAGE_GUARD][CHECK]\n"
            f"video_id={video_id}\n"
            f"provider={provider}\n"
            f"source_sha256={src_sha}\n"
            f"candidate_sha256={cand_sha}\n"
            f"source_dimensions={src_dims[0]}x{src_dims[1]}\n"
            f"candidate_dimensions={cand_dims[0]}x{cand_dims[1]}\n"
            f"pixel_diff_pct={pixel_diff_pct:.3f}%\n"
            f"ssim={ssim_score:.4f}"
        )

        # Decision Logic:
        # If raw bytes match OR pixel diff is negligible (< min_pixel_diff_pct) OR structural similarity is near 1.0 (> max_ssim_threshold)
        if is_byte_identical:
            reason = "SAME_AS_ORIGINAL: Raw file bytes are identical to source thumbnail"
            logger.warning(
                f"[IMAGE_GUARD][REJECT]\n"
                f"video_id={video_id}\n"
                f"provider={provider}\n"
                f"reason=SAME_AS_ORIGINAL\n"
                f"pixel_diff_pct={pixel_diff_pct:.3f}%\n"
                f"ssim={ssim_score:.4f}"
            )
            return True, metrics, reason

        if pixel_diff_pct < min_pixel_diff_pct or ssim_score > max_ssim_threshold:
            reason = (
                f"SAME_AS_ORIGINAL: Candidate image is visually identical to source thumbnail "
                f"(pixel_diff={pixel_diff_pct:.2f}% < {min_pixel_diff_pct}%, ssim={ssim_score:.4f} > {max_ssim_threshold})"
            )
            logger.warning(
                f"[IMAGE_GUARD][REJECT]\n"
                f"video_id={video_id}\n"
                f"provider={provider}\n"
                f"reason=SAME_AS_ORIGINAL\n"
                f"pixel_diff_pct={pixel_diff_pct:.3f}%\n"
                f"ssim={ssim_score:.4f}"
            )
            return True, metrics, reason

        # Pass: Genuinely recreated candidate
        logger.info(
            f"[IMAGE_GUARD][PASS]\n"
            f"video_id={video_id}\n"
            f"provider={provider}\n"
            f"pixel_diff_pct={pixel_diff_pct:.3f}%\n"
            f"ssim={ssim_score:.4f}"
        )
        return False, metrics, "PASS: Candidate demonstrates genuine visual recreation"

    except Exception as exc:
        logger.error(f"[IMAGE_GUARD][ERROR] Failed to compare images for video_id={video_id}: {exc}")
        return False, {"error": str(exc)}, f"Image comparison error: {exc}"


def check_ui_contamination(
    image_path: Optional[Union[Path, str]],
    top_mean_threshold: float = 230.0,
    top_max_std: float = 35.0,
    bot_mean_threshold: float = 230.0,
    bot_max_std: float = 30.0,
    video_id: str = "",
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Detect whether a candidate thumbnail image contains embedded Gemini Web UI chrome,
    headers, footers, composer input box, or viewport screenshot contamination.

    Returns:
        (is_contaminated: bool, metrics: dict, reason: str)
    """
    if image_path is None:
        return False, {}, "Missing image path"

    p = Path(image_path)
    if not p.exists():
        return False, {}, f"Image file does not exist: {p}"

    try:
        with Image.open(p) as img_raw:
            im = img_raw.convert("RGB")
            w, h = im.size

            if w < 100 or h < 100:
                return False, {"dimensions": f"{w}x{h}"}, "Image too small for contamination analysis"

            arr = np.array(im, dtype=np.float32)

            # Analyze top bar (header region: y=0..6% of height)
            top_band = arr[:max(1, int(h * 0.06)), :]
            top_mean = float(top_band.mean())
            top_std = float(top_band.std())

            # Analyze bottom bar (footer region: y=92%..100% of height)
            bot_band = arr[min(h - 1, int(h * 0.92)):, :]
            bot_mean = float(bot_band.mean())
            bot_std = float(bot_band.std())

            # Google Web UI chrome signatures:
            # 1. Light Mode UI chrome (near-white / light gray bar)
            is_top_light_ui = (top_mean >= top_mean_threshold and top_std <= top_max_std)
            is_bot_light_ui = (bot_mean >= bot_mean_threshold and bot_std <= bot_max_std)
            
            # 2. Dark Mode UI chrome (near-black / flat dark composer bar: mean <= 35 and std <= 12)
            is_bot_dark_ui = (bot_mean <= 35.0 and bot_std <= 12.0)
            
            # UI Contamination occurs if:
            # - Both top and bottom have browser chrome
            # - OR bottom contains a flat, uniform composer bar / footer banner (width > 80% with low variance)
            is_contaminated = bool((is_top_light_ui and is_bot_light_ui) or is_bot_light_ui or (is_bot_dark_ui and bot_std <= 8.0))

            metrics = {
                "dimensions": f"{w}x{h}",
                "top_mean": round(top_mean, 2),
                "top_std": round(top_std, 2),
                "bot_mean": round(bot_mean, 2),
                "bot_std": round(bot_std, 2),
                "is_top_light_ui": is_top_light_ui,
                "is_bot_light_ui": is_bot_light_ui,
                "is_bot_dark_ui": is_bot_dark_ui,
                "is_contaminated": is_contaminated,
            }

            if is_contaminated:
                reason = (
                    f"UI_CONTAMINATION: Detected Gemini Web UI chrome in image "
                    f"(top_mean={top_mean:.1f}, top_std={top_std:.1f}, "
                    f"bot_mean={bot_mean:.1f}, bot_std={bot_std:.1f})"
                )
                logger.warning(
                    f"[IMAGE_GUARD][UI_CONTAMINATION_DETECTED]\n"
                    f"video_id={video_id}\n"
                    f"path={p}\n"
                    f"top_mean={top_mean:.1f} top_std={top_std:.1f}\n"
                    f"bot_mean={bot_mean:.1f} bot_std={bot_std:.1f}"
                )
                return True, metrics, reason

            return False, metrics, "PASS: No UI contamination detected"

    except Exception as exc:
        logger.error(f"[IMAGE_GUARD][UI_CHECK_ERROR] Failed to check UI contamination for video_id={video_id}: {exc}")
        return False, {"error": str(exc)}, f"UI contamination check error: {exc}"


def verify_artifact_visual_integrity(
    image_path: Union[Path, str],
    min_std: float = 5.0,
    check_ui: bool = True,
    video_id: str = "",
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Comprehensive visual artifact integrity verifier:
    1. File exists, non-empty, and decodable.
    2. Image content is not solid blank/uniform placeholder (std >= min_std).
    3. Image does not contain Gemini UI / browser chrome contamination.
    """
    p = Path(image_path)
    if not p.exists() or not p.is_file():
        return False, f"File does not exist: {p}", {}

    if p.stat().st_size < 1000:
        return False, f"File too small ({p.stat().st_size} bytes)", {}

    try:
        with Image.open(p) as img:
            img.load()
            w, h = img.size
            if w < 320 or h < 180:
                return False, f"Image dimensions too small: ({w}x{h})", {"dimensions": f"{w}x{h}"}
            arr = np.array(img.convert("RGB"), dtype=np.float32)
            pixel_std = float(np.std(arr))
            if pixel_std < min_std:
                return False, f"Flat/blank uniform image detected (std={pixel_std:.2f} < min {min_std})", {"std": pixel_std}

        if check_ui:
            is_contam, contam_metrics, contam_reason = check_ui_contamination(p, video_id=video_id)
            if is_contam:
                return False, f"UI Contamination: {contam_reason}", contam_metrics

        return True, "Artifact visual integrity verified", {"dimensions": f"{w}x{h}", "std": round(pixel_std, 2)}
    except Exception as exc:
        return False, f"Visual integrity verification error: {exc}", {}


def check_textless_integrity(
    image_path: Optional[Union[Path, str]],
    video_title: str = "",
    video_id: str = "",
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Validates textless integrity of a candidate thumbnail image.
    Returns (is_textless: bool, metrics: dict, reason: str).
    """
    from modules.thumbnail_text_detector import check_textless_integrity as _check
    if image_path is None:
        return False, {}, "Missing image path"
    return _check(image_path=image_path, video_title=video_title, video_id=video_id)


