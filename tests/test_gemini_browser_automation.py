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
    _classify_error_type,
    _reset_gemini_session,
    _run_gemini_generation_attempt,
    capture_debug_snapshot,
    ensure_authenticated,
    generate_thumbnail_via_gemini_web,
    insert_prompt_and_submit,
    minimize_browser_window_windows,
    upload_source_and_assets,
    upload_thumbnail,
    validate_downloaded_image,
)
from modules.models import ExtractedAsset, GeminiPromptPackage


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


def test_upload_source_and_assets_multi_file_success(valid_test_image: Path, tmp_path: Path):
    """Verify upload_source_and_assets attaches source + multiple assets in batch."""
    mock_page = MagicMock()
    mock_file_input = MagicMock()
    mock_file_input.count.return_value = 1
    mock_page.locator.return_value.first = mock_file_input

    asset_file = tmp_path / "asset1.png"
    asset_file.write_bytes(b"x" * 200)

    asset = ExtractedAsset(
        asset_id="person_001",
        type="person",
        tier=1,
        description="Rider",
        status="extracted",
        method="segmentation",
        path=str(asset_file),
    )

    success, uploaded_ids, failed_ids = upload_source_and_assets(
        page=mock_page,
        thumbnail_path=valid_test_image,
        assets=[asset],
    )

    assert success is True
    assert "source_thumbnail" in uploaded_ids
    assert "person_001" in uploaded_ids
    assert len(failed_ids) == 0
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
         patch("modules.gemini_browser_automation.upload_source_and_assets", return_value=(True, ["source_thumbnail"], [])), \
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


# ---------------------------------------------------------------------------
# Retry Logic Unit Tests
# ---------------------------------------------------------------------------


def test_classify_error_type():
    """Verify accurate mapping from error message text to error category."""
    assert _classify_error_type("Image generation timed out after 240s") == "GenerationTimeout"
    assert _classify_error_type("User is not logged into Gemini / authentication timed out") == "AuthenticationFailed"
    assert _classify_error_type("Failed to upload original thumbnail image") == "UploadFailed"
    assert _classify_error_type("Failed to insert prompt and submit request") == "PromptSubmissionFailed"
    assert _classify_error_type("Extracted image failed validation: Image file size too small") == "ImageValidationFailed"
    assert _classify_error_type("Failed to launch browser: Executable not found") == "BrowserLaunchError"
    assert _classify_error_type("Unknown random glitch") == "GenerationFailed"


def test_reset_gemini_session_safe_closing():
    """Verify _reset_gemini_session safely handles both normal and errored page/context close."""
    mock_page = MagicMock()
    mock_context = MagicMock()
    _reset_gemini_session(page=mock_page, context=mock_context)
    mock_page.close.assert_called_once()
    mock_context.close.assert_called_once()

    # Verify exception safety
    bad_page = MagicMock()
    bad_page.close.side_effect = RuntimeError("Already closed")
    bad_context = MagicMock()
    bad_context.close.side_effect = RuntimeError("Context crashed")
    # Should not raise
    _reset_gemini_session(page=bad_page, context=bad_context)


def test_generate_thumbnail_first_attempt_success(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """Verify that when attempt 1 succeeds, exactly 1 attempt is made and no retry occurs."""
    out_image = tmp_path / "out.png"

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        mock_attempt.return_value = (True, out_image, "Generated successfully", False)

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_test_image,
            prompt_package_path=sample_prompt_package,
            output_image_path=out_image,
            max_retries=1,
            retry_delay_seconds=0.01,
        )

        assert success is True
        assert path == out_image
        assert mock_attempt.call_count == 1


def test_generate_thumbnail_retry_success_on_second_attempt(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """Verify attempt 1 timeout followed by attempt 2 success executes exactly 2 attempts and succeeds."""
    out_image = tmp_path / "out.png"

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        mock_attempt.side_effect = [
            (False, None, "Image generation timed out after 240s", True),
            (True, out_image, "Downloaded via Gemini download control", False),
        ]

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_test_image,
            prompt_package_path=sample_prompt_package,
            output_image_path=out_image,
            max_retries=1,
            retry_delay_seconds=0.01,
        )

        assert success is True
        assert path == out_image
        assert mock_attempt.call_count == 2


def test_generate_thumbnail_both_attempts_fail(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """Verify both attempt 1 and attempt 2 failing leads to clean failure after exactly 2 attempts."""
    out_image = tmp_path / "out.png"

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        mock_attempt.side_effect = [
            (False, None, "Image generation timed out after 240s", True),
            (False, None, "Image generation timed out after 240s", True),
        ]

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_test_image,
            prompt_package_path=sample_prompt_package,
            output_image_path=out_image,
            max_retries=1,
            retry_delay_seconds=0.01,
        )

        assert success is False
        assert path is None
        assert "timed out" in msg
        assert mock_attempt.call_count == 2


