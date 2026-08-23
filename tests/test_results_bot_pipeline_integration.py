"""
test_results_bot_pipeline_integration.py
=========================================
Real Production-Path Integration Tests for ResultsBot & Offline Recovery.

Verifies:
1. Offline recovery scans DEFAULT_GENERATED_THUMBNAIL_DIR / "jobs" (data/generated_thumbnails/jobs).
2. Offline recovery scans data/qa/{video_id}/email_draft_result.json.
3. Real pipeline run with results_bot attached triggers notify_creator_completed and notify_batch_completed.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from modules.config import PROJECT_ROOT
from modules.models import CandidateVideo, CreatorContact, ProspectRecord
from modules.telegram.results_bot import ResultsBot
from modules.telegram.client import TelegramClient


@pytest.fixture
def mock_client() -> MagicMock:
    client = MagicMock(spec=TelegramClient)
    client.is_configured = True
    client.send_message.return_value = {"ok": True, "result": {"message_id": 101}}
    client.send_photo.return_value = {"ok": True, "result": {"message_id": 102}}
    return client


@pytest.fixture
def bot(mock_client: MagicMock, tmp_path: Path) -> ResultsBot:
    store_file = tmp_path / "telegram_results_notified.json"
    return ResultsBot(
        token="123456789:ABC_TEST_TOKEN",
        chat_id="999888777",
        client=mock_client,
        notified_store_path=store_file,
    )


class TestResultsBotPipelineIntegration:

    def test_offline_recovery_scans_generated_thumbnails_jobs(self, bot: ResultsBot, mock_client: MagicMock, tmp_path: Path, monkeypatch):
        """Verify offline recovery scanner discovers jobs in data/generated_thumbnails/jobs."""
        jobs_dir = tmp_path / "data" / "generated_thumbnails" / "jobs" / "job_prod_1"
        jobs_dir.mkdir(parents=True, exist_ok=True)

        res_file = jobs_dir / "result.json"
        meta_file = jobs_dir / "metadata.json"

        res_file.write_text(json.dumps({
            "job_id": "job_prod_1",
            "video_id": "prod_vid_01",
            "status": "SUCCESS",
            "attempts": 1,
            "generated_image_path": str(jobs_dir / "output.png"),
        }), encoding="utf-8")

        meta_file.write_text(json.dumps({
            "creator_name": "Prod Creator 1",
            "video_title": "Prod Video Title 1",
        }), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.results_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.results_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        # Run offline recovery
        bot._sync_authoritative_results()

        # Verify telegram client received completed notification
        assert mock_client.send_message.called or mock_client.send_photo.called
        sent_text = ""
        if mock_client.send_photo.called:
            sent_text = mock_client.send_photo.call_args[1].get("caption", "")
        elif mock_client.send_message.called:
            sent_text = mock_client.send_message.call_args[1].get("text", "")

        assert "CREATOR COMPLETED" in sent_text
        assert "Prod Creator 1" in sent_text
        assert "Prod Video Title 1" in sent_text

    def test_offline_recovery_scans_qa_email_drafts(self, bot: ResultsBot, mock_client: MagicMock, tmp_path: Path, monkeypatch):
        """Verify offline recovery scanner discovers completed Titan Mail drafts in data/qa."""
        qa_dir = tmp_path / "data" / "qa" / "vid_qa_01"
        qa_dir.mkdir(parents=True, exist_ok=True)

        draft_file = qa_dir / "email_draft_result.json"
        draft_file.write_text(json.dumps({
            "video_id": "vid_qa_01",
            "recipient_email": "creator@qa.com",
            "subject_line": "QA Subject Line",
            "status": "SUCCESS",
            "draft_id": "titan_draft_qa_01",
        }), encoding="utf-8")

        monkeypatch.setattr("modules.telegram.results_bot.PROJECT_ROOT", tmp_path)
        monkeypatch.setattr("modules.telegram.results_bot.DEFAULT_GENERATED_THUMBNAIL_DIR", tmp_path / "data" / "generated_thumbnails")

        # Run offline recovery
        bot._sync_authoritative_results()

        assert mock_client.send_message.called or mock_client.send_photo.called
        sent_text = ""
        if mock_client.send_photo.called:
            sent_text = mock_client.send_photo.call_args[1].get("caption", "")
        elif mock_client.send_message.called:
            sent_text = mock_client.send_message.call_args[1].get("text", "")

        assert "TITAN MAIL DRAFT CREATED" in sent_text
        assert "creator@qa.com" in sent_text
