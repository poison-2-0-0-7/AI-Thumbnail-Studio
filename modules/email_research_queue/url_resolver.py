"""
url_resolver.py
===============
Canonical YouTube channel home URL resolution utility.
Resolves creator's YouTube CHANNEL HOME PAGE URL (not individual video watch URLs).
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional
from loguru import logger


def is_valid_channel_home_url(url: str) -> bool:
    """
    Returns True if url points to a YouTube channel home page (handle, channel ID, custom URL, or user page).
    """
    u = str(url).strip()
    if not u or "youtube.com" not in u:
        return False
    if "/watch" in u or "v=" in u or "youtu.be/" in u:
        return False
    return any(p in u for p in ["/@", "/channel/", "/c/", "/user/"])


def resolve_channel_home_url(creator_data: Dict[str, Any] | Any) -> str:
    """
    Resolves canonical YouTube channel home URL from creator item/metadata.

    Preference Order:
    1. Existing valid channel URL (e.g., https://www.youtube.com/@handle or /channel/UC...)
    2. Explicit channel_id (e.g. UC123456 -> https://www.youtube.com/channel/UC123456)
    3. Resolve via YouTube oEmbed API for video_url if available
    4. Fallback to video_url if resolution fails
    """
    if isinstance(creator_data, dict):
        chan_url = str(creator_data.get("channel_url", "")).strip()
        chan_id = str(creator_data.get("channel_id", "")).strip()
        video_url = str(creator_data.get("video_url", "")).strip()
        video_id = str(creator_data.get("video_id", "")).strip()
    else:
        chan_url = str(getattr(creator_data, "channel_url", "")).strip()
        chan_id = str(getattr(creator_data, "channel_id", "")).strip()
        video_url = str(getattr(creator_data, "video_url", "")).strip()
        video_id = str(getattr(creator_data, "video_id", "")).strip()

    # 1. Existing valid channel home URL
    if chan_url and is_valid_channel_home_url(chan_url):
        return chan_url

    # 2. Channel ID URL if valid 24-char UC...
    if chan_id and chan_id.startswith("UC") and len(chan_id) >= 20:
        return f"https://www.youtube.com/channel/{chan_id}"

    # 3. Resolve via YouTube oEmbed API using video_url / video_id
    v_url = video_url
    if not v_url and video_id:
        v_url = f"https://www.youtube.com/watch?v={video_id}"

    if v_url:
        try:
            oembed_endpoint = f"https://www.youtube.com/oembed?url={urllib.parse.quote(v_url)}&format=json"
            req = urllib.request.Request(oembed_endpoint, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    author_url = data.get("author_url", "").strip()
                    if author_url and is_valid_channel_home_url(author_url):
                        logger.info(f"[URL_RESOLVER] Resolved channel home URL via oEmbed: {author_url}")
                        return author_url
        except Exception as exc:
            logger.debug(f"[URL_RESOLVER] oEmbed resolution skipped for {v_url}: {exc}")

    # 4. Do NOT fallback to video watch URL (must return empty string if resolution fails)
    c_name = getattr(creator_data, "channel_name", "") if not isinstance(creator_data, dict) else creator_data.get("channel_name", "")
    logger.warning(
        f"[URL_RESOLVER] Could not resolve canonical YouTube channel home URL for creator "
        f"(video_id='{video_id}', video_url='{video_url}', channel_name='{c_name}')"
    )
    return ""
