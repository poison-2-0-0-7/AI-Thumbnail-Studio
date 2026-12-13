"""
youtube_home_mockup.py
======================

Phase N.7.9 — Final YouTube Home Mockup Quality Pass & Professional Compositor.

Loads docs/youtube_home_reference.png directly as the visual base template,
applies a 4x supersampled antialiased rounded corner mask to the Card 2 thumbnail,
and performs a high-precision targeted replacement of ONLY Card 2 (Top-Middle)
with intelligent 2-line balanced title auto-fitting:

    ┌────────────┬────────────────┬────────────┐
    │ CARD 1     │ CARD 2 TARGET  │ CARD 3     │
    │ UNCHANGED  │ REPLACED       │ UNCHANGED  │
    ├────────────┼────────────────┼────────────┤
    │ CARD 4     │ CARD 5         │ CARD 6     │
    │ UNCHANGED  │ UNCHANGED      │ UNCHANGED  │
    └────────────┴────────────────┴────────────┘

Exact Reference Geometry:
-------------------------
- Base Template: docs/youtube_home_reference.png (RGB, 1280x720).
- Card 2 Thumbnail Rect: x=447..834, y=10..228 (Width=387, Height=218 pixels).
- Card 2 Title Rect: x=495..834, y=237..281 (Width=339, Height=44 pixels).
- Corner Radius: 12px rounded corner mask with 4x supersampling antialiasing.
- Title Fitting: fit_title_to_box() algorithm (2-line balanced auto-fit).
- Cards 1, 3, 4, 5, 6 & Header: 100% UNCHANGED (exact reference pixels preserved).
- Zero AI generation, zero network calls, 100% local deterministic execution.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple, Union

from loguru import logger
from PIL import Image, ImageDraw, ImageFont

from modules.config import DEFAULT_FONTS_DIR, DEFAULT_QA_DIR, DEFAULT_REFERENCE_MOCKUP_PATH


# Keep modifiers, flags, and joined emoji together for font shaping.
_EMOJI_SYMBOL = r"[\U0001F300-\U0001FAFF\u2600-\u27BF](?:\uFE0F)?[\U0001F3FB-\U0001F3FF]?"
_EMOJI_RUN = re.compile(
    rf"(?:[\U0001F1E6-\U0001F1FF]{{2}}|[0-9#*]\uFE0F?\u20E3|{_EMOJI_SYMBOL}(?:\u200D{_EMOJI_SYMBOL})*)"
)


@lru_cache(maxsize=16)
def _resolve_emoji_font(size: int) -> Optional[ImageFont.FreeTypeFont]:
    for name in ("seguiemj.ttf", "NotoEmoji-Regular.ttf", "NotoColorEmoji.ttf", "Apple Color Emoji.ttc"):
        for path in (DEFAULT_FONTS_DIR / name, name):
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return None


def _title_runs(text: str, font: ImageFont.ImageFont, size: int):
    matches = list(_EMOJI_RUN.finditer(text))
    emoji_font = _resolve_emoji_font(size) if matches else None
    if emoji_font is None:
        yield text, font, False
        return
    start = 0
    for match in matches:
        if match.start() > start:
            yield text[start:match.start()], font, False
        yield match.group(), emoji_font, True
        start = match.end()
    if start < len(text):
        yield text[start:], font, False


def _title_width(text: str, font: ImageFont.ImageFont, size: int) -> float:
    return sum(run_font.getlength(run) for run, run_font, _ in _title_runs(text, font, size))


def _resolve_mockup_font(size: int) -> ImageFont.ImageFont:
    """
    Resolve typography font for YouTube home mockup following strict priority:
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
                return ImageFont.truetype(str(p), size)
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
    for fname in os_candidates:
        try:
            return ImageFont.truetype(fname, size)
        except Exception:
            continue

    # 3. Safe fallback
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
        return image.resize((target_w, target_h), Image.Resampling.LANCZOS)

    if src_aspect > target_aspect:
        crop_w = int(src_h * target_aspect)
        crop_h = src_h
        left = (src_w - crop_w) // 2
        top = 0
    else:
        crop_w = src_w
        crop_h = int(src_w / target_aspect)
        left = 0
        top = (src_h - crop_h) // 2

    right = left + crop_w
    bottom = top + crop_h

    cropped = image.crop((left, top, right, bottom))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def _apply_rounded_corners(
    image: Image.Image,
    radius: int = 12,
    bg_color: Tuple[int, int, int] = (250, 250, 250),
) -> Image.Image:
    """
    Apply smooth 4x supersampled antialiased rounded corners to a thumbnail patch.
    Blends corners cleanly against the background color with zero halos or jagged edges.
    """
    w, h = image.size
    scale = 4  # 4x supersampling for ultra-smooth antialiasing
    mask = Image.new("L", (w * scale, h * scale), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([0, 0, w * scale - 1, h * scale - 1], radius=radius * scale, fill=255)
    mask = mask.resize((w, h), Image.Resampling.LANCZOS)

    bg = Image.new("RGB", (w, h), bg_color)
    bg.paste(image, (0, 0), mask=mask)
    return bg


def fit_title_to_box(
    title: str,
    box: Tuple[int, int, int, int] = (495, 237, 834, 281),
    preferred_size: int = 14,
    min_size: int = 9,
) -> Tuple[ImageFont.ImageFont, List[str], int, int]:
    """
    Intelligent auto-fit & multi-line wrapping algorithm for YouTube video titles.
    Balances titles > 25 chars naturally across 2 lines and steps down font size if needed
    to ensure title fits perfectly inside box (x1, y1, x2, y2) without overflowing.
    """
    tx1, ty1, tx2, ty2 = box
    max_w = tx2 - tx1
    max_h = ty2 - ty1
    clean_text = title.strip()
    words = clean_text.split()

    if not words:
        font = ImageFont.load_default()
        return font, [], 14, preferred_size

    for size in range(preferred_size, min_size - 1, -1):
        font = _resolve_mockup_font(size)
        line_height = int(size * 1.25)

        # For longer titles (>25 chars), prefer balanced 2-line layout
        if len(clean_text) > 25 and len(words) >= 3:
            best_split = len(words) // 2
            best_diff = float("inf")
            for split_idx in range(1, len(words)):
                l1 = " ".join(words[:split_idx])
                l2 = " ".join(words[split_idx:])
                w1 = _title_width(l1, font, size)
                w2 = _title_width(l2, font, size)
                if w1 <= max_w and w2 <= max_w:
                    diff = abs(w1 - w2)
                    if diff < best_diff:
                        best_diff = diff
                        best_split = split_idx

            lines = [" ".join(words[:best_split]), " ".join(words[best_split:])]
        else:
            lines = []
            curr = ""
            for w in words:
                test = f"{curr} {w}".strip()
                if _title_width(test, font, size) <= max_w:
                    curr = test
                else:
                    if curr:
                        lines.append(curr)
                    curr = w
            if curr:
                lines.append(curr)

        total_h = len(lines) * line_height
        if len(lines) <= 2 and total_h <= max_h:
            all_fit = all(_title_width(line, font, size) <= max_w for line in lines)
            if all_fit:
                return font, lines, line_height, size

    # Fallback
    fallback_font = _resolve_mockup_font(min_size)
    return fallback_font, [clean_text], int(min_size * 1.25), min_size


def create_youtube_home_mockup(
    generated_thumbnail_path: Union[str, Path],
    video_title: str,
    video_id: str,
    output_dir: Optional[Union[str, Path]] = None,
    reference_template_path: Optional[Union[str, Path]] = None,
    corner_radius: int = 12,
    force_refresh: bool = False,
) -> Path:
    """
    Create a professional 1280x720 PNG YouTube Home Screen Mockup with rounded thumbnail corners
    and 2-line balanced title auto-fitting. Card 2 (Top Middle) ALWAYS contains the generated
    thumbnail & original video title.

    Args:
        generated_thumbnail_path: Path to candidate generated thumbnail PNG.
        video_title: Exact original YouTube video title.
        video_id: Video ID.
        output_dir: Output directory (defaults to data/qa/<video_id>).
        reference_template_path: Path to reference base image (defaults to docs/youtube_home_reference.png).
        corner_radius: Pixel radius for rounded thumbnail corners.
        force_refresh: Overwrite existing mockup artifact.

    Returns:
        Path to generated 1280x720 PNG mockup artifact.
    """
    gen_path = Path(generated_thumbnail_path)
    ref_path = Path(reference_template_path) if reference_template_path else DEFAULT_REFERENCE_MOCKUP_PATH

    # 1. Validation
    if not ref_path.exists():
        logger.error(f"[YOUTUBE_MOCKUP] Reference template missing: {ref_path}")
        raise FileNotFoundError(f"EXACT REFERENCE SCREENSHOT NOT FOUND: {ref_path}")

    if not gen_path.exists():
        logger.error(f"[YOUTUBE_MOCKUP] Generated thumbnail missing: {gen_path}")
        raise FileNotFoundError(f"Generated thumbnail does not exist: {gen_path}")

    if not video_id or not video_id.strip():
        raise ValueError("video_id must be a non-empty string")

    if video_title is None or not str(video_title).strip():
        logger.error("[YOUTUBE_MOCKUP] video_title is empty or None")
        raise ValueError("video_title must be a non-empty string")

    clean_title = str(video_title).strip()
    clean_vid = video_id.strip()

    # Determine output path
    out_dir = Path(output_dir) if output_dir else Path(DEFAULT_QA_DIR) / clean_vid
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{clean_vid}_youtube_mockup.png"

    if out_file.exists() and not force_refresh:
        logger.info(f"[YOUTUBE_MOCKUP] Using cached output mockup: {out_file}")
        return out_file

    gen_mtime_before = gen_path.stat().st_mtime
    ref_mtime_before = ref_path.stat().st_mtime

    # 2. Open Reference Base Image
    try:
        base_canvas = Image.open(ref_path).convert("RGB")
    except Exception as exc:
        logger.error(f"[YOUTUBE_MOCKUP] Failed to open reference template {ref_path}: {exc}")
        raise IOError(f"Failed to open reference template {ref_path}: {exc}") from exc

    if base_canvas.size != (1280, 720):
        base_canvas = base_canvas.resize((1280, 720), Image.Resampling.LANCZOS)

    # 3. Open Target Generated Thumbnail
    try:
        target_raw = Image.open(gen_path).convert("RGB")
    except Exception as exc:
        logger.error(f"[YOUTUBE_MOCKUP] Failed to open generated image {gen_path}: {exc}")
        raise IOError(f"Failed to open generated image {gen_path}: {exc}") from exc

    # 4. Target Card 2 Coordinates
    C2_THUMB_RECT = (447, 10, 834, 228)   # Width=387, Height=218
    C2_TITLE_RECT = (495, 237, 834, 281)  # Width=339, Height=44

    tw = C2_THUMB_RECT[2] - C2_THUMB_RECT[0]
    th = C2_THUMB_RECT[3] - C2_THUMB_RECT[1]

    # Fit target thumbnail into Card 2 thumbnail rect (387x218) without stretching
    target_fitted = _crop_to_fit(target_raw, (tw, th))
    patch_rounded = _apply_rounded_corners(target_fitted, radius=corner_radius)

    # Paste rounded target thumbnail over Card 2 thumbnail region ONLY
    base_canvas.paste(patch_rounded, (C2_THUMB_RECT[0], C2_THUMB_RECT[1]))

    # 5. Clear & Render Card 2 Title Region ONLY
    tx1, ty1, tx2, ty2 = C2_TITLE_RECT

    draw = ImageDraw.Draw(base_canvas)
    draw.rectangle([tx1, ty1, tx2, ty2], fill=(250, 250, 250))

    # Auto-fit & wrap Card 2 title text
    font, lines, line_h, font_size = fit_title_to_box(
        clean_title,
        box=C2_TITLE_RECT,
        preferred_size=14,
        min_size=9,
    )

    curr_y = ty1
    for line in lines[:2]:
        runs = list(_title_runs(line, font, font_size))
        if len(runs) == 1 and not runs[0][2]:
            draw.text((tx1, curr_y), line, fill=(15, 15, 15), font=font)
        else:
            x = tx1
            for run, run_font, is_emoji in runs:
                draw.text(
                    (x, curr_y + font_size), run, fill=(15, 15, 15),
                    font=run_font, anchor="ls", embedded_color=is_emoji,
                )
                x += run_font.getlength(run)
        curr_y += line_h

    # 6. Atomic Save
    tmp_out = out_dir / f"{clean_vid}_youtube_mockup_tmp.png"
    try:
        base_canvas.save(tmp_out, format="PNG")
        if out_file.exists():
            out_file.unlink()
        tmp_out.rename(out_file)
    except Exception as exc:
        if tmp_out.exists():
            tmp_out.unlink()
        logger.error(f"[YOUTUBE_MOCKUP] Failed to save mockup artifact {out_file}: {exc}")
        raise IOError(f"Failed to save mockup artifact {out_file}: {exc}") from exc

    # 7. Integrity Checks
    if gen_path.stat().st_mtime != gen_mtime_before:
        logger.error("[YOUTUBE_MOCKUP] Source generated thumbnail was modified during composition!")
        raise RuntimeError("Source image modification detected during mockup composition")

    if ref_path.stat().st_mtime != ref_mtime_before:
        logger.error("[YOUTUBE_MOCKUP] Source reference template was modified during composition!")
        raise RuntimeError("Reference template modification detected during mockup composition")

    logger.info(f"[YOUTUBE_MOCKUP] Successfully created professional YouTube Home Screen Mockup: {out_file} (1280x720)")
    return out_file
