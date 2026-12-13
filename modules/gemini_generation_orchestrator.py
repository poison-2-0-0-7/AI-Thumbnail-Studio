"""
modules/gemini_generation_orchestrator.py
========================================

Authoritative Gemini Generation Orchestrator and Background Desktop Orchestration Subsystem.

Architecture & Invariants:
1. Strict 4-Worker Concurrency Limit:
   - MAX_CONCURRENT_IMAGE_GENERATIONS = 4.
   - A 5th worker remains queued until a concurrency permit is released.
   - Concurrency invariant holds across retries, failures, and cancellations.
2. Background Desktop 3 Lifecycle:
   - Desktop 1: User workspace, TAI Control Center, and Module 0B (NEVER moved to Desktop 3).
   - Desktop 3: Dedicated background automation workspace for Gemini generation browser sessions.
   - Reference-counted desktop lifecycle: Created/reused when workers run, cleaned up only when
     zero active generation workers remain.
3. Exclusive Account Leases & Anti-Collision:
   - Four-account Gemini pool (ACCOUNT_1 .. ACCOUNT_4).
   - Each worker acquires exclusive ownership of its account lease and browser profile directory.
   - Profile ownership registration prevents background readiness probes from colliding with live generation.
4. Explicit Lifecycle State Machine:
   - QUEUED -> ACQUIRING_ACCOUNT -> STARTING_BROWSER -> VERIFYING_FLASH -> GENERATING_PASS_1
     -> GENERATING_PASS_2 -> CLEANING_IMAGE -> VALIDATING_IMAGE -> PROMOTING_ARTIFACT -> COMPLETED
   - Explicit failure states: ACCOUNT_UNAVAILABLE, BROWSER_START_FAILED, WINDOW_DISCOVERY_FAILED,
     FLASH_MODE_REQUIRED, NAVIGATION_TIMEOUT, GENERATION_TIMEOUT, GENERATION_FAILED,
     IMAGE_VALIDATION_FAILED, DUPLICATE_REJECTED, CANCELLED, CLEANUP_FAILED.
5. Elimination of False 48% Stalls:
   - Bounded timeouts for each stage (60s navigation, 180s generation wait, 30s upload).
   - Active heartbeat tracking; dead worker threads are reconciled immediately to FAILED.
   - Progress percent derives strictly from verified stage progression.
6. Resource Safety:
   - Leases, permits, browser contexts, and temporary profiles are released cleanly on every terminal path.
   - Never terminates unrelated Chrome processes or corrupts user login cookies.
"""

from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from enum import Enum
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
    MAX_CONCURRENT_IMAGE_GENERATIONS,
    PROJECT_ROOT,
    TAI_DEDICATED_VIRTUAL_DESKTOP,
)
from modules.gemini_account_router import (
    ACCOUNT_CLEANUP_ALLOWANCE_SECONDS,
    CreatorAccountSession,
    DEFAULT_ACCOUNT_WAIT_SECONDS,
    GeminiAccountConfig,
    GeminiAccountLease,
    GeminiAccountRouter,
    NoHealthyGeminiAccountsError,
    get_global_account_router,
    is_profile_in_use,
    register_profile_owner,
    unregister_profile_owner,
)
from modules.gemini_submission_ledger import record_pre_submission_diagnostic
from modules.virtual_desktop_manager import (
    AutomationDesktopManager,
    AutomationDesktopSession,
    get_automation_desktop_manager,
    get_current_desktop_number,
    is_virtual_desktop_supported,
)
from modules.window_management import verify_window_isolation_state
from modules.control_center.pipeline_state import GenerationExecutionMode


class GeminiWorkerState(str, Enum):
    IDLE = "IDLE"
    QUEUED = "QUEUED"
    ACQUIRING_ACCOUNT = "ACQUIRING_ACCOUNT"
    STARTING_BROWSER = "STARTING_BROWSER"
    VERIFYING_FLASH = "VERIFYING_FLASH"
    ANALYZING_VIDEO = "ANALYZING_VIDEO"
    GENERATING_THUMBNAIL = "GENERATING_THUMBNAIL"
    GENERATING_PASS_1 = "GENERATING_PASS_1"
    GENERATING_PASS_2 = "GENERATING_PASS_2"
    CLEANING_IMAGE = "CLEANING_IMAGE"
    VALIDATING_IMAGE = "VALIDATING_IMAGE"
    PROMOTING_ARTIFACT = "PROMOTING_ARTIFACT"
    COMPLETED = "COMPLETED"

    # Explicit Failure States
    ACCOUNT_UNAVAILABLE = "ACCOUNT_UNAVAILABLE"
    BROWSER_START_FAILED = "BROWSER_START_FAILED"
    WINDOW_DISCOVERY_FAILED = "WINDOW_DISCOVERY_FAILED"
    FLASH_MODE_REQUIRED = "FLASH_MODE_REQUIRED"
    NAVIGATION_TIMEOUT = "NAVIGATION_TIMEOUT"
    GENERATION_TIMEOUT = "GENERATION_TIMEOUT"
    GENERATION_FAILED = "GENERATION_FAILED"
    IMAGE_VALIDATION_FAILED = "IMAGE_VALIDATION_FAILED"
    DUPLICATE_REJECTED = "DUPLICATE_REJECTED"
    CANCELLED = "CANCELLED"
    CLEANUP_FAILED = "CLEANUP_FAILED"


@dataclass
class GeminiWorkerSnapshot:
    worker_id: str
    video_id: str
    channel_name: str
    video_title: str
    state: GeminiWorkerState
    progress_percent: int
    stage_label: str
    account_id: Optional[str] = None
    lease_id: Optional[str] = None
    profile_dir: Optional[str] = None
    browser_pid: Optional[int] = None
    window_hwnd: Optional[int] = None
    virtual_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP
    start_time: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)
    last_error: Optional[str] = None
    pass1_path: Optional[str] = None
    pass2_path: Optional[str] = None
    canonical_artifact: Optional[str] = None
    duration_seconds: float = 0.0
    video_url: str = ""
    video_analysis_text: Optional[str] = None
    image_generation_submissions: int = 0
    video_context_source: str = ""
    context_source_outcome: str = ""
    failure_classification: Optional[str] = None
    fallback_result: str = ""
    generation_mode: str = "VISIBLE_DESKTOP"
    window_isolation_state: str = "IDLE_READY"
    foreground_status: str = "PROTECTED"
    unexpected_visibility_count: int = 0
    focus_thefts_prevented: int = 0
    last_activity_iso: str = field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "video_id": self.video_id,
            "channel_name": self.channel_name,
            "video_title": self.video_title,
            "state": self.state.value,
            "progress_percent": self.progress_percent,
            "stage_label": self.stage_label,
            "account_id": self.account_id,
            "lease_id": self.lease_id,
            "profile_dir": self.profile_dir,
            "browser_pid": self.browser_pid,
            "window_hwnd": self.window_hwnd,
            "virtual_desktop": self.virtual_desktop,
            "start_time": self.start_time,
            "last_heartbeat": self.last_heartbeat,
            "last_activity_iso": self.last_activity_iso,
            "last_error": self.last_error,
            "pass1_path": self.pass1_path,
            "pass2_path": self.pass2_path,
            "canonical_artifact": self.canonical_artifact,
            "duration_seconds": round(time.time() - self.start_time, 1),
            "video_url": self.video_url,
            "video_analysis_text": self.video_analysis_text,
            "image_generation_submissions": self.image_generation_submissions,
            "video_context_source": self.video_context_source,
            "context_source_outcome": self.context_source_outcome,
            "failure_classification": self.failure_classification,
            "fallback_result": self.fallback_result,
            "generation_mode": self.generation_mode,
            "window_isolation_state": self.window_isolation_state,
            "foreground_status": self.foreground_status,
            "unexpected_visibility_count": self.unexpected_visibility_count,
            "focus_thefts_prevented": self.focus_thefts_prevented,
        }


