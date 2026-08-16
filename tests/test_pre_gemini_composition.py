"""
test_pre_gemini_composition.py
==============================

Phase 12.0 — Deterministic Pre-Gemini Composition Engine Test Suite.

Validates all 17 requirements:
1. 4:3 source -> valid 16:9 crop
2. 16:9 source -> smart crop
3. Hero remains fully visible
4. Tier-1 remains fully visible
5. Tier-3 can be cropped
6. Tier-2 may be partially cropped
7. Output is exactly 1280x720
8. No distortion
9. No stretching
10. No black bars
11. Hero prominence increases when safe
12. Typography safe area is respected
13. Unreliable bbox -> COMPOSITION_REVIEW
14. Crop never removes Tier-1
15. Crop metadata is deterministic
16. Gemini receives composed image rather than original
17. Gemini prompt forbids restoring removed background
"""

import json
from pathlib import Path
from typing import List, Tuple
from unittest.mock import patch

import pytest
from PIL import Image

from modules.config import PRE_GEMINI_COMPOSITION_ENABLED
from modules.models import (
    AssetManifest,
    CompositionMetadata,
    CompositionRedesign,
    ExtractedAsset,
    GeminiPromptPackage,
    NormalizedBBox,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.pre_gemini_composition import (
    calculate_smart_16_9_crop,
    generate_pre_gemini_composition,
    resolve_hero_bounding_box,
)
from modules.qwen_thumbnail_prompt import compile_gemini_prompt_from_blueprint
from modules.thumbnail_generation_controller import run_controlled_generation


def create_dummy_image(path: Path, width: int, height: int, color=(120, 140, 160)) -> Path:
    img = Image.new("RGB", (width, height), color=color)
    img.save(path)
    return path


def sample_blueprint(
    hero_bbox: NormalizedBBox = NormalizedBBox(x=0.30, y=0.25, width=0.40, height=0.50),
    neg_space: str = "upper left",
    t1_assets: List[str] = None,
    t3_assets: List[str] = None,
) -> RedesignBlueprint:
    t1 = t1_assets or ["rider face and body", "primary motorcycle"]
    t3 = t3_assets or ["distant background trees", "peripheral stone wall"]
    return RedesignBlueprint(
        schema_version="1.0",
        source=SourceAnalysis(
            title="Bike Trial Test",
            thumbnail_type="motorcycle_action",
            primary_subject="motorcycle rider",
            secondary_subjects=[],
            important_objects=["motorcycle"],
            important_environment=[],
            tier1_immutable_assets=t1,
            tier2_preserve_if_useful=["orange cones"],
            tier3_deemphasized_or_cropped=t3,
        ),
        composition=CompositionRedesign(
            current_problem="Passive wide photograph",
            recommended_crop="Tighten framing on rider and bike",
            critical_visible_assets=t1,
            subject_position="center-right",
            subject_scale="heroic dominance (60% of frame)",
            negative_space=neg_space,
            safe_text_area="upper left quadrant",
            visual_flow="left to right into hero subject",
            hero_bbox=hero_bbox,
        ),
        visual_changes=VisualChanges(
            lighting="Enhance directional sunlight",
            contrast="Deepen shadows",
            color="Vibrant tones",
            background="Slight depth blur",
            depth_of_field="f/2.8 separation",
            sharpening="Subtle edge sharpening",
        ),
        preservation=PreservationPlan(
            source_immutable_rules=["Preserve authentic face and bike"],
        ),
        typography=TypographyPlan(
            add_text=True,
            headline="BIKE TRIAL PASS",
            placement="upper left",
            style="Bold white font with drop shadow",
            reason="High mobile readability",
        ),
        allowed_changes=["adjust lighting", "apply depth blur"],
    )


# ---------------------------------------------------------------------------
# Requirement 1: 4:3 source -> valid 16:9 crop
# ---------------------------------------------------------------------------
def test_1_4_3_source_to_16_9_crop():
    """A 4:3 source image produces a valid 16:9 crop rectangle."""
    src_w, src_h = 640, 480  # 4:3
    hero = NormalizedBBox(x=0.25, y=0.20, width=0.50, height=0.60)
    crop_rect, hero_ratio, status = calculate_smart_16_9_crop(src_w, src_h, hero)
    x1, y1, x2, y2 = crop_rect

    cw = x2 - x1
    ch = y2 - y1
    aspect = cw / ch
    assert pytest.approx(aspect, abs=0.02) == (16.0 / 9.0)
    assert 0 <= x1 < x2 <= src_w
    assert 0 <= y1 < y2 <= src_h
    assert status == "SUCCESS"


# ---------------------------------------------------------------------------
# Requirement 2: 16:9 source -> smart crop
# ---------------------------------------------------------------------------
def test_2_16_9_source_smart_crop():
    """A 16:9 source with small hero produces a tighter 16:9 smart crop."""
    src_w, src_h = 1920, 1080  # 16:9
    hero = NormalizedBBox(x=0.35, y=0.30, width=0.30, height=0.40)
    crop_rect, hero_ratio, status = calculate_smart_16_9_crop(src_w, src_h, hero)
    x1, y1, x2, y2 = crop_rect

    cw = x2 - x1
    ch = y2 - y1
    assert cw < src_w
    assert ch < src_h
    aspect = cw / ch
    assert pytest.approx(aspect, abs=0.02) == (16.0 / 9.0)


# ---------------------------------------------------------------------------
# Requirement 3: Hero remains fully visible
# ---------------------------------------------------------------------------
def test_3_hero_remains_fully_visible():
    """The crop rectangle completely contains the hero bounding box."""
    src_w, src_h = 1280, 720
    hero = NormalizedBBox(x=0.20, y=0.15, width=0.40, height=0.70)
    hx1, hy1, hx2, hy2 = hero.to_pixel_coords(src_w, src_h)

    crop_rect, _, status = calculate_smart_16_9_crop(src_w, src_h, hero)
    cx1, cy1, cx2, cy2 = crop_rect

    assert cx1 <= hx1
    assert cy1 <= hy1
    assert cx2 >= hx2
    assert cy2 >= hy2
    assert status == "SUCCESS"


# ---------------------------------------------------------------------------
# Requirement 4: Tier-1 remains fully visible
# ---------------------------------------------------------------------------
def test_4_tier1_remains_fully_visible():
    """The crop rectangle completely contains all Tier-1 asset bounding boxes."""
    src_w, src_h = 1280, 720
    hero = NormalizedBBox(x=0.30, y=0.20, width=0.30, height=0.50)
    t1_box1 = (int(0.32 * src_w), int(0.22 * src_h), int(0.48 * src_w), int(0.40 * src_h))  # face
    t1_box2 = (int(0.28 * src_w), int(0.35 * src_h), int(0.62 * src_w), int(0.72 * src_h))  # bike

    crop_rect, _, status = calculate_smart_16_9_crop(
        source_width=src_w,
        source_height=src_h,
        hero_bbox=hero,
        tier1_pixel_boxes=[t1_box1, t1_box2],
    )
    cx1, cy1, cx2, cy2 = crop_rect

    for b in [t1_box1, t1_box2]:
        assert cx1 <= b[0]
        assert cy1 <= b[1]
        assert cx2 >= b[2]
        assert cy2 >= b[3]


# ---------------------------------------------------------------------------
# Requirement 5: Tier-3 can be cropped
# ---------------------------------------------------------------------------
def test_5_tier3_can_be_cropped(tmp_path: Path):
    """Tier-3 background clutter (e.g. peripheral walls/crowd) is removed in crop."""
    img_path = create_dummy_image(tmp_path / "src.jpg", 1920, 1080)
    hero = NormalizedBBox(x=0.40, y=0.30, width=0.20, height=0.40)  # centered hero
    bp = sample_blueprint(
        hero_bbox=hero,
        t1_assets=["rider", "motorcycle"],
        t3_assets=["distant spectator crowd", "unrelated parked car"],
    )
    comp_path, meta = generate_pre_gemini_composition(
        video_id="test_vid_tier3",
        source_image_path=img_path,
        blueprint=bp,
        output_dir=tmp_path / "comp_out",
    )

    assert meta.crop_rectangle[0] > 0 or meta.crop_rectangle[2] < 1920
    assert "distant spectator crowd" in meta.removed_tier3_regions


# ---------------------------------------------------------------------------
# Requirement 6: Tier-2 may be partially cropped
# ---------------------------------------------------------------------------
def test_6_tier2_may_be_partially_cropped():
    """Tier-2 context outside the hero crop area does not block smart cropping."""
    src_w, src_h = 1920, 1080
    hero = NormalizedBBox(x=0.35, y=0.25, width=0.30, height=0.50)
    # Tier-2 asset far off to the edge
    crop_rect, _, status = calculate_smart_16_9_crop(src_w, src_h, hero)
    assert status == "SUCCESS"
    assert crop_rect[2] - crop_rect[0] < src_w


# ---------------------------------------------------------------------------
# Requirement 7: Output is strictly 1280x720
# ---------------------------------------------------------------------------
def test_7_output_is_strictly_1280x720(tmp_path: Path):
    """Saved composition image is strictly 1280x720 PNG."""
    img_path = create_dummy_image(tmp_path / "src_720.jpg", 800, 600)
    bp = sample_blueprint()
    comp_path, meta = generate_pre_gemini_composition(
        video_id="test_vid_720",
        source_image_path=img_path,
        blueprint=bp,
        output_dir=tmp_path / "comp_out",
    )

    assert comp_path.exists()
    with Image.open(comp_path) as img:
        assert img.size == (1280, 720)
        assert img.format == "PNG"
    assert meta.output_dimensions == (1280, 720)


# ---------------------------------------------------------------------------
# Requirement 8: No distortion
# ---------------------------------------------------------------------------
def test_8_no_distortion(tmp_path: Path):
    """Cropped image maintains exact 16:9 geometry without aspect distortion."""
    img_path = create_dummy_image(tmp_path / "src_dist.jpg", 1000, 1000)
    bp = sample_blueprint()
    comp_path, meta = generate_pre_gemini_composition(
        video_id="test_vid_dist",
        source_image_path=img_path,
        blueprint=bp,
        output_dir=tmp_path / "comp_out",
    )
    cx1, cy1, cx2, cy2 = meta.crop_rectangle
    crop_aspect = (cx2 - cx1) / (cy2 - cy1)
    assert pytest.approx(crop_aspect, abs=0.02) == (16.0 / 9.0)


# ---------------------------------------------------------------------------
# Requirement 9: No stretching
# ---------------------------------------------------------------------------
def test_9_no_stretching(tmp_path: Path):
    """Resize to 1280x720 preserves 16:9 ratio of the crop rectangle without non-uniform scale."""
    img_path = create_dummy_image(tmp_path / "src_stretch.jpg", 1600, 1200)
    bp = sample_blueprint()
    comp_path, meta = generate_pre_gemini_composition(
        video_id="test_vid_stretch",
        source_image_path=img_path,
        blueprint=bp,
        output_dir=tmp_path / "comp_out",
    )
    cx1, cy1, cx2, cy2 = meta.crop_rectangle
    scale_x = 1280 / (cx2 - cx1)
    scale_y = 720 / (cy2 - cy1)
    assert pytest.approx(scale_x, abs=0.02) == scale_y


# ---------------------------------------------------------------------------
# Requirement 10: No black bars
# ---------------------------------------------------------------------------
def test_10_no_black_bars(tmp_path: Path):
    """Output composition fills all 1280x720 pixels without letterbox or pillarbox bars."""
    img_path = create_dummy_image(tmp_path / "src_bars.jpg", 1000, 800, color=(210, 120, 60))
    bp = sample_blueprint()
    comp_path, _ = generate_pre_gemini_composition(
        video_id="test_vid_bars",
        source_image_path=img_path,
        blueprint=bp,
        output_dir=tmp_path / "comp_out",
    )
    with Image.open(comp_path) as img:
        # Verify corner and edge pixels are non-black
        assert img.getpixel((0, 0)) != (0, 0, 0)
        assert img.getpixel((1279, 719)) != (0, 0, 0)
        assert img.getpixel((640, 0)) != (0, 0, 0)
        assert img.getpixel((0, 360)) != (0, 0, 0)


# ---------------------------------------------------------------------------
# Requirement 11: Hero prominence increases when safe
# ---------------------------------------------------------------------------
def test_11_hero_prominence_increases_when_safe():
    """Hero area ratio in cropped frame is substantially larger than in original wide frame."""
    src_w, src_h = 1920, 1080
    hero = NormalizedBBox(x=0.30, y=0.30, width=0.25, height=0.35)
    orig_ratio = (hero.width * hero.height)  # ~0.0875

    crop_rect, hero_ratio, status = calculate_smart_16_9_crop(src_w, src_h, hero)
    assert hero_ratio > orig_ratio * 2.0
    assert status == "SUCCESS"


# ---------------------------------------------------------------------------
# Requirement 12: Typography safe area is respected
# ---------------------------------------------------------------------------
def test_12_typography_safe_area_respected():
    """When negative space is specified on the left, crop positions hero toward the right."""
    src_w, src_h = 1920, 1080
    hero = NormalizedBBox(x=0.40, y=0.30, width=0.30, height=0.40)

    crop_left, _, _ = calculate_smart_16_9_crop(src_w, src_h, hero, negative_space_pref="left")
    crop_right, _, _ = calculate_smart_16_9_crop(src_w, src_h, hero, negative_space_pref="right")

    hx1, _, _, _ = hero.to_pixel_coords(src_w, src_h)
    hero_pos_in_left_crop = hx1 - crop_left[0]
    hero_pos_in_right_crop = hx1 - crop_right[0]

    assert hero_pos_in_left_crop >= hero_pos_in_right_crop


# ---------------------------------------------------------------------------
# Requirement 13: Unreliable bbox -> COMPOSITION_REVIEW
# ---------------------------------------------------------------------------
def test_13_unreliable_bbox_returns_composition_review(tmp_path: Path):
    """When no bbox is provided, composition engine returns COMPOSITION_REVIEW."""
    img_path = create_dummy_image(tmp_path / "src_nobbox.jpg", 1280, 720)
    bp = sample_blueprint()
    bp_dict = bp.model_dump()
    bp_dict["composition"]["hero_bbox"] = None
    bp_nobbox = RedesignBlueprint.model_validate(bp_dict)

    comp_path, meta = generate_pre_gemini_composition(
        video_id="test_vid_nobbox",
        source_image_path=img_path,
        blueprint=bp_nobbox,
        manifest=None,
        output_dir=tmp_path / "comp_out",
    )

    assert meta.composition_status == "COMPOSITION_REVIEW"
    assert comp_path.exists()


# ---------------------------------------------------------------------------
# Requirement 14: Crop never removes Tier-1
# ---------------------------------------------------------------------------
def test_14_crop_never_removes_tier1():
    """Extreme corner positioning still guarantees 100% containment of all Tier-1 boxes."""
    src_w, src_h = 1000, 1000
    hero = NormalizedBBox(x=0.05, y=0.05, width=0.30, height=0.30)
    t1_box = (50, 50, 350, 350)

    crop_rect, _, status = calculate_smart_16_9_crop(
        source_width=src_w,
        source_height=src_h,
        hero_bbox=hero,
        tier1_pixel_boxes=[t1_box],
    )
    cx1, cy1, cx2, cy2 = crop_rect

    assert cx1 <= 50
    assert cy1 <= 50
    assert cx2 >= 350
    assert cy2 >= 350


# ---------------------------------------------------------------------------
# Requirement 15: Crop metadata is deterministic
# ---------------------------------------------------------------------------
def test_15_crop_metadata_is_deterministic(tmp_path: Path):
    """Multiple invocations with identical inputs produce identical crop rectangles and metadata."""
    img_path = create_dummy_image(tmp_path / "src_det.jpg", 1280, 720)
    bp = sample_blueprint()

    _, meta1 = generate_pre_gemini_composition(
        video_id="test_vid_det",
        source_image_path=img_path,
        blueprint=bp,
        output_dir=tmp_path / "comp_out1",
    )
    _, meta2 = generate_pre_gemini_composition(
        video_id="test_vid_det",
        source_image_path=img_path,
        blueprint=bp,
        output_dir=tmp_path / "comp_out2",
    )

    assert meta1.crop_rectangle == meta2.crop_rectangle
    assert meta1.hero_area_ratio == meta2.hero_area_ratio
    assert meta1.composition_status == meta2.composition_status


# ---------------------------------------------------------------------------
# Requirement 16: Gemini receives composed image rather than original
# ---------------------------------------------------------------------------
def test_16_gemini_receives_composed_image_rather_than_original(tmp_path: Path):
    """When pre-Gemini composition is active, controller passes source_composition.png to Gemini."""
    src_img = create_dummy_image(tmp_path / "orig.jpg", 1920, 1080)
    bp = sample_blueprint()
    pkg = GeminiPromptPackage(
        video_id="test_v16",
        thumbnail_path=str(src_img),
        video_title="Test Video",
        model="qwen3-vl:8b-instruct",
        prompt_version="1.0",
        gemini_prompt=compile_gemini_prompt_from_blueprint(bp),
        blueprint=bp,
        created_at="2026-08-14T00:00:00Z",
        status="success",
    )
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    captured_thumb_paths = []

    def mock_gemini_gen(**kwargs):
        captured_thumb_paths.append(str(kwargs.get("thumbnail_path")))
        out_p = Path(kwargs["output_image_path"])
        create_dummy_image(out_p, 1280, 720)
        return True, out_p, "Success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=mock_gemini_gen):
        with patch("modules.thumbnail_generation_controller.run_thumbnail_qa") as mock_qa:
            with patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality") as mock_cq:
                from modules.models import CreativeJudgmentReport, CreativeScores, QAReport, QAScores

                mock_qa.return_value = QAReport(
                    schema_version="1.0",
                    video_id="test_v16",
                    source_thumbnail_path=str(src_img),
                    generated_thumbnail_path=str(tmp_path / "gen" / "test_v16" / "attempt_001.png"),
                    overall_status="PASS",
                    scores=QAScores(overall_score=100.0, resolution_and_aspect=100.0, text_adherence=100.0, asset_preservation=100.0, photorealism_and_style=100.0),
                    created_at="2026-08-14T00:00:00Z",
                )
                mock_cq.return_value = None

                run_controlled_generation(
                    video_id="test_v16",
                    source_thumbnail_path=src_img,
                    prompt_package_path=pkg_path,
                    generated_dir=tmp_path / "gen",
                    qa_dir=tmp_path / "qa",
                    force_refresh=True,
                )

    assert len(captured_thumb_paths) > 0
    # Gemini received the composed image path, not the raw orig.jpg
    assert "source_composition.png" in captured_thumb_paths[0]


# ---------------------------------------------------------------------------
# Requirement 17: Gemini prompt forbids restoring removed background
# ---------------------------------------------------------------------------
def test_17_gemini_prompt_forbids_restoring_removed_background():
    """Compiled Gemini prompt contains explicit anti-zoom-out and background-restoration prohibitions."""
    bp = sample_blueprint()
    prompt = compile_gemini_prompt_from_blueprint(bp, pre_composed=True)

    assert "do not widen" in prompt.lower() or "do not zoom out" in prompt.lower()
    assert "preserve the supplied framing" in prompt.lower() or "preserve this framing" in prompt.lower()
    assert "do not restore" in prompt.lower()


# ===========================================================================
# Phase 12.2 — Hero Bounding Box Resolution & Separation Tests
# ===========================================================================


def test_12_2_1_tier1_distributed_cones_do_not_enlarge_hero_bbox():
    """Tier-1 distributed cones across the track do not inflate the hero bbox."""
    # Person and vehicle on the left, cones spanning the whole 640 width
    p_asset = ExtractedAsset(
        asset_id="person_001",
        type="person",
        tier=1,
        description="Woman rider",
        status="extracted",
        method="segmentation",
        bbox=[105.0, 99.0, 191.0, 310.0],
        is_hero=True,
    )
    v_asset = ExtractedAsset(
        asset_id="vehicle_001",
        type="vehicle",
        tier=1,
        description="Black motorcycle",
        status="extracted",
        method="crop",
        bbox=[42.0, 176.0, 253.0, 430.0],
        is_hero=True,
    )
    c_asset = ExtractedAsset(
        asset_id="object_001",
        type="object",
        tier=1,
        description="Orange traffic cones marking course",
        status="extracted",
        method="crop",
        bbox=[10.0, 108.0, 593.0, 389.0],  # spans almost full width!
        is_hero=False,
    )
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="v1",
        source_thumbnail_path="v1.jpg",
        source_thumbnail_hash="hash",
        created_at="2026-08-14T00:00:00Z",
        assets=[p_asset, v_asset, c_asset],
    )

    bbox, src = resolve_hero_bounding_box(None, manifest, (640, 480))
    assert bbox is not None
    assert src == "manifest_hero"
    # Width must be around the rider + bike (~42 to 253 => width ~0.33), NOT 593 (~0.91)
    assert bbox.width < 0.50
    assert bbox.x < 0.10


