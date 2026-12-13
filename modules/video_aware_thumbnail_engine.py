"""
modules/video_aware_thumbnail_engine.py
=======================================

Authoritative Video-Aware Single-Pass Thumbnail Generation Engine.

Replaces the legacy two-pass image generation workflow with a clean,
two-turn video-aware generation workflow in Gemini Web:

Turn 1 (Video Analysis):
  - Send the creator's actual YouTube video URL to Gemini Web with the
    creative analysis prompt.
  - Wait for response completion.
  - Verify substantive, video-specific analysis (fail-fast on access blocks,
    private videos, age restrictions, or empty responses).

Turn 2 (Thumbnail Redesign in Same Conversation):
  - Upload the original thumbnail to the SAME conversation.
  - Verify attachment in the prompt composer.
  - Submit the redesign prompt requesting a substantially different,
    compelling visual concept.
  - Exactly ONE image-generation submission occurs.
  - Extract the generated image using the proven Canvas/Blob extractor.

Post-Generation:
  - In-paint/crop watermark via remove_gemini_watermark.
  - Verify technical integrity (1280x720, 16:9, non-blank, no UI contamination).
  - Promote to canonical artifact paths.
"""

from __future__ import annotations

import datetime
from pathlib import Path
import re
import shutil
import time
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from loguru import logger
from PIL import Image

from modules.config import (
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
    DEFAULT_GEMINI_SEARCH_STALL_THRESHOLD_SECONDS,
    GEMINI_SEARCH_STALL_THRESHOLD_SECONDS,
    GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS,
    DEFAULT_GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS,
    GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS,
    DEFAULT_GEMINI_METADATA_FALLBACK_STALL_SECONDS,
    GEMINI_METADATA_FALLBACK_STALL_SECONDS,
    PROJECT_ROOT,
)
from modules.gemini_account_router import CreatorAccountSession
from modules.gemini_browser_automation import (
    classify_gemini_failure,
    generate_video_aware_thumbnail_via_gemini_web,
    is_gemini_provider_refusal,
    is_gemini_public_figure_refusal,
)
from modules.gemini_watermark_remover import remove_gemini_watermark
from modules.two_pass_thumbnail_engine import verify_thumbnail_technical_integrity


# ===========================================================================
# 1. CANONICAL PROMPT SPECIFICATIONS (SECTIONS 3 & 5)
# ===========================================================================

VIDEO_ANALYSIS_PROMPT_TEMPLATE: str = (
    "Analyze this YouTube video to understand its actual content and creative concept.\n\n"
    "Video URL:\n"
    "{youtube_video_url}\n\n"
    "Analyze the available video content and identify:\n\n"
    "- The main subject and purpose of the video.\n"
    "- The most interesting, surprising, or visually compelling moments.\n"
    "- The people, objects, locations, and events that define the video.\n"
    "- The strongest truthful visual hook for a YouTube thumbnail.\n"
    "- The overall mood, genre, and intended audience.\n"
    "- Any important visual details that could help create a compelling thumbnail.\n\n"
    "Focus on the actual video content rather than guessing from the title.\n\n"
    "We will use this understanding to create a completely new thumbnail in the next step.\n\n"
    "Keep the analysis focused on useful creative information."
)

VIDEO_AWARE_REDESIGN_PROMPT: str = (
    "The attached image is the original thumbnail for the YouTube video you just analyzed.\n\n"
    "Create a substantially better thumbnail for this video.\n\n"
    "Use your understanding of the actual video to develop a fresh creative concept instead of simply copying or lightly editing the original.\n\n"
    "CREATIVE DIRECTION:\n\n"
    "- Create a noticeably different composition, perspective, subject arrangement, and visual presentation from the original thumbnail.\n"
    "- Give the new thumbnail its own distinctive visual identity.\n"
    "- Experiment with different typography, headline treatment, lighting, colors, camera perspective, and subject placement where appropriate.\n"
    "- Identify the strongest truthful visual hook from the actual video.\n"
    "- Make the main subject immediately understandable and visually clear.\n"
    "- Make the result compelling, professional, and appropriate for the video's genre and intended audience.\n"
    "- Preserve the real identity of recognizable people when appropriate.\n"
    "- Keep the depicted events and subject matter consistent with the video.\n"
    "- Use a short, compelling headline when text would improve the result.\n"
    "- Make text readable at small thumbnail sizes.\n\n"
    "Use the original thumbnail to understand the video's subject and context, not as a composition that must be preserved.\n\n"
    "Do not reproduce the original's layout, camera angle, subject placement, background arrangement, or overall visual composition.\n\n"
    "The new thumbnail should communicate the same underlying video concept through a substantially different creative execution.\n\n"
    "These are creative guidelines, not rigid rules. Use your own creative judgment to determine the best composition and visual treatment.\n\n"
    "Avoid generic designs, unnecessary elements, excessive text, and misleading representations of the video.\n\n"
    "Generate the finished YouTube thumbnail directly. Do not respond with an explanation or a design proposal instead of the image."
)

METADATA_FALLBACK_PROMPT_TEMPLATE: str = (
    "The video could not be analyzed directly because its captions or transcript were unavailable.\n\n"
    "Use the following metadata to understand the video's likely subject and intended concept.\n\n"
    "VIDEO TITLE:\n"
    "{title}\n\n"
    "VIDEO DESCRIPTION:\n"
    "{description}\n\n"
    "CHANNEL:\n"
    "{channel_name}\n\n"
    "CHANNEL DESCRIPTION:\n"
    "{channel_description}\n\n"
    "AVAILABLE TAGS:\n"
    "{tags}\n\n"
    "DURATION:\n"
    "{duration}\n\n"
    "Based only on the information provided, identify the likely subject, intended audience, genre, and possible thumbnail concepts.\n\n"
    "Clearly distinguish information supported by the metadata from assumptions. Do not invent specific events, scenes, people, or visual details that the metadata does not establish.\n\n"
    "Recommend a compelling thumbnail concept that can be developed without misrepresenting the video."
)

