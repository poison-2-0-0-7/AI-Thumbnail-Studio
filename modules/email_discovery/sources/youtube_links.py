"""
youtube_links.py
================
Source 4: Public outbound links exposed by YouTube channel or video.
"""

from __future__ import annotations

import re
import requests

from modules.email_discovery.models import CandidateEmail, DiscoveryContext, SourceAttempt
from modules.email_discovery.sources.base_source import BaseSourceAdapter
from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType
from modules.email_discovery.validators import (
    associate_creator_match_reason,
    extract_candidate_emails,
    rank_email_candidates,
    validate_and_filter_emails,
)


class YouTubeLinksSource(BaseSourceAdapter):
    """Parses public outbound links exposed in YouTube channel metadata / description for emails."""

    source_type = SourceType.YOUTUBE_LINKS

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        links = list(context.outbound_links)

        # Extract mailto or plain emails embedded in outbound link URLs
        emails_from_links: list[str] = []

        for link in links:
            if "mailto:" in link.lower():
                raw = re.sub(r"^.*mailto:", "", link, flags=re.IGNORECASE).split("?")[0]
                emails_from_links.append(raw)
            else:
                extracted = extract_candidate_emails(link)
                emails_from_links.extend(extracted)

        valid_emails = validate_and_filter_emails(emails_from_links)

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
                        source_url=context.channel_url,
                        evidence_type=EvidenceType.OUTBOUND_LINK_METADATA,
                        confidence=0.85,
                        creator_match_reason=match_reason,
                        raw_snippet=f"Outbound Link URL: {email_str}",
                    )
                )

            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=candidates,
                source_url=context.channel_url,
                evidence=f"Found {len(candidates)} email(s) in YouTube outbound links",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=context.channel_url,
            evidence="No emails found directly embedded in YouTube outbound link URLs",
        )
