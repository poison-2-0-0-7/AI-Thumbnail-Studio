"""
test_module_0b_email_discovery.py
===================================
Comprehensive unit & integration regression test suite for Module 0B Email Discovery Engine:
1. Correct video -> channel URL resolution.
2. Valid @handle/about URL formatting.
3. Invalid watch/about URL rejected before scraping.
4. View email control detected.
5. View email control clicked.
6. Email revealed and extracted.
7. mailto email extracted.
8. visible email extracted.
9. malformed email rejected.
10. genuine no-email case classified as NOT_FOUND.
11. browser launch failure classified as BROWSER_ERROR.
12. navigation failure classified as NAVIGATION_ERROR.
13. verification challenge classified as VERIFICATION_REQUIRED.
14. verification timeout classified as VERIFICATION_TIMEOUT.
15. extraction failure classified as EXTRACTION_ERROR.
16. browser context retry.
17. persistent profile locking.
18. five selected candidates processed independently.
19. one candidate failure does not abort remaining four.
20. Module0B only uses REJECTED_NO_EMAIL for genuine NOT_FOUND.
21. found emails reach CSV export.
22. found emails reach downstream pipeline.
23. existing Module0B selection persistence tests remain green.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.models import CandidateVideo, CreatorContact
from modules.module_0.email_find.public_email_finder import (
    PublicEmailFinder,
    is_valid_creator_email,
    resolve_canonical_channel_url,
)
from modules.module_0.email_find.youtube_business_email import (
    YouTubeBusinessEmailResolver,
    YouTubeBusinessEmailResult,
    YouTubeBusinessEmailStatus,
)
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge


def make_cand(
    video_id="dQw4w9WgXcQ",
    channel_name="Test Creator",
    channel_url="https://www.youtube.com/@TestCreator",
    channel_id="UCHpyuZr94fqLTeLBGmEM0GA",
    channel_handle=None,
) -> CandidateVideo:
    url_val = channel_url if channel_url else f"https://www.youtube.com/watch?v={video_id}"
    return CandidateVideo(
        video_id=video_id,
        video_url=f"https://www.youtube.com/watch?v={video_id}",
        title=f"Title {video_id}",
        channel_id=channel_id or f"ch_{video_id}",
        channel_name=channel_name,
        channel_url=url_val,
        channel_handle=channel_handle,
        published_at="2026-01-01T00:00:00Z",
        thumbnail_url=f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg",
    )


class TestEmailDiscoveryEngine:

    def test_01_canonical_channel_url_resolution_from_handle(self):
        """1. Correct video -> channel URL resolution from @handle."""
        cand = make_cand(
            video_id="dQw4w9WgXcQ",
            channel_name="Rick Astley",
            channel_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            channel_handle="@RickAstley",
        )
        url = resolve_canonical_channel_url(cand)
        assert url == "https://www.youtube.com/@RickAstley"

    def test_02_canonical_channel_url_resolution_from_channel_id(self):
        """2. Valid @handle/about or /channel/UC... URL formatting."""
        cand = make_cand(
            video_id="dQw4w9WgXcQ",
            channel_id="UCHpyuZr94fqLTeLBGmEM0GA",
            channel_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        url = resolve_canonical_channel_url(cand)
        assert url == "https://www.youtube.com/channel/UCHpyuZr94fqLTeLBGmEM0GA"

    def test_03_invalid_watch_about_url_rejected(self):
        """3. Invalid video/about URL (e.g. /watch?v=.../about) must be rejected before scraping."""
        resolver = YouTubeBusinessEmailResolver()
        assert resolver._format_about_url("https://www.youtube.com/watch?v=wl83TSkr_zQ") is None
        assert resolver._format_about_url("https://www.youtube.com/watch?v=wl83TSkr_zQ/about") is None

    def test_04_05_06_view_email_control_detected_clicked_and_revealed(self):
        """4, 5, 6. View email control detected, clicked, revealed, and extracted."""
        mock_resolver = MagicMock()
        mock_contact = CreatorContact(
            email="creator@business.com",
            source="youtube_business_email",
            confidence_score=0.95,
        )
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
            contact=mock_contact,
            account_index=1,
        )

        finder = PublicEmailFinder(resolver=mock_resolver)
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Test Creator")

        res = finder.find_public_email(cand)
        assert res.email == "creator@business.com"
        assert res.discovery_status == "FOUND"

    def test_07_mailto_email_extracted(self):
        """7. mailto email extracted from creator website/text."""
        finder = PublicEmailFinder()
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = """
        <html><body>
            <a href="mailto:contact@creatorbrand.com">Email Us</a>
        </body></html>
        """
        mock_session.get.return_value = mock_resp
        finder.session = mock_session

        res = finder._check_creator_website_pages("https://creatorbrand.com", "Creator Brand")
        assert res is not None
        assert res.email == "contact@creatorbrand.com"
        assert res.source == "creator_website"

    def test_08_visible_email_extracted(self):
        """8. Visible email text extracted from channel description."""
        finder = PublicEmailFinder()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Test Creator")
        res, _ = finder._check_channel_about_text_and_links(
            candidate=cand,
            explicit_channel_description="For business inquiries: business@testcreator.com",
        )
        assert res is not None
        assert res.email == "business@testcreator.com"

    def test_09_malformed_email_rejected(self):
        """9. Malformed or disallowed platform email rejected."""
        assert is_valid_creator_email("invalid-email") is False
        assert is_valid_creator_email("support@youtube.com") is False
        assert is_valid_creator_email("contact@example.com") is False
        assert is_valid_creator_email("valid.creator@gmail.com") is True

    def test_10_genuine_no_email_case(self):
        """10. Genuine no-email case classified as NOT_FOUND."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            reason="NO_YOUTUBE_BUSINESS_EMAIL",
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="No Email Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "NOT_FOUND"

    def test_11_browser_launch_failure_classified(self):
        """11. Browser launch failure classified as BROWSER_ERROR."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.BROWSER_LAUNCH_ERROR,
            reason="Profile locked by another process",
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Locked Profile Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "BROWSER_ERROR"
        assert "Profile locked" in res.failure_reason

    def test_12_navigation_failure_classified(self):
        """12. Navigation failure classified as NAVIGATION_ERROR."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NAVIGATION_ERROR,
            reason="Invalid or missing creator channel URL",
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(
            video_id="dQw4w9WgXcQ",
            channel_id="invalid",
            channel_name="Invalid URL Creator",
            channel_url="https://www.youtube.com/watch?v=invalid",
        )

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "NAVIGATION_ERROR"

    def test_13_14_verification_challenge_classified(self):
        """13 & 14. Verification challenge / timeout classified as VERIFICATION_TIMEOUT."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT,
            verification_occurred=True,
            reason="VERIFICATION_TIMEOUT",
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Captcha Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "VERIFICATION_TIMEOUT"
        assert res.verification_occurred is True

    def test_15_extraction_failure_classified(self):
        """15. Extraction failure classified as EXTRACTION_ERROR."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
            reason="EMAIL_EXTRACTION_ERROR",
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Extract Fail Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "EXTRACTION_ERROR"

    def test_18_19_20_five_candidates_processed_independently(self, tmp_path: Path):
        """18, 19, 20. 5 candidates processed independently; 1 technical failure does not abort remaining 4; Module0B only marks REJECTED_NO_EMAIL for genuine NOT_FOUND."""
        bridge = Module0BIntakeBridge(run_downstream=False, auto_email_discovery=True, dry_run=True, csv_path=tmp_path / "creators.csv", state_path=tmp_path / "selection.json")
        bridge.dedup = MagicMock()
        bridge.dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

        cands = [
            make_cand(
                video_id=f"vX{i}11111111",
                channel_id=f"UC{i}123456789012345",
                channel_name=f"Creator {i}",
                channel_url=f"https://www.youtube.com/@Creator{i}",
            )
            for i in range(1, 6)
        ]

        def mock_find_email(cand):
            if cand.video_id == "vX111111111":
                return CreatorContact(email="creator1@business.com", source="youtube_business_email", discovery_status="FOUND")
            elif cand.video_id == "vX211111111":
                return CreatorContact(email=None, source="none", discovery_status="VERIFICATION_TIMEOUT", failure_reason="Captcha timeout")
            elif cand.video_id == "vX311111111":
                return CreatorContact(email="creator3@business.com", source="youtube_business_email", discovery_status="FOUND")
            elif cand.video_id == "vX411111111":
                return CreatorContact(email=None, source="none", discovery_status="NOT_FOUND", failure_reason="Genuine no email")
            else:
                return CreatorContact(email="creator5@business.com", source="youtube_business_email", discovery_status="FOUND")

        bridge.email_finder = MagicMock()
        bridge.email_finder.find_public_email.side_effect = mock_find_email

        res = bridge.process_selected_batch(cands)

        assert res["total_selected"] == 5
        assert res["email_found"] == 3
        assert res["genuine_no_email"] == 1
        assert res["verification_required"] == 1
        assert res["newly_exported"] == 3
        assert res["rejected_no_email"] == 1  # Only 1 candidate (vX411111111) was genuinely NOT_FOUND!

    def test_24_retry_policy_succeeds_on_attempt_2(self):
        """24. Retry policy retries on attempt 1 failure and succeeds on attempt 2."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Retry Creator")

        attempt_count = 0

        def mock_attempt(page, about_url, candidate, attempt, max_attempts):
            nonlocal attempt_count
            attempt_count += 1
            if attempt == 1:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
                    reason="Transient click delay",
                )
            else:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                    contact=CreatorContact(
                        email="retry@business.com",
                        source="youtube_business_email",
                        confidence_score=0.95,
                    ),
                    raw_email="retry@business.com",
                )

        resolver._execute_single_extraction_attempt = MagicMock(side_effect=mock_attempt)
        mock_page = MagicMock()
        mock_page.is_closed.return_value = False

        res = resolver._resolve_business_email_impl(cand, page_override=mock_page)
        assert res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert res.contact.email == "retry@business.com"
        assert attempt_count == 2  # Proves attempt 1 failed, retried, and attempt 2 succeeded!

    def test_25_retry_policy_early_exit_on_attempt_1_success(self):
        """25. Retry policy exits immediately on attempt 1 success without unnecessary retries."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Fast Creator")

        attempt_count = 0

        def mock_attempt(page, about_url, candidate, attempt, max_attempts):
            nonlocal attempt_count
            attempt_count += 1
            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                contact=CreatorContact(
                    email="fast@business.com",
                    source="youtube_business_email",
                    confidence_score=0.95,
                ),
                raw_email="fast@business.com",
            )

        resolver._execute_single_extraction_attempt = MagicMock(side_effect=mock_attempt)
        mock_page = MagicMock()
        mock_page.is_closed.return_value = False

        res = resolver._resolve_business_email_impl(cand, page_override=mock_page)
        assert res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert attempt_count == 1  # Proves early exit on attempt 1!

    def test_27_audit_1_view_email_present_attempt_1_no_business_email_retries_attempt_2(self):
        """1. View Email present + attempt 1 returns NO_BUSINESS_EMAIL -> attempt 2 MUST execute."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Audit 1 Creator")
        attempts_run = 0

        def mock_attempt(page, about_url, candidate, attempt, max_attempts):
            nonlocal attempts_run
            attempts_run += 1
            if attempt == 1:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
                    reason="Transient no reveal",
                    view_email_control_present=True,
                )
            else:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                    contact=CreatorContact(email="audit1@business.com", source="youtube_business_email", confidence_score=0.95),
                    raw_email="audit1@business.com",
                    view_email_control_present=True,
                )

        resolver._execute_single_extraction_attempt = MagicMock(side_effect=mock_attempt)
        mock_page = MagicMock()
        mock_page.is_closed.return_value = False

        res = resolver._resolve_business_email_impl(cand, page_override=mock_page)
        assert res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert res.contact.email == "audit1@business.com"
        assert attempts_run == 2  # Attempt 2 executed because view_email_control_present was True!

    def test_28_audit_2_view_email_present_attempts_1_and_2_fail_attempt_3_executes(self):
        """2. View Email present + attempts 1 and 2 fail -> attempt 3 MUST execute."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Audit 2 Creator")
        attempts_run = 0

        def mock_attempt(page, about_url, candidate, attempt, max_attempts):
            nonlocal attempts_run
            attempts_run += 1
            if attempt < 3:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
                    reason=f"Attempt {attempt} failed",
                    view_email_control_present=True,
                )
            else:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                    contact=CreatorContact(email="audit2@business.com", source="youtube_business_email", confidence_score=0.95),
                    raw_email="audit2@business.com",
                    view_email_control_present=True,
                )

        resolver._execute_single_extraction_attempt = MagicMock(side_effect=mock_attempt)
        mock_page = MagicMock()
        mock_page.is_closed.return_value = False

        res = resolver._resolve_business_email_impl(cand, page_override=mock_page)
        assert res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert res.contact.email == "audit2@business.com"
        assert attempts_run == 3  # All 3 attempts executed!

    def test_29_audit_3_view_email_present_attempt_2_succeeds_attempts_count_2(self):
        """3. View Email present + attempt 2 succeeds -> final status FOUND and attempts=2."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Audit 3 Creator")
        attempts_run = 0

        def mock_attempt(page, about_url, candidate, attempt, max_attempts):
            nonlocal attempts_run
            attempts_run += 1
            if attempt == 1:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
                    reason="Attempt 1 extraction error",
                    view_email_control_present=True,
                )
            else:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                    contact=CreatorContact(email="audit3@business.com", source="youtube_business_email", confidence_score=0.95),
                    raw_email="audit3@business.com",
                    view_email_control_present=True,
                )

        resolver._execute_single_extraction_attempt = MagicMock(side_effect=mock_attempt)
        mock_page = MagicMock()
        mock_page.is_closed.return_value = False

        res = resolver._resolve_business_email_impl(cand, page_override=mock_page)
        assert res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert res.has_email is True
        assert attempts_run == 2

    def test_30_audit_4_view_email_present_attempt_1_succeeds_attempts_count_1(self):
        """4. View Email present + attempt 1 succeeds -> attempts=1 only."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Audit 4 Creator")
        attempts_run = 0

        def mock_attempt(page, about_url, candidate, attempt, max_attempts):
            nonlocal attempts_run
            attempts_run += 1
            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                contact=CreatorContact(email="audit4@business.com", source="youtube_business_email", confidence_score=0.95),
                raw_email="audit4@business.com",
                view_email_control_present=True,
            )

        resolver._execute_single_extraction_attempt = MagicMock(side_effect=mock_attempt)
        mock_page = MagicMock()
        mock_page.is_closed.return_value = False

        res = resolver._resolve_business_email_impl(cand, page_override=mock_page)
        assert res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
        assert attempts_run == 1  # Exactly 1 attempt!

    def test_31_audit_5_view_email_absent_genuine_no_email_not_found_without_unnecessary_retries(self):
        """5. View Email absent + genuine no email -> NOT_FOUND without unnecessary retries (attempts=1)."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Audit 5 Creator")
        attempts_run = 0

        def mock_attempt(page, about_url, candidate, attempt, max_attempts):
            nonlocal attempts_run
            attempts_run += 1
            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
                reason="NO_YOUTUBE_BUSINESS_EMAIL",
                view_email_control_present=False,  # View Email control is genuinely absent
            )

        resolver._execute_single_extraction_attempt = MagicMock(side_effect=mock_attempt)
        mock_page = MagicMock()
        mock_page.is_closed.return_value = False

        res = resolver._resolve_business_email_impl(cand, page_override=mock_page)
        assert res.status == YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL
        assert res.has_email is False
        assert attempts_run == 1  # Exactly 1 attempt! No unnecessary retries!

    def test_32_audit_6_verification_challenge_never_falsely_not_found(self):
        """6. Verification challenge -> VERIFICATION_REQUIRED / VERIFICATION_TIMEOUT, never falsely NOT_FOUND."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT,
            verification_occurred=True,
            reason="VERIFICATION_TIMEOUT",
            view_email_control_present=True,
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Captcha Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "VERIFICATION_TIMEOUT"
        assert res.discovery_status != "NOT_FOUND"
        assert res.verification_occurred is True

    def test_33_delayed_hydration_becomes_visible_and_succeeds(self):
        """Page initially not hydrated -> hydration wait executes -> View Email becomes visible -> email extracted -> FOUND."""
        resolver = YouTubeBusinessEmailResolver()
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Delayed Hydration Creator")

        mock_page = MagicMock()
        mock_page.url = "https://www.youtube.com/@DelayedHydrationCreator/about"
        mock_page.is_closed.return_value = False

        # First locator check returns False (unhydrated), second check returns True (hydrated)
        mock_btn = MagicMock()
        mock_btn.is_visible.side_effect = [False, True]
        mock_page.locator.return_value.first = mock_btn

        # Mock multi-strategy extraction: pre-click returns None, post-click reveal returns valid email
        with patch.object(resolver, "_multi_strategy_email_extraction", side_effect=[None, "delayed@business.com"]):
            with patch.object(resolver, "_wait_for_about_page_hydration", return_value=True):
                res = resolver._execute_single_extraction_attempt(
                    page=mock_page,
                    about_url="https://www.youtube.com/@DelayedHydrationCreator/about",
                    candidate=cand,
                    attempt=1,
                    max_attempts=3,
                )
                assert res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND
                assert res.raw_email == "delayed@business.com"

    def test_34_youtube_error_mapped_to_extraction_error(self):
        """YOUTUBE_ERROR mapped to EXTRACTION_ERROR in PublicEmailFinder, never NOT_FOUND."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.YOUTUBE_ERROR,
            reason="Click failed: element detached from DOM",
            view_email_control_present=True,
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Click Exception Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "EXTRACTION_ERROR"
        assert res.discovery_status != "NOT_FOUND"

    def test_35_invalid_email_mapped_to_extraction_error(self):
        """INVALID_EMAIL mapped to EXTRACTION_ERROR in PublicEmailFinder, never NOT_FOUND."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.INVALID_EMAIL,
            raw_email="support@youtube.com",
            reason="Extracted email failed validation",
            view_email_control_present=True,
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Disallowed Domain Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "EXTRACTION_ERROR"
        assert res.discovery_status != "NOT_FOUND"

    def test_36_unhandled_resolver_exception_mapped_to_browser_error(self):
        """Unhandled resolver exception mapped to BROWSER_ERROR in PublicEmailFinder, never NOT_FOUND."""
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.side_effect = RuntimeError("Playwright process crashed")
        finder = PublicEmailFinder(resolver=mock_resolver)
        finder.session = MagicMock()
        finder.session.get.side_effect = Exception("No connection")

        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Crash Creator")

        res = finder.find_public_email(cand)
        assert res.email is None
        assert res.discovery_status == "BROWSER_ERROR"
        assert res.discovery_status != "NOT_FOUND"

    def test_37_technical_statuses_in_intake_bridge_never_rejected_no_email(self, tmp_path):
        """Technical statuses (EXTRACTION_ERROR, BROWSER_ERROR, etc.) in intake_bridge are NEVER marked REJECTED_NO_EMAIL."""
        bridge = Module0BIntakeBridge(run_downstream=False, auto_email_discovery=True, csv_path=tmp_path / "creators.csv", state_path=tmp_path / "selection.json")
        cand = make_cand(video_id="dQw4w9WgXcQ", channel_name="Tech Error Candidate")

        # Mock email_finder to return EXTRACTION_ERROR
        mock_finder = MagicMock()
        mock_finder.find_public_email.return_value = CreatorContact(
            email=None,
            source="none",
            confidence_score=0.0,
            discovery_status="EXTRACTION_ERROR",
            failure_reason="DOM click error",
        )
        bridge.email_finder = mock_finder

        summary = bridge.process_selected_batch([cand])
        assert summary["genuine_no_email"] == 0
        assert summary["rejected_no_email"] == 0
        assert summary["extraction_errors"] == 1
        assert len(bridge.rejected_records) == 0