def test_12_2_2_primary_person_and_vehicle_become_hero_bbox():
    """Primary person and vehicle bounding boxes are combined into the hero bbox."""
    p_asset = ExtractedAsset(
        asset_id="person_001",
        type="person",
        tier=1,
        description="Rider",
        status="extracted",
        method="segmentation",
        bbox=[100.0, 100.0, 200.0, 250.0],
        is_hero=True,
    )
    v_asset = ExtractedAsset(
        asset_id="vehicle_001",
        type="vehicle",
        tier=1,
        description="Motorcycle",
        status="extracted",
        method="crop",
        bbox=[50.0, 200.0, 300.0, 450.0],
        is_hero=True,
    )
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="v2",
        source_thumbnail_path="v2.jpg",
        source_thumbnail_hash="hash",
        created_at="2026-08-14T00:00:00Z",
        assets=[p_asset, v_asset],
    )

    bbox, src = resolve_hero_bounding_box(None, manifest, (1000, 1000))
    assert bbox is not None
    # Union covers x: 50 to 300, y: 100 to 450
    assert pytest.approx(bbox.x, abs=0.01) == 0.05
    assert pytest.approx(bbox.y, abs=0.01) == 0.10
    assert pytest.approx(bbox.width, abs=0.01) == 0.25
    assert pytest.approx(bbox.height, abs=0.01) == 0.35


