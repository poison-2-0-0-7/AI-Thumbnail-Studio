"""
modules/stage0_lead_ingestion.py
================================

Stage 0: Production Lead Intake, Normalization, Free Multi-Source Contact Discovery & Admissibility Gate.

Core Guarantees & Pipeline Invariants:
1. Deterministic Normalization & Validation:
   - Existing emails are normalized and validated.
   - Legitimate existing business contacts bypass discovery and proceed directly.
2. Free Multi-Source Waterfall (Stages 1-10):
   - Missing or unverified emails trigger `creator_contact_discovery.py` across YouTube, channel metadata,
     link-in-bio hubs, official websites, talent agencies, and Telegram public web previews.
   - Never guess or synthesize emails.
   - Never bypass authwalls, CAPTCHAs, or access controls.
3. Explicit Contact States:
   - VERIFIED: Validated legitimate business/creator email -> Proceeds to production (Gemini, Titan).
   - CONTACT_REVIEW_REQUIRED: Unverified candidate or no public email found -> HALTED before Gemini/Titan.
   - NOT_FOUND: No contact disclosed in public metadata -> HALTED before Gemini/Titan.
   - INVALID: Corrupted, dummy, or synthetic/guessed email -> HALTED before Gemini/Titan.
4. Production Resource Protection:
   - Only VERIFIED contacts may proceed to Gemini thumbnail generation and Titan drafting.
   - Unresolved/review creators consume exactly ZERO Gemini calls, ZERO Before/After compositions,
     ZERO Titan drafts, and ZERO email sends.
5. Idempotent Caching & CSV Safety:
   - Discovered results are cached in `data/cache/contact_discovery/<video_id>.json`.
   - Production CSV (`data/creators.csv`) is strictly preserved and never mutated.
"""

from __future__ import annotations

import concurrent.futures
from dataclasses import asdict, dataclass, field
import datetime
from enum import Enum
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.config import DEFAULT_CSV_PATH
from modules.creator_contact_discovery import (
    CandidateEmail,
    CreatorContactResult,
    assess_business_intent,
    is_ignored_or_guessed_email,
    is_valid_email_syntax,
    normalize_email,
    run_discovery_for_creator,
)
from modules.csv_reader import Creator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONTACT_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "contact_discovery"


# ---------------------------------------------------------------------------
# Contact State Enumeration
# ---------------------------------------------------------------------------
class ContactState(str, Enum):
    """Explicit lifecycle contact status for Stage 0 lead intake and Email Searcher."""
    VERIFIED_EMAIL = "VERIFIED_EMAIL"
    MANUALLY_VERIFIED_EMAIL = "MANUALLY_VERIFIED_EMAIL"
    CONTACT_ROUTE_ONLY = "CONTACT_ROUTE_ONLY"
    CONTACT_REVIEW_REQUIRED = "CONTACT_REVIEW_REQUIRED"
    NO_PUBLIC_CONTACT = "NO_PUBLIC_CONTACT"
    NO_PUBLIC_EMAIL = "NO_PUBLIC_EMAIL"
    SKIPPED_NO_EMAIL = "SKIPPED_NO_EMAIL"
    FAILED_DISCOVERY = "FAILED_DISCOVERY"
    DISCOVERY_ERROR = "DISCOVERY_ERROR"
    EMAIL_NOT_FOUND = "NO_PUBLIC_CONTACT"

    # Backward compatibility aliases
    VERIFIED = "VERIFIED_EMAIL"
    NOT_FOUND = "NO_PUBLIC_CONTACT"
    INVALID = "CONTACT_REVIEW_REQUIRED"
    SKIPPED = "SKIPPED_NO_EMAIL"

    @classmethod
    def _missing_(cls, value: object) -> Optional[ContactState]:
        if isinstance(value, str):
            val_upper = value.upper().strip()
            if val_upper in ("VERIFIED", "VERIFIED_EMAIL", "AUTO_VERIFIED"):
                return cls.VERIFIED_EMAIL
            if val_upper in ("MANUALLY_VERIFIED", "MANUALLY_VERIFIED_EMAIL"):
                return cls.MANUALLY_VERIFIED_EMAIL
            if val_upper in ("SKIPPED_NO_EMAIL", "SKIPPED"):
                return cls.SKIPPED_NO_EMAIL
            if val_upper in ("DISCOVERY_ERROR", "FAILED_DISCOVERY", "FAILED", "ERROR", "TECHNICAL_ERROR"):
                return cls.DISCOVERY_ERROR
            if val_upper in ("NOT_FOUND", "NO_PUBLIC_CONTACT", "EMAIL_NOT_FOUND"):
                return cls.NO_PUBLIC_CONTACT
            if val_upper in ("NO_PUBLIC_EMAIL", "NO_EMAIL"):
                return cls.NO_PUBLIC_EMAIL
            if val_upper in ("INVALID", "CONTACT_REVIEW_REQUIRED"):
                return cls.CONTACT_REVIEW_REQUIRED
            if val_upper == "CONTACT_ROUTE_ONLY":
                return cls.CONTACT_ROUTE_ONLY
        return None


