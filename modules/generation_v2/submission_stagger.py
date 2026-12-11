"""
modules/generation_v2/submission_stagger.py
===========================================

Configurable Inter-Worker Submission Stagger for Generation Engine V2.

Authority: Phase 2 Revision 4.5.

Guarantees:
- Default stagger: 3.0 seconds.
- Configurable range: 2.0 to 5.0 seconds.
- Applies staggering immediately prior to Gemini prompt submission.
- Does not delay browser initialization, video analysis, or creative brief preparation.
- Preserves independent worker execution and account isolation.
- Ensures no two workers submit prompts simultaneously or bypass the scheduler.
- Does not introduce a global browser lock that serializes image generation.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, List, Optional
from loguru import logger

from modules.config import (
    DEFAULT_SUBMISSION_STAGGER_SECONDS,
    MAX_SUBMISSION_STAGGER_SECONDS,
    MIN_SUBMISSION_STAGGER_SECONDS,
    PROJECT_ROOT,
    SUBMISSION_STAGGER_SECONDS,
)
from modules.generation_v2.sync import NamedMutex


class SubmissionStaggerError(Exception):
    """Base exception for submission stagger operations."""
    pass


class StaggerBoundaryError(ValueError, SubmissionStaggerError):
    """Raised when configured stagger falls outside the allowed 2.0-5.0s range."""
    pass


class SubmissionStaggerGate:
    """
    Coordinates inter-worker prompt submission pacing.
    Enforces a mandatory minimum interval between consecutive prompt submissions
    across concurrent workers to prevent edge gateway burst throttling.
    """

    def __init__(
        self,
        stagger_seconds: float = SUBMISSION_STAGGER_SECONDS,
        min_stagger: float = MIN_SUBMISSION_STAGGER_SECONDS,
        max_stagger: float = MAX_SUBMISSION_STAGGER_SECONDS,
        state_file: Optional[Path] = None,
        mutex_name: str = "Local\\TAI_GEMINI_SUBMISSION_STAGGER_MUTEX",
        enabled: bool = True,
        allow_boundary_bypass: bool = False,
    ):
        self._min_stagger = float(min_stagger)
        self._max_stagger = float(max_stagger)
        self._allow_boundary_bypass = allow_boundary_bypass

        # Validate boundary
        self._validate_stagger(stagger_seconds)
        self._stagger_seconds = float(stagger_seconds)

        self._enabled = enabled
        self._state_file = Path(state_file) if state_file else None
        self._mutex_name = mutex_name
        self._thread_lock = threading.RLock()
        self._last_submission_time = 0.0
        self._history: List[Dict[str, Any]] = []

        # Read persisted state if available
        if self._state_file and self._state_file.exists():
            try:
                data = json.loads(self._state_file.read_text(encoding="utf-8"))
                self._last_submission_time = float(data.get("last_submission_time", 0.0))
            except Exception as e:
                logger.debug(f"[SUBMISSION_STAGGER] Note reading state file: {e}")

    def _validate_stagger(self, seconds: float) -> None:
        """Validates that stagger duration is within configured boundaries."""
        if not self._allow_boundary_bypass:
            if seconds < self._min_stagger or seconds > self._max_stagger:
                raise StaggerBoundaryError(
                    f"Configured submission stagger {seconds:.2f}s is outside allowed "
                    f"boundary [{self._min_stagger:.1f}s, {self._max_stagger:.1f}s]."
                )

    @property
    def stagger_seconds(self) -> float:
        """Configured inter-worker submission stagger in seconds."""
        return self._stagger_seconds

    @stagger_seconds.setter
    def stagger_seconds(self, value: float) -> None:
        self._validate_stagger(value)
        with self._thread_lock:
            self._stagger_seconds = float(value)
            logger.info(f"[SUBMISSION_STAGGER] Stagger duration updated to {self._stagger_seconds:.2f}s")

    @property
    def enabled(self) -> bool:
        """Whether submission staggering is active."""
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        with self._thread_lock:
            self._enabled = bool(value)

    @property
    def last_submission_time(self) -> float:
        """Timestamp of the most recent prompt submission."""
        with self._thread_lock:
            return self._last_submission_time

    def acquire_submission_slot(self, worker_id: str, timeout_seconds: float = 60.0) -> float:
        """
        Paces prompt submission across workers.
        Calculates required stagger delay since the last submission, sleeps for that duration,
        commits the new submission timestamp, and releases the lock immediately.
        
        Returns:
            delay_applied (float): Seconds spent waiting before acquiring the submission slot.
        """
        delay_applied = 0.0

        # Acquire in-process reentrant lock
        with self._thread_lock:
            # Also acquire cross-process NamedMutex if configured
            named_mutex = NamedMutex(name=self._mutex_name)
            try:
                named_mutex.acquire(timeout_seconds=timeout_seconds)
            except Exception as mutex_err:
                logger.debug(f"[SUBMISSION_STAGGER] NamedMutex acquire note: {mutex_err}")

            try:
                # Refresh from state file if cross-process
                if self._state_file and self._state_file.exists():
                    try:
                        data = json.loads(self._state_file.read_text(encoding="utf-8"))
                        persisted_t = float(data.get("last_submission_time", 0.0))
                        if persisted_t > self._last_submission_time:
                            self._last_submission_time = persisted_t
                    except Exception:
                        pass

                now = time.time()
                if self._enabled and self._last_submission_time > 0.0:
                    elapsed = now - self._last_submission_time
                    if elapsed < self._stagger_seconds:
                        delay_applied = self._stagger_seconds - elapsed
                        logger.info(
                            f"[SUBMISSION_STAGGER][{worker_id}] Pacing submission: sleeping "
                            f"{delay_applied:.2f}s to maintain {self._stagger_seconds:.1f}s inter-worker stagger..."
                        )
                        time.sleep(delay_applied)

                # Commit new submission slot timestamp
                committed_now = time.time()
                self._last_submission_time = committed_now

                # Persist to disk if state file is set
                if self._state_file:
                    try:
                        self._state_file.parent.mkdir(parents=True, exist_ok=True)
                        tmp_file = self._state_file.with_suffix(".tmp")
                        tmp_file.write_text(
                            json.dumps({
                                "last_submission_time": committed_now,
                                "last_worker_id": worker_id,
                                "stagger_seconds": self._stagger_seconds,
                            }),
                            encoding="utf-8",
                        )
                        tmp_file.replace(self._state_file)
                    except Exception as disk_err:
                        logger.debug(f"[SUBMISSION_STAGGER] State persist note: {disk_err}")

                self._history.append({
                    "worker_id": worker_id,
                    "timestamp": committed_now,
                    "delay_applied": delay_applied,
                    "stagger_interval": self._stagger_seconds,
                })

            finally:
                try:
                    named_mutex.release()
                    named_mutex.close()
                except Exception:
                    pass

        return delay_applied

    @contextmanager
    def stagger(self, worker_id: str, timeout_seconds: float = 60.0):
        """
        Context manager for staggered submission.
        Acquires slot and yields. Lock is NOT held during yield, ensuring image generation
        is never serialized.
        """
        delay = self.acquire_submission_slot(worker_id=worker_id, timeout_seconds=timeout_seconds)
        yield delay

    def get_history(self) -> List[Dict[str, Any]]:
        """Returns forensic history of all staggered submissions."""
        with self._thread_lock:
            return list(self._history)

    def reset(self) -> None:
        """Resets gate state and submission history."""
        with self._thread_lock:
            self._last_submission_time = 0.0
            self._history.clear()
            if self._state_file and self._state_file.exists():
                try:
                    self._state_file.unlink(missing_ok=True)
                except Exception:
                    pass


# -----------------------------------------------------------------------------
# Global Singleton Accessor
# -----------------------------------------------------------------------------
_GLOBAL_STAGGER_GATE: Optional[SubmissionStaggerGate] = None
_GLOBAL_GATE_LOCK = threading.Lock()


def get_submission_stagger_gate(
    stagger_seconds: Optional[float] = None,
    state_file: Optional[Path] = None,
    allow_boundary_bypass: bool = False,
) -> SubmissionStaggerGate:
    """Provides thread-safe access to the global SubmissionStaggerGate."""
    global _GLOBAL_STAGGER_GATE
    with _GLOBAL_GATE_LOCK:
        if _GLOBAL_STAGGER_GATE is None:
            sec = stagger_seconds if stagger_seconds is not None else SUBMISSION_STAGGER_SECONDS
            s_file = state_file or (PROJECT_ROOT / "data" / "runtime" / "submission_stagger.state")
            _GLOBAL_STAGGER_GATE = SubmissionStaggerGate(
                stagger_seconds=sec,
                state_file=s_file,
                allow_boundary_bypass=allow_boundary_bypass,
            )
        elif stagger_seconds is not None:
            _GLOBAL_STAGGER_GATE.stagger_seconds = stagger_seconds
        return _GLOBAL_STAGGER_GATE


def reset_submission_stagger_gate() -> None:
    """Resets and invalidates the global SubmissionStaggerGate instance."""
    global _GLOBAL_STAGGER_GATE
    with _GLOBAL_GATE_LOCK:
        if _GLOBAL_STAGGER_GATE is not None:
            _GLOBAL_STAGGER_GATE.reset()
            _GLOBAL_STAGGER_GATE = None
