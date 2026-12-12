"""
modules/outbox/staging.py
=========================
Two-phase crash-consistent artifact staging service and startup reconciliation engine.
Strictly implements TAI Rebuild V3.4.2 specifications:
- Invariant 5: Two-phase promotion (raw write to .tmp -> Pillow validation -> atomic os.replace).
- Invariant 7: Zero-Regeneration Rule (orphaned valid thumbnails recovered without regeneration).
- Invariant 8: All incomplete .tmp scratch files purged on application startup.
- Scenarios A–G crash consistency recovery matrix.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from PIL import Image

from modules.outbox.models import (
    DraftingSubstate,
    OutboxRecord,
    OutboxStatus,
    compute_outreach_identity_key,
)

MIN_IMAGE_BYTES = 20480  # 20 KB
MIN_WIDTH = 1280
MIN_HEIGHT = 720
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class ArtifactStagingService:
    """
    Two-Phase Staged Promotion Service.
    Validates temp images before promotion to prevent corrupt canonical storage.
    """

    @staticmethod
    def verify_image(temp_path: str) -> Tuple[int, str]:
        """
        Validates image existence, size, magic bytes, Pillow structure, and dimensions.
        Returns: (file_size_bytes, sha256_checksum)
        Raises: FileNotFoundError, ValueError
        """
        if not os.path.exists(temp_path):
            raise FileNotFoundError(f"Temp image missing: {temp_path}")

        file_size = os.path.getsize(temp_path)
        if file_size < MIN_IMAGE_BYTES:
            raise ValueError(f"Image too small ({file_size} bytes; minimum {MIN_IMAGE_BYTES})")

        with open(temp_path, "rb") as f:
            magic = f.read(8)
            if magic != PNG_MAGIC:
                raise ValueError(f"Invalid PNG magic bytes: {magic!r}")

        with Image.open(temp_path) as img:
            img.verify()
            width, height = img.size
            if width < MIN_WIDTH or height < MIN_HEIGHT:
                raise ValueError(f"Invalid image dimensions: {width}x{height} (minimum {MIN_WIDTH}x{MIN_HEIGHT})")

        # Compute SHA-256 over entire verified file
        h = hashlib.sha256()
        with open(temp_path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        checksum = h.hexdigest()

        return file_size, checksum

    @classmethod
    def verify_and_promote(
        cls,
        temp_path: str,
        canonical_path: str,
        max_replace_retries: int = 5,
    ) -> Tuple[int, str]:
        """
        Validates temporary image and promotes to canonical storage (Invariant 5).
        P1 Correction:
        - Prevents accidental overwriting of existing canonical thumbnails.
        - If destination already exists:
            1. Verifies existing canonical integrity via verify_image().
            2. Compares incoming SHA-256 with existing SHA-256.
            3. If identical: cleans temp file, preserves canonical, returns (size, checksum).
            4. If different: raises FileExistsError("Canonical artifact already exists with conflicting checksum").
        - Synchronized via cross-process promotion lock to prevent concurrent overwrites.
        """
        file_size, checksum = cls.verify_image(temp_path)

        target_dir = os.path.dirname(os.path.abspath(canonical_path))
        os.makedirs(target_dir, exist_ok=True)

        lock_path = canonical_path + ".promo_lock"
        lock_fd = None

        # Acquire exclusive promotion lock
        for attempt in range(max_replace_retries * 5):
            try:
                lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
                break
            except (FileExistsError, OSError):
                time.sleep(0.02 * (attempt + 1))

        if lock_fd is None:
            raise TimeoutError(f"Could not acquire promotion lock for {canonical_path}")

        try:
            # Check if canonical destination already exists
            if os.path.exists(canonical_path):
                # Verify existing destination integrity
                try:
                    existing_size, existing_checksum = cls.verify_image(canonical_path)
                except Exception as exc:
                    raise ValueError(f"Existing canonical file is corrupt: {exc}") from exc

                if existing_checksum == checksum:
                    # Identical artifact already safely in place; discard temp file
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass
                    return existing_size, existing_checksum
                else:
                    # Conflicting content! Strictly preserve existing canonical and reject incoming!
                    raise FileExistsError(
                        f"Canonical artifact already exists with conflicting checksum at {canonical_path} "
                        f"(existing: {existing_checksum}, incoming: {checksum})"
                    )

            # Destination does not exist: atomically replace
            for attempt in range(max_replace_retries):
                try:
                    os.replace(temp_path, canonical_path)
                    break
                except OSError as exc:
                    if attempt == max_replace_retries - 1:
                        raise OSError(f"Failed to atomically promote {temp_path} -> {canonical_path}: {exc}") from exc
                    time.sleep(0.05 * (2 ** attempt))

            return file_size, checksum
        finally:
            if lock_fd is not None:
                try:
                    os.close(lock_fd)
                except OSError:
                    pass
                try:
                    os.remove(lock_path)
                except OSError:
                    pass


def reconcile_startup(
    db_path: str,
    thumbnails_dir: str,
    tmp_dir: str,
    campaign_id: str = "default",
    now_ms: Optional[int] = None,
    _before_quarantine_hook: Optional[Callable[[str], None]] = None,
    _during_quarantine_lock_hook: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Executes idempotent crash consistency startup sweep before launching workers (Invariants 7 & 8).
    Phase 1.2.2 Lease-Safety & Concurrency Corrections:
    - Step 1: Purges orphaned .tmp scratch files.
    - Connects to SQLite and reads active lease coordinates.
    - Step 2: Index and verify existing canonical thumbnails on disk.
        * Wraps live database lease check, quarantine decision, file rename, and status update
          in a cross-process SQLite write-lock (BEGIN IMMEDIATE ... COMMIT).
        * Eliminates TOCTOU race condition: concurrent lease acquisitions across separate
          processes are blocked until quarantine and database update complete.
        * If a valid, unexpired DRAFTING lease now exists, leaves the artifact completely untouched.
    - Step 3a: Lease-aware artifact verification and dead-lease recovery.
        * Rechecks fresh lease state at transaction boundary.
        * Never modifies an unexpired DRAFTING record (expires_ms > now_ms) under any circumstance.
        * Unexpired DRAFTING records preserve worker ownership, lease tokens, fencing tokens, epoch,
          expiration, substate, and reconciliation counters.
        * Expired DRAFTING records in APPENDING or VERIFYING transition to APPEND_OUTCOME_UNRESOLVED.
        * Expired DRAFTING records in PRE_LOOKUP check disk artifact: recover to RELAYED if valid,
          or mark FAILED if missing/corrupt/mismatched.
        * Non-DRAFTING records (PENDING, RELAYED) are checked and marked FAILED if missing,
          corrupt, or mismatched.
    - Step 3b: Atomic orphan thumbnail import using INSERT OR IGNORE with post-conflict content verification.
        * Never silently ignores a conflict with differing checksum.
    """
    if now_ms is None:
        now_ms = int(time.time() * 1000)

    stats = {
        "purged_temp_files": 0,
        "canonical_thumbnails_indexed": 0,
        "corrupt_thumbnails_quarantined": 0,
        "checksum_mismatches_failed": 0,
        "orphans_recovered": 0,
        "missing_artifacts_failed": 0,
        "unexpired_leases_preserved": 0,
        "drafting_jobs_recovered_to_relayed": 0,
        "ambiguous_appends_unresolved": 0,
        "verifying_jobs_entered_reconciliation": 0,
        "drafting_jobs_reset": 0,
        "malformed_lease_records_flagged": 0,
        "orphan_conflicts_detected": 0,
    }

    # Step 1: Clean orphaned .tmp scratch files (Invariant 8)
    if os.path.exists(tmp_dir):
        for fname in os.listdir(tmp_dir):
            if fname.endswith(".tmp"):
                temp_full = os.path.join(tmp_dir, fname)
                try:
                    os.remove(temp_full)
                    stats["purged_temp_files"] += 1
                except OSError:
                    pass

    # Connect to SQLite outbox
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")

    with conn:
        cursor = conn.cursor()
        # Query all campaign jobs with full lease, substate, and fencing coordinates
        cursor.execute(
            """
            SELECT outreach_identity_key, canonical_thumbnail_path, sha256_checksum, status,
                   drafting_substate, fencing_token, lease_epoch, lease_token,
                   lease_expires_at_ms, lease_worker_id, reconciliation_attempts
            FROM outbox_jobs
            WHERE campaign_id = ?
            """,
            (campaign_id,),
        )
        all_job_rows = cursor.fetchall()
        outbox_records = {row[0]: row for row in all_job_rows}

        # Identify actively leased DRAFTING records (Rule 2 & 7: do not modify or quarantine active leases)
        active_drafting_paths = set()
        active_drafting_keys = set()
        for row in all_job_rows:
            key, path, csum, status, substate, fence, epoch, lease_tok, exp_ms, wid, recon = row
            if (
                status == OutboxStatus.DRAFTING.value
                and exp_ms is not None
                and isinstance(exp_ms, (int, float))
                and exp_ms > now_ms
            ):
                active_drafting_keys.add(key)
                if path:
                    active_drafting_paths.add(os.path.abspath(path))

        # Step 2: Index and verify existing canonical thumbnails on disk
        canonical_campaign_dir = os.path.join(thumbnails_dir, campaign_id)
        os.makedirs(canonical_campaign_dir, exist_ok=True)

        disk_artifacts: Dict[str, Tuple[str, int, str]] = {}
        for fname in os.listdir(canonical_campaign_dir):
            if fname.endswith(".png"):
                full_path = os.path.join(canonical_campaign_dir, fname)
                abs_full_path = os.path.abspath(full_path)
                is_actively_leased = abs_full_path in active_drafting_paths

                try:
                    # Verify disk image integrity
                    file_size, checksum = ArtifactStagingService.verify_image(full_path)
                    disk_artifacts[fname] = (full_path, file_size, checksum)
                    stats["canonical_thumbnails_indexed"] += 1
                except Exception:
                    # Controlled test hook immediately before acquiring write lock (Test I)
                    if _before_quarantine_hook is not None:
                        _before_quarantine_hook(full_path)

                    # Dynamic check & quarantine under cross-process SQLite write lock (BEGIN IMMEDIATE)
                    # Serializes concurrent lease acquisitions and eliminates TOCTOU check-to-rename race
                    conn.commit()  # Flush any existing deferred read transaction
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        cursor.execute(
                            """
                            SELECT outreach_identity_key, status, drafting_substate, lease_expires_at_ms
                            FROM outbox_jobs
                            WHERE (canonical_thumbnail_path = ? OR canonical_thumbnail_path = ? OR canonical_thumbnail_path LIKE ?)
                              AND campaign_id = ?
                            """,
                            (full_path, abs_full_path, f"%{fname}", campaign_id),
                        )
                        fresh_row = cursor.fetchone()
                        check_time = now_ms if now_ms is not None else int(time.time() * 1000)
                        is_now_actively_leased = False
                        is_ambiguous_substate = False
                        matched_key = None

                        if fresh_row:
                            matched_key, f_status, f_substate, f_exp = fresh_row[0], fresh_row[1], fresh_row[2], fresh_row[3]
                            if (
                                f_status == OutboxStatus.DRAFTING.value
                                and f_exp is not None
                                and isinstance(f_exp, (int, float))
                                and f_exp > check_time
                            ):
                                is_now_actively_leased = True
                                active_drafting_paths.add(abs_full_path)
                            elif f_status == OutboxStatus.DRAFTING.value and f_substate in (
                                DraftingSubstate.SUBSTATE_APPENDING.value,
                                DraftingSubstate.SUBSTATE_APPEND_ACKNOWLEDGED.value,
                                DraftingSubstate.SUBSTATE_VERIFYING.value,
                            ):
                                is_ambiguous_substate = True

                        # Controlled test hook while write lock is actively held (Test J)
                        if _during_quarantine_lock_hook is not None:
                            _during_quarantine_lock_hook(full_path)

                        # Rule 7: If actively leased (either initially or via concurrent acquisition), NEVER quarantine!
                        if is_actively_leased or is_now_actively_leased or is_ambiguous_substate:
                            conn.execute("COMMIT")
                        else:
                            corrupt_path = full_path + ".corrupt"
                            try:
                                if os.path.exists(corrupt_path):
                                    os.remove(corrupt_path)
                                os.rename(full_path, corrupt_path)
                                stats["corrupt_thumbnails_quarantined"] += 1
                            except OSError:
                                pass

                            # Mark database job FAILED while holding write lock so concurrent workers
                            # cannot claim the corrupt/quarantined artifact
                            if matched_key:
                                cursor.execute(
                                    """
                                    UPDATE outbox_jobs
                                    SET status = 'FAILED',
                                        error_message = 'CORRUPT_CANONICAL_ARTIFACT_QUARANTINED',
                                        updated_at = datetime('now')
                                    WHERE outreach_identity_key = ?
                                      AND (
                                          status IN ('PENDING', 'RELAYED')
                                          OR (status = 'DRAFTING' AND lease_expires_at_ms <= ?)
                                      )
                                    """,
                                    (matched_key, check_time),
                                )
                            conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise

        # Step 3a: Lease-aware artifact verification and dead-lease recovery
        for outbox_key, row in outbox_records.items():
            # Query fresh job state at boundary to protect against concurrent lease updates
            cursor.execute(
                """
                SELECT outreach_identity_key, canonical_thumbnail_path, sha256_checksum, status,
                       drafting_substate, fencing_token, lease_epoch, lease_token,
                       lease_expires_at_ms, lease_worker_id, reconciliation_attempts
                FROM outbox_jobs
                WHERE outreach_identity_key = ?
                """,
                (outbox_key,),
            )
            fresh_job = cursor.fetchone()
            if fresh_job:
                (
                    key, path, stored_checksum, status,
                    substate, fence, epoch, lease_tok,
                    expires_ms, worker_id, recon_attempts
                ) = fresh_job
            else:
                (
                    key, path, stored_checksum, status,
                    substate, fence, epoch, lease_tok,
                    expires_ms, worker_id, recon_attempts
                ) = row

            # RULE 2 & 3: NEVER modify an unexpired DRAFTING record!
            # Preserve all database fields, worker ownership, lease tokens, fencing, epoch, expiration, substate.
            if (
                status == OutboxStatus.DRAFTING.value
                and expires_ms is not None
                and isinstance(expires_ms, (int, float))
                and expires_ms > now_ms
            ):
                stats["unexpired_leases_preserved"] += 1
                continue

            # Flag missing or malformed lease expiry on DRAFTING records
            if status == OutboxStatus.DRAFTING.value and (
                expires_ms is None or not isinstance(expires_ms, (int, float)) or expires_ms <= 0
            ):
                stats["malformed_lease_records_flagged"] += 1
                continue

            # Handle expired DRAFTING records (lease_expires_at_ms <= now_ms)
            if status == OutboxStatus.DRAFTING.value:
                if substate == DraftingSubstate.SUBSTATE_APPENDING.value:
                    # Crash during active APPEND: transition to APPEND_OUTCOME_UNRESOLVED
                    cursor.execute(
                        """
                        UPDATE outbox_jobs
                        SET status = 'APPEND_OUTCOME_UNRESOLVED',
                            lease_worker_id = NULL,
                            lease_token = NULL,
                            lease_expires_at_ms = NULL,
                            error_message = 'CRASH_DURING_APPEND_UNRESOLVED',
                            reconciliation_attempts = reconciliation_attempts + 1,
                            reconciliation_last_checked_at_ms = ?,
                            updated_at = datetime('now')
                        WHERE outreach_identity_key = ?
                          AND fencing_token = ?
                          AND lease_epoch = ?
                          AND lease_token = ?
                          AND lease_expires_at_ms <= ?
                          AND status = 'DRAFTING'
                        """,
                        (now_ms, outbox_key, fence, epoch, lease_tok, now_ms),
                    )
                    if cursor.rowcount == 1:
                        stats["ambiguous_appends_unresolved"] += 1
                        stats["drafting_jobs_reset"] += 1
                    continue

                elif substate in (
                    DraftingSubstate.SUBSTATE_APPEND_ACKNOWLEDGED.value,
                    DraftingSubstate.SUBSTATE_VERIFYING.value,
                ):
                    # Server acknowledged APPEND or verifying UID: enter read-only reconciliation
                    cursor.execute(
                        """
                        UPDATE outbox_jobs
                        SET status = 'APPEND_OUTCOME_UNRESOLVED',
                            lease_worker_id = NULL,
                            lease_token = NULL,
                            lease_expires_at_ms = NULL,
                            error_message = ?,
                            reconciliation_attempts = reconciliation_attempts + 1,
                            reconciliation_last_checked_at_ms = ?,
                            updated_at = datetime('now')
                        WHERE outreach_identity_key = ?
                          AND fencing_token = ?
                          AND lease_epoch = ?
                          AND lease_token = ?
                          AND lease_expires_at_ms <= ?
                          AND status = 'DRAFTING'
                        """,
                        (f"CRASH_DURING_{substate}_AWAITING_RECONCILIATION", now_ms, outbox_key, fence, epoch, lease_tok, now_ms),
                    )
                    if cursor.rowcount == 1:
                        stats["verifying_jobs_entered_reconciliation"] += 1
                        stats["drafting_jobs_reset"] += 1
                    continue

                elif substate in (
                    DraftingSubstate.SUBSTATE_CLAIMED.value,
                    DraftingSubstate.SUBSTATE_PRE_LOOKUP.value,
                    None,
                ):
                    # Expired PRE_LOOKUP (no APPEND possible). Check artifact state:
                    if not os.path.exists(path):
                        cursor.execute(
                            """
                            UPDATE outbox_jobs
                            SET status = 'FAILED',
                                drafting_substate = NULL,
                                lease_worker_id = NULL,
                                lease_token = NULL,
                                lease_expires_at_ms = NULL,
                                error_message = 'MISSING_CANONICAL_ARTIFACT',
                                updated_at = datetime('now')
                            WHERE outreach_identity_key = ?
                              AND fencing_token = ?
                              AND lease_epoch = ?
                              AND lease_token = ?
                              AND lease_expires_at_ms <= ?
                              AND status = 'DRAFTING'
                            """,
                            (outbox_key, fence, epoch, lease_tok, now_ms),
                        )
                        if cursor.rowcount == 1:
                            stats["missing_artifacts_failed"] += 1
                            stats["drafting_jobs_reset"] += 1
                    else:
                        try:
                            disk_size, disk_checksum = ArtifactStagingService.verify_image(path)
                            if disk_checksum != stored_checksum:
                                cursor.execute(
                                    """
                                    UPDATE outbox_jobs
                                    SET status = 'FAILED',
                                        drafting_substate = NULL,
                                        lease_worker_id = NULL,
                                        lease_token = NULL,
                                        lease_expires_at_ms = NULL,
                                        error_message = ?,
                                        updated_at = datetime('now')
                                    WHERE outreach_identity_key = ?
                                      AND fencing_token = ?
                                      AND lease_epoch = ?
                                      AND lease_token = ?
                                      AND lease_expires_at_ms <= ?
                                      AND status = 'DRAFTING'
                                    """,
                                    (
                                        f"CHECKSUM_MISMATCH: stored {stored_checksum} but disk is {disk_checksum}",
                                        outbox_key, fence, epoch, lease_tok, now_ms,
                                    ),
                                )
                                if cursor.rowcount == 1:
                                    stats["checksum_mismatches_failed"] += 1
                                    stats["drafting_jobs_reset"] += 1
                            else:
                                # Valid artifact and expired lease in PRE_LOOKUP -> recover to RELAYED
                                cursor.execute(
                                    """
                                    UPDATE outbox_jobs
                                    SET status = 'RELAYED',
                                        drafting_substate = NULL,
                                        lease_worker_id = NULL,
                                        lease_token = NULL,
                                        lease_expires_at_ms = NULL,
                                        updated_at = datetime('now')
                                    WHERE outreach_identity_key = ?
                                      AND fencing_token = ?
                                      AND lease_epoch = ?
                                      AND lease_token = ?
                                      AND lease_expires_at_ms <= ?
                                      AND status = 'DRAFTING'
                                    """,
                                    (outbox_key, fence, epoch, lease_tok, now_ms),
                                )
                                if cursor.rowcount == 1:
                                    stats["drafting_jobs_recovered_to_relayed"] += 1
                                    stats["drafting_jobs_reset"] += 1
                        except Exception as exc:
                            cursor.execute(
                                """
                                UPDATE outbox_jobs
                                SET status = 'FAILED',
                                    drafting_substate = NULL,
                                    lease_worker_id = NULL,
                                    lease_token = NULL,
                                    lease_expires_at_ms = NULL,
                                    error_message = ?,
                                    updated_at = datetime('now')
                                WHERE outreach_identity_key = ?
                                  AND fencing_token = ?
                                  AND lease_epoch = ?
                                  AND lease_token = ?
                                  AND lease_expires_at_ms <= ?
                                  AND status = 'DRAFTING'
                                """,
                                (f"CORRUPT_CANONICAL_ARTIFACT: {exc}", outbox_key, fence, epoch, lease_tok, now_ms),
                            )
                            if cursor.rowcount == 1:
                                stats["corrupt_thumbnails_quarantined"] += 1
                                stats["drafting_jobs_reset"] += 1
                    continue

            # Handle NON-DRAFTING records (PENDING, RELAYED)
            if status in (OutboxStatus.PENDING.value, OutboxStatus.RELAYED.value):
                if not os.path.exists(path):
                    cursor.execute(
                        """
                        UPDATE outbox_jobs
                        SET status = 'FAILED',
                            error_message = 'MISSING_CANONICAL_ARTIFACT',
                            updated_at = datetime('now')
                        WHERE outreach_identity_key = ?
                          AND status IN ('PENDING', 'RELAYED')
                        """,
                        (outbox_key,),
                    )
                    if cursor.rowcount == 1:
                        stats["missing_artifacts_failed"] += 1
                else:
                    try:
                        disk_size, disk_checksum = ArtifactStagingService.verify_image(path)
                        if disk_checksum != stored_checksum:
                            cursor.execute(
                                """
                                UPDATE outbox_jobs
                                SET status = 'FAILED',
                                    error_message = ?,
                                    updated_at = datetime('now')
                                WHERE outreach_identity_key = ?
                                  AND status IN ('PENDING', 'RELAYED')
                                """,
                                (
                                    f"CHECKSUM_MISMATCH: stored {stored_checksum} but disk is {disk_checksum}",
                                    outbox_key,
                                ),
                            )
                            if cursor.rowcount == 1:
                                stats["checksum_mismatches_failed"] += 1
                    except Exception as exc:
                        corrupt_path = path + ".corrupt"
                        try:
                            if os.path.exists(corrupt_path):
                                os.remove(corrupt_path)
                            os.rename(path, corrupt_path)
                        except OSError:
                            pass
                        cursor.execute(
                            """
                            UPDATE outbox_jobs
                            SET status = 'FAILED',
                                error_message = ?,
                                updated_at = datetime('now')
                            WHERE outreach_identity_key = ?
                              AND status IN ('PENDING', 'RELAYED')
                            """,
                            (f"CORRUPT_CANONICAL_ARTIFACT: {exc}", outbox_key),
                        )
                        if cursor.rowcount == 1:
                            stats["corrupt_thumbnails_quarantined"] += 1

        # Step 3b: Recover orphaned disk files without regeneration (Scenario C / Invariant 7)
        for fname, (full_path, size, checksum) in disk_artifacts.items():
            base = fname[:-4]  # Remove .png
            if "_" in base:
                parts = base.split("_", 1)
                creator_id, video_id = parts[0], parts[1]
                outreach_key = compute_outreach_identity_key(campaign_id, creator_id, video_id)

                if outreach_key not in outbox_records:
                    # Orphaned valid image -> Register into outbox without regenerating!
                    # Atomic conflict-safe insert (Phase 1.2.1 P1 Concurrency Fix)
                    cursor.execute(
                        """
                        INSERT OR IGNORE INTO outbox_jobs (
                            outreach_identity_key, campaign_id, creator_id, video_id,
                            creator_name, channel_email, video_title, video_url,
                            canonical_thumbnail_path, file_size_bytes, sha256_checksum,
                            status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, '', ?, '', ?, ?, ?, 'PENDING', datetime('now'), datetime('now'))
                        """,
                        (
                            outreach_key, campaign_id, creator_id, video_id,
                            creator_id, video_id, full_path, size, checksum
                        ),
                    )
                    if cursor.rowcount == 1:
                        stats["orphans_recovered"] += 1
                        outbox_records[outreach_key] = (full_path, checksum, OutboxStatus.PENDING.value)
                    else:
                        # Conflict occurred: another concurrent reconciler or process inserted this record.
                        # Rule 3: Re-read the existing record and verify its identity, canonical path, and checksum.
                        cursor.execute(
                            """
                            SELECT outreach_identity_key, canonical_thumbnail_path, sha256_checksum, status
                            FROM outbox_jobs
                            WHERE outreach_identity_key = ?
                            """,
                            (outreach_key,),
                        )
                        existing_row = cursor.fetchone()
                        if existing_row:
                            existing_key, existing_path, existing_csum, existing_status = existing_row
                            # Rule 4 & 5: Never silently ignore a conflicting record with different artifact content.
                            if existing_csum != checksum:
                                cursor.execute(
                                    """
                                    UPDATE outbox_jobs
                                    SET status = 'FAILED',
                                        error_message = ?,
                                        updated_at = datetime('now')
                                    WHERE outreach_identity_key = ?
                                    """,
                                    (
                                        f"CONCURRENT_ORPHAN_CONFLICT: existing checksum {existing_csum} != incoming disk artifact {checksum}",
                                        outreach_key,
                                    ),
                                )
                                stats["checksum_mismatches_failed"] += 1
                                stats["orphan_conflicts_detected"] += 1
                            else:
                                # Identical artifact content already registered safely
                                outbox_records[outreach_key] = (existing_path, existing_csum, existing_status)

    conn.close()
    return stats
