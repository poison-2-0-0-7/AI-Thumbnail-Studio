"""
approval_bot.py
===============
Bot 1: Candidate Video Approval Bot.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Union
from loguru import logger

from modules.config import TELEGRAM_APPROVAL_BOT_TOKEN, TELEGRAM_CHAT_ID
from modules.telegram.client import TelegramClient
from modules.telegram.keyboards import build_inline_approval_keyboard


class ApprovalBot:
    """Bot 1: Candidate Video Approval Bot."""

    def __init__(
        self,
        token: Optional[str] = None,
        chat_id: Optional[Union[str, int]] = None,
        control_manager: Optional[Any] = None,
        client: Optional[TelegramClient] = None,
    ) -> None:
        self.token = (token or TELEGRAM_APPROVAL_BOT_TOKEN or "").strip()
        self.chat_id = str(chat_id or TELEGRAM_CHAT_ID or "").strip()
        self.control_manager = control_manager
        self.client = client or TelegramClient(token=self.token)
        self._running = False

    @property
    def is_configured(self) -> bool:
        return bool(self.client.is_configured and self.chat_id)

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        if not self.is_configured:
            return
        self._running = True
        logger.info("[APPROVAL_BOT] Bot 1 started.")

    def stop(self) -> None:
        self._running = False
        logger.info("[APPROVAL_BOT] Bot 1 stopped.")

    def request_candidate_approval(
        self,
        video_id: str,
        title: str,
        thumbnail_path: Optional[Any] = None,
        channel_title: Optional[str] = None,
    ) -> bool:
        """Request manual user approval for a candidate video."""
        if not self.is_configured:
            return False

        text = f"🎯 <b>CANDIDATE APPROVAL REQUIRED</b>\n\n<b>Channel:</b> {channel_title or 'Creator'}\n<b>Title:</b> {title}\n<b>Video ID:</b> <code>{video_id}</code>"
        kb = build_inline_approval_keyboard(video_id)

        try:
            if thumbnail_path and hasattr(thumbnail_path, "exists") and thumbnail_path.exists():
                res = self.client.send_photo(chat_id=self.chat_id, photo=thumbnail_path, caption=text, reply_markup=kb)
                return bool(res and res.get("ok"))
            res = self.client.send_message(chat_id=self.chat_id, text=text, reply_markup=kb)
            return bool(res and res.get("ok"))
        except Exception as exc:
            logger.warning("[APPROVAL_BOT] Error requesting approval: {exc}", exc=exc)
            return False
