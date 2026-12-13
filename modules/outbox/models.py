"""
modules/outbox/models.py
========================
Data models, enumerations, and identity specifications for the Durable Outbox Foundation.
Strictly implements TAI Rebuild V3.4.2 specifications:
- Invariant 1: Bifurcated identity (ephemeral GenerationJobV2 vs durable OutreachRecord).
- Invariant 2: Deterministic Message-ID strictly derived without run_id.
- Invariant 14: 64-bit UTC integer millisecond timestamps for all lease operations.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class OutboxStatus(str, Enum):
    """Lifecycle states for records in the durable outbox ledger."""
    PENDING = "PENDING"
    RELAYED = "RELAYED"
    DRAFTING = "DRAFTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    APPEND_OUTCOME_UNRESOLVED = "APPEND_OUTCOME_UNRESOLVED"
    MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"


class DraftingSubstate(str, Enum):
    """Mandatory sub-stages within the Titan Critical Section (Invariant 16)."""
    SUBSTATE_CLAIMED = "SUBSTATE_CLAIMED"
    SUBSTATE_PRE_LOOKUP = "SUBSTATE_PRE_LOOKUP"
    SUBSTATE_APPENDING = "SUBSTATE_APPENDING"
    SUBSTATE_APPEND_ACKNOWLEDGED = "SUBSTATE_APPEND_ACKNOWLEDGED"
    SUBSTATE_VERIFYING = "SUBSTATE_VERIFYING"
    SUBSTATE_FINALIZED = "SUBSTATE_FINALIZED"


def compute_generation_identity_key(
    run_id: str,
    creator_id: str,
    video_id: str,
    attempt_num: int = 1,
) -> str:
    """
    Computes an ephemeral generation identity key scoped to a single pipeline run attempt.
    Formula: SHA256(run_id:creator_id:video_id:attempt_num)
    """
    raw = f"{run_id}:{creator_id}:{video_id}:{attempt_num}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_outreach_identity_key(
    campaign_id: str,
    creator_id: str,
    video_id: str,
) -> str:
    """
    Computes a durable, cross-run outreach identity key scoped to a marketing campaign.
    Formula: SHA256(campaign_id:creator_id:video_id)
    """
    raw = f"{campaign_id}:{creator_id}:{video_id}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def generate_deterministic_message_id(
    campaign_id: str,
    creator_id: str,
    video_id: str,
    domain: str = "titan.email",
) -> str:
    """
    Generates a deterministic RFC 5322 Message-ID strictly without run_id (Invariant 2).
    Slugifies creator tokens and hashes identifiers to guarantee standard compliance.
    Formula: <tai.outreach.{clean_campaign}.{creator_hash}.{video_hash}@{domain}>
    """
    clean_campaign = re.sub(r"[^a-zA-Z0-9_-]", "", campaign_id.lower()) or "default"
    creator_hash = hashlib.sha256(creator_id.encode("utf-8")).hexdigest()[:12]
    video_hash = hashlib.sha256(video_id.encode("utf-8")).hexdigest()[:12]
    clean_domain = re.sub(r"[^a-zA-Z0-9.-]", "", domain.lower()) or "titan.email"
    return f"<tai.outreach.{clean_campaign}.{creator_hash}.{video_hash}@{clean_domain}>"


@dataclass
class GenerationJobV2:
    """
    Represents an ephemeral thumbnail generation attempt tied to a specific run.
    """
    run_id: str
    creator_id: str
    video_id: str
    attempt_num: int
    generation_identity_key: str
    campaign_id: str = "default"
    creator_name: str = ""
    channel_url: str = ""
    video_title: str = ""
    video_url: str = ""
    channel_email: Optional[str] = None
    priority: int = 100
    state: str = "GENERATION_QUEUED"
    assigned_worker_id: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 2
    temp_artifact_path: Optional[str] = None
    canonical_artifact_path: Optional[str] = None
    error_message: Optional[str] = None
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    @staticmethod
    def create(
        run_id: str,
        creator_id: str,
        video_id: str,
        campaign_id: str = "default",
        creator_name: str = "",
        channel_url: str = "",
        video_title: str = "",
        video_url: str = "",
        channel_email: Optional[str] = None,
        attempt_num: int = 1,
    ) -> "GenerationJobV2":
        gen_key = compute_generation_identity_key(run_id, creator_id, video_id, attempt_num)
        now = _utc_now_iso()
        return GenerationJobV2(
            run_id=run_id,
            creator_id=creator_id,
            video_id=video_id,
            attempt_num=attempt_num,
            generation_identity_key=gen_key,
            campaign_id=campaign_id,
            creator_name=creator_name,
            channel_url=channel_url,
            video_title=video_title,
            video_url=video_url,
            channel_email=channel_email,
            created_at=now,
            updated_at=now,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GenerationJobV2":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class OutboxRecord:
    """
    Represents the durable outbox record linking generation completion to outreach.
    Keyed by outreach_identity_key (run-independent, campaign-scoped).
    """
    outreach_identity_key: str
    campaign_id: str
    creator_id: str
    video_id: str
    creator_name: str
    channel_email: str
    video_title: str
    video_url: str
    canonical_thumbnail_path: str
    file_size_bytes: int
    sha256_checksum: str
    status: str = OutboxStatus.PENDING.value
    lease_epoch: int = 0
    fencing_token: Optional[str] = None
    lease_worker_id: Optional[str] = None
    lease_token: Optional[str] = None
    lease_created_at_ms: Optional[int] = None
    lease_expires_at_ms: Optional[int] = None
    lease_renewed_at_ms: Optional[int] = None
    drafting_substate: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 3
    mailbox_name: Optional[str] = None
    mailbox_uidvalidity: Optional[int] = None
    verified_draft_uid: Optional[str] = None
    reconciliation_attempts: int = 0
    reconciliation_last_checked_at_ms: Optional[int] = None
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)
    error_message: Optional[str] = None

    @staticmethod
    def create(
        campaign_id: str,
        creator_id: str,
        video_id: str,
        creator_name: str,
        channel_email: str,
        video_title: str,
        video_url: str,
        canonical_thumbnail_path: str,
        file_size_bytes: int,
        sha256_checksum: str,
        status: str = OutboxStatus.PENDING.value,
    ) -> "OutboxRecord":
        outreach_key = compute_outreach_identity_key(campaign_id, creator_id, video_id)
        now = _utc_now_iso()
        return OutboxRecord(
            outreach_identity_key=outreach_key,
            campaign_id=campaign_id,
            creator_id=creator_id,
            video_id=video_id,
            creator_name=creator_name,
            channel_email=channel_email,
            video_title=video_title,
            video_url=video_url,
            canonical_thumbnail_path=canonical_thumbnail_path,
            file_size_bytes=file_size_bytes,
            sha256_checksum=sha256_checksum,
            status=status,
            created_at=now,
            updated_at=now,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OutboxRecord":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class OutreachDraftJob:
    """
    Represents an independent outreach drafting job dispatched to Titan IMAP.
    """
    outreach_identity_key: str
    campaign_id: str
    creator_id: str
    video_id: str
    creator_name: str
    recipient_email: str
    video_title: str
    canonical_thumbnail_path: str
    deterministic_message_id: str
    state: str = "DRAFT_QUEUED"
    verified_draft_uid: Optional[str] = None
    mailbox_folder: str = "Drafts"
    retry_count: int = 0
    max_retries: int = 3
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)
    error_message: Optional[str] = None

    @staticmethod
    def create(
        campaign_id: str,
        creator_id: str,
        video_id: str,
        creator_name: str,
        recipient_email: str,
        video_title: str,
        canonical_thumbnail_path: str,
        domain: str = "titan.email",
    ) -> "OutreachDraftJob":
        outreach_key = compute_outreach_identity_key(campaign_id, creator_id, video_id)
        msg_id = generate_deterministic_message_id(campaign_id, creator_id, video_id, domain)
        now = _utc_now_iso()
        return OutreachDraftJob(
            outreach_identity_key=outreach_key,
            campaign_id=campaign_id,
            creator_id=creator_id,
            video_id=video_id,
            creator_name=creator_name,
            recipient_email=recipient_email,
            video_title=video_title,
            canonical_thumbnail_path=canonical_thumbnail_path,
            deterministic_message_id=msg_id,
            created_at=now,
            updated_at=now,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OutreachDraftJob":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
