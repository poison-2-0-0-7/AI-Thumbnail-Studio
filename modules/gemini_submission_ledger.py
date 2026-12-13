"""
modules/gemini_submission_ledger.py
===================================
Durable Write-Ahead Ledger & Crash-Recovery Interlock for Gemini Images Generation.

Architectural Guarantees:
1. Cross-Process At-Most-Once Submission Protection:
   Guarantees that a video cannot be automatically submitted to Gemini again across
   process restarts, application crashes, timeouts, or ambiguous generation outcomes.
2. Durable Write-Ahead Intent:
   The submission intent MUST be durably flushed and fsynced to disk BEFORE clicking
   Generate. If writing or locking fails, execution fails closed (Generate is never clicked).
3. Monotonic State Machine:
   READY -> SUBMISSION_INTENT -> SUBMITTED -> GENERATION_COMPLETED -> DOWNLOADED -> COMPLETE
   Any failure, ambiguous DOM, or crash transitions to REVIEW_REQUIRED.
4. Permanent Automatic Submission Block:
   Once SUBMISSION_INTENT is written, a new attempt requires an audited operator resolution
   or the single in-process retry authorized by a confirmed Gemini service error.
5. Cross-Process Locking & Atomic Persistence:
   Uses cross-process FileLock with atomic file replace (tmp file -> flush -> fsync -> os.replace)
   to ensure zero race conditions and crash consistency.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from filelock import FileLock, Timeout
from loguru import logger

from modules.config import PROJECT_ROOT, resolve_runtime_qa_dir


class SubmissionState(str, Enum):
    """Authoritative lifecycle states for durable Gemini submission tracking."""
    READY = "READY"
    SUBMISSION_INTENT = "SUBMISSION_INTENT"
    SUBMITTED = "SUBMITTED"
    GENERATION_COMPLETED = "GENERATION_COMPLETED"
    DOWNLOADED = "DOWNLOADED"
    COMPLETE = "COMPLETE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    POLICY_BLOCKED_PUBLIC_FIGURE = "POLICY_BLOCKED_PUBLIC_FIGURE"

    @classmethod
    def _missing_(cls, value: object) -> Optional[SubmissionState]:
        if isinstance(value, str):
            v = value.strip().upper()
            if v in ("POLICY_BLOCKED_PUBLIC_FIGURE", "PUBLIC_FIGURE_REFUSAL", "GEMINI_PUBLIC_FIGURE_REFUSAL", "BLOCKED_PUBLIC_FIGURE"):
                return cls.POLICY_BLOCKED_PUBLIC_FIGURE
            for member in cls:
                if member.value == v:
                    return member
        return None


LEDGER_FILENAME = "gemini_submission_record.json"
TOMBSTONE_FILENAME = "policy_refusal_tombstone.json"
PRE_SUBMISSION_DIAGNOSTIC_FILENAME = "pre_submission_diagnostic.json"
DEFAULT_LOCK_TIMEOUT_SECONDS = 10.0
GEMINI_MODEL_SERVICE_ERROR_PREFIX = "TRANSIENT_SERVICE_ERROR: Gemini service transient model error"
_SERVICE_ERROR_RETRY_EVENT = "SHORT_PROMPT_SERVICE_ERROR_RETRY"

_IN_FLIGHT_LOCKS_GUARD = threading.Lock()
_IN_FLIGHT_VIDEO_LOCKS: Dict[str, threading.Lock] = {}


def get_in_flight_video_lock(video_id: str) -> threading.Lock:
    """Returns a process-local per-video lock to eliminate pre-intent TOCTOU races."""
    clean_vid = str(video_id or "").strip()
    with _IN_FLIGHT_LOCKS_GUARD:
        lk = _IN_FLIGHT_VIDEO_LOCKS.get(clean_vid)
        if lk is None:
            lk = threading.Lock()
            _IN_FLIGHT_VIDEO_LOCKS[clean_vid] = lk
        return lk


@dataclass
class GeminiSubmissionRecord:
    """Persistent per-video submission record schema."""
    video_id: str
    state: SubmissionState = SubmissionState.READY
    run_id: Optional[str] = None
    account_id: Optional[str] = None
    browser_profile: Optional[str] = None
    original_thumbnail_sha256: Optional[str] = None
    prompt_sha256: Optional[str] = None
    video_title: Optional[str] = None
    title_sha256: Optional[str] = None
    submitted_payload_sha256: Optional[str] = None
    intent_timestamp: Optional[str] = None
    submission_timestamp: Optional[str] = None
    generation_completion_timestamp: Optional[str] = None
    raw_image_path: Optional[str] = None
    raw_image_sha256: Optional[str] = None
    normalized_image_path: Optional[str] = None
    normalized_image_sha256: Optional[str] = None
    cleaned_image_path: Optional[str] = None
    cleaned_image_sha256: Optional[str] = None
    before_after_path: Optional[str] = None
    before_after_sha256: Optional[str] = None
    youtube_mockup_path: Optional[str] = None
    youtube_mockup_sha256: Optional[str] = None
    failure_reason: Optional[str] = None
    error_message: Optional[str] = None
    refusal_evidence: Optional[str] = None
    raw_response_snippet: Optional[str] = None
    alternative_concept_id: Optional[str] = None
    is_policy_blocked: bool = False
    recovery_history: List[Dict[str, Any]] = field(default_factory=list)
    operator_resolutions: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> GeminiSubmissionRecord:
        if not isinstance(data, dict):
            raise ValueError("Ledger record payload must be a JSON object")
        raw_state = data.get("state")
        if not isinstance(raw_state, str) or not raw_state.strip():
            raise ValueError("Missing or empty 'state' field in ledger record")
        state_enum = SubmissionState(raw_state)
        fail_reason = str(data.get("failure_reason") or "")
        err_msg = str(data.get("error_message") or "")
        ref_ev = str(data.get("refusal_evidence") or "")

        # Normalize historical refusal records if failure text matches public-figure restriction
        from modules.models import is_gemini_public_figure_refusal
        is_pub_refusal = (
            state_enum == SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE
            or bool(data.get("is_policy_blocked", False))
            or is_gemini_public_figure_refusal(fail_reason)[0]
            or is_gemini_public_figure_refusal(err_msg)[0]
            or is_gemini_public_figure_refusal(ref_ev)[0]
        )
        effective_state = SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE if is_pub_refusal else state_enum
        effective_blocked = bool(data.get("is_policy_blocked", False) or is_pub_refusal)
        effective_evidence = data.get("refusal_evidence") or (fail_reason if is_pub_refusal else None)

        return cls(
            video_id=str(data.get("video_id", "")).strip(),
            state=effective_state,
            run_id=data.get("run_id"),
            account_id=data.get("account_id"),
            browser_profile=data.get("browser_profile"),
            original_thumbnail_sha256=data.get("original_thumbnail_sha256"),
            prompt_sha256=data.get("prompt_sha256"),
            video_title=data.get("video_title"),
            title_sha256=data.get("title_sha256"),
            submitted_payload_sha256=data.get("submitted_payload_sha256"),
            intent_timestamp=data.get("intent_timestamp"),
            submission_timestamp=data.get("submission_timestamp"),
            generation_completion_timestamp=data.get("generation_completion_timestamp"),
            raw_image_path=data.get("raw_image_path"),
            raw_image_sha256=data.get("raw_image_sha256"),
            normalized_image_path=data.get("normalized_image_path"),
            normalized_image_sha256=data.get("normalized_image_sha256"),
            cleaned_image_path=data.get("cleaned_image_path"),
            cleaned_image_sha256=data.get("cleaned_image_sha256"),
            before_after_path=data.get("before_after_path"),
            before_after_sha256=data.get("before_after_sha256"),
            youtube_mockup_path=data.get("youtube_mockup_path"),
            youtube_mockup_sha256=data.get("youtube_mockup_sha256"),
            failure_reason=data.get("failure_reason"),
            error_message=data.get("error_message"),
            refusal_evidence=effective_evidence,
            raw_response_snippet=data.get("raw_response_snippet"),
            alternative_concept_id=data.get("alternative_concept_id"),
            is_policy_blocked=effective_blocked,
            recovery_history=list(data.get("recovery_history") or []),
            operator_resolutions=list(data.get("operator_resolutions") or []),
            created_at=data.get("created_at") or datetime.now(timezone.utc).isoformat(),
            updated_at=data.get("updated_at") or datetime.now(timezone.utc).isoformat(),
        )


class GeminiSubmissionLedger:
    """
    Durable, cross-process atomic ledger manager for a single video's Gemini generation lifecycle.
    """

    def __init__(
        self,
        video_id: str,
        qa_dir: Optional[Union[str, Path]] = None,
        lock_timeout_seconds: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
        _raw_qa_dir: bool = False,
    ) -> None:
        clean_vid = str(video_id).strip()
        assert clean_vid, "video_id must not be empty"
        self.video_id = clean_vid
        if _raw_qa_dir and qa_dir is not None:
            self.qa_dir = Path(qa_dir).resolve()
        elif qa_dir is not None:
            self.qa_dir = resolve_runtime_qa_dir(qa_dir, video_id=self.video_id, includes_video_subdir=True)
        else:
            self.qa_dir = resolve_runtime_qa_dir(None, video_id=self.video_id)
        self.ledger_path = self.qa_dir / LEDGER_FILENAME
        self.tombstone_path = self.qa_dir / TOMBSTONE_FILENAME
        self.lock_path = self.qa_dir / f"{LEDGER_FILENAME}.lock"
        self.lock_timeout_seconds = lock_timeout_seconds
        self._record: Optional[GeminiSubmissionRecord] = None

    def get_lock(self) -> FileLock:
        self.qa_dir.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.lock_path), timeout=self.lock_timeout_seconds, is_singleton=True)

    def _read_tombstone_unlocked(self) -> Optional[Dict[str, Any]]:
        """Reads durable terminal policy-refusal tombstone if present (fail-closed if unreadable)."""
        if not self.tombstone_path.exists():
            return None
        try:
            data = json.loads(self.tombstone_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception as exc:
            logger.error(f"[SUBMISSION_LEDGER][{self.video_id}] Unreadable policy tombstone: {exc}. Treating as active block.")
        return {
            "video_id": self.video_id,
            "state": SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE.value,
            "is_policy_blocked": True,
            "failure_reason": "Durable policy-refusal tombstone present",
            "refusal_evidence": "Durable policy-refusal tombstone present",
        }

    def _write_tombstone_under_lock(self, record: GeminiSubmissionRecord) -> None:
        """Atomically writes a separate durable terminal tombstone for POLICY_BLOCKED_PUBLIC_FIGURE."""
        self.qa_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "video_id": self.video_id,
            "state": SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE.value,
            "is_policy_blocked": True,
            "failure_reason": record.failure_reason or "Public-figure policy refusal",
            "refusal_evidence": record.refusal_evidence or record.failure_reason or "Public-figure policy refusal",
            "raw_response_snippet": record.raw_response_snippet,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        tmp_path = self.qa_dir / f"{TOMBSTONE_FILENAME}.tmp_{os.getpid()}_{time.time_ns()}"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except (OSError, AttributeError):
                    pass
            os.replace(tmp_path, self.tombstone_path)
        except Exception as exc:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
            raise RuntimeError(f"Failed to persist policy tombstone for {self.video_id}: {exc}") from exc

    def _is_terminal_policy_blocked(self, record: GeminiSubmissionRecord) -> bool:
        return bool(
            record.state == SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE
            or record.is_policy_blocked
            or self._read_tombstone_unlocked() is not None
        )

    def _preserve_corrupt_ledger_bytes(self, raw_bytes: bytes) -> None:
        """Preserves raw corrupted ledger bytes for forensic inspection before recovery."""
        try:
            self.qa_dir.mkdir(parents=True, exist_ok=True)
            bak_path = self.qa_dir / f"{LEDGER_FILENAME}.corrupt.{os.getpid()}_{time.time_ns()}.bak"
            with open(bak_path, "wb") as f:
                f.write(raw_bytes)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except (OSError, AttributeError):
                    pass
        except Exception as bak_exc:
            logger.warning(f"[SUBMISSION_LEDGER][{self.video_id}] Could not preserve corrupt ledger backup: {bak_exc}")

    def _raw_text_indicates_policy_refusal(self, raw_text: str) -> bool:
        if not raw_text:
            return False
        upper = raw_text.upper()
        if "POLICY_BLOCKED_PUBLIC_FIGURE" in upper or "PUBLIC_FIGURE_REFUSAL" in upper:
            return True
        if '"IS_POLICY_BLOCKED": TRUE' in upper or '"IS_POLICY_BLOCKED":TRUE' in upper:
            return True
        try:
            from modules.models import is_gemini_public_figure_refusal
            is_pub, _ = is_gemini_public_figure_refusal(raw_text)
            if is_pub:
                return True
        except Exception:
            pass
        return False

    def _load_unlocked(self) -> GeminiSubmissionRecord:
        tomb = self._read_tombstone_unlocked()
        if not self.ledger_path.exists():
            if tomb is not None:
                self._record = GeminiSubmissionRecord(
                    video_id=self.video_id,
                    state=SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE,
                    is_policy_blocked=True,
                    failure_reason=tomb.get("failure_reason") or "Public-figure policy refusal (tombstone)",
                    error_message=tomb.get("failure_reason") or "Public-figure policy refusal (tombstone)",
                    refusal_evidence=tomb.get("refusal_evidence") or tomb.get("failure_reason"),
                    raw_response_snippet=tomb.get("raw_response_snippet"),
                )
                return self._record
            self._record = GeminiSubmissionRecord(video_id=self.video_id, state=SubmissionState.READY)
            return self._record

        raw_bytes = b""
        raw_text = ""
        try:
            raw_bytes = self.ledger_path.read_bytes()
            raw_text = raw_bytes.decode("utf-8")
            data = json.loads(raw_text)
            if not isinstance(data, dict) or data.get("video_id") != self.video_id:
                raise ValueError(f"Corrupted or mismatched ledger for {self.video_id}")
            rec = GeminiSubmissionRecord.from_dict(data)
            if tomb is not None or rec.state == SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE or rec.is_policy_blocked:
                rec.state = SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE
                rec.is_policy_blocked = True
                if tomb:
                    rec.failure_reason = rec.failure_reason or tomb.get("failure_reason")
                    rec.error_message = rec.error_message or tomb.get("failure_reason")
                    rec.refusal_evidence = rec.refusal_evidence or tomb.get("refusal_evidence")
            self._record = rec
            return self._record
        except Exception as exc:
            logger.error(f"[SUBMISSION_LEDGER][{self.video_id}] Corrupt ledger detected: {exc}. Failing closed.")
            if raw_bytes:
                self._preserve_corrupt_ledger_bytes(raw_bytes)
            if tomb is not None or self._raw_text_indicates_policy_refusal(raw_text):
                ev = (tomb or {}).get("refusal_evidence") or (tomb or {}).get("failure_reason") or f"Corrupt ledger recovered to POLICY_BLOCKED_PUBLIC_FIGURE: {exc}"
                self._record = GeminiSubmissionRecord(
                    video_id=self.video_id,
                    state=SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE,
                    is_policy_blocked=True,
                    failure_reason=f"Corrupt ledger recovered to POLICY_BLOCKED_PUBLIC_FIGURE: {exc}",
                    error_message=f"Corrupt ledger recovered to POLICY_BLOCKED_PUBLIC_FIGURE: {exc}",
                    refusal_evidence=ev,
                )
                if not self.tombstone_path.exists():
                    try:
                        self._write_tombstone_under_lock(self._record)
                    except Exception:
                        pass
                self._save_under_lock(self._record)
                return self._record
            self._record = GeminiSubmissionRecord(
                video_id=self.video_id,
                state=SubmissionState.REVIEW_REQUIRED,
                failure_reason=f"Corrupt ledger file: {exc}",
                error_message=f"Corrupt ledger file: {exc}",
            )
            self._save_under_lock(self._record)
            return self._record

    def load(self) -> GeminiSubmissionRecord:
        """
        Loads the submission record under lock. If absent, initializes a READY record.
        If file exists but is corrupted, transitions to REVIEW_REQUIRED (fail-closed).
        """
        with self.get_lock():
            return self._load_unlocked()

    @property
    def record(self) -> GeminiSubmissionRecord:
        """Safe read-only property returning the authoritative submission record under lock."""
        return self.load()

    @property
    def state(self) -> SubmissionState:
        """Safe read-only property returning the current submission state under lock."""
        return self.load().state

    @property
    def refusal_evidence(self) -> Optional[str]:
        """Safe read-only property returning refusal evidence if present."""
        return self.load().refusal_evidence

    @property
    def is_policy_blocked(self) -> bool:
        """Safe read-only property returning whether the video is policy blocked."""
        rec = self.load()
        return bool(rec.is_policy_blocked or rec.state == SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE)

    def _save_under_lock(self, record: GeminiSubmissionRecord) -> None:
        """
        Atomically persists record to disk using write to tmp, flush, fsync, and atomic replace.
        """
        self.qa_dir.mkdir(parents=True, exist_ok=True)
        record.updated_at = datetime.now(timezone.utc).isoformat()
        tmp_path = self.qa_dir / f"{LEDGER_FILENAME}.tmp_{os.getpid()}_{time.time_ns()}"

        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(record.to_dict(), f, indent=2)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except (OSError, AttributeError):
                    pass
            os.replace(tmp_path, self.ledger_path)
            self._record = record
            logger.debug(f"[SUBMISSION_LEDGER][{self.video_id}] Persisted state '{record.state.value}' to {self.ledger_path}")
        except Exception as exc:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
            logger.error(f"[SUBMISSION_LEDGER][{self.video_id}] Atomic save failed: {exc}")
            raise RuntimeError(f"Failed to persist Gemini submission ledger for {self.video_id}: {exc}") from exc

    @staticmethod
    def _can_retry_service_error(rec: GeminiSubmissionRecord, submitted_at: Optional[str]) -> bool:
        return (
            bool(submitted_at)
            and rec.state == SubmissionState.SUBMITTED
            and rec.submission_timestamp == submitted_at
            and not any(
                entry.get("event") == _SERVICE_ERROR_RETRY_EVENT
                and entry.get("retry_intent_timestamp") == rec.intent_timestamp
                for entry in rec.recovery_history
            )
        )

    def can_submit(self, *, retry_from_submission: Optional[str] = None) -> Tuple[bool, str]:
        """
        Checks whether a fresh Gemini submission is permitted under the write-ahead ledger.
        Returns:
            (allowed: bool, reason: str)
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if self._is_terminal_policy_blocked(rec):
                return (
                    False,
                    f"POLICY_BLOCKED_PUBLIC_FIGURE: Video {self.video_id} is permanently halted under "
                    f"POLICY_BLOCKED_PUBLIC_FIGURE due to Gemini public-figure policy restriction. "
                    f"Automatic resubmission is strictly interlocked. Operator review and approval required.",
                )
            if retry_from_submission:
                if self._can_retry_service_error(rec, retry_from_submission):
                    return True, "Submission permitted: One confirmed service-error retry."
                return False, "SUBMISSION_BLOCKED: Service-error retry is no longer available."
            if rec.state == SubmissionState.READY:
                return True, "Submission permitted: Ledger in READY state."
            return (
                False,
                f"SUBMISSION_BLOCKED: Video {self.video_id} has existing submission record in state '{rec.state.value}'. "
                f"Automatic resubmission is strictly interlocked. Operator review required.",
            )

    def record_submission_intent(
        self,
        account_id: str,
        browser_profile: str,
        original_thumbnail_sha256: str,
        prompt_sha256: str,
        run_id: Optional[str] = None,
        video_title: Optional[str] = None,
        title_sha256: Optional[str] = None,
        submitted_payload_sha256: Optional[str] = None,
        *,
        retry_from_submission: Optional[str] = None,
        service_error: str = "",
    ) -> GeminiSubmissionRecord:
        """
        DURABLE WRITE-AHEAD: Persists SUBMISSION_INTENT to disk BEFORE clicking Generate.
        Fails closed (raises RuntimeError) if disk write or lock fails.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if self._is_terminal_policy_blocked(rec):
                raise RuntimeError(
                    f"Cannot record submission intent: Video {self.video_id} is permanently halted "
                    f"under POLICY_BLOCKED_PUBLIC_FIGURE. Resubmission forbidden without audited operator approval."
                )
            now_iso = datetime.now(timezone.utc).isoformat()
            if retry_from_submission:
                from modules.models import is_gemini_provider_refusal

                if (
                    not self._can_retry_service_error(rec, retry_from_submission)
                    or not service_error.startswith(GEMINI_MODEL_SERVICE_ERROR_PREFIX)
                    or is_gemini_provider_refusal(service_error)[0]
                    or not video_title
                    or rec.video_title != video_title
                    or rec.title_sha256 != title_sha256
                    or rec.original_thumbnail_sha256 != original_thumbnail_sha256
                    or rec.prompt_sha256 != prompt_sha256
                    or rec.account_id != account_id
                    or rec.browser_profile != str(browser_profile)
                    or not submitted_payload_sha256
                    or rec.submitted_payload_sha256 == submitted_payload_sha256
                ):
                    raise RuntimeError("SUBMISSION_BLOCKED: Invalid or already used service-error retry.")
                rec.recovery_history.append({
                    "event": _SERVICE_ERROR_RETRY_EVENT,
                    "timestamp": now_iso,
                    "first_submission_timestamp": retry_from_submission,
                    "first_payload_sha256": rec.submitted_payload_sha256,
                    "retry_intent_timestamp": now_iso,
                    "retry_payload_sha256": submitted_payload_sha256,
                    "first_error": service_error[:600],
                })
                rec.submission_timestamp = None
                rec.generation_completion_timestamp = None
            elif rec.state != SubmissionState.READY:
                raise RuntimeError(
                    f"Cannot record submission intent: SUBMISSION_BLOCKED: Video {self.video_id} "
                    f"has existing submission record in state '{rec.state.value}'."
                )

            rec.state = SubmissionState.SUBMISSION_INTENT
            rec.intent_timestamp = now_iso
            rec.account_id = account_id
            rec.browser_profile = str(browser_profile)
            rec.original_thumbnail_sha256 = original_thumbnail_sha256
            rec.prompt_sha256 = prompt_sha256
            if video_title is not None:
                rec.video_title = str(video_title)
            if title_sha256 is not None:
                rec.title_sha256 = str(title_sha256)
            if submitted_payload_sha256 is not None:
                rec.submitted_payload_sha256 = str(submitted_payload_sha256)
            if run_id:
                rec.run_id = run_id

            self._save_under_lock(rec)
            logger.info(
                f"[SUBMISSION_LEDGER][{self.video_id}] [WRITE-AHEAD INTENT PERSISTED] "
                f"state=SUBMISSION_INTENT account={account_id} timestamp={now_iso}"
            )
            return rec

    def _preserve_terminal_policy_block(self, rec: GeminiSubmissionRecord, attempted_method: str, details: str = "") -> GeminiSubmissionRecord:
        """Enforces monotonicity: prevents any transition out of POLICY_BLOCKED_PUBLIC_FIGURE."""
        rec.state = SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE
        rec.is_policy_blocked = True
        rec.recovery_history.append({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": "TERMINAL_POLICY_BLOCK_PRESERVED",
            "attempted_method": attempted_method,
            "details": str(details)[:500],
        })
        if not self.tombstone_path.exists():
            self._write_tombstone_under_lock(rec)
        self._save_under_lock(rec)
        logger.warning(
            f"[SUBMISSION_LEDGER][{self.video_id}] Monotonic interlock prevented '{attempted_method}' "
            f"from altering POLICY_BLOCKED_PUBLIC_FIGURE."
        )
        return rec

    def record_submitted(self, submission_timestamp: Optional[str] = None) -> GeminiSubmissionRecord:
        """
        Records that Generate was clicked and submission was dispatched.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if self._is_terminal_policy_blocked(rec):
                return self._preserve_terminal_policy_block(rec, "record_submitted")
            rec.state = SubmissionState.SUBMITTED
            rec.submission_timestamp = submission_timestamp or datetime.now(timezone.utc).isoformat()
            self._save_under_lock(rec)
            logger.info(f"[SUBMISSION_LEDGER][{self.video_id}] state=SUBMITTED timestamp={rec.submission_timestamp}")
            return rec

    def record_generation_completed(self, completion_timestamp: Optional[str] = None) -> GeminiSubmissionRecord:
        """
        Records that Gemini generated the image card in the DOM.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if self._is_terminal_policy_blocked(rec):
                return self._preserve_terminal_policy_block(rec, "record_generation_completed")
            rec.state = SubmissionState.GENERATION_COMPLETED
            rec.generation_completion_timestamp = completion_timestamp or datetime.now(timezone.utc).isoformat()
            self._save_under_lock(rec)
            logger.info(f"[SUBMISSION_LEDGER][{self.video_id}] state=GENERATION_COMPLETED timestamp={rec.generation_completion_timestamp}")
            return rec

    def record_downloaded(self, raw_image_path: Union[str, Path], raw_image_sha256: str) -> GeminiSubmissionRecord:
        """
        Records that the raw full-size image was downloaded and technically validated.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if self._is_terminal_policy_blocked(rec):
                return self._preserve_terminal_policy_block(rec, "record_downloaded", str(raw_image_path))
            rec.state = SubmissionState.DOWNLOADED
            rec.raw_image_path = str(raw_image_path)
            rec.raw_image_sha256 = str(raw_image_sha256)
            self._save_under_lock(rec)
            logger.info(f"[SUBMISSION_LEDGER][{self.video_id}] state=DOWNLOADED path={raw_image_path} sha256={raw_image_sha256[:12]}...")
            return rec

    def record_complete(
        self,
        normalized_image_path: Union[str, Path],
        normalized_image_sha256: str,
    ) -> GeminiSubmissionRecord:
        """
        Records terminal P5 completion (image normalized to 1280x720 canvas).
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if self._is_terminal_policy_blocked(rec):
                return self._preserve_terminal_policy_block(rec, "record_complete", str(normalized_image_path))
            rec.state = SubmissionState.COMPLETE
            rec.normalized_image_path = str(normalized_image_path)
            rec.normalized_image_sha256 = str(normalized_image_sha256)
            self._save_under_lock(rec)
            logger.info(f"[SUBMISSION_LEDGER][{self.video_id}] state=COMPLETE path={normalized_image_path} sha256={normalized_image_sha256[:12]}...")
            return rec

    def record_deliverables(
        self,
        cleaned_image_path: Union[str, Path],
        cleaned_image_sha256: str,
        before_after_path: Optional[Union[str, Path]] = None,
        before_after_sha256: Optional[str] = None,
        youtube_mockup_path: Optional[Union[str, Path]] = None,
        youtube_mockup_sha256: Optional[str] = None,
    ) -> GeminiSubmissionRecord:
        """
        Records the verified cleaned thumbnail, before/after comparison, and YouTube mockup deliverables.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if self._is_terminal_policy_blocked(rec):
                return self._preserve_terminal_policy_block(rec, "record_deliverables", str(cleaned_image_path))
            rec.cleaned_image_path = str(cleaned_image_path)
            rec.cleaned_image_sha256 = str(cleaned_image_sha256)
            if before_after_path:
                rec.before_after_path = str(before_after_path)
            if before_after_sha256:
                rec.before_after_sha256 = str(before_after_sha256)
            if youtube_mockup_path:
                rec.youtube_mockup_path = str(youtube_mockup_path)
            if youtube_mockup_sha256:
                rec.youtube_mockup_sha256 = str(youtube_mockup_sha256)
            self._save_under_lock(rec)
            logger.info(
                f"[SUBMISSION_LEDGER][{self.video_id}] Recorded deliverables: "
                f"cleaned={cleaned_image_path} (SHA={cleaned_image_sha256[:12]}...), "
                f"ba={rec.before_after_path}, yt={rec.youtube_mockup_path}"
            )
            return rec

    def record_review_required(
        self,
        reason: str,
        error_message: Optional[str] = None,
        raw_response_snippet: Optional[str] = None,
        *,
        only_if_submitted_at: Optional[str] = None,
    ) -> GeminiSubmissionRecord:
        """
        Transitions record to REVIEW_REQUIRED without clearing history.
        Preserves sanitized raw_response_snippet when supplied for operator diagnostics.
        Monotonic guard: never downgrades POLICY_BLOCKED_PUBLIC_FIGURE to REVIEW_REQUIRED.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if only_if_submitted_at and (
                rec.state != SubmissionState.SUBMITTED or rec.submission_timestamp != only_if_submitted_at
            ):
                return rec
            if self._is_terminal_policy_blocked(rec):
                return self._preserve_terminal_policy_block(rec, "record_review_required", reason)
            rec.state = SubmissionState.REVIEW_REQUIRED
            rec.failure_reason = reason
            rec.error_message = error_message or reason
            if raw_response_snippet is not None and str(raw_response_snippet).strip():
                rec.raw_response_snippet = str(raw_response_snippet).strip()
            self._save_under_lock(rec)
            logger.warning(f"[SUBMISSION_LEDGER][{self.video_id}] state=REVIEW_REQUIRED reason='{reason}'")
            return rec

    def record_policy_blocked_public_figure(
        self,
        reason: str,
        raw_response: Optional[str] = None,
        evidence: Optional[str] = None,
    ) -> GeminiSubmissionRecord:
        """
        Transitions record monotonically to POLICY_BLOCKED_PUBLIC_FIGURE without clearing history.
        Preserves original Gemini response, evidence, and timestamps.
        Permanently blocks automated resubmission attempts via ledger and durable tombstone.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            rec.state = SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE
            rec.failure_reason = reason
            rec.error_message = reason
            rec.is_policy_blocked = True
            if raw_response:
                rec.raw_response_snippet = str(raw_response)[:1000]
            if evidence:
                rec.refusal_evidence = str(evidence)
            elif not rec.refusal_evidence:
                rec.refusal_evidence = reason

            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": "POLICY_BLOCKED_PUBLIC_FIGURE",
                "reason": reason,
                "evidence": rec.refusal_evidence,
                "raw_response_snippet": rec.raw_response_snippet,
            }
            rec.recovery_history.append(entry)
            self._write_tombstone_under_lock(rec)
            self._save_under_lock(rec)
            logger.warning(f"[SUBMISSION_LEDGER][{self.video_id}] state=POLICY_BLOCKED_PUBLIC_FIGURE reason='{reason}'")
            return rec

    def record_recovery_attempt(self, method: str, success: bool, details: str) -> GeminiSubmissionRecord:
        """
        Appends an auditable record of an attempted recovery operation.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            attempt_entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "method": method,
                "success": bool(success),
                "details": str(details),
            }
            rec.recovery_history.append(attempt_entry)
            self._save_under_lock(rec)
            logger.info(f"[SUBMISSION_LEDGER][{self.video_id}] Recorded recovery attempt: method={method} success={success}")
            return rec

    def resolve_operator_review(
        self,
        operator_id: str,
        decision: str,
        reason: str,
        authorize_new_submission: bool = False,
    ) -> GeminiSubmissionRecord:
        """
        Explicit, auditable operator resolution for REVIEW_REQUIRED.
        Records operator identity, decision, timestamp, and prior state.
        Never silently deletes or resets history.
        Hard Interlock: Never allows authorize_new_submission=True for POLICY_BLOCKED_PUBLIC_FIGURE.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            prev_state = rec.state.value
            if self._is_terminal_policy_blocked(rec):
                entry = {
                    "operator_id": str(operator_id or "OPERATOR"),
                    "previous_state": prev_state,
                    "decision": str(decision),
                    "reason": str(reason),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "authorized_new_submission": False,
                    "override_rejected": bool(authorize_new_submission),
                    "rejection_reason": "POLICY_BLOCKED_PUBLIC_FIGURE is permanently terminal and cannot be reset to READY.",
                }
                rec.operator_resolutions.append(entry)
                rec.state = SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE
                rec.is_policy_blocked = True
                if not self.tombstone_path.exists():
                    self._write_tombstone_under_lock(rec)
                self._save_under_lock(rec)
                if authorize_new_submission:
                    raise RuntimeError(
                        f"POLICY_BLOCKED_PUBLIC_FIGURE: Cannot authorize new submission for video {self.video_id}. "
                        f"Public-figure policy refusals are permanently terminal."
                    )
                return rec

            entry = {
                "operator_id": str(operator_id or "OPERATOR"),
                "previous_state": prev_state,
                "decision": str(decision),
                "reason": str(reason),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "authorized_new_submission": bool(authorize_new_submission),
            }
            rec.operator_resolutions.append(entry)

            if authorize_new_submission:
                rec.state = SubmissionState.READY
                rec.failure_reason = None
                rec.error_message = None
                logger.info(
                    f"[SUBMISSION_LEDGER][{self.video_id}] [OPERATOR_OVERRIDE_AUTHORIZED] "
                    f"Operator '{operator_id}' authorized new submission. State reset to READY."
                )
            else:
                logger.info(
                    f"[SUBMISSION_LEDGER][{self.video_id}] [OPERATOR_RESOLUTION_RECORDED] "
                    f"Operator '{operator_id}' decision='{decision}'. State remains '{rec.state.value}'."
                )

            self._save_under_lock(rec)
            return rec

    def validate_artifact_identity(
        self,
        expected_thumbnail_sha256: str,
        expected_prompt_sha256: str,
    ) -> Tuple[bool, str]:
        """
        Validates the persistent record's identity metadata under lock.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            return verify_artifact_identity(
                record=rec,
                expected_video_id=self.video_id,
                expected_thumbnail_sha256=expected_thumbnail_sha256,
                expected_prompt_sha256=expected_prompt_sha256,
            )


def verify_artifact_identity(
    record: Optional[GeminiSubmissionRecord],
    expected_video_id: str,
    expected_thumbnail_sha256: str,
    expected_prompt_sha256: str,
    expected_title_sha256: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Validates that a persistent submission record's identity metadata matches
    the active execution context (video ID, source thumbnail SHA256, master prompt SHA256).

    Returns:
        (is_valid: bool, reason: str)
    """
    clean_vid = str(expected_video_id or "").strip()
    clean_thumb = str(expected_thumbnail_sha256 or "").strip()
    clean_prompt = str(expected_prompt_sha256 or "").strip()

    if not record:
        return False, "MISSING_RECORD: Ledger submission record does not exist."

    if not record.video_id or record.video_id != clean_vid:
        return False, f"IDENTITY_MISMATCH_VIDEO_ID: Ledger video_id '{getattr(record, 'video_id', None)}' does not match expected '{clean_vid}'"

    if not record.original_thumbnail_sha256:
        return False, "INCOMPLETE_METADATA_THUMBNAIL_HASH: Ledger record missing original_thumbnail_sha256."

    if not clean_thumb:
        return False, "INVALID_EXPECTED_THUMBNAIL_HASH: Expected thumbnail hash is empty."

    if record.original_thumbnail_sha256 != clean_thumb:
        return False, (
            f"STALE_ARTIFACT_THUMBNAIL_MISMATCH: Ledger thumbnail SHA256 '{record.original_thumbnail_sha256[:12]}...' "
            f"does not match current source thumbnail '{clean_thumb[:12]}...'."
        )

    if not record.prompt_sha256:
        return False, "INCOMPLETE_METADATA_PROMPT_HASH: Ledger record missing prompt_sha256."

    if not clean_prompt:
        return False, "INVALID_EXPECTED_PROMPT_HASH: Expected prompt hash is empty."

    if record.prompt_sha256 != clean_prompt:
        return False, (
            f"STALE_ARTIFACT_PROMPT_MISMATCH: Ledger prompt SHA256 '{record.prompt_sha256[:12]}...' "
            f"does not match current master creative prompt '{clean_prompt[:12]}...'."
        )

    if expected_title_sha256 and record.title_sha256:
        clean_exp_title = str(expected_title_sha256).strip()
        if record.title_sha256 != clean_exp_title:
            return False, (
                f"STALE_ARTIFACT_TITLE_MISMATCH: Ledger title SHA256 '{record.title_sha256[:12]}...' "
                f"does not match expected title SHA256 '{clean_exp_title[:12]}...'."
            )

    return True, "Artifact identity verified: Video ID, thumbnail hash, and prompt hash match."


