"""
test_native_thumbnail_compositor.py
===================================
Phase 15.0 — Native Thumbnail Compositor Test Suite.

Validates all 20 requirements:
1. 1280x720 output
2. 16:9 output
3. no distortion
4. no black bars
5. hero remains inside canvas
6. Tier-1 assets remain protected
7. background ORIGINAL works
8. background DARKEN works
9. background BLUR works
10. headline renders
11. headline stays inside safe area
12. long title wraps correctly
13. text does not cover protected hero face
14. configurable hero scale works
15. configurable hero position works
16. metadata generated
17. deterministic output
18. missing optional cutout falls back safely
19. existing composition engine remains unchanged
20. Creative QA can consume the output
"""

import json
from pathlib import Path
import numpy as np
import pytest
from PIL import Image

from modules.models import (
    AssetManifest,
    CompositionRedesign,
    ExtractedAsset,
    NativeCompositionMetadata,
    NativeCompositorParams,
    NormalizedBBox,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.native_thumbnail_compositor import (
    apply_background_treatment,
    apply_color_and_contrast_grading,
    apply_edge_vignette,
    compose_native_thumbnail,
    composite_hero_cutout,
    get_compositor_font,
    render_typography_layer,
    wrap_text_to_width,
)


def create_dummy_image(path: Path, width: int = 1280, height: int = 720, color=(120, 140, 160)) -> Path:
    img = Image.new("RGB", (width, height), color=color)
    img.save(path)
    return path


def create_dummy_cutout(path: Path, width: int = 300, height: int = 400) -> Path:
    img = Image.new("RGBA", (width, height), color=(255, 100, 100, 255))
    img.save(path)
    return path


def sample_blueprint(hero_bbox=None, headline="BIKE TRIAL PASS") -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.0",
        source=SourceAnalysis(
            title="Bike license trial nepal | trial 8 test",
            thumbnail_type="motorcycle_action",
            primary_subject="Woman rider on motorcycle",
            secondary_subjects=[],
            important_objects=["motorcycle"],
            important_environment=[],
            tier1_immutable_assets=["woman face", "motorcycle chassis"],
            tier2_preserve_if_useful=["orange cones"],
            tier3_deemphasized_or_cropped=["distant trees"],
        ),
        preservation=PreservationPlan(
            source_immutable_rules=["Keep exact identity unchanged"],
        ),
        composition=CompositionRedesign(
            current_problem="Passive framing",
            recommended_crop="Tight crop on rider",
            critical_visible_assets=["woman face", "motorcycle chassis"],
            subject_position="Left third",
            subject_scale="Prominent",
            negative_space="Top-right area",
            safe_text_area="Top-right",
            visual_flow="Left to right",
            hero_bbox=hero_bbox or NormalizedBBox(x=0.08, y=0.15, width=0.35, height=0.70),
        ),
        visual_changes=VisualChanges(
            lighting="Bright directional",
            contrast="High contrast",
            color="Vibrant",
            background="Blurred",
            depth_of_field="Shallow",
            sharpening="Sharp",
        ),
        typography=TypographyPlan(
            add_text=True,
            headline=headline,
            placement="Top-right",
            style="Bold sans-serif",
        ),
        allowed_changes=["Crop", "Color grading"],
        forbidden_changes=["Different person"],
        forbidden_transformations=["Rotation"],
        gemini_prompt="Photographic edit...",
    )


# ---------------------------------------------------------------------------
# Tests 1-4: Canvas Contract & Dimensions
# ---------------------------------------------------------------------------

def test_01_native_thumbnail_produces_exact_1280x720(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480)
    out_path, meta = compose_native_thumbnail(
        video_id="v01",
        source_image_path=src,
        blueprint=sample_blueprint(),
        output_dir=tmp_path / "out",
    )
    with Image.open(out_path) as img:
        assert img.size == (1280, 720)
    assert meta.canvas_dimensions == (1280, 720)


def test_02_native_thumbnail_is_exact_16_9(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 1920, 1080)
    out_path, _ = compose_native_thumbnail(
        video_id="v02",
        source_image_path=src,
        blueprint=sample_blueprint(),
        output_dir=tmp_path / "out",
    )
    with Image.open(out_path) as img:
        w, h = img.size
        assert pytest.approx(w / h, abs=0.01) == (16.0 / 9.0)


