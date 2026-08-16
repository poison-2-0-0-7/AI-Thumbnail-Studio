"""
tests/test_phase_b_gemini_lifecycle.py
======================================

Comprehensive unit & regression tests for Phase B Gemini Generation Lifecycle:
- Progression-aware polling & completion detection
- Hard safety limit (360.0s) enforcement for stuck generations
- Active generation beyond 240s without premature termination
- Fast artifact detection & immediate exit without redundant polling
- Fast upload and reliable fallback download
- Infrastructure retries on genuine failure
- Single-generation policy preservation (Creative QA never causes regeneration)
"""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest
from PIL import Image

from modules.config import GEMINI_GENERATION_TIMEOUT_SECONDS
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    upload_source_and_assets,
    wait_for_generation_and_extract_image,
)
from modules.models import GeminiPromptPackage, ExtractedAsset, QAReport, CreativeJudgmentReport
from modules.thumbnail_generation_controller import (
    decide_controller_action,
    rank_and_select_best_candidate,
    GenerationAttemptRecord,
)


@pytest.fixture
def valid_test_image(tmp_path: Path) -> Path:
    """Create a temporary valid PNG image."""
    img_path = tmp_path / "Ey_SfwEZPR0.png"
    img = Image.new("RGB", (1280, 720), color=(60, 120, 180))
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
        gemini_prompt="Photorealistic YouTube thumbnail with dramatic lighting and bold composition.",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    return pkg_path


# ---------------------------------------------------------------------------
# Test 1 & 2: Timing Test - Progression Beyond 240s & Hard Timeout
# ---------------------------------------------------------------------------

def test_generation_active_beyond_240s_succeeds_at_250s(valid_test_image: Path, tmp_path: Path):
    """
    Timing Test:
    Gemini generation starts -> 240 seconds reached -> generation still active (spinner)
    -> generation completes at 250s -> artifact appears -> download succeeds.
    Expected: SUCCESS, NOT TIMEOUT, Exactly ONE generation attempt.
    """
    out_path = tmp_path / "downloaded_candidate.png"
    mock_page = MagicMock()

    # Time simulation: start at 0, tick forward
    simulated_times = [
        0.0,    # t_start
        # Poll 1 (t=5s): generating = True, img = None
        5.0, 5.0, 5.0, 5.0,
        # Poll 2 (t=120s): generating = True, img = None
        120.0, 120.0, 120.0, 120.0,
        # Poll 3 (t=240s): generating = True (past old 240s threshold!), img = None
        240.0, 240.0, 240.0, 240.0,
        # Poll 4 (t=250s): generating = False, img = Found!
        250.0, 250.0, 250.0, 250.0,
        250.0, 250.0, 250.0, 250.0,
    ]
    time_iter = iter(simulated_times)

    def mock_time():
        try:
            return next(time_iter)
        except StopIteration:
            return 255.0

    # Mock locators
    def mock_locator(selector: str):
        loc = MagicMock()
        if 'div[role="alert"]' in selector:
            loc.first.is_visible.return_value = False
        elif any(k in selector for k in ["Stop", "spinner", "sparkle"]):
            # Generating indicator active at t <= 240s, inactive at t >= 250s
            curr_t = mock_time()
            loc.first.is_visible.return_value = (curr_t < 245.0)
        elif any(k in selector for k in ["generated-image", "attachment-container", "googleusercontent"]):
            # Image element appears at t >= 250s
            curr_t = mock_time()
            if curr_t >= 245.0:
                loc.count.return_value = 1
                mock_img = MagicMock()
                mock_img.is_visible.return_value = True
                mock_img.get_attribute.return_value = "https://lh3.googleusercontent.com/generated_thumb"
                mock_img.bounding_box.return_value = {"width": 1280, "height": 720}
                loc.nth.return_value = mock_img
            else:
                loc.count.return_value = 0
        elif any(k in selector for k in ["Download", "download"]):
            loc.first.is_visible.return_value = False
        else:
            loc.first.is_visible.return_value = False
            loc.count.return_value = 0
        return loc

    mock_page.locator.side_effect = mock_locator
    mock_page.evaluate.return_value = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

    with patch("time.time", side_effect=mock_time), \
         patch("time.sleep", return_value=None), \
         patch("modules.gemini_browser_automation.validate_downloaded_image", return_value=(True, "Valid PNG (1280x720)")):

        success, path, msg = wait_for_generation_and_extract_image(
            page=mock_page,
            dest_path=out_path,
            timeout_seconds=360.0,
        )

        assert success is True
        assert path == out_path
        assert "element screenshot" in msg or "DOM blob source" in msg or "download" in msg or "Extracted" in msg


