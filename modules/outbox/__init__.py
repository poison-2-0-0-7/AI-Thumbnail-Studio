"""
modules/outbox
==============
Durable Outbox and Crash-Consistent Staging Foundation for TAI Rebuild V3.4.2.
Provides dual-identity schemas, SQLite WAL ledger, integer-millisecond leases,
monotonic fencing tokens, and two-phase artifact promotion.
"""

from modules.outbox.models import (
    GenerationJobV2,
    OutboxRecord,
    OutreachDraftJob,
    OutboxStatus,
    DraftingSubstate,
    compute_generation_identity_key,
    compute_outreach_identity_key,
    generate_deterministic_message_id,
)
from modules.outbox.repository import OutboxRepository
from modules.outbox.staging import ArtifactStagingService, reconcile_startup

__all__ = [
    "GenerationJobV2",
    "OutboxRecord",
    "OutreachDraftJob",
    "OutboxStatus",
    "DraftingSubstate",
    "compute_generation_identity_key",
    "compute_outreach_identity_key",
    "generate_deterministic_message_id",
    "OutboxRepository",
    "ArtifactStagingService",
    "reconcile_startup",
]
