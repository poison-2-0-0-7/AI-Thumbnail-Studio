"""
title_context_assembler.py
===========================
Dynamic YouTube Video-Title Context Assembly Mechanism for Gemini Generation.

Assembles the authoritative 3-input generation payload for TAI (AI Thumbnail Studio):
1. Input 1: Original YouTube thumbnail image (multimodal file attachment).
2. Input 2: Actual YouTube video title (dynamic context block).
3. Input 3: Universal master creative prompt (verbatim, unchanged).

Architectural Guarantees:
- Master prompt remains byte-for-byte unchanged:
  SHA256: f181354ba5bf8962ef2b9b6571b670edceb8ab19db205722611c316b5eecded3
- Strictly title-only: zero video descriptions, channel descriptions, hashtags, or tags.
- Full native Unicode preservation (NFC normalization for Tamil, Hindi, Korean, Japanese, Cyrillic, emojis).
- Sanitizes raw control characters and newlines while preserving punctuation, quotes, and brackets.
- Validates against authoritative cached metadata in data/metadata/{video_id}.json.
- Separate cryptographic hashes:
  * prompt_sha256: Immutable master prompt hash (MASTER_PROMPT_HASH).
  * title_sha256: SHA-256 of the sanitized actual video title.
  * submitted_payload_sha256: SHA-256 of the complete combined payload.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from loguru import logger

from modules.config import PROJECT_ROOT
from modules.gemini_images_automation import (
    GEMINI_MASTER_CREATIVE_PROMPT,
    MASTER_PROMPT_HASH,
)


# ==============================================================================
# AUTHORITATIVE TITLE CONTEXT TEMPLATE
# ==============================================================================

YOUTUBE_VIDEO_TITLE_CONTEXT_TEMPLATE: str = """YOUTUBE VIDEO TITLE CONTEXT:

The supplied original thumbnail belongs to a YouTube video with the following actual title:

"{video_title}"

