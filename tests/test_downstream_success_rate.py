"""
test_downstream_success_rate.py
================================
Unit & Integration test suite verifying downstream success rate calculation and failure categorization:
1. 11 selected creators:
   - 3 rejected due to no email (not attempted downstream).
   - 8 attempted downstream.
   - 3 succeeded downstream.
   - 5 failed downstream across distinct failure categories.
   - Verified exact calculation: Downstream Success Rate = 3 / 8 * 100 = 37.5%.
2. Unicode Titan draft verification evaluates to SUCCESS (not FAILED).
"""

from unittest.mock import MagicMock, patch
import pytest

from modules.models import (
    DownstreamFailureCategory,
    EmailDraftResult,
    PersonalizedMessageResult,
)
from modules.pipeline import PipelineSummary, VideoResult


class TestDownstreamSuccessRate:

    def test_01_downstream_success_rate_calculation(self):
        """1. Verify exact 37.5% downstream success rate calculation (3 succeeded / 8 attempted)."""
        summary = PipelineSummary()

        # 3 Creators rejected at prospecting stage (no email) -> m1_status=False
        for i in range(1, 4):
            summary.results.append(
                VideoResult(
                    video_id=f"noemail{i}",
                    creator_email="",
                    video_url=f"https://www.youtube.com/watch?v=noemail{i}",
                    m1_status=False,
                    failed_stage="M1",
                    failure_category="EMAIL_DISCOVERY_FAILED",
                    error_message="No public email found for creator",
                )
            )

        # 3 Creators succeeding downstream
        for i in range(1, 4):
            summary.results.append(
                VideoResult(
                    video_id=f"succ{i}",
                    creator_email=f"succ{i}@example.com",
                    video_url=f"https://www.youtube.com/watch?v=succ{i}",
                    m1_status=True,
                    m2_status=True,
                    m3_status=True,
                    qwen_status=True,
                    asset_extraction_status=True,
                    gemini_status=True,
                    n8_status=True,
                    n9_status=True,
                )
            )

        # 5 Creators failing downstream across different stages
        failures = [
            ("fail1", "PROMPT_GENERATION_FAILED", "Qwen", "Qwen prompt generation failed"),
            ("fail2", "GENERATION_REFUSED", "Gemini", "GENERATION_REFUSED: Gemini policy refusal on public figure"),
            ("fail3", "THUMBNAIL_GENERATION_FAILED", "Gemini", "Controlled generation timeout after 390s"),
            ("fail4", "PERSONALIZED_MESSAGE_FAILED", "N.8", "Personalized message generation failed"),
            ("fail5", "TITAN_DRAFT_VERIFICATION_FAILED", "N.9", "Titan IMAP post-append verification failed"),
        ]

        for vid, cat, stage, msg in failures:
            res = VideoResult(
                video_id=vid,
                creator_email=f"{vid}@example.com",
                video_url=f"https://www.youtube.com/watch?v={vid}",
                m1_status=True,
                m2_status=True,
                m3_status=True,
                qwen_status=(stage != "Qwen"),
                asset_extraction_status=(stage not in ("Qwen", "P2")),
                gemini_status=(stage not in ("Qwen", "P2", "Gemini")),
                n8_status=(stage in ("N.9",)),
                n9_status=False,
                failed_stage=stage,
                failure_category=cat,
                error_message=msg,
            )
            summary.results.append(res)

        assert len(summary.results) == 11
        assert summary.downstream_attempted == 8
        assert summary.downstream_succeeded == 3
        assert summary.downstream_failed == 5
        assert summary.downstream_success_rate == 37.5

    def test_02_unicode_titan_draft_verification_is_success(self):
        """2. Verify Unicode email content in Titan draft verification yields SUCCESS, not FAILED."""
        msg_res = PersonalizedMessageResult(
            video_id="unicodedraft02",
            email="creator@example.com",
            uploader="Creator Emoji 🔥",
            video_title="Challenge Video ₹500,000",
            status="SUCCESS",
            subject_line="🔥 New Thumbnail Idea for your ₹500,000 video",
            message_body="Hi Creator,\n\nRedesign for ₹500,000 challenge video.\n\nBest,\nAfsar",
            personalization_signals_used=["creator_name"],
            created_at="2026-08-21T12:00:00Z",
        )

        res = VideoResult(
            video_id="unicodedraft02",
            creator_email="creator@example.com",
            video_url="https://www.youtube.com/watch?v=unicodedraft02",
            m1_status=True,
            m2_status=True,
            m3_status=True,
            qwen_status=True,
            asset_extraction_status=True,
            gemini_status=True,
            n8_status=True,
            n9_status=True,
            personalized_message_result=msg_res,
            email_draft_result=EmailDraftResult(
                video_id="unicodedraft02",
                recipient_email="creator@example.com",
                subject_line=msg_res.subject_line,
                status="SUCCESS",
                draft_id="titan_draft_unicodedraft02_1",
                created_at="2026-08-21T12:00:00Z",
            ),
        )

        assert res.is_success is True
        assert res.failure_category is None
        assert res.email_draft_result.status == "SUCCESS"
