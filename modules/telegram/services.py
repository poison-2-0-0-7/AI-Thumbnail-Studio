"""
services.py
===========
Central TelegramServices orchestrator managing the 4-Bot Telegram Architecture.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Union
from loguru import logger

from modules.config import (
    TELEGRAM_APPROVAL_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TELEGRAM_COMMANDER_BOT_TOKEN,
    TELEGRAM_PROGRESS_BOT_TOKEN,
    TELEGRAM_RESULTS_BOT_TOKEN,
)
from modules.telegram.approval_bot import ApprovalBot
from modules.telegram.commander_bot import CommanderBot
from modules.telegram.progress_bot import ProgressBot
from modules.telegram.results_bot import ResultsBot


class TelegramServices:
    """Central orchestrator managing all 4 Telegram bots."""

    def __init__(
        self,
        control_manager: Optional[Any] = None,
        chat_id: Optional[Union[str, int]] = None,
        approval_token: Optional[str] = None,
        commander_token: Optional[str] = None,
        progress_token: Optional[str] = None,
        results_token: Optional[str] = None,
    ) -> None:
        self.control_manager = control_manager
        self.chat_id = str(chat_id or TELEGRAM_CHAT_ID or "").strip()

        self.approval_bot = ApprovalBot(
            token=approval_token or TELEGRAM_APPROVAL_BOT_TOKEN,
            chat_id=self.chat_id,
            control_manager=self.control_manager,
        )
        self.commander_bot = CommanderBot(
            token=commander_token or TELEGRAM_COMMANDER_BOT_TOKEN,
            chat_id=self.chat_id,
            control_manager=self.control_manager,
        )
        self.progress_bot = ProgressBot(
            token=progress_token or TELEGRAM_PROGRESS_BOT_TOKEN,
            chat_id=self.chat_id,
            control_manager=self.control_manager,
        )
        self.results_bot = ResultsBot(
            token=results_token or TELEGRAM_RESULTS_BOT_TOKEN,
            chat_id=self.chat_id,
            control_manager=self.control_manager,
        )

    @property
    def is_configured(self) -> bool:
        return bool(
            self.approval_bot.is_configured
            or self.commander_bot.is_configured
            or self.progress_bot.is_configured
            or self.results_bot.is_configured
        )

    def start_all(self, send_online_messages: bool = True) -> Dict[str, bool]:
        """Start polling/services for all configured bots."""
        status = {}
        for name, bot in [
            ("approval_bot", self.approval_bot),
            ("commander_bot", self.commander_bot),
            ("progress_bot", self.progress_bot),
            ("results_bot", self.results_bot),
        ]:
            try:
                bot.start()
                status[name] = bot.is_running or bot.is_configured
            except Exception as exc:
                logger.error(f"[TELEGRAM_SERVICES] Error starting {name}: {exc}")
                status[name] = False
        return status

    def stop_all(self) -> None:
        """Stop all running bots."""
        for name, bot in [
            ("approval_bot", self.approval_bot),
            ("commander_bot", self.commander_bot),
            ("progress_bot", self.progress_bot),
            ("results_bot", self.results_bot),
        ]:
            try:
                bot.stop()
            except Exception as exc:
                logger.debug(f"[TELEGRAM_SERVICES] Error stopping {name}: {exc}")
