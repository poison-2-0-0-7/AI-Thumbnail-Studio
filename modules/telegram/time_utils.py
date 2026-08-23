"""
time_utils.py
=============
Centralized Asia/Kolkata (IST) Timestamp & Human-Friendly Date Formatter for Telegram Monitor.

Rules & Formats:
----------------
- Timezone: Asia/Kolkata (IST, UTC+05:30).
- Today:     "Today, 12:25 PM"
- Yesterday: "Yesterday, 8:42 PM"
- Same Year: "20 Aug, 6:15 PM"
- Past Year: "20 Aug 2025, 6:15 PM"
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional, Union
import zoneinfo

IST = zoneinfo.ZoneInfo("Asia/Kolkata")


def parse_to_utc_datetime(val: Optional[Union[str, datetime]]) -> Optional[datetime]:
    """Parse string/datetime into timezone-aware UTC datetime."""
    if not val:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is None:
            return val.replace(tzinfo=timezone.utc)
        return val.astimezone(timezone.utc)

    val_str = str(val).strip()
    if not val_str or val_str.upper() in ("NEVER", "UNKNOWN", "JUST NOW", "N/A"):
        return None

    # Try ISO format
    try:
        dt = datetime.fromisoformat(val_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    # Try RFC822 format (common in email Date headers)
    try:
        dt = parsedate_to_datetime(val_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    return None


def format_telegram_datetime(val: Optional[Union[str, datetime]], fallback: str = "Just Now") -> str:
    """
    Canonical Asia/Kolkata (IST) presentation formatter for all Telegram output.

    Examples:
        Today, 12:25 PM
        Yesterday, 8:42 PM
        20 Aug, 6:15 PM
        20 Aug 2025, 6:15 PM
    """
    dt_utc = parse_to_utc_datetime(val)
    if not dt_utc:
        return fallback

    dt_ist = dt_utc.astimezone(IST)
    now_ist = datetime.now(timezone.utc).astimezone(IST)

    time_str = dt_ist.strftime("%I:%M %p").lstrip("0")

    today_date = now_ist.date()
    val_date = dt_ist.date()

    delta_days = (today_date - val_date).days

    if delta_days == 0:
        return f"Today, {time_str}"
    elif delta_days == 1:
        return f"Yesterday, {time_str}"
    elif dt_ist.year == now_ist.year:
        month_str = dt_ist.strftime("%b")
        return f"{dt_ist.day} {month_str}, {time_str}"
    else:
        month_year = dt_ist.strftime("%b %Y")
        return f"{dt_ist.day} {month_year}, {time_str}"


format_ist_timestamp = format_telegram_datetime
__all__ = ["format_telegram_datetime", "format_ist_timestamp", "parse_to_utc_datetime", "IST"]
