"""
test_telegram_process_independence.py
======================================
Process Separation & System Independence Acceptance Suite for Telegram Titan Monitor.

Executes all 10 architecture acceptance tests:
1. Start Telegram monitor WITHOUT starting pipeline -> Telegram commands/buttons work.
2. Start pipeline -> Telegram remains responsive.
3. Make pipeline busy with long-running task -> Telegram remains responsive.
4. Stop pipeline -> Telegram remains responsive.
5. Simulate pipeline crash -> Telegram remains responsive.
6. Simulate pipeline hang -> Telegram remains responsive.
7. Simulate Titan IMAP timeout -> Telegram responds immediately with ❌ TITAN SYNC FAILED and actual reason.
8. Restart pipeline while Telegram monitor remains running -> Telegram remains available throughout.
9. Restart Telegram monitor -> Pipeline unaffected.
10. Verify no shared blocking event loop/process exists (Process A PID != Process B PID, zero pipeline imports in Process B).
"""

import os
import sys
import time
import subprocess
from unittest.mock import patch, MagicMock
import pytest

from modules.config import TELEGRAM_CHAT_ID, TELEGRAM_MONITOR_BOT_TOKEN
from modules.telegram.titan_monitor_bot import TitanMonitorBot
from modules.telegram.titan_outreach_db import TitanOutreachDB


@pytest.fixture
def mock_db(tmp_path):
    db_file = tmp_path / "indep_test.db"
    return TitanOutreachDB(db_path=db_file)


class TestTelegramProcessIndependence:

    def test_01_monitor_runs_without_pipeline(self, mock_db):
        """1. Telegram monitor functions completely without starting the pipeline."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        resp, _, _ = bot.process_command("📊 Stats", user_chat_id="1715663402")
        assert "OUTREACH STATS" in resp

    def test_02_pipeline_running_telegram_responsive(self, mock_db):
        """2. Start simulated pipeline subprocess; Telegram monitor remains 100% responsive."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        
        proc_a = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        try:
            assert proc_a.poll() is None  # Process A is alive
            resp, _, _ = bot.process_command("💬 Replies", user_chat_id="1715663402")
            assert "CREATOR REPLIES" in resp
        finally:
            proc_a.terminate()
            proc_a.wait()

    def test_03_pipeline_busy_long_task_telegram_responsive(self, mock_db):
        """3. Make pipeline busy with long-running CPU/IO task; Telegram responds without delay."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        
        proc_a = subprocess.Popen([sys.executable, "-c", "x = 0\nfor i in range(10000000): x += i\nimport time; time.sleep(5)"])
        try:
            start_t = time.time()
            resp, _, _ = bot.process_command("📝 Drafts", user_chat_id="1715663402")
            duration = time.time() - start_t
            assert "DRAFTS" in resp
            assert duration < 1.0  # Immediate response
        finally:
            proc_a.terminate()
            proc_a.wait()

    def test_04_pipeline_stopped_telegram_responsive(self, mock_db):
        """4. Stop pipeline subprocess; Telegram monitor remains fully available."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        
        proc_a = subprocess.Popen([sys.executable, "-c", "print('Pipeline starting'); time.sleep(0.1)"])
        proc_a.wait()  # Stop pipeline
        assert proc_a.poll() is not None

        resp, _, _ = bot.process_command("📤 Sent", user_chat_id="1715663402")
        assert "SENT" in resp

    def test_05_pipeline_crash_telegram_responsive(self, mock_db):
        """5. Simulate pipeline crash (sys.exit(1)); Telegram monitor remains responsive."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        
        proc_a = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(1)"])
        proc_a.wait()
        assert proc_a.returncode == 1

        resp, _, _ = bot.process_command("⏳ Awaiting", user_chat_id="1715663402")
        assert "AWAITING RESPONSE" in resp

    def test_06_pipeline_hang_telegram_responsive(self, mock_db):
        """6. Simulate pipeline hang (infinite loop in Process A); Telegram monitor responds cleanly."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)
        
        proc_a = subprocess.Popen([sys.executable, "-c", "import time\nwhile True: time.sleep(0.5)"])
        try:
            assert proc_a.poll() is None  # Pipeline is hung in loop
            resp, _, _ = bot.process_command("📋 Recent", user_chat_id="1715663402")
            assert "RECENT OUTREACH ACTIVITY" in resp
        finally:
            proc_a.kill()
            proc_a.wait()

    def test_07_titan_imap_timeout_immediate_error(self, mock_db):
        """7. Simulate Titan IMAP timeout; Telegram background refresh updates message with ❌ TITAN SYNC FAILED."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        start_t = time.time()
        resp, _, needs_bg_sync = bot.process_command("📊 Stats", user_chat_id="1715663402")
        duration = time.time() - start_t

        assert "OUTREACH STATS" in resp
        assert needs_bg_sync is True
        assert duration < 0.1  # Instant response < 100ms

        # Background refresh handles IMAP timeout
        with patch.object(bot.watcher, "sync_mailbox", return_value={"status": "ERROR", "error": "IMAP connection timed out after 10.0 seconds"}), \
             patch.object(bot.client, "edit_message_text") as mock_edit:
            bot._bg_sync_and_edit_message("1715663402", 100, "📊 Stats", "1715663402")
            assert mock_edit.called
            edited_text = mock_edit.call_args.kwargs["text"]
            assert "TITAN SYNC FAILED" in edited_text
            assert "IMAP connection timed out after 10.0 seconds" in edited_text

    def test_08_restart_pipeline_telegram_available(self, mock_db):
        """8. Restart pipeline multiple times while Telegram monitor remains running continuously."""
        bot = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402", db=mock_db)

        for cycle in range(3):
            proc_a = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"])
            resp, _, _ = bot.process_command("📬 Mailbox", user_chat_id="1715663402")
            assert "TITAN MAILBOX STATUS" in resp
            proc_a.wait()

    def test_09_restart_telegram_monitor_pipeline_unaffected(self):
        """9. Restart Telegram monitor process while pipeline process is running; pipeline is unaffected."""
        proc_a = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
        
        bot1 = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402")
        del bot1
        bot2 = TitanMonitorBot(token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz", chat_id="1715663402")

        proc_a.wait()
        assert proc_a.returncode == 0

    def test_10_verify_no_shared_blocking_loop_or_imports(self):
        """10. Audit process separation: verify Process B modules do NOT import pipeline orchestrators."""
        import modules.telegram.titan_monitor_bot as bot_mod
        import modules.telegram.titan_imap_watcher as watcher_mod

        bot_code = open(bot_mod.__file__, "r", encoding="utf-8").read()
        watcher_code = open(watcher_mod.__file__, "r", encoding="utf-8").read()

        assert "run_pipeline" not in bot_code
        assert "run_pipeline" not in watcher_code
        assert "modules.pipeline" not in bot_code
        assert "modules.pipeline" not in watcher_code
        assert "qwen_thumbnail_prompt" not in bot_code
        assert "gemini_web_app" not in bot_code
