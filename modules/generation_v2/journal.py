"""
modules/generation_v2/journal.py
================================

Phase 2 Standalone Titan Intent Journal (Exact 72-Byte Binary Format).
Strictly implements Revision 4.5 Section 9, Section 7, and Section 14.2 Milestone 4:
- Journal file: data/runtime/titan_intent.journal
- Binary record struct format: "!4s I Q Q Q Q 16s 16s" (Exactly 72 Bytes, Big-Endian)
- Fields:
  * magic: b"TINT" (4 bytes)
  * version: 1 (uint32, 4 bytes)
  * intent_seq: Monotonic sequence >= 1 (uint64, 8 bytes)
  * epoch: Authorizing Gen V2 Executor Epoch >= 1 (uint64, 8 bytes)
  * job_key_hash8: Truncated hash of outbox job key (uint64, 8 bytes)
  * timestamp_ns: Creation timestamp in nanoseconds (uint64, 8 bytes)
  * callback_id_hash16: SHA256(callback_id)[:16] (16 raw bytes)
  * checksum16: SHA256(Record[0:56])[:16] (16 raw bytes)
- Win32 FlushFileBuffers durability after append
- Strict sequence monotonicity, torn-write detection, and fail-closed corrupt halts
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import msvcrt
import os
from pathlib import Path
import shutil
import struct
import sys
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple, Union
from loguru import logger

# -----------------------------------------------------------------------------
# Journal Format Constants
# -----------------------------------------------------------------------------
JOURNAL_MAGIC = b"TINT"
JOURNAL_VERSION = 1
RECORD_FORMAT = "!4s I Q Q Q Q 16s 16s"
RECORD_SIZE = 72
PAYLOAD_SIZE = 56
CHECKSUM_SIZE = 16

assert struct.calcsize(RECORD_FORMAT) == RECORD_SIZE, f"RECORD_FORMAT size must be 72, got {struct.calcsize(RECORD_FORMAT)}"


# -----------------------------------------------------------------------------
# Win32 FlushFileBuffers
# -----------------------------------------------------------------------------
def _win32_flush_file(fd: int) -> bool:
    """Invokes Win32 FlushFileBuffers on the underlying OS file handle."""
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        FlushFileBuffers = kernel32.FlushFileBuffers
        FlushFileBuffers.argtypes = [wintypes.HANDLE]
        FlushFileBuffers.restype = wintypes.BOOL

        try:
            h_file = msvcrt.get_osfhandle(fd)
            if h_file and h_file != -1:
                return bool(FlushFileBuffers(h_file))
        except Exception as exc:
            logger.warning(f"[JOURNAL] FlushFileBuffers error: {exc}")
    else:
        try:
            os.fsync(fd)
            return True
        except OSError:
            pass
    return False


# -----------------------------------------------------------------------------
# Exceptions
# -----------------------------------------------------------------------------
class JournalError(Exception):
    """Base exception for journal operations."""
    pass


class InvalidJournalMagicError(JournalError):
    """Raised when record magic bytes do not equal b'TINT'."""
    pass


class InvalidJournalVersionError(JournalError):
    """Raised when record format version does not equal 1."""
    pass


class CorruptIntentRecordHalt(JournalError):
    """Raised when a complete 72-byte record fails SHA-256 checksum verification."""
    pass


class IntentSequenceGapHalt(JournalError):
    """Raised when an intent sequence gap is detected (seq != prev_seq + 1)."""
    pass


class OutOfOrderIntentHalt(JournalError):
    """Raised when an intent sequence is non-monotonic or goes backward."""
    pass


class DuplicateIntentHalt(JournalError):
    """Raised when an intent record with an already committed sequence is submitted."""
    pass


class UnidentifiablePartialTailHalt(JournalError):
    """Raised when journal file contains a trailing torn-write fragment (filesize % 72 != 0)."""
    pass


# -----------------------------------------------------------------------------
# 72-Byte Binary Intent Record
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class TitanIntentRecord:
    """
    Exact 72-byte binary Titan Intent Record.
    Packed as: !4s I Q Q Q Q 16s 16s (Big-Endian network byte order).
    """
    magic: bytes
    version: int
    intent_seq: int
    epoch: int
    job_key_hash8: int
    timestamp_ns: int
    callback_id_hash16: bytes
    checksum16: bytes

    @classmethod
    def create(
        cls,
        intent_seq: int,
        epoch: int,
        job_key_hash8: int,
        callback_id_hash16: bytes,
        timestamp_ns: Optional[int] = None,
    ) -> TitanIntentRecord:
        """Constructs and computes cryptographic checksum for a new Intent Record."""
        if intent_seq < 1:
            raise ValueError(f"intent_seq must be >= 1, got {intent_seq}")
        if epoch < 1:
            raise ValueError(f"epoch must be >= 1, got {epoch}")
        if not isinstance(callback_id_hash16, bytes) or len(callback_id_hash16) != 16:
            raise ValueError(f"callback_id_hash16 must be 16 bytes, got {len(callback_id_hash16) if isinstance(callback_id_hash16, bytes) else type(callback_id_hash16)}")

        ts_ns = timestamp_ns if timestamp_ns is not None else time.time_ns()

        # Pack first 56 bytes to compute checksum
        payload_bytes = struct.pack(
            "!4s I Q Q Q Q 16s",
            JOURNAL_MAGIC,
            JOURNAL_VERSION,
            intent_seq,
            epoch,
            job_key_hash8,
            ts_ns,
            callback_id_hash16,
        )
        assert len(payload_bytes) == PAYLOAD_SIZE

        checksum16 = hashlib.sha256(payload_bytes).digest()[:16]
        assert len(checksum16) == CHECKSUM_SIZE

        return cls(
            magic=JOURNAL_MAGIC,
            version=JOURNAL_VERSION,
            intent_seq=intent_seq,
            epoch=epoch,
            job_key_hash8=job_key_hash8,
            timestamp_ns=ts_ns,
            callback_id_hash16=callback_id_hash16,
            checksum16=checksum16,
        )

    def pack(self) -> bytes:
        """Serializes record to exactly 72 bytes."""
        raw = struct.pack(
            RECORD_FORMAT,
            self.magic,
            self.version,
            self.intent_seq,
            self.epoch,
            self.job_key_hash8,
            self.timestamp_ns,
            self.callback_id_hash16,
            self.checksum16,
        )
        assert len(raw) == RECORD_SIZE
        return raw

    @classmethod
    def unpack(cls, raw: bytes) -> TitanIntentRecord:
        """Deserializes and validates a 72-byte binary Intent Record."""
        if len(raw) != RECORD_SIZE:
            raise ValueError(f"Invalid record size: expected {RECORD_SIZE} bytes, got {len(raw)}")

        magic, version, seq, epoch, job_key_hash8, ts_ns, cb_hash16, checksum16 = struct.unpack(
            RECORD_FORMAT,
            raw,
        )

        if magic != JOURNAL_MAGIC:
            raise InvalidJournalMagicError(f"Invalid journal magic: expected {JOURNAL_MAGIC!r}, got {magic!r}")

        if version != JOURNAL_VERSION:
            raise InvalidJournalVersionError(f"Invalid format version: expected {JOURNAL_VERSION}, got {version}")

        # Validate SHA-256 checksum over bytes 0..55
        expected_checksum16 = hashlib.sha256(raw[:PAYLOAD_SIZE]).digest()[:16]
        if checksum16 != expected_checksum16:
            raise CorruptIntentRecordHalt(
                f"CORRUPT_INTENT_RECORD_HALT: Checksum mismatch at seq={seq} (stored: {checksum16.hex()}, computed: {expected_checksum16.hex()})"
            )

        return cls(
            magic=magic,
            version=version,
            intent_seq=seq,
            epoch=epoch,
            job_key_hash8=job_key_hash8,
            timestamp_ns=ts_ns,
            callback_id_hash16=cb_hash16,
            checksum16=checksum16,
        )


# -----------------------------------------------------------------------------
# Titan Intent Journal Manager
# -----------------------------------------------------------------------------
class TitanIntentJournal:
    """
    Manages append-only durability, read validation, and torn-write recovery
    for data/runtime/titan_intent.journal.
    """

    def __init__(self, journal_path: Union[str, Path] = "data/runtime/titan_intent.journal"):
        self.journal_path = Path(journal_path).resolve()
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)

    def append_record(
        self,
        intent_seq: int,
        epoch: int,
        job_key_hash8: int,
        callback_id_hash16: bytes,
        timestamp_ns: Optional[int] = None,
    ) -> TitanIntentRecord:
        """
        Appends a 72-byte Intent Record, enforcing sequence monotonicity and FlushFileBuffers.
        """
        last_seq = self.get_last_seq()
        if intent_seq <= last_seq:
            if intent_seq == last_seq:
                raise DuplicateIntentHalt(f"DUPLICATE_INTENT_HALT: Sequence {intent_seq} already exists")
            raise OutOfOrderIntentHalt(
                f"OUT_OF_ORDER_INTENT_HALT: Cannot append intent_seq {intent_seq} after {last_seq}"
            )
        if intent_seq != last_seq + 1:
            raise IntentSequenceGapHalt(
                f"INTENT_SEQUENCE_GAP_HALT: Expected seq {last_seq + 1}, got {intent_seq}"
            )

        record = TitanIntentRecord.create(
            intent_seq=intent_seq,
            epoch=epoch,
            job_key_hash8=job_key_hash8,
            callback_id_hash16=callback_id_hash16,
            timestamp_ns=timestamp_ns,
        )

        raw = record.pack()

        # Write to journal with OS flush
        with open(self.journal_path, "ab") as f:
            f.write(raw)
            f.flush()
            _win32_flush_file(f.fileno())

        return record

    def read_all_records(self) -> List[TitanIntentRecord]:
        """
        Reads and validates all 72-byte records in the journal.
        Enforces record size, checksum, and strict sequence continuity.
        Fails closed on any torn tail or corrupt record.
        """
        if not self.journal_path.exists():
            return []

        file_size = self.journal_path.stat().st_size
        if file_size == 0:
            return []

        # Check for unidentifiable partial trailing fragment
        if file_size % RECORD_SIZE != 0:
            frag_len = file_size % RECORD_SIZE
            raise UnidentifiablePartialTailHalt(
                f"UNIDENTIFIABLE_PARTIAL_TAIL_HALT: Journal {self.journal_path.name} "
                f"contains a trailing fragment of {frag_len} bytes (filesize: {file_size})"
            )

        records: List[TitanIntentRecord] = []
        expected_seq = 1

        with open(self.journal_path, "rb") as f:
            while chunk := f.read(RECORD_SIZE):
                record = TitanIntentRecord.unpack(chunk)

                if record.intent_seq != expected_seq:
                    if record.intent_seq < expected_seq:
                        raise DuplicateIntentHalt(
                            f"DUPLICATE_INTENT_HALT: Sequence {record.intent_seq} already recorded"
                        )
                    raise IntentSequenceGapHalt(
                        f"INTENT_SEQUENCE_GAP_HALT: Expected sequence {expected_seq}, found {record.intent_seq}"
                    )

                records.append(record)
                expected_seq += 1

        return records

    def get_last_seq(self) -> int:
        """Returns the highest validated intent_seq in the journal, or 0 if empty."""
        records = self.read_all_records()
        if not records:
            return 0
        return records[-1].intent_seq

    def recover_torn_tail(self, snapshot_dir: Optional[Union[str, Path]] = None) -> Tuple[int, Path]:
        """
        Recovers from an incomplete trailing torn write:
        1. Captures a forensic snapshot of the raw journal before any modification.
        2. Truncates journal file cleanly to the last valid 72-byte boundary.
        Returns: (number_of_valid_records, snapshot_path)
        """
        if not self.journal_path.exists():
            return 0, Path()

        file_size = self.journal_path.stat().st_size
        valid_length = (file_size // RECORD_SIZE) * RECORD_SIZE

        # Create forensic snapshot directory
        if snapshot_dir is not None:
            snap_dir = Path(snapshot_dir).resolve()
        else:
            snap_dir = (self.journal_path.parent / "forensic_snapshots").resolve()
        snap_dir.mkdir(parents=True, exist_ok=True)

        snap_filename = f"{self.journal_path.stem}_{int(time.time()*1000)}_corrupt.bak"
        snap_path = snap_dir / snap_filename
        shutil.copy2(self.journal_path, snap_path)
        logger.warning(f"[JOURNAL] Forensic snapshot of torn journal saved to {snap_path}")

        # Truncate cleanly to last valid 72-byte boundary
        with open(self.journal_path, "r+b") as f:
            f.truncate(valid_length)
            f.flush()
            _win32_flush_file(f.fileno())

        num_records = valid_length // RECORD_SIZE
        logger.info(f"[JOURNAL] Cleaned torn tail: journal truncated to {valid_length} bytes ({num_records} records)")
        return num_records, snap_path
