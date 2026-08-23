"""
notifications.py
================
Shared text formatting helpers for Telegram Bot notifications.
"""

from __future__ import annotations

from typing import Union


def format_subscriber_count(count: Union[int, float, str, None]) -> str:
    """Format numerical subscriber count to human readable notation (e.g. 87.5K, 1.2M)."""
    if count is None:
        return "N/A"
    try:
        val = float(count)
        if val >= 1_000_000:
            return f"{val / 1_000_000:.1f}M"
        if val >= 1_000:
            return f"{val / 1_000:.1f}K"
        return f"{int(val):,}"
    except Exception:
        return str(count)
