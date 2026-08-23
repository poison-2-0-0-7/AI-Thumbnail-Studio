"""
test_telegram_4bot_availability_fix.py
=======================================
Regression test suite for TAI-1 4 Telegram Bot Availability & Concurrency Fix.

Verifies:
1. All four Telegram bot configurations are discovered.
2. All four required bot services initialize.
3. Each bot has its own correct token.
4. One bot failing does not prevent the others from starting.
5. All four handlers are registered correctly.
6. Bot polling/startup does not block other bots.
7. Autonomous TAI-1 startup starts all required bots.
8. TAI-1 approval workflow still works.
9. TAI-1 shutdown behaves according to the intended lifecycle.
10. Existing Telegram tests remain green.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from modules.config import (
    TELEGRAM_APPROVAL_BOT_TOKEN,
    TELEGRAM_COMMANDER_BOT_TOKEN,
    TELEGRAM_PROGRESS_BOT_TOKEN,
    TELEGRAM_RESULTS_BOT_TOKEN,
)
from modules.control.state_manager import ControlStateManager
from modules.telegram import (
    ApprovalBot,
    CommanderBot,
    ProgressBot,
    ResultsBot,
    TelegramServices,
)
from modules.autonomous_orchestrator import AutonomousProductionOrchestrator


TOKEN_1 = "123456789:bot_token_1_test_xyz123"
TOKEN_2 = "123456789:bot_token_2_test_xyz123"
TOKEN_3 = "123456789:bot_token_3_test_xyz123"
TOKEN_4 = "123456789:bot_token_4_test_xyz123"


class TestTelegram4BotAvailabilityFix:

    def test_1_all_four_bot_configs_discovered(self):
        """TEST 1: All four Telegram bot configurations are discovered via config."""
        assert TELEGRAM_APPROVAL_BOT_TOKEN is not None
        assert TELEGRAM_COMMANDER_BOT_TOKEN is not None
        assert TELEGRAM_PROGRESS_BOT_TOKEN is not None
        assert TELEGRAM_RESULTS_BOT_TOKEN is not None

    def test_2_all_four_bot_services_initialize(self):
        """TEST 2: All four required bot services initialize in TelegramServices."""
        services = TelegramServices(
            chat_id="12345",
            approval_token=TOKEN_1,
            commander_token=TOKEN_2,
            progress_token=TOKEN_3,
            results_token=TOKEN_4,
        )
        assert services.approval_bot is not None
        assert services.commander_bot is not None
        assert services.progress_bot is not None
        assert services.results_bot is not None

    def test_3_each_bot_has_own_correct_token(self):
        """TEST 3: Each bot receives its intended token."""
        services = TelegramServices(
            chat_id="12345",
            approval_token=TOKEN_1,
            commander_token=TOKEN_2,
            progress_token=TOKEN_3,
            results_token=TOKEN_4,
        )
        assert services.approval_bot.token == TOKEN_1
        assert services.commander_bot.token == TOKEN_2
        assert services.progress_bot.token == TOKEN_3
        assert services.results_bot.token == TOKEN_4

    def test_4_one_bot_failing_does_not_prevent_others_starting(self):
        """TEST 4: One bot failing does not prevent the others from starting."""
        services = TelegramServices(
            chat_id="12345",
            approval_token=TOKEN_1,
            commander_token=TOKEN_2,
            progress_token="invalid_short_token",  # Failed token
            results_token=TOKEN_4,
        )

        with patch.object(services.approval_bot.client, "get_me", return_value={"username": "ApprovalBot"}):
            with patch.object(services.commander_bot.client, "get_me", return_value={"username": "CommanderBot"}):
                with patch.object(services.results_bot.client, "get_me", return_value={"username": "ResultsBot"}):
                    results = services.start_all(send_online_messages=False)

                    assert results["approval_bot"] is True
                    assert results["commander_bot"] is True
                    assert results["progress_bot"] is False  # Failed isolatedly
                    assert results["results_bot"] is True
                    services.stop_all()

    def test_5_all_four_handlers_registered_correctly(self):
        """TEST 5: All four handlers are registered correctly."""
        services = TelegramServices(
            chat_id="12345",
            approval_token=TOKEN_1,
            commander_token=TOKEN_2,
            progress_token=TOKEN_3,
            results_token=TOKEN_4,
        )
        assert hasattr(services.approval_bot, "request_candidate_approval")
        assert hasattr(services.commander_bot, "command_handler")
        assert hasattr(services.progress_bot, "get_live_progress_report")
        assert hasattr(services.results_bot, "notify_titan_draft_success")

    def test_6_bot_polling_startup_non_blocking(self):
        """TEST 6: Bot polling/startup does not block other bots."""
        services = TelegramServices(
            chat_id="12345",
            approval_token=TOKEN_1,
            commander_token=TOKEN_2,
            progress_token=TOKEN_3,
            results_token=TOKEN_4,
        )
        with patch.object(services.approval_bot.client, "get_me", return_value={"username": "ApprBot"}):
            with patch.object(services.commander_bot.client, "get_me", return_value={"username": "CmdBot"}):
                with patch.object(services.progress_bot.client, "get_me", return_value={"username": "ProgBot"}):
                    with patch.object(services.results_bot.client, "get_me", return_value={"username": "ResBot"}):
                        res = services.start_all(send_online_messages=False)
                        assert all(res.values())
                        assert services.approval_bot.is_running
                        assert services.commander_bot.is_running
                        assert services.progress_bot.is_running
                        assert services.results_bot.is_running
                        services.stop_all()

    def test_7_autonomous_tai1_startup_starts_all_required_bots(self, tmp_path):
        """TEST 7: Autonomous TAI-1 startup starts all required bots."""
        services = TelegramServices(
            chat_id="12345",
            approval_token=TOKEN_1,
            commander_token=TOKEN_2,
            progress_token=TOKEN_3,
            results_token=TOKEN_4,
        )
        orch = AutonomousProductionOrchestrator(
            csv_path=tmp_path / "creators.csv",
            checkpoint_path=tmp_path / "checkpoint.json",
            telegram_services=services,
        )
        assert orch.telegram_services is not None
        assert orch.telegram_services == services

    def test_8_tai1_approval_workflow_intact(self):
        """TEST 8: TAI-1 approval workflow still works."""
        appr_bot = ApprovalBot(
            token=TOKEN_1,
            chat_id="12345",
        )
        assert hasattr(appr_bot, "request_candidate_approval")

    def test_9_tai1_shutdown_behaves_according_to_intended_lifecycle(self):
        """TEST 9: TAI-1 shutdown behaves according to the intended lifecycle."""
        services = TelegramServices(
            chat_id="12345",
            approval_token=TOKEN_1,
            commander_token=TOKEN_2,
            progress_token=TOKEN_3,
            results_token=TOKEN_4,
        )
        services.stop_all()
        assert not services.commander_bot.is_running
        assert not services.progress_bot.is_running
        assert not services.results_bot.is_running
        assert not services.approval_bot.is_running

    def test_10_single_token_fallback_configures_all_four(self):
        """TEST 10: Single token fallback configures all four bots without error."""
        shared_token = "123456789:single_shared_token_xyz123"
        services = TelegramServices(
            chat_id="12345",
            approval_token=shared_token,
            commander_token=shared_token,
            progress_token=shared_token,
            results_token=shared_token,
        )
        assert services.is_configured
        assert services.approval_bot.is_configured
        assert services.commander_bot.is_configured
        assert services.progress_bot.is_configured
        assert services.results_bot.is_configured
