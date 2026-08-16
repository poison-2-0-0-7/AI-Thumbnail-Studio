"""
canvas_contract.py
==================

Phase 7.1 — YouTube Thumbnail Canvas Contract & Normalization Engine.

Enforces a HARD production output contract:
- WIDTH: 1280
- HEIGHT: 720
- ASPECT RATIO: 16:9
- ORIENTATION: LANDSCAPE

No exceptions.

Guarantees:
- Validates candidate images post-generation against 16:9 landscape aspect ratio.
- Deterministic final normalization: safe crop to 16:9 and resize to 1280x720.
- Rejects candidate if safe 16:9 crop would remove/clip a Tier-1 immutable asset.
- Zero distortion, zero black bars, zero stretching/squeezing.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple, Union
from PIL import Image
from loguru import logger

from modules.config import (
    ASPECT_RATIO_TOLERANCE,
    TARGET_ASPECT_RATIO,
    TARGET_CANVAS_HEIGHT,
    TARGET_CANVAS_WIDTH,
)
from modules.models import AssetManifest, ExtractedAsset, RedesignBlueprint


CANVAS_CONTRACT_PROMPT_SECTION = """FINAL OUTPUT CANVAS:
- 16:9 LANDSCAPE
- exactly 1280x720
- designed specifically as a YouTube thumbnail
- NOT portrait
- NOT square
- NOT 4:3
- NOT a poster
- NOT a vertical social-media composition

