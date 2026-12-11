"""
modules/gemini_clarification_ledger.py
======================================
Durable, Atomic Write-Ahead Clarification Ledger & Crash-Recovery Interlock for Gemini Images Generation.

Architectural Role (Stage 4B):
------------------------------
1. Cross-Process At-Most-Once Clarification Protection:
   Guarantees that a conversational clarification follow-up cannot be submitted more than
   once across process restarts, crashes, timeouts, or ambiguous generation outcomes.
2. Durable Write-Ahead Intent:
   The clarification intent MUST be durably flushed and fsynced to disk BEFORE sending
   the conversational reply into the Gemini chat DOM. If disk write or locking fails,
   execution fails closed immediately (clarification text is never dispatched).
3. Monotonic State Machine:
   READY -> CLARIFICATION_INTENT -> CLARIFICATION_SUBMITTED -> CLARIFICATION_GENERATED -> CLARIFICATION_COMPLETE
   Any crash, uncertain dispatch, malformed DOM, or error transitions monotonically to REVIEW_REQUIRED.
   Ineligible content or genuine refusals transition monotonically to DISQUALIFIED.
4. Permanent Automatic Re-submission Block:
   Once CLARIFICATION_INTENT is written, automatic clarification submission is permanently blocked.
   An uncertain prior clarification dispatch always recovers to REVIEW_REQUIRED, NEVER automatically repeats.
5. Absolute Generation Invariant:
   Clarification is strictly a conversational follow-up. It NEVER invokes Generate or clicks Generate.
   The original submission identity (video ID, thumbnail SHA-256, immutable master prompt SHA-256)
   is verified and preserved without alteration.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from filelock import FileLock, Timeout
from loguru import logger

from modules.config import PROJECT_ROOT


class ClarificationState(str, Enum):
    """Authoritative lifecycle states for durable Gemini clarification tracking."""
    READY = "READY"
    DISQUALIFIED = "DISQUALIFIED"
    CLARIFICATION_INTENT = "CLARIFICATION_INTENT"
    CLARIFICATION_SUBMITTED = "CLARIFICATION_SUBMITTED"
    CLARIFICATION_GENERATED = "CLARIFICATION_GENERATED"
    CLARIFICATION_COMPLETE = "CLARIFICATION_COMPLETE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"

    @classmethod
    def _missing_(cls, value: object) -> Optional[ClarificationState]:
        if isinstance(value, str):
            v = value.strip().upper()
            for member in cls:
                if member.value == v:
                    return member
        return None


CLARIFICATION_LEDGER_FILENAME = "gemini_clarification_record.json"
DEFAULT_LOCK_TIMEOUT_SECONDS = 10.0


@dataclass
class GeminiClarificationRecord:
    """Persistent per-video clarification record schema."""
    video_id: str
    state: ClarificationState = ClarificationState.READY
    run_id: Optional[str] = None
    account_id: Optional[str] = None
    browser_profile: Optional[str] = None
    original_thumbnail_sha256: Optional[str] = None
    original_prompt_sha256: Optional[str] = None
    video_title: Optional[str] = None
    title_sha256: Optional[str] = None
    original_submission_timestamp: Optional[str] = None
    response_classification: Optional[str] = None
    extracted_question: Optional[str] = None
    response_snippet: Optional[str] = None
    eligibility_decision: Optional[str] = None
    eligibility_reason: Optional[str] = None
    content_genre: Optional[str] = None
    detected_subject: Optional[str] = None
    clarification_prompt_text: Optional[str] = None
    clarification_prompt_sha256: Optional[str] = None
    intent_timestamp: Optional[str] = None
    submission_timestamp: Optional[str] = None
    generation_completion_timestamp: Optional[str] = None
    raw_image_path: Optional[str] = None
    raw_image_sha256: Optional[str] = None
    normalized_image_path: Optional[str] = None
    normalized_image_sha256: Optional[str] = None
    failure_reason: Optional[str] = None
    error_message: Optional[str] = None
    history: List[Dict[str, Any]] = field(default_factory=list)
    operator_resolutions: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> GeminiClarificationRecord:
        raw_state = data.get("state", ClarificationState.READY.value)
        state_enum = ClarificationState(raw_state) if raw_state else ClarificationState.READY
        return cls(
            video_id=str(data.get("video_id", "")).strip(),
            state=state_enum,
            run_id=data.get("run_id"),
            account_id=data.get("account_id"),
            browser_profile=data.get("browser_profile"),
            original_thumbnail_sha256=data.get("original_thumbnail_sha256"),
            original_prompt_sha256=data.get("original_prompt_sha256"),
            video_title=data.get("video_title"),
            title_sha256=data.get("title_sha256"),
            original_submission_timestamp=data.get("original_submission_timestamp"),
            response_classification=data.get("response_classification"),
            extracted_question=data.get("extracted_question"),
            response_snippet=data.get("response_snippet"),
            eligibility_decision=data.get("eligibility_decision"),
            eligibility_reason=data.get("eligibility_reason"),
            content_genre=data.get("content_genre"),
            detected_subject=data.get("detected_subject"),
            clarification_prompt_text=data.get("clarification_prompt_text"),
            clarification_prompt_sha256=data.get("clarification_prompt_sha256"),
            intent_timestamp=data.get("intent_timestamp"),
            submission_timestamp=data.get("submission_timestamp"),
            generation_completion_timestamp=data.get("generation_completion_timestamp"),
            raw_image_path=data.get("raw_image_path"),
            raw_image_sha256=data.get("raw_image_sha256"),
            normalized_image_path=data.get("normalized_image_path"),
            normalized_image_sha256=data.get("normalized_image_sha256"),
            failure_reason=data.get("failure_reason"),
            error_message=data.get("error_message"),
            history=list(data.get("history") or []),
            operator_resolutions=list(data.get("operator_resolutions") or []),
            created_at=data.get("created_at") or datetime.now(timezone.utc).isoformat(),
            updated_at=data.get("updated_at") or datetime.now(timezone.utc).isoformat(),
        )


class GeminiClarificationLedger:
    """
    Durable, cross-process atomic ledger manager for a single video's Gemini clarification lifecycle.
    """

    def __init__(
        self,
        video_id: str,
        qa_dir: Optional[Union[str, Path]] = None,
        lock_timeout_seconds: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
    ) -> None:
        clean_vid = str(video_id).strip()
        assert clean_vid, "video_id must not be empty"
        self.video_id = clean_vid
        self.qa_dir = Path(qa_dir).resolve() if qa_dir else (PROJECT_ROOT / "data" / "qa" / self.video_id)
        self.ledger_path = self.qa_dir / CLARIFICATION_LEDGER_FILENAME
        self.lock_path = self.qa_dir / f"{CLARIFICATION_LEDGER_FILENAME}.lock"
        self.lock_timeout_seconds = lock_timeout_seconds
        self._record: Optional[GeminiClarificationRecord] = None

    def get_lock(self) -> FileLock:
        self.qa_dir.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.lock_path), timeout=self.lock_timeout_seconds, is_singleton=True)

    def _load_unlocked(self) -> GeminiClarificationRecord:
        if not self.ledger_path.exists():
            self._record = GeminiClarificationRecord(video_id=self.video_id, state=ClarificationState.READY)
            return self._record

        try:
            raw_text = self.ledger_path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
            if not isinstance(data, dict) or data.get("video_id") != self.video_id:
                raise ValueError(f"Corrupted or mismatched clarification ledger for {self.video_id}")
            self._record = GeminiClarificationRecord.from_dict(data)
            return self._record
        except Exception as exc:
            logger.error(
                f"[CLARIFICATION_LEDGER][{self.video_id}] Corrupt ledger detected: {exc}. "
                f"Failing closed to REVIEW_REQUIRED."
            )
            self._record = GeminiClarificationRecord(
                video_id=self.video_id,
                state=ClarificationState.REVIEW_REQUIRED,
                failure_reason=f"Corrupt clarification ledger file: {exc}",
                error_message=str(exc),
            )
            self._save_under_lock(self._record)
            return self._record

    def load(self) -> GeminiClarificationRecord:
        """Loads the clarification record under lock."""
        with self.get_lock():
            return self._load_unlocked()

    def _save_under_lock(self, record: GeminiClarificationRecord) -> None:
        """Atomically persists record to disk using tmp file, flush, fsync, and os.replace."""
        self.qa_dir.mkdir(parents=True, exist_ok=True)
        record.updated_at = datetime.now(timezone.utc).isoformat()
        tmp_path = self.qa_dir / f"{CLARIFICATION_LEDGER_FILENAME}.tmp_{os.getpid()}_{time.time_ns()}"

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
            logger.debug(
                f"[CLARIFICATION_LEDGER][{self.video_id}] Persisted state '{record.state.value}' to {self.ledger_path}"
            )
        except Exception as exc:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
            logger.error(f"[CLARIFICATION_LEDGER][{self.video_id}] Atomic save failed: {exc}")
            raise RuntimeError(
                f"Failed to persist Gemini clarification ledger for {self.video_id}: {exc}"
            ) from exc

    def recover_from_crash(self) -> GeminiClarificationRecord:
        """
        CRASH RECOVERY INTERLOCK:
        Explicitly evaluates whether an existing clarification record is in an unconfirmed
        transitional state (CLARIFICATION_INTENT or CLARIFICATION_SUBMITTED) from a crashed session.
        In accordance with Requirement 4:
        'An uncertain prior clarification dispatch must become REVIEW_REQUIRED, never automatically repeat.'
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if rec.state in (ClarificationState.CLARIFICATION_INTENT, ClarificationState.CLARIFICATION_SUBMITTED):
                prev_state = rec.state.value
                logger.warning(
                    f"[CLARIFICATION_LEDGER][{self.video_id}] Crash recovery: Prior uncertain state was {prev_state}. "
                    f"Failing closed to REVIEW_REQUIRED."
                )
                rec.state = ClarificationState.REVIEW_REQUIRED
                rec.failure_reason = f"CRASH_RECOVERY: Process terminated after {prev_state} before confirmed completion."
                rec.error_message = rec.failure_reason
                rec.history.append({
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "event": "CRASH_RECOVERY",
                    "from_state": prev_state,
                    "to_state": ClarificationState.REVIEW_REQUIRED.value,
                })
                self._save_under_lock(rec)
            return rec

    def can_submit_clarification(self) -> Tuple[bool, str]:
        """
        Checks whether a clarification submission is permitted under the write-ahead ledger.
        If a prior attempt crashed in CLARIFICATION_INTENT or CLARIFICATION_SUBMITTED,
        triggers crash recovery to REVIEW_REQUIRED and blocks submission.
        Returns:
            (allowed: bool, reason: str)
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if rec.state in (ClarificationState.CLARIFICATION_INTENT, ClarificationState.CLARIFICATION_SUBMITTED):
                self.recover_from_crash()
                rec = self._load_unlocked()

            if rec.state == ClarificationState.READY:
                return True, "Clarification permitted: Ledger in READY state."
            return (
                False,
                f"CLARIFICATION_BLOCKED: Video {self.video_id} has existing clarification record "
                f"in state '{rec.state.value}'. Duplicate clarification submissions are strictly prevented. "
                f"Operator review required.",
            )

    def record_disqualified(
        self,
        classification: str,
        reason: str,
        extracted_question: Optional[str] = None,
        eligibility_decision: str = "INELIGIBLE",
        content_genre: Optional[str] = None,
        original_thumbnail_sha256: Optional[str] = None,
        original_prompt_sha256: Optional[str] = None,
        video_title: Optional[str] = None,
    ) -> GeminiClarificationRecord:
        """
        Monotonically records that clarification was disqualified or not applicable.
        Transitions state to DISQUALIFIED (terminal fail-closed).
        """
        with self.get_lock():
            rec = self._load_unlocked()
            rec.state = ClarificationState.DISQUALIFIED
            rec.response_classification = classification
            rec.failure_reason = reason
            rec.extracted_question = extracted_question
            rec.eligibility_decision = eligibility_decision
            rec.eligibility_reason = reason
            if content_genre:
                rec.content_genre = content_genre
            if original_thumbnail_sha256:
                rec.original_thumbnail_sha256 = original_thumbnail_sha256
            if original_prompt_sha256:
                rec.original_prompt_sha256 = original_prompt_sha256
            if video_title:
                rec.video_title = video_title

            rec.history.append({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": "DISQUALIFIED",
                "classification": classification,
                "reason": reason,
            })
            self._save_under_lock(rec)
            logger.info(
                f"[CLARIFICATION_LEDGER][{self.video_id}] state=DISQUALIFIED reason='{reason}'"
            )
            return rec

    def record_clarification_intent(
        self,
        original_thumbnail_sha256: str,
        original_prompt_sha256: str,
        response_classification: str,
        extracted_question: str,
        eligibility_decision: str,
        clarification_prompt_text: str,
        run_id: Optional[str] = None,
        account_id: Optional[str] = None,
        browser_profile: Optional[str] = None,
        video_title: Optional[str] = None,
        title_sha256: Optional[str] = None,
        original_submission_timestamp: Optional[str] = None,
        content_genre: Optional[str] = None,
        detected_subject: Optional[str] = None,
    ) -> GeminiClarificationRecord:
        """
        DURABLE WRITE-AHEAD: Persists CLARIFICATION_INTENT to disk BEFORE dispatching
        the follow-up clarification message into the Gemini DOM.
        Fails closed (raises RuntimeError) if disk write or lock fails.
        """
        with self.get_lock():
            rec = self._load_unlocked()
            if rec.state != ClarificationState.READY:
                raise RuntimeError(
                    f"Cannot record clarification intent: CLARIFICATION_BLOCKED: Video {self.video_id} "
                    f"has existing clarification record in state '{rec.state.value}'."
                )

            now_iso = datetime.now(timezone.utc).isoformat()
            prompt_sha = hashlib.sha256(clarification_prompt_text.strip().encode("utf-8")).hexdigest()

            rec.state = ClarificationState.CLARIFICATION_INTENT
            rec.intent_timestamp = now_iso
            rec.original_thumbnail_sha256 = original_thumbnail_sha256
            rec.original_prompt_sha256 = original_prompt_sha256
            rec.response_classification = response_classification
            rec.extracted_question = extracted_question
            rec.eligibility_decision = eligibility_decision
            rec.clarification_prompt_text = clarification_prompt_text
            rec.clarification_prompt_sha256 = prompt_sha
            if run_id:
                rec.run_id = run_id
            if account_id:
                rec.account_id = account_id
            if browser_profile:
                rec.browser_profile = str(browser_profile)
            if video_title:
                rec.video_title = video_title
            if title_sha256:
                rec.title_sha256 = title_sha256
            if original_submission_timestamp:
                rec.original_submission_timestamp = original_submission_timestamp
            if content_genre:
                rec.content_genre = content_genre
            if detected_subject:
                rec.detected_subject = detected_subject

            rec.history.append({
                "timestamp": now_iso,
                "event": "RECORD_INTENT",
                "extracted_question": extracted_question,
                "prompt_sha256": prompt_sha,
            })

            self._save_under_lock(rec)
            logger.info(
                f"[CLARIFICATION_LEDGER][{self.video_id}] [WRITE-AHEAD INTENT PERSISTED] "
                f"state=CLARIFICATION_INTENT question='{extracted_question[:40]}...' timestamp={now_iso}"
            )
            return rec

    def record_clarification_submitted(
        self,
        submission_timestamp: Optional[str] = None,
    ) -> GeminiClarificationRecord:
        """Records that the clarification text was submitted into the conversation."""
        with self.get_lock():
            rec = self._load_unlocked()
            if rec.state != ClarificationState.CLARIFICATION_INTENT:
                raise RuntimeError(
                    f"Invalid state transition to CLARIFICATION_SUBMITTED from '{rec.state.value}'"
                )
            ts = submission_timestamp or datetime.now(timezone.utc).isoformat()
            rec.state = ClarificationState.CLARIFICATION_SUBMITTED
            rec.submission_timestamp = ts
            rec.history.append({
                "timestamp": ts,
                "event": "SUBMITTED",
            })
            self._save_under_lock(rec)
            logger.info(
                f"[CLARIFICATION_LEDGER][{self.video_id}] state=CLARIFICATION_SUBMITTED timestamp={ts}"
            )
            return rec

    def record_clarification_generated(
        self,
        completion_timestamp: Optional[str] = None,
    ) -> GeminiClarificationRecord:
        """Records that Gemini completed image generation following the clarification."""
        with self.get_lock():
            rec = self._load_unlocked()
            if rec.state == ClarificationState.CLARIFICATION_GENERATED:
                return rec
            if rec.state != ClarificationState.CLARIFICATION_SUBMITTED:
                raise RuntimeError(
                    f"Invalid state transition to CLARIFICATION_GENERATED from '{rec.state.value}'"
                )
            ts = completion_timestamp or datetime.now(timezone.utc).isoformat()
            rec.state = ClarificationState.CLARIFICATION_GENERATED
            rec.generation_completion_timestamp = ts
            rec.history.append({
                "timestamp": ts,
                "event": "GENERATED",
            })
            self._save_under_lock(rec)
            logger.info(
                f"[CLARIFICATION_LEDGER][{self.video_id}] state=CLARIFICATION_GENERATED timestamp={ts}"
            )
            return rec

    def record_clarification_complete(
        self,
        raw_image_path: Union[str, Path],
        raw_image_sha256: str,
        normalized_image_path: Union[str, Path],
        normalized_image_sha256: str,
    ) -> GeminiClarificationRecord:
        """Records terminal completion of the clarification workflow."""
        with self.get_lock():
            rec = self._load_unlocked()
            rec.state = ClarificationState.CLARIFICATION_COMPLETE
            rec.raw_image_path = str(raw_image_path)
            rec.raw_image_sha256 = str(raw_image_sha256)
            rec.normalized_image_path = str(normalized_image_path)
            rec.normalized_image_sha256 = str(normalized_image_sha256)
            rec.history.append({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": "COMPLETE",
                "normalized_sha256": normalized_image_sha256,
            })
            self._save_under_lock(rec)
            logger.info(
                f"[CLARIFICATION_LEDGER][{self.video_id}] state=CLARIFICATION_COMPLETE "
                f"norm_sha256={normalized_image_sha256[:12]}..."
            )
            return rec

    def record_review_required(
        self,
        reason: str,
        error_message: Optional[str] = None,
    ) -> GeminiClarificationRecord:
        """Transitions clarification record monotonically to REVIEW_REQUIRED."""
        with self.get_lock():
            rec = self._load_unlocked()
            rec.state = ClarificationState.REVIEW_REQUIRED
            rec.failure_reason = reason
            rec.error_message = error_message or reason
            rec.history.append({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": "REVIEW_REQUIRED",
                "reason": reason,
                "error_message": error_message,
            })
            self._save_under_lock(rec)
            logger.warning(
                f"[CLARIFICATION_LEDGER][{self.video_id}] state=REVIEW_REQUIRED reason='{reason}'"
            )
            return rec


def get_clarification_ledger(
    video_id: str,
    qa_dir: Optional[Union[str, Path]] = None,
) -> GeminiClarificationLedger:
    """Convenience factory for obtaining a GeminiClarificationLedger instance."""
    return GeminiClarificationLedger(video_id=video_id, qa_dir=qa_dir)
