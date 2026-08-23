"""
agency_pages.py
===============
Source 10: Public agency/management/talent roster pages.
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

AGENCY_KEYWORDS = ["agency", "management", "talent", "representation", "partner", "media", "creators"]


class AgencyPagesSource(BaseSourceAdapter):
    """Inspects public agency/management pages linked by the creator."""

    source_type = SourceType.AGENCY_PAGES

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        agency_urls = context.agency_links

        if not agency_urls:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                candidates=[],
                source_url=None,
                evidence="No agency/management URL found in context outbound links",
            )

        sess = context.http_session or requests.Session()
        found_candidates: list[CandidateEmail] = []
        last_url: str | None = None

        for agency_url in agency_urls[:2]:
            last_url = agency_url
            try:
                resp = sess.get(
                    agency_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=self.timeout_seconds,
                )
                if resp.status_code == 200:
                    html = resp.text
                    raw_emails = extract_candidate_emails(html)
                    valid_emails = validate_and_filter_emails(raw_emails)

                    if valid_emails:
                        ranked = rank_email_candidates(valid_emails, context.channel_name)
                        for email_str in ranked:
                            match_reason = associate_creator_match_reason(email_str, context.channel_name)
                            found_candidates.append(
                                CandidateEmail(
                                    email=email_str,
                                    normalized_email=email_str.lower(),
                                    source_type=self.source_type,
                                    source_url=agency_url,
                                    evidence_type=EvidenceType.AGENCY_DIRECTORY_TEXT,
                                    confidence=0.80,
                                    creator_match_reason=match_reason,
                                    raw_snippet=f"Agency directory ({agency_url}): {email_str}",
                                )
                            )
                        break
            except Exception:
                continue

        if found_candidates:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=found_candidates,
                source_url=last_url,
                evidence=f"Found {len(found_candidates)} email(s) on agency page",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=last_url,
            evidence="No emails found on public agency page",
        )
