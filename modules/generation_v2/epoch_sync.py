"""
modules/generation_v2/epoch_sync.py
===================================

Phase 2 Three-Store Epoch Synchronization & B1-B11 Crash Recovery.
Strictly implements Revision 4.5 Section 5, 6, 10, and Section 14.2 Milestone 5:
- Three physical epoch stores:
  1. data/runtime/executor_epoch.state (64 bytes)
  2. data/runtime/executor_epoch.state.bak (64 bytes)
  3. generation_v2.db:phase2_executor_epochs (SQLite WAL store)
- Exact 64-byte binary state format: "!4s I Q Q Q 16s 16s"
  * magic: b"TEPC" (4 bytes)
  * version: 1 (uint32, 4 bytes)
  * epoch: Authoritative Executor Epoch >= 1 (uint64, 8 bytes)
  * monotonic_counter: Monotonic State Mutation Counter >= 1 (uint64, 8 bytes)
  * timestamp_ns: UTC timestamp in nanoseconds (uint64, 8 bytes)
  * reserved: Padding b"\\x00" * 16 (16 bytes)
  * checksum16: SHA256(Record[0:48])[:16] (16 bytes)
- Win32 FlushFileBuffers + MoveFileExW atomic swaps
- Authoritative 11-row crash matrix and B1-B11 recovery rules
- Fail-closed halts on corruption, snapshot rollbacks, or multi-step database lag
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import sys
import time
from dataclasses import dataclass
from typing import Optional, Tuple, Union
from loguru import logger

from modules.generation_v2.artifact_staging import _win32_move_file
from modules.generation_v2.journal import _win32_flush_file
from modules.generation_v2.state_store import (
    EpochRecord,
    GenerationV2StateStore,
    now_utc_ms,
)
from modules.generation_v2.sync import NamedMutex

# -----------------------------------------------------------------------------
# 64-Byte Binary Epoch Format Constants
# -----------------------------------------------------------------------------
EPOCH_MAGIC = b"TEPC"
EPOCH_VERSION = 1
EPOCH_RECORD_FORMAT = "!4s I Q Q Q 16s 16s"
EPOCH_RECORD_SIZE = 64
EPOCH_PAYLOAD_SIZE = 48
EPOCH_CHECKSUM_SIZE = 16

assert struct.calcsize(EPOCH_RECORD_FORMAT) == EPOCH_RECORD_SIZE, f"Format size must be 64, got {struct.calcsize(EPOCH_RECORD_FORMAT)}"


# -----------------------------------------------------------------------------
# Exceptions
# -----------------------------------------------------------------------------
class EpochSyncError(Exception):
    """Base exception for epoch synchronization errors."""
    pass


class CorruptEpochRecordError(EpochSyncError):
    """Raised when an epoch binary file fails format or checksum verification."""
    pass


class EpochDbAheadOfFilesHalt(EpochSyncError):
    """Raised when SQLite database epoch is ahead of both binary files (illegal rollback/tamper)."""
    pass


class EpochDbMultiStepLagHalt(EpochSyncError):
    """Raised when SQLite database lags behind binary files by more than 1 step."""
    pass


class TotalEpochStoreCorruptionHalt(EpochSyncError):
    """Raised when both primary and backup binary epoch state files are corrupted or unreadable."""
    pass


class DatabaseCorruptionLockdown(EpochSyncError):
    """Raised when SQLite database is corrupt or unreadable; automatic recreation forbidden."""
    pass


class AmbiguousEpochStateHalt(EpochSyncError):
    """Raised when binary files are in an unresolvable or ambiguous state."""
    pass


# -----------------------------------------------------------------------------
# 64-Byte Binary Epoch State Record
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class EpochStateRecord:
    """
    Exact 64-byte binary record representing authoritative executor epoch state.
    Packed as: !4s I Q Q Q 16s 16s (Big-Endian network byte order).
    """
    magic: bytes
    version: int
    epoch: int
    monotonic_counter: int
    timestamp_ns: int
    reserved: bytes
    checksum16: bytes

    @classmethod
    def create(
        cls,
        epoch: int,
        monotonic_counter: int,
        timestamp_ns: Optional[int] = None,
    ) -> EpochStateRecord:
        """Creates a new EpochStateRecord and computes SHA-256 checksum over bytes 0..47."""
        if epoch < 1:
            raise ValueError(f"epoch must be >= 1, got {epoch}")
        if monotonic_counter < 1:
            raise ValueError(f"monotonic_counter must be >= 1, got {monotonic_counter}")

        ts_ns = timestamp_ns if timestamp_ns is not None else time.time_ns()
        reserved = b"\x00" * 16

        payload = struct.pack(
            "!4s I Q Q Q 16s",
            EPOCH_MAGIC,
            EPOCH_VERSION,
            epoch,
            monotonic_counter,
            ts_ns,
            reserved,
        )
        assert len(payload) == EPOCH_PAYLOAD_SIZE

        checksum16 = hashlib.sha256(payload).digest()[:16]
        assert len(checksum16) == EPOCH_CHECKSUM_SIZE

        return cls(
            magic=EPOCH_MAGIC,
            version=EPOCH_VERSION,
            epoch=epoch,
            monotonic_counter=monotonic_counter,
            timestamp_ns=ts_ns,
            reserved=reserved,
            checksum16=checksum16,
        )

    def pack(self) -> bytes:
        """Serializes record to exactly 64 bytes."""
        raw = struct.pack(
            EPOCH_RECORD_FORMAT,
            self.magic,
            self.version,
            self.epoch,
            self.monotonic_counter,
            self.timestamp_ns,
            self.reserved,
            self.checksum16,
        )
        assert len(raw) == EPOCH_RECORD_SIZE
        return raw

    @classmethod
    def unpack(cls, raw: bytes) -> EpochStateRecord:
        """Deserializes and validates a 64-byte binary Epoch Record."""
        if len(raw) != EPOCH_RECORD_SIZE:
            raise CorruptEpochRecordError(
                f"Invalid epoch record size: expected {EPOCH_RECORD_SIZE} bytes, got {len(raw)}"
            )

        magic, version, epoch, counter, ts_ns, reserved, checksum16 = struct.unpack(
            EPOCH_RECORD_FORMAT,
            raw,
        )

        if magic != EPOCH_MAGIC:
            raise CorruptEpochRecordError(f"Invalid epoch magic: expected {EPOCH_MAGIC!r}, got {magic!r}")

        if version != EPOCH_VERSION:
            raise CorruptEpochRecordError(f"Invalid epoch version: expected {EPOCH_VERSION}, got {version}")

        if reserved != b"\x00" * 16:
            raise CorruptEpochRecordError("Reserved padding field must be zero bytes")

        # Validate SHA-256 checksum over bytes 0..47
        expected_checksum16 = hashlib.sha256(raw[:EPOCH_PAYLOAD_SIZE]).digest()[:16]
        if checksum16 != expected_checksum16:
            raise CorruptEpochRecordError(
                f"Epoch checksum mismatch (stored: {checksum16.hex()}, computed: {expected_checksum16.hex()})"
            )

        return cls(
            magic=magic,
            version=version,
            epoch=epoch,
            monotonic_counter=counter,
            timestamp_ns=ts_ns,
            reserved=reserved,
            checksum16=checksum16,
        )


# -----------------------------------------------------------------------------
# Three-Store Epoch Manager & Crash Recovery Engine
# -----------------------------------------------------------------------------
class ThreeStoreEpochManager:
    """
    Coordinates epoch persistence and crash recovery across all three stores:
      1. Primary binary file: data/runtime/executor_epoch.state (64 bytes)
      2. Backup binary file:  data/runtime/executor_epoch.state.bak (64 bytes)
      3. SQLite table:        generation_v2.db:phase2_executor_epochs
    """

    def __init__(
        self,
        primary_path: Union[str, Path] = "data/runtime/executor_epoch.state",
        backup_path: Union[str, Path] = "data/runtime/executor_epoch.state.bak",
        state_store: Optional[GenerationV2StateStore] = None,
        named_mutex: Optional[NamedMutex] = None,
    ):
        self.primary_path = Path(primary_path).resolve()
        self.backup_path = Path(backup_path).resolve()
        self.primary_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_path.parent.mkdir(parents=True, exist_ok=True)

        self.state_store = state_store or GenerationV2StateStore()
        self.named_mutex = named_mutex or NamedMutex()

    # -------------------------------------------------------------------------
    # State File I/O & Atomic Swaps
    # -------------------------------------------------------------------------
    def read_state_file(self, path: Path) -> Tuple[Optional[EpochStateRecord], bool]:
        """
        Reads and validates an epoch state file.
        Returns: (record: Optional[EpochStateRecord], is_valid: bool)
          - If file does not exist: (None, True) [clean uninitialized]
          - If file exists and valid: (record, True)
          - If file exists but corrupt/torn: (None, False)
        """
        if not path.exists():
            return None, True

        try:
            raw = path.read_bytes()
            if len(raw) != EPOCH_RECORD_SIZE:
                return None, False
            record = EpochStateRecord.unpack(raw)
            return record, True
        except (CorruptEpochRecordError, OSError):
            return None, False

    def write_state_file_atomic(self, target_path: Path, record: EpochStateRecord) -> None:
        """
        Atomically writes a 64-byte epoch record via temporary staging and MoveFileExW.
        Enforces FlushFileBuffers prior to pointer swap.
        """
        tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
        raw = record.pack()

        # Step 1: Write to temp file and flush to disk
        with open(tmp_path, "wb") as f:
            f.write(raw)
            f.flush()
            _win32_flush_file(f.fileno())

        # Step 2: Atomic rename using Win32 MoveFileExW
        success, err = _win32_move_file(tmp_path, target_path)
        if not success:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise OSError(f"MoveFileExW failed for {tmp_path} -> {target_path} (Win32 Error: {err})")

    # -------------------------------------------------------------------------
    # Epoch Advancement Sequence (Section 6.2 Six-Step Pipeline)
    # -------------------------------------------------------------------------
    def advance_epoch(self, new_epoch: int) -> EpochStateRecord:
        """
        Advances authoritative executor epoch across all three stores.
        Enforces continuous Named Mutex scope and full durability checkpoints.
        """
        with self.named_mutex.acquire_context(timeout_seconds=15.0):
            pri_rec, pri_ok = self.read_state_file(self.primary_path)
            current_epoch = pri_rec.epoch if (pri_rec and pri_ok) else 0
            current_counter = pri_rec.monotonic_counter if (pri_rec and pri_ok) else 0

            if new_epoch <= current_epoch:
                raise ValueError(
                    f"New epoch {new_epoch} must be strictly greater than current epoch {current_epoch}"
                )

            new_counter = current_counter + 1
            new_record = EpochStateRecord.create(
                epoch=new_epoch,
                monotonic_counter=new_counter,
            )

            # Step 1: Atomic write to primary file
            self.write_state_file_atomic(self.primary_path, new_record)
            verify_pri, pri_valid = self.read_state_file(self.primary_path)
            if not pri_valid or verify_pri is None or verify_pri.epoch != new_epoch:
                raise EpochSyncError("Primary state file write-back verification failed")

            # Step 2: Atomic write to backup file
            self.write_state_file_atomic(self.backup_path, new_record)
            verify_bak, bak_valid = self.read_state_file(self.backup_path)
            if not bak_valid or verify_bak is None or verify_bak.epoch != new_epoch:
                raise EpochSyncError("Backup state file write-back verification failed")

            # Step 3: Commit to SQLite with elevated durability (synchronous=FULL) & checkpoint
            db_rec = self.state_store.reconcile_epoch(
                authoritative_epoch=new_epoch,
                monotonic_counter=new_counter,
            )
            if db_rec.epoch != new_epoch:
                raise EpochSyncError("SQLite database commit read-back verification failed")

            logger.info(f"[EPOCH_SYNC] Authoritatively advanced to epoch {new_epoch} (counter={new_counter})")
            return new_record

    # -------------------------------------------------------------------------
    # Three-Store Crash Reconciliation (B1-B11 Matrix & Section 6.3)
    # -------------------------------------------------------------------------
    def reconcile_three_stores(self) -> Tuple[int, str]:
        """
        Reconciles durable epoch across primary file, backup file, and SQLite database.
        Implements B1-B11 crash boundary matrix and Section 6.3 authoritative 11 scenarios.
        Returns: (authoritative_epoch: int, status: str)
        """
        # Step 0: Discard unpromoted temporary state files (.tmp)
        for p in [self.primary_path, self.backup_path]:
            tmp_p = p.with_suffix(p.suffix + ".tmp")
            if tmp_p.exists():
                try:
                    tmp_p.unlink(missing_ok=True)
                    logger.info(f"[EPOCH_SYNC] Cleaned unpromoted scratch file {tmp_p.name}")
                except OSError:
                    pass

        # Step 1: Read and validate primary and backup binary files
        pri_rec, pri_ok = self.read_state_file(self.primary_path)
        bak_rec, bak_ok = self.read_state_file(self.backup_path)

        # Scenario 11: Total corruption (both primary and backup corrupt)
        if not pri_ok and not bak_ok:
            raise TotalEpochStoreCorruptionHalt(
                "TOTAL_EPOCH_STORE_CORRUPTION_HALT: Both primary and backup binary epoch state files are corrupted"
            )

        # Step 2: Read SQLite store
        try:
            db_rec = self.state_store.get_current_epoch()
        except Exception as exc:
            raise DatabaseCorruptionLockdown(
                f"DATABASE_CORRUPTION_LOCKDOWN: SQLite database generation_v2.db is unreadable: {exc}"
            ) from exc

        # Scenario 11 part B: Files missing and DB missing -> initialize brand new
        if pri_rec is None and bak_rec is None and db_rec is None:
            init_rec = self.advance_epoch(new_epoch=1)
            return init_rec.epoch, "INITIALIZED"

        # Determine authoritative binary epoch based on B1-B11 rules
        auth_epoch: int = 0
        auth_counter: int = 0

        if pri_ok and pri_rec is not None and bak_ok and bak_rec is not None:
            if pri_rec.epoch == bak_rec.epoch:
                # Both files agree (Scenario 1, 2, 5, 6)
                auth_epoch = pri_rec.epoch
                auth_counter = max(pri_rec.monotonic_counter, bak_rec.monotonic_counter)
            elif pri_rec.epoch == bak_rec.epoch + 1:
                # Boundary B5: Primary rename committed, backup pending sync (Scenario 3, 4)
                auth_epoch = pri_rec.epoch
                auth_counter = pri_rec.monotonic_counter
                # Repair backup from primary
                self.write_state_file_atomic(self.backup_path, pri_rec)
                logger.info(f"[EPOCH_SYNC] Re-synchronized backup file to E+1 ({auth_epoch})")
            else:
                # Ambiguous non-consecutive desync
                raise AmbiguousEpochStateHalt(
                    f"AMBIGUOUS_EPOCH_STATE_HALT: Primary epoch {pri_rec.epoch} and backup {bak_rec.epoch} are in conflicting desync"
                )

        elif pri_ok and pri_rec is not None and not bak_ok:
            # Primary valid, backup corrupt (Scenario 4 / B7-B9)
            auth_epoch = pri_rec.epoch
            auth_counter = pri_rec.monotonic_counter
            # Repair backup from primary
            self.write_state_file_atomic(self.backup_path, pri_rec)
            logger.info(f"[EPOCH_SYNC] Repaired corrupted backup file from primary ({auth_epoch})")

        elif not pri_ok and bak_ok and bak_rec is not None:
            # Primary corrupt, backup valid (Rule 3 / B4 crash)
            auth_epoch = bak_rec.epoch
            auth_counter = bak_rec.monotonic_counter
            # Repair primary from backup
            self.write_state_file_atomic(self.primary_path, bak_rec)
            logger.info(f"[EPOCH_SYNC] Repaired corrupted primary file from backup ({auth_epoch})")

        elif pri_rec is not None and bak_rec is None:
            # Only primary exists
            auth_epoch = pri_rec.epoch
            auth_counter = pri_rec.monotonic_counter
            self.write_state_file_atomic(self.backup_path, pri_rec)

        elif bak_rec is not None and pri_rec is None:
            # Only backup exists
            auth_epoch = bak_rec.epoch
            auth_counter = bak_rec.monotonic_counter
            self.write_state_file_atomic(self.primary_path, bak_rec)

        assert auth_epoch >= 1, "Authoritative epoch must be >= 1"

        # Step 3: Reconcile against SQLite database store
        if db_rec is None:
            # Scenario 9: Missing SQLite epoch row
            self.state_store.reconcile_epoch(authoritative_epoch=auth_epoch, monotonic_counter=auth_counter)
            logger.info(f"[EPOCH_SYNC] Reconciled missing SQLite epoch row to {auth_epoch}")
            return auth_epoch, "RECONCILED_MISSING_DB_ROW"

        db_epoch = db_rec.epoch

        # Scenario 7: SQLite DB ahead of both binary files (Illegal rollback / tamper)
        if db_epoch > auth_epoch:
            raise EpochDbAheadOfFilesHalt(
                f"EPOCH_DB_AHEAD_OF_FILES_HALT: SQLite DB epoch ({db_epoch}) is ahead of binary files ({auth_epoch}). "
                f"Indicates storage rollback or database tampering."
            )

        # Scenario 8: SQLite DB lags by more than 1 step
        if auth_epoch - db_epoch > 1:
            raise EpochDbMultiStepLagHalt(
                f"EPOCH_DB_MULTI_STEP_LAG_HALT: SQLite DB epoch ({db_epoch}) lags behind binary files ({auth_epoch}) by {auth_epoch - db_epoch} steps (>1)"
            )

        # Scenario 3, 4, 5: SQLite DB lags by exactly 1 step (crash before DB commit)
        if auth_epoch - db_epoch == 1:
            self.state_store.reconcile_epoch(authoritative_epoch=auth_epoch, monotonic_counter=auth_counter)
            logger.info(f"[EPOCH_SYNC] Reconciled SQLite DB from {db_epoch} to {auth_epoch}")
            return auth_epoch, "RECONCILED_DB_STEP_LAG"

        # Scenario 1, 6: All three stores agree
        if auth_epoch == db_epoch:
            return auth_epoch, "QUIESCENT"

        return auth_epoch, "QUIESCENT"
