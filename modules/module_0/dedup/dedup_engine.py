"""
dedup_engine.py
===============
Three-tier candidate deduplication engine for Module 0 — YouTube Prospect Discovery.

Tier 1: Existing creators.csv (via modules.csv_reader)
Tier 2: Module 0 Prospect History (data/prospects.json)
Tier 3: Module 0 Rejection History (data/rejected_prospects.json)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

from loguru import logger

from modules.config import (
    DEFAULT_CSV_PATH,
    MODULE0_PROSPECTS_DB_PATH,
    MODULE0_REJECTED_DB_PATH,
    YOUTUBE_URL_PATTERN,
)
from modules.csv_reader import load_all_creators
from modules.models import CandidateVideo, CreatorContact, ProspectRecord
from modules.module_0.dedup.prospect_store import ProspectStoreManager

VIDEO_ID_REGEX = re.compile(r"^[A-Za-z0-9_-]{11}$")

GENERIC_CHANNEL_IDS = {
    "unknown",
    "youtube creator",
    "youtube_creator",
    "youtube channel",
    "youtube_channel",
    "none",
    "null",
    "undefined",
    "",
}


def is_generic_channel_id(channel_id: str) -> bool:
    """Check if a channel identifier is a generic fallback string that should not trigger channel-wide deduplication."""
    if not channel_id:
        return True
    clean = channel_id.strip().lower()
    return clean in GENERIC_CHANNEL_IDS


def normalize_youtube_video_id(url_or_id: str) -> str:
    """
    Extract canonical 11-character YouTube video ID from raw ID or YouTube URL string.

    Handles:
    - Raw 11-char ID (e.g. "eWzsmjA1vOo")
    - Full URL (e.g. "https://www.youtube.com/watch?v=eWzsmjA1vOo")
    - Short URL (e.g. "https://youtu.be/eWzsmjA1vOo")
    - Parameterized URL (e.g. "https://www.youtube.com/watch?v=eWzsmjA1vOo&feature=share")

    Returns:
        Canonical 11-character video ID string, or stripped string fallback.
    """
    if not url_or_id:
        return ""

    raw = url_or_id.strip()
    if VIDEO_ID_REGEX.match(raw):
        return raw

    # Match using config regex
    match = re.match(YOUTUBE_URL_PATTERN, raw)
    if match:
        extracted = match.group("id_long") or match.group("id_short")
        if extracted:
            return extracted

    # Fallback search for v= parameter
    if "v=" in raw:
        v_part = raw.split("v=")[1].split("&")[0]
        if VIDEO_ID_REGEX.match(v_part):
            return v_part

    # Fallback search for youtu.be/ path
    if "youtu.be/" in raw:
        path_part = raw.split("youtu.be/")[1].split("?")[0]
        if VIDEO_ID_REGEX.match(path_part):
            return path_part

    return raw


def normalize_email(email: str) -> str:
    """
    Normalize email address for case-insensitive duplicate matching.
    """
    if not email:
        return ""
    return email.strip().lower()


def normalize_channel_id(channel_id: str) -> str:
    """
    Normalize channel identifier string.
    """
    if not channel_id:
        return ""
    return channel_id.strip()


CHANNEL_WIDE_REJECTION_KEYWORDS = {
    "SUBSCRIBER_COUNT",
    "CHANNEL_",
    "TELEGRAM_HUMAN_REJECTED",
    "HUMAN_REJECTED",
    "BLACK_LIST",
    "UNQUALIFIED_CHANNEL",
}


def is_channel_wide_rejection_reason(reason: str) -> bool:
    """Determine if a rejection reason represents a channel-wide disqualification."""
    if not reason:
        return False
    reason_upper = reason.upper()
    return any(kw in reason_upper for kw in CHANNEL_WIDE_REJECTION_KEYWORDS)


@dataclass(frozen=True)
class DeduplicationResult:
    """
    Outcome of evaluating a CandidateVideo against the 3 deduplication tiers.
    """

    is_duplicate: bool
    tier: Optional[str] = None
    reason: Optional[str] = None


class CandidateDeduplicationEngine:
    """
    Enforces 3-tier deduplication for Module 0 candidates.
    """

    def __init__(
        self,
        csv_path: Path = DEFAULT_CSV_PATH,
        prospects_db_path: Path = MODULE0_PROSPECTS_DB_PATH,
        rejected_db_path: Path = MODULE0_REJECTED_DB_PATH,
    ) -> None:
        self.csv_path = Path(csv_path)
        self.prospects_db_path = Path(prospects_db_path)
        self.rejected_db_path = Path(rejected_db_path)

    def is_duplicate(
        self, candidate: CandidateVideo, candidate_email: Optional[str] = None
    ) -> DeduplicationResult:
        """
        Check whether candidate is a duplicate across Tier 1, Tier 2, and Tier 3.

        Order of evaluation (cheap -> expensive):
        1. Tier 1: Check creators.csv (email & video_url / video_id)
        2. Tier 2: Check Prospect History (video_id, channel_id, email)
        3. Tier 3: Check Rejection History (video_id, channel_id)

        Returns:
            DeduplicationResult(is_duplicate=True/False, tier=..., reason=...)
        """
        cand_video_id = normalize_youtube_video_id(candidate.video_id)
        cand_channel_id = normalize_channel_id(candidate.channel_id)
        cand_email = normalize_email(candidate_email) if candidate_email else ""

        # --- Tier 1: Check creators.csv ---
        tier1_res = self._check_tier1_creators_csv(cand_video_id, cand_email)
        if tier1_res.is_duplicate:
            return tier1_res

        # --- Tier 2: Check Prospect History ---
        tier2_res = self._check_tier2_prospect_history(cand_video_id, cand_channel_id, cand_email)
        if tier2_res.is_duplicate:
            return tier2_res

        # --- Tier 3: Check Rejection History ---
        tier3_res = self._check_tier3_rejection_history(cand_video_id, cand_channel_id)
        if tier3_res.is_duplicate:
            return tier3_res

        return DeduplicationResult(is_duplicate=False, tier=None, reason=None)

    def _check_tier1_creators_csv(self, cand_video_id: str, cand_email: str) -> DeduplicationResult:
        """Check existing leads in creators.csv."""
        if not self.csv_path.exists():
            return DeduplicationResult(is_duplicate=False)

        creators = load_all_creators(self.csv_path)
        for creator in creators:
            creator_vid_id = normalize_youtube_video_id(creator.video_url)
            if cand_video_id and creator_vid_id and cand_video_id == creator_vid_id:
                logger.debug(f"[MODULE_0][DEDUP] Tier 1 match: video_id={cand_video_id} in creators.csv")
                return DeduplicationResult(
                    is_duplicate=True,
                    tier="TIER1_CREATORS_CSV",
                    reason=f"video_id '{cand_video_id}' already exists in creators.csv",
                )

            creator_email = normalize_email(creator.email)
            if cand_email and creator_email and cand_email == creator_email:
                logger.debug(f"[MODULE_0][DEDUP] Tier 1 match: email={cand_email} in creators.csv")
                return DeduplicationResult(
                    is_duplicate=True,
                    tier="TIER1_CREATORS_CSV",
                    reason=f"email '{cand_email}' already exists in creators.csv",
                )

        return DeduplicationResult(is_duplicate=False)

    def _check_tier2_prospect_history(
        self, cand_video_id: str, cand_channel_id: str, cand_email: str
    ) -> DeduplicationResult:
        """Check processed prospects in data/prospects.json."""
        prospects = ProspectStoreManager.load_records(self.prospects_db_path)
        for rec in prospects:
            cand_info = rec.get("candidate", {})
            rec_vid_id = normalize_youtube_video_id(cand_info.get("video_id", ""))
            if cand_video_id and rec_vid_id and cand_video_id == rec_vid_id:
                logger.debug(f"[MODULE_0][DEDUP] Tier 2 match: video_id={cand_video_id} in prospect history")
                return DeduplicationResult(
                    is_duplicate=True,
                    tier="TIER2_PROSPECT_HISTORY",
                    reason=f"video_id '{cand_video_id}' already processed in prospect history",
                )

            rec_channel_id = normalize_channel_id(cand_info.get("channel_id", ""))
            if (
                cand_channel_id
                and rec_channel_id
                and not is_generic_channel_id(cand_channel_id)
                and not is_generic_channel_id(rec_channel_id)
                and cand_channel_id == rec_channel_id
            ):
                logger.debug(f"[MODULE_0][DEDUP] Tier 2 match: channel_id={cand_channel_id} in prospect history")
                return DeduplicationResult(
                    is_duplicate=True,
                    tier="TIER2_PROSPECT_HISTORY",
                    reason=f"channel_id '{cand_channel_id}' already processed in prospect history",
                )

            contact_info = rec.get("contact", {}) or {}
            rec_email = normalize_email(contact_info.get("email", ""))
            if cand_email and rec_email and cand_email == rec_email:
                logger.debug(f"[MODULE_0][DEDUP] Tier 2 match: email={cand_email} in prospect history")
                return DeduplicationResult(
                    is_duplicate=True,
                    tier="TIER2_PROSPECT_HISTORY",
                    reason=f"email '{cand_email}' already processed in prospect history",
                )

        return DeduplicationResult(is_duplicate=False)

    def _check_tier3_rejection_history(
        self, cand_video_id: str, cand_channel_id: str
    ) -> DeduplicationResult:
        """Check rejected candidates in data/rejected_prospects.json."""
        rejections = ProspectStoreManager.load_records(self.rejected_db_path)
        for rec in rejections:
            rec_vid_id = normalize_youtube_video_id(rec.get("video_id", ""))
            if cand_video_id and rec_vid_id and cand_video_id == rec_vid_id:
                reason = rec.get("rejection_reason", "prior rejection")
                logger.debug(f"[MODULE_0][DEDUP] Tier 3 match: video_id={cand_video_id} in rejection history")
                return DeduplicationResult(
                    is_duplicate=True,
                    tier="TIER3_REJECTION_HISTORY",
                    reason=f"video_id '{cand_video_id}' previously rejected ({reason})",
                )

            rec_channel_id = normalize_channel_id(rec.get("channel_id", ""))
            if (
                cand_channel_id
                and rec_channel_id
                and not is_generic_channel_id(cand_channel_id)
                and not is_generic_channel_id(rec_channel_id)
                and cand_channel_id == rec_channel_id
            ):
                reason = rec.get("rejection_reason", "prior rejection")
                is_ch_wide = rec.get("is_channel_wide")
                if is_ch_wide is None:
                    scope = rec.get("rejection_scope")
                    if scope is not None:
                        is_ch_wide = (scope == "CHANNEL")
                    else:
                        is_ch_wide = is_channel_wide_rejection_reason(reason)

                if is_ch_wide:
                    logger.debug(f"[MODULE_0][DEDUP] Tier 3 match: channel_id={cand_channel_id} (channel-wide rejection: {reason})")
                    return DeduplicationResult(
                        is_duplicate=True,
                        tier="TIER3_REJECTION_HISTORY",
                        reason=f"channel_id '{cand_channel_id}' channel-wide rejected ({reason})",
                    )

        return DeduplicationResult(is_duplicate=False)

    # --- Explicit Persistence Methods ---

    def record_prospect(self, prospect: ProspectRecord) -> bool:
        """
        Explicitly persist evaluated prospect into prospects.json.
        Guarantees idempotency by checking if video_id is already present.
        """
        records = ProspectStoreManager.load_records(self.prospects_db_path)
        cand_v_id = normalize_youtube_video_id(prospect.candidate.video_id)
        for r in records:
            rec_cand = r.get("candidate", {})
            rec_v_id = normalize_youtube_video_id(rec_cand.get("video_id", ""))
            if cand_v_id and rec_v_id and cand_v_id == rec_v_id:
                logger.debug(f"[MODULE_0][DEDUP] Prospect video_id={cand_v_id} already in prospects.json")
                return True

        record_dict = prospect.model_dump()
        return ProspectStoreManager.append_record(self.prospects_db_path, record_dict)

    def record_exported(
        self, candidate_or_prospect: Union[CandidateVideo, ProspectRecord], contact: Optional[CreatorContact] = None
    ) -> bool:
        """
        Record a successfully qualified & exported candidate in persistent prospect history (prospects.json).
        Accepts either a ProspectRecord or a CandidateVideo (with optional CreatorContact).
        Guarantees idempotency across Tier 2 deduplication.
        """
        if isinstance(candidate_or_prospect, ProspectRecord):
            return self.record_prospect(candidate_or_prospect)

        cand = candidate_or_prospect
        prospect = ProspectRecord(
            candidate=cand,
            contact=contact or CreatorContact(email="unknown@export.com", source="module_0b"),
            qualification_status="QUALIFIED",
            opportunity_score=85.0,
            discovered_at=datetime.now(timezone.utc).isoformat(),
        )
        return self.record_prospect(prospect)

    def record_rejection(
        self, candidate: CandidateVideo, rejection_reason: str, is_channel_wide: Optional[bool] = None
    ) -> bool:
        """
        Explicitly persist rejected candidate record into rejected_prospects.json.
        """
        if is_channel_wide is None:
            is_channel_wide = is_channel_wide_rejection_reason(rejection_reason)

        scope = "CHANNEL" if is_channel_wide else "VIDEO"
        record_dict = {
            "video_id": normalize_youtube_video_id(candidate.video_id),
            "video_url": candidate.video_url,
            "channel_id": normalize_channel_id(candidate.channel_id),
            "channel_name": candidate.channel_name,
            "rejection_reason": rejection_reason,
            "rejection_scope": scope,
            "is_channel_wide": is_channel_wide,
            "rejected_at": datetime.now(timezone.utc).isoformat(),
        }
        return ProspectStoreManager.append_record(self.rejected_db_path, record_dict)
