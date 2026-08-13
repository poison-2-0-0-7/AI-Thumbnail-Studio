"""
test_gemini_browser.py
======================

Unit tests for the Gemini Web App browser automation module (modules/gemini_browser_automation.py).
All browser / Playwright interactions are mocked for fast, offline, deterministic testing.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.gemini_browser_automation import (
    capture_debug_snapshot,
    ensure_authenticated,
    generate_thumbnail_via_gemini_web,
    insert_prompt_and_submit,
    upload_thumbnail,
    validate_downloaded_image,
)
from modules.models import GeminiPromptPackage


@pytest.fixture
def valid_test_image(tmp_path: Path) -> Path:
    """Create a temporary valid PNG image."""
    img_path = tmp_path / "test_thumb.png"
    img = Image.new("RGB", (1280, 720), color=(50, 100, 150))
    img.save(img_path, format="PNG")
    return img_path


@pytest.fixture
def sample_prompt_package(tmp_path: Path, valid_test_image: Path) -> Path:
    """Create a temporary prompt package JSON file."""
    pkg_path = tmp_path / "Ey_SfwEZPR0.json"
    pkg = GeminiPromptPackage(
        video_id="Ey_SfwEZPR0",
        thumbnail_path=str(valid_test_image),
        video_title="Bike license trial nepal",
        model="qwen3-vl:8b-instruct",
        prompt_version="v4",
        gemini_prompt="Photorealistic YouTube thumbnail of a bike trial in Nepal with bold typography.",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    return pkg_path


# ---------------------------------------------------------------------------
# Image Validation Tests
# ---------------------------------------------------------------------------


def test_validate_downloaded_image_success(valid_test_image: Path):
    """Verify validation passes for valid dimensions and file size."""
    is_valid, msg = validate_downloaded_image(valid_test_image, min_size_bytes=100)
    assert is_valid is True
    assert "Valid PNG (1280x720" in msg


def test_validate_downloaded_image_nonexistent(tmp_path: Path):
    """Verify validation fails for missing file."""
    is_valid, msg = validate_downloaded_image(tmp_path / "nonexistent.png")
    assert is_valid is False
    assert "does not exist" in msg


def test_validate_downloaded_image_too_small(tmp_path: Path):
    """Verify validation fails for empty/under-sized file."""
    small_file = tmp_path / "small.png"
    small_file.write_bytes(b"123")
    is_valid, msg = validate_downloaded_image(small_file, min_size_bytes=1000)
    assert is_valid is False
    assert "too small" in msg


def test_validate_downloaded_image_corrupt(tmp_path: Path):
    """Verify validation fails for non-image binary junk."""
    corrupt_file = tmp_path / "corrupt.png"
    corrupt_file.write_bytes(b"A" * 20000)
    is_valid, msg = validate_downloaded_image(corrupt_file, min_size_bytes=100)
    assert is_valid is False
    assert "not a valid recognized image format" in msg


# ---------------------------------------------------------------------------
# Authentication Check Tests
# ---------------------------------------------------------------------------


def test_ensure_authenticated_already_logged_in():
    """Verify ensure_authenticated returns True immediately when user is logged in."""
    mock_page = MagicMock()
    mock_page.url = "https://gemini.google.com/app"

    def mock_locator(sel: str):
        loc = MagicMock()
        # Signed out selectors return False
        if "signed-out" in sel or "Sign in" in sel or "default-user" in sel or "accounts.google.com" in sel:
            loc.first.is_visible.return_value = False
        # Logged in selector returns True
        elif "Google Account" in sel:
            loc.first.is_visible.return_value = True
        else:
            loc.first.is_visible.return_value = False
        return loc

    mock_page.locator.side_effect = mock_locator
    assert ensure_authenticated(mock_page, login_timeout_seconds=5) is True


def test_ensure_authenticated_timeout():
    """Verify ensure_authenticated returns False on timeout if never logged in."""
    mock_page = MagicMock()
    mock_page.url = "https://gemini.google.com/app"
    mock_locator = MagicMock()
    mock_locator.first.is_visible.return_value = False
    mock_page.locator.return_value = mock_locator

    assert ensure_authenticated(mock_page, login_timeout_seconds=0.1) is False


# ---------------------------------------------------------------------------
# Upload and Prompt Submission Tests
# ---------------------------------------------------------------------------


def test_upload_thumbnail_success(valid_test_image: Path):
    """Verify upload_thumbnail attaches file via file input locator."""
    mock_page = MagicMock()
    mock_file_input = MagicMock()
    mock_file_input.count.return_value = 1
    mock_page.locator.return_value.first = mock_file_input

    res = upload_thumbnail(mock_page, valid_test_image)
    assert res is True
    mock_file_input.set_input_files.assert_called_once()


def test_upload_thumbnail_missing_file(tmp_path: Path):
    """Verify upload_thumbnail fails cleanly if file is missing."""
    mock_page = MagicMock()
    res = upload_thumbnail(mock_page, tmp_path / "missing.jpg")
    assert res is False


def test_insert_prompt_and_submit_success():
    """Verify prompt insertion and send button clicking."""
    mock_page = MagicMock()
    mock_input = MagicMock()
    mock_input.is_visible.return_value = True
    mock_send = MagicMock()
    mock_send.is_visible.return_value = True
    mock_send.is_enabled.return_value = True

    # Return mock_input first, then mock_send
    mock_page.locator.side_effect = [
        MagicMock(first=mock_input),
        MagicMock(first=mock_send),
    ]

    res = insert_prompt_and_submit(mock_page, "Generate a high-CTR YouTube thumbnail")
    assert res is True
    mock_page.keyboard.insert_text.assert_called_once_with("Generate a high-CTR YouTube thumbnail")
    mock_send.click.assert_called_once()


# ---------------------------------------------------------------------------
# Debug Snapshot Tests
# ---------------------------------------------------------------------------


def test_capture_debug_snapshot(tmp_path: Path):
    """Verify screenshot and HTML snapshot writing."""
    mock_page = MagicMock()
    mock_page.content.return_value = "<html><body>Gemini Page</body></html>"

    result = capture_debug_snapshot(
        mock_page,
        video_id="test_vid",
        stage_name="test_stage",
        debug_dir=tmp_path,
    )

    assert result["screenshot"] is not None
    assert result["html"] is not None
    assert Path(result["html"]).exists()
    assert "Gemini Page" in Path(result["html"]).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Full Workflow Mocked Execution Test
# ---------------------------------------------------------------------------


def test_generate_thumbnail_via_gemini_web_mocked(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """Verify end-to-end generate_thumbnail_via_gemini_web flow with mocked Playwright."""
    out_image = tmp_path / "generated.png"

    with patch("playwright.sync_api.sync_playwright") as mock_pw, \
         patch("modules.gemini_browser_automation.ensure_authenticated", return_value=True), \
         patch("modules.gemini_browser_automation.upload_thumbnail", return_value=True), \
         patch("modules.gemini_browser_automation.insert_prompt_and_submit", return_value=True), \
         patch("modules.gemini_browser_automation.wait_for_generation_and_extract_image", return_value=(True, out_image, "Success")):

        # Create output file to simulate extraction
        out_image.write_bytes(valid_test_image.read_bytes())

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_test_image,
            prompt_package_path=sample_prompt_package,
            output_image_path=out_image,
            browser_profile_dir=tmp_path / "profile",
            debug_dir=tmp_path / "debug",
            headless=True,
        )

        assert success is True
        assert path == out_image
        assert msg == "Success"
