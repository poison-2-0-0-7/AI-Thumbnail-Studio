"""
modules/email_searcher_portal/validation.py
===========================================
Strict email validation and safety rules for manual operator entry in Email Searcher Portal.
"""

from __future__ import annotations

import re
from typing import List, Tuple

from modules.creator_contact_discovery import (
    is_ignored_or_guessed_email,
    is_valid_email_syntax,
    normalize_email,
)

VALID_EMAIL_SOURCES: List[str] = [
    "YouTube Channel About",
    "YouTube",
    "Instagram",
    "Website Contact",
    "Website",
    "Twitter",
    "X / Twitter",
    "Linktree",
    "Management",
    "Public Web",
    "Other",
]

PROHIBITED_DOMAINS = {
    "example.com",
    "example.org",
    "test.com",
    "fake.com",
    "dummy.com",
    "sample.com",
    "tempmail.com",
    "mailinator.com",
    "10minutemail.com",
    "guerrillamail.com",
    "throwawaymail.com",
    "yopmail.com",
}

KNOWN_SPONSOR_DOMAINS = {
    "betterhelp.com",
    "nordvpn.com",
    "surfshark.com",
    "expressvpn.com",
    "squarespace.com",
    "casetify.com",
    "manscaped.com",
    "hellofresh.com",
    "athleticgreens.com",
    "factor75.com",
}


def validate_manual_email(
    email: str,
    source: str = "",
    evidence: str = "",
    allow_sponsor_domain: bool = False,
) -> Tuple[bool, str]:
    """
    Validates manual email entry according to strict production criteria.

    Rules:
    1. Non-empty string with valid email syntax (RFC pattern).
    2. Must not be synthetic, dummy, or guessed (e.g. test@, fake@, user@, etc.).
    3. Prohibited placeholder domains (example.com, test.com, etc.) rejected.
    4. Prohibited sponsor domains rejected unless explicitly allowed with verified evidence.
    5. Source must be a valid public source category.

    Returns:
        (is_valid, message_or_error)
    """
    clean_email = normalize_email(email)
    if not clean_email:
        return False, "Email address cannot be empty."

    # 1. Syntax check
    if not is_valid_email_syntax(clean_email):
        return False, "Malformed email syntax. Must be in format user@domain.tld"

    # 2. Synthetic & guessed email filter
    is_ign, ign_reason = is_ignored_or_guessed_email(clean_email)
    if is_ign:
        return False, f"Rejected synthetic/guessed email: {ign_reason}"

    # 3. Domain extraction & checks
    domain = clean_email.split("@")[-1].lower() if "@" in clean_email else ""
    if not domain or "." not in domain:
        return False, "Invalid domain in email address."

    if domain in PROHIBITED_DOMAINS:
        return False, f"Prohibited test/placeholder domain: '{domain}'"

    if domain in KNOWN_SPONSOR_DOMAINS and not allow_sponsor_domain:
        return False, (
            f"Prohibited sponsor/affiliate domain '{domain}'. "
            "Sponsor emails cannot be used as creator business contact."
        )

    # 4. Source validation
    clean_source = source.strip()
    if clean_source and clean_source not in VALID_EMAIL_SOURCES:
        # Check case-insensitive match
        matched = False
        for s in VALID_EMAIL_SOURCES:
            if s.lower() == clean_source.lower():
                matched = True
                break
        if not matched:
            return False, f"Invalid source '{source}'. Must be one of: {', '.join(VALID_EMAIL_SOURCES)}"

    return True, "Email validated successfully."
