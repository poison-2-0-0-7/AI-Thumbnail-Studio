"""
modules/email_searcher_portal/models.py
=======================================
Data models and status enums for the Email Searcher Portal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class EmailSearcherStatus(str, Enum):
    PENDING = "PENDING"
    RESEARCHING = "RESEARCHING"
    MANUALLY_VERIFIED = "MANUALLY_VERIFIED"
    NO_PUBLIC_EMAIL = "NO_PUBLIC_EMAIL"
    SKIPPED = "SKIPPED"
    SKIPPED_NO_EMAIL = "SKIPPED_NO_EMAIL"
    FAILED_DISCOVERY = "FAILED_DISCOVERY"
    AUTO_VERIFIED = "AUTO_VERIFIED"


@dataclass
class EmailSearcherItem:
    video_id: str
    video_url: str = ""
    channel_name: str = "YouTube Creator"
    channel_url: str = ""
    title: str = ""
    niche: str = ""
    contact_state: str = "NO_PUBLIC_CONTACT"
    contact_route: Optional[str] = None
    alternate_routes: Dict[str, str] = field(default_factory=dict)
    discovered_website: Optional[str] = None
    social_links: Dict[str, str] = field(default_factory=dict)
    management_link: Optional[str] = None
    sources_checked: List[str] = field(default_factory=list)
    rejected_candidates: List[Dict[str, str]] = field(default_factory=list)
    rejection_reason: Optional[str] = None
    status: EmailSearcherStatus = EmailSearcherStatus.PENDING
    manual_email: str = ""
    manual_source: str = ""
    manual_evidence: str = ""
    operator_action: Optional[str] = None
    updated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    thumbnail_url: str = ""
    avatar_url: str = ""
    handle: str = ""
    subscribers: str = ""
    videos_count: str = ""
    category: str = ""
    description: str = ""
    view_count: str = ""
    published_date: str = ""

    @property
    def email(self) -> str:
        return self.manual_email

    @email.setter
    def email(self, val: str) -> None:
        self.manual_email = str(val).strip()

    @property
    def uploader(self) -> str:
        return self.channel_name

    @uploader.setter
    def uploader(self, val: str) -> None:
        self.channel_name = str(val).strip()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "video_url": self.video_url,
            "channel_name": self.channel_name,
            "channel_url": self.channel_url,
            "title": self.title,
            "niche": self.niche,
            "contact_state": self.contact_state,
            "contact_route": self.contact_route,
            "alternate_routes": self.alternate_routes,
            "discovered_website": self.discovered_website,
            "social_links": self.social_links,
            "management_link": self.management_link,
            "sources_checked": self.sources_checked,
            "rejected_candidates": self.rejected_candidates,
            "rejection_reason": self.rejection_reason,
            "status": self.status.value if isinstance(self.status, EmailSearcherStatus) else str(self.status),
            "manual_email": self.manual_email,
            "manual_source": self.manual_source,
            "manual_evidence": self.manual_evidence,
            "operator_action": self.operator_action,
            "updated_at": self.updated_at,
            "thumbnail_url": self.thumbnail_url,
            "avatar_url": self.avatar_url,
            "handle": self.handle,
            "subscribers": self.subscribers,
            "videos_count": self.videos_count,
            "category": self.category,
            "description": self.description,
            "view_count": self.view_count,
            "published_date": self.published_date,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> EmailSearcherItem:
        raw_status = str(data.get("status", EmailSearcherStatus.PENDING.value)).upper()
        try:
            status = EmailSearcherStatus(raw_status)
        except ValueError:
            status = EmailSearcherStatus.PENDING

        return cls(
            video_id=str(data.get("video_id", "")).strip(),
            video_url=str(data.get("video_url", "")).strip(),
            channel_name=str(data.get("channel_name", "YouTube Creator")).strip(),
            channel_url=str(data.get("channel_url", "")).strip(),
            title=str(data.get("title", "")).strip(),
            niche=str(data.get("niche", "")).strip(),
            contact_state=str(data.get("contact_state", "NO_PUBLIC_CONTACT")).strip(),
            contact_route=data.get("contact_route"),
            alternate_routes=data.get("alternate_routes", {}) or {},
            discovered_website=data.get("discovered_website"),
            social_links=data.get("social_links", {}) or {},
            management_link=data.get("management_link"),
            sources_checked=data.get("sources_checked", []) or [],
            rejected_candidates=data.get("rejected_candidates", []) or [],
            rejection_reason=data.get("rejection_reason"),
            status=status,
            manual_email=str(data.get("manual_email", "")).strip(),
            manual_source=str(data.get("manual_source", "")).strip(),
            manual_evidence=str(data.get("manual_evidence", "")).strip(),
            operator_action=data.get("operator_action"),
            updated_at=str(data.get("updated_at", datetime.now(timezone.utc).isoformat())),
            thumbnail_url=str(data.get("thumbnail_url", "")).strip(),
            avatar_url=str(data.get("avatar_url", "")).strip(),
            handle=str(data.get("handle", "")).strip(),
            subscribers=str(data.get("subscribers", "")).strip(),
            videos_count=str(data.get("videos_count", "")).strip(),
            category=str(data.get("category", "")).strip(),
            description=str(data.get("description", "")).strip(),
            view_count=str(data.get("view_count", "")).strip(),
            published_date=str(data.get("published_date", "")).strip(),
        )


@dataclass
class EmailSearcherQueueSummary:
    total: int = 0
    auto_verified: int = 0
    manually_verified: int = 0
    no_public_email: int = 0
    skipped: int = 0
    pending: int = 0
    remaining: int = 0
    unresolved: int = 0

    @property
    def completed(self) -> int:
        return self.manually_verified + self.auto_verified

    @property
    def rejected(self) -> int:
        return self.no_public_email