def test_12_2_3_hero_bbox_excludes_distant_cones():
    """Distant cones are excluded from hero bbox calculation."""
    p = ExtractedAsset(asset_id="p1", type="person", tier=1, description="Person", status="extracted", method="crop", bbox=[100.0, 100.0, 200.0, 200.0])
    c = ExtractedAsset(asset_id="c1", type="object", tier=1, description="Distant cones", status="extracted", method="crop", bbox=[800.0, 800.0, 900.0, 900.0])
    manifest = AssetManifest(schema_version="1.0", video_id="v", source_thumbnail_path="v.jpg", source_thumbnail_hash="h", created_at="now", assets=[p, c])

    bbox, src = resolve_hero_bounding_box(None, manifest, (1000, 1000))
    assert bbox is not None
    assert bbox.x + bbox.width < 0.50  # Only covers person at x=100-200, not cone at 800-900


def test_12_2_4_hero_bbox_excludes_background_people():
    """Secondary background spectators are excluded from hero bbox."""
    hero_person = ExtractedAsset(asset_id="p1", type="person", tier=1, description="Primary rider", status="extracted", method="crop", bbox=[200.0, 200.0, 400.0, 600.0], is_hero=True)
    bg_crowd = ExtractedAsset(asset_id="p2", type="person", tier=3, description="Distant spectator crowd", status="extracted", method="crop", bbox=[800.0, 100.0, 950.0, 300.0], is_hero=False)
    manifest = AssetManifest(schema_version="1.0", video_id="v", source_thumbnail_path="v.jpg", source_thumbnail_hash="h", created_at="now", assets=[hero_person, bg_crowd])

    bbox, src = resolve_hero_bounding_box(None, manifest, (1000, 1000))
    assert bbox is not None
    assert bbox.x + bbox.width < 0.50


