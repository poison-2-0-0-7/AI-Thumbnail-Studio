"""
modules/control_center/event_manager.py
=======================================
Thread-safe Event Bus and pub/sub engine for TAI Control Center.
Supports replay buffers, reconnection recovery, structured lifecycle events,
and Server-Sent Events (SSE) streaming.
"""

from __future__ import annotations

import collections
from datetime import datetime, timezone
import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional


class EventType:
    JOB_CREATED = "JOB_CREATED"
    JOB_QUEUED = "JOB_QUEUED"
    JOB_STARTED = "JOB_STARTED"
    STAGE_STARTED = "STAGE_STARTED"
    STAGE_PROGRESS = "STAGE_PROGRESS"
    STAGE_COMPLETED = "STAGE_COMPLETED"
    STAGE_FAILED = "STAGE_FAILED"
    JOB_PAUSED = "JOB_PAUSED"
    JOB_RESUMED = "JOB_RESUMED"
    JOB_COMPLETED = "JOB_COMPLETED"
    JOB_SKIPPED = "JOB_SKIPPED"
    JOB_CANCELLED = "JOB_CANCELLED"
    SERVICE_CONNECTED = "SERVICE_CONNECTED"
    SERVICE_DISCONNECTED = "SERVICE_DISCONNECTED"
    ERROR_OCCURRED = "ERROR_OCCURRED"
    LOG_EMITTED = "LOG_EMITTED"
    SYSTEM_METRICS = "SYSTEM_METRICS"
    PIPELINE_STATE_CHANGED = "PIPELINE_STATE_CHANGED"
    PROSPECTING_STARTED = "PROSPECTING_STARTED"
    PROSPECTING_STOPPED = "PROSPECTING_STOPPED"
    PROSPECTING_COMPLETED = "PROSPECTING_COMPLETED"
    CREATOR_SELECTED = "CREATOR_SELECTED"
    VIDEO_SELECTED = "VIDEO_SELECTED"
    TITAN_SENDER_CHANGED = "TITAN_SENDER_CHANGED"
    EMAIL_RESEARCH_QUEUED = "EMAIL_RESEARCH_QUEUED"
    EMAIL_RESEARCH_STARTED = "EMAIL_RESEARCH_STARTED"
    EMAIL_SOURCE_STARTED = "EMAIL_SOURCE_STARTED"
    EMAIL_SOURCE_COMPLETED = "EMAIL_SOURCE_COMPLETED"
    EMAIL_FOUND = "EMAIL_FOUND"
    EMAIL_NOT_FOUND = "EMAIL_NOT_FOUND"
    EMAIL_RESEARCH_BLOCKED = "EMAIL_RESEARCH_BLOCKED"
    EMAIL_RESEARCH_FAILED = "EMAIL_RESEARCH_FAILED"
    EMAIL_RESEARCH_COMPLETED = "EMAIL_RESEARCH_COMPLETED"
    AUTOMATION_DESKTOP_STATE_CHANGED = "AUTOMATION_DESKTOP_STATE_CHANGED"
    READINESS_CHANGED = "READINESS_CHANGED"
    DEPENDENCY_STATE_CHANGED = "DEPENDENCY_STATE_CHANGED"
    CREATORS_ADMITTED = "CREATORS_ADMITTED"
    QUEUE_UPDATED = "QUEUE_UPDATED"


class EventManager:
    """
    Central thread-safe Event Bus for pipeline lifecycle and UI telemetry.
    Maintains an in-memory replay buffer for reconnecting clients.
    """

    def __init__(self, buffer_size: int = 500) -> None:
        self._lock = threading.RLock()
        self._buffer_size = buffer_size
        self._events: collections.deque[Dict[str, Any]] = collections.deque(maxlen=buffer_size)
        self._subscribers: List[Callable[[Dict[str, Any]], None]] = []
        self._seq: int = 0

    def publish(
        self,
        event_type: str,
        job_id: Optional[str] = None,
        creator_id: Optional[str] = None,
        stage: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        timestamp: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Publish a structured lifecycle event to all active subscribers
        and append it to the replay buffer.
        """
        with self._lock:
            self._seq += 1
            seq = self._seq
            now_iso = timestamp or datetime.now(timezone.utc).isoformat()
            
            payload = {
                "seq": seq,
                "event": event_type,
                "event_type": event_type,
                "job_id": job_id or "",
                "creator_id": creator_id or "",
                "stage": stage or "",
                "timestamp": now_iso,
                "metadata": metadata or {},
                "data": data or {},
            }
            self._events.append(payload)
            listeners = list(self._subscribers)

        # Notify subscribers outside the lock to prevent deadlock
        for callback in listeners:
            try:
                callback(payload)
            except Exception:
                pass

        return payload

    def subscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        """Register a callback for real-time events."""
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        """Unregister an event callback."""
        with self._lock:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

    def get_recent_events(
        self,
        since_seq: Optional[int] = None,
        limit: Optional[int] = None,
        event_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve recent events from the replay buffer for recovery."""
        with self._lock:
            items = list(self._events)

        if since_seq is not None:
            items = [ev for ev in items if ev.get("seq", 0) > since_seq]

        if event_type:
            items = [ev for ev in items if ev.get("event") == event_type]

        if limit is not None and limit > 0:
            items = items[-limit:]

        return items

    def clear(self) -> None:
        """Clear the event buffer."""
        with self._lock:
            self._events.clear()


# Global singleton instance
_GLOBAL_EVENT_MANAGER: Optional[EventManager] = None
_EVENT_MANAGER_LOCK = threading.Lock()


def get_event_manager() -> EventManager:
    global _GLOBAL_EVENT_MANAGER
    with _EVENT_MANAGER_LOCK:
        if _GLOBAL_EVENT_MANAGER is None:
            _GLOBAL_EVENT_MANAGER = EventManager()
        return _GLOBAL_EVENT_MANAGER