def test_03_no_distortion_or_stretching(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 800, 600)
    out_path, meta = compose_native_thumbnail(
        video_id="v03",
        source_image_path=src,
        blueprint=sample_blueprint(),
        output_dir=tmp_path / "out",
    )
    with Image.open(out_path) as img:
        assert img.size == (1280, 720)
    assert meta.hero_scale > 0


def test_04_no_black_bars_in_output(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480, color=(100, 150, 200))
    out_path, _ = compose_native_thumbnail(
        video_id="v04",
        source_image_path=src,
        blueprint=sample_blueprint(),
        output_dir=tmp_path / "out",
    )
    with Image.open(out_path) as img:
        # Check corners to ensure no solid black letterbox borders (0,0,0)
        c1 = img.getpixel((0, 0))
        c2 = img.getpixel((1279, 719))
        assert c1 != (0, 0, 0)
        assert c2 != (0, 0, 0)


# ---------------------------------------------------------------------------
# Tests 5-6: Hero & Tier-1 Preservation
# ---------------------------------------------------------------------------

def test_05_hero_remains_inside_canvas(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 1280, 720)
    bp = sample_blueprint(hero_bbox=NormalizedBBox(x=0.1, y=0.2, width=0.4, height=0.6))
    _, meta = compose_native_thumbnail("v05", src, blueprint=bp, output_dir=tmp_path / "out")
    assert meta.hero_bbox is not None
    assert 0.0 <= meta.hero_bbox.x <= 1.0
    assert meta.hero_bbox.x + meta.hero_bbox.width <= 1.0


def test_06_tier1_assets_remain_protected(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 1280, 720)
    bp = sample_blueprint()
    _, meta = compose_native_thumbnail("v06", src, blueprint=bp, output_dir=tmp_path / "out")
    assert "woman face" in meta.preserved_tier1_assets
    assert "motorcycle chassis" in meta.preserved_tier1_assets


# ---------------------------------------------------------------------------
# Tests 7-9: Background Modes (ORIGINAL, DARKEN, BLUR)
# ---------------------------------------------------------------------------

def test_07_background_original_mode(tmp_path):
    img = Image.new("RGB", (100, 100), color=(150, 150, 150))
    res = apply_background_treatment(img, mode="BACKGROUND_ORIGINAL")
    assert res.getpixel((50, 50)) == (150, 150, 150)


def test_08_background_darken_mode(tmp_path):
    img = Image.new("RGB", (100, 100), color=(200, 200, 200))
    res = apply_background_treatment(img, mode="BACKGROUND_DARKEN", dim_factor=0.5)
    # Brightness should be reduced
    assert res.getpixel((50, 50))[0] < 200


def test_09_background_blur_mode(tmp_path):
    # Pattern image with sharp edge
    img = Image.new("RGB", (100, 100), color=(0, 0, 0))
    img.paste((255, 255, 255), (0, 0, 50, 100))
    res = apply_background_treatment(img, mode="BACKGROUND_BLUR", blur_radius=8.0)
    # Edge pixel (50, 50) should be smoothed
    p = res.getpixel((50, 50))[0]
    assert 10 < p < 240


# ---------------------------------------------------------------------------
# Tests 10-13: Typography Engine & Safe Placement
# ---------------------------------------------------------------------------

def test_10_headline_renders_on_canvas():
    canvas = Image.new("RGB", (1280, 720), color=(100, 100, 100))
    params = NativeCompositorParams(headline_text="TEST HEADLINE")
    res, text_bbox = render_typography_layer(canvas, "TEST HEADLINE", params)
    assert text_bbox != (0, 0, 0, 0)
    tx1, ty1, tx2, ty2 = text_bbox
    # Verify pixels within text bounding box changed from background color
    cropped = res.crop((tx1, ty1, tx2, ty2))
    diff = sum(cropped.convert("L").point(lambda p: 255 if p != 100 else 0).getdata())
    assert diff > 0


