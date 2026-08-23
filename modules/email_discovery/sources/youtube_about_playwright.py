"""
youtube_about_playwright.py
===========================
Source 2: YouTube About page Playwright business-email button resolver.
"""

from __future__ import annotations

from modules.email_discovery.models import CandidateEmail, DiscoveryContext, SourceAttempt
from modules.email_discovery.sources.base_source import BaseSourceAdapter
from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType
from modules.email_discovery.validators import (
    associate_creator_match_reason,
    validate_and_filter_emails,
)


class YouTubeAboutPlaywrightSource(BaseSourceAdapter):
    """Uses Playwright browser pool to click 'View email address' control on YouTube Channel About page."""

    source_type = SourceType.YOUTUBE_ABOUT_PLAYWRIGHT

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        resolver = context.playwright_resolver
        target_url = context.channel_url

        if resolver is None:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.PAGE_LOAD_ERROR,
                candidates=[],
                source_url=target_url,
                evidence="Playwright resolver instance not provided in context",
                error_type="ResolverUnavailable",
                error_message="No Playwright resolver instance passed",
            )

        try:

            from modules.models import CandidateVideo
            cand_video = CandidateVideo(
                video_id=context.video_id,
                video_url=context.video_url,
                title=context.title,
                channel_id=context.channel_id,
                channel_name=context.channel_name,
                channel_url=context.channel_url,
                published_at="2026-01-01T00:00:00Z",
                thumbnail_url=f"https://img.youtube.com/vi/{context.video_id}/maxresdefault.jpg",
            )

            res = resolver.resolve_business_email(cand_video, channel_url=target_url)
            from modules.module_0.email_find.youtube_business_email import YouTubeBusinessEmailStatus

            if res and res.has_email and res.contact and res.contact.email:
                raw_email = res.contact.email
                valid_emails = validate_and_filter_emails([raw_email])
                if valid_emails:
                    email_str = valid_emails[0]
                    match_reason = associate_creator_match_reason(email_str, context.channel_name)
                    candidate = CandidateEmail(
                        email=email_str,
                        normalized_email=email_str.lower(),
                        source_type=self.source_type,
                        source_url=target_url,
                        evidence_type=EvidenceType.PLAYWRIGHT_REVEALED_CONTROL,
                        confidence=0.95,
                        creator_match_reason=match_reason,
                        raw_snippet=res.contact.raw_snippet or f"Playwright revealed email: {email_str}",
                    )
                    return SourceAttempt(
                        source=self.source_type,
                        status=EmailDiscoveryStatus.EMAIL_FOUND,
                        candidates=[candidate],
                        source_url=target_url,
                        evidence="Successfully clicked View email address and extracted email",
                    )

            if res:
                st = str(getattr(res.status, "value", res.status))
                if st in ("VERIFICATION_REQUIRED", "VERIFICATION_TIMEOUT"):
                    return SourceAttempt(
                        source=self.source_type,
                        status=EmailDiscoveryStatus.VERIFICATION_REQUIRED,
                        candidates=[],
                        source_url=target_url,
                        evidence=res.reason or "reCAPTCHA / verification challenge presented",
                    )
                elif st == "NO_BUSINESS_EMAIL":
                    return SourceAttempt(
                        source=self.source_type,
                        status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                        candidates=[],
                        source_url=target_url,
                        evidence=res.reason or "No business email control on About page",
                    )
                elif st in ("PAGE_LOAD_ERROR", "NAVIGATION_ERROR", "BROWSER_LAUNCH_ERROR"):
                    return SourceAttempt(
                        source=self.source_type,
                        status=EmailDiscoveryStatus.PAGE_LOAD_ERROR,
                        candidates=[],
                        source_url=target_url,
                        evidence=res.reason or "Playwright page navigation error",
                        error_type=st,
                        error_message=res.reason,
                    )

        except Exception as exc:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EXTRACTION_ERROR,
                candidates=[],
                source_url=target_url,
                evidence=f"Playwright execution exception: {exc}",
                error_type=type(exc).__name__,
                error_message=str(exc),
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=target_url,
            evidence="Playwright resolution completed without email",
        )
