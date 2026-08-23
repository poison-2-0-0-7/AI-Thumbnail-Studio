"""
test_public_email_finder.py
===========================
Pytest unit test suite for Module 0 PublicEmailFinder with Multi-Source Priority Discovery:
1. YouTube Channel About Business Email Interface (Browser Pool)
2. YouTube Channel About Description & Bio Links
3. YouTube Video Description
4. Creator's Public Website Contact Pages
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.models import CandidateVideo, CreatorContact
from modules.module_0.email_find import (
    PublicEmailFinder,
    YouTubeBusinessEmailResult,
    YouTubeBusinessEmailStatus,
    is_valid_creator_email,
    rank_email_candidates,
)


@pytest.fixture
def base_candidate() -> CandidateVideo:
    return CandidateVideo(
        video_id="dQw4w9WgXcQ",
        video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Epic Tech Review 2026",
        channel_id="UC_techcreator123",
        channel_name="Tech Creator Pro",
        channel_url="https://www.youtube.com/@techcreatorpro",
        published_at="2026-08-01T12:00:00Z",
        thumbnail_url="https://img.youtube.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
        view_count=50000,
        subscriber_count=80000,
        description="Check out my latest tech review! Business: desc_contact@techcreator.com",
    )


class TestPublicEmailFinderMultiSource:
    """Test suite for PublicEmailFinder validating strict priority ordering and validation."""

    # 1. Priority 1: YouTube About business button
    def test_01_priority_1_youtube_about_button(self, base_candidate: CandidateVideo) -> None:
        """1. Verify Priority 1: YouTube Channel About business email interface is selected first."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
            contact=CreatorContact(
                email="btn_contact@techcreatorpro.com",
                source="youtube_business_email",
                confidence_score=0.95,
                raw_snippet="YouTube About business email: btn_contact@techcreatorpro.com",
            ),
        )

        finder = PublicEmailFinder(resolver=mock_resolver)
        contact = finder.find_public_email(base_candidate)

        assert contact.email == "btn_contact@techcreatorpro.com"
        assert contact.source == "youtube_business_email"
        assert contact.confidence_score == 0.95

    # 2. Priority 2: YouTube Channel About description text
    def test_02_priority_2_youtube_channel_about_bio(self, base_candidate: CandidateVideo) -> None:
        """2. Verify Priority 2: Channel About text is used when button is unavailable."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
        )

        finder = PublicEmailFinder(resolver=mock_resolver)
        contact = finder.find_public_email(
            base_candidate,
            channel_description="Inquiries: about_bio@techcreatorpro.com for sponsorships.",
        )

        assert contact.email == "about_bio@techcreatorpro.com"
        assert contact.source == "youtube_channel_about"
        assert contact.confidence_score == 0.90

    # 3. Priority 3: Video description
    def test_03_priority_3_video_description(self, base_candidate: CandidateVideo) -> None:
        """3. Verify Priority 3: Video description is used when Channel About has no email."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
        )

        finder = PublicEmailFinder(resolver=mock_resolver)
        with patch.object(finder, "_check_channel_about_text_and_links", return_value=(None, [])):
            contact = finder.find_public_email(base_candidate)

        assert contact.email == "desc_contact@techcreator.com"
        assert contact.source == "youtube_video_description"
        assert contact.confidence_score == 0.85

    # 4. Priority 4: Creator website
    def test_04_priority_4_creator_website(self, base_candidate: CandidateVideo) -> None:
        """4. Verify Priority 4: Creator website is checked when video description has no email."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
        )

        cand_no_desc_email = base_candidate.model_copy(
            update={"description": "Visit my site: https://techcreator.io"}
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        with patch.object(finder, "_check_channel_about_text_and_links", return_value=(None, ["https://techcreator.io"])), \
             patch.object(finder, "_check_creator_website_pages", return_value=CreatorContact(
                 email="website_email@techcreator.io",
                 source="creator_website",
                 confidence_score=0.85,
             )):
            contact = finder.find_public_email(cand_no_desc_email)

        assert contact.email == "website_email@techcreator.io"
        assert contact.source == "creator_website"
        assert contact.confidence_score == 0.85

    # 5. No email found across any public source
    def test_05_no_email_found_returns_clean_zero_contact(self, base_candidate: CandidateVideo) -> None:
        """5. Verify empty contact returned when no public email is present anywhere."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
        )

        cand_clean = base_candidate.model_copy(update={"description": "Just a fun vlog!"})
        finder = PublicEmailFinder(resolver=mock_resolver)
        with patch.object(finder, "_check_channel_about_text_and_links", return_value=(None, [])):
            contact = finder.find_public_email(cand_clean)

        assert contact.email is None
        assert contact.source == "none"
        assert contact.confidence_score == 0.0

    # 6. Email validation: disallowed domains
    @pytest.mark.parametrize(
        "invalid_email",
        [
            "user@youtube.com",
            "admin@google.com",
            "test@example.com",
            "fake@domain.com",
            "error@sentry.io",
            "support@wixpress.com",
            "logo@wordpress.org",
        ],
    )
    def test_06_disallowed_domains_rejected(self, invalid_email: str) -> None:
        """6. Verify platform / system domains are filtered out."""
        assert is_valid_creator_email(invalid_email) is False

    # 7. Email validation: disallowed prefixes
    @pytest.mark.parametrize(
        "junk_email",
        [
            "no-reply@creator.com",
            "noreply@creator.com",
            "support@creator.com",
            "help@creator.com",
            "admin@creator.com",
            "privacy@creator.com",
            "copyright@creator.com",
            "billing@creator.com",
            "mailer-daemon@creator.com",
        ],
    )
    def test_07_disallowed_prefixes_rejected(self, junk_email: str) -> None:
        """7. Verify generic / junk prefixes are filtered out."""
        assert is_valid_creator_email(junk_email) is False

    # 8. Valid creator emails accepted
    @pytest.mark.parametrize(
        "valid_email",
        [
            "contact@techcreatorpro.com",
            "business@mkbhd.com",
            "inquiries@veritasium.com",
            "sponsor@creator.io",
            "john.doe@gmail.com",
            "collab@sarahvlogs.net",
        ],
    )
    def test_08_valid_creator_emails_accepted(self, valid_email: str) -> None:
        """8. Verify genuine creator / business emails pass validation."""
        assert is_valid_creator_email(valid_email) is True

    # 9. Candidate ranking helper
    def test_09_rank_email_candidates(self) -> None:
        """9. Verify email ranking prioritizes explicit business/contact prefixes."""
        emails = [
            "random@gmail.com",
            "business@creator.com",
            "sponsor@creator.com",
            "contact@creator.com",
        ]
        ranked = rank_email_candidates(emails, creator_name="Creator")
        assert ranked[0] in ("business@creator.com", "contact@creator.com", "sponsor@creator.com")