# ---------------------------------------------------------------------------
# Stage 0 Lead Ingestion Result Model
# ---------------------------------------------------------------------------
@dataclass
class Stage0IngestionResult:
    """Consolidated record of Stage 0 lead ingestion, discovery provenance, and admissibility."""
    video_id: str
    video_url: str
    creator_name: Optional[str] = None
    channel_url: Optional[str] = None
    original_email: Optional[str] = None
    discovered_email: Optional[str] = None
    effective_email: Optional[str] = None
    all_emails: List[str] = field(default_factory=list)
    contact_state: ContactState = ContactState.NO_PUBLIC_CONTACT
    can_proceed_to_production: bool = False
    discovery_source: Optional[str] = None
    discovery_platform: Optional[str] = None
    discovery_path: Optional[str] = None
    all_discovery_paths: List[str] = field(default_factory=list)
    confidence: float = 0.0
    platforms_accessible: Dict[str, str] = field(default_factory=dict)
    contact_route: Optional[str] = None
    alternate_routes: Dict[str, str] = field(default_factory=dict)
    evidence_reason: Optional[str] = None
    rejection_reason: Optional[str] = None
    cached: bool = False
    error_message: Optional[str] = None
    duration_seconds: float = 0.0
    discovery_method: Optional[str] = None
    discovery_source_url: Optional[str] = None
    search_account_id: Optional[str] = None
    search_account_email: Optional[str] = None
    search_status: Optional[str] = None
    search_error_reason: Optional[str] = None
    searched_at: Optional[str] = None
    reveal_attempted: bool = False
    reveal_succeeded: bool = False
    outcome_category: Optional[str] = None
    failure_reason: Optional[str] = None
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "video_url": self.video_url,
            "creator_name": self.creator_name,
            "channel_url": self.channel_url,
            "original_email": self.original_email,
            "discovered_email": self.discovered_email,
            "effective_email": self.effective_email,
            "all_emails": self.all_emails or ([self.effective_email] if self.effective_email else []),
            "contact_state": self.contact_state.value if isinstance(self.contact_state, ContactState) else str(self.contact_state),
            "can_proceed_to_production": self.can_proceed_to_production,
            "discovery_source": self.discovery_source,
            "discovery_platform": self.discovery_platform,
            "discovery_path": self.discovery_path,
            "all_discovery_paths": self.all_discovery_paths,
            "confidence": self.confidence,
            "platforms_accessible": self.platforms_accessible,
            "contact_route": self.contact_route,
            "alternate_routes": self.alternate_routes,
            "evidence_reason": self.evidence_reason,
            "rejection_reason": self.rejection_reason,
            "cached": self.cached,
            "error_message": self.error_message,
            "duration_seconds": self.duration_seconds,
            "discovery_method": self.discovery_method,
            "discovery_source_url": self.discovery_source_url,
            "search_account_id": self.search_account_id,
            "search_account_email": self.search_account_email,
            "search_status": self.search_status,
            "search_error_reason": self.search_error_reason,
            "searched_at": self.searched_at,
            "reveal_attempted": self.reveal_attempted,
            "reveal_succeeded": self.reveal_succeeded,
            "outcome_category": self.outcome_category,
            "failure_reason": self.failure_reason,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> Stage0IngestionResult:
        err = d.get("error_message") or d.get("error")
        st = d.get("contact_state")
        if not st and err:
            st = "DISCOVERY_ERROR"
        st = st or "NO_PUBLIC_CONTACT"
        try:
            contact_state = ContactState(st)
        except Exception:
            contact_state = ContactState.CONTACT_REVIEW_REQUIRED

        found_email = d.get("effective_email") or d.get("discovered_email") or d.get("email") or d.get("original_email")
        can_prod = d.get("can_proceed_to_production")
        if can_prod is None:
            can_prod = bool(found_email and not err)

        resolved_state = contact_state
        if found_email and resolved_state in (ContactState.NO_PUBLIC_CONTACT, ContactState.NO_PUBLIC_EMAIL):
            resolved_state = ContactState.VERIFIED_EMAIL

        return cls(
            video_id=d.get("video_id", ""),
            video_url=d.get("video_url", ""),
            creator_name=d.get("creator_name"),
            channel_url=d.get("channel_url"),
            original_email=d.get("original_email"),
            discovered_email=d.get("discovered_email") or found_email,
            effective_email=found_email,
            all_emails=d.get("all_emails", ([found_email] if found_email else [])),
            contact_state=resolved_state,
            can_proceed_to_production=can_prod,
            discovery_source=d.get("discovery_source") or d.get("found_via"),
            discovery_platform=d.get("discovery_platform") or d.get("found_via"),
            discovery_path=d.get("discovery_path"),
            all_discovery_paths=d.get("all_discovery_paths", []),
            confidence=float(d.get("confidence", 0.0)),
            platforms_accessible=d.get("platforms_accessible", {}),
            contact_route=d.get("contact_route"),
            alternate_routes=d.get("alternate_routes", {}),
            evidence_reason=d.get("evidence_reason"),
            rejection_reason=d.get("rejection_reason"),
            cached=d.get("cached", False),
            error_message=err,
            duration_seconds=float(d.get("duration_seconds", 0.0)),
            discovery_method=d.get("discovery_method"),
            discovery_source_url=d.get("discovery_source_url"),
            search_account_id=d.get("search_account_id"),
            search_account_email=d.get("search_account_email"),
            search_status=d.get("search_status"),
            search_error_reason=d.get("search_error_reason"),
            searched_at=d.get("searched_at"),
            reveal_attempted=bool(d.get("reveal_attempted", False)),
            reveal_succeeded=bool(d.get("reveal_succeeded", False)),
            outcome_category=d.get("outcome_category"),
            failure_reason=d.get("failure_reason"),
            timestamp=d.get("timestamp", datetime.datetime.now(datetime.timezone.utc).isoformat()),
        )


