"""
test_email_discovery_sources.py
================================
Unit test suite for individual email discovery source adapters and validators:
Covers all 22 required source, validation, retry, and classification test cases.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest
import requests

from modules.email_discovery import (
    CandidateEmail,
    DiscoveryContext,
    EmailDiscoveryStatus,
    EvidenceType,
    SourceAttempt,
    SourceType,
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
from modules.email_discovery.validators import (
    is_valid_creator_email,
    rank_email_candidates,
    validate_and_filter_emails,
)


@pytest.fixture
def empty_context() -> DiscoveryContext:
    return DiscoveryContext(
        video_id="dQw4w9WgXcQ",
        video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Sample Video",
        channel_id="UC_sample_123",
        channel_name="Sample Creator",
        channel_url="https://www.youtube.com/@samplecreator",
        video_description="Just a fun video!",
        channel_description=None,
        outbound_links=[],
    )


class TestSourceAdaptersAndValidators:
    """Test suite covering source adapter contracts and candidate validation."""

    # 1. YouTube DOM email found
    def test_01_youtube_dom_email_found(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"channel_description": "For business inquiries: dom_email@samplecreator.com"}
        )
        adapter = YouTubeAboutDOMSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert len(attempt.candidates) == 1
        assert attempt.candidates[0].email == "dom_email@samplecreator.com"

    # 2. YouTube DOM no email
    def test_02_youtube_dom_no_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(update={"channel_description": "Just vlogs here!"})
        adapter = YouTubeAboutDOMSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.NO_PUBLIC_EMAIL
        assert len(attempt.candidates) == 0

    # 3. Playwright email found
    def test_03_playwright_email_found(self, empty_context: DiscoveryContext) -> None:
        mock_resolver = MagicMock()
        mock_res = MagicMock()
        mock_res.has_email = True
        mock_res.contact = MagicMock(email="pw_email@samplecreator.com", raw_snippet="Revealed email")
        mock_resolver.resolve_business_email.return_value = mock_res

        ctx = empty_context.model_copy(update={"playwright_resolver": mock_resolver})
        adapter = YouTubeAboutPlaywrightSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "pw_email@samplecreator.com"

    # 4. Playwright verification required
    def test_04_playwright_verification_required(self, empty_context: DiscoveryContext) -> None:
        from modules.module_0.email_find.youtube_business_email import YouTubeBusinessEmailStatus

        mock_resolver = MagicMock()
        mock_res = MagicMock()
        mock_res.has_email = False
        mock_res.status = YouTubeBusinessEmailStatus.VERIFICATION_REQUIRED
        mock_res.reason = "reCAPTCHA presented"
        mock_resolver.resolve_business_email.return_value = mock_res

        ctx = empty_context.model_copy(update={"playwright_resolver": mock_resolver})
        adapter = YouTubeAboutPlaywrightSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.VERIFICATION_REQUIRED

    # 5. Video description email
    def test_05_video_description_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"video_description": "Sponsor me: desc_email@samplecreator.com"}
        )
        adapter = VideoDescriptionSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "desc_email@samplecreator.com"

    # 6. YouTube outbound link discovery
    def test_06_youtube_outbound_link_discovery(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://samplecreator.com/contact?email=link_email@samplecreator.com"]}
        )
        adapter = YouTubeLinksSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "link_email@samplecreator.com"

    # 7. Social profile email
    def test_07_social_profile_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://instagram.com/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Instagram Bio: Contact social_email@samplecreator.com for collabs"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = SocialProfilesSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "social_email@samplecreator.com"

    # 8. Link-in-bio email
    def test_08_link_in_bio_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://linktr.ee/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = '<a href="mailto:bio_email@samplecreator.com">Email Me</a>'

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = LinkInBioSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "bio_email@samplecreator.com"

    # 9. Creator website email
    def test_09_creator_website_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://samplecreator.com"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Welcome! Email site_email@samplecreator.com"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = CreatorWebsiteSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "site_email@samplecreator.com"

    # 10. Contact page email
    def test_10_contact_page_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://samplecreator.com"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Contact Us: contact_subpage@samplecreator.com"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = PublicContactPagesSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "contact_subpage@samplecreator.com"

    # 11. Professional profile email
    def test_11_professional_profile_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://github.com/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "GitHub Profile: prof_email@samplecreator.com"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = PublicProfilesSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "prof_email@samplecreator.com"

    # 12. Agency email
    def test_12_agency_email(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://talentagency.com/creators/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Representation: agency_email@talentagency.com"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = AgencyPagesSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "agency_email@talentagency.com"

    # 13. Invalid candidate rejection
    def test_13_invalid_candidate_rejection(self) -> None:
        assert is_valid_creator_email("support@youtube.com") is False
        assert is_valid_creator_email("no-reply@samplecreator.com") is False

    # 14. Duplicate candidate deduplication
    def test_14_duplicate_candidate_deduplication(self) -> None:
        raw_list = ["contact@creator.com", "CONTACT@CREATOR.COM", "contact@creator.com"]
        filtered = validate_and_filter_emails(raw_list)
        assert len(filtered) == 1
        assert filtered[0] == "contact@creator.com"

    # 15. Candidate ranking
    def test_15_candidate_ranking(self) -> None:
        emails = ["random@gmail.com", "business@creator.com", "contact@creator.com"]
        ranked = rank_email_candidates(emails, "Creator")
        assert ranked[0] in ("business@creator.com", "contact@creator.com")

    # 16. Retry behavior on timeout
    def test_16_retry_behavior_on_timeout(self, empty_context: DiscoveryContext) -> None:
        class TimingOutSource(BaseSourceAdapter):
            source_type = SourceType.CREATOR_WEBSITE
            max_retries = 2

            def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
                raise TimeoutError("Connection timed out")

        adapter = TimingOutSource()
        attempt = adapter.discover(empty_context)

        assert attempt.status == EmailDiscoveryStatus.EXTRACTION_ERROR
        assert attempt.retry_count == 2
        assert attempt.error_type == "TimeoutError"

    # 17. Fix 1: Outbound link domain bucketing
    def test_17_fix1_outbound_link_domain_bucketing(self) -> None:
        ctx = DiscoveryContext(
            video_id="v1", video_url="u1", title="t1", channel_id="c1", channel_name="cn1", channel_url="cu1",
            outbound_links=[
                "https://github.com/samplecreator",
                "https://alphatalentagency.com/creators/samplecreator",
                "https://instagram.com/samplecreator",
                "https://linktr.ee/samplecreator",
                "https://samplecreator.com",
            ]
        )
        assert ctx.portfolio_links == ["https://github.com/samplecreator"]
        assert ctx.agency_links == ["https://alphatalentagency.com/creators/samplecreator"]
        assert ctx.social_links == ["https://instagram.com/samplecreator"]
        assert ctx.bio_links == ["https://linktr.ee/samplecreator"]
        assert ctx.website_links == ["https://samplecreator.com"]

    # 18. Fix 2: Enhanced YouTube DOM web components parsing & element evidence
    def test_18_fix2_youtube_dom_web_components(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={
                "channel_description": None,
                "channel_url": "https://www.youtube.com/@samplecreator",
            }
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = """
        <yt-attributed-string id="description-container">
            For inquiries: component_email@samplecreator.com
        </yt-attributed-string>
        """
        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = YouTubeAboutDOMSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "component_email@samplecreator.com"
        assert "yt-attributed-string#description-container" in attempt.candidates[0].raw_snippet

    # 19. Phase 9 Fix 1: Link-in-bio static HTML contains no email -> Playwright fallback finds email
    def test_19_phase9_fix1_link_in_bio_static_no_email_playwright_fallback(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://linktr.ee/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "<html><body>Placeholder no mailto</body></html>"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        mock_pw = MagicMock()
        mock_pw.render_page_dom.return_value = ("<a href='mailto:pw_bio@samplecreator.com'>Email</a>", "Email")

        ctx = ctx.model_copy(update={"http_session": mock_sess, "playwright_resolver": mock_pw})
        adapter = LinkInBioSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "pw_bio@samplecreator.com"
        mock_pw.render_page_dom.assert_called_once_with("https://linktr.ee/samplecreator")

    # 20. Phase 9 Fix 1: Link-in-bio static HTML contains email -> Playwright NOT invoked
    def test_20_phase9_fix1_link_in_bio_static_has_email_playwright_not_invoked(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://linktr.ee/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "<a href='mailto:static_bio@samplecreator.com'>Email</a>"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        mock_pw = MagicMock()
        ctx = ctx.model_copy(update={"http_session": mock_sess, "playwright_resolver": mock_pw})
        adapter = LinkInBioSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "static_bio@samplecreator.com"
        mock_pw.render_page_dom.assert_not_called()

    # 21. Phase 9 Fix 1: Beacons dynamic DOM email extraction
    def test_21_phase9_fix1_beacons_dynamic_dom_extraction(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://beacons.ai/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "<html><body>Beacons JS hub</body></html>"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        mock_pw = MagicMock()
        mock_pw.render_page_dom.return_value = ("<div>Contact: beacons_email@samplecreator.com</div>", "Beacons Contact")

        ctx = ctx.model_copy(update={"http_session": mock_sess, "playwright_resolver": mock_pw})
        adapter = LinkInBioSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "beacons_email@samplecreator.com"

    # 22. Phase 9 Fix 1: Carrd dynamic DOM email extraction
    def test_22_phase9_fix1_carrd_dynamic_dom_extraction(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://carrd.co/samplecreator"]}
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "<html><body>Carrd JS hub</body></html>"

        mock_sess = MagicMock()
        mock_sess.get.return_value = mock_resp

        mock_pw = MagicMock()
        mock_pw.render_page_dom.return_value = ("<div>Contact: carrd_email@samplecreator.com</div>", "Carrd Contact")

        ctx = ctx.model_copy(update={"http_session": mock_sess, "playwright_resolver": mock_pw})
        adapter = LinkInBioSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "carrd_email@samplecreator.com"

    # 23. Phase 9 Fix 2: Creator website root has no email -> /contact subpage traversal finds email
    def test_23_phase9_fix2_creator_website_root_no_email_contact_subpage_traversal(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://samplecreator.com"]}
        )

        def sess_get_side_effect(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if url == "https://samplecreator.com":
                resp.text = "<html><body>Home without email <a href='/contact'>Contact</a></body></html>"
            elif "/contact" in url:
                resp.text = "<html><body>Reach out at: subpage_contact@samplecreator.com</body></html>"
            else:
                resp.text = "Page content"
            return resp

        mock_sess = MagicMock()
        mock_sess.get.side_effect = sess_get_side_effect

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = CreatorWebsiteSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "subpage_contact@samplecreator.com"

    # 24. Phase 9 Fix 2: Creator website /about subpage traversal
    def test_24_phase9_fix2_creator_website_about_traversal(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://samplecreator.com"]}
        )

        def sess_get_side_effect(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if url == "https://samplecreator.com":
                resp.text = "<html><body>Home without email</body></html>"
            elif "/about" in url:
                resp.text = "<html><body>About Us: about_subpage@samplecreator.com</body></html>"
            else:
                resp.text = "Page content"
            return resp

        mock_sess = MagicMock()
        mock_sess.get.side_effect = sess_get_side_effect

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = CreatorWebsiteSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "about_subpage@samplecreator.com"

    # 25. Phase 9 Fix 3: Specialized contact pages path prioritization
    def test_25_phase9_fix3_public_contact_pages_prioritization(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://samplecreator.com"]}
        )

        requested_urls = []

        def sess_get_side_effect(url, **kwargs):
            requested_urls.append(url)
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("/contact"):
                resp.text = "Contact: prioritized@samplecreator.com"
            else:
                resp.text = "Page content"
            return resp

        mock_sess = MagicMock()
        mock_sess.get.side_effect = sess_get_side_effect

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = PublicContactPagesSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "prioritized@samplecreator.com"
        assert requested_urls[0] == "https://samplecreator.com/contact"

    # 26. Phase 11 Fix F: Domain-aware info@ prefix allowed when matching creator domain
    def test_26_phase11_fix_f_creator_domain_info_prefix_allowed(self) -> None:
        from modules.email_discovery.validators import is_valid_creator_email_domain_aware
        assert is_valid_creator_email_domain_aware("info@rpstrength.com", creator_name="RP Strength", source_domain="rpstrength.com") is True

    # 27. Phase 11 Fix F: Unrelated info@ prefix rejected
    def test_27_phase11_fix_f_unrelated_info_prefix_rejected(self) -> None:
        from modules.email_discovery.validators import is_valid_creator_email_domain_aware
        assert is_valid_creator_email_domain_aware("info@example.com", creator_name="RP Strength", source_domain="youtube.com") is False
        assert is_valid_creator_email_domain_aware("info@gmail.com", creator_name="RP Strength", source_domain="youtube.com") is False

    # 28. Phase 11 Fix E: Canonical redirect domain allowed for same brand TLD variants
    def test_28_phase11_fix_e_canonical_redirect_domain_allowed(self) -> None:
        from modules.email_discovery.sources.creator_website import _is_same_creator_brand_domain
        assert _is_same_creator_brand_domain("https://fortelabs.co", "https://fortelabs.com/about") is True
        assert _is_same_creator_brand_domain("https://fortelabs.co", "https://unrelateddomain.com") is False

    # 29. Phase 11 Fix D: Contact URL trailing slash normalization
    def test_29_phase11_fix_d_contact_url_trailing_slash_normalization(self, empty_context: DiscoveryContext) -> None:
        ctx = empty_context.model_copy(
            update={"outbound_links": ["https://samplecreator.com/"]}
        )

        requested_urls = []

        def sess_get_side_effect(url, **kwargs):
            requested_urls.append(url)
            resp = MagicMock()
            resp.status_code = 200
            if "contact" in url:
                resp.text = "Contact: norm_email@samplecreator.com"
            else:
                resp.text = "Home page"
            return resp

        mock_sess = MagicMock()
        mock_sess.get.side_effect = sess_get_side_effect

        ctx = ctx.model_copy(update={"http_session": mock_sess})
        adapter = PublicContactPagesSource()
        attempt = adapter.discover(ctx)

        assert attempt.status == EmailDiscoveryStatus.EMAIL_FOUND
        assert attempt.candidates[0].email == "norm_email@samplecreator.com"


