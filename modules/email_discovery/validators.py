"""
validators.py
=============
Validation, normalization, domain/prefix rejection, creator association,
and domain-aware validation for email candidates.
"""

from __future__ import annotations

import re
from typing import List, Optional
import urllib.parse

from modules.module_0.email_find.public_email_finder import (
    DISALLOWED_EMAIL_DOMAINS,
    DISALLOWED_EMAIL_PREFIXES,
    EMAIL_EXTRACT_REGEX,
    is_valid_creator_email as base_is_valid_creator_email,
    rank_email_candidates,
)


def normalize_email(email_str: str) -> str:
    """Clean and normalize email address string."""
    if not email_str:
        return ""
    return email_str.strip().lower()


def extract_candidate_emails(text: str) -> List[str]:
    """Extract raw email candidates matching pattern from text."""
    if not text:
        return []
    matches = EMAIL_EXTRACT_REGEX.findall(text)
    return list(dict.fromkeys([m.strip() for m in matches if m]))


def is_valid_creator_email_domain_aware(
    email_str: str,
    creator_name: Optional[str] = None,
    source_domain: Optional[str] = None,
) -> bool:
    """
    Domain-aware email validator.
    Allows 'info@' prefixes ONLY when the domain is strongly associated with the
    creator's brand name or matches the source domain (e.g. info@rpstrength.com).
    Rejects generic/unrelated info@ addresses (e.g. info@example.com, info@gmail.com).
    """
    if not email_str or not isinstance(email_str, str):
        return False

    clean_email = email_str.strip().lower()
    if "@" not in clean_email:
        return False

    prefix, domain = clean_email.split("@", 1)

    # Generic disallowed domain check
    if domain in DISALLOWED_EMAIL_DOMAINS or any(domain.endswith("." + d) for d in DISALLOWED_EMAIL_DOMAINS):
        return False

    # Domain-aware exception for 'info' prefix
    if prefix in DISALLOWED_EMAIL_PREFIXES:
        if prefix == "info":
            # Check strong creator association
            is_associated = False
            if source_domain and (source_domain in domain or domain in source_domain):
                is_associated = True
            elif creator_name:
                c_norm = re.sub(r"[^a-z0-9]", "", creator_name.lower())
                d_norm = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
                if c_norm and d_norm and (c_norm in d_norm or d_norm in c_norm):
                    is_associated = True

            if not is_associated:
                return False
        else:
            return False

    # Standard base validation for remaining rules
    return base_is_valid_creator_email(clean_email) if prefix != "info" else True


is_valid_creator_email = is_valid_creator_email_domain_aware


def validate_and_filter_emails(
    raw_emails: List[str],
    creator_name: Optional[str] = None,
    source_domain: Optional[str] = None,
) -> List[str]:
    """Filter raw candidates keeping only valid non-junk creator emails."""
    valid: List[str] = []
    for raw in raw_emails:
        norm = normalize_email(raw)
        if is_valid_creator_email_domain_aware(norm, creator_name=creator_name, source_domain=source_domain):
            if norm not in valid:
                valid.append(norm)
    return valid


def associate_creator_match_reason(email_str: str, creator_name: Optional[str] = None) -> str:
    """Generate human-readable association reason between email and creator identity."""
    if not email_str or "@" not in email_str:
        return "Generic email pattern match"

    prefix, domain = email_str.split("@", 1)
    reasons: List[str] = []

    business_keywords = ["business", "contact", "booking", "mgmt", "press", "inquiries", "collab", "sponsor", "info"]
    if any(kw in prefix for kw in business_keywords):
        reasons.append("Contains business/contact prefix")

    if creator_name:
        c_norm = re.sub(r"[^a-z0-9]", "", creator_name.lower())
        if c_norm and len(c_norm) >= 3:
            if c_norm in prefix:
                reasons.append(f"Prefix matches creator name '{creator_name}'")
            elif c_norm in domain:
                reasons.append(f"Domain matches creator name '{creator_name}'")

    if not reasons:
        reasons.append("Extracted from creator's public contact source")

    return " | ".join(reasons)


SOCIAL_DOMAINS = ["instagram.com", "twitter.com", "x.com", "facebook.com", "tiktok.com", "threads.net"]
BIO_DOMAINS = ["linktr.ee", "beacons.ai", "carrd.co", "bio.fm", "stan.store", "bento.me"]
PORTFOLIO_DOMAINS = ["github.com", "behance.net", "dribbble.com", "artstation.com", "linkedin.com"]
AGENCY_KEYWORDS = ["agency", "management", "talent", "representation", "partner", "media"]


def classify_outbound_links(outbound_links: List[str]) -> dict[str, List[str]]:
    """
    Classify outbound URLs into deterministic buckets so specialized adapters
    receive their relevant URLs.
    """
    buckets: dict[str, List[str]] = {
        "social_links": [],
        "bio_links": [],
        "portfolio_links": [],
        "agency_links": [],
        "website_links": [],
    }

    for link in outbound_links:
        if not link:
            continue
        link_l = link.lower()

        if any(dom in link_l for dom in SOCIAL_DOMAINS):
            buckets["social_links"].append(link)
        elif any(dom in link_l for dom in BIO_DOMAINS):
            buckets["bio_links"].append(link)
        elif any(dom in link_l for dom in PORTFOLIO_DOMAINS):
            buckets["portfolio_links"].append(link)
        elif any(kw in link_l for kw in AGENCY_KEYWORDS):
            buckets["agency_links"].append(link)
        else:
            buckets["website_links"].append(link)

    return buckets
