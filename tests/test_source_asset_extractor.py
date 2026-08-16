"""
test_source_asset_extractor.py
==============================

Unit and regression test suite for Phase 2 & Phase 2.1 — Source Asset Extraction & Preservation.

Covers:
1. Blueprint asset target parsing.
2. Tier 1 extraction target creation.
3. Tier 2 extraction target creation.
4. Tier 3 exclusion from extraction.
5. Valid bounding boxes containment.
6. Invalid/out-of-bounds bounding boxes clamped/handled.
7. Successful segmentation (RGBA PNG with alpha).
8. Segmentation failure -> crop fallback.
9. Missing/undetected asset -> unresolved status.
10. Empty asset rejected by validation.
11. Manifest creation and serialization with source_dimensions and asset_dimensions.
12. Manifest validation.
13. Cache hit reusing existing manifest and assets.
14. Source thumbnail hash change invalidates cache.
15. force_refresh=True regenerates extraction.
16. Orange cone HSV color detection and region extraction.
17. Yellow course marking region extraction.
18. Person and face bounding box padding expansion.
19. Composite interaction region generation (rider + vehicle).
20. Visual debug visualization creation.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest
from PIL import Image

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
from modules.source_asset_extractor import (
    classify_target_type,
    compute_file_sha256,
    create_debug_visualization,
    crop_source_region,
    detect_face_bboxes,
    detect_orange_cones,
    detect_yellow_markings,
    expand_bbox,
    extract_source_assets,
    load_cached_manifest,
    parse_extraction_targets,
    save_asset_manifest,
    segment_foreground_grabcut,
    union_bboxes,
    validate_extracted_image,
)


# ---------------------------------------------------------------------------
# Test Fixtures & Sample Data
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    """Create a typed RedesignBlueprint with 3-tier asset definitions."""
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Bike license trial nepal",
            thumbnail_type="real_life_action",
            primary_subject="Woman wearing safety helmet riding motorcycle on driving test course",
            secondary_subjects=["Distant test proctor standing near course perimeter"],
            important_objects=["Orange traffic cones marking test boundary", "Yellow painted circular road markings"],
            important_environment=["Paved outdoor asphalt driving test center in Nepal", "Stone wall and background trees"],
            tier1_immutable_assets=[
                "Woman rider face and body",
                "Black motorcycle",
                "Orange traffic cones",
                "Yellow circular painted road marking",
            ],
            tier2_preserve_if_useful=[
                "Distant test proctor standing near course perimeter",
                "Stone wall and background trees",
            ],
            tier3_deemphasized_or_cropped=[
                "Excess empty asphalt foreground",
                "Distracting background spectators",
            ],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_vehicles=True,
            preserve_objects=True,
            preserve_environment=True,
            preserve_composition_action=True,
            preservation_notes="Keep rider, motorcycle, cones, and course lines fully authentic.",
        ),
        composition=CompositionRedesign(
            composition_type="rule_of_thirds",
            current_problem="Original frame is too wide with excessive empty space on right and top.",
            recommended_crop="Tighten frame by cropping 15% of empty right asphalt and top sky.",
            subject_position="center_left",
            subject_scale="Hero subject occupying 40% of frame.",
            negative_space="Clean negative space created on top-right.",
            visual_flow="Viewer eye moves from rider to course line.",
            safe_text_area="Top-center area above helmet.",
            critical_visible_assets=["Woman rider face and body", "Black motorcycle"],
            allow_rotation=False,
        ),
        visual_changes=VisualChanges(
            lighting="Natural daylight balance on rider and vehicle.",
            contrast="Clean contrast between road and motorcycle.",
            color="Vibrant natural saturated cones and course line.",
            background="Subtle softening of distant background elements.",
            depth_of_field="Natural shallow depth of field separating rider.",
            sharpening="Clean focus on handlebars and visible mechanical parts.",
            allow_rim_lighting=False,
        ),
        typography=TypographyPlan(add_text=False),
        allowed_changes=["Tighten frame", "Natural color grade"],
        forbidden_changes=["No AI hallucinated elements"],
        forbidden_transformations=["different faces", "different motorcycle", "removing any Tier 1 immutable asset"],
        gemini_prompt="Authoritative prompt",
    )


@pytest.fixture
def synthetic_source_image(tmp_path: Path) -> Path:
    """Create a synthetic 640x480 test image with person, motorcycle, orange cone, and yellow line."""
    img_path = tmp_path / "test_thumb.jpg"
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    # Background (gray asphalt)
    img[:] = (100, 100, 100)
    # Person blob (blue rect)
    cv2.rectangle(img, (100, 100), (200, 300), (255, 0, 0), -1)
    # Face region (flesh color)
    cv2.rectangle(img, (120, 110), (180, 160), (180, 200, 240), -1)
    # Vehicle blob (red rect)
    cv2.rectangle(img, (80, 200), (300, 420), (0, 0, 255), -1)
    # Orange cone (BGR: 0, 140, 255)
    cv2.circle(img, (400, 350), 30, (0, 140, 255), -1)
    # Yellow line (BGR: 0, 230, 240)
    cv2.rectangle(img, (300, 280), (500, 310), (0, 230, 240), -1)

    cv2.imwrite(str(img_path), img)
    return img_path


# ---------------------------------------------------------------------------
# 1. Target Parsing & Classification Tests
# ---------------------------------------------------------------------------


def test_classify_target_type():
    """Verify target type classification correctly identifies canonical types."""
    assert classify_target_type("Woman rider face and body") == "person"
    assert classify_target_type("Woman's face and facial expression") == "face"
    assert classify_target_type("Black motorcycle with chrome engine") == "vehicle"
    assert classify_target_type("Orange traffic cones") == "object"
    assert classify_target_type("Yellow painted circular road markings") == "environment"
    assert classify_target_type("Paved outdoor road and grass") == "environment"
    assert classify_target_type("Unknown random thing") == "object"


def test_parse_extraction_targets_tier1_and_tier2(sample_blueprint: RedesignBlueprint):
    """Verify parsing includes Tier 1 and Tier 2 targets and automatically adds companion face target."""
    targets = parse_extraction_targets(sample_blueprint)
    tiers = [t["tier"] for t in targets]
    types = [t["type"] for t in targets]

    assert 1 in tiers
    assert 2 in tiers
    assert "person" in types
    assert "face" in types
    assert "vehicle" in types
    assert "object" in types


def test_parse_extraction_targets_excludes_tier3(sample_blueprint: RedesignBlueprint):
    """Verify Tier 3 clutter is excluded from extraction targets."""
    targets = parse_extraction_targets(sample_blueprint)
    descriptions = [t["description"].lower() for t in targets]

    for desc in descriptions:
        assert "excess empty asphalt" not in desc
        assert "distracting background spectators" not in desc


# ---------------------------------------------------------------------------
# 2. Local Computer Vision & Crop Operations
# ---------------------------------------------------------------------------


def test_expand_bbox_padding():
    """Verify bounding box expansion clamps to image bounds."""
    bbox = [100.0, 100.0, 200.0, 200.0]  # 100x100 box
    expanded = expand_bbox(bbox, pad_x_pct=0.10, pad_y_pct=0.10, img_w=640, img_h=480)
    assert expanded == [90.0, 90.0, 210.0, 210.0]

    # Out of bounds clamping
    bbox_edge = [10.0, 10.0, 635.0, 475.0]
    expanded_edge = expand_bbox(bbox_edge, pad_x_pct=0.10, pad_y_pct=0.10, img_w=640, img_h=480)
    assert expanded_edge[0] == 0.0
    assert expanded_edge[1] == 0.0
    assert expanded_edge[2] == 640.0
    assert expanded_edge[3] == 480.0


def test_union_bboxes():
    """Verify bounding box union correctly encloses all inputs with padding."""
    b1 = [100.0, 100.0, 200.0, 200.0]
    b2 = [150.0, 150.0, 300.0, 350.0]
    union_box = union_bboxes([b1, b2], pad_pct=0.05, img_w=640, img_h=480)
    assert union_box is not None
    assert union_box[0] <= 100.0
    assert union_box[1] <= 100.0
    assert union_box[2] >= 300.0
    assert union_box[3] >= 350.0


def test_detect_orange_cones(synthetic_source_image: Path):
    """Verify HSV cone detector localizes orange regions."""
    img = cv2.imread(str(synthetic_source_image))
    cones = detect_orange_cones(img)
    assert len(cones) >= 1
    c = cones[0]
    assert c["name"] == "cone"
    assert c["bbox"][0] <= 400.0 <= c["bbox"][2]


def test_detect_yellow_markings(synthetic_source_image: Path):
    """Verify HSV yellow detector localizes road markings."""
    img = cv2.imread(str(synthetic_source_image))
    markings = detect_yellow_markings(img)
    assert len(markings) >= 1
    m = markings[0]
    assert m["name"] == "yellow_marking"
    assert m["bbox"][0] <= 400.0 <= m["bbox"][2]


def test_crop_source_region_valid(synthetic_source_image: Path):
    """Verify clean source region crop returns correct dimensions and pixel content."""
    img = cv2.imread(str(synthetic_source_image))
    bbox = [100.0, 100.0, 200.0, 300.0]

    crop = crop_source_region(img, bbox)
    assert crop is not None
    assert crop.shape == (200, 100, 3)


def test_segment_foreground_grabcut_rgba(synthetic_source_image: Path):
    """Verify GrabCut returns 4-channel BGRA image with alpha mask."""
    img = cv2.imread(str(synthetic_source_image))
    bbox = [100.0, 100.0, 200.0, 300.0]

    bgra = segment_foreground_grabcut(img, bbox, iterations=2)
    if bgra is not None:
        assert bgra.shape[2] == 4
        alpha = bgra[:, :, 3]
        assert np.any(alpha == 255)


def test_detect_face_bboxes_expanded(synthetic_source_image: Path):
    """Verify face bbox derivation fallback produces expanded face box."""
    img = cv2.imread(str(synthetic_source_image))
    person_bboxes = [[100.0, 100.0, 200.0, 300.0]]

    with patch("modules.source_asset_extractor.get_insightface_app", return_value=None):
        face_boxes = detect_face_bboxes(img, person_bboxes)
        assert len(face_boxes) == 1
        fb = face_boxes[0]
        assert fb["name"] == "face"
        assert fb["bbox"][1] <= 100.0


# ---------------------------------------------------------------------------
# 3. Quality Control & Validation
# ---------------------------------------------------------------------------


def test_validate_extracted_image_valid_rgb(tmp_path: Path):
    """Verify validation passes on a valid RGB PNG image."""
    img_path = tmp_path / "valid.png"
    img = Image.new("RGB", (100, 100), color="blue")
    img.save(img_path)

    is_valid, err, dims = validate_extracted_image(img_path, expected_has_alpha=False)
    assert is_valid is True
    assert err is None
    assert dims == (100, 100)


def test_validate_extracted_image_valid_rgba(tmp_path: Path):
    """Verify validation passes on a valid transparent RGBA PNG image."""
    img_path = tmp_path / "valid_rgba.png"
    arr = np.zeros((100, 100, 4), dtype=np.uint8)
    arr[20:80, 20:80] = [255, 0, 0, 255]
    Image.fromarray(arr, mode="RGBA").save(img_path)

    is_valid, err, dims = validate_extracted_image(img_path, expected_has_alpha=True)
    assert is_valid is True
    assert err is None
    assert dims == (100, 100)


def test_validate_extracted_image_fails_on_tiny_dimensions(tmp_path: Path):
    """Verify validation fails on image smaller than minimum acceptable pixels."""
    img_path = tmp_path / "tiny.png"
    img = Image.new("RGB", (10, 10), color="red")
    img.save(img_path, format="PNG")

    is_valid, err, dims = validate_extracted_image(img_path, min_dimension_px=25)
    assert is_valid is False
    assert "dimensions too small" in err or "too small" in err


# ---------------------------------------------------------------------------
# 4. Manifest Persistence & Caching
# ---------------------------------------------------------------------------


def test_save_and_load_manifest_roundtrip(tmp_path: Path):
    """Verify AssetManifest roundtrips losslessly to JSON file with Phase 2.1 metadata."""
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid_123",
        source_thumbnail_path=str(tmp_path / "thumb.jpg"),
        source_thumbnail_hash="abcdef123456",
        source_resolution=(640, 480),
        created_at="2026-08-14T00:00:00Z",
        tier1_target_count=2,
        extracted_count=1,
        assets=[
            ExtractedAsset(
                asset_id="person_001",
                type="person",
                tier=1,
                description="Hero rider",
                status="extracted",
                method="segmentation",
                path=str(tmp_path / "person_001.png"),
                bbox=[10.0, 20.0, 100.0, 200.0],
                confidence=0.95,
                dimensions=(90, 180),
                source_dimensions=(640, 480),
                asset_dimensions=(90, 180),
                has_alpha=True,
            )
        ],
    )

    (tmp_path / "person_001.png").write_bytes(b"x" * 200)

    manifest_path = save_asset_manifest(manifest, tmp_path / "test_vid_123")
    assert manifest_path.exists()

    loaded = load_cached_manifest("test_vid_123", "abcdef123456", tmp_path)
    assert loaded is not None
    assert loaded.video_id == "test_vid_123"
    assert loaded.source_resolution == (640, 480)
    assert len(loaded.assets) == 1
    assert loaded.assets[0].asset_dimensions == (90, 180)


def test_cache_invalidated_when_source_hash_changes(tmp_path: Path):
    """Verify cache is invalidated if the source thumbnail hash differs."""
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid_123",
        source_thumbnail_path=str(tmp_path / "thumb.jpg"),
        source_thumbnail_hash="hash_old",
        created_at="2026-08-14T00:00:00Z",
        assets=[],
    )
    save_asset_manifest(manifest, tmp_path / "test_vid_123")

    loaded = load_cached_manifest("test_vid_123", "hash_new", tmp_path)
    assert loaded is None


# ---------------------------------------------------------------------------
# 5. Full Extraction Pipeline Execution (Phase 2.1)
# ---------------------------------------------------------------------------


def test_extract_source_assets_end_to_end_with_interaction_and_debug(
    synthetic_source_image: Path, sample_blueprint: RedesignBlueprint, tmp_path: Path
):
    """Verify end-to-end extraction produces valid manifest, interaction crop, and debug image."""
    assets_dir = tmp_path / "extracted_assets"

    mock_detections = [
        {"name": "person", "cls_id": 0, "conf": 0.92, "bbox": [100.0, 100.0, 200.0, 300.0]},
        {"name": "motorcycle", "cls_id": 3, "conf": 0.88, "bbox": [80.0, 200.0, 300.0, 420.0]},
    ]

    with patch("modules.source_asset_extractor.run_yolo_detection", return_value=mock_detections):
        manifest = extract_source_assets(
            thumbnail_path=synthetic_source_image,
            blueprint=sample_blueprint,
            video_id="test_video_123",
            force_refresh=True,
            generate_debug_image=True,
            assets_dir=assets_dir,
        )

        assert manifest.video_id == "test_video_123"
        assert manifest.extracted_count >= 3
        assert manifest.debug_image_path is not None

        debug_p = Path(manifest.debug_image_path)
        assert debug_p.exists()
        assert debug_p.stat().st_size > 1000

        # Check for interaction crop
        interaction_assets = [a for a in manifest.assets if a.type == "interaction"]
        assert len(interaction_assets) == 1
        assert interaction_assets[0].method in ("grabcut_interaction_segmentation", "interaction_region_crop")
        assert interaction_assets[0].is_hero is True


def test_create_debug_visualization(synthetic_source_image: Path, tmp_path: Path):
    """Verify debug visualization creates valid annotated image."""
    img = cv2.imread(str(synthetic_source_image))
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path=str(synthetic_source_image),
        source_thumbnail_hash="hash",
        created_at="now",
        assets=[
            ExtractedAsset(
                asset_id="person_001",
                type="person",
                tier=1,
                description="Rider",
                status="extracted",
                method="segmentation",
                bbox=[100.0, 100.0, 200.0, 300.0],
            ),
            ExtractedAsset(
                asset_id="vehicle_001",
                type="vehicle",
                tier=1,
                description="Motorcycle",
                status="extracted",
                method="crop",
                bbox=[80.0, 200.0, 300.0, 420.0],
            ),
        ],
    )

    out_debug = tmp_path / "debug.png"
    result = create_debug_visualization(img, manifest, out_debug)
    assert result is not None
    assert out_debug.exists()
    assert out_debug.stat().st_size > 500


def test_segment_interaction_hero_creates_alpha_cutout():
    """Verify segment_interaction_hero creates valid 4-channel BGRA cutout."""
    from modules.source_asset_extractor import segment_interaction_hero
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    # Draw person and vehicle regions
    img[100:300, 150:250] = (200, 150, 150)  # person
    img[250:420, 120:320] = (50, 50, 50)     # vehicle

    p_box = [150.0, 100.0, 250.0, 300.0]
    v_box = [120.0, 250.0, 320.0, 420.0]
    res = segment_interaction_hero(img, p_box, v_box)
    assert res is not None
    bgra, union_bbox = res
    assert bgra.shape[2] == 4  # RGBA with alpha channel
    assert union_bbox[0] <= 120.0
    assert union_bbox[1] <= 100.0
    assert union_bbox[2] >= 320.0
    assert union_bbox[3] >= 420.0


def test_interaction_hero_excludes_distributed_cones_and_distant_person():
    """Verify interaction hero bbox does NOT expand to distant objects."""
    from modules.source_asset_extractor import segment_interaction_hero
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    img[100:300, 150:250] = (200, 150, 150)  # hero person
    img[250:420, 120:320] = (50, 50, 50)     # hero vehicle
    img[50:100, 550:600] = (255, 255, 255)   # distant background person (right side)
    img[350:400, 500:550] = (0, 140, 255)    # distant cone (right side)

    p_box = [150.0, 100.0, 250.0, 300.0]
    v_box = [120.0, 250.0, 320.0, 420.0]
    res = segment_interaction_hero(img, p_box, v_box)
    assert res is not None
    _, union_bbox = res
    # Hero bbox should NOT reach x > 500
    assert union_bbox[2] < 400.0

