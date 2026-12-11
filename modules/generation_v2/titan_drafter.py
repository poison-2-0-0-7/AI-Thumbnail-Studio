"""
modules/generation_v2/titan_drafter.py
======================================

Phase 2 Titan Drafter Contract & IMAP Append Coordinator.
Strictly implements Revision 4.5 Section 4, Section 11, and Section 14.2 Milestone 4:
- Persists intent to 72-byte binary journal before external APPEND
- Single-shot APPEND semantics under continuous Named Mutex scope
- Deterministic RFC 5322 Message-ID derivation without run_id
- Ambiguous outcomes recorded as APPEND_OUTCOME_UNRESOLVED (Never automatically retried)
- Zero IMAP search results strictly rejected as proof of absence
- Integrated with EpochFencingManager and GenerationV2StateStore
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Union
from loguru import logger

from modules.generation_v2.journal import (
    TitanIntentJournal,
    TitanIntentRecord,
)
from modules.generation_v2.state_store import (
    GenerationV2StateStore,
    Phase2DraftRecord,
    Phase2DraftStatus,
    compute_callback_id_hash16,
    compute_job_key_hash8,
    compute_outreach_identity_key,
    now_utc_ms,
)
from modules.generation_v2.sync import (
    ContinuousDraftingGuard,
    EpochFencingManager,
    EpochToken,
    NamedMutex,
)


class TitanDrafterError(Exception):
    """Base exception for Titan Drafter operations."""
    pass


class AmbiguousAppendOutcomeError(TitanDrafterError):
    """Raised when an IMAP APPEND outcome is ambiguous or unverified."""
    pass


@dataclass(frozen=True)
class TitanDraftOutcome:
    """Represents the final verified outcome of a Titan drafting operation."""
    outreach_identity_key: str
    intent_seq: int
    executor_epoch: int
    status: Phase2DraftStatus
    verified_draft_uid: Optional[str]
    message_id: str
    duration_ms: int


def generate_deterministic_message_id(
    campaign_id: str,
    creator_id: str,
    video_id: str,
    domain: str = "titan.email",
) -> str:
    """
    Computes deterministic Message-ID strictly derived without ephemeral run_id.
    Formula: SHA256(campaign_id:creator_id:video_id)[:16] @ domain
    Matches Phase 1 Invariant 2.
    """
    raw = f"{campaign_id}:{creator_id}:{video_id}".encode("utf-8")
    h = hashlib.sha256(raw).hexdigest()[:16]
    return f"<{h}@{domain}>"


class TitanDrafterV2:
    """
    Coordinates Titan drafting operations under strict Phase 2 safety contracts.
    Enforces intent journal flush prior to side effects and fail-closed quarantine.
    """

    def __init__(
        self,
        journal: TitanIntentJournal,
        state_store: GenerationV2StateStore,
        named_mutex: NamedMutex,
        fencing_manager: EpochFencingManager,
        timeout_seconds: float = 45.0,
    ):
        self.journal = journal
        self.state_store = state_store
        self.named_mutex = named_mutex
        self.fencing_manager = fencing_manager
        self.guard = ContinuousDraftingGuard(
            named_mutex=self.named_mutex,
            fencing_manager=self.fencing_manager,
            timeout_seconds=timeout_seconds,
        )

    def execute_draft(
        self,
        worker_token: EpochToken,
        campaign_id: str,
        creator_id: str,
        video_id: str,
        callback_id: str,
        channel_email: str,
        subject: str,
        body_html: str,
        canonical_thumbnail_path: Union[str, Path],
        imap_append_caller: Optional[Callable[[Dict[str, Any]], Tuple[bool, Optional[str]]]] = None,
    ) -> TitanDraftOutcome:
        """
        Executes the continuous 6-step Titan drafting sequence under Named Mutex:
          1. Calculate deterministic identities (outreach_identity_key, Message-ID, hashes).
          2. Append 72-byte intent record to titan_intent.journal + FlushFileBuffers.
          3. Insert record into phase2_titan_drafts with status 'INTENT_COMMITTED'.
          4. Execute external IMAP APPEND (or simulated caller).
          5. If successful: commit 'COMPLETED' with verified_draft_uid.
          6. If ambiguous/failed: commit 'APPEND_OUTCOME_UNRESOLVED' (never retry).
        """
        start_time_ms = now_utc_ms()

        # Step 1: Deterministic identities
        outreach_key = compute_outreach_identity_key(campaign_id, creator_id, video_id)
        job_hash8 = compute_job_key_hash8(outreach_key)
        callback_hash16 = compute_callback_id_hash16(callback_id)
        message_id = generate_deterministic_message_id(campaign_id, creator_id, video_id)

        # Drafting execution function enclosed in ContinuousDraftingGuard
        def _drafting_sequence() -> TitanDraftOutcome:
            # Step 2: Next monotonic intent sequence
            intent_seq = self.journal.get_last_seq() + 1

            # Step 3: Append 72-byte intent record to journal + flush to media
            intent_record = self.journal.append_record(
                intent_seq=intent_seq,
                epoch=worker_token.epoch,
                job_key_hash8=job_hash8,
                callback_id_hash16=callback_hash16,
            )
            assert intent_record.intent_seq == intent_seq

            # Step 4: Record draft intent in Phase 2 dedicated state store
            draft_rec = self.state_store.record_draft_intent(
                outreach_identity_key=outreach_key,
                intent_seq=intent_seq,
                executor_epoch=worker_token.epoch,
                callback_id_hash16=callback_hash16,
                now_ms=start_time_ms,
            )
            assert draft_rec.status == Phase2DraftStatus.INTENT_COMMITTED

            # Step 5: External IMAP APPEND (Single-Shot)
            append_payload = {
                "outreach_identity_key": outreach_key,
                "message_id": message_id,
                "channel_email": channel_email,
                "subject": subject,
                "body_html": body_html,
                "thumbnail_path": str(canonical_thumbnail_path),
            }

            append_ok = False
            verified_uid: Optional[str] = None
            exception_caught: Optional[Exception] = None

            if imap_append_caller is not None:
                try:
                    append_ok, verified_uid = imap_append_caller(append_payload)
                except Exception as exc:
                    exception_caught = exc
                    append_ok = False

            # Step 6: Final outcome commitment
            elapsed_ms = now_utc_ms() - start_time_ms

            if append_ok and verified_uid:
                # Transition to COMPLETED
                self.state_store.update_draft_status(
                    outreach_identity_key=outreach_key,
                    status=Phase2DraftStatus.APPENDED,
                    verified_draft_uid=verified_uid,
                )
                completed_rec = self.state_store.update_draft_status(
                    outreach_identity_key=outreach_key,
                    status=Phase2DraftStatus.COMPLETED,
                    verified_draft_uid=verified_uid,
                )
                return TitanDraftOutcome(
                    outreach_identity_key=outreach_key,
                    intent_seq=intent_seq,
                    executor_epoch=worker_token.epoch,
                    status=Phase2DraftStatus.COMPLETED,
                    verified_draft_uid=verified_uid,
                    message_id=message_id,
                    duration_ms=elapsed_ms,
                )
            else:
                # Ambiguous or failed outcome -> Indefinite Quarantine
                logger.warning(
                    f"[TITAN_DRAFTER] Ambiguous outcome for {outreach_key}. "
                    f"Quarantining as APPEND_OUTCOME_UNRESOLVED. Error: {exception_caught}"
                )
                unresolved_rec = self.state_store.update_draft_status(
                    outreach_identity_key=outreach_key,
                    status=Phase2DraftStatus.APPEND_OUTCOME_UNRESOLVED,
                )
                raise AmbiguousAppendOutcomeError(
                    f"APPEND_OUTCOME_UNRESOLVED: Draft {outreach_key} failed or timed out during IMAP APPEND. "
                    f"Quarantined indefinitely. Zero automated retries authorized."
                )

        # Execute inside continuous Named Mutex scope
        return self.guard.execute_guarded_drafting(
            worker_token=worker_token,
            drafting_fn=_drafting_sequence,
        )