def test_stuck_generation_reaches_hard_safety_timeout(tmp_path: Path):
    """
    Verify a generation that never completes is safely aborted when reaching the hard timeout (360.0s).
    """
    out_path = tmp_path / "stuck.png"
    mock_page = MagicMock()

    # Time simulation: starts at 0, quickly jumps past 360s hard limit
    simulated_times = [0.0, 5.0, 100.0, 200.0, 300.0, 365.0, 370.0, 380.0]
    time_iter = iter(simulated_times)

    def mock_time():
        try:
            return next(time_iter)
        except StopIteration:
            return 400.0

    mock_page.locator.return_value.first.is_visible.return_value = True  # Spinner stays visible
    mock_page.locator.return_value.count.return_value = 0               # No image element

    with patch("time.time", side_effect=mock_time), \
         patch("time.sleep", return_value=None):

        success, path, msg = wait_for_generation_and_extract_image(
            page=mock_page,
            dest_path=out_path,
            timeout_seconds=360.0,
        )

        assert success is False
        assert path is None
        assert "timed out after 360s" in msg


# ---------------------------------------------------------------------------
# Test 3 & 4: Error Alerts & Infrastructure Retries
# ---------------------------------------------------------------------------

def test_explicit_gemini_error_alert_fails_immediately(tmp_path: Path):
    """
    Verify an explicit error alert in Gemini DOM ('unable to generate image') immediately returns failure.
    """
    out_path = tmp_path / "error.png"
    mock_page = MagicMock()

    def mock_locator(sel: str):
        loc = MagicMock()
        if 'div[role="alert"]' in sel:
            loc.first.is_visible.return_value = True
            loc.first.inner_text.return_value = "Gemini is unable to process this request right now."
        else:
            loc.first.is_visible.return_value = False
            loc.count.return_value = 0
        return loc

    mock_page.locator.side_effect = mock_locator

    with patch("time.sleep", return_value=None):
        success, path, msg = wait_for_generation_and_extract_image(
            page=mock_page,
            dest_path=out_path,
            timeout_seconds=360.0,
        )

        assert success is False
        assert "Gemini error response" in msg
        assert "unable to process" in msg