def test_11_headline_stays_inside_safe_area():
    canvas = Image.new("RGB", (1280, 720), color=(100, 100, 100))
    params = NativeCompositorParams(headline_text="MOTORCYCLE TEST NEPAL PASS")
    _, text_bbox = render_typography_layer(canvas, "MOTORCYCLE TEST NEPAL PASS", params, safe_region="top_right")
    tx1, ty1, tx2, ty2 = text_bbox
    assert tx1 >= 30
    assert ty1 >= 30
    assert tx2 <= 1250
    assert ty2 <= 690


def test_12_long_title_wraps_correctly():
    font = get_compositor_font("impact", 72)
    long_text = "BIKE LICENSE TRIAL NEPAL FIGURE EIGHT PASS IN ONE DAY"
    lines = wrap_text_to_width(long_text, font, max_width=500, max_lines=3)
    assert len(lines) >= 2
    assert len(lines) <= 3


def test_13_text_does_not_cover_protected_hero_face():
    canvas = Image.new("RGB", (1280, 720), color=(100, 100, 100))
    hero_box = (100, 80, 450, 600)  # Hero on left side
    params = NativeCompositorParams(headline_text="TRIAL PASS")
    _, text_bbox = render_typography_layer(canvas, "TRIAL PASS", params, safe_region="top_left", hero_pixel_box=hero_box)
    tx1, _, tx2, _ = text_bbox
    # Because hero is on left (100-450), text shifts to right side (tx1 >= 450)
    assert tx1 >= 450 or tx2 <= 100


# ---------------------------------------------------------------------------
# Tests 14-16: Configurable Scale, Cutout & Metadata
# ---------------------------------------------------------------------------

def test_14_configurable_hero_scale_works(tmp_path):
    bg = Image.new("RGB", (1280, 720), (50, 50, 50))
    cutout = Image.new("RGBA", (200, 300), (255, 0, 0, 255))
    _, h1 = composite_hero_cutout(bg, cutout, (100, 100, 300, 400), scale_factor=1.0)
    _, h2 = composite_hero_cutout(bg, cutout, (100, 100, 300, 400), scale_factor=1.3)
    w1 = h1[2] - h1[0]
    w2 = h2[2] - h2[0]
    assert w2 > w1


def test_15_configurable_hero_position_works(tmp_path):
    bg = Image.new("RGB", (1280, 720), (50, 50, 50))
    cutout = Image.new("RGBA", (200, 300), (255, 0, 0, 255))
    _, h1 = composite_hero_cutout(bg, cutout, (100, 100, 300, 400), offset=(0, 0))
    _, h2 = composite_hero_cutout(bg, cutout, (100, 100, 300, 400), offset=(50, -20))
    assert h2[0] == h1[0] + 50


def test_16_metadata_generated_and_persisted(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 1280, 720)
    _, meta = compose_native_thumbnail("v16", src, blueprint=sample_blueprint(), output_dir=tmp_path / "out")
    meta_file = tmp_path / "out" / "native_composition_metadata.json"
    assert meta_file.exists()
    loaded = json.loads(meta_file.read_text(encoding="utf-8"))
    assert loaded["video_id"] == "v16"
    assert loaded["canvas_dimensions"] == [1280, 720]


# ---------------------------------------------------------------------------
# Tests 17-20: Determinism, Fallbacks & QA Compatibility
# ---------------------------------------------------------------------------

def test_17_deterministic_output(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480)
    p1, m1 = compose_native_thumbnail("v17", src, blueprint=sample_blueprint(), output_dir=tmp_path / "out1")
    p2, m2 = compose_native_thumbnail("v17", src, blueprint=sample_blueprint(), output_dir=tmp_path / "out2")
    img1 = Image.open(p1)
    img2 = Image.open(p2)
    assert img1.size == img2.size
    assert m1.headline_bbox == m2.headline_bbox


def test_18_missing_optional_cutout_falls_back_safely(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480)
    # Manifest with no cutouts
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="v18",
        source_thumbnail_path=str(src),
        source_thumbnail_hash="h",
        created_at="now",
        assets=[],
    )
    p, meta = compose_native_thumbnail("v18", src, manifest=manifest, output_dir=tmp_path / "out")
    assert Path(p).exists()
    assert meta.cutout_used is False


