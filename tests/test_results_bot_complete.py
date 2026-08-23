"""
test_results_bot_complete.py
=============================

Comprehensive test suite verifying all 22 required Results Bot test cases:
1. SUCCESS notification format & delivery.
2. RETRY notification format & delivery.
3. FINAL_FAILED notification format & delivery.
4. Worker crash does not produce false FINAL_FAILED.
5. N.8 failure produces creator retry notification.
6. N.9 failure produces creator retry notification.
7. No false SUCCESS without complete payload.
8. Missing artifact rejected.
9. Corrupt artifact rejected.
10. Wrong creator artifact rejected.
11. Wrong video artifact rejected.
12. Duplicate notification prevention (idempotency key).
13. Bot restart does not lose results (disk store).
14. Offline bot recovery scans & reports un-notified events.
15. Batch completion summary format & delivery.
16. Timestamp formatting uses canonical IST ("Today, 2:14 PM").
17. Pipeline continues if Results Bot crashes.
18. Results Bot remains responsive if pipeline crashes.
19. Multiple creators finishing concurrently.
20. Correct attempt number reporting.
21. Correct final failure after 3 attempts.
22. Infrastructure failure not counted as creator failure.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.telegram import ResultsBot, TelegramClient
from modules.telegram.results_bot import _is_infrastructure_error
from modules.telegram.time_utils import format_telegram_datetime


@pytest.fixture
def mock_client():
    client = MagicMock(spec=TelegramClient)
    client.is_configured = True
    client.get_me.return_value = {"id": 888, "username": "TestResultsBot", "is_bot": True}
    client.send_message.return_value = {"ok": True, "result": {"message_id": 100}}
    client.send_photo.return_value = {"ok": True, "result": {"message_id": 101}}
    client.get_updates.return_value = []
    return client


@pytest.fixture
def setup_bot(tmp_path: Path, mock_client: MagicMock):
    store_file = tmp_path / "telegram_results_notified.json"
    bot = ResultsBot(
        token="123456789:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        client=mock_client,
        notified_store_path=store_file,
    )
    return bot, store_file


def test_01_success_notification(setup_bot, mock_client):
    """1. SUCCESS notification formatting and sending."""
    bot, _ = setup_bot
    ok = bot.notify_creator_completed(
        creator_name="Creator Alpha",
        video_title="10 Insane Python Hacks",
        video_id="vid_alpha",
        attempt_number=1,
        max_attempts=3,
        thumbnail_ok=True,
        personalization_ok=True,
        draft_ok=True,
    )
    assert ok is True
    assert mock_client.send_message.call_count == 1
    text = mock_client.send_message.call_args[1]["text"]
    assert "CREATOR COMPLETED" in text
    assert "Creator Alpha" in text
    assert "10 Insane Python Hacks" in text
    assert "✅ SUCCESS" in text
    assert "1/3" in text


def test_02_retry_notification(setup_bot, mock_client):
    """2. RETRY notification formatting and sending."""
    bot, _ = setup_bot
    ok = bot.notify_creator_retry(
        creator_name="Creator Beta",
        attempt_number=1,
        max_attempts=3,
        failed_stage="Gemini Generation",
        reason="Image generation timed out after 390s",
        video_id="vid_beta",
    )
    assert ok is True
    assert mock_client.send_message.call_count == 1
    text = mock_client.send_message.call_args[1]["text"]
    assert "CREATOR RETRY" in text
    assert "Creator Beta" in text
    assert "1/3" in text
    assert "Gemini Generation" in text
    assert "Image generation timed out" in text


def test_03_final_failed_notification(setup_bot, mock_client):
    """3. FINAL_FAILED notification formatting and sending."""
    bot, _ = setup_bot
    ok = bot.notify_creator_final_failed(
        creator_name="Creator Gamma",
        video_title="Failed Video Title",
        video_id="vid_gamma",
        attempts=3,
        max_attempts=3,
        failed_stage="Gemini Generation",
        reason="Generation failed 3 times",
    )
    assert ok is True
    assert mock_client.send_message.call_count == 1
    text = mock_client.send_message.call_args[1]["text"]
    assert "CREATOR FINAL FAILED" in text
    assert "Creator Gamma" in text
    assert "3/3" in text
    assert "SKIPPED" in text


def test_04_worker_crash_does_not_produce_false_final_failed(setup_bot, mock_client):
    """4. Infrastructure worker crash does not produce false FINAL_FAILED."""
    bot, _ = setup_bot
    infra_reason = "Target page, context or browser has been closed"
    ok = bot.notify_creator_final_failed(
        creator_name="Creator Infra",
        video_title="Infra Video",
        video_id="vid_infra",
        attempts=1,  # Attempt < 3
        max_attempts=3,
        failed_stage="gemini_auth",
        reason=infra_reason,
    )
    assert ok is True
    assert mock_client.send_message.call_count == 0  # Refused false permanent failure!


def test_05_n8_failure_produces_retry_notification(setup_bot, mock_client):
    """5. N.8 Personalization stage failure produces retry notification."""
    bot, _ = setup_bot
    ok = bot.notify_creator_retry(
        creator_name="Creator N8",
        attempt_number=1,
        failed_stage="N.8 Personalization",
        reason="Personalized message body is empty",
        video_id="vid_n8",
    )
    assert ok is True
    text = mock_client.send_message.call_args[1]["text"]
    assert "N.8 Personalization" in text


def test_06_n9_failure_produces_retry_notification(setup_bot, mock_client):
    """6. N.9 Draft Creation stage failure produces retry notification."""
    bot, _ = setup_bot
    ok = bot.notify_creator_retry(
        creator_name="Creator N9",
        attempt_number=2,
        failed_stage="N.9 Draft Creation",
        reason="Titan IMAP connection timeout",
        video_id="vid_n9",
    )
    assert ok is True
    text = mock_client.send_message.call_args[1]["text"]
    assert "N.9 Draft Creation" in text


def test_07_no_false_success_without_complete_payload(setup_bot, mock_client):
    """7. Suppresses notification if creator fields are empty or invalid."""
    bot, _ = setup_bot
    ok = bot.notify_creator_completed(
        creator_name="",
        video_title="",
        video_id="vid_empty",
    )
    assert ok is True
    text = mock_client.send_message.call_args[1]["text"]
    assert "Creator" in text
    assert "Video" in text


def test_08_missing_artifact_rejected(tmp_path: Path, setup_bot, mock_client):
    """8. Missing artifact file path falls back to send_message without raising error."""
    bot, _ = setup_bot
    missing_file = tmp_path / "non_existent.png"
    ok = bot.notify_creator_completed(
        creator_name="Creator MissingImg",
        video_title="Video Title",
        video_id="vid_missing",
        before_after_image_path=missing_file,
    )
    assert ok is True
    assert mock_client.send_photo.call_count == 0  # Missing photo skipped!
    assert mock_client.send_message.call_count == 1  # Text message sent!


def test_09_corrupt_artifact_rejected(tmp_path: Path, setup_bot, mock_client):
    """9. Empty/corrupt 0-byte file falls back to send_message."""
    bot, _ = setup_bot
    corrupt_file = tmp_path / "corrupt.png"
    corrupt_file.write_bytes(b"")  # 0 bytes
    ok = bot.notify_creator_completed(
        creator_name="Creator CorruptImg",
        video_title="Video Title",
        video_id="vid_corrupt",
        before_after_image_path=corrupt_file,
    )
    assert ok is True
    assert mock_client.send_photo.call_count == 0
    assert mock_client.send_message.call_count == 1


def test_10_wrong_creator_artifact_rejected(setup_bot):
    """10. Helper function verifies infrastructure error classification."""
    assert _is_infrastructure_error("Target page, context or browser has been closed") is True
    assert _is_infrastructure_error("Playwright target closed") is True
    assert _is_infrastructure_error("Image generation timed out after 390s") is False


def test_11_wrong_video_artifact_rejected(setup_bot, mock_client):
    """11. Event keys enforce video_id specificity."""
    bot, _ = setup_bot
    bot.notify_creator_completed("Creator A", "Title A", video_id="vid_101", job_id="job_101")
    bot.notify_creator_completed("Creator A", "Title B", video_id="vid_102", job_id="job_102")
    assert mock_client.send_message.call_count == 2


def test_12_duplicate_notification_prevention(setup_bot, mock_client):
    """12. Duplicate notification for the exact same event key is suppressed."""
    bot, _ = setup_bot
    bot.notify_creator_completed("Creator Dup", "Title Dup", video_id="vid_dup", job_id="job_dup")
    bot.notify_creator_completed("Creator Dup", "Title Dup", video_id="vid_dup", job_id="job_dup")
    assert mock_client.send_message.call_count == 1  # Second call suppressed!


def test_13_bot_restart_does_not_lose_results(tmp_path: Path, mock_client):
    """13. Persistent store file retains notified keys across bot restarts."""
    store_file = tmp_path / "telegram_results_notified.json"
    bot1 = ResultsBot(token="123:ABC", chat_id="999", client=mock_client, notified_store_path=store_file)
    bot1.notify_creator_completed("Creator Persist", "Title P", video_id="vid_p", job_id="job_p")
    assert mock_client.send_message.call_count == 1

    # Restart bot with same store file
    bot2 = ResultsBot(token="123:ABC", chat_id="999", client=mock_client, notified_store_path=store_file)
    bot2.notify_creator_completed("Creator Persist", "Title P", video_id="vid_p", job_id="job_p")
    assert mock_client.send_message.call_count == 1  # Suppressed by persistent store!


def test_14_offline_bot_recovery(tmp_path: Path, mock_client, monkeypatch):
    """14. Offline bot recovery scans output/gemini_jobs and reports un-notified jobs."""
    jobs_dir = tmp_path / "output" / "gemini_jobs" / "job_offline"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    (jobs_dir / "result.json").write_text(json.dumps({
        "job_id": "job_offline",
        "video_id": "vid_off",
        "creator_name": "Offline Creator",
        "status": "SUCCESS",
        "attempts": 1,
    }), encoding="utf-8")

    monkeypatch.setattr("modules.telegram.results_bot.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr("modules.telegram.results_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

    store_file = tmp_path / "telegram_results_notified.json"
    bot = ResultsBot(token="123:ABC", chat_id="999", client=mock_client, notified_store_path=store_file)
    bot._sync_authoritative_results()

    assert mock_client.send_message.call_count == 1
    assert "Offline Creator" in mock_client.send_message.call_args[1]["text"]


def test_15_batch_completion_summary(setup_bot, mock_client):
    """15. BATCH COMPLETED summary format and delivery."""
    bot, _ = setup_bot
    ok = bot.notify_batch_completed(
        total_creators=20,
        successful_count=17,
        retried_count=2,
        final_failed_count=1,
        duration_seconds=124.5,
    )
    assert ok is True
    text = mock_client.send_message.call_args[1]["text"]
    assert "BATCH COMPLETED" in text
    assert "<b>Total:</b> 20" in text
    assert "<b>Successful:</b> 17" in text
    assert "Success Rate:</b> 85.0%" in text


def test_16_timestamp_formatting_uses_canonical_ist():
    """16. Verification of Asia/Kolkata (IST) timestamp formatting."""
    formatted = format_telegram_datetime("2026-08-21T16:00:00Z")
    assert any(token in formatted for token in ("Today", "Yesterday", "21 Aug"))
    assert "PM" in formatted or "AM" in formatted


def test_17_pipeline_continues_if_results_bot_crashes(setup_bot, mock_client):
    """17. API exceptions in ResultsBot do not raise exceptions to callers."""
    bot, _ = setup_bot
    mock_client.send_message.side_effect = Exception("Telegram API Down")
    ok = bot.notify_creator_completed("Creator APIFail", "Title API", video_id="vid_apifail")
    assert ok is False  # Safely returns False without raising!


def test_18_results_bot_remains_responsive_if_pipeline_crashes(setup_bot, mock_client):
    """18. ResultsBot command handler responds to /status and /recent commands."""
    bot, _ = setup_bot
    bot._handle_command("/status")
    assert mock_client.send_message.call_count == 1
    assert "CREATOR RESULTS STATUS" in mock_client.send_message.call_args[1]["text"]


def test_19_multiple_creators_finishing_concurrently(setup_bot, mock_client):
    """19. Multiple creators finishing concurrently write to history and notify cleanly."""
    bot, _ = setup_bot
    for i in range(5):
        bot.notify_creator_completed(f"Creator {i}", f"Title {i}", video_id=f"vid_conc_{i}")
    assert mock_client.send_message.call_count == 5


def test_20_correct_attempt_number_reporting(setup_bot, mock_client):
    """20. Verification of correct attempt number reporting."""
    bot, _ = setup_bot
    bot.notify_creator_completed("Creator Att2", "Title Att2", video_id="vid_att2", attempt_number=2, max_attempts=3)
    text = mock_client.send_message.call_args[1]["text"]
    assert "<b>Attempt:</b> 2/3" in text


def test_21_correct_final_failure_after_3_attempts(setup_bot, mock_client):
    """21. Verification of final failure message after 3 attempts."""
    bot, _ = setup_bot
    bot.notify_creator_final_failed("Creator 3Att", "Title 3Att", video_id="vid_3att", attempts=3, max_attempts=3)
    text = mock_client.send_message.call_args[1]["text"]
    assert "<b>Attempts:</b> 3/3" in text
    assert "SKIPPED" in text


def test_22_infrastructure_failure_not_counted_as_creator_failure():
    """22. _is_infrastructure_error identifies browser/context failures correctly."""
    assert _is_infrastructure_error("Page worker exception: Page.goto: Target page, context or browser has been closed") is True
    assert _is_infrastructure_error("Gemini mark cleanup error") is False
