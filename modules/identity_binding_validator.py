"""
modules/identity_binding_validator.py
======================================
Authoritative Fail-Closed Identity Binding & Cross-Validation Engine.

Enforces strict identity binding across all TAI pipeline stages:
1. Prospect Selection & Ingestion (Module 0B / Stage 0)
2. Metadata Retrieval & Caching (Module 2)
3. Generation Preparation & Authorization (Module 4 / Gemini Images)
4. Downstream Outreach Eligibility (Module 5 / Titan Mail Writer)

Core Invariants:
- A candidate video cannot be queued, authorized, or generated if its candidate
  channel identity (name, handle, channel ID, URL, or title) conflicts with the
  authoritative YouTube metadata stored in data/metadata/{video_id}.json.
- Mismatches FAIL CLOSED before any browser launch, Playwright session, or Gemini submission.
- Missing, corrupt, or stale metadata fails closed immediately.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union
import unicodedata

from loguru import logger

from modules.config import PROJECT_ROOT

DEFAULT_METADATA_DIR = PROJECT_ROOT / "data" / "metadata"


class IdentityBindingStatus(str, Enum):
    """Fine-grained classification of identity validation outcomes."""
    VALID = "VALID"
    MISMATCH_CREATOR_NAME = "MISMATCH_CREATOR_NAME"
    MISMATCH_CHANNEL_ID = "MISMATCH_CHANNEL_ID"
    MISMATCH_CHANNEL_HANDLE = "MISMATCH_CHANNEL_HANDLE"
    MISMATCH_VIDEO_TITLE = "MISMATCH_VIDEO_TITLE"
    MISSING_AUTHORITATIVE_METADATA = "MISSING_AUTHORITATIVE_METADATA"
    CORRUPT_METADATA = "CORRUPT_METADATA"
    STALE_METADATA = "STALE_METADATA"
    INVALID_ARGUMENTS = "INVALID_ARGUMENTS"


class IdentityMismatchError(Exception):
    """Raised when candidate identity conflicts with authoritative YouTube metadata."""
    def __init__(self, message: str, status: IdentityBindingStatus, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.details = details or {}


@dataclass(frozen=True)
class CandidateIdentity:
    """Strongly-typed candidate identity passed from intake or operator directive."""
    video_id: str
    creator_name: Optional[str] = None
    channel_id: Optional[str] = None
    channel_url: Optional[str] = None
    channel_handle: Optional[str] = None
    video_title: Optional[str] = None
    contact_email: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> CandidateIdentity:
        vid = str(data.get("video_id") or data.get("creator_id") or "").strip()
        c_name = data.get("creator_name") or data.get("channel_name") or data.get("creator") or data.get("uploader")
        c_id = data.get("channel_id")
        c_url = data.get("channel_url") or data.get("url")
        c_handle = data.get("channel_handle") or data.get("uploader_id") or data.get("handle")
        v_title = data.get("video_title") or data.get("title")
        email = data.get("contact_email") or data.get("email") or data.get("expected_email")
        return cls(
            video_id=vid,
            creator_name=str(c_name).strip() if c_name else None,
            channel_id=str(c_id).strip() if c_id else None,
            channel_url=str(c_url).strip() if c_url else None,
            channel_handle=str(c_handle).strip() if c_handle else None,
            video_title=str(v_title).strip() if v_title else None,
            contact_email=str(email).strip() if email else None,
        )


@dataclass(frozen=True)
class AuthoritativeIdentity:
    """Authoritative ground-truth metadata extracted from YouTube."""
    video_id: str
    uploader: str
    uploader_id: str
    channel_id: str
    title: str
    upload_date: Optional[str] = None
    alternate_titles: Tuple[str, ...] = ()
    title_conflict_status: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AuthoritativeIdentity:
        raw_alts = data.get("alternate_titles") or []
        alts = tuple(str(t).strip() for t in raw_alts if isinstance(t, str) and str(t).strip())
        return cls(
            video_id=str(data.get("video_id", "")).strip(),
            uploader=str(data.get("uploader", "")).strip(),
            uploader_id=str(data.get("uploader_id", "")).strip(),
            channel_id=str(data.get("channel_id", "")).strip(),
            title=str(data.get("title", "")).strip(),
            upload_date=data.get("upload_date"),
            alternate_titles=alts,
            title_conflict_status=data.get("title_conflict_status"),
        )


@dataclass(frozen=True)
class IdentityBindingResult:
    """Comprehensive result of identity binding validation."""
    is_valid: bool
    status: IdentityBindingStatus
    error_message: str
    video_id: str
    candidate_summary: Dict[str, Any]
    authoritative_summary: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "status": self.status.value,
            "error_message": self.error_message,
            "video_id": self.video_id,
            "candidate_summary": self.candidate_summary,
            "authoritative_summary": self.authoritative_summary,
        }


def strip_collaboration_suffix(name: Optional[str]) -> str:
    """
    Remove YouTube collaboration count suffixes (e.g., ``and 2 more``,
    ``, and 1 other``, ``& 3 others``) without altering genuine creator names
    containing ``and`` (e.g., ``Mark and Sarah``).
    """
    if not name:
        return ""
    cleaned = re.sub(r"\s+", " ", str(name)).strip()
    cleaned = re.sub(
        r"(?:\s*,)?\s+(?:and|&)\s+\d+\s+(?:more|others?)\b.*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    return cleaned


def normalize_string_for_identity(text: Optional[str]) -> str:
    """
    Normalizes a string for robust, case-insensitive, punctuation-insensitive identity comparison.
    Preserves alphanumeric characters across Unicode scripts (Latin, Devanagari, Hangul, Cyrillic, etc.).
    """
    if not text:
        return ""
    norm = unicodedata.normalize("NFC", str(text)).lower().strip()
    # Strip leading @ or common prefixes
    if norm.startswith("@"):
        norm = norm[1:]
    # Remove whitespace and common punctuation symbols
    norm = re.sub(r"[\s\-_.,!?'\"()\[\]{}#]+", "", norm)
    return norm


def extract_handle_or_channel_id(url_or_handle: Optional[str]) -> Optional[str]:
    """
    Extracts handle (e.g. '@WDDetailing') or channel ID (e.g. 'UC...') from a URL or raw string.
    """
    if not url_or_handle:
        return None
    s = str(url_or_handle).strip()
    if "@" in s:
        handle_match = re.search(r"@([a-zA-Z0-9_.-]+)", s)
        if handle_match:
            return f"@{handle_match.group(1)}"
    if "channel/" in s:
        cid_match = re.search(r"channel/([a-zA-Z0-9_-]+)", s)
        if cid_match:
            return cid_match.group(1)
    return s


def validate_identity_binding(
    candidate: Union[CandidateIdentity, Dict[str, Any]],
    metadata: Optional[Union[AuthoritativeIdentity, Dict[str, Any]]] = None,
    metadata_dir: Optional[Path] = None,
    enforce_strict: bool = True,
) -> IdentityBindingResult:
    """
    Authoritative identity binding validation function.
    
    Verifies that the candidate identity matches authoritative YouTube metadata:
    1. Video ID is valid and non-empty.
    2. Authoritative metadata exists and is not corrupt or stale.
    3. Candidate video title matches authoritative title (if candidate title provided).
    4. Candidate creator / channel name matches uploader or handle (if candidate creator provided).
    5. Candidate channel ID matches authoritative channel ID (if provided).
    6. Candidate channel URL / handle matches authoritative handle (if provided).
    
    Fails closed immediately on any conflict.
    """
    cand = candidate if isinstance(candidate, CandidateIdentity) else CandidateIdentity.from_dict(candidate)
    clean_vid = cand.video_id.strip()

    cand_summary = {
        "video_id": clean_vid,
        "creator_name": cand.creator_name,
        "channel_id": cand.channel_id,
        "channel_url": cand.channel_url,
        "channel_handle": cand.channel_handle,
        "video_title": cand.video_title,
    }

    if not clean_vid:
        return IdentityBindingResult(
            is_valid=False,
            status=IdentityBindingStatus.INVALID_ARGUMENTS,
            error_message="MISSING_VIDEO_ID: Candidate video ID is empty.",
            video_id="",
            candidate_summary=cand_summary,
            authoritative_summary={},
        )

    # Resolve Authoritative Metadata
    auth_meta: Optional[AuthoritativeIdentity] = None
    if metadata is not None:
        if isinstance(metadata, AuthoritativeIdentity):
            auth_meta = metadata
        elif isinstance(metadata, dict):
            auth_meta = AuthoritativeIdentity.from_dict(metadata)
        elif hasattr(metadata, "video_id"):
            auth_meta = AuthoritativeIdentity(
                video_id=str(getattr(metadata, "video_id", "")).strip(),
                uploader=str(getattr(metadata, "uploader", getattr(metadata, "channel_title", ""))).strip(),
                uploader_id=str(getattr(metadata, "uploader_id", getattr(metadata, "channel_id", ""))).strip(),
                channel_id=str(getattr(metadata, "channel_id", "")).strip(),
                title=str(getattr(metadata, "title", "")).strip(),
                upload_date=getattr(metadata, "upload_date", None),
            )
    else:
        # Load from authoritative on-disk cache
        m_dir = metadata_dir or DEFAULT_METADATA_DIR
        meta_file = m_dir / f"{clean_vid}.json"
        if not meta_file.exists():
            if not enforce_strict and not cand.creator_name:
                return IdentityBindingResult(
                    is_valid=True,
                    status=IdentityBindingStatus.VALID,
                    error_message="",
                    video_id=clean_vid,
                    candidate_summary=cand_summary,
                    authoritative_summary={},
                )
            return IdentityBindingResult(
                is_valid=False,
                status=IdentityBindingStatus.MISSING_AUTHORITATIVE_METADATA,
                error_message=f"MISSING_AUTHORITATIVE_METADATA: No authoritative metadata file found at {meta_file}.",
                video_id=clean_vid,
                candidate_summary=cand_summary,
                authoritative_summary={},
            )
        try:
            raw_json = json.loads(meta_file.read_text(encoding="utf-8"))
            auth_meta = AuthoritativeIdentity.from_dict(raw_json)
        except Exception as exc:
            return IdentityBindingResult(
                is_valid=False,
                status=IdentityBindingStatus.CORRUPT_METADATA,
                error_message=f"CORRUPT_METADATA: Failed parsing cached metadata JSON for {clean_vid}: {exc}",
                video_id=clean_vid,
                candidate_summary=cand_summary,
                authoritative_summary={},
            )

    auth_summary = {
        "video_id": auth_meta.video_id,
        "uploader": auth_meta.uploader,
        "uploader_id": auth_meta.uploader_id,
        "channel_id": auth_meta.channel_id,
        "title": auth_meta.title,
        "alternate_titles": list(auth_meta.alternate_titles),
        "title_conflict_status": auth_meta.title_conflict_status,
    }

    # Stale / Empty Metadata Assertion
    if not auth_meta.title or (not auth_meta.uploader and not auth_meta.channel_id):
        return IdentityBindingResult(
            is_valid=False,
            status=IdentityBindingStatus.STALE_METADATA,
            error_message=(
                f"STALE_OR_INCOMPLETE_METADATA: Authoritative metadata for {clean_vid} is missing "
                f"critical fields (title='{auth_meta.title}', uploader='{auth_meta.uploader}', channel_id='{auth_meta.channel_id}')."
            ),
            video_id=clean_vid,
            candidate_summary=cand_summary,
            authoritative_summary=auth_summary,
        )

    # Video ID Assertion
    if auth_meta.video_id and auth_meta.video_id.lower() != clean_vid.lower():
        return IdentityBindingResult(
            is_valid=False,
            status=IdentityBindingStatus.INVALID_ARGUMENTS,
            error_message=f"VIDEO_ID_MISMATCH: Candidate video_id '{clean_vid}' != metadata video_id '{auth_meta.video_id}'.",
            video_id=clean_vid,
            candidate_summary=cand_summary,
            authoritative_summary=auth_summary,
        )

    # 1. Creator / Channel Name Cross-Validation (mandatory before title A/B checks)
    if cand.creator_name and cand.creator_name.lower() not in ("unknown", "none", "null", ""):
        norm_cand_creator = normalize_string_for_identity(strip_collaboration_suffix(cand.creator_name))
        norm_auth_uploader = normalize_string_for_identity(strip_collaboration_suffix(auth_meta.uploader))
        norm_auth_handle = normalize_string_for_identity(auth_meta.uploader_id)
        norm_auth_cid = normalize_string_for_identity(auth_meta.channel_id)

        # Match against uploader, handle, or channel_id
        matches_uploader = norm_cand_creator == norm_auth_uploader
        matches_handle = norm_cand_creator == norm_auth_handle
        matches_cid = norm_cand_creator == norm_auth_cid

        # Substring / partial match if one is contained in the other and length >= 4
        contains_uploader = (
            len(norm_cand_creator) >= 4 and len(norm_auth_uploader) >= 4 and
            (norm_cand_creator in norm_auth_uploader or norm_auth_uploader in norm_cand_creator)
        )
        contains_handle = (
            len(norm_cand_creator) >= 4 and len(norm_auth_handle) >= 4 and
            (norm_cand_creator in norm_auth_handle or norm_auth_handle in norm_cand_creator)
        )

        if not (matches_uploader or matches_handle or matches_cid or contains_uploader or contains_handle):
            return IdentityBindingResult(
                is_valid=False,
                status=IdentityBindingStatus.MISMATCH_CREATOR_NAME,
                error_message=(
                    f"IDENTITY_MISMATCH_CREATOR_NAME: Candidate creator '{cand.creator_name}' "
                    f"does not match authoritative uploader '{auth_meta.uploader}' "
                    f"or handle '{auth_meta.uploader_id}' for video '{clean_vid}'."
                ),
                video_id=clean_vid,
                candidate_summary=cand_summary,
                authoritative_summary=auth_summary,
            )

    # 2. Channel ID Cross-Validation
    if cand.channel_id:
        norm_cand_cid = normalize_string_for_identity(cand.channel_id)
        norm_auth_cid = normalize_string_for_identity(auth_meta.channel_id)
        if norm_cand_cid != norm_auth_cid:
            return IdentityBindingResult(
                is_valid=False,
                status=IdentityBindingStatus.MISMATCH_CHANNEL_ID,
                error_message=(
                    f"IDENTITY_MISMATCH_CHANNEL_ID: Candidate channel ID '{cand.channel_id}' "
                    f"does not match authoritative channel ID '{auth_meta.channel_id}' for video '{clean_vid}'."
                ),
                video_id=clean_vid,
                candidate_summary=cand_summary,
                authoritative_summary=auth_summary,
            )

    # 3. Channel URL / Handle Cross-Validation
    extracted_handle = extract_handle_or_channel_id(cand.channel_url) or cand.channel_handle
    if extracted_handle and extracted_handle.startswith("@"):
        norm_cand_handle = normalize_string_for_identity(extracted_handle)
        norm_auth_handle = normalize_string_for_identity(auth_meta.uploader_id)
        norm_auth_uploader = normalize_string_for_identity(auth_meta.uploader)
        if norm_cand_handle != norm_auth_handle and norm_cand_handle != norm_auth_uploader:
            return IdentityBindingResult(
                is_valid=False,
                status=IdentityBindingStatus.MISMATCH_CHANNEL_HANDLE,
                error_message=(
                    f"IDENTITY_MISMATCH_CHANNEL_HANDLE: Candidate handle '{extracted_handle}' "
                    f"does not match authoritative handle '{auth_meta.uploader_id}' for video '{clean_vid}'."
                ),
                video_id=clean_vid,
                candidate_summary=cand_summary,
                authoritative_summary=auth_summary,
            )

    # 4. Video Title Cross-Validation (case & whitespace normalized, preserving punctuation & Unicode)
    if cand.video_title:
        from modules.title_context_assembler import matches_localized_title_suffix, titles_match_normalized
        verified_channel = (
            bool(cand.channel_id and auth_meta.channel_id)
            or (
                bool(extracted_handle and extracted_handle.startswith("@"))
                and normalize_string_for_identity(extracted_handle) == normalize_string_for_identity(auth_meta.uploader_id)
            )
            or (
                bool(cand.creator_name and auth_meta.uploader)
                and normalize_string_for_identity(cand.creator_name) not in ("unknown", "none", "null", "")
                and normalize_string_for_identity(cand.creator_name) == normalize_string_for_identity(auth_meta.uploader)
            )
        )
        title_ok = titles_match_normalized(cand.video_title, auth_meta.title) or (
            verified_channel and matches_localized_title_suffix(cand.video_title, auth_meta.title)
        )
        matched_ab = False
        if not title_ok and auth_meta.alternate_titles:
            matched_ab = any(titles_match_normalized(cand.video_title, alt) for alt in auth_meta.alternate_titles)
            title_ok = matched_ab
        if not title_ok:
            return IdentityBindingResult(
                is_valid=False,
                status=IdentityBindingStatus.MISMATCH_VIDEO_TITLE,
                error_message=(
                    f"IDENTITY_MISMATCH_VIDEO_TITLE: Candidate video title '{cand.video_title}' "
                    f"does not match authoritative YouTube title '{auth_meta.title}' for video '{clean_vid}'."
                ),
                video_id=clean_vid,
                candidate_summary=cand_summary,
                authoritative_summary=auth_summary,
            )

    logger.debug(
        f"[IDENTITY_BINDING][VALID][{clean_vid}] Successfully bound candidate to "
        f"uploader='{auth_meta.uploader}', title='{auth_meta.title[:30]}...'"
    )
    return IdentityBindingResult(
        is_valid=True,
        status=IdentityBindingStatus.VALID,
        error_message="",
        video_id=clean_vid,
        candidate_summary=cand_summary,
        authoritative_summary=auth_summary,
    )


def assert_identity_binding(
    candidate: Union[CandidateIdentity, Dict[str, Any]],
    metadata: Optional[Union[AuthoritativeIdentity, Dict[str, Any]]] = None,
    metadata_dir: Optional[Path] = None,
) -> IdentityBindingResult:
    """
    Asserts identity binding; raises IdentityMismatchError if validation fails.
    """
    result = validate_identity_binding(
        candidate=candidate,
        metadata=metadata,
        metadata_dir=metadata_dir,
    )
    if not result.is_valid:
        raise IdentityMismatchError(
            message=result.error_message,
            status=result.status,
            details=result.to_dict(),
        )
    return result