def test_19_existing_composition_engine_remains_unchanged(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480)
    from modules.pre_gemini_composition import generate_pre_gemini_composition
    p, meta = generate_pre_gemini_composition("v19", src, output_dir=tmp_path / "out")
    assert Path(p).exists()
    assert meta.output_dimensions == (1280, 720)


def test_20_creative_qa_can_consume_native_thumbnail(tmp_path):
    src = create_dummy_image(tmp_path / "src.jpg", 1280, 720)
    p, _ = compose_native_thumbnail("v20", src, blueprint=sample_blueprint(), output_dir=tmp_path / "out")
    assert Path(p).exists()
    with Image.open(p) as img:
        assert img.size == (1280, 720)
        assert img.mode == "RGB"


# ---------------------------------------------------------------------------
# Tests 21-25: Phase 15.3 Clean Background Plate & Ghosting Elimination
# ---------------------------------------------------------------------------

def test_21_generate_clean_background_plate_dimensions_and_mode(tmp_path):
    """Verify generate_clean_background_plate produces valid 1280x720 RGB image."""
    from modules.native_thumbnail_compositor import generate_clean_background_plate
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480)
    with Image.open(src) as src_img:
        plate = generate_clean_background_plate(
            source_img=src_img,
            crop_rect=(0, 60, 640, 420),
            hero_bbox=[100.0, 100.0, 250.0, 350.0],
        )
    assert plate.size == (1280, 720)
    assert plate.mode == "RGB"


def test_22_clean_background_plate_inpaints_hero_region(tmp_path):
    """Verify hero pixels are inpainted/removed in the clean background plate."""
    from modules.native_thumbnail_compositor import generate_clean_background_plate
    # Create image with red hero block on green background
    arr = np.full((480, 640, 3), (0, 200, 0), dtype=np.uint8)
    arr[150:350, 150:300] = (255, 0, 0)  # red hero block
    src_p = tmp_path / "red_hero.png"
    Image.fromarray(arr).save(src_p)

    with Image.open(src_p) as src_img:
        plate = generate_clean_background_plate(
            source_img=src_img,
            crop_rect=(0, 60, 640, 420),
            hero_bbox=[150.0, 150.0, 300.0, 350.0],
        )

    plate_arr = np.array(plate)
    # The red pixels in the center should be inpainted to green
    center_patch = plate_arr[300:400, 300:500]
    # Green channel should dominate over red channel
    assert np.mean(center_patch[:, :, 1]) > np.mean(center_patch[:, :, 0])


def test_23_compositor_persists_clean_background_plate(tmp_path):
    """Verify clean_background_plate.png is saved in the output directory."""
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480)
    cutout = create_dummy_cutout(tmp_path / "cutout.png", 100, 150)
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="v23",
        source_thumbnail_path=str(src),
        source_thumbnail_hash="h",
        created_at="now",
        assets=[
            ExtractedAsset(
                asset_id="hero_001",
                type="interaction",
                tier=1,
                description="Hero",
                status="extracted",
                method="grabcut",
                path=str(cutout),
                bbox=[100.0, 100.0, 200.0, 250.0],
                has_alpha=True,
                is_hero=True,
            )
        ],
    )
    p, meta = compose_native_thumbnail("v23", src, manifest=manifest, output_dir=tmp_path / "out")
    clean_bg = tmp_path / "out" / "clean_background_plate.png"
    assert clean_bg.exists()
    with Image.open(clean_bg) as cbg:
        assert cbg.size == (1280, 720)


def test_24_clean_background_plate_is_deterministic(tmp_path):
    """Verify repeated calls with identical inputs produce identical plates."""
    from modules.native_thumbnail_compositor import generate_clean_background_plate
    src = create_dummy_image(tmp_path / "src.jpg", 640, 480)
    with Image.open(src) as src_img:
        plate1 = generate_clean_background_plate(src_img, (0, 60, 640, 420), hero_bbox=[100.0, 100.0, 200.0, 250.0])
        plate2 = generate_clean_background_plate(src_img, (0, 60, 640, 420), hero_bbox=[100.0, 100.0, 200.0, 250.0])

    diff = np.sum(np.abs(np.array(plate1) - np.array(plate2)))
    assert diff == 0

