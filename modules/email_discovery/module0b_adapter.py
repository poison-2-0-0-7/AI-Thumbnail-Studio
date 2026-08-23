"""
module0b_adapter.py
===================
Controlled Module 0B integration adapter and Shadow Mode discovery runner.
Connects Module 0B candidate handoffs to the isolated EmailDiscoveryOrchestrator
in a safe, reversible, fail-safe manner without mutating production state.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple
from loguru import logger

from modules.email_discovery.models import (
    CandidateEmail,
    DiscoveryContext,
    EmailDiscoveryResult,
)
from modules.email_discovery.orchestrator import EmailDiscoveryOrchestrator
from modules.email_discovery.states import EmailDiscoveryStatus, SourceType
from modules.models import CandidateVideo, CreatorContact


def _redact_email(email: Optional[str]) -> str:
    """Helper to safely redact emails in diagnostic logs."""
    if not email or "@" not in email:
        return "None"
    prefix, domain = email.split("@", 1)
    redacted_prefix = prefix[0] + "***" if prefix else "***"
    return f"{redacted_prefix}@{domain}"


class Module0BAdapter:
    """
    Adapter connecting Module 0B CandidateVideo inputs to EmailDiscoveryOrchestrator.
    Converts inputs to DiscoveryContext and maps outcomes to CreatorContact.
    """

    def __init__(self, orchestrator: Optional[EmailDiscoveryOrchestrator] = None) -> None:
        self.orchestrator = orchestrator or EmailDiscoveryOrchestrator()

    def candidate_to_context(self, candidate: Any) -> DiscoveryContext:
        """Converts a CandidateVideo or candidate dictionary to DiscoveryContext."""
        if hasattr(candidate, "video_id"):
            video_id = getattr(candidate, "video_id", "")
            video_url = getattr(candidate, "video_url", f"https://www.youtube.com/watch?v={video_id}")
            title = getattr(candidate, "title", "Video")
            channel_id = getattr(candidate, "channel_id", "")
            channel_name = getattr(candidate, "channel_name", getattr(candidate, "uploader", ""))
            channel_url = getattr(candidate, "channel_url", f"https://www.youtube.com/channel/{channel_id}")
            video_description = getattr(candidate, "video_description", None) or getattr(candidate, "description", None)
            channel_description = getattr(candidate, "channel_description", None)
            outbound_links = getattr(candidate, "outbound_links", [])

            # Fallback to channel_metadata container if present
            cm = getattr(candidate, "channel_metadata", None)
            if cm:
                if not channel_description:
                    channel_description = getattr(cm, "description", None) or getattr(cm, "channel_description", None)
                if not outbound_links:
                    outbound_links = getattr(cm, "outbound_links", [])

            playwright_resolver = getattr(candidate, "playwright_resolver", None)
            http_session = getattr(candidate, "http_session", None)
        elif isinstance(candidate, dict):
            video_id = candidate.get("video_id", "")
            video_url = candidate.get("video_url", f"https://www.youtube.com/watch?v={video_id}")
            title = candidate.get("title", "Video")
            channel_id = candidate.get("channel_id", "")
            channel_name = candidate.get("channel_name", candidate.get("uploader", ""))
            channel_url = candidate.get("channel_url", f"https://www.youtube.com/channel/{channel_id}")
            video_description = candidate.get("video_description") or candidate.get("description")
            channel_description = candidate.get("channel_description")
            outbound_links = candidate.get("outbound_links", [])
            playwright_resolver = candidate.get("playwright_resolver")
            http_session = candidate.get("http_session")
        else:
            raise ValueError(f"Unsupported candidate payload type: {type(candidate)}")

        return DiscoveryContext(
            video_id=video_id,
            video_url=video_url,
            title=title,
            channel_id=channel_id,
            channel_name=channel_name,
            channel_url=channel_url,
            video_description=video_description,
            channel_description=channel_description,
            outbound_links=outbound_links or [],
            playwright_resolver=playwright_resolver,
            http_session=http_session,
        )

    def result_to_creator_contact(self, result: EmailDiscoveryResult) -> CreatorContact:
        """Maps EmailDiscoveryResult to Module 0B CreatorContact model."""
        if result.final_status == EmailDiscoveryStatus.EMAIL_FOUND and result.selected_email:
            cand = result.selected_email
            source_map = {
                SourceType.YOUTUBE_ABOUT_DOM: "channel_about",
                SourceType.YOUTUBE_ABOUT_PLAYWRIGHT: "youtube_business_email",
                SourceType.VIDEO_DESCRIPTION: "video_description",
                SourceType.YOUTUBE_LINKS: "social_link",
                SourceType.SOCIAL_PROFILES: "social_link",
                SourceType.LINK_IN_BIO: "social_link",
                SourceType.CREATOR_WEBSITE: "creator_website",
                SourceType.PUBLIC_CONTACT_PAGES: "creator_contact_page",
                SourceType.PUBLIC_PROFILES: "creator_website",
                SourceType.AGENCY_PAGES: "creator_website",
            }
            mapped_source = source_map.get(cand.source_type, "none")

            return CreatorContact(
                email=cand.email,
                source=mapped_source,  # type: ignore
                confidence_score=cand.confidence,
                raw_snippet=cand.raw_snippet,
                discovery_status="FOUND",
                failure_reason=None,
                verification_occurred=False,
            )

        elif result.final_status == EmailDiscoveryStatus.VERIFICATION_REQUIRED:
            return CreatorContact(
                email=None,
                source="youtube_channel_about_inaccessible",
                confidence_score=0.0,
                raw_snippet=None,
                discovery_status="VERIFICATION_REQUIRED",
                failure_reason="YouTube View email address gate presented",
                verification_occurred=True,
            )

        elif result.final_status in (EmailDiscoveryStatus.PAGE_LOAD_ERROR, EmailDiscoveryStatus.EXTRACTION_ERROR):
            return CreatorContact(
                email=None,
                source="none",
                confidence_score=0.0,
                raw_snippet=None,
                discovery_status="BROWSER_ERROR" if result.final_status == EmailDiscoveryStatus.PAGE_LOAD_ERROR else "EXTRACTION_ERROR",
                failure_reason=f"Technical discovery failure: {result.final_status.value}",
                verification_occurred=False,
            )

        else:
            return CreatorContact(
                email=None,
                source="none",
                confidence_score=0.0,
                raw_snippet=None,
                discovery_status="NOT_FOUND",
                failure_reason="No publicly accessible creator email found across sources",
                verification_occurred=False,
            )

    def discover_email(self, candidate: Any) -> Tuple[EmailDiscoveryResult, CreatorContact]:
        """
        Safely executes discovery for a Module 0B candidate.
        Returns both full EmailDiscoveryResult and Module 0B CreatorContact model.
        """
        ctx = self.candidate_to_context(candidate)
        result = self.orchestrator.discover_email(ctx)
        contact = self.result_to_creator_contact(result)
        return result, contact


class ShadowEmailDiscoveryRunner:
    """
    Shadow Mode execution runner.
    Executes old finder and new discovery engine side-by-side, compares outcomes,
    logs diagnostics, and returns old finder result cleanly (fail-safe).
    """

    def __init__(self, adapter: Optional[Module0BAdapter] = None) -> None:
        self.adapter = adapter or Module0BAdapter()

    def classify_comparison(
        self,
        old_contact: CreatorContact,
        new_result: EmailDiscoveryResult,
        new_contact: CreatorContact,
    ) -> str:
        """Classifies comparison into explicit comparison categories."""
        old_email = old_contact.email.lower() if old_contact.email else None
        new_email = new_contact.email.lower() if new_contact.email else None

        old_status = old_contact.discovery_status
        new_status = new_result.final_status.value

        # 1. Email Conflict
        if old_email and new_email and old_email != new_email:
            return "EMAIL_CONFLICT"

        # 2. Both found same email
        if old_email and new_email and old_email == new_email:
            return "MATCH_FOUND"

        # 3. New engine found email, old missed
        if new_email and not old_email:
            return "NEW_ENGINE_FOUND_OLD_MISSED"

        # 4. Old finder found email, new engine missed
        if old_email and not new_email:
            return "OLD_FOUND_NEW_MISSED"

        # 5. Both verification required
        if old_status == "VERIFICATION_REQUIRED" and new_status == "VERIFICATION_REQUIRED":
            return "MATCH_VERIFICATION_REQUIRED"

        # 6. Technical error mismatch
        if old_status in ("BROWSER_ERROR", "EXTRACTION_ERROR", "NAVIGATION_ERROR") or new_status in ("PAGE_LOAD_ERROR", "EXTRACTION_ERROR"):
            if old_status != new_status:
                return "TECHNICAL_ERROR_DISAGREEMENT"

        # 7. Both found no email
        if not old_email and not new_email and old_status == "NOT_FOUND" and new_status == "NO_PUBLIC_EMAIL":
            return "MATCH_NO_EMAIL"

        # 8. Status Disagreement
        return "STATUS_DISAGREEMENT"

    def run_shadow_discovery(
        self,
        candidate: Any,
        old_contact_fn: Any,
    ) -> CreatorContact:
        """
        Executes old finder and new engine in Shadow Mode.
        FAIL-SAFE: Always returns the old_contact result to production.
        """
        # Execute old finder (production path)
        old_contact: CreatorContact = old_contact_fn(candidate)

        # Execute new engine safely under try...except
        try:
            new_result, new_contact = self.adapter.discover_email(candidate)

            category = self.classify_comparison(old_contact, new_result, new_contact)

            video_id = getattr(candidate, "video_id", "unknown")
            creator_name = getattr(candidate, "channel_name", "unknown")

            logger.info(
                f"[EMAIL_DISCOVERY][SHADOW] video_id={video_id} creator='{creator_name}' "
                f"old_status={old_contact.discovery_status} old_email={_redact_email(old_contact.email)} "
                f"new_status={new_result.final_status.value} new_email={_redact_email(new_contact.email)} "
                f"winning_source={new_result.winning_source.value if new_result.winning_source else 'None'} "
                f"attempts={len(new_result.attempts)} comparison={category}"
            )

            if category == "EMAIL_CONFLICT":
                logger.warning(
                    f"[EMAIL_DISCOVERY][SHADOW][EMAIL_CONFLICT] Manual review required for {video_id}! "
                    f"Old: {_redact_email(old_contact.email)} vs New: {_redact_email(new_contact.email)}"
                )

        except Exception as exc:
            logger.error(f"[EMAIL_DISCOVERY][SHADOW][FAILSAFE_TRIGGERED] New engine error: {exc}")

        # FAIL-SAFE GUARANTEE: Production path receives old_contact unchanged
        return old_contact


class ProductionEmailDiscoveryBridge:
    """
    Controlled Production Email Discovery Cutover Bridge for Module 0B.
    Invokes EmailDiscoveryOrchestrator via Module0BAdapter first.
    If the new engine returns EMAIL_FOUND, NO_PUBLIC_EMAIL, or VERIFICATION_REQUIRED:
        -> Returns the mapped CreatorContact result directly.
        -> NEVER invokes the old finder.
    If the new engine encounters a technical failure (PAGE_LOAD_ERROR, EXTRACTION_ERROR, PLATFORM_BLOCKED)
    or raises an exception:
        -> Logs structured production audit message: [EMAIL_DISCOVERY][PRODUCTION] fallback_used=True
        -> Invokes old PublicEmailFinder as a safe compatibility fallback.
    """

    def __init__(
        self,
        adapter: Optional[Module0BAdapter] = None,
        old_finder: Optional[Any] = None,
    ) -> None:
        self.adapter = adapter or Module0BAdapter()
        self.old_finder = old_finder

    def find_public_email(self, candidate: Any) -> CreatorContact:
        """
        Production entry point invoked by Module0BIntakeBridge.
        """
        video_id = getattr(candidate, "video_id", "unknown")
        creator_name = getattr(candidate, "channel_name", "unknown")

        fallback_used = False
        new_result: Optional[EmailDiscoveryResult] = None
        new_contact: Optional[CreatorContact] = None

        try:
            new_result, new_contact = self.adapter.discover_email(candidate)

            # EMAIL_FOUND, NO_PUBLIC_EMAIL, VERIFICATION_REQUIRED NEVER invoke old finder
            if new_result.final_status in (
                EmailDiscoveryStatus.EMAIL_FOUND,
                EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                EmailDiscoveryStatus.VERIFICATION_REQUIRED,
            ):
                logger.info(
                    f"[EMAIL_DISCOVERY][PRODUCTION] video_id={video_id} creator='{creator_name}' "
                    f"status={new_result.final_status.value} winning_source={new_result.winning_source.value if new_result.winning_source else 'None'} "
                    f"attempt_count={len(new_result.attempts)} fallback_used=False duration_ms={new_result.total_duration_ms:.1f}"
                )
                return new_contact

            # Technical failure encountered (PAGE_LOAD_ERROR, EXTRACTION_ERROR, PLATFORM_BLOCKED)
            fallback_used = True
            logger.warning(
                f"[EMAIL_DISCOVERY][PRODUCTION] Technical discovery failure ({new_result.final_status.value}) for {creator_name} ({video_id}). "
                f"Invoking compatibility fallback..."
            )

        except Exception as exc:
            fallback_used = True
            logger.error(
                f"[EMAIL_DISCOVERY][PRODUCTION][EXCEPTION] Exception in new discovery engine for {creator_name} ({video_id}): {exc}. "
                f"Invoking compatibility fallback..."
            )

        # Execute Old Finder Fallback cleanly
        try:
            if self.old_finder is None:
                from modules.module_0.email_find.public_email_finder import PublicEmailFinder
                self.old_finder = PublicEmailFinder()

            fallback_contact = self.old_finder.find_public_email(candidate)

            logger.info(
                f"[EMAIL_DISCOVERY][PRODUCTION] video_id={video_id} creator='{creator_name}' "
                f"status={getattr(fallback_contact, 'discovery_status', 'FALLBACK')} winning_source=OLD_FALLBACK "
                f"attempt_count=0 fallback_used=True duration_ms=0.0"
            )
            return fallback_contact

        except Exception as fallback_exc:
            logger.error(
                f"[EMAIL_DISCOVERY][PRODUCTION][FALLBACK_FAILED] Fallback exception for {creator_name} ({video_id}): {fallback_exc}"
            )
            return CreatorContact(
                email=None,
                source="none",
                confidence_score=0.0,
                discovery_status="BROWSER_ERROR",
                failure_reason=f"Technical discovery failure and fallback exception: {fallback_exc}",
                verification_occurred=False,
            )
