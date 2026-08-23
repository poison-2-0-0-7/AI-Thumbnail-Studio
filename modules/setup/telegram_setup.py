"""
telegram_setup.py
==================
Stage 12: Telegram Bot Setup & Connectivity Validator for TAI Setup Wizard.

Detects existing Telegram bot integration (TELEGRAM_BOT_TOKEN / TELEGRAM_MONITOR_BOT_TOKEN, TELEGRAM_CHAT_ID),
tests Telegram Bot API getMe identity, verifies target chat destination, and sends a safe setup verification message.
NEVER triggers production notifications during setup.
Masks bot tokens in display: ************ABCD.
"""

from __future__ import annotations

import os
import requests
from typing import Any, Dict, Optional, Tuple
from loguru import logger

from modules.config import TELEGRAM_CHAT_ID, TELEGRAM_MONITOR_BOT_TOKEN
from modules.setup.config_manager import mask_secret, update_env_variable


def validate_telegram_bot_configuration(send_test_msg: bool = False) -> Dict[str, Any]:
    """
    Stage 12: Inspects Telegram bot environment variables and performs Telegram Bot API connectivity test.
    """
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", os.getenv("TELEGRAM_MONITOR_BOT_TOKEN", TELEGRAM_MONITOR_BOT_TOKEN)).strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID).strip()

    res = {
        "bot_token_configured": bool(bot_token),
        "chat_id_configured": bool(chat_id),
        "bot_authenticated": False,
        "bot_username": None,
        "chat_reachable": False,
        "test_message_sent": False,
        "polling_conflict": "NONE",
        "credentials_secure": True,
        "checks": [],
        "passed": True,
    }

    if not bot_token:
        res["checks"].append({"name": "Telegram Bot Token", "status": "ℹ", "detail": "Optional / TELEGRAM_BOT_TOKEN not configured in .env", "type": "info"})
        return res

    masked_token = mask_secret(bot_token)
    res["checks"].append({"name": "Telegram Bot Token", "status": "✓", "detail": f"Token configured ({masked_token})", "type": "pass"})

    # 1. Verify Bot Identity via getMe API
    try:
        url = f"https://api.telegram.org/bot{bot_token}/getMe"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200 and resp.json().get("ok"):
            bot_data = resp.json().get("result", {})
            res["bot_authenticated"] = True
            res["bot_username"] = bot_data.get("username", "UnknownBot")
            res["checks"].append({"name": "Telegram Bot Auth", "status": "✓", "detail": f"Authenticated as @{res['bot_username']}", "type": "pass"})
        else:
            res["checks"].append({"name": "Telegram Bot Auth", "status": "✗", "detail": f"Bot token rejected by Telegram API (HTTP {resp.status_code})", "type": "fail"})
            res["passed"] = False
            return res
    except Exception as exc:
        logger.error(f"[SETUP_TELEGRAM] Telegram getMe error: {exc}")
        res["checks"].append({"name": "Telegram Bot Auth", "status": "✗", "detail": f"Connection error: {exc}", "type": "fail"})
        res["passed"] = False
        return res

    # 2. Verify Chat ID Destination
    if not chat_id:
        res["checks"].append({"name": "Telegram Chat ID", "status": "⚠", "detail": "TELEGRAM_CHAT_ID is missing in .env", "type": "warn"})
        return res

    res["checks"].append({"name": "Telegram Chat ID", "status": "✓", "detail": f"Destination Chat ID: {chat_id}", "type": "pass"})

    # 3. Optional Safe Test Message Delivery
    if send_test_msg:
        try:
            send_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            payload = {
                "chat_id": chat_id,
                "text": "🤖 *AI THUMBNAIL STUDIO (TAI) Setup*\n\n✓ Telegram Bot connection verified successfully!",
                "parse_mode": "Markdown",
            }
            resp_send = requests.post(send_url, json=payload, timeout=5)
            if resp_send.status_code == 200 and resp_send.json().get("ok"):
                res["test_message_sent"] = True
                res["chat_reachable"] = True
                res["checks"].append({"name": "Telegram Test Message", "status": "✓", "detail": "Test verification message delivered to chat", "type": "pass"})
            else:
                err_desc = resp_send.json().get("description", f"HTTP {resp_send.status_code}")
                res["checks"].append({"name": "Telegram Test Message", "status": "⚠", "detail": f"Message delivery error: {err_desc}", "type": "warn"})
        except Exception as exc:
            logger.error(f"[SETUP_TELEGRAM] Telegram sendMessage error: {exc}")
            res["checks"].append({"name": "Telegram Test Message", "status": "⚠", "detail": f"Message delivery error: {exc}", "type": "warn"})

    return res


def configure_telegram_credentials(bot_token: str, chat_id: str) -> Tuple[bool, bool]:
    """
    Saves Telegram Bot Token and Chat ID to .env file securely.
    """
    ok_tok = update_env_variable("TELEGRAM_BOT_TOKEN", bot_token.strip())
    ok_chat = update_env_variable("TELEGRAM_CHAT_ID", chat_id.strip())
    update_env_variable("TELEGRAM_MONITOR_BOT_TOKEN", bot_token.strip())
    return ok_tok, ok_chat