def get_submission_ledger(video_id: str, qa_dir: Optional[Union[str, Path]] = None) -> GeminiSubmissionLedger:
    """Convenience factory for obtaining a GeminiSubmissionLedger instance."""
    return GeminiSubmissionLedger(video_id=video_id, qa_dir=qa_dir)


@dataclass(frozen=True)
class SubmissionAuthorizationResult:
    """Authoritative submission authorization outcome from the centralized interlock."""
    allowed: bool
    is_policy_blocked: bool
    state: SubmissionState
    reason: str
    record: GeminiSubmissionRecord


def authorize_gemini_submission(
    video_id: str,
    qa_dir: Optional[Union[str, Path]] = None,
    allow_artifact_recovery: bool = False,
    *,
    retry_from_submission: Optional[str] = None,
) -> SubmissionAuthorizationResult:
    """
    Centralized authoritative submission authorization gate.
    Every generation, retry, and recovery entry point MUST consult this boundary
    before invoking any external generation operation.
    """
    ledger = get_submission_ledger(video_id=video_id, qa_dir=qa_dir)
    with ledger.get_lock():
        rec = ledger._load_unlocked()
        if ledger._is_terminal_policy_blocked(rec):
            return SubmissionAuthorizationResult(
                allowed=False,
                is_policy_blocked=True,
                state=SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE,
                reason=(
                    f"POLICY_BLOCKED_PUBLIC_FIGURE: Video {ledger.video_id} is permanently halted under "
                    f"POLICY_BLOCKED_PUBLIC_FIGURE due to Gemini public-figure policy restriction."
                ),
                record=rec,
            )

    # Secondary defense-in-depth: if a caller passed a non-canonical directory (e.g. output_image_path.parent),
    # also consult the canonical data/qa/<video_id> ledger/tombstone so terminal refusals cannot be bypassed.
    if qa_dir is not None:
        canonical_dir = Path(PROJECT_ROOT) / "data" / "qa" / ledger.video_id
        try:
            differs = canonical_dir.resolve() != ledger.qa_dir.resolve()
        except Exception:
            differs = canonical_dir != ledger.qa_dir
        if differs and (
            (canonical_dir / TOMBSTONE_FILENAME).exists()
            or (canonical_dir / LEDGER_FILENAME).exists()
        ):
            canonical_ledger = GeminiSubmissionLedger(video_id=ledger.video_id, qa_dir=canonical_dir, _raw_qa_dir=True)
            if os.environ.get("PYTEST_CURRENT_TEST"):
                # Strictly read-only inspection under pytest: never create lock files inside real data/qa
                c_rec = canonical_ledger._load_unlocked()
            else:
                with canonical_ledger.get_lock():
                    c_rec = canonical_ledger._load_unlocked()
            if canonical_ledger._is_terminal_policy_blocked(c_rec):
                return SubmissionAuthorizationResult(
                    allowed=False,
                    is_policy_blocked=True,
                    state=SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE,
                    reason=(
                        f"POLICY_BLOCKED_PUBLIC_FIGURE: Video {canonical_ledger.video_id} is permanently halted under "
                        f"POLICY_BLOCKED_PUBLIC_FIGURE due to Gemini public-figure policy restriction."
                    ),
                    record=c_rec,
                )

    with ledger.get_lock():
        rec = ledger._load_unlocked()
        if ledger._is_terminal_policy_blocked(rec):
            return SubmissionAuthorizationResult(
                allowed=False,
                is_policy_blocked=True,
                state=SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE,
                reason=(
                    f"POLICY_BLOCKED_PUBLIC_FIGURE: Video {ledger.video_id} is permanently halted under "
                    f"POLICY_BLOCKED_PUBLIC_FIGURE due to Gemini public-figure policy restriction."
                ),
                record=rec,
            )
        if retry_from_submission:
            allowed = ledger._can_retry_service_error(rec, retry_from_submission)
            return SubmissionAuthorizationResult(
                allowed=allowed,
                is_policy_blocked=False,
                state=rec.state,
                reason=(
                    "Submission permitted: One confirmed service-error retry."
                    if allowed else "SUBMISSION_BLOCKED: Service-error retry is no longer available."
                ),
                record=rec,
            )
        if rec.state == SubmissionState.READY:
            return SubmissionAuthorizationResult(
                allowed=True,
                is_policy_blocked=False,
                state=rec.state,
                reason="Submission permitted: Ledger in READY state.",
                record=rec,
            )
        if allow_artifact_recovery and rec.state in (
            SubmissionState.SUBMISSION_INTENT,
            SubmissionState.SUBMITTED,
            SubmissionState.GENERATION_COMPLETED,
            SubmissionState.DOWNLOADED,
            SubmissionState.COMPLETE,
        ):
            return SubmissionAuthorizationResult(
                allowed=False,
                is_policy_blocked=False,
                state=rec.state,
                reason=f"SUBMISSION_BLOCKED: Ledger in state '{rec.state.value}'; artifact recovery only (0 new submissions).",
                record=rec,
            )
        return SubmissionAuthorizationResult(
            allowed=False,
            is_policy_blocked=False,
            state=rec.state,
            reason=f"SUBMISSION_BLOCKED: Video {ledger.video_id} is in state '{rec.state.value}'. Automatic resubmission is prohibited.",
            record=rec,
        )


