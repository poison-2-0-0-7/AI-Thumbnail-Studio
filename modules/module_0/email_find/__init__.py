"""
modules/module_0/email_find
============================
Public creator contact email discovery package for Module 0.
Exclusively resolves creator business email via YouTube Channel About interface.
"""

from __future__ import annotations

from modules.module_0.email_find.public_email_finder import (
    EMAIL_EXTRACT_REGEX,
    PublicEmailFinder,
    is_valid_creator_email,
    rank_email_candidates,
)
from modules.module_0.email_find.youtube_business_email import (
    YouTubeBusinessEmailResolver,
    YouTubeBusinessEmailResult,
    YouTubeBusinessEmailStatus,
)

__all__ = [
    "PublicEmailFinder",
    "YouTubeBusinessEmailResolver",
    "YouTubeBusinessEmailResult",
    "YouTubeBusinessEmailStatus",
    "is_valid_creator_email",
    "rank_email_candidates",
    "EMAIL_EXTRACT_REGEX",
]
