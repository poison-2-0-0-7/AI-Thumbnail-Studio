"""
modules/email_discovery
========================
Modular, isolated multi-source creator contact email discovery engine.
"""

from __future__ import annotations

from modules.email_discovery.models import (
    CandidateEmail,
    DiscoveryContext,
    EmailDiscoveryResult,
    SourceAttempt,
)
from modules.email_discovery.orchestrator import EmailDiscoveryOrchestrator
from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType

__all__ = [
    "EmailDiscoveryStatus",
    "SourceType",
    "EvidenceType",
    "CandidateEmail",
    "SourceAttempt",
    "DiscoveryContext",
    "EmailDiscoveryResult",
    "EmailDiscoveryOrchestrator",
]