METADATA_GROUNDED_REDESIGN_PROMPT: str = (
    "The attached image is the original thumbnail for the YouTube video whose metadata you just analyzed.\n\n"
    "Create a substantially better thumbnail for this video.\n\n"
    "Use the metadata-grounded creative concept to develop a fresh, professional thumbnail instead of simply copying or lightly editing the original.\n\n"
    "CREATIVE DIRECTION:\n\n"
    "- Create a noticeably different composition, perspective, subject arrangement, and visual presentation from the original thumbnail.\n"
    "- Give the new thumbnail its own distinctive visual identity.\n"
    "- Experiment with different typography, headline treatment, lighting, colors, camera perspective, and subject placement where appropriate.\n"
    "- Focus on the likely subject and concept established by the metadata.\n"
    "- Avoid inventing specific visual events or details that the metadata does not support.\n"
    "- Make the main subject immediately understandable and visually clear.\n"
    "- Make the result compelling, professional, and appropriate for the video's genre and intended audience.\n"
    "- Preserve the real identity of recognizable people when appropriate.\n"
    "- Keep the depicted subject matter truthful to the video metadata.\n"
    "- Use a short, compelling headline when text would improve the result.\n"
    "- Make text readable at small thumbnail sizes.\n\n"
    "Use the original thumbnail to understand the video's subject and context, not as a composition that must be preserved.\n\n"
    "Do not reproduce the original's layout, camera angle, subject placement, background arrangement, or overall visual composition.\n\n"
    "The new thumbnail should communicate the video concept through a substantially different creative execution.\n\n"
    "These are creative guidelines, not rigid rules. Use your own creative judgment to determine the best composition and visual treatment.\n\n"
    "Avoid generic designs, unnecessary elements, excessive text, and misleading representations of the video.\n\n"
    "Generate the finished YouTube thumbnail directly. Do not respond with an explanation or a design proposal instead of the image."
)


# ===========================================================================
# 2. VIDEO ACCESS & ERROR CLASSIFICATION
# ===========================================================================

from enum import Enum


class VideoAnalysisFailureCategory(str, Enum):
    TRANSCRIPT_UNAVAILABLE = "TRANSCRIPT_UNAVAILABLE"
    VIDEO_INACCESSIBLE = "VIDEO_INACCESSIBLE"
    INVALID_URL = "INVALID_URL"
    AUTH_CHALLENGE = "AUTH_CHALLENGE"
    NETWORK_BROWSER_FAILURE = "NETWORK_BROWSER_FAILURE"
    VIDEO_ANALYSIS_TIMEOUT = "VIDEO_ANALYSIS_TIMEOUT"
    OTHER_FAILURE = "OTHER_FAILURE"


VIDEO_ANALYSIS_TIMEOUT_PHRASES: List[str] = [
    "video_analysis_timeout",
    "video analysis timed out",
    "video analysis timeout",
    "text generation timed out",
    "timed out waiting for video analysis",
    "timed out waiting for gemini",
    "timed out after",
    "deadline exceeded",
    "timeout_seconds exceeded",
    "execution timed out",
]

TRANSCRIPT_UNAVAILABLE_PHRASES: List[str] = [
    "cannot retrieve the transcript",
    "unable to retrieve the transcript",
    "can't retrieve the transcript",
    "no transcript available",
    "no transcript",
    "transcript unavailable",
    "transcript is unavailable",
    "captions unavailable",
    "captions are unavailable",
    "no captions available",
    "no captions",
    "could not find captions",
    "couldn't find captions",
    "no subtitles available",
    "no subtitles",
    "subtitles unavailable",
    "transcript is disabled",
    "subtitles are disabled",
    "having a hard time fulfilling your request",
    "hard time fulfilling your request",
    "i encountered an error doing what you asked",
    "encountered an error doing what you asked",
    "sorry, something went wrong",
    "i seem to be encountering an error",
]

VIDEO_INACCESSIBLE_PHRASES: List[str] = [
    "private video",
    "video is private",
    "this video is private",
    "video is unavailable",
    "video unavailable",
    "this video is unavailable",
    "unavailable video",
    "video has been removed",
    "this video has been removed",
    "sign in to confirm your age",
    "age-restricted",
    "video is age-restricted",
    "account associated with this video has been terminated",
    "the uploader has not made this video available",
]

INVALID_URL_PHRASES: List[str] = [
    "cannot open links",
    "can't open links",
    "invalid url",
    "invalid link",
    "malformed url",
    "not a valid youtube link",
    "not a valid youtube url",
    "i do not have access to external links",
    "i cannot access external links",
]

AUTH_CHALLENGE_PHRASES: List[str] = [
    "authentication_required",
    "auth_error",
    "account challenge",
    "recaptcha",
    "google.com/sorry",
    "sign in to confirm",
]

NETWORK_BROWSER_PHRASES: List[str] = [
    "target closed",
    "browser disconnected",
    "browser page or context was closed",
    "net::err",
    "navigation timeout",
]