The generated composition must be designed on a wide landscape canvas."""


def calculate_aspect_ratio(width: int, height: int) -> float:
    """Calculate numerical aspect ratio (width / height) rounded to 4 decimals."""
    if height <= 0:
        return 0.0
    return round(width / height, 4)


def is_16_9_landscape(
    width: int,
    height: int,
    tolerance: float = ASPECT_RATIO_TOLERANCE,
) -> bool:
    """
    Check if dimensions strictly satisfy 16:9 landscape contract within tolerance.
    Must be landscape orientation (width > height).
    """
    if width <= 0 or height <= 0:
        return False
    if width <= height:  # Must be landscape (width > height)
        return False
    ratio = width / height
    return abs(ratio - TARGET_ASPECT_RATIO) <= tolerance


def validate_canvas_contract(
    image_path_or_img: Union[Path, str, Image.Image],
    tolerance: float = ASPECT_RATIO_TOLERANCE,
) -> Tuple[bool, float, Tuple[int, int], str]:
    """
    Inspect actual dimensions and calculate aspect ratio.
    Validate against 16:9 landscape contract.

    Returns:
        (is_valid, aspect_ratio, (width, height), message)
    """
    if isinstance(image_path_or_img, Image.Image):
        width, height = image_path_or_img.size
    else:
        p = Path(image_path_or_img)
        if not p.exists():
            return False, 0.0, (0, 0), f"File does not exist: {p}"
        try:
            with Image.open(p) as img:
                width, height = img.size
        except Exception as exc:
            return False, 0.0, (0, 0), f"Failed to open image {p}: {exc}"

    ratio = calculate_aspect_ratio(width, height)

    if width <= height:
        return (
            False,
            ratio,
            (width, height),
            f"Invalid orientation ({width}x{height}, ratio {ratio:.4f}); expected 16:9 landscape",
        )

    if not is_16_9_landscape(width, height, tolerance=tolerance):
        return (
            False,
            ratio,
            (width, height),
            f"Invalid aspect ratio {ratio:.4f} for {width}x{height}; expected 16:9 landscape (~1.78)",
        )

    return (
        True,
        ratio,
        (width, height),
        f"Valid 16:9 landscape canvas ({width}x{height})",
    )


def extract_tier1_bounding_boxes(
    manifest: Optional[AssetManifest] = None,
    img_width: int = 1280,
    img_height: int = 720,
) -> List[List[float]]:
    """
    Extract pixel bounding boxes [x1, y1, x2, y2] for all Tier-1 immutable assets in manifest,
    scaled to current img_width x img_height coordinates.
    """
    if manifest is None or not manifest.assets:
        return []

    src_w, src_h = manifest.source_resolution or (img_width, img_height)

    tier1_boxes: List[List[float]] = []
    for asset in manifest.assets:
        if asset.tier == 1 and asset.bbox and len(asset.bbox) == 4:
            bx1, by1, bx2, by2 = asset.bbox
            if max(bx1, by1, bx2, by2) <= 1.0 and src_w > 1 and src_h > 1:
                # Normalized bbox [0..1]
                px1 = bx1 * img_width
                py1 = by1 * img_height
                px2 = bx2 * img_width
                py2 = by2 * img_height
            else:
                # Bbox in source pixels (src_w, src_h)
                scale_x = img_width / src_w if src_w > 0 else 1.0
                scale_y = img_height / src_h if src_h > 0 else 1.0
                px1 = bx1 * scale_x
                py1 = by1 * scale_y
                px2 = bx2 * scale_x
                py2 = by2 * scale_y

            tier1_boxes.append([px1, py1, px2, py2])

    return tier1_boxes


def is_safe_16_9_crop(
    img_width: int,
    img_height: int,
    crop_box: Tuple[float, float, float, float],
    tier1_boxes: List[List[float]],
    margin_pct: float = 0.01,
) -> bool:
    """
    Check whether crop_box [cx1, cy1, cx2, cy2] preserves all Tier-1 bounding boxes.
    """
    if not tier1_boxes:
        return True

    cx1, cy1, cx2, cy2 = crop_box
    tol_x = margin_pct * img_width
    tol_y = margin_pct * img_height

    for ax1, ay1, ax2, ay2 in tier1_boxes:
        if (ax1 < cx1 - tol_x) or (ay1 < cy1 - tol_y) or (ax2 > cx2 + tol_x) or (ay2 > cy2 + tol_y):
            return False

    return True


def find_safe_16_9_crop_box(
    img_width: int,
    img_height: int,
    tier1_boxes: List[List[float]],
) -> Optional[Tuple[float, float, float, float]]:
    """
    Find a 16:9 landscape crop box inside img_width x img_height that encloses all Tier-1 assets.
    Returns None if no safe 16:9 crop box exists.
    """
    target_ratio = TARGET_ASPECT_RATIO
    current_ratio = img_width / img_height if img_height > 0 else 0.0

    if current_ratio > target_ratio:
        # Ultra wide: height stays img_height, crop width = img_height * 16 / 9
        crop_h = float(img_height)
        crop_w = crop_h * target_ratio
    else:
        # Too tall / square / 4:3 / portrait: width stays img_width, crop height = img_width * 9 / 16
        crop_w = float(img_width)
        crop_h = crop_w / target_ratio

    if crop_w > img_width or crop_h > img_height:
        return None

    # Check center crop first
    center_cx1 = (img_width - crop_w) / 2.0
    center_cy1 = (img_height - crop_h) / 2.0
    center_cx2 = center_cx1 + crop_w
    center_cy2 = center_cy1 + crop_h
    center_crop = (center_cx1, center_cy1, center_cx2, center_cy2)

    if not tier1_boxes:
        return center_crop

    if is_safe_16_9_crop(img_width, img_height, center_crop, tier1_boxes):
        return center_crop

    # Calculate bounding box union of Tier-1 assets
    u_ax1 = min(b[0] for b in tier1_boxes)
    u_ay1 = min(b[1] for b in tier1_boxes)
    u_ax2 = max(b[2] for b in tier1_boxes)
    u_ay2 = max(b[3] for b in tier1_boxes)

    # Check if Tier-1 union exceeds crop dimensions
    if (u_ax2 - u_ax1) > crop_w or (u_ay2 - u_ay1) > crop_h:
        return None  # Cannot fit all Tier-1 assets in a 16:9 crop box

    # Try shifting crop box to enclose Tier-1 union
    min_cx1 = max(0.0, u_ax2 - crop_w)
    max_cx1 = min(u_ax1, img_width - crop_w)

    min_cy1 = max(0.0, u_ay2 - crop_h)
    max_cy1 = min(u_ay1, img_height - crop_h)

    if min_cx1 <= max_cx1 and min_cy1 <= max_cy1:
        opt_cx1 = (min_cx1 + max_cx1) / 2.0
        opt_cy1 = (min_cy1 + max_cy1) / 2.0
        opt_crop = (opt_cx1, opt_cy1, opt_cx1 + crop_w, opt_cy1 + crop_h)
        if is_safe_16_9_crop(img_width, img_height, opt_crop, tier1_boxes):
            return opt_crop

    return None


def normalize_candidate_canvas(
    image_path: Union[Path, str],
    output_path: Optional[Union[Path, str]] = None,
    manifest: Optional[AssetManifest] = None,
    explicit_tier1_boxes: Optional[List[List[float]]] = None,
    tolerance: float = ASPECT_RATIO_TOLERANCE,
) -> Tuple[bool, Optional[Path], str]:
    """
    Perform deterministic 16:9 landscape normalization stage.

    If the generated image is safely crop-able to 16:9 while preserving Tier-1 assets:
    - crop to 16:9
    - resize to 1280x720
    - validate again

    If safe normalization would remove a Tier-1 asset:
    - REJECT THE CANDIDATE.
    - Do NOT stretch. Do NOT distort. Do NOT add black bars. Do NOT squeeze.

    Returns:
        (is_success, normalized_image_path, summary_message)
    """
    in_p = Path(image_path)
    if not in_p.exists():
        return False, None, f"Candidate image file does not exist: {in_p}"

    out_p = Path(output_path) if output_path else in_p

    try:
        img = Image.open(in_p)
    except Exception as exc:
        return False, None, f"Failed to open image {in_p}: {exc}"

    img_w, img_h = img.size

    # Check if already 1280x720 16:9
    if img_w == TARGET_CANVAS_WIDTH and img_h == TARGET_CANVAS_HEIGHT:
        if output_path and Path(output_path) != in_p:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            img.save(out_p)
        return True, out_p, "Canvas is already 1280x720 16:9 landscape"

    # Check if already 16:9 landscape (e.g. 1920x1080)
    if is_16_9_landscape(img_w, img_h, tolerance=tolerance):
        out_p.parent.mkdir(parents=True, exist_ok=True)
        resized_img = img.resize((TARGET_CANVAS_WIDTH, TARGET_CANVAS_HEIGHT), Image.Resampling.LANCZOS)
        resized_img.save(out_p)
        logger.info(
            "Resized 16:9 canvas from {w}x{h} to 1280x720 -> {path}",
            w=img_w,
            h=img_h,
            path=out_p,
        )
        return True, out_p, f"Resized 16:9 canvas from {img_w}x{img_h} to 1280x720"

    # Image is non-16:9 (e.g. 640x480, 2368x1792, portrait, square, etc.)
    tier1_boxes = extract_tier1_bounding_boxes(manifest, img_width=img_w, img_height=img_h)
    if explicit_tier1_boxes:
        tier1_boxes.extend(explicit_tier1_boxes)

    crop_box = find_safe_16_9_crop_box(img_w, img_h, tier1_boxes)

    if crop_box is None:
        logger.warning(
            "Rejected candidate {path} ({w}x{h}, ratio {r:.2f}): Safe 16:9 crop would remove Tier-1 assets",
            path=in_p,
            w=img_w,
            h=img_h,
            r=calculate_aspect_ratio(img_w, img_h),
        )
        return (
            False,
            None,
            f"REJECTED: Non-16:9 canvas ({img_w}x{img_h}) cannot be safely cropped to 16:9 without removing Tier-1 assets",
        )

    # Perform safe 16:9 crop
    cx1, cy1, cx2, cy2 = [int(round(c)) for c in crop_box]
    cropped_img = img.crop((cx1, cy1, cx2, cy2))

    # Resize cropped 16:9 image to exact 1280x720
    normalized_img = cropped_img.resize((TARGET_CANVAS_WIDTH, TARGET_CANVAS_HEIGHT), Image.Resampling.LANCZOS)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    normalized_img.save(out_p)

    # Re-validate
    valid, _, (final_w, final_h), val_msg = validate_canvas_contract(out_p, tolerance=tolerance)
    if not valid or final_w != TARGET_CANVAS_WIDTH or final_h != TARGET_CANVAS_HEIGHT:
        return False, None, f"Re-validation failed after normalization: {val_msg}"

    logger.info(
        "Successfully normalized non-16:9 image ({w}x{h}) -> 16:9 crop [{cx1},{cy1},{cx2},{cy2}] -> 1280x720 at {path}",
        w=img_w,
        h=img_h,
        cx1=cx1,
        cy1=cy1,
        cx2=cx2,
        cy2=cy2,
        path=out_p,
    )
    return True, out_p, f"Successfully cropped ({img_w}x{img_h}) to 16:9 and normalized to 1280x720"
