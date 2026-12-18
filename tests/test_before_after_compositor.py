"""
test_before_after_compositor.py
================================

Phase N.4 — Comprehensive Unit Tests for Before/After Thumbnail Compositor Module.

Validates geometry, panel borders, typography labels, aspect ratio preservation,
source integrity, error handling, output paths, and deterministic generation.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import pytest
from PIL import Image, ImageDraw, ImageEnhance

from modules.before_after_compositor import _crop_to_fit, compose_before_after, validate_distinct_thumbnail
from modules.config import DEFAULT_REFERENCE_TEMPLATE_PATH


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_original_img(tmp_path: Path) -> Path:
    """Create a sample 1920x1080 Red original thumbnail."""
    path = tmp_path / "orig_video123.jpg"
    img = Image.new("RGB", (1920, 1080), color=(220, 50, 50))
    img.save(path, format="JPEG")
    return path


@pytest.fixture
def tmp_generated_img(tmp_path: Path) -> Path:
    """Create a sample 1280x720 Green final generated thumbnail."""
    path = tmp_path / "gen_video123.png"
    img = Image.new("RGB", (1280, 720), color=(50, 220, 50))
    img.save(path, format="PNG")
    return path


@pytest.fixture
def tmp_corrupt_img(tmp_path: Path) -> Path:
    """Create a corrupt image file."""
    path = tmp_path / "corrupt.jpg"
    path.write_bytes(b"NOT_AN_IMAGE_PAYLOAD_123456789")
    return path


# ---------------------------------------------------------------------------
# Unit Tests
# ---------------------------------------------------------------------------

def test_01_output_is_exactly_1280x720_png(tmp_original_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """1. Verify output composite is exactly 1280x720 PNG."""
    out_file = compose_before_after(
        original_thumbnail_path=tmp_original_img,
        generated_thumbnail_path=tmp_generated_img,
        video_id="test_vid_01",
        output_dir=tmp_path,
        force_refresh=True,
    )

    assert out_file.exists()
    assert out_file.suffix.lower() == ".png"

    with Image.open(out_file) as img:
        assert img.size == (1280, 720)
        assert img.mode == "RGB"


def test_02_left_and_right_panel_geometry(tmp_original_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """2 & 3. Verify left and right panels contain expected colors and geometry."""
    out_file = compose_before_after(
        original_thumbnail_path=tmp_original_img,
        generated_thumbnail_path=tmp_generated_img,
        video_id="test_vid_02",
        output_dir=tmp_path,
        force_refresh=True,
    )

    with Image.open(out_file) as img:
        # Left Panel (Original: Red - 220, 50, 50) at center (x=320, y=300)
        left_pixel = img.getpixel((320, 300))
        assert left_pixel[0] > 180 and left_pixel[1] < 100  # Dominantly Red

        # Right Panel (Generated: Green - 50, 220, 50) at center (x=960, y=300)
        right_pixel = img.getpixel((960, 300))
        assert right_pixel[1] > 180 and right_pixel[0] < 100  # Dominantly Green

        # Background outside panels (x=10, y=10) should be White
        bg_pixel = img.getpixel((10, 10))
        assert bg_pixel == (255, 255, 255)


def test_03_labels_and_borders_rendered(tmp_original_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """6, 7, 8, 9. Verify BEFORE and AFTER labels and panel borders are rendered below panels."""
    out_file = compose_before_after(
        original_thumbnail_path=tmp_original_img,
        generated_thumbnail_path=tmp_generated_img,
        video_id="test_vid_03",
        output_dir=tmp_path,
        force_refresh=True,
    )

    with Image.open(out_file) as img:
        # Check label region below left panel (y=538..580, x=220..380) contains non-white text pixels
        left_label_area = [img.getpixel((x, y)) for y in range(540, 570) for x in range(220, 380)]
        has_non_white_left = any(p != (255, 255, 255) for p in left_label_area)
        assert has_non_white_left

        # Check label region below right panel (y=538..580, x=890..1030)
        right_label_area = [img.getpixel((x, y)) for y in range(540, 570) for x in range(890, 1030)]
        has_non_white_right = any(p != (255, 255, 255) for p in right_label_area)
        assert has_non_white_right

        # Check border line of left panel (x=20, y=154)
        border_pixel = img.getpixel((20, 154))
        assert border_pixel != (255, 255, 255)


def test_04_center_crop_fit_preserves_aspect_ratio():
    """10 & 11. Verify _crop_to_fit crops without stretching."""
    src = Image.new("RGB", (1000, 500), color=(100, 100, 100))  # 2:1 aspect
    fitted = _crop_to_fit(src, (600, 352))  # ~16:9 aspect
    assert fitted.size == (600, 352)

    src_tall = Image.new("RGB", (500, 1000), color=(100, 100, 100))  # 1:2 aspect
    fitted_tall = _crop_to_fit(src_tall, (600, 352))
    assert fitted_tall.size == (600, 352)


def test_05_missing_original_thumbnail_raises_error(tmp_generated_img: Path, tmp_path: Path):
    """12. Verify missing original thumbnail raises FileNotFoundError."""
    missing_path = tmp_path / "non_existent_orig.jpg"
    with pytest.raises(FileNotFoundError, match="Original thumbnail does not exist"):
        compose_before_after(
            original_thumbnail_path=missing_path,
            generated_thumbnail_path=tmp_generated_img,
            video_id="test_err_01",
            output_dir=tmp_path,
        )


def test_06_missing_generated_thumbnail_raises_error(tmp_original_img: Path, tmp_path: Path):
    """13. Verify missing generated thumbnail raises FileNotFoundError."""
    missing_path = tmp_path / "non_existent_gen.png"
    with pytest.raises(FileNotFoundError, match="Generated thumbnail does not exist"):
        compose_before_after(
            original_thumbnail_path=tmp_original_img,
            generated_thumbnail_path=missing_path,
            video_id="test_err_02",
            output_dir=tmp_path,
        )


def test_07_missing_reference_template_raises_error(tmp_original_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """14. Verify missing reference template raises FileNotFoundError when explicitly specified."""
    missing_ref = tmp_path / "non_existent_template.png"
    with pytest.raises(FileNotFoundError, match="Reference template does not exist"):
        compose_before_after(
            original_thumbnail_path=tmp_original_img,
            generated_thumbnail_path=tmp_generated_img,
            video_id="test_err_03",
            output_dir=tmp_path,
            reference_template_path=missing_ref,
        )


def test_08_corrupt_input_raises_error(tmp_corrupt_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """15. Verify corrupt input file raises IOError."""
    with pytest.raises(IOError, match="Failed to open original thumbnail"):
        compose_before_after(
            original_thumbnail_path=tmp_corrupt_img,
            generated_thumbnail_path=tmp_generated_img,
            video_id="test_err_04",
            output_dir=tmp_path,
        )


def test_09_source_and_reference_integrity_preserved(tmp_original_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """17 & 18. Verify source images and reference template remain 100% untouched."""
    orig_hash = hashlib.sha256(tmp_original_img.read_bytes()).hexdigest()
    gen_hash = hashlib.sha256(tmp_generated_img.read_bytes()).hexdigest()

    ref_hash = None
    if DEFAULT_REFERENCE_TEMPLATE_PATH.exists():
        ref_hash = hashlib.sha256(DEFAULT_REFERENCE_TEMPLATE_PATH.read_bytes()).hexdigest()

    compose_before_after(
        original_thumbnail_path=tmp_original_img,
        generated_thumbnail_path=tmp_generated_img,
        video_id="test_integrity_01",
        output_dir=tmp_path,
        force_refresh=True,
    )

    assert hashlib.sha256(tmp_original_img.read_bytes()).hexdigest() == orig_hash
    assert hashlib.sha256(tmp_generated_img.read_bytes()).hexdigest() == gen_hash

    if ref_hash and DEFAULT_REFERENCE_TEMPLATE_PATH.exists():
        assert hashlib.sha256(DEFAULT_REFERENCE_TEMPLATE_PATH.read_bytes()).hexdigest() == ref_hash


def test_10_output_filename_contains_video_id(tmp_original_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """19. Verify output filename contains the video ID."""
    vid = "Ey_SfwEZPR0"
    out_file = compose_before_after(
        original_thumbnail_path=tmp_original_img,
        generated_thumbnail_path=tmp_generated_img,
        video_id=vid,
        output_dir=tmp_path,
        force_refresh=True,
    )
    assert out_file.name == f"{vid}_before_after.png"


def test_11_composition_is_deterministic(tmp_original_img: Path, tmp_generated_img: Path, tmp_path: Path):
    """20. Verify output composition is 100% deterministic."""
    out1 = compose_before_after(
        original_thumbnail_path=tmp_original_img,
        generated_thumbnail_path=tmp_generated_img,
        video_id="test_det_01",
        output_dir=tmp_path / "run1",
        force_refresh=True,
    )

    out2 = compose_before_after(
        original_thumbnail_path=tmp_original_img,
        generated_thumbnail_path=tmp_generated_img,
        video_id="test_det_01",
        output_dir=tmp_path / "run2",
        force_refresh=True,
    )

    hash1 = hashlib.sha256(out1.read_bytes()).hexdigest()
    hash2 = hashlib.sha256(out2.read_bytes()).hexdigest()
    assert hash1 == hash2


def test_distinct_thumbnail_rejects_a_recolored_copy_and_accepts_a_different_layout(tmp_path):
    original = Image.new("RGB", (480, 270), "#183047")
    draw = ImageDraw.Draw(original)
    draw.ellipse((10, 20, 200, 250), fill="#ffc974")
    draw.rectangle((244, 44, 465, 94), fill="#f3f3f3")
    draw.rectangle((318, 138, 468, 220), fill="#4bb884")
    source = tmp_path / "original.jpg"
    original.save(source)
    generated = tmp_path / "generated.png"
    recolored = ImageEnhance.Brightness(original).enhance(1.2)
    ImageDraw.Draw(recolored).rectangle((450, 250, 475, 268), fill="white")
    recolored.resize((960, 540)).save(generated)

    with pytest.raises(ValueError, match="too similar to the original"):
        validate_distinct_thumbnail(source, generated)

    original.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(generated)
    validate_distinct_thumbnail(source, generated)