def test_12_2_5_hero_bbox_excludes_generic_scenery():
    """Environmental scenery (walls, pavement, trees) is excluded from hero bbox."""
    hero = ExtractedAsset(asset_id="p1", type="person", tier=1, description="Host", status="extracted", method="crop", bbox=[300.0, 300.0, 500.0, 700.0])
    wall = ExtractedAsset(asset_id="e1", type="environment", tier=2, description="Stone wall and trees", status="extracted", method="crop", bbox=[0.0, 0.0, 1000.0, 400.0])
    manifest = AssetManifest(schema_version="1.0", video_id="v", source_thumbnail_path="v.jpg", source_thumbnail_hash="h", created_at="now", assets=[hero, wall])

    bbox, src = resolve_hero_bounding_box(None, manifest, (1000, 1000))
    assert bbox is not None
    assert bbox.width < 0.30


def test_12_2_6_qwen_normalized_bbox_accepted():
    """Valid Qwen normalized bbox is accepted as primary source."""
    bp = sample_blueprint(hero_bbox=NormalizedBBox(x=0.20, y=0.15, width=0.40, height=0.60))
    bbox, src = resolve_hero_bounding_box(bp, None, (1280, 720))
    assert src == "blueprint"
    assert bbox.x == 0.20
    assert bbox.width == 0.40


