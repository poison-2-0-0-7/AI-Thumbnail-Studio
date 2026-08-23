"""
youtube_about_dom.py
====================
Source 1: YouTube channel About page public rendered DOM.
"""

from __future__ import annotations

import re
import requests
from bs4 import BeautifulSoup

from modules.email_discovery.models import CandidateEmail, DiscoveryContext, SourceAttempt
from modules.email_discovery.sources.base_source import BaseSourceAdapter
from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType
from modules.email_discovery.validators import (
    associate_creator_match_reason,
    extract_candidate_emails,
    rank_email_candidates,
    validate_and_filter_emails,
)


COMPONENT_SELECTORS = [
    ("yt-attributed-string#description-container", r'<yt-attributed-string[^>]*id=["\']description-container["\'][^>]*>(.*?)</yt-attributed-string>'),
    ("ytd-channel-tagline-renderer", r'<ytd-channel-tagline-renderer[^>]*>(.*?)</ytd-channel-tagline-renderer>'),
    ("#about-container", r'<div[^>]*id=["\']about-container["\'][^>]*>(.*?)</div>'),
    ("mailto href", r'href=["\']mailto:([^"\'>\?]+)'),
]


class YouTubeAboutDOMSource(BaseSourceAdapter):
    """Inspects publicly rendered DOM text and web components of YouTube channel About page."""

    source_type = SourceType.YOUTUBE_ABOUT_DOM

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        text_snippets: list[tuple[str, str]] = []

        if context.channel_description:
            text_snippets.append(("context.channel_description", context.channel_description))

        channel_url = context.channel_url
        if not channel_url and context.channel_id:
            channel_url = f"https://www.youtube.com/channel/{context.channel_id}"

        target_url = f"{channel_url.rstrip('/')}/about" if channel_url else None

        if target_url:
            sess = context.http_session or requests.Session()
            try:
                resp = sess.get(
                    target_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=self.timeout_seconds,
                )
                if resp.status_code == 200:
                    html_content = resp.text

                    # Parse web components specifically first to preserve tag-level evidence
                    for tag_name, pattern in COMPONENT_SELECTORS:
                        matches = re.findall(pattern, html_content, re.DOTALL | re.IGNORECASE)
                        for snippet in matches:
                            text_snippets.append((tag_name, snippet))

                    # Fallback to general DOM body text
                    text_snippets.append(("document.body", html_content))
            except Exception:
                pass

        candidates: list[CandidateEmail] = []
        seen_emails: set[str] = set()

        for element_name, raw_text in text_snippets:
            if element_name == "mailto href":
                raw_extracted = [raw_text]
            else:
                raw_extracted = extract_candidate_emails(raw_text)

            valid_emails = validate_and_filter_emails(raw_extracted, creator_name=context.channel_name)

            if valid_emails:
                ranked = rank_email_candidates(valid_emails, context.channel_name)
                for email_str in ranked:
                    if email_str not in seen_emails:
                        seen_emails.add(email_str)
                        match_reason = associate_creator_match_reason(email_str, context.channel_name)
                        candidates.append(
                            CandidateEmail(
                                email=email_str,
                                normalized_email=email_str.lower(),
                                source_type=self.source_type,
                                source_url=target_url or context.channel_url,
                                evidence_type=EvidenceType.PUBLIC_RENDERED_TEXT,
                                confidence=0.90,
                                creator_match_reason=match_reason,
                                raw_snippet=f"Rendered DOM [{element_name}]: {email_str}",
                            )
                        )

        if candidates:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=candidates,
                source_url=target_url,
                evidence=f"Found {len(candidates)} email(s) in public About DOM ({candidates[0].raw_snippet})",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=target_url,
            evidence="No email exposed in public About DOM text or web components",
        )
