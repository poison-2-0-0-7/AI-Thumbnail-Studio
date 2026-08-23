"""
models.py
=========
Pydantic models for email discovery candidates, source attempts, discovery context,
and overall discovery results.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, List, Optional
from pydantic import BaseModel, ConfigDict, Field

from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType


class CandidateEmail(BaseModel):
    """Structured record of a single discovered email candidate."""

    model_config = ConfigDict(frozen=True)

    email: str
    normalized_email: str
    source_type: SourceType
    source_url: Optional[str] = None
    evidence_type: EvidenceType
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    creator_match_reason: Optional[str] = None
    raw_snippet: Optional[str] = None


class SourceAttempt(BaseModel):
    """Structured record of a single source adapter execution attempt."""

    model_config = ConfigDict(frozen=True)

    source: SourceType
    status: EmailDiscoveryStatus
    candidates: List[CandidateEmail] = Field(default_factory=list)
    source_url: Optional[str] = None
    evidence: Optional[str] = None
    duration_ms: float = 0.0
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    retry_count: int = 0


class DiscoveryContext(BaseModel):
    """Contextual payload passed to source adapters during discovery."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    video_id: str
    video_url: str
    title: str
    channel_id: str
    channel_name: str
    channel_url: str
    video_description: Optional[str] = None
    channel_description: Optional[str] = None
    outbound_links: List[str] = Field(default_factory=list)
    playwright_resolver: Optional[Any] = None
    http_session: Optional[Any] = None

    @property
    def categorized_links(self) -> dict[str, List[str]]:
        from modules.email_discovery.validators import classify_outbound_links
        return classify_outbound_links(self.outbound_links)

    @property
    def social_links(self) -> List[str]:
        return self.categorized_links["social_links"]

    @property
    def bio_links(self) -> List[str]:
        return self.categorized_links["bio_links"]

    @property
    def portfolio_links(self) -> List[str]:
        return self.categorized_links["portfolio_links"]

    @property
    def public_profile_links(self) -> List[str]:
        return self.categorized_links["portfolio_links"]

    @property
    def agency_links(self) -> List[str]:
        return self.categorized_links["agency_links"]

    @property
    def website_links(self) -> List[str]:
        return self.categorized_links["website_links"]


class EmailDiscoveryResult(BaseModel):
    """Comprehensive discovery outcome preserving all attempts and candidates."""

    model_config = ConfigDict(frozen=True)

    final_status: EmailDiscoveryStatus
    selected_email: Optional[CandidateEmail] = None
    confidence: float = 0.0
    winning_source: Optional[SourceType] = None
    candidates: List[CandidateEmail] = Field(default_factory=list)
    attempts: List[SourceAttempt] = Field(default_factory=list)
    total_duration_ms: float = 0.0
    channel_id: str = ""
    channel_name: str = ""
    discovery_timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
