"""
before_after_compositor.py
==========================

Phase N.4 — Before/After Thumbnail Compositor Module for AI Thumbnail Studio.

Combines an original YouTube thumbnail and a final generated/cleaned thumbnail
into a single 1280x720 PNG before/after comparison image, following the exact
layout, geometry, borders, and typography of the design reference:
`docs/YT thumbnail sample before vs after.png`.

Key Design & Operational Specifications:
----------------------------------------
- Output Canvas: 1280x720 pixels PNG, RGB.
- Background: Pure White (255, 255, 255).
- Left Panel: Original YouTube Thumbnail (Center-cropped to 16:9 panel rect).
- Right Panel: Final Generated/Cleaned Thumbnail (Center-cropped to 16:9 panel rect).
- Labels: "BEFORE" (centered under Left Panel) and "AFTER" (centered under Right Panel).
- Font: Bold Sans-Serif (Arial Bold / system default fallback), size 42pt, color (45, 45, 45).
- Borders: Subtle 2px outline around both panel boxes.
- Strict Error Handling: Raises explicit exceptions on missing/corrupt files.
- Deterministic Execution & Source Integrity Protection.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple, Union

from loguru import logger
from PIL import Image, ImageDraw, ImageFont

from modules.config import DEFAULT_FONTS_DIR, DEFAULT_QA_DIR, DEFAULT_REFERENCE_TEMPLATE_PATH

LABEL_FONT_SIZE = 42


def validate_distinct_thumbnail(original_path: Path, generated_path: Path) -> None:
    """Reject a near-copy even when it has been resized or had its colors adjusted."""
    import numpy as np

    with Image.open(original_path) as original, Image.open(generated_path) as generated:
        # Compare composition at the same scale and ignore small compression and color changes.
        original_pixels = np.asarray(original.convert("L").resize((96, 54), Image.Resampling.LANCZOS), dtype=float)
        generated_pixels = np.asarray(generated.convert("L").resize((96, 54), Image.Resampling.LANCZOS), dtype=float)

    source_centered = original_pixels - original_pixels.mean()
    result_centered = generated_pixels - generated_pixels.mean()
    norm = np.linalg.norm(source_centered) * np.linalg.norm(result_centered)
    if norm > 0 and np.sum(source_centered * result_centered) / norm < 0.98:
        return

    matching_regions = 0
    for top in range(0, 54, 18):
        for left in range(0, 96, 24):
            area = np.s_[top:top + 18, left:left + 24]
            source = original_pixels[area]
            result = generated_pixels[area]
            if np.array_equal(source, result):
                matching_regions += 1
                continue
            source = source - source.mean()
            result = result - result.mean()
            norm = np.linalg.norm(source) * np.linalg.norm(result)
            if norm > 0 and np.sum(source * result) / norm >= 0.98:
                matching_regions += 1

    # A new badge, watermark or small caption should not make a copied composition pass.
    if matching_regions >= 10:
        raise ValueError(
            "The generated thumbnail is too similar to the original "
            f"({matching_regions}/12 matching regions). A distinct redesign is required before creating a Titan draft."
        )


def _resolve_label_font(font_size: int = LABEL_FONT_SIZE) -> ImageFont.ImageFont:
    """
    Resolve typography font for before/after labels following strict priority:
    1. Bundled repository fonts (assets/fonts/)
    2. Existing supported OS fonts
    3. Safe default fallback
    """
    # 1. Bundled repository fonts
    bundled_candidates = [
        DEFAULT_FONTS_DIR / "Roboto-Bold.ttf",
        DEFAULT_FONTS_DIR / "DejaVuSans-Bold.ttf",
        DEFAULT_FONTS_DIR / "DejaVuSans.ttf",
        DEFAULT_FONTS_DIR / "arialbd.ttf",
    ]
    for p in bundled_candidates:
        if p.exists():
            try:
                return ImageFont.truetype(str(p), font_size)
            except Exception:
                continue

    # 2. Existing supported OS fonts
    os_candidates = [
        "arialbd.ttf",
        "arial.ttf",
        "calibrib.ttf",
        "segoeuib.ttf",
        "DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/seguibl.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for font_name in os_candidates:
        try:
            return ImageFont.truetype(font_name, font_size)
        except Exception:
            continue

    # 3. Safe fallback
    logger.warning("[BEFORE_AFTER_COMPOSITOR] TrueType font not found, falling back to default font")
    return ImageFont.load_default()


def _crop_to_fit(image: Image.Image, target_size: Tuple[int, int]) -> Image.Image:
    """
    Fit an image into target_size (width, height) using center-crop without stretching
    or distorting aspect ratio.
    """
    target_w, target_h = target_size
    src_w, src_h = image.size

    if src_w <= 0 or src_h <= 0 or target_w <= 0 or target_h <= 0:
        raise ValueError(f"Invalid dimensions for cropping: src=({src_w}x{src_h}), target=({target_w}x{target_h})")

    src_aspect = src_w / src_h
    target_aspect = target_w / target_h

    if abs(src_aspect - target_aspect) < 1e-4:
        # Aspect ratios match; simply resize
        return image.resize((target_w, target_h), Image.Resampling.LANCZOS)

    if src_aspect > target_aspect:
        # Source is wider than target -> crop left and right
        crop_w = int(src_h * target_aspect)
        crop_h = src_h
        left = (src_w - crop_w) // 2
        top = 0
    else:
        # Source is taller than target -> crop top and bottom
        crop_w = src_w
        crop_h = int(src_w / target_aspect)
        left = 0
        top = (src_h - crop_h) // 2

    right = left + crop_w
    bottom = top + crop_h

    cropped = image.crop((left, top, right, bottom))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def compose_before_after(
    original_thumbnail_path: Union[str, Path],
    generated_thumbnail_path: Union[str, Path],
    video_id: str,
    output_dir: Optional[Union[str, Path]] = None,
    reference_template_path: Optional[Union[str, Path]] = None,
    force_refresh: bool = False,
    validate_content: bool = False,
) -> Path:
    """
    Combine original thumbnail and final generated thumbnail into a 1280x720 Before/After comparison PNG.

    Args:
        original_thumbnail_path: Path to the original YouTube thumbnail image.
        generated_thumbnail_path: Path to the final generated/cleaned thumbnail image.
        video_id: YouTube video ID.
        output_dir: Output directory (defaults to data/qa/<video_id>).
        reference_template_path: Optional reference template path (for validation).
        force_refresh: Re-create even if output file exists.

    Returns:
        Path to the written 1280x720 PNG before/after composite image.
    """
    orig_path = Path(original_thumbnail_path)
    gen_path = Path(generated_thumbnail_path)

    # 1. Input Validation
    if not orig_path.exists():
        logger.error(f"[BEFORE_AFTER_COMPOSITOR] Original thumbnail missing: {orig_path}")
        raise FileNotFoundError(f"Original thumbnail does not exist: {orig_path}")

    if not gen_path.exists():
        logger.error(f"[BEFORE_AFTER_COMPOSITOR] Generated thumbnail missing: {gen_path}")
        raise FileNotFoundError(f"Generated thumbnail does not exist: {gen_path}")

    if not video_id or not video_id.strip():
        raise ValueError("video_id must be a non-empty string")

    # Optional reference template validation
    ref_path = Path(reference_template_path) if reference_template_path else Path(DEFAULT_REFERENCE_TEMPLATE_PATH)
    if reference_template_path and not ref_path.exists():
        logger.error(f"[BEFORE_AFTER_COMPOSITOR] Reference template specified but missing: {ref_path}")
        raise FileNotFoundError(f"Reference template does not exist: {ref_path}")

    # Determine Output Directory & Path
    out_dir = Path(output_dir) if output_dir else Path(DEFAULT_QA_DIR) / video_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{video_id}_before_after.png"

    PANEL_Y = 154
    PANEL_WIDTH = 600
    PANEL_HEIGHT = 352
    LEFT_PANEL_X = 20
    RIGHT_PANEL_X = 660

    if out_file.exists() and not force_refresh:
        try:
            with Image.open(out_file) as im_cached:
                arr_cached = np.array(im_cached)
                left_panel_cached = arr_cached[PANEL_Y:PANEL_Y+PANEL_HEIGHT, LEFT_PANEL_X:LEFT_PANEL_X+PANEL_WIDTH]
                cached_left_std = float(np.mean([np.std(left_panel_cached[:,:,0]), np.std(left_panel_cached[:,:,1]), np.std(left_panel_cached[:,:,2])]))
                if cached_left_std >= 5.0:
                    logger.info(f"[BEFORE_AFTER_COMPOSITOR] Using valid cached output: {out_file} (left_std={cached_left_std:.1f})")
                    return out_file
                else:
                    logger.warning(f"[BEFORE_AFTER_COMPOSITOR] Cached composite {out_file} contains dummy blue panel (std={cached_left_std:.1f}). Re-generating...")
        except Exception:
            pass

    logger.info(f"[BEFORE_AFTER_COMPOSITOR] Generating Before/After composite for video={video_id}")

    # Record initial file modification times for source integrity check
    orig_mtime_before = orig_path.stat().st_mtime
    gen_mtime_before = gen_path.stat().st_mtime

    # 2. Open & Load Source Images with Content Integrity Verification
    import numpy as np
    from modules.thumbnail_downloader import ensure_source_thumbnail, validate_image

    try:
        orig_img = Image.open(orig_path).convert("RGB")
        orig_arr = np.array(orig_img, dtype=np.float32)
        orig_spatial_std = float(np.mean([np.std(orig_arr[:, :, 0]), np.std(orig_arr[:, :, 1]), np.std(orig_arr[:, :, 2])]))
        
        is_dummy_blue = (
            orig_spatial_std < 2.0
            and abs(float(np.mean(orig_arr[:, :, 0])) - 39.0) < 10.0
            and abs(float(np.mean(orig_arr[:, :, 2])) - 70.0) < 10.0
        )
        is_blank_screen = (orig_spatial_std < 1.0 and float(np.mean(orig_arr)) < 5.0)

        if is_dummy_blue or is_blank_screen or (validate_content and orig_spatial_std < 5.0):
            logger.warning(
                f"[BEFORE_AFTER_COMPOSITOR] Original thumbnail {orig_path} failed spatial variance check "
                f"(spatial_std={orig_spatial_std:.2f}). Attempting auto-heal from YouTube CDN..."
            )
            try:
                healed_path = ensure_source_thumbnail(video_id)
                orig_img = Image.open(healed_path).convert("RGB")
                orig_arr = np.array(orig_img, dtype=np.float32)
                orig_spatial_std = float(np.mean([np.std(orig_arr[:, :, 0]), np.std(orig_arr[:, :, 1]), np.std(orig_arr[:, :, 2])]))
            except Exception as heal_err:
                logger.error(f"[BEFORE_AFTER_COMPOSITOR] Auto-heal failed: {heal_err}")

            if is_dummy_blue or is_blank_screen or (validate_content and orig_spatial_std < 5.0):
                raise ValueError(
                    f"Original thumbnail {orig_path} is blank or uniform solid dummy placeholder (spatial_std={orig_spatial_std:.2f})"
                )
    except Exception as exc:
        logger.error(f"[BEFORE_AFTER_COMPOSITOR] Failed to open/validate original thumbnail {orig_path}: {exc}")
        raise IOError(f"Failed to open original thumbnail {orig_path}: {exc}") from exc

    try:
        gen_img = Image.open(gen_path).convert("RGB")
        gen_arr = np.array(gen_img, dtype=np.float32)
        gen_spatial_std = float(np.mean([np.std(gen_arr[:, :, 0]), np.std(gen_arr[:, :, 1]), np.std(gen_arr[:, :, 2])]))
        if validate_content and gen_spatial_std < 5.0:
            raise ValueError(
                f"Generated thumbnail {gen_path} is blank or uniform solid image (spatial_std={gen_spatial_std:.2f} < 5.0)"
            )
    except Exception as exc:
        logger.error(f"[BEFORE_AFTER_COMPOSITOR] Failed to open/validate generated thumbnail {gen_path}: {exc}")
        raise IOError(f"Failed to open generated thumbnail {gen_path}: {exc}") from exc

    # 3. Geometry & Layout Constants (Measured from docs/YT thumbnail sample before vs after.png)
    CANVAS_WIDTH = 1280
    CANVAS_HEIGHT = 720
    PANEL_Y = 154
    PANEL_WIDTH = 600
    PANEL_HEIGHT = 352

    LEFT_PANEL_X = 20
    RIGHT_PANEL_X = 660

    LABEL_Y = 538
    LABEL_FONT_SIZE = 42
    TEXT_COLOR = (45, 45, 45)
    BORDER_COLOR = (180, 180, 180)
    BORDER_WIDTH = 2

    # 4. Crop & Fit Source Images into Panel Aspect Ratio
    try:
        left_fitted = _crop_to_fit(orig_img, (PANEL_WIDTH, PANEL_HEIGHT))
        right_fitted = _crop_to_fit(gen_img, (PANEL_WIDTH, PANEL_HEIGHT))
    except Exception as exc:
        logger.error(f"[BEFORE_AFTER_COMPOSITOR] Image fitting failed: {exc}")
        raise ValueError(f"Image fitting failed: {exc}") from exc

    # 5. Build White Canvas & Composite Panels
    canvas = Image.new("RGB", (CANVAS_WIDTH, CANVAS_HEIGHT), color=(255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    # Paste left (Original) & right (Generated) panels
    canvas.paste(left_fitted, (LEFT_PANEL_X, PANEL_Y))
    canvas.paste(right_fitted, (RIGHT_PANEL_X, PANEL_Y))

    # Draw Panel Borders
    draw.rectangle(
        [LEFT_PANEL_X, PANEL_Y, LEFT_PANEL_X + PANEL_WIDTH, PANEL_Y + PANEL_HEIGHT],
        outline=BORDER_COLOR,
        width=BORDER_WIDTH,
    )
    draw.rectangle(
        [RIGHT_PANEL_X, PANEL_Y, RIGHT_PANEL_X + PANEL_WIDTH, PANEL_Y + PANEL_HEIGHT],
        outline=BORDER_COLOR,
        width=BORDER_WIDTH,
    )

    # 6. Load Typography Font
    font = _resolve_label_font(LABEL_FONT_SIZE)

    # 7. Render "BEFORE" & "AFTER" Labels Centered Below Each Panel
    # BEFORE Label (centered at LEFT_PANEL_X + PANEL_WIDTH // 2 = 320)
    b_bbox = font.getbbox("BEFORE")
    b_width = b_bbox[2] - b_bbox[0]
    left_center = LEFT_PANEL_X + (PANEL_WIDTH // 2)
    b_x = left_center - (b_width // 2)
    draw.text((b_x, LABEL_Y), "BEFORE", fill=TEXT_COLOR, font=font)

    # AFTER Label (centered at RIGHT_PANEL_X + PANEL_WIDTH // 2 = 960)
    a_bbox = font.getbbox("AFTER")
    a_width = a_bbox[2] - a_bbox[0]
    right_center = RIGHT_PANEL_X + (PANEL_WIDTH // 2)
    a_x = right_center - (a_width // 2)
    draw.text((a_x, LABEL_Y), "AFTER", fill=TEXT_COLOR, font=font)

    # 8. Atomic Output Save
    tmp_out = out_dir / f"{video_id}_before_after_tmp.png"
    try:
        canvas.save(tmp_out, format="PNG")
        if out_file.exists():
            out_file.unlink()
        tmp_out.rename(out_file)
    except Exception as exc:
        if tmp_out.exists():
            tmp_out.unlink()
        logger.error(f"[BEFORE_AFTER_COMPOSITOR] Failed to save output image {out_file}: {exc}")
        raise IOError(f"Failed to save output image {out_file}: {exc}") from exc

    # 9. Verify Source Integrity (Sources must remain untouched)
    if orig_path.stat().st_mtime != orig_mtime_before or gen_path.stat().st_mtime != gen_mtime_before:
        logger.error("[BEFORE_AFTER_COMPOSITOR] Source image was modified during composition!")
        raise RuntimeError("Source image modification detected during before/after composition")

    logger.info(f"[BEFORE_AFTER_COMPOSITOR] Successfully created before/after composite: {out_file} (1280x720)")
    return out_file
