"""
orchestrator.py
===============
Sequential priority-based email discovery orchestrator with early stopping,
evidence preservation, and explicit status classification.
"""

from __future__ import annotations

import time
from typing import List, Optional
from loguru import logger

from modules.email_discovery.models import (
    CandidateEmail,
    DiscoveryContext,
    EmailDiscoveryResult,
    SourceAttempt,
)
from modules.email_discovery.sources import (
    AgencyPagesSource,
    BaseSourceAdapter,
    CreatorWebsiteSource,
    LinkInBioSource,
    PublicContactPagesSource,
    PublicProfilesSource,
    SocialProfilesSource,
    VideoDescriptionSource,
    YouTubeAboutDOMSource,
    YouTubeAboutPlaywrightSource,
    YouTubeLinksSource,
)
from modules.email_discovery.states import EmailDiscoveryStatus, SourceType


class EmailDiscoveryOrchestrator:
    """
    Executes modular source adapters in strict priority order with early stopping
    and complete evidence/attempt tracking.
    """

    def __init__(self, sources: Optional[List[BaseSourceAdapter]] = None) -> None:
        if sources is not None:
            self.sources = sources
        else:
            # Default strict priority order (1 to 10)
            self.sources = [
                YouTubeAboutDOMSource(),
                YouTubeAboutPlaywrightSource(),
                VideoDescriptionSource(),
                YouTubeLinksSource(),
                SocialProfilesSource(),
                LinkInBioSource(),
                CreatorWebsiteSource(),
                PublicContactPagesSource(),
                PublicProfilesSource(),
                AgencyPagesSource(),
            ]

    def discover_email(self, context: DiscoveryContext) -> EmailDiscoveryResult:
        """
        Executes discovery workflow for a creator context.

        Returns:
            EmailDiscoveryResult containing final status, selected email, winning source,
            and complete attempt history.
        """
        start_time = time.perf_counter()
        attempts: List[SourceAttempt] = []
        all_candidates: List[CandidateEmail] = []
        winning_candidate: Optional[CandidateEmail] = None
        winning_source: Optional[SourceType] = None
        final_status: EmailDiscoveryStatus = EmailDiscoveryStatus.NO_PUBLIC_EMAIL

        verification_required_encountered = False
        technical_errors_encountered: List[EmailDiscoveryStatus] = []

        logger.info(
            f"[EMAIL_DISCOVERY_ORCHESTRATOR] Starting discovery for channel='{context.channel_name}' ({context.channel_id})"
        )

        for source_adapter in self.sources:
            attempt = source_adapter.discover(context)
            attempts.append(attempt)

            # Record candidates if any found
            if attempt.candidates:
                all_candidates.extend(attempt.candidates)

            # Track verification requirement
            if attempt.status == EmailDiscoveryStatus.VERIFICATION_REQUIRED:
                verification_required_encountered = True

            # Track technical error states
            if attempt.status in (
                EmailDiscoveryStatus.PAGE_LOAD_ERROR,
                EmailDiscoveryStatus.EXTRACTION_ERROR,
                EmailDiscoveryStatus.PLATFORM_BLOCKED,
            ):
                technical_errors_encountered.append(attempt.status)

            # Check if source succeeded
            if attempt.status == EmailDiscoveryStatus.EMAIL_FOUND and attempt.candidates:
                # Find candidate with highest confidence
                best_cand = max(attempt.candidates, key=lambda c: c.confidence)
                if best_cand.confidence >= 0.75:
                    winning_candidate = best_cand
                    winning_source = attempt.source
                    final_status = EmailDiscoveryStatus.EMAIL_FOUND

                    logger.info(
                        f"[EMAIL_DISCOVERY_ORCHESTRATOR] Early stop: Email found by {attempt.source.value} "
                        f"({best_cand.email}, confidence={best_cand.confidence})"
                    )
                    # EARLY STOP: Stop processing lower priority sources
                    break

        total_duration_ms = (time.perf_counter() - start_time) * 1000.0

        # Classify final status if no winning email was found
        if final_status != EmailDiscoveryStatus.EMAIL_FOUND:
            if verification_required_encountered:
                final_status = EmailDiscoveryStatus.VERIFICATION_REQUIRED
            elif technical_errors_encountered:
                # Preserve significant technical error (e.g. PAGE_LOAD_ERROR, EXTRACTION_ERROR)
                final_status = technical_errors_encountered[0]
            else:
                final_status = EmailDiscoveryStatus.NO_PUBLIC_EMAIL

        return EmailDiscoveryResult(
            final_status=final_status,
            selected_email=winning_candidate,
            confidence=winning_candidate.confidence if winning_candidate else 0.0,
            winning_source=winning_source,
            candidates=all_candidates,
            attempts=attempts,
            total_duration_ms=total_duration_ms,
            channel_id=context.channel_id,
            channel_name=context.channel_name,
        )