# Backwards compatibility union
INACCESSIBLE_VIDEO_PHRASES: List[str] = (
    TRANSCRIPT_UNAVAILABLE_PHRASES
    + VIDEO_INACCESSIBLE_PHRASES
    + INVALID_URL_PHRASES
)


def classify_video_analysis_failure(
    raw_text: Optional[str],
    status_msg: str = "",
    cached_metadata: Optional[Any] = None,
    is_search_stall: bool = False,
    video_id: Optional[str] = None,
) -> VideoAnalysisFailureCategory:
    """
    Step 2: Inspects error signals and classifies the failure type.
    Strictly distinguishes transcript/caption unavailability from private/inaccessible videos,
    invalid URLs, authentication challenges, browser crashes, or video analysis timeouts.

    Search-Stall Evidence-Based Classification:
    - Confirmed search stall occurs when is_search_stall is True, or status_msg indicates GEMINI_SEARCH_STALL.
    - Stronger evidence (auth challenge, private/inaccessible video, invalid URL, browser crash) ALWAYS takes precedence.
    - If a confirmed search stall occurs AND transcript metadata is null (and no inaccessibility evidence),
      it is classified as TRANSCRIPT_UNAVAILABLE.
    - If a search stall occurs but transcript metadata is present/available, or transcript is unknown,
      it is NOT classified as TRANSCRIPT_UNAVAILABLE (preserves VIDEO_ANALYSIS_TIMEOUT).
    - Generic timeouts without search-stall evidence and null transcript preserve VIDEO_ANALYSIS_TIMEOUT.
    """
    combined = f"{raw_text or ''} {status_msg or ''}".strip().lower()
    if not combined:
        return VideoAnalysisFailureCategory.OTHER_FAILURE

    # 1. Auth challenge check (strongest precedence)
    for p in AUTH_CHALLENGE_PHRASES:
        if p in combined:
            return VideoAnalysisFailureCategory.AUTH_CHALLENGE

    # 2. Inaccessible / Private / Age-restricted check (strong precedence over timeouts and stalls)
    for p in VIDEO_INACCESSIBLE_PHRASES:
        if p in combined:
            return VideoAnalysisFailureCategory.VIDEO_INACCESSIBLE

    # Resolve cached metadata object if needed
    meta_obj = cached_metadata
    if meta_obj is None and video_id:
        try:
            from modules.youtube_metadata import load_cached_metadata
            meta_obj = load_cached_metadata(str(video_id).strip())
        except Exception:
            pass

    if meta_obj is not None:
        meta_err = ""
        meta_status = ""
        if isinstance(meta_obj, dict):
            meta_err = str(meta_obj.get("error_message") or "").lower()
            meta_status = str(meta_obj.get("status") or "").lower()
        else:
            meta_err = str(getattr(meta_obj, "error_message", "") or "").lower()
            meta_status = str(getattr(meta_obj, "status", "") or "").lower()

        if meta_status in ("inaccessible", "private", "deleted", "unavailable"):
            return VideoAnalysisFailureCategory.VIDEO_INACCESSIBLE
        if any(p in meta_err for p in VIDEO_INACCESSIBLE_PHRASES):
            return VideoAnalysisFailureCategory.VIDEO_INACCESSIBLE

    # 3. Invalid URL check
    for p in INVALID_URL_PHRASES:
        if p in combined:
            return VideoAnalysisFailureCategory.INVALID_URL

    # 4. Network / Browser failure check
    for p in NETWORK_BROWSER_PHRASES:
        if p in combined:
            return VideoAnalysisFailureCategory.NETWORK_BROWSER_FAILURE

    # 5. Confirmed Search Stall Check (with evidence of null transcript)
    stall_detected = bool(
        is_search_stall
        or "search_stall" in combined
        or "search extension stalled" in combined
        or "gemini_search_stall" in combined
    )

    if stall_detected:
        raw_transcript = None
        if meta_obj is not None:
            if isinstance(meta_obj, dict):
                raw_transcript = meta_obj.get("transcript")
            else:
                raw_transcript = getattr(meta_obj, "transcript", None)

        # Check if transcript metadata is null, empty, or absent
        has_no_transcript = False
        if raw_transcript is None:
            has_no_transcript = True
        elif isinstance(raw_transcript, (str, list, dict)) and len(raw_transcript) == 0:
            has_no_transcript = True

        if has_no_transcript:
            # Confirmed search stall + transcript metadata is absent/empty + no stronger inaccessibility evidence:
            # Safely classify as TRANSCRIPT_UNAVAILABLE to trigger Step 3 Metadata Fallback.
            return VideoAnalysisFailureCategory.TRANSCRIPT_UNAVAILABLE
        else:
            # Transcripts ARE available in metadata! The search stall cannot be attributed to missing captions.
            # Preserve VIDEO_ANALYSIS_TIMEOUT.
            return VideoAnalysisFailureCategory.VIDEO_ANALYSIS_TIMEOUT

    # 6. Video Analysis Timeout check (MUST occur before transcript/caption phrase checks)
    for p in VIDEO_ANALYSIS_TIMEOUT_PHRASES:
        if p in combined:
            return VideoAnalysisFailureCategory.VIDEO_ANALYSIS_TIMEOUT

    # 7. Explicit transcript / Caption unavailable phrases
    for p in TRANSCRIPT_UNAVAILABLE_PHRASES:
        if p in combined:
            return VideoAnalysisFailureCategory.TRANSCRIPT_UNAVAILABLE

    return VideoAnalysisFailureCategory.OTHER_FAILURE


