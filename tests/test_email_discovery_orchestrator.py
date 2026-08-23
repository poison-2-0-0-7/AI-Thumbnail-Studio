"""
test_email_discovery_orchestrator.py
=====================================
Pytest test suite for EmailDiscoveryOrchestrator:
- Strict priority ordering
- Early stopping
- Attempt history preservation
- Failure & verification classification
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from modules.email_discovery import (
    CandidateEmail,
    DiscoveryContext,
    EmailDiscoveryOrchestrator,
    EmailDiscoveryStatus,
    EvidenceType,
    SourceAttempt,
    SourceType,
)
from modules.email_discovery.sources import (
    BaseSourceAdapter,
    CreatorWebsiteSource,
    VideoDescriptionSource,
    YouTubeAboutDOMSource,
    YouTubeAboutPlaywrightSource,
)


@pytest.fixture
def base_context() -> DiscoveryContext:
    return DiscoveryContext(
        video_id="dQw4w9WgXcQ",
        video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Awesome Tech Review 2026",
        channel_id="UC_techcreator123",
        channel_name="Tech Creator Pro",
        channel_url="https://www.youtube.com/@techcreatorpro",
        video_description="Check out my tech review! Contact: video_desc@techcreatorpro.com",
        channel_description="Official channel. Business inquiries: dom_about@techcreatorpro.com",
        outbound_links=["https://techcreatorpro.io", "https://instagram.com/techcreatorpro"],
    )


class TestEmailDiscoveryOrchestrator:
    """Test suite validating orchestrator contract rules."""

    # 1. Early stopping & source priority
    def test_01_source_1_youtube_dom_early_stopping(self, base_context: DiscoveryContext) -> None:
        """Verify Source 1 (YouTube DOM) finding an email stops execution of sources 2-10."""
        orchestrator = EmailDiscoveryOrchestrator()

        res = orchestrator.discover_email(base_context)

        assert res.final_status == EmailDiscoveryStatus.EMAIL_FOUND
        assert res.winning_source == SourceType.YOUTUBE_ABOUT_DOM
        assert res.selected_email is not None
        assert res.selected_email.email == "dom_about@techcreatorpro.com"
        # Only Source 1 was executed!
        assert len(res.attempts) == 1
        assert res.attempts[0].source == SourceType.YOUTUBE_ABOUT_DOM

    # 2. Early stopping at Video Description
    def test_02_video_description_early_stopping(self, base_context: DiscoveryContext) -> None:
        """Verify fallback to video description when DOM has no email, then early stopping."""
        ctx_no_dom = base_context.model_copy(update={"channel_description": "Welcome to my channel!"})
        orchestrator = EmailDiscoveryOrchestrator()

        with patch.object(
            YouTubeAboutPlaywrightSource,
            "_execute_discovery",
            return_value=SourceAttempt(
                source=SourceType.YOUTUBE_ABOUT_PLAYWRIGHT,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            ),
        ):
            res = orchestrator.discover_email(ctx_no_dom)

        assert res.final_status == EmailDiscoveryStatus.EMAIL_FOUND
        assert res.winning_source == SourceType.VIDEO_DESCRIPTION
        assert res.selected_email is not None
        assert res.selected_email.email == "video_desc@techcreatorpro.com"
        # Executed Source 1, 2, 3 and stopped at 3!
        assert len(res.attempts) == 3
        assert [a.source for a in res.attempts] == [
            SourceType.YOUTUBE_ABOUT_DOM,
            SourceType.YOUTUBE_ABOUT_PLAYWRIGHT,
            SourceType.VIDEO_DESCRIPTION,
        ]

    # 3. Verification required handling
    def test_03_verification_required_preserves_attempt_and_continues(self, base_context: DiscoveryContext) -> None:
        """Verify VERIFICATION_REQUIRED preserves attempt history and allows subsequent sources."""
        ctx_no_dom = base_context.model_copy(update={"channel_description": "No email here!"})
        orchestrator = EmailDiscoveryOrchestrator()

        with patch.object(
            YouTubeAboutPlaywrightSource,
            "_execute_discovery",
            return_value=SourceAttempt(
                source=SourceType.YOUTUBE_ABOUT_PLAYWRIGHT,
                status=EmailDiscoveryStatus.VERIFICATION_REQUIRED,
                evidence="reCAPTCHA challenge presented",
            ),
        ):
            res = orchestrator.discover_email(ctx_no_dom)

        assert res.final_status == EmailDiscoveryStatus.EMAIL_FOUND
        assert res.winning_source == SourceType.VIDEO_DESCRIPTION
        assert any(a.status == EmailDiscoveryStatus.VERIFICATION_REQUIRED for a in res.attempts)
        assert len(res.attempts) == 3

    # 4. No public email anywhere
    def test_04_no_public_email_anywhere(self, base_context: DiscoveryContext) -> None:
        """Verify NO_PUBLIC_EMAIL returned when all sources are exhausted with no email."""
        ctx_clean = base_context.model_copy(
            update={
                "channel_description": "Clean channel",
                "video_description": "Clean description",
                "outbound_links": [],
            }
        )
        orchestrator = EmailDiscoveryOrchestrator()

        with patch.object(
            YouTubeAboutPlaywrightSource,
            "_execute_discovery",
            return_value=SourceAttempt(
                source=SourceType.YOUTUBE_ABOUT_PLAYWRIGHT,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            ),
        ):
            res = orchestrator.discover_email(ctx_clean)

        assert res.final_status == EmailDiscoveryStatus.NO_PUBLIC_EMAIL
        assert res.selected_email is None
        assert len(res.attempts) == 10
        assert all(a.status == EmailDiscoveryStatus.NO_PUBLIC_EMAIL for a in res.attempts)

    # 5. Technical error preservation
    def test_05_technical_error_not_silently_converted_to_no_email(self, base_context: DiscoveryContext) -> None:
        """Verify technical page load error is preserved if no emails are found."""
        ctx_clean = base_context.model_copy(
            update={
                "channel_description": None,
                "video_description": None,
                "outbound_links": [],
            }
        )

        class FailingSource(BaseSourceAdapter):
            source_type = SourceType.YOUTUBE_ABOUT_DOM

            def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
                return SourceAttempt(
                    source=self.source_type,
                    status=EmailDiscoveryStatus.PAGE_LOAD_ERROR,
                    error_type="HTTPError",
                    error_message="500 Server Error",
                )

        orchestrator = EmailDiscoveryOrchestrator(sources=[FailingSource()])
        res = orchestrator.discover_email(ctx_clean)

        assert res.final_status == EmailDiscoveryStatus.PAGE_LOAD_ERROR
        assert res.selected_email is None
        assert res.attempts[0].status == EmailDiscoveryStatus.PAGE_LOAD_ERROR
