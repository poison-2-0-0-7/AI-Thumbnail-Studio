"""
modules/generation_canary_policy.py
===================================

Authoritative Backend Enforcement Policy for ``GENERATION_ONLY_CANARY`` Execution Mode.

Enforces strict execution isolation across every backend entry point so Generation-Only
Canary runs cannot drift into outreach, email drafting, Titan IMAP/SMTP operations,
email sending, automatic generation retries, replacement generation, or clarification
submissions.

Guards both:
1. Explicit mode arguments (``execution_mode="GENERATION_ONLY_CANARY"`` / ``canary_mode=True``), AND
2. Active process run-scoped canary boundaries activated ONLY for an explicit canary run
   and cleared cleanly on run completion, reset, or fresh-run initialization.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import threading
from typing import Any, Callable, Dict, Iterator, List, Optional

from loguru import logger


CANARY_EXECUTION_MODE = "GENERATION_ONLY_CANARY"
DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS: float = 420.0

PERMITTED_CANARY_STAGES = frozenset(
    {
        "identity_validation",
        "original_thumbnail_verification",
        "gemini_capability_verification",
        "single_gemini_generation_submission",
        "generation_outcome_verification",
        "local_artifact_persistence",
        "diagnostic_evidence_collection",
    }
)

PROHIBITED_CANARY_OPERATIONS = frozenset(
    {
        "email_drafting",
        "titan_draft_preparation",
        "titan_imap_operation",
        "titan_smtp_operation",
        "email_sending",
        "outreach_execution",
        "automatic_generation_retry",
        "replacement_generation",
        "automatic_clarification_submission",
    }
)


class CanaryModeViolationError(RuntimeError):
    """Raised when a prohibited operation is requested in GENERATION_ONLY_CANARY mode."""

    def __init__(
        self,
        operation: str,
        reason: str,
        *,
        run_id: Optional[str] = None,
        video_id: Optional[str] = None,
        mode: str = CANARY_EXECUTION_MODE,
    ) -> None:
        super().__init__(reason)
        self.operation = operation
        self.reason = reason
        self.run_id = run_id
        self.video_id = video_id
        self.mode = mode


_GUARD_LOCK = threading.RLock()
_ACTIVE_CANARY_RUN_ID: Optional[str] = None
_ACTIVE_CANARY_STARTED_AT: Optional[str] = None
_REJECTION_RECORDS: List[Dict[str, Any]] = []
_REJECTION_SINK: Optional[Callable[[Dict[str, Any]], None]] = None
_MAX_REJECTION_RECORDS = 500


def is_canary_execution_mode(mode: Any) -> bool:
    """Return True if ``mode`` explicitly designates ``GENERATION_ONLY_CANARY``."""
    if mode is None:
        return False
    val = getattr(mode, "value", mode)
    if not isinstance(val, str):
        return False
    clean = val.strip().upper()
    return clean in (CANARY_EXECUTION_MODE, "CANARY", "GENERATION_ONLY")


def activate_canary_mode(run_id: Optional[str] = None) -> str:
    """Activate runtime Generation-Only Canary boundary for the active run."""
    eff_run = str(run_id or "").strip() or f"CANARY-{int(datetime.now(timezone.utc).timestamp())}"
    with _GUARD_LOCK:
        global _ACTIVE_CANARY_RUN_ID, _ACTIVE_CANARY_STARTED_AT
        _ACTIVE_CANARY_RUN_ID = eff_run
        _ACTIVE_CANARY_STARTED_AT = datetime.now(timezone.utc).isoformat()
    logger.info(f"[CANARY_BOUNDARY] Activated GENERATION_ONLY_CANARY runtime guard (run_id={eff_run}).")
    return eff_run


def deactivate_canary_mode(run_id: Optional[str] = None, force: bool = False) -> None:
    """
    Deactivate runtime Generation-Only Canary boundary so it cannot leak into subsequent runs.
    """
    with _GUARD_LOCK:
        global _ACTIVE_CANARY_RUN_ID, _ACTIVE_CANARY_STARTED_AT
        if _ACTIVE_CANARY_RUN_ID is None:
            return
        if not force and run_id is not None and str(run_id).strip() and _ACTIVE_CANARY_RUN_ID != str(run_id).strip():
            return
        prev = _ACTIVE_CANARY_RUN_ID
        _ACTIVE_CANARY_RUN_ID = None
        _ACTIVE_CANARY_STARTED_AT = None
    logger.info(f"[CANARY_BOUNDARY] Deactivated GENERATION_ONLY_CANARY runtime guard (prior run_id={prev}).")


def register_canary_rejection_sink(sink: Optional[Callable[[Dict[str, Any]], None]]) -> None:
    """Register or clear a callback notified whenever a canary violation is rejected."""
    with _GUARD_LOCK:
        global _REJECTION_SINK
        _REJECTION_SINK = sink


def get_active_canary_run_id() -> Optional[str]:
    with _GUARD_LOCK:
        return _ACTIVE_CANARY_RUN_ID


def is_canary_mode_active(
    *,
    mode: Any = None,
    canary_mode: Optional[bool] = None,
) -> bool:
    """Return True if canary boundary enforcement applies to the current call."""
    if canary_mode is True:
        return True
    if is_canary_execution_mode(mode):
        return True
    with _GUARD_LOCK:
        return _ACTIVE_CANARY_RUN_ID is not None


def record_canary_rejection(
    operation: str,
    reason: str,
    *,
    run_id: Optional[str] = None,
    video_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Record a rejected prohibited operation during GENERATION_ONLY_CANARY mode."""
    with _GUARD_LOCK:
        eff_run = str(run_id or _ACTIVE_CANARY_RUN_ID or "").strip() or None
        entry: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "mode": CANARY_EXECUTION_MODE,
            "operation": str(operation),
            "reason": str(reason),
            "run_id": eff_run,
            "video_id": str(video_id).strip() if video_id else None,
            "details": dict(details) if isinstance(details, dict) else {},
        }
        _REJECTION_RECORDS.append(entry)
        if len(_REJECTION_RECORDS) > _MAX_REJECTION_RECORDS:
            del _REJECTION_RECORDS[: len(_REJECTION_RECORDS) - _MAX_REJECTION_RECORDS]
        sink = _REJECTION_SINK

    logger.warning(
        f"[CANARY_BOUNDARY][REJECTED] operation={entry['operation']} "
        f"run_id={entry['run_id'] or 'NONE'} video_id={entry['video_id'] or 'NONE'} "
        f"reason={entry['reason']}"
    )
    if sink is not None:
        try:
            sink(dict(entry))
        except Exception:
            pass
    return entry


