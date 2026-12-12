"""
native_thumbnail_compositor.py
==============================
Phase 15.0 — Native Thumbnail Compositor Engine.

Deterministic local multi-layer compositor transforming source photographs into
professionally art-directed YouTube thumbnails without relying on generative inpainting models.

Layers:
1. Canvas Contract (Exact 1280x720 16:9)
2. Background Treatment Engine (Original, Darken, Blur, Vignette)
3. Hero Subject Engine (Prominence 55-70%, Scaling, Cutout Overlay, Drop Shadow)
4. Typography Engine (Bold High-Contrast Font, Multi-Pass Outline Stroke, Drop Shadow, Safe Placement)
5. Color & Contrast Grading (Vibrancy, Contrast, Sharpness)
"""

from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import List, Optional, Tuple, Union

from loguru import logger
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from modules.config import DEFAULT_COMPOSITION_DIR, DEFAULT_FONTS_DIR, PROJECT_ROOT
from modules.models import (
    AssetManifest,
    BackgroundMode,
    ExtractedAsset,
    NativeCompositionMetadata,
    NativeCompositorParams,
    NormalizedBBox,
    RedesignBlueprint,
)
from modules.pre_gemini_composition import (
    calculate_smart_16_9_crop,
    generate_pre_gemini_composition,
    resolve_hero_bounding_box,
)

# ---------------------------------------------------------------------------
# Font Resolution Utility
# ---------------------------------------------------------------------------

BUNDLED_FONTS_DIR = DEFAULT_FONTS_DIR

BUNDLED_FONT_CANDIDATES = {
    "impact": [
        BUNDLED_FONTS_DIR / "Impact.ttf",
        BUNDLED_FONTS_DIR / "impact.ttf",
        BUNDLED_FONTS_DIR / "Roboto-Bold.ttf",
        BUNDLED_FONTS_DIR / "DejaVuSans-Bold.ttf",
    ],
    "arial_bold": [
        BUNDLED_FONTS_DIR / "Roboto-Bold.ttf",
        BUNDLED_FONTS_DIR / "DejaVuSans-Bold.ttf",
        BUNDLED_FONTS_DIR / "arialbd.ttf",
    ],
    "segoe_black": [
        BUNDLED_FONTS_DIR / "Roboto-Bold.ttf",
        BUNDLED_FONTS_DIR / "DejaVuSans-Bold.ttf",
    ],
    "default": [
        BUNDLED_FONTS_DIR / "Roboto-Bold.ttf",
        BUNDLED_FONTS_DIR / "DejaVuSans-Bold.ttf",
        BUNDLED_FONTS_DIR / "DejaVuSans.ttf",
    ],
}