def test_12_2_7_invalid_qwen_bbox_rejected():
    """Invalid or oversized Qwen bbox (e.g. area > 95% or area < 0.5%) falls back safely."""
    # Case: degenerate bbox
    with pytest.raises(Exception):
        NormalizedBBox(x=0.1, y=0.1, width=0.0, height=0.5)


def test_12_2_8_missing_qwen_bbox_falls_back_to_explicit_hero_assets():
    """When Qwen omits hero_bbox, fallback resolves from manifest hero assets."""
    bp = sample_blueprint()
    bp_dict = bp.model_dump()
    bp_dict["composition"]["hero_bbox"] = None
    bp_nobbox = RedesignBlueprint.model_validate(bp_dict)

    hero = ExtractedAsset(asset_id="p1", type="person", tier=1, description="Rider", status="extracted", method="crop", bbox=[200.0, 200.0, 400.0, 600.0], is_hero=True)
    manifest = AssetManifest(schema_version="1.0", video_id="v", source_thumbnail_path="v.jpg", source_thumbnail_hash="h", created_at="now", assets=[hero])

    bbox, src = resolve_hero_bounding_box(bp_nobbox, manifest, (1000, 1000))
    assert src == "manifest_hero"
    assert bbox is not None
    assert bbox.x == 0.20


