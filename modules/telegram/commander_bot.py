"""
commander_bot.py
================
Bot 2: AI Thumbnail Commander Bot.

Features:
1. Real Telegram Polling Loop (getUpdates).
2. Command and Reply/Inline Keyboard Button Dispatching.
3. Asynchronous Non-Blocking Execution (<100ms Telegram response time).
4. Dashboard, Approval, and Attention Event Rendering.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from loguru import logger

from modules.config import TELEGRAM_CHAT_ID, TELEGRAM_COMMANDER_BOT_TOKEN
from modules.control.command_handler import CommandHandler
from modules.telegram.client import TelegramClient
from modules.telegram.keyboards import build_commander_inline_keyboard


class CommanderBot:
    """Bot 2: AI Thumbnail Commander Bot."""

    def __init__(
        self,
        token: Optional[str] = None,
        chat_id: Optional[Union[str, int]] = None,
        control_manager: Optional[Any] = None,
        client: Optional[TelegramClient] = None,
        poll_interval_seconds: float = 0.5,
    ) -> None:
        self.token = (token or TELEGRAM_COMMANDER_BOT_TOKEN or "").strip()
        self.chat_id = str(chat_id or TELEGRAM_CHAT_ID or "").strip()
        self.control_manager = control_manager
        self.client = client or TelegramClient(token=self.token)
        self.poll_interval_seconds = poll_interval_seconds

        if isinstance(control_manager, CommandHandler):
            self.command_handler = control_manager
        else:
            self.command_handler = CommandHandler(
                state_manager=control_manager,
                authorized_chat_id=self.chat_id,
            )

        # Register event listeners on ControlStateManager if supported
        if self.control_manager:
            if hasattr(self.control_manager, "add_approval_listener"):
                self.control_manager.add_approval_listener(self._on_approval_event)
            if hasattr(self.control_manager, "add_attention_listener"):
                self.control_manager.add_attention_listener(self._on_attention_event)

        self._running = False
        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._last_update_offset: Optional[int] = None
        self._lock = threading.Lock()
        self._last_dashboard_message_id: Optional[int] = None

    @property
    def is_configured(self) -> bool:
        return bool(self.client.is_configured and self.chat_id)

    @property
    def is_running(self) -> bool:
        return self._running and (self._poll_thread is not None and self._poll_thread.is_alive())

    @property
    def is_paused(self) -> bool:
        if self.control_manager and hasattr(self.control_manager, "is_pause_requested"):
            return self.control_manager.is_pause_requested()
        return False

    def start(self) -> None:
        if not self.is_configured:
            logger.info("[COMMANDER_BOT] Commander Bot not fully configured (token/chat_id missing). Service idle.")
            return

        with self._lock:
            if self.is_running:
                return
            self._stop_event.clear()
            self._running = True
            self._poll_thread = threading.Thread(target=self._poll_loop, name="CommanderBotPollLoop", daemon=True)
            self._poll_thread.start()
            logger.info("[COMMANDER_BOT] Bot 2 Commander Bot started.")

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=3.0)
        self._poll_thread = None
        logger.info("[COMMANDER_BOT] Bot 2 Commander Bot stopped.")

    def _poll_loop(self) -> None:
        """Background long-polling loop for Telegram updates."""
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                logger.debug(f"[COMMANDER_BOT] Poll loop exception: {exc}")
            time.sleep(self.poll_interval_seconds)

    def poll_once(self) -> int:
        """Poll Telegram API once for updates and dispatch commands."""
        if not self.is_configured:
            return 0

        updates_processed = 0
        try:
            updates = self.client.get_updates(offset=self._last_update_offset, timeout=1)
            for update in updates:
                up_id = update.get("update_id")
                if up_id is not None:
                    self._last_update_offset = up_id + 1

                # Handle callback query (inline keyboard buttons)
                cb_query = update.get("callback_query")
                if cb_query:
                    cb_id = cb_query.get("id")
                    cb_data = cb_query.get("data", "")
                    sender_id = str(cb_query.get("from", {}).get("id", ""))
                    if cb_id:
                        self.client.answer_callback_query(cb_id, text="Processing...")
                    if cb_data:
                        self._process_incoming_message(cb_data, sender_chat_id=sender_id)
                        updates_processed += 1
                    continue

                # Handle normal text message
                msg = update.get("message")
                if not msg:
                    continue

                sender_id = str(msg.get("chat", {}).get("id", ""))
                text = str(msg.get("text", "")).strip()
                if text:
                    self._process_incoming_message(text, sender_chat_id=sender_id)
                    updates_processed += 1

        except Exception as exc:
            logger.debug(f"[COMMANDER_BOT] poll_once error: {exc}")

        return updates_processed

    def _process_incoming_message(self, text: str, sender_chat_id: Union[str, int]) -> Tuple[bool, str]:
        """Process incoming command or keyboard button text."""
        success, response_text = self.command_handler.handle_command(text, sender_chat_id=sender_chat_id)

        # Send response via Telegram client if configured
        if self.is_configured:
            kb = build_commander_inline_keyboard()
            self.client.send_message(
                chat_id=sender_chat_id or self.chat_id,
                text=response_text,
                reply_markup=kb,
            )

        return success, response_text

    def _handle_command(self, text: str, sender_chat_id: Optional[Union[str, int]] = None) -> Tuple[bool, str]:
        """Backward-compatible helper method."""
        return self._process_incoming_message(text, sender_chat_id=sender_chat_id or self.chat_id)

    def send_or_update_dashboard(self) -> bool:
        """Send or update the main Commander dashboard on Telegram."""
        if not self.is_configured:
            return False

        success, status_text = self.command_handler.get_status_report()
        kb = build_commander_inline_keyboard()

        header = "🟢 <b>AI THUMBNAIL STUDIO COMMANDER</b>\n\n"
        full_text = header + status_text

        if self._last_dashboard_message_id:
            edited = self.client.edit_message_text(
                chat_id=self.chat_id,
                message_id=self._last_dashboard_message_id,
                text=full_text,
                reply_markup=kb,
            )
            if edited:
                return True

        res = self.client.send_message(chat_id=self.chat_id, text=full_text, reply_markup=kb)
        if res and isinstance(res, dict) and (res.get("ok") or "message_id" in res or "result" in res):
            msg_obj = res.get("result", res)
            if isinstance(msg_obj, dict):
                self._last_dashboard_message_id = msg_obj.get("message_id")
            return True
        return False

    def _on_approval_event(self, event_type: str, details: Dict[str, Any]) -> None:
        """Event listener callback for candidate approval events."""
        if event_type == "APPROVE" and self.is_configured:
            c_name = details.get("channel_name", "Creator")
            title = details.get("title", "Video")
            v_id = details.get("video_id", "")
            msg = f"✅ <b>CREATOR APPROVED</b>\n\n<b>Creator:</b> {c_name}\n<b>Video:</b> {title}\n<b>Video ID:</b> <code>{v_id}</code>"
            self.client.send_message(chat_id=self.chat_id, text=msg)

    def _on_attention_event(self, ev: Any) -> None:
        """Event listener callback for attention events."""
        if not self.is_configured:
            return
        e_type = getattr(ev, "event_type", "")
        c_name = getattr(ev, "creator_name", "Creator")
        title = getattr(ev, "title", "Video")
        reason = getattr(ev, "reason", "Attention event")

        if e_type == "EMAIL_FOUND":
            msg = f"🎯 <b>EMAIL FOUND</b>\n\n<b>Creator:</b> {c_name}\n<b>Video:</b> {title}\n<b>Reason:</b> {reason}"
            self.client.send_message(chat_id=self.chat_id, text=msg)
        elif e_type == "NO_EMAIL":
            msg = f"⚠️ <b>EMAIL NOT FOUND</b>\n\n<b>Creator:</b> {c_name}\n<b>Video:</b> {title}\n<b>Reason:</b> {reason}"
            self.client.send_message(chat_id=self.chat_id, text=msg)
