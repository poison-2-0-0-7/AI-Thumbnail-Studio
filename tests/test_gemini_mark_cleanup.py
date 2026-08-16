"""
Unit tests for modules/gemini_mark_cleanup.py
"""

from pathlib import Path
import cv2
import numpy as np
import pytest

from modules.gemini_mark_cleanup import (
    BoundingBox,
    GeminiMarkCleanupResult,
    cleanup_gemini_mark,
    detect_gemini_mark,
)


def test_01_valid_thumbnail_cleanup(tmp_path: Path):
    """Test 1-9: Valid thumbnail processing, detection, mask, inpainting, dimensions, file isolation."""
    src_img_path = Path("data/generated_thumbnails/Ey_SfwEZPR0.png")
    if not src_img_path.exists():
        pytest.skip(f"Test image {src_img_path} not found")

    out_img_path = tmp_path / "cleaned_Ey_SfwEZPR0.png"
    src_bytes_before = src_img_path.read_bytes()

    res = cleanup_gemini_mark(input_path=src_img_path, output_path=out_img_path)

    # 1. Success flag
    assert res.success is True
    assert res.stage == "COMPLETED"
    assert res.validation_status == "PASSED"

    # 2. Mark & Mask
    assert res.mark_detected is True
    assert res.mask_generated is True
    assert res.bounding_box is not None
    assert res.bounding_box.width > 0
    assert res.bounding_box.height > 0
    assert res.mask_percentage < 2.0  # Tight mask < 2% of total image

    # 3. Output existence & size preservation
    assert out_img_path.exists()
    out_img = cv2.imread(str(out_img_path))
    assert out_img is not None
    assert out_img.shape == (720, 1280, 3)

    # 4. Input file completely unchanged
    assert src_img_path.read_bytes() == src_bytes_before


def test_02_missing_input_file_handling(tmp_path: Path):
    """Test 10-11: Missing input file returns clean structured error."""
    missing_path = tmp_path / "non_existent.png"
    out_path = tmp_path / "out.png"

    res = cleanup_gemini_mark(input_path=missing_path, output_path=out_path)

    assert res.success is False
    assert res.stage == "FILE_READ"
    assert res.validation_status == "FAILED"
    assert "not found" in (res.error_message or "").lower()
    assert not out_path.exists()


def test_03_corrupt_image_handling(tmp_path: Path):
    """Test 12: Corrupt image file returns clean structured error."""
    corrupt_path = tmp_path / "corrupt.png"
    corrupt_path.write_bytes(b"NOT_AN_IMAGE_PAYLOAD_12345")
    out_path = tmp_path / "out.png"

    res = cleanup_gemini_mark(input_path=corrupt_path, output_path=out_path)

    assert res.success is False
    assert res.stage == "IMAGE_DECODE"
    assert res.validation_status == "FAILED"
    assert "failed to decode" in (res.error_message or "").lower()
    assert not out_path.exists()


def test_04_same_input_output_path_rejection(tmp_path: Path):
    """Test 13: Passing output_path equal to input_path is rejected to protect source file."""
    src_path = tmp_path / "test_input.png"
    src_path.write_bytes(b"DUMMY_DATA")

    res = cleanup_gemini_mark(input_path=src_path, output_path=src_path)

    assert res.success is False
    assert res.stage == "FILE_WRITE"
    assert res.validation_status == "FAILED"
    assert "identical" in (res.error_message or "").lower()


def test_05_oversized_mask_rejection(tmp_path: Path):
    """Test 14-15: Oversized mask (>5%) is rejected by safety validation."""
    img_bgr = np.zeros((720, 1280, 3), dtype=np.uint8)
    img_path = tmp_path / "solid.png"
    cv2.imwrite(str(img_path), img_bgr)

    # Patch detect_gemini_mark to simulate an oversized mask (10% of image area)
    oversized_mask = np.zeros((720, 1280), dtype=np.uint8)
    oversized_mask[0:360, 0:360] = 255  # ~14% area
    fake_bbox = BoundingBox(x=0, y=0, width=360, height=360)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(
            "modules.gemini_mark_cleanup.detect_gemini_mark",
            lambda img: (True, oversized_mask, fake_bbox, 0.001, ""),
        )
        res = cleanup_gemini_mark(input_path=img_path, output_path=tmp_path / "out.png")

        assert res.success is False
        assert res.stage == "MASK_VALIDATION"
        assert "oversized" in (res.error_message or "").lower()


def test_06_unmasked_pixels_untouched_safety(tmp_path: Path):
    """Test 16: Unmasked pixels outside corner region remain 100% untouched."""
    src_img_path = Path("data/generated_thumbnails/Ey_SfwEZPR0.png")
    if not src_img_path.exists():
        pytest.skip(f"Test image {src_img_path} not found")

    out_img_path = tmp_path / "cleaned_safety.png"
    res = cleanup_gemini_mark(input_path=src_img_path, output_path=out_img_path)

    assert res.success is True
    orig_bgr = cv2.imread(str(src_img_path))
    cleaned_bgr = cv2.imread(str(out_img_path))

    # Load mask generated during detection
    _, mask, _, _, _ = detect_gemini_mark(orig_bgr)
    unmasked = cv2.bitwise_not(mask)

    diff_outside = cv2.bitwise_and(cv2.absdiff(orig_bgr, cleaned_bgr), cv2.absdiff(orig_bgr, cleaned_bgr), mask=unmasked)
    assert np.max(diff_outside) == 0  # Zero pixel difference outside mask


def test_07_deterministic_behavior(tmp_path: Path):
    """Test 17-19: Cleanup is deterministic and fast across multiple runs."""
    src_img_path = Path("data/generated_thumbnails/Ey_SfwEZPR0.png")
    if not src_img_path.exists():
        pytest.skip(f"Test image {src_img_path} not found")

    out1 = tmp_path / "clean_run1.png"
    out2 = tmp_path / "clean_run2.png"

    res1 = cleanup_gemini_mark(input_path=src_img_path, output_path=out1)
    res2 = cleanup_gemini_mark(input_path=src_img_path, output_path=out2)

    assert res1.success is True and res2.success is True
    assert out1.read_bytes() == out2.read_bytes()  # Bit-exact deterministic output
    assert res1.total_time_s < 0.20  # Under 200ms


def test_08_multi_image_validation(tmp_path: Path):
    """Test multi-image validation across all 6 existing thumbnails in data/generated_thumbnails."""
    gen_dir = Path("data/generated_thumbnails")
    if not gen_dir.exists():
        pytest.skip("data/generated_thumbnails directory not found")

    thumbnails = list(gen_dir.glob("*.png"))
    if not thumbnails:
        pytest.skip("No thumbnail images found in data/generated_thumbnails")

    for thumb_path in thumbnails:
        out_p = tmp_path / f"cleaned_{thumb_path.name}"
        res = cleanup_gemini_mark(input_path=thumb_path, output_path=out_p)

        assert res.success is True, f"Cleanup failed for {thumb_path.name}: {res.error_message}"
        assert res.mark_detected is True
        assert res.mask_percentage < 2.0
        assert out_p.exists()
        assert out_p.stat().st_size > 1000