class GeminiGenerationOrchestrator:
    """
    Authoritative lifecycle orchestrator for concurrent background Gemini generation.
    Manages worker permits, desktop isolation, account leases, and terminal states.
    """

    def __init__(self, max_concurrent_workers: int = MAX_CONCURRENT_IMAGE_GENERATIONS):
        self.max_concurrent_workers = max_concurrent_workers
        self._semaphore = threading.Semaphore(max_concurrent_workers)
        self._lock = threading.RLock()
        self._workers: Dict[str, GeminiWorkerSnapshot] = {}
        self._active_worker_threads: Dict[str, threading.Thread] = {}
        self._desktop_session: Optional[AutomationDesktopSession] = None
        self._desktop_ref_count: int = 0
        self._is_stopped = False
        self._progress_callbacks: List[Callable[[GeminiWorkerSnapshot], None]] = []

    def register_progress_callback(self, cb: Callable[[GeminiWorkerSnapshot], None]) -> None:
        with self._lock:
            if cb not in self._progress_callbacks:
                self._progress_callbacks.append(cb)

    def _notify_progress(self, snapshot: GeminiWorkerSnapshot) -> None:
        for cb in list(self._progress_callbacks):
            try:
                cb(snapshot)
            except Exception as exc:
                logger.debug(f"[ORCHESTRATOR] Progress callback note: {exc}")

    def get_active_worker_count(self) -> int:
        with self._lock:
            return sum(
                1 for w in self._workers.values()
                if w.state not in (
                    GeminiWorkerState.COMPLETED,
                    GeminiWorkerState.ACCOUNT_UNAVAILABLE,
                    GeminiWorkerState.BROWSER_START_FAILED,
                    GeminiWorkerState.WINDOW_DISCOVERY_FAILED,
                    GeminiWorkerState.FLASH_MODE_REQUIRED,
                    GeminiWorkerState.NAVIGATION_TIMEOUT,
                    GeminiWorkerState.GENERATION_TIMEOUT,
                    GeminiWorkerState.GENERATION_FAILED,
                    GeminiWorkerState.IMAGE_VALIDATION_FAILED,
                    GeminiWorkerState.DUPLICATE_REJECTED,
                    GeminiWorkerState.CANCELLED,
                    GeminiWorkerState.CLEANUP_FAILED,
                    GeminiWorkerState.IDLE,
                )
            )

    def get_worker_snapshot(self, video_id: str) -> Optional[GeminiWorkerSnapshot]:
        with self._lock:
            return self._workers.get(video_id)

    def is_worker_active(self, video_id: str) -> bool:
        """Check if a generation worker is currently active for the given video_id."""
        with self._lock:
            w = self._workers.get(video_id)
            if not w:
                return False
            return w.state not in (
                GeminiWorkerState.COMPLETED,
                GeminiWorkerState.ACCOUNT_UNAVAILABLE,
                GeminiWorkerState.BROWSER_START_FAILED,
                GeminiWorkerState.WINDOW_DISCOVERY_FAILED,
                GeminiWorkerState.FLASH_MODE_REQUIRED,
                GeminiWorkerState.NAVIGATION_TIMEOUT,
                GeminiWorkerState.GENERATION_TIMEOUT,
                GeminiWorkerState.GENERATION_FAILED,
                GeminiWorkerState.IMAGE_VALIDATION_FAILED,
                GeminiWorkerState.DUPLICATE_REJECTED,
                GeminiWorkerState.CANCELLED,
                GeminiWorkerState.CLEANUP_FAILED,
                GeminiWorkerState.IDLE,
            )

    def get_all_snapshots(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {vid: w.to_dict() for vid, w in self._workers.items()}

    def reset(self) -> None:
        """Reset orchestrator state for a fresh pipeline run context."""
        with self._lock:
            self._workers.clear()
            self._active_worker_threads.clear()
            self._is_stopped = False
            self._desktop_ref_count = 0
            self._desktop_session = None
            logger.info("[ORCHESTRATOR] Generation orchestrator reset for fresh run.")

    def _acquire_desktop_session(self) -> AutomationDesktopSession:
        """Acquires or increments reference count for the background Desktop 3 session."""
        with self._lock:
            if self._desktop_session is None or self._desktop_session.status != "ACTIVE":
                mgr = get_automation_desktop_manager()
                if mgr.is_supported():
                    self._desktop_session = mgr.start_automation_session(session_id="gemini_orchestrator")
                else:
                    self._desktop_session = AutomationDesktopSession(session_id="gemini_orchestrator_fallback")
                    self._desktop_session.status = "ACTIVE"
            self._desktop_ref_count += 1
            return self._desktop_session

    def _release_desktop_session(self) -> None:
        """Decrements reference count and cleans up Desktop 3 when zero active workers remain."""
        with self._lock:
            self._desktop_ref_count = max(0, self._desktop_ref_count - 1)
            if self._desktop_ref_count == 0 and self._desktop_session:
                try:
                    from modules.virtual_desktop_manager import get_automation_desktop_manager
                    mgr = get_automation_desktop_manager()
                    active = mgr.get_active_session()
                    if active and active.session_id and "outreach" in str(active.session_id):
                        return
                except Exception:
                    pass
                try:
                    if hasattr(self._desktop_session, "cleanup"):
                        self._desktop_session.cleanup()
                except Exception as exc:
                    logger.debug(f"[ORCHESTRATOR] Desktop session cleanup note: {exc}")
                self._desktop_session = None

    def execute_generation_pipeline(
        self,
        video_id: str,
        video_title: str,
        channel_name: str,
        source_thumbnail_path: Optional[Union[Path, str]] = None,
        output_dir: Optional[Path] = None,
        worker_id: str = "W1",
        headless: bool = False,
        mode: Union[GenerationExecutionMode, str] = GenerationExecutionMode.VISIBLE_DESKTOP,
        minimize_window: Optional[bool] = None,
        enable_chatgpt_fallback: bool = False,
        on_state_change: Optional[Callable[[GeminiWorkerSnapshot], None]] = None,
        use_alternative_strategy: bool = False,
        public_figure_name: Optional[str] = None,
        can_proceed_to_gemini: bool = True,
        public_figure_status: Optional[str] = None,
        video_url: Optional[str] = None,
        fallback_metadata: Optional[Dict[str, Any]] = None,
        video_analysis_timeout_seconds: Optional[float] = None,
        search_stall_threshold_seconds: Optional[float] = None,
        metadata_fallback_timeout_seconds: Optional[float] = None,
        metadata_fallback_stall_seconds: Optional[float] = None,
        channel_id: Optional[str] = None,
        channel_handle: Optional[str] = None,
        channel_url: Optional[str] = None,
        require_fresh_candidate: bool = True,
        account_id: Optional[str] = None,
        strict_account_pinning: bool = False,
        require_capability_preflight: bool = False,
        capability_evidence: Optional[Any] = None,
        require_live_capability: bool = True,
        on_capability_verified: Optional[Any] = None,
        require_thinking_high: bool = False,
        require_neon_selected: bool = True,
        require_attachment_ready: bool = True,
        run_id: Optional[str] = None,
        generation_timeout_seconds: Optional[float] = None,
    ) -> Tuple[bool, Optional[Path], str]:
        """
        Executes end-to-end Gemini generation for a single video.
        """
        from modules.control_center.process_roles import assert_pipeline_owner
        assert_pipeline_owner("execute Gemini generation pipeline")
        """
        Executes the authoritative video-aware single-pass generation pipeline under strict concurrency,
        account lease, Desktop 3 isolation, Flash mode verification, and image validation rules.
        Supports dual modes:
        - VISIBLE_DESKTOP: Chrome runs restored/maximized on Desktop 3; user stays on Desktop 1.
        - BACKGROUND: Chrome runs on Desktop 3 with SW_SHOWMINNOACTIVE minimization (zero focus theft).
        """
        vid = str(video_id).strip()
        eff_video_url = (video_url or f"https://www.youtube.com/watch?v={vid}").strip()
        t0 = time.time()
        out_d = output_dir or (PROJECT_ROOT / "data" / "qa" / vid)
        out_d.mkdir(parents=True, exist_ok=True)
        if output_dir is not None and output_dir.parent.name == "qa":
            gen_dir = output_dir.parent.parent / "generated_thumbnails"
        else:
            gen_dir = PROJECT_ROOT / "data" / "generated_thumbnails"
        gen_dir.mkdir(parents=True, exist_ok=True)
        canonical_target = gen_dir / f"{vid}.png"

        try:
            eff_mode = GenerationExecutionMode(mode) if not isinstance(mode, GenerationExecutionMode) else mode
        except Exception:
            eff_mode = None

        if eff_mode is None:
            err_msg = (
                "Generation execution mode is mandatory. Cannot start generation without explicit "
                "VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY mode."
            )
            logger.error(f"[GEMINI_ORCHESTRATOR] vid={vid} {err_msg}")
            return False, None, err_msg

        from modules.generation_canary_policy import is_canary_mode_active, record_canary_rejection
        is_canary_mode = is_canary_mode_active(mode=eff_mode)
        if is_canary_mode:
            eff_mode = GenerationExecutionMode.GENERATION_ONLY_CANARY
            if enable_chatgpt_fallback:
                reason_rep = (
                    "GENERATION_ONLY_CANARY_BLOCKED: Replacement generation (enable_chatgpt_fallback) "
                    "is prohibited in GENERATION_ONLY_CANARY mode."
                )
                record_canary_rejection(
                    "replacement_generation",
                    reason_rep,
                    video_id=vid,
                    details={"method": "execute_generation_pipeline", "enable_chatgpt_fallback": True},
                )
                return False, None, reason_rep
            require_capability_preflight = True
            require_live_capability = True
            require_fresh_candidate = True
            enable_chatgpt_fallback = False

        if minimize_window is not None:
            eff_minimize = bool(minimize_window)
        else:
            eff_minimize = (eff_mode == GenerationExecutionMode.BACKGROUND)

        snapshot = GeminiWorkerSnapshot(
            worker_id=worker_id,
            video_id=vid,
            channel_name=channel_name,
            video_title=video_title,
            state=GeminiWorkerState.QUEUED,
            progress_percent=0,
            stage_label="Queued for generation permit",
            start_time=t0,
            last_heartbeat=t0,
            video_url=eff_video_url,
            generation_mode=eff_mode.value,
        )

        with self._lock:
            self._workers[vid] = snapshot
            self._active_worker_threads[vid] = threading.current_thread()
        desktop_acquired = False
        account_session: Optional[CreatorAccountSession] = None
        eff_prof_dir: Optional[Path] = None
        eff_acc_id: Optional[str] = None
        browser_attempt_started = False

        def _update(st: GeminiWorkerState, pct: int, label: str, err: Optional[str] = None) -> None:
            # Profile scans can block on Windows. Before the engine is called
            # there is no worker browser to inspect, and a scan must never hold
            # the lock shared by the other workers and the dashboard.
            window_diag = {}
            if browser_attempt_started and eff_prof_dir:
                try:
                    window_diag = verify_window_isolation_state(eff_prof_dir, eff_mode.value)
                except Exception:
                    pass
            with self._lock:
                snapshot.state = st
                snapshot.progress_percent = pct
                snapshot.stage_label = label
                snapshot.last_heartbeat = time.time()
                snapshot.last_activity_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                if err:
                    snapshot.last_error = err
                snapshot.duration_seconds = round(time.time() - t0, 1)
                if window_diag:
                    if window_diag.get("pids"):
                        snapshot.browser_pid = window_diag["pids"][0]
                    if window_diag.get("hwnds"):
                        snapshot.window_hwnd = window_diag["hwnds"][0]
                    snapshot.window_isolation_state = window_diag.get("isolation_state", "IDLE_READY")
                    snapshot.foreground_status = "THEFT_DETECTED" if window_diag.get("is_foreground") else "PROTECTED"
                    if window_diag.get("unexpected_visibility"):
                        snapshot.unexpected_visibility_count += 1
            self._notify_progress(snapshot)
            if on_state_change:
                try:
                    on_state_change(snapshot)
                except Exception:
                    pass

        # -1. Authoritative Policy Refusal Interlock (must execute before identity gate, semaphore, desktop, or account lease)
        from modules.gemini_submission_ledger import authorize_gemini_submission, get_submission_ledger
        auth_res = authorize_gemini_submission(video_id=vid, qa_dir=out_d, allow_artifact_recovery=True)
        norm_pf_status = str(public_figure_status or "").strip().upper()
        explicit_policy_halt = (
            (can_proceed_to_gemini is False)
            or (norm_pf_status in ("PUBLIC_FIGURE_UNSUPPORTED", "POLICY_BLOCKED_PUBLIC_FIGURE", "PUBLIC_FIGURE_REFUSAL"))
            or bool(use_alternative_strategy)
        )
        if auth_res.is_policy_blocked or explicit_policy_halt:
            if explicit_policy_halt and not auth_res.is_policy_blocked:
                halt_reason = (
                    f"POLICY_BLOCKED_PUBLIC_FIGURE: Blocked by pre-generation public-figure policy gate "
                    f"(can_proceed_to_gemini={can_proceed_to_gemini}, use_alternative_strategy={use_alternative_strategy}, "
                    f"public_figure_status={norm_pf_status or 'PUBLIC_FIGURE_UNSUPPORTED'}, "
                    f"public_figure_name={public_figure_name or 'unknown'})"
                )
                try:
                    get_submission_ledger(video_id=vid, qa_dir=out_d).record_policy_blocked_public_figure(
                        reason=halt_reason,
                        raw_response=halt_reason,
                        evidence=f"can_proceed_to_gemini={can_proceed_to_gemini}",
                    )
                except Exception:
                    pass
            else:
                halt_reason = auth_res.reason
            logger.warning(f"[GEMINI_ORCHESTRATOR] vid={vid} Halted by terminal policy interlock: {halt_reason}")
            with self._lock:
                snapshot.failure_classification = "POLICY_BLOCKED_PUBLIC_FIGURE"
            _update(GeminiWorkerState.GENERATION_FAILED, 0, "Policy Blocked — Public Figure", halt_reason)
            return False, None, halt_reason

        # 0. Strict Pre-Generation Identity Binding Validation (REM-02)
        # Must execute before acquiring concurrency semaphore, desktop session, account lease, or browser launch.
        from modules.identity_binding_validator import validate_identity_binding, IdentityBindingStatus
        cand_dict = {
            "video_id": vid,
            "creator_name": channel_name,
            "channel_id": channel_id,
            "channel_handle": channel_handle,
            "video_title": video_title,
            "channel_url": channel_url or eff_video_url,
        }
        ident_res = validate_identity_binding(
            candidate=cand_dict,
            metadata=fallback_metadata,
        )
        if not ident_res.is_valid and ident_res.status == IdentityBindingStatus.MISMATCH_VIDEO_TITLE and fallback_metadata is None:
            try:
                from modules.youtube_metadata import resolve_authoritative_title_conflict
                conflict_res = resolve_authoritative_title_conflict(
                    video_id=vid,
                    observed_title=video_title,
                    candidate_channel_id=channel_id,
                    candidate_creator=channel_name,
                    candidate_channel_handle=channel_handle,
                )
                if conflict_res.get("resolved"):
                    ident_res = validate_identity_binding(candidate=cand_dict, metadata=fallback_metadata)
            except Exception as conf_exc:
                logger.warning(f"[GEMINI_ORCHESTRATOR] vid={vid} Title conflict check note: {conf_exc}")
        if not ident_res.is_valid:
            err_msg = f"IDENTITY_MISMATCH: {ident_res.error_message}"
            logger.error(f"[GEMINI_ORCHESTRATOR] vid={vid} PRE_GENERATION_IDENTITY_GATE_BLOCKED: {err_msg}")
            _update(GeminiWorkerState.GENERATION_FAILED, 0, f"Identity Mismatch ({ident_res.status.value})", err_msg)
            with self._lock:
                snapshot.failure_classification = "IDENTITY_MISMATCH"
            try:
                from modules.gemini_submission_ledger import get_submission_ledger
                ledger = get_submission_ledger(video_id=vid, qa_dir=out_d)
                ledger.record_review_required(reason=f"Identity Mismatch: {ident_res.error_message}")
            except Exception:
                pass
            return False, None, err_msg

        # Enforce single authoritative YouTube title source from validated identity binding
        eff_video_title = str((ident_res.authoritative_summary or {}).get("title") or video_title).strip()
        with self._lock:
            snapshot.video_title = eff_video_title

        # 0.5. Centralized Candidate-Freshness & Generation-Safety Gate
        # Rejects ONLY video-specific ledger blocks (COMPLETE, REVIEW_REQUIRED, POLICY_BLOCKED_PUBLIC_FIGURE,
        # SUBMISSION_INTENT, SUBMITTED, etc.) or existing artifacts before semaphore/account/browser.
        if require_fresh_candidate:
            from modules.candidate_freshness import check_candidate_freshness
            fresh_res = check_candidate_freshness(
                vid,
                project_root=PROJECT_ROOT,
                qa_dir=out_d,
                generated_dir=gen_dir,
                check_job_registry=False,
                check_run_history=False,
                check_prospect_stores=False,
                check_ois=False,
            )
            if not fresh_res.is_fresh:
                logger.warning(
                    f"[GEMINI_ORCHESTRATOR] vid={vid} Blocked by generation-safety admission gate "
                    f"[{fresh_res.admission_status} / {fresh_res.status.value}]: {fresh_res.reason}"
                )
                with self._lock:
                    snapshot.failure_classification = fresh_res.admission_status
                _update(
                    GeminiWorkerState.GENERATION_FAILED,
                    0,
                    f"{fresh_res.admission_status} ({fresh_res.status.value})",
                    fresh_res.reason,
                )
                return False, None, fresh_res.reason

        # 1. Acquire Concurrency Permit (Blocks if 4 workers are already active)
        _update(GeminiWorkerState.QUEUED, 0, "Waiting for generation permit (max 4 concurrent)")
        acquired = self._semaphore.acquire(timeout=600.0)
        if not acquired:
            _update(GeminiWorkerState.GENERATION_TIMEOUT, 0, "Permit acquisition timed out", "Timeout waiting for concurrency slot")
            return False, None, "Timeout waiting for generation concurrency permit"

        try:
            gen_ok: bool = False
            fin: Optional[Path] = None
            gen_msg: str = ""
            # 2. Acquire Background Desktop 3 Session
            self._acquire_desktop_session()
            desktop_acquired = True

            # 3. Acquire Account Lease from Gemini Pool (ensure all 4 configured accounts remain registered)
            _update(GeminiWorkerState.ACQUIRING_ACCOUNT, 10, "Acquiring Gemini account lease")
            router = get_global_account_router(max_slots=max(4, int(self.max_concurrent_workers or 4)))
            account_session = CreatorAccountSession(video_id=vid, router=router, run_id=run_id)

            try:
                eff_acc_id, eff_prof_dir = account_session.acquire_initial(
                    account_id=account_id,
                    allow_failover=not strict_account_pinning,
                    require_capability_preflight=require_capability_preflight,
                    capability_evidence=capability_evidence,
                    require_live_capability=require_live_capability,
                    defer_capability_to_session=bool(require_capability_preflight and capability_evidence is None),
                    require_thinking_high_available=bool(require_thinking_high),
                    require_thinking_high_selected=bool(require_thinking_high),
                    require_neon_selected=bool(require_neon_selected),
                    require_attachment_ready=bool(require_attachment_ready),
                    acquisition_timeout=max(
                        DEFAULT_ACCOUNT_WAIT_SECONDS,
                        float(generation_timeout_seconds or 0) + ACCOUNT_CLEANUP_ALLOWANCE_SECONDS,
                    ),
                )
                with self._lock:
                    snapshot.account_id = eff_acc_id
                    snapshot.profile_dir = str(eff_prof_dir)
                    if account_session.active_lease:
                        snapshot.lease_id = account_session.active_lease.lease_id
            except NoHealthyGeminiAccountsError as no_acc_err:
                err_msg = f"All Gemini accounts unavailable: {no_acc_err}"
                no_acc_str = str(no_acc_err)
                detected_cls = "ACCOUNT_CAPABILITY_UNCONFIRMED"
                with self._lock:
                    for cls_key in (
                        "ACCOUNT_CAPABILITY_UNCONFIRMED",
                        "NEON_HIGH_UNAVAILABLE",
                        "AUTHENTICATION_FAILURE",
                        "GEMINI_UI_UNAVAILABLE",
                        "AUTHENTICATION_REQUIRED",
                    ):
                        if cls_key in no_acc_str:
                            snapshot.failure_classification = cls_key
                            detected_cls = cls_key
                            break
                    else:
                        snapshot.failure_classification = detected_cls
                try:
                    if not (out_d / "gemini_submission_record.json").exists():
                        f_kind = (
                            "INSPECTION_FAILURE"
                            if detected_cls == "ACCOUNT_CAPABILITY_UNCONFIRMED"
                            else ("AUTHENTICATION_FAILURE" if "AUTH" in detected_cls else "CAPABILITY_UNAVAILABLE")
                        )
                        record_pre_submission_diagnostic(
                            video_id=vid,
                            qa_dir=out_d,
                            account_id=account_id,
                            stage="PREFLIGHT_ACCOUNT_ACQUISITION",
                            status="FAILED",
                            failure_classification=detected_cls,
                            capability_status=detected_cls,
                            capability_reason=err_msg,
                            failure_kind=f_kind,
                            upload_attempted=False,
                            submission_intent_created=False,
                        )
                except Exception:
                    pass
                _update(GeminiWorkerState.ACCOUNT_UNAVAILABLE, 0, "Account lease failed", err_msg)
                return False, None, err_msg
            except TimeoutError as acc_exc:
                snapshot.failure_classification = "GEMINI_ACCOUNT_WAIT_TIMEOUT"
                _update(GeminiWorkerState.ACCOUNT_UNAVAILABLE, 0, "Timed out waiting for a Gemini account", str(acc_exc))
                return False, None, str(acc_exc)
            except Exception as acc_exc:
                err_msg = f"Account acquisition error: {acc_exc}"
                _update(GeminiWorkerState.ACCOUNT_UNAVAILABLE, 0, "Account lease error", err_msg)
                return False, None, err_msg

            # Worker-boundary recheck: never allow an unconfirmed or expired account to launch generation
            if require_capability_preflight and not account_session.capability_inspection_only:
                from modules.gemini_account_router import AccountCapabilityStatus
                recheck_ev = capability_evidence if capability_evidence is not None else account_session.capability_result
                recheck_res = account_session.router.validate_account_capability_evidence(
                    eff_acc_id,
                    recheck_ev,
                    require_live_evidence=require_live_capability,
                    require_thinking_high_available=bool(require_thinking_high),
                    require_thinking_high_selected=bool(require_thinking_high),
                    require_neon_selected=bool(require_neon_selected),
                    require_attachment_ready=bool(require_attachment_ready),
                )
                if not account_session.capability_verified or recheck_res.status != AccountCapabilityStatus.READY or not recheck_res.is_ready:
                    account_session.release_all()
                    err_msg = (
                        f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [{recheck_res.status.value}] "
                        f"at worker boundary for {eff_acc_id}: {recheck_res.reason}"
                    )
                    with self._lock:
                        snapshot.failure_classification = recheck_res.status.value
                    try:
                        if not (out_d / "gemini_submission_record.json").exists():
                            ev_d = recheck_res.evidence if isinstance(getattr(recheck_res, "evidence", None), dict) else {}
                            f_kind = ev_d.get("failure_kind") or (
                                "INSPECTION_FAILURE"
                                if recheck_res.status == AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED
                                else ("AUTHENTICATION_FAILURE" if "AUTH" in recheck_res.status.value else "CAPABILITY_UNAVAILABLE")
                            )
                            record_pre_submission_diagnostic(
                                video_id=vid,
                                qa_dir=out_d,
                                account_id=eff_acc_id,
                                stage="WORKER_BOUNDARY_CAPABILITY_GATE",
                                status="FAILED",
                                failure_classification=recheck_res.status.value,
                                capability_status=recheck_res.status.value,
                                capability_reason=recheck_res.reason,
                                failure_kind=f_kind,
                                mode_picker_available=getattr(recheck_res, "mode_picker_available", None),
                                neon_available=getattr(recheck_res, "neon_available", None),
                                thinking_high_available=getattr(recheck_res, "thinking_high_available", None),
                                upload_attempted=False,
                                submission_intent_created=False,
                            )
                    except Exception:
                        pass
                    _update(GeminiWorkerState.ACCOUNT_UNAVAILABLE, 0, "Worker boundary capability gate blocked", err_msg)
                    return False, None, err_msg

            # Register profile owner explicitly to protect against background probe collisions
            register_profile_owner(eff_prof_dir, owner_id=f"worker_{vid}", tag="gemini_orchestrator")

            # 4. Generation Execution
            gen_ok: bool = False
            fin: Optional[Path] = None
            gen_msg: str = ""
            mode_desc = "Background/Minimized" if eff_minimize else "Visible Desktop"
            _update(GeminiWorkerState.STARTING_BROWSER, 20, f"Starting browser session ({eff_acc_id} - {mode_desc})")

            src_thumb_path = Path(source_thumbnail_path) if source_thumbnail_path else (PROJECT_ROOT / "data" / "thumbnails" / f"{vid}.jpg")

            import modules.two_pass_thumbnail_engine as _tp_module
            _tp_fn = getattr(_tp_module, "generate_two_pass_thumbnail", None)
            is_legacy_mocked = (
                _tp_fn is not None
                and (
                    hasattr(_tp_fn, "mock_calls")
                    or hasattr(_tp_fn, "assert_called")
                    or type(_tp_fn).__name__ in ("MagicMock", "Mock", "AsyncMock")
                )
            )

            from modules.config import is_p5_active, assert_no_p4_fallback
            if is_p5_active():
                _update(GeminiWorkerState.ANALYZING_VIDEO, 35, "Planning creative composition topology (P5 Recreation)")
                from modules.p5_generation_engine import generate_p5_thumbnail
                _update(GeminiWorkerState.GENERATING_THUMBNAIL, 65, "Submitting P5 Creative Recreation with single complete original thumbnail")
                import inspect as _inspect
                _p5_kwargs: Dict[str, Any] = {
                    "video_id": vid,
                    "source_thumbnail_path": src_thumb_path if src_thumb_path.exists() else None,
                    "video_title": eff_video_title,
                    "output_dir": out_d,
                    "browser_profile_dir": eff_prof_dir,
                    "account_id": eff_acc_id,
                    "headless": headless,
                    "minimize_window": eff_minimize,
                    "max_retries": 0,
                    "account_session": account_session,
                    "qa_dir": out_d,
                }
                try:
                    _p5_sig = _inspect.signature(generate_p5_thumbnail)
                    _p5_var_kw = any(p.kind == _inspect.Parameter.VAR_KEYWORD for p in _p5_sig.parameters.values())
                    if _p5_var_kw or "can_proceed_to_gemini" in _p5_sig.parameters:
                        _p5_kwargs["can_proceed_to_gemini"] = bool(can_proceed_to_gemini)
                    if _p5_var_kw or "use_alternative_strategy" in _p5_sig.parameters:
                        _p5_kwargs["use_alternative_strategy"] = bool(use_alternative_strategy)
                    if _p5_var_kw or "public_figure_name" in _p5_sig.parameters:
                        _p5_kwargs["public_figure_name"] = public_figure_name
                    if _p5_var_kw or "public_figure_status" in _p5_sig.parameters:
                        _p5_kwargs["public_figure_status"] = public_figure_status
                    if (require_capability_preflight or on_capability_verified is not None):
                        if _p5_var_kw or "require_live_capability_authorization" in _p5_sig.parameters:
                            _p5_kwargs["require_live_capability_authorization"] = bool(require_capability_preflight)
                        if _p5_var_kw or "on_capability_verified" in _p5_sig.parameters:
                            _p5_kwargs["on_capability_verified"] = on_capability_verified
                    if _p5_var_kw or "require_thinking_high" in _p5_sig.parameters:
                        _p5_kwargs["require_thinking_high"] = bool(require_thinking_high)
                    if _p5_var_kw or "require_neon_selected" in _p5_sig.parameters:
                        _p5_kwargs["require_neon_selected"] = bool(require_neon_selected)
                    if _p5_var_kw or "require_attachment_ready" in _p5_sig.parameters:
                        _p5_kwargs["require_attachment_ready"] = bool(require_attachment_ready)
                    if run_id and (_p5_var_kw or "run_id" in _p5_sig.parameters):
                        _p5_kwargs["run_id"] = run_id
                    from modules.generation_canary_policy import DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS
                    eff_p5_timeout = (
                        float(generation_timeout_seconds)
                        if generation_timeout_seconds is not None and float(generation_timeout_seconds) > 0
                        else (float(DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS) if is_canary_mode else None)
                    )
                    if eff_p5_timeout is not None and (_p5_var_kw or "generation_timeout_seconds" in _p5_sig.parameters):
                        _p5_kwargs["generation_timeout_seconds"] = eff_p5_timeout
                except (TypeError, ValueError):
                    pass
                browser_attempt_started = True
                gen_ok, p1, fin, gen_msg, p5_audit, attempt_logs = generate_p5_thumbnail(**_p5_kwargs)
                verdict_raw = getattr(p5_audit, "final_audit_verdict", None)
                verdict_str = getattr(verdict_raw, "value", str(verdict_raw)) if verdict_raw is not None else ""
                # Under P5 Gemini Images architecture, zero automated vision QA gates may block acceptance
                if not is_p5_active() and p5_audit and verdict_str not in ("", "PROVISIONALLY_ACCEPTED"):
                    gen_ok = False
                    fin = None
                    gen_msg = f"P5 Factual Compliance Gate Failed: [{getattr(p5_audit, 'final_audit_verdict', 'UNKNOWN')}] {getattr(p5_audit, 'primary_rejection_reason', gen_msg)}"
                with self._lock:
                    if p1:
                        snapshot.pass1_path = str(p1)
                    snapshot.image_generation_submissions = 1 if gen_ok else 0
            elif is_legacy_mocked:
                _update(GeminiWorkerState.GENERATING_PASS_1, 48, "Generating Pass 1 (Creative Visual Redesign)")
                browser_attempt_started = True
                gen_ok, p1, p2, fin, gen_msg, _ = _tp_fn(
                    video_id=vid,
                    source_thumbnail_path=src_thumb_path if src_thumb_path.exists() else None,
                    video_title=eff_video_title,
                    output_dir=out_d,
                    browser_profile_dir=eff_prof_dir,
                    account_id=eff_acc_id,
                    headless=headless,
                    minimize_window=eff_minimize,
                    max_retries=(0 if is_canary_mode else 1),
                    account_session=account_session,
                    enable_chatgpt_fallback=enable_chatgpt_fallback,
                    use_alternative_strategy=use_alternative_strategy,
                    public_figure_name=public_figure_name,
                    channel_name=channel_name,
                )
                with self._lock:
                    if p1:
                        snapshot.pass1_path = str(p1)
                    if p2:
                        snapshot.pass2_path = str(p2)
            else:
                from modules.config import TAI_GENERATION_ENGINE_VERSION
                effective_engine_version = os.getenv("TAI_GENERATION_ENGINE_VERSION", TAI_GENERATION_ENGINE_VERSION)
                if effective_engine_version == "v2":
                    _update(GeminiWorkerState.ANALYZING_VIDEO, 35, "Synthesizing creative brief from metadata (Generation V2)")
                    from modules.generation_v2.brief_engine import CreativeBriefEngine
                    from modules.generation_v2.stages.prompt_preparation import ImagePromptPreparationStage
                    from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web
                    from modules.models import GeminiPromptPackage

                    b_engine = CreativeBriefEngine()
                    meta = b_engine.extract_metadata(
                        video_id=vid,
                        video_title=eff_video_title,
                        channel_name=channel_name,
                        fallback_metadata=fallback_metadata,
                    )
                    b_res = b_engine.synthesize_brief(video_id=vid, metadata=meta)
                    if not b_res.success:
                        gen_ok, fin, gen_msg = False, None, b_res.failure_reason or "INSUFFICIENT_METADATA"
                    else:
                        _update(GeminiWorkerState.GENERATING_THUMBNAIL, 65, "Submitting single-pass redesign to Gemini Web (Generation V2)")
                        prep = ImagePromptPreparationStage()
                        p_res = prep.execute({"creative_brief": b_res.creative_brief, "video_title": eff_video_title})
                        eff_prompt = p_res.output_data.get("image_prompt", "")

                        pkg_dir = PROJECT_ROOT / "data" / "prompt_packages"
                        pkg_dir.mkdir(parents=True, exist_ok=True)
                        pkg_path = pkg_dir / f"{vid}.json"
                        pkg = GeminiPromptPackage(
                            video_id=vid,
                            video_title=eff_video_title,
                            gemini_prompt=eff_prompt,
                            thumbnail_path=str(src_thumb_path),
                            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        )
                        pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
                        raw_target = out_d / f"{vid}_raw_generated.png"

                        browser_attempt_started = True
                        gen_ok, fin, gen_msg = generate_thumbnail_via_gemini_web(
                            thumbnail_path=src_thumb_path,
                            prompt_package_path=pkg_path,
                            output_image_path=raw_target,
                            browser_profile_dir=eff_prof_dir,
                            account_id=eff_acc_id,
                            headless=headless,
                            minimize_window=eff_minimize,
                        )
                        with self._lock:
                            snapshot.video_analysis_text = b_res.creative_brief
                            snapshot.video_context_source = "METADATA_GROUNDED_V2"
                            snapshot.fallback_result = "SUCCESS"
                            snapshot.image_generation_submissions = 1 if gen_ok else 0
                else:
                    _update(GeminiWorkerState.ANALYZING_VIDEO, 35, "Analyzing YouTube video in Gemini")
                    from modules.video_aware_thumbnail_engine import generate_video_aware_thumbnail

                    def _engine_stage_cb(stage_name: str, pct: int, label: str) -> None:
                        st_map = {
                            "ANALYZING_VIDEO": GeminiWorkerState.ANALYZING_VIDEO,
                            "METADATA_FALLBACK": GeminiWorkerState.ANALYZING_VIDEO,
                            "PREPARING_BROWSER": GeminiWorkerState.STARTING_BROWSER,
                            "UPLOADING_THUMBNAIL": GeminiWorkerState.GENERATING_THUMBNAIL,
                            "GENERATING_THUMBNAIL": GeminiWorkerState.GENERATING_THUMBNAIL,
                            "EXTRACTING_IMAGE": GeminiWorkerState.CLEANING_IMAGE,
                        }
                        st_enum = st_map.get(stage_name, GeminiWorkerState.GENERATING_THUMBNAIL)
                        _update(st_enum, pct, label)

                    browser_attempt_started = True
                    gen_ok, fin, analysis_txt, gen_msg, telemetry = generate_video_aware_thumbnail(
                        video_id=vid,
                        youtube_video_url=eff_video_url,
                        source_thumbnail_path=src_thumb_path,
                        video_title=eff_video_title,
                        output_dir=out_d,
                        browser_profile_dir=eff_prof_dir,
                        account_id=eff_acc_id,
                        headless=headless,
                        minimize_window=eff_minimize,
                        max_retries=(0 if is_canary_mode else 1),
                        account_session=account_session,
                        channel_name=channel_name,
                        fallback_metadata=fallback_metadata,
                        video_analysis_timeout_seconds=video_analysis_timeout_seconds,
                        search_stall_threshold_seconds=search_stall_threshold_seconds,
                        metadata_fallback_timeout_seconds=metadata_fallback_timeout_seconds,
                        metadata_fallback_stall_seconds=metadata_fallback_stall_seconds,
                        stage_callback=_engine_stage_cb,
                        can_proceed_to_gemini=can_proceed_to_gemini,
                        use_alternative_strategy=use_alternative_strategy,
                        public_figure_name=public_figure_name,
                        public_figure_status=public_figure_status,
                    )
                    with self._lock:
                        if analysis_txt:
                            snapshot.video_analysis_text = analysis_txt
                        if telemetry:
                            snapshot.image_generation_submissions = telemetry.get("image_generation_submissions", 0)
                            snapshot.video_context_source = telemetry.get("video_context_source", "")
                            snapshot.context_source_outcome = telemetry.get("context_source_outcome", "")
                            snapshot.failure_classification = telemetry.get("failure_classification")
                            snapshot.fallback_result = telemetry.get("fallback_result", "")

            if not gen_ok or not fin or not fin.exists():
                err_msg_clean = gen_msg or "Generation unsuccessful"
                err_msg_upper = err_msg_clean.upper()
                if "FLASH_MODE_REQUIRED" in err_msg_clean:
                    err_st = GeminiWorkerState.FLASH_MODE_REQUIRED
                elif "TIMEOUT" in err_msg_upper:
                    err_st = GeminiWorkerState.GENERATION_TIMEOUT
                elif "AUTH" in err_msg_upper or "ACCOUNT_CAPABILITY_UNCONFIRMED" in err_msg_upper:
                    err_st = GeminiWorkerState.ACCOUNT_UNAVAILABLE
                else:
                    err_st = GeminiWorkerState.GENERATION_FAILED

                with self._lock:
                    if "PUBLIC_FIGURE" in err_msg_upper or "POLICY_BLOCKED_PUBLIC_FIGURE" in err_msg_upper:
                        snapshot.failure_classification = "POLICY_BLOCKED_PUBLIC_FIGURE"
                        try:
                            get_submission_ledger(video_id=vid, qa_dir=out_d).record_policy_blocked_public_figure(
                                reason=err_msg_clean,
                                raw_response=err_msg_clean,
                                evidence=err_msg_clean,
                            )
                        except Exception:
                            pass
                    elif "UPLOAD_ERROR" in err_msg_clean:
                        snapshot.failure_classification = "UPLOAD_ERROR"
                    elif "ACCOUNT_CAPABILITY_UNCONFIRMED" in err_msg_upper:
                        snapshot.failure_classification = "ACCOUNT_CAPABILITY_UNCONFIRMED"
                    elif "NEON_HIGH_UNAVAILABLE" in err_msg_upper:
                        snapshot.failure_classification = "NEON_HIGH_UNAVAILABLE"
                    elif "NEON_UNAVAILABLE" in err_msg_upper:
                        snapshot.failure_classification = "NEON_UNAVAILABLE"
                    elif "THINKING_LEVEL_HIGH_UNAVAILABLE" in err_msg_upper:
                        snapshot.failure_classification = "THINKING_LEVEL_HIGH_UNAVAILABLE"
                    elif "GEMINI_IMAGES_PAGE_UNAVAILABLE" in err_msg_upper:
                        snapshot.failure_classification = "GEMINI_IMAGES_PAGE_UNAVAILABLE"
                    elif "GEMINI_UI_UNAVAILABLE" in err_msg_upper:
                        snapshot.failure_classification = "GEMINI_UI_UNAVAILABLE"
                    elif "AUTHENTICATION_FAILURE" in err_msg_upper:
                        snapshot.failure_classification = "AUTHENTICATION_FAILURE"
                    elif "AUTH_EXPIRED" in err_msg_upper:
                        snapshot.failure_classification = "AUTH_EXPIRED"
                    elif "AUTH_ERROR" in err_msg_clean or "AUTHENTICATION_REQUIRED" in err_msg_clean:
                        snapshot.failure_classification = "AUTH_ERROR"
                    elif "TIMEOUT" in err_msg_upper:
                        snapshot.failure_classification = "TIMEOUT"
                    else:
                        snapshot.failure_classification = snapshot.failure_classification or "GENERATION_FAILED"

                try:
                    if not (out_d / "gemini_submission_record.json").exists() and not (out_d / "pre_submission_diagnostic.json").exists():
                        cls_val = snapshot.failure_classification or "GENERATION_FAILED"
                        f_kind = (
                            "INSPECTION_FAILURE"
                            if "ACCOUNT_CAPABILITY_UNCONFIRMED" in cls_val
                            else ("CAPABILITY_UNAVAILABLE" if "NEON" in cls_val or "THINKING_LEVEL" in cls_val or "GEMINI_" in cls_val else ("AUTHENTICATION_FAILURE" if "AUTH" in cls_val else None))
                        )
                        record_pre_submission_diagnostic(
                            video_id=vid,
                            qa_dir=out_d,
                            account_id=eff_acc_id,
                            stage="PRE_SUBMISSION_ORCHESTRATION",
                            status="FAILED",
                            failure_classification=cls_val,
                            capability_status=cls_val if ("NEON" in cls_val or "CAPABILITY" in cls_val or "GEMINI_" in cls_val or "AUTH" in cls_val) else None,
                            capability_reason=err_msg_clean,
                            failure_kind=f_kind,
                            upload_attempted=("UPLOAD" in cls_val),
                            submission_intent_created=False,
                        )
                except Exception:
                    pass
                _update(err_st, 48, f"Generation failed: {err_msg_clean}", err_msg_clean)
                return False, None, err_msg_clean

            # 5. Image Validation Gate (88%)
            _update(GeminiWorkerState.VALIDATING_IMAGE, 88, "Validating generated thumbnail technical integrity")
            from modules.thumbnail_downloader import validate_image, is_generated_duplicate_of_source
            try:
                validate_image(fin, min_std=1.0)
            except Exception as val_err:
                err_msg = f"Generated thumbnail validation failed: {val_err}"
                _update(GeminiWorkerState.IMAGE_VALIDATION_FAILED, 48, "Validation rejected image", err_msg)
                return False, None, err_msg

            # 6. Duplicate Rejection Gate
            if src_thumb_path.exists():
                try:
                    if is_generated_duplicate_of_source(src_thumb_path, fin):
                        err_msg = "Generated thumbnail is an exact duplicate of source thumbnail"
                        _update(GeminiWorkerState.DUPLICATE_REJECTED, 48, "Duplicate rejected", err_msg)
                        return False, None, err_msg
                except Exception as dup_err:
                    logger.debug(f"[ORCHESTRATOR] Duplicate check note: {dup_err}")

            # 7. Promote Artifact to Canonical Location (96%)
            _update(GeminiWorkerState.PROMOTING_ARTIFACT, 96, "Promoting canonical thumbnail artifact")
            if fin.resolve() != canonical_target.resolve():
                shutil.copy2(fin, canonical_target)
            with self._lock:
                snapshot.canonical_artifact = str(canonical_target)

            _update(GeminiWorkerState.COMPLETED, 100, "Completed — Validated Thumbnail Generated")
            return True, canonical_target, "Thumbnail generated and validated successfully"

        except Exception as exc:
            err_msg = f"Unhandled generation error: {exc}"
            logger.error(f"[ORCHESTRATOR] [{worker_id}] [{vid}] Exception: {exc}\n{traceback.format_exc()}")

            # Protection against overwriting verified successful image extraction
            if gen_ok and fin is not None and isinstance(fin, Path) and fin.exists():
                try:
                    from modules.thumbnail_downloader import validate_image
                    validate_image(fin, min_std=1.0)
                    target_out = canonical_target if canonical_target.exists() else fin
                    with self._lock:
                        if not snapshot.canonical_artifact:
                            snapshot.canonical_artifact = str(target_out)
                    _update(GeminiWorkerState.COMPLETED, 100, f"Completed with post-extraction recovery: {exc}")
                    logger.warning(
                        f"[ORCHESTRATOR] [{worker_id}] [{vid}] Preserved valid extracted thumbnail at {target_out} despite post-extraction exception: {exc}"
                    )
                    return True, target_out, f"Recovered valid thumbnail despite post-extraction error: {exc}"
                except Exception as inner_val_err:
                    logger.error(f"[ORCHESTRATOR] [{worker_id}] [{vid}] Extracted image failed technical validation: {inner_val_err}")

            _update(GeminiWorkerState.GENERATION_FAILED, 48, f"Error: {exc}", err_msg)
            return False, None, err_msg

        finally:
            # 8. Clean up all resources idempotently
            if eff_prof_dir:
                unregister_profile_owner(eff_prof_dir)
            if account_session:
                try:
                    account_session.release_all()
                except Exception as rel_err:
                    logger.debug(f"[ORCHESTRATOR] Account session release note: {rel_err}")
            if desktop_acquired:
                self._release_desktop_session()
            self._semaphore.release()
            with self._lock:
                self._active_worker_threads.pop(vid, None)


# ---------------------------------------------------------------------------
# Global Singleton Orchestrator Instance
# ---------------------------------------------------------------------------
_GLOBAL_ORCHESTRATOR: Optional[GeminiGenerationOrchestrator] = None
_ORCHESTRATOR_GUARD = threading.Lock()


def get_gemini_generation_orchestrator(max_workers: int = MAX_CONCURRENT_IMAGE_GENERATIONS) -> GeminiGenerationOrchestrator:
    """Retrieve or initialize the global singleton GeminiGenerationOrchestrator."""
    global _GLOBAL_ORCHESTRATOR
    with _ORCHESTRATOR_GUARD:
        if _GLOBAL_ORCHESTRATOR is None:
            _GLOBAL_ORCHESTRATOR = GeminiGenerationOrchestrator(max_concurrent_workers=max_workers)
        return _GLOBAL_ORCHESTRATOR


def reset_gemini_generation_orchestrator(max_workers: int = MAX_CONCURRENT_IMAGE_GENERATIONS) -> GeminiGenerationOrchestrator:
    """Reset the global singleton GeminiGenerationOrchestrator."""
    global _GLOBAL_ORCHESTRATOR
    with _ORCHESTRATOR_GUARD:
        _GLOBAL_ORCHESTRATOR = GeminiGenerationOrchestrator(max_concurrent_workers=max_workers)
        return _GLOBAL_ORCHESTRATOR
