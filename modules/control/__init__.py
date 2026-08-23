"""
modules/control
================
Backward-compatible control state manager package.
"""

import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field
import json

from modules.control.command_handler import CommandHandler

__all__ = [
    "PipelineLifecycleState",
    "AttentionEvent",
    "ConcurrentCreatorState",
    "ControlStateManager",
    "CommandHandler",
]



class PipelineLifecycleState(str, Enum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPING = "STOPPING"
    CRASHED = "CRASHED"
    HUNG = "HUNG"


@dataclass
class AttentionEvent:
    event_id: str
    event_type: str
    creator_name: str
    video_id: str
    title: str
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class ConcurrentCreatorState:
    creator_id: str
    channel_name: str
    video_id: str
    video_title: str
    stage: str = "MODULE_0"
    email: Optional[str] = None
    stage_flags: Dict[str, str] = field(default_factory=dict)
    attempts: int = 1


class ControlStateManager:
    """ControlStateManager tracking pipeline and creator telemetry."""

    def __init__(self, snapshot_path: Optional[Path] = None) -> None:
        self.snapshot_path = snapshot_path
        self._running = False
        self._paused = False
        self._stopped = False
        self.pipeline_pid: Optional[int] = None
        self.last_heartbeat_time: float = time.time()
        self._sent_keys: set[str] = set()
        self._target_drafts = 10
        self._current_drafts = 0
        self.state: PipelineLifecycleState = PipelineLifecycleState.STOPPED
        self._creators: Dict[str, ConcurrentCreatorState] = {}
        self._attention_events: List[AttentionEvent] = []
        self._attention_file_path: Optional[Path] = None
        self._attention_listeners: List[Any] = []
        self._approval_listeners: List[Any] = []
        self._waiting_candidates: Dict[str, Any] = {}

    def add_attention_listener(self, fn: Any) -> None:
        if fn not in self._attention_listeners:
            self._attention_listeners.append(fn)

    def add_approval_listener(self, fn: Any) -> None:
        if fn not in self._approval_listeners:
            self._approval_listeners.append(fn)

    def set_waiting_approval(self, candidate: Any) -> None:
        vid = getattr(candidate, "video_id", "cand")
        self._waiting_candidates[vid] = candidate

    def approve_candidate(self, video_id: str) -> None:
        cand = self._waiting_candidates.get(video_id)
        c_name = getattr(cand, "channel_name", "Creator") if cand else "Creator"
        title = getattr(cand, "title", "Video") if cand else "Video"
        self.emit_approval_event("APPROVE", {"video_id": video_id, "channel_name": c_name, "title": title})

    def emit_approval_event(self, event_type: str, details: Dict[str, Any]) -> None:
        event_key = f"{details.get('video_id')}_{event_type}"
        if event_key in self._sent_keys:
            return
        self._sent_keys.add(event_key)
        for fn in list(self._approval_listeners):
            try:
                fn(event_type, details)
            except Exception:
                pass


    def start(self) -> None:
        self._running = True
        self._paused = False
        self._stopped = False
        self.state = PipelineLifecycleState.RUNNING
        self.last_heartbeat_time = time.time()

    def stop(self) -> None:
        self._running = False
        self._stopped = True
        self.state = PipelineLifecycleState.STOPPED
        self.pipeline_pid = None

    def request_stop(self) -> None:
        self._stopped = True
        self.state = PipelineLifecycleState.STOPPING

    def is_stop_requested(self) -> bool:
        return self._stopped

    def request_pause(self) -> None:
        self._paused = True
        self.state = PipelineLifecycleState.PAUSED

    def acknowledge_paused(self) -> None:
        self._paused = True
        self.state = PipelineLifecycleState.PAUSED

    def is_pause_requested(self) -> bool:
        return self._paused

    def resume(self) -> None:
        self._paused = False
        self.state = PipelineLifecycleState.RUNNING
        self.last_heartbeat_time = time.time()

    def get_current_drafts(self) -> int:
        return self._current_drafts

    def get_completed_drafts(self) -> int:
        return self._current_drafts

    def get_target_drafts(self) -> int:
        return self._target_drafts

    def set_target_drafts(self, val: int) -> None:
        self._target_drafts = val

    def record_draft_created(self, *args: Any, **kwargs: Any) -> bool:
        self._current_drafts += 1
        return True

    def update_stage(self, stage_name: str, creator_name: str = "", video_title: str = "", **kwargs: Any) -> None:
        c_id = kwargs.get("creator_id") or creator_name or "default_creator"
        if c_id not in self._creators:
            self._creators[c_id] = ConcurrentCreatorState(
                creator_id=c_id,
                channel_name=creator_name or "Creator",
                video_id=kwargs.get("video_id", c_id),
                video_title=video_title or "Video",
                stage=stage_name,
            )
        else:
            self._creators[c_id].stage = stage_name

    def update_creator_pipeline_state(
        self,
        creator_id: str,
        channel_name: str,
        video_id: str,
        video_title: str,
        stage: str,
        email: Optional[str] = None,
        stage_flags: Optional[Dict[str, str]] = None,
        attempts: int = 1,
    ) -> None:
        self._creators[creator_id] = ConcurrentCreatorState(
            creator_id=creator_id,
            channel_name=channel_name,
            video_id=video_id,
            video_title=video_title,
            stage=stage,
            email=email,
            stage_flags=stage_flags or {},
            attempts=attempts,
        )

    def record_attention_event(
        self,
        event_type: str,
        creator_name: str = "",
        video_id: str = "",
        title: str = "",
        reason: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> AttentionEvent:
        event_id = f"{video_id or creator_name}_{event_type}"
        for ev in self._attention_events:
            if ev.event_id == event_id or (ev.video_id == video_id and ev.event_type == event_type and video_id):
                return ev

        ev = AttentionEvent(
            event_id=event_id,
            event_type=event_type,
            creator_name=creator_name,
            video_id=video_id,
            title=title,
            reason=reason,
            details=details or {},
        )
        self._attention_events.append(ev)
        self._save_attention_events()
        for fn in list(self._attention_listeners):
            try:
                fn(ev)
            except Exception:
                pass
        return ev

    def get_attention_events(self) -> List[AttentionEvent]:
        self._load_attention_events()
        return list(self._attention_events)

    def _load_attention_events(self) -> None:
        if self._attention_file_path and self._attention_file_path.exists():
            try:
                raw_data = json.loads(self._attention_file_path.read_text(encoding="utf-8"))
                loaded = []
                for item in raw_data:
                    loaded.append(AttentionEvent(
                        event_id=item.get("event_id", ""),
                        event_type=item.get("event_type", ""),
                        creator_name=item.get("creator_name", ""),
                        video_id=item.get("video_id", ""),
                        title=item.get("title", ""),
                        reason=item.get("reason", ""),
                        details=item.get("details", {}),
                        created_at=item.get("created_at", datetime.now(timezone.utc).isoformat()),
                    ))
                self._attention_events = loaded
            except Exception:
                pass

    def _save_attention_events(self) -> None:
        if self._attention_file_path:
            try:
                self._attention_file_path.parent.mkdir(parents=True, exist_ok=True)
                payload = [
                    {
                        "event_id": ev.event_id,
                        "event_type": ev.event_type,
                        "creator_name": ev.creator_name,
                        "video_id": ev.video_id,
                        "title": ev.title,
                        "reason": ev.reason,
                        "details": ev.details,
                        "created_at": ev.created_at,
                    }
                    for ev in self._attention_events
                ]
                self._attention_file_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            except Exception:
                pass