def test_generate_thumbnail_permanent_error_no_retry(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """Verify permanent/unrecoverable errors (e.g. auth timeout) abort immediately without retry."""
    out_image = tmp_path / "out.png"

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        mock_attempt.return_value = (
            False,
            None,
            "User is not logged into Gemini / authentication timed out",
            False,  # is_recoverable = False
        )

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_test_image,
            prompt_package_path=sample_prompt_package,
            output_image_path=out_image,
            max_retries=1,
            retry_delay_seconds=0.01,
        )

        assert success is False
        assert path is None
        assert "authentication timed out" in msg
        # Must be called only once — no retry for unrecoverable errors!
        assert mock_attempt.call_count == 1


def test_generate_thumbnail_missing_files_no_attempt(tmp_path: Path):
    """Verify nonexistent thumbnail or prompt package fails immediately before any attempt."""
    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        # Nonexistent thumbnail
        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=tmp_path / "missing_thumb.jpg",
            prompt_package_path=tmp_path / "pkg.json",
        )
        assert success is False
        assert "Original thumbnail not found" in msg
        mock_attempt.assert_not_called()

        # Existing thumbnail but nonexistent prompt package
        valid_thumb = tmp_path / "valid.jpg"
        valid_thumb.write_bytes(b"data")
        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_thumb,
            prompt_package_path=tmp_path / "missing_pkg.json",
        )
        assert success is False
        assert "Prompt package JSON not found" in msg
        mock_attempt.assert_not_called()


def test_browser_profile_preserved_during_retry(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """Verify the browser profile directory is preserved and passed identically across attempts."""
    out_image = tmp_path / "out.png"
    profile_dir = tmp_path / "browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    # Simulate existing cookie or login artifact
    cookie_file = profile_dir / "Cookies"
    cookie_file.write_text("session_cookie_data", encoding="utf-8")

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        mock_attempt.side_effect = [
            (False, None, "Image generation timed out after 240s", True),
            (True, out_image, "Success", False),
        ]

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_test_image,
            prompt_package_path=sample_prompt_package,
            output_image_path=out_image,
            browser_profile_dir=profile_dir,
            max_retries=1,
            retry_delay_seconds=0.01,
        )

        assert success is True
        assert mock_attempt.call_count == 2
        # Verify profile dir exists and cookie file was untouched
        assert profile_dir.exists()
        assert cookie_file.read_text(encoding="utf-8") == "session_cookie_data"
        # Verify both calls received the exact same profile_dir
        for call_args in mock_attempt.call_args_list:
            assert call_args.kwargs["browser_profile_dir"] == profile_dir


def test_minimize_browser_window_windows_isolation(tmp_path: Path):
    """Verify minimize_browser_window_windows targets only automation Chrome PIDs and not others."""
    profile_dir = tmp_path / "browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    norm_pdir = str(profile_dir.resolve()).lower()

    # Mock process 1: Automation Chrome (matches profile)
    proc_auto = MagicMock()
    proc_auto.info = {
        "pid": 1111,
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", f"--user-data-dir={norm_pdir}", "--start-minimized"],
    }

    # Mock process 2: User's personal Chrome (different profile)
    proc_user = MagicMock()
    proc_user.info = {
        "pid": 2222,
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", "--user-data-dir=C:\\Users\\iafsa\\AppData\\Local\\Google\\Chrome\\User Data"],
    }

    # Mock process 3: Unrelated application
    proc_other = MagicMock()
    proc_other.info = {
        "pid": 3333,
        "name": "notepad.exe",
        "cmdline": ["notepad.exe"],
    }

    with patch("sys.platform", "win32"), \
         patch("psutil.process_iter", return_value=[proc_auto, proc_user, proc_other]), \
         patch("ctypes.windll.user32") as mock_user32:

        mock_user32.IsWindowVisible.return_value = True

        def mock_enum_windows(callback, extra):
            # Window 1 belongs to automation PID 1111
            def set_pid_1111(hwnd, byref_pid):
                byref_pid._obj.value = 1111

            mock_user32.GetWindowThreadProcessId.side_effect = set_pid_1111
            callback(101, 0)

            # Window 2 belongs to user PID 2222
            def set_pid_2222(hwnd, byref_pid):
                byref_pid._obj.value = 2222

            mock_user32.GetWindowThreadProcessId.side_effect = set_pid_2222
            callback(202, 0)

        mock_user32.EnumWindows.side_effect = mock_enum_windows

        count = minimize_browser_window_windows(profile_dir)

        assert count == 1
        # ShowWindow should have been called for automation hwnd 101 with SW_SHOWMINNOACTIVE (7)
        mock_user32.ShowWindow.assert_called_once_with(101, 7)


def test_minimize_window_flag_passed_to_generation(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """Verify minimize_window parameter is forwarded to _run_gemini_generation_attempt."""
    out_image = tmp_path / "out.png"

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        mock_attempt.return_value = (True, out_image, "OK", False)

        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=valid_test_image,
            prompt_package_path=sample_prompt_package,
            output_image_path=out_image,
            minimize_window=False,
        )

        assert success is True
        assert mock_attempt.call_args.kwargs["minimize_window"] is False


