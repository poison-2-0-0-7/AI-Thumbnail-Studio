"""
video_description.py
====================
Source 3: Selected video public description text.
"""

from __future__ import annotations

from modules.email_discovery.models import CandidateEmail, DiscoveryContext, SourceAttempt
from modules.email_discovery.sources.base_source import BaseSourceAdapter
from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType
from modules.email_discovery.validators import (
    associate_creator_match_reason,
    extract_candidate_emails,
    rank_email_candidates,
    validate_and_filter_emails,
)


class VideoDescriptionSource(BaseSourceAdapter):
    """Extracts business contact emails from candidate video description."""

    source_type = SourceType.VIDEO_DESCRIPTION

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        desc = context.video_description
        if not desc:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                candidates=[],
                source_url=context.video_url,
                evidence="Video description text is empty or missing",
            )

        raw_extracted = extract_candidate_emails(desc)
        valid_emails = validate_and_filter_emails(raw_extracted, creator_name=context.channel_name)

        if valid_emails:
            ranked = rank_email_candidates(valid_emails, context.channel_name)
            candidates = []
            for email_str in ranked:
                match_reason = associate_creator_match_reason(email_str, context.channel_name)
                candidates.append(
                    CandidateEmail(
                        email=email_str,
                        normalized_email=email_str.lower(),
                        source_type=self.source_type,
                        source_url=context.video_url,
                        evidence_type=EvidenceType.VIDEO_DESCRIPTION_TEXT,
                        confidence=0.85,
                        creator_match_reason=match_reason,
                        raw_snippet=f"Video Description: {email_str}",
                    )
                )

            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=candidates,
                source_url=context.video_url,
                evidence=f"Found {len(candidates)} email(s) in video description",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=context.video_url,
            evidence="No email pattern in video description text",
        )
