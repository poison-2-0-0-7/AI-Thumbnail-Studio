"""
local_email_composer.py
========================

Deterministic Local Email Composition Engine for the TAI Outreach Pipeline.

Replaces LLM-based (Gemini / Groq / Ollama) email composition with a local,
deterministic, template-based composer.

Contract:
- ZERO network requests.
- ZERO Gemini calls.
- ZERO Groq calls.
- ZERO external text-generation API dependencies.
- Deterministic output for identical inputs.
- Safe creator name & video title personalization.
- Attachment-aware composition (includes before-and-after mention ONLY when verified readable).
- Canonical approved website (https://aithumbnailstudio.in) and support address (support@aithumbnailstudio.com).
- Canonical signature: The AI Thumbnail Studio Team.
- Rigorous 10-point validation before MIME construction.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union
from loguru import logger

from modules.models import contains_forbidden_claim

# ---------------------------------------------------------------------------
# Canonical Template Constants
# ---------------------------------------------------------------------------

CANONICAL_SUBJECT = "We recreated a thumbnail for your recent video!"
CANONICAL_WEBSITE_URL = "https://aithumbnailstudio.in"
CANONICAL_SUPPORT_EMAIL = "support@aithumbnailstudio.com"
CANONICAL_SIGNATURE_TEAM = "The AI Thumbnail Studio Team"
CANONICAL_SIGN_OFF = (
    "Looking forward to hearing your thoughts!\n\n"
    "Best regards,\n"
    "The AI Thumbnail Studio Team"
)

GENERIC_GREETING = "Hi there,"
GENERIC_OPENING = (
    "We recently came across your YouTube content and created a fresh "
    "thumbnail concept that we'd love to share with you."
)

ATTACHMENT_SENTENCE = (
    "We've attached a before-and-after comparison so you can see what we've created."
)

WORKFLOW_PARAGRAPH = (
    "We combine AI-powered video and thumbnail analysis with AI image "
    "generation and manual refinement to develop thumbnail concepts "
    "tailored to each creator's content."
)

COLLABORATION_PARAGRAPH = (
    "We'd love to hear what you think! If you like our approach, we'd be "
    "happy to discuss how we could work together on thumbnails for your "
    "upcoming videos."
)

INFO_PARAGRAPH = (
    "Learn more about us: https://aithumbnailstudio.in\n\n"
    "For any queries, contact support@aithumbnailstudio.com."
)

# Invalid/Generic creator names that must fall back to "Hi there,"
INVALID_CREATOR_NAMES = {
    "",
    "none",
    "null",
    "unknown",
    "unknown creator",
    "there",
    "n/a",
    "na",
    "creator",
    "channel",
    "user",
    "youtube user",
    "admin",
    "support",
}

# Invalid/Generic video titles that must fall back to generic opening
INVALID_VIDEO_TITLES = {
    "",
    "none",
    "null",
    "unknown",
    "unknown video",
    "untitled",
    "untitled video",
    "video",
    "my video",
    "n/a",
    "na",
}

# Forbidden internal terminology and spam patterns
FORBIDDEN_COMPOSITION_PATTERNS: List[str] = [
    r"\b(?:gemini|qwen|ollama|groq|stage\s*n\.?8|stage\s*n\.?9|stage\s*[1-9]|qa\s*gate|quality\s*gate|prompt\s*engineering|llm|pipeline|controller|mock_draft)\b",
    r"\b(?:hope\s+this\s+email\s+finds\s+you\s+well|as\s+an\s+ai|i\s+was\s+thoroughly\s+impressed|i\s+couldn't\s+help\s+but\s+notice\s+your\s+amazing\s+channel|love\s+your\s+content\s+so\s+much|your\s+channel\s+is\s+incredible)\b",
    r"\b(?:hop\s+on\s+a\s+call|jump\s+on\s+a\s+call|book\s+a\s+time|schedule\s+a\s+call|schedule\s+a\s+meeting|zoom\s+call|calendly|buy\s+now|limited\s+time|act\s+now|book\s+your\s+call|urgent)\b",
    r"drive\.google\.com",
    r"dropbox\.com",
]


# ---------------------------------------------------------------------------
# Helper Normalizers & Detectors
# ---------------------------------------------------------------------------

def clean_creator_name(raw_name: Optional[str]) -> Optional[str]:
    """
    Safely clean and validate a creator or channel name.
    Returns the validated clean name string, or None if invalid/missing.
    Never invents names from email addresses or unknown values.
    """
    if raw_name is None or not isinstance(raw_name, str):
        return None

    cleaned = raw_name.strip()
    if not cleaned:
        return None

    # Check for header injection characters
    if any(c in cleaned for c in ("\r", "\n", "\x00")):
        cleaned = re.sub(r"[\r\n\x00]+", " ", cleaned).strip()

    # Reject full email addresses (do not invent a name from email)
    if re.search(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$", cleaned):
        return None

    # Strip handle '@' prefix if present
    if cleaned.startswith("@"):
        cleaned = cleaned.lstrip("@").strip()

    # Collapse multiple whitespaces
    cleaned = re.sub(r"\s+", " ", cleaned)

    if cleaned.lower() in INVALID_CREATOR_NAMES:
        return None

    if len(cleaned) < 2 or cleaned.isdigit():
        return None

    return cleaned


def clean_video_title(raw_title: Optional[str], video_id: Optional[str] = None) -> Optional[str]:
    """
    Safely clean, normalize, and validate a video title.
    Returns the cleaned title string, or None if invalid/missing.
    Normalizes whitespace and strips dangerous characters without altering title meaning.
    """
    if raw_title is None or not isinstance(raw_title, str):
        return None

    cleaned = raw_title.strip()
    if not cleaned:
        return None

    # Collapse newlines/carriage returns/tabs into a single space
    cleaned = re.sub(r"[\r\n\t\x00]+", " ", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)

    # Strip outer matching quotes
    if (cleaned.startswith('"') and cleaned.endswith('"')) or (cleaned.startswith("'") and cleaned.endswith("'")):
        cleaned = cleaned[1:-1].strip()

    if cleaned.lower() in INVALID_VIDEO_TITLES:
        return None

    # If title is literally identical to raw video_id, it is missing real metadata
    if video_id and cleaned.strip() == video_id.strip():
        return None

    # Strip trailing punctuation or dangling separators
    cleaned = re.sub(r"[\s\-\–\—\|\:,]+$", "", cleaned).strip()

    if not cleaned or len(cleaned) < 2:
        return None

    return cleaned


def is_valid_comparison_image(image_path: Union[str, Path, None]) -> bool:
    """
    Verify whether a before-and-after comparison image exists on disk, is non-empty,
    and is readable by Pillow.
    """
    if not image_path:
        return False
    p = Path(image_path)
    if not p.exists() or not p.is_file() or p.stat().st_size == 0:
        return False
    try:
        from PIL import Image
        with Image.open(p) as img:
            img.verify()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Core Local Email Composition Engine
# ---------------------------------------------------------------------------

def compose_outreach_email(
    creator_name: Optional[str] = None,
    video_title: Optional[str] = None,
    video_url: Optional[str] = None,
    comparison_image_available: bool = False,
    video_id: Optional[str] = None,
    **kwargs: Any,
) -> Tuple[str, str, Dict[str, Any]]:
    """
    Deterministically compose the canonical outreach email for a creator.

    Performs NO network requests and calls NO LLM/API.

    Parameters:
        creator_name: Verified creator or channel name. If invalid/missing, falls back to 'Hi there,'.
        video_title: Verified video title. If invalid/missing, falls back to generic content opening.
        video_url: Verified video URL for telemetry/auditing.
        comparison_image_available: True if before-and-after comparison image is verified readable on disk.
        video_id: Optional YouTube video ID for telemetry/tracking.

    Returns:
        Tuple of (subject, body, telemetry_dict).
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    enforce_canary_boundary(
        "email_drafting",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=kwargs.get("run_id"),
        video_id=video_id,
        details={"method": "compose_outreach_email"},
    )
    # 1. Resolve safe greeting
    clean_name = clean_creator_name(creator_name)
    if clean_name:
        greeting = f"Hi {clean_name},"
    else:
        greeting = GENERIC_GREETING

    # 2. Resolve safe video opening
    clean_title = clean_video_title(video_title, video_id=video_id)
    if clean_title:
        opening = (
            f'We recently came across your video, "{clean_title}", and thought '
            f'we could explore a fresh creative direction for its thumbnail.'
        )
    else:
        opening = GENERIC_OPENING

    # 3. Resolve attachment-aware concept paragraph
    if comparison_image_available:
        concept_paragraph = (
            "Our team created a redesigned version inspired by your video's "
            f"concept and visual storytelling. {ATTACHMENT_SENTENCE}"
        )
    else:
        concept_paragraph = (
            "Our team created a redesigned version inspired by your video's "
            "concept and visual storytelling."
        )

    # 4. Assemble canonical paragraphs with clean double-newlines
    paragraphs = [
        greeting,
        opening,
        concept_paragraph,
        WORKFLOW_PARAGRAPH,
        COLLABORATION_PARAGRAPH,
        INFO_PARAGRAPH,
        CANONICAL_SIGN_OFF,
    ]
    body = "\n\n".join(paragraphs)
    subject = CANONICAL_SUBJECT

    # 5. Build structured telemetry
    telemetry: Dict[str, Any] = {
        "email_composition_method": "local_template",
        "creator_name_used": clean_name,
        "video_title_used": clean_title,
        "comparison_image_available": bool(comparison_image_available),
        "video_id": video_id or "",
        "video_url": video_url or "",
        "composed_at": datetime.now(timezone.utc).isoformat(),
    }

    return subject, body, telemetry


