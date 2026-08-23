"""
public_profiles.py
==================
Source 9: Public professional/portfolio pages (LinkedIn, GitHub, Behance, portfolio sites).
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

PROFESSIONAL_DOMAINS = ["linkedin.com", "github.com", "behance.net", "dribbble.com", "artstation.com"]


class PublicProfilesSource(BaseSourceAdapter):
    """Inspects public professional/portfolio pages for public emails."""

    source_type = SourceType.PUBLIC_PROFILES

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        prof_urls = context.portfolio_links

        if not prof_urls:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                candidates=[],
                source_url=None,
                evidence="No professional profile URL found in context outbound links",
            )

        sess = context.http_session or requests.Session()
        found_candidates: list[CandidateEmail] = []
        last_url: str | None = None

        for prof_url in prof_urls[:2]:
            last_url = prof_url
            try:
                resp = sess.get(
                    prof_url,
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
                                    source_url=prof_url,
                                    evidence_type=EvidenceType.PORTFOLIO_PAGE_TEXT,
                                    confidence=0.80,
                                    creator_match_reason=match_reason,
                                    raw_snippet=f"Professional Profile ({prof_url}): {email_str}",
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
                evidence=f"Found {len(found_candidates)} email(s) on public professional profile",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=last_url,
            evidence="No emails found on public professional profile page",
        )
