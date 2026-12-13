"""
modules/youtube_about_button_filter.py
======================================
Fast Sub-300ms HTTP / DOM Pre-Filter for YouTube "View email address" Button.

Inspects YouTube channel About metadata without launching a browser.
Determines whether a creator channel actually has the business email inquiry button enabled.
Channels without the button are eliminated immediately, saving 100% of browser launch resources.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any, Dict, Optional, Tuple

from loguru import logger
import requests

from modules.creator_contact_discovery import _http_get, HTTP_TIMEOUT_SECONDS


def format_channel_about_url(channel_url_or_handle: str) -> str:
    """Formats canonical YouTube /about URL from URL, handle, or channel ID."""
    raw = (channel_url_or_handle or "").strip()
    if not raw:
        return ""
    if "/about" in raw:
        return raw.split("?")[0]
    
    clean = raw.rstrip("/")
    if "watch?v=" in clean or "youtu.be/" in clean:
        return ""
    if clean.startswith("@"):
        return f"https://www.youtube.com/{clean}/about"
    elif clean.startswith("UC") and len(clean) >= 20:
        return f"https://www.youtube.com/channel/{clean}/about"
    elif clean.startswith("http"):
        return f"{clean}/about"
    else:
        return f"https://www.youtube.com/@{clean.lstrip('@')}/about"


def check_channel_has_business_email_button(
    channel_url_or_handle: str,
    creator_name: str = "",
    html_text_override: Optional[str] = None,
) -> Tuple[bool, Optional[str], Dict[str, Any]]:
    """
    Sub-300ms inspection checking if a YouTube channel has the 'View email address' button enabled.

    Returns:
        (has_button: bool, canonical_about_url: Optional[str], metadata: dict)
    """
    about_url = format_channel_about_url(channel_url_or_handle)
    if not about_url and not html_text_override:
        return False, None, {"reason": "EMPTY_CHANNEL_URL"}

    html_text = html_text_override
    if html_text is None:
        try:
            resp = _http_get(about_url, timeout=HTTP_TIMEOUT_SECONDS)
            if resp.status_code != 200 or not resp.text:
                logger.debug(f"[BUTTON_FILTER] HTTP {resp.status_code} for {about_url}")
                return False, about_url, {"http_status": resp.status_code}
            html_text = resp.text
        except Exception as exc:
            logger.debug(f"[BUTTON_FILTER] Exception fetching {about_url}: {exc}")
            return False, about_url, {"error": str(exc)}

    # 1. Inspect ytInitialData JSON for explicit business email flags
    m = re.search(r'var ytInitialData = ({.*?});</script>', html_text, re.DOTALL)
    if not m:
        m = re.search(r'ytInitialData\s*=\s*({.+?});', html_text, re.DOTALL)

    meta: Dict[str, Any] = {"canonical_url": about_url}

    if m:
        try:
            data = json.loads(m.group(1))
            # Scan for showBusinessEmail, businessEmailRenderer, or viewEmailButton
            data_str = m.group(1)
            
            if (
                '"showBusinessEmail":true' in data_str
                or '"showBusinessEmail": true' in data_str
                or 'businessEmailRenderer' in data_str
                or 'View email address' in data_str
                or 'view-email-button' in data_str
                or 'channelExternalLinkViewModel' in data_str and 'email' in data_str.lower()
            ):
                meta["has_business_email_flag"] = True
                return True, about_url, meta

        except Exception as exc:
            logger.debug(f"[BUTTON_FILTER] ytInitialData parse note: {exc}")

    # 2. Raw HTML pattern fallback
    raw_patterns = [
        r'showBusinessEmail["\']?\s*:\s*true',
        r'View email address',
        r'view-email-button',
        r'business_email',
        r'For business inquiries',
    ]
    for pat in raw_patterns:
        if re.search(pat, html_text, re.IGNORECASE):
            meta["raw_match"] = pat
            return True, about_url, meta

    return False, about_url, {"reason": "NO_BUSINESS_EMAIL_BUTTON_DETECTED"}