# ---------------------------------------------------------------------------
# Persistent & In-Memory Caching Helpers
# ---------------------------------------------------------------------------
_IN_MEMORY_CONTACT_CACHE: Dict[str, Stage0IngestionResult] = {}
_IN_MEMORY_CACHE_LOCK = threading.Lock()


def _get_cache_path(video_id: str, cache_dir: Optional[Path] = None) -> Path:
    target_dir = cache_dir or DEFAULT_CONTACT_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir / f"{video_id}.json"


def get_cached_contact(video_id: str, cache_dir: Optional[Path] = None) -> Optional[Stage0IngestionResult]:
    """Retrieves cached Stage 0 discovery result if available (in-memory first, then disk)."""
    if not video_id:
        return None

    # Step 1: Check in-memory cache
    with _IN_MEMORY_CACHE_LOCK:
        if video_id in _IN_MEMORY_CONTACT_CACHE:
            cached_obj = _IN_MEMORY_CONTACT_CACHE[video_id]
            res = Stage0IngestionResult.from_dict(cached_obj.to_dict())
            res.cached = True
            return res

    # Step 2: Check persistent disk cache
    cache_p = _get_cache_path(video_id, cache_dir)
    if cache_p.exists() and cache_p.stat().st_size > 10:
        try:
            data = json.loads(cache_p.read_text(encoding="utf-8"))
            res = Stage0IngestionResult.from_dict(data)
            res.cached = True
            with _IN_MEMORY_CACHE_LOCK:
                _IN_MEMORY_CONTACT_CACHE[video_id] = res
            return res
        except Exception as exc:
            logger.debug(f"[STAGE0][CACHE] Cache read note for {video_id}: {exc}")
    return None