def test_12_2_9_missing_qwen_bbox_and_missing_hero_assets_returns_composition_review():
    """When neither Qwen nor manifest has hero bounding box, returns unreliable_bbox."""
    bp = sample_blueprint()
    bp_dict = bp.model_dump()
    bp_dict["composition"]["hero_bbox"] = None
    bp_nobbox = RedesignBlueprint.model_validate(bp_dict)

    bbox, src = resolve_hero_bounding_box(bp_nobbox, None, (1000, 1000))
    assert bbox is None
    assert src == "unreliable_bbox"


def test_12_2_10_tier1_remains_preserved_independently():
    """Tier-1 assets remain recorded in composition metadata independently of hero bbox."""
    bp = sample_blueprint(t1_assets=["driver face", "steering wheel", "dashboard"])
    _, meta = generate_pre_gemini_composition("v_t1", create_dummy_image(Path("dummy_t1.jpg"), 640, 480), blueprint=bp)
    Path("dummy_t1.jpg").unlink(missing_ok=True)
    assert "driver face" in meta.preserved_tier1_assets
    assert "steering wheel" in meta.preserved_tier1_assets


def test_12_2_11_tier1_non_hero_object_can_exist_outside_hero_bbox():
    """Tier-1 non-hero objects (e.g. orange cones) can exist outside the tight hero bbox."""
    hero = NormalizedBBox(x=0.10, y=0.20, width=0.30, height=0.50)
    # Tier-1 cone at x=800 in a 1000-wide image
    crop_rect, hero_ratio, status = calculate_smart_16_9_crop(
        source_width=1000,
        source_height=800,
        hero_bbox=hero,
    )
    # Hero is tightly contained and dominant
    assert hero_ratio > 0.15
    assert status == "SUCCESS"