def test_infrastructure_failure_triggers_retry_and_succeeds(
    valid_test_image: Path,
    sample_prompt_package: Path,
    tmp_path: Path,
):
    """
    Regression Test:
    Attempt 1 fails due to transient infrastructure failure (e.g. upload failure)
    Attempt 2 succeeds.
    Expected: Succeeded on attempt 2, exactly 2 attempts invoked.
    """
    out_image = tmp_path / "final.png"

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt") as mock_attempt:
        mock_attempt.side_effect = [
            (False, None, "Failed to upload attachments", True),   # Recoverable infrastructure failure
            (True, out_image, "Success via DOM blob", False),     # Success on retry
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


# ---------------------------------------------------------------------------
# Test 5 & 6: Fast Upload Optimization & Immediate Artifact Detection
# ---------------------------------------------------------------------------

def test_fast_upload_strategy_succeeds_on_first_try(valid_test_image: Path):
    """
    Verify Strategy 1 (file input locator) attaches the thumbnail directly without probing delays.
    """
    mock_page = MagicMock()
    mock_file_input = MagicMock()
    mock_file_input.count.return_value = 1
    mock_page.locator.return_value.first = mock_file_input

    success, uploaded, failed = upload_source_and_assets(
        page=mock_page,
        thumbnail_path=valid_test_image,
        assets=None,
    )

    assert success is True
    assert "source_thumbnail" in uploaded
    assert len(failed) == 0
    mock_file_input.set_input_files.assert_called_once()


def test_polling_stops_immediately_once_artifact_is_available(tmp_path: Path):
    """
    Verify the polling loop stops immediately once an artifact is found and does not continue looping.
    """
    out_path = tmp_path / "immediate.png"
    mock_page = MagicMock()

    poll_counter = 0

    def mock_locator(selector: str):
        nonlocal poll_counter
        loc = MagicMock()
        if 'div[role="alert"]' in selector:
            loc.first.is_visible.return_value = False
        elif any(k in selector for k in ["Stop", "spinner"]):
            loc.first.is_visible.return_value = False  # Not generating
        elif any(k in selector for k in ["generated-image", "attachment-container", "googleusercontent"]):
            poll_counter += 1
            loc.count.return_value = 1
            mock_img = MagicMock()
            mock_img.is_visible.return_value = True
            mock_img.get_attribute.return_value = "https://lh3.googleusercontent.com/instant_image"
            mock_img.bounding_box.return_value = {"width": 1280, "height": 720}
            loc.nth.return_value = mock_img
        else:
            loc.first.is_visible.return_value = False
            loc.count.return_value = 0
        return loc

    mock_page.locator.side_effect = mock_locator
    mock_page.evaluate.return_value = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

    with patch("time.sleep", return_value=None), \
         patch("modules.gemini_browser_automation.validate_downloaded_image", return_value=(True, "Valid")):

        success, path, msg = wait_for_generation_and_extract_image(
            page=mock_page,
            dest_path=out_path,
            timeout_seconds=360.0,
        )

        assert success is True
        # Must exit on first iteration!
        assert poll_counter <= 2


# ---------------------------------------------------------------------------
# Test 7 & 8: Single-Generation Policy & Creative QA Never Retries
# ---------------------------------------------------------------------------

def test_creative_qa_never_causes_regeneration():
    """
    Verify that regardless of Creative QA score (even if < 60 or FAIL),
    Controller policy decides ACCEPT or ACCEPT_REVIEW and NEVER triggers regeneration.
    """
    # Low creative QA report mock
    creative_rep = MagicMock()
    creative_rep.overall_score = 42.0
    creative_rep.decision = "REVISE"
    creative_rep.critique = "Needs better contrast"

    # Passing or review technical report mock
    tech_rep = MagicMock()
    tech_rep.overall_status = "PASS"
    tech_rep.scores.composite_score = 85.0
    tech_rep.failures = []

    action, reason = decide_controller_action(
        attempt_number=1,
        max_attempts=3,
        qa_report=tech_rep,
        failure_items=[],
        creative_report=creative_rep,
    )

    # Must NOT regenerate!
    assert action in ("ACCEPT", "ACCEPT_REVIEW")
    assert action != "REGENERATE"


def test_rank_and_select_best_candidate_selects_valid_attempt():
    """
    Verify rank_and_select_best_candidate selects the highest scoring valid attempt.
    """
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    rec1 = GenerationAttemptRecord(
        attempt_number=1,
        prompt_package_path="test/path/pkg1.json",
        output_image_path="test/path/1.png",
        qa_status="PASS",
        qa_score=85.0,
        creative_score=88.0,
        creative_decision="ACCEPT",
        action_taken="ACCEPT",
        decision_reason="Good",
        created_at=now_iso,
    )
    rec2 = GenerationAttemptRecord(
        attempt_number=2,
        prompt_package_path="test/path/pkg2.json",
        output_image_path="test/path/2.png",
        qa_status="PASS",
        qa_score=92.0,
        creative_score=94.0,
        creative_decision="ACCEPT",
        action_taken="ACCEPT",
        decision_reason="Best",
        created_at=now_iso,
    )

    best_num, best_rec = rank_and_select_best_candidate([rec1, rec2], {1: MagicMock(), 2: MagicMock()})
    assert best_num == 2
    assert best_rec.qa_score == 92.0