def get_canary_rejections(run_id: Optional[str] = None) -> List[Dict[str, Any]]:
    with _GUARD_LOCK:
        if run_id is None:
            return [dict(r) for r in _REJECTION_RECORDS]
        clean = str(run_id).strip()
        return [dict(r) for r in _REJECTION_RECORDS if r.get("run_id") == clean]


def clear_canary_rejections() -> None:
    with _GUARD_LOCK:
        _REJECTION_RECORDS.clear()


def enforce_canary_boundary(
    operation: str,
    *,
    mode: Any = None,
    canary_mode: Optional[bool] = None,
    run_id: Optional[str] = None,
    video_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Fail closed if ``operation`` is requested while ``GENERATION_ONLY_CANARY`` mode is active.
    Records the rejection and raises ``CanaryModeViolationError`` before any external call.
    """
    if not is_canary_mode_active(mode=mode, canary_mode=canary_mode):
        return
    eff_op = str(operation or "prohibited_operation").strip()
    eff_run = str(run_id or get_active_canary_run_id() or "").strip() or None
    reason = (
        f"GENERATION_ONLY_CANARY_BLOCKED: Operation '{eff_op}' is prohibited in "
        f"GENERATION_ONLY_CANARY execution mode."
    )
    record_canary_rejection(
        eff_op,
        reason,
        run_id=eff_run,
        video_id=video_id,
        details=details,
    )
    raise CanaryModeViolationError(
        eff_op,
        reason,
        run_id=eff_run,
        video_id=str(video_id).strip() if video_id else None,
    )


def guard_email_send_operation(
    *,
    mode: Any = None,
    canary_mode: Optional[bool] = None,
    run_id: Optional[str] = None,
    video_id: Optional[str] = None,
    recipient: Optional[str] = None,
) -> None:
    """
    Explicit fail-closed email sending guard.
    In GENERATION_ONLY_CANARY mode records ``email_sending`` rejection and raises
    ``CanaryModeViolationError``; in normal production mode enforces ``DRAFT_ONLY``.
    """
    enforce_canary_boundary(
        "email_sending",
        mode=mode,
        canary_mode=canary_mode,
        run_id=run_id,
        video_id=video_id,
        details={"recipient": recipient} if recipient else None,
    )
    raise RuntimeError(
        "DRAFT_ONLY_POLICY: Direct email sending is disabled in TAI; only draft creation is permitted in normal mode."
    )


@contextmanager
def canary_execution_scope(run_id: Optional[str] = None) -> Iterator[str]:
    """Scoped runtime context activating GENERATION_ONLY_CANARY and cleaning up on exit."""
    eff_id = activate_canary_mode(run_id=run_id)
    try:
        yield eff_id
    finally:
        deactivate_canary_mode(run_id=eff_id, force=True)