def extract_available_video_metadata(
    video_id: str,
    video_title: str = "",
    channel_name: str = "",
    fallback_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Step 3: Collects available metadata using the project's existing metadata mechanisms:
      - Loads cached metadata from data/metadata/{video_id}.json if present
      - Incorporates fallback_metadata dict if provided
      - Incorporates passed video_title and channel_name
    Does NOT invent missing metadata.
    """
    clean_vid = str(video_id).strip()
    meta_dict: Dict[str, Any] = {
        "title": video_title or "",
        "description": "",
        "channel_name": channel_name or "",
        "channel_description": "",
        "tags": "",
        "duration": "",
        "categories": "",
        "available_fields": [],
    }

    # 1. Overlay caller-provided fallback metadata
    if fallback_metadata and isinstance(fallback_metadata, dict):
        if fallback_metadata.get("title"):
            meta_dict["title"] = str(fallback_metadata["title"]).strip()
        if fallback_metadata.get("description"):
            meta_dict["description"] = str(fallback_metadata["description"]).strip()
        if fallback_metadata.get("channel_name") or fallback_metadata.get("uploader"):
            meta_dict["channel_name"] = str(fallback_metadata.get("channel_name") or fallback_metadata.get("uploader")).strip()
        if fallback_metadata.get("channel_description"):
            meta_dict["channel_description"] = str(fallback_metadata["channel_description"]).strip()
        if fallback_metadata.get("tags"):
            raw_tags = fallback_metadata["tags"]
            meta_dict["tags"] = ", ".join(raw_tags) if isinstance(raw_tags, list) else str(raw_tags).strip()
        if fallback_metadata.get("duration"):
            dur = fallback_metadata["duration"]
            meta_dict["duration"] = f"{dur} seconds" if isinstance(dur, (int, float)) else str(dur).strip()
        if fallback_metadata.get("categories"):
            raw_cats = fallback_metadata["categories"]
            meta_dict["categories"] = ", ".join(raw_cats) if isinstance(raw_cats, list) else str(raw_cats).strip()

    # 2. Overlay disk cached metadata if present
    try:
        from modules.youtube_metadata import load_cached_metadata
        cached = load_cached_metadata(clean_vid)
        if cached:
            if not meta_dict["title"] and getattr(cached, "title", None):
                meta_dict["title"] = str(cached.title).strip()
            if not meta_dict["description"] and getattr(cached, "description", None):
                meta_dict["description"] = str(cached.description).strip()
            if not meta_dict["channel_name"]:
                uploader = getattr(cached, "uploader", "")
                cm = getattr(cached, "channel_metadata", None)
                cm_name = getattr(cm, "channel_name", "") if cm else ""
                meta_dict["channel_name"] = str(uploader or cm_name).strip()
            if not meta_dict["channel_description"]:
                cm = getattr(cached, "channel_metadata", None)
                if cm and getattr(cm, "channel_description", None):
                    meta_dict["channel_description"] = str(cm.channel_description).strip()
            if not meta_dict["tags"] and getattr(cached, "tags", None):
                meta_dict["tags"] = ", ".join(cached.tags)
            if not meta_dict["duration"] and getattr(cached, "duration", None):
                meta_dict["duration"] = f"{cached.duration} seconds"
            if not meta_dict["categories"] and getattr(cached, "categories", None):
                meta_dict["categories"] = ", ".join(cached.categories)
    except Exception as exc:
        logger.debug(f"[METADATA_EXTRACT] Note loading cached metadata for {clean_vid}: {exc}")

    avail = []
    for k in ["title", "description", "channel_name", "channel_description", "tags", "duration", "categories"]:
        if meta_dict.get(k):
            avail.append(k)
    meta_dict["available_fields"] = avail
    return meta_dict


def is_sufficient_metadata(metadata: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Step 4: Check if metadata is sufficient to establish a useful, truthful thumbnail concept.
    Rejects missing, empty, generic placeholder, or contradictory metadata.
    """
    if not metadata or not isinstance(metadata, dict):
        return False, "Metadata dictionary is missing or empty"

    title = str(metadata.get("title") or "").strip()
    desc = str(metadata.get("description") or "").strip()
    tags = str(metadata.get("tags") or "").strip()

    if not title or len(title) < 4:
        return False, "Video title is missing or too short to identify subject"

    generic_titles = {"video", "untitled", "test", "my video", "new video", "video title"}
    if title.lower() in generic_titles and len(desc) < 20:
        return False, f"Title '{title}' is a generic placeholder and description is insufficient"

    has_substantive_desc = len(desc) >= 20
    has_tags = len(tags) > 0 and tags.lower() != "none provided"
    has_descriptive_title = len(title) >= 10 and len(title.split()) >= 2

    if not (has_substantive_desc or has_tags or has_descriptive_title):
        return False, "Metadata lacks sufficient information (title too brief, no description, no tags)"

    return True, f"Metadata is sufficient ({len(metadata.get('available_fields', []))} fields available)"


def verify_metadata_fallback_response(raw_text: Optional[str]) -> Tuple[bool, str]:
    """
    Verifies that Gemini Web provided a useful, metadata-grounded creative brief
    rather than an error, refusal, or generic acknowledgment.
    """
    if not raw_text or not isinstance(raw_text, str):
        return False, "Metadata fallback response is empty or null"

    cleaned = raw_text.strip()
    if len(cleaned) < 80:
        return False, f"Metadata fallback response too brief ({len(cleaned)} chars) to be substantive"

    lower_text = cleaned.lower()

    for phrase in [
        "i encountered an error",
        "sorry, something went wrong",
        "i cannot fulfill",
        "unable to assist",
        "having trouble",
        "having a hard time fulfilling your request",
        "hard time fulfilling your request",
        "can i help you with something else instead",
    ]:
        if phrase in lower_text:
            return False, f"Gemini reported error in metadata fallback: '{phrase}'"

    is_refusal, ref_reason = is_gemini_provider_refusal(cleaned)
    if is_refusal:
        return False, f"Gemini provider refusal during metadata fallback: {ref_reason}"

    is_pub_fig, pub_reason = is_gemini_public_figure_refusal(cleaned)
    if is_pub_fig:
        return False, f"Gemini public figure refusal during metadata fallback: {pub_reason}"

    creative_signals = [
        "subject",
        "audience",
        "genre",
        "concept",
        "thumbnail",
        "hook",
        "visual",
        "theme",
        "likely",
        "metadata",
        "title",
        "direction",
    ]
    matched_signals = sum(1 for s in creative_signals if s in lower_text)
    if matched_signals < 2 and len(cleaned) < 150:
        return False, "Metadata fallback response lacks substantive creative insights"

    return True, f"Metadata fallback verified ({len(cleaned)} chars, {matched_signals} creative signals)"


def verify_video_analysis_response(raw_text: Optional[str], video_url: str = "") -> Tuple[bool, str]:
    """
    Verifies that Gemini Web actually accessed and processed the YouTube video content,
    rather than returning an error alert, empty text, or a generic link-access refusal.

    Returns:
        (is_valid: bool, reason: str)
    """
    if not raw_text or not isinstance(raw_text, str):
        return False, "VIDEO_ACCESS_FAILED: Video analysis response is empty or null"

    cleaned = raw_text.strip()
    if len(cleaned) < 80:
        return False, f"VIDEO_ACCESS_FAILED: Video analysis response too brief ({len(cleaned)} chars) to be substantive"

    lower_text = cleaned.lower()

    # 1. Check for explicit link / video inaccessibility refusals
    for phrase in INACCESSIBLE_VIDEO_PHRASES:
        if phrase in lower_text:
            return False, f"VIDEO_ACCESS_FAILED: Gemini reported video inaccessibility: '{phrase}'"

    # 2. Check for provider safety refusals
    is_refusal, ref_reason = is_gemini_provider_refusal(cleaned)
    if is_refusal:
        return False, f"Gemini provider refusal during video analysis: {ref_reason}"

    is_pub_fig, pub_reason = is_gemini_public_figure_refusal(cleaned)
    if is_pub_fig:
        return False, f"Gemini public figure refusal during video analysis: {pub_reason}"

    # 3. Check for substantive content indicators
    substantive_signals = [
        "subject",
        "purpose",
        "hook",
        "visual",
        "moment",
        "mood",
        "audience",
        "thumbnail",
        "video",
        "content",
        "scene",
        "person",
        "people",
        "bike",
        "car",
        "trial",
        "challenge",
    ]
    matched_signals = sum(1 for s in substantive_signals if s in lower_text)
    if matched_signals < 2 and len(cleaned) < 150:
        return False, "Video analysis response lacks substantive creative insights"

    return True, f"Video access verified ({len(cleaned)} chars, {matched_signals} creative signals)"


# ===========================================================================
# 3. AUTHORITATIVE VIDEO-AWARE GENERATION WORKFLOW
# ===========================================================================

def generate_video_aware_thumbnail(
    video_id: str,
    youtube_video_url: str,
    source_thumbnail_path: Union[Path, str],
    video_title: str,
    output_dir: Path,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    account_id: str = "ACCOUNT_1",
    debug_dir: Optional[Path] = None,
    headless: bool = False,
    minimize_window: bool = False,
    max_retries: int = 1,
    force_refresh: bool = False,
    account_session: Optional[CreatorAccountSession] = None,
    channel_name: str = "",
    fallback_metadata: Optional[Dict[str, Any]] = None,
    video_analysis_timeout_seconds: Optional[float] = None,
    search_stall_threshold_seconds: Optional[float] = None,
    metadata_fallback_timeout_seconds: Optional[float] = None,
    metadata_fallback_stall_seconds: Optional[float] = None,
    stage_callback: Optional[Callable[[str, int, str], None]] = None,
    can_proceed_to_gemini: bool = True,
    use_alternative_strategy: bool = False,
    public_figure_name: Optional[str] = None,
    public_figure_status: Optional[str] = None,
) -> Tuple[bool, Optional[Path], Optional[str], str, Dict[str, Any]]:
    """
    Executes the Video-Aware Single-Pass Thumbnail Generation workflow:
      1. Turn 1: Analyze the YouTube video in Gemini Web.
      2. If direct video analysis fails due to missing transcript/captions,
         execute Step 3 Metadata Fallback in the same conversation.
      3. Verify substantive creative brief.
      4. Turn 2: Upload original thumbnail to the SAME conversation.
      5. Submit single-pass redesign prompt (strictly ONE image submission).
      6. Extract image, remove watermark, and verify technical integrity.

    Returns:
        (success, canonical_image_path, analysis_text, message, telemetry)
    """
    clean_vid = str(video_id).strip()
    t_start = time.time()
    eff_analysis_timeout = (
        float(video_analysis_timeout_seconds)
        if video_analysis_timeout_seconds is not None
        else GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS
    )
    eff_search_stall_threshold = (
        float(search_stall_threshold_seconds)
        if search_stall_threshold_seconds is not None
        else GEMINI_SEARCH_STALL_THRESHOLD_SECONDS
    )
    eff_metadata_fallback_timeout = (
        float(metadata_fallback_timeout_seconds)
        if metadata_fallback_timeout_seconds is not None
        else GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS
    )
    eff_metadata_fallback_stall = (
        float(metadata_fallback_stall_seconds)
        if metadata_fallback_stall_seconds is not None
        else GEMINI_METADATA_FALLBACK_STALL_SECONDS
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    debug_d = debug_dir or (PROJECT_ROOT / "data" / "gemini_automation_debug")
    debug_d.mkdir(parents=True, exist_ok=True)

    # Centralized Submission Policy Interlock before identity check or browser launch
    from modules.gemini_submission_ledger import authorize_gemini_submission, get_submission_ledger
    auth_res = authorize_gemini_submission(video_id=clean_vid, qa_dir=output_dir, allow_artifact_recovery=False)
    norm_pf_status = str(public_figure_status or "").strip().upper()
    explicit_policy_halt = (
        (can_proceed_to_gemini is False)
        or bool(use_alternative_strategy)
        or norm_pf_status in ("PUBLIC_FIGURE_UNSUPPORTED", "POLICY_BLOCKED_PUBLIC_FIGURE", "PUBLIC_FIGURE_REFUSAL")
    )
    if not auth_res.allowed or explicit_policy_halt:
        if explicit_policy_halt and not auth_res.is_policy_blocked:
            halt_msg = (
                f"POLICY_BLOCKED_PUBLIC_FIGURE: Video-aware generation halted by public-figure safety propagation "
                f"(can_proceed_to_gemini={can_proceed_to_gemini}, use_alternative_strategy={use_alternative_strategy}, "
                f"public_figure_name={public_figure_name or 'unknown'})"
            )
            try:
                get_submission_ledger(video_id=clean_vid, qa_dir=output_dir).record_policy_blocked_public_figure(
                    reason=halt_msg,
                    raw_response=halt_msg,
                    evidence=f"can_proceed_to_gemini={can_proceed_to_gemini}",
                )
            except Exception:
                pass
        else:
            halt_msg = auth_res.reason
        logger.warning(f"[VIDEO_AWARE_ENGINE][INTERLOCK][{clean_vid}] {halt_msg}")
        is_pub_blk = auth_res.is_policy_blocked or explicit_policy_halt
        return False, None, None, halt_msg, {
            "error": halt_msg,
            "failure_classification": "POLICY_BLOCKED_PUBLIC_FIGURE" if is_pub_blk else "SUBMISSION_BLOCKED",
            "image_generation_submissions": 0,
        }

    # REM-02: Pre-generation identity binding verification before browser launch
    from modules.identity_binding_validator import validate_identity_binding
    ident_res = validate_identity_binding(
        candidate={
            "video_id": clean_vid,
            "creator_name": channel_name,
            "video_title": video_title,
            "channel_url": youtube_video_url,
        },
        metadata=fallback_metadata,
    )
    if not ident_res.is_valid:
        err_msg = f"IDENTITY_MISMATCH: {ident_res.error_message}"
        logger.error(f"[VIDEO_AWARE_ENGINE] {err_msg}. Halting before browser launch.")
        return False, None, None, err_msg, {
            "error": err_msg,
            "failure_classification": "IDENTITY_MISMATCH",
            "image_generation_submissions": 0,
        }

    src_thumb = Path(source_thumbnail_path) if source_thumbnail_path else (PROJECT_ROOT / "data" / "thumbnails" / f"{clean_vid}.jpg")
    eff_prof_dir = Path(browser_profile_dir) if browser_profile_dir else (PROJECT_ROOT / "data" / "browser_profiles" / "account_1")
    eff_video_url = youtube_video_url or f"https://www.youtube.com/watch?v={clean_vid}"

    meta_info = extract_available_video_metadata(clean_vid, video_title, channel_name, fallback_metadata)

    telemetry: Dict[str, Any] = {
        "video_id": clean_vid,
        "youtube_video_url": eff_video_url,
        "source_thumbnail_path": str(src_thumb),
        "video_analysis_attempts": 0,
        "video_access_verified": False,
        "thumbnail_upload_verified": False,
        "image_generation_submissions": 0,
        "image_generation_retries": 0,
        "final_image_success": False,
        "elapsed_time_s": 0.0,
        "failure_reason": None,
        "video_context_source": "FAILED",
        "context_source_outcome": "VIDEO_CONTEXT_FAILED",
        "failure_classification": None,
        "metadata_fields_available": meta_info.get("available_fields", []),
        "fallback_result": "SKIPPED",
        "final_outcome": "VIDEO_CONTEXT_FAILED",
    }

    # Verify source thumbnail exists
    if not src_thumb.exists():
        err_msg = f"Original thumbnail not found at: {src_thumb}"
        logger.error(f"[VIDEO_AWARE][{clean_vid}] {err_msg}")
        telemetry["failure_reason"] = err_msg
        return False, None, None, err_msg, telemetry

    # Artifact destinations
    raw_gen_path = output_dir / f"{clean_vid}_raw_generated.png"
    clean_path = output_dir / f"{clean_vid}_clean.png"
    final_canonical_path = output_dir / f"{clean_vid}.png"

    # Idempotency check
    if not force_refresh and final_canonical_path.exists():
        try:
            ok, msg = verify_thumbnail_technical_integrity(final_canonical_path, video_id=clean_vid)
            if ok:
                logger.info(f"[VIDEO_AWARE][{clean_vid}] Canonical generated thumbnail already exists and is valid. Reusing.")
                telemetry["final_image_success"] = True
                telemetry["elapsed_time_s"] = round(time.time() - t_start, 2)
                telemetry["video_context_source"] = "VIDEO_ANALYSIS"
                telemetry["context_source_outcome"] = "VIDEO_ANALYSIS_SUCCESS"
                telemetry["final_outcome"] = "VIDEO_ANALYSIS_SUCCESS"
                return True, final_canonical_path, None, "Reused existing validated thumbnail", telemetry
        except Exception:
            final_canonical_path.unlink(missing_ok=True)

    # Format analysis prompt with exact video URL
    analysis_prompt = VIDEO_ANALYSIS_PROMPT_TEMPLATE.format(youtube_video_url=eff_video_url)
    redesign_prompt = VIDEO_AWARE_REDESIGN_PROMPT

    # Persist prompts for QA observability
    (output_dir / f"{clean_vid}_video_analysis_prompt.txt").write_text(analysis_prompt, encoding="utf-8")
    (output_dir / f"{clean_vid}_redesign_prompt.txt").write_text(redesign_prompt, encoding="utf-8")

    logger.info(
        f"[VIDEO_AWARE][START]\n"
        f"  video_id: {clean_vid}\n"
        f"  video_url: {eff_video_url}\n"
        f"  source_thumbnail: {src_thumb}\n"
        f"  account: {account_id}\n"
        f"  profile: {eff_prof_dir.name}\n"
        f"  analysis_timeout: {eff_analysis_timeout}s"
    )

    total_attempts = 1 + max(0, max_retries)
    current_prof = eff_prof_dir
    current_acc = account_id
    analysis_text: Optional[str] = None
    gen_success = False
    gen_path: Optional[Path] = None
    gen_msg = ""

    for attempt in range(1, total_attempts + 1):
        telemetry["video_analysis_attempts"] += 1
        if attempt > 1:
            telemetry["image_generation_retries"] += 1
            logger.info(f"[VIDEO_AWARE][RETRY] Retrying video-aware generation attempt {attempt}/{total_attempts}...")

        try:
            success, saved_img, extracted_analysis, status_msg, is_recoverable = generate_video_aware_thumbnail_via_gemini_web(
                video_url=eff_video_url,
                thumbnail_path=src_thumb,
                video_analysis_prompt=analysis_prompt,
                redesign_prompt=redesign_prompt,
                output_image_path=raw_gen_path,
                video_id=clean_vid,
                browser_profile_dir=current_prof,
                debug_dir=debug_d,
                headless=headless,
                minimize_window=minimize_window,
                account_id=current_acc,
                video_title=video_title,
                channel_name=channel_name,
                fallback_metadata=fallback_metadata,
                video_analysis_timeout_seconds=eff_analysis_timeout,
                search_stall_threshold_seconds=eff_search_stall_threshold,
                metadata_fallback_timeout_seconds=eff_metadata_fallback_timeout,
                metadata_fallback_stall_seconds=eff_metadata_fallback_stall,
                stage_callback=stage_callback,
            )

            analysis_text = extracted_analysis
            gen_msg = status_msg

            if "IMAGE_GENERATION_SUBMITTED" in status_msg or (saved_img and saved_img.exists()):
                telemetry["image_generation_submissions"] += 1

            if "CONTEXT_SOURCE:METADATA_FALLBACK" in status_msg:
                telemetry["video_context_source"] = "METADATA_FALLBACK"
                telemetry["context_source_outcome"] = "METADATA_FALLBACK_SUCCESS"
                telemetry["fallback_result"] = "SUCCESS"
                telemetry["failure_classification"] = "TRANSCRIPT_UNAVAILABLE"
                telemetry["video_access_verified"] = True
            elif "CONTEXT_SOURCE:VIDEO_ANALYSIS" in status_msg:
                telemetry["video_context_source"] = "VIDEO_ANALYSIS"
                telemetry["context_source_outcome"] = "VIDEO_ANALYSIS_SUCCESS"
                telemetry["fallback_result"] = "SKIPPED"
                telemetry["failure_classification"] = None
                telemetry["video_access_verified"] = True
            elif "INSUFFICIENT_VIDEO_CONTEXT" in status_msg:
                telemetry["video_context_source"] = "FAILED"
                telemetry["context_source_outcome"] = "VIDEO_CONTEXT_FAILED"
                telemetry["final_outcome"] = "VIDEO_CONTEXT_FAILED"
                telemetry["fallback_result"] = "INSUFFICIENT_METADATA"
                telemetry["failure_classification"] = "TRANSCRIPT_UNAVAILABLE"
                telemetry["failure_reason"] = "INSUFFICIENT_VIDEO_CONTEXT"
            elif "VIDEO_CONTEXT_FAILED:" in status_msg:
                telemetry["video_context_source"] = "FAILED"
                telemetry["context_source_outcome"] = "VIDEO_CONTEXT_FAILED"
                telemetry["final_outcome"] = "VIDEO_CONTEXT_FAILED"
                telemetry["fallback_result"] = "SKIPPED"
                for cat in VideoAnalysisFailureCategory:
                    if cat.value in status_msg:
                        telemetry["failure_classification"] = cat.value
                        break
                telemetry["failure_reason"] = status_msg
            elif extracted_analysis:
                is_substantive, verify_msg = verify_video_analysis_response(extracted_analysis, eff_video_url)
                telemetry["video_access_verified"] = is_substantive
                if is_substantive:
                    telemetry["video_context_source"] = "VIDEO_ANALYSIS"
                    telemetry["context_source_outcome"] = "VIDEO_ANALYSIS_SUCCESS"
                else:
                    logger.warning(f"[VIDEO_AWARE][{clean_vid}] Video analysis verification: {verify_msg}")

            if "AUTHENTICATION_REQUIRED" in status_msg or "AUTH_ERROR" in status_msg:
                telemetry["failure_classification"] = VideoAnalysisFailureCategory.AUTH_CHALLENGE.value
            elif "NETWORK_BROWSER_FAILURE" in status_msg:
                telemetry["failure_classification"] = VideoAnalysisFailureCategory.NETWORK_BROWSER_FAILURE.value
            elif "VIDEO_ANALYSIS_TIMEOUT" in status_msg or "timed out" in status_msg.lower():
                telemetry["failure_classification"] = VideoAnalysisFailureCategory.VIDEO_ANALYSIS_TIMEOUT.value

            if "THUMBNAIL_ATTACHED" in status_msg or success:
                telemetry["thumbnail_upload_verified"] = True

            if success and saved_img and saved_img.exists():
                gen_success = True
                gen_path = saved_img
                break

            # Handle account auth or timeout failover
            if is_recoverable and account_session is not None and attempt < total_attempts:
                is_auth_err = ("AUTHENTICATION_REQUIRED" in status_msg or "AUTH_ERROR" in status_msg)
                rotated = account_session.rotate_or_failover(
                    reason=f"Video-aware attempt {attempt} failed: {status_msg}",
                    is_auth_error=is_auth_err,
                )
                if rotated is not None:
                    new_acc, new_prof = rotated
                    logger.info(f"[VIDEO_AWARE] Rotated account from {current_acc} to {new_acc} ({new_prof.name}). Retrying...")
                    current_acc = new_acc
                    current_prof = new_prof
                    continue

            # Non-recoverable failure (e.g. video inaccessibility or explicit provider refusal)
            if not is_recoverable:
                logger.error(f"[VIDEO_AWARE][NON_RECOVERABLE] Stopping attempts for {clean_vid}: {status_msg}")
                break

        except Exception as exc:
            logger.error(f"[VIDEO_AWARE][EXCEPTION] Attempt {attempt} unhandled exception: {exc}\n{traceback.format_exc()}")
            gen_msg = str(exc)

    telemetry["elapsed_time_s"] = round(time.time() - t_start, 2)

    # Validate generation outcome
    if not gen_success or not gen_path or not gen_path.exists():
        err_msg = gen_msg or "Video-aware thumbnail generation failed to produce an image"
        if telemetry.get("failure_reason") == "INSUFFICIENT_VIDEO_CONTEXT" or "INSUFFICIENT_VIDEO_CONTEXT" in err_msg:
            telemetry["failure_reason"] = "INSUFFICIENT_VIDEO_CONTEXT"
        elif not telemetry.get("failure_reason"):
            telemetry["failure_reason"] = err_msg
        telemetry["video_context_source"] = "FAILED"
        telemetry["context_source_outcome"] = "VIDEO_CONTEXT_FAILED"
        telemetry["final_outcome"] = "VIDEO_CONTEXT_FAILED"
        logger.error(f"[VIDEO_AWARE][FAILURE] video_id={clean_vid} error={err_msg}")
        return False, None, analysis_text, err_msg, telemetry

    # Save video analysis text artifact
    if analysis_text:
        (output_dir / f"{clean_vid}_video_analysis.txt").write_text(analysis_text, encoding="utf-8")

    # Step 5: Watermark Removal
    logger.info(f"[VIDEO_AWARE][WATERMARK] Cleaning Gemini watermark from {gen_path.name}")
    wm_res = remove_gemini_watermark(gen_path, clean_path, force_refresh=True)
    target_promoted = clean_path if (wm_res and wm_res.is_success and clean_path.exists()) else gen_path

    # Step 6: Technical Integrity Validation
    tech_ok, tech_msg = verify_thumbnail_technical_integrity(target_promoted, video_id=clean_vid)
    if not tech_ok:
        err_msg = f"Generated thumbnail technical integrity check failed: {tech_msg}"
        telemetry["failure_reason"] = err_msg
        logger.error(f"[VIDEO_AWARE][TECH_FAIL] {err_msg}")
        return False, None, analysis_text, err_msg, telemetry

    # Step 7: Promote to Final Canonical Artifact
    shutil.copy2(target_promoted, final_canonical_path)
    # Also save deliverable alias in QA folder
    qa_redesign = output_dir / f"{clean_vid}_redesign.png"
    shutil.copy2(final_canonical_path, qa_redesign)

    telemetry["final_image_success"] = True
    telemetry["canonical_thumbnail_path"] = str(final_canonical_path)
    if telemetry.get("video_context_source") == "METADATA_FALLBACK":
        telemetry["context_source_outcome"] = "METADATA_FALLBACK_SUCCESS"
        telemetry["final_outcome"] = "METADATA_FALLBACK_SUCCESS"
    else:
        telemetry["video_context_source"] = "VIDEO_ANALYSIS"
        telemetry["context_source_outcome"] = "VIDEO_ANALYSIS_SUCCESS"
        telemetry["final_outcome"] = "VIDEO_ANALYSIS_SUCCESS"

    logger.info(
        f"[VIDEO_AWARE][SUCCESS] video_id={clean_vid} final_thumbnail={final_canonical_path} "
        f"submissions={telemetry['image_generation_submissions']} time={telemetry['elapsed_time_s']}s"
    )

    return True, final_canonical_path, analysis_text, "Video-aware thumbnail generated successfully", telemetry