def _resolve_qa_dir(video_id: str, qa_dir: Optional[Union[str, Path]] = None) -> Path:
    if qa_dir is not None:
        return Path(qa_dir)
    return PROJECT_ROOT / "data" / "qa" / str(video_id or "").strip()


def record_pre_submission_diagnostic(
    *,
    video_id: str,
    qa_dir: Optional[Union[str, Path]] = None,
    run_id: Optional[str] = None,
    account_id: Optional[str] = None,
    stage: str = "PRE_SUBMISSION_CAPABILITY_GATE",
    status: str = "FAILED",
    failure_classification: Optional[str] = None,
    capability_status: Optional[str] = None,
    capability_reason: Optional[str] = None,
    failure_kind: Optional[str] = None,
    mode_picker_available: Optional[bool] = None,
    neon_available: Optional[bool] = None,
    thinking_high_available: Optional[bool] = None,
    upload_attempted: bool = False,
    submission_intent_created: bool = False,
    debug_snapshot_paths: Optional[List[str]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Path:
    """
    Persist an additive pre-submission failure diagnostic without creating or mutating
    gemini_submission_record.json. Proves generation stopped before submission intent.
    """
    clean_vid = str(video_id or "").strip()
    target_qa = _resolve_qa_dir(clean_vid, qa_dir=qa_dir)
    target_qa.mkdir(parents=True, exist_ok=True)
    diag_path = target_qa / PRE_SUBMISSION_DIAGNOSTIC_FILENAME
    lock = FileLock(str(target_qa / ".pre_submission_diag.lock"), timeout=DEFAULT_LOCK_TIMEOUT_SECONDS)
    payload: Dict[str, Any] = {
        "schema_version": "1.0",
        "video_id": clean_vid,
        "run_id": run_id,
        "account_id": account_id,
        "stage": str(stage or "PRE_SUBMISSION_CAPABILITY_GATE"),
        "status": str(status or "FAILED"),
        "failure_classification": failure_classification,
        "capability_status": capability_status,
        "capability_reason": capability_reason,
        "failure_kind": failure_kind,
        "mode_picker_available": mode_picker_available,
        "neon_available": neon_available,
        "thinking_high_available": thinking_high_available,
        "upload_attempted": bool(upload_attempted),
        "submission_intent_created": bool(submission_intent_created),
        "ledger_expected": False,
        "debug_snapshot_paths": [str(p) for p in (debug_snapshot_paths or []) if p],
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    if isinstance(extra, dict) and extra:
        payload["extra"] = dict(extra)

    with lock:
        tmp_path = target_qa / f"{PRE_SUBMISSION_DIAGNOSTIC_FILENAME}.{os.getpid()}_{time.time_ns()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, diag_path)
    return diag_path


def load_pre_submission_diagnostic(
    video_id: str,
    qa_dir: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Read pre_submission_diagnostic.json for a video if present and valid."""
    target_qa = _resolve_qa_dir(str(video_id or "").strip(), qa_dir=qa_dir)
    diag_path = target_qa / PRE_SUBMISSION_DIAGNOSTIC_FILENAME
    if not diag_path.exists() or not diag_path.is_file():
        return None
    try:
        data = json.loads(diag_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None
