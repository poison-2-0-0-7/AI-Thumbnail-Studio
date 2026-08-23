"""
modules/module_0/dedup
======================
3-Tier Deduplication package for Module 0.
"""

from __future__ import annotations

from modules.module_0.dedup.dedup_engine import (
    CandidateDeduplicationEngine,
    DeduplicationResult,
    normalize_channel_id,
    normalize_email,
    normalize_youtube_video_id,
)
from modules.module_0.dedup.prospect_store import ProspectStoreManager

__all__ = [
    "CandidateDeduplicationEngine",
    "DeduplicationResult",
    "ProspectStoreManager",
    "normalize_youtube_video_id",
    "normalize_email",
    "normalize_channel_id",
]
