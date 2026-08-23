"""
test_module0_step5.py
======================

Focused Pytest unit test suite for Module 0 Step 5:
- Creator Evaluation (CreatorEvaluator)
- Public Email Finder (PublicEmailFinder)
- Opportunity Scorer (ProspectScorer)

Coverage:
1. Creator scale score, video performance velocity, and recency activity evaluation.
2. Public email extraction from channel about, video description, website HTML, and junk email rejection.
3. No-email-guessing enforcement.
4. Opportunity scoring weighted formula, qualification decision thresholds, and rejection reasons.
5. Failed thumbnail evaluation contract handling (success=False produces clean rejection with zero fake scores).
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.models import (
    CandidateVideo,
    CreatorContact,
    ProspectRecord,
    ThumbnailWeaknessAnalysis,
)
from modules.module_0.creator_eval import (
    CreatorEvaluationResult,
    CreatorEvaluator,
)
from modules.module_0.email_find import PublicEmailFinder, is_valid_creator_email
from modules.module_0.scoring import ProspectScorer
from modules.module_0.thumb_eval import ThumbnailEvaluationResult


class TestCreatorEvaluator:
    """Unit tests for CreatorEvaluator metrics and scoring."""

    @pytest.fixture
    def sample_candidate(self) -> CandidateVideo:
        return CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Shopping Bill Shock",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthivlogs",
            published_at="2026-08-01T12:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
            view_count=25000,
            subscriber_count=50000,
        )

    def test_01_creator_evaluation_ideal_target(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """1. Verify candidate in ideal 50,000 sub scale receives high creator_score."""
        evaluator = CreatorEvaluator()
        res = evaluator.evaluate_creator(sample_candidate)

        assert isinstance(res, CreatorEvaluationResult)
        assert res.creator_score >= 90.0
        assert res.video_performance_score == 100.0  # 25k views / 50k subs = 0.50 ratio
        assert res.is_active is True

    def test_02_video_performance_velocity_scaling(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """2. Verify video performance score scales with view-to-sub ratio."""
        evaluator = CreatorEvaluator()
        low_views_cand = sample_candidate.model_copy(update={"view_count": 1000})  # 1k / 50k = 0.02
        res = evaluator.evaluate_creator(low_views_cand)

        assert res.video_performance_score < 30.0


class TestPublicEmailFinder:
    """Unit tests for PublicEmailFinder and no-email-guessing rule."""

    @pytest.fixture
    def sample_candidate(self) -> CandidateVideo:
        return CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Shopping Bill Shock",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthivlogs",
            published_at="2026-08-01T12:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
            description="For business inquiries: spurthiravi9199@gmail.com. Thanks for watching!",
        )

    def test_03_email_validation_filters_junk_and_system(self) -> None:
        """3. Verify is_valid_creator_email filters platform/system emails."""
        assert is_valid_creator_email("spurthiravi9199@gmail.com") is True
        assert is_valid_creator_email("support@youtube.com") is False
        assert is_valid_creator_email("privacy@google.com") is False
        assert is_valid_creator_email("image.png") is False
        assert is_valid_creator_email("") is False

    def test_04_find_email_in_youtube_business_email(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """4. Verify email finder extracts verified business email from YouTube About."""
        from modules.module_0.email_find import YouTubeBusinessEmailResult, YouTubeBusinessEmailStatus
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
            contact=CreatorContact(
                email="spurthiravi9199@gmail.com",
                source="youtube_business_email",
                confidence_score=0.95,
                raw_snippet="YouTube About business email: spurthiravi9199@gmail.com",
            ),
        )

        finder = PublicEmailFinder(resolver=mock_resolver)
        contact = finder.find_public_email(sample_candidate)

        assert contact.email == "spurthiravi9199@gmail.com"
        assert contact.source == "youtube_business_email"
        assert contact.confidence_score == 0.95
        assert "spurthiravi9199@gmail.com" in (contact.raw_snippet or "")

    def test_05_video_description_email_is_used_as_fallback(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """5. Verify email finder extracts video description email when About button is unavailable."""
        from modules.module_0.email_find import YouTubeBusinessEmailResult, YouTubeBusinessEmailStatus
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
        )

        finder = PublicEmailFinder(resolver=mock_resolver)
        with patch.object(finder, "_check_channel_about_text_and_links", return_value=(None, [])):
            contact = finder.find_public_email(sample_candidate)

        assert contact.email == "spurthiravi9199@gmail.com"
        assert contact.source == "youtube_video_description"
        assert contact.confidence_score == 0.85

    def test_06_creator_website_email_is_not_used(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """6. Verify email finder does not scrape external websites."""
        from modules.module_0.email_find import YouTubeBusinessEmailResult, YouTubeBusinessEmailStatus
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
        )

        cand = sample_candidate.model_copy(
            update={"description": "Visit my site: https://spurthistudio.com"}
        )
        finder = PublicEmailFinder(resolver=mock_resolver)
        contact = finder.find_public_email(cand)

        assert contact.email is None
        assert contact.source == "none"

    def test_07_no_email_found_returns_clean_zero_contact(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """7. Verify no public email returns clean CreatorContact with email=None, confidence=0.0."""
        from modules.module_0.email_find import YouTubeBusinessEmailResult, YouTubeBusinessEmailStatus
        mock_resolver = MagicMock()
        mock_resolver.resolve_business_email.return_value = YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            contact=None,
        )

        cand_clean = sample_candidate.model_copy(update={"description": "Great video!"})
        finder = PublicEmailFinder(resolver=mock_resolver)
        contact = finder.find_public_email(cand_clean)

        assert contact.email is None
        assert contact.source == "none"
        assert contact.confidence_score == 0.0


class TestProspectScorer:
    """Unit tests for ProspectScorer formula, qualification thresholds, and error handling."""

    @pytest.fixture
    def sample_candidate(self) -> CandidateVideo:
        return CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Shopping Bill Shock",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthivlogs",
            published_at="2026-08-01T12:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
            view_count=25000,
            subscriber_count=50000,
        )

    @pytest.fixture
    def valid_thumb_result(self) -> ThumbnailEvaluationResult:
        analysis = ThumbnailWeaknessAnalysis(
            composition_score=3.5,
            subject_clarity_score=4.0,
            face_expression_score=2.5,
            background_clutter_score=3.0,
            text_legibility_score=3.0,
            contrast_score=4.0,
            identified_weaknesses=["cluttered_background"],
            redesign_potential_score=85.0,
            estimated_ctr_lift_pct=18.0,
            pipeline_compatibility=True,
            evaluation_reasoning="Strong redesign opportunity",
        )
        return ThumbnailEvaluationResult(success=True, analysis=analysis, error_message=None)

    @pytest.fixture
    def valid_creator_eval(self) -> CreatorEvaluationResult:
        return CreatorEvaluationResult(
            creator_score=90.0,
            video_performance_score=100.0,
            is_active=True,
            reasoning="Active creator in target scale",
        )

    @pytest.fixture
    def valid_contact(self) -> CreatorContact:
        return CreatorContact(
            email="spurthiravi9199@gmail.com",
            source="video_description",
            confidence_score=0.90,
        )

    def test_08_qualified_prospect_scoring(
        self,
        sample_candidate: CandidateVideo,
        valid_thumb_result: ThumbnailEvaluationResult,
        valid_creator_eval: CreatorEvaluationResult,
        valid_contact: CreatorContact,
    ) -> None:
        """8. Verify high-quality candidate produces QUALIFIED ProspectRecord with exact formula."""
        scorer = ProspectScorer(
            min_opportunity_score=70.0,
            min_redesign_potential=65.0,
            min_email_confidence=0.70,
        )
        record = scorer.score_prospect(
            candidate=sample_candidate,
            thumb_eval_result=valid_thumb_result,
            creator_eval=valid_creator_eval,
            contact=valid_contact,
        )

        # Formula: 0.40*85.0 + 0.25*90.0 + 0.20*90.0 + 0.15*100.0 = 34 + 22.5 + 18 + 15 = 89.5
        assert isinstance(record, ProspectRecord)
        assert record.opportunity_score == 89.5
        assert record.qualification_status == "QUALIFIED"
        assert record.rejection_reason is None

    def test_09_rejection_on_missing_email(
        self,
        sample_candidate: CandidateVideo,
        valid_thumb_result: ThumbnailEvaluationResult,
        valid_creator_eval: CreatorEvaluationResult,
    ) -> None:
        """9. Verify candidate without email is rejected with REJECTED_NO_EMAIL."""
        no_email_contact = CreatorContact(email=None, source="none", confidence_score=0.0)
        scorer = ProspectScorer()
        record = scorer.score_prospect(
            candidate=sample_candidate,
            thumb_eval_result=valid_thumb_result,
            creator_eval=valid_creator_eval,
            contact=no_email_contact,
        )

        assert record.qualification_status == "REJECTED_NO_EMAIL"
        assert "No valid public creator email" in record.rejection_reason

    def test_10_rejection_on_low_redesign_potential(
        self,
        sample_candidate: CandidateVideo,
        valid_creator_eval: CreatorEvaluationResult,
        valid_contact: CreatorContact,
    ) -> None:
        """10. Verify candidate with redesign potential < 65.0 is rejected."""
        weak_analysis = ThumbnailWeaknessAnalysis(
            composition_score=8.0,
            subject_clarity_score=8.0,
            face_expression_score=8.0,
            background_clutter_score=8.0,
            text_legibility_score=8.0,
            contrast_score=8.0,
            redesign_potential_score=40.0,  # Below min 65.0
            evaluation_reasoning="Already strong thumbnail",
        )
        weak_thumb_result = ThumbnailEvaluationResult(success=True, analysis=weak_analysis)

        scorer = ProspectScorer()
        record = scorer.score_prospect(
            candidate=sample_candidate,
            thumb_eval_result=weak_thumb_result,
            creator_eval=valid_creator_eval,
            contact=valid_contact,
        )

        assert record.qualification_status == "REJECTED_WEAK_OPPORTUNITY"
        assert "Redesign potential score insufficient" in record.rejection_reason

    def test_11_failed_thumbnail_eval_result_produces_clean_rejection(
        self,
        sample_candidate: CandidateVideo,
        valid_creator_eval: CreatorEvaluationResult,
        valid_contact: CreatorContact,
    ) -> None:
        """11. Verify failed ThumbnailEvaluationResult (success=False, analysis=None) is rejected with zero fake scores."""
        failed_thumb_result = ThumbnailEvaluationResult(
            success=False,
            analysis=None,
            error_message="Image file corrupt",
        )

        scorer = ProspectScorer()
        record = scorer.score_prospect(
            candidate=sample_candidate,
            thumb_eval_result=failed_thumb_result,
            creator_eval=valid_creator_eval,
            contact=valid_contact,
        )

        assert record.opportunity_score == 0.0
        assert record.thumbnail_analysis is None
        assert record.qualification_status == "REJECTED_WEAK_OPPORTUNITY"
        assert "Thumbnail evaluation failed" in record.rejection_reason
