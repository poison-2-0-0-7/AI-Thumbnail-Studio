"""
creator_website.py
==================
Source 7: Creator's own website with bounded contact/about subpage traversal,
URL normalization, and canonical redirect domain matching.
"""

from __future__ import annotations

import re
from typing import List, Set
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

BOUNDED_SUBPAGE_PATHS = [
    "/contact",
    "/contact/",
    "/contact-us",
    "/about",
    "/about/",
    "/booking",
    "/business",
    "/work-with-me",
    "/press",
]
SUBPAGE_KEYWORDS = ["contact", "about", "booking", "business", "work-with-me", "press"]
MAX_SUBPAGE_LIMIT = 6


def _is_same_creator_brand_domain(original_url: str, target_url: str) -> bool:
    """
    Checks if target URL shares the same creator domain or canonical TLD redirect alias
    (e.g., fortelabs.co -> fortelabs.com).
    """
    orig_dom = urllib.parse.urlparse(original_url).netloc.lower().replace("www.", "")
    target_dom = urllib.parse.urlparse(target_url).netloc.lower().replace("www.", "")

    if orig_dom == target_dom:
        return True

    # Check root brand name match (e.g. fortelabs.co vs fortelabs.com)
    orig_brand = orig_dom.split(".")[0]
    target_brand = target_dom.split(".")[0]

    return bool(orig_brand and target_brand and orig_brand == target_brand and len(orig_brand) >= 4)


def _extract_same_domain_contact_links(html: str, base_url: str) -> List[str]:
    """Extracts internal contact links from homepage HTML that share the same creator brand domain."""
    hrefs = re.findall(r"href=['\"]([^'\">]+)", html, re.IGNORECASE)
    discovered: List[str] = []

    for href in hrefs:
        full_url = urllib.parse.urljoin(base_url, href)
        if _is_same_creator_brand_domain(base_url, full_url):
            path_lower = urllib.parse.urlparse(full_url).path.lower()
            if any(kw in path_lower for kw in SUBPAGE_KEYWORDS):
                norm_url = full_url.rstrip("/")
                if norm_url not in discovered and norm_url != base_url.rstrip("/"):
                    discovered.append(full_url)
    return discovered


class CreatorWebsiteSource(BaseSourceAdapter):
    """Inspects creator website homepage and bounded subpages for public emails."""

    source_type = SourceType.CREATOR_WEBSITE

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

        sess = context.http_session or requests.Session()
        found_candidates: List[CandidateEmail] = []
        target_site = website_urls[0]
        target_domain = urllib.parse.urlparse(target_site).netloc.lower()

        visited_urls: Set[str] = set()

        # 1. First inspect root homepage URL
        visited_urls.add(target_site.rstrip("/"))
        homepage_html: str = ""

        try:
            resp = sess.get(
                target_site,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                timeout=self.timeout_seconds,
                allow_redirects=True,
            )
            if resp.status_code == 200:
                final_url = resp.url
                # Allow canonical redirect if same creator brand domain
                if _is_same_creator_brand_domain(target_site, final_url):
                    target_site = final_url

                homepage_html = resp.text
                mailto_matches = re.findall(r"href=['\"]mailto:([^'\">\?]+)", homepage_html, re.IGNORECASE)
                valid_mailto = validate_and_filter_emails(mailto_matches, creator_name=context.channel_name, source_domain=target_domain)

                raw_emails = extract_candidate_emails(homepage_html)
                valid_emails = validate_and_filter_emails(raw_emails, creator_name=context.channel_name, source_domain=target_domain)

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
                                source_url=target_site,
                                evidence_type=EvidenceType.PUBLIC_RENDERED_TEXT,
                                confidence=0.85,
                                creator_match_reason=match_reason,
                                raw_snippet=f"Creator website homepage ({target_site}): {email_str}",
                            )
                        )
        except Exception as exc:
            logger.warning(f"[EMAIL_DISCOVERY][CREATOR_WEBSITE] Error fetching homepage {target_site}: {exc}")

        if found_candidates:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=found_candidates,
                source_url=target_site,
                evidence=f"Found {len(found_candidates)} email(s) on creator website homepage",
            )

        # 2. Bounded Subpage Traversal if homepage produced 0 emails
        discovered_internal = _extract_same_domain_contact_links(homepage_html, target_site) if homepage_html else []
        fallback_urls = [urllib.parse.urljoin(target_site, path) for path in BOUNDED_SUBPAGE_PATHS]

        subpages_to_attempt: List[str] = []
        for url in discovered_internal + fallback_urls:
            norm_url = url.rstrip("/")
            if norm_url not in visited_urls and norm_url not in [u.rstrip("/") for u in subpages_to_attempt]:
                subpages_to_attempt.append(url)
            if len(subpages_to_attempt) >= MAX_SUBPAGE_LIMIT:
                break

        last_sub_url: str = target_site

        for sub_url in subpages_to_attempt:
            visited_urls.add(sub_url.rstrip("/"))
            last_sub_url = sub_url
            try:
                sub_resp = sess.get(
                    sub_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=min(4.0, self.timeout_seconds),
                    allow_redirects=True,
                )
                if sub_resp.status_code == 200:
                    sub_html = sub_resp.text
                    mailto_matches = re.findall(r"href=['\"]mailto:([^'\">\?]+)", sub_html, re.IGNORECASE)
                    valid_mailto = validate_and_filter_emails(mailto_matches, creator_name=context.channel_name, source_domain=target_domain)

                    raw_emails = extract_candidate_emails(sub_html)
                    valid_emails = validate_and_filter_emails(raw_emails, creator_name=context.channel_name, source_domain=target_domain)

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
                                    raw_snippet=f"Creator website subpage ({sub_url}): {email_str}",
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
                source_url=last_sub_url,
                evidence=f"Found {len(found_candidates)} email(s) on creator website subpage ({last_sub_url})",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=target_site,
            evidence="No emails found on creator website homepage or bounded subpages",
        )
