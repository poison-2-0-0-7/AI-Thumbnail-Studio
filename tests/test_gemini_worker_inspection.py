from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from modules import gemini_browser_automation as browser
from modules.gemini_images_automation import GeminiImagesStatus


@pytest.mark.parametrize("status", [GeminiImagesStatus.GENERATION_SUCCESS, GeminiImagesStatus.PROMPT_SUBMISSION_FAILED, None])
def test_visible_worker_holds_browser_before_cleanup(tmp_path, monkeypatch, status):
    page = Mock()
    page.is_closed.return_value = False
    context = SimpleNamespace(pages=[page])
    launcher = SimpleNamespace(launch_persistent_context=lambda **_: context)
    monkeypatch.setattr("playwright.sync_api.sync_playwright", lambda: nullcontext(SimpleNamespace(chromium=launcher)))
    monkeypatch.setattr("modules.gemini_account_router.validate_worker_account_execution_boundary", lambda *_: (True, "", ""))
    monkeypatch.setattr("modules.gemini_submission_ledger.authorize_gemini_submission", lambda **_: SimpleNamespace(is_policy_blocked=False))
    monkeypatch.setattr("modules.config.is_p5_active", lambda: True)
    monkeypatch.setattr(browser, "WorkspaceFocusPreserver", lambda *_, **__: nullcontext())
    monkeypatch.setattr(browser, "ensure_authenticated", lambda *_, **__: status is not None)
    monkeypatch.setattr(browser, "_acquire_exclusive_profile_session", lambda *_: (True, ""))
    for name in ("ensure_profile_lock_released", "_release_exclusive_profile_session", "capture_debug_snapshot", "log_browser_forensic_diagnostics"):
        monkeypatch.setattr(browser, name, Mock())
    monkeypatch.setattr(browser.time, "sleep", Mock())

    lifecycle = Mock()
    monkeypatch.setattr(browser, "_maximize_and_minimize_generation_window", lifecycle.minimize)
    monkeypatch.setattr(browser, "wait_for_operator_inspection", lifecycle.inspect)
    monkeypatch.setattr(browser, "_reset_gemini_session", lifecycle.close)
    output = tmp_path / "image.png"
    generate = Mock(return_value=SimpleNamespace(
        success=status is GeminiImagesStatus.GENERATION_SUCCESS, status=status, status_message="result", downloaded_raw_path=output,
    ))
    monkeypatch.setattr("modules.gemini_images_automation.run_gemini_images_generation", generate)

    ok, *_ = browser._run_gemini_generation_attempt(
        thumbnail_path=output, prompt_text="prompt", output_image_path=output, video_id="sample",
        browser_profile_dir=tmp_path, debug_dir=tmp_path, headless=False, attempt=1, total_attempts=1,
        login_timeout_seconds=1, generation_timeout_seconds=1,
    )

    assert ok is (status is GeminiImagesStatus.GENERATION_SUCCESS)
    assert [call[0] for call in lifecycle.mock_calls] == (
        ["minimize", "inspect", "close"] if status is not None else ["inspect", "close"]
    )
    assert lifecycle.inspect.call_args.kwargs == {"duration_seconds": 20.0, "allow_env_override": False}
    if status is not None:
        assert generate.call_args.kwargs["inspection_duration_seconds"] == 0