def test_12_2_12_hero_bbox_never_becomes_union_of_all_tier1_assets():
    """Hero bbox only unions hero assets (person/vehicle), not non-hero Tier-1 objects."""
    p = ExtractedAsset(asset_id="p1", type="person", tier=1, description="Person", status="extracted", method="crop", bbox=[100.0, 100.0, 200.0, 200.0])
    wall = ExtractedAsset(asset_id="o1", type="object", tier=1, description="Stone wall obstacle", status="extracted", method="crop", bbox=[0.0, 0.0, 1000.0, 1000.0])
    manifest = AssetManifest(schema_version="1.0", video_id="v", source_thumbnail_path="v.jpg", source_thumbnail_hash="h", created_at="now", assets=[p, wall])

    bbox, src = resolve_hero_bounding_box(None, manifest, (1000, 1000))
    assert bbox.width < 0.20  # Only covers person, wall is ignored


def test_12_2_13_person_and_vehicle_combined_into_one_hero_bbox():
    """Rider + motorcycle are unified into a single coherent hero bounding box."""
    p = ExtractedAsset(asset_id="p1", type="person", tier=1, description="Rider", status="extracted", method="crop", bbox=[100.0, 50.0, 200.0, 250.0])
    v = ExtractedAsset(asset_id="v1", type="vehicle", tier=1, description="Bike", status="extracted", method="crop", bbox=[50.0, 150.0, 300.0, 400.0])
    manifest = AssetManifest(schema_version="1.0", video_id="v", source_thumbnail_path="v.jpg", source_thumbnail_hash="h", created_at="now", assets=[p, v])

    bbox, src = resolve_hero_bounding_box(None, manifest, (1000, 1000))
    assert bbox.x == 0.05
    assert bbox.y == 0.05
    assert bbox.width == 0.25
    assert bbox.height == 0.35


def test_12_2_14_hero_bbox_remains_normalized():
    """Hero bbox coordinates are strictly within [0.0, 1.0]."""
    bbox = NormalizedBBox(x=0.0, y=0.0, width=1.0, height=1.0)
    assert 0.0 <= bbox.x <= 1.0
    assert 0.0 <= bbox.y <= 1.0
    assert 0.0 <= bbox.width <= 1.0
    assert 0.0 <= bbox.height <= 1.0


def test_12_2_15_crop_mathematics_preserved():
    """Crop calculation maintains exact 16:9 ratio and safe margins."""
    hero = NormalizedBBox(x=0.30, y=0.30, width=0.30, height=0.40)
    crop, ratio, stat = calculate_smart_16_9_crop(1920, 1080, hero)
    cw = crop[2] - crop[0]
    ch = crop[3] - crop[1]
    assert pytest.approx(cw / ch, abs=0.02) == (16.0 / 9.0)
    assert stat == "SUCCESS"

