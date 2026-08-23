"""
evidence.py
===========
Structured evidence tracking model and helpers for email discovery.
"""

from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, ConfigDict

from modules.email_discovery.states import EvidenceType, SourceType


class EvidenceRecord(BaseModel):
    """Container for auditable evidence explaining where an email was found."""

    model_config = ConfigDict(frozen=True)

    source_type: SourceType
    evidence_type: EvidenceType
    raw_snippet: Optional[str] = None
    source_url: Optional[str] = None


def create_evidence(
    source_type: SourceType,
    evidence_type: EvidenceType,
    raw_snippet: Optional[str] = None,
    source_url: Optional[str] = None,
) -> EvidenceRecord:
    """Helper to construct an EvidenceRecord instance."""
    return EvidenceRecord(
        source_type=source_type,
        evidence_type=evidence_type,
        raw_snippet=raw_snippet,
        source_url=source_url,
    )
