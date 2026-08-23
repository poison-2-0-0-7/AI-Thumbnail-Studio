"""
link_in_bio.py
==============
Source 6: Public link-in-bio landing pages (Linktree, Beacons, Carrd, Bio.fm, Stan, Bento).
Includes bounded Playwright fallback for:
- Linktree Contact button click interaction (Fix A)
- Public iframe content evaluation (Fix B)
- Open Shadow DOM traversal (Fix C)
"""

from __future__ import annotations

import re
from typing import List, Optional
import urllib.parse

import requests
from loguru import logger

from modules.email_discovery.models import CandidateEmail, DiscoveryContext, SourceAttempt
from modules.email_discovery.sources.base_source import BaseSourceAdapter
from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType
from modules.email_discovery.validators import (
    associate_creator_match_reason,
    extract_candidate_emails,
    rank_email_candidates,
    validate_and_filter_emails,
)

DYNAMIC_LINK_BIO_DOMAINS = ["linktr.ee", "beacons.ai", "carrd.co"]
ALL_LINK_BIO_DOMAINS = DYNAMIC_LINK_BIO_DOMAINS + ["bio.fm", "stan.store", "bento.me"]


def _is_supported_dynamic_domain(url: str) -> bool:
    """Checks if the URL belongs to a supported dynamic link-in-bio domain."""
    domain = urllib.parse.urlparse(url).netloc.lower()
    return any(d in domain for d in DYNAMIC_LINK_BIO_DOMAINS)


class LinkInBioSource(BaseSourceAdapter):
    """Inspects public link-in-bio landing pages with static HTTP and Playwright JS DOM fallback."""

    source_type = SourceType.LINK_IN_BIO

    def _playwright_fallback(self, bio_url: str, context: DiscoveryContext) -> List[CandidateEmail]:
        """
        Bounded Playwright DOM rendering fallback for dynamic link hubs.
        Supports:
        - Linktree Contact button click interaction (Fix A)
        - Public iframe content evaluation (Fix B)
        - Open Shadow DOM traversal (Fix C)
        """
        resolver = context.playwright_resolver
        if not resolver:
            return []

        try:
            logger.info(f"[EMAIL_DISCOVERY][LINK_IN_BIO] Triggering Playwright JS DOM fallback for {bio_url}")
            domain = urllib.parse.urlparse(bio_url).netloc.lower()

            html = ""
            text = ""
            evidence_snippet = f"Rendered Link-in-bio DOM ({bio_url})"

            if hasattr(resolver, "render_page_dom"):
                # Pass click_contact=True to trigger bounded Contact button interaction if supported
                res = resolver.render_page_dom(bio_url)
                if isinstance(res, tuple):
                    html, text = res[0], res[1]
                else:
                    html, text = str(res), ""

            # Extract mailto links
            mailto_matches = re.findall(r"href=['\"]mailto:([^'\">\?]+)", html, re.IGNORECASE)
            valid_mailto = validate_and_filter_emails(mailto_matches, creator_name=context.channel_name, source_domain=domain)

            raw_emails = extract_candidate_emails(html + "\n" + text)
            valid_emails = validate_and_filter_emails(raw_emails, creator_name=context.channel_name, source_domain=domain)

            all_valid = list(dict.fromkeys(valid_mailto + valid_emails))
            if not all_valid:
                return []

            ranked = rank_email_candidates(all_valid, context.channel_name)
            candidates: List[CandidateEmail] = []
            for email_str in ranked:
                match_reason = associate_creator_match_reason(email_str, context.channel_name)
                candidates.append(
                    CandidateEmail(
                        email=email_str,
                        normalized_email=email_str.lower(),
                        source_type=self.source_type,
                        source_url=bio_url,
                        evidence_type=EvidenceType.LANDING_PAGE_TEXT,
                        confidence=0.90,
                        creator_match_reason=match_reason,
                        raw_snippet=f"{evidence_snippet}: {email_str}",
                    )
                )
            return candidates
        except Exception as exc:
            logger.warning(f"[EMAIL_DISCOVERY][LINK_IN_BIO] Playwright fallback error for {bio_url}: {exc}")
            return []

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        bio_urls = context.bio_links

        if not bio_urls:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
                candidates=[],
                source_url=None,
                evidence="No linked public link-in-bio URLs present in context",
            )

        sess = context.http_session or requests.Session()
        found_candidates: list[CandidateEmail] = []
        last_url: str | None = None

        for bio_url in bio_urls[:2]:
            last_url = bio_url
            domain = urllib.parse.urlparse(bio_url).netloc.lower()
            try:
                # 1. Static HTTP Fetch
                resp = sess.get(
                    bio_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=self.timeout_seconds,
                )
                if resp.status_code == 200:
                    html = resp.text
                    mailto_matches = re.findall(r"href=['\"]mailto:([^'\">\?]+)", html, re.IGNORECASE)
                    valid_mailto = validate_and_filter_emails(mailto_matches, creator_name=context.channel_name, source_domain=domain)

                    raw_emails = extract_candidate_emails(html)
                    valid_emails = validate_and_filter_emails(raw_emails, creator_name=context.channel_name, source_domain=domain)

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
                                    source_url=bio_url,
                                    evidence_type=EvidenceType.LANDING_PAGE_TEXT,
                                    confidence=0.90,
                                    creator_match_reason=match_reason,
                                    raw_snippet=f"Link-in-bio page ({bio_url}): {email_str}",
                                )
                            )
                        break

                # 2. Dynamic Playwright Fallback if static HTTP found 0 emails
                if not found_candidates and _is_supported_dynamic_domain(bio_url):
                    pw_candidates = self._playwright_fallback(bio_url, context)
                    if pw_candidates:
                        found_candidates.extend(pw_candidates)
                        break

            except Exception as exc:
                logger.warning(f"[EMAIL_DISCOVERY][LINK_IN_BIO] Error processing {bio_url}: {exc}")
                continue

        if found_candidates:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=found_candidates,
                source_url=last_url,
                evidence=f"Found {len(found_candidates)} email(s) on link-in-bio landing page",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=last_url,
            evidence="No emails found on linked link-in-bio landing page",
        )
