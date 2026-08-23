"""
client.py
=========
Lightweight, resilient HTTP client for the Telegram Bot API using requests.
Handles timeouts, network dropouts, long polling, and API errors without raising unhandled exceptions.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import requests
from loguru import logger


class TelegramClient:
    """Resilient HTTP client for Telegram Bot API."""

    def __init__(self, token: str, timeout: float = 30.0) -> None:
        self.token = token.strip() if token else ""
        self.base_url = f"https://api.telegram.org/bot{self.token}" if self.token else ""
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "AI-Thumbnail-Studio-Telegram/1.0"})

    @property
    def is_configured(self) -> bool:
        return bool(self.token and len(self.token) > 15 and ":" in self.token)

    def get_me(self) -> Optional[Dict[str, Any]]:
        """Verify token and get bot metadata."""
        if not self.is_configured:
            return None
        try:
            resp = self.session.get(f"{self.base_url}/getMe", timeout=min(10.0, self.timeout))
            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    return data.get("result")
            else:
                logger.warning(f"[TELEGRAM_CLIENT] getMe returned status {resp.status_code}")
        except Exception as exc:
            logger.debug(f"[TELEGRAM_CLIENT] getMe exception: {exc}")
        return None

    def send_message(
        self,
        chat_id: Union[str, int],
        text: str,
        parse_mode: str = "HTML",
        reply_markup: Optional[Dict[str, Any]] = None,
        disable_notification: bool = False,
    ) -> Dict[str, Any]:
        """
        Send formatted text message via Telegram API.

        Returns:
            Dict containing:
            - ok (bool): True if API returned 200 OK.
            - result (dict | None): Message object if ok=True.
            - error (str | None): Error description if ok=False.
            - status_code (int): HTTP status code.
        """
        if not self.is_configured:
            return {"ok": False, "result": None, "error": "TelegramClient is not configured with valid bot token", "status_code": 0}

        payload: Dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": text,
            "parse_mode": parse_mode,
            "disable_notification": disable_notification,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup

        try:
            resp = self.session.post(
                f"{self.base_url}/sendMessage",
                json=payload,
                timeout=self.timeout,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    return {"ok": True, "result": data.get("result"), "error": None, "status_code": 200}
                err_desc = data.get("description", "Unknown Telegram API error")
                logger.error(f"[TELEGRAM_CLIENT] sendMessage API error (200): {err_desc}")
                return {"ok": False, "result": None, "error": err_desc, "status_code": 200}
            else:
                try:
                    data = resp.json()
                    err_desc = data.get("description", resp.text[:200])
                except Exception:
                    err_desc = resp.text[:200]
                logger.error(f"[TELEGRAM_CLIENT] sendMessage HTTP error ({resp.status_code}): {err_desc}")
                return {"ok": False, "result": None, "error": err_desc, "status_code": resp.status_code}
        except Exception as exc:
            err_desc = f"Network Exception: {exc}"
            logger.error(f"[TELEGRAM_CLIENT] Exception sending message: {exc}")
            return {"ok": False, "result": None, "error": err_desc, "status_code": 0}

    def send_photo(
        self,
        chat_id: Union[str, int],
        photo: Union[str, Path, bytes],
        caption: Optional[str] = None,
        parse_mode: str = "HTML",
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Send a photo by local Path, URL string, or raw bytes with optional caption."""
        if not self.is_configured:
            return None

        data: Dict[str, Any] = {
            "chat_id": str(chat_id),
            "parse_mode": parse_mode,
        }
        if caption:
            data["caption"] = caption
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)

        try:
            if isinstance(photo, (str, Path)) and Path(photo).exists() and Path(photo).is_file():
                with open(photo, "rb") as f:
                    files = {"photo": f}
                    resp = self.session.post(
                        f"{self.base_url}/sendPhoto",
                        data=data,
                        files=files,
                        timeout=self.timeout,
                    )
            elif isinstance(photo, bytes):
                files = {"photo": ("image.jpg", photo, "image/jpeg")}
                resp = self.session.post(
                    f"{self.base_url}/sendPhoto",
                    data=data,
                    files=files,
                    timeout=self.timeout,
                )
            else:
                # String URL
                data["photo"] = str(photo)
                resp = self.session.post(
                    f"{self.base_url}/sendPhoto",
                    data=data,
                    timeout=self.timeout,
                )

            if resp.status_code == 200:
                data_json = resp.json()
                if data_json.get("ok"):
                    return data_json.get("result")
            else:
                logger.warning(f"[TELEGRAM_CLIENT] sendPhoto failed ({resp.status_code}): {resp.text[:200]}")
        except Exception as exc:
            logger.error(f"[TELEGRAM_CLIENT] Exception sending photo: {exc}")
        return None

    def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False,
    ) -> bool:
        """Acknowledge button tap callback query."""
        if not self.is_configured:
            return False

        payload: Dict[str, Any] = {
            "callback_query_id": callback_query_id,
            "show_alert": show_alert,
        }
        if text:
            payload["text"] = text

        try:
            resp = self.session.post(
                f"{self.base_url}/answerCallbackQuery",
                json=payload,
                timeout=min(10.0, self.timeout),
            )
            return resp.status_code == 200
        except Exception as exc:
            logger.debug(f"[TELEGRAM_CLIENT] answerCallbackQuery error: {exc}")
            return False

    def edit_message_text(
        self,
        chat_id: Union[str, int],
        message_id: int,
        text: str,
        parse_mode: str = "HTML",
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Edit text and reply markup of an existing Telegram message."""
        if not self.is_configured:
            return False

        payload: Dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup

        try:
            resp = self.session.post(
                f"{self.base_url}/editMessageText",
                json=payload,
                timeout=min(10.0, self.timeout),
            )
            return resp.status_code == 200
        except Exception as exc:
            logger.debug(f"[TELEGRAM_CLIENT] editMessageText error: {exc}")
            return False

    def edit_message_reply_markup(
        self,
        chat_id: Union[str, int],
        message_id: int,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Update or remove inline buttons after a user acts on them."""
        if not self.is_configured:
            return False

        payload: Dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": message_id,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup

        try:
            resp = self.session.post(
                f"{self.base_url}/editMessageReplyMarkup",
                json=payload,
                timeout=min(10.0, self.timeout),
            )
            return resp.status_code == 200
        except Exception as exc:
            logger.debug(f"[TELEGRAM_CLIENT] editMessageReplyMarkup error: {exc}")
            return False

    def get_updates(
        self,
        offset: Optional[int] = None,
        limit: int = 100,
        timeout: int = 10,
        allowed_updates: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Long poll incoming Telegram updates."""
        if not self.is_configured:
            return []

        params: Dict[str, Any] = {
            "limit": limit,
            "timeout": timeout,
        }
        if offset is not None:
            params["offset"] = offset
        if allowed_updates:
            params["allowed_updates"] = json.dumps(allowed_updates)

        try:
            resp = self.session.get(
                f"{self.base_url}/getUpdates",
                params=params,
                timeout=timeout + 5,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    return data.get("result", [])
                else:
                    err_desc = data.get("description", "Unknown Telegram getUpdates error")
                    logger.error(f"[TELEGRAM_CLIENT] getUpdates API error (200): {err_desc}")
            else:
                logger.error(f"[TELEGRAM_CLIENT] getUpdates HTTP error ({resp.status_code}): {resp.text[:200]}")
        except Exception as exc:
            logger.error(f"[TELEGRAM_CLIENT] getUpdates network exception: {exc}")
        return []
