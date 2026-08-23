"""
keyboards.py
============
Inline and Reply Keyboard builders for the 4 Telegram Bots architecture.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def build_results_reply_keyboard(role: str = "MEMBER") -> Dict[str, Any]:
    """
    Generate Telegram reply keyboard for AI Thumbnail Results Bot.
    """
    keyboard = [
        [{"text": "📊 Status"}, {"text": "📋 Recent"}],
        [{"text": "❌ Failed"}, {"text": "🔄 Retries"}],
        [{"text": "❓ Help"}],
    ]
    return {"keyboard": keyboard, "resize_keyboard": True, "one_time_keyboard": False}


def build_inline_approval_keyboard(video_id: str) -> Dict[str, Any]:
    """
    Generate Telegram inline keyboard for candidate video approval.
    """
    inline_keyboard = [
        [
            {"text": "✅ APPROVE", "callback_data": f"approve_{video_id}"},
            {"text": "❌ REJECT", "callback_data": f"reject_{video_id}"},
        ]
    ]
    return {"inline_keyboard": inline_keyboard}


def build_commander_inline_keyboard() -> Dict[str, Any]:
    """
    Generate Telegram inline keyboard for Commander Bot.
    """
    inline_keyboard = [
        [
            {"text": "▶️ START", "callback_data": "cmd_start"},
            {"text": "⏸️ PAUSE", "callback_data": "cmd_pause"},
            {"text": "⏹️ STOP", "callback_data": "cmd_stop"},
        ],
        [
            {"text": "📊 STATUS", "callback_data": "cmd_status"},
            {"text": "❓ HELP", "callback_data": "cmd_help"},
        ]
    ]
    return {"inline_keyboard": inline_keyboard}


def build_progress_reply_keyboard() -> Dict[str, Any]:
    """
    Generate Telegram reply keyboard for AI Thumbnail Progress Bot.
    """
    keyboard = [
        [{"text": "📊 Status"}, {"text": "👷 Workers"}],
        [{"text": "📋 Current Batch"}, {"text": "🔄 Refresh"}],
        [{"text": "❌ Failed"}, {"text": "🔄 Retrying"}],
        [{"text": "❓ Help"}],
    ]
    return {
        "keyboard": keyboard,
        "inline_keyboard": [],
        "resize_keyboard": True,
        "one_time_keyboard": False,
    }
