"""
modules/control_center/log_streamer.py
======================================
Real-time Loguru log interceptor and streaming sink for TAI Control Center.
Captures structured logs across all workers, maintains an in-memory ring buffer,
and broadcasts live log entries to connected UI clients.
"""

from __future__ import annotations

import collections
from datetime import datetime, timezone
import threading
from typing import Any, Dict, List, Optional

from loguru import logger

from modules.control_center.event_manager import EventType, get_event_manager


class LogStreamer:
    """Thread-safe in-memory log buffer and Loguru sink connector."""

    def __init__(self, buffer_size: int = 1500) -> None:
        self._lock = threading.RLock()
        self._buffer: collections.deque[Dict[str, Any]] = collections.deque(maxlen=buffer_size)
        self._event_manager = get_event_manager()
        self._sink_id: Optional[int] = None
        self._attached = False

    def attach_logger(self) -> None:
        """Attach custom Loguru sink to intercept all pipeline logs."""
        with self._lock:
            if self._attached:
                return

            def _log_sink(message: Any) -> None:
                record = message.record
                level_name = record["level"].name
                msg_text = record["message"]
                time_iso = record["time"].isoformat()
                file_name = record["file"].name if record.get("file") else ""
                line_no = record["line"] if record.get("line") else 0

                entry = {
                    "time": time_iso,
                    "level": level_name,
                    "message": msg_text,
                    "file": f"{file_name}:{line_no}",
                }

                with self._lock:
                    self._buffer.append(entry)

                # Broadcast live event
                self._event_manager.publish(
                    event_type=EventType.LOG_EMITTED,
                    data=entry,
                    metadata={"level": level_name},
                )

            self._sink_id = logger.add(
                _log_sink,
                level="DEBUG",
                enqueue=True,
                backtrace=False,
                diagnose=False,
            )
            self._attached = True

    def get_logs(
        self,
        level: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """Query buffered logs with level and keyword filtering."""
        with self._lock:
            items = list(self._buffer)

        if level and level.upper() != "ALL":
            target_level = level.upper()
            items = [log for log in items if log["level"].upper() == target_level]

        if search:
            query = search.lower()
            items = [log for log in items if query in log["message"].lower() or query in log.get("file", "").lower()]

        if limit > 0:
            items = items[-limit:]

        return items

    def clear(self) -> None:
        """Clear memory buffer display (does NOT delete persistent disk logs)."""
        with self._lock:
            self._buffer.clear()


# Global singleton instance
_GLOBAL_LOG_STREAMER: Optional[LogStreamer] = None
_LOG_STREAMER_LOCK = threading.Lock()


def get_log_streamer() -> LogStreamer:
    global _GLOBAL_LOG_STREAMER
    with _LOG_STREAMER_LOCK:
        if _GLOBAL_LOG_STREAMER is None:
            _GLOBAL_LOG_STREAMER = LogStreamer()
            _GLOBAL_LOG_STREAMER.attach_logger()
        return _GLOBAL_LOG_STREAMER
