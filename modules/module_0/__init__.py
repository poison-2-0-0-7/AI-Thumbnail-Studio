"""
modules/module_0
================
Module 0 — Human YouTube Prospecting (Module 0B), Deduplication, Email Discovery & Persistence.
"""

from __future__ import annotations

from modules.module_0.dedup.dedup_engine import CandidateDeduplicationEngine
from modules.module_0.dedup.prospect_store import ProspectStoreManager
from modules.module_0.email_find.public_email_finder import PublicEmailFinder, is_valid_creator_email
from modules.module_0.persistence.creators_exporter import CreatorsCsvExporter

__all__ = [
    "CandidateDeduplicationEngine",
    "ProspectStoreManager",
    "PublicEmailFinder",
    "is_valid_creator_email",
    "CreatorsCsvExporter",
]