OS_FONT_CANDIDATES = {
    "impact": [
        Path("C:/Windows/Fonts/impact.ttf"),
        Path("C:/Windows/Fonts/seguibl.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ],
    "arial_bold": [
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/seguibl.ttf"),
        Path("C:/Windows/Fonts/impact.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ],
    "segoe_black": [
        Path("C:/Windows/Fonts/seguibl.ttf"),
        Path("C:/Windows/Fonts/impact.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
    ],
    "default": [
        Path("C:/Windows/Fonts/impact.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/seguibl.ttf"),
        Path("C:/Windows/Fonts/tahomabd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ],
}

# Backward compatibility alias
FONT_CANDIDATES = OS_FONT_CANDIDATES


def get_compositor_font(font_name: str = "impact", font_size: int = 72) -> ImageFont.ImageFont:
    """
    Resolve a high-impact bold TTF font following strict priority:
    1. Bundled repository font (assets/fonts/)
    2. Existing supported OS font
    3. Existing safe fallback (ImageFont.load_default())
    """
    key = font_name.lower()

    # 1. Bundled repository font
    bundled_list = BUNDLED_FONT_CANDIDATES.get(key, BUNDLED_FONT_CANDIDATES["default"])
    for p in bundled_list:
        if p.exists():
            try:
                return ImageFont.truetype(str(p), font_size)
            except Exception:
                continue

    # Fallback to any bundled font in assets/fonts/
    if BUNDLED_FONTS_DIR.exists():
        for p in [BUNDLED_FONTS_DIR / "Roboto-Bold.ttf", BUNDLED_FONTS_DIR / "DejaVuSans-Bold.ttf", BUNDLED_FONTS_DIR / "DejaVuSans.ttf"]:
            if p.exists():
                try:
                    return ImageFont.truetype(str(p), font_size)
                except Exception:
                    continue

    # 2. Existing supported OS font
    os_list = OS_FONT_CANDIDATES.get(key, OS_FONT_CANDIDATES["default"])
    for p in os_list:
        if p.exists():
            try:
                return ImageFont.truetype(str(p), font_size)
            except Exception:
                continue

    # Fallback to system font by name
    for sys_name in [f"{font_name}.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"]:
        try:
            return ImageFont.truetype(sys_name, font_size)
        except Exception:
            continue

    # 3. Existing safe fallback
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Background Layer Treatment Engine
# ---------------------------------------------------------------------------

def apply_background_treatment(
    base_16_9: Image.Image,
    mode: BackgroundMode = "BACKGROUND_BLUR",
    blur_radius: float = 16.0,
    dim_factor: float = 0.80,
) -> Image.Image:
    """Apply deterministic background treatment: ORIGINAL, DARKEN, or BLUR."""
    canvas = base_16_9.convert("RGB")

    if mode == "BACKGROUND_ORIGINAL":
        return canvas

    if mode == "BACKGROUND_DARKEN":
        enhancer = ImageEnhance.Brightness(canvas)
        return enhancer.enhance(dim_factor)

    if mode == "BACKGROUND_BLUR":
        # Apply Gaussian blur then dim slightly for contrast separation
        blurred = canvas.filter(ImageFilter.GaussianBlur(radius=blur_radius))
        enhancer = ImageEnhance.Brightness(blurred)
        return enhancer.enhance(dim_factor)

    return canvas


def apply_edge_vignette(img: Image.Image, strength: float = 0.25) -> Image.Image:
    """Apply a smooth radial vignette darkening outer margins to focus viewer gaze."""
    if strength <= 0.0:
        return img

    w, h = img.size
    # Create radial gradient mask using numpy
    x = np.linspace(-1, 1, w)
    y = np.linspace(-1, 1, h)
    xx, yy = np.meshgrid(x, y)
    radius = np.sqrt(xx**2 + yy**2)

    # Normalized vignette falloff
    vignette = np.clip((radius - 0.4) / 0.8, 0, 1)
    darkness = 1.0 - (vignette * strength)

    img_arr = np.array(img, dtype=np.float32)
    for c in range(3):
        img_arr[:, :, c] = np.clip(img_arr[:, :, c] * darkness, 0, 255)

    return Image.fromarray(img_arr.astype(np.uint8))


def generate_clean_background_plate(
    source_img: Image.Image,
    crop_rect: Tuple[int, int, int, int],
    hero_asset_path: Optional[Path] = None,
    hero_bbox: Optional[List[float]] = None,
) -> Image.Image:
    """
    Generate a clean background plate by removing the primary hero subject (rider + motorcycle)
    using OpenCV Inpainting with the dilated hero mask.
    Prevents background duplication / ghosting when scaling or shifting the hero cutout.
    """
    import cv2
    img_bgr = cv2.cvtColor(np.array(source_img.convert("RGB")), cv2.COLOR_RGB2BGR)
    h, w = img_bgr.shape[:2]
    mask = np.zeros((h, w), dtype=np.uint8)

    if hero_asset_path and Path(hero_asset_path).exists():
        cutout = cv2.imread(str(hero_asset_path), cv2.IMREAD_UNCHANGED)
        if cutout is not None and cutout.shape[2] == 4 and hero_bbox:
            bx1, by1, bx2, by2 = [int(round(c)) for c in hero_bbox]
            ch, cw = cutout.shape[:2]
            x_end = min(w, bx1 + cw)
            y_end = min(h, by1 + ch)
            mask_w = x_end - bx1
            mask_h = y_end - by1
            if mask_w > 0 and mask_h > 0:
                mask[by1:y_end, bx1:x_end] = cutout[:mask_h, :mask_w, 3]

    if np.count_nonzero(mask) == 0 and hero_bbox:
        bx1, by1, bx2, by2 = [int(round(c)) for c in hero_bbox]
        bx1 = max(0, min(w - 1, bx1))
        by1 = max(0, min(h - 1, by1))
        bx2 = max(bx1 + 1, min(w, bx2))
        by2 = max(by1 + 1, min(h, by2))
        mask[by1:by2, bx1:bx2] = 255

    if np.count_nonzero(mask) > 0:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        dilated_mask = cv2.dilate(mask, kernel, iterations=2)
        clean_bg_bgr = cv2.inpaint(img_bgr, dilated_mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)
    else:
        clean_bg_bgr = img_bgr.copy()

    # Crop clean background plate to 16:9 crop_rect and resize to 1280x720
    cx1, cy1, cx2, cy2 = crop_rect
    cx1 = max(0, min(w - 1, cx1))
    cy1 = max(0, min(h - 1, cy1))
    cx2 = max(cx1 + 1, min(w, cx2))
    cy2 = max(cy1 + 1, min(h, cy2))

    cropped_bg = clean_bg_bgr[cy1:cy2, cx1:cx2]
    cropped_bg_resized = cv2.resize(cropped_bg, (1280, 720), interpolation=cv2.INTER_LANCZOS4)
    clean_bg_rgb = cv2.cvtColor(cropped_bg_resized, cv2.COLOR_BGR2RGB)
    return Image.fromarray(clean_bg_rgb)


# ---------------------------------------------------------------------------
# Hero Cutout Compositing Subsystem
# ---------------------------------------------------------------------------

def find_primary_hero_cutout(manifest: Optional[AssetManifest]) -> Tuple[Optional[Path], Optional[List[float]]]:
    """Find a high-quality segmented RGBA cutout asset and bounding box for the primary hero."""
    if not manifest or not manifest.assets:
        return None, None

    # Priority 1: explicitly marked is_hero or interaction with alpha
    for asset in manifest.assets:
        if (asset.is_hero or asset.type == "interaction") and asset.has_alpha and asset.path:
            p = Path(asset.path)
            if p.exists():
                return p, asset.bbox

    # Priority 2: person or vehicle with alpha
    for asset in manifest.assets:
        if asset.type in ("person", "vehicle") and asset.has_alpha and asset.path:
            p = Path(asset.path)
            if p.exists():
                return p, asset.bbox

    return None, None


def composite_hero_cutout(
    background_canvas: Image.Image,
    cutout_img: Image.Image,
    target_rect: Tuple[int, int, int, int],  # (x1, y1, x2, y2) on 1280x720 canvas
    scale_factor: float = 1.0,
    offset: Tuple[int, int] = (0, 0),
) -> Tuple[Image.Image, Tuple[int, int, int, int]]:
    """
    Composite an RGBA hero cutout onto the background canvas with soft drop shadow.
    """
    if cutout_img.mode != "RGBA":
        cutout_img = cutout_img.convert("RGBA")

    cw, ch = cutout_img.size
    tx1, ty1, tx2, ty2 = target_rect
    tw = max(10, tx2 - tx1)
    th = max(10, ty2 - ty1)

    # Scale cutout to match target area * scale_factor
    scaled_w = int(round(tw * scale_factor))
    scaled_h = int(round(th * scale_factor))

    # Maintain aspect ratio of cutout
    aspect = cw / max(1, ch)
    if scaled_w / max(1, scaled_h) > aspect:
        scaled_w = int(round(scaled_h * aspect))
    else:
        scaled_h = int(round(scaled_w / max(0.01, aspect)))

    resized_cutout = cutout_img.resize((scaled_w, scaled_h), Image.Resampling.LANCZOS)

    # Calculate placement anchor (aligned to bottom-left / center of target box)
    dest_x = tx1 + offset[0] + (tw - scaled_w) // 2
    dest_y = ty2 + offset[1] - scaled_h  # bottom align

    # Clamp to canvas margins
    dest_x = max(-50, min(1280 - scaled_w + 50, dest_x))
    dest_y = max(0, min(720 - scaled_h, dest_y))

    # Soft drop shadow under cutout
    canvas_rgba = background_canvas.convert("RGBA")
    shadow_layer = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    alpha_mask = resized_cutout.split()[3]

    # Create shadow from alpha mask
    shadow_img = Image.new("RGBA", resized_cutout.size, (0, 0, 0, 180))
    shadow_layer.paste(shadow_img, (dest_x + 6, dest_y + 8), mask=alpha_mask)
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=8))

    canvas_rgba = Image.alpha_composite(canvas_rgba, shadow_layer)
    canvas_rgba.paste(resized_cutout, (dest_x, dest_y), mask=alpha_mask)

    final_rgb = canvas_rgba.convert("RGB")
    final_hero_box = (dest_x, dest_y, dest_x + scaled_w, dest_y + scaled_h)
    return final_rgb, final_hero_box


# ---------------------------------------------------------------------------
# Typography Rendering Subsystem
# ---------------------------------------------------------------------------

def wrap_text_to_width(
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 3,
) -> List[str]:
    """Wrap headline text to stay within max pixel width."""
    words = text.strip().split()
    if not words:
        return []

    lines = []
    current_line = []

    for word in words:
        test_line = " ".join(current_line + [word])
        # Measure width
        bbox = font.getbbox(test_line)
        w = bbox[2] - bbox[0]
        if w <= max_width or not current_line:
            current_line.append(word)
        else:
            lines.append(" ".join(current_line))
            current_line = [word]
            if len(lines) >= max_lines - 1:
                break

    if current_line:
        lines.append(" ".join(current_line))

    return lines[:max_lines]


def render_typography_layer(
    canvas: Image.Image,
    headline: str,
    params: NativeCompositorParams,
    safe_region: Optional[str] = None,
    hero_pixel_box: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[Image.Image, Tuple[int, int, int, int]]:
    """
    Render bold, high-contrast, stroke-outlined typography in safe negative space.
    """
    clean_text = (headline or "").strip().upper()
    if not clean_text:
        return canvas, (0, 0, 0, 0)

    canvas_w, canvas_h = canvas.size
    font = get_compositor_font(params.headline_font_name, params.headline_font_size)

    # Determine max available width based on hero placement
    max_text_w = 640
    lines = wrap_text_to_width(clean_text, font, max_text_w, max_lines=3)
    if not lines:
        return canvas, (0, 0, 0, 0)

    # Measure total text block
    line_metrics = []
    total_h = 0
    max_line_w = 0
    for line in lines:
        bbox = font.getbbox(line)
        lw = bbox[2] - bbox[0]
        lh = bbox[3] - bbox[1]
        line_metrics.append((line, lw, lh))
        max_line_w = max(max_line_w, lw)
        total_h += lh + 12  # line spacing

    # Determine safe anchor position
    anchor = (params.text_placement_anchor or safe_region or "top_right").lower()
    margin_x = 60
    margin_y = 50

    if "right" in anchor:
        pos_x = canvas_w - max_line_w - margin_x
        pos_y = margin_y
    elif "left" in anchor:
        pos_x = margin_x
        pos_y = margin_y
    else:  # top_center
        pos_x = (canvas_w - max_line_w) // 2
        pos_y = margin_y

    # Collision avoidance against hero box
    if hero_pixel_box:
        hx1, hy1, hx2, hy2 = hero_pixel_box
        # Check horizontal overlap
        if pos_x < hx2 and (pos_x + max_line_w) > hx1:
            # If overlapping with hero on left, move right
            if (hx1 + hx2) / 2 < canvas_w / 2:
                pos_x = max(pos_x, hx2 + 20)
            else:
                pos_x = min(pos_x, hx1 - max_line_w - 20)

    # Clamp safely inside canvas
    pos_x = max(30, min(canvas_w - max_line_w - 30, pos_x))
    pos_y = max(30, min(canvas_h - total_h - 30, pos_y))

    # Render text onto transparent overlay for Gaussian drop shadow
    text_overlay = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw_overlay = ImageDraw.Draw(text_overlay)

    # Optional subtle dark backing box
    if params.add_text_backing_box:
        box_pad = 16
        bx1 = pos_x - box_pad
        by1 = pos_y - box_pad
        bx2 = pos_x + max_line_w + box_pad
        by2 = pos_y + total_h + box_pad
        draw_overlay.rounded_rectangle(
            [bx1, by1, bx2, by2],
            radius=12,
            fill=(0, 0, 0, 120),
        )

    # Draw drop shadow
    sx, sy = params.shadow_offset
    curr_y = pos_y
    for line, lw, lh in line_metrics:
        draw_overlay.text(
            (pos_x + sx, curr_y + sy),
            line,
            font=font,
            fill=(0, 0, 0, 220),
            stroke_width=params.stroke_width + 2,
            stroke_fill=(0, 0, 0, 220),
        )
        curr_y += lh + 12

    # Draw sharp foreground text with dark outline stroke
    draw_main = ImageDraw.Draw(text_overlay)
    curr_y = pos_y
    for line, lw, lh in line_metrics:
        draw_main.text(
            (pos_x, curr_y),
            line,
            font=font,
            fill=params.headline_color,
            stroke_width=params.stroke_width,
            stroke_fill=params.stroke_color,
        )
        curr_y += lh + 12

    # Composite onto canvas
    canvas_rgba = canvas.convert("RGBA")
    final_rgba = Image.alpha_composite(canvas_rgba, text_overlay)
    final_rgb = final_rgba.convert("RGB")

    text_bbox = (pos_x, pos_y, pos_x + max_line_w, pos_y + total_h)
    return final_rgb, text_bbox


# ---------------------------------------------------------------------------
# Color and Contrast Enhancement Subsystem
# ---------------------------------------------------------------------------

def apply_color_and_contrast_grading(
    img: Image.Image,
    contrast: float = 1.15,
    brightness: float = 1.02,
    saturation: float = 1.20,
    sharpness: float = 1.25,
) -> Image.Image:
    """Apply balanced aesthetic color grading and contrast enhancement."""
    canvas = img.convert("RGB")

    if contrast != 1.0:
        canvas = ImageEnhance.Contrast(canvas).enhance(contrast)

    if brightness != 1.0:
        canvas = ImageEnhance.Brightness(canvas).enhance(brightness)

    if saturation != 1.0:
        canvas = ImageEnhance.Color(canvas).enhance(saturation)

    if sharpness != 1.0:
        canvas = ImageEnhance.Sharpness(canvas).enhance(sharpness)

    return canvas


# ---------------------------------------------------------------------------
# Master Composition Engine
# ---------------------------------------------------------------------------

def compose_native_thumbnail(
    video_id: str,
    source_image_path: Union[Path, str],
    blueprint: Optional[RedesignBlueprint] = None,
    manifest: Optional[AssetManifest] = None,
    params: Optional[NativeCompositorParams] = None,
    output_dir: Optional[Path] = None,
) -> Tuple[Path, NativeCompositionMetadata]:
    """
    Execute full Native Thumbnail Compositor pipeline (Phase 15).

    Saves:
    - ``data/compositions/{video_id}/native_thumbnail.png`` (1280x720 16:9)
    - ``data/compositions/{video_id}/native_composition_metadata.json``

    Returns:
        (native_thumbnail_path, metadata)
    """
    clean_vid = video_id.strip()
    src_path = Path(source_image_path)
    if not src_path.exists():
        raise FileNotFoundError(f"Source thumbnail not found: {src_path}")

    out_base = output_dir or (DEFAULT_COMPOSITION_DIR / clean_vid)
    out_base.mkdir(parents=True, exist_ok=True)
    thumb_path = out_base / "native_thumbnail.png"
    meta_path = out_base / "native_composition_metadata.json"

    p = params or NativeCompositorParams()

    # Step 1: Pre-Gemini Composition Base (1280x720 16:9)
    comp_img_path, comp_meta = generate_pre_gemini_composition(
        video_id=clean_vid,
        source_image_path=src_path,
        blueprint=blueprint,
        manifest=manifest,
        output_dir=out_base,
    )

    with Image.open(comp_img_path) as base_16_9:
        canvas = base_16_9.convert("RGB")

        # Step 2: Background Treatment Layer using Clean Background Plate
        cutout_path, hero_bbox_raw = find_primary_hero_cutout(manifest)
        if p.background_mode != "BACKGROUND_ORIGINAL" and (cutout_path or comp_meta.hero_bbox):
            raw_hero_box = hero_bbox_raw
            if not raw_hero_box and comp_meta.hero_bbox:
                raw_hero_box = [
                    comp_meta.hero_bbox.x * canvas.width,
                    comp_meta.hero_bbox.y * canvas.height,
                    (comp_meta.hero_bbox.x + comp_meta.hero_bbox.width) * canvas.width,
                    (comp_meta.hero_bbox.y + comp_meta.hero_bbox.height) * canvas.height,
                ]

            with Image.open(src_path) as full_src:
                clean_bg_plate = generate_clean_background_plate(
                    source_img=full_src,
                    crop_rect=comp_meta.crop_rectangle,
                    hero_asset_path=cutout_path,
                    hero_bbox=raw_hero_box,
                )
            clean_bg_plate.save(out_base / "clean_background_plate.png")

            bg_canvas = apply_background_treatment(
                base_16_9=clean_bg_plate,
                mode=p.background_mode,
                blur_radius=p.background_blur_radius,
                dim_factor=p.background_dim_factor,
            )
        else:
            bg_canvas = apply_background_treatment(
                base_16_9=canvas,
                mode=p.background_mode,
                blur_radius=p.background_blur_radius,
                dim_factor=p.background_dim_factor,
            )

        # Step 3: Hero Cutout Overlay (if available and background is blurred/darkened)
        cutout_used = False
        hero_px_box = None
        hero_bbox = comp_meta.hero_bbox

        if hero_bbox:
            # Map normalized hero bbox to 1280x720 coordinates
            hx1 = int(round(hero_bbox.x * 1280))
            hy1 = int(round(hero_bbox.y * 720))
            hx2 = int(round((hero_bbox.x + hero_bbox.width) * 1280))
            hy2 = int(round((hero_bbox.y + hero_bbox.height) * 720))
            hero_px_box = (hx1, hy1, hx2, hy2)

        if cutout_path and p.background_mode != "BACKGROUND_ORIGINAL" and hero_px_box:
            try:
                with Image.open(cutout_path) as cutout_img:
                    bg_canvas, hero_px_box = composite_hero_cutout(
                        background_canvas=bg_canvas,
                        cutout_img=cutout_img,
                        target_rect=hero_px_box,
                        scale_factor=p.hero_scale_factor,
                        offset=p.hero_position_offset,
                    )
                    cutout_used = True
            except Exception as e:
                logger.warning("Failed to composite hero cutout: {err}", err=e)

        # Step 4: Headline Text Resolution
        headline = p.headline_text
        if not headline and blueprint and blueprint.typography and blueprint.typography.headline:
            headline = blueprint.typography.headline
        if not headline and blueprint and blueprint.source and blueprint.source.title:
            # Clean headline from title
            raw_title = blueprint.source.title.split("|")[0].split("-")[0].strip()
            headline = raw_title[:24]

        # Step 5: Typography Rendering Layer
        safe_region = None
        if blueprint and blueprint.composition:
            safe_region = blueprint.composition.negative_space or blueprint.composition.safe_text_area

        text_canvas, text_bbox = render_typography_layer(
            canvas=bg_canvas,
            headline=headline or "",
            params=p,
            safe_region=safe_region,
            hero_pixel_box=hero_px_box,
        )

        # Step 6: Vignette Focus
        if p.add_vignette:
            text_canvas = apply_edge_vignette(text_canvas, strength=p.vignette_strength)

        # Step 7: Color, Saturation & Contrast Grading
        final_canvas = apply_color_and_contrast_grading(
            img=text_canvas,
            contrast=p.contrast_factor,
            brightness=p.brightness_factor,
            saturation=p.saturation_factor,
            sharpness=p.sharpness_factor,
        )

        # Step 8: Strict 1280x720 Canvas Normalization
        if final_canvas.size != (1280, 720):
            final_canvas = final_canvas.resize((1280, 720), Image.Resampling.LANCZOS)

        final_canvas.save(thumb_path, format="PNG")

    # Construct and persist metadata
    metadata = NativeCompositionMetadata(
        schema_version="1.0",
        video_id=clean_vid,
        canvas_dimensions=(1280, 720),
        hero_bbox=hero_bbox,
        hero_scale=comp_meta.hero_area_ratio * p.hero_scale_factor,
        hero_position=str(hero_px_box) if hero_px_box else "centered",
        background_mode=p.background_mode,
        headline=headline,
        headline_bbox=text_bbox,
        typography_settings={
            "font": p.headline_font_name,
            "size": p.headline_font_size,
            "stroke": p.stroke_width,
            "shadow": p.shadow_offset,
        },
        contrast_settings={
            "contrast": p.contrast_factor,
            "brightness": p.brightness_factor,
        },
        saturation_settings={
            "saturation": p.saturation_factor,
            "sharpness": p.sharpness_factor,
        },
        preserved_tier1_assets=comp_meta.preserved_tier1_assets,
        cutout_used=cutout_used,
        output_path=str(thumb_path),
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    meta_path.write_text(metadata.model_dump_json(indent=2), encoding="utf-8")
    logger.info(
        "Native Thumbnail Composited for {vid}: Mode={mode}, Headline='{head}', Output={out}",
        vid=clean_vid,
        mode=p.background_mode,
        head=headline,
        out=thumb_path,
    )

    return thumb_path, metadata