INSTRUCTIONS:
- Understand the video's central subject, narrative and intended viewer hook.
- Use the title to guide the thumbnail concept.
- Create a thumbnail that accurately represents this specific video.
- Do not assume that every word in the title must appear as text in the image.
- Preserve recognizable subjects and authentic visual references from the original thumbnail."""


# ==============================================================================
# SANITIZATION AND VALIDATION
# ==============================================================================

def sanitize_video_title(raw_title: str) -> str:
    """
    Sanitize a YouTube video title for prompt injection:
    - Normalizes Unicode to NFC (prevents decomposed surrogate artifacts).
    - Preserves all international scripts: Tamil, Hindi, Korean, Japanese, Arabic, Cyrillic.
    - Preserves emojis, exclamation marks, question marks, quotation marks, pipes, and hyphens.
    - Replaces raw newlines, carriage returns, and tabs with a single space.
    - Collapses consecutive whitespace into a single space.
    - Strips leading and trailing whitespace.
    """
    if raw_title is None:
        return ""
    # NFC Unicode normalization
    norm = unicodedata.normalize("NFC", str(raw_title))
    # Replace control characters, newlines, tabs with a single space
    sanitized = re.sub(r"[\r\n\t]+", " ", norm)
    # Collapse multiple consecutive whitespace characters
    sanitized = re.sub(r" {2,}", " ", sanitized)
    return sanitized.strip()


def normalize_title_for_comparison(title: Optional[str]) -> str:
    """
    Normalize a YouTube video title for identity/metadata validation:
    - Applies Unicode NFC normalization so decomposed characters match cleanly.
    - Strips zero-width non-printing artifacts (U+200B, U+FEFF) while preserving
      all Unicode scripts, emojis, ZWJ/variation selectors, and meaningful punctuation.
    - Collapses harmless whitespace differences (NBSP, tabs, newlines, multiple spaces)
      to a single ASCII space and strips leading/trailing whitespace.
    - Applies Unicode casefold() for case-insensitive comparison.
    """
    if title is None:
        return ""
    norm = unicodedata.normalize("NFC", str(title))
    norm = re.sub(r"[\u200b\ufeff]+", "", norm)
    norm = re.sub(r"[\r\n\t\u00a0\u2000-\u200a\s]+", " ", norm)
    return norm.strip().casefold()


def titles_match_normalized(title_a: Optional[str], title_b: Optional[str]) -> bool:
    """Return True if two titles match after case and harmless whitespace normalization."""
    a = normalize_title_for_comparison(title_a)
    b = normalize_title_for_comparison(title_b)
    return bool(a and b and a == b)



def matches_localized_title_suffix(candidate: str, authoritative: str) -> bool:
    """Match the complete secondary title of a bilingual YouTube title."""
    prefix, separator, suffix = authoritative.partition("\u0964")
    return bool(
        separator
        and any(ord(char) > 127 and unicodedata.category(char) == "Lo" for char in prefix)
        and titles_match_normalized(candidate, suffix)
        and any(char.isascii() and char.isalpha() for char in suffix)
    )

def validate_video_title(
    video_id: str,
    video_title: Optional[str],
    creator_name: Optional[str] = None,
    metadata_dir: Optional[Path] = None,
    enforce_metadata_match: bool = True,
    candidate_channel_id: Optional[str] = None,
    candidate_channel_handle: Optional[str] = None,
    allow_ab_variants: bool = True,
) -> Tuple[bool, str, str]:
    """
    Validate that the video title:
    1. Is non-empty and non-blank.
    2. Is not a silent substitution of the video ID itself.
    3. Matches the authoritative title stored in data/metadata/{video_id}.json (normalizing
       harmless case and whitespace differences while preserving meaningful punctuation & Unicode),
       or matches a verified A/B title variant recorded on that exact video_id after mandatory
       channel identity verification.
    4. Matches the candidate creator/channel identity against authoritative metadata if supplied.

    Returns:
        (is_valid, authoritative_or_sanitized_title, error_message)
    """
    clean_vid = str(video_id or "").strip()
    if not clean_vid:
        return False, "", "MISSING_VIDEO_ID: Video ID is empty."

    clean_title = sanitize_video_title(video_title or "")
    if not clean_title:
        return False, "", f"EMPTY_VIDEO_TITLE: Video title for '{clean_vid}' is missing or empty."

    # Prevent silent substitution of video ID as title
    if clean_title.lower() == clean_vid.lower():
        return (
            False,
            "",
            f"SUBSTITUTED_TITLE_REJECTED: Video title for '{clean_vid}' cannot be the video ID itself.",
        )

    # Validate against authoritative on-disk metadata cache if available
    meta_dir = metadata_dir or (PROJECT_ROOT / "data" / "metadata")
    meta_path = meta_dir / f"{clean_vid}.json"
    canonical_title_out = clean_title

    if meta_path.exists():
        try:
            meta_json = json.loads(meta_path.read_text(encoding="utf-8"))
            meta_vid = str(meta_json.get("video_id") or "").strip()
            if meta_vid and meta_vid.lower() != clean_vid.lower():
                return (
                    False,
                    "",
                    f"CROSS_VIDEO_METADATA_CONTAMINATION: Metadata at {meta_path.name} belongs to '{meta_vid}', expected '{clean_vid}'.",
                )

            auth_title = sanitize_video_title(meta_json.get("title", ""))
            if not auth_title:
                return (
                    False,
                    "",
                    f"AUTHORITATIVE_METADATA_EMPTY_TITLE: Cached metadata for '{clean_vid}' has an empty title.",
                )

            localized_suffix = bool(
                enforce_metadata_match
                and (creator_name or candidate_channel_id or candidate_channel_handle)
                and matches_localized_title_suffix(clean_title, auth_title)
            )
            # Verify the localized title and channel together before using the full title.
            if enforce_metadata_match and (creator_name or candidate_channel_id or candidate_channel_handle):
                from modules.identity_binding_validator import validate_identity_binding
                chan_ident = validate_identity_binding(
                    candidate={
                        "video_id": clean_vid,
                        "creator_name": creator_name,
                        "channel_id": candidate_channel_id,
                        "channel_handle": candidate_channel_handle,
                        "video_title": clean_title if localized_suffix else None,
                    },
                    metadata_dir=meta_dir,
                )
                if not chan_ident.is_valid:
                    return False, "", chan_ident.error_message

            if titles_match_normalized(auth_title, clean_title) or localized_suffix:
                canonical_title_out = auth_title
            elif enforce_metadata_match:
                alt_titles = [
                    sanitize_video_title(t)
                    for t in (meta_json.get("alternate_titles") or [])
                    if isinstance(t, str) and sanitize_video_title(t)
                ]
                matched_ab = bool(
                    allow_ab_variants
                    and any(titles_match_normalized(alt, clean_title) for alt in alt_titles)
                )
                if matched_ab:
                    logger.warning(
                        f"[TITLE_VALIDATOR][{clean_vid}] AB_TITLE_VARIANT_MATCH: Passed title "
                        f"'{clean_title}' matches verified YouTube A/B variant for '{clean_vid}'; "
                        f"using authoritative primary title '{auth_title}'."
                    )
                    canonical_title_out = auth_title
                else:
                    return (
                        False,
                        "",
                        f"TITLE_METADATA_MISMATCH: Passed title '{clean_title}' does not match authoritative cached title '{auth_title}' for '{clean_vid}'.",
                    )
        except Exception as exc:
            logger.warning(f"[TITLE_VALIDATOR][{clean_vid}] Could not read metadata cache: {exc}")
            if enforce_metadata_match:
                return (
                    False,
                    "",
                    f"METADATA_READ_ERROR: Error reading cached metadata for '{clean_vid}': {exc}",
                )

    # Fail-closed creator identity binding if creator/channel fields provided (covers when metadata file is missing or fallback validation)
    if (creator_name or candidate_channel_id or candidate_channel_handle) and enforce_metadata_match:
        from modules.identity_binding_validator import validate_identity_binding
        ident_res = validate_identity_binding(
            candidate={
                "video_id": clean_vid,
                "creator_name": creator_name,
                "channel_id": candidate_channel_id,
                "channel_handle": candidate_channel_handle,
                "video_title": canonical_title_out,
            },
            metadata_dir=meta_dir,
        )
        if not ident_res.is_valid:
            return False, "", ident_res.error_message

    return True, canonical_title_out, ""


def assemble_title_context_block(video_title: str) -> str:
    """
    Formats the dynamic YouTube Video Title Context block.
    """
    clean_title = sanitize_video_title(video_title)
    return YOUTUBE_VIDEO_TITLE_CONTEXT_TEMPLATE.format(video_title=clean_title)


def assemble_generation_payload(
    video_title: str,
    master_prompt: Optional[str] = None,
) -> Tuple[str, str, str, str]:
    """
    Assembles the complete 3-input generation payload:
    [YOUTUBE VIDEO TITLE CONTEXT BLOCK] + "\n\n" + [VERBATIM GEMINI_MASTER_CREATIVE_PROMPT]

    Guarantees:
    - Master creative prompt is appended verbatim with zero alterations.
    - Master creative prompt hash strictly verified against MASTER_PROMPT_HASH.

    Returns:
        (full_payload, title_sha256, master_prompt_hash, submitted_payload_sha256)
    """
    clean_title = sanitize_video_title(video_title)
    if not clean_title:
        raise ValueError("Cannot assemble generation payload with empty video title.")

    effective_master = master_prompt if master_prompt is not None else GEMINI_MASTER_CREATIVE_PROMPT
    master_hash = hashlib.sha256(effective_master.strip().encode("utf-8")).hexdigest()

    # Master prompt hash protection invariant
    if master_hash != MASTER_PROMPT_HASH:
        raise RuntimeError(
            f"CRITICAL ARCHITECTURAL VIOLATION: Master creative prompt hash mismatch! "
            f"Expected {MASTER_PROMPT_HASH}, got {master_hash}."
        )

    context_block = assemble_title_context_block(clean_title)
    full_payload = f"{context_block}\n\n{effective_master}"

    title_sha256 = hashlib.sha256(clean_title.encode("utf-8")).hexdigest()
    submitted_payload_sha256 = hashlib.sha256(full_payload.encode("utf-8")).hexdigest()

    return full_payload, title_sha256, master_hash, submitted_payload_sha256
