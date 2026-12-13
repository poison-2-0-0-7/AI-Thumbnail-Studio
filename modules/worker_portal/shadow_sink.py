"""
modules/worker_portal/shadow_sink.py
====================================
Production Integration Shadow Event Sink.
Captures, validates, and audits real pipeline integration events in an isolated shadow channel
without mutating the live production Worker Portal database or services.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

from loguru import logger

from modules.worker_portal.integration_events import (
    PipelineEventType,
    PipelineIntegrationEvent,
    PipelineProviderFailureCategory,
)
from modules.worker_portal.pipeline_adapter import IntegrationResult


class SecurityScanViolation(BaseModel):
    """Details of a security or secret exposure detection in an event."""

    field_name: str
    pattern_matched: str
    sample: str


class ShadowEventSink:
    """
    Thread-safe shadow sink for recording and validating pipeline integration events.
    Guarantees strict isolation from the live Worker Portal operational database.
    """

    FORBIDDEN_SECRET_PATTERNS = [
        re.compile(r"password", re.IGNORECASE),
        re.compile(r"session_token", re.IGNORECASE),
        re.compile(r"bearer\s+tok_", re.IGNORECASE),
        re.compile(r"profile_path", re.IGNORECASE),
        re.compile(r"User\s*Data", re.IGNORECASE),
        re.compile(r"chrome-profile", re.IGNORECASE),
        re.compile(r"api_key", re.IGNORECASE),
        re.compile(r"secret_key", re.IGNORECASE),
        re.compile(r"cookie", re.IGNORECASE),
    ]

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: List[PipelineIntegrationEvent] = []
        self._processed_keys: set[str] = set()
        self._simulate_failure_count: int = 0

    def set_transient_failures(self, count: int) -> None:
        """Configure sink to simulate N consecutive transient failures before succeeding."""
        with self._lock:
            self._simulate_failure_count = count

    def capture(self, event: PipelineIntegrationEvent) -> IntegrationResult:
        """
        Record and validate an incoming pipeline integration event into the shadow store.
        Performs security scans and idempotency checks.
        """
        with self._lock:
            # 1. Simulate transient failure if configured
            if self._simulate_failure_count > 0:
                self._simulate_failure_count -= 1
                logger.warning(f"ShadowEventSink: simulated transient delivery failure for event {event.event_id}")
                return IntegrationResult(
                    success=False,
                    event_id=event.event_id,
                    event_type=event.event_type.value,
                    error="Simulated transient network/sink error",
                )

            # 2. Security validation scan
            is_secure, violations = self.scan_security(event)
            if not is_secure:
                err_msg = f"Security Violation: event contains prohibited data: {[v.pattern_matched for v in violations]}"
                logger.error(f"ShadowEventSink: {err_msg}")
                return IntegrationResult(
                    success=False,
                    event_id=event.event_id,
                    event_type=event.event_type.value,
                    error=err_msg,
                )

            # 3. Idempotency check
            key = event.get_effective_idempotency_key()
            if key in self._processed_keys:
                return IntegrationResult(
                    success=True,
                    event_id=event.event_id,
                    event_type=event.event_type.value,
                    is_duplicate=True,
                )

            # 4. Record event
            self._events.append(event.model_copy(deep=True))
            self._processed_keys.add(key)

            return IntegrationResult(
                success=True,
                event_id=event.event_id,
                event_type=event.event_type.value,
                is_duplicate=False,
            )

    def scan_security(self, event: PipelineIntegrationEvent) -> Tuple[bool, List[SecurityScanViolation]]:
        """Deep scan event fields and payload for forbidden secrets or browser credentials."""
        violations: List[SecurityScanViolation] = []
        event_dict = event.model_dump()

        def _scan_obj(obj: Any, path: str) -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    current_path = f"{path}.{k}" if path else k
                    for pat in self.FORBIDDEN_SECRET_PATTERNS:
                        if pat.search(k):
                            violations.append(SecurityScanViolation(
                                field_name=current_path,
                                pattern_matched=pat.pattern,
                                sample=f"Key: {k}",
                            ))
                    _scan_obj(v, current_path)
            elif isinstance(obj, list):
                for i, v in enumerate(obj):
                    _scan_obj(v, f"{path}[{i}]")
            elif isinstance(obj, str):
                for pat in self.FORBIDDEN_SECRET_PATTERNS:
                    # Allow non-sensitive words in known safe contexts if any, otherwise flag
                    if pat.search(obj) and not any(safe in obj.lower() for safe in ("without password", "password hashing")):
                        violations.append(SecurityScanViolation(
                            field_name=path,
                            pattern_matched=pat.pattern,
                            sample=obj[:40],
                        ))

        _scan_obj(event_dict, "")
        return len(violations) == 0, violations

    def get_events(self, video_id: Optional[str] = None) -> List[PipelineIntegrationEvent]:
        """Retrieve recorded shadow events, optionally filtered by video_id."""
        with self._lock:
            if video_id:
                return [e for e in self._events if e.video_id == video_id]
            return list(self._events)

    def get_event_count(self) -> int:
        """Get count of unique captured events."""
        with self._lock:
            return len(self._events)

    def clear(self) -> None:
        """Clear recorded events."""
        with self._lock:
            self._events.clear()
            self._processed_keys.clear()
            self._simulate_failure_count = 0
