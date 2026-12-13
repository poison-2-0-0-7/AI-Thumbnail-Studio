"""
youtube_metadata.py
====================

Module 2 — YouTube Metadata Extractor for the AI Thumbnail Outreach
Automation system.

Responsibility
--------------
Given a YouTube URL (typically supplied via a :class:`Creator` record
from Module 1), extract *every* piece of metadata a later AI thumbnail
pipeline will need:

* Video ID, title, description, channel name & ID, upload date,
  duration, view/like counts, thumbnail URL, categories, tags, language.
* Full transcript text, assembled from the highest-priority caption
  track available (manual English → auto-generated English → any manual
  → any auto-generated).

Out of scope
------------
This module **never** downloads the video binary, analyses pixel
content, generates AI prompts, talks to Gemini or Stable Diffusion,
or sends emails.  Those are the exclusive responsibilities of later
modules.

Caching
-------
Every successful extraction is persisted to
``data/metadata/{video_id}.json``.  Subsequent calls for the same video
load from the cache without hitting YouTube, making the system resilient
to transient network failures and respectful of YouTube's rate limits.

Authentication
--------------
YouTube increasingly demands a bot-check ("Sign in to confirm you're
not a bot") for anonymous requests.  To avoid this without requiring
the user to manually export ``cookies.txt``, this module automatically
tries to source cookies from an installed browser, in order: Chrome,
then Edge, then Firefox (see :func:`_resolve_cookie_browser`).  If none
are available, extraction proceeds unauthenticated and a clean warning
is logged; requests that specifically require sign-in raise
:class:`AuthenticationError`.

Public API
----------
- :func:`extract_video_id` — parse a YouTube URL into its 11-char ID.
- :func:`extract_metadata` — fetch full metadata via yt-dlp.
- :func:`extract_transcript` — fetch transcript via youtube-transcript-api.
- :func:`save_metadata` — persist a :class:`VideoMetadata` to JSON.
- :func:`load_cached_metadata` — load a previously-cached record.
- :func:`process_video` — orchestrate the complete pipeline.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Optional, Union

import requests
import yt_dlp
from loguru import logger
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from youtube_transcript_api import (
    CouldNotRetrieveTranscript,
    NoTranscriptFound,
    TranscriptsDisabled,
    YouTubeTranscriptApi,
)
from youtube_transcript_api import VideoUnavailable as TranscriptVideoUnavailable

from modules.csv_reader import Creator
from modules.models import ChannelMetadata, VideoMetadata



# ---------------------------------------------------------------------------
# Configuration constants
# ---------------------------------------------------------------------------

#: Directory where log files are written.
_LOG_DIR: Path = Path(__file__).resolve().parent.parent / "logs"

#: Log file for this module.
_LOG_FILE: Path = _LOG_DIR / "module2.log"

#: Default directory for cached metadata JSON files.
DEFAULT_CACHE_DIR: Path = Path(__file__).resolve().parent.parent / "data" / "metadata"

#: Maximum retries for transient yt-dlp network failures.
_MAX_RETRY_ATTEMPTS: int = 3

#: Minimum wait (seconds) between retry attempts.
_RETRY_WAIT_MIN_SECONDS: float = 2.0

#: Maximum wait (seconds) between retry attempts.
_RETRY_WAIT_MAX_SECONDS: float = 10.0

#: Accepted YouTube video ID characters (YouTube's actual charset).
_VIDEO_ID_CHARSET: str = r"[A-Za-z0-9_-]{11}"

#: Regex for all supported YouTube URL formats.
_YOUTUBE_URL_RE: re.Pattern[str] = re.compile(
    r"^https://(?:www\.)?(?:"
    r"youtube\.com/watch\?(?:[^&]*&)*v=(?P<id_long>" + _VIDEO_ID_CHARSET + r")(?:[&?#\s].*)?$"
    r"|"
    r"youtube\.com/shorts/(?P<id_shorts>" + _VIDEO_ID_CHARSET + r")(?:[?#/\s].*)?$"
    r"|"
    r"youtu\.be/(?P<id_short>" + _VIDEO_ID_CHARSET + r")(?:[?#/\s].*)?$"
    r")"
)

#: yt-dlp options that guarantee metadata-only extraction.
_YDL_OPTIONS: dict = {
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "skip_download": True,
    "writeinfojson": False,
    "writethumbnail": False,
    "extract_flat": False,
}

#: YouTube error substrings that indicate a permanent failure (no retry).
_PERMANENT_ERROR_SIGNATURES: tuple[str, ...] = (
    "private video",
    "video unavailable",
    "has been removed",
    "no longer available",
    "age-restricted",
    "sign in to confirm your age",
    "this video is not available",
    "video is age restricted",
    "members-only",
    "not available in your country",
    "not made this video available in your country",
    "blocked it in your country",
)

#: Substrings specific to YouTube's region-blocking messages, used to give
#: region restriction its own human-readable reason (a subset of the
#: permanent-error signatures above).
_REGION_ERROR_SIGNATURES: tuple[str, ...] = (
    "not available in your country",
    "not made this video available in your country",
    "blocked it in your country",
)

#: YouTube error substrings indicating yt-dlp needs an authenticated
#: session (the "Sign in to confirm you're not a bot" bot-check). These
#: are checked *before* the permanent-error signatures above: retrying
#: without valid cookies will only reproduce the same failure, so this
#: is treated as its own category rather than a generic transient error.
_AUTHENTICATION_ERROR_SIGNATURES: tuple[str, ...] = (
    "sign in to confirm you're not a bot",
    "sign in to confirm you are not a bot",
    "use --cookies-from-browser or --cookies",
)

#: Substrings that identify a transient *network* failure, used only to
#: produce a clearer, differentiated log/error message. Does not change
#: which exception type is raised (still :class:`MetadataExtractionError`,
#: so Tenacity continues to retry it).
_NETWORK_TIMEOUT_SIGNATURES: tuple[str, ...] = (
    "timed out",
    "timeout",
    "connection reset",
    "connection aborted",
    "temporary failure",
    "read timed out",
    "name or service not known",
    "failed to establish a new connection",
)

#: Browsers to try, in order, for automatic cookie sourcing. Chrome first,
#: then Edge, then Firefox, matching the project's stated preference.
_COOKIE_BROWSER_PRIORITY: tuple[str, ...] = ("chrome", "edge", "firefox")

#: YouTube's public oEmbed endpoint. Used as a lightweight fallback source
#: of real (not fabricated) title/uploader/thumbnail data when the primary
#: yt-dlp extraction fails due to a bot-check or transient error. This is a
#: separate, unauthenticated, purpose-built API that does not go through
#: yt-dlp's extractor pipeline, so it is not subject to the same bot-check.
_OEMBED_URL: str = "https://www.youtube.com/oembed"

#: Total seconds to wait for the oEmbed fallback request before giving up.
_OEMBED_TIMEOUT_SECONDS: float = 10.0

#: YouTube's predictable static-CDN thumbnail path. Requires no API call at
#: all, so it works even when both yt-dlp and the oEmbed fallback fail.
_THUMBNAIL_URL_TEMPLATE: str = "https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

_LOG_FORMAT: str = (
    "{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {name} | {message}"
)


def _configure_logger() -> None:
    """
    Attach a rotating file handler to the Loguru logger for this module.

    Idempotent: checks for an existing sink pointing at the same file
    before adding a duplicate.  Rotation happens at 10 MB; 30 days of
    logs are retained.
    """
    from modules.logging_config import setup_process_safe_logger

    setup_process_safe_logger(
        _LOG_FILE,
        sink_key="youtube_metadata",
        rotation="10 MB",
        retention="30 days",
        level="DEBUG",
        format_str=_LOG_FORMAT,
    )


_configure_logger()

# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------


class YouTubeMetadataError(Exception):
    """Base exception for all failures raised by this module."""


class InvalidURLError(YouTubeMetadataError):
    """Raised when a URL is not a recognised YouTube video URL."""


class VideoUnavailableError(YouTubeMetadataError):
    """Raised for videos that are private, deleted, or age-restricted."""

    def __init__(self, reason: str, video_url: str) -> None:
        self.reason = reason
        self.video_url = video_url
        super().__init__(f"{reason} — {video_url}")


class MetadataExtractionError(YouTubeMetadataError):
    """
    Raised when yt-dlp fails for a transient reason (network timeout,
    rate limit, etc.) that is worth retrying.
    """


class AuthenticationError(YouTubeMetadataError):
    """
    Raised when YouTube requires an authenticated session to proceed
    (yt-dlp's "Sign in to confirm you're not a bot" bot-check) and no
    working browser cookie source could be found.

    This is distinct from :class:`VideoUnavailableError`: the video
    itself may be perfectly accessible — it's the *request* that lacks
    authentication, not the video that is gone. It is also distinct
    from :class:`MetadataExtractionError` because retrying with the
    same (missing) cookies will not help, so it is never retried by
    Tenacity.
    """


class TranscriptExtractionError(YouTubeMetadataError):
    """Raised when transcript extraction encounters an unexpected failure."""


class CacheError(YouTubeMetadataError):
    """Raised when reading or writing the metadata cache fails."""


# ---------------------------------------------------------------------------
# URL / ID utilities
# ---------------------------------------------------------------------------


def normalize_youtube_url(url: str) -> str:
    """
    Normalize YouTube URLs into canonical watch URLs where applicable.

    Specifically, converts:
        https://www.youtube.com/shorts/VIDEO_ID -> https://www.youtube.com/watch?v=VIDEO_ID
        https://youtube.com/shorts/VIDEO_ID -> https://www.youtube.com/watch?v=VIDEO_ID
    (including any query parameters or fragments).

    Preserves standard watch and youtu.be URLs unchanged:
        https://www.youtube.com/watch?v=VIDEO_ID
        https://youtu.be/VIDEO_ID

    Args:
        url: Raw YouTube video URL to normalize.

    Returns:
        Canonical watch URL for Shorts URLs, or stripped original URL for other valid formats.

    Raises:
        InvalidURLError: If the URL is empty or fails validation.
    """
    if not url or not url.strip():
        raise InvalidURLError("URL must not be empty")

    clean_url = url.strip()
    match = _YOUTUBE_URL_RE.match(clean_url)
    if not match:
        logger.warning("Invalid YouTube URL rejected during normalization: {url}", url=clean_url)
        raise InvalidURLError(f"Not a valid YouTube video URL: {clean_url!r}")

    shorts_id = match.group("id_shorts")
    if shorts_id:
        normalized = f"https://www.youtube.com/watch?v={shorts_id}"
        logger.debug("Normalized shorts URL {url} -> {norm}", url=clean_url, norm=normalized)
        return normalized

    return clean_url


def extract_video_id(url: str) -> str:
    """
    Parse a YouTube URL and return its 11-character video ID.

    Accepts:
    * ``https://www.youtube.com/watch?v=VIDEO_ID``
    * ``https://youtube.com/watch?v=VIDEO_ID``
    * ``https://www.youtube.com/shorts/VIDEO_ID``
    * ``https://youtube.com/shorts/VIDEO_ID``
    * ``https://youtu.be/VIDEO_ID``

    Shorts URLs are automatically normalized to canonical watch URLs before extraction.
    Additional query parameters (playlists, timestamps, tracking, etc.) are
    tolerated and ignored.

    Args:
        url: Raw YouTube URL to parse.

    Returns:
        The 11-character video ID string.

    Raises:
        InvalidURLError: If the URL does not match any accepted format.

    Examples:
        >>> extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        'dQw4w9WgXcQ'
        >>> extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ")
        'dQw4w9WgXcQ'
        >>> extract_video_id("https://youtu.be/dQw4w9WgXcQ")
        'dQw4w9WgXcQ'
    """
    if not url or not url.strip():
        raise InvalidURLError("URL must not be empty")

    clean_url = url.strip()
    if "/shorts/" in clean_url:
        clean_url = normalize_youtube_url(clean_url)

    match = _YOUTUBE_URL_RE.match(clean_url)
    if not match:
        logger.warning("Invalid YouTube URL rejected: {url}", url=clean_url)
        raise InvalidURLError(f"Not a valid YouTube video URL: {clean_url!r}")

    video_id = match.group("id_long") or match.group("id_shorts") or match.group("id_short")
    logger.debug("Extracted video_id={id} from {url}", id=video_id, url=clean_url)
    return video_id


# ---------------------------------------------------------------------------
# yt-dlp metadata extraction
# ---------------------------------------------------------------------------


def _is_permanent_ydl_error(exc: Exception) -> bool:
    """
    Determine whether a yt-dlp error is permanent (private/deleted/
    age-restricted) and therefore should not be retried.

    Args:
        exc: Exception raised by yt-dlp.

    Returns:
        True if the error is permanent; False if it may be transient.
    """
    message = str(exc).lower()
    return any(sig in message for sig in _PERMANENT_ERROR_SIGNATURES)


def _is_authentication_error(message: str) -> bool:
    """
    Determine whether a yt-dlp error is YouTube's bot-check / sign-in
    demand ("Sign in to confirm you're not a bot").

    Args:
        message: Raw yt-dlp error message.

    Returns:
        True if the message matches a known authentication-required
        signature.
    """
    msg = message.lower()
    return any(sig in msg for sig in _AUTHENTICATION_ERROR_SIGNATURES)


def _classify_transient_error(message: str) -> str:
    """
    Give a transient (retryable) yt-dlp failure a short, differentiated
    category label for logs and error messages. Purely cosmetic — it
    never changes which exception type gets raised.

    Args:
        message: Raw yt-dlp error message.

    Returns:
        ``"Network timeout"`` for connection/timeout-style failures,
        ``"Rate limited"`` for HTTP 429 / rate-limit style failures, or
        ``"Metadata extraction failed"`` as a generic fallback.
    """
    msg = message.lower()
    if any(sig in msg for sig in _NETWORK_TIMEOUT_SIGNATURES):
        return "Network timeout"
    if "429" in msg or "too many requests" in msg or "rate-limit" in msg or "rate limit" in msg:
        return "Rate limited"
    return "Metadata extraction failed"


def _before_sleep_log(retry_state: RetryCallState) -> None:
    """
    Loguru-compatible Tenacity sleep callback.

    Args:
        retry_state: Tenacity state object for the current retry.
    """
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    # NOTE: log only the string representation of the exception, never the
    # exception object itself. Loguru copies every keyword argument used for
    # message formatting into record["extra"], and with enqueue=True that
    # record is pickled to hand off to the background writer thread.
    # Exception objects (especially yt-dlp's DownloadError) carry a live
    # traceback, and traceback objects cannot be pickled — passing `exc=exc`
    # here previously caused `TypeError: cannot pickle 'traceback' object`.
    logger.warning(
        "Retrying {fn} (attempt {n}/{max}): {exc}",
        fn=retry_state.fn.__name__ if retry_state.fn else "unknown",
        n=retry_state.attempt_number,
        max=_MAX_RETRY_ATTEMPTS,
        exc=str(exc) if exc is not None else "unknown error",
    )


@retry(
    stop=stop_after_attempt(_MAX_RETRY_ATTEMPTS),
    wait=wait_exponential(
        multiplier=1,
        min=_RETRY_WAIT_MIN_SECONDS,
        max=_RETRY_WAIT_MAX_SECONDS,
    ),
    retry=retry_if_exception_type(MetadataExtractionError),
    before_sleep=_before_sleep_log,
    reraise=True,
)
def _fetch_yt_dlp_info(url: str) -> dict:
    """
    Call yt-dlp to fetch raw video information (no download).

    This function is the **only** place that calls yt-dlp; all retry
    and error-classification logic lives here.  Permanent errors are
    converted to :class:`VideoUnavailableError` immediately (no retry).
    A bot-check / sign-in demand becomes :class:`AuthenticationError`
    (also not retried — retrying without new cookies changes nothing).
    Transient errors become :class:`MetadataExtractionError` so that
    Tenacity retries them.

    Args:
        url: A validated YouTube video URL.

    Returns:
        Raw yt-dlp info dict.

    Raises:
        VideoUnavailableError: For private/deleted/age/region-restricted videos.
        AuthenticationError: If YouTube demands a bot-check sign-in and no
            working browser cookie source could be found.
        MetadataExtractionError: For transient network/API failures.
    """
    try:
        # Public videos usually need no authenticated session. On Windows,
        # probing browser cookie stores before every cold lookup can stall
        # several metadata workers at once.
        try:
            with yt_dlp.YoutubeDL(dict(_YDL_OPTIONS)) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as public_error:
            if not _is_authentication_error(str(public_error)):
                raise
            authenticated_options = _build_ydl_options()
            if not authenticated_options.get("cookiesfrombrowser"):
                raise
            with yt_dlp.YoutubeDL(authenticated_options) as ydl:
                info = ydl.extract_info(url, download=False)

        if not info:
            raise MetadataExtractionError(
                f"yt-dlp returned empty info for {url!r}"
            )
        return info

    except yt_dlp.utils.DownloadError as exc:
        message = str(exc)

        if _is_authentication_error(message):
            logger.error(
                "Authentication required for {url}: YouTube's bot-check "
                "rejected the request and no browser cookies were usable.",
                url=url,
            )
            raise AuthenticationError(
                "YouTube requires sign-in to confirm you're not a bot, and "
                "automatic cookie sourcing (Chrome, Edge, Firefox) did not "
                "resolve it. Log in to YouTube in one of those browsers on "
                "this machine, or supply cookies manually as a last resort."
            ) from exc

        if _is_permanent_ydl_error(exc):
            reason = _classify_video_error(message)
            logger.error("Permanent video error for {url}: {reason}", url=url, reason=reason)
            raise VideoUnavailableError(reason=reason, video_url=url) from exc

        category = _classify_transient_error(message)
        logger.warning(
            "Transient yt-dlp error for {url}: {category}: {exc}",
            url=url,
            category=category,
            exc=message,
        )
        raise MetadataExtractionError(f"{category}: {message}") from exc

    except Exception as exc:
        logger.warning("Unexpected yt-dlp error for {url}: {exc}", url=url, exc=str(exc))
        raise MetadataExtractionError(str(exc)) from exc


def _classify_video_error(message: str) -> str:
    """
    Return a human-readable reason for a permanent video error based
    on the yt-dlp error message text.

    Args:
        message: Raw yt-dlp error message (lowercased for comparison).

    Returns:
        A short, readable reason string.
    """
    msg = message.lower()
    if "private video" in msg:
        return "Private video"
    if "age-restricted" in msg or "sign in to confirm your age" in msg or "age restricted" in msg:
        return "Age-restricted video"
    if "members-only" in msg:
        return "Members-only video"
    if any(sig in msg for sig in _REGION_ERROR_SIGNATURES):
        return "Region-restricted video"
    if "removed" in msg or "no longer available" in msg or "deleted" in msg:
        return "Video deleted or removed"
    return "Video unavailable"


# ---------------------------------------------------------------------------
# Automatic browser cookie sourcing
# ---------------------------------------------------------------------------

#: Process-wide cache so the local filesystem is probed for browser cookies
#: at most once, no matter how many videos are processed in a batch.
_cookie_resolution_cache: dict[str, object] = {"checked": False, "browser": None}


def _resolve_cookie_browser() -> Optional[str]:
    """
    Determine which installed browser's cookies yt-dlp should use to
    authenticate outgoing requests, so that "Sign in to confirm you're
    not a bot" challenges can be avoided the same way a logged-in
    browser session would avoid them.

    Tries Chrome first, then Edge, then Firefox (:data:`_COOKIE_BROWSER_PRIORITY`);
    the first browser whose local cookie store can actually be read wins.
    The result is cached for the lifetime of the process.

    Returns:
        The browser name to pass to yt-dlp's ``cookiesfrombrowser``
        option, or ``None`` if no supported browser's cookies could be
        read — in which case yt-dlp proceeds without authentication and
        the caller logs a clean warning.
    """
    if _cookie_resolution_cache["checked"]:
        return _cookie_resolution_cache["browser"]  # type: ignore[return-value]

    for browser in _COOKIE_BROWSER_PRIORITY:
        try:
            yt_dlp.cookies.extract_cookies_from_browser(browser)
        except Exception as exc:
            logger.debug(
                "Browser cookie source unavailable: browser={b} reason={r}",
                b=browser,
                r=str(exc),
            )
            continue

        logger.info("Auto-detected {b} cookies for yt-dlp authentication", b=browser)
        _cookie_resolution_cache["checked"] = True
        _cookie_resolution_cache["browser"] = browser
        return browser

    logger.warning(
        "No browser cookies available (tried chrome, edge, firefox). "
        "Continuing without authentication — videos that trigger "
        "YouTube's bot-check will fail with an AuthenticationError."
    )
    _cookie_resolution_cache["checked"] = True
    _cookie_resolution_cache["browser"] = None
    return None


def _build_ydl_options() -> dict:
    """
    Build the yt-dlp options dict for a single extraction call, adding
    an automatically-detected browser cookie source when one is
    available.

    Returns:
        A copy of :data:`_YDL_OPTIONS`, with ``cookiesfrombrowser`` set
        when a usable browser cookie store was found.
    """
    options = dict(_YDL_OPTIONS)
    browser = _resolve_cookie_browser()
    if browser:
        options["cookiesfrombrowser"] = (browser,)
    return options


def _extract_channel_metadata(info: dict) -> Optional[ChannelMetadata]:
    """
    Extract publicly available channel-level metadata from yt-dlp info dict if available.

    Args:
        info: Raw dict returned by ``yt_dlp.YoutubeDL.extract_info``.

    Returns:
        A :class:`ChannelMetadata` instance or ``None`` if channel data is incomplete or unavailable.
    """
    try:
        cid = info.get("channel_id") or info.get("uploader_id")
        cname = info.get("channel") or info.get("uploader")

        if not cid or not cname or not str(cid).strip() or not str(cname).strip():
            return None

        clean_cid = str(cid).strip()
        clean_cname = str(cname).strip()

        # Derive uploads playlist ID if channel_id starts with 'UC'
        uploads_playlist_id = None
        if clean_cid.startswith("UC"):
            uploads_playlist_id = "UU" + clean_cid[2:]
        elif info.get("playlist_id"):
            uploads_playlist_id = str(info.get("playlist_id"))

        # Locate profile avatar image from info.get("thumbnails")
        profile_img = None
        thumbs = info.get("thumbnails")
        if isinstance(thumbs, list) and thumbs:
            for t in thumbs:
                if isinstance(t, dict) and "url" in t:
                    u = str(t["url"])
                    if "googleusercontent" in u or "avatar" in u or "yt3" in u:
                        profile_img = u
                        break

        sub_count = info.get("channel_follower_count")
        if sub_count is not None:
            try:
                sub_count = int(sub_count)
            except (ValueError, TypeError):
                sub_count = None

        total_views = info.get("channel_view_count")
        if total_views is not None:
            try:
                total_views = int(total_views)
            except (ValueError, TypeError):
                total_views = None

        video_count = info.get("channel_video_count") or info.get("playlist_count")
        if video_count is not None:
            try:
                video_count = int(video_count)
            except (ValueError, TypeError):
                video_count = None

        return ChannelMetadata(
            channel_id=clean_cid,
            channel_name=clean_cname,
            channel_handle=info.get("uploader_id"),
            channel_description=info.get("channel_description") or info.get("uploader_description"),
            subscriber_count=sub_count,
            total_view_count=total_views,
            video_count=video_count,
            country=info.get("country"),
            published_at=info.get("channel_upload_date") or info.get("modified_date"),
            profile_image_url=profile_img,
            uploads_playlist_id=uploads_playlist_id,
        )
    except Exception as exc:
        logger.debug("Failed to construct ChannelMetadata: {exc}", exc=str(exc))
        return None


def _parse_yt_dlp_info(info: dict, url: str) -> VideoMetadata:
    """
    Convert a raw yt-dlp info dict into a :class:`VideoMetadata`.

    Only populated from info dict keys; transcript is added by the
    caller after a separate API call.

    Args:
        info: Raw dict returned by ``yt_dlp.YoutubeDL.extract_info``.
        url:  Original URL (used for error context only).

    Returns:
        A :class:`VideoMetadata` with ``transcript=None`` and
        ``status="success"``.

    Raises:
        MetadataExtractionError: If essential fields (id, title,
            uploader) are missing from the info dict.
    """
    video_id: Optional[str] = info.get("id")
    title: Optional[str] = info.get("title")
    uploader: Optional[str] = info.get("uploader") or info.get("channel")

    if not video_id:
        raise MetadataExtractionError(f"yt-dlp returned no video id for {url!r}")
    if not title:
        raise MetadataExtractionError(f"yt-dlp returned no title for {url!r}")
    if not uploader:
        raise MetadataExtractionError(f"yt-dlp returned no uploader for {url!r}")

    raw_date: Optional[str] = info.get("upload_date")
    channel_meta = _extract_channel_metadata(info)

    return VideoMetadata(
        video_id=video_id,
        title=title,
        description=info.get("description"),
        uploader=uploader,
        uploader_id=info.get("uploader_id") or "",
        channel_id=info.get("channel_id") or info.get("uploader_id") or "",
        upload_date=raw_date,           # model validator converts YYYYMMDD → YYYY-MM-DD
        duration=info.get("duration"),
        view_count=info.get("view_count"),
        like_count=info.get("like_count"),
        thumbnail_url=info.get("thumbnail"),
        categories=info.get("categories") or [],
        tags=info.get("tags") or [],
        language=info.get("language"),
        transcript=None,
        channel_metadata=channel_meta,
        metadata_source="yt_dlp",
        status="success",
    )


def extract_metadata(url: str) -> VideoMetadata:
    """
    Fetch video metadata from YouTube using yt-dlp.

    Retries up to :data:`_MAX_RETRY_ATTEMPTS` times on transient
    failures (network errors, rate limits).  Never retries permanent
    failures (private, deleted, age-restricted videos) or
    authentication failures (bot-check).

    Note:
        This function does **not** fetch the transcript.  Use
        :func:`extract_transcript` separately and merge the result
        with :func:`process_video`.

    Args:
        url: A YouTube video URL (any supported format).

    Returns:
        A :class:`VideoMetadata` with ``transcript=None``.

    Raises:
        InvalidURLError: If ``url`` is not a valid YouTube URL.
        VideoUnavailableError: If the video is private/deleted/restricted.
        AuthenticationError: If YouTube demands a bot-check sign-in.
        MetadataExtractionError: If yt-dlp fails after all retries.
    """
    norm_url = normalize_youtube_url(url.strip()) if "/shorts/" in url else url.strip()
    video_id = extract_video_id(norm_url)
    logger.info("Fetching metadata for video_id={id}", id=video_id)

    info = _fetch_yt_dlp_info(norm_url)
    metadata = _parse_yt_dlp_info(info, norm_url)

    logger.info(
        "Metadata extracted: video_id={id} title={title!r}",
        id=metadata.video_id,
        title=metadata.title,
    )
    return metadata


# ---------------------------------------------------------------------------
# Transcript extraction
# ---------------------------------------------------------------------------


def _format_transcript_entries(entries: object) -> str:
    """
    Convert an iterable of transcript entries (either
    :class:`FetchedTranscriptSnippet` dataclass instances or legacy
    dicts) into a single whitespace-joined string.

    Args:
        entries: Iterable of transcript entries.

    Returns:
        Full transcript as a single string.
    """
    parts: list[str] = []
    for entry in entries:  # type: ignore[union-attr]
        if isinstance(entry, dict):
            text = entry.get("text", "")
        else:
            text = getattr(entry, "text", "")
        if text:
            parts.append(str(text).strip())
    return " ".join(parts)


def _get_best_transcript(transcript_list: object) -> Optional[str]:
    """
    Retrieve the highest-priority transcript from a
    :class:`TranscriptList` following the project priority order:

    1. Manually-created English captions.
    2. Auto-generated English captions.
    3. Any manually-created captions (first available language).
    4. Any auto-generated captions (first available language).

    Args:
        transcript_list: A ``TranscriptList`` returned by
            ``YouTubeTranscriptApi().list(video_id)``.

    Returns:
        Full transcript text, or ``None`` if nothing is available.
    """
    english_codes = ["en", "en-US", "en-GB", "en-CA", "en-AU"]

    # 1. Manual English
    try:
        t = transcript_list.find_manually_created_transcript(english_codes)  # type: ignore[attr-defined]
        return _format_transcript_entries(t.fetch())
    except Exception:
        pass

    # 2. Auto-generated English
    try:
        t = transcript_list.find_generated_transcript(english_codes)  # type: ignore[attr-defined]
        return _format_transcript_entries(t.fetch())
    except Exception:
        pass

    # 3. Any manual transcript
    try:
        manual: dict = transcript_list._manually_created_transcripts  # type: ignore[attr-defined]
        if manual:
            t = next(iter(manual.values()))
            return _format_transcript_entries(t.fetch())
    except Exception:
        pass

    # 4. Any auto-generated transcript
    try:
        generated: dict = transcript_list._generated_transcripts  # type: ignore[attr-defined]
        if generated:
            t = next(iter(generated.values()))
            return _format_transcript_entries(t.fetch())
    except Exception:
        pass

    return None


def extract_transcript(video_id: str) -> Optional[str]:
    """
    Retrieve the transcript for a YouTube video.

    Selects captions in this priority order:

    1. Manually-created English captions.
    2. Auto-generated English captions.
    3. Any manually-created captions (any language).
    4. Any auto-generated captions (any language).

    This function **never raises**.  If no transcript is available for
    any reason (disabled captions, private video, network failure), it
    logs the event and returns ``None``.

    Args:
        video_id: The 11-character YouTube video ID.

    Returns:
        The full transcript text, or ``None`` if unavailable.
    """
    api = YouTubeTranscriptApi()
    try:
        transcript_list = api.list(video_id)
    except (TranscriptsDisabled, TranscriptVideoUnavailable) as exc:
        logger.warning(
            "Transcript unavailable for video_id={id}: {reason}",
            id=video_id,
            reason=str(exc),
        )
        return None
    except CouldNotRetrieveTranscript as exc:
        logger.warning(
            "Could not retrieve transcript for video_id={id}: {reason}",
            id=video_id,
            reason=str(exc),
        )
        return None
    except Exception as exc:
        logger.error(
            "Unexpected error fetching transcript list for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return None

    text = _get_best_transcript(transcript_list)

    if text:
        word_count = len(text.split())
        logger.info(
            "Transcript extracted for video_id={id} ({words} words)",
            id=video_id,
            words=word_count,
        )
    else:
        logger.warning(
            "No usable transcript found for video_id={id}",
            id=video_id,
        )

    return text


# ---------------------------------------------------------------------------
# Cache: save / load
# ---------------------------------------------------------------------------


def _cache_path(video_id: str, cache_dir: Path) -> Path:
    """
    Return the canonical JSON cache path for a given video ID.

    Args:
        video_id:  The 11-character video ID.
        cache_dir: Root directory for cached metadata files.

    Returns:
        ``cache_dir / f"{video_id}.json"``
    """
    return cache_dir / f"{video_id}.json"


def save_metadata(metadata: VideoMetadata, cache_dir: Optional[Path] = None) -> None:
    """
    Persist a :class:`VideoMetadata` instance to a JSON file.

    The file is written atomically: the JSON is first written to a
    temporary sibling file and then moved into place, so a concurrent
    reader never sees a partial write.

    Args:
        metadata:  The record to persist.
        cache_dir: Root directory for cached metadata files.  Created
                   automatically if it does not exist.

    Raises:
        CacheError: If the file cannot be written due to a permissions
            error or other OS failure.
    """
    if cache_dir is None:
        cache_dir = DEFAULT_CACHE_DIR
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = _cache_path(metadata.video_id, cache_dir)
    tmp = target.with_suffix(".tmp")

    try:
        payload = metadata.model_dump_json(indent=2)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(target)
        logger.debug(
            "Cached metadata for video_id={id} → {path}",
            id=metadata.video_id,
            path=target,
        )
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        logger.error(
            "Failed to cache metadata for video_id={id}: {exc}",
            id=metadata.video_id,
            exc=str(exc),
        )
        raise CacheError(
            f"Could not write cache file {target}: {exc}"
        ) from exc


def load_cached_metadata(
    video_id: str, cache_dir: Optional[Path] = None
) -> Optional[VideoMetadata]:
    """
    Load a previously-cached :class:`VideoMetadata` from disk.

    Args:
        video_id:  The 11-character video ID to look up.
        cache_dir: Root directory for cached metadata files.

    Returns:
        The deserialized :class:`VideoMetadata`, or ``None`` if no
        cache file exists for this video.

    Raises:
        CacheError: If the cache file exists but cannot be read or
            fails Pydantic validation.
    """
    if cache_dir is None:
        cache_dir = DEFAULT_CACHE_DIR
    target = _cache_path(video_id, cache_dir)

    if not target.exists():
        logger.debug("Cache miss for video_id={id}", id=video_id)
        return None

    logger.info("Cache hit for video_id={id}", id=video_id)

    try:
        raw = target.read_text(encoding="utf-8")
        return VideoMetadata.model_validate_json(raw)
    except Exception as exc:
        logger.error(
            "Failed to load cache for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )
        raise CacheError(
            f"Could not read or validate cache file {target}: {exc}"
        ) from exc


# ---------------------------------------------------------------------------
# Fallback metadata source (used only when yt-dlp itself cannot be used)
# ---------------------------------------------------------------------------


def _guess_thumbnail_url(video_id: str) -> str:
    """
    Return YouTube's predictable static-CDN thumbnail URL for a video ID.

    This requires no API call at all — YouTube serves a thumbnail at a
    fixed path for every uploaded video — so it works even when both
    yt-dlp and the oEmbed fallback have failed.

    Args:
        video_id: The 11-character YouTube video ID.

    Returns:
        A best-effort thumbnail URL. Not guaranteed to resolve (e.g. for
        truly private videos), but safe to attempt.
    """
    return _THUMBNAIL_URL_TEMPLATE.format(video_id=video_id)


def _extract_handle_from_url(url: Optional[str]) -> str:
    """Extract canonical '@handle' from a YouTube channel/profile URL, or ''."""
    if not url:
        return ""
    m = re.search(r"/@([A-Za-z0-9_.-]+)", str(url))
    return f"@{m.group(1)}" if m else ""


def _fetch_watch_page_metadata(video_id: str) -> Optional[VideoMetadata]:
    """
    Fetch authoritative public video & channel metadata directly from YouTube's
    watch page ``ytInitialPlayerResponse`` payload when yt-dlp hits bot-check.

    Never fabricates missing fields; returns ``None`` if unavailable or incomplete.
    """
    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        resp = requests.get(watch_url, headers=headers, timeout=15.0)
        resp.raise_for_status()
        html = resp.text or ""
    except Exception as exc:
        logger.debug(
            "Watch-page metadata fetch failed for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return None

    marker_idx = html.find("ytInitialPlayerResponse")
    if marker_idx == -1:
        return None
    brace_start = html.find("{", marker_idx)
    if brace_start == -1:
        return None

    try:
        player_resp, _ = json.JSONDecoder().raw_decode(html, brace_start)
    except Exception as exc:
        logger.debug(
            "Failed to parse ytInitialPlayerResponse for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )
        return None

    if not isinstance(player_resp, dict):
        return None

    vd = player_resp.get("videoDetails") or {}
    mf = (player_resp.get("microformat") or {}).get("playerMicroformatRenderer") or {}

    parsed_vid = str(vd.get("videoId") or mf.get("externalVideoId") or "").strip()
    if parsed_vid and parsed_vid != video_id:
        logger.warning(
            "Watch-page videoId mismatch: expected={exp} got={got}",
            exp=video_id,
            got=parsed_vid,
        )
        return None

    title = str(vd.get("title") or "").strip()
    uploader = str(vd.get("author") or mf.get("ownerChannelName") or "").strip()
    channel_id = str(vd.get("channelId") or mf.get("externalChannelId") or "").strip()
    if not title or not uploader or not channel_id:
        return None

    uploader_id = _extract_handle_from_url(mf.get("ownerProfileUrl"))

    raw_upload_date = mf.get("uploadDate") or mf.get("publishDate")
    upload_date: Optional[str] = None
    if isinstance(raw_upload_date, str) and len(raw_upload_date) >= 10:
        upload_date = raw_upload_date[:10]

    def _safe_int(val: object) -> Optional[int]:
        if val is None or val == "":
            return None
        try:
            return int(val)  # type: ignore[arg-type]
        except (ValueError, TypeError):
            return None

    thumbs = ((vd.get("thumbnail") or {}).get("thumbnails")) or []
    thumb_url = _guess_thumbnail_url(video_id)
    if isinstance(thumbs, list) and thumbs:
        best_thumb = max(
            (t for t in thumbs if isinstance(t, dict) and t.get("url")),
            key=lambda t: int(t.get("width") or 0) * int(t.get("height") or 0),
            default=None,
        )
        if best_thumb and best_thumb.get("url"):
            thumb_url = str(best_thumb["url"]).split("?")[0]

    category = mf.get("category")
    categories = [str(category)] if category else []
    keywords = vd.get("keywords") or []
    tags = [str(k) for k in keywords if k] if isinstance(keywords, list) else []

    uploads_playlist_id = f"UU{channel_id[2:]}" if channel_id.startswith("UC") else None
    channel_meta = ChannelMetadata(
        channel_id=channel_id,
        channel_name=uploader,
        channel_handle=uploader_id or None,
        uploads_playlist_id=uploads_playlist_id,
    )

    logger.info(
        "Watch-page metadata fallback succeeded for video_id={id}: channel_id={cid} handle={hdl}",
        id=video_id,
        cid=channel_id,
        hdl=uploader_id,
    )
    raw_mf_title = mf.get("title")
    mf_title = ""
    if isinstance(raw_mf_title, dict):
        mf_title = str(raw_mf_title.get("simpleText") or "").strip()
    elif isinstance(raw_mf_title, str):
        mf_title = raw_mf_title.strip()

    from modules.title_context_assembler import titles_match_normalized
    alt_titles: list[str] = []
    conflict_status: Optional[str] = None
    if mf_title and title and not titles_match_normalized(title, mf_title):
        alt_titles.append(mf_title)
        conflict_status = "YOUTUBE_AB_TITLE_VARIANT"

    return VideoMetadata(
        video_id=video_id,
        title=title,
        description=vd.get("shortDescription"),
        uploader=uploader,
        uploader_id=uploader_id,
        channel_id=channel_id,
        upload_date=upload_date,
        duration=_safe_int(vd.get("lengthSeconds")),
        view_count=_safe_int(vd.get("viewCount") or mf.get("viewCount")),
        like_count=_safe_int(mf.get("likeCount")),
        thumbnail_url=thumb_url,
        categories=categories,
        tags=tags,
        channel_metadata=channel_meta,
        alternate_titles=alt_titles,
        title_conflict_status=conflict_status,
        metadata_source="youtube_watch_page",
        status="success",
    )


def _fetch_oembed_metadata(video_id: str) -> Optional[VideoMetadata]:
    """
    Best-effort fallback metadata source used when the primary yt-dlp
    extraction cannot be completed (bot-check, transient network error).

    Combines YouTube's public oEmbed endpoint with watch-page
    ``ytInitialPlayerResponse`` extraction (when available) so canonical
    ``channel_id`` and ``uploader_id`` are populated from authoritative
    YouTube sources without fabricating any fields.

    Args:
        video_id: The 11-character YouTube video ID.

    Returns:
        A :class:`VideoMetadata` (``status="success"``) built from real
        YouTube data, or ``None`` if the fallback also failed.
    """
    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    oembed_data: Optional[dict] = None
    try:
        response = requests.get(
            _OEMBED_URL,
            params={"url": watch_url, "format": "json"},
            timeout=_OEMBED_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        oembed_data = response.json()
    except Exception as exc:
        logger.warning(
            "oEmbed fallback failed for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )

    watch_meta = _fetch_watch_page_metadata(video_id)
    if watch_meta is not None:
        updates: dict = {}
        if oembed_data and oembed_data.get("author_url") and not watch_meta.uploader_id:
            handle = _extract_handle_from_url(oembed_data.get("author_url"))
            if handle:
                updates["uploader_id"] = handle
        oembed_title = str((oembed_data or {}).get("title") or "").strip()
        if oembed_title:
            from modules.title_context_assembler import titles_match_normalized
            if not titles_match_normalized(watch_meta.title, oembed_title):
                existing_alts = list(getattr(watch_meta, "alternate_titles", []) or [])
                if not any(titles_match_normalized(a, oembed_title) for a in existing_alts):
                    existing_alts.append(oembed_title)
                updates["alternate_titles"] = existing_alts
                updates["title_conflict_status"] = "YOUTUBE_AB_TITLE_VARIANT"
        if updates:
            watch_meta = VideoMetadata(**{
                **watch_meta.model_dump(),
                **updates,
            })
        return watch_meta

    if not oembed_data:
        return None

    title = oembed_data.get("title")
    uploader = oembed_data.get("author_name")
    if not title or not uploader:
        logger.warning(
            "oEmbed fallback returned incomplete data for video_id={id}",
            id=video_id,
        )
        return None

    thumbnail_url = oembed_data.get("thumbnail_url") or _guess_thumbnail_url(video_id)
    handle = _extract_handle_from_url(oembed_data.get("author_url"))

    logger.info(
        "oEmbed fallback succeeded for video_id={id}: title={title!r}",
        id=video_id,
        title=title,
    )
    return VideoMetadata(
        video_id=video_id,
        title=title,
        uploader=uploader,
        uploader_id=handle,
        channel_id="",
        thumbnail_url=thumbnail_url,
        metadata_source="oembed_fallback",
        status="success",
    )


def _try_oembed_fallback(video_id: str, enabled: bool) -> Optional[VideoMetadata]:
    """
    Attempt the oEmbed fallback if (and only if) it is enabled.

    Args:
        video_id: The 11-character YouTube video ID.
        enabled:  Whether the caller opted in to the fallback.

    Returns:
        The fallback :class:`VideoMetadata`, or ``None`` if disabled or
        unsuccessful.
    """
    if not enabled:
        return None
    logger.info(
        "Attempting oEmbed fallback for video_id={id} after yt-dlp failure",
        id=video_id,
    )
    return _fetch_oembed_metadata(video_id)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


def process_video(
    creator: Creator,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    enable_oembed_fallback: bool = False,
) -> VideoMetadata:
    """
    Run the full metadata extraction pipeline for a single creator lead.

    Pipeline steps:

    1. Validate the URL and extract the video ID.
    2. Check the on-disk cache; if a hit is found, return it immediately.
    3. Fetch metadata via yt-dlp (with automatic retries on transient errors,
       automatic browser-cookie authentication, and — when
       ``enable_oembed_fallback`` is set — a best-effort fallback to
       YouTube's public oEmbed endpoint if yt-dlp itself cannot be used).
    4. Fetch the transcript via youtube-transcript-api (independent of
       step 3, so a transcript can still be captured even when step 3
       ultimately fails).
    5. Merge transcript into the metadata record.
    6. Save the merged record to the cache.
    7. Return the record.

    On any failure (invalid URL, unavailable video, unrecoverable yt-dlp
    error) this function does **not** raise.  It instead returns a
    :class:`VideoMetadata` with ``status="error"`` and a descriptive
    ``error_message``, so that callers always receive a consistent type.

    Args:
        creator:   A :class:`Creator` record from Module 1.
        cache_dir: Directory used for JSON caching.
        enable_oembed_fallback: When ``True``, a failed yt-dlp extraction
            (bot-check or transient network failure) falls back to
            YouTube's public oEmbed endpoint for a smaller but genuine
            set of fields (title, uploader, thumbnail) rather than
            failing the video outright. Defaults to ``False`` so that
            this function's default behavior — and every existing
            caller/test — stays fully offline and deterministic;
            production callers (see ``main.py``) opt in explicitly.

    Returns:
        A :class:`VideoMetadata` with ``status="success"`` on success
        or ``status="error"`` on any failure.
    """
    url: str = creator.video_url
    creator_email: str = creator.email
    logger.info(
        "Processing creator_email={cid} url={url}",
        cid=creator_email,
        url=url,
    )

    # --- Step 1: validate URL and extract video ID ---
    try:
        video_id = extract_video_id(url)
    except InvalidURLError as exc:
        logger.error(
            "Invalid URL for creator_email={cid}: {exc}",
            cid=creator_email,
            exc=str(exc),
        )
        return _error_metadata(
            video_id="",
            reason=str(exc),
            url=url,
        )

    # --- Step 2: cache lookup ---
    try:
        cached = load_cached_metadata(video_id, cache_dir)
        if cached is not None:
            logger.info(
                "Returning cached metadata for creator_email={cid} video_id={id}",
                cid=creator_email,
                id=video_id,
            )
            return cached
    except CacheError as exc:
        # Corrupted cache — log and continue to re-fetch from YouTube.
        logger.warning(
            "Cache read failed for video_id={id}, re-fetching: {exc}",
            id=video_id,
            exc=str(exc),
        )

    # --- Step 3: fetch metadata ---
    try:
        metadata = extract_metadata(url)
    except InvalidURLError as exc:
        return _error_metadata(video_id=video_id, reason=str(exc), url=url)
    except VideoUnavailableError as exc:
        # Video is private/deleted/age- or region-restricted: this is a
        # property of the video itself, not the request, so no fallback
        # is attempted — a different metadata source will not make a
        # private video public.
        logger.error(
            "Video unavailable for creator_email={cid} video_id={id}: {reason}",
            cid=creator_email,
            id=video_id,
            reason=exc.reason,
        )
        return _error_metadata(video_id=video_id, reason=exc.reason, url=url)
    except AuthenticationError as exc:
        logger.warning(
            "Authentication required for creator_email={cid} video_id={id}: {exc}",
            cid=creator_email,
            id=video_id,
            exc=str(exc),
        )
        metadata = _try_oembed_fallback(video_id, enable_oembed_fallback)
        if metadata is None:
            return _error_metadata(video_id=video_id, reason=str(exc), url=url)
    except MetadataExtractionError as exc:
        logger.error(
            "Metadata extraction failed for creator_email={cid} video_id={id}: {exc}",
            cid=creator_email,
            id=video_id,
            exc=str(exc),
        )
        metadata = _try_oembed_fallback(video_id, enable_oembed_fallback)
        if metadata is None:
            return _error_metadata(video_id=video_id, reason=str(exc), url=url)

    # --- Step 4: fetch transcript ---
    transcript_text = extract_transcript(video_id)

    # --- Step 5: merge transcript into metadata ---
    metadata = VideoMetadata(**{
        **metadata.model_dump(),
        "transcript": transcript_text,
    })

    # --- Step 6: save to cache ---
    try:
        save_metadata(metadata, cache_dir)
    except CacheError as exc:
        # Non-fatal: log and continue without caching.
        logger.warning(
            "Cache write failed for video_id={id}: {exc}",
            id=video_id,
            exc=str(exc),
        )

    logger.info(
        "process_video complete: creator_email={cid} video_id={id} status={s}",
        cid=creator_email,
        id=video_id,
        s=metadata.status,
    )
    return metadata


def _error_metadata(
    video_id: str,
    reason: str,
    url: str,
) -> VideoMetadata:
    """
    Build a minimal :class:`VideoMetadata` record representing a failed
    extraction.

    Args:
        video_id: The video ID if it could be parsed, or ``""`` otherwise.
        reason:   Human-readable error description.
        url:      Original URL (used to populate a placeholder title).

    Returns:
        A frozen :class:`VideoMetadata` with ``status="error"``.
    """
    return VideoMetadata(
        video_id=video_id or "unknown",
        title=url,
        uploader="",
        uploader_id="",
        channel_id="",
        status="error",
        error_message=reason,
    )


def resolve_authoritative_title_conflict(
    video_id: str,
    observed_title: str,
    *,
    cache_dir: Optional[Path] = None,
    candidate_channel_id: Optional[str] = None,
    candidate_creator: Optional[str] = None,
    candidate_channel_handle: Optional[str] = None,
    refresh_fn: Optional[Callable[[str], Optional[VideoMetadata]]] = None,
) -> Dict[str, Any]:
    """
    Phase 15.3.1 Part D:
    Explicitly handles YouTube A/B title testing and post-upload creator title edits
    against the single authoritative per-video metadata cache (`cache_dir/{video_id}.json`).

    Invariants:
    - Mandatory video_id match (never merges or associates metadata across different videos).
    - Mandatory channel identity check (channel_id / uploader / handle) before accepting
      any A/B variant or refreshed title update.
    - Fails closed on unresolved conflicts or channel/video-ID mismatches.
    """
    from datetime import datetime, timezone
    from modules.identity_binding_validator import validate_identity_binding
    from modules.title_context_assembler import sanitize_video_title, titles_match_normalized

    clean_vid = str(video_id or "").strip()
    clean_obs = sanitize_video_title(observed_title or "")
    eff_dir = cache_dir or DEFAULT_CACHE_DIR

    def _fail(conflict_type: str, reason: str, auth_title: str = "", channel_id: str = "") -> Dict[str, Any]:
        return {
            "resolved": False,
            "conflict_type": conflict_type,
            "authoritative_title": auth_title,
            "observed_title": clean_obs,
            "video_id": clean_vid,
            "channel_id": channel_id,
            "alternate_titles": [],
            "updated_cache": False,
            "reason": reason,
        }

    if not clean_vid or not clean_obs:
        return _fail("INVALID_ARGUMENTS", "MISSING_VIDEO_ID_OR_TITLE: video_id and observed_title are required.")

    cached = load_cached_metadata(clean_vid, eff_dir)
    if cached is None:
        return _fail("MISSING_AUTHORITATIVE_METADATA", f"No authoritative cache file found for '{clean_vid}'.")

    if cached.video_id.strip().lower() != clean_vid.lower():
        return _fail(
            "CROSS_VIDEO_CONTAMINATION",
            f"VIDEO_ID_MISMATCH: Cached record belongs to '{cached.video_id}', not '{clean_vid}'.",
            channel_id=cached.channel_id,
        )

    # Mandatory channel identity validation before ANY title reconciliation
    chan_check = validate_identity_binding(
        candidate={
            "video_id": clean_vid,
            "creator_name": candidate_creator,
            "channel_id": candidate_channel_id,
            "channel_handle": candidate_channel_handle,
        },
        metadata=cached,
    )
    if not chan_check.is_valid:
        return _fail("CHANNEL_OR_VIDEO_IDENTITY_CONFLICT", chan_check.error_message, cached.title, cached.channel_id)

    # 1. Case / harmless whitespace match against current authoritative title
    if titles_match_normalized(cached.title, clean_obs):
        ctype = "NO_CONFLICT" if cached.title.strip() == clean_obs else "CASE_OR_WHITESPACE_NORMALIZED"
        return {
            "resolved": True,
            "conflict_type": ctype,
            "authoritative_title": cached.title,
            "observed_title": clean_obs,
            "video_id": clean_vid,
            "channel_id": cached.channel_id,
            "alternate_titles": list(cached.alternate_titles),
            "updated_cache": False,
            "reason": f"Title matches authoritative metadata ({ctype}).",
        }

    # 2. Match against already-recorded A/B variant for this exact video_id + channel
    existing_alts = list(cached.alternate_titles or [])
    if any(titles_match_normalized(alt, clean_obs) for alt in existing_alts):
        return {
            "resolved": True,
            "conflict_type": "YOUTUBE_AB_TITLE_VARIANT",
            "authoritative_title": cached.title,
            "observed_title": clean_obs,
            "video_id": clean_vid,
            "channel_id": cached.channel_id,
            "alternate_titles": existing_alts,
            "updated_cache": False,
            "reason": f"Matched verified A/B title variant for '{clean_vid}'; using authoritative primary '{cached.title}'.",
        }

    # 3. Attempt live authoritative refresh ONLY if refresh_fn is supplied
    if refresh_fn is None:
        return _fail(
            "UNRESOLVED_TITLE_CONFLICT",
            f"TITLE_METADATA_MISMATCH: '{clean_obs}' conflicts with authoritative cached '{cached.title}' for '{clean_vid}'.",
            auth_title=cached.title,
            channel_id=cached.channel_id,
        )

    fresh_meta = refresh_fn(clean_vid)
    if fresh_meta is None or getattr(fresh_meta, "status", "error") != "success":
        return _fail(
            "UNRESOLVED_TITLE_CONFLICT",
            f"TITLE_CONFLICT_REFRESH_FAILED: Could not verify '{clean_obs}' against live YouTube source for '{clean_vid}'.",
            auth_title=cached.title,
            channel_id=cached.channel_id,
        )

    if str(fresh_meta.video_id).strip().lower() != clean_vid.lower():
        return _fail(
            "CROSS_VIDEO_CONTAMINATION",
            f"CROSS_VIDEO_REFRESH_REJECTED: Refreshed metadata video_id '{fresh_meta.video_id}' != '{clean_vid}'.",
            auth_title=cached.title,
            channel_id=cached.channel_id,
        )

    fresh_chan_check = validate_identity_binding(
        candidate={
            "video_id": clean_vid,
            "creator_name": cached.uploader or candidate_creator,
            "channel_id": cached.channel_id or candidate_channel_id,
            "channel_handle": cached.uploader_id or candidate_channel_handle,
        },
        metadata=fresh_meta,
    )
    if not fresh_chan_check.is_valid:
        return _fail(
            "CHANNEL_OR_VIDEO_IDENTITY_CONFLICT",
            f"REFRESH_CHANNEL_MISMATCH: {fresh_chan_check.error_message}",
            auth_title=cached.title,
            channel_id=cached.channel_id,
        )

    fresh_title = sanitize_video_title(fresh_meta.title)
    fresh_alts = [sanitize_video_title(t) for t in (getattr(fresh_meta, "alternate_titles", None) or []) if sanitize_video_title(t)]
    matches_fresh_primary = titles_match_normalized(fresh_title, clean_obs)
    matches_fresh_alt = any(titles_match_normalized(alt, clean_obs) for alt in fresh_alts)
    if not matches_fresh_primary and not matches_fresh_alt:
        return _fail(
            "UNRESOLVED_TITLE_CONFLICT",
            f"GENUINE_TITLE_MISMATCH: Candidate '{clean_obs}' matches neither cached '{cached.title}' nor refreshed '{fresh_title}' for '{clean_vid}'.",
            auth_title=fresh_title or cached.title,
            channel_id=cached.channel_id,
        )

    conflict_kind = "POST_UPLOAD_TITLE_UPDATE" if (matches_fresh_primary and not fresh_alts) else "YOUTUBE_AB_TITLE_VARIANT"
    new_primary = fresh_title if matches_fresh_primary else fresh_title
    merged_alts: list[str] = []
    for t in [cached.title, clean_obs, *existing_alts, *fresh_alts]:
        clean_t = sanitize_video_title(t)
        if clean_t and not titles_match_normalized(clean_t, new_primary):
            if not any(titles_match_normalized(x, clean_t) for x in merged_alts):
                merged_alts.append(clean_t)

    history = list(cached.title_conflict_history or [])
    history.append({
        "detected_at": datetime.now(timezone.utc).isoformat(),
        "conflict_type": conflict_kind,
        "previous_authoritative_title": cached.title,
        "observed_title": clean_obs,
        "resolved_authoritative_title": new_primary,
        "metadata_source": getattr(fresh_meta, "metadata_source", None) or "refreshed_youtube",
    })

    updated = VideoMetadata(**{
        **cached.model_dump(),
        "title": new_primary,
        "alternate_titles": merged_alts,
        "title_conflict_status": conflict_kind,
        "title_conflict_history": history,
        "metadata_source": getattr(fresh_meta, "metadata_source", None) or cached.metadata_source,
    })
    save_metadata(updated, eff_dir)
    logger.warning(
        f"[METADATA][{clean_vid}] Reconciled {conflict_kind}: "
        f"'{cached.title}' -> '{new_primary}' (alternates={merged_alts})"
    )
    return {
        "resolved": True,
        "conflict_type": conflict_kind,
        "authoritative_title": new_primary,
        "observed_title": clean_obs,
        "video_id": clean_vid,
        "channel_id": cached.channel_id,
        "alternate_titles": merged_alts,
        "updated_cache": True,
        "reason": f"Resolved {conflict_kind} for '{clean_vid}' via single authoritative metadata store.",
    }
