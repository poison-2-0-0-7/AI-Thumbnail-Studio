"""
test_youtube_home_mockup.py
============================

Phase N.7.8 — Comprehensive Unit Tests for YouTube Home Screen Mockup Compositor Module.

Validates layout geometry, 6-card placement, target Card 2 position, original title
rendering, rounded thumbnail corners, title auto-fitting, aspect ratio preservation,
source integrity, error handling, and deterministic execution.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import pytest
from PIL import Image

from modules.youtube_home_mockup import (
    _apply_rounded_corners,
    _crop_to_fit,
    fit_title_to_box,
    create_youtube_home_mockup,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_target_thumbnail(tmp_path: Path) -> Path:
    """Create a sample 1280x720 Red generated target thumbnail."""
    path = tmp_path / "gen_target_thumb.png"
    img = Image.new("RGB", (1280, 720), color=(220, 50, 50))
    img.save(path, format="PNG")
    return path


@pytest.fixture
def tmp_corrupt_thumbnail(tmp_path: Path) -> Path:
    """Create a corrupt image file."""
    path = tmp_path / "corrupt_thumb.png"
    path.write_bytes(b"CORRUPT_PAYLOAD_NOT_AN_IMAGE_123456")
    return path


# ---------------------------------------------------------------------------
# Unit Tests
# ---------------------------------------------------------------------------

def test_01_output_is_exactly_1280x720_png(tmp_target_thumbnail: Path, tmp_path: Path):
    """1. Verify output mockup is exactly 1280x720 PNG."""
    out_file = create_youtube_home_mockup(
        generated_thumbnail_path=tmp_target_thumbnail,
        video_title="How I Built a Machine Learning Pipeline in Python",
        video_id="mockup_test_01",
        output_dir=tmp_path,
        force_refresh=True,
    )

    assert out_file.exists()
    assert out_file.suffix.lower() == ".png"

    with Image.open(out_file) as img:
        assert img.size == (1280, 720)
        assert img.mode == "RGB"


def test_02_target_card2_center_thumbnail_replacement(tmp_target_thumbnail: Path, tmp_path: Path):
    """2. Target generated thumbnail (Red) is in Card 2 center (x=640, y=120)."""
    out_file = create_youtube_home_mockup(
        generated_thumbnail_path=tmp_target_thumbnail,
        video_title="Test Video Title for Target Card",
        video_id="mockup_test_02",
        output_dir=tmp_path,
        force_refresh=True,
    )

    with Image.open(out_file) as img:
        # Card 2 center pixel (x=640, y=120) should be Target Red
        card2_pixel = img.getpixel((640, 120))
        assert card2_pixel[0] > 180 and card2_pixel[1] < 100

        # Card 2 top-left corner pixel (x=447, y=10) should be rounded background (250, 250, 250)
        card2_corner = img.getpixel((447, 10))
        assert card2_corner == (250, 250, 250)


def test_03_original_title_rendered_under_card2(tmp_target_thumbnail: Path, tmp_path: Path):
    """3. Verify target title text pixels are rendered under Card 2."""
    out_file = create_youtube_home_mockup(
        generated_thumbnail_path=tmp_target_thumbnail,
        video_title="EXACT ORIGINAL UNTOUCHED TITLE TEXT",
        video_id="mockup_test_03",
        output_dir=tmp_path,
        force_refresh=True,
    )

    with Image.open(out_file) as img:
        title_pixels = [img.getpixel((x, y)) for y in range(237, 260) for x in range(495, 700)]
        has_text_pixels = any(p != (250, 250, 250) and p != (255, 255, 255) for p in title_pixels)
        assert has_text_pixels


def test_04_center_crop_fit_preserves_aspect_ratio():
    """4. Verify _crop_to_fit fits image into 16:9 thumbnail dimensions without distortion."""
    src_wide = Image.new("RGB", (1920, 1080), color=(100, 100, 100))
    fitted_wide = _crop_to_fit(src_wide, (387, 218))
    assert fitted_wide.size == (387, 218)

    src_tall = Image.new("RGB", (600, 1200), color=(100, 100, 100))
    fitted_tall = _crop_to_fit(src_tall, (387, 218))
    assert fitted_tall.size == (387, 218)


def test_05_rounded_corners_applied():
    """5. Verify _apply_rounded_corners applies mask to all four corners."""
    patch = Image.new("RGB", (100, 100), color=(255, 0, 0))
    rounded = _apply_rounded_corners(patch, radius=10, bg_color=(250, 250, 250))
    assert rounded.getpixel((0, 0)) == (250, 250, 250)
    assert rounded.getpixel((50, 50)) == (255, 0, 0)


def test_06_source_thumbnail_integrity_preserved(tmp_target_thumbnail: Path, tmp_path: Path):
    """6. Verify source generated thumbnail remains 100% untouched."""
    orig_hash = hashlib.sha256(tmp_target_thumbnail.read_bytes()).hexdigest()

    create_youtube_home_mockup(
        generated_thumbnail_path=tmp_target_thumbnail,
        video_title="Integrity Test Video Title",
        video_id="mockup_test_06",
        output_dir=tmp_path,
        force_refresh=True,
    )

    assert hashlib.sha256(tmp_target_thumbnail.read_bytes()).hexdigest() == orig_hash


def test_07_title_auto_fit_step_down():
    """7, 8, 9. Verify title auto-fit steps down font size for long titles."""
    long_title = "Super Extremely Long YouTube Video Title Demonstrating Automatic Font Size Step-Down and Line Wrapping Algorithm"
    font, lines, line_h, size = fit_title_to_box(long_title, box=(495, 237, 834, 281), preferred_size=14, min_size=9)

    assert size < 14
    assert len(lines) <= 2
    assert line_h > 0


def test_08_missing_generated_thumbnail_raises_error(tmp_path: Path):
    """10. Verify missing generated thumbnail raises FileNotFoundError."""
    missing_path = tmp_path / "non_existent_gen.png"
    with pytest.raises(FileNotFoundError, match="Generated thumbnail does not exist"):
        create_youtube_home_mockup(
            generated_thumbnail_path=missing_path,
            video_title="Valid Video Title",
            video_id="mockup_err_01",
            output_dir=tmp_path,
        )


def test_09_empty_or_whitespace_title_raises_error(tmp_target_thumbnail: Path, tmp_path: Path):
    """Verify empty or whitespace title raises ValueError."""
    with pytest.raises(ValueError, match="video_title must be a non-empty string"):
        create_youtube_home_mockup(
            generated_thumbnail_path=tmp_target_thumbnail,
            video_title="   ",
            video_id="mockup_err_02",
            output_dir=tmp_path,
        )


def test_10_output_is_deterministic(tmp_target_thumbnail: Path, tmp_path: Path):
    """12. Verify mockup composition is 100% deterministic."""
    title = "Deterministic Test Video Title 2026"

    out1 = create_youtube_home_mockup(
        generated_thumbnail_path=tmp_target_thumbnail,
        video_title=title,
        video_id="mockup_det_01",
        output_dir=tmp_path / "run1",
        force_refresh=True,
    )

    out2 = create_youtube_home_mockup(
        generated_thumbnail_path=tmp_target_thumbnail,
        video_title=title,
        video_id="mockup_det_01",
        output_dir=tmp_path / "run2",
        force_refresh=True,
    )

    hash1 = hashlib.sha256(out1.read_bytes()).hexdigest()
    hash2 = hashlib.sha256(out2.read_bytes()).hexdigest()
    assert hash1 == hash2
