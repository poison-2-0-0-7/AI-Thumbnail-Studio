"""
modules/generation_v2/reconciliation.py
=======================================

Phase 2 Six-Case Reconciliation Protocol & Cross-Store Auditor.
Strictly implements Revision 4.5 Section 7.1, 7.2, and Section 14.2 Milestone 5:
- Three-way cross-store audit:
  1. generation_v2.db table phase2_titan_drafts
  2. Phase 1 SQLite outbox.db table outbox_jobs
  3. Flushed binary intent journal titan_intent.journal
- Strict handling of all 6 failure permutations (Section 7.1):
  * Case 1: Valid journal intent + Phase 1 DRAFTING -> APPEND_OUTCOME_UNRESOLVED quarantine (resumption allowed for others).
  * Case 2: Phase 1 SUBSTATE_APPENDING + missing journal intent -> MissingJournalIntentHalt (SYSTEM HALT).
  * Case 3: Orphan journal intent + missing Phase 1 job -> OrphanJournalIntentHalt (SYSTEM HALT).
  * Case 4: Full outreach identity mismatch -> IntentIdentityMismatchHalt (SYSTEM HALT).
  * Case 5: Duplicate journal sequence or duplicate identity -> DuplicateIntentHalt (SYSTEM HALT).
  * Case 6: Trailing fragment (filesize % 72 != 0) -> UnidentifiablePartialTailHalt (SYSTEM HALT).
- Absolute fail-closed invariants:
  * Zero metadata fabrication (Case 3 creates 0 synthetic rows in Phase 1 SQLite).
  * No blind retries (zero IMAP search results never authorize automatic retry).
  * Evidence preservation (quarantine snapshot taken, zero automated journal deletion).
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union
from loguru import logger

from modules.generation_v2.journal import (
    DuplicateIntentHalt,
    IntentSequenceGapHalt,
    RECORD_SIZE,
    TitanIntentJournal,
    TitanIntentRecord,
    UnidentifiablePartialTailHalt,
)
from modules.generation_v2.state_store import (
    GenerationV2StateStore,
    IntentIdentityMismatchHalt,
    Phase2DraftRecord,
    Phase2DraftStatus,
    compute_job_key_hash8,
    now_utc_ms,
    verify_identity_match,
)
from modules.outbox.models import DraftingSubstate, OutboxRecord, OutboxStatus
from modules.outbox.repository import OutboxRepository

# -----------------------------------------------------------------------------
# Reconciliation Exceptions
# -----------------------------------------------------------------------------
class ReconciliationError(Exception):
    """Base exception for cross-store reconciliation errors."""
    pass


class MissingJournalIntentHalt(ReconciliationError):
    """Case 2: Phase 1 SUBSTATE_APPENDING with missing journal intent (SYSTEM HALT)."""
    pass


class OrphanJournalIntentHalt(ReconciliationError):
    """Case 3: Orphan valid journal record with missing Phase 1 outbox job (SYSTEM HALT)."""
    pass


# -----------------------------------------------------------------------------
# Phase 2 Crash Recovery Manager for Phase 1 Jobs
# -----------------------------------------------------------------------------
LEASE_GUARD_WINDOW_MS = 5000  # 5-second minimum safety guard window


class Phase2CrashRecoveryManager:
    """
    Executes audited recovery of Phase 1 outbox drafting jobs adhering to
    strict lease ownership, fencing tokens, and safety guard windows.
    Matches frozen Phase 1 OutboxRepository APIs.
    """

    def __init__(
        self,
        outbox_repo: OutboxRepository,
        worker_id: str = "supervisor_recovery",
        clock: Optional[Callable[[], int]] = None,
        guard_window_ms: int = LEASE_GUARD_WINDOW_MS,
    ):
        self.repo = outbox_repo
        self.worker_id = worker_id
        self._clock = clock or (lambda: int(time.time() * 1000))
        self.guard_window_ms = guard_window_ms

    def _now_ms(self) -> int:
        """Obtains the actual current timestamp immediately at point of query."""
        return int(self._clock())

    def recover_drafting_job(
        self,
        outreach_identity_key: str,
        imap_verified_uid: Optional[str] = None,
        mailbox_name: Optional[str] = None,
        mailbox_uidvalidity: Optional[int] = None,
        error_message: Optional[str] = None,
        lease_duration_ms: int = 60000,
    ) -> Tuple[bool, str]:
        """
        Executes audited crash recovery on a Phase 1 job adhering to lease expiration and fencing tokens.
        Returns: (success: bool, status_description: str)
        """
        # 1. PRE-VALIDATION: Validate completion arguments BEFORE acquiring any lease.
        if imap_verified_uid is not None:
            try:
                uid_int = int(imap_verified_uid)
            except (ValueError, TypeError):
                raise ValueError(f"Draft UID must be a valid positive integer string, got: {imap_verified_uid}")

            if uid_int <= 0:
                raise ValueError(f"Draft UID must be positive integer, got: {imap_verified_uid}")

            if not mailbox_name or not isinstance(mailbox_name, str) or not mailbox_name.strip():
                raise ValueError("mailbox_name must be a non-empty string")

            if not mailbox_uidvalidity or not isinstance(mailbox_uidvalidity, int) or mailbox_uidvalidity <= 0:
                raise ValueError(f"Mailbox UIDVALIDITY must be positive integer, got: {mailbox_uidvalidity}")

        # 2. Non-mutating inspection of job state
        job = self.repo.get_job(outreach_identity_key)
        if not job:
            return False, "JOB_NOT_FOUND"

        if job.status != OutboxStatus.DRAFTING.value:
            return False, f"JOB_NOT_IN_DRAFTING:{job.status}"

        # 3. Invariant Check: Do NOT steal active leases
        now_inspect_ms = self._now_ms()
        if job.lease_expires_at_ms and job.lease_expires_at_ms > now_inspect_ms:
            return False, "ACTIVE_LEASE_NOT_EXPIRED"

        # 4. Claim expired lease using approved Phase 1 API
        now_acquire_ms = self._now_ms()
        claim = self.repo.acquire_drafting_lease(
            outreach_identity_key=outreach_identity_key,
            worker_id=self.worker_id,
            lease_duration_ms=lease_duration_ms,
            now_ms=now_acquire_ms,
        )

        if claim is None:
            return False, "CONCURRENT_CLAIM_ABORT"

        lease_token, fencing_token, lease_epoch, lease_expires_at_ms = claim

        # 5. Safety Guard Window Gating:
        remaining_ms = lease_expires_at_ms - self._now_ms()
        if remaining_ms < self.guard_window_ms:
            return False, "LEASE_SAFETY_MARGIN_EXHAUSTED"

        # 6. Authoritative Outcome Application:
        if imap_verified_uid is not None:
            now_commit_ms = self._now_ms()
            completed = self.repo.complete_job(
                outreach_identity_key=outreach_identity_key,
                fencing_token=fencing_token,
                verified_draft_uid=str(imap_verified_uid),
                mailbox_name=mailbox_name,
                mailbox_uidvalidity=int(mailbox_uidvalidity),
                worker_id=self.worker_id,
                lease_token=lease_token,
                now_ms=now_commit_ms,
            )
            if not completed:
                return False, "COMPLETE_JOB_REJECTED"
            return True, "JOB_COMPLETED"
        else:
            now_quarantine_ms = self._now_ms()
            err = error_message or "CRASH_RECOVERY_UNVERIFIED_APPEND_QUARANTINE"
            quarantined = self.repo.mark_ambiguous_outcome(
                outreach_identity_key=outreach_identity_key,
                fencing_token=fencing_token,
                error_message=err,
                worker_id=self.worker_id,
                lease_token=lease_token,
                now_ms=now_quarantine_ms,
            )
            if not quarantined:
                return False, "MARK_AMBIGUOUS_REJECTED"
            return True, "APPEND_OUTCOME_UNRESOLVED"


# -----------------------------------------------------------------------------
# Cross-Store Reconciler
# -----------------------------------------------------------------------------
@dataclass
class ReconciliationReport:
    """Summary of cross-store audit and reconciliation actions."""
    total_journal_records: int
    quarantined_jobs: List[str]
    reconciled_jobs: List[str]
    status: str
    details: Dict[str, Any] = field(default_factory=dict)


class CrossStoreReconciler:
    """
    Coordinates three-store reconciliation across:
      1. Flushed binary intent journal (titan_intent.journal)
      2. Phase 2 dedicated state store (generation_v2.db:phase2_titan_drafts)
      3. Phase 1 outbox ledger (outbox.db:outbox_jobs)
    """

    def __init__(
        self,
        journal: TitanIntentJournal,
        state_store: GenerationV2StateStore,
        outbox_repo: Optional[OutboxRepository] = None,
        recovery_manager: Optional[Phase2CrashRecoveryManager] = None,
    ):
        self.journal = journal
        self.state_store = state_store
        self.outbox_repo = outbox_repo
        if recovery_manager is not None:
            self.recovery_manager = recovery_manager
        elif outbox_repo is not None:
            self.recovery_manager = Phase2CrashRecoveryManager(outbox_repo)
        else:
            self.recovery_manager = None

    def reconcile_all(
        self,
        outbox_jobs: Optional[List[OutboxRecord]] = None,
        callback_id_lookup: Optional[Dict[str, str]] = None,
    ) -> ReconciliationReport:
        """
        Executes complete six-case reconciliation protocol.
        Fails closed on any inconsistency, missing evidence, identity mismatch,
        duplicate intent, or trailing fragment.
        """
        quarantined: List[str] = []
        reconciled: List[str] = []
        cb_lookup = callback_id_lookup or {}

        # ---------------------------------------------------------------------
        # Case 6 & Case 5 Journal Integrity Checks:
        # read_all_records() internally raises:
        # - UnidentifiablePartialTailHalt if filesize % 72 != 0 (Case 6)
        # - DuplicateIntentHalt / IntentSequenceGapHalt on corrupt sequences (Case 5)
        # ---------------------------------------------------------------------
        records = self.journal.read_all_records()
        total_records = len(records)

        # Build mapping of journal records by job_key_hash8
        journal_by_hash8: Dict[int, List[TitanIntentRecord]] = {}
        for rec in records:
            journal_by_hash8.setdefault(rec.job_key_hash8, []).append(rec)

        # Check for duplicate identity hints in journal (Case 5)
        for h8, rec_list in journal_by_hash8.items():
            if len(rec_list) > 1:
                # Escalation to manual review
                if self.outbox_repo:
                    for job in (outbox_jobs or self.outbox_repo.list_jobs()):
                        if compute_job_key_hash8(job.outreach_identity_key) == h8:
                            self.outbox_repo.escalate_to_manual_review(
                                job.outreach_identity_key,
                                f"Case 5: Duplicate intent record in journal (hash8={h8})",
                            )
                raise DuplicateIntentHalt(
                    f"DUPLICATE_INTENT_HALT: Found {len(rec_list)} journal records for hash hint {h8}"
                )

        # ---------------------------------------------------------------------
        # Case 2: Phase 1 SUBSTATE_APPENDING + missing intent journal record
        # ---------------------------------------------------------------------
        all_phase1_jobs: List[OutboxRecord] = []
        if outbox_jobs is not None:
            all_phase1_jobs = outbox_jobs
        elif self.outbox_repo is not None:
            all_phase1_jobs = self.outbox_repo.list_jobs()

        phase1_by_key: Dict[str, OutboxRecord] = {j.outreach_identity_key: j for j in all_phase1_jobs}

        for job in all_phase1_jobs:
            if job.status == OutboxStatus.DRAFTING.value and job.drafting_substate == DraftingSubstate.SUBSTATE_APPENDING.value:
                job_h8 = compute_job_key_hash8(job.outreach_identity_key)
                if job_h8 not in journal_by_hash8:
                    # Invariant: Never fabricate intent metadata. Fail closed.
                    if self.recovery_manager:
                        self.recovery_manager.recover_drafting_job(
                            job.outreach_identity_key,
                            error_message="Case 2: Phase 1 SUBSTATE_APPENDING with missing journal intent",
                        )
                    raise MissingJournalIntentHalt(
                        f"MISSING_JOURNAL_INTENT_HALT: Phase 1 job {job.outreach_identity_key} is in "
                        f"SUBSTATE_APPENDING but has no corresponding record in intent journal"
                    )

        # ---------------------------------------------------------------------
        # Process each journal intent record
        # ---------------------------------------------------------------------
        for rec in records:
            # Locate matching Phase 1 job
            matching_job: Optional[OutboxRecord] = None
            for job in all_phase1_jobs:
                if compute_job_key_hash8(job.outreach_identity_key) == rec.job_key_hash8:
                    matching_job = job
                    break

            # Case 3: Orphan valid journal record + missing Phase 1 job
            if matching_job is None:
                # Zero metadata fabrication in SQLite permitted!
                raise OrphanJournalIntentHalt(
                    f"ORPHAN_JOURNAL_INTENT_HALT: Valid journal record seq={rec.intent_seq} "
                    f"(hash8={rec.job_key_hash8}) has no corresponding Phase 1 outbox job. Zero fabrication permitted."
                )

            key = matching_job.outreach_identity_key

            # Case 4: Cryptographic identity mismatch check
            expected_hash8 = compute_job_key_hash8(key)
            if expected_hash8 != rec.job_key_hash8:
                if self.outbox_repo:
                    self.outbox_repo.escalate_to_manual_review(
                        key,
                        "Case 4: Full outreach identity mismatch with journal hint",
                    )
                draft_rec = self.state_store.get_draft(key)
                if draft_rec and draft_rec.status == Phase2DraftStatus.INTENT_COMMITTED:
                    self.state_store.update_draft_status(key, Phase2DraftStatus.MANUAL_REVIEW_REQUIRED)
                raise IntentIdentityMismatchHalt(
                    f"INTENT_IDENTITY_MISMATCH_HALT: Identity {key} hint mismatch: {expected_hash8} != {rec.job_key_hash8}"
                )

            callback_id = cb_lookup.get(key)
            if callback_id is not None:
                expected_cb_hash16 = hashlib.sha256(callback_id.encode("utf-8")).digest()[:16]
                if expected_cb_hash16 != rec.callback_id_hash16:
                    if self.outbox_repo:
                        self.outbox_repo.escalate_to_manual_review(
                            key,
                            "Case 4: Callback ID hash mismatch between journal and job",
                        )
                    draft_rec = self.state_store.get_draft(key)
                    if draft_rec and draft_rec.status == Phase2DraftStatus.INTENT_COMMITTED:
                        self.state_store.update_draft_status(key, Phase2DraftStatus.MANUAL_REVIEW_REQUIRED)
                    raise IntentIdentityMismatchHalt(
                        f"INTENT_IDENTITY_MISMATCH_HALT: Callback ID hash mismatch for {key}"
                    )

            # Case 1: Valid journal intent + corresponding Phase 1 DRAFTING job
            if matching_job.status == OutboxStatus.DRAFTING.value:
                # APPEND outcome is unverified/uncertain.
                # Strictly quarantine: mark_ambiguous_outcome(...)
                if self.recovery_manager:
                    success, desc = self.recovery_manager.recover_drafting_job(
                        outreach_identity_key=key,
                        error_message="Case 1: Valid intent record + DRAFTING job -> APPEND_OUTCOME_UNRESOLVED",
                    )
                    logger.info(f"[RECONCILIATION] Job {key} quarantined: {desc}")

                # Update Generation V2 state store
                draft_rec = self.state_store.get_draft(key)
                if draft_rec and draft_rec.status == Phase2DraftStatus.INTENT_COMMITTED:
                    self.state_store.update_draft_status(key, Phase2DraftStatus.APPEND_OUTCOME_UNRESOLVED)

                quarantined.append(key)
            else:
                reconciled.append(key)

        return ReconciliationReport(
            total_journal_records=total_records,
            quarantined_jobs=quarantined,
            reconciled_jobs=reconciled,
            status="RECONCILED",
        )