def save_cached_contact(result: Stage0IngestionResult, cache_dir: Optional[Path] = None) -> None:
    """Persists Stage 0 discovery result to in-memory cache and disk cache."""
    if not result.video_id:
        return

    # Update in-memory cache
    with _IN_MEMORY_CACHE_LOCK:
        _IN_MEMORY_CONTACT_CACHE[result.video_id] = result

    # Persist to disk
    cache_p = _get_cache_path(result.video_id, cache_dir)
    try:
        cache_p.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning(f"[STAGE0][CACHE] Cache write note for {result.video_id}: {exc}")


def clear_cached_contact(video_id: str, cache_dir: Optional[Path] = None) -> None:
    """Clears cached contact result from both in-memory and disk caches."""
    if not video_id:
        return
    with _IN_MEMORY_CACHE_LOCK:
        _IN_MEMORY_CONTACT_CACHE.pop(video_id, None)
    cache_p = _get_cache_path(video_id, cache_dir)
    if cache_p.exists():
        try:
            cache_p.unlink()
        except Exception:
            pass


def clear_all_cached_contacts(cache_dir: Optional[Path] = None) -> None:
    """Clears all cached contact results from in-memory and disk caches."""
    with _IN_MEMORY_CACHE_LOCK:
        _IN_MEMORY_CONTACT_CACHE.clear()
    target_dir = cache_dir or DEFAULT_CONTACT_CACHE_DIR
    if target_dir.exists():
        for p in target_dir.glob("*.json"):
            try:
                p.unlink()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Core Stage 0 Lead Ingestion Processor
