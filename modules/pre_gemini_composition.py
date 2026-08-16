"""
pre_gemini_composition.py
=========================

Phase 12.0 — Deterministic Pre-Gemini Composition Engine.

Core Principles:
1. Composition Control is decoupled from Gemini Web.
   Our pipeline deterministically controls:
   - Crop framing
   - Hero scale & prominence (target: 55–70%)
   - Subject placement & visual hierarchy
   - Negative space allocation for typography
   - Strict 16:9 1280x720 canvas contract
2. Gemini Web controls:
   - Photorealistic refinement
   - Natural color grading & lighting enhancement
   - Depth separation
   - Typography rendering
   - Controlled visual polish
3. Gemini receives the PRE-COMPOSED 16:9 image as its base canvas with explicit
   affirmative instructions to enhance the existing framing without zooming out,
   restoring cropped background, or undoing the composition.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger
from PIL import Image

from modules.config import (
    DEFAULT_COMPOSITION_DIR,
    HERO_DOMINANCE_MAX,
    HERO_DOMINANCE_MIN,
    PRE_GEMINI_COMPOSITION_ENABLED,
)
from modules.models import (
    AssetManifest,
    CompositionMetadata,
    ExtractedAsset,
    NormalizedBBox,
    RedesignBlueprint,
)


def resolve_hero_bounding_box(
    blueprint: Optional[RedesignBlueprint],
    manifest: Optional[AssetManifest],
    img_size: Tuple[int, int],
) -> Tuple[Optional[NormalizedBBox], str]:
    """
    Resolve a reliable normalized hero bounding box from blueprint or asset manifest (Phase 12.2).

    Separates primary HERO visual assets from general Tier-1 story assets:
    - Primary: blueprint.composition.hero_bbox (if valid and reasonable size).
    - Secondary: manifest primary hero assets (type in ('person', 'face', 'vehicle', 'interaction') or asset.is_hero is True, EXCLUDING distributed scene objects like cones, walls, pavement).
    - Fallback: returns (None, 'unreliable_bbox') which triggers safe COMPOSITION_REVIEW.
    """
    img_w, img_h = img_size

    # 1. Blueprint spatial hero_bbox (Primary)
    if blueprint and blueprint.composition and blueprint.composition.hero_bbox:
        hb = blueprint.composition.hero_bbox
        if 0.0 < hb.width <= 1.0 and 0.0 < hb.height <= 1.0:
            if hb.x + hb.width <= 1.001 and hb.y + hb.height <= 1.001:
                area = hb.width * hb.height
                if 0.005 <= area <= 0.95:
                    return hb, "blueprint"

    # 2. AssetManifest Primary Hero assets (Secondary)
    if manifest and manifest.assets:
        explicit_hero_ids = set(blueprint.composition.hero_asset_ids) if (blueprint and blueprint.composition) else set()

        hero_boxes: List[List[float]] = []
        for asset in manifest.assets:
            if not (asset.bbox and len(asset.bbox) == 4):
                continue
            bx1, by1, bx2, by2 = asset.bbox
            if bx2 <= bx1 or by2 <= by1:
                continue

            is_candidate_hero = False
            if explicit_hero_ids and asset.asset_id in explicit_hero_ids:
                is_candidate_hero = True
            elif asset.is_hero:
                is_candidate_hero = True
            elif asset.type in ("person", "face", "vehicle", "interaction"):
                desc_lower = (asset.description or "").lower()
                if not any(k in desc_lower for k in ("cone", "marker", "wall", "pavement", "crowd", "spectator", "tree", "obstacle")):
                    is_candidate_hero = True

            if is_candidate_hero:
                hero_boxes.append([float(bx1), float(by1), float(bx2), float(by2)])

        if hero_boxes:
            min_x = min(b[0] for b in hero_boxes)
            min_y = min(b[1] for b in hero_boxes)
            max_x = max(b[2] for b in hero_boxes)
            max_y = max(b[3] for b in hero_boxes)

            norm_x = max(0.0, min(1.0, min_x / img_w))
            norm_y = max(0.0, min(1.0, min_y / img_h))
            norm_w = max(0.01, min(1.0 - norm_x, (max_x - min_x) / img_w))
            norm_h = max(0.01, min(1.0 - norm_y, (max_y - min_y) / img_h))

            area = norm_w * norm_h
            if 0.005 <= area <= 0.90:
                try:
                    nbox = NormalizedBBox(
                        x=round(norm_x, 4),
                        y=round(norm_y, 4),
                        width=round(norm_w, 4),
                        height=round(norm_h, 4),
                    )
                    return nbox, "manifest_hero"
                except Exception:
                    pass

    return None, "unreliable_bbox"


def calculate_smart_16_9_crop(
    source_width: int,
    source_height: int,
    hero_bbox: Optional[NormalizedBBox],
    negative_space_pref: Optional[str] = None,
    target_dominance_range: Tuple[float, float] = (HERO_DOMINANCE_MIN, HERO_DOMINANCE_MAX),
    tier1_pixel_boxes: Optional[List[Tuple[int, int, int, int]]] = None,
) -> Tuple[Tuple[int, int, int, int], float, str]:
    """
    Deterministic smart 16:9 crop algorithm (Phase 12).

    Calculates an exact 16:9 crop rectangle (x1, y1, x2, y2) in source pixels that:
    1. Guarantees 16:9 landscape aspect ratio (width / height == 16/9).
    2. Keeps 100% of the hero bounding box and all Tier-1 assets strictly inside the crop.
    3. Maximizes hero visual prominence toward target dominance range (55–70%).
    4. Eliminates irrelevant Tier-3 dead space and clutter.
    5. Allocates negative space for typography when specified.
    6. Never clips through faces, people, vehicles, or contact points.

    Returns:
        (crop_rectangle, hero_area_ratio, status)
    """
    target_min_dom, target_max_dom = target_dominance_range
    target_mid_dom = (target_min_dom + target_max_dom) / 2.0  # ~0.625

    # Case A: No reliable hero bounding box -> Return centered maximum 16:9 crop with COMPOSITION_REVIEW status
    if hero_bbox is None:
        if source_width / source_height >= 16.0 / 9.0:
            crop_h = source_height
            crop_w = int(round(crop_h * 16.0 / 9.0))
            crop_x1 = (source_width - crop_w) // 2
            crop_y1 = 0
        else:
            crop_w = source_width
            crop_h = int(round(crop_w * 9.0 / 16.0))
            crop_x1 = 0
            crop_y1 = (source_height - crop_h) // 2

        crop_rect = (crop_x1, crop_y1, crop_x1 + crop_w, crop_y1 + crop_h)
        return crop_rect, 0.35, "COMPOSITION_REVIEW"

    # Convert hero normalized bbox to pixel coordinates
    hx1, hy1, hx2, hy2 = hero_bbox.to_pixel_coords(source_width, source_height)

    # Union all mandatory Tier-1 pixel boxes to form the inviolable preservation envelope
    mandatory_boxes = [(hx1, hy1, hx2, hy2)]
    if tier1_pixel_boxes:
        for tb in tier1_pixel_boxes:
            if tb[2] > tb[0] and tb[3] > tb[1]:
                mandatory_boxes.append(tb)

    env_x1 = min(b[0] for b in mandatory_boxes)
    env_y1 = min(b[1] for b in mandatory_boxes)
    env_x2 = max(b[2] for b in mandatory_boxes)
    env_y2 = max(b[3] for b in mandatory_boxes)
    env_w = max(1, env_x2 - env_x1)
    env_h = max(1, env_y2 - env_y1)

    # 1. Determine optimal 16:9 crop dimensions based on target hero dominance
    # To achieve ~62.5% height dominance:
    ideal_h = env_h / target_mid_dom
    ideal_w = ideal_h * (16.0 / 9.0)

    # Ensure ideal crop width is large enough to contain envelope width with safety margin
    if ideal_w < env_w * 1.15:
        ideal_w = env_w * 1.25
        ideal_h = ideal_w * (9.0 / 16.0)

    # 2. Maximum allowable 16:9 dimensions within source image
    if source_width / source_height >= 16.0 / 9.0:
        max_allowable_h = source_height
        max_allowable_w = int(round(max_allowable_h * 16.0 / 9.0))
    else:
        max_allowable_w = source_width
        max_allowable_h = int(round(max_allowable_w * 9.0 / 16.0))

    # Clamp ideal dimensions to source limits while maintaining exact 16:9
    crop_w = min(int(round(ideal_w)), max_allowable_w)
    crop_h = int(round(crop_w * 9.0 / 16.0))

    # If clamped crop is smaller than envelope, expand to fit envelope up to max allowable
    if crop_w < env_w:
        crop_w = min(env_w, max_allowable_w)
        crop_h = int(round(crop_w * 9.0 / 16.0))
    if crop_h < env_h:
        crop_h = min(env_h, max_allowable_h)
        crop_w = int(round(crop_h * 16.0 / 9.0))
        if crop_w > max_allowable_w:
            crop_w = max_allowable_w
            crop_h = int(round(crop_w * 9.0 / 16.0))

    # 3. Deterministic Spatial Placement with Negative Space Awareness
    env_center_x = (env_x1 + env_x2) / 2.0
    env_center_y = (env_y1 + env_y2) / 2.0

    # Start centered on envelope
    crop_x1 = int(round(env_center_x - (crop_w / 2.0)))
    crop_y1 = int(round(env_center_y - (crop_h / 2.0)))

    # Apply negative space bias if specified in blueprint
    neg_lower = (negative_space_pref or "").lower()
    if "left" in neg_lower:
        # Negative space on left -> place hero on right side of crop -> crop window moves left (lower crop_x1)
        target_shift = int(crop_w * 0.15)
        crop_x1 = max(crop_x1 - target_shift, env_x2 + 10 - crop_w)
    elif "right" in neg_lower:
        # Negative space on right -> place hero on left side of crop -> crop window moves right (higher crop_x1)
        target_shift = int(crop_w * 0.15)
        crop_x1 = min(crop_x1 + target_shift, env_x1 - 10)

    if "upper" in neg_lower or "top" in neg_lower:
        # Negative space on top -> place hero in lower half of crop -> crop window moves up (lower crop_y1)
        target_shift_y = int(crop_h * 0.10)
        crop_y1 = max(crop_y1 - target_shift_y, env_y2 + 10 - crop_h)

    # 4. Strict Boundary Clamping and 100% Inviolable Tier-1 Containment
    # Ensure crop remains strictly within source image [0, 0, source_width, source_height]
    crop_x1 = max(0, min(crop_x1, source_width - crop_w))
    crop_y1 = max(0, min(crop_y1, source_height - crop_h))

    # Guarantee Tier-1 envelope is 100% contained (shift crop if clamping pushed it out)
    if crop_x1 > env_x1:
        crop_x1 = max(0, env_x1)
    if crop_x1 + crop_w < env_x2:
        crop_x1 = max(0, min(source_width - crop_w, env_x2 - crop_w))

    if crop_y1 > env_y1:
        crop_y1 = max(0, env_y1)
    if crop_y1 + crop_h < env_y2:
        crop_y1 = max(0, min(source_height - crop_h, env_y2 - crop_h))

    crop_x2 = crop_x1 + crop_w
    crop_y2 = crop_y1 + crop_h

    # 5. Calculate Hero Area & Dominance Ratio
    crop_area = max(1, crop_w * crop_h)
    hero_area = (hx2 - hx1) * (hy2 - hy1)
    hero_area_ratio = round(hero_area / crop_area, 4)

    # Status assessment
    status = "SUCCESS" if (crop_x1 <= env_x1 and crop_y1 <= env_y1 and crop_x2 >= env_x2 and crop_y2 >= env_y2) else "COMPOSITION_REVIEW"

    return (crop_x1, crop_y1, crop_x2, crop_y2), hero_area_ratio, status


def generate_pre_gemini_composition(
    video_id: str,
    source_image_path: Union[Path, str],
    blueprint: Optional[RedesignBlueprint] = None,
    manifest: Optional[AssetManifest] = None,
    output_dir: Optional[Path] = None,
    target_dominance_range: Tuple[float, float] = (HERO_DOMINANCE_MIN, HERO_DOMINANCE_MAX),
) -> Tuple[Path, CompositionMetadata]:
    """
    Generate and persist the deterministic 16:9 pre-Gemini composition for a video (Phase 12).

    Saves:
    - ``data/compositions/{video_id}/source_composition.png`` (Exactly 1280x720 16:9)
    - ``data/compositions/{video_id}/composition_metadata.json``

    Returns:
        (composed_image_path, composition_metadata)
    """
    clean_vid = video_id.strip()
    src_path = Path(source_image_path)
    if not src_path.exists():
        raise FileNotFoundError(f"Source thumbnail not found: {src_path}")

    out_base = output_dir or (DEFAULT_COMPOSITION_DIR / clean_vid)
    out_base.mkdir(parents=True, exist_ok=True)
    comp_img_path = out_base / "source_composition.png"
    meta_path = out_base / "composition_metadata.json"

    with Image.open(src_path) as img:
        src_w, src_h = img.size

        # Resolve hero bbox
        hero_bbox, res_source = resolve_hero_bounding_box(blueprint, manifest, (src_w, src_h))

        # Extract Tier-1 Primary Hero containment pixel boxes (persons, faces, vehicles)
        # to ensure crop never clips through people or vehicles, excluding distributed markers like cones
        t1_pixel_boxes: List[Tuple[int, int, int, int]] = []
        if manifest and manifest.assets:
            for a in manifest.assets:
                if a.tier == 1 and a.bbox and len(a.bbox) == 4:
                    if a.is_hero or a.type in ("person", "face", "vehicle", "interaction"):
                        desc_lower = (a.description or "").lower()
                        if not any(k in desc_lower for k in ("cone", "marker", "wall", "pavement", "crowd", "spectator", "tree", "obstacle")):
                            t1_pixel_boxes.append((int(a.bbox[0]), int(a.bbox[1]), int(a.bbox[2]), int(a.bbox[3])))

        # Preferred negative space from blueprint
        neg_space = None
        if blueprint and blueprint.composition:
            neg_space = blueprint.composition.negative_space or blueprint.composition.safe_text_area

        # Calculate deterministic crop
        crop_rect, hero_ratio, status = calculate_smart_16_9_crop(
            source_width=src_w,
            source_height=src_h,
            hero_bbox=hero_bbox,
            negative_space_pref=neg_space,
            target_dominance_range=target_dominance_range,
            tier1_pixel_boxes=t1_pixel_boxes,
        )

        cx1, cy1, cx2, cy2 = crop_rect
        cropped_img = img.crop((cx1, cy1, cx2, cy2))

        # Normalize directly to canonical 1280x720 YouTube thumbnail canvas using high-fidelity resampling
        final_16_9 = cropped_img.resize((1280, 720), Image.Resampling.LANCZOS)
        final_16_9.save(comp_img_path, format="PNG")

    # Construct composition metadata record
    t1_names = []
    if blueprint and blueprint.source and blueprint.source.tier1_immutable_assets:
        t1_names = list(blueprint.source.tier1_immutable_assets)
    elif manifest and manifest.assets:
        t1_names = [a.description for a in manifest.assets if a.tier == 1]

    t3_names = []
    if blueprint and blueprint.source and blueprint.source.tier3_deemphasized_or_cropped:
        t3_names = list(blueprint.source.tier3_deemphasized_or_cropped)

    metadata = CompositionMetadata(
        schema_version="1.0",
        video_id=clean_vid,
        source_dimensions=(src_w, src_h),
        crop_rectangle=crop_rect,
        output_dimensions=(1280, 720),
        hero_bbox=hero_bbox,
        hero_area_ratio=hero_ratio,
        target_hero_dominance_range=target_dominance_range,
        preserved_tier1_assets=t1_names,
        removed_tier3_regions=t3_names,
        negative_space_region=neg_space,
        composition_status=status,
        composition_path=str(comp_img_path),
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    meta_path.write_text(metadata.model_dump_json(indent=2), encoding="utf-8")
    logger.info(
        "Pre-Gemini Composition generated for {vid}: Crop={crop} -> 1280x720, HeroRatio={hr:.2f}, Status={stat} ({src})",
        vid=clean_vid,
        crop=crop_rect,
        hr=hero_ratio,
        stat=status,
        src=res_source,
    )
    return comp_img_path, metadata