# ---------------------------------------------------------------------------
# Strict Email Validator
# ---------------------------------------------------------------------------

def validate_composed_email(
    subject: str,
    body: str,
    comparison_image_available: bool = False,
) -> Tuple[bool, List[str]]:
    """
    Validate every composed email before MIME construction.

    Enforces all 10 canonical production constraints:
    1. Subject is present and non-empty.
    2. Body is present and non-empty.
    3. No unresolved template placeholders remain (e.g. {{...}}).
    4. Creator/video metadata is used safely (no 'None', 'null', 'unknown', or empty placeholders).
    5. The approved website is exactly: https://aithumbnailstudio.in.
    6. The support address is exactly: support@aithumbnailstudio.com.
    7. The signature is: The AI Thumbnail Studio Team.
    8. No unsupported claims about CTR, views, revenue, or subscriber growth.
    9. Attachment consistency: no false attachment claims when image is absent.
    10. Subject and body contain no malformed data or injected CRLF headers.
    """
    errors: List[str] = []

    # 1. Subject present and non-empty
    if not subject or not subject.strip():
        errors.append("Subject line is missing or empty")
        return False, errors

    # 2. Body present and non-empty
    if not body or not body.strip():
        errors.append("Message body is missing or empty")
        return False, errors

    clean_subj = subject.strip()
    clean_body = body.strip()

    # 10a. Header injection prevention in subject
    if any(c in clean_subj for c in ("\r", "\n", "\x00")):
        errors.append("Header injection character (CRLF or null byte) detected in subject line")

    # 3. No unresolved template placeholders
    combined = f"{clean_subj}\n{clean_body}"
    if re.search(r"\{\{.*?\}\}", combined) or "{{" in combined or "}}" in combined:
        errors.append("Unresolved template placeholder(s) detected in email content")

    # 4. Safe creator/video metadata
    if re.search(r"\bHi\s+(?:None|null|unknown|there,.*)\b", clean_body, re.IGNORECASE):
        errors.append("Invalid or unresolved creator name placeholder in greeting")
    if '""' in clean_body or '"None"' in clean_body or '"null"' in clean_body or '"unknown"' in clean_body:
        errors.append("Invalid or empty video title placeholder in body")

    # 5. Approved website exact check
    if CANONICAL_WEBSITE_URL not in clean_body:
        errors.append(f"Approved website URL ({CANONICAL_WEBSITE_URL}) missing from body")

    # Check for unauthorized external URLs
    urls_found = re.findall(r"https?://[^\s\)\"'>]+", clean_body)
    for u in urls_found:
        if "aithumbnailstudio.in" not in u.lower():
            errors.append(f"Unauthorized external URL detected: {u!r}. Only aithumbnailstudio.in is allowed.")

    # 6. Approved support email exact check
    if CANONICAL_SUPPORT_EMAIL not in clean_body:
        errors.append(f"Approved support address ({CANONICAL_SUPPORT_EMAIL}) missing from body")
    if "iafsar2007@gmail.com" in combined or "@gmail.com" in combined:
        errors.append("Unauthorized Gmail address detected in email content")

    # 7. Signature check
    if CANONICAL_SIGNATURE_TEAM not in clean_body:
        errors.append(f"Canonical signature ({CANONICAL_SIGNATURE_TEAM}) missing from body")

    # 8. Forbidden CTR, views, revenue, performance claims
    if contains_forbidden_claim(clean_subj):
        errors.append(f"Forbidden performance or CTR claim in subject: {clean_subj!r}")
    if contains_forbidden_claim(clean_body):
        errors.append("Forbidden performance, CTR, revenue, or view guarantee claim in body")

    # Check forbidden internal terms & clichés
    for pat in FORBIDDEN_COMPOSITION_PATTERNS:
        if re.search(pat, combined, flags=re.IGNORECASE):
            errors.append(f"Forbidden internal term or anti-pattern detected: {pat!r}")

    # 9. Attachment consistency check
    has_attachment_claim = "before-and-after" in clean_body.lower() or "attached" in clean_body.lower()
    if not comparison_image_available and has_attachment_claim:
        errors.append("Body falsely claims comparison image is attached when comparison_image_available=False")
    if comparison_image_available and not has_attachment_claim:
        errors.append("Comparison image is available but body omits attachment notice")

    return len(errors) == 0, errors