# ---------------------------------------------------------------------------
def process_lead_stage0(
    creator: Union[Creator, Dict[str, Any]],
    cache_dir: Optional[Path] = None,
    force_refresh: bool = False,
    progress_callback: Optional[Any] = None,
) -> Stage0IngestionResult:
    """
    Executes Stage 0 lead ingestion and contact verification gate for a single creator.

    Rules:
    1. If an existing valid non-synthetic email is present, validate and preserve it immediately.
    2. If email is missing or unverified, execute the 11-stage free discovery waterfall.
    3. If email is synthetic/guessed (e.g. `test*@`, `user*@gmail.com`), reject it into CONTACT_REVIEW_REQUIRED.
    4. If no verified email is found, classify into CONTACT_ROUTE_ONLY, CONTACT_REVIEW_REQUIRED, or NO_PUBLIC_CONTACT and prevent production admission.
    5. Cache verified results for fast idempotent re-entry.
    """
    t0 = time.time()

    # Extract core input fields
    if isinstance(creator, Creator):
        vid_url = creator.video_url
        orig_email = creator.email
        name = "Unknown Creator"
    else:
        vid_url = creator.get("source_url") or creator.get("video_url") or ""
        orig_email = creator.get("email") or ""
        name = creator.get("creator_name") or creator.get("uploader") or "Unknown Creator"

    # Extract clean video ID
    vid = ""
    if isinstance(creator, dict) and creator.get("video_id"):
        vid = str(creator["video_id"]).strip()
    elif "watch?v=" in vid_url:
        vid = vid_url.split("watch?v=")[-1].split("&")[0].strip()
    elif "youtu.be/" in vid_url:
        vid = vid_url.split("youtu.be/")[-1].split("?")[0].strip()
    elif vid_url:
        vid = vid_url.strip()

    if not vid_url and vid:
        vid_url = f"https://www.youtube.com/watch?v={vid}"

    result = Stage0IngestionResult(
        video_id=vid,
        video_url=vid_url,
        creator_name=name,
        original_email=orig_email if orig_email else None,
    )

    clean_orig_email = normalize_email(orig_email) if orig_email else ""

    # -----------------------------------------------------------------------
    # Step 1: Existing Email Validation
    # -----------------------------------------------------------------------
    if clean_orig_email:
        is_ign, ign_reason = is_ignored_or_guessed_email(clean_orig_email)
        syntax_valid = is_valid_email_syntax(clean_orig_email)

        if is_ign:
            # Guessed or synthetic placeholder email detected (e.g. test@gmail.com, fake@domain.com)
            logger.warning(f"[STAGE0][GUESSED_EMAIL_REJECTED] {vid}: '{clean_orig_email}' rejected ({ign_reason})")
            result.contact_state = ContactState.CONTACT_REVIEW_REQUIRED
            result.can_proceed_to_production = False
            result.rejection_reason = f"Guessed/synthetic email rejected: {ign_reason}"
            result.error_message = f"Guessed/synthetic email rejected: {ign_reason}"
            result.duration_seconds = round(time.time() - t0, 3)
            return result

        if not syntax_valid:
            logger.warning(f"[STAGE0][INVALID_SYNTAX_REJECTED] {vid}: '{clean_orig_email}' invalid syntax")
            result.contact_state = ContactState.CONTACT_REVIEW_REQUIRED
            result.can_proceed_to_production = False
            result.rejection_reason = "Malformed or invalid email syntax"
            result.error_message = "Malformed or invalid email syntax"
            result.duration_seconds = round(time.time() - t0, 3)
            return result

        _, confidence = assess_business_intent("existing_lead_record", clean_orig_email)
        result.effective_email = clean_orig_email
        result.discovered_email = clean_orig_email
        result.contact_state = ContactState.VERIFIED_EMAIL
        result.can_proceed_to_production = True
        result.contact_route = "EMAIL"
        result.evidence_reason = "Existing Lead Record"
        result.discovery_source = "existing_lead_record"
        result.discovery_platform = "Prior Record"
        result.discovery_path = "Existing Lead Record → Email"
        result.all_discovery_paths = ["Existing Lead Record → Email"]
        result.confidence = max(confidence, 0.90)
        result.discovery_method = "OTHER_PUBLIC_SOURCE"
        result.search_status = "FOUND"
        result.searched_at = result.timestamp
        result.duration_seconds = round(time.time() - t0, 3)

        save_cached_contact(result, cache_dir)
        return result

    # -----------------------------------------------------------------------
    # Step 2: Check Idempotent Cache for Missing Email
    # -----------------------------------------------------------------------
    if not force_refresh:
        cached_res = get_cached_contact(vid, cache_dir)
        if cached_res:
            cached_res.duration_seconds = round(time.time() - t0, 3)
            return cached_res

    # -----------------------------------------------------------------------
    # Step 3: Execute Free Multi-Source Discovery Waterfall
    # -----------------------------------------------------------------------
    creator_dict: Dict[str, Any] = {
        "video_id": vid,
        "video_url": vid_url,
        "source_url": vid_url,
        "creator_name": name,
        "email": "",
    }

    try:
        disc_res: CreatorContactResult = run_discovery_for_creator(creator_dict, progress_callback=progress_callback)
        result.creator_name = disc_res.creator_name or name
        result.channel_url = (
            disc_res.channel_url
            or (creator.get("channel_url") if isinstance(creator, dict) else getattr(creator, "channel_url", None))
        )
        result.platforms_accessible = disc_res.platforms_accessible
        result.alternate_routes = disc_res.alternate_routes or {}
        result.evidence_reason = disc_res.evidence_reason
        result.rejection_reason = disc_res.rejection_reason
        result.discovery_method = disc_res.discovery_method
        result.discovery_source_url = disc_res.discovery_source_url
        result.search_account_id = disc_res.search_account_id
        result.search_account_email = disc_res.search_account_email
        result.search_status = disc_res.search_status
        result.search_error_reason = disc_res.search_error_reason
        result.searched_at = disc_res.searched_at or result.timestamp
        result.reveal_attempted = getattr(disc_res, "reveal_attempted", False)
        result.reveal_succeeded = getattr(disc_res, "reveal_succeeded", False)
        result.outcome_category = getattr(disc_res, "outcome_category", None)
        result.failure_reason = getattr(disc_res, "failure_reason", None)

        if disc_res.primary_email and is_valid_email_syntax(disc_res.primary_email):
            # Double check against synthetic / dummy patterns
            is_ign_disc, ign_reason = is_ignored_or_guessed_email(disc_res.primary_email)
            if not is_ign_disc and (disc_res.verification_status == "VERIFIED" or disc_res.confidence >= 0.75):
                result.effective_email = disc_res.primary_email
                result.discovered_email = disc_res.primary_email
                result.contact_state = ContactState.VERIFIED_EMAIL
                result.can_proceed_to_production = True
                result.contact_route = "EMAIL"
                result.discovery_source = disc_res.primary_source or "automated_discovery"
                result.discovery_platform = disc_res.primary_platform or "YouTube"
                result.discovery_path = disc_res.discovery_path or "YouTube → Email"
                result.all_discovery_paths = (
                    disc_res.candidates[0].all_discovery_paths
                    if disc_res.candidates
                    else ([disc_res.discovery_path] if disc_res.discovery_path else ["YouTube → Email"])
                )
                result.confidence = max(disc_res.confidence, 0.85)
                result.evidence_reason = disc_res.evidence_reason or f"Discovered on {result.discovery_platform}"
                save_cached_contact(result, cache_dir)
            else:
                result.contact_state = ContactState.CONTACT_REVIEW_REQUIRED
                result.can_proceed_to_production = False
                result.discovered_email = disc_res.primary_email
                result.effective_email = None
                result.rejection_reason = disc_res.rejection_reason or f"Synthetic/ignored email rejected: {ign_reason}"

        elif disc_res.contact_route or (disc_res.alternate_routes and len(disc_res.alternate_routes) > 0):
            result.contact_state = ContactState.CONTACT_ROUTE_ONLY
            result.can_proceed_to_production = False
            result.discovered_email = None
            result.effective_email = None
            result.contact_route = disc_res.contact_route or next(iter(disc_res.alternate_routes.keys()), "ALTERNATE_ROUTE")
            result.discovery_source = disc_res.primary_source
            result.discovery_platform = disc_res.primary_platform
            result.discovery_path = disc_res.discovery_path
            result.confidence = disc_res.confidence
            result.evidence_reason = disc_res.evidence_reason or f"Alternate route available: {result.contact_route}"

        elif disc_res.verification_status in ("DISCOVERY_ERROR", "FAILED_DISCOVERY"):
            result.contact_state = ContactState.DISCOVERY_ERROR
            result.can_proceed_to_production = False
            result.discovered_email = None
            result.effective_email = None
            result.confidence = 0.0
            result.evidence_reason = disc_res.error_reason or disc_res.evidence_reason or "DISCOVERY_ERROR"
            result.rejection_reason = disc_res.rejection_reason or f"Discovery technical error: {disc_res.error_reason}"
            result.error_message = disc_res.error_reason or disc_res.rejection_reason

        elif disc_res.verification_status == "INVALID":
            result.contact_state = ContactState.CONTACT_REVIEW_REQUIRED
            result.can_proceed_to_production = False
            result.discovered_email = disc_res.primary_email
            result.effective_email = None
            result.rejection_reason = disc_res.rejection_reason or "Invalid email candidate"

        else:
            # Zero contact channels found
            result.contact_state = ContactState.NO_PUBLIC_CONTACT
            result.can_proceed_to_production = False
            result.effective_email = None
            result.discovered_email = None
            result.confidence = 0.0
            result.rejection_reason = disc_res.rejection_reason or "No public contact channel disclosed"

    except Exception as exc:
        logger.error(f"[STAGE0][DISCOVERY_ERROR] {vid}: {exc}")
        result.contact_state = ContactState.DISCOVERY_ERROR
        result.can_proceed_to_production = False
        result.error_message = str(exc)
        result.rejection_reason = f"Automated discovery technical error: {exc}"
        exc_str = str(exc).lower()
        if "timeout" in exc_str or "timed out" in exc_str:
            result.discovery_method = "SEARCH_TIMEOUT"
            result.search_status = "TIMEOUT"
        else:
            result.discovery_method = "SEARCH_FAILED"
            result.search_status = "FAILED"
        result.search_error_reason = str(exc)
        result.searched_at = result.timestamp

    result.duration_seconds = round(time.time() - t0, 3)

    # Persist cache
    save_cached_contact(result, cache_dir)
    return result


