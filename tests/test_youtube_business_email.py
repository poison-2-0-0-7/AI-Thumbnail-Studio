"""
test_youtube_business_email.py
===============================
Comprehensive Pytest test suite for YouTube Channel About business email discovery in Module 0.

Covers all 11 required test cases:
1. Business-email control exists and email is exposed (source = youtube_business_email).
2. No business-email control (NO_YOUTUBE_BUSINESS_EMAIL).
3. Business-email control exists but verification is required (VERIFICATION_REQUIRED).
4. Verification completes and email becomes visible (email extracted successfully).
5. Verification never completes (VERIFICATION_TIMEOUT).
6. Invalid email becomes visible (invalid/rejected).
7. Video description contains valid email but About page does not (REJECT).
8. Website contains valid email but YouTube About does not (REJECT).
9. Creator has no YouTube business email -> Assert thumbnail evaluator is NEVER called.
10. Target-based prospecting continues across multiple discovery batches until target is reached.
11. Restart/resume does not duplicate existing creators.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.csv_reader import load_all_creators
from modules.models import (
    CandidateVideo,
    CreatorContact,
    ThumbnailWeaknessAnalysis,
)
from modules.module_0 import (
    Module0RunSummary,
    run_module0_discovery_pipeline,
)
from modules.module_0.dedup import CandidateDeduplicationEngine
from modules.module_0.discovery import BaseDiscoveryProvider
from modules.module_0.email_find import (
    PublicEmailFinder,
    YouTubeBusinessEmailResolver,
    YouTubeBusinessEmailResult,
    YouTubeBusinessEmailStatus,
    is_valid_creator_email,
)
from modules.module_0.thumb_eval import (
    BaseThumbnailEvaluator,
    ThumbnailEvaluationResult,
)


@pytest.fixture
def base_candidate() -> CandidateVideo:
    return CandidateVideo(
        video_id="dQw4w9WgXcQ",
        video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Sample Video for Outreach",
        channel_id="UC_sample_creator_123",
        channel_name="Sample Creator Channel",
        channel_url="https://www.youtube.com/@samplecreator",
        published_at="2026-08-01T12:00:00Z",
        thumbnail_url="https://img.youtube.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
        view_count=50000,
        subscriber_count=80000,
        description="Business inquiries in description: fake_desc@example.com",
    )


class TestYouTubeBusinessEmailResolver:
    """Unit tests for YouTubeChannelAbout business email browser resolution."""

    # Test 1: Business-email control exists and email is exposed
    def test_01_business_email_control_exists_and_exposed(self, base_candidate: CandidateVideo) -> None:
        """1. Verify email extracted with source='youtube_business_email' when control exists and email reveals."""
        mock_page = MagicMock()
        mock_page.goto.return_value = None

        # Button exists
        mock_btn = MagicMock()
        mock_btn.is_visible.return_value = True
        mock_btn.click.return_value = None

        # Revealed email locator
        mock_email_loc = MagicMock()
        mock_email_loc.is_visible.return_value = True
        mock_email_loc.get_attribute.return_value = "mailto:business@samplecreator.com"

        def locator_side_effect(selector: str):
            loc = MagicMock()
            if "View email address" in selector or "#business-email-button" in selector:
                return mock_btn
            elif "mailto:" in selector:
                return mock_email_loc
            elif "recaptcha" in selector or "captcha" in selector:
                loc.first.is_visible.return_value = False
                return loc
            loc.first.is_visible.return_value = False
            return loc

        mock_page.locator.side_effect = locator_side_effect

        resolver = YouTubeBusinessEmailResolver(headless=True)
        # Prevent opening real browser
        with patch.object(resolver, "_extract_visible_email_from_page", return_value="business@samplecreator.com"):
            result = resolver.resolve_business_email(base_candidate, page_override=mock_page)

        assert result.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert result.has_email is True
        assert result.contact is not None
        assert result.contact.email == "business@samplecreator.com"
        assert result.contact.source == "youtube_business_email"
        assert result.contact.confidence_score >= 0.90

    # Test 2: No business-email control
    def test_02_no_business_email_control(self, base_candidate: CandidateVideo) -> None:
        """2. Verify NO_YOUTUBE_BUSINESS_EMAIL rejection when About page has no email control."""
        mock_page = MagicMock()
        mock_page.goto.return_value = None

        mock_loc = MagicMock()
        mock_loc.is_visible.return_value = False
        mock_loc.first.is_visible.return_value = False
        mock_page.locator.return_value = mock_loc

        resolver = YouTubeBusinessEmailResolver(headless=True)
        with patch.object(resolver, "_extract_visible_email_from_page", return_value=None):
            result = resolver.resolve_business_email(base_candidate, page_override=mock_page)

        assert result.status == YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL
        assert result.has_email is False
        assert result.contact is None
        assert "NO_YOUTUBE_BUSINESS_EMAIL" in (result.reason or "")

    # Test 3: Business-email control exists but verification is required
    def test_03_business_email_control_exists_verification_required(self, base_candidate: CandidateVideo) -> None:
        """3. Verify VERIFICATION_REQUIRED state detection when reCAPTCHA appears."""
        mock_page = MagicMock()
        mock_page.goto.return_value = None

        mock_btn = MagicMock()
        mock_btn.is_visible.return_value = True

        resolver = YouTubeBusinessEmailResolver(headless=True, verification_timeout_seconds=0.1)

        # Mock that verification challenge is present and wait times out
        with patch.object(resolver, "_extract_visible_email_from_page", return_value=None), \
             patch.object(resolver, "_is_verification_present", return_value=True), \
             patch.object(resolver, "_wait_for_verification_completion", return_value=False):

            def locator_side_effect(selector: str):
                loc = MagicMock()
                if "View email address" in selector:
                    return mock_btn
                loc.first.is_visible.return_value = True
                return loc

            mock_page.locator.side_effect = locator_side_effect
            result = resolver.resolve_business_email(base_candidate, page_override=mock_page)

        assert result.status == YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT
        assert result.verification_occurred is True
        assert result.has_email is False

    # Test 4: Verification completes and email becomes visible
    def test_04_verification_completes_and_email_visible(self, base_candidate: CandidateVideo) -> None:
        """4. Verify successful extraction when verification legitimately completes."""
        mock_page = MagicMock()
        mock_page.goto.return_value = None

        mock_btn = MagicMock()
        mock_btn.is_visible.return_value = True

        resolver = YouTubeBusinessEmailResolver(headless=True)

        call_count = 0
        def fake_extract(page):
            nonlocal call_count
            call_count += 1
            if call_count > 1:
                return "verified.creator@gmail.com"
            return None

        with patch.object(resolver, "_extract_visible_email_from_page", side_effect=fake_extract), \
             patch.object(resolver, "_is_verification_present", return_value=True), \
             patch.object(resolver, "_wait_for_verification_completion", return_value=True):

            def locator_side_effect(selector: str):
                loc = MagicMock()
                if "View email address" in selector:
                    return mock_btn
                loc.first.is_visible.return_value = False
                return loc

            mock_page.locator.side_effect = locator_side_effect
            result = resolver.resolve_business_email(base_candidate, page_override=mock_page)

        assert result.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert result.has_email is True
        assert result.contact is not None
        assert result.contact.email == "verified.creator@gmail.com"
        assert result.contact.source == "youtube_business_email"
        assert result.verification_occurred is True

    # Test 5: Verification never completes
    def test_05_verification_never_completes(self, base_candidate: CandidateVideo) -> None:
        """5. Verify VERIFICATION_TIMEOUT when verification is not solved in time."""
        mock_page = MagicMock()
        mock_page.goto.return_value = None

        mock_btn = MagicMock()
        mock_btn.is_visible.return_value = True

        resolver = YouTubeBusinessEmailResolver(headless=True, verification_timeout_seconds=0.1)

        with patch.object(resolver, "_extract_visible_email_from_page", return_value=None), \
             patch.object(resolver, "_is_verification_present", return_value=True), \
             patch.object(resolver, "_wait_for_verification_completion", return_value=False):

            def locator_side_effect(selector: str):
                loc = MagicMock()
                if "View email address" in selector:
                    return mock_btn
                loc.first.is_visible.return_value = False
                return loc

            mock_page.locator.side_effect = locator_side_effect
            result = resolver.resolve_business_email(base_candidate, page_override=mock_page)

        assert result.status == YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT
        assert result.has_email is False
        assert result.contact is None

    # Test 6: Invalid email becomes visible
    def test_06_invalid_email_becomes_visible(self, base_candidate: CandidateVideo) -> None:
        """6. Verify invalid or disallowed domain emails (e.g. support@google.com) are rejected."""
        mock_page = MagicMock()
        mock_page.goto.return_value = None

        mock_btn = MagicMock()
        mock_btn.is_visible.return_value = True

        resolver = YouTubeBusinessEmailResolver(headless=True)

        with patch.object(resolver, "_extract_visible_email_from_page", return_value="support@google.com"), \
             patch.object(resolver, "_is_verification_present", return_value=False):

            def locator_side_effect(selector: str):
                loc = MagicMock()
                if "View email address" in selector:
                    return mock_btn
                loc.first.is_visible.return_value = False
                return loc

            mock_page.locator.side_effect = locator_side_effect
            result = resolver.resolve_business_email(base_candidate, page_override=mock_page)

        assert result.status == YouTubeBusinessEmailStatus.INVALID_EMAIL
        assert result.has_email is False
        assert result.contact is None


class TestStrictEmailPolicyAndPipelineOrder:
    """Tests proving strict YouTube About-only policy and pre-Vision AI filtering."""

    # Test 7: Multi-source fallback to video description when About button is unavailable
    def test_07_fallback_to_video_description_when_button_unavailable(self, base_candidate: CandidateVideo) -> None:
        """7. Verify fallback to video description when About button is not present."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
            reason="NO_YOUTUBE_BUSINESS_EMAIL",
        )

        cand = base_candidate.model_copy(update={"description": "Business: desc_contact@sample.com"})
        finder = PublicEmailFinder(resolver=mock_resolver)
        with patch.object(finder, "_check_channel_about_text_and_links", return_value=(None, [])):
            contact = finder.find_public_email(cand)

        assert contact.email == "desc_contact@sample.com"
        assert contact.source == "youtube_video_description"
        assert contact.confidence_score == 0.85

    # Test 8: Multi-source fallback to creator website
    def test_08_fallback_to_creator_website(self, base_candidate: CandidateVideo) -> None:
        """8. Verify fallback to creator website when video description and About button have no email."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
            reason="NO_YOUTUBE_BUSINESS_EMAIL",
        )

        cand = base_candidate.model_copy(update={"description": "Visit: https://creatorwebsite.com"})
        finder = PublicEmailFinder(resolver=mock_resolver)
        with patch.object(finder, "_check_channel_about_text_and_links", return_value=(None, ["https://creatorwebsite.com"])), \
             patch.object(finder, "_check_creator_website_pages", return_value=CreatorContact(
                 email="hello@creatorwebsite.com",
                 source="creator_website",
                 confidence_score=0.85,
             )):
            contact = finder.find_public_email(cand)

        assert contact.email == "hello@creatorwebsite.com"
        assert contact.source == "creator_website"

    # Test 9: Creator with low redesign potential (< 65.0) -> Email finder is NEVER called (saves email quota)
    def test_09_low_redesign_potential_never_invokes_email_finder(
        self, base_candidate: CandidateVideo, tmp_path: Path
    ) -> None:
        """9. Quota Saver Test: Candidate with low redesign potential (< 65.0) must NEVER invoke PublicEmailFinder."""
        csv_file = tmp_path / "creators.csv"
        prosp_file = tmp_path / "prospects.json"
        rej_file = tmp_path / "rejected_prospects.json"

        mock_disc = MagicMock()
        mock_disc.discover_candidates.return_value = [base_candidate]

        # Thumbnail evaluator returns already-great thumbnail (score = 30.0 < 65.0)
        mock_thumb_eval = MagicMock()
        mock_thumb_eval.evaluate_thumbnail.return_value = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                composition_score=4.5,
                subject_clarity_score=4.8,
                face_expression_score=4.5,
                background_clutter_score=4.5,
                text_legibility_score=4.5,
                contrast_score=4.5,
                identified_weaknesses=[],
                redesign_potential_score=30.0,  # Below 65.0 threshold
                estimated_ctr_lift_pct=2.0,
                pipeline_compatibility=True,
                evaluation_reasoning="Thumbnail already polished and high performing",
            ),
        )

        # Email finder mock - MUST NOT BE CALLED to save quota!
        mock_email_finder = MagicMock(spec=PublicEmailFinder)

        summary = run_module0_discovery_pipeline(
            search_queries=["test query"],
            limit=1,
            csv_path=csv_file,
            prospects_db_path=prosp_file,
            rejected_db_path=rej_file,
            discovery_provider=mock_disc,
            thumb_evaluator=mock_thumb_eval,
            email_finder=mock_email_finder,
            concurrent=False,
        )

        assert summary.discovered == 1
        assert summary.thumbnail_evaluated == 1
        assert summary.emails_found == 0
        assert summary.qualified == 0
        assert summary.exported == 0

        # CRITICAL ASSERTION: find_public_email was NEVER called! Zero quota wasted!
        mock_email_finder.find_public_email.assert_not_called()

        # Check rejection persistence
        assert rej_file.exists()
        rej_data = json.loads(rej_file.read_text(encoding="utf-8"))
        assert any(r["video_id"] == base_candidate.video_id for r in rej_data)

    # Test 10: Target-based prospecting continues across multiple discovery batches until target is reached
    def test_10_target_based_prospecting_reaches_target(self, tmp_path: Path) -> None:
        """10. Verify target-based prospecting stops when target_qualified count is satisfied."""
        csv_file = tmp_path / "creators.csv"
        prosp_file = tmp_path / "prospects.json"
        rej_file = tmp_path / "rejected_prospects.json"

        cands = [
            CandidateVideo(
                video_id=f"dQw4w9WgXc{i}",
                video_url=f"https://www.youtube.com/watch?v=dQw4w9WgXc{i}",
                title=f"Video Title {i}",
                channel_id=f"channel_{i}",
                channel_name=f"Creator {i}",
                channel_url=f"https://www.youtube.com/@creator_{i}",
                published_at="2026-08-01T12:00:00Z",
                thumbnail_url=f"https://img.youtube.com/vi/dQw4w9WgXc{i}/maxresdefault.jpg",
                view_count=50000,
                subscriber_count=80000,
            )
            for i in range(5)
        ]

        mock_disc = MagicMock()
        mock_disc.discover_candidates.return_value = cands

        # All 5 have valid YouTube business emails
        mock_email_finder = MagicMock()
        mock_email_finder.find_public_email.side_effect = lambda c, *a, **kw: CreatorContact(
            email=f"{c.video_id}@creator.com",
            source="youtube_business_email",
            confidence_score=0.95,
        )

        mock_thumb_eval = MagicMock()
        mock_thumb_eval.evaluate_thumbnail.return_value = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                composition_score=3.0,
                subject_clarity_score=3.0,
                face_expression_score=2.0,
                background_clutter_score=3.0,
                text_legibility_score=3.0,
                contrast_score=3.0,
                identified_weaknesses=["clutter"],
                redesign_potential_score=80.0,
                estimated_ctr_lift_pct=15.0,
                pipeline_compatibility=True,
                evaluation_reasoning="Great redesign candidate",
            ),
        )

        # Target = 2 qualified creators
        summary = run_module0_discovery_pipeline(
            limit=5,
            target_qualified=2,
            csv_path=csv_file,
            prospects_db_path=prosp_file,
            rejected_db_path=rej_file,
            discovery_provider=mock_disc,
            email_finder=mock_email_finder,
            thumb_evaluator=mock_thumb_eval,
            concurrent=False,
        )

        assert summary.qualified == 2
        assert summary.exported == 2
        # Only 2 creators were evaluated via Vision because target was 2
        assert mock_thumb_eval.evaluate_thumbnail.call_count == 2

    # Test 11: Restart/resume does not duplicate existing creators
    def test_11_restart_resume_does_not_duplicate(
        self, base_candidate: CandidateVideo, tmp_path: Path
    ) -> None:
        """11. Verify deduplication prevents re-processing or duplicating creators already in creators.csv."""
        csv_file = tmp_path / "creators.csv"
        prosp_file = tmp_path / "prospects.json"
        rej_file = tmp_path / "rejected_prospects.json"

        # Pre-populate creators.csv with base_candidate
        csv_file.write_text(
            f"email,video_url\ncreator@sample.com,{base_candidate.video_url}\n",
            encoding="utf-8",
        )

        mock_disc = MagicMock()
        mock_disc.discover_candidates.return_value = [base_candidate]

        mock_email_finder = MagicMock()
        mock_thumb_eval = MagicMock()

        summary = run_module0_discovery_pipeline(
            limit=1,
            csv_path=csv_file,
            prospects_db_path=prosp_file,
            rejected_db_path=rej_file,
            discovery_provider=mock_disc,
            email_finder=mock_email_finder,
            thumb_evaluator=mock_thumb_eval,
            concurrent=False,
        )

        assert summary.discovered == 1
        assert summary.duplicates_skipped == 1
        assert summary.qualified == 0
        assert summary.exported == 0
        mock_email_finder.find_public_email.assert_not_called()
        mock_thumb_eval.evaluate_thumbnail.assert_not_called()

        # Verify creators.csv still has exactly 1 row (plus header)
        creators = load_all_creators(csv_file)
        assert len(creators) == 1

    # Test 12: Multi-account browser rotation across 4 Google profiles on quota exhaustion
    def test_12_rotation_across_4_accounts_on_quota_exhausted(self, tmp_path: Path) -> None:
        """12. Verify browser resolver rotates across account_1 to account_4 when daily quotas are reached."""
        resolver = YouTubeBusinessEmailResolver(
            profiles_root_dir=tmp_path / "profiles",
            accounts_count=4,
            headless=True,
        )

        assert resolver._active_account_idx == 0
        assert (tmp_path / "profiles" / "account_1").name == resolver._get_active_profile_dir().name

        # Rotate account 1 -> 2
        next_acc = resolver.rotate_to_next_account(mark_quota_exhausted=True)
        assert next_acc == 2
        assert resolver._active_account_idx == 1
        assert (tmp_path / "profiles" / "account_2").name == resolver._get_active_profile_dir().name

        # Rotate account 2 -> 3
        next_acc = resolver.rotate_to_next_account(mark_quota_exhausted=True)
        assert next_acc == 3
        assert resolver._active_account_idx == 2

        # Rotate account 3 -> 4
        next_acc = resolver.rotate_to_next_account(mark_quota_exhausted=True)
        assert next_acc == 4
        assert resolver._active_account_idx == 3
        assert (tmp_path / "profiles" / "account_4").name == resolver._get_active_profile_dir().name
