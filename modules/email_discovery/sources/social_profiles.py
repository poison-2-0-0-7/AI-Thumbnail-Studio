"""
social_profiles.py
==================
Source 5: Public linked social profiles (Instagram, X/Twitter, Facebook, TikTok).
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


SOCIAL_DOMAINS = ["instagram.com", "twitter.com", "x.com", "facebook.com", "tiktok.com", "threads.net"]


class SocialProfilesSource(BaseSourceAdapter):
    """Inspects publicly linked social profile pages for bio emails."""

    source_type = SourceType.SOCIAL_PROFILES

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        social_urls = context.social_links

        if not social_urls:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                candidates=[],
                source_url=None,
                evidence="No linked public social profile URLs present in context",
            )

        sess = context.http_session or requests.Session()
        found_candidates: list[CandidateEmail] = []
        last_url: str | None = None

        for social_url in social_urls[:2]:
            last_url = social_url
            try:
                resp = sess.get(
                    social_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=self.timeout_seconds,
                )
                if resp.status_code == 200:
                    raw_emails = extract_candidate_emails(resp.text)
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
                                    source_url=social_url,
                                    evidence_type=EvidenceType.SOCIAL_BIO_TEXT,
                                    confidence=0.85,
                                    creator_match_reason=match_reason,
                                    raw_snippet=f"Social Bio ({social_url}): {email_str}",
                                )
                            )
                        break
            except Exception as exc:
                continue

        if found_candidates:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=found_candidates,
                source_url=last_url,
                evidence=f"Found {len(found_candidates)} email(s) on public social profile",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=last_url,
            evidence="No emails found on linked social profile pages",
        )
