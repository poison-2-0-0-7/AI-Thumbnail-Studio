"""
public_contact_pages.py
=======================
Source 8: Specialized contact/business endpoints (/contact, /contact-us, /business, /booking, /work-with-me, /press, /media).
"""

from __future__ import annotations

import re
from typing import List
import urllib.parse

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

DETERMINISTIC_CONTACT_PATHS = [
    "/contact",
    "/contact-us",
    "/business",
    "/booking",
    "/work-with-me",
    "/press",
    "/media",
]


class PublicContactPagesSource(BaseSourceAdapter):
    """Inspects specialized contact/business subpage endpoints for public emails."""

    source_type = SourceType.PUBLIC_CONTACT_PAGES

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        website_urls = context.website_links

        if not website_urls:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                candidates=[],
                source_url=None,
                evidence="No creator website URL found in context outbound links",
            )

        base_url = website_urls[0].rstrip("/")
        subpage_urls = [f"{base_url}{path}" for path in DETERMINISTIC_CONTACT_PATHS]

        sess = context.http_session or requests.Session()
        found_candidates: List[CandidateEmail] = []
        last_url: str | None = None

        for sub_url in subpage_urls:
            last_url = sub_url
            try:
                resp = sess.get(
                    sub_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=min(4.0, self.timeout_seconds),
                )
                if resp.status_code == 200:
                    html = resp.text
                    mailto_matches = re.findall(r"href=['\"]mailto:([^'\">\?]+)", html, re.IGNORECASE)
                    valid_mailto = validate_and_filter_emails(mailto_matches)

                    raw_emails = extract_candidate_emails(html)
                    valid_emails = validate_and_filter_emails(raw_emails)

                    all_valid = list(dict.fromkeys(valid_mailto + valid_emails))

                    if all_valid:
                        ranked = rank_email_candidates(all_valid, context.channel_name)
                        for email_str in ranked:
                            match_reason = associate_creator_match_reason(email_str, context.channel_name)
                            found_candidates.append(
                                CandidateEmail(
                                    email=email_str,
                                    normalized_email=email_str.lower(),
                                    source_type=self.source_type,
                                    source_url=sub_url,
                                    evidence_type=EvidenceType.PUBLIC_CONTACT_PAGE,
                                    confidence=0.85,
                                    creator_match_reason=match_reason,
                                    raw_snippet=f"Contact subpage ({sub_url}): {email_str}",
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
                evidence=f"Found {len(found_candidates)} email(s) on specialized contact subpage",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=last_url,
            evidence="No emails found on specialized website contact subpages",
        )
