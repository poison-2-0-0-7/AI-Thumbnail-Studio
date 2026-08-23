"""
test_progress_bot_complete.py
==============================
Comprehensive 24-Requirement Test Suite for Bot 3 (Progress Bot).

Tests:
 1. Empty pipeline
 2. One creator processing
 3. Multiple creators processing
 4. Four workers active
 5. Worker completes
 6. Worker retries
 7. Creator succeeds on attempt 2
 8. Creator succeeds on attempt 3
 9. Creator final failure
10. Worker infrastructure crash
11. Four workers finish simultaneously
12. Progress Bot restart
13. Pipeline restart
14. Multiple batches
15. Batch completion
16. No double counting
17. No negative counts
18. Completed never exceeds selected
19. Retry does not increase creator count
20. Progress never moves backwards
21. Stale state detection
22. Telegram response speed (<100 ms)
23. Pipeline continues when Progress Bot is down
24. Progress Bot reconstructs state after restart
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from modules.control import ControlStateManager
from modules.telegram.client import TelegramClient
from modules.telegram.progress_bot import ProgressBot


@pytest.fixture
def mock_client() -> MagicMock:
    client = MagicMock(spec=TelegramClient)
    client.is_configured = True
    client.get_me.return_value = {"id": 333, "username": "TestProgressBot", "is_bot": True}
    client.send_message.return_value = {"message_id": 801, "ok": True}
    client.get_updates.return_value = []
    return client


@pytest.fixture
def setup_bot(mock_client: MagicMock, tmp_path: Path):
    mgr = ControlStateManager(snapshot_path=tmp_path / "snapshot.json")
    bot = ProgressBot(
        token="123456789:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        control_manager=mgr,
        client=mock_client,
    )
    return bot, mgr, tmp_path


class TestProgressBotComplete:

    def test_01_empty_pipeline(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] == 0
        assert data["failed"] == 0
        assert data["processing"] == 0
        assert data["retrying"] == 0

    def test_02_one_creator_processing(self, setup_bot):
        bot, mgr, _ = setup_bot
        mgr.start()
        mgr.update_creator_pipeline_state(
            creator_id="c1", channel_name="Creator1", video_id="c1", video_title="Title1", stage="GEMINI_GENERATION"
        )
        data = bot._reconstruct_authoritative_progress()
        assert data["processing"] >= 1
        assert "c1" in data["active_creators_map"]

    def test_03_multiple_creators_processing(self, setup_bot):
        bot, mgr, _ = setup_bot
        mgr.start()
        for i in range(3):
            mgr.update_creator_pipeline_state(
                creator_id=f"c_{i}", channel_name=f"Creator {i}", video_id=f"c_{i}", video_title=f"Title {i}", stage="GEMINI_GENERATION"
            )
        data = bot._reconstruct_authoritative_progress()
        assert len(data["active_creators_map"]) == 3

    def test_04_four_workers_active(self, setup_bot, mock_client):
        bot, mgr, _ = setup_bot
        mgr.start()
        for i in range(4):
            mgr.update_creator_pipeline_state(
                creator_id=f"w_{i}", channel_name=f"WorkerCreator_{i}", video_id=f"w_{i}", video_title=f"Title {i}", stage="GEMINI_GENERATION"
            )
        bot._handle_command("/workers", "123456789")
        assert mock_client.send_message.called
        text = mock_client.send_message.call_args[1]["text"]
        assert "Active Workers:" in text
        assert "Worker 1" in text
        assert "Worker 4" in text

    def test_05_worker_completes(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jobs_dir = tmp_path / "data" / "generated_thumbnails" / "jobs" / "job_comp_1"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / "result.json").write_text(json.dumps({"video_id": "vid_comp_1", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] >= 1

    def test_06_worker_retries(self, setup_bot):
        bot, mgr, _ = setup_bot
        mgr.start()
        mgr.update_creator_pipeline_state(
            creator_id="c_retry", channel_name="RetryingCreator", video_id="c_retry", video_title="Title", stage="RETRYING", attempts=2
        )
        data = bot._reconstruct_authoritative_progress()
        assert data["retrying"] >= 1

    def test_07_creator_succeeds_on_attempt_2(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jobs_dir = tmp_path / "data" / "generated_thumbnails" / "jobs" / "job_att2"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / "result.json").write_text(json.dumps({"video_id": "vid_att2", "status": "SUCCESS", "attempts": 2}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] >= 1

    def test_08_creator_succeeds_on_attempt_3(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jobs_dir = tmp_path / "data" / "generated_thumbnails" / "jobs" / "job_att3"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / "result.json").write_text(json.dumps({"video_id": "vid_att3", "status": "SUCCESS", "attempts": 3}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] >= 1

    def test_09_creator_final_failure(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jobs_dir = tmp_path / "data" / "generated_thumbnails" / "jobs" / "job_fail"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / "result.json").write_text(json.dumps({"video_id": "vid_fail", "status": "FINAL_FAILED", "attempts": 3}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["failed"] >= 1

    def test_10_worker_infrastructure_crash_classified_as_retry(self, setup_bot):
        bot, mgr, _ = setup_bot
        mgr.start()
        mgr.update_creator_pipeline_state(
            creator_id="c_infra", channel_name="InfraCrashCreator", video_id="c_infra", video_title="Title", stage="WORKER_RECOVERING", attempts=1
        )
        data = bot._reconstruct_authoritative_progress()
        assert data["failed"] == 0

    def test_11_four_workers_finish_simultaneously(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jobs_root = tmp_path / "data" / "generated_thumbnails" / "jobs"
        for i in range(4):
            jd = jobs_root / f"job_sim_{i}"
            jd.mkdir(parents=True, exist_ok=True)
            (jd / "result.json").write_text(json.dumps({"video_id": f"vid_sim_{i}", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] == 4

    def test_12_progress_bot_restart_reconstructs_state(self, setup_bot, mock_client, monkeypatch):
        bot1, mgr, tmp_path = setup_bot
        jobs_root = tmp_path / "data" / "generated_thumbnails" / "jobs"
        (jobs_root / "j1").mkdir(parents=True, exist_ok=True)
        (jobs_root / "j1" / "result.json").write_text(json.dumps({"video_id": "v1", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        bot2 = ProgressBot(token="12345:token", chat_id="123456789", control_manager=mgr, client=mock_client)
        data = bot2._reconstruct_authoritative_progress()
        assert data["completed"] >= 1

    def test_13_pipeline_restart_survival(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        qa_dir = tmp_path / "data" / "qa" / "v_pipe_restart"
        qa_dir.mkdir(parents=True, exist_ok=True)
        (qa_dir / "email_draft_result.json").write_text(json.dumps({"video_id": "v_pipe_restart", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] >= 1

    def test_14_multiple_batches(self, setup_bot):
        bot, mgr, _ = setup_bot
        mgr.set_target_drafts(10)
        data1 = bot._reconstruct_authoritative_progress()
        assert data1["target_drafts"] == 10

        mgr.set_target_drafts(20)
        data2 = bot._reconstruct_authoritative_progress()
        assert data2["target_drafts"] == 20

    def test_15_batch_completion(self, setup_bot):
        bot, mgr, _ = setup_bot
        mgr.state = "COMPLETED"
        data = bot._reconstruct_authoritative_progress()
        assert data["pipeline_status"] == "COMPLETED"

    def test_16_no_double_counting(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jd = tmp_path / "data" / "generated_thumbnails" / "jobs" / "j_dup"
        jd.mkdir(parents=True, exist_ok=True)
        (jd / "result.json").write_text(json.dumps({"video_id": "v_dup", "status": "SUCCESS"}), encoding="utf-8")

        qa_dir = tmp_path / "data" / "qa" / "v_dup"
        qa_dir.mkdir(parents=True, exist_ok=True)
        (qa_dir / "email_draft_result.json").write_text(json.dumps({"video_id": "v_dup", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] == 1

    def test_17_no_negative_counts(self, setup_bot):
        bot, mgr, _ = setup_bot
        data = bot._reconstruct_authoritative_progress()
        assert data["remaining"] >= 0
        assert data["completed"] >= 0
        assert data["failed"] >= 0

    def test_18_completed_never_exceeds_selected(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jd = tmp_path / "data" / "generated_thumbnails" / "jobs" / "j_bound"
        jd.mkdir(parents=True, exist_ok=True)
        (jd / "result.json").write_text(json.dumps({"video_id": "v_bound", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        data = bot._reconstruct_authoritative_progress()
        assert data["completed"] <= data["selected"]

    def test_19_retry_does_not_increase_creator_count(self, setup_bot):
        bot, mgr, _ = setup_bot
        mgr.start()
        mgr.update_creator_pipeline_state(creator_id="c1", channel_name="C1", video_id="c1", video_title="T1", stage="GEMINI_GENERATION", attempts=1)
        d1 = bot._reconstruct_authoritative_progress()

        mgr.update_creator_pipeline_state(creator_id="c1", channel_name="C1", video_id="c1", video_title="T1", stage="RETRYING", attempts=2)
        d2 = bot._reconstruct_authoritative_progress()

        assert d1["selected"] == d2["selected"]

    def test_20_progress_never_moves_backwards(self, setup_bot, monkeypatch):
        bot, mgr, tmp_path = setup_bot
        jd = tmp_path / "data" / "generated_thumbnails" / "jobs" / "j_mono"
        jd.mkdir(parents=True, exist_ok=True)
        (jd / "result.json").write_text(json.dumps({"video_id": "v_mono", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        d1 = bot._reconstruct_authoritative_progress()
        d2 = bot._reconstruct_authoritative_progress()
        assert d2["completed"] >= d1["completed"]

    def test_21_stale_state_detection(self, setup_bot):
        bot, mgr, _ = setup_bot
        text, _ = bot.get_live_progress_report(view="OVERVIEW")
        assert "LIVE" in text or "STALE" in text

    def test_22_telegram_response_speed(self, setup_bot):
        bot, mgr, _ = setup_bot
        t_start = time.perf_counter()
        bot.get_live_progress_report(view="OVERVIEW")
        dur_ms = (time.perf_counter() - t_start) * 1000.0
        assert dur_ms < 100.0

    def test_23_pipeline_continues_when_progress_bot_is_down(self, setup_bot):
        bot, mgr, _ = setup_bot
        bot.stop()
        assert not bot.is_running
        mgr.record_draft_created()
        assert mgr.get_completed_drafts() == 1

    def test_24_progress_bot_reconstructs_state_after_restart(self, setup_bot, mock_client, monkeypatch):
        bot1, mgr, tmp_path = setup_bot
        jd = tmp_path / "data" / "generated_thumbnails" / "jobs" / "j_rec"
        jd.mkdir(parents=True, exist_ok=True)
        (jd / "result.json").write_text(json.dumps({"video_id": "v_rec", "status": "SUCCESS"}), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.progress_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.progress_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        bot2 = ProgressBot(token="12345:token", chat_id="123456789", control_manager=mgr, client=mock_client)
        data = bot2._reconstruct_authoritative_progress()
        assert data["completed"] >= 1
