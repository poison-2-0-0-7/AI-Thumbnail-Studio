"""
models.py
=========
Data models and status enums for Email Research Queue.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional


class QueueStatus(str, Enum):
    PENDING = "PENDING"
    RESEARCHING = "RESEARCHING"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    UNRESOLVED = "UNRESOLVED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


@dataclass
class QueueItem:
    video_id: str
    video_url: str
    channel_name: str = "YouTube Creator"
    channel_url: str = ""
    status: QueueStatus = QueueStatus.PENDING
    email: str = ""
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    handle: str = ""
    subscribers: str = ""
    videos_count: str = ""
    category: str = ""
    thumbnail_url: str = ""
    avatar_url: str = ""
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "video_url": self.video_url,
            "channel_name": self.channel_name,
            "channel_url": self.channel_url,
            "status": self.status.value,
            "email": self.email,
            "updated_at": self.updated_at,
            "handle": self.handle,
            "subscribers": self.subscribers,
            "videos_count": self.videos_count,
            "category": self.category,
            "thumbnail_url": self.thumbnail_url,
            "avatar_url": self.avatar_url,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> QueueItem:
        raw_status = str(data.get("status", QueueStatus.PENDING.value)).upper()
        try:
            status = QueueStatus(raw_status)
        except ValueError:
            status = QueueStatus.PENDING

        return cls(
            video_id=str(data.get("video_id", "")).strip(),
            video_url=str(data.get("video_url", "")).strip(),
            channel_name=str(data.get("channel_name", "YouTube Creator")).strip(),
            channel_url=str(data.get("channel_url", "")).strip(),
            status=status,
            email=str(data.get("email", "")).strip(),
            updated_at=str(data.get("updated_at", datetime.now(timezone.utc).isoformat())).strip(),
            handle=str(data.get("handle", "")).strip(),
            subscribers=str(data.get("subscribers", "")).strip(),
            videos_count=str(data.get("videos_count", "")).strip(),
            category=str(data.get("category", "")).strip(),
            thumbnail_url=str(data.get("thumbnail_url", "")).strip(),
            avatar_url=str(data.get("avatar_url", "")).strip(),
            description=str(data.get("description", "")).strip(),
        )


@dataclass
class QueueSummary:
    total: int
    completed: int
    rejected: int
    pending: int
    remaining: int
    unresolved: int = 0
