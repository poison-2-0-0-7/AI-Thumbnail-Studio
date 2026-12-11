"""
modules/control
================
Centralized control state manager, metrics collector, and command handler package.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union
from dataclasses import dataclass, field

from loguru import logger
from modules.control.command_handler import CommandHandler

__all__ = [
    "PipelineLifecycleState",
    "ApprovalStatus",
    "AttentionEvent",
    "ConcurrentCreatorState",
    "ActiveCandidateContext",
    "GpuTelemetry",
    "MetricsCollector",
    "ControlStateManager",
    "CommandHandler",
]


class PipelineLifecycleState(str, Enum):
    STARTING = "STARTING"
    READY = "READY"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    COMPLETED = "COMPLETED"
    CLOSED = "CLOSED"
    IDLE = "READY"
    PAUSED = "PAUSED"
    CRASHED = "CRASHED"
    HUNG = "HUNG"
    WAITING_APPROVAL = "WAITING_APPROVAL"


class ApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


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
    failure_reason: Optional[str] = None
    status: str = "RUNNING"


@dataclass
class ActiveCandidateContext:
    video_id: str
    candidate: Any
    analysis: Any = None
    email: Optional[str] = None
    email_source: Optional[str] = None
    approval_message_id: Optional[int] = None
    status: ApprovalStatus = ApprovalStatus.PENDING
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class GpuTelemetry:
    has_gpu: bool = False
    gpu_name: str = "N/A"
    vram_total_mb: float = 0.0
    vram_used_mb: float = 0.0
    vram_free_mb: float = 0.0
    gpu_utilization_pct: float = 0.0
    temperature_c: float = 0.0


class MetricsCollector:
    """MetricsCollector for GPU, CPU, and pipeline throughput telemetry."""

    def __init__(self, state_manager: Optional[Any] = None) -> None:
        self.state_manager = state_manager

    def query_gpu_telemetry(self) -> GpuTelemetry:
        """Safely query real GPU telemetry or return fallback."""
        try:
            import torch
            if torch.cuda.is_available():
                name = torch.cuda.get_device_name(0)
                mem_alloc = torch.cuda.memory_allocated(0) / (1024 * 1024)
                mem_res = torch.cuda.memory_reserved(0) / (1024 * 1024)
                total = 0.0
                try:
                    total = torch.cuda.get_device_properties(0).total_memory / (1024 * 1024)
                except Exception:
                    total = mem_res
                return GpuTelemetry(
                    has_gpu=True,
                    gpu_name=name,
                    vram_total_mb=round(total, 1),
                    vram_used_mb=round(mem_alloc, 1),
                    vram_free_mb=round(max(0.0, total - mem_alloc), 1),
                    gpu_utilization_pct=round((mem_alloc / total * 100.0) if total > 0 else 0.0, 1),
                    temperature_c=0.0,
                )
        except Exception:
            pass

        # Try pynvml
        try:
            import pynvml
            pynvml.nvmlInit()
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            name = pynvml.nvmlDeviceGetName(handle)
            if isinstance(name, bytes):
                name = name.decode("utf-8")
            mem_info = pynvml.nvmlDeviceGetMemoryInfo(handle)
            util = pynvml.nvmlDeviceGetUtilizationRates(handle)
            temp = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
            return GpuTelemetry(
                has_gpu=True,
                gpu_name=name,
                vram_total_mb=round(mem_info.total / (1024 * 1024), 1),
                vram_used_mb=round(mem_info.used / (1024 * 1024), 1),
                vram_free_mb=round(mem_info.free / (1024 * 1024), 1),
                gpu_utilization_pct=float(util.gpu),
                temperature_c=float(temp),
            )
        except Exception:
            pass

        return GpuTelemetry(
            has_gpu=False,
            gpu_name="Unavailable",
            vram_total_mb=0.0,
            vram_used_mb=0.0,
            vram_free_mb=0.0,
            gpu_utilization_pct=0.0,
            temperature_c=0.0,
        )


class ControlStateManager:
    """ControlStateManager tracking pipeline and creator telemetry with thread safety."""

    def __init__(self, snapshot_path: Optional[Path] = None) -> None:
        self.snapshot_path = Path(snapshot_path) if snapshot_path else None
        self._lock = threading.RLock()
        self._running = False
        self._paused = False
        self._stopped = False
        self._stop_requested = False
        self._pause_requested = False
        self.pipeline_pid: Optional[int] = None
        self.last_heartbeat_time: float = time.time()
        self._sent_keys: Set[str] = set()
        self._approved_history: Set[str] = set()
        self._target_drafts = 10
        self._current_drafts = 0
        self._approved_count = 0
        self._rejected_count = 0
        self._auto_approve_remaining = 0
        self.state: PipelineLifecycleState = PipelineLifecycleState.IDLE
        self._creators: Dict[str, ConcurrentCreatorState] = {}
        self._attention_events: List[AttentionEvent] = []
        self._attention_file_path: Optional[Path] = None
        self._attention_listeners: List[Any] = []
        self._approval_listeners: List[Any] = []
        self._waiting_candidates: Dict[str, Any] = {}
        self._active_candidate: Optional[ActiveCandidateContext] = None

    def add_attention_listener(self, fn: Any) -> None:
        if fn not in self._attention_listeners:
            self._attention_listeners.append(fn)

    def add_approval_listener(self, fn: Any) -> None:
        if fn not in self._approval_listeners:
            self._approval_listeners.append(fn)

    def is_running(self) -> bool:
        with self._lock:
            return self._running and self.state == PipelineLifecycleState.RUNNING

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused or self.state == PipelineLifecycleState.PAUSED

    def is_stopped(self) -> bool:
        with self._lock:
            return self._stopped or self.state in (PipelineLifecycleState.STOPPED, PipelineLifecycleState.READY)

    def is_completed(self) -> bool:
        with self._lock:
            return self.state == PipelineLifecycleState.COMPLETED

    def is_stop_requested(self) -> bool:
        with self._lock:
            return self._stop_requested

    def is_pause_requested(self) -> bool:
        with self._lock:
            return self._pause_requested or self._paused

    def get_active_candidate(self) -> Optional[ActiveCandidateContext]:
        with self._lock:
            return self._active_candidate

    def set_waiting_approval(
        self,
        candidate: Any,
        analysis: Any = None,
        email: Optional[str] = None,
        email_source: Optional[str] = None,
        approval_message_id: Optional[int] = None,
    ) -> ActiveCandidateContext:
        with self._lock:
            vid = getattr(candidate, "video_id", "cand")
            self._waiting_candidates[vid] = candidate
            ctx = ActiveCandidateContext(
                video_id=vid,
                candidate=candidate,
                analysis=analysis,
                email=email,
                email_source=email_source,
                approval_message_id=approval_message_id,
                status=ApprovalStatus.PENDING,
            )
            self._active_candidate = ctx
            self.state = PipelineLifecycleState.WAITING_APPROVAL
            self._save_snapshot_if_configured()
            return ctx

    def approve_candidate(
        self,
        video_id: str,
        message_id: Optional[int] = None,
        source: Optional[str] = None,
        **kwargs: Any,
    ) -> Tuple[bool, str]:
        with self._lock:
            if video_id in self._approved_history:
                return False, "Candidate already approved"

            if not self._active_candidate:
                cand = self._waiting_candidates.get(video_id)
                if cand:
                    c_name = getattr(cand, "channel_name", "Creator")
                    title = getattr(cand, "title", "Video")
                    self._approved_history.add(video_id)
                    self._approved_count += 1
                    self.emit_approval_event("APPROVE", {"video_id": video_id, "channel_name": c_name, "title": title})
                    return True, "Candidate Approved"
                return False, "Stale callback for previous candidate"

            if self._active_candidate.video_id != video_id:
                return False, "Stale callback for previous candidate"

            if message_id is not None and self._active_candidate.approval_message_id is not None:
                if message_id != self._active_candidate.approval_message_id:
                    return False, "Stale message ID callback"

            if self._active_candidate.status == ApprovalStatus.APPROVED:
                return False, "Candidate already approved"

            self._active_candidate.status = ApprovalStatus.APPROVED
            self._approved_history.add(video_id)
            self._approved_count += 1
            cand = self._active_candidate.candidate
            c_name = getattr(cand, "channel_name", "Creator")
            title = getattr(cand, "title", "Video")
            self.emit_approval_event("APPROVE", {"video_id": video_id, "channel_name": c_name, "title": title})
            self._active_candidate = None
            self.state = PipelineLifecycleState.RUNNING
            self._save_snapshot_if_configured()
            return True, "Candidate Approved"

    def reject_candidate(
        self,
        video_id: str,
        message_id: Optional[int] = None,
        reason: str = "User Rejected",
        **kwargs: Any,
    ) -> Tuple[bool, str]:
        with self._lock:
            if not self._active_candidate or self._active_candidate.video_id != video_id:
                return False, "Stale callback for previous candidate"

            if message_id is not None and self._active_candidate.approval_message_id is not None:
                if message_id != self._active_candidate.approval_message_id:
                    return False, "Stale message ID callback"

            self._active_candidate.status = ApprovalStatus.REJECTED
            self._rejected_count += 1
            cand = self._active_candidate.candidate
            c_name = getattr(cand, "channel_name", "Creator")
            title = getattr(cand, "title", "Video")
            self.emit_approval_event("REJECT", {"video_id": video_id, "channel_name": c_name, "title": title, "reason": reason})
            self._active_candidate = None
            self.state = PipelineLifecycleState.RUNNING
            self._save_snapshot_if_configured()
            return True, f"Candidate Rejected: {reason}"

    def skip_candidate(self, video_id: str, **kwargs: Any) -> Tuple[bool, str]:
        return self.reject_candidate(video_id=video_id, reason="User Skipped", **kwargs)

    def get_approved_count(self) -> int:
        with self._lock:
            return self._approved_count

    def get_rejected_count(self) -> int:
        with self._lock:
            return self._rejected_count

    def set_auto_approve_burst(self, val: int) -> None:
        with self._lock:
            self._auto_approve_remaining = val
            self._save_snapshot_if_configured()

    def get_auto_approve_remaining(self) -> int:
        with self._lock:
            return self._auto_approve_remaining

    def consume_auto_approve(self) -> bool:
        with self._lock:
            if self._auto_approve_remaining > 0:
                self._auto_approve_remaining -= 1
                self._save_snapshot_if_configured()
                return True
            return False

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

    def start(self) -> bool:
        with self._lock:
            self._running = True
            self._paused = False
            self._stopped = False
            self._stop_requested = False
            self._pause_requested = False
            self.state = PipelineLifecycleState.RUNNING
            self.last_heartbeat_time = time.time()
            self._save_snapshot_if_configured()
            return True

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._stopped = True
            self._stop_requested = False
            self.state = PipelineLifecycleState.STOPPED
            self.pipeline_pid = None
            self._save_snapshot_if_configured()

    def complete(self) -> None:
        with self._lock:
            self._running = False
            self._stopped = False
            self._stop_requested = False
            self.state = PipelineLifecycleState.COMPLETED
            self.pipeline_pid = None
            self._save_snapshot_if_configured()

    def request_stop(self) -> bool:
        with self._lock:
            self._stop_requested = True
            self.state = PipelineLifecycleState.STOPPING
            self._save_snapshot_if_configured()
            return True

    def acknowledge_stopped(self) -> None:
        with self._lock:
            self._running = False
            self._stopped = True
            self._stop_requested = False
            self.state = PipelineLifecycleState.STOPPED
            self.pipeline_pid = None
            self._save_snapshot_if_configured()

    def reset(self) -> None:
        """Reset transient run-scoped control state for a clean session."""
        with self._lock:
            self._running = False
            self._paused = False
            self._stopped = False
            self._stop_requested = False
            self._pause_requested = False
            self.pipeline_pid = None
            self.state = PipelineLifecycleState.IDLE
            self._creators.clear()
            self._waiting_candidates.clear()
            self._active_candidate = None
            self.last_heartbeat_time = time.time()
            self._save_snapshot_if_configured()

    def request_pause(self) -> bool:
        with self._lock:
            self._pause_requested = True
            self._save_snapshot_if_configured()
            return True

    def acknowledge_paused(self) -> None:
        with self._lock:
            self._paused = True
            self.state = PipelineLifecycleState.PAUSED
            self._save_snapshot_if_configured()

    def request_resume(self) -> bool:
        with self._lock:
            self._paused = False
            self._pause_requested = False
            self.state = PipelineLifecycleState.RUNNING
            self.last_heartbeat_time = time.time()
            self._save_snapshot_if_configured()
            return True

    def resume(self) -> None:
        self.request_resume()

    def get_current_drafts(self) -> int:
        return self._current_drafts

    def get_completed_drafts(self) -> int:
        return self._current_drafts

    def get_target_drafts(self) -> int:
        return self._target_drafts

    def set_target_drafts(self, val: int) -> None:
        self._target_drafts = val

    def record_draft_created(self, *args: Any, **kwargs: Any) -> bool:
        with self._lock:
            self._current_drafts += 1
            return True

    def _derive_status_from_stage(self, stage_name: str) -> str:
        s = (stage_name or "").upper()
        if any(term in s for term in ("COMPLETED", "FINISHED", "SUCCESS")):
            return "COMPLETED"
        elif any(term in s for term in ("FAILED", "FATAL_ERROR", "ERROR")):
            return "FAILED"
        elif any(term in s for term in ("REVIEW_REQUIRED", "NEEDS_REVIEW")):
            return "REVIEW_REQUIRED"
        elif any(term in s for term in ("RECOVERABLE_AUTH", "RECOVERABLE_ERROR")):
            return "RECOVERABLE_AUTH"
        elif any(term in s for term in ("QUEUED", "PENDING")):
            return "QUEUED"
        return "RUNNING"

    def update_stage(self, stage_name: str, creator_name: str = "", video_title: str = "", **kwargs: Any) -> None:
        with self._lock:
            c_id = kwargs.get("creator_id") or creator_name or "default_creator"
            derived_status = self._derive_status_from_stage(stage_name)
            if c_id not in self._creators:
                self._creators[c_id] = ConcurrentCreatorState(
                    creator_id=c_id,
                    channel_name=creator_name or "Creator",
                    video_id=kwargs.get("video_id", c_id),
                    video_title=video_title or "Video",
                    stage=stage_name,
                    status=derived_status,
                )
            else:
                self._creators[c_id].stage = stage_name
                self._creators[c_id].status = derived_status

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
        failure_reason: Optional[str] = None,
        status: Optional[str] = None,
    ) -> None:
        with self._lock:
            eff_status = status or self._derive_status_from_stage(stage)
            self._creators[creator_id] = ConcurrentCreatorState(
                creator_id=creator_id,
                channel_name=channel_name,
                video_id=video_id,
                video_title=video_title,
                stage=stage,
                email=email,
                stage_flags=stage_flags or {},
                attempts=attempts,
                failure_reason=failure_reason,
                status=eff_status,
            )

    def get_creator_pipeline_state(self, creator_id: str) -> Optional[ConcurrentCreatorState]:
        with self._lock:
            return self._creators.get(creator_id)

    def record_attention_event(
        self,
        event_type: str,
        creator_name: str = "",
        video_id: str = "",
        title: str = "",
        reason: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> AttentionEvent:
        with self._lock:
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
        with self._lock:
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

    def _save_snapshot_if_configured(self) -> None:
        if not self.snapshot_path:
            return
        try:
            self.snapshot_path.parent.mkdir(parents=True, exist_ok=True)
            cand_dict = None
            if self._active_candidate and hasattr(self._active_candidate.candidate, "model_dump"):
                st_val = self._active_candidate.status.value if hasattr(self._active_candidate.status, "value") else str(self._active_candidate.status)
                cand_dict = {
                    "video_id": self._active_candidate.video_id,
                    "status": st_val,
                    "candidate": self._active_candidate.candidate.model_dump(),
                }
            is_paused_val = self.is_paused() or self.is_pause_requested() or (self.state == PipelineLifecycleState.PAUSED)
            is_test_mode = bool(
                os.environ.get("TAI_TEST_MODE") != "0"
                and (
                    "pytest" in sys.modules
                    or "PYTEST_CURRENT_TEST" in os.environ
                    or os.environ.get("TAI_TEST_MODE") == "1"
                )
            )
            payload = {
                "state": str(self.state.value if hasattr(self.state, "value") else self.state),
                "paused": is_paused_val,
                "auto_approve_remaining": self._auto_approve_remaining,
                "active_candidate": cand_dict,
                "pid": os.getpid(),
                "test_mode": is_test_mode,
                "updated_at": time.time(),
            }
            self.snapshot_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.debug(f"[CONTROL] Error saving snapshot: {exc}")

    def restore_from_snapshot(self, snap_path: Union[str, Path]) -> bool:
        """Restore control state from a saved snapshot file."""
        with self._lock:
            p = Path(snap_path)
            if not p.exists():
                return False
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                self.state = PipelineLifecycleState(data.get("state", "IDLE"))
                self._paused = data.get("paused", False) or (self.state == PipelineLifecycleState.PAUSED)
                if self._paused:
                    self._pause_requested = True
                self._auto_approve_remaining = data.get("auto_approve_remaining", 0)
                cand_data = data.get("active_candidate")
                if cand_data:
                    from modules.models import CandidateVideo
                    cand_obj = CandidateVideo(**cand_data["candidate"])
                    st_str = cand_data.get("status", "PENDING")
                    if "." in st_str:
                        st_str = st_str.split(".")[-1]
                    self._active_candidate = ActiveCandidateContext(
                        video_id=cand_data.get("video_id", cand_obj.video_id),
                        candidate=cand_obj,
                        status=ApprovalStatus(st_str),
                    )
                return True
            except Exception as exc:
                logger.debug(f"[CONTROL] Restore snapshot error: {exc}")
                return False