def batch_process_leads_stage0(
    creators: List[Union[Creator, Dict[str, Any]]],
    cache_dir: Optional[Path] = None,
    force_refresh: bool = False,
    max_workers: Optional[int] = None,
) -> List[Stage0IngestionResult]:
    """Batch executes Stage 0 lead ingestion and contact verification across multiple creators."""
    if not creators:
        return []

    workers = max(1, max_workers) if max_workers is not None else min(len(creators), 12)
    if len(creators) == 1 or workers == 1:
        return [process_lead_stage0(c, cache_dir=cache_dir, force_refresh=force_refresh) for c in creators]

    results: List[Stage0IngestionResult] = [None] * len(creators)  # type: ignore[list-item]
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(creators), workers)) as executor:
        future_to_idx = {
            executor.submit(process_lead_stage0, c, cache_dir=cache_dir, force_refresh=force_refresh): idx
            for idx, c in enumerate(creators)
        }
        for future in concurrent.futures.as_completed(future_to_idx):
            idx = future_to_idx[future]
            try:
                results[idx] = future.result()
            except Exception as exc:
                c = creators[idx]
                vid = str(c.get("video_id", "") if isinstance(c, dict) else getattr(c, "video_id", ""))
                name = str(c.get("creator_name", "") if isinstance(c, dict) else getattr(c, "uploader", "Unknown Creator"))
                logger.error(f"[STAGE0][BATCH_ERROR] {name} ({vid}): {exc}")
                results[idx] = Stage0IngestionResult(
                    video_id=vid,
                    video_url=str(c.get("video_url", "") if isinstance(c, dict) else getattr(c, "video_url", "")),
                    creator_name=name,
                    contact_state=ContactState.CONTACT_REVIEW_REQUIRED,
                    can_proceed_to_production=False,
                    error_message=str(exc),
                )
    return results


def is_lead_admissible_to_production(result: Stage0IngestionResult) -> bool:
    """Production Admissibility Predicate: Only VERIFIED_EMAIL contacts with valid emails may proceed."""
    return (
        result.can_proceed_to_production
        and result.contact_state in (ContactState.VERIFIED_EMAIL, ContactState.VERIFIED)
        and bool(result.effective_email)
        and is_valid_email_syntax(result.effective_email)
    )


# Backward compatibility alias
LeadContactRecord = Stage0IngestionResult

