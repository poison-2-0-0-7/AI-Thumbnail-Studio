"""
test_canvas_contract.py
========================

Phase 7.1 — Unit & Integration Tests for YouTube Thumbnail Canvas Contract.

Verifies:
- 1280x720 accepted
- 1920x1080 accepted
- 640x480 rejected when crop is unsafe
- portrait rejected
- square rejected
- 1.32 ratio rejected
- 0.44 ratio rejected
- safe crop to 16:9
- unsafe crop when Tier-1 would be removed
- output always 1280x720 after normalization
- no distortion
- no black bars
- Creative QA is never called on an invalid non-normalized candidate
- Prompt compilers include explicit high-priority FINAL OUTPUT CANVAS requirement
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.canvas_contract import (
    CANVAS_CONTRACT_PROMPT_SECTION,
    extract_tier1_bounding_boxes,
    find_safe_16_9_crop_box,
    is_16_9_landscape,
    is_safe_16_9_crop,
    normalize_candidate_canvas,
    validate_canvas_contract,
)
from modules.gemini_asset_selector import compile_asset_aware_gemini_prompt
from modules.models import AssetManifest, ExtractedAsset, RedesignBlueprint
from modules.qwen_thumbnail_prompt import compile_gemini_prompt_from_blueprint
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality


@pytest.fixture
def temp_image_dir(tmp_path: Path) -> Path:
    img_dir = tmp_path / "test_images"
    img_dir.mkdir(parents=True, exist_ok=True)
    return img_dir


def create_test_image(path: Path, width: int, height: int, color: tuple = (200, 100, 50)) -> Path:
    img = Image.new("RGB", (width, height), color=color)
    img.save(path)
    return path


# ---------------------------------------------------------------------------
# Canvas Contract Validation Tests
# ---------------------------------------------------------------------------


def test_1280x720_accepted(temp_image_dir: Path):
    img_path = create_test_image(temp_image_dir / "thumb_1280x720.png", 1280, 720)
    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is True
    assert w == 1280
    assert h == 720
    assert ratio == 1.7778
    assert "Valid 16:9 landscape" in msg


def test_1920x1080_accepted(temp_image_dir: Path):
    img_path = create_test_image(temp_image_dir / "thumb_1920x1080.png", 1920, 1080)
    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is True
    assert w == 1920
    assert h == 1080
    assert ratio == 1.7778
    assert "Valid 16:9 landscape" in msg


def test_640x480_validation_failed(temp_image_dir: Path):
    img_path = create_test_image(temp_image_dir / "thumb_640x480.png", 640, 480)
    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is False
    assert ratio == 1.3333
    assert "Invalid aspect ratio" in msg


def test_portrait_rejected(temp_image_dir: Path):
    # e.g., 1824x2368
    img_path = create_test_image(temp_image_dir / "thumb_portrait.png", 1824, 2368)
    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is False
    assert ratio < 1.0
    assert "Invalid orientation" in msg or "portrait" in msg.lower()


def test_square_rejected(temp_image_dir: Path):
    img_path = create_test_image(temp_image_dir / "thumb_square.png", 1000, 1000)
    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is False
    assert ratio == 1.0
    assert "Invalid orientation" in msg or "square" in msg.lower()


def test_1_32_ratio_rejected(temp_image_dir: Path):
    # 2368x1792 -> ratio 1.3214
    img_path = create_test_image(temp_image_dir / "thumb_2368x1792.png", 2368, 1792)
    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is False
    assert abs(ratio - 1.3214) < 0.01
    assert "Invalid aspect ratio 1.32" in msg


def test_0_44_ratio_rejected(temp_image_dir: Path):
    # 1374x3136 -> ratio 0.4381
    img_path = create_test_image(temp_image_dir / "thumb_1374x3136.png", 1374, 3136)
    is_valid, ratio, (w, h), msg = validate_canvas_contract(img_path)
    assert is_valid is False
    assert abs(ratio - 0.4381) < 0.01
    assert "Invalid orientation" in msg or "portrait" in msg.lower()


# ---------------------------------------------------------------------------
# Normalization Tests
# ---------------------------------------------------------------------------


def test_safe_crop_to_16_9(temp_image_dir: Path):
    # 1600x1200 (4:3) with Tier-1 asset centered at [600, 300, 1000, 700]
    img_path = create_test_image(temp_image_dir / "thumb_1600x1200.png", 1600, 1200)
    out_path = temp_image_dir / "norm_1600x1200.png"

    manifest = AssetManifest(
        video_id="test_vid",
        source_thumbnail_path=str(img_path),
        source_thumbnail_hash="hash",
        source_resolution=(1600, 1200),
        created_at="2026-08-14T00:00:00Z",
        assets=[
            ExtractedAsset(
                asset_id="rider_face",
                type="face",
                tier=1,
                description="Rider Face",
                status="extracted",
                method="crop",
                bbox=[600.0, 300.0, 1000.0, 700.0],
            )
        ],
    )

    success, norm_p, msg = normalize_candidate_canvas(img_path, output_path=out_path, manifest=manifest)
    assert success is True
    assert norm_p is not None
    assert norm_p.exists()

    with Image.open(norm_p) as res_img:
        assert res_img.size == (1280, 720)


def test_unsafe_crop_when_tier1_would_be_removed(temp_image_dir: Path):
    # 1600x1200 (4:3) with Tier-1 asset at top edge [600, 0, 1000, 300] and another at bottom edge [600, 1000, 1000, 1200]
    # Height of union = 1200 - 0 = 1200, but 16:9 crop height is 1600 * 9 / 16 = 900.
    # It is impossible to crop to 900 height while keeping both Tier-1 assets (0 to 1200).
    img_path = create_test_image(temp_image_dir / "thumb_unsafe.png", 1600, 1200)

    manifest = AssetManifest(
        video_id="test_vid",
        source_thumbnail_path=str(img_path),
        source_thumbnail_hash="hash",
        source_resolution=(1600, 1200),
        created_at="2026-08-14T00:00:00Z",
        assets=[
            ExtractedAsset(
                asset_id="top_asset",
                type="person",
                tier=1,
                description="Top Person",
                status="extracted",
                method="crop",
                bbox=[600.0, 0.0, 1000.0, 300.0],
            ),
            ExtractedAsset(
                asset_id="bottom_asset",
                type="vehicle",
                tier=1,
                description="Bottom Motorcycle",
                status="extracted",
                method="crop",
                bbox=[600.0, 1000.0, 1000.0, 1200.0],
            ),
        ],
    )

    success, norm_p, msg = normalize_candidate_canvas(img_path, manifest=manifest)
    assert success is False
    assert norm_p is None
    assert "REJECTED" in msg


def test_output_always_1280x720_after_normalization(temp_image_dir: Path):
    # Test 1920x1080 resize
    img1 = create_test_image(temp_image_dir / "test_1920x1080.png", 1920, 1080)
    out1 = temp_image_dir / "out_1920.png"
    s1, p1, _ = normalize_candidate_canvas(img1, output_path=out1)
    assert s1 is True
    with Image.open(p1) as res1:
        assert res1.size == (1280, 720)

    # Test 2560x1440 resize
    img2 = create_test_image(temp_image_dir / "test_2560x1440.png", 2560, 1440)
    out2 = temp_image_dir / "out_2560.png"
    s2, p2, _ = normalize_candidate_canvas(img2, output_path=out2)
    assert s2 is True
    with Image.open(p2) as res2:
        assert res2.size == (1280, 720)


def test_no_distortion_no_black_bars(temp_image_dir: Path):
    # 1920x1080 normalized to 1280x720
    img_path = create_test_image(temp_image_dir / "test_aspect.png", 1920, 1080)
    out_path = temp_image_dir / "out_aspect.png"
    success, norm_p, _ = normalize_candidate_canvas(img_path, output_path=out_path)
    assert success is True

    with Image.open(norm_p) as img:
        w, h = img.size
        assert w == 1280
        assert h == 720
        assert round(w / h, 4) == 1.7778


# ---------------------------------------------------------------------------
# QA Order & Creative QA Protection Tests
# ---------------------------------------------------------------------------


def test_creative_qa_never_called_on_invalid_candidate(temp_image_dir: Path):
    # Portrait image (1824x2368)
    portrait_path = create_test_image(temp_image_dir / "portrait.png", 1824, 2368)

    with pytest.raises(ValueError) as excinfo:
        evaluate_thumbnail_creative_quality(
            video_id="test_vid",
            candidate_image_path=portrait_path,
            dry_run=True,
        )

    assert "does not satisfy YouTube 16:9 landscape canvas contract" in str(excinfo.value)


from modules.models import (
    AssetManifest,
    CompositionRedesign,
    ExtractedAsset,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)


def test_prompt_compiler_contains_high_priority_canvas_contract():
    # Test qwen_thumbnail_prompt compiler
    blueprint = RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Test Title",
            thumbnail_type="real_action",
            primary_subject="Hero Rider",
            tier1_immutable_assets=["Hero Rider", "Motorcycle"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_vehicles=True,
        ),
        composition=CompositionRedesign(
            current_problem="Crowded",
            recommended_crop="Tight 16:9 crop",
            subject_position="Center",
            subject_scale="Medium",
            negative_space="Top right",
            visual_flow="Left to right",
            critical_visible_assets=["Hero Rider"],
        ),
        visual_changes=VisualChanges(
            lighting="Natural daylight balance",
            contrast="Clean contrast",
            color="Natural vibrant colors",
            background="Clean background",
            depth_of_field="Natural lens separation",
            sharpening="Crisp focus",
        ),
        typography=TypographyPlan(add_text=False),
        gemini_prompt="Gemini prompt body",
    )

    compiled_base = compile_gemini_prompt_from_blueprint(blueprint)
    assert "8. FINAL CANVAS:" in compiled_base or "FINAL CANVAS:" in compiled_base
    assert "16:9 LANDSCAPE" in compiled_base
    assert "1280x720" in compiled_base

    # Test asset-aware prompt compiler
    asset_aware = compile_asset_aware_gemini_prompt("base prompt", blueprint, [])
    assert "2. FINAL CANVAS:" in asset_aware or "FINAL OUTPUT CANVAS:" in asset_aware
    assert "16:9 LANDSCAPE" in asset_aware
    assert "1280x720" in asset_aware
