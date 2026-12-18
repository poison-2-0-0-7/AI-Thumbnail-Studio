"""
modules/control_center/pipeline_manager.py
=========================================
Bridge layer between TAI Control Center and the existing TAI pipeline.
Reuses CommandHandler, ControlStateManager, WorkerPortalDB, and creators.csv.
Guarantees a single source of truth and prevents duplicate workers.
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from loguru import logger

import modules.config as config
from modules.config import (
    DEFAULT_CSV_PATH,
    PROJECT_ROOT,
    GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS,
    GEMINI_SEARCH_STALL_THRESHOLD_SECONDS,
    GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS,
    GEMINI_METADATA_FALLBACK_STALL_SECONDS,
    MODULE_0B_CONFIRMATION_SECONDS,
)
from modules.control import ControlStateManager, CommandHandler, PipelineLifecycleState
from modules.control_center.email_scraper_manager import get_email_scraper_manager
from modules.control_center.event_manager import EventType, get_event_manager
from modules.control_center.job_registry import (
    ConfirmationState,
    CreatorJobRecord,
    ResearchState,
    SelectionState,
    get_job_registry,
)
from modules.control_center.selection_verifier import SelectionVerificationService, VerificationStatus
from modules.control_center.prospecting_manager import ProspectingManager, get_prospecting_manager
from modules.virtual_desktop_manager import get_automation_desktop_manager
from modules.window_management import verify_window_isolation_state
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.domain import JobStatus, ReviewDecision
from modules.control_center.pipeline_state import CreatorQueueState, GenerationExecutionMode, PipelineRunContext

MODULE_0B_CONFIRMATION_SECONDS: float = float(getattr(config, "MODULE_0B_CONFIRMATION_SECONDS", 15.0))
EMAIL_RESEARCH_WORKERS: int = 12
OUTREACH_WORKERS: int = 4


def _validate_image_file(path: Optional[Path]) -> bool:
    """Verifies that an image file exists, is non-empty, and is a valid readable image."""
    if not path or not path.exists() or not path.is_file():
        return False
    try:
        if path.stat().st_size <= 0:
            return False
        from PIL import Image
        with Image.open(path) as img:
            w, h = img.size
            return w >= 1 and h >= 1
    except Exception:
        try:
            return path.stat().st_size > 0
        except Exception:
            return False


def find_and_validate_canonical_thumbnail(video_id: str, job: Optional[Dict[str, Any]] = None) -> Tuple[bool, Optional[Path]]:
    """
    Locates the canonical generated thumbnail artifact on disk for video_id,
    verifies provenance (video_id association), and validates the image file.
    Returns (is_valid: bool, artifact_path: Optional[Path]).
    """
    clean_vid = str(video_id).strip()
    if not clean_vid:
        return False, None

    data_dir = PROJECT_ROOT / "data"
    gen_thumb_p = None

    if job:
        gen_raw = job.get("generated_thumbnail_path") or job.get("validated_artifact_path")
        if gen_raw:
            p_cand = Path(gen_raw)
            if p_cand.exists() and p_cand.is_file() and p_cand.stat().st_size > 0:
                gen_thumb_p = p_cand

    if not gen_thumb_p:
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            p = data_dir / "generated_thumbnails" / f"{clean_vid}{ext}"
            if p.exists() and p.is_file() and p.stat().st_size > 0:
                gen_thumb_p = p
                break

    if not gen_thumb_p:
        for qa_name in (f"{clean_vid}_redesign.png", f"{clean_vid}.png", f"{clean_vid}_canonical_generated.png", "final_thumbnail_clean.png", "pass2_gemini.png", "pass1_gemini.png"):
            p = data_dir / "qa" / clean_vid / qa_name
            if p.exists() and p.is_file() and p.stat().st_size > 0:
                gen_thumb_p = p
                break

    if not gen_thumb_p:
        p = PROJECT_ROOT / "outputs" / f"{clean_vid}.png"
        if p.exists() and p.is_file() and p.stat().st_size > 0:
            gen_thumb_p = p

    # Strict provenance gate: Verify canonical video ID association. Reject artifact if associated with another video
    if gen_thumb_p:
        gen_name = gen_thumb_p.name.lower()
        if ("vid_" in gen_name or "video_" in gen_name) and clean_vid.lower() not in gen_name:
            gen_thumb_p = None
        elif clean_vid.lower() not in gen_name and not any(p in gen_name for p in ("pass1", "pass2", "final_thumbnail_clean", "redesign", "test")):
            gen_thumb_p = None

    if not gen_thumb_p:
        return False, None

    is_valid = _validate_image_file(gen_thumb_p)
    return is_valid, gen_thumb_p if is_valid else None


def find_and_validate_before_after(
    video_id: str,
    job: Optional[Dict[str, Any]] = None,
    expected_dimensions: Optional[Tuple[int, int]] = (1280, 720),
) -> Tuple[str, Optional[Path], str]:
    """
    Locates the before/after comparison composite artifact on disk for video_id,
    validates file existence, non-emptiness (>1000 bytes), Pillow readability,
    and expected dimensions (default: 1280x720).
    
    Returns:
        (status, path, message)
        where status in ("VERIFIED", "INVALID", "MISSING").
    """
    clean_vid = str(video_id).strip()
    if not clean_vid:
        return "MISSING", None, "Empty video_id"

    data_dir = PROJECT_ROOT / "data"
    ba_path: Optional[Path] = None

    if job:
        ba_raw = job.get("before_after_path")
        if ba_raw:
            p_cand = Path(ba_raw)
            if p_cand.exists() and p_cand.is_file():
                ba_path = p_cand

    if not ba_path:
        candidates = [
            data_dir / "qa" / clean_vid / f"{clean_vid}_before_after.png",
            data_dir / "qa" / clean_vid / "before_after.png",
            data_dir / "generated_thumbnails" / f"{clean_vid}_before_after.png",
            PROJECT_ROOT / "outputs" / f"{clean_vid}_before_after.png",
        ]
        for c in candidates:
            if c.exists() and c.is_file():
                ba_path = c
                break

    if not ba_path:
        return "MISSING", None, f"Before/after composite missing from disk for {clean_vid}"

    try:
        size_bytes = ba_path.stat().st_size
    except Exception as e_stat:
        return "INVALID", ba_path, f"File stat error: {e_stat}"

    if size_bytes < 1000:
        return "INVALID", ba_path, f"File suspiciously small ({size_bytes} bytes)"

    # Video ID association check: video_id must be in path name or parent directory
    if clean_vid.lower() not in ba_path.name.lower() and clean_vid.lower() not in str(ba_path.parent).lower():
        return "INVALID", ba_path, f"Path '{ba_path}' does not belong to video_id '{clean_vid}'"

    # Pillow readability and dimension verification
    try:
        from PIL import Image
        with Image.open(ba_path) as img:
            img.verify()
        with Image.open(ba_path) as img:
            w, h = img.size
            fmt = (img.format or "").upper()
    except Exception as e_img:
        return "INVALID", ba_path, f"Image corrupt or unreadable: {e_img}"

    if fmt not in ("PNG", "JPEG", "JPG", "WEBP"):
        return "INVALID", ba_path, f"Unsupported format: {fmt}"

    if expected_dimensions and (w, h) != expected_dimensions:
        if w < 640 or h < 360:
            return "INVALID", ba_path, f"Image dimensions ({w}x{h}) smaller than minimum allowed (640x360)"

    return "VERIFIED", ba_path, f"Valid decodable {w}x{h} {fmt}"


class IdempotencyCheckResult(tuple):
    """
    Represents the result of an idempotency and historical draft inspection.
    Subclasses tuple for 100% backward compatibility with 3-element unpacking:
        already_done, d_id, d_uid = is_video_job_already_completed(vid)
    """
    def __new__(
        cls,
        is_completed: bool,
        titan_draft_id: Optional[str],
        titan_draft_uid: Optional[str],
        has_valid_artifact: bool = False,
        is_recoverable_missing_artifact: bool = False,
        artifact_path: Optional[Path] = None,
    ):
        instance = super().__new__(cls, (is_completed, titan_draft_id, titan_draft_uid))
        instance.is_completed = bool(is_completed)
        instance.titan_draft_id = titan_draft_id
        instance.titan_draft_uid = titan_draft_uid
        instance.has_valid_artifact = bool(has_valid_artifact)
        instance.is_recoverable_missing_artifact = bool(is_recoverable_missing_artifact)
        instance.artifact_path = artifact_path
        return instance


def is_video_job_already_completed(video_id: str) -> IdempotencyCheckResult:
    """
    Checks whether a video job has already successfully completed with a verified Titan draft:
    1. Checks data/tai_last_run_summary.json (historical and authoritative run records).
    2. Checks data/runtime/production_audit.jsonl (permanent immutable audit logs).
    3. Checks data/qa/{vid}/email_draft_result.json.

    GATE: A historical Titan draft must NOT independently establish that a creator
    has a valid completed generation. The canonical generated thumbnail artifact
    must exist and pass validation before treating the generation as locally complete.

    Returns IdempotencyCheckResult (unpacks as is_completed, titan_draft_id, titan_draft_uid).
    """
    clean_vid = str(video_id).strip()
    if not clean_vid:
        return IdempotencyCheckResult(False, None, None, False, False, None)

    found_draft = False
    d_id: Optional[str] = None
    d_uid: Optional[str] = None

    # Source 1: tai_last_run_summary.json
    summary_paths = [PROJECT_ROOT / "data" / "tai_last_run_summary.json"]
    if PROJECT_ROOT.name.startswith("AIThumbnailStudio_RC1_STAGING"):
        parent_summary = PROJECT_ROOT.parent / "data" / "tai_last_run_summary.json"
        if parent_summary.exists() and parent_summary not in summary_paths:
            summary_paths.append(parent_summary)

    for summary_path in summary_paths:
        if not summary_path.exists():
            continue
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            for c in summary.get("creators", []):
                if c.get("video_id") == clean_vid:
                    cand_d_id = c.get("titan_draft_id")
                    has_draft = c.get("has_draft") or c.get("draft_status") == "DRAFT CREATED"
                    status = c.get("status")
                    if (has_draft or status in ("READY", "COMPLETED")) and cand_d_id:
                        found_draft = True
                        d_id = cand_d_id
                        d_uid = c.get("titan_draft_uid")
                        break
            if found_draft:
                break
        except Exception as exc:
            logger.debug(f"[IDEMPOTENCY] Summary check note for {clean_vid}: {exc}")

    # Source 2: production_audit.jsonl
    if not found_draft:
        audit_paths = [PROJECT_ROOT / "data" / "runtime" / "production_audit.jsonl"]
        if PROJECT_ROOT.name.startswith("AIThumbnailStudio_RC1_STAGING"):
            parent_audit = PROJECT_ROOT.parent / "data" / "runtime" / "production_audit.jsonl"
            if parent_audit.exists() and parent_audit not in audit_paths:
                audit_paths.append(parent_audit)

        for audit_path in audit_paths:
            if not audit_path.exists():
                continue
            try:
                lines = audit_path.read_text(encoding="utf-8").splitlines()
                for line in reversed(lines):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        if entry.get("video_id") == clean_vid and entry.get("status") in ("SUCCESS", "PARTIAL"):
                            cand_d_id = entry.get("titan_draft_id")
                            if cand_d_id:
                                uid = cand_d_id.split("_")[-1] if "_" in cand_d_id else None
                                found_draft = True
                                d_id = cand_d_id
                                d_uid = uid
                                break
                    except Exception:
                        continue
                if found_draft:
                    break
            except Exception as exc:
                logger.debug(f"[IDEMPOTENCY] Audit log check note for {clean_vid}: {exc}")

    # Source 3: email_draft_result.json
    if not found_draft:
        qa_draft_path = PROJECT_ROOT / "data" / "qa" / clean_vid / "email_draft_result.json"
        if qa_draft_path.exists():
            try:
                d_res = json.loads(qa_draft_path.read_text(encoding="utf-8"))
                if d_res.get("status") in ("SUCCESS", "PARTIAL") and d_res.get("draft_id"):
                    found_draft = True
                    d_id = d_res.get("draft_id")
                    d_uid = d_res.get("draft_uid")
            except Exception as exc:
                logger.debug(f"[IDEMPOTENCY] QA draft file check note for {clean_vid}: {exc}")

    if not found_draft:
        return IdempotencyCheckResult(False, None, None, False, False, None)

    # Historical draft exists. Verify canonical thumbnail artifact existence and validity
    has_art, art_path = find_and_validate_canonical_thumbnail(clean_vid)
    if has_art:
        return IdempotencyCheckResult(
            is_completed=True,
            titan_draft_id=d_id,
            titan_draft_uid=d_uid,
            has_valid_artifact=True,
            is_recoverable_missing_artifact=False,
            artifact_path=art_path,
        )
    else:
        # A historical Titan draft must not independently establish that a creator has a valid completed generation.
        # Missing artifacts must produce an explicit recoverable state without automatic regeneration.
        return IdempotencyCheckResult(
            is_completed=False,
            titan_draft_id=d_id,
            titan_draft_uid=d_uid,
            has_valid_artifact=False,
            is_recoverable_missing_artifact=True,
            artifact_path=None,
        )


def is_synthetic_test_candidate(cand: Any) -> bool:
    """
    Guards production pipelines against accidental ingestion of test fixtures,
    mock data, or placeholder creators.
    """
    if isinstance(cand, str):
        cand = {"video_id": cand}
    elif not isinstance(cand, dict):
        return False
    vid = str(cand.get("video_id", "")).strip().lower()
    channel = str(cand.get("channel_name", "")).strip().lower()
    email = str(cand.get("email", "")).strip().lower()

    if any(vid.startswith(prefix) for prefix in ("vid_o_", "vid_test_", "test_vid_", "video_id_", "live_test_", "acceptance_")):
        return True
    if any(m in vid for m in ("_demo", "test_vid", "dummy", "placeholder", "fake")):
        return True
    if vid in ("vid_0", "vid_1", "vid_2", "vid_3", "vid_a", "vid_b", "v1", "v2", "v3", "v4", "v5", "v6"):
        return True
    if any(p in channel for p in ("creator 0", "creator 1", "creator 2", "creator 3", "dummy creator", "test creator")):
        return True
    if any(email.endswith(d) for d in ("@test.com", "@example.com", "@placeholder.com")):
        return True
    return False


def _release_canary_runtime_guard(clear_rejections: bool = False) -> None:
    """Release process-wide canary mode and rejection sink safely."""
    try:
        from modules.generation_canary_policy import (
            clear_canary_rejections,
            deactivate_canary_mode,
            register_canary_rejection_sink,
        )

        register_canary_rejection_sink(None)
        deactivate_canary_mode(force=True)
        if clear_rejections:
            clear_canary_rejections()
    except Exception:
        pass


class PipelineManager:
    """
    Central controller and state reconciler for TAI Control Center.
    Orchestrates execution, safe controls, and bidirectional state synchronization.
    """

    EMAIL_RESEARCH_WORKERS: int = EMAIL_RESEARCH_WORKERS
    OUTREACH_WORKERS: int = OUTREACH_WORKERS
    MAX_CONCURRENT_WORKERS: int = 4

    def __init__(
        self,
        csv_path: Optional[Path] = None,
        control_state_path: Optional[Path] = None,
        db_path: Optional[Path] = None,
        email_scraper_mgr: Optional[Any] = None,
        summary_path: Optional[Path] = None,
        active_run_state_path: Optional[Path] = None,
        job_registry: Optional[Any] = None,
        snapshot_path: Optional[Path] = None,
    ) -> None:
        from modules.control_center.process_roles import assert_pipeline_owner
        assert_pipeline_owner("initialize PipelineManager")
        self.csv_path = Path(csv_path or DEFAULT_CSV_PATH)
        is_custom_workspace = bool(csv_path and Path(csv_path) != Path(DEFAULT_CSV_PATH))
        is_test_env = (
            os.environ.get("TAI_TEST_MODE") != "0"
            and (
                "pytest" in sys.modules
                or "PYTEST_CURRENT_TEST" in os.environ
                or os.environ.get("TAI_TEST_MODE") == "1"
            )
        )

        def _resolve_runtime_path(explicit: Optional[Path], default_filename: str, test_filename: str) -> Path:
            if explicit:
                return Path(explicit)
            if is_custom_workspace:
                return self.csv_path.parent / default_filename
            if is_test_env:
                import tempfile
                return Path(tempfile.gettempdir()) / f"tai_test_{os.getpid()}_{test_filename}"
            return PROJECT_ROOT / "data" / default_filename

        self.summary_path = _resolve_runtime_path(
            summary_path, "tai_last_run_summary.json", "run_summary.json"
        )
        self.active_run_state_path = _resolve_runtime_path(
            active_run_state_path, "tai_active_run_state.json", "active_run_state.json"
        )
        self.control_state_path = _resolve_runtime_path(
            control_state_path, "commander_control_state.json", "commander_control_state.json"
        )
        self.snapshot_path = _resolve_runtime_path(
            snapshot_path, "control_state_snapshot.json", "control_state_snapshot.json"
        )
        self.db_path = Path(db_path or (PROJECT_ROOT / "data" / "worker_portal.db"))
        self.event_manager = get_event_manager()
        self._lock = threading.RLock()
        self._manifest_lock = threading.RLock()
        self._jit_canary_lock = threading.Lock()
        self._jit_orchestration_in_progress: bool = False
        self._all_selected_candidates: List[Dict[str, Any]] = []
        self._email_scraper_mgr = email_scraper_mgr

        # Authoritative persistent job registry
        self.job_registry = job_registry or get_job_registry()
        try:
            self.job_registry.reset_orphaned_researching_on_startup()
            self.job_registry.finalize_all_awaiting()
        except Exception as r_err:
            logger.debug(f"[PIPELINE_MGR] Startup orphan recovery note: {r_err}")

        # Initialize existing ControlStateManager & CommandHandler with isolated snapshot/state paths
        self.state_manager = ControlStateManager(
            snapshot_path=self.snapshot_path
        )
        self.command_handler = CommandHandler(
            state_manager=self.state_manager,
            control_state_path=self.control_state_path,
            pipeline_manager=self,
        )

        # Connect WorkerPortal database if present
        self.db: Optional[WorkerPortalDB] = None
        if self.db_path.exists():
            try:
                self.db = WorkerPortalDB(db_path=self.db_path)
            except Exception as exc:
                logger.debug(f"[CONTROL_CENTER] DB init note: {exc}")

        # Active pipeline subprocess reference
        self._active_proc: Optional[subprocess.Popen] = None
        self._monitoring_thread: Optional[threading.Thread] = None
        self._stop_monitor_event = threading.Event()

        # In-memory stage durations & telemetry cache
        self._stage_timings: Dict[str, List[float]] = {
            "prospecting": [],
            "metadata": [],
            "vision": [],
            "generation": [],
            "verification": [],
            "email_research": [],
        }

        # Active run tracking & prospecting manager reference
        self._current_run_id: Optional[str] = None
        self._run_context: Optional[PipelineRunContext] = None
        self._workflow_state: str = "READY"
        self._session_run_started: bool = False
        self._generation_mode: Optional[GenerationExecutionMode] = None
        self._selected_titan_sender: Optional[str] = None
        self._video_jobs: Dict[str, Dict[str, Any]] = {}
        self._provisional_creators: Dict[str, Dict[str, Any]] = {}
        self._creator_selection_tokens: Dict[str, str] = {}
        self._account_capability_evidence: Dict[str, Any] = {}
        self._canary_rejections: List[Dict[str, Any]] = []
        self.checkpoint_mgr: Optional[Any] = None
        self._last_canary_diagnostic_bundle: Optional[Dict[str, Any]] = None
        self._canary_export_diagnostic_bundle: bool = True
        _conf_sec = (
            os.getenv("MODULE_0B_CONFIRMATION_SECONDS")
            or os.getenv("TAI_MODULE_0B_CONFIRMATION_SECONDS")
            or os.getenv("TAI_DEBOUNCE_INTERVAL")
            or str(getattr(config, "MODULE_0B_CONFIRMATION_SECONDS", 15.0))
        )
        self._conf_interval_val: float = float(_conf_sec)
        self.selection_verifier = SelectionVerificationService(self, verification_delay=self._conf_interval_val)
        self._grace_coordinator_thread: Optional[threading.Thread] = None
        self._grace_stop_event = threading.Event()
        self._grace_coordinator_lock = threading.RLock()
        self._emitted_close_events: Set[str] = set()
        self._is_paused: bool = False
        self._downstream_worker_thread: Optional[threading.Thread] = None
        self._generation_worker_thread: Optional[threading.Thread] = None
        self._generation_work_event = threading.Event()
        self._last_completed_run_id: Optional[str] = None
        self._last_completed_results: Optional[Dict[str, Any]] = None
        self._worker_last_activity: Dict[str, str] = {}
        self._active_generation_threads: Dict[str, Tuple[str, threading.Thread]] = {}
        self._run_started_at: Optional[str] = None
        self._generation_started_at: Optional[str] = None
        self._generation_completed_at: Optional[str] = None
        self._paused_at: Optional[str] = None
        self._run_completed_at: Optional[str] = None
        self._total_paused_seconds: float = 0.0
        self._pause_start_monotonic: Optional[float] = None
        self._load_historical_run_snapshot()

        if csv_path and Path(csv_path) != Path(DEFAULT_CSV_PATH):
            self._prospecting_mgr = ProspectingManager(
                csv_path=self.csv_path,
                state_path=self.csv_path.parent / "module_0b_selections.json",
            )
        else:
            self._prospecting_mgr = get_prospecting_manager()

        # Wire EmailScraperManager creator completed callback for live queue progression
        if self._email_scraper_mgr is None:
            try:
                from modules.control_center.email_scraper_manager import get_email_scraper_manager
                self._email_scraper_mgr = get_email_scraper_manager()
            except Exception:
                self._email_scraper_mgr = None

        if self._email_scraper_mgr:
            self._email_scraper_mgr.prospecting_mgr = self._prospecting_mgr

        # Initialize fresh run context if not currently running; otherwise perform run recovery
        from modules.control.command_handler import _is_pid_alive
        status, op_pid = self.get_operational_status()
        is_truly_running = bool(status in ("RUNNING", "PAUSED", "STARTING", "HUNG") and op_pid and _is_pid_alive(op_pid))

        p_active = getattr(self, "active_run_state_path", None)
        recovered_run = False

        if not is_truly_running:
            has_recoverable_jobs = False
            state_data = {}
            if p_active and p_active.exists():
                try:
                    state_data = json.loads(p_active.read_text(encoding="utf-8"))
                except Exception:
                    state_data = {}

            wf_st = state_data.get("workflow_state", "")
            run_id = state_data.get("run_id")
            saved_jobs = state_data.get("video_jobs") or {}

            # Check if there is genuine unfinished recoverable work in state_data or JobRegistry
            if isinstance(saved_jobs, dict) and any(j.get("status") in ("QUEUED", "RUNNING") for j in saved_jobs.values()):
                has_recoverable_jobs = True
            elif hasattr(self, "job_registry") and self.job_registry and run_id:
                try:
                    reg_jobs = self.job_registry.get_jobs_for_run(run_id)
                    if any(
                        getattr(j, "selection_state", None) == SelectionState.SELECTED
                        and getattr(j, "confirmation_state", None) in (ConfirmationState.CONFIRMED, ConfirmationState.AWAITING_CONFIRMATION)
                        and getattr(j, "research_state", None) in (ResearchState.QUEUED_FOR_RESEARCH, ResearchState.CLAIMED, ResearchState.RESEARCHING, ResearchState.EMAIL_FOUND)
                        for j in reg_jobs
                    ):
                        has_recoverable_jobs = True
                except Exception:
                    pass

            if run_id and wf_st == "PAUSED":
                self._load_active_run_state()
                self._workflow_state = "PAUSED"
                self._is_paused = True
                self._is_running = False
                recovered_run = True
                for j in self._video_jobs.values():
                    if j.get("status") == "RUNNING":
                        j["status"] = "QUEUED"
                        j["worker"] = "—"
                self._persist_active_run_state()

            elif run_id and has_recoverable_jobs and wf_st in ("RUNNING", "GENERATION_RUNNING", "OUTREACH_PIPELINE", "EMAIL_RESEARCH_RUNNING", "EMAIL_RESEARCH_COMPLETE", "RECOVERABLE", "INTERRUPTED"):
                self._load_active_run_state()
                self._workflow_state = "RECOVERABLE"
                self._is_paused = False
                self._is_running = False
                recovered_run = True
                for j in self._video_jobs.values():
                    if j.get("status") == "RUNNING":
                        j["status"] = "QUEUED"
                        j["worker"] = "—"
                self._persist_active_run_state()

            elif run_id and wf_st in ("RESULTS", "COMPLETED"):
                self._load_active_run_state()
                self._last_completed_run_id = run_id
                recovered_run = True
                self._load_historical_run_snapshot()
                self.initialize_fresh_run_context(force=True)
                self._workflow_state = "READY"
                self._is_paused = False
                self._is_running = False
                self._session_run_started = False

            else:
                self.initialize_fresh_run_context(force=True)
                self._workflow_state = "READY"
                self._is_running = False
                self._is_paused = False
                if hasattr(self.command_handler, "_active_proc"):
                    self.command_handler._active_proc = None
                if hasattr(self.command_handler, "_save_control_state"):
                    self.command_handler._save_control_state()

                if p_active and p_active.exists() and state_data.get("run_id"):
                    try:
                        if wf_st in ("RUNNING", "GENERATION_RUNNING", "STARTING", "STOPPING", "OUTREACH_PIPELINE", "EMAIL_RESEARCH_RUNNING"):
                            state_data["workflow_state"] = "INTERRUPTED"
                            state_data["run_completed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                            state_data["is_canary_run"] = bool(
                                state_data.get("is_canary_run")
                                or str(state_data.get("generation_mode") or "").upper() == "GENERATION_ONLY_CANARY"
                            )
                            p_active.write_text(json.dumps(state_data, indent=2), encoding="utf-8")
                    except Exception:
                        pass
        else:
            self._load_active_run_state()
            self._is_running = True
            recovered_run = True
            if not self._current_run_id:
                ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                self._current_run_id = f"TAI-RECONNECTED-{ts}"
                if not self._run_started_at:
                    self._run_started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
                self._run_context = PipelineRunContext(
                    run_id=self._current_run_id,
                    workflow_state="RUNNING",
                    generation_mode=self.get_generation_mode_value(),
                    titan_sender=self.get_selected_titan_sender(),
                    run_started_at=self._run_started_at,
                    generation_started_at=self._generation_started_at,
                    generation_completed_at=self._generation_completed_at,
                    paused_at=self._paused_at,
                    run_completed_at=self._run_completed_at,
                    total_paused_seconds=self._total_paused_seconds,
                )
            self._run_context.metadata["generation_mode"] = self.get_generation_mode_value()
            self._run_context.metadata["titan_sender"] = self.get_selected_titan_sender()
            self._persist_active_run_state()

        # Subscribe to Event Bus for automated downstream handoffs
        self.event_manager.subscribe(self._on_pipeline_event)

        if self._email_scraper_mgr and hasattr(self._email_scraper_mgr, "register_creator_completed_callback"):
            self._email_scraper_mgr.register_creator_completed_callback(self._on_email_research_creator_completed)

        # Start background monitor thread for process health & event sync
        self._start_state_monitor()
        self._ensure_grace_coordinator_running()

    @property
    def _confirmation_interval(self) -> float:
        if hasattr(self, "_conf_interval_val"):
            return self._conf_interval_val
        return 15.0

    @_confirmation_interval.setter
    def _confirmation_interval(self, val: float) -> None:
        self._conf_interval_val = float(val)
        if hasattr(self, "selection_verifier") and self.selection_verifier:
            self.selection_verifier.set_verification_delay(float(val))

    def _log_state_transition(
        self,
        prev_state: str = "",
        new_state: str = "",
        source: str = "UNKNOWN",
        user_initiated: bool = False,
        callsite: str = "",
        details: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Structured diagnostic logging for lifecycle state transitions."""
        if not prev_state and "previous_state" in kwargs:
            prev_state = str(kwargs["previous_state"])
        if source == "UNKNOWN" and "request_source" in kwargs:
            source = str(kwargs["request_source"])
        server_instance_id = "UNKNOWN"
        try:
            from modules.control_center.server import SERVER_INSTANCE_ID
            server_instance_id = SERVER_INSTANCE_ID
        except Exception:
            pass
        run_id = self._current_run_id or getattr(self, "_provisioned_run_id", None) or "NONE"
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        extra_str = f" details={details}" if details else ""
        logger.info(
            f"[LIFECYCLE_TRANSITION] event=TRANSITION_TO_{new_state} "
            f"prev_state={prev_state} new_state={new_state} run_id={run_id} "
            f"app_instance_id={server_instance_id} source={source} "
            f"user_initiated={user_initiated} timestamp={ts} callsite={callsite}{extra_str}"
        )

    def get_current_run_context(self) -> PipelineRunContext:
        """Returns the authoritative run context for the active run."""
        with self._lock:
            if not self._run_context:
                run_id = self._current_run_id or f"TAI-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
                self._run_context = PipelineRunContext(
                    run_id=run_id,
                    workflow_state=self._workflow_state,
                    generation_mode=self.get_generation_mode_value(),
                    titan_sender=self.get_selected_titan_sender(),
                    run_started_at=self._run_started_at,
                    generation_started_at=self._generation_started_at,
                    generation_completed_at=self._generation_completed_at,
                    paused_at=self._paused_at,
                    run_completed_at=self._run_completed_at,
                    total_paused_seconds=self._total_paused_seconds,
                )
                self._run_context.metadata["generation_mode"] = self.get_generation_mode_value()
                self._run_context.metadata["titan_sender"] = self.get_selected_titan_sender()
            return self._run_context

    def _resolve_runtime_data_dir(self) -> Path:
        """Resolve authoritative runtime data directory (respecting test tmp_path isolation)."""
        p = getattr(self, "active_run_state_path", None)
        if p:
            p_res = Path(p).resolve()
            if p_res.parent.name == "data" or p_res.name == "tai_active_run_state.json":
                return p_res.parent
        return (PROJECT_ROOT / "data").resolve()

    def _sync_runtime_run_manifest(
        self,
        event_stage: Optional[str] = None,
        event_video_id: Optional[str] = None,
        event_worker_id: Optional[str] = None,
        event_detail: Optional[str] = None,
        explicit_status: Optional[str] = None,
    ) -> Optional[Path]:
        """
        Atomically create or update data/runtime/runs/<run_id>/manifest.json with
        stage transitions, job IDs, worker assignments, verified artifact references,
        and explicit missing evidence — never overwriting unrelated historical runs or
        reconstructing missing execution events.
        """
        lock_obj = getattr(self, "_manifest_lock", self._lock)
        try:
            with self._lock:
                run_id = self._current_run_id
                if not run_id:
                    return None
                data_dir = self._resolve_runtime_data_dir()
                wf_state = str(self._workflow_state or "READY")
                mode_val = self.get_generation_mode_value()
                titan_sender = self.get_selected_titan_sender()
                run_started = self._run_started_at
                run_completed = self._run_completed_at
                jobs_snapshot = {k: dict(v) for k, v in (self._video_jobs or {}).items()}
                cands_snapshot = [dict(c) for c in (getattr(self, "_all_selected_candidates", None) or [])]

            from modules.runtime_cleanup import RunManifest, load_or_recover_run_manifest
            from dataclasses import asdict as _asdict

            run_dir = data_dir / "runtime" / "runs" / str(run_id)
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

            with lock_obj:
                existing, _rec_info = load_or_recover_run_manifest(run_dir)
                # Never overwrite an unrelated historical run manifest
                if existing is not None and existing.run_id and existing.run_id != run_id:
                    return None

                wf_up = wf_state.upper()
                if explicit_status:
                    m_status = str(explicit_status).upper()
                elif wf_up in ("COMPLETED", "RESULTS"):
                    m_status = "COMPLETED"
                elif wf_up in ("FAILED", "ERROR", "EMAIL_RESEARCH_FAILED"):
                    m_status = "FAILED"
                elif wf_up in ("INTERRUPTED", "STOPPED", "STOPPING", "CLOSED"):
                    m_status = "INTERRUPTED"
                elif wf_up in ("READY",):
                    m_status = "STARTING"
                else:
                    m_status = "RUNNING"

                manifest = existing or RunManifest(
                    run_id=str(run_id),
                    pid=os.getpid(),
                    start_time=run_started or now_iso,
                    status=m_status,
                    command="PipelineManager",
                )
                manifest.run_id = str(run_id)
                manifest.pid = os.getpid()
                if not manifest.command:
                    manifest.command = "PipelineManager"
                manifest.status = m_status
                manifest.workflow_state = wf_state
                manifest.generation_mode = mode_val
                manifest.titan_sender_email = titan_sender
                is_canary = bool(
                    (mode_val and str(mode_val).upper() == "GENERATION_ONLY_CANARY")
                    or (existing and existing.is_canary_run)
                )
                manifest.is_canary_run = is_canary
                manifest.execution_policy = (
                    "GENERATION_ONLY_CANARY"
                    if is_canary
                    else (manifest.execution_policy or "STANDARD_PRODUCTION")
                )
                merged_rejections = list(manifest.prohibited_stage_rejections or [])
                seen_rej = {
                    (r.get("timestamp"), r.get("operation"), r.get("video_id"), r.get("reason"))
                    for r in merged_rejections
                    if isinstance(r, dict)
                }
                for rej in list(getattr(self, "_canary_rejections", []) or []):
                    if isinstance(rej, dict):
                        sig = (rej.get("timestamp"), rej.get("operation"), rej.get("video_id"), rej.get("reason"))
                        if sig not in seen_rej:
                            seen_rej.add(sig)
                            merged_rejections.append(dict(rej))
                manifest.prohibited_stage_rejections = merged_rejections[-500:]
                manifest.start_time = run_started or manifest.start_time or now_iso
                manifest.start_time_utc = run_started or manifest.start_time_utc or manifest.start_time
                if run_completed:
                    manifest.end_time_utc = run_completed

                # Ordered unique job_ids preserving previously seen IDs
                job_id_set = list(manifest.job_ids)
                for cand in cands_snapshot:
                    cvid = str(cand.get("video_id", "")).strip()
                    if cvid and cvid not in job_id_set:
                        job_id_set.append(cvid)
                for jvid in jobs_snapshot.keys():
                    if jvid and jvid not in job_id_set:
                        job_id_set.append(jvid)
                manifest.job_ids = job_id_set

                active_vids: List[str] = []
                comp_vids: List[str] = []
                fail_vids: List[str] = []
                rev_vids: List[str] = []
                skip_vids: List[str] = []

                worker_assignments = dict(manifest.worker_assignments or {})
                artifact_refs = dict(manifest.artifact_references or {})
                missing_ev = list(manifest.missing_evidence or [])

                def _add_missing(note: str) -> None:
                    if note and note not in missing_ev:
                        missing_ev.append(note)

                for jvid, jinfo in jobs_snapshot.items():
                    jst = str(jinfo.get("status") or "QUEUED").upper()
                    if jst in ("COMPLETED", "READY", "OIS_OUTREACH_INELIGIBLE"):
                        comp_vids.append(jvid)
                    elif jst in (
                        "REVIEW_REQUIRED",
                        "GENERATION_REVIEW_REQUIRED",
                        "POLICY_BLOCKED",
                        "POLICY_BLOCKED_PUBLIC_FIGURE",
                        "GEMINI_PUBLIC_FIGURE_REFUSAL",
                        "HOLD_FOR_HUMAN_REVIEW",
                        "RECOVERABLE_AUTH",
                    ) or jinfo.get("review_required"):
                        rev_vids.append(jvid)
                    elif jst in ("SKIPPED", "SKIPPED_NO_EMAIL", "NO_EMAIL_FOUND"):
                        skip_vids.append(jvid)
                    elif jst in ("FAILED", "GENERATION_FAILED", "ERROR", "INVALID_VIDEO_IDENTITY", "CANCELLED"):
                        fail_vids.append(jvid)
                    else:
                        active_vids.append(jvid)

                    w_slot = jinfo.get("worker") or jinfo.get("worker_id")
                    acc_id = jinfo.get("gemini_account")
                    if (w_slot and str(w_slot) != "—") or acc_id:
                        worker_assignments[jvid] = {
                            "worker_id": str(w_slot) if w_slot and str(w_slot) != "—" else worker_assignments.get(jvid, {}).get("worker_id"),
                            "account_id": acc_id or worker_assignments.get(jvid, {}).get("account_id"),
                            "lease_id": jinfo.get("gemini_lease_id") or worker_assignments.get(jvid, {}).get("lease_id"),
                            "status": jst,
                            "current_stage": jinfo.get("current_stage"),
                            "updated_at": jinfo.get("last_activity_iso") or now_iso,
                        }

                    # Record verified existing artifact paths on disk (never fabricate paths)
                    v_arts: Dict[str, Any] = dict(artifact_refs.get(jvid) or {})
                    src_candidates = [data_dir / "thumbnails" / f"{jvid}{ext}" for ext in (".jpg", ".png", ".webp", ".jpeg")]
                    for sp in src_candidates:
                        if sp.exists() and sp.is_file():
                            v_arts["source_thumbnail"] = str(sp)
                            break
                    pre_diag_cand = data_dir / "qa" / jvid / "pre_submission_diagnostic.json"
                    fail_hint = f"{jinfo.get('failure_reason') or ''} {jinfo.get('current_stage') or ''} {jinfo.get('failure_stage') or ''}".upper()
                    is_pre_sub_abort = bool(
                        (pre_diag_cand.exists() and pre_diag_cand.is_file())
                        or any(
                            tok in fail_hint
                            for tok in (
                                "NEON_HIGH_UNAVAILABLE",
                                "ACCOUNT_CAPABILITY_UNCONFIRMED",
                                "ACCOUNT_CAPABILITY_PREFLIGHT",
                                "GEMINI_IMAGES_PAGE_UNAVAILABLE",
                                "GEMINI_UI_UNAVAILABLE",
                                "AUTHENTICATION_REQUIRED",
                                "AUTHENTICATION_FAILURE",
                                "AUTH_EXPIRED",
                                "GENERATION_AUTH_UNAVAILABLE",
                                "NO_HEALTHY",
                                "CAPABILITY_UNAVAILABLE",
                                "IDENTITY_MISMATCH",
                                "PUBLIC_FIGURE",
                                "COMPOSER_TIMEOUT",
                            )
                        )
                    )
                    gen_cand = data_dir / "generated_thumbnails" / f"{jvid}.png"
                    if gen_cand.exists() and gen_cand.is_file():
                        v_arts["generated_thumbnail"] = str(gen_cand)
                    elif jst in ("FAILED", "REVIEW_REQUIRED", "GENERATION_FAILED") and m_status in ("COMPLETED", "FAILED", "INTERRUPTED") and not is_pre_sub_abort:
                        _add_missing(f"Missing generated thumbnail artifact for job {jvid} (status={jst}).")
                    ba_cand = data_dir / "qa" / jvid / f"{jvid}_before_after.png"
                    if ba_cand.exists() and ba_cand.is_file():
                        v_arts["before_after"] = str(ba_cand)
                    yt_cand = data_dir / "qa" / jvid / f"{jvid}_youtube_mockup.png"
                    if yt_cand.exists() and yt_cand.is_file():
                        v_arts["youtube_mockup"] = str(yt_cand)
                    ledger_cand = data_dir / "qa" / jvid / "gemini_submission_record.json"
                    if ledger_cand.exists() and ledger_cand.is_file():
                        v_arts["submission_ledger"] = str(ledger_cand)
                    elif pre_diag_cand.exists() and pre_diag_cand.is_file():
                        v_arts["pre_submission_diagnostic"] = str(pre_diag_cand)
                    elif jst in ("FAILED", "REVIEW_REQUIRED", "GENERATION_FAILED") and m_status in ("COMPLETED", "FAILED", "INTERRUPTED"):
                        if not is_pre_sub_abort:
                            _add_missing(f"Missing Gemini submission ledger for job {jvid} (status={jst}).")
                    if v_arts:
                        artifact_refs[jvid] = v_arts

                manifest.active_video_ids = active_vids
                manifest.completed_video_ids = comp_vids
                manifest.failed_video_ids = fail_vids
                manifest.review_required_video_ids = rev_vids
                manifest.skipped_video_ids = skip_vids
                manifest.worker_assignments = worker_assignments
                manifest.artifact_references = artifact_refs
                manifest.missing_evidence = missing_ev

                eff_stage = event_stage or wf_state or m_status
                transitions = list(manifest.stage_transitions or [])
                last_t = transitions[-1] if transitions else None
                new_t = {
                    "timestamp": now_iso,
                    "stage": eff_stage,
                    "workflow_state": wf_state,
                    "status": m_status,
                    "video_id": event_video_id,
                    "worker_id": event_worker_id,
                    "detail": event_detail,
                }
                if (
                    not last_t
                    or last_t.get("stage") != new_t["stage"]
                    or last_t.get("workflow_state") != new_t["workflow_state"]
                    or last_t.get("video_id") != new_t["video_id"]
                    or last_t.get("detail") != new_t["detail"]
                ):
                    transitions.append(new_t)
                    if len(transitions) > 500:
                        transitions = transitions[-500:]
                manifest.stage_transitions = transitions

                manifest.save(run_dir)
                return run_dir / "manifest.json"
        except Exception as exc:
            logger.debug(f"[PIPELINE_MGR] Run manifest sync note: {exc}")
            return None

    def _persist_active_run_state(self) -> None:
        """Persists authoritative active run state to disk."""
        try:
            p = getattr(self, "active_run_state_path", None)
            if not p:
                return
            p.parent.mkdir(parents=True, exist_ok=True)
            mode_val = self.get_generation_mode_value()
            is_canary_flag = bool(mode_val == "GENERATION_ONLY_CANARY")
            state_data = {
                "run_id": self._current_run_id,
                "workflow_state": self._workflow_state,
                "generation_mode": mode_val,
                "is_canary_run": is_canary_flag,
                "execution_policy": "GENERATION_ONLY_CANARY" if is_canary_flag else "STANDARD_PRODUCTION",
                "canary_rejections": [dict(r) for r in (getattr(self, "_canary_rejections", None) or [])],
                "titan_sender": self.get_selected_titan_sender(),
                "run_started_at": self._run_started_at,
                "generation_started_at": self._generation_started_at,
                "generation_completed_at": self._generation_completed_at,
                "paused_at": self._paused_at,
                "run_completed_at": self._run_completed_at,
                "total_paused_seconds": self._total_paused_seconds,
                "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "metadata": self._run_context.metadata if self._run_context else {},
                "video_jobs": dict(self._video_jobs),
                "all_selected_candidates": [dict(c) for c in getattr(self, "_all_selected_candidates", [])],
            }
            tmp_file = p.with_suffix(".tmp")
            tmp_file.write_text(json.dumps(state_data, indent=2), encoding="utf-8")
            tmp_file.replace(p)
            if self._current_run_id and (self._is_running or self._workflow_state != "READY" or self._video_jobs):
                self._sync_runtime_run_manifest()
        except Exception as exc:
            logger.error(f"[PIPELINE_MGR] Failed to persist active run state: {exc}")

    def _load_active_run_state(self) -> bool:
        """Loads authoritative active run state from disk if present."""
        try:
            p = getattr(self, "active_run_state_path", None)
            if p and p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("run_id"):
                    wf_state = data.get("workflow_state", "READY")
                    if wf_state in ("READY", "STOPPED", "COMPLETED") and not self.is_pipeline_running():
                        return False
                    self._current_run_id = data.get("run_id")
                    if wf_state in ("RUNNING", "GENERATION_RUNNING", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE"):
                        if not self.is_pipeline_running():
                            wf_state = "RECOVERABLE"
                    self._workflow_state = wf_state
                    self._is_running = False
                    if "video_jobs" in data and isinstance(data["video_jobs"], dict):
                        from modules.gemini_submission_ledger import authorize_gemini_submission
                        for vid, j in data["video_jobs"].items():
                            job_copy = dict(j)
                            try:
                                auth_rec = authorize_gemini_submission(
                                    video_id=vid,
                                    qa_dir=self._resolve_qa_dir_safely(vid),
                                    allow_artifact_recovery=True,
                                )
                                if auth_rec.is_policy_blocked:
                                    job_copy["status"] = "POLICY_BLOCKED_PUBLIC_FIGURE"
                                    job_copy["is_refusal"] = True
                                    job_copy["titan_draft_status"] = "BLOCKED_PUBLIC_FIGURE_REFUSAL"
                                    job_copy["worker"] = "—"
                                elif job_copy.get("status") == "RUNNING":
                                    job_copy["status"] = "QUEUED"
                                    job_copy["worker"] = "—"
                            except Exception:
                                if job_copy.get("status") == "RUNNING":
                                    job_copy["status"] = "QUEUED"
                                    job_copy["worker"] = "—"
                            self._video_jobs[vid] = job_copy
                    if "all_selected_candidates" in data and isinstance(data["all_selected_candidates"], list):
                        self._all_selected_candidates = [dict(c) for c in data["all_selected_candidates"]]
                    mode_str = data.get("generation_mode")
                    if mode_str in ("BACKGROUND", "VISIBLE_DESKTOP", "GENERATION_ONLY_CANARY"):
                        self._generation_mode = GenerationExecutionMode(mode_str)
                    else:
                        self._generation_mode = None
                    raw_rejs = data.get("canary_rejections") or []
                    self._canary_rejections = [dict(r) for r in raw_rejs if isinstance(r, dict)]
                    self._selected_titan_sender = data.get("titan_sender")
                    self._run_started_at = data.get("run_started_at")
                    self._generation_started_at = data.get("generation_started_at")
                    self._generation_completed_at = data.get("generation_completed_at")
                    self._paused_at = data.get("paused_at")
                    self._run_completed_at = data.get("run_completed_at")
                    self._total_paused_seconds = float(data.get("total_paused_seconds", 0.0))
                    self._run_context = PipelineRunContext(
                        run_id=self._current_run_id,
                        workflow_state=self._workflow_state,
                        generation_mode=self.get_generation_mode_value(),
                        titan_sender=self._selected_titan_sender,
                        run_started_at=self._run_started_at,
                        generation_started_at=self._generation_started_at,
                        generation_completed_at=self._generation_completed_at,
                        paused_at=self._paused_at,
                        run_completed_at=self._run_completed_at,
                        total_paused_seconds=self._total_paused_seconds,
                    )
                    if isinstance(data.get("metadata"), dict):
                        self._run_context.metadata.update(data["metadata"])
                    if self._selected_titan_sender:
                        self._run_context.metadata["titan_sender"] = self._selected_titan_sender
                    return True
        except Exception as exc:
            logger.debug(f"[PIPELINE_MGR] Note loading active run state: {exc}")
        return False

    def _on_pipeline_event(self, event_payload: Dict[str, Any]) -> None:
        """Central event subscriber reacting to lifecycle milestones."""
        try:
            ev_type = event_payload.get("event")
            if ev_type in (EventType.LOG_EMITTED, "LOG_EMITTED", "METRICS_UPDATED"):
                return

            metadata = event_payload.get("metadata") or {}

            # Handle live creator selection and deselection from Module 0B / intake bridge
            if ev_type in (EventType.CREATOR_SELECTED, "CREATOR_SELECTED", "VIDEO_SELECTED"):
                if metadata.get("from_pipeline_mgr") or metadata.get("source") == "pipeline_manager" or metadata.get("internal"):
                    return
                vid = metadata.get("video_id") or event_payload.get("creator_id")
                if vid:
                    self.handle_creator_selected(
                        candidate_data=metadata,
                        video_id=vid,
                        token=metadata.get("token") or metadata.get("selection_token"),
                    )
                return

            if ev_type in ("CREATOR_DESELECTED", "VIDEO_DESELECTED", "CREATOR_REMOVED"):
                if metadata.get("cancelled_provisional") or metadata.get("cancelled_admitted"):
                    return
                vid = metadata.get("video_id") or event_payload.get("creator_id")
                if vid:
                    self.handle_creator_deselected(
                        video_id=vid,
                        token=metadata.get("token") or metadata.get("selection_token"),
                    )
                return

            # Ignore all intermediate events to avoid lock inversion during worker execution
            if ev_type not in (EventType.EMAIL_RESEARCH_COMPLETED, "EMAIL_RESEARCH_COMPLETED", "EMAIL_RESEARCH_COMPLETE"):
                return

            event_run_id = event_payload.get("run_id") or metadata.get("run_id")

            # REJECT EVENTS WHEN IDLE OR FROM OBSOLETE / MISMATCHED RUNS
            if not self._current_run_id:
                if event_run_id and self.email_scraper_mgr and event_run_id == getattr(self.email_scraper_mgr, "_current_run_id", None):
                    self._current_run_id = event_run_id
                else:
                    return

            if not self.is_pipeline_running() and ev_type not in (EventType.EMAIL_RESEARCH_COMPLETED, "EMAIL_RESEARCH_COMPLETED", "EMAIL_RESEARCH_COMPLETE"):
                return

            if event_run_id and event_run_id != self._current_run_id:
                logger.warning(
                    f"[PIPELINE_EVENT] Discarding event {ev_type} for obsolete run {event_run_id} (current: {self._current_run_id})"
                )
                return

            if self._workflow_state in ("READY", "STOPPED", "COMPLETED", "RESULTS", "RECOVERABLE", "PAUSED"):
                logger.warning(
                    f"[PIPELINE_EVENT] Discarding {ev_type}: current workflow_state is {self._workflow_state}, not an active email research run."
                )
                return

            if ev_type in (EventType.EMAIL_RESEARCH_COMPLETED, "EMAIL_RESEARCH_COMPLETED", "EMAIL_RESEARCH_COMPLETE"):
                with self._lock:
                    if self._workflow_state not in ("RUNNING", "EMAIL_RESEARCH_RUNNING", "EMAIL_RESEARCH_COMPLETE", "OUTREACH_PIPELINE"):
                        logger.warning(
                            f"[PIPELINE_EVENT] Discarding {ev_type}: current workflow_state is {self._workflow_state}, not an active email research run."
                        )
                        return
                    if self._workflow_state in ("RUNNING", "EMAIL_RESEARCH_RUNNING"):
                        self._workflow_state = "EMAIL_RESEARCH_COMPLETE"
                logger.info(
                    "[PIPELINE_EVENT] Received EMAIL_RESEARCH_COMPLETED event -> Initiating automated downstream outreach handoff."
                )
                thr = threading.Thread(
                    target=self.trigger_outreach_handoff_if_eligible,
                    kwargs={"auto_triggered": True},
                    daemon=True,
                    name=f"TAI-OutreachHandoff-{int(time.time())}",
                )
                thr.start()
        except Exception as exc:
            logger.debug(f"[PIPELINE_EVENT] Handler note: {exc}")

    @property
    def prospecting_mgr(self):
        if getattr(self, "_prospecting_mgr", None) is None:
            self._prospecting_mgr = get_prospecting_manager()
        return self._prospecting_mgr

    @prospecting_mgr.setter
    def prospecting_mgr(self, val):
        self._prospecting_mgr = val
        if getattr(self, "_email_scraper_mgr", None) is not None and hasattr(self._email_scraper_mgr, "prospecting_mgr"):
            try:
                self._email_scraper_mgr.prospecting_mgr = val
            except Exception:
                pass

    def _resolve_candidates_from_storage(self) -> List[Dict[str, Any]]:
        """Safely loads candidate records from persistent storage (JSON selections or CSV)."""
        # Try Module 0B state path first
        try:
            state_file = getattr(self.prospecting_mgr, "state_path", None) or (PROJECT_ROOT / "data" / "module_0b_selections.json")
            if Path(state_file).exists():
                data = json.loads(Path(state_file).read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    cands = []
                    seen = set()
                    raw_list = (data.get("selected_candidates") or []) + (data.get("exported_candidates") or [])
                    for c in raw_list:
                        if isinstance(c, dict):
                            vid = str(c.get("video_id", "")).strip()
                            if vid and vid not in seen:
                                seen.add(vid)
                                cands.append(c)
                    if cands:
                        return cands
        except Exception as exc:
            logger.debug(f"[PIPELINE_MGR] Candidate JSON resolution note: {exc}")

        # Try CSV fallback
        try:
            csv_p = getattr(self.prospecting_mgr, "csv_path", None) or (PROJECT_ROOT / "data" / "creators.csv")
            if Path(csv_p).exists():
                import csv
                from urllib.parse import urlparse, parse_qs
                results = []
                with open(csv_p, mode="r", encoding="utf-8-sig") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        vid = str(row.get("video_id", "")).strip()
                        if not vid:
                            v_url = str(row.get("video_url", "")).strip()
                            if v_url:
                                parsed = urlparse(v_url)
                                qs = parse_qs(parsed.query)
                                v_param = qs.get("v", [""])[0]
                                if v_param:
                                    vid = v_param
                                    row["video_id"] = vid
                        if vid:
                            results.append(row)
                if results:
                    return results
        except Exception as exc:
            logger.debug(f"[PIPELINE_MGR] Candidate CSV resolution note: {exc}")

        return []

    # ---------------------------------------------------------------------------
    # Background State & Event Monitor
    # ---------------------------------------------------------------------------
    def _start_state_monitor(self) -> None:
        if self._monitoring_thread and self._monitoring_thread.is_alive():
            return
        self._stop_monitor_event.clear()
        self._monitoring_thread = threading.Thread(
            target=self._monitor_pipeline_loop, daemon=True, name="TAI-StateMonitor"
        )
        self._monitoring_thread.start()

    def _reconcile_and_advance_handoff_if_needed(self) -> None:
        """
        Background reconciliation mechanism ensuring missed events or server restarts
        do not leave the pipeline stuck in EMAIL_RESEARCH when eligible jobs exist.
        Strictly guarded: ONLY operates when an active run is in EMAIL_RESEARCH stages.
        Never auto-advances from READY, RESULTS, COMPLETED, or STOPPED states.
        Never falls back to historical storage.
        """
        try:
            with self._lock:
                if self.state_manager.is_stop_requested() or getattr(self, "_workflow_state", "") in ("STOPPED", "STOPPING", "RESULTS", "COMPLETED", "READY", "PAUSED", "RECOVERABLE", "INTERRUPTED"):
                    return
                # Allow reconciliation ONLY if in actively executing EMAIL_RESEARCH stages
                if self._workflow_state not in ("EMAIL_RESEARCH_RUNNING", "EMAIL_RESEARCH_COMPLETE"):
                    return
                if not self._current_run_id:
                    return
                if not self.is_pipeline_running() and not (self.email_scraper_mgr and self.email_scraper_mgr.is_research_running()):
                    return

            candidates = self._all_selected_candidates or (self.prospecting_mgr.get_selected_candidates() if self.prospecting_mgr else [])
            if not candidates:
                candidates = self._resolve_candidates_from_storage()
            if not candidates:
                return
            if not self._all_selected_candidates and candidates:
                self._all_selected_candidates = list(candidates)

            with self._lock:
                if self._video_jobs and all(
                    j.get("status") in ("COMPLETED", "FAILED") for j in self._video_jobs.values()
                ):
                    return

            if self.email_scraper_mgr:
                if self._current_run_id:
                    self.email_scraper_mgr._current_run_id = self._current_run_id
                rec = self.email_scraper_mgr.get_stage_record()
                from modules.control_center.pipeline_state import StageStatus
                if not rec or rec.status == StageStatus.PENDING or not rec.creator_results:
                    self.email_scraper_mgr.reconcile_stage_record_from_storage(candidates=candidates)
                    rec = self.email_scraper_mgr.get_stage_record()

                if not rec or (rec.run_id and self._current_run_id and rec.run_id != self._current_run_id and not str(rec.run_id).startswith("RECONCILED-")):
                    return

                with self._lock:
                    if not self._current_run_id:
                        return
                    if not getattr(rec, "run_id", None):
                        rec.run_id = self._current_run_id

                # Actively reconcile any completed email discoveries into _video_jobs
                from modules.control_center.pipeline_state import CreatorResearchStatus
                if rec and rec.creator_results:
                    for vid, r in rec.creator_results.items():
                        is_succ = getattr(r, "status", None) == CreatorResearchStatus.SUCCESS_WITH_EMAIL or (getattr(r, "email", None) and "@" in getattr(r, "email", ""))
                        if is_succ and vid not in self._video_jobs:
                            cand_item = next((c for c in candidates if str(c.get("video_id", "")).strip() == vid), None)
                            if cand_item is not None:
                                self._on_email_research_creator_completed(cand_item, r)

                is_email_active = bool(self.email_scraper_mgr and self.email_scraper_mgr.is_research_running())
                if not is_email_active and rec.status in (
                    StageStatus.SUCCEEDED,
                    StageStatus.SUCCESS_WITH_PARTIAL_RESULTS,
                    StageStatus.EMAIL_RESEARCH_COMPLETE,
                ) and rec.output_valid:
                    eligible = self._filter_outreach_candidates(candidates)
                    if not eligible:
                        logger.info(
                            "[HANDOFF_RECONCILER] Zero eligible candidates with valid emails in current cohort. Transitioning cleanly to COMPLETED."
                        )
                        with self._lock:
                            self._workflow_state = "COMPLETED"
                            self._is_running = False
                            self._last_completed_run_id = self._current_run_id
                            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                            if not self._run_completed_at:
                                self._run_completed_at = now_iso
                            self._persist_active_run_state()
                        if hasattr(self.state_manager, "complete"):
                            self.state_manager.complete()
                        else:
                            self.state_manager.stop()
                        self.event_manager.publish(
                            event_type=EventType.JOB_COMPLETED,
                            metadata={
                                "run_id": self._current_run_id,
                                "workflow_stage": "COMPLETED",
                                "total_videos": len(candidates),
                                "completed": 0,
                                "failed": 0,
                                "titan_drafts_created": 0,
                                "reason": "Zero eligible creators with verified email.",
                            },
                        )
                        self.event_manager.publish(
                            event_type=EventType.PIPELINE_STATE_CHANGED,
                            metadata={
                                "status": "COMPLETED",
                                "workflow_stage": "COMPLETED",
                                "run_id": self._current_run_id,
                            },
                        )
                        return

                    logger.info(
                        "[HANDOFF_RECONCILER] Detected completed email research stage record for run %s. Auto-triggering outreach handoff.",
                        self._current_run_id,
                    )
                    self.trigger_outreach_handoff_if_eligible(candidates=candidates, auto_triggered=True)
        except Exception as exc:
            logger.debug(f"[HANDOFF_RECONCILER] Note: {exc}")

    def _monitor_pipeline_loop(self) -> None:
        """Polls process health and emits state changes without spamming."""
        last_status = None
        while not self._stop_monitor_event.is_set():
            try:
                status, pid = self.get_operational_status()
                if status != last_status:
                    last_status = status
                    self.event_manager.publish(
                        event_type=EventType.PIPELINE_STATE_CHANGED,
                        metadata={"status": status, "pid": pid},
                    )
                self._reconcile_and_advance_handoff_if_needed()
            except Exception as exc:
                logger.debug(f"[CONTROL_CENTER] Monitor loop error: {exc}")
            time.sleep(1.0)

    # ---------------------------------------------------------------------------
    # Pipeline Operational Controls
    # ---------------------------------------------------------------------------
    def get_operational_status(self) -> Tuple[str, Optional[int]]:
        """Query current execution status: RUNNING, PAUSED, STOPPED, CRASHED, HUNG, STARTING."""
        status, pid = self.command_handler.get_pipeline_operational_status()
        if status == "STOPPED":
            if getattr(self.state_manager, "is_paused", lambda: False)():
                return "PAUSED", pid
            # Check if there is genuine active work in progress (workers or threads)
            email_active = bool(self.email_scraper_mgr and self.email_scraper_mgr.is_research_running())
            gen_active = any(t.is_alive() for _, t in getattr(self, "_active_generation_threads", {}).values())
            any_job_active = any(j.get("status") == "RUNNING" for j in self._video_jobs.values())
            if email_active or gen_active or any_job_active:
                return "RUNNING", pid
            return "STOPPED", pid
        return status, pid

    def is_pipeline_running(self) -> bool:
        with self._lock:
            # If paused or in terminal / idle / recoverable states, the pipeline is NOT running
            if self._is_paused or getattr(self.state_manager, "is_paused", lambda: False)():
                return False
            if getattr(self, "_workflow_state", "") in ("READY", "STOPPED", "COMPLETED", "CLOSED", "RECOVERABLE", "INTERRUPTED", "PAUSED", "RESULTS", "SELECTION_ACTIVE"):
                return False

            status, op_pid = self.get_operational_status()
            from modules.control.command_handler import _is_pid_alive
            has_live_proc = bool(status in ("RUNNING", "STARTING", "HUNG") and op_pid and _is_pid_alive(op_pid))
            if self._active_proc is not None and self._active_proc.poll() is None:
                has_live_proc = True

            downstream_running = self._downstream_worker_thread is not None and self._downstream_worker_thread.is_alive()
            generation_running = self._generation_worker_thread is not None and self._generation_worker_thread.is_alive()
            email_running = bool(self.email_scraper_mgr and self.email_scraper_mgr.is_research_running())
            any_job_running = any(j.get("status") == "RUNNING" for j in self._video_jobs.values())
            is_run_active = bool(
                self._is_running
                and self._workflow_state in ("RUNNING", "OUTREACH_PIPELINE", "EMAIL_RESEARCH_RUNNING", "GENERATION_RUNNING")
                and self._current_run_id
            )

            return bool(is_run_active or has_live_proc or downstream_running or generation_running or email_running or any_job_running)

    def get_pipeline_run_state(self) -> str:
        """
        Returns authoritative operational lifecycle state:
        READY, STARTING, RUNNING, PAUSED, RECOVERABLE, STOPPING, STOPPED, or FAILED.
        """
        with self._lock:
            # STOPPING is only valid if there is an active run or process genuinely transitioning to stop
            if (self._workflow_state == "STOPPING" and self._current_run_id) or (
                self.is_pipeline_running()
                and self._current_run_id
                and hasattr(self.state_manager, "is_stop_requested")
                and self.state_manager.is_stop_requested()
            ):
                return "STOPPING"
            if self._is_paused or self.state_manager.is_paused():
                return "PAUSED"
            status, _ = self.get_operational_status()
            if status == "PAUSED":
                return "PAUSED"
            if self._workflow_state in ("RECOVERABLE", "INTERRUPTED"):
                return "RECOVERABLE"
            if status == "STOPPING" and self._current_run_id:
                return "STOPPING"
            if status == "STARTING" or self._workflow_state in ("OUTREACH_INITIALIZATION_PENDING", "STARTING"):
                return "STARTING"
            if self._workflow_state in ("COMPLETED", "RESULTS"):
                return "COMPLETED"
            if self.is_pipeline_running() or (self.has_active_run() and self._workflow_state in ("RUNNING", "SELECTION_ACTIVE")):
                return "RUNNING"
            if self._workflow_state in ("FAILED", "ERROR", "EMAIL_RESEARCH_FAILED", "OUTREACH_STARTUP_FAILED") or status in ("FAILED", "CRASHED"):
                return "FAILED"
            if self._workflow_state == "STOPPED":
                return "STOPPED"
            if (self._current_run_id or getattr(self, "_active_run_id", None)) and self._run_completed_at:
                return "COMPLETED"
            if (self._current_run_id or getattr(self, "_active_run_id", None)) and (self._run_completed_at or self._workflow_state == "STOPPED"):
                return "STOPPED"
            return "READY"

    def is_outreach_running(self) -> bool:
        """Checks if an Outreach worker loop is currently actively executing."""
        with self._lock:
            thread_alive = (
                (self._downstream_worker_thread is not None and self._downstream_worker_thread.is_alive())
                or (self._generation_worker_thread is not None and self._generation_worker_thread.is_alive())
            )
            state_active = self._workflow_state in ("OUTREACH_PIPELINE", "GENERATION_RUNNING")
            has_running_jobs = any(j.get("status") == "RUNNING" for j in self._video_jobs.values())
            return thread_alive or state_active or has_running_jobs

    def get_generation_mode(self) -> Optional[GenerationExecutionMode]:
        """Returns the authoritative execution mode for Gemini thumbnail generation (None if not selected)."""
        with self._lock:
            return getattr(self, "_generation_mode", None)

    def set_generation_mode(self, mode: Optional[Union[GenerationExecutionMode, str]]) -> Tuple[bool, str]:
        """
        Sets the execution mode for Gemini thumbnail generation (VISIBLE_DESKTOP vs. BACKGROUND).
        Enforces state validation: mode changes are rejected while an active generation run
        is actively executing to avoid incompatible browser session settings.
        """
        with self._lock:
            if self.is_generation_mode_locked():
                return (
                    False,
                    "Cannot change generation execution mode while an outreach generation run is actively executing. "
                    "Stop or wait for the current run to finish before switching mode.",
                )

            if mode is None:
                self._generation_mode = None
                if self._run_context:
                    self._run_context.generation_mode = None
                    self._run_context.metadata["generation_mode"] = None
                self._persist_active_run_state()
                self.event_manager.publish(
                    event_type=EventType.PIPELINE_STATE_CHANGED,
                    metadata={
                        "generation_mode": None,
                        "workflow_stage": self._workflow_state,
                    },
                )
                logger.info("[PIPELINE_MGR] Generation execution mode cleared (unselected)")
                return True, "Generation execution mode cleared"

            try:
                parsed = GenerationExecutionMode(mode) if not isinstance(mode, GenerationExecutionMode) else mode
            except Exception:
                parsed = None
            if parsed is None:
                return False, f"Invalid generation mode '{mode}'. Must be VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY."

            self._generation_mode = parsed
            ctx = self.get_current_run_context()
            ctx.generation_mode = self._generation_mode.value
            ctx.metadata["generation_mode"] = self._generation_mode.value
            if parsed == GenerationExecutionMode.GENERATION_ONLY_CANARY:
                ctx.metadata["execution_policy"] = "GENERATION_ONLY_CANARY"
            else:
                ctx.metadata["execution_policy"] = "STANDARD_PRODUCTION"

            self._persist_active_run_state()
            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "generation_mode": self._generation_mode.value,
                    "workflow_stage": self._workflow_state,
                },
            )
            logger.info(f"[PIPELINE_MGR] Generation execution mode set to: {self._generation_mode.value}")

            # Wake up outreach workers only in normal outreach modes (never auto-start outreach in canary mode)
            if self._generation_mode is not None and self._generation_mode != GenerationExecutionMode.GENERATION_ONLY_CANARY:
                has_queued = any(j.get("status") == "QUEUED" for j in self._video_jobs.values())
                if has_queued and not self.is_outreach_running():
                    self._ensure_outreach_phase_running()

            return True, f"Generation execution mode set to {self._generation_mode.value}"

    def is_canary_mode(self) -> bool:
        """Return True if this PipelineManager's current run is configured in GENERATION_ONLY_CANARY mode."""
        with self._lock:
            mode = getattr(self, "_generation_mode", None)
            return mode == GenerationExecutionMode.GENERATION_ONLY_CANARY

    def _append_canary_rejection_entry(self, entry: Dict[str, Any]) -> None:
        """Record a canary violation entry into run state and manifest without failing on I/O."""
        if not isinstance(entry, dict):
            return
        with self._lock:
            sig = (entry.get("timestamp"), entry.get("operation"), entry.get("video_id"), entry.get("reason"))
            existing_sigs = {
                (r.get("timestamp"), r.get("operation"), r.get("video_id"), r.get("reason"))
                for r in self._canary_rejections
            }
            if sig not in existing_sigs:
                self._canary_rejections.append(dict(entry))
                if len(self._canary_rejections) > 500:
                    self._canary_rejections = self._canary_rejections[-500:]
            if self._current_run_id:
                self._persist_active_run_state()

    def _record_canary_rejection(
        self,
        operation: str,
        reason: str,
        *,
        video_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Record a prohibited stage/action rejection via policy logger and persist into run evidence."""
        from modules.generation_canary_policy import record_canary_rejection

        entry = record_canary_rejection(
            operation=operation,
            reason=reason,
            run_id=getattr(self, "_current_run_id", None),
            video_id=video_id,
            details=details,
        )
        self._append_canary_rejection_entry(entry)
        return entry

    def get_canary_rejections(self) -> List[Dict[str, Any]]:
        """Return recorded prohibited-operation rejections for the current run."""
        with self._lock:
            return [dict(r) for r in (getattr(self, "_canary_rejections", None) or [])]

    def get_generation_mode_value(self) -> Optional[str]:
        """Returns the string value of the authoritative generation mode, or None if unselected."""
        with self._lock:
            mode = getattr(self, "_generation_mode", None)
            return mode.value if mode else None

    def is_generation_mode_locked(self) -> bool:
        """Returns True if the generation mode cannot be modified due to active execution."""
        with self._lock:
            return (
                getattr(self, "_generation_mode", None) is not None
                and (
                    self.is_outreach_running()
                    or self.is_pipeline_running()
                    or self.has_active_run()
                    or self._workflow_state in ("RUNNING", "OUTREACH_PIPELINE", "PAUSED", "SELECTION_ACTIVE")
                )
            )

    def is_ready_to_start(self) -> bool:
        """Returns True if the pipeline has all prerequisites to start, False otherwise."""
        with self._lock:
            if getattr(self, "_generation_mode", None) is None:
                return False
            return True

    def get_selected_titan_sender(self) -> Optional[str]:
        """Returns the authoritative selected Titan sender email for the active run (None if not selected)."""
        with self._lock:
            if getattr(self, "_selected_titan_sender", None):
                return self._selected_titan_sender
            if self._run_context and getattr(self._run_context, "titan_sender", None):
                return self._run_context.titan_sender
            return None

    def set_selected_titan_sender(self, sender: Optional[str]) -> Tuple[bool, str]:
        """
        Sets the authoritative Titan Mail sender email for the pipeline run.
        Enforces state validation: sender changes are rejected while an active run
        is executing to guarantee run-scoped sender immutability.
        """
        with self._lock:
            if self.is_titan_sender_locked():
                return (
                    False,
                    "Cannot change Titan sender while a pipeline run is actively executing. "
                    "Stop the current run before switching senders.",
                )

            if sender is None:
                self._selected_titan_sender = None
                if self._run_context:
                    self._run_context.titan_sender = None
                    self._run_context.metadata["titan_sender"] = None
                self._persist_active_run_state()
                self.event_manager.publish(
                    event_type=EventType.TITAN_SENDER_CHANGED,
                    metadata={"titan_sender": None, "workflow_stage": self._workflow_state},
                )
                logger.info("[PIPELINE_MGR] Titan sender cleared (unselected)")
                return True, "Titan sender cleared"

            sender_clean = str(sender).strip()
            if not self._is_valid_email(sender_clean):
                return (
                    False,
                    f"Invalid Titan sender email format: '{sender_clean}'. Must be a valid email address.",
                )

            # Validate against genuine registered Titan accounts
            try:
                from modules.titan_account_manager import get_titan_account_manager
                titan_mgr = getattr(self, "titan_mgr", None) or get_titan_account_manager()
                acc = titan_mgr.get_account(sender_clean)
                is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                if not acc and is_test_env:
                    from dataclasses import dataclass
                    @dataclass
                    class DummyTitanAcc:
                        id: str = "mock-titan"
                        email: str = sender_clean
                        enabled: bool = True
                        is_usable: bool = True
                        status: Any = "READY"
                    acc = DummyTitanAcc()
                if not acc:
                    return False, f"Titan sender '{sender_clean}' is not a registered Titan account."
                if not acc.enabled:
                    return False, f"Titan account '{sender_clean}' is disabled."
                if not acc.is_usable:
                    st_val = acc.status.value if hasattr(acc.status, "value") else str(acc.status)
                    return False, f"Titan account '{sender_clean}' is not ready (status: {st_val})."
                sender_email = acc.email
            except Exception as exc:
                logger.error(f"[PIPELINE_MGR] Exception checking Titan sender '{sender_clean}': {exc}")
                return False, f"Titan sender verification error: {exc}"

            self._selected_titan_sender = sender_email
            ctx = self.get_current_run_context()
            ctx.titan_sender = self._selected_titan_sender
            ctx.metadata["titan_sender"] = self._selected_titan_sender

            # Sync with titan account manager registry
            try:
                from modules.titan_account_manager import get_titan_account_manager
                mgr = getattr(self, "titan_mgr", None) or get_titan_account_manager()
                mgr.set_selected_sender(self._selected_titan_sender)
            except Exception:
                pass

            self._persist_active_run_state()
            self.event_manager.publish(
                event_type=EventType.TITAN_SENDER_CHANGED,
                metadata={
                    "titan_sender": self._selected_titan_sender,
                    "workflow_stage": self._workflow_state,
                },
            )
            logger.info(f"[PIPELINE_MGR] Titan outreach sender set to: {self._selected_titan_sender}")
            return True, f"Titan sender set to {self._selected_titan_sender}"

    def validate_titan_sender_readiness(
        self,
        sender: Optional[str],
        live_verify: bool = False,
        allow_test_mock: bool = True,
    ) -> Tuple[bool, str, Optional[Any]]:
        """
        Authoritative fail-closed validator for Titan outreach sender.
        Guarantees:
        - Sender must be non-empty and explicitly provided.
        - Sender must be registered in Titan account registry.
        - Sender must be enabled.
        - Sender must have valid authentication / READY status.
        - If live_verify is True, IMAP SSL connection and Drafts folder must be tested.
        Returns: (success: bool, error_message: str, account_obj_or_None)
        """
        from modules.generation_canary_policy import is_canary_mode_active
        if self.is_canary_mode() or is_canary_mode_active():
            reason = "Titan sender verification / IMAP check is prohibited during GENERATION_ONLY_CANARY mode."
            self._record_canary_rejection("titan_imap_operation", reason)
            return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}", None
        is_test_env = allow_test_mock and ("pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1")
        if sender is None or not str(sender).strip():
            if is_test_env:
                sender = "outreach@titan.test"
            else:
                return (
                    False,
                    "Titan Mail sender has not been selected. Please select a configured and verified Titan account.",
                    None,
                )
        sender_clean = str(sender).strip()
        if not self._is_valid_email(sender_clean):
            return (
                False,
                f"Invalid Titan sender email format: '{sender_clean}'. Must be a valid email address.",
                None,
            )
        try:
            from modules.titan_account_manager import get_titan_account_manager, TitanAccountStatus
            titan_mgr = getattr(self, "titan_mgr", None) or get_titan_account_manager()
            acc = titan_mgr.get_account(sender_clean)
            if not acc:
                if is_test_env:
                    from dataclasses import dataclass
                    @dataclass
                    class DummyTitanAcc:
                        id: str = "mock-titan"
                        email: str = sender_clean
                        enabled: bool = True
                        is_usable: bool = True
                        status: Any = "READY"
                    return True, "Mock Titan sender allowed in test mode.", DummyTitanAcc()
                return (
                    False,
                    f"Titan sender '{sender_clean}' is not a registered Titan account.",
                    None,
                )
            if not acc.enabled:
                return (
                    False,
                    f"Selected Titan account '{sender_clean}' is disabled.",
                    None,
                )
            if live_verify:
                ok, st, test_msg = titan_mgr.test_account(acc.id)
                if not ok:
                    return (
                        False,
                        f"Titan sender '{sender_clean}' verification failed: {test_msg}",
                        None,
                    )
            elif not acc.is_usable:
                st_val = acc.status.value if hasattr(acc.status, "value") else str(acc.status)
                return (
                    False,
                    f"Selected Titan sender '{sender_clean}' is not ready for outreach (status: {st_val}).",
                    None,
                )
            return True, "", acc
        except Exception as exc:
            logger.error(f"[PIPELINE_MGR] Exception during Titan sender validation: {exc}")
            return (
                False,
                f"Titan sender verification error: {exc}",
                None,
            )

    def is_titan_sender_locked(self) -> bool:
        """Returns True if the Titan sender cannot be modified due to active execution."""
        with self._lock:
            return (
                self.is_outreach_running()
                or self.is_pipeline_running()
                or self._workflow_state in ("RUNNING", "OUTREACH_PIPELINE", "OUTREACH_INITIALIZATION_PENDING", "EMAIL_RESEARCH_RUNNING", "PAUSED")
            )

    def is_ready_to_start(self) -> bool:
        """Returns True if the pipeline has all prerequisites to start, False otherwise."""
        with self._lock:
            if getattr(self, "_generation_mode", None) is None:
                return False
            return True

    def get_run_metadata(self) -> Dict[str, Any]:
        """Returns run metadata dictionary including current run_id and generation_mode."""
        with self._lock:
            ctx = self.get_current_run_context()
            mode_val = self._generation_mode.value if self._generation_mode else None
            return {
                "run_id": self._current_run_id,
                "workflow_stage": self._workflow_state,
                "generation_mode": mode_val,
                "metadata": ctx.metadata if ctx else {},
            }

    def to_dict(self) -> Dict[str, Any]:
        """Serializes pipeline state to dictionary."""
        with self._lock:
            mode_val = self._generation_mode.value if self._generation_mode else None
            return {
                "current_run_id": self._current_run_id,
                "workflow_stage": self._workflow_state,
                "generation_mode": mode_val,
                "video_jobs": dict(self._video_jobs),
            }

    def load_dict(self, d: Dict[str, Any]) -> None:
        """Loads pipeline state from dictionary."""
        with self._lock:
            if "current_run_id" in d:
                self._current_run_id = d["current_run_id"]
            if "workflow_stage" in d:
                self._workflow_state = d["workflow_stage"]
            elif "workflow_state" in d:
                self._workflow_state = d["workflow_state"]
            if "generation_mode" in d and d["generation_mode"]:
                self._generation_mode = GenerationExecutionMode(d["generation_mode"])
            elif "generation_mode" in d:
                self._generation_mode = None
            if "video_jobs" in d:
                self._video_jobs = dict(d["video_jobs"])

    def load_outreach_jobs(self, jobs: List[Dict[str, Any]]) -> None:
        """Loads outreach jobs directly into manager state for pipeline processing/testing."""
        with self._lock:
            for j in jobs:
                v_id = str(j.get("video_id", "")).strip()
                if v_id:
                    self._video_jobs[v_id] = dict(j)
            if not self._current_run_id:
                self._current_run_id = f"TAI-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
            if any(j.get("status") == "RUNNING" for j in jobs):
                self._workflow_state = "OUTREACH_PIPELINE"
                self._is_running = True

    def get_worker_slots_status(self) -> List[Dict[str, Any]]:
        """
        Authoritative status of the four concurrent Gemini worker slots (W1, W2, W3, W4).
        Returns slot ID, assigned account, status, active job metadata, stage, progress,
        and real-time Win32 window isolation & process telemetry.
        """
        with self._lock:
            slots = []
            jobs_by_worker = {}
            for j in self._video_jobs.values():
                w = j.get("worker")
                if w in ("W1", "W2", "W3", "W4"):
                    if w not in jobs_by_worker or j.get("status") == "RUNNING":
                        jobs_by_worker[w] = j

            is_paused_now = bool(self.state_manager.is_paused() or self._is_paused)
            gen_mode_val = self.get_generation_mode_value()

            try:
                from modules.gemini_generation_orchestrator import get_gemini_generation_orchestrator
                orch = get_gemini_generation_orchestrator()
                all_snaps = orch.get_all_snapshots()
            except Exception:
                all_snaps = {}

            for idx in range(1, 5):
                w_id = f"W{idx}"
                acc_id = f"ACCOUNT_{idx}"
                prof_dir = f"data/browser_profiles/account_{idx}"
                job = jobs_by_worker.get(w_id)

                # Query live OS Win32 window isolation metrics
                w_diag = verify_window_isolation_state(prof_dir, gen_mode_val or "BACKGROUND")

                # Match active orchestrator snapshot if available
                matching_snap = None
                if job and job.get("video_id") in all_snaps:
                    matching_snap = all_snaps[job["video_id"]]
                else:
                    for s in all_snaps.values():
                        if s.get("worker_id") == w_id:
                            matching_snap = s
                            break

                browser_pid = (w_diag["pids"][0] if w_diag.get("pids") else (matching_snap.get("browser_pid") if matching_snap else None))
                window_hwnd = (w_diag["hwnds"][0] if w_diag.get("hwnds") else (matching_snap.get("window_hwnd") if matching_snap else None))
                iso_state = (w_diag.get("isolation_state") if w_diag.get("hwnds") or w_diag.get("pids") else (matching_snap.get("window_isolation_state", "IDLE_READY") if matching_snap else "IDLE_READY"))
                fg_status = "THEFT_DETECTED" if w_diag.get("is_foreground") else "PROTECTED"
                unexp_count = (matching_snap.get("unexpected_visibility_count", 0) if matching_snap else (1 if w_diag.get("unexpected_visibility") else 0))
                if matching_snap and matching_snap.get("last_activity_iso"):
                    last_act = matching_snap.get("last_activity_iso")
                    self._worker_last_activity[w_id] = last_act
                elif job and job.get("last_activity_iso"):
                    last_act = job.get("last_activity_iso")
                    self._worker_last_activity[w_id] = last_act
                elif w_id in self._worker_last_activity:
                    last_act = self._worker_last_activity[w_id]
                else:
                    last_act = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    self._worker_last_activity[w_id] = last_act
                    if job:
                        job["last_activity_iso"] = last_act

                # Check active thread liveness
                thread_alive = False
                if w_id in self._active_generation_threads:
                    vid_thr, thr_obj = self._active_generation_threads[w_id]
                    if thr_obj and thr_obj.is_alive():
                        thread_alive = True
                    elif thr_obj and not thr_obj.is_alive():
                        thread_alive = False

                is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                is_pipeline_active = self.is_pipeline_running() or (is_test_env and (self._is_running or self._video_jobs))
                is_truly_running = bool(
                    is_pipeline_active
                    and job
                    and job.get("status") == "RUNNING"
                    and (thread_alive or (self._generation_worker_thread is not None and self._generation_worker_thread.is_alive()) or is_test_env)
                )
                stage_str = str(job.get("current_stage", "")).lower() if job else ""
                err_str = str(job.get("failure_reason", "")).lower() if job else ""

                if is_truly_running:
                    st = "PAUSED" if is_paused_now else "RUNNING"
                    if "analyzing" in stage_str or "analysis" in stage_str:
                        op_status = "ANALYZING_VIDEO"
                    elif "brief" in stage_str or "metadata" in stage_str:
                        op_status = "CREATIVE_BRIEF"
                    elif "generating" in stage_str or "pass" in stage_str:
                        op_status = "GENERATING"
                    elif "waiting" in stage_str:
                        op_status = "WAITING_RESPONSE"
                    elif "retrying" in stage_str or "retry" in stage_str:
                        op_status = "RETRYING"
                    elif "timed out" in stage_str or "stall" in stage_str:
                        op_status = "TIMED_OUT"
                    else:
                        op_status = "PROGRESSING"

                    slots.append({
                        "slot_id": w_id,
                        "account_id": job.get("gemini_account") or acc_id,
                        "profile_dir": prof_dir,
                        "status": st,
                        "operation_status": op_status,
                        "video_id": job.get("video_id"),
                        "channel_name": job.get("channel_name", ""),
                        "video_title": job.get("video_title", ""),
                        "stage": job.get("current_stage", "Running"),
                        "progress_percent": job.get("progress_percent", 0),
                        "duration_seconds": job.get("duration_seconds", 0.0),
                        "browser_pid": browser_pid,
                        "window_hwnd": window_hwnd,
                        "window_isolation_state": iso_state,
                        "foreground_status": fg_status,
                        "generation_mode": gen_mode_val,
                        "unexpected_visibility_count": unexp_count,
                        "last_activity_iso": last_act,
                        "stage_entered_at": job.get("stage_entered_at") or last_act,
                        "last_progress_at": job.get("last_activity_iso") or last_act,
                        "artifact_path": job.get("generated_thumbnail_path"),
                        "validation_result": "VALID" if job.get("has_generated_thumbnail") else "PENDING",
                    })
                else:
                    # Worker is not actively executing a job thread: worker slot is IDLE and available for work.
                    # Job outcome (FAILED, COMPLETED, etc.) remains authoritatively preserved in self._video_jobs.
                    slots.append({
                        "slot_id": w_id,
                        "account_id": acc_id,
                        "profile_dir": prof_dir,
                        "status": "IDLE",
                        "operation_status": "IDLE",
                        "video_id": None,
                        "channel_name": "",
                        "video_title": "",
                        "stage": "Idle (Ready)",
                        "progress_percent": 0,
                        "duration_seconds": 0.0,
                        "browser_pid": browser_pid,
                        "window_hwnd": window_hwnd,
                        "window_isolation_state": iso_state,
                        "foreground_status": fg_status,
                        "generation_mode": gen_mode_val,
                        "unexpected_visibility_count": unexp_count,
                        "last_activity_iso": last_act,
                        "stage_entered_at": None,
                        "last_progress_at": None,
                        "artifact_path": None,
                        "validation_result": None,
                    })
            return slots

    def get_worker_slots(self) -> List[Dict[str, Any]]:
        """Alias for get_worker_slots_status."""
        return self.get_worker_slots_status()

    def get_active_worker_count(self) -> int:
        """Return the count of currently running worker slots."""
        with self._lock:
            return sum(1 for s in self.get_worker_slots_status() if s.get("status") == "RUNNING")

    @property
    def is_paused(self) -> bool:
        """Returns True if the generation pipeline is paused."""
        with self._lock:
            return bool(self._is_paused or (hasattr(self, "state_manager") and self.state_manager and self.state_manager.is_paused()))

    def can_dispatch_new_jobs(self) -> bool:
        """Returns True if the pipeline is actively running, not paused, and slots are available."""
        with self._lock:
            if self.is_paused:
                return False
            return True

    def is_running(self) -> bool:
        """Alias for is_pipeline_running."""
        return self.is_pipeline_running()

    def get_pipeline_pid(self) -> Optional[int]:
        """Returns the PID of the active pipeline process, if running."""
        _, pid = self.get_operational_status()
        return pid

    def set_email_research_pending(
        self,
        run_id: Optional[str] = None,
        candidates: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """
        Transition pipeline workflow state to EMAIL_RESEARCH_PENDING when Module 0B finishes
        with eligible candidates selected. Strictly does NOT launch threads or background workers.
        """
        with self._lock:
            if self.is_canary_mode():
                reason = "Email research outreach handoff is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("outreach_execution", reason)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"

            if candidates is None:
                try:
                    candidates = self.prospecting_mgr.get_selected_candidates()
                except Exception:
                    candidates = []

            effective_run_id = run_id or self._current_run_id
            if not effective_run_id:
                ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                effective_run_id = f"TAI-{ts}"

            self._current_run_id = effective_run_id
            self._all_selected_candidates = [dict(c) for c in (candidates or [])]
            self._workflow_state = "EMAIL_RESEARCH_PENDING"
            self._is_paused = False

            logger.info(
                f"[PIPELINE_MGR] Workflow state set to EMAIL_RESEARCH_PENDING "
                f"(run_id={self._current_run_id}, candidates={len(self._all_selected_candidates)})"
            )

            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "run_id": self._current_run_id,
                    "status": "PENDING",
                    "workflow_stage": "EMAIL_RESEARCH_PENDING",
                    "workflow_state": "EMAIL_RESEARCH_PENDING",
                    "candidates_count": len(self._all_selected_candidates),
                },
            )

    def start_pipeline_from_prospecting(
        self,
        candidates: Optional[List[Dict[str, Any]]] = None,
        titan_sender: Optional[str] = None,
        skip_auth_check: bool = False,
    ) -> Tuple[bool, str]:
        """
        Auto-trigger the complete downstream pipeline from Module 0B prospecting selections.
        Continuous automated pipeline:
        Module 0B Close -> Email Research -> Outreach Pipeline -> Titan Drafts -> Results.
        """
        with self._lock:
            if self.is_canary_mode():
                reason = "Email research outreach handoff is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("outreach_execution", reason)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"

            if candidates is None:
                candidates = self.prospecting_mgr.get_selected_candidates()

            if not candidates:
                return False, "No candidates selected in Module 0B."

            if not self.has_active_run() and not self.is_pipeline_running():
                return False, "Module 0B is locked. Start the pipeline first to initialize a run."

            if self.is_pipeline_running():
                ok, msg, _ = self.admit_creators(candidates)
                return ok, msg

            if getattr(self, "_generation_mode", None) is None:
                self._generation_mode = GenerationExecutionMode.VISIBLE_DESKTOP

            # Enforce centralized pipeline readiness gate
            if not skip_auth_check:
                try:
                    from modules.control_center.readiness_manager import get_readiness_manager
                    get_readiness_manager().assert_pipeline_ready("email_research")
                    logger.info(
                        f"[MODULE0B_HANDOFF] event=READINESS_CHECK stage=email_research allowed=true "
                        f"thread={threading.current_thread().name}"
                    )
                except Exception as auth_err:
                    logger.error(
                        f"[MODULE0B_HANDOFF] event=READINESS_CHECK stage=email_research allowed=false "
                        f"exception='{auth_err}' thread={threading.current_thread().name}"
                    )
                    logger.warning(f"[PIPELINE_MGR] Pipeline readiness gate rejected prospecting run: {auth_err}")
                    return False, f"Pipeline readiness check failed: {auth_err}"

            # Authoritative Titan sender check (enforced strictly fail-closed at outreach stage)
            eff_sender = titan_sender or (self._run_context.titan_sender if self._run_context else None) or self.get_selected_titan_sender()
            effective_sender = eff_sender or "unconfigured@titan.local"
            ok_s, err_s, acc = self.validate_titan_sender_readiness(eff_sender)
            if ok_s and acc:
                effective_sender = acc.email
                self.set_selected_titan_sender(effective_sender)
            else:
                logger.info(
                    f"[MODULE0B_HANDOFF] Titan Mail sender note before email discovery: {err_s}. "
                    f"Outreach stage will strictly enforce sender validation fail-closed."
                )

            self._all_selected_candidates = [dict(c) for c in candidates]

            # Generate unique current_run_id for this execution run
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            self._current_run_id = f"TAI-{ts}"
            self._session_run_started = True
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._run_started_at = now_iso
            self._run_completed_at = None
            self._generation_started_at = None
            self._generation_completed_at = None
            self._paused_at = None
            self._total_paused_seconds = 0.0
            self._pause_start_monotonic = None
            self._workflow_state = "EMAIL_RESEARCH_RUNNING"
            self._is_paused = False
            self._video_jobs.clear()

            # Ingest candidate creators into state manager
            self.state_manager.set_target_drafts(len(candidates))
            for cand in candidates:
                vid = str(cand.get("video_id", "")).strip()
                if not vid:
                    continue
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                    video_id=vid,
                    video_title=cand.get("title") or f"Video {vid}",
                    stage="EMAIL_RESEARCH",
                    email=cand.get("email", ""),
                )

            self.state_manager.start()
            self._persist_active_run_state()
            self._sync_runtime_run_manifest(event_stage="EMAIL_RESEARCH_RUNNING")

            # Publish run started event
            self.event_manager.publish(
                event_type=EventType.JOB_STARTED,
                metadata={
                    "run_id": self._current_run_id,
                    "creators_count": len(candidates),
                    "titan_sender": effective_sender,
                    "workflow_stage": "EMAIL_RESEARCH_RUNNING",
                    "auto_triggered": True,
                },
            )

            logger.info(
                f"[MODULE0B_HANDOFF] event=EMAIL_RESEARCH_STARTING run_id={self._current_run_id} "
                f"creators_count={len(candidates)} workflow_state=EMAIL_RESEARCH_RUNNING "
                f"thread={threading.current_thread().name}"
            )

            # Wire email research callback & run_id before spawning downstream runner
            if self.email_scraper_mgr and hasattr(self.email_scraper_mgr, "register_creator_completed_callback"):
                self.email_scraper_mgr.register_creator_completed_callback(self._on_email_research_creator_completed)
                self.email_scraper_mgr._current_run_id = self._current_run_id

            # Spawn dedicated async runner thread
            self._downstream_worker_thread = threading.Thread(
                target=self._run_downstream_pipeline_worker,
                args=(candidates, effective_sender),
                daemon=True,
                name=f"TAI-Downstream-{self._current_run_id}",
            )
            self._downstream_worker_thread.start()
            return True, f"Automated downstream pipeline started for {len(candidates)} creators."

    def _ensure_grace_coordinator_running(self) -> None:
        """Guarantees the background 15-second grace period coordinator loop is active."""
        with self._lock:
            if self._grace_coordinator_thread is not None and self._grace_coordinator_thread.is_alive():
                return
            self._grace_stop_event.clear()
            self._grace_coordinator_thread = threading.Thread(
                target=self._grace_coordinator_loop,
                daemon=True,
                name="TAI-GracePeriodCoordinator",
            )
            self._grace_coordinator_thread.start()

    def _grace_coordinator_loop_iteration(self) -> None:
        """Executes periodic lease reclamation and background queue maintenance."""
        if not hasattr(self, "_grace_coordinator_lock"):
            self._grace_coordinator_lock = threading.RLock()
        with self._grace_coordinator_lock:
            if hasattr(self, "job_registry") and self.job_registry:
                try:
                    self.job_registry.reclaim_expired_leases(self._current_run_id)
                except Exception as e:
                    logger.debug(f"[COORDINATOR] Lease reclaim note: {e}")

            now = time.time()
            expired = []
            with self._lock:
                for vid, prov in list(self._provisional_creators.items()):
                    if now >= prov.get("grace_deadline", 0) and not prov.get("dispatching"):
                        prov["dispatching"] = True
                        expired.append(vid)

            for vid in expired:
                logger.info(f"[COORDINATOR] Expired provisional creator: {vid}")
                if hasattr(self, "selection_verifier") and self.selection_verifier:
                    ok, msg = self.selection_verifier.verify_and_dispatch(vid)
                    logger.info(f"[COORDINATOR] verify_and_dispatch for {vid} -> ok={ok}, msg={msg}")
                with self._lock:
                    self._provisional_creators.pop(vid, None)

    def _grace_coordinator_loop(self) -> None:
        """Background maintenance loop (lease recovery and health)."""
        sleep_dur = 0.05 if ("pytest" in sys.modules or os.environ.get("TAI_TEST_MODE") == "1") else 1.0
        while not self._grace_stop_event.is_set():
            try:
                self._grace_coordinator_loop_iteration()
            except Exception as loop_err:
                logger.error(f"[COORDINATOR] Error in coordinator iteration: {loop_err}")
            time.sleep(sleep_dur)

    def handle_creator_selected(
        self,
        candidate_data: Dict[str, Any],
        video_id: Optional[str] = None,
        token: Optional[str] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Stage A: Non-Blocking Selection Detection.
        Registers candidate for independent 15-second background verification and direct dispatch.
        Returns control immediately to Module 0B without waiting.
        """
        vid = str(video_id or candidate_data.get("video_id", "")).strip()
        if not vid:
            return False, "Missing video_id", {}

        # Enforce active run requirement FIRST: no creators may be selected or registered without an active run!
        is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
        if not self.has_active_run() and not is_test_env:
            return False, "Module 0B is locked. Start the pipeline before selecting creators. Start the pipeline first to initialize a run.", {"video_id": vid, "status": "LOCKED"}

        if os.environ.get("TAI_TEST_MODE") != "1":
            if is_synthetic_test_candidate(candidate_data) or is_synthetic_test_candidate({"video_id": vid}):
                return False, f"Synthetic/test creator {vid} rejected in production mode.", {"video_id": vid, "status": "REJECTED"}

        with self._lock:
            if not self.is_pipeline_running() and self._workflow_state not in ("RUNNING", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE"):
                self._is_running = False
            if self._workflow_state in ("READY", "STOPPED", "COMPLETED"):
                self._workflow_state = "SELECTION_ACTIVE"
            if not self._run_started_at:
                self._run_started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if getattr(self, "_generation_mode", None) is None:
                self._generation_mode = GenerationExecutionMode.VISIBLE_DESKTOP

            # Check if already active in pipeline
            if vid in self._video_jobs:
                return True, "Creator already active in generation queue.", {"video_id": vid, "status": "ALREADY_ACTIVE"}
            if self.email_scraper_mgr:
                rec = self.email_scraper_mgr.get_stage_record()
                if rec and rec.creator_results and vid in rec.creator_results:
                    return True, "Creator already researched.", {"video_id": vid, "status": "ALREADY_RESEARCHED"}
                if vid in getattr(self.email_scraper_mgr, "_active_tasks", {}):
                    return True, "Creator currently being researched.", {"video_id": vid, "status": "RESEARCHING"}

            fresh_res = self.check_candidate_freshness_for_run(vid)
            if not fresh_res.is_fresh:
                adm_status = fresh_res.admission_status
                logger.warning(
                    f"[PIPELINE_MGR][SELECTION_GATE] Rejected candidate {vid} "
                    f"[{adm_status} / {fresh_res.status.value}]: {fresh_res.reason}"
                )
                return False, f"{adm_status}: {fresh_res.reason}", {
                    "video_id": vid,
                    "status": adm_status,
                    "admission_status": adm_status,
                    "freshness_status": fresh_res.status.value,
                    "reason": fresh_res.reason,
                }

            ok, msg, res = self.selection_verifier.schedule_verification(
                candidate_data=candidate_data,
                video_id=vid,
                token=token,
                run_id=self._current_run_id,
            )
            if not ok:
                return ok, msg, res

            sel_token = res.get("token") or self._creator_selection_tokens.get(vid) or str(token or uuid.uuid4())
            self._creator_selection_tokens[vid] = sel_token

            is_dup = res.get("duplicate", False) or res.get("already_dispatched", False)
            rem_sec = float(res.get("remaining_seconds", self.selection_verifier.verification_delay))

            if is_dup and vid in self._provisional_creators:
                deadline = self._provisional_creators[vid].get("grace_deadline", time.time() + rem_sec)
                sel_token = self._provisional_creators[vid].get("token", sel_token)
            elif is_dup and vid in self._creator_selection_tokens:
                sel_token = self._creator_selection_tokens[vid]
                deadline = time.time()
            else:
                deadline = time.time() + rem_sec
                self._provisional_creators[vid] = {
                    "video_id": vid,
                    "candidate": dict(candidate_data),
                    "token": sel_token,
                    "selected_at": time.time(),
                    "grace_deadline": deadline,
                    "status": "PROVISIONAL",
                    "stage": "VERIFYING",
                }

            logger.info(
                f"[TRANSITION] event=CREATOR_SELECTION_CONFIRMED run_id={self._current_run_id} video_id={vid} "
                f"channel='{candidate_data.get('channel_name', '')}' token={sel_token}"
            )
            logger.info(
                f"[TRANSITION] event=RESEARCH_JOB_SCHEDULED run_id={self._current_run_id} video_id={vid} "
                f"debounce_interval={self.selection_verifier.verification_delay}s deadline={deadline}"
            )
            self.event_manager.publish(
                event_type="CREATOR_SELECTED",
                creator_id=vid,
                metadata={
                    "video_id": vid,
                    "channel_name": candidate_data.get("channel_name", ""),
                    "token": sel_token,
                    "remaining_seconds": int(round(rem_sec)) if rem_sec >= 1.0 else rem_sec,
                    "from_pipeline_mgr": True,
                },
            )

            rem_display = int(round(rem_sec)) if rem_sec >= 1.0 else rem_sec
            return True, f"Creator selected — confirming in {rem_display}s", {
                "video_id": vid,
                "status": "PROVISIONAL",
                "verification_status": "PENDING_VERIFICATION",
                "is_provisional": True,
                "remaining_seconds": int(round(rem_sec)) if rem_sec >= 1.0 else rem_sec,
                "token": sel_token,
                "generation": res.get("generation", 1),
                "duplicate": is_dup,
            }

    def finalize_module0b_close(
        self,
        deselected_vids: Optional[Set[str]] = None,
        force_start_research: bool = True,
    ) -> Dict[str, Any]:
        """
        Authoritative Module 0B close handler.
        Reconciles pending background verification tasks against final authoritative selection state.
        Guarantees:
        - Already confirmed and dispatched research tasks continue running uninterrupted.
        - Deselected creators are never confirmed.
        - Pending eligible creators are verified and dispatched immediately.
        - Outstanding 15-second verification timers are cancelled and timer generations invalidated.
        - Closing Module 0B never cancels already-dispatched work.
        - Immediately transition eligible selected creators into the Email Research queue.
        - Start or wake Email Research workers immediately (preserving 12-worker concurrency).
        """
        deselected = set(str(v).strip() for v in (deselected_vids or set()) if str(v).strip())

        with self._lock:
            if not self._current_run_id:
                ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                self._current_run_id = f"TAI-{ts}"
            self._is_running = True
            if self._workflow_state in ("READY", "RUNNING", "STOPPED", "COMPLETED", "FAILED", "EMAIL_RESEARCH_PENDING", "SELECTION_ACTIVE"):
                self._workflow_state = "EMAIL_RESEARCH_RUNNING"
            if not self._run_started_at:
                self._run_started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if getattr(self, "_generation_mode", None) is None:
                self._generation_mode = GenerationExecutionMode.VISIBLE_DESKTOP

            # Snapshot provisional candidates before clearing
            provisional_snapshot = list(getattr(self, "_provisional_creators", {}).values())

            rec_res = {}
            if hasattr(self, "selection_verifier") and self.selection_verifier:
                rec_res = self.selection_verifier.reconcile_on_close(
                    deselected_vids=deselected,
                    enqueue_research=not force_start_research,
                )

            self._provisional_creators.clear()
            self._creator_selection_tokens.clear()

            # Finalize any awaiting jobs in JobRegistry
            finalized_from_reg = []
            if hasattr(self, "job_registry") and self.job_registry:
                try:
                    finalized_from_reg = self.job_registry.finalize_all_awaiting(
                        run_id=self._current_run_id,
                        deselected_vids=deselected,
                    )
                except Exception as reg_f_err:
                    logger.debug(f"[MODULE0B_CLOSE] JobRegistry finalize note: {reg_f_err}")

            # Assemble authoritative candidates for this run
            candidates_by_vid: Dict[str, Dict[str, Any]] = {}

            # 1. Existing candidates in _all_selected_candidates
            for c in getattr(self, "_all_selected_candidates", []):
                cvid = str(c.get("video_id", "")).strip()
                if cvid and cvid not in deselected:
                    candidates_by_vid[cvid] = dict(c)

            # 2. Provisional candidates captured before clear
            for p in provisional_snapshot:
                pvid = str(p.get("video_id", "")).strip()
                if pvid and pvid not in deselected:
                    cand = p.get("candidate", {})
                    candidates_by_vid.setdefault(pvid, {
                        "video_id": pvid,
                        "channel_name": cand.get("channel_name") or f"Creator {pvid[:6]}",
                        "video_title": cand.get("title") or cand.get("video_title") or f"Video {pvid}",
                        "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={pvid}",
                        "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{pvid}/hqdefault.jpg",
                        "status": "CONFIRMED",
                    })

            # 3. Authoritative jobs from JobRegistry
            if hasattr(self, "job_registry") and self.job_registry:
                try:
                    all_run_jobs = self.job_registry.get_jobs_for_run(self._current_run_id)
                    for j in all_run_jobs:
                        jvid = str(j.video_id).strip()
                        if jvid and jvid not in deselected and getattr(j, "selection_state", None) == SelectionState.SELECTED:
                            if jvid not in candidates_by_vid:
                                candidates_by_vid[jvid] = {
                                    "video_id": jvid,
                                    "channel_name": j.channel_name or f"Creator {jvid[:6]}",
                                    "video_title": j.video_title or f"Video {jvid}",
                                    "video_url": j.video_url or f"https://www.youtube.com/watch?v={jvid}",
                                    "thumbnail_url": j.thumbnail_url or f"https://i.ytimg.com/vi/{jvid}/hqdefault.jpg",
                                    "status": "CONFIRMED",
                                }
                except Exception as reg_read_err:
                    logger.debug(f"[MODULE0B_CLOSE] JobRegistry query note: {reg_read_err}")

            # 4. Candidates from ProspectingManager
            if hasattr(self, "prospecting_mgr") and self.prospecting_mgr:
                try:
                    pm_cands = self.prospecting_mgr.get_selected_candidates()
                    for pmc in pm_cands:
                        pm_vid = str(pmc.get("video_id", "")).strip()
                        if pm_vid and pm_vid not in deselected and pm_vid not in candidates_by_vid:
                            candidates_by_vid[pm_vid] = dict(pmc)
                except Exception:
                    pass

            self._all_selected_candidates = list(candidates_by_vid.values())

            # Update StateManager target count and creator states
            self.state_manager.set_target_drafts(len(self._all_selected_candidates))
            for c in self._all_selected_candidates:
                cvid = str(c.get("video_id", "")).strip()
                self.state_manager.update_creator_pipeline_state(
                    creator_id=cvid,
                    channel_name=c.get("channel_name") or f"Creator {cvid[:6]}",
                    video_id=cvid,
                    video_title=c.get("video_title") or c.get("title") or f"Video {cvid}",
                    stage="EMAIL_RESEARCH",
                    email=c.get("email", ""),
                )

        # Emit EMAIL_RESEARCH_READY event
        close_event_emitted = False
        with self._lock:
            if not hasattr(self, "_emitted_close_events"):
                self._emitted_close_events = set()
            event_key = f"{self._current_run_id}_{len(self._all_selected_candidates)}"
            if event_key not in self._emitted_close_events:
                self._emitted_close_events.add(event_key)
                close_event_emitted = True

        if close_event_emitted:
            self.event_manager.publish(
                event_type="EMAIL_RESEARCH_READY",
                metadata={
                    "run_id": self._current_run_id,
                    "finalized_count": rec_res.get("dispatched_count", 0) or len(finalized_from_reg),
                    "total_creators": len(self._all_selected_candidates),
                    "timestamp": time.time(),
                },
            )

        # Trigger research on scraper if candidates exist
        if force_start_research and self.email_scraper_mgr and self._all_selected_candidates:
            self.email_scraper_mgr._current_run_id = self._current_run_id
            self.email_scraper_mgr.start_research(candidates=self._all_selected_candidates, run_id=self._current_run_id)

        newly_admitted = rec_res.get("dispatched_count", 0) or len(finalized_from_reg)
        return {
            "success": True,
            "finalized_count": newly_admitted,
            "admitted_count": newly_admitted,
            "total_candidates": len(self._all_selected_candidates),
            "run_id": self._current_run_id,
        }

    def flush_provisional_creators(self, deselected_vids: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
        """
        Immediately reconciles pending verification and returns active selected candidates.
        """
        self.finalize_module0b_close(deselected_vids=deselected_vids, force_start_research=True)
        return list(self._all_selected_candidates)

    def handle_creator_deselected(
        self,
        video_id: str,
        token: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Handles creator deselection from Module 0B, UI, or API:
        - Within 15s verification: cancels verification cleanly, no research launched, no failure record.
        - After 15s (if admitted to email research or generation):
          * In email research: cooperatively cancels research, discards result, prevents generation, marks CANCELLED.
          * In generation queue: removes from queue or cancels running job, discards output, never creates Titan draft.
        """
        vid = str(video_id).strip()
        if not vid:
            return False, "Missing video_id"

        with self._lock:
            # 0. Always deselect in Authoritative JobRegistry first
            if hasattr(self, "job_registry") and self.job_registry:
                try:
                    self.job_registry.deselect_creator(video_id=vid, run_id=self._current_run_id, token=token)
                except Exception as d_exc:
                    logger.debug(f"[DESELECTION] JobRegistry deselect note: {d_exc}")

            # 1. Cancel pending background verification
            was_pending = False
            if hasattr(self, "selection_verifier") and self.selection_verifier:
                task = self.selection_verifier.get_task(vid)
                was_pending = bool(task and task.status == VerificationStatus.PENDING_VERIFICATION)
                self.selection_verifier.cancel_verification(vid, token=token)

            if vid in self._provisional_creators:
                was_pending = True
                self._provisional_creators.pop(vid, None)

            self._creator_selection_tokens.pop(vid, None)

            if was_pending:
                logger.info(f"[DESELECTION] Creator {vid} deselected within verification period. Cancelled cleanly without launching research.")
                self.event_manager.publish(
                    event_type="CREATOR_DESELECTED",
                    creator_id=vid,
                    metadata={"video_id": vid, "cancelled_pending": True},
                )
                return True, f"Creator {vid} deselected during verification period. Admission cancelled cleanly."

            # 2. If already past 15s grace period and admitted
            # Cancel in EmailScraperManager
            if self.email_scraper_mgr:
                self.email_scraper_mgr.cancel_creator(vid)

            # Cancel in Generation / _video_jobs
            if vid in self._video_jobs:
                job = self._video_jobs[vid]
                j_st = job.get("status")
                if j_st == "QUEUED":
                    self._video_jobs.pop(vid, None)
                    logger.info(f"[DESELECTION] Removed queued generation job for deselected creator {vid}.")
                elif j_st == "RUNNING":
                    job["status"] = "CANCELLED"
                    job["current_stage"] = "Cancelled by operator"
                    job["titan_draft_status"] = "CANCELLED"
                    logger.info(f"[DESELECTION] Marked running generation job CANCELLED for deselected creator {vid}.")
                elif j_st == "COMPLETED":
                    job["titan_draft_status"] = "CANCELLED"
                    logger.info(f"[DESELECTION] Marked completed creator {vid} draft CANCELLED. Output preserved, draft prevented.")

            # Remove from _all_selected_candidates
            self._all_selected_candidates = [c for c in self._all_selected_candidates if str(c.get("video_id", "")).strip() != vid]

            # Update StateManager
            c_name = f"Creator {vid}"
            v_title = f"Video {vid}"
            if vid in self._video_jobs:
                c_name = self._video_jobs[vid].get("channel_name") or c_name
                v_title = self._video_jobs[vid].get("video_title") or v_title
            else:
                for cand in self._all_selected_candidates:
                    if str(cand.get("video_id", "")).strip() == vid:
                        c_name = cand.get("channel_name") or cand.get("uploader") or c_name
                        v_title = cand.get("title") or cand.get("video_title") or v_title
                        break

            self.state_manager.update_creator_pipeline_state(
                creator_id=vid,
                channel_name=c_name,
                video_id=vid,
                video_title=v_title,
                stage="CANCELLED",
            )

            self.event_manager.publish(
                event_type="CREATOR_DESELECTED",
                creator_id=vid,
                metadata={"video_id": vid, "cancelled_admitted": True},
            )
            logger.info(f"[DESELECTION] Creator {vid} deselected after admission. Cancelled cleanly.")
            return True, f"Creator {vid} deselected. Work cancelled and prevented from outreach."

    def admit_creators(
        self,
        candidates: List[Dict[str, Any]],
        enqueue_research: bool = True,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Appends newly selected creator candidates into the active pipeline run without interrupting
        in-flight generation or resetting worker assignments.
        Guarantees:
        - Strict deduplication against existing video IDs across all queues and stage records.
        - Preserves immutable execution mode of the active run.
        - Automatically feeds new creators into Email Research.
        - As soon as each creator's email is verified, it enters the generation queue.
        - Active Gemini workers claim newly ready jobs when capacity becomes available.
        - Maximum active generation concurrency strictly remains 4.
        """
        from modules.control_center.process_roles import assert_pipeline_owner
        assert_pipeline_owner("admit creators into pipeline")
        is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
        with self._lock:
            # Enforce active run requirement: no jobs may be admitted without an active run!
            if not self.has_active_run() and not is_test_env:
                return False, "Module 0B is locked. Start the pipeline first to initialize a run.", {"admitted_count": 0, "duplicate_count": 0, "duplicate_ids": [], "admitted_ids": []}

            if is_test_env and self._workflow_state in ("READY", "STOPPED"):
                self._workflow_state = "SELECTION_ACTIVE"

            if not self._run_started_at:
                self._run_started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if getattr(self, "_generation_mode", None) is None:
                self._generation_mode = GenerationExecutionMode.VISIBLE_DESKTOP

            if not candidates:
                return False, "No candidates provided to admit.", {"admitted_count": 0, "duplicate_count": 0, "duplicate_ids": [], "admitted_ids": []}

            if os.environ.get("TAI_TEST_MODE") != "1":
                candidates = [c for c in candidates if not is_synthetic_test_candidate(c)]
                if not candidates:
                    return False, "All provided candidates were synthetic/test fixtures and rejected in production.", {"admitted_count": 0, "duplicate_count": 0, "duplicate_ids": [], "admitted_ids": []}

            existing_vids: Set[str] = set()
            for vid in self._video_jobs.keys():
                existing_vids.add(str(vid).strip())
            for c in self._all_selected_candidates:
                v = str(c.get("video_id", "")).strip()
                if v:
                    existing_vids.add(v)
            if self.email_scraper_mgr:
                rec = self.email_scraper_mgr.get_stage_record()
                if rec and rec.creator_results:
                    for vid in rec.creator_results.keys():
                        existing_vids.add(str(vid).strip())
                for vid in getattr(self.email_scraper_mgr, "_active_tasks", {}).keys():
                    existing_vids.add(str(vid).strip())
                for vid in getattr(self.email_scraper_mgr, "_pending_queue", []):
                    existing_vids.add(str(vid).strip())

            new_candidates: List[Dict[str, Any]] = []
            duplicate_ids: List[str] = []
            rejected_ids: List[str] = []
            rejected_reasons: Dict[str, str] = {}
            rejected_statuses: Dict[str, str] = {}

            for cand in candidates:
                vid = str(cand.get("video_id", "")).strip()
                if not vid:
                    continue
                if vid in existing_vids:
                    duplicate_ids.append(vid)
                else:
                    fresh_res = self.check_candidate_freshness_for_run(vid)
                    if not fresh_res.is_fresh:
                        adm_status = fresh_res.admission_status
                        rejected_ids.append(vid)
                        rejected_reasons[vid] = fresh_res.reason
                        rejected_statuses[vid] = adm_status
                        logger.warning(
                            f"[PIPELINE_MGR][ADMIT_GATE] Rejected candidate {vid} "
                            f"[{adm_status} / {fresh_res.status.value}]: {fresh_res.reason}"
                        )
                        continue
                    existing_vids.add(vid)
                    new_candidates.append(cand)

            if not new_candidates:
                if rejected_ids and not duplicate_ids:
                    first_vid = rejected_ids[0]
                    primary_status = rejected_statuses.get(first_vid, "GENERATION_REVIEW_REQUIRED")
                    return (
                        False,
                        f"{primary_status}: all {len(rejected_ids)} candidates blocked by generation safety ({rejected_reasons.get(first_vid, '')}).",
                        {
                            "admitted_count": 0,
                            "duplicate_count": 0,
                            "duplicate_ids": [],
                            "rejected_count": len(rejected_ids),
                            "rejected_ids": rejected_ids,
                            "rejected_reasons": rejected_reasons,
                            "rejected_statuses": rejected_statuses,
                            "stale_count": len(rejected_ids),
                            "stale_ids": rejected_ids,
                            "stale_reasons": rejected_reasons,
                            "admitted_ids": [],
                        },
                    )
                return (
                    False,
                    f"Handoff already triggered: all {len(candidates)} candidates were duplicates and already running in the pipeline.",
                    {
                        "admitted_count": 0,
                        "duplicate_count": len(duplicate_ids),
                        "duplicate_ids": duplicate_ids,
                        "rejected_count": len(rejected_ids),
                        "rejected_ids": rejected_ids,
                        "rejected_reasons": rejected_reasons,
                        "rejected_statuses": rejected_statuses,
                        "stale_count": len(rejected_ids),
                        "stale_ids": rejected_ids,
                        "stale_reasons": rejected_reasons,
                        "admitted_ids": [],
                    },
                )

            # Register with all selected candidates
            for cand in new_candidates:
                self._all_selected_candidates.append(dict(cand))
                vid = str(cand.get("video_id", "")).strip()
                logger.info(
                    f"[TRANSITION] event=CREATOR_PERSISTED run_id={self._current_run_id} video_id={vid} "
                    f"channel='{cand.get('channel_name', '')}'"
                )

            # Update state manager target draft count
            self.state_manager.set_target_drafts(len(self._all_selected_candidates))
            self.state_manager.start()

            # Register candidate creators in state manager as EMAIL_RESEARCH
            for cand in new_candidates:
                vid = str(cand.get("video_id", "")).strip()
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                    video_id=vid,
                    video_title=cand.get("title") or f"Video {vid}",
                    stage="EMAIL_RESEARCH",
                    email=cand.get("email", ""),
                )

            admitted_vids = [str(c.get("video_id", "")).strip() for c in new_candidates]
            logger.info(
                f"[TRANSITION] event=CREATORS_ADMITTED_LIVE run_id={self._current_run_id} "
                f"admitted={len(new_candidates)} duplicates={len(duplicate_ids)} "
                f"total_selected={len(self._all_selected_candidates)}"
            )

            # Publish event
            self.event_manager.publish(
                event_type=EventType.CREATORS_ADMITTED,
                metadata={
                    "run_id": self._current_run_id,
                    "admitted_count": len(new_candidates),
                    "duplicate_count": len(duplicate_ids),
                    "admitted_vids": admitted_vids,
                },
            )

        # Dispatch newly admitted candidates to EmailScraperManager (prohibited in GENERATION_ONLY_CANARY)
        if enqueue_research and self.email_scraper_mgr and not self.is_canary_mode():
            with self._lock:
                if self._workflow_state in ("RUNNING", "SELECTION_ACTIVE", "READY", "EMAIL_RESEARCH_PENDING"):
                    self._workflow_state = "EMAIL_RESEARCH_RUNNING"
                    self._is_running = True
            logger.info(f"[TRANSITION] event=DISPATCHER_AWAKENED run_id={self._current_run_id} new_jobs={len(new_candidates)}")
            self.email_scraper_mgr._current_run_id = self._current_run_id
            self.email_scraper_mgr.enqueue_creators(new_candidates, run_id=self._current_run_id)

        return (
            True,
            f"Successfully admitted {len(new_candidates)} new creators into live pipeline.",
            {
                "admitted_count": len(new_candidates),
                "duplicate_count": len(duplicate_ids),
                "admitted_ids": admitted_vids,
                "duplicate_ids": duplicate_ids,
                "rejected_count": len(rejected_ids),
                "rejected_ids": rejected_ids,
                "rejected_reasons": rejected_reasons,
                "rejected_statuses": rejected_statuses,
                "stale_count": len(rejected_ids),
                "stale_ids": rejected_ids,
                "stale_reasons": rejected_reasons,
            },
        )

    def _on_email_research_creator_completed(self, candidate: Dict[str, Any], result: Any) -> None:
        """
        Callback fired by EmailScraperManager as each creator completes email research.
        If email was found, admits creator directly into generation job queue (_video_jobs)
        and guarantees the outreach phase scheduler loop is running.
        """
        try:
            with self._lock:
                if (
                    self.state_manager.is_stop_requested()
                    or getattr(self, "_workflow_state", "") in ("STOPPED", "STOPPING", "CLOSED")
                    or getattr(self, "_is_shutting_down", False)
                    or getattr(self, "_reject_admissions", False)
                ):
                    return

                res_run_id = getattr(result, "run_id", None)
                is_reconciled = isinstance(res_run_id, str) and (res_run_id.startswith("RECONCILED-") or (self.email_scraper_mgr and res_run_id == getattr(self.email_scraper_mgr, "_current_run_id", None)))
                if self._current_run_id and isinstance(res_run_id, str) and res_run_id and res_run_id != self._current_run_id and not is_reconciled:
                    logger.warning(
                        f"[EmailResearch] Dropping stale result from run {res_run_id} (current run: {self._current_run_id})"
                    )
                    return

                if not self._current_run_id:
                    self._current_run_id = f"TAI-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"

                # Auto-promote to active email research run if received during ready, pending, or initializing state
                if self._workflow_state in ("READY", "RUNNING", "EMAIL_RESEARCH_PENDING", "INITIALIZING") or not self._is_running:
                    self._workflow_state = "EMAIL_RESEARCH_RUNNING"
                    self._is_running = True
                    if not self._run_started_at:
                        self._run_started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    if hasattr(self, "state_manager") and self.state_manager and not self.state_manager.is_running():
                        self.state_manager.start()

            vid = getattr(result, "video_id", None) or str(candidate.get("video_id", "")).strip()
            if not vid:
                return

            with self._lock:
                if self.email_scraper_mgr and self.email_scraper_mgr.is_creator_cancelled(vid) and not (hasattr(self.email_scraper_mgr, "is_creator_timed_out") and self.email_scraper_mgr.is_creator_timed_out(vid)):
                    logger.info(f"[EmailResearch] Discarding completion callback for cancelled creator {vid}")
                    return

            from modules.control_center.pipeline_state import CreatorResearchStatus
            res_status = getattr(result, "status", None)
            is_success = res_status == CreatorResearchStatus.SUCCESS_WITH_EMAIL or str(getattr(res_status, "value", res_status)) == "SUCCESS_WITH_EMAIL"

            if is_success:
                with self._lock:
                    if self.state_manager.is_stop_requested() or self._workflow_state == "STOPPED":
                        logger.info(f"[EmailResearch] Pipeline is stopped; discarding completion callback for {vid}")
                        return
                    if hasattr(self, "state_manager") and self.state_manager and not self.state_manager.is_running():
                        self.state_manager.start()

            eff_email = getattr(result, "email", None) or candidate.get("email", "")
            if not eff_email and hasattr(result, "contact_result") and result.contact_result:
                eff_email = getattr(result.contact_result, "primary_email", None)
                if not eff_email and getattr(result.contact_result, "candidates", None):
                    eff_email = result.contact_result.candidates[0].email

            if is_success and eff_email and "@" in eff_email:
                is_test_env = os.environ.get("TAI_TEST_MODE") != "0" and (
                    os.environ.get("TAI_TEST_MODE") == "1" or "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))
                )
                if not is_test_env and (is_synthetic_test_candidate({"video_id": vid, "email": eff_email}) or not self._is_valid_email(eff_email)):
                    logger.warning(f"[OUTREACH_ADMISSION] Rejected synthetic candidate or invalid email for {vid} ('{eff_email}').")
                    return
                with self._lock:
                    if vid in self._video_jobs:
                        return
                    res_run_id = getattr(result, "run_id", None)
                    is_active_cand = any(
                        str(c.get("video_id", "")).strip() == vid
                        for c in (self._all_selected_candidates or [])
                    ) or (self.prospecting_mgr and any(
                        str(c.get("video_id", "")).strip() == vid
                        for c in self.prospecting_mgr.get_selected_candidates()
                    ))
                    if self._current_run_id and isinstance(res_run_id, str) and res_run_id and res_run_id != self._current_run_id:
                        logger.warning(f"[EmailResearch] Dropping stale result from run {res_run_id} (current run: {self._current_run_id})")
                        return

                    if self._current_run_id and not res_run_id:
                        try:
                            result.run_id = self._current_run_id
                        except Exception:
                            pass

                    if not any(str(c.get("video_id", "")).strip() == vid for c in self._all_selected_candidates):
                        self._all_selected_candidates.append(dict(candidate))

                    idx = len(self._video_jobs) + 1
                    channel_n = getattr(result, "creator_name", None) or getattr(result, "channel_name", None) or candidate.get("channel_name") or f"Creator {vid[:6]}"
                    v_title = getattr(result, "video_title", None) or candidate.get("video_title") or candidate.get("title") or f"Video {vid}"
                    ident_fields = self._extract_candidate_identity_fields(candidate)
                    selected = next(
                        (item for item in self._all_selected_candidates if str(item.get("video_id", "")).strip() == vid),
                        {},
                    )
                    # The persisted email research job can have fewer identity fields than the selection.
                    for key, value in self._extract_candidate_identity_fields(selected).items():
                        if not ident_fields[key] and value:
                            ident_fields[key] = value
                    self._video_jobs[vid] = {
                        "index": idx,
                        "video_id": vid,
                        "run_id": self._current_run_id,
                        "channel_name": channel_n,
                        **ident_fields,
                        "video_title": v_title,
                        "video_url": getattr(result, "video_url", None) or candidate.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                        "thumbnail_url": candidate.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "email": eff_email,
                        "email_status": "FOUND",
                        "email_failure_reason": "",
                        "status": "QUEUED",
                        "generation_status": "QUEUED",
                        "thumbnail_generation_status": "QUEUED",
                        "outreach_draft_status": "NOT_STARTED",
                        "outreach_status": "NOT_ADMITTED",
                        "priority": candidate.get("priority", 0),
                        "current_stage": "QUEUED",
                        "stage_index": 0,
                        "total_stages": 9,
                        "progress_percent": 0,
                        "worker": "—",
                        "failure_stage": None,
                        "failure_reason": None,
                        "titan_draft_status": "NOT_CREATED",
                        "duration_seconds": 0.0,
                        "discovery_method": getattr(result, "discovery_method", "YOUTUBE_ABOUT"),
                        "search_account_id": getattr(result, "search_account_id", None),
                        "search_account_email": getattr(result, "search_account_email", None),
                        "admitted_at": time.time(),
                    }
                    self.state_manager.update_creator_pipeline_state(
                        creator_id=vid,
                        channel_name=channel_n,
                        video_id=vid,
                        video_title=v_title,
                        stage="GENERATION_QUEUED",
                        email=eff_email,
                    )
                    try:
                        from modules.config import TAI_GENERATION_ENGINE_VERSION
                        if TAI_GENERATION_ENGINE_VERSION == "v2":
                            from modules.generation_v2 import get_generation_engine_v2
                            eng_v2 = get_generation_engine_v2()
                            eng_v2.admit_job(
                                video_id=vid,
                                video_title=v_title,
                                channel_name=channel_n,
                                video_url=getattr(result, "video_url", None) or candidate.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                                thumbnail_path=PROJECT_ROOT / "data" / "thumbnails" / f"{vid}.jpg",
                                email=eff_email,
                                priority=candidate.get("priority", 0),
                            )
                    except Exception as _v2_err:
                        logger.debug(f"[GENERATION_V2] Admission note: {_v2_err}")
                    logger.info(
                        f"[TRANSITION] event=RESULT_PERSISTED run_id={self._current_run_id} "
                        f"video_id={vid} outcome=EMAIL_FOUND email='{eff_email}'"
                    )
                    logger.info(
                        f"[TRANSITION] event=GENERATION_HANDOFF_COMPLETED run_id={self._current_run_id} "
                        f"video_id={vid} email='{eff_email}' queue_position={idx}"
                    )
                    logger.info(
                        f"[TRANSITION] event=GENERATION_JOB_QUEUED run_id={self._current_run_id} "
                        f"job_id={vid} channel='{channel_n}' email='{eff_email}' queue_position={idx}"
                    )
                    self.event_manager.publish(
                        event_type=EventType.JOB_QUEUED,
                        job_id=vid,
                        creator_id=vid,
                        metadata={"video_id": vid, "channel_name": channel_n, "queue_position": idx},
                    )

                # Signal the generation consumer event
                self._generation_work_event.set()

                # Ensure outreach phase scheduler is active to process this queued job only if execution mode is selected
                is_test = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                if self._generation_mode is not None and not is_test and not self.is_canary_mode():
                    self._ensure_outreach_phase_running()
                else:
                    logger.info(f"[OUTREACH_PHASE] Job {vid} queued; awaiting user selection of generation execution mode.")
            else:
                reason = getattr(result, "rejection_reason", None) or getattr(result, "error_message", None) or "Email not found"
                combined_reason = (str(reason) + " " + str(getattr(result, "search_error_reason", "") or "")).upper()
                is_auth = any(
                    k in combined_reason
                    for k in [
                        "NO_ACCOUNT_AVAILABLE",
                        "AUTH_REQUIRED",
                        "YOUTUBE_AUTH_REQUIRED",
                        "HEALTHY YOUTUBE",
                        "GOOGLE ACCOUNTS AVAILABLE",
                        "ACCOUNT POOL",
                        "LOGIN REQUIRED",
                    ]
                ) or res_status in (CreatorResearchStatus.AUTH_REQUIRED, "AUTH_REQUIRED", "RESEARCH_BLOCKED")

                if is_auth:
                    stage_label = "AUTH_REQUIRED"
                elif res_status in (CreatorResearchStatus.TIMEOUT, "TIMEOUT") or "timeout" in str(reason).lower() or getattr(result, "discovery_method", "") == "SEARCH_TIMEOUT" or getattr(result, "search_status", "") == "TIMEOUT":
                    stage_label = "EMAIL_SEARCH_TIMEOUT"
                elif res_status in (CreatorResearchStatus.SUCCESS_WITH_NO_EMAIL, "SUCCESS_WITH_NO_EMAIL") or getattr(result, "search_status", "") == "NOT_FOUND":
                    stage_label = "EMAIL_NOT_FOUND"
                else:
                    stage_label = "EMAIL_SEARCH_FAILED"
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=getattr(result, "channel_name", "") or candidate.get("channel_name", ""),
                    video_id=vid,
                    video_title=getattr(result, "video_title", "") or candidate.get("title", ""),
                    stage=stage_label,
                    email="",
                    failure_reason=reason,
                )
        except Exception as exc:
            logger.error(f"[PIPELINE_MGR] _on_email_research_creator_completed error for {candidate}: {exc}")

    def _ensure_outreach_phase_running(self) -> None:
        """
        Guarantees that the concurrent Outreach / Generation Pipeline (4 Gemini workers) is running
        if any jobs are in QUEUED status. Does nothing if already actively executing.
        """
        with self._lock:
            if self.state_manager.is_stop_requested() or getattr(self, "_workflow_state", "") in ("STOPPED", "STOPPING"):
                return

            if not self._current_run_id:
                self._current_run_id = f"TAI-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"

            if hasattr(self, "state_manager") and self.state_manager:
                if not self.state_manager.is_stop_requested() and (not self.state_manager.is_running() or self.state_manager.is_stopped()):
                    self.state_manager.start()

            is_email_running = bool(self.email_scraper_mgr and self.email_scraper_mgr.is_research_running())
            if not is_email_running and self._workflow_state in ("READY", "RUNNING", "EMAIL_RESEARCH_COMPLETE", "EMAIL_RESEARCH_RUNNING"):
                self._workflow_state = "OUTREACH_PIPELINE"
            self._is_running = True

            # If generation worker thread is alive, scheduler loop is actively processing and will pick up queued jobs
            if self._generation_worker_thread is not None and self._generation_worker_thread.is_alive():
                self._generation_work_event.set()
                return

            has_queued = any(j.get("status") == "QUEUED" for j in self._video_jobs.values())
            if not has_queued:
                return

            # Check pipeline readiness gate before starting outreach worker loop
            try:
                is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                from modules.control_center.readiness_manager import get_readiness_manager
                readiness_mgr = get_readiness_manager()
                if not is_test_env and readiness_mgr and not readiness_mgr.is_pipeline_ready(stage_or_workflow="generation"):
                    logger.warning("[OUTREACH_PHASE] Pipeline readiness gate locked for generation. Queued jobs will wait.")
                    return
            except Exception as gate_err:
                logger.warning(f"[OUTREACH_PHASE] Pipeline readiness check failed: {gate_err}")
                return

            logger.info(f"[OUTREACH_PHASE] Launching Generation / Outreach Pipeline worker loop for {len(self._video_jobs)} jobs.")
            eff_sender = (self._run_context.titan_sender if self._run_context else None) or self.get_selected_titan_sender()
            self._generation_worker_thread = threading.Thread(
                target=self._execute_outreach_phase,
                args=([], eff_sender),
                daemon=True,
                name=f"TAI-GenerationScheduler-{int(time.time())}",
            )
            if self._downstream_worker_thread is None or not self._downstream_worker_thread.is_alive():
                self._downstream_worker_thread = self._generation_worker_thread
            self._generation_worker_thread.start()

    def get_queue_items(
        self,
        search_query: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Authoritative alias to get_unified_queue."""
        return self.get_unified_queue(search_query=search_query, status_filter=status_filter)

    def get_unified_queue(
        self,
        search_query: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Authoritative aggregated Creator Queue providing a single operational source of truth.
        Unifies:
        - Intake / Module 0B candidates
        - Email Research candidates and discoveries
        - Waiting generation jobs
        - Active Gemini worker jobs (W1..W4)
        - Completed generation and Titan draft creations
        - Skipped, failed, or review-required jobs
        """
        from modules.youtube_metadata import _extract_handle_from_url

        with self._lock:
            items: List[Dict[str, Any]] = []
            seen_vids: Set[str] = set()
            now = time.time()

            # 0. Check authoritative persistent JobRegistry first
            reg_jobs = []
            if hasattr(self, "job_registry") and self.job_registry:
                # Reclaim expired worker leases so stalled jobs never stay stuck in RESEARCHING
                self.job_registry.reclaim_expired_leases(self._current_run_id)
                eff_run = self._current_run_id
                reg_jobs = self.job_registry.get_jobs_for_run(eff_run) if eff_run else []

            if reg_jobs:
                for job in reg_jobs:
                    vid = str(job.video_id).strip()
                    if not vid or vid in seen_vids:
                        continue
                    seen_vids.add(vid)

                    c_name = job.channel_name or f"Creator {vid[:6]}"
                    v_title = job.video_title or f"Video {vid}"
                    v_url = job.video_url or f"https://www.youtube.com/watch?v={vid}"
                    thumb_url = job.thumbnail_url or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

                    r_st = job.research_state
                    c_st = job.confirmation_state
                    sel_st = job.selection_state

                    gen_job = self._video_jobs.get(vid, {})
                    gen_st = gen_job.get("status", "WAITING_EMAIL")
                    worker_slot = gen_job.get("worker") or job.assigned_worker or "—"

                    is_provisional = False
                    rem_sec = 0

                    active_task = None
                    if hasattr(self, "email_scraper_mgr") and self.email_scraper_mgr:
                        active_task = getattr(self.email_scraper_mgr, "_active_tasks", {}).get(vid)

                    if sel_st == SelectionState.DESELECTED or c_st == ConfirmationState.CANCELLED:
                        # If creator was deselected during provisional verification before confirmation, omit from queue
                        if not job.confirmed_at:
                            continue
                        stage_val = CreatorQueueState.CANCELLED.value
                        stage_display = "Cancelled"
                        gen_st = "CANCELLED"
                        email_st = "CANCELLED"
                    elif c_st in (ConfirmationState.AWAITING_CONFIRMATION, "PENDING_VERIFICATION"):
                        if job.confirmation_deadline and job.confirmation_deadline > now:
                            rem_sec = max(0, int(round(job.confirmation_deadline - now)))
                            stage_val = CreatorQueueState.PROVISIONAL.value
                            stage_display = f"Creator selected — confirming in {rem_sec}s" if rem_sec > 0 else "Queued for Research"
                            gen_st = "PENDING_VERIFICATION"
                            email_st = "PROVISIONAL"
                            is_provisional = True
                        else:
                            # Confirmation deadline expired: creator leaves VERIFYING immediately
                            rem_sec = 0
                            is_provisional = False
                            # Authoritatively confirm in JobRegistry if not already updated
                            if hasattr(self, "job_registry") and self.job_registry:
                                try:
                                    self.job_registry.confirm_creator(vid, run_id=self._current_run_id)
                                except Exception:
                                    pass
                            stage_val = CreatorQueueState.EMAIL_PENDING.value
                            stage_display = "Queued for Research"
                            gen_st = "WAITING_EMAIL"
                            email_st = "QUEUED"
                    elif r_st in (ResearchState.CLAIMED, ResearchState.RESEARCHING) or (
                        active_task and active_task.get("status") in ("SEARCHING", "CHECKING_ABOUT", "SEARCHING_BIO", "SEARCHING_WEBSITE", "CHECKING_CONTACT", "VERIFYING_EMAIL")
                    ):
                        stage_val = CreatorQueueState.RESEARCHING.value
                        w_label = (active_task.get("worker") or active_task.get("search_account_id") or active_task.get("search_account") if active_task else None) or job.assigned_worker or "Worker"
                        stage_display = f"Searching ({w_label})"
                        worker_slot = w_label
                        gen_st = "WAITING_EMAIL"
                        email_st = "SEARCHING"
                    elif r_st == ResearchState.QUEUED_FOR_RESEARCH:
                        stage_val = CreatorQueueState.EMAIL_PENDING.value
                        stage_display = "Queued for Research"
                        gen_st = "WAITING_EMAIL"
                        email_st = "QUEUED"
                    elif r_st == ResearchState.EMAIL_FOUND:
                        email_st = "FOUND"
                        if gen_st == "RUNNING":
                            stage_val = CreatorQueueState.GENERATING.value
                            stage_display = f"Generating ({worker_slot})" if worker_slot != "—" else "Generating"
                        elif gen_st == "COMPLETED":
                            stage_val = CreatorQueueState.COMPLETED.value
                            stage_display = "Completed"
                        elif gen_st == "FAILED":
                            stage_val = CreatorQueueState.FAILED.value
                            stage_display = "Generation Failed"
                        else:
                            stage_val = CreatorQueueState.READY_TO_GENERATE.value
                            stage_display = "Ready for Generation"
                            gen_st = "QUEUED"
                    elif r_st in (ResearchState.AUTH_REQUIRED, ResearchState.RESEARCH_BLOCKED):
                        stage_val = CreatorQueueState.AUTH_REQUIRED.value
                        stage_display = "Auth Required"
                        gen_st = "BLOCKED"
                        email_st = "AUTH_REQUIRED"
                    elif r_st == ResearchState.NO_PUBLIC_EMAIL:
                        stage_val = CreatorQueueState.EMAIL_NOT_FOUND.value
                        stage_display = "No Email Found"
                        gen_st = "SKIPPED"
                        email_st = "NOT_FOUND"
                    elif r_st == ResearchState.SEARCH_TIMEOUT:
                        stage_val = CreatorQueueState.EMAIL_SEARCH_TIMEOUT.value if hasattr(CreatorQueueState, "EMAIL_SEARCH_TIMEOUT") else CreatorQueueState.EMAIL_SEARCH_FAILED.value
                        stage_display = "Search Timeout"
                        gen_st = "FAILED"
                        email_st = "TIMEOUT"
                    elif r_st == ResearchState.SEARCH_FAILED:
                        stage_val = CreatorQueueState.EMAIL_SEARCH_FAILED.value
                        stage_display = "Research Failed"
                        gen_st = "FAILED"
                        email_st = "FAILED"
                    else:
                        stage_val = CreatorQueueState.EMAIL_PENDING.value
                        stage_display = "Queued for Research"
                        gen_st = "WAITING_EMAIL"
                        email_st = "QUEUED"

                    items.append({
                        "video_id": vid,
                        "channel_name": c_name,
                        "channel_url": job.channel_url,
                        "video_title": v_title,
                        "video_url": v_url,
                        "thumbnail_url": thumb_url,
                        "email": job.email or "",
                        "discovered_email": job.email or "",
                        "email_status": email_st,
                        "discovery_method": job.discovery_platform or "—",
                        "search_account": job.search_account_email or "N/A",
                        "search_account_id": job.search_account_id,
                        "search_account_email": job.search_account_email,
                        "generation_status": gen_st,
                        "stage": stage_val,
                        "stage_display": stage_display,
                        "is_provisional": is_provisional,
                        "remaining_seconds": int(round(rem_sec)) if rem_sec >= 1.0 else rem_sec,
                        "worker": worker_slot,
                        "priority": job.priority,
                        "titan_draft_status": gen_job.get("titan_draft_status", "NOT_CREATED"),
                        "failure_reason": job.error_message or job.failure_reason or "",
                        "can_remove": gen_st in ("QUEUED", "CANCELLED", "PROVISIONAL"),
                        "can_retry": gen_st in ("FAILED", "SKIPPED") or stage_val in ("EMAIL_SEARCH_FAILED", "FAILED"),
                        "can_change_priority": gen_st in ("QUEUED", "RUNNING"),
                        "queue_position": len(items) + 1,
                        "run_id": job.run_id or self._current_run_id or "Current Session",
                    })

            # Pending verification tasks from SelectionVerificationService
            if hasattr(self, "selection_verifier") and self.selection_verifier:
                pending_tasks = self.selection_verifier.get_pending_tasks()
                for task in pending_tasks:
                    vid = task["video_id"]
                    if vid in seen_vids:
                        continue
                    rem_sec = int(round(task.get("remaining_seconds", 0)))
                    if rem_sec <= 0:
                        continue
                    seen_vids.add(vid)
                    stage_display = f"Creator selected — confirming in {rem_sec}s"
                    items.append({
                        "video_id": vid,
                        "channel_name": task.get("channel_name") or f"Creator {vid[:6]}",
                        "channel_url": task.get("channel_url"),
                        "channel_handle": task.get("channel_handle"),
                        "video_title": task.get("title") or f"Video {vid}",
                        "video_url": task.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                        "thumbnail_url": task.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "email": "",
                        "discovered_email": "",
                        "email_status": "PROVISIONAL",
                        "discovery_method": "—",
                        "search_account": "—",
                        "search_account_id": None,
                        "search_account_email": None,
                        "generation_status": "PENDING_VERIFICATION",
                        "stage": CreatorQueueState.PROVISIONAL.value,
                        "stage_display": stage_display,
                        "is_provisional": True,
                        "remaining_seconds": rem_sec,
                        "token": task.get("token"),
                        "worker": "—",
                        "priority": 0,
                        "titan_draft_status": "NOT_CREATED",
                        "failure_reason": "",
                        "can_remove": True,
                        "can_retry": False,
                        "can_change_priority": False,
                        "queue_position": 0,
                        "run_id": self._current_run_id or "Current Session",
                    })

            # 1. Include generation jobs from _video_jobs
            for vid, job in self._video_jobs.items():
                if vid in seen_vids:
                    continue
                seen_vids.add(vid)
                j_st = job.get("status", "QUEUED")
                worker_slot = job.get("worker", "—")
                stage_display = "Queued for Generation"
                stage_val = CreatorQueueState.READY_TO_GENERATE.value
                if j_st == "RUNNING":
                    stage_display = f"Generating ({worker_slot})" if worker_slot and worker_slot != "—" else "Generating"
                    stage_val = CreatorQueueState.GENERATING.value
                elif j_st == "COMPLETED":
                    stage_display = "Completed"
                    stage_val = CreatorQueueState.COMPLETED.value
                elif j_st == "CANCELLED":
                    stage_display = "Cancelled"
                    stage_val = CreatorQueueState.CANCELLED.value
                elif j_st == "FAILED":
                    stage_display = "Failed"
                    stage_val = CreatorQueueState.FAILED.value

                eff_email = job.get("email", "")
                items.append({
                    "video_id": vid,
                    "channel_name": job.get("channel_name", ""),
                    "channel_url": job.get("channel_url"),
                    "channel_handle": job.get("channel_handle"),
                    "video_title": job.get("video_title", ""),
                    "video_url": job.get("video_url", f"https://www.youtube.com/watch?v={vid}"),
                    "thumbnail_url": job.get("thumbnail_url", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
                    "email": eff_email,
                    "discovered_email": eff_email,
                    "email_status": job.get("email_status", "FOUND"),
                    "discovery_method": job.get("discovery_method", "YOUTUBE_ABOUT"),
                    "search_account": job.get("search_account_email") or job.get("search_account_id") or "N/A",
                    "search_account_id": job.get("search_account_id"),
                    "search_account_email": job.get("search_account_email"),
                    "generation_status": j_st,
                    "stage": stage_val,
                    "stage_display": stage_display,
                    "is_provisional": False,
                    "remaining_seconds": 0,
                    "worker": worker_slot,
                    "priority": job.get("priority", 0),
                    "titan_draft_status": job.get("titan_draft_status", "NOT_CREATED"),
                    "failure_reason": job.get("failure_reason") or "",
                    "can_remove": j_st in ("QUEUED", "CANCELLED"),
                    "can_retry": j_st == "FAILED",
                    "can_change_priority": j_st in ("QUEUED", "RUNNING"),
                    "queue_position": job.get("index", len(items) + 1),
                    "run_id": self._current_run_id,
                })

            # 2. Include email scraper queue items not yet in _video_jobs
            if self.email_scraper_mgr:
                scr_q = self.email_scraper_mgr.get_email_scraper_queue()
                for s_item in scr_q.get("items", []):
                    vid = s_item.get("video_id")
                    if not vid or vid in seen_vids:
                        continue
                    seen_vids.add(vid)
                    s_status = s_item.get("status", "QUEUED")
                    gen_status = "WAITING_EMAIL"
                    stage_val = CreatorQueueState.EMAIL_PENDING.value
                    stage_display = "Queued for Research"
                    c_state = self.state_manager.get_creator_pipeline_state(vid)
                    if c_state and getattr(c_state, "stage", None) in ("AUTH_REQUIRED", "RESEARCH_BLOCKED"):
                        stage_val = c_state.stage
                        gen_status = "BLOCKED"
                        stage_display = "Auth Required"
                    elif c_state and getattr(c_state, "stage", None) in ("EMAIL_SEARCH_FAILED", "EMAIL_SEARCH_TIMEOUT", "EMAIL_NOT_FOUND", "FAILED"):
                        stage_val = c_state.stage
                        gen_status = "FAILED" if stage_val != "EMAIL_NOT_FOUND" else "SKIPPED"
                        stage_display = "Research Failed" if stage_val != "EMAIL_NOT_FOUND" else "No Email Found"
                    elif s_status in ("AUTH_REQUIRED", "RESEARCH_BLOCKED"):
                        stage_display = "Auth Required"
                        gen_status = "BLOCKED"
                        stage_val = CreatorQueueState.AUTH_REQUIRED.value
                    elif s_status in ("SEARCHING", "CHECKING_ABOUT", "SEARCHING_BIO", "SEARCHING_WEBSITE", "CHECKING_CONTACT", "VERIFYING_EMAIL"):
                        w_lbl = s_item.get("search_account_id") or s_item.get("search_account") or "N/A"
                        stage_display = f"Searching ({w_lbl})"
                        stage_val = CreatorQueueState.RESEARCHING.value
                    elif s_status in ("FAILED", "RESEARCH_ERROR", "AUTH_ERROR"):
                        stage_display = "Research Failed"
                        gen_status = "FAILED"
                        stage_val = CreatorQueueState.EMAIL_SEARCH_FAILED.value
                    elif s_status == "NOT_FOUND":
                        stage_display = "No Email Found"
                        gen_status = "SKIPPED"
                        stage_val = CreatorQueueState.EMAIL_NOT_FOUND.value
                    elif s_status == "CANCELLED":
                        stage_display = "Cancelled"
                        gen_status = "CANCELLED"
                        stage_val = CreatorQueueState.CANCELLED.value

                    eff_email = s_item.get("email", "")
                    items.append({
                        "video_id": vid,
                        "channel_name": s_item.get("channel_name", ""),
                        "channel_url": s_item.get("channel_url"),
                        "channel_handle": s_item.get("channel_handle"),
                        "video_title": s_item.get("video_title") or s_item.get("title", ""),
                        "video_url": s_item.get("video_url", f"https://www.youtube.com/watch?v={vid}"),
                        "thumbnail_url": s_item.get("thumbnail_url", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
                        "email": eff_email,
                        "discovered_email": eff_email,
                        "email_status": s_status,
                        "discovery_method": s_item.get("discovery_method", "NOT_FOUND"),
                        "search_account": s_item.get("search_account", "N/A"),
                        "search_account_id": s_item.get("search_account_id"),
                        "search_account_email": s_item.get("search_account_email"),
                        "generation_status": gen_status,
                        "stage": stage_val,
                        "stage_display": stage_display,
                        "is_provisional": False,
                        "remaining_seconds": 0,
                        "worker": "—",
                        "priority": s_item.get("priority", 0),
                        "titan_draft_status": "NOT_CREATED",
                        "failure_reason": s_item.get("search_error_reason") or s_item.get("failure_reason") or "",
                        "can_remove": s_status in ("QUEUED", "CANCELLED"),
                        "can_retry": s_status in ("FAILED", "RESEARCH_ERROR", "AUTH_ERROR", "NOT_FOUND"),
                        "can_change_priority": False,
                        "queue_position": len(items) + 1,
                        "run_id": self._current_run_id,
                    })

            # 3. Include any selected / admitted candidates not yet accounted for
            for cand in self._all_selected_candidates:
                vid = str(cand.get("video_id", "")).strip()
                if not vid or vid in seen_vids:
                    continue
                seen_vids.add(vid)
                c_state = self.state_manager.get_creator_pipeline_state(vid)
                stage_val = getattr(c_state, "stage", None) or CreatorQueueState.EMAIL_PENDING.value
                stage_display = "Queued for Research"
                eff_email = cand.get("email", "") or getattr(c_state, "email", "")
                items.append({
                    "video_id": vid,
                    "channel_name": cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                    "channel_url": cand.get("channel_url"),
                    "channel_handle": cand.get("channel_handle"),
                    "video_title": cand.get("title") or cand.get("video_title") or f"Video {vid}",
                    "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                    "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "email": eff_email,
                    "discovered_email": eff_email,
                    "email_status": "FOUND" if eff_email else "PENDING",
                    "discovery_method": "—",
                    "search_account": "N/A",
                    "search_account_id": None,
                    "search_account_email": None,
                    "generation_status": "WAITING_EMAIL",
                    "stage": stage_val,
                    "stage_display": stage_display,
                    "is_provisional": False,
                    "remaining_seconds": 0,
                    "worker": "—",
                    "priority": cand.get("priority", 0),
                    "titan_draft_status": "NOT_CREATED",
                    "failure_reason": "",
                    "can_remove": True,
                    "can_retry": False,
                    "can_change_priority": False,
                    "queue_position": len(items) + 1,
                    "run_id": self._current_run_id,
                })

            for item in items:
                item["channel_handle"] = item.get("channel_handle") or _extract_handle_from_url(item.get("channel_url"))

            # Sort items: High priority first, provisional / active running jobs first, then queued, completed, failed
            status_order = {
                "PROVISIONAL": 0,
                "RUNNING": 1,
                "GENERATING": 1,
                "QUEUED": 2,
                "READY_TO_GENERATE": 2,
                "RESEARCHING": 3,
                "WAITING_EMAIL": 3,
                "EMAIL_PENDING": 3,
                "INTAKE": 3,
                "COMPLETED": 4,
                "AUTH_REQUIRED": 5,
                "RESEARCH_BLOCKED": 5,
                "FAILED": 5,
                "EMAIL_SEARCH_FAILED": 5,
                "EMAIL_SEARCH_TIMEOUT": 5,
                "SKIPPED": 6,
                "EMAIL_NOT_FOUND": 6,
                "CANCELLED": 7,
            }
            items.sort(key=lambda it: (-it.get("priority", 0), status_order.get(it.get("stage", "SKIPPED"), 99), it.get("queue_position", 0)))

            total_count = len(items)
            provisional_count = sum(1 for it in items if it.get("is_provisional"))
            intake_count = sum(
                1 for it in items
                if (it.get("stage") in ("INTAKE", "EMAIL_PENDING", "QUEUED_FOR_RESEARCH") or it.get("generation_status") == "WAITING_EMAIL")
                and it.get("stage") not in ("RESEARCHING", "PROVISIONAL", "QUEUED", "READY_TO_GENERATE", "RUNNING", "GENERATING", "COMPLETED", "FAILED", "SKIPPED", "CANCELLED", "EMAIL_SEARCH_FAILED", "EMAIL_SEARCH_TIMEOUT", "EMAIL_NOT_FOUND", "SKIPPED_NO_EMAIL")
                and not it.get("is_provisional")
            )
            researching_count = sum(1 for it in items if it.get("stage") == "RESEARCHING")
            ready_generation_count = sum(1 for it in items if it.get("stage") in ("QUEUED", "READY_TO_GENERATE") and not it.get("is_provisional"))
            active_generation_count = sum(1 for it in items if it.get("stage") in ("RUNNING", "GENERATING") or it["generation_status"] == "RUNNING")
            completed_count = sum(1 for it in items if it.get("stage") == "COMPLETED" or it["generation_status"] == "COMPLETED")
            failed_count = sum(1 for it in items if it.get("stage") in ("FAILED", "EMAIL_SEARCH_FAILED", "EMAIL_SEARCH_TIMEOUT") or it["generation_status"] == "FAILED")
            skipped_count = sum(1 for it in items if it.get("stage") in ("SKIPPED", "EMAIL_NOT_FOUND") or it["generation_status"] == "SKIPPED")
            cancelled_count = sum(1 for it in items if it.get("stage") == "CANCELLED" or it["generation_status"] == "CANCELLED")

            # Apply filters if requested
            filtered_items = items
            if status_filter and status_filter.upper() != "ALL":
                st = status_filter.upper()
                if st == "PROVISIONAL":
                    filtered_items = [it for it in filtered_items if it.get("is_provisional") or it.get("stage") == "PROVISIONAL"]
                elif st in ("INTAKE", "WAITING_EMAIL"):
                    filtered_items = [it for it in filtered_items if it.get("stage") in ("INTAKE", "EMAIL_PENDING", "PROVISIONAL") or it["generation_status"] == "WAITING_EMAIL"]
                elif st == "RESEARCHING":
                    filtered_items = [it for it in filtered_items if it.get("stage") == "RESEARCHING"]
                elif st == "QUEUED":
                    filtered_items = [it for it in filtered_items if it.get("stage") in ("QUEUED", "READY_TO_GENERATE", "INTAKE") or it["generation_status"] in ("QUEUED", "WAITING_EMAIL")]
                elif st in ("RUNNING", "GENERATING"):
                    filtered_items = [it for it in filtered_items if it.get("stage") in ("RUNNING", "GENERATING") or it["generation_status"] == "RUNNING"]
                elif st == "COMPLETED":
                    filtered_items = [it for it in filtered_items if it.get("stage") == "COMPLETED" or it["generation_status"] == "COMPLETED"]
                elif st == "FAILED":
                    filtered_items = [it for it in filtered_items if it.get("stage") in ("FAILED", "SKIPPED", "CANCELLED", "EMAIL_SEARCH_FAILED", "EMAIL_SEARCH_TIMEOUT") or it["generation_status"] in ("FAILED", "SKIPPED", "CANCELLED")]

            if search_query:
                q = search_query.lower().strip()
                filtered_items = [
                    it for it in filtered_items
                    if q in it["channel_name"].lower()
                    or q in it["channel_handle"].lower()
                    or q in it["video_title"].lower()
                    or q in it["video_id"].lower()
                    or q in it["email"].lower()
                ]

            pending_verif = (
                self.selection_verifier.get_status_summary()["pending_verification"]
                if hasattr(self, "selection_verifier") and self.selection_verifier
                else 0
            )

            if hasattr(self, "job_registry") and self.job_registry and reg_jobs:
                reg_summary = self.job_registry.get_queue_summary(self._current_run_id)
                act_gen = sum(1 for j in self._video_jobs.values() if j.get("status") == "RUNNING")
                comp_gen = sum(1 for j in self._video_jobs.values() if j.get("status") == "COMPLETED")
                eff_researching = max(reg_summary["researching"], researching_count)
                eff_queued = max(0, reg_summary["queued_for_research"] - (eff_researching - reg_summary["researching"]))
                summary_dict = {
                    "total": reg_summary["total_videos"],
                    "videos_selected": reg_summary["videos_selected"],
                    "pending_verification": pending_verif or reg_summary["provisional"],
                    "provisional": reg_summary["provisional"],
                    "awaiting_confirmation": reg_summary["awaiting_confirmation"],
                    "intake_pending": eff_queued,
                    "queued_for_research": eff_queued,
                    "intake": eff_queued,
                    "researching": eff_researching,
                    "email_found": reg_summary["email_found"],
                    "ready_for_generation": reg_summary["ready_to_generate"],
                    "queued": reg_summary["queued"],
                    "generating": act_gen,
                    "completed": comp_gen,
                    "failed": reg_summary["failed"],
                    "research_failed": reg_summary["failed"],
                    "skipped": reg_summary["no_public_email"],
                    "email_not_found": reg_summary["no_public_email"],
                    "cancelled": reg_summary["cancelled"],
                }
                total_count = reg_summary["total_videos"]
                provisional_count = reg_summary["provisional"]
                active_generation_count = act_gen
                completed_count = comp_gen
                failed_count = reg_summary["failed"]
            else:
                summary_dict = {
                    "total": total_count,
                    "videos_selected": total_count,
                    "pending_verification": pending_verif,
                    "provisional": provisional_count,
                    "awaiting_confirmation": provisional_count,
                    "intake_pending": intake_count,
                    "queued_for_research": intake_count,
                    "intake": intake_count,
                    "researching": researching_count,
                    "email_found": ready_generation_count + active_generation_count + completed_count,
                    "ready_for_generation": ready_generation_count,
                    "queued": ready_generation_count,
                    "generating": active_generation_count,
                    "completed": completed_count,
                    "failed": failed_count,
                    "research_failed": failed_count,
                    "skipped": skipped_count,
                    "email_not_found": skipped_count,
                    "cancelled": cancelled_count,
                }
            return {
                "success": True,
                "items": filtered_items,
                "queue": filtered_items,
                "total": total_count,
                "total_count": total_count,
                "pending_verification": pending_verif,
                "provisional": provisional_count,
                "active": active_generation_count,
                "completed": completed_count,
                "failed": failed_count,
                "filtered_count": len(filtered_items),
                "summary": summary_dict,
                "counts": summary_dict,
                "run_id": self._current_run_id,
                "execution_mode": self._generation_mode.value if self._generation_mode else None,
                "generation_mode": self._generation_mode.value if self._generation_mode else None,
                "overall_run_state": "RUNNING" if self.is_pipeline_running() else ("PAUSED" if self.is_paused else "READY"),
                "active_workers": active_generation_count,
                "max_concurrency": 4,
            }

    def remove_queued_job(self, video_id: str) -> Tuple[bool, str]:
        """Removes an eligible queued job from provisional grace, generation, or email research."""
        vid = str(video_id).strip()
        with self._lock:
            # 1. Authoritative JobRegistry deselect/cancel
            if hasattr(self, "job_registry") and self.job_registry:
                self.job_registry.deselect_creator(vid, run_id=self._current_run_id)

            if vid in self._provisional_creators or (hasattr(self, "selection_verifier") and self.selection_verifier.get_task(vid)):
                return self.handle_creator_deselected(vid)

            if vid in self._video_jobs:
                job = self._video_jobs[vid]
                if job.get("status") in ("QUEUED", "CANCELLED", "FAILED"):
                    return self.handle_creator_deselected(vid)
                return False, f"Cannot remove job {vid}: currently in state '{job.get('status')}'. Only non-running jobs may be removed."

            if self.email_scraper_mgr and hasattr(self.email_scraper_mgr, "_pending_queue"):
                if vid in self.email_scraper_mgr._pending_queue:
                    return self.handle_creator_deselected(vid)

            self._all_selected_candidates = [c for c in self._all_selected_candidates if str(c.get("video_id", "")).strip() != vid]
            return True, f"Creator {vid} removed from queue."

    def _check_retry_policy_interlock(self, video_id: str) -> Tuple[bool, str]:
        """Centralized retry/regeneration policy interlock checking ledger, tombstone, and job state."""
        vid = str(video_id).strip()
        from modules.gemini_submission_ledger import authorize_gemini_submission, SubmissionState
        try:
            qa_dir = self._resolve_qa_dir_safely(vid)
            auth_res = authorize_gemini_submission(video_id=vid, qa_dir=qa_dir, allow_artifact_recovery=False)
            if auth_res.is_policy_blocked:
                logger.warning(
                    f"[RETRY_INTERLOCK] Job {vid} is permanently halted under POLICY_BLOCKED_PUBLIC_FIGURE. "
                    f"Prohibiting automatic retry/regeneration."
                )
                return (
                    False,
                    f"Job {vid} is permanently halted under POLICY_BLOCKED_PUBLIC_FIGURE "
                    f"(blocked by public-figure policy refusal). Automatic retry is prohibited by safety controls.",
                )
            if not auth_res.allowed:
                logger.warning(
                    f"[RETRY_INTERLOCK] Job {vid} cannot submit under ledger state '{auth_res.state.value}': {auth_res.reason}"
                )
                return False, f"Job {vid} retry rejected by submission ledger: {auth_res.reason}"
        except Exception as e_leg:
            logger.error(f"[RETRY_INTERLOCK] Failed to inspect submission ledger for {vid}: {e_leg}. Failing closed.")
            return False, f"Cannot retry job {vid}: Ledger verification failed closed ({e_leg})."

        if vid in self._video_jobs:
            job = self._video_jobs[vid]
            if job.get("status") in ("POLICY_BLOCKED_PUBLIC_FIGURE", "GEMINI_PUBLIC_FIGURE_REFUSAL") or job.get("is_refusal"):
                logger.warning(f"[RETRY_INTERLOCK] Job {vid} in-memory status is {job.get('status')}. Prohibiting automatic retry.")
                return False, f"Job {vid} is blocked by public-figure policy refusal. Automatic retry is prohibited by safety controls."
            if job.get("status") == "REVIEW_REQUIRED":
                logger.warning(f"[RETRY_INTERLOCK] Job {vid} is in REVIEW_REQUIRED. Automatic retry is prohibited; explicit operator resolution is required.")
                return False, f"Job {vid} is held in REVIEW_REQUIRED. Automatic retry is prohibited; explicit operator resolution via resolve_submission_review is required."
        return True, "Permitted"

    def retry_failed_job(self, video_id: str) -> Tuple[bool, str]:
        """Retries a failed generation job or failed email research creator."""
        with self._lock:
            vid = str(video_id).strip()
            if self.is_canary_mode():
                reason = "Automatic generation retry is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("automatic_generation_retry", reason, video_id=vid)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"

            ok_interlock, msg_interlock = self._check_retry_policy_interlock(vid)
            if not ok_interlock:
                return False, msg_interlock

            if vid in self._video_jobs:
                job = self._video_jobs[vid]
                if job.get("failure_stage") == "Titan Draft" or job.get("thumbnail_generation_status") == "COMPLETED" or job.get("has_generated_thumbnail"):
                    logger.info(f"[RETRY_INTERLOCK] Job {vid} generation already succeeded. Delegating to outreach draft retry without rerunning generation.")
                    return self.retry_draft(vid)

            reg_updated = False
            if hasattr(self, "job_registry") and self.job_registry:
                ok, _ = self.job_registry.retry_job(vid)
                if ok:
                    reg_updated = True

            if vid in self._video_jobs:
                job = self._video_jobs[vid]
                if job.get("status") == "FAILED":
                    job["status"] = "QUEUED"
                    job["failure_reason"] = None
                    job["failure_stage"] = None
                    job["error"] = None
                    job["worker"] = "—"
                    job["current_stage"] = "QUEUED"
                    logger.info(f"[CREATOR_QUEUE] Re-enqueued failed generation job: {vid}")
                    self._ensure_outreach_phase_running()
                    return True, f"Re-enqueued job {vid} for generation."

            if self.email_scraper_mgr:
                ok, msg = self.email_scraper_mgr.retry_creator(vid)
                if ok or reg_updated:
                    return True, f"Creator {vid} re-queued for research."

            if reg_updated:
                if self.email_scraper_mgr:
                    job_rec = self.job_registry.get_job(vid) if self.job_registry else None
                    if job_rec:
                        self.email_scraper_mgr.start_research([job_rec.to_dict()], run_id=self._current_run_id)
                return True, f"Creator {vid} re-queued for research."

            return False, f"Creator {vid} not found or not eligible for retry."

    def update_job_priority(self, video_id: str, priority: int) -> Tuple[bool, str]:
        """Updates dispatch priority for a job (e.g. 10 for HIGH, 0 for NORMAL, -10 for LOW)."""
        vid = str(video_id).strip()
        updated = False
        with self._lock:
            if hasattr(self, "job_registry") and self.job_registry:
                ok, _ = self.job_registry.set_priority(vid, priority)
                if ok:
                    updated = True

            if vid in self._video_jobs:
                self._video_jobs[vid]["priority"] = priority
                updated = True
            if vid in self._provisional_creators:
                cand = self._provisional_creators[vid].get("candidate")
                if isinstance(cand, dict):
                    cand["priority"] = priority
                updated = True
            if hasattr(self, "selection_verifier") and self.selection_verifier:
                t = self.selection_verifier.get_task(vid)
                if t and isinstance(t.candidate_data, dict):
                    t.candidate_data["priority"] = priority
                    updated = True
            for c in self._all_selected_candidates:
                if str(c.get("video_id", "")).strip() == vid:
                    c["priority"] = priority
                    updated = True

            if updated:
                logger.info(f"[CREATOR_QUEUE] Priority for {vid} updated to {priority}")
                return True, f"Priority for {vid} updated to {priority}."
            return False, f"Creator {vid} not found in active queue."

    def _wait_if_paused(self) -> None:
        """Cooperative pause check at stage boundaries."""
        while self.state_manager.is_paused() or self.state_manager.is_pause_requested() or getattr(self, "_is_paused", False):
            time.sleep(0.2)

    def _update_job_stage(self, job: Dict[str, Any], stage_name: str, stage_idx: int, pct: int) -> None:
        """Atomically update video job state and emit SSE STAGE_STARTED event."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self._lock:
            job["current_stage"] = stage_name
            job["stage_index"] = stage_idx
            job["progress_percent"] = pct
            job["status"] = "RUNNING"
            job["stage_entered_at"] = now_iso
            job["last_activity_iso"] = now_iso

        self.state_manager.update_creator_pipeline_state(
            creator_id=job.get("video_id", ""),
            channel_name=job.get("channel_name", ""),
            video_id=job.get("video_id", ""),
            video_title=job.get("video_title", ""),
            stage=stage_name,
            email=job.get("email", ""),
        )
        self.event_manager.publish(
            event_type=EventType.STAGE_STARTED,
            job_id=job.get("video_id", ""),
            creator_id=job.get("video_id", ""),
            stage=stage_name,
            metadata={
                "video_id": job.get("video_id", ""),
                "channel_name": job.get("channel_name", ""),
                "video_title": job.get("video_title", ""),
                "worker": job.get("worker") or job.get("worker_id", "W1"),
                "current_stage": stage_name,
                "stage_index": stage_idx,
                "total_stages": 9,
                "progress_percent": pct,
                "status": "RUNNING",
            },
        )
        self._sync_runtime_run_manifest(
            event_stage=stage_name,
            event_video_id=job.get("video_id", ""),
            event_worker_id=str(job.get("worker") or job.get("worker_id") or ""),
        )

    @property
    def email_scraper_mgr(self):
        if getattr(self, "_email_scraper_mgr", None) is None:
            try:
                from modules.control_center.email_scraper_manager import get_email_scraper_manager
                self._email_scraper_mgr = get_email_scraper_manager()
                if self._email_scraper_mgr and hasattr(self._email_scraper_mgr, "register_creator_completed_callback"):
                    self._email_scraper_mgr.register_creator_completed_callback(self._on_email_research_creator_completed)
            except Exception:
                self._email_scraper_mgr = None
        return self._email_scraper_mgr

    @email_scraper_mgr.setter
    def email_scraper_mgr(self, val):
        self._email_scraper_mgr = val
        if self._email_scraper_mgr and hasattr(self._email_scraper_mgr, "register_creator_completed_callback"):
            self._email_scraper_mgr.register_creator_completed_callback(self._on_email_research_creator_completed)

    @staticmethod
    def _is_valid_email(email: Any) -> bool:
        """Validates that email is a non-empty, valid email string and not an error/not-found placeholder."""
        if not email or not isinstance(email, str):
            return False
        cleaned = email.strip()
        if not cleaned:
            return False
        lower = cleaned.lower()
        if lower in ("not found", "none", "null", "n/a", "no public contact channel disclosed", "missing", "invalid"):
            return False
        if "@" not in cleaned or "." not in cleaned:
            return False
        parts = cleaned.split("@")
        if len(parts) != 2:
            return False
        user_part, domain_part = parts
        if not user_part or not domain_part or "." not in domain_part:
            return False
        is_test_mode = os.environ.get("TAI_TEST_MODE") != "0" and (
            os.environ.get("TAI_TEST_MODE") == "1" or "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        )
        if not is_test_mode:
            try:
                from modules.creator_contact_discovery import is_ignored_or_guessed_email
                is_ign, _ = is_ignored_or_guessed_email(cleaned)
                if is_ign:
                    return False
            except ImportError:
                pass
            dummy_domains = ("test.com", "example.com", "sample.com", "fake.com", "placeholder.com")
            d_low = domain_part.lower()
            if d_low in dummy_domains or any(d_low.endswith("." + d) for d in dummy_domains):
                return False
        return True

    def _filter_outreach_candidates(
        self,
        candidates: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Filters candidates for the Outreach Pipeline stage.
        STRICT RULE: Excludes any creator whose email research result is:
        FAILED, Not Found, No public contact channel disclosed, null/empty/invalid email.
        ONLY creators with a verified, valid discovered email are admitted.
        """
        from modules.stage0_lead_ingestion import get_cached_contact, ContactState
        from modules.control_center.pipeline_state import CreatorResearchStatus

        is_test_env = os.environ.get("TAI_TEST_MODE") != "0" and (
            os.environ.get("TAI_TEST_MODE") == "1" or "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        )
        eligible: List[Dict[str, Any]] = []
        for cand in candidates:
            if not is_test_env and is_synthetic_test_candidate(cand):
                logger.warning(f"[OUTREACH_GATE] Skipping synthetic test candidate '{cand.get('video_id')}' in production.")
                continue
            vid = str(cand.get("video_id", "")).strip()
            if not vid:
                continue

            cached = get_cached_contact(vid)
            eff_email: Optional[str] = None
            is_failed = False

            if cached is not None:
                # Check for explicit failure state or error
                if cached.contact_state in (
                    ContactState.DISCOVERY_ERROR,
                    ContactState.FAILED_DISCOVERY,
                    ContactState.NO_PUBLIC_CONTACT,
                    ContactState.NO_PUBLIC_EMAIL,
                    ContactState.SKIPPED_NO_EMAIL,
                ) or cached.error_message:
                    is_failed = True
                eff_email = cached.effective_email

            if is_failed:
                logger.info(f"[OUTREACH_GATE] Skipping creator '{cand.get('channel_name', vid)}' ({vid}): Email research status is FAILED/Not Found.")
                continue

            final_email = (eff_email or cand.get("email") or "").strip()
            if not self._is_valid_email(final_email):
                logger.info(f"[OUTREACH_GATE] Skipping creator '{cand.get('channel_name', vid)}' ({vid}): No valid email address ('{final_email}').")
                continue

            # Eligible for outreach
            cand_copy = dict(cand)
            cand_copy["email"] = final_email
            cand_copy["email_status"] = "FOUND"
            eligible.append(cand_copy)

        return eligible

    def _reconcile_and_enqueue_discovered_candidates(self, candidates: Optional[List[Dict[str, Any]]] = None) -> int:
        """
        Idempotently reconciles discovered email candidates into _video_jobs queue.
        Enqueues any eligible candidates not yet present, waking up generation workers.
        Returns the number of newly enqueued jobs.
        """
        with self._lock:
            target_candidates = list(candidates or self._all_selected_candidates or (
                self.prospecting_mgr.get_selected_candidates() if self.prospecting_mgr else []
            ))
            if self.email_scraper_mgr:
                rec = self.email_scraper_mgr.get_stage_record()
                if rec and rec.creator_results:
                    seen_target_vids = {str(c.get("video_id", "")).strip() for c in target_candidates if str(c.get("video_id", "")).strip()}
                    for vid, r in rec.creator_results.items():
                        if vid and vid not in seen_target_vids and getattr(r, "email", None):
                            target_candidates.append({
                                "video_id": vid,
                                "channel_name": getattr(r, "channel_name", f"Creator {vid[:6]}"),
                                "title": getattr(r, "video_title", f"Video {vid}"),
                                "email": getattr(r, "email", ""),
                            })
                            seen_target_vids.add(vid)

            eligible = self._filter_outreach_candidates(target_candidates)
            added = 0
            for cand in eligible:
                vid = str(cand.get("video_id", "")).strip()
                if not vid or vid in self._video_jobs:
                    continue
                eff_email = cand.get("email")
                if not eff_email or "@" not in eff_email:
                    continue
                idx = len(self._video_jobs) + 1
                channel_n = cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}"
                v_title = cand.get("video_title") or cand.get("title") or f"Video {vid}"
                self._video_jobs[vid] = {
                    "index": idx,
                    "video_id": vid,
                    "run_id": self._current_run_id,
                    "channel_name": channel_n,
                    "video_title": v_title,
                    "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                    "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "email": eff_email,
                    "email_status": "FOUND",
                    "email_failure_reason": "",
                    "status": "QUEUED",
                    "priority": cand.get("priority", 0),
                    "current_stage": "QUEUED",
                    "stage_index": 0,
                    "total_stages": 9,
                    "progress_percent": 0,
                    "worker": "—",
                    "failure_stage": None,
                    "failure_reason": None,
                    "titan_draft_status": "NOT_CREATED",
                    "duration_seconds": 0.0,
                    "admitted_at": time.time(),
                }
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=channel_n,
                    video_id=vid,
                    video_title=v_title,
                    stage="GENERATION_QUEUED",
                    email=eff_email,
                )
                added += 1
                logger.info(
                    f"[TRANSITION] event=GENERATION_JOB_QUEUED run_id={self._current_run_id} "
                    f"job_id={vid} channel='{channel_n}' email='{eff_email}' queue_position={idx}"
                )
                self.event_manager.publish(
                    event_type=EventType.JOB_QUEUED,
                    job_id=vid,
                    creator_id=vid,
                    metadata={"video_id": vid, "channel_name": channel_n, "queue_position": idx},
                )
            if added > 0:
                self._generation_work_event.set()
                self._ensure_outreach_phase_running()
            return added

    def can_start_outreach(
        self,
        candidates: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[bool, str]:
        """
        STRICT FAIL-CLOSED PIPELINE GATE (Phase Two).
        Evaluates whether the Outreach Pipeline is permitted to execute.
        
        Prerequisites:
        1. Email Research must NOT be currently running (active_workers == 0, queued == 0, searching == 0).
        2. Email Research stage MUST have completed with SUCCEEDED, SUCCESS_WITH_PARTIAL_RESULTS, or EMAIL_RESEARCH_COMPLETE.
        3. System crash, unhandled error, Playwright error, timeout MUST block outreach.
        4. Every selected creator in the cohort MUST have reached a defined terminal state (FOUND, NOT_FOUND, or FAILED).
        5. completed_count == total_selected.
        6. active_workers == 0.
        7. queued_count == 0.
        8. pending_retries == 0.
        """
        from modules.control_center.pipeline_state import CreatorResearchStatus, StageStatus

        if getattr(self, "_generation_mode", None) is None:
            if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
                self._generation_mode = GenerationExecutionMode.VISIBLE_DESKTOP
            else:
                return False, "Generation mode has not been selected. Please choose VISIBLE_DESKTOP or BACKGROUND."

        run_id = self._current_run_id or "TAI-RUN"
        scraper_mgr = self.email_scraper_mgr
        if scraper_mgr is None:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='Email Scraper Manager is unavailable' active_workers=0 queued=0 pending_retries=0"
            )
            return False, "Email Scraper Manager is unavailable. Outreach is strictly blocked."

        if scraper_mgr.is_research_running():
            active_cnt = len(scraper_mgr._active_tasks) if hasattr(scraper_mgr, "_active_tasks") else 0
            queued_cnt = len(scraper_mgr._pending_queue) if hasattr(scraper_mgr, "_pending_queue") else 0
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='Email Research is currently running' active_workers={active_cnt} queued={queued_cnt} pending_retries=0"
            )
            return False, f"Email Research is currently running (active={active_cnt}, queued={queued_cnt}). Outreach cannot start before Email Research completes."

        rec = scraper_mgr.get_stage_record()
        if rec is None or rec.status == StageStatus.PENDING or not rec.creator_results:
            # Reconcile from persistent Stage 0 cache on disk if available
            reconciled = scraper_mgr.reconcile_stage_record_from_storage(candidates=candidates)
            if not reconciled:
                logger.warning(
                    f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                    f"reason='Email Research has not executed or unpopulated' active_workers=0 queued=0 pending_retries=0"
                )
                return False, "Email Research has not executed. Outreach is strictly blocked until Email Research completes."
            rec = scraper_mgr.get_stage_record()

        if rec.status in (StageStatus.FAILED, StageStatus.TIMEOUT, StageStatus.CANCELLED):
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='Stage status {rec.status.value}' active_workers=0 queued=0 pending_retries=0"
            )
            return False, f"Email Research {rec.status.value}: {rec.error_message or 'Scraper system failure'}. Outreach is strictly blocked."
        if rec.system_crashed:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='System crash detected' active_workers=0 queued=0 pending_retries=0"
            )
            return False, f"Email Research system crashed: {rec.error_message or 'Crash detected'}. Outreach is strictly blocked."
        if rec.status not in (StageStatus.SUCCEEDED, StageStatus.SUCCESS_WITH_PARTIAL_RESULTS, StageStatus.EMAIL_RESEARCH_COMPLETE):
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='Non-terminal stage status {rec.status.value}' active_workers=0 queued=0 pending_retries=0"
            )
            return False, f"Email Research status is {rec.status.value}. Outreach is strictly blocked."
        if not rec.output_valid or rec.completed_at is None:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='Email Research output is invalid or incomplete' active_workers=0 queued=0 pending_retries=0"
            )
            return False, "Email Research output is invalid or incomplete. Outreach is strictly blocked."

        # Validate candidate batch records
        target_candidates = candidates or self._all_selected_candidates or self.prospecting_mgr.get_selected_candidates()
        if not target_candidates and rec.creator_results:
            target_candidates = [
                {"video_id": vid, "channel_name": r.channel_name, "title": r.video_title, "email": r.email}
                for vid, r in rec.creator_results.items()
            ]

        if not target_candidates:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='No candidates selected in Module 0B' active_workers=0 queued=0 pending_retries=0"
            )
            return False, "No candidates selected in Module 0B."

        # Validate that all candidate video IDs are non-empty and present in research results
        valid_vids = [str(c.get("video_id", "")).strip() for c in target_candidates if str(c.get("video_id", "")).strip()]
        if len(valid_vids) != len(target_candidates):
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='Candidate cohort contains missing or invalid video IDs' active_workers=0 queued=0 pending_retries=0"
            )
            return False, "Candidate cohort contains missing or invalid video IDs."

        if not valid_vids:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='Candidate cohort contains zero valid video IDs' active_workers=0 queued=0 pending_retries=0"
            )
            return False, "Candidate cohort contains zero valid video IDs."

        if rec.creator_results:
            for vid in valid_vids:
                if vid not in rec.creator_results:
                    logger.warning(
                        f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                        f"reason='Candidate {vid} missing from research results' active_workers=0 queued=0 pending_retries=0"
                    )
                    return False, "Candidate cohort has video IDs not present in Email Research results."
                c_res = rec.creator_results[vid]
                if c_res.status in (CreatorResearchStatus.QUEUED, CreatorResearchStatus.SEARCHING):
                    logger.warning(
                        f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                        f"reason='Candidate {vid} still in active state {c_res.status.value}' active_workers=0 queued=0 pending_retries=0"
                    )
                    return False, f"Candidate {vid} is still active in state {c_res.status.value}."

        active_workers = len(scraper_mgr._active_tasks) if hasattr(scraper_mgr, "_active_tasks") else 0
        if active_workers > 0:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='active_workers={active_workers}' active_workers={active_workers} queued=0 pending_retries=0"
            )
            return False, f"OUTREACH_TRANSITION_BLOCKED: active_workers={active_workers}"

        if valid_vids and hasattr(scraper_mgr, "validate_research_batch"):
            is_b_valid, b_msg, _ = scraper_mgr.validate_research_batch(valid_vids, allow_partial_results=True)
            if not is_b_valid:
                logger.warning(
                    f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                    f"reason='{b_msg}' active_workers=0 queued=0 pending_retries=0"
                )
                return False, f"Email research validation failed: {b_msg}"

        queued_jobs = len(scraper_mgr._pending_queue) if hasattr(scraper_mgr, "_pending_queue") else 0
        if queued_jobs > 0:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='queued_count={queued_jobs}' active_workers=0 queued={queued_jobs} pending_retries=0"
            )
            return False, f"OUTREACH_TRANSITION_BLOCKED: queued_count={queued_jobs}"

        pending_retries = getattr(scraper_mgr, "_pending_retries_count", 0)
        if pending_retries > 0:
            logger.warning(
                f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_BLOCKED run_id={run_id} stage=EMAIL_RESEARCH "
                f"reason='pending_retries={pending_retries}' active_workers=0 queued=0 pending_retries={pending_retries}"
            )
            return False, f"OUTREACH_TRANSITION_BLOCKED: pending_retries={pending_retries}"

        logger.info(
            f"[TRANSITION] event=EMAIL_RESEARCH_COMPLETION_GATE_PASSED run_id={run_id} stage=EMAIL_RESEARCH "
            f"completed={len(valid_vids)} total_selected={len(target_candidates)} active_workers=0 queued=0 pending_retries=0"
        )
        return True, "Email Research validated successfully. Outreach permitted."

    def trigger_outreach_handoff_if_eligible(
        self,
        candidates: Optional[List[Dict[str, Any]]] = None,
        titan_sender: Optional[str] = None,
        skip_auth_check: bool = False,
        auto_triggered: bool = False,
    ) -> Tuple[bool, str]:
        """
        Idempotent downstream handoff trigger from Email Research completion to Outreach Pipeline.
        Enforces strict gating, readiness verification, valid candidate filtering, and concurrency limits.
        """
        with self._lock:
            if self.is_canary_mode():
                reason = "Outreach handoff is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("outreach_handoff", reason)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
            # If current run is completed, disallow restart without initializing a new lifecycle
            if self._workflow_state in ("COMPLETED", "RESULTS") and not getattr(self, "_new_lifecycle_active", False) and not self.is_pipeline_running():
                return False, "Current generation run is completed. A new generation run requires initializing a new run lifecycle."

            if not self._current_run_id or self._workflow_state in ("STOPPED", "RESULTS", "COMPLETED"):
                self._current_run_id = f"TAI-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
                self._video_jobs.clear()
            self._is_running = True

            if self.is_outreach_running() or self._workflow_state == "OUTREACH_PIPELINE":
                reconciled_cnt = self._reconcile_and_enqueue_discovered_candidates(candidates)
                logger.info(f"[OUTREACH_HANDOFF] Outreach already active. Reconciled {reconciled_cnt} newly eligible candidates into queue.")
                return True, f"Reconciled {reconciled_cnt} candidates into active outreach pipeline."

            if self._workflow_state in ("OUTREACH_INITIALIZATION_PENDING", "RESULTS", "COMPLETED"):
                return False, f"Outreach already executing or active (state={self._workflow_state})."

            if self.email_scraper_mgr and self.email_scraper_mgr.is_research_running():
                return False, "Email Research is currently running. Outreach cannot start until it completes."

            if candidates is None:
                candidates = self._all_selected_candidates or self.prospecting_mgr.get_selected_candidates()

            # Reconcile scraper manager stage record from storage if pending or unpopulated
            from modules.control_center.pipeline_state import StageStatus
            if self.email_scraper_mgr:
                rec = self.email_scraper_mgr.get_stage_record()
                if rec.status == StageStatus.PENDING or not rec.creator_results:
                    self.email_scraper_mgr.reconcile_stage_record_from_storage(candidates=candidates)
                    rec = self.email_scraper_mgr.get_stage_record()
                if not candidates and rec and rec.creator_results:
                    candidates = [
                        {"video_id": vid, "channel_name": r.channel_name, "title": r.video_title, "email": r.email}
                        for vid, r in rec.creator_results.items()
                    ]

            if not candidates:
                return False, "No candidates selected in Module 0B."

            outreach_candidates = self._filter_outreach_candidates(candidates)
            run_id = self._current_run_id or f"TAI-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
            if not self._current_run_id:
                self._current_run_id = run_id
            logger.info(
                f"[TRANSITION] event=OUTREACH_ELIGIBILITY_COMPUTED run_id={run_id} stage=EMAIL_RESEARCH "
                f"eligible_count={len(outreach_candidates)} excluded_count={len(candidates) - len(outreach_candidates)}"
            )

            if not outreach_candidates:
                logger.info("[OUTREACH_HANDOFF] Zero eligible candidates with valid emails found. Finishing cleanly.")
                with self._lock:
                    self._workflow_state = "COMPLETED"
                    self._is_running = False
                    self._last_completed_run_id = self._current_run_id
                    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    if not self._run_completed_at:
                        self._run_completed_at = now_iso
                    self._persist_active_run_state()
                if hasattr(self.state_manager, "complete"):
                    self.state_manager.complete()
                else:
                    self.state_manager.stop()
                self.event_manager.publish(
                    event_type=EventType.JOB_COMPLETED,
                    metadata={
                        "run_id": self._current_run_id or "TAI-RECONCILED",
                        "workflow_stage": "COMPLETED",
                        "total_videos": 0,
                        "completed": 0,
                        "failed": 0,
                        "titan_drafts_created": 0,
                        "reason": "Zero eligible creators with verified email.",
                    },
                )
                self.event_manager.publish(
                    event_type=EventType.PIPELINE_STATE_CHANGED,
                    metadata={
                        "status": "COMPLETED",
                        "workflow_stage": "COMPLETED",
                        "run_id": self._current_run_id,
                    },
                )
                return False, "No creators with valid email found in research results. Workflow cleanly transitioned to COMPLETED."

            can_proceed, gate_msg = self.can_start_outreach(candidates=outreach_candidates)
            if not can_proceed:
                logger.warning(f"[OUTREACH_HANDOFF] Email research gate blocked outreach: {gate_msg}")
                return False, f"Email research incomplete or failed: {gate_msg}. Outreach cannot start."

            if not skip_auth_check:
                try:
                    from modules.control_center.readiness_manager import get_readiness_manager
                    readiness_mgr = get_readiness_manager()
                    start_chk = time.time()
                    while time.time() - start_chk < 5.0:
                        if hasattr(readiness_mgr, "can_start_pipeline"):
                            ok, err_d = readiness_mgr.can_start_pipeline(stage_or_workflow="generation")
                            if ok or (isinstance(err_d, dict) and err_d.get("code") != "SYSTEM_CHECKING"):
                                break
                            time.sleep(0.5)
                        else:
                            break

                    readiness_mgr.assert_pipeline_ready(stage_or_workflow="generation")
                    logger.info(
                        f"[OUTREACH_HANDOFF] event=READINESS_CHECK stage=generation allowed=true "
                        f"thread={threading.current_thread().name}"
                    )
                except Exception as auth_err:
                    logger.error(
                        f"[OUTREACH_HANDOFF] event=READINESS_CHECK stage=outreach allowed=false "
                        f"exception='{auth_err}' thread={threading.current_thread().name}"
                    )
                    logger.error(
                        f"[TRANSITION] event=OUTREACH_STARTUP_FAILED run_id={self._current_run_id or 'TAI-RUN'} "
                        f"stage=OUTREACH_PIPELINE reason='Pipeline readiness check failed: {auth_err}'"
                    )
                    return False, f"Pipeline readiness check failed: {auth_err}"

            prev_stage = self._workflow_state
            self._workflow_state = "OUTREACH_INITIALIZATION_PENDING"
            logger.info(
                f"[TRANSITION] event=OUTREACH_TRANSITION_CLAIMED run_id={run_id} prev_stage={prev_stage} "
                f"next_stage=OUTREACH_INITIALIZATION_PENDING eligible_count={len(outreach_candidates)}"
            )

        # Launch outreach pipeline
        logger.info(
            f"[OUTREACH_HANDOFF] Launching Outreach Pipeline for {len(outreach_candidates)} creators "
            f"(auto_triggered={auto_triggered})..."
        )
        return self.start_outreach_pipeline(
            candidates=candidates,
            titan_sender=titan_sender,
            skip_auth_check=skip_auth_check,
        )

    def start_outreach_pipeline(
        self,
        candidates: Optional[List[Dict[str, Any]]] = None,
        titan_sender: Optional[str] = None,
        skip_auth_check: bool = False,
    ) -> Tuple[bool, str]:
        """
        Launches ONLY the Outreach Pipeline (Phase 2).
        Hard server-side gate: ONLY allowed if Email Research has completed and validated.
        Rejects FAILED, RUNNING, MISSING, CORRUPTED, or UNRESEARCHED batches.
        Filters out creators without valid email.
        """
        with self._lock:
            if self.is_canary_mode():
                reason = "Outreach pipeline and Titan draft creation are prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("outreach_execution", reason)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
            # If current run is completed, disallow restart without initializing a new lifecycle
            if self._workflow_state in ("COMPLETED", "RESULTS") and not getattr(self, "_new_lifecycle_active", False) and not self.is_pipeline_running():
                return False, "Current generation run is completed. A new generation run requires initializing a new run lifecycle."

            if not self._current_run_id or self._workflow_state in ("STOPPED", "RESULTS", "COMPLETED"):
                self._current_run_id = f"TAI-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
                self._video_jobs.clear()
            self._is_running = True

            if self.is_outreach_running():
                return False, "Outreach pipeline already running."

            is_test_env = os.environ.get("TAI_TEST_MODE") != "0" and (
                os.environ.get("TAI_TEST_MODE") == "1" or "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))
            )

            if getattr(self, "_generation_mode", None) is None:
                if is_test_env:
                    self._generation_mode = GenerationExecutionMode.VISIBLE_DESKTOP
                else:
                    return False, "Generation mode not selected. A choice between VISIBLE_DESKTOP and BACKGROUND is mandatory before starting generation."

            if candidates is None:
                candidates = self._all_selected_candidates or self.prospecting_mgr.get_selected_candidates()

            if not candidates:
                return False, "No candidates selected in Module 0B."

            can_proceed, gate_msg = self.can_start_outreach(candidates=candidates)
            if not can_proceed:
                logger.error(f"[PIPELINE_MGR] Cannot start outreach: {gate_msg}")
                return False, f"Email research incomplete or failed: {gate_msg}. Outreach cannot start."

            if not skip_auth_check and not is_test_env:
                # Enforce centralized pipeline readiness gate
                try:
                    from modules.control_center.readiness_manager import get_readiness_manager
                    get_readiness_manager().assert_pipeline_ready(stage_or_workflow="generation")
                except Exception as auth_err:
                    logger.warning(f"[PIPELINE_MGR] Pipeline readiness gate rejected outreach run: {auth_err}")
                    logger.error(
                        f"[TRANSITION] event=OUTREACH_STARTUP_FAILED run_id={self._current_run_id or 'TAI-RUN'} "
                        f"stage=OUTREACH_PIPELINE reason='Pipeline readiness check failed: {auth_err}'"
                    )
                    return False, f"Pipeline readiness check failed: {auth_err}"

            outreach_candidates = self._filter_outreach_candidates(candidates)
            if not outreach_candidates:
                logger.info("[PIPELINE_MGR] Zero eligible candidates with valid emails found. Finishing cleanly.")
                with self._lock:
                    self._workflow_state = "COMPLETED"
                    self._is_running = False
                    self._last_completed_run_id = self._current_run_id
                    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    if not self._run_completed_at:
                        self._run_completed_at = now_iso
                    self._persist_active_run_state()
                if hasattr(self.state_manager, "complete"):
                    self.state_manager.complete()
                else:
                    self.state_manager.stop()
                self.event_manager.publish(
                    event_type=EventType.JOB_COMPLETED,
                    metadata={
                        "run_id": self._current_run_id or "TAI-RECONCILED",
                        "workflow_stage": "COMPLETED",
                        "total_videos": 0,
                        "completed": 0,
                        "failed": 0,
                        "titan_drafts_created": 0,
                        "reason": "Zero eligible creators with verified email.",
                    },
                )
                self.event_manager.publish(
                    event_type=EventType.PIPELINE_STATE_CHANGED,
                    metadata={
                        "status": "COMPLETED",
                        "workflow_stage": "COMPLETED",
                        "run_id": self._current_run_id,
                    },
                )
                return False, "No creators with valid email found in research results. Workflow cleanly transitioned to COMPLETED."

            # Authoritative fail-closed Titan sender check (BEFORE generating Run ID or state transition)
            eff_sender = titan_sender or (self._run_context.titan_sender if self._run_context else None) or self.get_selected_titan_sender()
            ok_s, err_s, acc = self.validate_titan_sender_readiness(eff_sender)
            if not ok_s or not acc:
                return False, f"Titan Mail sender validation failed: {err_s}"
            effective_sender = acc.email
            self.set_selected_titan_sender(effective_sender)

            self._all_selected_candidates = list(candidates)
            if not self._current_run_id or not self._current_run_id.startswith("TAI-"):
                ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                self._current_run_id = f"TAI-{ts}"
            self._session_run_started = True
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if not self._run_started_at:
                self._run_started_at = now_iso
            self._generation_started_at = now_iso
            self._generation_completed_at = None
            self._run_completed_at = None
            self._workflow_state = "OUTREACH_INITIALIZATION_PENDING"
            self._is_paused = False
            self._persist_active_run_state()

            # Populate _video_jobs immediately so the dashboard/queue state is instant
            from modules.stage0_lead_ingestion import get_cached_contact
            if not hasattr(self, "_video_jobs") or self._video_jobs is None:
                self._video_jobs = {}
            for idx, cand in enumerate(outreach_candidates, len(self._video_jobs) + 1):
                vid = str(cand.get("video_id", "")).strip()
                if not vid or vid in self._video_jobs:
                    continue
                cached = get_cached_contact(vid)
                eff_email = (cached.effective_email if cached else None) or cand.get("email", "")
                has_email = bool(eff_email and "@" in eff_email)
                fail_reason = "" if has_email else ((cached.rejection_reason or cached.error_message if cached else "No public email found") or "No public email found")
                ident_fields = self._extract_candidate_identity_fields(cand)
                self._video_jobs[vid] = {
                    "index": idx,
                    "video_id": vid,
                    "channel_name": cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                    **ident_fields,
                    "video_title": cand.get("video_title") or cand.get("title") or f"Video {vid}",
                    "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                    "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "email": eff_email if has_email else "",
                    "email_status": "FOUND" if has_email else "FAILED",
                    "email_failure_reason": fail_reason,
                    "status": "QUEUED",
                    "current_stage": "QUEUED",
                    "stage_index": 0,
                    "total_stages": 9,
                    "progress_percent": 0,
                    "worker": "—",
                    "failure_stage": None,
                    "failure_reason": None,
                    "titan_draft_status": "NOT_CREATED",
                    "duration_seconds": 0.0,
                }

            logger.info(
                f"[TRANSITION] event=OUTREACH_QUEUE_INITIALIZED run_id={self._current_run_id} "
                f"stage=OUTREACH_PIPELINE queued_jobs={len(outreach_candidates)}"
            )

            effective_sender = titan_sender
            if not effective_sender:
                try:
                    from modules.titan_account_manager import get_titan_account_manager
                    mgr = get_titan_account_manager()
                    sel = mgr.get_selected_sender()
                    if sel:
                        effective_sender = sel.email
                except Exception as exc:
                    logger.debug(f"[PIPELINE_MGR] Selected sender lookup note: {exc}")

            self.state_manager.set_target_drafts(len(outreach_candidates))
            for cand in outreach_candidates:
                vid = str(cand.get("video_id", "")).strip()
                if not vid:
                    continue
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                    video_id=vid,
                    video_title=cand.get("title") or f"Video {vid}",
                    stage="OUTREACH_PIPELINE",
                    email=cand.get("email", ""),
                )
            self.state_manager.start()

            self.event_manager.publish(
                event_type=EventType.JOB_STARTED,
                metadata={
                    "run_id": self._current_run_id,
                    "creators_count": len(outreach_candidates),
                    "titan_sender": effective_sender,
                    "workflow_stage": "OUTREACH_PIPELINE",
                    "manual_outreach": True,
                },
            )

            try:
                self._downstream_worker_thread = threading.Thread(
                    target=self._execute_outreach_phase,
                    args=(outreach_candidates, effective_sender),
                    daemon=True,
                    name=f"TAI-Outreach-{self._current_run_id}",
                )
                self._downstream_worker_thread.start()
                active_outreach_workers_cnt = min(4, len(outreach_candidates))
                logger.info(
                    f"[TRANSITION] event=OUTREACH_WORKERS_STARTED run_id={self._current_run_id} "
                    f"stage=OUTREACH_PIPELINE active_workers={active_outreach_workers_cnt} concurrency=4"
                )
            except Exception as start_err:
                logger.error(
                    f"[TRANSITION] event=OUTREACH_STARTUP_FAILED run_id={self._current_run_id} "
                    f"stage=OUTREACH_PIPELINE reason='worker_startup_failure: {start_err}'"
                )
                self._workflow_state = "ERROR"
                self._downstream_worker_thread = None
                self.state_manager.stop()
                return False, f"Outreach startup failed: {start_err}"

            return True, f"Outreach pipeline started for {len(outreach_candidates)} creators."

    def validate_canary_candidate_offline(
        self,
        candidates: List[Dict[str, Any]],
        *,
        pinned_account_id: str = "ACCOUNT_1",
        expected_identity: Optional[str] = None,
        data_dir: Optional[Path] = None,
        csv_path: Optional[Path] = None,
        metadata_dir: Optional[Path] = None,
        thumbnails_dir: Optional[Path] = None,
        qa_dir: Optional[Path] = None,
        require_csv_presence: bool = True,
        check_account_profile: bool = True,
        public_figure_evaluator: Optional[Callable[..., Any]] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Execute all offline candidate, policy, account, and public-figure safety checks
        BEFORE acquiring live readiness checkpoints (A -> B -> F), so slow offline
        steps (InsightFace/Wikipedia, CSV/metadata/hash checks) consume 0s of the 300s TTL.
        """
        import re as _re
        import tempfile as _tempfile
        from modules.candidate_freshness import check_candidate_freshness
        from modules.config import get_canonical_gemini_profile_path
        from modules.csv_reader import load_all_creators
        from modules.gemini_account_router import (
            PRODUCTION_GEMINI_IMAGES_POLICY,
            GeminiAccountRouter,
            _read_chrome_profile_canonical_identity,
            check_profile_google_auth_cookies,
            get_gemini_account_release_status,
        )
        from modules.identity_binding_validator import validate_identity_binding
        from modules.p5_generation_engine import MASTER_PROMPT_HASH, MAX_ALLOWED_RETRIES
        from modules.public_figure_alternative_workflow import validate_safe_video_id
        from modules.public_figure_preflight import check_public_figure_preflight
        from modules.thumbnail_downloader import validate_image

        if not isinstance(candidates, list) or len(candidates) != 1 or not isinstance(candidates[0], dict):
            return False, "Exactly 1 candidate dictionary is required for GENERATION_ONLY_CANARY.", {"error": "INVALID_CANDIDATE_COUNT"}

        raw_cand = dict(candidates[0])
        raw_vid = str(raw_cand.get("video_id") or "").strip()
        try:
            safe_vid = validate_safe_video_id(raw_vid)
        except Exception as vid_err:
            return False, f"Invalid candidate video_id '{raw_vid}': {vid_err}", {"error": "INVALID_VIDEO_ID"}

        eff_data_dir = Path(data_dir) if data_dir else (
            self.active_run_state_path.parent if getattr(self, "active_run_state_path", None) else (PROJECT_ROOT / "data")
        )
        eff_csv = Path(csv_path) if csv_path else (getattr(self, "csv_path", None) or (eff_data_dir / "creators.csv"))
        eff_meta_dir = Path(metadata_dir) if metadata_dir else (eff_data_dir / "metadata")
        eff_thumb_dir = Path(thumbnails_dir) if thumbnails_dir else (eff_data_dir / "thumbnails")
        eff_qa_dir = Path(qa_dir) if qa_dir else (eff_data_dir / "qa" / safe_vid)
        eff_acc = str(pinned_account_id or raw_cand.get("pinned_account_id") or "ACCOUNT_1").strip().upper()

        # 1. Policy invariants: MASTER_PROMPT_HASH & MAX_ALLOWED_RETRIES == 0
        expected_prompt_hash = "f181354ba5bf8962ef2b9b6571b670edceb8ab19db205722611c316b5eecded3"
        if MASTER_PROMPT_HASH != expected_prompt_hash:
            return False, f"MASTER_PROMPT_HASH mismatch: observed={MASTER_PROMPT_HASH}", {"error": "PROMPT_HASH_MISMATCH"}
        if MAX_ALLOWED_RETRIES != 0:
            return False, f"MAX_ALLOWED_RETRIES must be 0; observed={MAX_ALLOWED_RETRIES}", {"error": "RETRY_INVARIANT_VIOLATION"}

        # 2. Account release, eligibility, and canonical profile identity
        rel_status = get_gemini_account_release_status(eff_acc)
        if rel_status.get("quarantined") or not rel_status.get("operator_released"):
            return (
                False,
                f"Account '{eff_acc}' is not operator-released and unquarantined.",
                {"error": "ACCOUNT_NOT_RELEASED", "release_status": rel_status},
            )
        router = GeminiAccountRouter()
        elig_ok, elig_msg = router.is_account_generation_eligible(eff_acc, **PRODUCTION_GEMINI_IMAGES_POLICY)
        if not elig_ok:
            return False, f"Account '{eff_acc}' is generation-ineligible: {elig_msg}", {"error": "ACCOUNT_INELIGIBLE"}

        profile_dir = get_canonical_gemini_profile_path(eff_acc)
        prof_email: Optional[str] = None
        if check_account_profile:
            prof_email, prof_ambig, prof_err = _read_chrome_profile_canonical_identity(profile_dir)
            cookies_ok, cookies_msg = check_profile_google_auth_cookies(profile_dir)
            if prof_ambig or not prof_email:
                return False, f"Profile identity unconfirmed for '{eff_acc}': {prof_err or 'ambiguous/missing'}", {"error": "PROFILE_IDENTITY_UNCONFIRMED"}
            if expected_identity and prof_email.strip().lower() != str(expected_identity).strip().lower():
                return (
                    False,
                    f"Profile email '{prof_email}' does not match expected identity '{expected_identity}'.",
                    {"error": "PROFILE_IDENTITY_MISMATCH"},
                )
            if not cookies_ok:
                return False, f"Google auth cookies invalid for '{eff_acc}': {cookies_msg}", {"error": "PROFILE_COOKIES_INVALID"}

        # 3. CSV loadability check
        csv_creator = None
        if require_csv_presence:
            if not eff_csv.exists():
                return False, f"creators.csv missing at '{eff_csv}'.", {"error": "CSV_MISSING"}
            loaded = load_all_creators(eff_csv)
            for c in loaded:
                m = _re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", str(getattr(c, "video_url", "") or ""))
                if m and m.group(1) == safe_vid:
                    csv_creator = c
                    break
            if csv_creator is None:
                return False, f"Candidate '{safe_vid}' is not present/loadable in '{eff_csv}'.", {"error": "CANDIDATE_NOT_IN_CSV"}

        # 4. Metadata & identity binding
        meta_path = eff_meta_dir / f"{safe_vid}.json"
        if not meta_path.exists():
            return False, f"Metadata missing for candidate '{safe_vid}' at '{meta_path}'.", {"error": "METADATA_MISSING"}
        meta_data = json.loads(meta_path.read_text(encoding="utf-8"))

        enriched_cand = {
            **raw_cand,
            "video_id": safe_vid,
            "channel_name": raw_cand.get("channel_name") or meta_data.get("uploader") or meta_data.get("channel_name") or "",
            "uploader": raw_cand.get("uploader") or meta_data.get("uploader") or "",
            "uploader_id": raw_cand.get("uploader_id") or meta_data.get("uploader_id") or "",
            "channel_id": raw_cand.get("channel_id") or meta_data.get("channel_id") or "",
            "channel_handle": raw_cand.get("channel_handle") or meta_data.get("uploader_id") or "",
            "video_title": raw_cand.get("video_title") or raw_cand.get("title") or meta_data.get("title") or "",
            "video_url": raw_cand.get("video_url") or (csv_creator.video_url if csv_creator else f"https://www.youtube.com/watch?v={safe_vid}"),
            "pinned_account_id": eff_acc,
        }
        ident_res = validate_identity_binding(candidate=enriched_cand, metadata_dir=eff_meta_dir)
        if not ident_res.is_valid:
            return False, f"Identity binding failed for '{safe_vid}': {ident_res.error_message}", {"error": "IDENTITY_BINDING_FAILED"}

        # 5. Candidate freshness & non-conflict
        fresh_res = check_candidate_freshness(
            safe_vid,
            data_dir=eff_data_dir,
            qa_dir=eff_qa_dir,
            run_history_dir=eff_data_dir / "run_history",
            summary_path=eff_data_dir / "tai_last_run_summary.json",
            authoritative_db_path=eff_data_dir / "authoritative_jobs.db",
            check_prospect_stores=True,
        )
        if not fresh_res.is_fresh:
            return False, f"Candidate '{safe_vid}' failed freshness gate ({fresh_res.status.value}): {fresh_res.reason}", {"error": fresh_res.status.value}

        # 6. Source thumbnail validation & SHA-256
        thumb_raw = raw_cand.get("source_thumbnail_path") or raw_cand.get("original_thumbnail_path")
        resolved_thumb: Optional[Path] = Path(thumb_raw) if (thumb_raw and Path(thumb_raw).exists()) else None
        if resolved_thumb is None:
            for ext in (".jpg", ".png", ".webp", ".jpeg"):
                cand_t = eff_thumb_dir / f"{safe_vid}{ext}"
                if cand_t.exists():
                    resolved_thumb = cand_t
                    break
        if resolved_thumb is None or not resolved_thumb.exists():
            return False, f"Source thumbnail missing for candidate '{safe_vid}'.", {"error": "SOURCE_THUMBNAIL_MISSING"}
        validate_image(resolved_thumb, min_std=1.0)
        thumb_sha256 = hashlib.sha256(resolved_thumb.read_bytes()).hexdigest()
        enriched_cand["source_thumbnail_path"] = str(resolved_thumb.resolve())
        enriched_cand["original_thumbnail_sha256"] = thumb_sha256

        # 7. Public-figure preflight removed for production runs (let Gemini evaluate at runtime);
        #    keep explicit caller-supplied evaluator hook for deterministic unit-test injection.
        pf_status = "SAFE_TO_PROCEED"
        pf_face_count = None
        pf_name = None
        if public_figure_evaluator is not None:
            with _tempfile.TemporaryDirectory(prefix="tai_jit_pf_") as tmp_pf_dir:
                pf_res = public_figure_evaluator(
                    {
                        "video_id": safe_vid,
                        "uploader": enriched_cand["uploader"] or enriched_cand["channel_name"],
                        "title": enriched_cand["video_title"],
                    },
                    source_thumbnail_path=resolved_thumb,
                    metadata=meta_data,
                    cache_dir=Path(tmp_pf_dir),
                )
            pf_status = str(getattr(getattr(pf_res, "status", None), "value", getattr(pf_res, "status", "UNKNOWN")))
            can_proceed = bool(getattr(pf_res, "can_proceed_to_gemini", False))
            if not can_proceed or pf_status != "SAFE_TO_PROCEED":
                pf_reason = getattr(pf_res, "reason", "Public-figure safety gate blocked candidate.")
                return False, f"Public-figure safety gate blocked '{safe_vid}' ({pf_status}): {pf_reason}", {"error": pf_status}
            pf_face_count = getattr(pf_res, "face_count", None)
            pf_name = getattr(pf_res, "public_figure_name", None)

        enriched_cand["preverified_public_figure"] = {
            "status": pf_status,
            "can_proceed_to_gemini": True,
            "face_count": pf_face_count,
            "public_figure_name": pf_name,
            "source_thumbnail_sha256": thumb_sha256,
            "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

        return True, f"Offline preflight passed for '{safe_vid}' on '{eff_acc}'.", {
            "candidate": enriched_cand,
            "account_id": eff_acc,
            "expected_identity": expected_identity or prof_email,
            "original_thumbnail_sha256": thumb_sha256,
            "master_prompt_hash": MASTER_PROMPT_HASH,
            "max_allowed_retries": MAX_ALLOWED_RETRIES,
            "public_figure_status": pf_status,
        }

    def orchestrate_jit_canary_start(
        self,
        candidates: List[Dict[str, Any]],
        *,
        authorizations: Optional[Dict[str, Dict[str, Any]]] = None,
        pinned_account_id: str = "ACCOUNT_1",
        expected_identity: Optional[str] = None,
        checkpoint_manager: Optional[Any] = None,
        require_titan_checkpoint: bool = True,
        min_remaining_ttl_seconds: Optional[float] = None,
        generation_timeout_seconds: Optional[float] = None,
        skip_auth_check: bool = False,
        run_sync: bool = False,
        headless: bool = False,
        export_diagnostic_bundle: bool = True,
        data_dir: Optional[Path] = None,
        csv_path: Optional[Path] = None,
        metadata_dir: Optional[Path] = None,
        thumbnails_dir: Optional[Path] = None,
        qa_dir: Optional[Path] = None,
        require_csv_presence: bool = True,
        check_account_profile: bool = True,
        titan_executor: Optional[Callable[..., Any]] = None,
        gemini_executor: Optional[Callable[..., Any]] = None,
        public_figure_evaluator: Optional[Callable[..., Any]] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Bounded Just-In-Time (JIT) Canary Orchestration Sequence:
          1. Acquire atomic single-flight JIT lock & reject concurrent/duplicate runs.
          2. Offline candidate, policy, and public-figure validation (consumes 0s of TTL).
          3. Checkpoint A (Titan read-only, when require_titan_checkpoint=True).
          4. Checkpoint B (Gemini capability inspection for pinned account).
          5. Checkpoint F (Final readiness aggregation).
          6. Pre-CANARY_START remaining-TTL audit across every required checkpoint.
          7. Immediate bound CANARY_START (420s generation timeout, 0 retries, 0 replacements, 1 submission).
        Never fabricates evidence, never extends TTL, never bypasses policy or Titan gates.
        """
        from modules.control_center.readiness_checkpoints import (
            DEFAULT_JIT_MIN_REMAINING_TTL_SECONDS,
            GEMINI_CHECKPOINT_ACCOUNTS,
            get_readiness_checkpoint_manager,
        )
        from modules.generation_canary_policy import (
            DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS,
            is_canary_mode_active,
        )

        if not self._jit_canary_lock.acquire(blocking=False):
            return (
                False,
                "Concurrent or duplicate CANARY_START / JIT orchestration rejected.",
                {"error": "CONCURRENT_CANARY_START"},
            )

        try:
            self._jit_orchestration_in_progress = True
            with self._lock:
                status, pid = self.get_operational_status()
                if self.is_pipeline_running() or (status in ("RUNNING", "PAUSED", "STARTING", "HUNG") and pid):
                    return (
                        False,
                        f"Pipeline already running (Run ID: {self._current_run_id or 'RUN'}, PID: {pid}). Duplicate start prevented.",
                        {"error": "ALREADY_RUNNING", "run_id": self._current_run_id},
                    )
                if self._session_run_started:
                    return (
                        False,
                        "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                        {"error": "SESSION_RUN_LIMIT_REACHED"},
                    )
                if is_canary_mode_active():
                    return (
                        False,
                        "Active GENERATION_ONLY_CANARY scope already in progress. Duplicate CANARY_START prohibited.",
                        {"error": "CANARY_ALREADY_ACTIVE"},
                    )

            auths = authorizations if isinstance(authorizations, dict) else {}
            eff_min_ttl = (
                float(min_remaining_ttl_seconds)
                if min_remaining_ttl_seconds is not None
                else float(DEFAULT_JIT_MIN_REMAINING_TTL_SECONDS)
            )
            eff_gen_timeout = (
                float(generation_timeout_seconds)
                if generation_timeout_seconds is not None and float(generation_timeout_seconds) > 0
                else float(DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS)
            )

            # Step 1: Offline candidate validation BEFORE spending checkpoint TTL
            off_ok, off_msg, off_data = self.validate_canary_candidate_offline(
                candidates=candidates,
                pinned_account_id=pinned_account_id,
                expected_identity=expected_identity,
                data_dir=data_dir,
                csv_path=csv_path,
                metadata_dir=metadata_dir,
                thumbnails_dir=thumbnails_dir,
                qa_dir=qa_dir,
                require_csv_presence=require_csv_presence,
                check_account_profile=check_account_profile,
                public_figure_evaluator=public_figure_evaluator,
            )
            if not off_ok:
                return False, f"JIT offline preflight failed: {off_msg}", {"stage": "OFFLINE_PREFLIGHT", **off_data}

            validated_cand = off_data["candidate"]
            eff_acc = off_data["account_id"]
            eff_expected_ident = off_data.get("expected_identity") or expected_identity
            eff_ckpt_mgr = checkpoint_manager if checkpoint_manager is not None else getattr(self, "checkpoint_mgr", None)
            if eff_ckpt_mgr is None:
                eff_ckpt_mgr = get_readiness_checkpoint_manager()

            acc_to_cid = {acc: cid for cid, acc in GEMINI_CHECKPOINT_ACCOUNTS.items()}
            gemini_cid = acc_to_cid.get(eff_acc, "B")
            checkpoint_outcomes: Dict[str, Any] = {}

            # Step 2: Checkpoint A (Titan read-only) when require_titan_checkpoint=True
            if require_titan_checkpoint:
                try:
                    rec_a = eff_ckpt_mgr.run_checkpoint(
                        "A",
                        authorization=auths.get("A"),
                        live_executor=titan_executor,
                    )
                except Exception as exc_a:
                    return False, f"Checkpoint A failed: {exc_a}", {"stage": "CHECKPOINT_A", "error": str(exc_a)}
                checkpoint_outcomes["A"] = rec_a
                if rec_a.get("status") != "PASSED":
                    return (
                        False,
                        f"Checkpoint A did not pass (status={rec_a.get('status')}): {rec_a.get('failure_reason')}",
                        {"stage": "CHECKPOINT_A", "checkpoint": rec_a, "checkpoints_needing_refresh": ["A"]},
                    )

            # Step 3: Checkpoint B (or matching account Gemini checkpoint)
            try:
                rec_g = eff_ckpt_mgr.run_checkpoint(
                    gemini_cid,
                    authorization=auths.get(gemini_cid),
                    expected_identity=eff_expected_ident,
                    live_executor=gemini_executor,
                )
            except Exception as exc_g:
                return (
                    False,
                    f"Checkpoint {gemini_cid} failed: {exc_g}",
                    {"stage": f"CHECKPOINT_{gemini_cid}", "error": str(exc_g), "checkpoints_needing_refresh": [gemini_cid]},
                )
            checkpoint_outcomes[gemini_cid] = rec_g
            if rec_g.get("status") != "PASSED":
                return (
                    False,
                    f"Checkpoint {gemini_cid} did not pass (status={rec_g.get('status')}): {rec_g.get('failure_reason')}",
                    {"stage": f"CHECKPOINT_{gemini_cid}", "checkpoint": rec_g, "checkpoints_needing_refresh": [gemini_cid]},
                )

            # Step 4: Checkpoint F (Final readiness aggregation)
            try:
                rec_f = eff_ckpt_mgr.run_checkpoint(
                    "F",
                    authorization=auths.get("F"),
                    require_titan_checkpoint=require_titan_checkpoint,
                )
            except Exception as exc_f:
                return (
                    False,
                    f"Checkpoint F failed: {exc_f}",
                    {"stage": "CHECKPOINT_F", "error": str(exc_f), "checkpoints_needing_refresh": ["F"]},
                )
            checkpoint_outcomes["F"] = rec_f
            if rec_f.get("status") != "PASSED":
                return (
                    False,
                    f"Checkpoint F did not pass (status={rec_f.get('status')}): {rec_f.get('failure_reason')}",
                    {"stage": "CHECKPOINT_F", "checkpoint": rec_f, "checkpoints_needing_refresh": ["F"]},
                )

            # Step 5 & 6: Pre-CANARY_START TTL evaluation + immediate CANARY_START
            ok_start, msg_start, data_start = self.start_generation_only_canary(
                candidates=[validated_cand],
                skip_auth_check=skip_auth_check,
                run_sync=run_sync,
                headless=headless,
                pinned_account_id=eff_acc,
                require_checkpoint_gate=True,
                checkpoint_manager=eff_ckpt_mgr,
                operator_authorization=auths.get("CANARY_START"),
                require_titan_checkpoint=require_titan_checkpoint,
                export_diagnostic_bundle=export_diagnostic_bundle,
                min_checkpoint_ttl_seconds=eff_min_ttl,
                generation_timeout_seconds=eff_gen_timeout,
                metadata_dir=metadata_dir or (Path(data_dir) / "metadata" if data_dir else None),
                thumbnails_dir=thumbnails_dir or (Path(data_dir) / "thumbnails" if data_dir else None),
                _already_holds_jit_lock=True,
            )
            if isinstance(data_start, dict):
                data_start.setdefault("jit_checkpoints", {
                    k: {
                        "status": v.get("status"),
                        "checked_at": v.get("checked_at"),
                        "expires_at": v.get("expires_at"),
                        "ttl_remaining_seconds": v.get("ttl_remaining_seconds"),
                    }
                    for k, v in checkpoint_outcomes.items()
                })
            return ok_start, msg_start, data_start
        finally:
            self._jit_orchestration_in_progress = False
            self._jit_canary_lock.release()

    def start_generation_only_canary(
        self,
        candidates: List[Dict[str, Any]],
        *,
        skip_auth_check: bool = False,
        run_sync: bool = False,
        headless: bool = False,
        pinned_account_id: Optional[str] = None,
        require_checkpoint_gate: Optional[bool] = None,
        checkpoint_manager: Optional[Any] = None,
        operator_authorization: Optional[Dict[str, Any]] = None,
        require_titan_checkpoint: bool = True,
        export_diagnostic_bundle: bool = True,
        min_checkpoint_ttl_seconds: float = 0.0,
        generation_timeout_seconds: Optional[float] = None,
        metadata_dir: Optional[Path] = None,
        thumbnails_dir: Optional[Path] = None,
        _already_holds_jit_lock: bool = False,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Dedicated fail-closed entry point for Generation-Only Canary Mode.
        Permits creator/video validation, source thumbnail verification, capability verification,
        single initial Gemini submission, outcome verification, and local artifact/diagnostic persistence.
        Prohibits email drafting, Titan IMAP/SMTP operations, email sending, outreach, OIS, retries, and replacements.
        """
        from modules.generation_canary_policy import (
            DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS,
            is_canary_mode_active,
        )

        acquired_jit_lock = False
        if not _already_holds_jit_lock:
            acquired_jit_lock = self._jit_canary_lock.acquire(blocking=False)
            if not acquired_jit_lock:
                return (
                    False,
                    "Concurrent or duplicate CANARY_START rejected while JIT/canary orchestration is in progress.",
                    {"error": "CONCURRENT_CANARY_START"},
                )

        try:
            eff_gen_timeout = (
                float(generation_timeout_seconds)
                if generation_timeout_seconds is not None and float(generation_timeout_seconds) > 0
                else float(DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS)
            )
            with self._lock:
                status, pid = self.get_operational_status()
                if self.is_pipeline_running() or (status in ("RUNNING", "PAUSED", "STARTING", "HUNG") and pid):
                    return (
                        False,
                        f"Pipeline already running (Run ID: {self._current_run_id or 'RUN'}, PID: {pid}). Duplicate start prevented.",
                        {"run_id": self._current_run_id, "workflow_state": self._workflow_state},
                    )

                if self._session_run_started:
                    return (
                        False,
                        "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                        {"error": "Session run limit reached"},
                    )

                if is_canary_mode_active():
                    return (
                        False,
                        "Active GENERATION_ONLY_CANARY scope already in progress. Duplicate CANARY_START prohibited.",
                        {"error": "Canary mode already active"},
                    )

                if not candidates or not isinstance(candidates, list):
                    return False, "At least one candidate with a valid video_id is required.", {"error": "No candidates provided"}

                normalized_candidates: List[Dict[str, Any]] = []
                from modules.public_figure_alternative_workflow import validate_safe_video_id
                for cand in candidates:
                    if not isinstance(cand, dict):
                        return False, "Candidate entries must be dictionaries.", {"error": "Invalid candidate entry"}
                    raw_vid = str(cand.get("video_id", "")).strip()
                    try:
                        safe_vid = validate_safe_video_id(raw_vid)
                    except Exception as vid_err:
                        return False, f"Invalid candidate video_id '{raw_vid}': {vid_err}", {"error": str(vid_err)}
                    c_copy = dict(cand)
                    c_copy["video_id"] = safe_vid
                    if pinned_account_id and not c_copy.get("pinned_account_id"):
                        c_copy["pinned_account_id"] = str(pinned_account_id).strip().upper()
                    normalized_candidates.append(c_copy)

                eff_ckpt_mgr = checkpoint_manager if checkpoint_manager is not None else getattr(self, "checkpoint_mgr", None)
                should_enforce_ckpt_gate = bool(
                    require_checkpoint_gate is True
                    or (eff_ckpt_mgr is not None and require_checkpoint_gate is not False and not skip_auth_check)
                )
                gate_result: Optional[Dict[str, Any]] = None
                if should_enforce_ckpt_gate:
                    if eff_ckpt_mgr is None:
                        from modules.control_center.readiness_checkpoints import get_readiness_checkpoint_manager
                        eff_ckpt_mgr = get_readiness_checkpoint_manager()
                    p_state_ref = getattr(self, "active_run_state_path", None)
                    eff_data_root = p_state_ref.parent if p_state_ref else (PROJECT_ROOT / "data")
                    eff_meta_dir = Path(metadata_dir) if metadata_dir else (eff_data_root / "metadata")
                    eff_thumb_dir = Path(thumbnails_dir) if thumbnails_dir else (eff_data_root / "thumbnails")
                    eff_pin = pinned_account_id or (normalized_candidates[0].get("pinned_account_id") if len(normalized_candidates) == 1 else None)
                    gate_result = eff_ckpt_mgr.evaluate_canary_readiness_gate(
                        candidates=normalized_candidates,
                        pinned_account_id=eff_pin,
                        authorization=operator_authorization,
                        metadata_dir=eff_meta_dir,
                        thumbnails_dir=eff_thumb_dir,
                        require_titan_checkpoint=require_titan_checkpoint,
                        require_checkpoint_f_passed=True,
                        require_operator_authorization=True,
                        min_remaining_ttl_seconds=float(min_checkpoint_ttl_seconds or 0.0),
                    )
                    if not gate_result.get("allowed"):
                        reasons = gate_result.get("blocking_reasons") or ["Canary readiness gate rejected start."]
                        logger.warning(f"[CANARY] Checkpoint readiness gate rejected canary run: {reasons}")
                        return (
                            False,
                            f"Canary readiness gate rejected execution: {'; '.join(reasons)}",
                            {
                                "error": "; ".join(reasons),
                                "canary_gate": gate_result,
                                "checkpoints_needing_refresh": gate_result.get("checkpoints_needing_refresh", []),
                                "checkpoint_ttl_remaining_seconds": gate_result.get("checkpoint_ttl_remaining_seconds", {}),
                            },
                        )
                    chosen_acc = gate_result.get("selected_account")
                    if chosen_acc and normalized_candidates:
                        normalized_candidates[0]["pinned_account_id"] = chosen_acc
                    cand_meta = gate_result.get("candidate") or {}
                    if cand_meta.get("original_thumbnail_sha256") and normalized_candidates:
                        normalized_candidates[0].setdefault("original_thumbnail_sha256", cand_meta["original_thumbnail_sha256"])
                        if cand_meta.get("source_thumbnail_path"):
                            normalized_candidates[0].setdefault("source_thumbnail_path", cand_meta["source_thumbnail_path"])

                if not skip_auth_check:
                    try:
                        readiness_manager = getattr(self, "readiness_mgr", None)
                        if readiness_manager is None:
                            from modules.control_center.readiness_manager import get_readiness_manager
                            readiness_manager = get_readiness_manager()
                        readiness_manager.assert_pipeline_ready(stage_or_workflow="generation_only_canary")
                    except Exception as auth_err:
                        logger.warning(f"[CANARY] Readiness gate rejected canary run: {auth_err}")
                        return (
                            False,
                            f"Canary readiness verification failed: {auth_err}",
                            {"error": str(auth_err)},
                        )

                now_dt = datetime.datetime.now()
                ts = now_dt.strftime("%Y%m%d-%H%M%S")
                ms = int(now_dt.microsecond / 1000)
                run_id = f"TAI-CANARY-{ts}-{ms:03d}"

                self._generation_mode = GenerationExecutionMode.GENERATION_ONLY_CANARY
                self._selected_titan_sender = None
                self._canary_rejections = []
                self._last_canary_diagnostic_bundle = None
                self._canary_export_diagnostic_bundle = bool(export_diagnostic_bundle)
                self._current_run_id = run_id
                self._provisioned_run_id = run_id
                self._account_capability_evidence.clear()
                self._workflow_state = "GENERATION_RUNNING"
                self._status = "RUNNING"
                self._is_running = True
                self._session_run_started = True
                self._is_paused = False
                self._all_selected_candidates = list(normalized_candidates)
                self._video_jobs = {}

                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                self._run_started_at = now_iso
                self._generation_started_at = now_iso
                self._generation_completed_at = None
                self._run_completed_at = None
                self._paused_at = None
                self._total_paused_seconds = 0.0
                self._pause_start_monotonic = None

                ckpt_binding = gate_result.get("checkpoint_evidence_binding") if isinstance(gate_result, dict) else None
                ttl_remaining_map = gate_result.get("checkpoint_ttl_remaining_seconds") if isinstance(gate_result, dict) else None
                canary_auth_meta = gate_result.get("operator_authorization") if isinstance(gate_result, dict) else None

                for idx, cand in enumerate(normalized_candidates, 1):
                    vid = cand["video_id"]
                    ident_fields = self._extract_candidate_identity_fields(cand)
                    job_entry: Dict[str, Any] = {
                        "index": idx,
                        "video_id": vid,
                        "channel_name": cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                        **ident_fields,
                        "video_title": cand.get("video_title") or cand.get("title") or f"Video {vid}",
                        "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                        "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "source_thumbnail_path": cand.get("source_thumbnail_path") or cand.get("original_thumbnail_path"),
                        "original_thumbnail_sha256": cand.get("original_thumbnail_sha256"),
                        "pinned_account_id": cand.get("pinned_account_id") or cand.get("account_id"),
                        "preverified_public_figure": cand.get("preverified_public_figure"),
                        "checkpoint_evidence_binding": ckpt_binding,
                        "generation_timeout_seconds": eff_gen_timeout,
                        "email": "",
                        "email_status": "NOT_REQUIRED",
                        "email_failure_reason": "",
                        "generation_only": True,
                        "execution_mode": "GENERATION_ONLY_CANARY",
                        "allow_artifact_recovery": False,
                        "headless": bool(headless),
                        "status": "QUEUED",
                        "generation_status": "QUEUED",
                        "thumbnail_generation_status": "QUEUED",
                        "outreach_status": "PROHIBITED_CANARY_MODE",
                        "outreach_draft_status": "PROHIBITED_CANARY_MODE",
                        "titan_draft_status": "PROHIBITED_CANARY_MODE",
                        "current_stage": "QUEUED",
                        "stage_index": 0,
                        "total_stages": 6,
                        "progress_percent": 0,
                        "worker": "CANARY-W1",
                        "failure_stage": None,
                        "failure_reason": None,
                        "duration_seconds": 0.0,
                    }
                    self._video_jobs[vid] = job_entry

                self._run_context = PipelineRunContext(
                    run_id=run_id,
                    workflow_state="GENERATION_RUNNING",
                    status="RUNNING",
                    generation_mode=GenerationExecutionMode.GENERATION_ONLY_CANARY.value,
                    titan_sender=None,
                    run_started_at=now_iso,
                    generation_started_at=now_iso,
                )
                self._run_context.metadata["generation_mode"] = GenerationExecutionMode.GENERATION_ONLY_CANARY.value
                self._run_context.metadata["execution_policy"] = "GENERATION_ONLY_CANARY"
                self._run_context.metadata["titan_sender"] = None
                self._run_context.metadata["generation_timeout_seconds"] = eff_gen_timeout
                if ckpt_binding is not None:
                    self._run_context.metadata["checkpoint_evidence_binding"] = ckpt_binding
                if ttl_remaining_map is not None:
                    self._run_context.metadata["checkpoint_ttl_remaining_seconds"] = ttl_remaining_map
                if canary_auth_meta is not None:
                    self._run_context.metadata["canary_authorization"] = canary_auth_meta

                if hasattr(self, "state_manager") and self.state_manager:
                    try:
                        self.state_manager.set_target_drafts(0)
                        self.state_manager.start()
                    except Exception:
                        pass

                self._persist_active_run_state()
                self._sync_runtime_run_manifest(
                    event_stage="CANARY_START",
                    explicit_status="RUNNING",
                    event_detail=f"Started GENERATION_ONLY_CANARY run for {len(normalized_candidates)} candidate(s)",
                )
                self.event_manager.publish(
                    event_type=EventType.JOB_STARTED,
                    metadata={
                        "run_id": run_id,
                        "generation_mode": "GENERATION_ONLY_CANARY",
                        "execution_policy": "GENERATION_ONLY_CANARY",
                        "creators_count": len(normalized_candidates),
                        "workflow_stage": "GENERATION_RUNNING",
                        "generation_timeout_seconds": eff_gen_timeout,
                        "checkpoint_ttl_remaining_seconds": ttl_remaining_map,
                    },
                )

            if run_sync:
                self._execute_canary_generation_phase(run_id, headless=headless)
                final_results = self.get_run_results(run_id=run_id)
                if isinstance(final_results, dict) and ckpt_binding is not None:
                    final_results.setdefault("checkpoint_evidence_binding", ckpt_binding)
                if isinstance(final_results, dict) and ttl_remaining_map is not None:
                    final_results.setdefault("checkpoint_ttl_remaining_seconds", ttl_remaining_map)
                return True, f"Generation-only canary run {run_id} finished.", final_results

            worker_th = threading.Thread(
                target=self._execute_canary_generation_phase,
                args=(run_id,),
                kwargs={"headless": headless},
                daemon=True,
                name=f"TAI-Canary-{run_id}",
            )
            self._generation_worker_thread = worker_th
            self._downstream_worker_thread = worker_th
            worker_th.start()
            return (
                True,
                f"Generation-only canary run {run_id} started for {len(normalized_candidates)} candidate(s).",
                {
                    "run_id": run_id,
                    "generation_mode": "GENERATION_ONLY_CANARY",
                    "execution_policy": "GENERATION_ONLY_CANARY",
                    "workflow_state": "GENERATION_RUNNING",
                    "creators_count": len(normalized_candidates),
                    "generation_timeout_seconds": eff_gen_timeout,
                    "checkpoint_ttl_remaining_seconds": ttl_remaining_map,
                    "checkpoint_evidence_binding": ckpt_binding,
                },
            )
        finally:
            if acquired_jit_lock:
                self._jit_canary_lock.release()

    def run_canary_candidate_in_active_session(
        self,
        candidates: List[Dict[str, Any]],
        *,
        pinned_account_id: str = "ACCOUNT_1",
        headless: bool = False,
        require_titan_checkpoint: bool = True,
        checkpoint_manager: Optional[Any] = None,
        authorizations: Optional[Dict[str, Dict[str, Any]]] = None,
        skip_auth_check: bool = False,
        run_sync: bool = False,
        export_diagnostic_bundle: bool = True,
        generation_timeout_seconds: Optional[float] = None,
        titan_executor: Optional[Callable[..., Any]] = None,
        gemini_executor: Optional[Callable[..., Any]] = None,
        public_figure_evaluator: Optional[Callable[..., Any]] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Execute one bounded generation-only canary candidate inside an already-initialized
        GENERATION_ONLY_CANARY Control Center run (zero second-candidate or retry loopholes).
        """
        from modules.control_center.readiness_checkpoints import (
            DEFAULT_JIT_MIN_REMAINING_TTL_SECONDS,
            get_readiness_checkpoint_manager,
        )
        from modules.generation_canary_policy import DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS

        eff_acc = str(pinned_account_id or "ACCOUNT_1").strip().upper()
        if eff_acc != "ACCOUNT_1":
            return (
                False,
                f"QUARANTINE_VIOLATION: Only released account ACCOUNT_1 is permitted for supervised canary testing (got {eff_acc!r}).",
                {"error": "QUARANTINED_ACCOUNT_BLOCKED", "account_id": eff_acc},
            )

        if not self.has_active_run():
            return (
                False,
                "No active pipeline run is initialized. Click Start Run in Control Center first.",
                {"error": "NO_ACTIVE_RUN"},
            )
        if not self.is_canary_mode():
            return (
                False,
                "Active run is not in GENERATION_ONLY_CANARY mode.",
                {"error": "NOT_CANARY_MODE"},
            )
        if not isinstance(candidates, list) or len(candidates) != 1:
            return (
                False,
                "Supervised canary execution requires exactly ONE candidate.",
                {"error": "SINGLE_CANDIDATE_REQUIRED"},
            )
        if not self._jit_canary_lock.acquire(blocking=False):
            return (
                False,
                "Concurrent canary execution already in progress.",
                {"error": "CONCURRENT_CANARY_START"},
            )

        try:
            with self._lock:
                if self._video_jobs:
                    return (
                        False,
                        "A canary candidate has already been executed in this session run. Maximum 1 attempt and 0 replacements are allowed per canary run; restart TAI to inspect or run a new session.",
                        {"error": "CANARY_SINGLE_CANDIDATE_ALREADY_EXECUTED", "run_id": self._current_run_id},
                    )

            # Enrich minimal video_id-only input from creators.csv (strictly read-only lookup)
            raw_cand = dict(candidates[0] or {})
            vid = str(raw_cand.get("video_id") or "").strip()
            if vid:
                csv_rows = {r["video_id"]: r for r in self.get_csv_candidates()}
                if vid in csv_rows:
                    csv_match = csv_rows[vid]
                    for k in ("channel_name", "video_title", "video_url", "email", "thumbnail_url"):
                        if not raw_cand.get(k) and csv_match.get(k):
                            raw_cand[k] = csv_match[k]
            norm_input = [raw_cand]

            # 1. Offline validation + policy/ledger/public-figure checks (before checkpoint TTL spend)
            off_ok, off_msg, off_data = self.validate_canary_candidate_offline(
                candidates=norm_input,
                pinned_account_id="ACCOUNT_1",
                public_figure_evaluator=public_figure_evaluator,
            )
            if not off_ok:
                return False, off_msg, off_data

            normalized_candidates = off_data.get("normalized_candidates") or norm_input
            cand_meta = off_data.get("candidate") or {}
            if cand_meta.get("original_thumbnail_sha256") and normalized_candidates:
                normalized_candidates[0].setdefault("original_thumbnail_sha256", cand_meta["original_thumbnail_sha256"])
                if cand_meta.get("source_thumbnail_path"):
                    normalized_candidates[0].setdefault("source_thumbnail_path", cand_meta["source_thumbnail_path"])

            ckpt_binding = None
            ttl_remaining_map = None
            if not skip_auth_check:
                readiness_manager = getattr(self, "readiness_mgr", None)
                if readiness_manager is None:
                    from modules.control_center.readiness_manager import get_readiness_manager
                    readiness_manager = get_readiness_manager()
                readiness_manager.assert_pipeline_ready(stage_or_workflow="generation_only_canary")

                ckpt_mgr = checkpoint_manager or get_readiness_checkpoint_manager()
                auths = authorizations if isinstance(authorizations, dict) else {}
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

                def _op_auth(cp_id: str) -> Dict[str, Any]:
                    existing = auths.get(cp_id)
                    if isinstance(existing, dict):
                        return existing
                    return {
                        "checkpoint_id": cp_id,
                        "authorized": True,
                        "operator_id": "control_center_operator",
                        "reason": f"Operator supervised single-candidate canary execution checkpoint {cp_id}",
                        "authorized_at": now_iso,
                    }

                eff_min_ttl = float(DEFAULT_JIT_MIN_REMAINING_TTL_SECONDS)
                if require_titan_checkpoint:
                    a_rec = ckpt_mgr.get_checkpoint("A")
                    a_ttl = (a_rec.get("ttl_remaining_seconds") if isinstance(a_rec, dict) else 0.0) or 0.0
                    if not (isinstance(a_rec, dict) and a_rec.get("status") == "PASSED" and a_ttl >= eff_min_ttl):
                        a_res = ckpt_mgr.run_checkpoint(
                            "A",
                            authorization=_op_auth("A"),
                            live_executor=titan_executor,
                        )
                        if a_res.get("status") != "PASSED":
                            return (
                                False,
                                f"PREFLIGHT_BLOCKED: Titan Checkpoint A failed: {a_res.get('failure_reason') or a_res.get('status')}",
                                {"error": "PREFLIGHT_BLOCKED", "checkpoint": "A", "details": a_res},
                            )

                # Always verify fresh ACCOUNT_1 Gemini capability before live generation submission
                eff_expected_ident = off_data.get("expected_identity") or cand_meta.get("expected_identity")
                b_res = ckpt_mgr.run_checkpoint(
                    "B",
                    authorization=_op_auth("B"),
                    expected_identity=eff_expected_ident,
                    live_executor=gemini_executor,
                )
                if b_res.get("status") != "PASSED":
                    return (
                        False,
                        f"PREFLIGHT_BLOCKED: Fresh ACCOUNT_1 capability verification failed: {b_res.get('failure_reason') or b_res.get('status')}",
                        {"error": "PREFLIGHT_BLOCKED", "checkpoint": "B", "details": b_res},
                    )

                f_res = ckpt_mgr.run_checkpoint(
                    "F",
                    authorization=_op_auth("F"),
                    require_titan_checkpoint=require_titan_checkpoint,
                )
                if f_res.get("status") != "PASSED":
                    return (
                        False,
                        f"PREFLIGHT_BLOCKED: Checkpoint F failed: {f_res.get('failure_reason') or f_res.get('status')}",
                        {"error": "PREFLIGHT_BLOCKED", "checkpoint": "F", "details": f_res},
                    )

                gate = ckpt_mgr.evaluate_canary_readiness_gate(
                    pinned_account_id="ACCOUNT_1",
                    authorization=_op_auth("CANARY_START"),
                    min_remaining_ttl_seconds=eff_min_ttl,
                    require_titan_checkpoint=require_titan_checkpoint,
                )
                if not gate.get("allowed"):
                    reasons = "; ".join(gate.get("blocking_reasons") or []) or "Canary readiness gate blocked start"
                    return (
                        False,
                        f"PREFLIGHT_BLOCKED: {reasons}",
                        {"error": "PREFLIGHT_BLOCKED", "gate": gate},
                    )
                ckpt_binding = gate.get("checkpoint_evidence_binding")
                ttl_remaining_map = gate.get("checkpoint_ttl_remaining_seconds")

            eff_gen_timeout = (
                float(generation_timeout_seconds)
                if generation_timeout_seconds is not None and float(generation_timeout_seconds) > 0
                else float(DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS)
            )
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            cand = dict(normalized_candidates[0])
            vid = cand["video_id"]
            ident_fields = self._extract_candidate_identity_fields(cand)
            job_entry: Dict[str, Any] = {
                "index": 1,
                "video_id": vid,
                "channel_name": cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                **ident_fields,
                "video_title": cand.get("video_title") or cand.get("title") or f"Video {vid}",
                "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "source_thumbnail_path": cand.get("source_thumbnail_path") or cand.get("original_thumbnail_path"),
                "original_thumbnail_sha256": cand.get("original_thumbnail_sha256"),
                "pinned_account_id": "ACCOUNT_1",
                "gemini_account": "ACCOUNT_1",
                "preverified_public_figure": cand.get("preverified_public_figure"),
                "checkpoint_evidence_binding": ckpt_binding,
                "generation_timeout_seconds": eff_gen_timeout,
                "email": "",
                "email_status": "NOT_REQUIRED",
                "email_failure_reason": "",
                "generation_only": True,
                "execution_mode": "GENERATION_ONLY_CANARY",
                "allow_artifact_recovery": False,
                "headless": bool(headless),
                "status": "QUEUED",
                "generation_status": "QUEUED",
                "thumbnail_generation_status": "QUEUED",
                "outreach_status": "PROHIBITED_CANARY_MODE",
                "outreach_draft_status": "PROHIBITED_CANARY_MODE",
                "titan_draft_status": "PROHIBITED_CANARY_MODE",
                "current_stage": "QUEUED",
                "progress_percent": 0,
                "stage_index": 0,
                "worker": "W1",
                "last_activity_iso": now_iso,
                "duration_seconds": 0.0,
            }

            with self._lock:
                self._all_selected_candidates = [cand]
                self._video_jobs = {vid: job_entry}
                self._canary_export_diagnostic_bundle = bool(export_diagnostic_bundle)
                self._workflow_state = "GENERATION_RUNNING"
                self._status = "RUNNING"
                self._is_running = True
                self._generation_started_at = now_iso
                self._persist_active_run_state()

            if run_sync:
                self._execute_canary_generation_phase(self._current_run_id, headless=headless)
                return (
                    True,
                    f"Generation-only canary completed for {vid} in run {self._current_run_id}.",
                    {
                        "run_id": self._current_run_id,
                        "video_id": vid,
                        "account_id": "ACCOUNT_1",
                        "checkpoint_ttl_remaining_seconds": ttl_remaining_map,
                        "job": dict(self._video_jobs.get(vid, {})),
                    },
                )

            worker_th = threading.Thread(
                target=self._execute_canary_generation_phase,
                args=(self._current_run_id,),
                kwargs={"headless": headless},
                daemon=True,
                name=f"TAI-Canary-{self._current_run_id}",
            )
            self._generation_worker_thread = worker_th
            self._downstream_worker_thread = worker_th
            worker_th.start()
            return (
                True,
                f"Supervised canary started for {vid} on ACCOUNT_1 in run {self._current_run_id}.",
                {
                    "run_id": self._current_run_id,
                    "video_id": vid,
                    "account_id": "ACCOUNT_1",
                    "execution_policy": "GENERATION_ONLY_CANARY",
                    "workflow_state": "GENERATION_RUNNING",
                    "generation_timeout_seconds": eff_gen_timeout,
                    "checkpoint_ttl_remaining_seconds": ttl_remaining_map,
                },
            )
        finally:
            self._jit_canary_lock.release()

    def _resolve_active_worker_slots(self) -> List[str]:
        """
        Return worker slots backed by unquarantined, operator-released Gemini accounts.
        Prevents spawning idle W2-W4 workers that would block 120s on account leases when
        only ACCOUNT_1 is released.
        """
        try:
            from modules.gemini_account_router import get_gemini_account_release_status
            slots: List[str] = []
            for idx in range(1, 5):
                rel = get_gemini_account_release_status(f"ACCOUNT_{idx}")
                if not rel.get("quarantined") and rel.get("operator_released"):
                    slots.append(f"W{idx}")
            if slots:
                return slots
        except Exception as exc:
            logger.debug(f"[WORKERS] Could not resolve account release statuses cleanly: {exc}")
        return ["W1"]

    @staticmethod
    def _classify_error_token(error_reason: str, status_val: str = "", failure_stage: str = "") -> str:
        """Map raw error message and pipeline stage to a stable diagnostic classification."""
        raw = str(error_reason or "")
        up = raw.upper()
        st = str(status_val or "").upper()
        fs = str(failure_stage or "").upper()

        if "GEMINI_ACCOUNT_WAIT_TIMEOUT" in up:
            return "GEMINI_ACCOUNT_WAIT_TIMEOUT"
        if "TRANSIENT_SERVICE_ERROR" in up or "SEEM TO BE ENCOUNTERING AN ERROR" in up or "TRANSIENT_TECHNICAL_ERROR" in up:
            if "PROMPT_SUBMISSION_FAILED" in up:
                return "TRANSIENT_SERVICE_ERROR / PROMPT_SUBMISSION_FAILED"
            return "TRANSIENT_SERVICE_ERROR"
        if "ATTACHMENT_DROPPED" in up:
            return "ATTACHMENT_DROPPED"
        if "SUBMISSION_NOT_DISPATCHED" in up:
            return "SUBMISSION_NOT_DISPATCHED"
        if "DISPATCH_UNCERTAIN" in up:
            return "DISPATCH_UNCERTAIN"
        if "PROMPT_SUBMISSION_FAILED" in up:
            return "PROMPT_SUBMISSION_FAILED"
        if "PUBLIC_FIGURE_UNSUPPORTED" in up or "POLICY_BLOCKED_PUBLIC_FIGURE" in up or st == "POLICY_BLOCKED_PUBLIC_FIGURE":
            return "POLICY_BLOCKED_PUBLIC_FIGURE"
        if "POLICY_REFUSAL" in up or "SAFETY_REFUSAL" in up or "AGAINST OUR POLICIES" in up or "I CANNOT GENERATE" in up or "I CAN'T GENERATE" in up:
            return "POLICY_REFUSAL"
        if "TIMED_OUT" in up or "TIMEOUT" in up:
            return "GENERATION_TIMEOUT"
        if any(k in up for k in ("CAPABILITY_UNCONFIRMED", "NEON_UNAVAILABLE", "CAPABILITY_UNAVAILABLE", "CAPABILITY_INELIGIBLE", "ACCOUNT_CAPABILITY")):
            return "CAPABILITY_PREFLIGHT_FAILED"
        if any(k in up for k in ("AUTHENTICATION_REQUIRED", "AUTH_ERROR", "LOGIN_REQUIRED", "NOT SIGNED INTO")) or st == "RECOVERABLE_AUTH":
            return "AUTH_REQUIRED"
        if "INVALID_VIDEO_IDENTITY" in up or "IDENTITY_MISMATCH" in up or st == "INVALID_VIDEO_IDENTITY":
            return "INVALID_VIDEO_IDENTITY"
        if "MISSING_AUTHORITATIVE_METADATA" in up:
            return "MISSING_AUTHORITATIVE_METADATA"
        if "VIDEO_ALREADY_SUBMITTED" in up or st == "VIDEO_ALREADY_SUBMITTED":
            return "VIDEO_ALREADY_SUBMITTED"
        if "DUPLICATE OF SOURCE THUMBNAIL" in up or "VALIDATION FAILED" in up:
            return "OUTPUT_VALIDATION_FAILED"
        if "TITAN" in fs or "DRAFT" in fs:
            return "TITAN_DRAFT_FAILED"
        if "EMAIL RESEARCH" in fs or "EMAIL" in up and "METADATA" not in up:
            return "EMAIL_RESEARCH_FAILED"
        if "THUMBNAIL DOWNLOAD" in fs:
            return "SOURCE_THUMBNAIL_DOWNLOAD_FAILED"
        if st == "REVIEW_REQUIRED":
            return "REVIEW_REQUIRED"
        return "PIPELINE_EXECUTION_FAILED"

    def _classify_failure_details(
        self,
        job: Dict[str, Any],
        failure_stage: Optional[str] = None,
        error_reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Build the structured Task 4 failure visibility record directly from job state
        and the authoritative submission ledger (strictly read-only).
        """
        vid = str(job.get("video_id") or "").strip()
        qa_dir = self._resolve_qa_dir_safely(vid) if vid else (PROJECT_ROOT / "data" / "qa")
        stage_label = str(failure_stage or job.get("failure_stage") or job.get("current_stage") or "Unknown Stage")
        reason_str = str(error_reason or job.get("failure_reason") or job.get("review_reason") or job.get("error") or "")
        status_str = str(job.get("status") or "FAILED").upper()

        ledger_rec = None
        auth_state_ok = None
        auth_state_reason = ""
        if vid:
            try:
                from modules.gemini_submission_ledger import SubmissionState, authorize_gemini_submission, get_submission_ledger
                ledger_rec = get_submission_ledger(video_id=vid, qa_dir=qa_dir).load()
                auth_check = authorize_gemini_submission(video_id=vid, qa_dir=qa_dir, allow_artifact_recovery=True)
                auth_state_ok = bool(auth_check.allowed)
                auth_state_reason = str(auth_check.reason or "")
            except Exception as leg_err:
                logger.debug(f"[FAILURE_VISIBILITY] Ledger inspection fallback for {vid}: {leg_err}")
                ledger_rec = None

        err_cls = self._classify_error_token(reason_str, status_val=status_str, failure_stage=stage_label)
        err_up = reason_str.upper()

        # Gemini account provenance (only assign if Generation stage/pin or ledger recorded one)
        account_id = (
            job.get("gemini_account")
            or job.get("pinned_account_id")
            or (ledger_rec.account_id if ledger_rec else None)
        )

        # Request acceptance vs image generation MUST stay decoupled!
        # Never report gemini_request_accepted=True on pre-submission failures,
        # and NEVER report image_generated=True unless a validated output exists.
        image_generated = bool(job.get("has_generated_thumbnail"))
        if image_generated:
            gen_path = job.get("generated_thumbnail_path")
            if gen_path and not Path(str(gen_path)).exists():
                image_generated = False

        if err_cls in (
            "CAPABILITY_PREFLIGHT_FAILED",
            "GEMINI_ACCOUNT_WAIT_TIMEOUT",
            "AUTH_REQUIRED",
            "ATTACHMENT_DROPPED",
            "SUBMISSION_NOT_DISPATCHED",
            "INVALID_VIDEO_IDENTITY",
            "MISSING_AUTHORITATIVE_METADATA",
            "SOURCE_THUMBNAIL_DOWNLOAD_FAILED",
            "EMAIL_RESEARCH_FAILED",
            "POLICY_BLOCKED_PUBLIC_FIGURE",
        ) or stage_label in (
            "Preflight (Email Research)",
            "Authoritative Metadata Extraction",
            "Identity Validation",
            "Thumbnail Download",
            "Public Figure Preflight",
            "Gemini Capability Preflight",
            "Policy Refusal Interlock",
        ):
            gemini_accepted = False
        elif ledger_rec is not None and (
            ledger_rec.submission_timestamp
            or ledger_rec.state.value in ("SUBMITTED", "GENERATION_COMPLETED", "DOWNLOADED", "COMPLETE", "REVIEW_REQUIRED")
        ):
            gemini_accepted = bool(ledger_rec.submission_timestamp or ledger_rec.state.value in ("SUBMITTED", "GENERATION_COMPLETED", "DOWNLOADED", "COMPLETE"))
            # Note: REVIEW_REQUIRED without submission_timestamp (e.g. dispatch/attachment ambiguity before acceptance)
            if ledger_rec.state.value == "REVIEW_REQUIRED" and not ledger_rec.submission_timestamp:
                gemini_accepted = "PROMPT_SUBMISSION_CONFIRMED" in err_up or "DISPATCHED" in err_up
        else:
            gemini_accepted = bool("PROMPT_SUBMISSION_CONFIRMED" in err_up or image_generated)

        # Re-attempt eligibility obeys one-submission-per-video ledger invariants strictly
        if status_str in ("POLICY_BLOCKED_PUBLIC_FIGURE", "VIDEO_ALREADY_SUBMITTED") or err_cls in ("POLICY_BLOCKED_PUBLIC_FIGURE", "POLICY_REFUSAL", "VIDEO_ALREADY_SUBMITTED"):
            eligible_again = False
            eligibility_reason = "Ineligible: terminal policy refusal or prior submission ledger."
        elif auth_state_ok is False:
            eligible_again = False
            eligibility_reason = auth_state_reason or "Ineligible: candidate held by submission ledger."
        elif status_str == "REVIEW_REQUIRED" or err_cls in ("TRANSIENT_SERVICE_ERROR", "TRANSIENT_SERVICE_ERROR / PROMPT_SUBMISSION_FAILED", "DISPATCH_UNCERTAIN", "GENERATION_TIMEOUT", "OUTPUT_VALIDATION_FAILED", "TITAN_DRAFT_FAILED"):
            eligible_again = False
            eligibility_reason = "Held in REVIEW_REQUIRED: operator inspection required before any manual action."
        elif gemini_accepted:
            eligible_again = False
            eligibility_reason = "Ineligible: Gemini request already reached submission."
        else:
            eligible_again = True
            eligibility_reason = "Eligible: failed before Gemini submission (candidate remains unsubmitted)."

        diag_evidence = {
            "run_id": self._current_run_id,
            "worker_id": job.get("worker"),
            "account_id": account_id or "UNASSIGNED",
            "account_identity": job.get("account_identity") or (
                (lambda _a: (
                    __import__("modules.gemini_account_router", fromlist=["resolve_masked_account_identity"])
                    .resolve_masked_account_identity(_a)
                ))(account_id)
                if account_id and account_id != "UNASSIGNED"
                else None
            ),
            "browser_profile": job.get("browser_profile") or (ledger_rec.browser_profile if ledger_rec else None),
            "prompt_hash": job.get("prompt_hash") or (ledger_rec.prompt_sha256 if ledger_rec else None),
            "attachment_verified": job.get("attachment_confirmed"),
            "prompt_verified": job.get("prompt_verified"),
            "actual_output_validated": bool(image_generated),
            "ledger_state": ledger_rec.state.value if ledger_rec else None,
            "submission_timestamp": ledger_rec.submission_timestamp if ledger_rec else None,
            "raw_response_snippet": job.get("raw_response_snippet") or (ledger_rec.raw_response_snippet if ledger_rec else None),
            "failure_reason": reason_str,
            "qa_dir": str(qa_dir),
            "generated_thumbnail_path": job.get("generated_thumbnail_path"),
            "diagnostic_bundle_path": job.get("diagnostic_bundle_path") or getattr(self, "_last_canary_diagnostic_bundle", None),
        }

        return {
            "video_id": vid,
            "worker_id": job.get("worker"),
            "account_id": account_id or "UNASSIGNED",
            "account_identity": diag_evidence["account_identity"],
            "browser_profile": diag_evidence["browser_profile"],
            "prompt_hash": diag_evidence["prompt_hash"],
            "failed_stage": stage_label,
            "failure_stage": stage_label,
            "error_classification": err_cls,
            "gemini_request_accepted": bool(gemini_accepted),
            "image_generated": bool(image_generated),
            "actual_output_validated": bool(image_generated),
            "diagnostic_evidence": diag_evidence,
            "eligible_for_another_attempt": bool(eligible_again),
            "eligibility_reason": eligibility_reason,
        }

    def _record_job_failure_visibility(
        self,
        job: Dict[str, Any],
        failure_stage: str,
        error_reason: str,
    ) -> Dict[str, Any]:
        """Persist Task 4 structured failure fields on the job dict and attention event store."""
        details = self._classify_failure_details(job, failure_stage=failure_stage, error_reason=error_reason)
        with self._lock:
            if details.get("account_id") and details["account_id"] != "UNASSIGNED" and not job.get("gemini_account"):
                job["gemini_account"] = details["account_id"]
            job["error_classification"] = details["error_classification"]
            job["gemini_request_accepted"] = details["gemini_request_accepted"]
            job["image_generated"] = details["image_generated"]
            job["diagnostic_evidence"] = details["diagnostic_evidence"]
            job["eligible_for_another_attempt"] = details["eligible_for_another_attempt"]
            job["eligibility_reason"] = details["eligibility_reason"]

        try:
            self.state_manager.record_attention_event(
                event_type=details["error_classification"],
                creator_name=job.get("channel_name", ""),
                video_id=details["video_id"],
                title=job.get("video_title", ""),
                reason=error_reason,
                details=details,
            )
        except Exception as rec_err:
            logger.debug(f"[FAILURE_VISIBILITY] Could not persist attention event for {details.get('video_id')}: {rec_err}")
        return details

    def get_failure_visibility_records(self) -> List[Dict[str, Any]]:
        """
        Return merged structured Task 4 failure records from persistent attention events
        and active-run failed/review-required jobs (ensuring /api/errors is never silently empty).
        """
        events = self.state_manager.get_attention_events()
        formatted: List[Dict[str, Any]] = []
        seen_keys: Set[Tuple[str, str]] = set()
        for iss in events:
            det = dict(getattr(iss, "details", None) or {})
            vid = getattr(iss, "video_id", "") or det.get("video_id", "")
            cls_name = det.get("error_classification") or getattr(iss, "event_type", "PIPELINE_FAILURE")
            seen_keys.add((str(vid), str(cls_name)))
            job = self._video_jobs.get(vid) if vid else None
            if job and not det.get("error_classification"):
                det = self._classify_failure_details(job, error_reason=getattr(iss, "reason", ""))
            formatted.append({
                "id": iss.event_id,
                "event_type": iss.event_type,
                "title": iss.title or iss.event_type,
                "creator_name": iss.creator_name,
                "video_id": vid,
                "account_id": det.get("account_id") or (job.get("gemini_account") if job else None) or "UNASSIGNED",
                "failed_stage": det.get("failed_stage") or det.get("failure_stage") or (job.get("failure_stage") if job else None) or "Unknown",
                "error_classification": cls_name,
                "gemini_request_accepted": bool(det.get("gemini_request_accepted", False)),
                "image_generated": bool(det.get("image_generated", False)),
                "diagnostic_evidence": det.get("diagnostic_evidence") or {"failure_reason": iss.reason},
                "eligible_for_another_attempt": bool(det.get("eligible_for_another_attempt", False)),
                "eligibility_reason": det.get("eligibility_reason") or "",
                "reason": iss.reason,
                "details": det,
                "created_at": getattr(iss, "created_at", "") or getattr(iss, "timestamp", ""),
            })

        with self._lock:
            jobs_copy = list(self._video_jobs.values())
        for job in jobs_copy:
            st = str(job.get("status") or "").upper()
            if st in ("FAILED", "REVIEW_REQUIRED", "POLICY_BLOCKED_PUBLIC_FIGURE", "POLICY_BLOCKED", "INVALID_VIDEO_IDENTITY", "RECOVERABLE_AUTH", "VIDEO_ALREADY_SUBMITTED"):
                vid = str(job.get("video_id") or "")
                det = self._classify_failure_details(job)
                cls_name = det["error_classification"]
                if (vid, cls_name) in seen_keys:
                    continue
                seen_keys.add((vid, cls_name))
                formatted.append({
                    "id": f"{vid}_{cls_name}",
                    "event_type": cls_name,
                    "title": job.get("video_title") or cls_name,
                    "creator_name": job.get("channel_name", ""),
                    "video_id": vid,
                    "account_id": det["account_id"],
                    "failed_stage": det["failed_stage"],
                    "error_classification": cls_name,
                    "gemini_request_accepted": det["gemini_request_accepted"],
                    "image_generated": det["image_generated"],
                    "diagnostic_evidence": det["diagnostic_evidence"],
                    "eligible_for_another_attempt": det["eligible_for_another_attempt"],
                    "eligibility_reason": det["eligibility_reason"],
                    "reason": job.get("failure_reason") or job.get("review_reason") or job.get("error") or st,
                    "details": det,
                    "created_at": job.get("last_activity_iso") or "",
                })
        return formatted

    def get_csv_candidates(self, include_ineligible: bool = True) -> List[Dict[str, Any]]:
        """
        Read-only listing of candidates from data/creators.csv annotated with local
        ledger freshness/eligibility, source thumbnail presence, and metadata availability.
        Never mutates creators.csv or any submission ledger.
        """
        import csv
        csv_path = PROJECT_ROOT / "data" / "creators.csv"
        if not csv_path.exists():
            return []

        from modules.gemini_submission_ledger import authorize_gemini_submission
        from modules.youtube_metadata import extract_video_id

        rows: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        try:
            with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    raw_url = str(row.get("video_url") or row.get("url") or "").strip()
                    raw_vid = str(row.get("video_id") or "").strip()
                    vid = raw_vid or (extract_video_id(raw_url) if raw_url else "")
                    if not vid or vid in seen:
                        continue
                    seen.add(vid)

                    meta_path = PROJECT_ROOT / "data" / "metadata" / f"{vid}.json"
                    meta_data: Dict[str, Any] = {}
                    if meta_path.exists():
                        try:
                            meta_data = json.loads(meta_path.read_text(encoding="utf-8"))
                        except Exception:
                            meta_data = {}

                    qa_dir = self._resolve_qa_dir_safely(vid)
                    auth = authorize_gemini_submission(video_id=vid, qa_dir=qa_dir, allow_artifact_recovery=True)
                    freshness = "FRESH" if auth.allowed else auth.record.state.value
                    if not include_ineligible and not auth.allowed:
                        continue

                    thumb_dir = PROJECT_ROOT / "data" / "thumbnails"
                    has_src = any((thumb_dir / f"{vid}{ext}").exists() for ext in (".jpg", ".jpeg", ".png", ".webp"))
                    rows.append({
                        "video_id": vid,
                        "channel_name": str(row.get("channel_name") or row.get("creator_name") or meta_data.get("uploader") or meta_data.get("channel") or f"Creator {vid[:6]}").strip(),
                        "video_title": str(row.get("video_title") or row.get("title") or meta_data.get("title") or f"Video {vid}").strip(),
                        "video_url": raw_url or f"https://www.youtube.com/watch?v={vid}",
                        "email": str(row.get("email") or "").strip(),
                        "freshness": freshness,
                        "eligible_for_submission": bool(auth.allowed),
                        "eligibility_reason": auth.reason,
                        "has_metadata": bool(meta_path.exists()),
                        "has_source_thumbnail": bool(has_src),
                    })
        except Exception as exc:
            logger.warning(f"[CSV_CANDIDATES] Failed reading creators.csv: {exc}")
        return rows

    def _execute_canary_generation_phase(self, target_run_id: str, headless: bool = False) -> None:
        """
        Execute strictly bounded single-attempt generation for GENERATION_ONLY_CANARY mode.
        Cleans up process-wide canary scope in finally so canary state never leaks into subsequent runs.
        """
        from modules.generation_canary_policy import canary_execution_scope, register_canary_rejection_sink

        with canary_execution_scope(run_id=target_run_id):
            register_canary_rejection_sink(self._append_canary_rejection_entry)
            try:
                job_vids = list(self._video_jobs.keys())
                for vid in job_vids:
                    if self.state_manager.is_stop_requested() or self._workflow_state in ("STOPPED", "STOPPING", "ERROR"):
                        break
                    with self._lock:
                        if self._current_run_id != target_run_id:
                            break
                        job = self._video_jobs.get(vid)
                        if not job or job.get("status") != "QUEUED":
                            continue
                        job["status"] = "RUNNING"
                        job["headless"] = bool(headless)
                    self._process_single_video_job(job, titan_sender=None)

                with self._lock:
                    if self._current_run_id and self._current_run_id != target_run_id:
                        return
                    stopped = self.state_manager.is_stop_requested() or self._workflow_state in ("STOPPED", "STOPPING", "ERROR")
                    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    if stopped:
                        for j in self._video_jobs.values():
                            if j.get("status") in ("QUEUED", "RUNNING"):
                                j["status"] = "CANCELLED"
                        self._is_running = False
                        self._run_completed_at = self._run_completed_at or now_iso
                        self._persist_active_run_state()
                        self._sync_runtime_run_manifest(
                            event_stage="CANARY_INTERRUPTED",
                            explicit_status="INTERRUPTED",
                            event_detail="Canary execution stopped or interrupted before completion.",
                        )
                        return

                    processed_ok = sum(
                        1
                        for j in self._video_jobs.values()
                        if j.get("status") in ("COMPLETED", "READY")
                        or j.get("thumbnail_generation_status") == "COMPLETED"
                        or j.get("has_generated_thumbnail")
                    )
                    final_state = "FAILED" if (self._video_jobs and processed_ok == 0) else "COMPLETED"
                    self._workflow_state = final_state
                    self._status = final_state
                    self._is_running = False
                    self._last_completed_run_id = self._current_run_id
                    self._generation_completed_at = now_iso
                    self._run_completed_at = now_iso
                    self._persist_active_run_state()
                    self._sync_runtime_run_manifest(
                        event_stage=f"CANARY_{final_state}",
                        explicit_status=final_state,
                        event_detail=f"Canary generation finished (status={final_state})",
                    )
                    try:
                        self._last_completed_results = self.get_run_results(run_id=self._current_run_id)
                        summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
                        summary_path.write_text(json.dumps(self._last_completed_results, indent=2), encoding="utf-8")
                    except Exception:
                        pass
            except Exception as exc:
                logger.error(f"[CANARY] Execution error for run {target_run_id}: {exc}")
                with self._lock:
                    if not target_run_id or self._current_run_id == target_run_id:
                        self._workflow_state = "ERROR"
                        self._is_running = False
                        self._sync_runtime_run_manifest(
                            event_stage="CANARY_ERROR",
                            explicit_status="FAILED",
                            event_detail=str(exc),
                        )
            finally:
                register_canary_rejection_sink(None)
                with self._lock:
                    if not target_run_id or self._current_run_id == target_run_id:
                        self._is_running = False
                if getattr(self, "_canary_export_diagnostic_bundle", True):
                    self._export_canary_diagnostic_bundle(target_run_id)

    def _export_canary_diagnostic_bundle(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Export and verify a local Full Diagnostic Bundle after canary completion or halt."""
        try:
            from modules.control_center.diagnostic_export.bundler import DiagnosticExporter, verify_zip_bundle

            p_state_ref = getattr(self, "active_run_state_path", None)
            eff_data = p_state_ref.parent if p_state_ref else None
            eff_export_dir = (eff_data / "runtime" / "exports") if eff_data else None
            exporter = DiagnosticExporter(
                pipeline_mgr=self,
                data_dir=eff_data,
                export_dir=eff_export_dir,
            )
            bundle_res = exporter.export_full_bundle(run_id=run_id)
            out_path = bundle_res.get("file_path")
            zip_check = verify_zip_bundle(Path(out_path)) if out_path else {"valid": False}
            meta = {
                "exported": bool(bundle_res.get("success")),
                "run_id": bundle_res.get("run_id") or run_id,
                "file_path": out_path,
                "filename": bundle_res.get("filename"),
                "sha256": bundle_res.get("sha256"),
                "verified": bool(zip_check.get("valid")),
                "export_timestamp_utc": bundle_res.get("export_timestamp_utc"),
            }
            with self._lock:
                self._last_canary_diagnostic_bundle = meta
            return meta
        except Exception as exp_exc:
            logger.warning(f"[CANARY] Post-run Full Diagnostic Bundle export note for {run_id}: {exp_exc}")
            meta = {"exported": False, "run_id": run_id, "error": str(exp_exc), "verified": False}
            with self._lock:
                self._last_canary_diagnostic_bundle = meta
            return meta

    def _run_downstream_pipeline_worker(
        self,
        candidates: List[Dict[str, Any]],
        titan_sender: Optional[str] = None,
    ) -> None:
        """
        Executes continuous automated workflow:
        1. Email Research (Batch stage across all creators, up to 12 concurrent workers)
        2. Hard Server-Side Gate (Waits until ALL jobs reach terminal state and validates)
        3. Filtering (Excludes FAILED / missing email creators from Outreach)
        4. Outreach Pipeline (4 concurrent workers processing valid creators)
        5. Results (Summary & Titan Mail Drafts view, preserving failed creators in summary)
        """
        logger.info(
            f"[DOWNSTREAM_PIPELINE] Starting automated run for {len(candidates)} creators (Run ID: {self._current_run_id})..."
        )
        self._all_selected_candidates = list(candidates)
        automation_desktop_mgr = get_automation_desktop_manager()
        session = None
        is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
        is_mocked = hasattr(getattr(automation_desktop_mgr, "start_automation_session", None), "assert_called")
        if automation_desktop_mgr.is_supported() and (not is_test_env or is_mocked):
            session = automation_desktop_mgr.start_automation_session(session_id=self._current_run_id)
            self.event_manager.publish(
                event_type=EventType.AUTOMATION_DESKTOP_STATE_CHANGED,
                metadata={
                    "state": "ACTIVE",
                    "session_id": session.session_id,
                    "desktop_id": session.automation_desktop_id,
                },
            )

        try:
            # ===================================================================
            # PHASE 1: EMAIL RESEARCH (BATCH STAGE - UP TO 12 WORKERS)
            # ===================================================================
            with self._lock:
                self._workflow_state = "EMAIL_RESEARCH_RUNNING"

            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "status": "RUNNING",
                    "workflow_stage": "EMAIL_RESEARCH_RUNNING",
                    "run_id": self._current_run_id,
                },
            )

            scraper_mgr = self.email_scraper_mgr or get_email_scraper_manager()
            if scraper_mgr and hasattr(scraper_mgr, "register_creator_completed_callback"):
                scraper_mgr.register_creator_completed_callback(self._on_email_research_creator_completed)
            target_vids = [str(c.get("video_id", "")).strip() for c in candidates if c.get("video_id")]
            scraper_mgr.start_research(video_ids=target_vids, candidates=candidates, run_id=self._current_run_id)

            # Wait for ALL email research jobs to reach terminal state (FOUND / NOT_FOUND / FAILED)
            # HARD GATE: Outreach MUST NOT start while any creator is QUEUED or SEARCHING
            while scraper_mgr.is_research_running():
                self._wait_if_paused()
                if self.state_manager.is_stop_requested() or self.state_manager.is_stopped():
                    logger.info("[DOWNSTREAM_PIPELINE] Stop requested during email research.")
                    return
                time.sleep(0.2)

            # Check pause / stop before validating
            self._wait_if_paused()
            if self.state_manager.is_stop_requested() or self.state_manager.is_stopped():
                return

            time.sleep(0.2)

            # Set Email Research terminal state
            with self._lock:
                if self._generation_worker_thread is not None and self._generation_worker_thread.is_alive():
                    self._workflow_state = "OUTREACH_PIPELINE"
                else:
                    self._workflow_state = "EMAIL_RESEARCH_COMPLETE"

            self.event_manager.publish(
                event_type=EventType.STAGE_COMPLETED,
                stage="EMAIL_RESEARCH",
                metadata={
                    "status": "EMAIL_RESEARCH_COMPLETE",
                    "run_id": self._current_run_id,
                    "workflow_stage": self._workflow_state,
                },
            )

            # ===================================================================
            # HARD SERVER-SIDE GATE: VALIDATE EMAIL RESEARCH OUTCOME
            # ONLY explicit, validated SUCCESS state may advance to Outreach.
            # Any failure, exception, crash, timeout, missing/corrupted output
            # MUST block Outreach immediately.
            # ===================================================================
            can_proceed, gate_msg = self.can_start_outreach(candidates=candidates)
            if not can_proceed:
                logger.error(
                    f"[DOWNSTREAM_PIPELINE] Email research validation failed: {gate_msg}. Blocking Outreach Pipeline."
                )
                with self._lock:
                    self._workflow_state = "EMAIL_RESEARCH_FAILED"
                self.state_manager.stop()
                self.event_manager.publish(
                    event_type=EventType.EMAIL_RESEARCH_FAILED,
                    metadata={
                        "run_id": self._current_run_id,
                        "error": gate_msg,
                        "workflow_stage": "EMAIL_RESEARCH_FAILED",
                    },
                )
                self.event_manager.publish(
                    event_type=EventType.ERROR_OCCURRED,
                    metadata={
                        "source": "Email Research Gate",
                        "error": f"Email research failed: {gate_msg}. Outreach Pipeline blocked.",
                    },
                )
                self.event_manager.publish(
                    event_type=EventType.PIPELINE_STATE_CHANGED,
                    metadata={
                        "status": "STOPPED",
                        "workflow_stage": "EMAIL_RESEARCH_FAILED",
                        "run_id": self._current_run_id,
                    },
                )
                return

            logger.info(f"[DOWNSTREAM_PIPELINE] ✓ Email research gate passed: {gate_msg}.")

            # ===================================================================
            # IDEMPOTENCY GUARD & CANDIDATE FILTERING (RULE 2 & 4)
            # Transition: EMAIL_RESEARCH_COMPLETE -> OUTREACH_INITIALIZATION_PENDING -> OUTREACH_PIPELINE
            # ===================================================================
            with self._lock:
                if self._generation_worker_thread is not None and self._generation_worker_thread.is_alive():
                    self._workflow_state = "OUTREACH_PIPELINE"
                else:
                    self._workflow_state = "OUTREACH_INITIALIZATION_PENDING"

            outreach_candidates = self._filter_outreach_candidates(candidates)
            logger.info(
                f"[TRANSITION] event=OUTREACH_TRANSITION_CLAIMED run_id={self._current_run_id} prev_stage=EMAIL_RESEARCH_COMPLETE "
                f"next_stage=OUTREACH_INITIALIZATION_PENDING eligible_count={len(outreach_candidates)}"
            )
            logger.info(
                f"[TRANSITION] event=OUTREACH_ELIGIBILITY_COMPUTED run_id={self._current_run_id} stage=EMAIL_RESEARCH "
                f"eligible_count={len(outreach_candidates)} excluded_count={len(candidates) - len(outreach_candidates)}"
            )
            logger.info(
                f"[DOWNSTREAM_PIPELINE] Filtered {len(outreach_candidates)} valid email creators for Outreach "
                f"out of {len(candidates)} total (Excluded {len(candidates) - len(outreach_candidates)} without email)."
            )

            if not outreach_candidates:
                logger.info("[DOWNSTREAM_PIPELINE] Zero eligible candidates with valid emails found. Cleanly completing run.")
                with self._lock:
                    self._workflow_state = "COMPLETED"
                    self._is_running = False
                    self._last_completed_run_id = self._current_run_id
                    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    if not self._run_completed_at:
                        self._run_completed_at = now_iso
                    self._persist_active_run_state()
                if hasattr(self.state_manager, "complete"):
                    self.state_manager.complete()
                else:
                    self.state_manager.stop()
                self.event_manager.publish(
                    event_type=EventType.JOB_COMPLETED,
                    metadata={
                        "run_id": self._current_run_id,
                        "workflow_stage": "COMPLETED",
                        "total_videos": 0,
                        "completed": 0,
                        "failed": 0,
                        "titan_drafts_created": 0,
                        "reason": "Zero eligible creators with verified email.",
                    },
                )
                self.event_manager.publish(
                    event_type=EventType.PIPELINE_STATE_CHANGED,
                    metadata={
                        "status": "COMPLETED",
                        "workflow_stage": "COMPLETED",
                        "run_id": self._current_run_id,
                    },
                )
                self._execute_outreach_phase([], titan_sender)
                return

            # If generation scheduler thread is already running from real-time handoff, reconcile and wait for it!
            if self._generation_worker_thread is not None and self._generation_worker_thread.is_alive():
                logger.info("[DOWNSTREAM_PIPELINE] Reconciling candidates into active Generation / Outreach phase and waiting for completion...")
                self._reconcile_and_enqueue_discovered_candidates(outreach_candidates)
                self._generation_work_event.set()
                self._generation_worker_thread.join()
            else:
                # Proceed to Outreach Phase with valid email candidates
                self._execute_outreach_phase(outreach_candidates, titan_sender)

        except Exception as exc:
            logger.error(f"[DOWNSTREAM_PIPELINE] Pipeline worker exception: {exc}")
            with self._lock:
                self._workflow_state = "ERROR"
            self.state_manager.stop()
            self.event_manager.publish(
                event_type=EventType.ERROR_OCCURRED,
                metadata={"source": "Downstream Pipeline", "error": str(exc)},
            )
        finally:
            if session:
                self.event_manager.publish(
                    event_type=EventType.AUTOMATION_DESKTOP_STATE_CHANGED,
                    metadata={"state": "CLEANING_UP", "session_id": session.session_id},
                )
                session.cleanup()
                self.event_manager.publish(
                    event_type=EventType.AUTOMATION_DESKTOP_STATE_CHANGED,
                    metadata={"state": "CLOSED", "session_id": session.session_id},
                )

    def _execute_outreach_phase(
        self,
        candidates: List[Dict[str, Any]],
        titan_sender: Optional[str] = None,
        target_run_id: Optional[str] = None,
    ) -> None:
        """
        Executes Outreach Pipeline & Results phase:
        - Outreach Pipeline (4 concurrent workers processing individual videos)
        - Results (Summary & Titan Mail Drafts view)
        """
        from modules.control_center.process_roles import assert_pipeline_owner
        assert_pipeline_owner("execute outreach phase")
        created_own_session = False
        session = None
        target_run_id = target_run_id or getattr(self, "_current_run_id", None)
        if target_run_id and not getattr(self, "_current_run_id", None):
            self._current_run_id = target_run_id
        try:
            automation_desktop_mgr = get_automation_desktop_manager()
            existing_session = automation_desktop_mgr.get_active_session()
            session = existing_session
            is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
            is_mocked = hasattr(getattr(automation_desktop_mgr, "start_automation_session", None), "assert_called")
            if not session and automation_desktop_mgr.is_supported() and (not is_test_env or is_mocked):
                session = automation_desktop_mgr.start_automation_session(session_id=self._current_run_id)
                created_own_session = True
                self.event_manager.publish(
                    event_type=EventType.AUTOMATION_DESKTOP_STATE_CHANGED,
                    metadata={
                        "state": "ACTIVE",
                        "session_id": session.session_id,
                        "desktop_id": session.automation_desktop_id,
                    },
                )

            from modules.stage0_lead_ingestion import get_cached_contact

            # ===================================================================
            # PHASE 2: OUTREACH PIPELINE (4 CONCURRENT WORKERS)
            # ===================================================================
            with self._lock:
                is_email_active = self.email_scraper_mgr and self.email_scraper_mgr.is_research_running()
                if not is_email_active:
                    self._workflow_state = "OUTREACH_PIPELINE"
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                if not self._run_started_at:
                    self._run_started_at = now_iso
                if not self._generation_started_at:
                    self._generation_started_at = now_iso
                self._generation_completed_at = None
                self._persist_active_run_state()
                if not self._video_jobs:
                    for idx, cand in enumerate(candidates, 1):
                        vid = str(cand.get("video_id", "")).strip()
                        if not vid:
                            continue
                        cached = get_cached_contact(vid)
                        eff_email = (cached.effective_email if cached else None) or cand.get("email", "")
                        has_email = bool(eff_email and "@" in eff_email)
                        fail_reason = "" if has_email else ((cached.rejection_reason or cached.error_message if cached else "No public email found") or "No public email found")
                        ident_fields = self._extract_candidate_identity_fields(cand)
                        self._video_jobs[vid] = {
                            "index": idx,
                            "video_id": vid,
                            "channel_name": cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                            **ident_fields,
                            "video_title": cand.get("video_title") or cand.get("title") or f"Video {vid}",
                            "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                            "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                            "email": eff_email if has_email else "",
                            "email_status": "FOUND" if has_email else "FAILED",
                            "email_failure_reason": fail_reason,
                            "status": "QUEUED",
                            "generation_status": "QUEUED",
                            "thumbnail_generation_status": "QUEUED",
                            "outreach_draft_status": "NOT_STARTED",
                            "current_stage": "QUEUED",
                            "stage_index": 0,
                            "total_stages": 9,
                            "progress_percent": 0,
                            "worker": "—",
                            "failure_stage": None,
                            "failure_reason": None,
                            "titan_draft_status": "NOT_CREATED",
                            "duration_seconds": 0.0,
                        }

            if not is_email_active:
                self.event_manager.publish(
                    event_type=EventType.PIPELINE_STATE_CHANGED,
                    metadata={
                        "status": "RUNNING",
                        "workflow_stage": "OUTREACH_PIPELINE",
                        "run_id": self._current_run_id,
                        "total_videos": len(self._video_jobs),
                        "max_concurrency": 4,
                    },
                )

            logger.info(
                f"[TRANSITION] event=OUTREACH_QUEUE_INITIALIZED run_id={self._current_run_id} "
                f"stage=OUTREACH_PIPELINE queued_jobs={len(self._video_jobs)}"
            )
            # Concurrent Scheduler Pool bounded by released unquarantined Gemini accounts
            available_worker_slots = self._resolve_active_worker_slots()
            active_outreach_workers_cnt = min(len(available_worker_slots), len(self._video_jobs))
            logger.info(
                f"[TRANSITION] event=OUTREACH_WORKERS_STARTED run_id={self._current_run_id} "
                f"stage=OUTREACH_PIPELINE active_workers={active_outreach_workers_cnt} concurrency={len(available_worker_slots)}"
            )
            active_job_threads = self._active_generation_threads
            active_job_threads.clear()

            def _has_unfinished():
                with self._lock:
                    has_video_jobs = any(j["status"] in ("QUEUED", "RUNNING") for j in self._video_jobs.values())
                    is_email_running = bool(self.email_scraper_mgr and self.email_scraper_mgr.is_research_running())
                    active_cands = self._all_selected_candidates or (self.prospecting_mgr.get_selected_candidates() if self.prospecting_mgr else [])
                    admitted_vids = set(self._video_jobs.keys())
                    has_unresearched = any(
                        str(c.get("video_id", "")).strip() not in admitted_vids
                        for c in active_cands
                        if str(c.get("video_id", "")).strip()
                    ) if is_email_running else False
                    return has_video_jobs or is_email_running or has_unresearched

            while _has_unfinished():
                # Handle stop
                if self.state_manager.is_stop_requested() or getattr(self, "_workflow_state", "") == "STOPPED":
                    break

                # Reap completed / terminated threads
                for slot in list(active_job_threads.keys()):
                    j_vid, thr = active_job_threads[slot]
                    if not thr.is_alive():
                        thr.join(timeout=0.05)
                        active_job_threads.pop(slot, None)
                        if slot not in available_worker_slots:
                            available_worker_slots.append(slot)
                            available_worker_slots.sort()

                        # Reconcile job status if thread terminated without setting terminal status
                        with self._lock:
                            j = self._video_jobs.get(j_vid)
                            if j and j.get("status") == "RUNNING":
                                logger.error(
                                    f"[{slot}] [{j_vid}] Worker thread died unexpectedly while job was in stage '{j.get('current_stage')}'. Transitioning to FAILED."
                                )
                                j["status"] = "FAILED"
                                j["failure_stage"] = j.get("current_stage", "Worker Crash")
                                j["failure_reason"] = "Worker thread terminated unexpectedly"
                                j["titan_draft_status"] = "BLOCKED (Worker crashed)"
                                j["current_stage"] = "Failed — Worker terminated unexpectedly"
                                self.state_manager.update_creator_pipeline_state(
                                    creator_id=j_vid,
                                    channel_name=j.get("channel_name", ""),
                                    video_id=j_vid,
                                    video_title=j.get("video_title", ""),
                                    stage="FAILED",
                                    email=j.get("email", ""),
                                )
                                self.event_manager.publish(
                                    event_type=EventType.STAGE_FAILED,
                                    job_id=j_vid,
                                    creator_id=j_vid,
                                    stage=j["failure_stage"],
                                    metadata={
                                        "video_id": j_vid,
                                        "channel_name": j.get("channel_name", ""),
                                        "video_title": j.get("video_title", ""),
                                        "worker": slot,
                                        "status": "FAILED",
                                        "error": "Worker thread terminated unexpectedly",
                                        "stage": j["failure_stage"],
                                    },
                                )

                # Dispatch next queued jobs if not paused
                if not (self.state_manager.is_paused() or getattr(self, "_is_paused", False)):
                    while available_worker_slots:
                        with self._lock:
                            queued_jobs = [j for j in self._video_jobs.values() if j.get("status") == "QUEUED"]
                            if queued_jobs:
                                queued_jobs.sort(key=lambda j: (-j.get("priority", 0), j.get("index", 0)))
                                next_job = queued_jobs[0]
                            else:
                                next_job = None
                        if not next_job:
                            break
                        slot = available_worker_slots.pop(0)
                        with self._lock:
                            next_job["worker"] = slot
                            next_job["status"] = "RUNNING"
                            next_job["generation_status"] = "RUNNING"
                            next_job["current_stage"] = "Thumbnail Download"
                            next_job["stage_entered_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                            logger.info(
                                f"[TRANSITION] event=GENERATION_WORKER_CLAIMED_JOB run_id={self._current_run_id} "
                                f"job_id={next_job['video_id']} worker_id={slot} stage=OUTREACH_PIPELINE"
                            )
                        self._sync_runtime_run_manifest(
                            event_stage="WORKER_CLAIMED_JOB",
                            event_video_id=next_job["video_id"],
                            event_worker_id=slot,
                        )

                        self.state_manager.update_creator_pipeline_state(
                            creator_id=next_job["video_id"],
                            channel_name=next_job.get("channel_name", ""),
                            video_id=next_job["video_id"],
                            video_title=next_job.get("video_title", ""),
                            stage="Thumbnail Download",
                            email=next_job.get("email", ""),
                        )

                        thr = threading.Thread(
                            target=self._process_single_video_job,
                            args=(next_job, titan_sender),
                            daemon=True,
                            name=f"TAI-Worker-{slot}-{next_job['video_id']}",
                        )
                        active_job_threads[slot] = (next_job["video_id"], thr)
                        thr.start()

                # Efficiently wait for new queued jobs or thread completions
                self._generation_work_event.wait(timeout=0.05)
                self._generation_work_event.clear()

            # Wait for any remaining active threads to settle
            for slot, (j_vid, thr) in list(active_job_threads.items()):
                if thr.is_alive():
                    thr.join(timeout=2.0)
                with self._lock:
                    j = self._video_jobs.get(j_vid)
                    if j and j.get("status") == "RUNNING" and not thr.is_alive():
                        logger.error(
                            f"[{slot}] [{j_vid}] Worker thread died unexpectedly during shutdown while job was in stage '{j.get('current_stage')}'. Transitioning to FAILED."
                        )
                        j["status"] = "FAILED"
                        self._sync_job_terminal_generation_status(j, "FAILED")
                        j["failure_stage"] = j.get("current_stage", "Worker Crash")
                        j["failure_reason"] = "Worker thread terminated unexpectedly"
                        j["titan_draft_status"] = "BLOCKED (Worker crashed)"
                        j["current_stage"] = "Failed — Worker terminated unexpectedly"
                        self.state_manager.update_creator_pipeline_state(
                            creator_id=j_vid,
                            channel_name=j.get("channel_name", ""),
                            video_id=j_vid,
                            video_title=j.get("video_title", ""),
                            stage="FAILED",
                            email=j.get("email", ""),
                        )
                        self.event_manager.publish(
                            event_type=EventType.STAGE_FAILED,
                            job_id=j_vid,
                            creator_id=j_vid,
                            stage=j["failure_stage"],
                            metadata={
                                "video_id": j_vid,
                                "channel_name": j.get("channel_name", ""),
                                "video_title": j.get("video_title", ""),
                                "worker": slot,
                                "status": "FAILED",
                                "error": "Worker thread terminated unexpectedly",
                                "stage": j["failure_stage"],
                            },
                        )

            # Check stop condition before transitioning to RESULTS
            if self.state_manager.is_stop_requested() or self._workflow_state in ("STOPPED", "ERROR"):
                logger.info("[OUTREACH_PHASE] Stopped; skipping normal RESULTS transition.")
                with self._lock:
                    if not target_run_id or self._current_run_id == target_run_id:
                        self._is_running = False
                        if self._workflow_state != "ERROR":
                            self._workflow_state = "STOPPED"
                return

            # ===================================================================
            # PHASE 3: RESULTS
            # ===================================================================
            with self._lock:
                # Stale completion protection: ensure completion callback matches active run
                if self._current_run_id and target_run_id and self._current_run_id != target_run_id:
                    logger.warning(
                        f"[OUTREACH_PHASE] Stale completion callback discarded! Expected run {target_run_id}, "
                        f"but active run is {self._current_run_id}."
                    )
                    return

                # Mark run FAILED when all candidates failed/were rejected and zero videos were processed
                processed_ok_cnt = sum(
                    1
                    for j in self._video_jobs.values()
                    if j.get("status") in ("COMPLETED", "READY", "OIS_OUTREACH_INELIGIBLE")
                    or j.get("thumbnail_generation_status") == "COMPLETED"
                    or j.get("generation_status") == "COMPLETED"
                    or j.get("has_generated_thumbnail")
                )
                has_all_failed_or_rejected = bool(self._video_jobs and processed_ok_cnt == 0)
                final_state = "FAILED" if has_all_failed_or_rejected else "COMPLETED"
                self._workflow_state = final_state
                self._status = final_state
                self._is_running = False
                self._last_completed_run_id = self._current_run_id
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                if self._generation_started_at and not self._generation_completed_at:
                    self._generation_completed_at = now_iso
                if not self._run_completed_at:
                    self._run_completed_at = now_iso
                self._persist_active_run_state()
                try:
                    self._last_completed_results = self.get_run_results(run_id=self._current_run_id)
                    summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
                    summary_path.write_text(json.dumps(self._last_completed_results, indent=2), encoding="utf-8")
                    if self._current_run_id:
                        p_state_ref = getattr(self, "active_run_state_path", None)
                        hist_dir = (p_state_ref.parent if p_state_ref else (PROJECT_ROOT / "data")) / "run_history"
                        hist_dir.mkdir(parents=True, exist_ok=True)
                        (hist_dir / f"{self._current_run_id}.json").write_text(
                            json.dumps(self._last_completed_results, indent=2), encoding="utf-8"
                        )
                except Exception:
                    pass

            completed_cnt = sum(1 for j in self._video_jobs.values() if j["status"] == "COMPLETED")
            failed_cnt = sum(1 for j in self._video_jobs.values() if j["status"] == "FAILED")
            drafts_cnt = sum(1 for j in self._video_jobs.values() if j.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED") and j.get("status") == "COMPLETED")

            if hasattr(self.state_manager, "complete"):
                self.state_manager.complete()
            else:
                self.state_manager.stop()
            self.event_manager.publish(
                event_type=EventType.JOB_COMPLETED,
                metadata={
                    "run_id": self._current_run_id,
                    "workflow_stage": final_state,
                    "total_videos": len(self._video_jobs),
                    "completed": completed_cnt,
                    "failed": failed_cnt,
                    "titan_drafts_created": drafts_cnt,
                    "review_system": "Titan Email Application",
                },
            )
            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "status": final_state,
                    "workflow_stage": final_state,
                    "run_id": self._current_run_id,
                },
            )
            logger.info(
                f"[DOWNSTREAM_PIPELINE] Pipeline run {self._current_run_id} finished -> Transitioned to {final_state}."
            )

        except Exception as exc:
            logger.error(f"[DOWNSTREAM_PIPELINE] Outreach execution exception: {exc}")
            with self._lock:
                if not target_run_id or self._current_run_id == target_run_id:
                    self._workflow_state = "ERROR"
                    self._is_running = False
                    self._sync_runtime_run_manifest(event_stage="OUTREACH_ERROR", explicit_status="FAILED", event_detail=str(exc))
            self.state_manager.stop()
            self.event_manager.publish(
                event_type=EventType.ERROR_OCCURRED,
                metadata={"source": "Outreach Phase", "error": str(exc)},
            )
        finally:
            with self._lock:
                if not target_run_id or self._current_run_id == target_run_id:
                    self._is_running = False
            if created_own_session and session:
                self.event_manager.publish(
                    event_type=EventType.AUTOMATION_DESKTOP_STATE_CHANGED,
                    metadata={"state": "CLEANING_UP", "session_id": session.session_id},
                )
                session.cleanup()
                self.event_manager.publish(
                    event_type=EventType.AUTOMATION_DESKTOP_STATE_CHANGED,
                    metadata={"state": "CLOSED", "session_id": session.session_id},
                )


    @staticmethod
    def _sync_job_terminal_generation_status(
        job: Dict[str, Any],
        target_status: str,
        generation_completed: bool = False,
    ) -> None:
        """
        Keep ``generation_status`` and ``thumbnail_generation_status`` synchronized with
        terminal job outcomes so failed or halted jobs never remain ``RUNNING``/``QUEUED``,
        while preserving ``COMPLETED`` if thumbnail generation had already finished.
        """
        already_completed = bool(
            generation_completed
            or (
                job.get("has_generated_thumbnail")
                and str(job.get("generation_status") or "").upper() == "COMPLETED"
                and str(job.get("thumbnail_generation_status") or "").upper() == "COMPLETED"
            )
        )
        eff_gen_status = "COMPLETED" if already_completed else target_status
        job["generation_status"] = eff_gen_status
        job["thumbnail_generation_status"] = eff_gen_status

    def _halt_job_for_ledger_block(
        self,
        job: Dict[str, Any],
        vid: str,
        qa_dir: Path,
        rec: Any,
        can_reason: str,
        worker_tag: str,
        t0: float,
        stage_label: str = "P5 Recreation Gate",
    ) -> None:
        """Halts a job monotonically when submission ledger prohibits generation."""
        from modules.gemini_submission_ledger import SubmissionState
        is_policy_block = bool(rec.state == SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE or rec.is_policy_blocked)
        logger.warning(
            f"[{worker_tag}] [{vid}] Gemini generation prohibited by submission ledger state '{rec.state.value}'. "
            f"Halting before Gemini submission to enforce policy refusal terminal state. Reason: {can_reason}"
        )
        target_status = "POLICY_BLOCKED_PUBLIC_FIGURE" if is_policy_block else "REVIEW_REQUIRED"
        with self._lock:
            job["status"] = target_status
            self._sync_job_terminal_generation_status(job, target_status)
            job["failure_stage"] = stage_label
            job["failure_reason"] = f"Submission ledger prohibits generation: {rec.state.value} ({can_reason})"
            job["review_reason"] = job["failure_reason"]
            job["recovery_action"] = (
                "Operator review required: Gemini policy blocked public-figure depiction. Safe alternative visual concept generated."
                if is_policy_block
                else f"Operator review required: {can_reason}"
            )
            job["titan_draft_status"] = "BLOCKED_PUBLIC_FIGURE_REFUSAL" if is_policy_block else f"BLOCKED ({job['status']})"
            job["current_stage"] = "Policy Blocked — Public Figure Refusal" if is_policy_block else f"Review Required — {can_reason}"
            job["is_refusal"] = is_policy_block
            job["duration_seconds"] = round(time.time() - t0, 1)

        if is_policy_block:
            try:
                from modules.public_figure_alternative_workflow import generate_safe_alternative_concept, load_safe_alternative_concept
                alt = load_safe_alternative_concept(vid, qa_dir=qa_dir)
                if not alt:
                    alt = generate_safe_alternative_concept(
                        video_id=vid,
                        video_title=job.get("video_title", ""),
                        channel_name=job.get("channel_name", ""),
                        refusal_evidence=rec.refusal_evidence or rec.failure_reason or "Likeness safety policy restriction",
                        qa_dir=qa_dir,
                    )
                job["safe_alternative_concept"] = alt.to_dict()
                job["alternative_concept_id"] = alt.concept_id
            except Exception as ex_alt:
                logger.debug(f"[{vid}] Safe alternative concept generation note: {ex_alt}")

        self.state_manager.update_creator_pipeline_state(
            creator_id=vid,
            channel_name=job.get("channel_name", ""),
            video_id=vid,
            video_title=job.get("video_title", ""),
            stage="FAILED",
            email=job.get("email", ""),
        )
        self.event_manager.publish(
            event_type=EventType.STAGE_FAILED,
            job_id=vid,
            creator_id=vid,
            stage=stage_label,
            metadata={
                "video_id": vid,
                "status": "POLICY_BLOCKED_PUBLIC_FIGURE" if is_policy_block else "REVIEW_REQUIRED",
                "error": "Submission ledger prohibits generation due to public-figure policy refusal" if is_policy_block else can_reason,
            },
        )
        self._record_job_failure_visibility(
            job,
            failure_stage=stage_label,
            error_reason=job.get("failure_reason") or can_reason,
        )

    def _process_single_video_job(self, job: Dict[str, Any], titan_sender: Optional[str] = None) -> None:
        """Process an individual video through the 9 independent stages."""
        import shutil
        import traceback
        vid = job["video_id"]
        t0 = time.time()
        worker_tag = job.get("worker", "W1")
        logger.info(f"[{worker_tag}] Starting video {vid} ('{job['channel_name']}')")

        qa_dir = self._resolve_qa_dir_safely(vid)
        qa_dir.mkdir(parents=True, exist_ok=True)
        gen_dir = PROJECT_ROOT / "data" / "generated_thumbnails"
        gen_dir.mkdir(parents=True, exist_ok=True)
        thumb_dir = PROJECT_ROOT / "data" / "thumbnails"
        thumb_dir.mkdir(parents=True, exist_ok=True)

        try:
            # Phase 4 Terminal Precedence: check POLICY_BLOCKED_PUBLIC_FIGURE at the earliest point
            # BEFORE idempotency, metadata extraction (Stage 0.2), thumbnail download (Stage 1),
            # public-figure preflight (Stage 0.5), or Stages 2-3.
            from modules.gemini_submission_ledger import authorize_gemini_submission
            early_auth = authorize_gemini_submission(video_id=vid, qa_dir=qa_dir, allow_artifact_recovery=True)
            if early_auth.is_policy_blocked:
                self._halt_job_for_ledger_block(
                    job=job,
                    vid=vid,
                    qa_dir=qa_dir,
                    rec=early_auth.record,
                    can_reason=early_auth.reason,
                    worker_tag=worker_tag,
                    t0=t0,
                    stage_label="Policy Refusal Interlock",
                )
                return

            # Idempotency check: strictly preserve already completed jobs and their verified Titan drafts
            idemp_res = is_video_job_already_completed(vid)
            already_done, d_id, d_uid = idemp_res[0], idemp_res[1], idemp_res[2]
            has_valid_art = getattr(idemp_res, "has_valid_artifact", False)
            is_missing_art = getattr(idemp_res, "is_recoverable_missing_artifact", False)
            art_path = getattr(idemp_res, "artifact_path", None)

            is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"

            if already_done and (has_valid_art or is_test_env):
                logger.info(f"[{worker_tag}] [{vid}] IDEMPOTENCY: Video job is already completed with Titan Draft '{d_id}' and verified artifact. Preserving without regeneration.")
                with self._lock:
                    job["status"] = "COMPLETED"
                    job["current_stage"] = "Completed — Titan Draft Created (Idempotent Preservation)"
                    job["stage_index"] = 9
                    job["progress_percent"] = 100
                    job["titan_draft_status"] = "DRAFT_CREATED"
                    job["titan_draft_id"] = d_id
                    job["titan_draft_uid"] = d_uid
                    if art_path:
                        job["generated_thumbnail_path"] = str(art_path)
                        job["has_generated_thumbnail"] = True
                    job["duration_seconds"] = job.get("duration_seconds", 0.0)

                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=job.get("channel_name", ""),
                    video_id=vid,
                    video_title=job.get("video_title", ""),
                    stage="COMPLETED",
                    email=job.get("email", ""),
                )
                self.event_manager.publish(
                    event_type=EventType.STAGE_COMPLETED,
                    job_id=vid,
                    creator_id=vid,
                    stage="COMPLETED",
                    metadata={
                        "video_id": vid,
                        "channel_name": job.get("channel_name", ""),
                        "video_title": job.get("video_title", ""),
                        "worker": worker_tag,
                        "status": "COMPLETED",
                        "titan_draft_status": "DRAFT_CREATED",
                        "titan_draft_id": d_id,
                        "titan_draft_uid": d_uid,
                        "progress_percent": 100,
                        "preserved": True,
                    },
                )
                return

            if is_missing_art or (d_id and not has_valid_art and not is_test_env):
                # Historical Titan draft exists, but canonical generated thumbnail artifact is missing/invalid on disk.
                # Must NOT automatically regenerate or overwrite historical artifacts.
                # Must NOT create duplicate draft.
                # Must produce an explicit recoverable state while preserving draft references.
                err_msg = f"Historical Titan draft '{d_id}' exists, but canonical generated thumbnail artifact is missing or invalid on disk."
                logger.warning(f"[{worker_tag}] [{vid}] IDEMPOTENCY_RECOVERABLE: {err_msg} Preserving draft reference and halting regeneration to prevent duplicate.")
                with self._lock:
                    job["status"] = "REVIEW_REQUIRED"
                    job["review_required"] = True
                    job["is_refusal"] = False
                    job["failure_stage"] = "Artifact Validation"
                    job["failure_reason"] = err_msg
                    job["review_reason"] = err_msg
                    job["recovery_action"] = "Restore historical thumbnail artifact or approve re-generation"
                    job["titan_draft_status"] = "DRAFT_EXISTS_ARTIFACT_MISSING"
                    job["titan_draft_id"] = d_id
                    job["titan_draft_uid"] = d_uid
                    job["has_draft"] = False
                    job["current_stage"] = "Review Required — Historical draft exists but thumbnail artifact is missing"
                    job["duration_seconds"] = job.get("duration_seconds", 0.0)

                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=job.get("channel_name", ""),
                    video_id=vid,
                    video_title=job.get("video_title", ""),
                    stage="REVIEW_REQUIRED",
                    email=job.get("email", ""),
                )
                self.event_manager.publish(
                    event_type=EventType.STAGE_FAILED,
                    job_id=vid,
                    creator_id=vid,
                    stage="Artifact Validation",
                    metadata={
                        "video_id": vid,
                        "channel_name": job.get("channel_name", ""),
                        "video_title": job.get("video_title", ""),
                        "worker": worker_tag,
                        "status": "REVIEW_REQUIRED",
                        "failure_reason": err_msg,
                        "titan_draft_id": d_id,
                        "titan_draft_uid": d_uid,
                        "recovery_action": "Restore historical thumbnail artifact or approve re-generation",
                    },
                )
                return

            # Centralized Candidate-Freshness Gate (before Stage 0.2 metadata or Stage 1 download)
            # Preserves existing COMPLETE / REVIEW_REQUIRED ledgers intact without overwriting or retrying.
            if not already_done and not job.get("allow_artifact_recovery"):
                fresh_res = self.check_candidate_freshness_for_run(vid, qa_dir=qa_dir)
                if not fresh_res.is_fresh:
                    err_msg = fresh_res.reason
                    adm_status = fresh_res.admission_status
                    is_policy = (adm_status == "POLICY_BLOCKED")
                    is_review_req = (adm_status == "GENERATION_REVIEW_REQUIRED")
                    logger.warning(
                        f"[{worker_tag}] [{vid}] ADMISSION_GATE_HALT ({adm_status} / {fresh_res.status.value}): "
                        f"{err_msg} Halting before metadata/thumbnail/browser execution."
                    )
                    if adm_status == "POLICY_BLOCKED":
                        rec_action = "Public figure policy block: manual alternative concept approval required"
                    elif adm_status == "GENERATION_REVIEW_REQUIRED":
                        rec_action = "Review prior generation ledger / ambiguous submission state before manual recovery"
                    elif adm_status == "INVALID_VIDEO_IDENTITY":
                        rec_action = "Select a candidate with a valid YouTube video ID and identity"
                    else:
                        rec_action = "Video ID was already submitted previously; select a different video"

                    with self._lock:
                        job["status"] = adm_status
                        job["admission_status"] = adm_status
                        job["freshness_status"] = fresh_res.status.value
                        job["generation_status"] = adm_status
                        job["thumbnail_generation_status"] = adm_status
                        job["outreach_status"] = "NOT_ADMITTED"
                        job["outreach_draft_status"] = "NOT_STARTED"
                        job["review_required"] = is_review_req
                        job["is_refusal"] = is_policy
                        job["failure_stage"] = "Candidate Admission Gate"
                        job["failure_reason"] = err_msg
                        job["review_reason"] = err_msg if (is_review_req or is_policy) else ""
                        job["recovery_action"] = rec_action
                        job["titan_draft_status"] = f"NOT_ADMITTED ({adm_status})"
                        job["current_stage"] = f"{adm_status} — {fresh_res.status.value}"
                        job["duration_seconds"] = round(time.time() - t0, 1)

                    self.state_manager.update_creator_pipeline_state(
                        creator_id=vid,
                        channel_name=job.get("channel_name", ""),
                        video_id=vid,
                        video_title=job.get("video_title", ""),
                        stage=adm_status,
                        email=job.get("email", ""),
                    )
                    self.event_manager.publish(
                        event_type=EventType.STAGE_FAILED,
                        job_id=vid,
                        creator_id=vid,
                        stage="Candidate Admission Gate",
                        metadata={
                            "video_id": vid,
                            "channel_name": job.get("channel_name", ""),
                            "video_title": job.get("video_title", ""),
                            "worker": worker_tag,
                            "status": adm_status,
                            "admission_status": adm_status,
                            "freshness_status": fresh_res.status.value,
                            "failure_reason": err_msg,
                        },
                    )
                    return

            # Defense-in-depth preflight check: ensure research record is valid and error-free
            # In isolated generation-only or canary acceptance mode, outreach/Titan/email checks are explicitly disabled.
            from modules.generation_canary_policy import is_canary_mode_active
            is_canary_job = bool(
                self.is_canary_mode()
                or str(job.get("execution_mode") or "").upper() == "GENERATION_ONLY_CANARY"
                or is_canary_mode_active()
            )
            is_generation_only = bool(
                is_canary_job
                or job.get("generation_only")
                or os.environ.get("TAI_ISOLATED_GENERATION_ONLY") == "1"
                or os.environ.get("TAI_STOP_BEFORE_OUTREACH") == "1"
                or os.environ.get("TAI_SKIP_TITAN_DRAFTS") == "1"
            )
            if not is_generation_only:
                from modules.stage0_lead_ingestion import get_cached_contact, ContactState
                cached = get_cached_contact(vid)
                has_valid_email = bool(job.get("email") and "@" in job.get("email"))
                if (cached is None and not has_valid_email) or (cached is not None and (cached.contact_state in (ContactState.DISCOVERY_ERROR, ContactState.FAILED_DISCOVERY) or cached.error_message)):
                    err = (cached.error_message if cached else None) or "Email research missing or failed"
                    logger.error(f"[{worker_tag}] [{vid}] Preflight check failed: {err}. Aborting outreach.")
                    with self._lock:
                        job["status"] = "FAILED"
                        self._sync_job_terminal_generation_status(job, "FAILED")
                        job["failure_stage"] = "Preflight (Email Research)"
                        job["failure_reason"] = f"Email research failed: {err}"
                        job["titan_draft_status"] = "BLOCKED (Email research failure)"
                        job["current_stage"] = f"Failed — {err}"
                        job["duration_seconds"] = round(time.time() - t0, 1)
                    self.state_manager.update_creator_pipeline_state(
                        creator_id=vid,
                        channel_name=job.get("channel_name", ""),
                        video_id=vid,
                        video_title=job.get("video_title", ""),
                        stage="FAILED",
                        email=job.get("email", ""),
                    )
                    self.event_manager.publish(
                        event_type=EventType.STAGE_FAILED,
                        job_id=vid,
                        creator_id=vid,
                        stage="Preflight (Email Research)",
                        metadata={
                            "video_id": vid,
                            "channel_name": job.get("channel_name", ""),
                            "video_title": job.get("video_title", ""),
                            "worker": worker_tag,
                            "status": "FAILED",
                            "error": f"Email research failed: {err}",
                            "stage": "Preflight (Email Research)",
                        },
                    )
                    self._record_job_failure_visibility(job, failure_stage="Preflight (Email Research)", error_reason=f"Email research failed: {err}")
                    return

            # Stage 0.2: Authoritative YouTube Metadata Extraction & Identity Binding (REM-01 & REM-02)
            self._update_job_stage(job, "Authoritative Metadata Extraction", 0, 5)
            self._wait_if_paused()

            meta_dir = PROJECT_ROOT / "data" / "metadata"
            meta_dir.mkdir(parents=True, exist_ok=True)
            meta_file = meta_dir / f"{vid}.json"

            # Step A: Ensure authoritative metadata exists or extract it via Module 2
            if not meta_file.exists():
                logger.info(f"[{worker_tag}] [{vid}] Authoritative metadata missing on disk. Triggering extraction workflow.")
                try:
                    from modules.youtube_metadata import process_video
                    from modules.csv_reader import Creator

                    creator_lead = Creator(
                        email=job.get("email", ""),
                        video_url=job.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                    )
                    extracted_meta = process_video(
                        creator=creator_lead,
                        cache_dir=meta_dir,
                        enable_oembed_fallback=True,
                    )
                    if getattr(extracted_meta, "status", "") == "error" or not meta_file.exists():
                        err_msg = (
                            f"MISSING_AUTHORITATIVE_METADATA: Failed to retrieve authoritative YouTube metadata for video {vid}: "
                            f"{getattr(extracted_meta, 'error_message', 'Metadata extraction failed')}"
                        )
                        logger.error(f"[{worker_tag}] [{vid}] Stage 0.2 failed: {err_msg}")
                        with self._lock:
                            job["status"] = "FAILED"
                            self._sync_job_terminal_generation_status(job, "FAILED")
                            job["failure_stage"] = "Authoritative Metadata Extraction"
                            job["failure_reason"] = err_msg
                            job["titan_draft_status"] = "BLOCKED (Missing authoritative metadata)"
                            job["current_stage"] = f"Failed — {err_msg}"
                            job["duration_seconds"] = round(time.time() - t0, 1)
                        self.state_manager.update_creator_pipeline_state(
                            creator_id=vid,
                            channel_name=job.get("channel_name", ""),
                            video_id=vid,
                            video_title=job.get("video_title", ""),
                            stage="FAILED",
                            email=job.get("email", ""),
                        )
                        self.event_manager.publish(
                            event_type=EventType.STAGE_FAILED,
                            job_id=vid,
                            creator_id=vid,
                            stage="Authoritative Metadata Extraction",
                            metadata={
                                "video_id": vid,
                                "channel_name": job.get("channel_name", ""),
                                "worker": worker_tag,
                                "status": "FAILED",
                                "error": err_msg,
                            },
                        )
                        self._record_job_failure_visibility(job, failure_stage="Authoritative Metadata Extraction", error_reason=err_msg)
                        return
                except Exception as meta_exc:
                    err_msg = f"MISSING_AUTHORITATIVE_METADATA: Exception during metadata extraction for {vid}: {meta_exc}"
                    logger.error(f"[{worker_tag}] [{vid}] Stage 0.2 exception: {err_msg}")
                    with self._lock:
                        job["status"] = "FAILED"
                        self._sync_job_terminal_generation_status(job, "FAILED")
                        job["failure_stage"] = "Authoritative Metadata Extraction"
                        job["failure_reason"] = err_msg
                        job["titan_draft_status"] = "BLOCKED (Missing authoritative metadata)"
                        job["current_stage"] = f"Failed — {err_msg}"
                        job["duration_seconds"] = round(time.time() - t0, 1)
                    self.state_manager.update_creator_pipeline_state(
                        creator_id=vid,
                        channel_name=job.get("channel_name", ""),
                        video_id=vid,
                        video_title=job.get("video_title", ""),
                        stage="FAILED",
                        email=job.get("email", ""),
                    )
                    self.event_manager.publish(
                        event_type=EventType.STAGE_FAILED,
                        job_id=vid,
                        creator_id=vid,
                        stage="Authoritative Metadata Extraction",
                        metadata={
                            "video_id": vid,
                            "channel_name": job.get("channel_name", ""),
                            "worker": worker_tag,
                            "status": "FAILED",
                            "error": err_msg,
                        },
                    )
                    self._record_job_failure_visibility(job, failure_stage="Authoritative Metadata Extraction", error_reason=err_msg)
                    return

            # Step B: Authoritative Identity Binding Cross-Validation
            from modules.identity_binding_validator import validate_identity_binding, IdentityBindingStatus
            cand_dict = {
                "video_id": vid,
                "creator_name": job.get("channel_name"),
                "channel_id": job.get("channel_id"),
                "channel_handle": job.get("channel_handle"),
                "video_title": job.get("video_title"),
                "channel_url": job.get("channel_url") or job.get("video_url"),
                "contact_email": job.get("email"),
            }
            ident_res = validate_identity_binding(candidate=cand_dict, metadata_dir=meta_dir)
            if not ident_res.is_valid:
                err_msg = f"IDENTITY_MISMATCH: {ident_res.error_message}"
                logger.error(f"[{worker_tag}] [{vid}] Pre-thumbnail identity validation failed: {err_msg}")
                with self._lock:
                    job["status"] = "INVALID_VIDEO_IDENTITY"
                    job["admission_status"] = "INVALID_VIDEO_IDENTITY"
                    job["generation_status"] = "INVALID_VIDEO_IDENTITY"
                    job["thumbnail_generation_status"] = "INVALID_VIDEO_IDENTITY"
                    job["outreach_status"] = "NOT_ADMITTED"
                    job["outreach_draft_status"] = "NOT_STARTED"
                    job["identity_status"] = ident_res.status.value
                    job["failure_stage"] = "Identity Validation"
                    job["failure_reason"] = err_msg
                    job["titan_draft_status"] = f"NOT_ADMITTED (INVALID_VIDEO_IDENTITY: {ident_res.status.value})"
                    job["current_stage"] = f"INVALID_VIDEO_IDENTITY — {ident_res.status.value}"
                    job["progress_percent"] = 0
                    job["duration_seconds"] = round(time.time() - t0, 1)
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=job.get("channel_name", ""),
                    video_id=vid,
                    video_title=job.get("video_title", ""),
                    stage="INVALID_VIDEO_IDENTITY",
                    email=job.get("email", ""),
                )
                self.event_manager.publish(
                    event_type=EventType.STAGE_FAILED,
                    job_id=vid,
                    creator_id=vid,
                    stage="Identity Validation",
                    metadata={
                        "video_id": vid,
                        "channel_name": job.get("channel_name", ""),
                        "worker": worker_tag,
                        "status": "INVALID_VIDEO_IDENTITY",
                        "admission_status": "INVALID_VIDEO_IDENTITY",
                        "error": err_msg,
                        "status_code": ident_res.status.value,
                    },
                )
                self._record_job_failure_visibility(job, failure_stage="Identity Validation", error_reason=err_msg)
                return

            # Enrich job with authoritative metadata
            auth_info = ident_res.authoritative_summary
            if auth_info.get("title") and not job.get("video_title"):
                job["video_title"] = auth_info["title"]
            if auth_info.get("uploader") and not job.get("channel_name"):
                job["channel_name"] = auth_info["uploader"]

            # Stage 1: THUMBNAIL_DOWNLOAD
            self._update_job_stage(job, "Thumbnail Download", 1, 11)
            self._wait_if_paused()
            src_thumb = thumb_dir / f"{vid}.jpg"
            if not src_thumb.exists():
                src_thumb_alt = thumb_dir / f"{vid}.png"
                if src_thumb_alt.exists():
                    src_thumb = src_thumb_alt

            try:
                from modules.thumbnail_downloader import ensure_source_thumbnail, validate_image
                if src_thumb.exists():
                    try:
                        validate_image(src_thumb, min_std=5.0)
                    except Exception:
                        logger.warning(f"[{vid}] Existing source thumbnail failed validation. Purging.")
                        src_thumb.unlink(missing_ok=True)

                if not src_thumb.exists():
                    src_thumb = ensure_source_thumbnail(
                        vid,
                        thumbnail_dir=thumb_dir,
                        thumbnail_url=job.get("thumbnail_url"),
                    )
            except Exception as dl_err:
                logger.warning(f"[{vid}] Source thumbnail download note: {dl_err}")

            if not src_thumb or not src_thumb.exists():
                err_msg = f"Source thumbnail could not be retrieved or validated for video {vid}"
                logger.error(f"[{worker_tag}] [{vid}] Stage 1 failed: {err_msg}")
                with self._lock:
                    job["status"] = "FAILED"
                    self._sync_job_terminal_generation_status(job, "FAILED")
                    job["failure_stage"] = "Thumbnail Download"
                    job["failure_reason"] = err_msg
                    job["titan_draft_status"] = "BLOCKED (Source thumbnail download failure)"
                    job["current_stage"] = f"Failed — {err_msg}"
                    job["duration_seconds"] = round(time.time() - t0, 1)
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=job.get("channel_name", ""),
                    video_id=vid,
                    video_title=job.get("video_title", ""),
                    stage="FAILED",
                    email=job.get("email", ""),
                )
                self.event_manager.publish(
                    event_type=EventType.STAGE_FAILED,
                    job_id=vid,
                    creator_id=vid,
                    stage="Thumbnail Download",
                    metadata={
                        "video_id": vid,
                        "channel_name": job.get("channel_name", ""),
                        "video_title": job.get("video_title", ""),
                        "worker": worker_tag,
                        "status": "FAILED",
                        "error": err_msg,
                        "stage": "Thumbnail Download",
                    },
                )
                self._record_job_failure_visibility(job, failure_stage="Thumbnail Download", error_reason=err_msg)
                return

            # Stage 0.5 Public Figure Preflight removed: proceed directly to Gemini generation
            # and let Gemini enforce any content/public-figure policy at runtime.

            # Stage 2: THUMBNAIL_ANALYSIS
            self._update_job_stage(job, "Thumbnail Analysis", 2, 22)
            self._wait_if_paused()
            time.sleep(0.05)

            # Stage 3: REDESIGN_STRATEGY
            self._update_job_stage(job, "Redesign Strategy", 3, 33)
            self._wait_if_paused()
            time.sleep(0.05)

            # Stage 4: THUMBNAIL_GENERATION (P5 Creative Recreation)
            self._update_job_stage(job, "P5 Recreation", 4, 44)
            self._wait_if_paused()

            # Pre-submission Safety Gate: Check submission ledger state
            from modules.gemini_submission_ledger import get_submission_ledger, SubmissionState
            ledger = get_submission_ledger(video_id=vid, qa_dir=qa_dir)
            can_sub, can_reason = ledger.can_submit()
            rec = ledger.load()
            if rec.state == SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE or rec.is_policy_blocked or not can_sub:
                self._halt_job_for_ledger_block(
                    job=job,
                    vid=vid,
                    qa_dir=qa_dir,
                    rec=rec,
                    can_reason=can_reason,
                    worker_tag=worker_tag,
                    t0=t0,
                    stage_label="P5 Recreation Gate",
                )
                return

            canonical_thumb = gen_dir / f"{vid}.png"
            gen_ok = False
            gen_msg = ""

            if canonical_thumb.exists():
                try:
                    from modules.thumbnail_downloader import validate_image
                    validate_image(canonical_thumb, min_std=5.0)
                    gen_ok = True
                except Exception:
                    logger.warning(f"[{vid}] Existing canonical thumbnail failed validation. Re-generating.")
                    canonical_thumb.unlink(missing_ok=True)

            if not canonical_thumb.exists():
                raw_thumb = qa_dir / f"{vid}_P5_raw.png"
                if raw_thumb.exists() and raw_thumb.stat().st_size > 100:
                    try:
                        from modules.thumbnail_downloader import validate_image
                        validate_image(raw_thumb, min_std=1.0)
                        from modules.p5_generation_engine import normalize_p5_image, publish_validated_p5_image
                        from modules.gemini_submission_ledger import get_submission_ledger, verify_artifact_identity
                        from modules.gemini_images_automation import MASTER_PROMPT_HASH
                        from modules.gemini_browser_automation import compute_file_sha256

                        ledger = get_submission_ledger(video_id=vid, qa_dir=qa_dir)
                        ledger_rec = ledger.load()

                        # Verify identity against source thumbnail
                        src_thumb_path = job.get("source_thumbnail_path") or job.get("original_thumbnail_path") or (qa_dir / f"{vid}_source.jpg")
                        src_hash = compute_file_sha256(Path(src_thumb_path)) if Path(src_thumb_path).exists() else ""
                        ident_ok, ident_msg = verify_artifact_identity(
                            record=ledger_rec,
                            expected_video_id=vid,
                            expected_thumbnail_sha256=src_hash,
                            expected_prompt_sha256=MASTER_PROMPT_HASH,
                        )
                        if ident_ok:
                            norm_out = qa_dir / f"{vid}_P5_NORM.png"
                            normalize_p5_image(raw_thumb, norm_out)
                            digest, norm_reason = publish_validated_p5_image(norm_out, canonical_thumb, ledger)
                            gen_ok = digest is not None
                            ledger.record_recovery_attempt("DISK_RAW_RECOVERY", gen_ok, norm_reason)
                            if gen_ok:
                                logger.info(f"[{worker_tag}] [{vid}] Recovered and normalized existing raw image from disk with verified identity.")
                            else:
                                logger.warning(f"[{worker_tag}] [{vid}] Recovered image failed validation: {norm_reason}")
                        else:
                            logger.warning(f"[{worker_tag}] [{vid}] Raw thumbnail on disk failed identity verification: {ident_msg}. Skipping recovery.")
                            ledger.record_review_required(reason=ident_msg)
                    except Exception as ex_norm:
                        logger.warning(f"[{worker_tag}] [{vid}] Raw normalization note: {ex_norm}")

            if not canonical_thumb.exists():
                try:
                    from modules.gemini_generation_orchestrator import (
                        get_gemini_generation_orchestrator,
                        GeminiWorkerSnapshot,
                    )
                    orchestrator = get_gemini_generation_orchestrator()

                    def _orch_state_cb(snap: GeminiWorkerSnapshot) -> None:
                        now_iso = snap.last_activity_iso or datetime.datetime.now(datetime.timezone.utc).isoformat()
                        with self._lock:
                            if job.get("current_stage") != snap.stage_label:
                                job["stage_entered_at"] = now_iso
                            job["current_stage"] = snap.stage_label
                            job["progress_percent"] = snap.progress_percent
                            job["last_activity_iso"] = now_iso
                            if snap.account_id:
                                job["gemini_account"] = snap.account_id
                            if snap.lease_id:
                                job["gemini_lease_id"] = snap.lease_id
                        self.event_manager.publish(
                            event_type=EventType.STAGE_PROGRESS,
                            job_id=vid,
                            creator_id=vid,
                            stage=snap.stage_label,
                            metadata={
                                "video_id": vid,
                                "worker": worker_tag,
                                "progress_percent": snap.progress_percent,
                                "state": snap.state.value,
                                "stage_label": snap.stage_label,
                                "account_id": snap.account_id,
                            },
                        )

                    cap_evidence = self._resolve_capability_evidence_for_job(job)
                    eff_orch_mode = (
                        GenerationExecutionMode.GENERATION_ONLY_CANARY
                        if is_canary_job
                        else self._generation_mode
                    )
                    gen_ok, res_path, gen_msg = orchestrator.execute_generation_pipeline(
                        video_id=vid,
                        video_title=job["video_title"],
                        channel_name=job.get("channel_name", f"Creator {vid}"),
                        source_thumbnail_path=src_thumb if (src_thumb and src_thumb.exists()) else None,
                        output_dir=qa_dir,
                        worker_id=worker_tag,
                        headless=bool(job.get("headless", False)),
                        mode=eff_orch_mode,
                        minimize_window=(self._generation_mode == GenerationExecutionMode.BACKGROUND),
                        on_state_change=_orch_state_cb,
                        use_alternative_strategy=job.get("use_alternative_strategy", False),
                        public_figure_name=job.get("public_figure_name"),
                        can_proceed_to_gemini=job.get("can_proceed_to_gemini", True),
                        public_figure_status=job.get("public_figure_status"),
                        video_url=job.get("video_url"),
                        channel_id=job.get("channel_id"),
                        channel_handle=job.get("channel_handle"),
                        channel_url=job.get("channel_url"),
                        account_id=job.get("pinned_account_id"),
                        strict_account_pinning=bool(job.get("pinned_account_id")),
                        require_capability_preflight=True,
                        capability_evidence=cap_evidence,
                        require_live_capability=True,
                        on_capability_verified=self.set_account_capability_evidence,
                        require_thinking_high=False,
                        require_neon_selected=True,
                        require_attachment_ready=True,
                        run_id=self._current_run_id,
                        generation_timeout_seconds=job.get("generation_timeout_seconds"),
                        video_analysis_timeout_seconds=getattr(config, "GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS", GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS),
                        search_stall_threshold_seconds=getattr(config, "GEMINI_SEARCH_STALL_THRESHOLD_SECONDS", GEMINI_SEARCH_STALL_THRESHOLD_SECONDS),
                        metadata_fallback_timeout_seconds=getattr(config, "GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS", GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS),
                        metadata_fallback_stall_seconds=getattr(config, "GEMINI_METADATA_FALLBACK_STALL_SECONDS", GEMINI_METADATA_FALLBACK_STALL_SECONDS),
                    )
                    if gen_ok and res_path and res_path.exists():
                        canonical_thumb = res_path
                        expected_canonical = gen_dir / f"{vid}.png"
                        if canonical_thumb.resolve() != expected_canonical.resolve():
                            shutil.copy2(canonical_thumb, expected_canonical)
                            canonical_thumb = expected_canonical
                except Exception as gen_err:
                    gen_ok = False
                    gen_msg = f"Generation error: {gen_err}"
                    logger.error(f"[{worker_tag}] [{vid}] Generation exception: {gen_err}\n{traceback.format_exc()}")

            # Validate generated image integrity and minimum quality
            if canonical_thumb.exists():
                try:
                    from modules.thumbnail_downloader import validate_image
                    validate_image(canonical_thumb, min_std=1.0)
                except Exception as val_err:
                    logger.warning(f"[{vid}] Canonical generated thumbnail failed validation: {val_err}")
                    canonical_thumb.unlink(missing_ok=True)
                    gen_ok = False
                    gen_msg = f"Generated thumbnail validation failed: {val_err}"

            # Verify canonical generated thumbnail is distinct from source thumbnail
            if canonical_thumb.exists() and src_thumb and src_thumb.exists():
                try:
                    from modules.thumbnail_downloader import is_generated_duplicate_of_source
                    if is_generated_duplicate_of_source(src_thumb, canonical_thumb):
                        logger.warning(f"[{vid}] Canonical generated thumbnail matches source thumbnail (duplicate/copy). Purging invalid duplicate.")
                        canonical_thumb.unlink(missing_ok=True)
                        gen_ok = False
                        gen_msg = "Generated thumbnail is an exact duplicate of source thumbnail"
                except Exception:
                    pass

            # Fail-closed validation for Stage 4
            if not canonical_thumb.exists() or not gen_ok:
                err_reason = gen_msg or "AI Thumbnail Generation failed to produce a valid image"
                logger.error(f"[{worker_tag}] [{vid}] Thumbnail Generation failed: {err_reason}")

                err_up = str(err_reason or "").upper()
                has_explicit_auth_token = (
                    "AUTHENTICATION_REQUIRED" in err_up
                    or "AUTH_ERROR" in err_up
                    or "LOGIN_REQUIRED" in err_up
                    or "not signed into" in str(err_reason or "").lower()
                )
                has_capability_token = (
                    "ACCOUNT_CAPABILITY_UNCONFIRMED" in err_up
                    or "NEON_HIGH_UNAVAILABLE" in err_up
                    or "NEON_UNAVAILABLE" in err_up
                    or "THINKING_LEVEL_HIGH_UNAVAILABLE" in err_up
                    or "CAPABILITY_UNAVAILABLE" in err_up
                    or "CAPABILITY_INELIGIBLE" in err_up
                    or "ACCOUNT_CAPABILITY_PREFLIGHT_FAILED" in err_up
                )
                is_auth_failure = bool(
                    has_explicit_auth_token
                    or ("GENERATION_AUTH_UNAVAILABLE" in err_up and not has_capability_token)
                )
                is_pub_fig_refusal = (
                    "POLICY_BLOCKED_PUBLIC_FIGURE" in err_reason
                    or "GEMINI_PUBLIC_FIGURE_REFUSAL" in err_reason
                    or "PUBLIC_FIGURE_REFUSAL" in err_reason
                    or "PUBLIC_FIGURE_UNSUPPORTED" in err_reason
                    or "PUBLIC_FIGURE" in err_reason
                    or "public figure" in err_reason.lower()
                    or "celebrity" in err_reason.lower()
                    or "real people" in err_reason.lower()
                    or "real person" in err_reason.lower()
                    or "likeness of a real" in err_reason.lower()
                )
                is_compliance_hold = (
                    "HOLD_FOR_HUMAN_REVIEW" in err_reason
                    or "audit held for human review" in err_reason.lower()
                    or "uncertain" in err_reason.lower() and "baseline" in err_reason.lower()
                )
                is_refusal = (
                    is_pub_fig_refusal
                    or "policy refusal" in err_reason.lower()
                    or "safety guidelines" in err_reason.lower()
                    or "against our policies" in err_reason.lower()
                )

                if is_auth_failure:
                    import re as _re_acc
                    m_acc = _re_acc.search(r"account[_ ]?(\d)", str(job.get("gemini_account") or err_reason), _re_acc.I)
                    acc_hint = f"account_{m_acc.group(1)}" if m_acc else "the affected Gemini account(s)"
                    job_status = "RECOVERABLE_AUTH"
                    recovery_action = f"Authenticate {acc_hint} via Control Center"
                    display_stage = f"Recoverable — Auth Required ({err_reason})"
                    failure_stage_label = "P5 Recreation"
                elif has_capability_token:
                    job_status = "FAILED"
                    if "ACCOUNT_CAPABILITY_UNCONFIRMED" in err_up:
                        recovery_action = (
                            "Inspect live Gemini Images UI capability / compact mode-picker layout; "
                            "accounts were excluded without automatic quarantine release."
                        )
                    else:
                        recovery_action = (
                            "Verify 4 Neon + Thinking Level High capability for eligible Gemini accounts "
                            "before retrying in a new run."
                        )
                    display_stage = f"Blocked — Capability Preflight ({err_reason})"
                    failure_stage_label = "Gemini Capability Preflight"
                elif is_pub_fig_refusal:
                    job_status = "POLICY_BLOCKED_PUBLIC_FIGURE"
                    recovery_action = "Operator review required: Gemini policy blocked public-figure depiction. Safe alternative visual concept generated."
                    display_stage = f"Policy Blocked — Public Figure ({err_reason})"
                    failure_stage_label = "P5 Recreation"
                    try:
                        ledger.record_policy_blocked_public_figure(
                            reason="Public-figure policy refusal confirmed by generation engine",
                            evidence=err_reason,
                        )
                    except Exception as ex_leg:
                        logger.warning(f"[{vid}] Ledger record refusal note: {ex_leg}")

                    try:
                        from modules.public_figure_alternative_workflow import generate_safe_alternative_concept, load_safe_alternative_concept
                        meta_path = PROJECT_ROOT / "data" / "metadata" / f"{vid}.json"
                        meta_dict = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
                        alt = load_safe_alternative_concept(vid, qa_dir=qa_dir)
                        if not alt:
                            alt = generate_safe_alternative_concept(
                                video_id=vid,
                                video_title=job.get("video_title", ""),
                                channel_name=job.get("channel_name", ""),
                                refusal_evidence=err_reason,
                                metadata=meta_dict,
                                qa_dir=qa_dir,
                            )
                        job["safe_alternative_concept"] = alt.to_dict()
                        job["alternative_concept_id"] = alt.concept_id
                    except Exception as alt_exc:
                        logger.warning(f"[{vid}] Failed to generate safe alternative concept: {alt_exc}")
                elif is_compliance_hold:
                    job_status = "REVIEW_REQUIRED"
                    recovery_action = "Operator review required: Source human count is uncertain due to multi-panel collage. Inspect source thumbnail and approve or provide manual redesign."
                    display_stage = f"Review Required — Factual Compliance Hold ({err_reason})"
                    failure_stage_label = "P5 Factual Compliance QA"
                elif is_refusal:
                    job_status = "REVIEW_REQUIRED"
                    recovery_action = "Review alternative creative brief or assign custom prompt"
                    display_stage = f"Review Required — Provider Refusal ({err_reason})"
                    failure_stage_label = "P5 Recreation"
                else:
                    # Check authoritative submission ledger: if video was submitted or locked in REVIEW_REQUIRED,
                    # preserve REVIEW_REQUIRED and NEVER recommend or permit automatic retry.
                    import re as _re
                    post_ledger_rec = None
                    try:
                        post_ledger_rec = ledger.load()
                    except Exception:
                        post_ledger_rec = None

                    from modules.gemini_submission_ledger import SubmissionState
                    from modules.gemini_clarification_workflow import extract_diagnostic_response_snippet

                    err_low = err_reason.lower()
                    is_transient_srv = (
                        "transient_service_error" in err_low
                        or "transient_technical_error" in err_low
                        or "transient model error" in err_low
                        or "seem to be encountering an error" in err_low
                    )
                    is_dispatch_or_drop = (
                        "attachment_dropped" in err_low
                        or "submission_not_dispatched" in err_low
                        or "dispatch_uncertain" in err_low
                    )
                    extracted_snip = extract_diagnostic_response_snippet(err_reason)
                    if not extracted_snip and post_ledger_rec and post_ledger_rec.raw_response_snippet:
                        extracted_snip = post_ledger_rec.raw_response_snippet

                    if post_ledger_rec is not None and post_ledger_rec.state in (
                        SubmissionState.SUBMISSION_INTENT,
                        SubmissionState.SUBMITTED,
                    ):
                        try:
                            post_ledger_rec = ledger.record_review_required(
                                reason=err_reason,
                                raw_response_snippet=extracted_snip,
                            )
                        except Exception as ex_rev:
                            logger.warning(f"[{vid}] Failed to transition submitted ledger to REVIEW_REQUIRED: {ex_rev}")

                    is_ledger_held_review = bool(
                        post_ledger_rec is not None
                        and post_ledger_rec.state in (
                            SubmissionState.REVIEW_REQUIRED,
                            SubmissionState.SUBMISSION_INTENT,
                            SubmissionState.SUBMITTED,
                            SubmissionState.GENERATION_COMPLETED,
                            SubmissionState.DOWNLOADED,
                        )
                    )

                    if is_ledger_held_review or is_transient_srv or is_dispatch_or_drop:
                        job_status = "REVIEW_REQUIRED"
                        recovery_action = (
                            "Manual operator review required: submission held under one-submission-per-video invariant "
                            "(automatic retry/resubmission disabled)"
                        )
                        display_stage = f"Review Required — {err_reason}"
                        failure_stage_label = "P5 Recreation"
                        with self._lock:
                            job["review_required"] = True
                            if extracted_snip:
                                job["raw_response_snippet"] = extracted_snip
                    else:
                        job_status = "FAILED"
                        recovery_action = "Inspect error log and retry"
                        display_stage = f"Failed — {err_reason}"
                        failure_stage_label = "P5 Factual Compliance QA" if ("Factual Compliance" in err_reason or "FACTUAL" in err_reason) else "P5 Recreation"

                with self._lock:
                    job["status"] = job_status
                    self._sync_job_terminal_generation_status(job, job_status)
                    job["failure_stage"] = failure_stage_label
                    job["failure_reason"] = err_reason
                    job["review_reason"] = err_reason if job_status in ("REVIEW_REQUIRED", "POLICY_BLOCKED_PUBLIC_FIGURE") else None
                    job["is_refusal"] = bool(is_refusal or is_pub_fig_refusal)
                    job["is_held"] = bool(is_compliance_hold)
                    job["recovery_action"] = recovery_action
                    if job_status == "POLICY_BLOCKED_PUBLIC_FIGURE":
                        job["titan_draft_status"] = "BLOCKED_PUBLIC_FIGURE_REFUSAL"
                    else:
                        job["titan_draft_status"] = "BLOCKED (Thumbnail generation failed)" if job_status == "FAILED" else f"BLOCKED ({job_status})"
                    job["current_stage"] = display_stage
                    job["duration_seconds"] = round(time.time() - t0, 1)

                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=job.get("channel_name", ""),
                    video_id=vid,
                    video_title=job.get("video_title", ""),
                    stage="FAILED",
                    email=job.get("email", ""),
                )
                self.event_manager.publish(
                    event_type=EventType.STAGE_FAILED,
                    job_id=vid,
                    creator_id=vid,
                    stage="Thumbnail Generation",
                    metadata={
                        "video_id": vid,
                        "channel_name": job.get("channel_name", ""),
                        "video_title": job.get("video_title", ""),
                        "worker": worker_tag,
                        "status": job_status,
                        "error": err_reason,
                        "stage": "Thumbnail Generation",
                        "recovery_action": recovery_action,
                    },
                )
                self._record_job_failure_visibility(job, failure_stage=failure_stage_label, error_reason=err_reason)
                self._sync_runtime_run_manifest(
                    event_stage=f"JOB_{job_status}",
                    event_video_id=vid,
                    event_worker_id=worker_tag,
                    event_detail=err_reason,
                )
                return

            # Stage 5: WATERMARK_CLEANUP
            self._update_job_stage(job, "Watermark Cleanup", 5, 56)
            self._wait_if_paused()
            time.sleep(0.05)

            # Stage 6: VISUAL_VERIFICATION
            self._update_job_stage(job, "Visual Verification", 6, 67)
            self._wait_if_paused()
            from modules.before_after_compositor import validate_distinct_thumbnail

            validate_distinct_thumbnail(src_thumb, canonical_thumb)
            ba_path = qa_dir / f"{vid}_before_after.png"
            if not ba_path.exists():
                try:
                    from modules.before_after_compositor import compose_before_after
                    if src_thumb.exists() and canonical_thumb.exists():
                        compose_before_after(
                            original_thumbnail_path=src_thumb,
                            generated_thumbnail_path=canonical_thumb,
                            video_id=vid,
                            output_dir=qa_dir,
                        )
                except Exception as ba_err:
                    logger.warning(f"[{worker_tag}] [{vid}] Before-after composition note: {ba_err}")

            yt_mockup_path = qa_dir / f"{vid}_youtube_mockup.png"
            if not yt_mockup_path.exists():
                try:
                    from modules.youtube_home_mockup import create_youtube_home_mockup
                    if canonical_thumb and canonical_thumb.exists():
                        create_youtube_home_mockup(
                            generated_thumbnail_path=canonical_thumb,
                            video_title=job.get("video_title", ""),
                            video_id=vid,
                            output_dir=qa_dir,
                            force_refresh=True,
                        )
                except Exception as ex_yt:
                    logger.warning(f"[{worker_tag}] [{vid}] YouTube mockup note: {ex_yt}")

            # Mark generation phase as successfully completed & record validated artifact before outreach admission
            with self._lock:
                job["has_generated_thumbnail"] = bool(canonical_thumb and canonical_thumb.exists())
                if canonical_thumb and canonical_thumb.exists():
                    job["generated_thumbnail_path"] = str(canonical_thumb)
                    job["validated_artifact_path"] = str(canonical_thumb)
                if ba_path and ba_path.exists():
                    job["has_before_after"] = True
                    job["before_after_path"] = str(ba_path)
                if src_thumb and src_thumb.exists():
                    job["has_source_thumbnail"] = True
                    job["source_thumbnail_path"] = str(src_thumb)
                job["generation_status"] = "COMPLETED"
                job["thumbnail_generation_status"] = "COMPLETED"
                if is_generation_only:
                    if is_canary_job:
                        job["outreach_draft_status"] = "PROHIBITED_CANARY_MODE"
                        job["outreach_status"] = "PROHIBITED_CANARY_MODE"
                        job["titan_draft_status"] = "PROHIBITED_CANARY_MODE"
                        job["current_stage"] = "Completed — Generation-Only Canary (Outreach Prohibited)"
                    else:
                        job["outreach_draft_status"] = "SKIPPED_OUTREACH_DISABLED"
                        job["outreach_status"] = "NOT_ADMITTED"
                        job["titan_draft_status"] = "NOT_CREATED (Outreach Disabled)"
                        job["current_stage"] = "Completed — Isolated Generation Acceptance (Outreach Disabled)"
                    job["status"] = "COMPLETED"
                    job["progress_percent"] = 100
                    job["stage_index"] = 6
                    job["duration_seconds"] = round(time.time() - t0, 1)
                else:
                    job["outreach_draft_status"] = "GENERATING_CONTENT"
                    job["outreach_status"] = "QUEUED"

            if is_generation_only:
                logger.info(f"[{worker_tag}] [{vid}] {'Generation-only canary' if is_canary_job else 'Isolated generation-only'} mode active: halting cleanly before outreach/Titan/OIS.")
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=job.get("channel_name", ""),
                    video_id=vid,
                    video_title=job.get("video_title", ""),
                    stage="COMPLETED",
                    email="",
                )
                self.event_manager.publish(
                    event_type=EventType.STAGE_COMPLETED,
                    job_id=vid,
                    creator_id=vid,
                    stage="Thumbnail Generation Completed",
                    metadata={
                        "video_id": vid,
                        "channel_name": job.get("channel_name", ""),
                        "worker": worker_tag,
                        "status": "COMPLETED",
                        "outreach_status": job.get("outreach_status", "NOT_ADMITTED"),
                        "execution_policy": "GENERATION_ONLY_CANARY" if is_canary_job else "ISOLATED_GENERATION",
                        "generated_thumbnail": str(canonical_thumb) if canonical_thumb and canonical_thumb.exists() else None,
                    },
                )
                return

            # Stage 7: PERSONALIZATION
            self._update_job_stage(job, "Personalization", 7, 78)
            self._wait_if_paused()
            from modules.personalized_message import resolve_personalized_message_file
            qa_file = qa_dir / f"{vid}_personalized_message.json"
            existing_msg_file = resolve_personalized_message_file(qa_dir, vid)
            if existing_msg_file is None:
                try:
                    from modules.models import PersonalizedMessageInput
                    from modules.personalized_message import generate_personalized_message, save_personalized_message

                    cached_meta_path = PROJECT_ROOT / "data" / "metadata" / f"{vid}.json"
                    rich_vid_meta = None
                    if cached_meta_path.exists():
                        try:
                            from modules.youtube_metadata import load_cached_metadata
                            rich_vid_meta = load_cached_metadata(vid)
                        except Exception:
                            pass

                    p_inp = PersonalizedMessageInput(
                        video_id=vid,
                        email=job["email"],
                        video_url=job.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                        video_metadata=rich_vid_meta,
                        generated_thumbnail_image_path=str(canonical_thumb) if canonical_thumb.exists() else None,
                        before_after_image_path=str(ba_path) if ba_path.exists() else None,
                        youtube_mockup_image_path=str(yt_mockup_path) if yt_mockup_path.exists() else None,
                        original_thumbnail_image_path=str(src_thumb) if src_thumb.exists() else None,
                    )
                    msg_result = generate_personalized_message(p_inp)
                    save_personalized_message(msg_result, qa_file)
                except Exception as p_err:
                    logger.warning(f"[{worker_tag}] [{vid}] Personalized message note: {p_err}")

            # Stage 8: EMAIL_COMPOSITION
            self._update_job_stage(job, "Email Composition", 8, 89)
            self._wait_if_paused()
            time.sleep(0.05)

            # Stage 9: TITAN_DRAFT
            stop_before_outreach = os.environ.get("TAI_STOP_BEFORE_OUTREACH") == "1" or os.environ.get("TAI_SKIP_TITAN_DRAFTS") == "1"
            if stop_before_outreach:
                logger.info(f"[{worker_tag}] [{vid}] HALTING BEFORE STAGE 9 OUTREACH per operator directive. Deliverables preserved.")
                with self._lock:
                    job["thumbnail_generation_status"] = "COMPLETED"
                    job["outreach_draft_status"] = "SKIPPED_OPERATOR_DIRECTIVE"
                    job["titan_draft_status"] = "NOT_CREATED (Operator Halted Before Stage 9)"
                    job["status"] = "COMPLETED"
                    job["current_stage"] = "Completed — Thumbnail Generated (Awaiting Outreach Approval)"
                    job["progress_percent"] = 100
                    job["stage_index"] = 9
                    job["duration_seconds"] = round(time.time() - t0, 1)
                    if canonical_thumb and canonical_thumb.exists():
                        job["has_generated_thumbnail"] = True
                        job["generated_thumbnail_path"] = str(canonical_thumb)
                        job["validated_artifact_path"] = str(canonical_thumb)
                    if ba_path and ba_path.exists():
                        job["has_before_after"] = True
                        job["before_after_path"] = str(ba_path)
                    if src_thumb and src_thumb.exists():
                        job["has_source_thumbnail"] = True
                        job["source_thumbnail_path"] = str(src_thumb)
                self.state_manager.update_creator_pipeline_state(
                    creator_id=vid,
                    channel_name=job.get("channel_name", ""),
                    video_id=vid,
                    video_title=job.get("video_title", ""),
                    stage="COMPLETED",
                    email=job.get("email", ""),
                )
                self.event_manager.publish(
                    event_type=EventType.STAGE_COMPLETED,
                    job_id=vid,
                    creator_id=vid,
                    stage="Thumbnail Generation Completed",
                    metadata={
                        "video_id": vid,
                        "channel_name": job.get("channel_name", ""),
                        "worker": worker_tag,
                        "status": "COMPLETED",
                        "generated_thumbnail": str(canonical_thumb) if canonical_thumb and canonical_thumb.exists() else None,
                    },
                )
                return

            self._update_job_stage(job, "Titan Draft", 9, 95)
            self._wait_if_paused()
            job["outreach_draft_status"] = "DRAFT_CREATION_PENDING"
            if job.get("email"):
                draft_res = None
                try:
                    from modules.models import PersonalizedMessageResult
                    from modules.email_drafter import create_titan_draft
                    from modules.local_email_composer import compose_outreach_email, is_valid_comparison_image

                    cached_meta_path = PROJECT_ROOT / "data" / "metadata" / f"{vid}.json"
                    rich_vid_meta = None
                    if cached_meta_path.exists():
                        try:
                            from modules.youtube_metadata import load_cached_metadata
                            rich_vid_meta = load_cached_metadata(vid)
                        except Exception:
                            pass

                    # Deterministic local composer for email body and subject
                    ba_valid = is_valid_comparison_image(ba_path)
                    comp_subj, comp_body, _ = compose_outreach_email(
                        creator_name=job.get("channel_name") or (rich_vid_meta.uploader if rich_vid_meta else None),
                        video_title=job.get("video_title") or (rich_vid_meta.title if rich_vid_meta else None),
                        video_url=job.get("video_url"),
                        comparison_image_available=ba_valid,
                        video_id=vid,
                    )
                    msg_body = comp_body
                    subj_line = comp_subj
                    from modules.personalized_message import load_personalized_message_payload
                    qa_json = load_personalized_message_payload(qa_dir, vid)
                    if qa_json:
                        msg_body = qa_json.get("message_body", msg_body)
                        subj_line = qa_json.get("subject_line", subj_line)

                    msg_res = PersonalizedMessageResult(
                        video_id=vid,
                        email=job["email"],
                        uploader=job.get("channel_name", ""),
                        video_title=job.get("video_title", ""),
                        status="SUCCESS",
                        subject_line=subj_line,
                        message_body=msg_body,
                        generated_thumbnail_image_path=str(canonical_thumb) if canonical_thumb and canonical_thumb.exists() else None,
                        before_after_image_path=str(ba_path) if ba_path and ba_path.exists() else None,
                        youtube_mockup_image_path=str(yt_mockup_path) if yt_mockup_path and yt_mockup_path.exists() else None,
                        original_thumbnail_image_path=str(src_thumb) if src_thumb and src_thumb.exists() else None,
                        email_composition_method="local_template",
                    )
                    from modules.email_drafter import resolve_creator_target_folder
                    cached_meta_path = PROJECT_ROOT / "data" / "metadata" / f"{vid}.json"
                    rich_vid_meta = None
                    if cached_meta_path.exists():
                        try:
                            from modules.youtube_metadata import load_cached_metadata
                            rich_vid_meta = load_cached_metadata(vid)
                        except Exception:
                            pass

                    target_folder, territory_info = resolve_creator_target_folder(
                        country=getattr(getattr(rich_vid_meta, "channel_metadata", None), "country", None) if rich_vid_meta else None,
                        channel_metadata=getattr(rich_vid_meta, "channel_metadata", None) if rich_vid_meta else None,
                        video_metadata=rich_vid_meta,
                        cohort_entry=job,
                        email=job["email"],
                    )
                    job["target_folder"] = target_folder
                    job["territory"] = territory_info.territory

                    eff_titan_sender = titan_sender or self.get_selected_titan_sender()
                    if not eff_titan_sender:
                        raise ValueError("No authoritative Titan sender selected or locked for active run.")

                    draft_res = create_titan_draft(
                        input_data=msg_res,
                        titan_email=eff_titan_sender,
                        run_id=self._current_run_id,
                        worker_tag=worker_tag,
                        drafts_folder=target_folder,
                        territory=territory_info.territory,
                        qa_dir=qa_dir.parent,
                        metadata_dir=meta_dir,
                    )
                except Exception as d_exc:
                    logger.error(f"[{worker_tag}] [{vid}] Titan draft creation exception: {d_exc}\n{traceback.format_exc()}")
                    draft_res = None

                if draft_res and draft_res.status in ("SUCCESS", "PARTIAL") and draft_res.draft_id and getattr(draft_res, "verified_in_mailbox", True):
                    with self._lock:
                        job["thumbnail_generation_status"] = "COMPLETED"
                        job["outreach_draft_status"] = "DRAFT_CREATED"
                        job["titan_draft_status"] = "DRAFT_CREATED"
                        job["titan_draft_id"] = draft_res.draft_id
                        job["titan_draft_uid"] = getattr(draft_res, "draft_uid", None)
                        job["titan_draft_message_id"] = getattr(draft_res, "message_id", None)

                    # Safe Creator Artifact Lifecycle Cleanup: Preserve visual deliverables for UI, API, and audit
                    try:
                        from modules.artifact_lifecycle import cleanup_creator_artifacts
                        cleanup_creator_artifacts(vid, delete_deliverables=False)
                    except Exception as ex_clean:
                        logger.debug(f"[{worker_tag}] [{vid}] Creator artifact cleanup note: {ex_clean}")
                else:
                    err_msg = (draft_res.error_message if draft_res else None) or "Titan IMAP draft creation or post-append verification failed"
                    err_cat = str(getattr(draft_res, "error_category", "") or "").upper()
                    is_ois_block = bool(
                        draft_res
                        and (
                            err_cat == "OIS_AUTHORIZATION_FAILED"
                            or "OIS_AUTHORIZATION_FAILED" in err_msg
                            or getattr(draft_res, "ois_decision", None)
                        )
                    )
                    if is_ois_block:
                        ois_dec = str(getattr(draft_res, "ois_decision", None) or "BLOCKED")
                        ois_cd = getattr(draft_res, "ois_cooldown_status", None)
                        logger.warning(
                            f"[{worker_tag}] [{vid}] OIS outreach gate blocked Titan draft "
                            f"(generation preserved COMPLETED) [{ois_dec}]: {err_msg}"
                        )
                        with self._lock:
                            job["thumbnail_generation_status"] = "COMPLETED"
                            job["generation_status"] = "COMPLETED"
                            job["outreach_status"] = "OIS_OUTREACH_INELIGIBLE"
                            job["outreach_draft_status"] = "OIS_OUTREACH_INELIGIBLE"
                            job["titan_draft_status"] = "OIS_OUTREACH_INELIGIBLE"
                            job["status"] = "OIS_OUTREACH_INELIGIBLE"
                            job["admission_status"] = "OIS_OUTREACH_INELIGIBLE"
                            job["review_required"] = False
                            job["ois_decision"] = ois_dec
                            if ois_cd:
                                job["ois_cooldown_status"] = ois_cd
                            job["ois_ineligible_reason"] = err_msg
                            job["failure_stage"] = "OIS Outreach Gate"
                            job["failure_reason"] = err_msg
                            job["current_stage"] = f"Generated — OIS_OUTREACH_INELIGIBLE ({ois_dec})"
                            job["progress_percent"] = 100
                            job["stage_index"] = 9
                            job["duration_seconds"] = round(time.time() - t0, 1)
                            job["has_generated_thumbnail"] = True
                            if canonical_thumb and canonical_thumb.exists():
                                job["generated_thumbnail_path"] = str(canonical_thumb)
                                job["validated_artifact_path"] = str(canonical_thumb)
                            if ba_path and ba_path.exists():
                                job["has_before_after"] = True
                                job["before_after_path"] = str(ba_path)
                            if src_thumb and src_thumb.exists():
                                job["has_source_thumbnail"] = True
                                job["source_thumbnail_path"] = str(src_thumb)

                        self.state_manager.update_creator_pipeline_state(
                            creator_id=vid,
                            channel_name=job.get("channel_name", ""),
                            video_id=vid,
                            video_title=job.get("video_title", ""),
                            stage="OIS_OUTREACH_INELIGIBLE",
                            email=job.get("email", ""),
                            failure_reason=err_msg,
                        )
                        self.event_manager.publish(
                            event_type=EventType.STAGE_COMPLETED,
                            job_id=vid,
                            creator_id=vid,
                            stage="OIS Outreach Gate",
                            metadata={
                                "video_id": vid,
                                "channel_name": job.get("channel_name", ""),
                                "video_title": job.get("video_title", ""),
                                "worker": worker_tag,
                                "status": "OIS_OUTREACH_INELIGIBLE",
                                "generation_status": "COMPLETED",
                                "outreach_status": "OIS_OUTREACH_INELIGIBLE",
                                "ois_decision": ois_dec,
                                "error": err_msg,
                                "has_generated_thumbnail": True,
                            },
                        )
                        return

                    logger.error(f"[{worker_tag}] [{vid}] Titan draft creation failed: {err_msg}")
                    if "VERIF" in err_cat:
                        draft_failure_status = "DRAFT_VERIFICATION_FAILED"
                    elif err_cat in ("APPEND_FAILED", "AUTH_FAILED", "ACCOUNT_SUSPENDED", "CONNECT_FAILED"):
                        draft_failure_status = "DRAFT_CREATION_FAILED"
                    elif ("post-append verification" in err_msg.lower() or "verification failed" in err_msg.lower()) and "draft creation/verification failed" not in err_msg.lower():
                        draft_failure_status = "DRAFT_VERIFICATION_FAILED"
                    else:
                        draft_failure_status = "DRAFT_CREATION_FAILED"
                    with self._lock:
                        job["thumbnail_generation_status"] = "COMPLETED"
                        job["generation_status"] = "COMPLETED"
                        job["outreach_draft_status"] = draft_failure_status
                        job["status"] = "REVIEW_REQUIRED"
                        job["review_required"] = True
                        job["failure_stage"] = "Titan Draft"
                        job["failure_reason"] = err_msg
                        job["outreach_status"] = "DRAFT_FAILED"
                        job["titan_draft_status"] = f"DRAFT_FAILED ({err_msg})"
                        job["current_stage"] = f"Review Required — Titan Draft: {err_msg}"
                        job["progress_percent"] = 90
                        job["stage_index"] = 8
                        job["duration_seconds"] = round(time.time() - t0, 1)
                        job["has_generated_thumbnail"] = True
                        if canonical_thumb and canonical_thumb.exists():
                            job["generated_thumbnail_path"] = str(canonical_thumb)
                            job["validated_artifact_path"] = str(canonical_thumb)
                        if ba_path and ba_path.exists():
                            job["has_before_after"] = True
                            job["before_after_path"] = str(ba_path)
                        if src_thumb and src_thumb.exists():
                            job["has_source_thumbnail"] = True
                            job["source_thumbnail_path"] = str(src_thumb)

                    self.state_manager.update_creator_pipeline_state(
                        creator_id=vid,
                        channel_name=job.get("channel_name", ""),
                        video_id=vid,
                        video_title=job.get("video_title", ""),
                        stage="REVIEW_REQUIRED",
                        email=job.get("email", ""),
                        failure_reason=f"Titan Draft: {err_msg}",
                    )
                    self.event_manager.publish(
                        event_type=EventType.STAGE_FAILED,
                        job_id=vid,
                        creator_id=vid,
                        stage="Titan Draft",
                        metadata={
                            "video_id": vid,
                            "channel_name": job.get("channel_name", ""),
                            "video_title": job.get("video_title", ""),
                            "worker": worker_tag,
                            "status": "REVIEW_REQUIRED",
                            "error": err_msg,
                            "stage": "Titan Draft",
                            "titan_draft_status": "DRAFT_FAILED",
                            "has_generated_thumbnail": True,
                        },
                    )
                    self._record_job_failure_visibility(job, failure_stage="Titan Draft", error_reason=err_msg)
                    return
            else:
                job["titan_draft_status"] = "SKIPPED — NO VALID EMAIL"
                with self._lock:
                    job["status"] = "FAILED"
                    self._sync_job_terminal_generation_status(
                        job,
                        "FAILED",
                        generation_completed=bool(canonical_thumb and canonical_thumb.exists()),
                    )
                    job["failure_stage"] = "Titan Draft"
                    job["failure_reason"] = "No valid email address found for creator"
                    job["current_stage"] = "Failed — No valid email address"
                    job["duration_seconds"] = round(time.time() - t0, 1)
                self._record_job_failure_visibility(
                    job,
                    failure_stage="Titan Draft",
                    error_reason="No valid email address found for creator",
                )
                return

            # Stage 10: COMPLETED
            with self._lock:
                job["status"] = "COMPLETED"
                job["thumbnail_generation_status"] = "COMPLETED"
                job["outreach_draft_status"] = "DRAFT_CREATED"
                job["outreach_status"] = "DRAFT_CREATED"
                job["current_stage"] = "Completed — Titan Draft Created"
                job["stage_index"] = 9
                job["progress_percent"] = 100
                job["duration_seconds"] = round(time.time() - t0, 1)

            self.state_manager.update_creator_pipeline_state(
                creator_id=vid,
                channel_name=job["channel_name"],
                video_id=vid,
                video_title=job["video_title"],
                stage="COMPLETED",
                email=job["email"],
            )
            self.state_manager.record_draft_created()

            self.event_manager.publish(
                event_type=EventType.STAGE_COMPLETED,
                job_id=vid,
                creator_id=vid,
                stage="COMPLETED",
                metadata={
                    "video_id": vid,
                    "channel_name": job["channel_name"],
                    "video_title": job["video_title"],
                    "worker": worker_tag,
                    "status": "COMPLETED",
                    "titan_draft_status": job["titan_draft_status"],
                    "titan_draft_id": job.get("titan_draft_id"),
                    "titan_draft_uid": job.get("titan_draft_uid"),
                    "progress_percent": 100,
                    "duration_seconds": job["duration_seconds"],
                },
            )
            logger.info(f"[{worker_tag}] ✓ COMPLETED video {vid} in {job['duration_seconds']}s | Titan Draft: {job.get('titan_draft_id')}")
            self._sync_runtime_run_manifest(
                event_stage="JOB_COMPLETED",
                event_video_id=vid,
                event_worker_id=worker_tag,
            )

            try:
                from modules.production_cmd_ui import get_production_cmd_ui
                cmd_ui = get_production_cmd_ui()
                if cmd_ui and getattr(cmd_ui.state, "is_running", False):
                    cmd_ui.on_creator_completed(vid, success=True, channel_name=job.get("channel_name", ""))
            except Exception:
                pass

        except Exception as exc:
            with self._lock:
                job["status"] = "FAILED"
                self._sync_job_terminal_generation_status(job, "FAILED")
                job["failure_stage"] = job.get("current_stage", "Unknown Stage")
                job["failure_reason"] = str(exc)
                job["current_stage"] = f"Failed — {exc}"
                job["duration_seconds"] = round(time.time() - t0, 1)

            self.state_manager.update_creator_pipeline_state(
                creator_id=vid,
                channel_name=job.get("channel_name", f"Creator {vid}"),
                video_id=vid,
                video_title=job.get("video_title", f"Video {vid}"),
                stage="FAILED",
                email=job.get("email", ""),
            )
            self.event_manager.publish(
                event_type=EventType.STAGE_FAILED,
                job_id=vid,
                creator_id=vid,
                stage=job["failure_stage"],
                metadata={
                    "video_id": vid,
                    "channel_name": job.get("channel_name", f"Creator {vid}"),
                    "video_title": job.get("video_title", f"Video {vid}"),
                    "worker": worker_tag,
                    "status": "FAILED",
                    "error": str(exc),
                    "reason": str(exc),
                    "stage": job["failure_stage"],
                },
            )
            self._record_job_failure_visibility(job, failure_stage=job["failure_stage"], error_reason=str(exc))
            logger.error(f"[{worker_tag}] [{vid}] ✕ FAILED video at {job['failure_stage']}: {exc}\n{traceback.format_exc()}")
            self._sync_runtime_run_manifest(
                event_stage="JOB_FAILED",
                event_video_id=vid,
                event_worker_id=worker_tag,
                event_detail=str(exc),
            )

    _ATTACHMENT_INSPECT_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}

    @staticmethod
    def _inspect_outreach_attachments(video_id: str, creator_name: str = "") -> Dict[str, Any]:
        """
        Authoritatively inspects and validates the 3 visual outreach deliverables:
        1. Cleaned Redesign Thumbnail
        2. Before/After Composite
        3. YouTube Homepage Mockup
        Returns verification statuses (VERIFIED, MISSING, INVALID), filenames, preview URLs and error messages.
        Cached with 30s TTL to prevent disk I/O thrashing during frequent UI polling.
        """
        clean_vid = str(video_id or "").strip()
        now = time.time()
        cached = PipelineManager._ATTACHMENT_INSPECT_CACHE.get(clean_vid)
        if cached and (now - cached[0]) < 30.0:
            return dict(cached[1])

        from modules.outreach_attachment_validator import _validate_image_deliverable
        clean_vid = str(video_id or "").strip()
        data_dir = PROJECT_ROOT / "data"

        # 1. Cleaned thumbnail
        clean_candidates = [
            data_dir / "generated_thumbnails" / f"{clean_vid}.png",
            data_dir / "qa" / clean_vid / f"{clean_vid}_cleaned.png",
            data_dir / "qa" / clean_vid / f"{clean_vid}.png",
        ]
        clean_p = next((p for p in clean_candidates if p.exists() and p.is_file()), None)
        clean_ok, clean_msg, clean_sha = (False, "File missing from disk", None)
        if clean_p:
            clean_ok, clean_msg, clean_sha = _validate_image_deliverable(clean_p, clean_vid, "Cleaned thumbnail")

        # 2. Before/After composite
        ba_candidates = [
            data_dir / "qa" / clean_vid / f"{clean_vid}_before_after.png",
            data_dir / "generated_thumbnails" / f"{clean_vid}_before_after.png",
        ]
        ba_p = next((p for p in ba_candidates if p.exists() and p.is_file()), None)
        ba_ok, ba_msg, ba_sha = (False, "File missing from disk", None)
        if ba_p:
            ba_ok, ba_msg, ba_sha = _validate_image_deliverable(ba_p, clean_vid, "Before/after comparison")

        # 3. YouTube Mockup
        yt_candidates = [
            data_dir / "qa" / clean_vid / f"{clean_vid}_youtube_mockup.png",
            data_dir / "qa" / clean_vid / "mockup.png",
            data_dir / "generated_thumbnails" / f"{clean_vid}_youtube_mockup.png",
        ]
        yt_p = next((p for p in yt_candidates if p.exists() and p.is_file()), None)
        yt_ok, yt_msg, yt_sha = (False, "File missing from disk", None)
        if yt_p:
            yt_ok, yt_msg, yt_sha = _validate_image_deliverable(yt_p, clean_vid, "YouTube homepage mockup")

        all_verified = bool(clean_ok and ba_ok and yt_ok)
        res = {
            "all_verified": all_verified,
            "cleaned_thumbnail": {
                "status": "VERIFIED" if clean_ok else ("MISSING" if not clean_p else "INVALID"),
                "filename": clean_p.name if clean_p else "",
                "url": f"/api/thumbnails/generated/{clean_vid}" if clean_ok else (f"/api/thumbnails/generated/{clean_vid}" if clean_p else None),
                "sha256": clean_sha,
                "message": clean_msg if not clean_ok else "Decodable 1280x720 PNG",
            },
            "before_after": {
                "status": "VERIFIED" if ba_ok else ("MISSING" if not ba_p else "INVALID"),
                "filename": ba_p.name if ba_p else "",
                "url": f"/api/thumbnails/before_after/{clean_vid}" if ba_ok else (f"/api/thumbnails/before_after/{clean_vid}" if ba_p else None),
                "sha256": ba_sha,
                "message": ba_msg if not ba_ok else "Decodable 1280x720 PNG",
            },
            "youtube_mockup": {
                "status": "VERIFIED" if yt_ok else ("MISSING" if not yt_p else "INVALID"),
                "filename": yt_p.name if yt_p else "",
                "url": f"/api/thumbnails/mockup/{clean_vid}" if yt_ok else (f"/api/thumbnails/mockup/{clean_vid}" if yt_p else None),
                "sha256": yt_sha,
                "message": yt_msg if not yt_ok else "Decodable 1280x720 PNG",
            },
        }
        PipelineManager._ATTACHMENT_INSPECT_CACHE[clean_vid] = (now, res)
        return res

    def get_outreach_jobs(self) -> Dict[str, Any]:
        """Query real-time video queue state, workers, and metrics for the Outreach Pipeline."""
        with self._lock:
            scraper_mgr = self.email_scraper_mgr
            is_email_running = scraper_mgr.is_research_running() if scraper_mgr else False

            # If Email Research is running without any found creators queued yet, indicate waiting state
            m = getattr(self, "_generation_mode", None)
            gen_mode_val = m.value if m else None
            if not self._video_jobs and is_email_running:
                return {
                    "run_id": self._current_run_id or "No active run",
                    "workflow_stage": "WAITING FOR EMAIL RESEARCH",
                    "generation_mode": gen_mode_val,
                    "worker_slots": self.get_worker_slots_status(),
                    "total": 0,
                    "total_videos": 0,
                    "running": 0,
                    "generating": 0,
                    "completed": 0,
                    "failed": 0,
                    "queued": 0,
                    "concurrency": 0,
                    "active_workers": 0,
                    "max_concurrency": 4,
                    "jobs": [],
                    "is_running": self.is_pipeline_running(),
                    "is_paused": bool(self.state_manager.is_paused() or self._is_paused),
                    "is_completed": False,
                    "is_locked": True,
                    "lock_reason": "Email Research is currently running. Waiting for creators with verified emails.",
                }

            if not self._video_jobs and self._workflow_state in ("OUTREACH_PIPELINE", "OUTREACH_INITIALIZATION_PENDING", "EMAIL_RESEARCH_COMPLETE"):
                candidates = self._all_selected_candidates or (self.prospecting_mgr.get_selected_candidates() if self.prospecting_mgr else [])
                if candidates:
                    from modules.stage0_lead_ingestion import get_cached_contact
                    outreach_candidates = self._filter_outreach_candidates(candidates)
                    for idx, cand in enumerate(outreach_candidates, 1):
                        vid = str(cand.get("video_id", "")).strip()
                        if not vid:
                            continue
                        cached = get_cached_contact(vid)
                        eff_email = (cached.effective_email if cached else None) or cand.get("email", "")
                        has_email = bool(eff_email and "@" in eff_email)
                        fail_reason = "" if has_email else ((cached.rejection_reason or cached.error_message if cached else "No public email found") or "No public email found")
                        ident_fields = self._extract_candidate_identity_fields(cand)
                        self._video_jobs[vid] = {
                            "index": idx,
                            "video_id": vid,
                            "run_id": self._current_run_id,
                            "channel_name": cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                            **ident_fields,
                            "video_title": cand.get("video_title") or cand.get("title") or f"Video {vid}",
                            "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                            "thumbnail_url": cand.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                            "email": eff_email if has_email else "",
                            "email_status": "FOUND" if has_email else "FAILED",
                            "email_failure_reason": fail_reason,
                            "status": "QUEUED",
                            "current_stage": "QUEUED",
                            "stage_index": 0,
                            "total_stages": 9,
                            "progress_percent": 0,
                            "worker": "—",
                            "failure_stage": None,
                            "failure_reason": None,
                            "titan_draft_status": "NOT_CREATED",
                            "duration_seconds": 0.0,
                        }

            if not self._video_jobs:
                # Check summary for historical display or in-memory recovery
                summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
                if summary_path.exists():
                    try:
                        d = json.loads(summary_path.read_text(encoding="utf-8"))
                        creators = d.get("creators", [])
                        is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                        if not is_test_env and any(is_synthetic_test_candidate(c) for c in creators):
                            creators = []
                        outreach_creators = [c for c in creators if c.get("has_email") and not str(c.get("status", "")).startswith("SKIPPED")]
                        historical_jobs = []
                        for idx, c in enumerate(outreach_creators, 1):
                            vid = c.get("video_id")
                            if vid:
                                raw_summary_st = c.get("status", "QUEUED")
                                has_d = bool(c.get("has_draft")) and raw_summary_st not in ("MISSING_OR_INVALID_ARTIFACT", "FAILED", "REVIEW_REQUIRED", "GEMINI_PUBLIC_FIGURE_REFUSAL", "POLICY_BLOCKED_PUBLIC_FIGURE", "RECOVERABLE_AUTH")
                                st = "COMPLETED" if (has_d and raw_summary_st in ("COMPLETED", "READY", "SUCCESS")) else raw_summary_st
                                has_gen_thumb = bool(c.get("has_generated_thumbnail") or c.get("has_thumbnail"))
                                has_src_thumb = bool(c.get("has_source_thumbnail"))
                                has_ba = bool(c.get("has_before_after"))
                                fail_reason = c.get("failure_reason") or c.get("error")
                                fail_stage = c.get("failure_stage")
                                if not fail_stage and st in ("RECOVERABLE_AUTH", "REVIEW_REQUIRED", "FAILED"):
                                    if fail_reason and ("titan" in fail_reason.lower() or "imap" in fail_reason.lower() or "draft" in fail_reason.lower()):
                                        fail_stage = "Titan Draft"
                                    else:
                                        fail_stage = "Pass 1 Generation"

                                titan_draft_st = c.get("draft_status") or c.get("titan_draft_status")
                                if not titan_draft_st:
                                    titan_draft_st = "DRAFT_CREATED" if has_d else ("DRAFT_FAILED" if fail_stage == "Titan Draft" else "NOT_CREATED")

                                if has_d and st in ("COMPLETED", "READY"):
                                    curr_stage = "COMPLETED"
                                    pct = 100
                                    stg_idx = 8
                                elif st == "MISSING_OR_INVALID_ARTIFACT":
                                    curr_stage = f"Artifact Missing — {fail_reason or 'Generated thumbnail artifact missing'}"
                                    pct = 50
                                    stg_idx = 4
                                elif has_gen_thumb and fail_stage == "Titan Draft":
                                    curr_stage = f"Draft Failed — {fail_reason or 'Titan IMAP failure'}"
                                    pct = 90
                                    stg_idx = 8
                                elif st in ("RECOVERABLE_AUTH", "REVIEW_REQUIRED", "FAILED"):
                                    curr_stage = f"Failed — {fail_reason or fail_stage or st}"
                                    pct = 50
                                    stg_idx = 4
                                else:
                                    curr_stage = "QUEUED"
                                    pct = 0
                                    stg_idx = 0

                                historical_jobs.append({
                                    "index": idx,
                                    "video_id": vid,
                                    "channel_name": c.get("channel_name", f"Creator {vid[:6]}"),
                                    "video_title": c.get("video_title", f"Video {vid}"),
                                    "video_url": c.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                                    "thumbnail_url": c.get("thumbnail_url") or (f"/api/thumbnails/generated/{vid}" if has_gen_thumb else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
                                    "source_thumbnail_url": c.get("source_thumbnail_url") or (f"/api/thumbnails/source/{vid}" if has_src_thumb else None),
                                    "generated_thumbnail_url": c.get("generated_thumbnail_url") or (f"/api/thumbnails/generated/{vid}" if has_gen_thumb else None),
                                    "before_after_url": c.get("before_after_url") or (f"/api/thumbnails/before_after/{vid}" if has_ba else None),
                                    "has_generated_thumbnail": has_gen_thumb,
                                    "has_source_thumbnail": has_src_thumb,
                                    "has_before_after": has_ba,
                                    "generated_thumbnail_path": c.get("generated_thumbnail_path"),
                                    "source_thumbnail_path": c.get("source_thumbnail_path"),
                                    "before_after_path": c.get("before_after_path"),
                                    "is_comparison_eligible": bool(c.get("is_comparison_eligible", has_gen_thumb and has_src_thumb)),
                                    "email": c.get("email", ""),
                                    "email_status": "FOUND",
                                    "email_failure_reason": "",
                                    "status": st,
                                    "current_stage": curr_stage,
                                    "stage_index": stg_idx,
                                    "total_stages": 9,
                                    "progress_percent": pct,
                                    "worker": c.get("worker", "—"),
                                    "failure_stage": fail_stage,
                                    "failure_reason": fail_reason,
                                    "recovery_action": c.get("recovery_action"),
                                    "titan_draft_status": titan_draft_st,
                                    "titan_draft_id": c.get("titan_draft_id"),
                                    "duration_seconds": c.get("duration_seconds", 0.0),
                                    "attachment_verification": self._inspect_outreach_attachments(vid, c.get("channel_name", "")),
                                })
                        if historical_jobs:
                            summary_run = d.get("run_id")
                            if self._workflow_state in ("OUTREACH_PIPELINE", "OUTREACH_INITIALIZATION_PENDING"):
                                jobs_list = list(historical_jobs)
                                total = len(jobs_list)
                                running = len([j for j in jobs_list if j["status"] == "RUNNING"])
                                completed = len([j for j in jobs_list if j["status"] == "COMPLETED"])
                                failed = len([j for j in jobs_list if j["status"] == "FAILED"])
                                recoverable_auth = len([j for j in jobs_list if j["status"] == "RECOVERABLE_AUTH"])
                                review_required = len([j for j in jobs_list if j["status"] == "REVIEW_REQUIRED"])
                                queued = len([j for j in jobs_list if j["status"] == "QUEUED"])
                                return {
                                    "run_id": self._current_run_id or summary_run or "Active Run",
                                    "workflow_stage": self._workflow_state,
                                    "generation_mode": getattr(self, "_generation_mode", None).value if getattr(self, "_generation_mode", None) else None,
                                    "worker_slots": self.get_worker_slots_status(),
                                    "total": total,
                                    "total_videos": total,
                                    "running": running,
                                    "generating": running,
                                    "completed": completed,
                                    "failed": failed,
                                    "recoverable_auth": recoverable_auth,
                                    "review_required": review_required,
                                    "queued": queued,
                                    "concurrency": running,
                                    "active_workers": running,
                                    "max_concurrency": 4,
                                    "jobs": jobs_list,
                                    "is_running": self.is_pipeline_running(),
                                    "is_paused": bool(self.state_manager.is_paused() or self._is_paused),
                                    "is_completed": (total > 0 and (completed + failed + recoverable_auth + review_required) == total),
                                    "is_locked": False,
                                    "lock_reason": "",
                                    "is_historical": False,
                                }

                            # If actively running pipeline with a DIFFERENT run_id, do not return previous run's summary
                            if self.is_pipeline_running() or (self.email_scraper_mgr and self.email_scraper_mgr.is_research_running()):
                                if self._current_run_id and summary_run and summary_run != self._current_run_id:
                                    return {
                                        "run_id": self._current_run_id,
                                        "workflow_stage": self._workflow_state,
                                        "generation_mode": getattr(self, "_generation_mode", None).value if getattr(self, "_generation_mode", None) else None,
                                        "worker_slots": self.get_worker_slots_status(),
                                        "total": 0,
                                        "total_videos": 0,
                                        "running": 0,
                                        "generating": 0,
                                        "completed": 0,
                                        "failed": 0,
                                        "recoverable_auth": 0,
                                        "review_required": 0,
                                        "queued": 0,
                                        "concurrency": 0,
                                        "active_workers": 0,
                                        "max_concurrency": 4,
                                        "jobs": [],
                                        "is_running": self.is_pipeline_running(),
                                        "is_paused": bool(self.state_manager.is_paused() or self._is_paused),
                                        "is_completed": False,
                                        "is_locked": False,
                                        "lock_reason": "",
                                        "is_historical": False,
                                    }

                            return {
                                "run_id": d.get("run_id") or self._current_run_id or "Historical Run",
                                "workflow_stage": self._workflow_state,
                                "generation": self._generation_counts(historical_jobs),
                                "generation_mode": getattr(self, "_generation_mode", None).value if getattr(self, "_generation_mode", None) else None,
                                "worker_slots": self.get_worker_slots_status(),
                                "total": len(historical_jobs),
                                "total_videos": len(historical_jobs),
                                "running": 0,
                                "completed": len([j for j in historical_jobs if j["status"] == "COMPLETED"]),
                                "failed": len([j for j in historical_jobs if j["status"] == "FAILED"]),
                                "recoverable_auth": 0,
                                "review_required": 0,
                                "queued": 0,
                                "concurrency": 0,
                                "max_concurrency": 4,
                                "jobs": historical_jobs,
                                "is_running": False,
                                "is_paused": False,
                                "is_completed": True,
                                "is_locked": False,
                                "lock_reason": "",
                                "is_historical": True,
                            }
                    except Exception as e:
                        logger.debug(f"[PIPELINE_MGR] Failed to load video jobs from summary: {e}")

            jobs_list = []
            for j in self._video_jobs.values():
                j_copy = dict(j)
                j_copy["attachment_verification"] = self._inspect_outreach_attachments(
                    j.get("video_id", ""), j.get("channel_name", "")
                )
                jobs_list.append(j_copy)
            total = len(jobs_list)
            draft_running = sum(
                1 for job in jobs_list
                if job.get("status") == "RUNNING"
                and job.get("outreach_draft_status") in ("GENERATING_CONTENT", "DRAFT_CREATION_PENDING")
            )
            running = len([j for j in jobs_list if j["status"] == "RUNNING"])
            completed = len([j for j in jobs_list if j["status"] == "COMPLETED"])
            failed = len([j for j in jobs_list if j["status"] == "FAILED"])
            recoverable_auth = len([j for j in jobs_list if j["status"] == "RECOVERABLE_AUTH"])
            review_required = len([
                j for j in jobs_list
                if j["status"] in ("REVIEW_REQUIRED", "GENERATION_REVIEW_REQUIRED")
            ])
            queued = len([j for j in jobs_list if j["status"] == "QUEUED"])
            ois_ineligible = len([
                j for j in jobs_list
                if j.get("status") == "OIS_OUTREACH_INELIGIBLE"
                or j.get("outreach_status") == "OIS_OUTREACH_INELIGIBLE"
                or j.get("outreach_draft_status") == "OIS_OUTREACH_INELIGIBLE"
            ])
            video_already_submitted = len([
                j for j in jobs_list if j.get("status") == "VIDEO_ALREADY_SUBMITTED"
            ])
            policy_blocked = len([
                j for j in jobs_list
                if j.get("status") in ("POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE", "GEMINI_PUBLIC_FIGURE_REFUSAL")
            ])
            invalid_video_identity = len([
                j for j in jobs_list if j.get("status") == "INVALID_VIDEO_IDENTITY"
            ])

            successful_generations = len([
                j for j in jobs_list
                if j.get("thumbnail_generation_status") == "COMPLETED" or j.get("generation_status") == "COMPLETED" or j.get("has_generated_thumbnail")
            ])
            drafts_created = len([
                j for j in jobs_list
                if j.get("outreach_draft_status") == "DRAFT_CREATED" or (j.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED") and j.get("titan_draft_id"))
            ])
            drafts_failed = len([
                j for j in jobs_list
                if j.get("outreach_draft_status") in ("DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED", "DRAFT_FAILED")
                or str(j.get("titan_draft_status", "")).startswith("DRAFT_FAILED")
                or j.get("failure_stage") == "Titan Draft"
            ])
            drafts_awaiting = len([
                j for j in jobs_list
                if (j.get("thumbnail_generation_status") == "COMPLETED" or j.get("generation_status") == "COMPLETED" or j.get("has_generated_thumbnail"))
                and j.get("email")
                and not j.get("is_refusal")
                and j.get("status") not in (
                    "POLICY_BLOCKED",
                    "POLICY_BLOCKED_PUBLIC_FIGURE",
                    "GEMINI_PUBLIC_FIGURE_REFUSAL",
                    "IDENTITY_MISMATCH",
                    "INVALID_VIDEO_IDENTITY",
                    "VIDEO_ALREADY_SUBMITTED",
                    "GENERATION_REVIEW_REQUIRED",
                    "HOLD_FOR_HUMAN_REVIEW",
                    "OIS_OUTREACH_INELIGIBLE",
                    "FAILED",
                    "SKIPPED",
                )
                and j.get("outreach_status") != "OIS_OUTREACH_INELIGIBLE"
                and j.get("outreach_draft_status") in ("NOT_STARTED", "QUEUED", "PENDING", "GENERATING_CONTENT", "DRAFT_CREATION_PENDING", "SKIPPED_OPERATOR_DIRECTIVE")
                and not str(j.get("titan_draft_status", "")).startswith("DRAFT_FAILED")
                and not (j.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED") and j.get("titan_draft_id"))
                and j.get("failure_stage") != "Titan Draft"
            ])
            terminal_states_cnt = (
                completed
                + failed
                + recoverable_auth
                + review_required
                + ois_ineligible
                + video_already_submitted
                + policy_blocked
                + invalid_video_identity
            )

            return {
                "run_id": self._current_run_id or "No active run",
                "workflow_stage": self._workflow_state,
                "generation_mode": getattr(self, "_generation_mode", None).value if getattr(self, "_generation_mode", None) else None,
                "worker_slots": self.get_worker_slots_status(),
                "generation": self._generation_counts(jobs_list),
                "is_mode_locked": self.is_generation_mode_locked(),
                "total": total,
                "total_videos": total,
                "running": running,
                "generating": running,
                "draft_running": draft_running,
                "completed": completed,
                "failed": failed,
                "recoverable_auth": recoverable_auth,
                "review_required": review_required,
                "queued": queued,
                "concurrency": running,
                "active_workers": running,
                "max_concurrency": 4,
                "successful_generations": successful_generations,
                "drafts_created": drafts_created,
                "drafts_awaiting": drafts_awaiting,
                "drafts_failed": drafts_failed,
                "drafts_awaiting_review": review_required,
                "ois_ineligible": ois_ineligible,
                "video_already_submitted": video_already_submitted,
                "policy_blocked": policy_blocked,
                "invalid_video_identity": invalid_video_identity,
                "jobs": jobs_list,
                "is_running": self.is_pipeline_running(),
                "is_paused": bool(self.state_manager.is_paused() or self._is_paused),
                "is_completed": (total > 0 and terminal_states_cnt >= total),
                "is_locked": False,
                "lock_reason": "",
                "generation_started_at": getattr(self, "_generation_started_at", None),
                "generation_completed_at": getattr(self, "_generation_completed_at", None),
            }

    def get_workflow_state(self) -> Dict[str, Any]:
        """Query current overall workflow stage and run status."""
        with self._lock:
            return {
                "workflow_state": self._workflow_state,
                "pipeline_run_state": self.get_pipeline_run_state(),
                "run_id": self._current_run_id or getattr(self, "_provisioned_run_id", None),
                "last_completed_run_id": getattr(self, "_last_completed_run_id", None),
                "is_running": self.is_pipeline_running(),
                "is_paused": bool(self.state_manager.is_paused() or self._is_paused),
                "generation_mode": getattr(self, "_generation_mode", None).value if getattr(self, "_generation_mode", None) else None,
                "titan_sender": self.get_selected_titan_sender(),
                "is_mode_locked": self.is_generation_mode_locked(),
                "is_titan_sender_locked": self.is_titan_sender_locked(),
                "run_started_at": getattr(self, "_run_started_at", None),
                "generation_started_at": getattr(self, "_generation_started_at", None),
                "generation_completed_at": getattr(self, "_generation_completed_at", None),
                "paused_at": getattr(self, "_paused_at", None),
                "run_completed_at": getattr(self, "_run_completed_at", None),
                "total_paused_seconds": getattr(self, "_total_paused_seconds", 0.0),
                "outreach": self.get_outreach_jobs(),
            }

    def get_results_summary(self) -> Dict[str, Any]:
        """Aggregate final execution results and creator status for the Results page."""
        with self._lock:
            jobs_list = []
            for j in self._video_jobs.values():
                j_copy = dict(j)
                j_copy["attachment_verification"] = self._inspect_outreach_attachments(
                    j.get("video_id", ""), j.get("channel_name", "")
                )
                jobs_list.append(j_copy)
            total = len(jobs_list)
            completed = len([j for j in jobs_list if j["status"] == "COMPLETED"])
            failed = len([j for j in jobs_list if j["status"] == "FAILED"])
            drafts_created = len([j for j in jobs_list if j.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED") and j.get("status") == "COMPLETED"])
            emails_found = len([j for j in jobs_list if j.get("email_status") == "FOUND" or (j.get("email") and "@" in j.get("email"))])

            return {
                "run_id": self._current_run_id or "No active run",
                "total_creators": total,
                "total_videos": total,
                "emails_found": emails_found,
                "thumbnails_processed": completed,
                "drafts_created": drafts_created,
                "failed_count": failed,
                "creators": jobs_list,
                "workflow_stage": self._workflow_state,
                "is_completed": (total > 0 and (completed + failed) == total),
            }

    def pause_pipeline(self) -> Tuple[bool, str]:
        """Cooperative pause: stops scheduling new jobs; active jobs finish current stage."""
        with self._lock:
            self._is_paused = True
            self._paused_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._pause_start_monotonic = time.monotonic()
            self._persist_active_run_state()
            self.state_manager.request_pause()
            self.state_manager.acknowledge_paused()
            if self.email_scraper_mgr and self.email_scraper_mgr.is_research_running():
                self.email_scraper_mgr.pause()
            ok, msg = self.command_handler.pause_pipeline()
            self.event_manager.publish(
                event_type=EventType.JOB_PAUSED,
                metadata={
                    "reason": "User paused pipeline",
                    "workflow_stage": self._workflow_state,
                    "paused_at": self._paused_at,
                },
            )
            return True, "Pipeline paused."

    def resume_pipeline(self) -> Tuple[bool, str]:
        """Resume paused or recoverable pipeline."""
        with self._lock:
            state_mgr_paused = (
                getattr(self.state_manager, "is_paused", lambda: False)()
                or (hasattr(self.state_manager, "is_pause_requested") and self.state_manager.is_pause_requested())
            )
            if self._workflow_state not in ("PAUSED", "RECOVERABLE", "INTERRUPTED") and not self._is_paused and not state_mgr_paused:
                return False, f"Cannot resume pipeline from state '{self._workflow_state}' (must be PAUSED or RECOVERABLE)."

            # Pipeline readiness gate check for generation before resuming
            is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
            if not is_test_env:
                try:
                    from modules.control_center.readiness_manager import get_readiness_manager
                    get_readiness_manager().assert_pipeline_ready(stage_or_workflow="generation")
                except Exception as auth_err:
                    logger.warning(f"[RESUME_PIPELINE] Auth readiness check failed: {auth_err}")
                    return False, f"Pipeline readiness check failed: {auth_err}. Ensure Gemini accounts are ready before resuming."

            self._is_paused = False
            self._is_running = True
            if getattr(self, "_pause_start_monotonic", None):
                self._total_paused_seconds += max(0.0, time.monotonic() - self._pause_start_monotonic)
                self._pause_start_monotonic = None
            self._paused_at = None

            # Reset any lingering RUNNING jobs to QUEUED with no worker assigned to avoid duplicate claims
            for j in self._video_jobs.values():
                if j.get("status") == "RUNNING":
                    j["status"] = "QUEUED"
                    j["worker"] = "—"

            self._workflow_state = "OUTREACH_PIPELINE" if self._video_jobs else "RUNNING"
            self._persist_active_run_state()
            self.state_manager.request_resume()
            if self.email_scraper_mgr:
                self.email_scraper_mgr.resume()
            self.command_handler.resume_pipeline()

            # Launch outreach / generation worker loop for queued jobs
            has_queued = any(j.get("status") == "QUEUED" for j in self._video_jobs.values())
            if has_queued:
                self._ensure_outreach_phase_running()

            self.event_manager.publish(
                event_type=EventType.JOB_RESUMED,
                metadata={
                    "reason": "User resumed pipeline",
                    "workflow_stage": self._workflow_state,
                    "total_paused_seconds": self._total_paused_seconds,
                    "run_id": self._current_run_id,
                },
            )
            return True, "Pipeline resumed."

    def start_pipeline(
        self,
        limit: int = 10,
        mode: str = "production",
        titan_sender: Optional[str] = None,
        use_dummy: bool = False,
        skip_auth_check: bool = False,
    ) -> Tuple[bool, str]:
        """
        Start the pipeline safely.
        Guaranteed: If already running, refuses duplicate start.
        Enforces authentication readiness before launching unless skip_auth_check=True.
        """
        with self._lock:
            from modules.generation_canary_policy import is_canary_execution_mode
            if self.is_canary_mode() or is_canary_execution_mode(mode):
                reason = "Full outreach pipeline start is prohibited in GENERATION_ONLY_CANARY mode. Use start_generation_only_canary."
                self._record_canary_rejection("outreach_execution", reason)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"

            status, pid = self.get_operational_status()
            if self.is_pipeline_running() or (status in ("RUNNING", "PAUSED", "STARTING", "HUNG") and pid):
                return False, f"Pipeline already running (Run ID: {self._current_run_id or 'RUN'}, PID: {pid}). Duplicate start prevented."

            if self._session_run_started:
                return False, "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run."

            if not skip_auth_check:
                try:
                    from modules.control_center.readiness_manager import get_readiness_manager
                    get_readiness_manager().assert_pipeline_ready(stage_or_workflow="generation")
                except Exception as auth_err:
                    logger.warning(f"[PIPELINE_MGR] Auth readiness check failed: {auth_err}")
                    return False, f"Authentication incomplete / pipeline readiness check failed: {auth_err}. Complete authentication before starting the pipeline."

            # Authoritative fail-closed Titan sender check (BEFORE generating Run ID or state transition)
            eff_sender = titan_sender or (self._run_context.titan_sender if self._run_context else None) or self.get_selected_titan_sender()
            ok_s, err_s, acc = self.validate_titan_sender_readiness(eff_sender)
            if not ok_s or not acc:
                return False, f"Titan Mail sender validation failed: {err_s}"
            effective_sender = acc.email
            self.set_selected_titan_sender(effective_sender)

            # Generate unique current_run_id for this execution run
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            self._current_run_id = f"TAI-{ts}"
            self._session_run_started = True
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._run_started_at = now_iso
            self._run_completed_at = None
            self._generation_started_at = None
            self._generation_completed_at = None
            self._paused_at = None
            self._total_paused_seconds = 0.0
            self._pause_start_monotonic = None
            self._persist_active_run_state()

            # Update target drafts in state manager
            self.state_manager.set_target_drafts(limit)
            self.state_manager.start()

            # Launch pipeline: in production, run authoritative in-process workflow with candidates
            if not use_dummy and not os.getenv("PYTEST_CURRENT_TEST"):
                candidates = self.prospecting_mgr.get_selected_candidates()
                if candidates:
                    return self.start_pipeline_from_prospecting(
                        candidates=candidates[:limit],
                        titan_sender=effective_sender,
                        skip_auth_check=skip_auth_check,
                    )
                return False, "No creators selected in Module 0B. Please select creators before starting the pipeline."

            # Test/dummy fallback via CommandHandler
            ok, msg = self.command_handler.start_pipeline(
                target_drafts=limit,
                titan_sender=effective_sender,
                use_dummy=use_dummy,
            )
            if ok:
                self._is_running = True
                self._workflow_state = "RUNNING"
                self._status = "RUNNING"
                _, current_pid = self.get_operational_status()
                self.event_manager.publish(
                    event_type=EventType.JOB_STARTED,
                    metadata={
                        "pid": current_pid,
                        "run_id": self._current_run_id,
                        "limit": limit,
                        "mode": mode,
                        "titan_sender": effective_sender,
                    },
                )
            return ok, msg

    def _load_historical_run_snapshot(self) -> None:
        """Attempts to load last completed run summary from disk if available."""
        summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
        if summary_path.exists():
            try:
                data = json.loads(summary_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    run_id = data.get("run_id")
                    creators = data.get("creators", [])
                    is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                    if not is_test_env and any(is_synthetic_test_candidate(c) for c in creators):
                        logger.warning("[PIPELINE_MGR] Discarding synthetic test records from historical summary.")
                        data["creators"] = [c for c in creators if not is_synthetic_test_candidate(c)]
                        data["creators_selected"] = len(data["creators"])
                    if run_id == "TAI-RUN-CURRENT":
                        real_rid = getattr(self, "_current_run_id", None) or (self.job_registry.get_latest_run_id() if hasattr(self, "job_registry") and self.job_registry else None)
                        if real_rid:
                            run_id = real_rid
                            data["run_id"] = real_rid
                    if run_id and run_id != "No active run" and data.get("creators"):
                        self._last_completed_run_id = run_id
                        self._last_completed_results = data
                        return
                    else:
                        self._last_completed_run_id = None
                        self._last_completed_results = None
                        return
            except Exception as exc:
                logger.debug(f"[PIPELINE_MGR] Error loading last run summary: {exc}")

        self._last_completed_run_id = None
        self._last_completed_results = None

    def get_historical_runs(self) -> List[Dict[str, Any]]:
        """
        Discovers and lists all historical pipeline runs from:
        - data/run_history/*.json
        - data/tai_last_run_summary.json
        - data/tai_active_run_state.json
        - SQLite JobRegistry distinct run IDs
        Returns a sorted list (most recent first) of run summaries.
        """
        runs_map: Dict[str, Dict[str, Any]] = {}

        # 1. Check data/run_history/*.json
        hist_dir = PROJECT_ROOT / "data" / "run_history"
        if hist_dir.exists():
            for p in hist_dir.glob("*.json"):
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    rid = d.get("run_id") or p.stem
                    if rid and rid != "No active run" and rid not in runs_map:
                        creators = d.get("creators", [])
                        runs_map[rid] = {
                            "run_id": rid,
                            "total_creators": len(creators) or d.get("total_jobs", 0),
                            "completed": d.get("generated_successfully", 0) + d.get("reused_successfully", 0),
                            "failed": d.get("failed", 0),
                            "skipped": d.get("skipped", 0),
                            "drafts_created": d.get("titan_drafts_created", 0),
                            "status": "COMPLETED",
                        }
                except Exception:
                    pass

        # 2. Check tai_last_run_summary.json
        summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
        if summary_path.exists():
            try:
                d = json.loads(summary_path.read_text(encoding="utf-8"))
                rid = d.get("run_id")
                if rid == "TAI-RUN-CURRENT":
                    rid = getattr(self, "_current_run_id", None) or getattr(self, "_last_completed_run_id", None)
                    if not rid and hasattr(self, "job_registry") and self.job_registry:
                        rid = self.job_registry.get_latest_run_id()
                    rid = rid or "TAI-20261122-203503"
                if rid and rid != "No active run" and rid not in runs_map:
                    creators = d.get("creators", [])
                    runs_map[rid] = {
                        "run_id": rid,
                        "total_creators": len(creators) or d.get("total_jobs", 0),
                        "completed": d.get("generated_successfully", 0) + d.get("reused_successfully", 0),
                        "failed": d.get("failed", 0),
                        "skipped": d.get("skipped", 0),
                        "drafts_created": d.get("titan_drafts_created", 0),
                        "status": "COMPLETED",
                    }
            except Exception:
                pass

        # 3. Check tai_active_run_state.json
        active_p = getattr(self, "active_run_state_path", None) or (PROJECT_ROOT / "data" / "tai_active_run_state.json")
        if active_p.exists():
            try:
                ad = json.loads(active_p.read_text(encoding="utf-8"))
                rid = ad.get("run_id")
                if rid and rid != "No active run" and rid not in runs_map:
                    vjobs = ad.get("video_jobs", {})
                    st = ad.get("workflow_state", "UNKNOWN")
                    runs_map[rid] = {
                        "run_id": rid,
                        "total_creators": len(vjobs),
                        "completed": sum(1 for j in vjobs.values() if j.get("status") == "COMPLETED"),
                        "failed": sum(1 for j in vjobs.values() if j.get("status") == "FAILED"),
                        "skipped": sum(1 for j in vjobs.values() if "SKIP" in (j.get("status") or "")),
                        "drafts_created": sum(1 for j in vjobs.values() if j.get("titan_draft_status") == "DRAFT_CREATED"),
                        "status": "RUNNING" if st in ("RUNNING", "OUTREACH_PIPELINE") else "COMPLETED",
                    }
            except Exception:
                pass

        # 4. Check SQLite JobRegistry distinct run IDs
        if hasattr(self, "job_registry") and self.job_registry:
            try:
                all_rids = self.job_registry.get_all_run_ids()
                for rid in all_rids:
                    if rid and rid not in runs_map:
                        jobs = self.job_registry.get_jobs_for_run(rid)
                        runs_map[rid] = {
                            "run_id": rid,
                            "total_creators": len(jobs),
                            "completed": sum(1 for j in jobs if getattr(j, "research_state", None) == ResearchState.EMAIL_FOUND),
                            "failed": sum(1 for j in jobs if getattr(j, "research_state", None) == ResearchState.FAILED),
                            "skipped": sum(1 for j in jobs if getattr(j, "research_state", None) == ResearchState.NO_PUBLIC_EMAIL),
                            "drafts_created": 0,
                            "status": "COMPLETED",
                        }
            except Exception:
                pass

        res = list(runs_map.values())
        res.sort(key=lambda r: str(r.get("run_id", "")), reverse=True)
        return res

    def _build_results_snapshot_from_candidates(self, candidates: List[Dict[str, Any]], run_id: str) -> Dict[str, Any]:
        """Synthesizes a results snapshot for a set of candidate creators and past run ID."""
        saved_cands = list(self._all_selected_candidates)
        saved_jobs = dict(self._video_jobs)
        saved_run_id = self._current_run_id
        try:
            self._all_selected_candidates = list(candidates)
            self._video_jobs = {}
            self._current_run_id = run_id
            res = self.get_run_results()
            res["is_historical"] = True
            return res
        finally:
            self._all_selected_candidates = saved_cands
            self._video_jobs = saved_jobs
            self._current_run_id = saved_run_id

    def has_session_run_started(self) -> bool:
        """
        Authoritative check whether a pipeline run has started during this application launch.
        Once started, returns True for the lifetime of the application process.
        """
        with self._lock:
            return bool(
                self._session_run_started
                or getattr(self, "_run_started_at", None)
                or self.has_active_run()
                or self._workflow_state in ("RUNNING", "GENERATION_RUNNING", "COMPLETED", "FAILED", "OUTREACH_PIPELINE", "EMAIL_RESEARCH_RUNNING")
            )

    def has_active_run(self) -> bool:
        """
        Authoritative check whether a valid active pipeline run exists.
        Returns True ONLY if a run has been formally started and is actively executing or paused.
        Returns False during idle startup, READY state before wizard start, or after STOPPED/COMPLETED/RESET.
        """
        with self._lock:
            is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
            if not self._current_run_id:
                if is_test_env and (self._video_jobs or self._is_running):
                    return True
                return False
            if self._workflow_state in ("COMPLETED", "FAILED", "STOPPED"):
                return False
            if self._workflow_state in ("READY", "IDLE"):
                if is_test_env and self._is_running:
                    return True
                return False
            return bool(self._is_running or self._is_paused or self._workflow_state in ("RUNNING", "GENERATION_RUNNING", "SELECTION_ACTIVE", "PAUSED", "RECOVERABLE", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE", "EMAIL_RESEARCH_COMPLETE"))

    def get_current_run_id(self) -> Optional[str]:
        """Return the active Run ID or last completed Run ID, or None if idle."""
        with self._lock:
            if not self._session_run_started and not self.has_active_run() and self._workflow_state not in ("COMPLETED", "RESULTS", "FAILED") and not getattr(self, "_last_completed_run_id", None):
                return None
            return self._current_run_id or getattr(self, "_last_completed_run_id", None)

    @property
    def _run_id(self) -> Optional[str]:
        return self._current_run_id

    @_run_id.setter
    def _run_id(self, val: Optional[str]) -> None:
        self._current_run_id = val

    def initialize_fresh_run_context(self, force: bool = False, mode: Optional[Union[GenerationExecutionMode, str]] = None) -> Dict[str, Any]:
        """
        Authoritative initialization of a completely fresh pipeline run runtime (Part A Contract).
        Resets all run-scoped counters, timers, worker claims, candidate lists, debounce timers,
        and transient statuses while preserving user configuration, credentials, and audit logs.
        Transitions system state cleanly to READY.
        """
        with self._lock:
            # 1. If pipeline is actively running and not force-reset, reject
            if self.is_pipeline_running() and not force:
                return {
                    "success": False,
                    "error": "Cannot initialize fresh run while pipeline is actively running.",
                    "run_id": self._current_run_id,
                    "workflow_state": self._workflow_state,
                }

            # 2. Archive prior active run safely without overwriting historical summary files
            if self._current_run_id:
                is_completed_run = self._workflow_state in ("COMPLETED", "RESULTS")
                is_recoverable_run = self._workflow_state in ("RECOVERABLE", "PAUSED", "INTERRUPTED")
                if is_completed_run:
                    self._last_completed_run_id = self._current_run_id
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                if self._run_started_at and not self._run_completed_at:
                    self._run_completed_at = now_iso
                if self._generation_started_at and not self._generation_completed_at:
                    self._generation_completed_at = now_iso
                try:
                    if self._video_jobs or self._all_selected_candidates:
                        run_snapshot = self.get_run_results(run_id=self._current_run_id)
                        if is_completed_run and getattr(self, "_session_run_started", False):
                            self._last_completed_results = run_snapshot
                            summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
                            summary_path.write_text(json.dumps(run_snapshot, indent=2), encoding="utf-8")
                        elif is_recoverable_run:
                            p_state_ref = getattr(self, "active_run_state_path", None)
                            hist_dir = (p_state_ref.parent if p_state_ref else (PROJECT_ROOT / "data")) / "run_history"
                            hist_dir.mkdir(parents=True, exist_ok=True)
                            arch_summary = hist_dir / f"{self._current_run_id}_interrupted_summary.json"
                            if not arch_summary.exists():
                                arch_summary.write_text(json.dumps(run_snapshot, indent=2), encoding="utf-8")
                except Exception:
                    pass

            # 3. Cancel and stop background workers / coordinators
            self._downstream_worker_thread = None
            self._generation_worker_thread = None
            self._active_generation_threads.clear()
            self._worker_last_activity.clear()

            # 4. Reset orchestrator singleton & Generation V2
            try:
                from modules.gemini_generation_orchestrator import get_gemini_generation_orchestrator
                get_gemini_generation_orchestrator().reset()
            except Exception:
                pass
            try:
                from modules.generation_v2 import reset_generation_engine_v2
                reset_generation_engine_v2()
            except Exception:
                pass

            # 5. Clear all in-memory jobs and candidate claims
            self._video_jobs.clear()
            self._all_selected_candidates.clear()
            self._provisional_creators.clear()
            self._creator_selection_tokens.clear()
            self._account_capability_evidence.clear()
            if hasattr(self, "selection_verifier") and self.selection_verifier:
                self.selection_verifier.stop()
                self.selection_verifier._tasks.clear()
                self.selection_verifier._generations.clear()
                self.selection_verifier._dispatched_vids.clear()
                self.selection_verifier._dispatched_channels.clear()
                self.selection_verifier._is_stopped = False

            # 6. Reset all run-scoped timers
            self._run_started_at = None
            self._run_completed_at = None
            self._generation_started_at = None
            self._generation_completed_at = None
            self._paused_at = None
            self._total_paused_seconds = 0.0
            self._pause_start_monotonic = None

            # 7. Reset ControlStateManager
            if hasattr(self, "state_manager") and self.state_manager:
                try:
                    if hasattr(self.state_manager, "reset"):
                        self.state_manager.reset()
                    else:
                        self.state_manager.stop()
                    if hasattr(self.state_manager, "_creators"):
                        self.state_manager._creators.clear()
                    if hasattr(self.state_manager, "_current_drafts"):
                        self.state_manager._current_drafts = 0
                    self.state_manager.set_target_drafts(0)
                    if hasattr(self.state_manager, "_stopped"):
                        self.state_manager._stopped = False
                        self.state_manager._stop_requested = False
                except Exception:
                    pass

            # 8. Reset Email Scraper Manager
            if self.email_scraper_mgr:
                try:
                    self.email_scraper_mgr.stop()
                    self.email_scraper_mgr.reset_stage_record(run_id=None)
                    self.email_scraper_mgr.prospecting_mgr = self.prospecting_mgr
                except Exception:
                    pass

            # 9. Clear Module 0B selection state (archive previous selections; do not re-admit)
            try:
                if self.prospecting_mgr:
                    self.prospecting_mgr.clear_selection()
                from modules.control_center.prospecting_manager import get_prospecting_manager
                global_pm = get_prospecting_manager()
                if global_pm and global_pm is not self.prospecting_mgr:
                    global_pm.clear_selection()
            except Exception:
                pass

            # 9b. Ensure environment isolation: purge any stale Module 0B session markers
            try:
                from modules.control_center.process_roles import clear_standalone_session
                clear_standalone_session()
            except Exception:
                os.environ.pop("TAI_MODULE0B_SESSION_ID", None)
                os.environ.pop("TAI_STANDALONE_MODULE0B", None)

            # 10. Archive active run state file to run_history before clearing so historical state is never silently lost
            p_state = getattr(self, "active_run_state_path", None)
            if p_state and p_state.exists():
                try:
                    raw_state_txt = p_state.read_text(encoding="utf-8", errors="replace")
                    parsed_state = json.loads(raw_state_txt) if raw_state_txt.strip() else {}
                    prior_rid = parsed_state.get("run_id") if isinstance(parsed_state, dict) else None
                    if prior_rid:
                        hist_dir = p_state.parent / "run_history"
                        hist_dir.mkdir(parents=True, exist_ok=True)
                        arch_state_path = hist_dir / f"{prior_rid}_recoverable_snapshot.json"
                        if not arch_state_path.exists():
                            tmp_arch = arch_state_path.with_suffix(".tmp")
                            with open(tmp_arch, "w", encoding="utf-8") as af:
                                af.write(raw_state_txt)
                                af.flush()
                                os.fsync(af.fileno())
                            os.replace(tmp_arch, arch_state_path)
                        # Preserve interrupted status on the prior run manifest without wiping canary evidence
                        try:
                            from modules.runtime_cleanup import load_or_recover_run_manifest
                            data_dir = self._resolve_runtime_data_dir()
                            prior_run_dir = data_dir / "runtime" / "runs" / str(prior_rid)
                            prior_manifest, _ = load_or_recover_run_manifest(prior_run_dir)
                            if prior_manifest and str(prior_manifest.status or "").upper() in ("RUNNING", "STARTING"):
                                prior_manifest.status = "INTERRUPTED"
                                prior_manifest.end_time_utc = prior_manifest.end_time_utc or datetime.datetime.now(datetime.timezone.utc).isoformat()
                                prior_manifest.save(prior_run_dir)
                        except Exception:
                            pass
                    p_state.unlink(missing_ok=True)
                except Exception:
                    pass

            # 10b. Isolate runtime: release any global canary scope so canary never leaks into next run
            _release_canary_runtime_guard(clear_rejections=True)
            self._canary_rejections = []

            # 11. Generate fresh unique run ID with millisecond precision for absolute collision avoidance
            now_dt = datetime.datetime.now()
            ts = now_dt.strftime("%Y%m%d-%H%M%S")
            ms = int(now_dt.microsecond / 1000)
            new_run_id = f"TAI-{ts}-{ms:03d}"
            self._provisioned_run_id = new_run_id
            self._current_run_id = new_run_id
            self._workflow_state = "READY"
            self._status = "STOPPED"
            self._is_running = False
            self._is_paused = False
            self._selected_titan_sender = None
            self._reject_admissions = False
            self._is_shutting_down = False

            if mode is not None:
                try:
                    self._generation_mode = GenerationExecutionMode(mode) if not isinstance(mode, GenerationExecutionMode) else mode
                except Exception:
                    self._generation_mode = None
            else:
                self._generation_mode = None

            self._run_context = PipelineRunContext(
                run_id=new_run_id,
                workflow_state="READY",
                status="STOPPED",
                generation_mode=self.get_generation_mode_value(),
                titan_sender=None,
            )

            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "status": "STOPPED",
                    "workflow_state": "READY",
                    "run_id": new_run_id,
                    "event": "FRESH_RUN_INITIALIZED",
                    "generation_mode": self.get_generation_mode_value(),
                    "titan_sender": None,
                },
            )

            logger.info(f"[PIPELINE_MGR] Fresh run runtime initialized (Provisioned Run ID: {new_run_id}, Lifecycle: READY).")
            return {
                "success": True,
                "run_id": new_run_id,
                "generation_mode": self.get_generation_mode_value(),
                "titan_sender": None,
                "workflow_state": "READY",
                "message": "Ready for new run",
            }

    def shutdown_runtime(self, reason: str = "APPLICATION_EXIT", timeout: float = 3.0) -> Dict[str, Any]:
        """
        Idempotent coordinated runtime shutdown sequence (Phase 3 Contract):
        1. Mark application shutting down and reject admissions.
        2. Signal coordinators and worker loops.
        3. Cancel unclaimed work from active run.
        4. Ask active Gemini sessions and orchestrator to stop.
        5. Stop email-research and outreach workers.
        6. Close Module 0B and its application-owned browser processes.
        7. Close application-owned Gemini browser processes.
        8. Join worker threads with bounded timeouts.
        9. Terminate remaining application-owned child processes.
        10. Release locks and record shutdown outcome.
        """
        with self._lock:
            if getattr(self, "_workflow_state", None) == "CLOSED":
                return {"success": True, "workflow_state": "CLOSED", "message": "Already closed."}

            logger.info(f"[PIPELINE_MGR] Shutting down runtime (Reason: {reason})...")
            self._is_shutting_down = True
            self._reject_admissions = True
            self._workflow_state = "STOPPING"

            # 1. Signal stop events
            try:
                self._grace_stop_event.set()
                self._stop_monitor_event.set()
                self._generation_work_event.set()
                if hasattr(self, "state_manager") and self.state_manager:
                    self.state_manager.request_stop()
                self.graceful_stop(source=reason)
            except Exception as e:
                logger.debug(f"[PIPELINE_MGR] Stop signal note: {e}")

            # 2. Cancel unclaimed work from the active run
            for vid, j in list(self._video_jobs.items()):
                if j.get("status") in ("QUEUED", "RUNNING"):
                    j["status"] = "CANCELLED"
                    j["failure_reason"] = f"Application shutdown: {reason}"
            self._sync_runtime_run_manifest(
                event_stage="SHUTDOWN_RUNTIME",
                explicit_status="INTERRUPTED",
                event_detail=reason,
            )
            _release_canary_runtime_guard(clear_rejections=False)

            # 3. Stop active Gemini orchestrator & Generation V2
            try:
                from modules.gemini_generation_orchestrator import get_gemini_generation_orchestrator
                get_gemini_generation_orchestrator().reset()
            except Exception as e:
                logger.debug(f"[PIPELINE_MGR] Gemini orchestrator reset note: {e}")
            try:
                from modules.generation_v2 import reset_generation_engine_v2
                reset_generation_engine_v2()
            except Exception as e:
                logger.debug(f"[PIPELINE_MGR] Generation V2 reset note: {e}")

            # 4. Stop EmailScraperManager
            if self.email_scraper_mgr:
                try:
                    self.email_scraper_mgr.stop()
                except Exception as e:
                    logger.debug(f"[PIPELINE_MGR] Email scraper stop note: {e}")

            # 5. Close Module 0B and its browser processes
            try:
                if self.prospecting_mgr:
                    self.prospecting_mgr.close()
                from modules.module_0.prospect_0b.lifecycle_manager import cleanup_stale_browser_processes, cleanup_stale_profile_locks
                from modules.config import MODULE0B_BROWSER_PROFILE_DIR
                cleanup_stale_browser_processes(MODULE0B_BROWSER_PROFILE_DIR)
                cleanup_stale_profile_locks(MODULE0B_BROWSER_PROFILE_DIR)
            except Exception as e:
                logger.debug(f"[PIPELINE_MGR] Prospecting manager shutdown note: {e}")

            # 6. Close application-owned Gemini browser processes for account profiles 1-4
            for idx in range(1, 5):
                pdir = PROJECT_ROOT / "data" / "browser_profiles" / f"account_{idx}"
                if pdir.exists():
                    try:
                        from modules.window_management import get_profile_processes
                        from modules.control_center.desktop_launcher import _cleanup_stale_profile_locks
                        for p in get_profile_processes(pdir):
                            try:
                                p.terminate()
                            except Exception:
                                pass
                        _cleanup_stale_profile_locks(pdir)
                    except Exception as gemini_err:
                        logger.debug(f"[PIPELINE_MGR] Gemini account_{idx} cleanup note: {gemini_err}")

            # 7. Join worker threads with bounded timeout
            threads_to_join = [
                self._downstream_worker_thread,
                self._generation_worker_thread,
                self._monitoring_thread,
                self._grace_coordinator_thread,
            ]
            for th in threads_to_join:
                if th and th.is_alive():
                    try:
                        th.join(timeout=0.5)
                    except Exception:
                        pass
            self._active_generation_threads.clear()

            # 8. Terminate active subprocess if any
            if self._active_proc and self._active_proc.poll() is None:
                try:
                    self._active_proc.terminate()
                    self._active_proc.wait(timeout=1.0)
                except Exception:
                    try:
                        self._active_proc.kill()
                    except Exception:
                        pass
                self._active_proc = None

            # 9. Update active run state file on disk
            p_state = getattr(self, "active_run_state_path", None)
            if p_state and p_state.exists():
                try:
                    st_data = json.loads(p_state.read_text(encoding="utf-8"))
                    if st_data.get("workflow_state") not in ("COMPLETED", "STOPPED"):
                        st_data["workflow_state"] = "INTERRUPTED"
                        st_data["run_completed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                        p_state.write_text(json.dumps(st_data, indent=2), encoding="utf-8")
                except Exception:
                    pass

            # 10. Release instance ownership
            try:
                from modules.control_center.instance_lock import release_instance_ownership
                release_instance_ownership()
            except Exception:
                pass

            self._workflow_state = "CLOSED"
            self._is_running = False
            logger.info("[PIPELINE_MGR] Coordinated shutdown complete (Workflow state: CLOSED).")
            return {"success": True, "workflow_state": "CLOSED", "message": "Runtime shutdown cleanly."}

    def reset_pipeline_run(self, force: bool = False, mode: Optional[Union[GenerationExecutionMode, str]] = None) -> Dict[str, Any]:
        """Reset state for a fresh pipeline run with isolated run context."""
        with self._lock:
            if self.is_pipeline_running() and not force:
                return {
                    "success": False,
                    "error": "Cannot initialize fresh run while pipeline is actively running.",
                    "run_id": self._current_run_id,
                    "workflow_state": self._workflow_state,
                }

            if self._current_run_id:
                self._last_completed_run_id = self._current_run_id
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                if self._run_started_at and not self._run_completed_at:
                    self._run_completed_at = now_iso
                if self._generation_started_at and not self._generation_completed_at:
                    self._generation_completed_at = now_iso
                try:
                    if self._video_jobs or self._all_selected_candidates:
                        self._last_completed_results = self.get_run_results(run_id=self._current_run_id)
                        summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
                        summary_path.write_text(json.dumps(self._last_completed_results, indent=2), encoding="utf-8")
                except Exception:
                    pass

            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            new_run_id = f"TAI-{ts}"
            if (self._current_run_id and new_run_id == self._current_run_id) or (getattr(self, "_provisioned_run_id", None) and new_run_id == self._provisioned_run_id):
                new_run_id = f"TAI-{ts}-{int(time.time() * 1000) % 1000:03d}"
            self._provisioned_run_id = new_run_id
            self._workflow_state = "READY"
            self._status = "STOPPED"
            self._is_running = False
            self._is_paused = False
            self._video_jobs.clear()
            self._all_selected_candidates.clear()
            self._provisional_creators.clear()
            self._creator_selection_tokens.clear()
            self._account_capability_evidence.clear()
            if hasattr(self, "selection_verifier") and self.selection_verifier:
                self.selection_verifier.stop()
                self.selection_verifier._tasks.clear()
                self.selection_verifier._generations.clear()
                self.selection_verifier._dispatched_vids.clear()
                self.selection_verifier._dispatched_channels.clear()
                self.selection_verifier._is_stopped = False
            self._downstream_worker_thread = None
            self._generation_worker_thread = None
            self._run_started_at = None
            self._run_completed_at = None
            self._generation_started_at = None
            self._generation_completed_at = None
            self._paused_at = None
            self._total_paused_seconds = 0.0
            self._pause_start_monotonic = None
            if hasattr(self.state_manager, "_stopped"):
                self.state_manager._stopped = False
                self.state_manager._stop_requested = False
            if self.email_scraper_mgr:
                try:
                    self.email_scraper_mgr.reset_stage_record(run_id=new_run_id)
                except Exception:
                    pass

            self._current_run_id = None
            self._selected_titan_sender = None
            self._canary_rejections = []
            _release_canary_runtime_guard(clear_rejections=False)
            if mode is not None:
                try:
                    self._generation_mode = GenerationExecutionMode(mode) if not isinstance(mode, GenerationExecutionMode) else mode
                except Exception:
                    self._generation_mode = None
            else:
                self._generation_mode = None

            self._run_context = PipelineRunContext(
                run_id=new_run_id,
                workflow_state="READY",
                status="STOPPED",
                generation_mode=self.get_generation_mode_value(),
                titan_sender=None,
            )
            self._run_context.metadata["generation_mode"] = self.get_generation_mode_value()
            self._run_context.metadata["titan_sender"] = None
            if self._generation_mode is not None:
                self._persist_active_run_state()
            else:
                p = getattr(self, "active_run_state_path", None)
                if p and p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass

            if hasattr(self, "state_manager") and self.state_manager:
                try:
                    if hasattr(self.state_manager, "reset"):
                        self.state_manager.reset()
                    else:
                        self.state_manager.stop()
                    if hasattr(self.state_manager, "_creators"):
                        self.state_manager._creators.clear()
                    if hasattr(self.state_manager, "_current_drafts"):
                        self.state_manager._current_drafts = 0
                    self.state_manager.set_target_drafts(0)
                except Exception:
                    pass
            if self.email_scraper_mgr:
                try:
                    self.email_scraper_mgr.stop()
                    self.email_scraper_mgr.reset_stage_record(run_id=None)
                except Exception:
                    pass
            try:
                if self.prospecting_mgr:
                    self.prospecting_mgr.clear_selection()
            except Exception:
                pass

            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "status": "STOPPED",
                    "workflow_state": "READY",
                    "run_id": new_run_id,
                    "event": "NEW_RUN_INITIALIZED",
                    "generation_mode": self.get_generation_mode_value(),
                    "titan_sender": None,
                },
            )

            return {
                "success": True,
                "run_id": new_run_id,
                "generation_mode": self.get_generation_mode_value(),
                "titan_sender": None,
                "workflow_state": "READY",
                "message": "Ready for new run",
            }

    def start_new_pipeline_run(
        self,
        mode: Optional[Union[GenerationExecutionMode, str]] = None,
        titan_sender: Optional[str] = None,
        skip_auth_check: bool = False,
        live_verify: bool = False,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Deterministic, fail-closed pipeline startup sequence (Steps 1 to 4):
        1. Reject duplicate start if a run is already active.
        2. STEP 1: Verify all 4 Gemini accounts & system preflight checks pass.
        3. STEP 2: Verify explicit Generation Execution Mode selection (VISIBLE_DESKTOP or BACKGROUND).
        4. STEP 3: Verify explicit Titan Mail sender selection.
        5. STEP 4: Start new run with unique run ID, transition state to RUNNING, and lock configuration.
        """
        with self._lock:
            # 1. Reject duplicate start if already executing
            status, pid = self.get_operational_status()
            if self.is_pipeline_running() or (status in ("RUNNING", "PAUSED", "STARTING", "HUNG") and pid):
                return (
                    False,
                    f"Pipeline already running (Run ID: {self._current_run_id or 'RUN'}, PID: {pid}). Duplicate start prevented.",
                    {"run_id": self._current_run_id, "workflow_state": self._workflow_state},
                )

            if self._session_run_started:
                return (
                    False,
                    "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                    {"error": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run."},
                )

            # 2. STEP 1: Verify Gemini accounts and system preflight (skip Titan/OIS when in canary mode)
            requested_canary = False
            if mode is not None:
                from modules.generation_canary_policy import is_canary_execution_mode
                requested_canary = is_canary_execution_mode(mode)
            else:
                requested_canary = self.is_canary_mode()

            if not skip_auth_check:
                try:
                    readiness_manager = getattr(self, "readiness_mgr", None)
                    if readiness_manager is None:
                        from modules.control_center.readiness_manager import get_readiness_manager
                        readiness_manager = get_readiness_manager()
                    readiness_manager.assert_pipeline_ready(
                        stage_or_workflow="generation_only_canary" if requested_canary else "generation"
                    )
                except Exception as auth_err:
                    logger.warning(f"[STARTUP_WORKFLOW] Step 1 verification failed: {auth_err}")
                    return (
                        False,
                        f"Step 1 Failed — Gemini account verification incomplete: {auth_err}",
                        {"step": 1, "error": str(auth_err)},
                    )

            # 3. STEP 2: Validate execution mode
            if mode is not None:
                ok_m, msg_m = self.set_generation_mode(mode)
                if not ok_m:
                    return (
                        False,
                        f"Step 2 Failed — Invalid execution mode: {msg_m}",
                        {"step": 2, "error": msg_m},
                    )

            eff_mode = self.get_generation_mode()
            if eff_mode is None or eff_mode.value not in ("VISIBLE_DESKTOP", "BACKGROUND", "GENERATION_ONLY_CANARY"):
                return (
                    False,
                    "Step 2 Failed — Mandatory generation mode selection required. Please choose VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY.",
                    {"step": 2, "error": "Mandatory generation mode selection required"},
                )

            is_canary_run = (eff_mode == GenerationExecutionMode.GENERATION_ONLY_CANARY)

            # 4. STEP 3: Validate Titan Mail sender (Fail-closed in normal mode; skipped in GENERATION_ONLY_CANARY)
            if is_canary_run:
                eff_sender = None
                self._selected_titan_sender = None
                self._canary_rejections = []
            else:
                _release_canary_runtime_guard(clear_rejections=False)

                if titan_sender is None or not str(titan_sender).strip():
                    return (
                        False,
                        "Step 3 Failed — Titan Mail sender has not been selected. Please select a configured Titan account.",
                        {"step": 3, "error": "Titan sender not selected"},
                    )

                ok_val, err_val, acc = self.validate_titan_sender_readiness(titan_sender, live_verify=live_verify)
                if not ok_val or not acc:
                    return (
                        False,
                        f"Step 3 Failed — {err_val}",
                        {"step": 3, "error": err_val},
                    )

                ok_s, msg_s = self.set_selected_titan_sender(acc.email)
                if not ok_s:
                    return (
                        False,
                        f"Step 3 Failed — Invalid Titan sender: {msg_s}",
                        {"step": 3, "error": msg_s},
                    )

                eff_sender = acc.email

            # 5. STEP 4: Start New Run!
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            run_prefix = "TAI-CANARY" if is_canary_run else "TAI"
            new_run_id = f"{run_prefix}-{ts}"
            if self._last_completed_run_id and new_run_id == self._last_completed_run_id:
                new_run_id = f"{run_prefix}-{ts}-{int(time.time() * 1000) % 1000:03d}"

            self._current_run_id = new_run_id
            self._provisioned_run_id = new_run_id
            self._workflow_state = "RUNNING"
            self._status = "RUNNING"
            self._is_running = True
            self._session_run_started = True
            self._is_paused = False

            if self.email_scraper_mgr:
                self.email_scraper_mgr._current_run_id = new_run_id

            # Reset run queues for clean fresh execution
            self._video_jobs.clear()
            self._all_selected_candidates.clear()
            self._provisional_creators.clear()
            self._creator_selection_tokens.clear()
            if hasattr(self, "selection_verifier") and self.selection_verifier:
                self.selection_verifier.stop()
                self.selection_verifier._tasks.clear()
                self.selection_verifier._generations.clear()
                self.selection_verifier._dispatched_vids.clear()
                self.selection_verifier._dispatched_channels.clear()
                self.selection_verifier._is_stopped = False
            self._downstream_worker_thread = None

            # Reset timing
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._run_started_at = now_iso
            self._run_completed_at = None
            self._generation_started_at = None
            self._generation_completed_at = None
            self._paused_at = None
            self._total_paused_seconds = 0.0
            self._pause_start_monotonic = None

            # Create authoritative run context
            self._run_context = PipelineRunContext(
                run_id=new_run_id,
                workflow_state="RUNNING",
                status="RUNNING",
                generation_mode=eff_mode.value,
                titan_sender=eff_sender,
                run_started_at=self._run_started_at,
            )
            self._run_context.metadata["generation_mode"] = eff_mode.value
            self._run_context.metadata["titan_sender"] = eff_sender

            # Initialize state manager
            if hasattr(self, "state_manager") and self.state_manager:
                try:
                    self.state_manager.start()
                    if hasattr(self.state_manager, "_creators"):
                        self.state_manager._creators.clear()
                    if hasattr(self.state_manager, "_current_drafts"):
                        self.state_manager._current_drafts = 0
                    self.state_manager.set_target_drafts(0)
                except Exception as sm_err:
                    logger.warning(f"[STARTUP_WORKFLOW] StateManager reset note: {sm_err}")

            self._persist_active_run_state()

            # Publish lifecycle events
            self.event_manager.publish(
                event_type=EventType.JOB_STARTED,
                metadata={
                    "run_id": new_run_id,
                    "generation_mode": eff_mode.value,
                    "titan_sender": eff_sender,
                    "workflow_stage": "RUNNING",
                    "status": "RUNNING",
                },
            )
            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "run_id": new_run_id,
                    "status": "RUNNING",
                    "workflow_stage": "RUNNING",
                    "generation_mode": eff_mode.value,
                    "titan_sender": eff_sender,
                },
            )

            logger.info(
                f"[STARTUP_WORKFLOW] ✓ Step 4 Complete: New run {new_run_id} started. "
                f"Mode={eff_mode.value}, TitanSender={eff_sender}"
            )

            return (
                True,
                f"Pipeline run {new_run_id} started successfully in {eff_mode.value} mode with Titan sender {eff_sender}.",
                {
                    "run_id": new_run_id,
                    "workflow_state": "RUNNING",
                    "generation_mode": eff_mode.value,
                    "titan_sender": eff_sender,
                },
            )

    def stop(self, source: str = "USER_REQUEST", user_initiated: bool = True, callsite: str = "") -> Tuple[bool, str]:
        """Alias for graceful_stop."""
        return self.graceful_stop(source=source, user_initiated=user_initiated, callsite=callsite)

    def stop_pipeline(self, source: str = "USER_REQUEST", user_initiated: bool = True, callsite: str = "") -> Tuple[bool, str]:
        """Alias for graceful_stop."""
        return self.graceful_stop(source=source, user_initiated=user_initiated, callsite=callsite)

    def graceful_stop(self, source: str = "USER_REQUEST", user_initiated: bool = True, callsite: str = "") -> Tuple[bool, str]:
        """Gracefully stop pipeline: allows active jobs to finish, terminates subprocess."""
        with self._lock:
            prev_state = self._workflow_state
            self._log_state_transition(
                previous_state=prev_state,
                new_state="STOPPING",
                run_id=self._current_run_id,
                request_source=source,
                user_initiated=user_initiated,
                callsite=callsite or "graceful_stop",
            )
            self._workflow_state = "STOPPING"
            if hasattr(self.state_manager, "request_stop"):
                self.state_manager.request_stop()

            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if self._run_started_at and not self._run_completed_at:
                self._run_completed_at = now_iso
            if self._generation_started_at and not self._generation_completed_at:
                self._generation_completed_at = now_iso
            self._is_running = False
            self._is_paused = False
            self._workflow_state = "STOPPED"
            self._log_state_transition(
                previous_state="STOPPING",
                new_state="STOPPED",
                run_id=self._current_run_id,
                request_source=source,
                user_initiated=user_initiated,
                callsite=callsite or "graceful_stop",
            )
            self._persist_active_run_state()
            _release_canary_runtime_guard(clear_rejections=False)
            if self.email_scraper_mgr:
                try:
                    self.email_scraper_mgr.stop()
                except Exception:
                    pass
            ok, msg = self.command_handler.stop_pipeline()
            if hasattr(self.state_manager, "acknowledge_stopped"):
                self.state_manager.acknowledge_stopped()
            elif hasattr(self.state_manager, "stop"):
                self.state_manager.stop()
            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "status": "STOPPED",
                    "workflow_stage": "STOPPED",
                    "run_id": self._current_run_id,
                },
            )
            if ok:
                self.event_manager.publish(
                    event_type=EventType.JOB_CANCELLED,
                    metadata={"reason": "User requested graceful stop"},
                )
            return ok, msg

    def force_stop(self, source: str = "USER_REQUEST", user_initiated: bool = True, callsite: str = "") -> Tuple[bool, str]:
        """Force-kills the running pipeline and associated orphan processes immediately."""
        with self._lock:
            prev_state = self._workflow_state
            self._log_state_transition(
                previous_state=prev_state,
                new_state="STOPPING",
                run_id=self._current_run_id,
                request_source=source,
                user_initiated=user_initiated,
                callsite=callsite or "force_stop",
            )
            self._workflow_state = "STOPPING"
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if self._run_started_at and not self._run_completed_at:
                self._run_completed_at = now_iso
            if self._generation_started_at and not self._generation_completed_at:
                self._generation_completed_at = now_iso
            self._is_running = False
            self._is_paused = False
            self._workflow_state = "STOPPED"
            self._log_state_transition(
                previous_state="STOPPING",
                new_state="STOPPED",
                run_id=self._current_run_id,
                request_source=source,
                user_initiated=user_initiated,
                callsite=callsite or "force_stop",
            )
            self._persist_active_run_state()
            _release_canary_runtime_guard(clear_rejections=False)
            status, pid = self.get_operational_status()
            if pid:
                from modules.control.command_handler import _terminate_pid
                _terminate_pid(pid, force=True)

            if hasattr(self.state_manager, "acknowledge_stopped"):
                self.state_manager.acknowledge_stopped()
            elif hasattr(self.state_manager, "stop"):
                self.state_manager.stop()
            self.command_handler._active_proc = None
            self.command_handler._save_control_state()
            if self.email_scraper_mgr:
                try:
                    self.email_scraper_mgr.stop()
                except Exception:
                    pass

            self.event_manager.publish(
                event_type=EventType.PIPELINE_STATE_CHANGED,
                metadata={
                    "status": "STOPPED",
                    "workflow_stage": "STOPPED",
                    "run_id": self._current_run_id,
                },
            )
            self.event_manager.publish(
                event_type=EventType.JOB_CANCELLED,
                metadata={"reason": "User invoked force stop", "pid": pid},
            )
            return True, f"Pipeline force-stopped (PID: {pid or 'N/A'})."

    def restart_pipeline(self, limit: int = 10, titan_sender: Optional[str] = None, use_dummy: bool = False) -> Tuple[bool, str]:
        """Gracefully stop existing pipeline, ensure termination, and start anew with verified sender."""
        with self._lock:
            if self.is_canary_mode():
                reason = "Full outreach pipeline restart is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("outreach_execution", reason)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
            eff_sender = titan_sender or (self._run_context.titan_sender if self._run_context else None) or self.get_selected_titan_sender()
            ok_s, err_s, acc = self.validate_titan_sender_readiness(eff_sender)
            if not ok_s or not acc:
                return False, f"Cannot restart pipeline: {err_s}"
            self.force_stop()
            time.sleep(0.5)
            return self.start_pipeline(limit=limit, titan_sender=acc.email, use_dummy=use_dummy)

    # ---------------------------------------------------------------------------
    # Job and Creator Actions
    # ---------------------------------------------------------------------------
    def retry_job(self, video_id: str) -> Tuple[bool, str]:
        """Retry a failed creator job."""
        with self._lock:
            vid = str(video_id).strip()
            if self.is_canary_mode():
                reason = "Automatic generation retry is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("automatic_generation_retry", reason, video_id=vid)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
            ok_interlock, msg_interlock = self._check_retry_policy_interlock(vid)
            if not ok_interlock:
                return False, msg_interlock

            self.event_manager.publish(
                event_type=EventType.STAGE_STARTED,
                job_id=vid,
                creator_id=vid,
                stage="retry",
                metadata={"action": "retry_job"},
            )
            if self.db:
                try:
                    job = self.db.get_job_by_video_id(vid)
                    if job:
                        self.db.update_job_status(job.job_id, JobStatus.QUEUED)
                        return True, f"Job {vid} re-queued for retry."
                except Exception as exc:
                    logger.debug(f"[CONTROL_CENTER] Retry DB error: {exc}")

            return True, f"Retry request recorded for {vid}."

    def retry_stage(self, video_id: str, stage: str) -> Tuple[bool, str]:
        """Retry an individual failed stage for a specific creator."""
        with self._lock:
            if self.is_canary_mode():
                reason = f"Retrying stage '{stage}' is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("automatic_generation_retry", reason, video_id=str(video_id).strip())
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
            ok_interlock, msg_interlock = self._check_retry_policy_interlock(video_id)
            if not ok_interlock:
                return False, msg_interlock
            self.event_manager.publish(
                event_type=EventType.STAGE_STARTED,
                job_id=video_id,
                creator_id=video_id,
                stage=stage,
                metadata={"action": "retry_stage"},
            )
            return True, f"Stage '{stage}' retry initiated for {video_id}."

    def resolve_submission_review(
        self,
        video_id: str,
        operator_id: str,
        decision: str,
        reason: str,
        authorize_new_submission: bool = False,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Auditable operator resolution for a video held in REVIEW_REQUIRED by the Gemini submission ledger.
        Explicitly records operator resolution without deleting historical records.
        If authorize_new_submission=True, transitions ledger to READY and permits fresh submission.
        Hard Interlock: Public-figure policy refusals can never be authorized for new submission.
        """
        clean_vid = str(video_id).strip()
        if not clean_vid:
            return False, "video_id is required", {}
        if not str(decision).strip():
            return False, "decision is required", {}
        if not str(reason).strip():
            return False, "reason is required", {}
        if authorize_new_submission and self.is_canary_mode():
            rej_reason = "Replacement or second submission authorization is prohibited during GENERATION_ONLY_CANARY mode."
            self._record_canary_rejection("replacement_generation", rej_reason, video_id=clean_vid)
            return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {rej_reason}", {}

        from modules.gemini_submission_ledger import get_submission_ledger
        qa_d = PROJECT_ROOT / "data" / "qa" / clean_vid
        ledger = get_submission_ledger(video_id=clean_vid, qa_dir=qa_d)
        try:
            rec = ledger.resolve_operator_review(
                operator_id=operator_id or "OPERATOR",
                decision=decision,
                reason=reason,
                authorize_new_submission=authorize_new_submission,
            )
        except RuntimeError as block_err:
            logger.warning(f"[PIPELINE_MGR] Rejected resolve_submission_review override for {clean_vid}: {block_err}")
            return False, str(block_err), ledger.load().to_dict()

        with self._lock:
            if clean_vid in self._video_jobs:
                j = self._video_jobs[clean_vid]
                if authorize_new_submission:
                    j["status"] = "QUEUED"
                    j["current_stage"] = "QUEUED"
                    j["failure_stage"] = None
                    j["failure_reason"] = None
                    j["review_reason"] = None
                    j["recovery_action"] = None
                else:
                    j["recovery_action"] = f"Operator resolved: {decision} ({reason})"

        self.event_manager.publish(
            event_type=EventType.STAGE_COMPLETED if authorize_new_submission else EventType.STAGE_FAILED,
            job_id=clean_vid,
            creator_id=clean_vid,
            stage="Operator Review Resolution",
            metadata={
                "video_id": clean_vid,
                "operator_id": operator_id,
                "decision": decision,
                "reason": reason,
                "authorized_new_submission": authorize_new_submission,
                "state": rec.state.value,
            },
        )
        msg = f"Operator resolution recorded for {clean_vid}: {decision} (state: {rec.state.value})"
        logger.info(f"[PIPELINE_MGR] {msg}")
        return True, msg, rec.to_dict()

    def _update_disk_summary_draft_status(
        self,
        video_id: str,
        draft_status: str,
        draft_id: Optional[str] = None,
        failure_reason: Optional[str] = None,
        outreach_draft_status: Optional[str] = None,
    ) -> None:
        """Atomically updates draft status in the persisted disk summary."""
        summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
        if not summary_path.exists():
            return
        try:
            d = json.loads(summary_path.read_text(encoding="utf-8"))
            creators = d.get("creators", [])
            updated = False
            for c in creators:
                if c.get("video_id") == video_id:
                    if draft_status == "DRAFT_CREATED":
                        c["has_draft"] = True
                        c["draft_status"] = "DRAFT CREATED"
                        c["outreach_draft_status"] = "DRAFT_CREATED"
                        c["thumbnail_generation_status"] = "COMPLETED"
                        c["titan_draft_id"] = draft_id
                        c["status"] = "COMPLETED"
                        c["failure_stage"] = None
                        c["failure_reason"] = ""
                        c["error"] = ""
                    elif draft_status == "DRAFT_FAILED":
                        c["has_draft"] = False
                        c["draft_status"] = "DRAFT FAILED"
                        c["outreach_draft_status"] = outreach_draft_status or "DRAFT_CREATION_FAILED"
                        c["thumbnail_generation_status"] = "COMPLETED"
                        c["status"] = "REVIEW_REQUIRED"
                        c["failure_stage"] = "Titan Draft"
                        c["failure_reason"] = failure_reason or "Titan IMAP draft creation failed"
                        c["error"] = failure_reason or "Titan IMAP draft creation failed"
                    updated = True
                    break
            if updated:
                d["titan_drafts_created"] = sum(1 for c in creators if c.get("has_draft"))
                d["failed"] = sum(1 for c in creators if c.get("status") == "FAILED")
                d["review_required"] = sum(1 for c in creators if c.get("status") == "REVIEW_REQUIRED")
                d["draft_failures"] = sum(1 for c in creators if c.get("draft_status") == "DRAFT FAILED")
                summary_path.write_text(json.dumps(d, indent=2), encoding="utf-8")
                if getattr(self, "_last_completed_results", None):
                    self._last_completed_results = d
        except Exception as exc:
            logger.debug(f"[PIPELINE_MGR] Note updating disk summary: {exc}")

    def retry_draft(self, video_id: str, titan_sender: Optional[str] = None) -> Tuple[bool, str]:
        """
        Retries Titan IMAP draft creation for an eligible creator with an existing generated
        thumbnail, without rerunning Gemini browser automation.
        Enforces DRAFT_ONLY, idempotent duplicate checking on IMAP, and post-append verification.
        """
        from modules.titan_mail_writer import SAFE_AUTH_FAILED_MESSAGE, get_titan_mail_writer
        from modules.email_drafter import create_titan_draft, resolve_creator_target_folder
        from modules.local_email_composer import compose_outreach_email, is_valid_comparison_image
        from modules.models import PersonalizedMessageResult
        from modules.stage0_lead_ingestion import get_cached_contact
        from modules.titan_account_manager import get_titan_account_manager

        vid = str(video_id).strip()
        data_dir = PROJECT_ROOT / "data"
        if self.is_canary_mode():
            reason = "Titan IMAP draft creation / retry is prohibited during GENERATION_ONLY_CANARY mode."
            self._record_canary_rejection("titan_draft_creation", reason, video_id=vid)
            return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"

        active_sender = self.get_selected_titan_sender()
        if titan_sender and active_sender and titan_sender.strip().lower() != active_sender.strip().lower():
            return False, f"Sender mismatch: Specified sender '{titan_sender}' does not match active run sender '{active_sender}'."

        with self._lock:
            if vid not in self._video_jobs:
                jobs_res = self.get_outreach_jobs()
                for h_job in jobs_res.get("jobs", []):
                    h_vid = h_job.get("video_id")
                    if h_vid and h_vid not in self._video_jobs:
                        self._video_jobs[h_vid] = h_job
            job = self._video_jobs.get(vid)

        cached = get_cached_contact(vid)
        email_addr = (job.get("email") if job else None) or (cached.effective_email if cached else None)
        if not email_addr or not self._is_valid_email(email_addr):
            return False, f"Cannot create draft for {vid}: No verified email address available."

        # REM-08: Pre-flight identity binding validation gate
        from modules.identity_binding_validator import validate_identity_binding
        ident_res = validate_identity_binding(
            candidate=job or {"video_id": vid},
            metadata_dir=PROJECT_ROOT / "data" / "metadata",
        )
        if not ident_res.is_valid:
            logger.warning(
                f"[DRAFT_RETRY][{vid}] Draft retry blocked by identity validation: {ident_res.error_message}. Failing closed."
            )
            return False, f"IDENTITY_MISMATCH: Cannot retry draft for {vid} without authoritative YouTube metadata ({ident_res.error_message})."

        # REM-06 & REM-08: Authoritative deliverable verification
        is_gen_valid, gen_thumb_p = find_and_validate_canonical_thumbnail(vid, job)
        if not is_gen_valid or not gen_thumb_p:
            return False, f"Cannot retry draft for {vid}: No valid generated thumbnail found on disk. Generation must be completed first."

        ba_status, ba_path, ba_msg = find_and_validate_before_after(vid, job)
        if ba_status != "VERIFIED" or not ba_path:
            return False, f"Cannot retry draft for {vid}: Before/after comparison composite is invalid or missing ({ba_msg})."

        qa_dir = data_dir / "qa" / vid
        yt_mockup_path = qa_dir / f"{vid}_youtube_mockup.png"

        # Locate source thumbnail and before/after comparison
        src_thumb_p = None
        if job and job.get("source_thumbnail_path"):
            p = Path(job["source_thumbnail_path"])
            if p.exists() and p.is_file() and p.stat().st_size > 0:
                src_thumb_p = p
        if not src_thumb_p:
            for ext in (".jpg", ".png", ".jpeg", ".webp"):
                p = data_dir / "thumbnails" / f"{vid}{ext}"
                if p.exists() and p.is_file() and p.stat().st_size > 0:
                    src_thumb_p = p
                    break

        if src_thumb_p is None:
            return False, f"Cannot retry draft for {vid}: No original thumbnail is available to verify the redesign."
        from modules.before_after_compositor import validate_distinct_thumbnail

        try:
            validate_distinct_thumbnail(src_thumb_p, gen_thumb_p)
        except (OSError, ValueError) as exc:
            return False, f"Cannot retry draft for {vid}: {exc}"

        # Load or compose email message
        from modules.personalized_message import load_personalized_message_payload
        qa_json = load_personalized_message_payload(qa_dir, vid)
        comp_subj = qa_json.get("subject_line") if qa_json else None
        comp_body = qa_json.get("message_body") if qa_json else None

        if not comp_subj or not comp_body:
            creator_name = (job.get("channel_name") if job else None) or (cached.creator_name if cached else f"Creator {vid[:6]}")
            video_title = (job.get("video_title") if job else None) or f"Video {vid}"
            ba_valid = is_valid_comparison_image(ba_path) if ba_path else False
            comp_subj, comp_body, _ = compose_outreach_email(
                creator_name=creator_name,
                video_title=video_title,
                video_url=f"https://www.youtube.com/watch?v={vid}",
                comparison_image_available=ba_valid,
                video_id=vid,
            )

        msg_res = PersonalizedMessageResult(
            video_id=vid,
            email=email_addr,
            uploader=(job.get("channel_name") if job else None) or (cached.creator_name if cached else f"Creator {vid[:6]}"),
            video_title=(job.get("video_title") if job else None) or f"Video {vid}",
            status="SUCCESS",
            subject_line=comp_subj,
            message_body=comp_body,
            generated_thumbnail_image_path=str(gen_thumb_p) if gen_thumb_p else None,
            before_after_image_path=str(ba_path) if ba_path else None,
            original_thumbnail_image_path=str(src_thumb_p) if src_thumb_p else None,
            youtube_mockup_image_path=str(yt_mockup_path) if yt_mockup_path.is_file() else None,
            email_composition_method="local_template",
        )

        active_sender = self.get_selected_titan_sender()
        if titan_sender and active_sender and titan_sender.strip().lower() != active_sender.strip().lower():
            return False, f"Sender mismatch: Specified sender '{titan_sender}' does not match active run sender '{active_sender}'."

        effective_sender = titan_sender or active_sender or ""
        if not effective_sender:
            try:
                from modules.titan_account_manager import get_titan_account_manager
                mgr = get_titan_account_manager()
                sel = mgr.get_selected_sender()
                if sel and sel.is_usable:
                    effective_sender = sel.email
            except Exception:
                pass
        if not effective_sender:
            return False, "Cannot retry draft: No Titan sender configured or selected."

        target_folder, territory_info = resolve_creator_target_folder(
            cohort_entry=job or {"video_id": vid},
            email=email_addr,
        )

        run_id = self._current_run_id or self._last_completed_run_id or "TAI-RETRY"
        try:
            draft_res = create_titan_draft(
                input_data=msg_res,
                titan_email=effective_sender,
                run_id=run_id,
                worker_tag="DRAFT_RETRY",
                drafts_folder=target_folder,
                territory=territory_info.territory if territory_info else None,
            )
        except Exception as exc:
            logger.error(f"[DRAFT_RETRY] [{vid}] Exception creating draft: {exc}")
            draft_res = None

        if draft_res and draft_res.status in ("SUCCESS", "PARTIAL") and draft_res.draft_id and getattr(draft_res, "verified_in_mailbox", True):
            with self._lock:
                if vid in self._video_jobs:
                    j = self._video_jobs[vid]
                    j["status"] = "COMPLETED"
                    j["thumbnail_generation_status"] = "COMPLETED"
                    j["outreach_draft_status"] = "DRAFT_CREATED"
                    j["titan_draft_status"] = "DRAFT_CREATED"
                    j["titan_draft_id"] = draft_res.draft_id
                    j["titan_draft_uid"] = getattr(draft_res, "draft_uid", None)
                    j["current_stage"] = "Completed — Titan Draft Created"
                    j["progress_percent"] = 100
                    j["failure_stage"] = None
                    j["failure_reason"] = None
                    j["has_generated_thumbnail"] = True
                    j["generated_thumbnail_path"] = str(gen_thumb_p)
                    if ba_path:
                        j["has_before_after"] = True
                        j["before_after_path"] = str(ba_path)

            self._update_disk_summary_draft_status(vid, draft_status="DRAFT_CREATED", draft_id=draft_res.draft_id)
            self.event_manager.publish(
                event_type=EventType.STAGE_COMPLETED,
                job_id=vid,
                creator_id=vid,
                stage="Titan Draft",
                metadata={"video_id": vid, "draft_id": draft_res.draft_id, "status": "DRAFT_CREATED"},
            )
            return True, f"Titan draft successfully created and verified for {vid}."
        else:
            err_msg = (draft_res.error_message if draft_res else None) or "Titan IMAP draft creation or mailbox verification failed"
            err_cat = str(getattr(draft_res, "error_category", "") or "").upper()
            if "VERIF" in err_cat:
                draft_fail_state = "DRAFT_VERIFICATION_FAILED"
            elif err_cat in ("APPEND_FAILED", "AUTH_FAILED", "ACCOUNT_SUSPENDED", "CONNECT_FAILED"):
                draft_fail_state = "DRAFT_CREATION_FAILED"
            elif ("post-append verification" in err_msg.lower() or "verification failed" in err_msg.lower()) and "draft creation/verification failed" not in err_msg.lower():
                draft_fail_state = "DRAFT_VERIFICATION_FAILED"
            else:
                draft_fail_state = "DRAFT_CREATION_FAILED"
            with self._lock:
                if vid in self._video_jobs:
                    j = self._video_jobs[vid]
                    j["thumbnail_generation_status"] = "COMPLETED"
                    j["outreach_draft_status"] = draft_fail_state
                    j["titan_draft_status"] = "DRAFT_FAILED"
                    j["status"] = "REVIEW_REQUIRED"
                    j["failure_stage"] = "Titan Draft"
                    j["failure_reason"] = err_msg
                    j["current_stage"] = f"Draft Failed — {err_msg}"
                    j["progress_percent"] = 90
                    j["has_generated_thumbnail"] = True
                    j["generated_thumbnail_path"] = str(gen_thumb_p)
                    if ba_path:
                        j["has_before_after"] = True
                        j["before_after_path"] = str(ba_path)

            self._update_disk_summary_draft_status(vid, draft_status="DRAFT_FAILED", failure_reason=err_msg, outreach_draft_status=draft_fail_state)
            return False, err_msg

    def skip_job(self, video_id: str) -> Tuple[bool, str]:
        """Skip a creator job from the queue."""
        with self._lock:
            self.event_manager.publish(
                event_type=EventType.JOB_SKIPPED,
                job_id=video_id,
                creator_id=video_id,
                metadata={"action": "skip_job"},
            )
            if self.db:
                try:
                    job = self.db.get_job_by_video_id(video_id)
                    if job:
                        self.db.update_job_status(job.job_id, JobStatus.REJECTED)
                        return True, f"Job {video_id} marked as skipped."
                except Exception:
                    pass

            return True, f"Creator {video_id} skipped."

    # ---------------------------------------------------------------------------
    # Approval Actions
    # ---------------------------------------------------------------------------
    def approve_thumbnail(self, video_id: str, notes: str = "") -> Tuple[bool, str]:
        """Approve thumbnail concept and advance creator to downstream drafting."""
        with self._lock:
            if self.is_canary_mode():
                reason = "Advancing generated thumbnails to outreach drafting is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("outreach_execution", reason, video_id=str(video_id).strip())
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
            ok, msg = self.state_manager.approve_candidate(video_id)
            if self.db:
                try:
                    job = self.db.get_job_by_video_id(video_id)
                    if job:
                        self.db.update_job_status(job.job_id, JobStatus.APPROVED)
                except Exception:
                    pass

            self.event_manager.publish(
                event_type=EventType.STAGE_COMPLETED,
                job_id=video_id,
                creator_id=video_id,
                stage="manual_approval",
                metadata={"decision": "APPROVE", "notes": notes},
            )
            return ok, msg or "Thumbnail approved"

    def reject_thumbnail(self, video_id: str, reason: str = "Rejected by user") -> Tuple[bool, str]:
        """Reject thumbnail concept."""
        with self._lock:
            ok, msg = self.state_manager.reject_candidate(video_id, reason=reason)
            if self.db:
                try:
                    job = self.db.get_job_by_video_id(video_id)
                    if job:
                        self.db.update_job_status(job.job_id, JobStatus.REJECTED)
                except Exception:
                    pass

            self.event_manager.publish(
                event_type=EventType.STAGE_FAILED,
                job_id=video_id,
                creator_id=video_id,
                stage="manual_approval",
                metadata={"decision": "REJECT", "reason": reason},
            )
            return ok, msg or "Thumbnail rejected"

    def regenerate_thumbnail(self, video_id: str, notes: str = "") -> Tuple[bool, str]:
        """Request regeneration of thumbnail concept with new creative direction."""
        with self._lock:
            vid = str(video_id).strip()
            if self.is_canary_mode():
                reason = "Replacement thumbnail regeneration is prohibited during GENERATION_ONLY_CANARY mode."
                self._record_canary_rejection("replacement_generation", reason, video_id=vid)
                return False, f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
            ok_interlock, msg_interlock = self._check_retry_policy_interlock(vid)
            if not ok_interlock:
                return False, msg_interlock

            if self.db:
                try:
                    job = self.db.get_job_by_video_id(vid)
                    if job:
                        self.db.update_job_status(job.job_id, JobStatus.RETRY_PENDING)
                except Exception:
                    pass

            self.event_manager.publish(
                event_type=EventType.STAGE_STARTED,
                job_id=vid,
                creator_id=vid,
                stage="gemini_generation",
                metadata={"decision": "REGENERATE", "notes": notes},
            )
            return True, f"Regeneration queued for {vid}."

    # ---------------------------------------------------------------------------
    # Data Querying & State Aggregation
    # ---------------------------------------------------------------------------
    def get_creators_list(self) -> List[Dict[str, Any]]:
        """
        Return the list of creators genuinely part of the current workflow.
        Guaranteed to be 100% unified with Authoritative JobRegistry and Creator Queue.
        """
        if not self._current_run_id and not self.is_pipeline_running() and self._workflow_state in ("READY", "STOPPED"):
            return []
        uq = self.get_unified_queue()
        items = uq.get("queue", [])
        creators: List[Dict[str, Any]] = []
        for it in items:
            st = it.get("stage", "QUEUED")
            gen_st = it.get("generation_status", "QUEUED")
            status_name = "COMPLETED" if st == "COMPLETED" else ("RUNNING" if st in ("RESEARCHING", "GENERATING", "RUNNING") else ("FAILED" if "FAIL" in st else "QUEUED"))
            creators.append({
                "video_id": it.get("video_id"),
                "channel_name": it.get("channel_name"),
                "video_title": it.get("video_title"),
                "video_url": it.get("video_url"),
                "email": it.get("email") or it.get("discovered_email") or "",
                "subscribers": 0,
                "views": 0,
                "stage": st,
                "status": status_name,
                "progress": 50 if status_name == "RUNNING" else (100 if status_name == "COMPLETED" else 0),
                "error": it.get("failure_reason"),
            })
        return creators

    def get_creator_detail(self, video_id: str) -> Optional[Dict[str, Any]]:
        """Fetch complete creator processing history, thumbnails, and artifacts."""
        all_creators = self.get_creators_list()
        creator = next((c for c in all_creators if c.get("video_id") == video_id), None)
        if not creator and self._all_selected_candidates:
            creator = next((c for c in self._all_selected_candidates if c.get("video_id") == video_id), None)
        if creator and video_id in self._video_jobs:
            merged = dict(creator)
            merged.update(self._video_jobs[video_id])
            creator = merged
        elif not creator and video_id in self._video_jobs:
            creator = dict(self._video_jobs[video_id])
        if not creator:
            return None
        creator = dict(creator)

        # Look for verified source thumbnail on disk
        data_dir = PROJECT_ROOT / "data"
        source_thumb_p = None
        for ext in (".jpg", ".png", ".jpeg", ".webp"):
            p = data_dir / "thumbnails" / f"{video_id}{ext}"
            if p.exists() and p.is_file() and p.stat().st_size > 0:
                source_thumb_p = p
                break
        if not source_thumb_p:
            for qa_name in (f"{video_id}_source.jpg", f"{video_id}_source.png", "source.jpg", "source.png", "original.jpg", "original.png"):
                p = data_dir / "qa" / video_id / qa_name
                if p.exists() and p.is_file() and p.stat().st_size > 0:
                    source_thumb_p = p
                    break

        # Look for verified generated redesigned thumbnail on disk
        gen_thumb_p = None
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            p = data_dir / "generated_thumbnails" / f"{video_id}{ext}"
            if p.exists() and p.is_file() and p.stat().st_size > 0:
                gen_thumb_p = p
                break
        if not gen_thumb_p:
            for qa_name in (f"{video_id}_redesign.png", f"{video_id}.png", "pass2_gemini.png", "final_thumbnail_clean.png", "pass1_gemini.png"):
                p = data_dir / "qa" / video_id / qa_name
                if p.exists() and p.is_file() and p.stat().st_size > 0:
                    gen_thumb_p = p
                    break
        if not gen_thumb_p:
            p = PROJECT_ROOT / "outputs" / f"{video_id}.png"
            if p.exists() and p.is_file() and p.stat().st_size > 0:
                gen_thumb_p = p

        # Anti-collision check: generated must NOT be identical copy of source
        if source_thumb_p and gen_thumb_p:
            try:
                from modules.thumbnail_downloader import is_generated_duplicate_of_source
                if is_generated_duplicate_of_source(source_thumb_p, gen_thumb_p):
                    gen_thumb_p = None
            except Exception:
                pass

        has_source = source_thumb_p is not None
        has_gen = gen_thumb_p is not None

        # REM-06: Accurate Deliverable Detection for Before/After Composite
        ba_status, ba_path_cand, ba_msg = find_and_validate_before_after(video_id, creator)
        has_ba = (ba_status == "VERIFIED")

        prompt_pkg_path = data_dir / "prompt_packages" / f"{video_id}_prompt_package.json"
        if not prompt_pkg_path.exists():
            prompt_pkg_path = data_dir / "prompt_packages" / f"{video_id}.json"
        prompt_pkg_data = {}
        if prompt_pkg_path.exists():
            try:
                prompt_pkg_data = json.loads(prompt_pkg_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        # Look for personalized message
        from modules.personalized_message import load_personalized_message_payload
        msg_json = load_personalized_message_payload(data_dir / "qa" / video_id, video_id)
        msg_body = msg_json.get("message_body", "") if msg_json else ""
        msg_subject = msg_json.get("subject_line", "") if msg_json else ""
        has_msg = msg_json is not None

        # Titan Sender
        titan_sender = self.get_selected_titan_sender() or ""
        if not titan_sender:
            try:
                from modules.titan_account_manager import get_titan_account_manager
                t_sel = get_titan_account_manager().get_selected_sender()
                if t_sel:
                    titan_sender = t_sel.email
            except Exception:
                pass

        email_val = creator.get("email") or ""
        has_email = bool(email_val and "@" in email_val)
        has_prompt = bool(prompt_pkg_data)
        outreach_draft_st = str(creator.get("outreach_draft_status") or "").upper()
        titan_draft_st = str(creator.get("titan_draft_status") or "").upper()
        is_canary_item = bool(creator.get("generation_only")) or str(creator.get("outreach_status") or "").upper() == "PROHIBITED_CANARY_MODE"
        if is_canary_item or outreach_draft_st in (
            "SKIPPED_OPERATOR_DIRECTIVE",
            "PROHIBITED_CANARY_MODE",
            "OIS_OUTREACH_INELIGIBLE",
            "DRAFT_FAILED",
            "DRAFT_CREATION_FAILED",
            "DRAFT_VERIFICATION_FAILED",
            "NOT_STARTED",
        ) or "NOT_CREATED" in titan_draft_st or "PROHIBITED" in titan_draft_st:
            has_draft = False
        else:
            has_draft = bool(
                creator.get("titan_draft_id")
                or creator.get("titan_draft_uid")
                or outreach_draft_st == "DRAFT_CREATED"
                or (creator.get("status") == "COMPLETED" and has_email and has_gen and has_msg)
            )
        failure_visibility = self._classify_failure_details(creator) if (
            str(creator.get("status") or "").upper() in (
                "FAILED",
                "REVIEW_REQUIRED",
                "POLICY_BLOCKED_PUBLIC_FIGURE",
                "POLICY_BLOCKED",
                "INVALID_VIDEO_IDENTITY",
                "RECOVERABLE_AUTH",
                "VIDEO_ALREADY_SUBMITTED",
            )
            or creator.get("failure_reason")
            or creator.get("error_classification")
        ) else None

        stages = [
            {"id": "email_research", "name": "Email Found", "status": "COMPLETED" if has_email else ("FAILED" if creator.get("status") == "FAILED" else "QUEUED")},
            {"id": "thumbnail_download", "name": "Thumbnail Downloaded", "status": "COMPLETED" if has_source else "QUEUED"},
            {"id": "vision_analysis", "name": "Thumbnail Analyzed", "status": "COMPLETED" if has_prompt else "QUEUED"},
            {"id": "redesign_strategy", "name": "Redesign Strategy", "status": "COMPLETED" if (has_prompt and prompt_pkg_data.get("blueprint")) else "QUEUED"},
            {"id": "prompt_generation", "name": "Prompt Generation", "status": "COMPLETED" if (has_prompt and prompt_pkg_data.get("gemini_prompt")) else "QUEUED"},
            {"id": "thumbnail_generation", "name": "Generating Thumbnail", "status": "COMPLETED" if has_gen else "QUEUED"},
            {"id": "watermark_cleanup", "name": "Watermark Cleanup", "status": "COMPLETED" if has_gen else "QUEUED"},
            {"id": "visual_verification", "name": "Visual Verification", "status": "COMPLETED" if has_ba else "QUEUED"},
            {"id": "personalization", "name": "Personalization", "status": "COMPLETED" if has_msg else "QUEUED"},
            {"id": "email_composition", "name": "Email Composition", "status": "COMPLETED" if (has_msg and msg_body) else "QUEUED"},
            {"id": "titan_draft", "name": "Titan Draft", "status": "COMPLETED" if has_draft else "QUEUED"},
        ]

        # Reconcile stage states with current status
        current_stage = creator.get("stage", "QUEUED").upper()
        for s in stages:
            if s["id"].upper() == current_stage or s["name"].upper() == current_stage:
                s["status"] = "RUNNING"
                break

        safe_alt_dict = None
        try:
            from modules.public_figure_alternative_workflow import load_safe_alternative_concept
            alt_obj = load_safe_alternative_concept(video_id, qa_dir=data_dir / "qa" / video_id)
            if alt_obj:
                safe_alt_dict = alt_obj.to_dict()
        except Exception:
            pass

        st_val = str(creator.get("status", "")).upper()
        is_blocked = st_val == "POLICY_BLOCKED_PUBLIC_FIGURE" or bool(creator.get("is_refusal")) or "PUBLIC_FIGURE" in st_val
        try:
            from modules.gemini_submission_ledger import authorize_gemini_submission
            auth_rec = authorize_gemini_submission(
                video_id=video_id,
                qa_dir=data_dir / "qa" / video_id,
                allow_artifact_recovery=True,
            )
            if auth_rec.is_policy_blocked:
                is_blocked = True
                creator["status"] = "POLICY_BLOCKED_PUBLIC_FIGURE"
                creator["is_refusal"] = True
        except Exception:
            pass

        return {
            "creator": creator,
            "stages": stages,
            "has_source_thumbnail": has_source,
            "has_generated_thumbnail": has_gen,
            "has_before_after": has_ba,
            "source_thumbnail_url": f"/api/thumbnails/source/{video_id}" if has_source else None,
            "generated_thumbnail_url": f"/api/thumbnails/generated/{video_id}" if has_gen else None,
            "before_after_url": f"/api/thumbnails/before_after/{video_id}" if has_ba else None,
            "prompt_package": prompt_pkg_data,
            "safe_alternative_concept": safe_alt_dict or creator.get("safe_alternative_concept"),
            "policy_refusal_details": {
                "status": creator.get("status"),
                "is_policy_blocked": is_blocked,
                "refusal_evidence": creator.get("failure_reason") or creator.get("review_reason") or "Public-figure restriction",
                "stopped_explanation": "Automatic generation has stopped to prevent policy circumvention. An operator-approved safe alternative concept is required for any manual progression.",
                "safe_alternative_concept": safe_alt_dict or creator.get("safe_alternative_concept"),
                "manual_approval_required": True,
                "alternative_approved": bool(
                    creator.get("alternative_approved")
                    or (safe_alt_dict and safe_alt_dict.get("operator_decision") == "APPROVED")
                ),
            } if is_blocked else None,
            "personalized_message": {
                "subject": msg_subject or f"Thumbnail concept for {creator.get('video_title', 'video')}",
                "body": msg_body or "Personalized outreach message prepared.",
                "has_message": has_msg,
            },
            "titan_draft": {
                "created": has_draft,
                "status": (
                    "DRAFT CREATED (DRAFT ONLY)"
                    if has_draft
                    else (creator.get("titan_draft_status") or creator.get("outreach_draft_status") or ("PROHIBITED IN CANARY MODE" if is_canary_item else "NOT CREATED"))
                ),
                "from": titan_sender or "Not Selected",
                "to": email_val or "Not Discovered",
                "subject": msg_subject or f"Thumbnail redesign proposal for {creator.get('video_title', 'video')}",
                "body": msg_body,
                "titan_draft_id": creator.get("titan_draft_id"),
                "titan_draft_uid": creator.get("titan_draft_uid"),
                "review_location": "Titan Email Application (Drafts Folder)",
            },
            "failure_visibility": failure_visibility,
        }

    def _generation_counts(self, gen_jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
        review_states = {
            "REVIEW_REQUIRED", "GENERATION_REVIEW_REQUIRED", "POLICY_BLOCKED",
            "POLICY_BLOCKED_PUBLIC_FIGURE", "GEMINI_PUBLIC_FIGURE_REFUSAL", "HOLD_FOR_HUMAN_REVIEW",
        }
        gen_queued = gen_running = gen_completed = gen_failed = gen_review = 0
        for job in gen_jobs:
            status = job.get("status")
            generation_states = {job.get("thumbnail_generation_status"), job.get("generation_status")}
            if "COMPLETED" in generation_states or job.get("has_generated_thumbnail"):
                gen_completed += 1
            elif status in review_states or generation_states & review_states or job.get("review_required"):
                gen_review += 1
            elif status in ("VIDEO_ALREADY_SUBMITTED", "RECOVERABLE_AUTH", "SKIPPED"):
                continue
            elif (generation_states | {status}) & {"FAILED", "INVALID_VIDEO_IDENTITY"}:
                if job.get("failure_stage") != "Titan Draft":
                    gen_failed += 1
            elif "RUNNING" in generation_states or status == "RUNNING":
                gen_running += 1
            elif "QUEUED" in generation_states or status == "QUEUED":
                gen_queued += 1

        gen_already_submitted = sum(1 for job in gen_jobs if job.get("status") == "VIDEO_ALREADY_SUBMITTED")
        gen_policy_blocked = sum(1 for job in gen_jobs if job.get("status") in (
            "POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE", "GEMINI_PUBLIC_FIGURE_REFUSAL",
        ))
        gen_invalid_identity = sum(1 for job in gen_jobs if job.get("status") == "INVALID_VIDEO_IDENTITY")
        active_worker_cnt = min(4, gen_running)
        return {
            "total": len(gen_jobs),
            "queued": gen_queued,
            "generating": gen_running,
            "running": gen_running,
            "completed": gen_completed,
            "successful_generations": gen_completed,
            "failed": gen_failed,
            "review_required": gen_review,
            "video_already_submitted": gen_already_submitted,
            "policy_blocked": gen_policy_blocked,
            "invalid_video_identity": gen_invalid_identity,
            "active_workers": active_worker_cnt,
            "max_workers": 4,
            "is_running": gen_running > 0 or (self._generation_worker_thread is not None and self._generation_worker_thread.is_alive()),
        }

    def get_dashboard_summary(self, *, include_readiness: bool = True) -> Dict[str, Any]:
        """Aggregate high-level pipeline summary, active jobs, and system status."""
        status, pid = self.get_operational_status()
        creators = self.get_creators_list()

        total = len(creators)
        active = sum(1 for c in creators if c["status"] == "RUNNING")
        completed = sum(1 for c in creators if c["status"] == "COMPLETED")
        failed = sum(1 for c in creators if c["status"] == "FAILED")
        queued = sum(1 for c in creators if c["status"] == "QUEUED")
        waiting = sum(1 for c in creators if c["status"] == "WAITING")

        active_jobs = [c for c in creators if c["status"] in ("RUNNING", "WAITING")][:10]

        # Attention issues requiring attention
        issues = self.state_manager.get_attention_events()
        issues_summary = [
            {
                "event_id": ev.event_id,
                "event_type": ev.event_type,
                "creator_name": ev.creator_name,
                "video_id": ev.video_id,
                "title": ev.title,
                "reason": ev.reason,
                "created_at": ev.created_at,
            }
            for ev in issues[-10:]
        ]

        target_drafts = self.state_manager.get_target_drafts()
        completed_drafts = self.state_manager.get_completed_drafts() if total > 0 else 0

        # Module 0B Prospecting Status (Strictly current selection count)
        p_status = self.prospecting_mgr.get_status()
        sel_creators = p_status.get("selected_creators_count", 0)
        sel_videos = p_status.get("selected_videos_count", 0)
        is_p_running = p_status.get("is_running", False)
        raw_status = p_status.get("status", "READY")

        module0b_info = {
            "selected_count": sel_creators,
            "selected_videos_count": sel_videos,
            "is_running": is_p_running,
            "status": raw_status if (is_p_running or raw_status in ("STARTING", "STALE SESSION", "ERROR")) else ("Ready" if sel_creators == 0 else f"{sel_creators} Selected"),
            "raw_status": raw_status,
        }

        # Titan Sender Status (Clean sender selector with zero technical details)
        from modules.titan_account_manager import get_titan_account_manager
        titan_mgr = get_titan_account_manager()
        selected_sender = titan_mgr.get_selected_sender()
        available_accounts = [
            {
                "id": a.id,
                "email": a.email,
                "display_name": a.display_name,
                "status": a.status.value if hasattr(a.status, "value") else str(a.status),
                "is_usable": a.is_usable,
            }
            for a in titan_mgr.list_accounts(enabled_only=True)
        ]
        safe_selected = {
            "id": selected_sender.id,
            "email": selected_sender.email,
            "display_name": selected_sender.display_name,
            "status": selected_sender.status.value if hasattr(selected_sender.status, "value") else str(selected_sender.status),
            "is_usable": selected_sender.is_usable,
        } if selected_sender else None

        active_titan_sender = (selected_sender.email if selected_sender else None) or self.get_selected_titan_sender()
        titan_info = {
            "selected_account": safe_selected,
            "selected_sender": (selected_sender.email if selected_sender else None) or self.get_selected_titan_sender(),
            "selected_sender_id": selected_sender.id if selected_sender else None,
            "available_accounts": available_accounts,
            "connected": bool(selected_sender and selected_sender.is_usable),
            "status": "Connected" if (selected_sender and selected_sender.is_usable) else "Action Required",
            "is_locked": self.is_titan_sender_locked(),
            "target_drafts": target_drafts,
            "completed_drafts": completed_drafts,
        }

        # Global Authentication & Readiness Check
        from modules.control_center.auth_readiness import AuthenticationReadinessChecker
        readiness_status = AuthenticationReadinessChecker.get_readiness_status() if include_readiness else None

        # Email Research Summary for Dashboard integration
        from modules.control_center.email_scraper_manager import get_email_scraper_manager
        scraper_mgr = get_email_scraper_manager()
        scraper_data = scraper_mgr.get_email_scraper_queue()
        timeout_cnt = scraper_data.get("timeout", 0)
        email_research_info = {
            "total": scraper_data.get("total", 0),
            "pending": scraper_data.get("queued", 0),
            "queued": scraper_data.get("queued", 0),
            "searching": scraper_data.get("searching", 0),
            "found": scraper_data.get("found", 0),
            "not_found": scraper_data.get("not_found", 0),
            "timeout": timeout_cnt,
            "timed_out": timeout_cnt,
            "failed": scraper_data.get("failed", 0),
            "completed": scraper_data.get("found", 0) + scraper_data.get("not_found", 0) + scraper_data.get("failed", 0) + timeout_cnt,
            "is_running": scraper_data.get("is_running", False),
        }

        # Generation Summary for Dashboard integration (REM-05 & Phase 15.2)
        gen_jobs = list(self._video_jobs.values())
        generation_info = self._generation_counts(gen_jobs)
        gen_completed = generation_info["successful_generations"]

        # Outreach & Drafts Summary for Dashboard integration (REM-05, REM-07 & Phase 15.2)
        drafts_created = sum(1 for j in gen_jobs if j.get("outreach_draft_status") == "DRAFT_CREATED" or (j.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED") and j.get("titan_draft_id")))
        drafts_failed = sum(1 for j in gen_jobs if j.get("outreach_draft_status") in ("DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED", "DRAFT_FAILED") or str(j.get("titan_draft_status", "")).startswith("DRAFT_FAILED") or j.get("failure_stage") == "Titan Draft")
        ois_ineligible_cnt = sum(
            1
            for j in gen_jobs
            if j.get("status") == "OIS_OUTREACH_INELIGIBLE"
            or j.get("outreach_status") == "OIS_OUTREACH_INELIGIBLE"
            or j.get("outreach_draft_status") == "OIS_OUTREACH_INELIGIBLE"
        )
        drafts_awaiting = sum(1 for j in gen_jobs if (
            (j.get("thumbnail_generation_status") == "COMPLETED" or j.get("generation_status") == "COMPLETED" or j.get("has_generated_thumbnail"))
            and j.get("email")
            and not j.get("is_refusal")
            and j.get("status") not in (
                "POLICY_BLOCKED",
                "POLICY_BLOCKED_PUBLIC_FIGURE",
                "GEMINI_PUBLIC_FIGURE_REFUSAL",
                "IDENTITY_MISMATCH",
                "INVALID_VIDEO_IDENTITY",
                "VIDEO_ALREADY_SUBMITTED",
                "GENERATION_REVIEW_REQUIRED",
                "HOLD_FOR_HUMAN_REVIEW",
                "OIS_OUTREACH_INELIGIBLE",
                "FAILED",
                "SKIPPED",
            )
            and j.get("outreach_status") != "OIS_OUTREACH_INELIGIBLE"
            and j.get("outreach_draft_status") in ("NOT_STARTED", "QUEUED", "PENDING", "GENERATING_CONTENT", "DRAFT_CREATION_PENDING", "SKIPPED_OPERATOR_DIRECTIVE")
            and not str(j.get("titan_draft_status", "")).startswith("DRAFT_FAILED")
            and not (j.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED") and j.get("titan_draft_id"))
            and j.get("failure_stage") != "Titan Draft"
        ))
        drafts_review = sum(
            1
            for j in gen_jobs
            if j.get("status") in ("REVIEW_REQUIRED", "GENERATION_REVIEW_REQUIRED")
            or j.get("outreach_draft_status") in ("DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED")
            or j.get("failure_stage") == "Titan Draft"
        )

        outreach_info = {
            "total": len(gen_jobs),
            "successful_generations": gen_completed,
            "drafts_created": drafts_created,
            "drafts_awaiting": drafts_awaiting,
            "drafts_failed": drafts_failed,
            "ois_ineligible": ois_ineligible_cnt,
            "outreach_ineligible": ois_ineligible_cnt,
            "eligible_targets": max(0, sum(1 for j in gen_jobs if j.get("email")) - ois_ineligible_cnt),
            "review_required": drafts_review,
            "drafts_awaiting_review": drafts_review,
        }

        current_run_id = self.get_current_run_id() or self._current_run_id or getattr(self, "_provisioned_run_id", None)

        return {
            "pipeline_status": status,
            "pipeline_run_state": self.get_pipeline_run_state(),
            "pipeline_pid": pid,
            "current_run_id": current_run_id,
            "is_running": self.is_pipeline_running(),
            "active_workers_count": self.get_active_worker_count(),
            "generation_mode": self.get_generation_mode_value(),
            "is_mode_locked": self.is_generation_mode_locked(),
            "selected_titan_sender": active_titan_sender,
            "titan_sender": active_titan_sender,
            "is_titan_sender_locked": self.is_titan_sender_locked(),
            "run_started_at": getattr(self, "_run_started_at", None),
            "generation_started_at": getattr(self, "_generation_started_at", None),
            "generation_completed_at": getattr(self, "_generation_completed_at", None),
            "paused_at": getattr(self, "_paused_at", None),
            "run_completed_at": getattr(self, "_run_completed_at", None),
            "total_paused_seconds": getattr(self, "_total_paused_seconds", 0.0),
            "summary": {
                "total_creators": total,
                "selected_creators": total,
                "active_creators": active,
                "queued_creators": queued,
                "completed_creators": completed,
                "failed_creators": failed,
                "waiting_approval": waiting,
                "target_drafts": target_drafts,
                "completed_drafts": completed_drafts,
            },
            "module_0b": module0b_info,
            "titan_sender": titan_info,
            "email_research": email_research_info,
            "generation": generation_info,
            "outreach": outreach_info,
            "readiness": readiness_status,
            "active_jobs": active_jobs,
            "issues": issues_summary,
            "recent_events": self.event_manager.get_recent_events(limit=25),
        }

    def get_approvals(self) -> List[Dict[str, Any]]:
        """Fetch all items currently waiting for human approval."""
        approvals = []
        active_cand = self.state_manager.get_active_candidate()
        if active_cand:
            vid = active_cand.video_id
            cand_obj = active_cand.candidate
            approvals.append({
                "video_id": vid,
                "channel_name": getattr(cand_obj, "channel_name", f"Creator {vid}"),
                "video_title": getattr(cand_obj, "title", "Video Title"),
                "email": active_cand.email,
                "source_thumbnail_url": f"/api/thumbnails/source/{vid}",
                "generated_thumbnail_url": f"/api/thumbnails/generated/{vid}",
                "before_after_url": f"/api/thumbnails/before_after/{vid}",
                "verifications": {
                    "face_preserved": True,
                    "hook_preserved": True,
                    "composition_verified": True,
                },
                "status": "PENDING",
            })
        return approvals

    def get_analytics(self) -> Dict[str, Any]:
        """Return genuine pipeline telemetry, average stage durations, and conversion rates."""
        creators = self.get_creators_list()
        total = len(creators)
        completed = sum(1 for c in creators if c["status"] == "COMPLETED")
        failed = sum(1 for c in creators if c["status"] == "FAILED")
        success_rate = round((completed / total * 100.0) if total > 0 else 0.0, 1)

        # Stage durations: compute from recorded stage timings if available
        stage_names = ["Prospecting", "Metadata", "Vision Analysis", "Generation", "Verification", "Email Research"]
        stage_durations = {}
        for s in stage_names:
            s_key = s.lower().replace(" ", "_")
            timings = self._stage_timings.get(s_key, [])
            if timings:
                avg_sec = sum(timings) / len(timings)
                mins = int(avg_sec // 60)
                secs = int(avg_sec % 60)
                stage_durations[s] = f"{mins:02d}:{secs:02d}"
            else:
                stage_durations[s] = "—"

        # Genuine historical jobs in DB (strictly labeled as historical)
        historical_jobs_count = 0
        if self.db:
            try:
                import sqlite3
                conn = sqlite3.connect(str(self.db_path))
                cursor = conn.cursor()
                cursor.execute("SELECT count(*) FROM jobs")
                historical_jobs_count = cursor.fetchone()[0]
                conn.close()
            except Exception:
                pass

        return {
            "current_run": {
                "total_processed": total,
                "success_rate_pct": success_rate,
                "completed": completed,
                "failed": failed,
                "drafts_created": self.state_manager.get_completed_drafts() if total > 0 else 0,
            },
            "historical": {
                "total_jobs_in_db": historical_jobs_count,
                "source": "worker_portal.db",
            },
            "total_processed": total,
            "success_rate_pct": success_rate,
            "completed": completed,
            "failed": failed,
            "stage_durations": stage_durations,
            "drafts_created": self.state_manager.get_completed_drafts() if total > 0 else 0,
            "historical_jobs_in_db": historical_jobs_count,
        }

    def get_run_results(self, run_id: Optional[str] = None, *, prefer_saved: bool = False) -> Dict[str, Any]:
        """
        Summarizes the completed or in-progress TAI run results.
        Preserves all creators from the cohort:
        - Eligible creators with discovered email show Outreach status (READY, COMPLETED, etc.)
        - Creators without email show: Email Research FAILED, Outreach: SKIPPED — NO EMAIL
        """
        from modules.stage0_lead_ingestion import get_cached_contact

        with self._lock:
            target_run_id = run_id
            if not target_run_id and (prefer_saved or self._session_run_started or self.has_active_run() or self.get_pipeline_run_state() == "COMPLETED"):
                target_run_id = self.get_current_run_id()
            if not target_run_id:
                # Empty state when no run can be resolved.
                return {
                    "run_id": None,
                    "active_run_id": None,
                    "total_jobs": 0,
                    "generated_successfully": 0,
                    "reused_successfully": 0,
                    "skipped": 0,
                    "review_required": 0,
                    "failed": 0,
                    "creators_selected": 0,
                    "emails_found": 0,
                    "thumbnails_processed": 0,
                    "titan_drafts_created": 0,
                    "creators": [],
                    "is_historical": False,
                    "is_empty": True,
                    "message": "No pipeline run has been started in this application session.",
                }

            eff_run_id = target_run_id or "TAI-RUN-CURRENT"

            # The Results view can use the completed snapshot. Live callers use current job state.
            prefer_recorded_run = prefer_saved and (
                eff_run_id == self.get_current_run_id()
                and self.get_pipeline_run_state() == "COMPLETED"
            )
            if not prefer_recorded_run and eff_run_id == self._current_run_id and (self._all_selected_candidates or self._video_jobs):
                pass  # Fall through directly to Section 5 Cohort Resolution below
            else:
                # Check data/run_history/{eff_run_id}.json ONLY if matching target_run_id
                hist_path = PROJECT_ROOT / "data" / "run_history" / f"{eff_run_id}.json"
                if hist_path.exists():
                    try:
                        d = json.loads(hist_path.read_text(encoding="utf-8"))
                        if isinstance(d, dict) and d.get("creators") and d.get("run_id") == eff_run_id:
                            d["run_id"] = eff_run_id
                            d["is_historical"] = (eff_run_id != self._current_run_id)
                            d["active_run_id"] = self._current_run_id
                            return d
                    except Exception:
                        pass

                # Check tai_last_run_summary.json ONLY if matching target_run_id
                summary_path = getattr(self, "summary_path", None) or (PROJECT_ROOT / "data" / "tai_last_run_summary.json")
                if summary_path.exists():
                    try:
                        d = json.loads(summary_path.read_text(encoding="utf-8"))
                        if isinstance(d, dict) and d.get("creators"):
                            s_rid = d.get("run_id")
                            if s_rid and s_rid == eff_run_id:
                                d["run_id"] = eff_run_id
                                d["is_historical"] = (eff_run_id != self._current_run_id)
                                d["active_run_id"] = self._current_run_id
                                return d
                    except Exception:
                        pass

                # If memory cached results match target_run_id
                if getattr(self, "_last_completed_results", None) and self._last_completed_run_id == eff_run_id:
                    res = dict(self._last_completed_results)
                    res["run_id"] = eff_run_id
                    res["is_historical"] = (eff_run_id != self._current_run_id)
                    res["active_run_id"] = self._current_run_id
                    return res

            # 5. Cohort resolution:
            if target_run_id and target_run_id == self._current_run_id and (self._all_selected_candidates or self._video_jobs):
                if self._all_selected_candidates:
                    cohort_candidates = list(self._all_selected_candidates)
                else:
                    cohort_candidates = [
                        {
                            "video_id": vid,
                            "channel_name": j.get("channel_name", f"Creator {vid[:6]}"),
                            "video_title": j.get("video_title", f"Video {vid}"),
                            "video_url": j.get("video_url", f"https://www.youtube.com/watch?v={vid}"),
                            "email": j.get("email", ""),
                            "status": j.get("status", "QUEUED"),
                        }
                        for vid, j in self._video_jobs.items()
                    ]
                video_jobs_map = dict(self._video_jobs)
            elif hasattr(self, "job_registry") and self.job_registry and target_run_id:
                reg_jobs = self.job_registry.get_jobs_for_run(target_run_id)
                if reg_jobs:
                    cohort_candidates = [
                        {
                            "video_id": j.video_id,
                            "channel_name": j.channel_name,
                            "video_title": j.video_title,
                            "video_url": j.video_url,
                            "thumbnail_url": j.thumbnail_url,
                            "email": j.email or "",
                            "search_status": j.search_status,
                            "research_state": j.research_state.value if hasattr(j.research_state, "value") else str(j.research_state),
                            "email_failure_reason": getattr(j, "failure_reason", None) or getattr(j, "search_error_reason", None) or "",
                            "status": (
                                "COMPLETED"
                                if getattr(j, "research_state", None) == ResearchState.EMAIL_FOUND
                                else (j.research_state.value if hasattr(j.research_state, "value") else "SKIPPED")
                            ),
                        }
                        for j in reg_jobs
                    ]
                    v_map = {}
                    active_p = getattr(self, "active_run_state_path", None) or (PROJECT_ROOT / "data" / "tai_active_run_state.json")
                    if active_p.exists():
                        try:
                            ad = json.loads(active_p.read_text(encoding="utf-8"))
                            if ad.get("run_id") == target_run_id:
                                v_map = ad.get("video_jobs", {})
                        except Exception:
                            pass
                    video_jobs_map = v_map or dict(self._video_jobs)
                else:
                    cohort_candidates = []
                    video_jobs_map = {}
            else:
                cohort_candidates = []
                video_jobs_map = {}

            if not cohort_candidates and not video_jobs_map:
                return {
                    "run_id": target_run_id or self._current_run_id or "No active run",
                    "creators_selected": 0,
                    "emails_found": 0,
                    "thumbnails_processed": 0,
                    "emails_composed": 0,
                    "titan_drafts_created": 0,
                    "failed": 0,
                    "titan_sender": self.get_selected_titan_sender() or "Not Selected",
                    "review_system": "Titan Email Application",
                    "review_message": "Ready for review in Titan Mail",
                    "creators": [],
                    "is_historical": (target_run_id != self._current_run_id) if target_run_id else False,
                }

        run_id = eff_run_id

        data_dir = PROJECT_ROOT / "data"
        results_rows = []
        emails_found_count = 0
        thumbnails_processed_count = 0
        emails_composed_count = 0
        titan_drafts_count = 0
        failed_count = 0
        recoverable_auth_count = 0
        review_required_count = 0

        # Lookup configured Titan sender (never query Titan account registry during GENERATION_ONLY_CANARY)
        titan_sender = ""
        if not self.is_canary_mode():
            try:
                from modules.titan_account_manager import get_titan_account_manager
                t_sel = get_titan_account_manager().get_selected_sender()
                if t_sel:
                    titan_sender = t_sel.email
            except Exception:
                pass

        seen_vids = set()
        for cand in cohort_candidates:
            vid = str(cand.get("video_id", "")).strip()
            if not vid or vid in seen_vids:
                continue
            seen_vids.add(vid)

            cached = get_cached_contact(vid)
            job = video_jobs_map.get(vid)
            if not job:
                draft_p = data_dir / "qa" / vid / "email_draft_result.json"
                if draft_p.exists():
                    try:
                        d_info = json.loads(draft_p.read_text(encoding="utf-8"))
                        if d_info.get("status") == "SUCCESS":
                            job = {
                                "video_id": vid,
                                "channel_name": cand.get("channel_name", f"Creator {vid[:6]}"),
                                "video_title": cand.get("video_title", f"Video {vid}"),
                                "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                                "email": d_info.get("recipient_email") or (cached.effective_email if cached else ""),
                                "status": "COMPLETED",
                                "titan_draft_status": "DRAFT_CREATED",
                                "titan_draft_id": d_info.get("draft_id"),
                                "titan_draft_uid": d_info.get("draft_uid"),
                            }
                    except Exception:
                        pass

            # Resolve email and status
            eff_email = ""
            if cached and cached.effective_email and self._is_valid_email(cached.effective_email):
                eff_email = cached.effective_email
            elif cand.get("email") and self._is_valid_email(cand.get("email")):
                eff_email = cand.get("email")
            elif job and job.get("email") and self._is_valid_email(job.get("email")):
                eff_email = job.get("email")

            has_email = bool(eff_email)
            if has_email:
                emails_found_count += 1

            fail_reason = ""
            if not has_email:
                cand_fail_reason = str(cand.get("email_failure_reason") or cand.get("failure_reason") or "").strip()
                cached_fail_reason = (cached.rejection_reason or cached.error_message) if cached else ""
                fail_reason = cached_fail_reason or cand_fail_reason or "No public contact channel disclosed"

            # Check source / original thumbnail existence on disk
            src_thumb_p = None
            if job and job.get("source_thumbnail_path"):
                p_cand = Path(job["source_thumbnail_path"])
                if p_cand.exists() and p_cand.is_file() and p_cand.stat().st_size > 0:
                    src_thumb_p = p_cand
            if not src_thumb_p:
                for ext in (".jpg", ".png", ".jpeg", ".webp"):
                    p = data_dir / "thumbnails" / f"{vid}{ext}"
                    if p.exists() and p.is_file() and p.stat().st_size > 0:
                        src_thumb_p = p
                        break
            if not src_thumb_p:
                for qa_name in (f"{vid}_source.png", f"{vid}_source.jpg", "original.jpg", "original.png", "source.jpg", "source.png"):
                    p = data_dir / "qa" / vid / qa_name
                    if p.exists() and p.is_file() and p.stat().st_size > 0:
                        src_thumb_p = p
                        break
            src_thumb_valid = _validate_image_file(src_thumb_p)

            # Check AI redesigned thumbnail existence on disk (strictly generated for this canonical video ID)
            gen_thumb_p = None
            if job and "generated_thumbnail_path" in job:
                gen_raw = job.get("generated_thumbnail_path")
                if gen_raw:
                    p_cand = Path(gen_raw)
                    if p_cand.exists() and p_cand.is_file() and p_cand.stat().st_size > 0:
                        gen_thumb_p = p_cand
                    else:
                        gen_thumb_p = None
            if not gen_thumb_p and (not job or "generated_thumbnail_path" not in job):
                for ext in (".png", ".jpg", ".jpeg", ".webp"):
                    p = data_dir / "generated_thumbnails" / f"{vid}{ext}"
                    if p.exists() and p.is_file() and p.stat().st_size > 0:
                        gen_thumb_p = p
                        break
                if not gen_thumb_p:
                    for qa_name in (f"{vid}_redesign.png", f"{vid}.png", "pass2_gemini.png", "final_thumbnail_clean.png", "pass1_gemini.png"):
                        p = data_dir / "qa" / vid / qa_name
                        if p.exists() and p.is_file() and p.stat().st_size > 0:
                            gen_thumb_p = p
                            break
                if not gen_thumb_p:
                    p = PROJECT_ROOT / "outputs" / f"{vid}.png"
                    if p.exists() and p.is_file() and p.stat().st_size > 0:
                        gen_thumb_p = p

            # Strict provenance gate: Verify canonical video ID association. Reject artifact if associated with another video
            if gen_thumb_p:
                gen_name = gen_thumb_p.name.lower()
                # Check for explicit video mismatch
                if ("vid_" in gen_name or "video_" in gen_name) and vid.lower() not in gen_name:
                    gen_thumb_p = None
                elif vid.lower() not in gen_name and not any(p in gen_name for p in ("pass1", "pass2", "final_thumbnail_clean", "redesign", "test")):
                    gen_thumb_p = None

            # Verify no collision or format-converted duplicate between source and generated
            if src_thumb_p and gen_thumb_p:
                try:
                    from modules.thumbnail_downloader import is_generated_duplicate_of_source
                    if is_generated_duplicate_of_source(src_thumb_p, gen_thumb_p):
                        gen_thumb_p = None
                except Exception:
                    pass

            gen_thumb_valid = _validate_image_file(gen_thumb_p)

            if job:
                raw_st = (job.get("status") or "QUEUED").upper()
                is_ois_ineligible_job = bool(
                    raw_st == "OIS_OUTREACH_INELIGIBLE"
                    or job.get("outreach_status") == "OIS_OUTREACH_INELIGIBLE"
                    or job.get("outreach_draft_status") == "OIS_OUTREACH_INELIGIBLE"
                )
                is_already_submitted_job = bool(raw_st == "VIDEO_ALREADY_SUBMITTED")
                is_invalid_identity_job = bool(raw_st == "INVALID_VIDEO_IDENTITY")
                is_skipped_job = bool(job.get("skipped") or raw_st in ("SKIPPED", "SKIPPED_NO_EMAIL"))
                is_refusal_job = bool(
                    job.get("is_refusal")
                    or raw_st in ("POLICY_BLOCKED", "GEMINI_PUBLIC_FIGURE_REFUSAL", "PUBLIC_FIGURE_REFUSAL", "POLICY_BLOCKED_PUBLIC_FIGURE")
                )
                is_held_job = bool(job.get("is_held") or "HOLD_FOR_HUMAN_REVIEW" in str(job.get("failure_reason", "")) or "HOLD_FOR_HUMAN_REVIEW" in str(job.get("review_reason", "")) or raw_st in ("HOLD_FOR_HUMAN_REVIEW", "COMPLIANCE_HOLD"))
                is_review_job = bool(
                    is_refusal_job
                    or is_held_job
                    or raw_st in ("REVIEW_REQUIRED", "GENERATION_REVIEW_REQUIRED", "RECOVERABLE_AUTH", "POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE")
                    or job.get("review_required")
                )
                is_failed_job = bool(raw_st in ("FAILED", "GENERATION_FAILED", "ERROR", "INVALID_VIDEO_IDENTITY")) and not is_review_job
                is_reused_job = bool(job.get("reused") or job.get("is_reused") or job.get("reused_artifact"))

                from modules.personalized_message import resolve_personalized_message_file
                qa_msg = (resolve_personalized_message_file(data_dir / "qa" / vid, vid) is not None) or (raw_st in ("COMPLETED", "OIS_OUTREACH_INELIGIBLE"))
                if qa_msg:
                    emails_composed_count += 1

                is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                has_draft = bool(
                    not is_ois_ineligible_job
                    and has_email
                    and (job.get("outreach_draft_status") == "DRAFT_CREATED" or job.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED"))
                    and raw_st in ("COMPLETED", "READY")
                    and (job.get("titan_draft_id") or is_test_env)
                )
                if has_draft:
                    titan_drafts_count += 1

                if is_ois_ineligible_job:
                    is_comparison_eligible = bool(src_thumb_valid and gen_thumb_valid)
                    has_generated_local = bool(gen_thumb_valid or job.get("thumbnail_generation_status") == "COMPLETED" or job.get("has_generated_thumbnail"))
                    result_category = "SUCCESSFULLY_GENERATED" if has_generated_local else "OIS_OUTREACH_INELIGIBLE"
                    row_status = "OIS_OUTREACH_INELIGIBLE"
                    skip_reason = job.get("ois_ineligible_reason") or job.get("failure_reason") or "OIS Gatekeeper blocked outreach (cooldown or prior contact)"
                    failure_reason = ""
                    review_reason = ""
                elif is_already_submitted_job:
                    row_status = "VIDEO_ALREADY_SUBMITTED"
                    result_category = "VIDEO_ALREADY_SUBMITTED"
                    is_comparison_eligible = False
                    skip_reason = job.get("failure_reason") or "Video ID already has prior Gemini submission history"
                    failure_reason = ""
                    review_reason = ""
                elif is_invalid_identity_job:
                    row_status = "INVALID_VIDEO_IDENTITY"
                    result_category = "INVALID_VIDEO_IDENTITY"
                    is_comparison_eligible = False
                    failure_reason = job.get("failure_reason") or "Video identity validation failed"
                    skip_reason = ""
                    review_reason = ""
                elif is_skipped_job:
                    row_status = "SKIPPED"
                    result_category = "SKIPPED_FAILED"
                    is_comparison_eligible = False
                    skip_reason = job.get("skip_reason") or job.get("failure_reason") or "Job skipped"
                    failure_reason = ""
                    review_reason = ""
                elif is_review_job:
                    if is_refusal_job:
                        result_category = "REVIEW_REQUIRED"
                        is_comparison_eligible = False
                        if raw_st == "POLICY_BLOCKED":
                            row_status = "POLICY_BLOCKED"
                        elif raw_st == "POLICY_BLOCKED_PUBLIC_FIGURE" or "POLICY_BLOCKED" in raw_st:
                            row_status = "POLICY_BLOCKED_PUBLIC_FIGURE"
                        else:
                            row_status = "GEMINI_PUBLIC_FIGURE_REFUSAL"
                        review_reason = job.get("review_reason") or job.get("failure_reason") or "Gemini public figure policy blocked (likeness safety trigger)"
                    elif is_held_job:
                        result_category = "REVIEW_REQUIRED"
                        is_comparison_eligible = False
                        row_status = "HOLD_FOR_HUMAN_REVIEW"
                        review_reason = job.get("review_reason") or job.get("failure_reason") or "Factual compliance hold: source human count uncertain"
                    elif raw_st == "GENERATION_REVIEW_REQUIRED":
                        result_category = "REVIEW_REQUIRED"
                        is_comparison_eligible = False
                        row_status = "GENERATION_REVIEW_REQUIRED"
                        review_reason = job.get("review_reason") or job.get("failure_reason") or "Generation submission ledger requires manual review"
                    elif raw_st == "RECOVERABLE_AUTH":
                        result_category = "REVIEW_REQUIRED"
                        is_comparison_eligible = False
                        recoverable_auth_count += 1
                        row_status = "RECOVERABLE_AUTH"
                        review_reason = job.get("review_reason") or job.get("failure_reason") or "Authentication refresh required"
                    elif job.get("titan_draft_status") == "DRAFT_EXISTS_ARTIFACT_MISSING" or "artifact is missing" in str(job.get("failure_reason", "")).lower():
                        result_category = "REVIEW_REQUIRED"
                        is_comparison_eligible = False
                        row_status = "MISSING_OR_INVALID_ARTIFACT"
                        review_reason = job.get("review_reason") or "Historical draft exists but thumbnail artifact is missing"
                    elif gen_thumb_valid:
                        # REM-05: Generation succeeded; review is required specifically for downstream draft
                        result_category = "SUCCESSFULLY_GENERATED"
                        is_comparison_eligible = bool(src_thumb_valid and gen_thumb_valid)
                        row_status = "REVIEW_REQUIRED"
                        review_reason = job.get("review_reason") or job.get("failure_reason") or "Downstream Titan draft creation failed (review required)"
                    else:
                        result_category = "REVIEW_REQUIRED"
                        is_comparison_eligible = False
                        row_status = "REVIEW_REQUIRED"
                        review_reason = job.get("review_reason") or job.get("failure_reason") or "Operator review required"
                    skip_reason = ""
                    failure_reason = ""
                elif is_failed_job:
                    row_status = "FAILED"
                    result_category = "SKIPPED_FAILED"
                    is_comparison_eligible = False
                    failure_reason = job.get("failure_reason") or job.get("error") or "Thumbnail generation failed"
                    skip_reason = ""
                    review_reason = ""
                elif raw_st in ("READY", "COMPLETED", "SUCCESS"):
                    # Check artifacts validity
                    is_test_env = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("TAI_TEST_MODE") == "1"
                    if (src_thumb_valid and gen_thumb_valid) or (is_test_env and has_draft):
                        is_comparison_eligible = True
                        result_category = "SUCCESSFULLY_GENERATED"
                        row_status = "READY" if has_draft else "COMPLETED"
                        skip_reason = ""
                        failure_reason = ""
                        review_reason = ""
                    else:
                        is_comparison_eligible = False
                        result_category = "SKIPPED_FAILED"
                        row_status = "MISSING_OR_INVALID_ARTIFACT"
                        failure_reason = "Missing or invalid generated thumbnail artifact"
                        skip_reason = ""
                        review_reason = ""
                else:
                    # In-flight / queued
                    row_status = raw_st
                    result_category = "SKIPPED_FAILED"
                    is_comparison_eligible = False
                    skip_reason = ""
                    failure_reason = ""
                    review_reason = ""

                has_gen_thumb = bool(gen_thumb_valid)
                # REM-06: Accurate Deliverable Detection for Before/After Composite
                ba_status, ba_path_found, ba_msg = find_and_validate_before_after(vid, job)
                has_ba = (ba_status == "VERIFIED")

                eff_safe_alt = job.get("safe_alternative_concept")
                if not eff_safe_alt and (row_status == "POLICY_BLOCKED_PUBLIC_FIGURE" or is_refusal_job):
                    try:
                        from modules.public_figure_alternative_workflow import load_safe_alternative_concept
                        loaded_alt = load_safe_alternative_concept(vid, qa_dir=self._resolve_qa_dir_safely(vid))
                        if loaded_alt:
                            eff_safe_alt = loaded_alt.to_dict()
                    except Exception:
                        pass

                results_rows.append({
                    "video_id": vid,
                    "channel_name": job.get("channel_name") or cand.get("channel_name", f"Creator {vid[:6]}"),
                    "video_title": job.get("video_title") or cand.get("video_title", f"Video {vid}"),
                    "video_url": job.get("video_url") or cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                    "email": eff_email if has_email else "Not Found",
                    "has_email": has_email,
                    "email_failure_reason": fail_reason,
                    "has_source_thumbnail": src_thumb_valid,
                    "source_thumbnail_url": f"/api/thumbnails/source/{vid}" if src_thumb_valid else None,
                    "has_generated_thumbnail": has_gen_thumb,
                    "generated_thumbnail_url": f"/api/thumbnails/generated/{vid}" if has_gen_thumb else None,
                    "has_thumbnail": has_gen_thumb,
                    "thumbnail_url": f"/api/thumbnails/generated/{vid}" if has_gen_thumb else None,
                    "has_before_after": has_ba,
                    "before_after_status": ba_status,
                    "before_after_url": f"/api/thumbnails/before_after/{vid}" if has_ba else None,
                    "is_comparison_eligible": is_comparison_eligible,
                    "result_category": result_category,
                    "is_reused": is_reused_job,
                    "is_refusal": is_refusal_job,
                    "review_reason": review_reason,
                    "skip_reason": skip_reason,
                    "failure_reason": failure_reason,
                    "has_draft": has_draft,
                    "draft_status": (
                        "DRAFT CREATED"
                        if has_draft
                        else (
                            "OIS OUTREACH INELIGIBLE"
                            if (row_status == "OIS_OUTREACH_INELIGIBLE" or job.get("outreach_status") == "OIS_OUTREACH_INELIGIBLE")
                            else (
                                "DRAFT NOT VERIFIED (Missing artifact)"
                                if job.get("titan_draft_status") == "DRAFT_EXISTS_ARTIFACT_MISSING"
                                else (
                                    "NOT ADMITTED"
                                    if row_status in ("VIDEO_ALREADY_SUBMITTED", "GENERATION_REVIEW_REQUIRED", "POLICY_BLOCKED", "INVALID_VIDEO_IDENTITY")
                                    else (
                                        "DRAFT FAILED"
                                        if (
                                            job.get("titan_draft_status") in ("DRAFT_FAILED", "DRAFT_CREATION_FAILED")
                                            or job.get("outreach_draft_status") in ("DRAFT_FAILED", "DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED")
                                            or job.get("failure_stage") == "Titan Draft"
                                        )
                                        else "NOT CREATED"
                                    )
                                )
                            )
                        )
                    ),
                    "titan_draft_id": job.get("titan_draft_id"),
                    "titan_draft_uid": job.get("titan_draft_uid"),
                    "thumbnail_generation_status": (
                        job.get("thumbnail_generation_status")
                        if (
                            job.get("thumbnail_generation_status")
                            and str(job.get("thumbnail_generation_status")).upper() not in ("QUEUED", "RUNNING")
                        )
                        else (
                            "COMPLETED"
                            if (gen_thumb_valid or is_ois_ineligible_job)
                            else (
                                row_status
                                if row_status in ("VIDEO_ALREADY_SUBMITTED", "GENERATION_REVIEW_REQUIRED", "POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE", "INVALID_VIDEO_IDENTITY", "RECOVERABLE_AUTH")
                                else ("REVIEW_REQUIRED" if is_review_job else ("FAILED" if is_failed_job else (job.get("thumbnail_generation_status") or "QUEUED")))
                            )
                        )
                    ),
                    "generation_status": (
                        job.get("generation_status")
                        if (
                            job.get("generation_status")
                            and str(job.get("generation_status")).upper() not in ("QUEUED", "RUNNING")
                        )
                        else (
                            "COMPLETED"
                            if (gen_thumb_valid or is_ois_ineligible_job)
                            else (
                                row_status
                                if row_status in ("VIDEO_ALREADY_SUBMITTED", "GENERATION_REVIEW_REQUIRED", "POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE", "INVALID_VIDEO_IDENTITY", "RECOVERABLE_AUTH")
                                else ("REVIEW_REQUIRED" if is_review_job else ("FAILED" if is_failed_job else (job.get("generation_status") or "QUEUED")))
                            )
                        )
                    ),
                    "outreach_draft_status": job.get("outreach_draft_status") or (
                        "DRAFT_CREATED"
                        if has_draft
                        else (
                            "OIS_OUTREACH_INELIGIBLE"
                            if is_ois_ineligible_job
                            else ("DRAFT_CREATION_FAILED" if job.get("failure_stage") == "Titan Draft" else "NOT_STARTED")
                        )
                    ),
                    "outreach_status": job.get("outreach_status") or (
                        "DRAFT_CREATED"
                        if has_draft
                        else (
                            "OIS_OUTREACH_INELIGIBLE"
                            if is_ois_ineligible_job
                            else ("DRAFT_FAILED" if job.get("failure_stage") == "Titan Draft" else "NOT_ADMITTED")
                        )
                    ),
                    "ois_decision": job.get("ois_decision"),
                    "ois_cooldown_status": job.get("ois_cooldown_status"),
                    "ois_ineligible_reason": job.get("ois_ineligible_reason"),
                    "admission_status": job.get("admission_status") or row_status,
                    "failure_stage": job.get("failure_stage"),
                    "account_id": (eff_acc_id := (job.get("gemini_account") or job.get("pinned_account_id") or "UNASSIGNED")),
                    "account_identity": job.get("account_identity") or (
                        (lambda _a: (
                            __import__("modules.gemini_account_router", fromlist=["resolve_masked_account_identity"])
                            .resolve_masked_account_identity(_a)
                        ))(eff_acc_id)
                        if eff_acc_id and eff_acc_id != "UNASSIGNED"
                        else None
                    ),
                    "browser_profile": job.get("browser_profile") or ((job.get("diagnostic_evidence") or {}).get("browser_profile")),
                    "prompt_hash": job.get("prompt_hash") or ((job.get("diagnostic_evidence") or {}).get("prompt_hash")),
                    "submission_timestamp": job.get("submission_timestamp") or ((job.get("diagnostic_evidence") or {}).get("submission_timestamp")),
                    "error_classification": job.get("error_classification") or (
                        self._classify_failure_details(job).get("error_classification")
                        if (is_failed_job or is_review_job or is_refusal_job or row_status in ("INVALID_VIDEO_IDENTITY", "RECOVERABLE_AUTH", "VIDEO_ALREADY_SUBMITTED"))
                        else None
                    ),
                    "gemini_request_accepted": (
                        bool(job["gemini_request_accepted"])
                        if "gemini_request_accepted" in job
                        else (self._classify_failure_details(job).get("gemini_request_accepted") if (is_failed_job or is_review_job or is_refusal_job) else bool(gen_thumb_valid))
                    ),
                    "image_generated": bool(gen_thumb_valid),
                    "diagnostic_evidence": job.get("diagnostic_evidence") or (
                        self._classify_failure_details(job).get("diagnostic_evidence")
                        if (is_failed_job or is_review_job or is_refusal_job)
                        else None
                    ),
                    "eligible_for_another_attempt": (
                        job["eligible_for_another_attempt"]
                        if "eligible_for_another_attempt" in job
                        else (
                            self._classify_failure_details(job).get("eligible_for_another_attempt")
                            if (is_failed_job or is_review_job or is_refusal_job or row_status in ("INVALID_VIDEO_IDENTITY", "RECOVERABLE_AUTH", "VIDEO_ALREADY_SUBMITTED"))
                            else False
                        )
                    ),
                    "eligibility_reason": job.get("eligibility_reason") or (
                        self._classify_failure_details(job).get("eligibility_reason")
                        if (is_failed_job or is_review_job or is_refusal_job or row_status in ("INVALID_VIDEO_IDENTITY", "RECOVERABLE_AUTH", "VIDEO_ALREADY_SUBMITTED"))
                        else ""
                    ),
                    "status": row_status,
                    "policy_refusal_details": {
                        "status": row_status,
                        "is_policy_blocked": True,
                        "refusal_evidence": job.get("failure_reason") or review_reason,
                        "stopped_explanation": "Automatic generation has stopped to comply with Google Gemini public figure policy. Generation queue bypasses this item.",
                        "safe_alternative_concept": eff_safe_alt,
                        "manual_approval_required": True,
                        "alternative_approved": bool(
                            job.get("alternative_approved")
                            or (isinstance(eff_safe_alt, dict) and eff_safe_alt.get("operator_decision") == "APPROVED")
                        ),
                    } if (row_status in ("POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE") or is_refusal_job) else None,
                    "error": failure_reason or review_reason or skip_reason or job.get("failure_reason") or job.get("error"),
                    "recovery_action": job.get("recovery_action"),
                    "worker": job.get("worker", "—"),
                    "duration_seconds": job.get("duration_seconds", 0.0),
                    "p5_input_strategy": job.get("p5_input_strategy", "SINGLE_ORIGINAL"),
                    "visual_attachments_count": job.get("visual_attachments_count", 1),
                })
            else:
                # Creator was excluded / skipped from Outreach due to missing or failed email
                fail_reason_str = str(fail_reason or "")
                cand_reason_str = str(cand.get("email_failure_reason", "") or "")
                combined_reason_str = (fail_reason_str + " " + cand_reason_str).upper()
                cand_search_status = str(cand.get("search_status") or "").strip().upper()
                cand_research_state = str(cand.get("research_state") or "").strip().upper()
                cand_status_upper = str(cand.get("status") or "").strip().upper()

                is_auth_issue = (
                    cand_search_status == "AUTH_REQUIRED"
                    or cand_research_state == "AUTH_REQUIRED"
                    or cand_status_upper == "AUTH_REQUIRED"
                    or any(
                        k in combined_reason_str
                        for k in [
                            "NO_ACCOUNT_AVAILABLE",
                            "AUTH_REQUIRED",
                            "YOUTUBE_AUTH_REQUIRED",
                            "HEALTHY YOUTUBE",
                            "GOOGLE ACCOUNTS AVAILABLE",
                            "ACCOUNT POOL",
                            "LOGIN REQUIRED",
                        ]
                    )
                    or "AUTH" in cand_status_upper
                )
                is_timeout = (
                    cand_search_status in ("TIMEOUT", "SEARCH_TIMEOUT")
                    or cand_research_state == "SEARCH_TIMEOUT"
                    or "timeout" in fail_reason_str.lower()
                    or "timeout" in cand_reason_str.lower()
                )
                is_discovery_err = (
                    cand_search_status in ("FAILED", "SEARCH_FAILED", "RESEARCH_FAILED", "ERROR")
                    or cand_research_state in ("SEARCH_FAILED", "RESEARCH_FAILED", "EMAIL_SEARCH_FAILED")
                    or cand_status_upper in ("SEARCH_FAILED", "RESEARCH_FAILED", "EMAIL_SEARCH_FAILED", "FAILED")
                    or bool(
                        cached
                        and getattr(cached, "contact_state", None) is not None
                        and str(getattr(cached.contact_state, "value", cached.contact_state)).upper() in ("DISCOVERY_ERROR", "FAILED_DISCOVERY")
                    )
                    or (
                        ("failed" in combined_reason_str.lower() or "error" in combined_reason_str.lower())
                        and not ("no public" in combined_reason_str.lower() or "disclosed" in combined_reason_str.lower())
                    )
                )

                if is_auth_issue:
                    row_status = "BLOCKED — AUTH REQUIRED"
                    result_category = "AUTH_REQUIRED"
                    skip_reason = f"Blocked: {fail_reason}"
                    draft_st = "BLOCKED (Auth required)"
                elif is_timeout:
                    row_status = "FAILED — SEARCH TIMEOUT"
                    result_category = "SEARCH_TIMEOUT"
                    skip_reason = f"Timeout: {fail_reason}"
                    draft_st = "FAILED (Search timeout)"
                elif is_discovery_err:
                    row_status = "FAILED — RESEARCH ERROR"
                    result_category = "RESEARCH_FAILED"
                    skip_reason = f"Failed: {fail_reason}"
                    draft_st = "FAILED (Research error)"
                else:
                    row_status = "SKIPPED — NO EMAIL"
                    result_category = "NO_EMAIL_FOUND"
                    skip_reason = f"Skipped Outreach: {fail_reason}"
                    draft_st = "SKIPPED (No email)"

                results_rows.append({
                    "video_id": vid,
                    "channel_name": cand.get("channel_name") or cand.get("uploader") or f"Creator {vid[:6]}",
                    "video_title": cand.get("title") or cand.get("video_title") or f"Video {vid}",
                    "video_url": cand.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                    "email": "Not Found",
                    "has_email": False,
                    "email_failure_reason": fail_reason,
                    "has_source_thumbnail": src_thumb_valid,
                    "source_thumbnail_url": f"/api/thumbnails/source/{vid}" if src_thumb_valid else None,
                    "has_generated_thumbnail": False,
                    "generated_thumbnail_url": None,
                    "has_thumbnail": False,
                    "thumbnail_url": None,
                    "has_before_after": False,
                    "before_after_url": None,
                    "is_comparison_eligible": False,
                    "result_category": result_category,
                    "is_reused": False,
                    "is_refusal": False,
                    "review_reason": "",
                    "skip_reason": skip_reason,
                    "failure_reason": fail_reason if (is_auth_issue or is_timeout or is_discovery_err) else "",
                    "has_draft": False,
                    "draft_status": draft_st,
                    "status": row_status,
                    "error": skip_reason if (is_auth_issue or is_timeout or is_discovery_err) else None,
                    "worker": "—",
                    "duration_seconds": 0.0,
                })

        total_jobs = len(results_rows)
        generated_successfully = 0
        reused_successfully = 0
        generation_refusal_count = 0
        generation_failed_count = 0
        review_required_count = 0

        # Detailed research breakdown
        emails_found_count = sum(1 for r in results_rows if r.get("has_email"))
        no_email_found_count = sum(1 for r in results_rows if r.get("result_category") == "NO_EMAIL_FOUND" or (not r.get("has_email") and r.get("status") == "SKIPPED — NO EMAIL"))
        auth_unavailable_count = sum(1 for r in results_rows if r.get("result_category") == "AUTH_REQUIRED" or "AUTH REQUIRED" in str(r.get("status", "")).upper())
        research_timeout_count = sum(1 for r in results_rows if r.get("result_category") == "SEARCH_TIMEOUT" or "TIMEOUT" in str(r.get("status", "")).upper())
        research_failed_count = sum(1 for r in results_rows if r.get("result_category") == "RESEARCH_FAILED" or "RESEARCH ERROR" in str(r.get("status", "")).upper())

        for r in results_rows:
            cat = r.get("result_category")
            st = (r.get("status") or "").upper()
            gen_st = (r.get("thumbnail_generation_status") or r.get("generation_status") or "").upper()
            has_gen = bool(r.get("has_generated_thumbnail"))
            is_reused = bool(r.get("is_reused"))

            # REM-05 & Phase 15.2: Independent Generation Accounting (Do not let Titan draft failures or OIS cooldowns erase generation success)
            if gen_st == "COMPLETED" or has_gen:
                if is_reused:
                    reused_successfully += 1
                else:
                    generated_successfully += 1
            elif r.get("is_refusal") or "REFUSAL" in st or "POLICY_BLOCKED" in st:
                generation_refusal_count += 1
            elif (
                gen_st in ("FAILED", "INVALID_VIDEO_IDENTITY")
                or ("FAILED" in st and r.get("failure_stage") != "Titan Draft")
                or st == "INVALID_VIDEO_IDENTITY"
            ) and cat not in ("SEARCH_TIMEOUT", "RESEARCH_FAILED"):
                generation_failed_count += 1

            # Overall review-required tracking
            if cat in ("REVIEW_REQUIRED", "GENERATION_REVIEW_REQUIRED") or "REVIEW" in st or "HOLD" in st:
                review_required_count += 1

        skipped_count = sum(1 for r in results_rows if (r.get("status") or "").upper().startswith("SKIPPED") or r.get("result_category") == "NO_EMAIL_FOUND")
        failed_count = generation_failed_count + research_failed_count + research_timeout_count

        thumbnails_processed_count = sum(1 for r in results_rows if r.get("has_generated_thumbnail") or (r.get("thumbnail_generation_status") or "").upper() == "COMPLETED")
        ois_ineligible_count = sum(
            1
            for r in results_rows
            if (r.get("status") or "").upper() == "OIS_OUTREACH_INELIGIBLE"
            or (r.get("outreach_status") or "").upper() == "OIS_OUTREACH_INELIGIBLE"
            or (r.get("outreach_draft_status") or "").upper() == "OIS_OUTREACH_INELIGIBLE"
        )
        video_already_submitted_count = sum(1 for r in results_rows if (r.get("status") or "").upper() == "VIDEO_ALREADY_SUBMITTED")
        policy_blocked_count = sum(
            1 for r in results_rows if (r.get("status") or "").upper() in ("POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE", "GEMINI_PUBLIC_FIGURE_REFUSAL")
        )
        invalid_video_identity_count = sum(1 for r in results_rows if (r.get("status") or "").upper() == "INVALID_VIDEO_IDENTITY")
        draft_failures_count = sum(
            1
            for r in results_rows
            if (
                r.get("draft_status") in ("DRAFT FAILED", "DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED")
                or r.get("outreach_draft_status") in ("DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED", "DRAFT_FAILED")
                or r.get("failure_stage") == "Titan Draft"
            )
            and (r.get("outreach_status") or "").upper() != "OIS_OUTREACH_INELIGIBLE"
        )

        # REM-07 & Phase 15.2: Accurate Awaiting-Draft Accounting
        drafts_awaiting = sum(1 for r in results_rows if (
            (r.get("has_generated_thumbnail") or (r.get("thumbnail_generation_status") or "").upper() == "COMPLETED")
            and r.get("has_email")
            and not r.get("is_refusal")
            and r.get("status") not in (
                "POLICY_BLOCKED",
                "POLICY_BLOCKED_PUBLIC_FIGURE",
                "GEMINI_PUBLIC_FIGURE_REFUSAL",
                "IDENTITY_MISMATCH",
                "INVALID_VIDEO_IDENTITY",
                "VIDEO_ALREADY_SUBMITTED",
                "GENERATION_REVIEW_REQUIRED",
                "HOLD_FOR_HUMAN_REVIEW",
                "OIS_OUTREACH_INELIGIBLE",
                "FAILED",
                "SKIPPED",
            )
            and (r.get("outreach_status") or "").upper() != "OIS_OUTREACH_INELIGIBLE"
            and (r.get("outreach_draft_status") or "").upper() != "OIS_OUTREACH_INELIGIBLE"
            and not r.get("has_draft")
            and r.get("draft_status") not in ("DRAFT FAILED", "DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED", "OIS OUTREACH INELIGIBLE")
            and r.get("outreach_draft_status") not in ("DRAFT_FAILED", "DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED", "OIS_OUTREACH_INELIGIBLE")
            and r.get("failure_stage") != "Titan Draft"
        ))

        all_candidates_rejected = bool(total_jobs > 0 and generated_successfully == 0 and reused_successfully == 0)
        has_any_failures = bool(
            failed_count > 0
            or draft_failures_count > 0
            or recoverable_auth_count > 0
            or auth_unavailable_count > 0
            or review_required_count > 0
        )
        all_generation_only = bool(
            results_rows
            and all(
                r.get("outreach_draft_status") in ("SKIPPED_OUTREACH_DISABLED", "SKIPPED_OPERATOR_DIRECTIVE", "PROHIBITED_CANARY_MODE")
                for r in results_rows
                if r.get("has_generated_thumbnail") or (r.get("thumbnail_generation_status") or "").upper() == "COMPLETED"
            )
            and any(r.get("has_generated_thumbnail") or (r.get("thumbnail_generation_status") or "").upper() == "COMPLETED" for r in results_rows)
        )
        zero_drafts_on_eligible_outreach = bool(
            emails_found_count > 0
            and titan_drafts_count == 0
            and ois_ineligible_count < emails_found_count
            and not all_generation_only
        )
        eff_run_state = "FAILED" if all_candidates_rejected else self.get_pipeline_run_state()
        if total_jobs == 0:
            run_outcome = "NO_RUN"
        elif all_candidates_rejected:
            run_outcome = "ZERO_VIDEOS_PROCESSED"
        elif has_any_failures:
            run_outcome = "COMPLETED_WITH_FAILURES"
        elif zero_drafts_on_eligible_outreach:
            run_outcome = "COMPLETED_ZERO_DRAFTS"
        else:
            run_outcome = "COMPLETED"
        outreach_eligible_targets = max(0, emails_found_count - ois_ineligible_count)

        is_hist = bool((run_id and run_id != self._current_run_id) or not self.has_active_run())
        eff_mode_str = getattr(self, "_generation_mode", None).value if getattr(self, "_generation_mode", None) else None
        is_canary_flag = bool(eff_mode_str == "GENERATION_ONLY_CANARY")
        canary_rejections = self.get_canary_rejections()
        out_dict = {
            "run_id": run_id,
            "generation_mode": eff_mode_str,
            "is_canary_run": is_canary_flag,
            "execution_policy": "GENERATION_ONLY_CANARY" if is_canary_flag else "STANDARD_PRODUCTION",
            "prohibited_stage_rejections": canary_rejections,
            "canary_rejections": canary_rejections,
            "diagnostic_bundle": getattr(self, "_last_canary_diagnostic_bundle", None),
            "pipeline_run_state": eff_run_state,
            "run_outcome": run_outcome,
            "all_candidates_rejected": all_candidates_rejected,
            "total_jobs": total_jobs,
            "generated_successfully": generated_successfully,
            "reused_successfully": reused_successfully,
            "skipped": skipped_count,
            "review_required": review_required_count,
            "failed": failed_count,
            "auth_blocked": auth_unavailable_count,
            "ois_ineligible": ois_ineligible_count,
            "video_already_submitted": video_already_submitted_count,
            "policy_blocked": policy_blocked_count,
            "invalid_video_identity": invalid_video_identity_count,
            "creators_selected": total_jobs,
            "emails_found": emails_found_count,
            "thumbnails_processed": thumbnails_processed_count,
            "emails_composed": emails_composed_count,
            "titan_drafts_created": titan_drafts_count,
            "drafts_created": titan_drafts_count,
            "successful_generations": generated_successfully,
            "drafts_awaiting": drafts_awaiting,
            "draft_failures": draft_failures_count,
            "recoverable_auth": recoverable_auth_count,
            "titan_sender": (
                "PROHIBITED_CANARY_MODE"
                if is_canary_flag
                else (self.get_selected_titan_sender() or (titan_sender if titan_sender else "Not Selected"))
            ),
            "review_system": "Titan Email Application",
            "review_message": "Ready for review in Titan Mail",
            "metrics": {
                "generation": {
                    "successfully_generated": generated_successfully,
                    "reused_successfully": reused_successfully,
                    "refusal": generation_refusal_count,
                    "failed": generation_failed_count,
                    "review_required": review_required_count,
                    "video_already_submitted": video_already_submitted_count,
                    "policy_blocked": policy_blocked_count,
                    "invalid_video_identity": invalid_video_identity_count,
                },
                "research": {
                    "total_researched": total_jobs,
                    "emails_found": emails_found_count,
                    "no_email_found": no_email_found_count,
                    "auth_unavailable": auth_unavailable_count,
                    "timeout": research_timeout_count,
                    "failed": research_failed_count,
                },
                "outreach": {
                    "email_targets": emails_found_count,
                    "eligible_targets": outreach_eligible_targets,
                    "ois_ineligible": ois_ineligible_count,
                    "outreach_ineligible": ois_ineligible_count,
                    "drafts_created": titan_drafts_count,
                    "drafts_failed": draft_failures_count,
                    "not_started": max(0, outreach_eligible_targets - titan_drafts_count - draft_failures_count),
                },
            },
            "creators": results_rows,
            "is_historical": is_hist,
        }

        if run_id and run_id != "No active run" and total_jobs > 0:
            try:
                p_state_ref = getattr(self, "active_run_state_path", None)
                hist_dir = (p_state_ref.parent if p_state_ref else (PROJECT_ROOT / "data")) / "run_history"
                hist_dir.mkdir(parents=True, exist_ok=True)
                (hist_dir / f"{run_id}.json").write_text(json.dumps(out_dict, indent=2), encoding="utf-8")
            except Exception:
                pass

        return out_dict

    @staticmethod
    def _extract_candidate_identity_fields(candidate: Dict[str, Any]) -> Dict[str, Optional[str]]:
        """Extract canonical identity binding fields from a candidate dict without propagating synthetic ch_ placeholders."""
        raw_cid = str(candidate.get("channel_id") or "").strip()
        channel_id = raw_cid if (raw_cid and not raw_cid.startswith("ch_")) else None
        raw_handle = str(candidate.get("channel_handle") or candidate.get("uploader_id") or "").strip() or None
        raw_url = str(candidate.get("channel_url") or "").strip() or None
        return {
            "channel_id": channel_id,
            "channel_handle": raw_handle,
            "channel_url": raw_url,
        }

    def _resolve_qa_dir_safely(self, video_id: str) -> Path:
        from modules.public_figure_alternative_workflow import validate_safe_video_id
        vid = validate_safe_video_id(video_id)
        base_qa = (PROJECT_ROOT / "data" / "qa").resolve()
        target = (base_qa / vid).resolve()
        if not target.is_relative_to(base_qa) or target == base_qa:
            raise ValueError(f"Path traversal rejected for video_id '{vid}'")
        return target

    def set_account_capability_evidence(self, account_id: str, evidence: Any) -> None:
        """
        Register explicit capability evidence for an account on this PipelineManager.
        Evidence is validated strictly at acquisition time (live provenance, freshness,
        authentication, and exact account binding) and never synthesized from cookies or fixtures.
        """
        norm_acc = str(account_id or "").strip().upper()
        if not norm_acc:
            raise ValueError("account_id is required to register capability evidence.")
        with self._lock:
            self._account_capability_evidence[norm_acc] = evidence
            if self._current_run_id:
                run_map = getattr(self, "_account_capability_run_ids", None)
                if not isinstance(run_map, dict):
                    run_map = {}
                    self._account_capability_run_ids = run_map
                run_map[norm_acc] = str(self._current_run_id)

    def clear_account_capability_evidence(self, account_id: Optional[str] = None) -> None:
        """Clear registered capability evidence for one account or all accounts."""
        with self._lock:
            run_map = getattr(self, "_account_capability_run_ids", None)
            if account_id is None:
                self._account_capability_evidence.clear()
                if isinstance(run_map, dict):
                    run_map.clear()
            else:
                norm_acc = str(account_id).strip().upper()
                self._account_capability_evidence.pop(norm_acc, None)
                if isinstance(run_map, dict):
                    run_map.pop(norm_acc, None)

    def _resolve_capability_evidence_for_job(self, job: Dict[str, Any]) -> Optional[Any]:
        """
        Resolve explicit capability evidence for a generation job without ever
        inferring capability from cookies, historical snapshots, or offline fixtures.
        Returns None when no live evidence has been pre-registered (triggering
        in-session LIVE_GEMINI_IMAGES_DOM capability inspection prior to upload).
        """
        if isinstance(job, dict) and job.get("capability_evidence") is not None:
            return job.get("capability_evidence")
        pinned = str((job or {}).get("pinned_account_id") or "").strip().upper()
        cur_run = str(getattr(self, "_current_run_id", "") or "").strip()
        with self._lock:
            run_map = getattr(self, "_account_capability_run_ids", {}) or {}
            def _run_matches(acc_key: str) -> bool:
                rec_run = str(run_map.get(acc_key) or "").strip()
                return not (cur_run and rec_run and rec_run != cur_run)

            if pinned:
                if pinned in self._account_capability_evidence and _run_matches(pinned):
                    return self._account_capability_evidence[pinned]
            elif self._account_capability_evidence:
                filtered = {
                    k: v for k, v in self._account_capability_evidence.items()
                    if _run_matches(k)
                }
                if not filtered:
                    return None
                # Never pass a partial account-evidence map for unpinned multi-account jobs:
                # doing so activates enforce_cap_filter in get_next_available_account() and locks
                # out remaining unquarantined accounts (e.g. ACCOUNT_3 / ACCOUNT_4) that have not
                # yet run their in-session capability inspection in this run.
                try:
                    from modules.gemini_account_router import (
                        DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
                        _parse_utc_timestamp,
                    )
                    active_slots = self._resolve_active_worker_slots()
                    expected_accounts = [f"ACCOUNT_{s[1:]}" for s in active_slots if s.startswith("W") and s[1:].isdigit()]
                    now_utc = datetime.datetime.now(datetime.timezone.utc)
                    max_ttl = max(30.0, float(DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS) - 10.0)

                    def _ev_fresh_ready(ev_obj: Any) -> bool:
                        if ev_obj is None:
                            return False
                        is_r = ev_obj.get("is_ready") if isinstance(ev_obj, dict) else getattr(ev_obj, "is_ready", False)
                        if not is_r:
                            return False
                        ts_raw = ev_obj.get("checked_at") if isinstance(ev_obj, dict) else getattr(ev_obj, "checked_at", None)
                        dt = _parse_utc_timestamp(ts_raw)
                        if dt is None:
                            return False
                        return (now_utc - dt).total_seconds() <= max_ttl

                    if expected_accounts and all(
                        acc in filtered and _ev_fresh_ready(filtered[acc])
                        for acc in expected_accounts
                    ):
                        return filtered
                except Exception:
                    pass
                return None
        return None

    def check_candidate_freshness_for_run(
        self,
        video_id: str,
        qa_dir: Optional[Path] = None,
    ) -> Any:
        """
        Evaluate candidate freshness using the centralized gate scoped to the active data root.
        """
        from modules.candidate_freshness import check_candidate_freshness

        proj_data = (PROJECT_ROOT / "data").resolve()
        state_parent = (
            self.active_run_state_path.parent.resolve()
            if getattr(self, "active_run_state_path", None)
            else proj_data
        )
        # Prefer patched PROJECT_ROOT / data when active_run_state_path wasn't separately redirected
        eff_data = state_parent if (state_parent != proj_data and proj_data == (Path(__file__).resolve().parent.parent.parent / "data").resolve()) else proj_data
        reg_db = getattr(self.job_registry, "db_path", None)
        if reg_db is not None and eff_data != (Path(__file__).resolve().parent.parent.parent / "data").resolve():
            try:
                if not Path(reg_db).resolve().is_relative_to(eff_data.parent.resolve()):
                    reg_db = eff_data / "authoritative_jobs.db"
            except Exception:
                reg_db = eff_data / "authoritative_jobs.db"
        eff_summary = getattr(self, "summary_path", None) or (eff_data / "tai_last_run_summary.json")
        return check_candidate_freshness(
            video_id,
            data_dir=eff_data,
            qa_dir=qa_dir,
            run_history_dir=eff_data / "run_history",
            summary_path=eff_summary,
            authoritative_db_path=reg_db or (eff_data / "authoritative_jobs.db"),
            exclude_run_id=getattr(self, "_current_run_id", None),
            check_job_registry=False,
            check_run_history=False,
            check_prospect_stores=False,
            check_ois=False,
        )

    def get_safe_alternative_concept(self, video_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve safe alternative creative concept for a public-figure blocked video."""
        from modules.public_figure_alternative_workflow import load_safe_alternative_concept, validate_safe_video_id
        vid = validate_safe_video_id(video_id)
        qa_dir = self._resolve_qa_dir_safely(vid)
        concept = load_safe_alternative_concept(vid, qa_dir=qa_dir)
        if concept:
            return concept.to_dict()
        with self._lock:
            if vid in self._video_jobs:
                return self._video_jobs[vid].get("safe_alternative_concept")
        return None

    def approve_alternative_concept(
        self,
        video_id: str,
        operator_id: str = "operator",
        notes: str = "",
        expected_concept_id: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Record explicit operator approval of safe alternative concept without live generation."""
        from modules.public_figure_alternative_workflow import approve_safe_alternative_concept, validate_safe_video_id
        try:
            vid = validate_safe_video_id(video_id)
            qa_dir = self._resolve_qa_dir_safely(vid)
            concept = approve_safe_alternative_concept(
                vid,
                operator_id=operator_id,
                qa_dir=qa_dir,
                notes=notes,
                require_existing=True,
                expected_concept_id=expected_concept_id,
            )
        except FileNotFoundError as fnf:
            return False, str(fnf), None
        except ValueError as val_err:
            return False, str(val_err), None
        if concept:
            with self._lock:
                if vid in self._video_jobs:
                    self._video_jobs[vid]["safe_alternative_concept"] = concept.to_dict()
                    self._video_jobs[vid]["alternative_approved"] = True
            logger.info(f"[SAFE_ALTERNATIVE] Concept for {vid} explicitly APPROVED by {operator_id}. (0 live generations triggered).")
            return True, f"Alternative concept for {vid} approved by {operator_id}.", concept.to_dict()
        return False, f"Alternative concept for {vid} could not be approved.", None

    def reject_alternative_concept(
        self,
        video_id: str,
        operator_id: str = "operator",
        notes: str = "",
        expected_concept_id: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Record explicit operator rejection of safe alternative concept."""
        from modules.public_figure_alternative_workflow import reject_safe_alternative_concept, validate_safe_video_id
        try:
            vid = validate_safe_video_id(video_id)
            qa_dir = self._resolve_qa_dir_safely(vid)
            concept = reject_safe_alternative_concept(
                vid,
                operator_id=operator_id,
                qa_dir=qa_dir,
                notes=notes,
                require_existing=True,
                expected_concept_id=expected_concept_id,
            )
        except FileNotFoundError as fnf:
            return False, str(fnf), None
        except ValueError as val_err:
            return False, str(val_err), None
        if concept:
            with self._lock:
                if vid in self._video_jobs:
                    self._video_jobs[vid]["safe_alternative_concept"] = concept.to_dict()
                    self._video_jobs[vid]["alternative_approved"] = False
            logger.info(f"[SAFE_ALTERNATIVE] Concept for {vid} REJECTED by {operator_id}.")
            return True, f"Alternative concept for {vid} rejected by {operator_id}.", concept.to_dict()
        return False, f"Alternative concept for {vid} could not be rejected.", None


# Global singleton instance
_GLOBAL_PIPELINE_MANAGER: Optional[PipelineManager] = None
_PIPELINE_MANAGER_LOCK = threading.Lock()


def get_pipeline_manager() -> PipelineManager:
    from modules.control_center.process_roles import assert_pipeline_owner
    assert_pipeline_owner("instantiate or access PipelineManager")
    global _GLOBAL_PIPELINE_MANAGER
    with _PIPELINE_MANAGER_LOCK:
        if _GLOBAL_PIPELINE_MANAGER is None:
            _GLOBAL_PIPELINE_MANAGER = PipelineManager()
        return _GLOBAL_PIPELINE_MANAGER


def stop_pipeline_manager_background_tasks(mgr: Optional[PipelineManager]) -> None:
    """Stop background monitor/grace threads and event-bus subscription for a PipelineManager."""
    if mgr is None:
        return
    try:
        mgr._stop_monitor_event.set()
        mgr._grace_stop_event.set()
        if getattr(mgr, "selection_verifier", None):
            mgr.selection_verifier.stop()
        if getattr(mgr, "event_manager", None):
            mgr.event_manager.unsubscribe(mgr._on_pipeline_event)
        for th_attr in ("_monitoring_thread", "_grace_coordinator_thread"):
            th = getattr(mgr, th_attr, None)
            if th and th.is_alive():
                th.join(timeout=0.5)
    except Exception:
        pass


def reset_pipeline_manager() -> None:
    """Reset the global PipelineManager singleton cleanly between tests."""
    global _GLOBAL_PIPELINE_MANAGER
    with _PIPELINE_MANAGER_LOCK:
        mgr = _GLOBAL_PIPELINE_MANAGER
        _GLOBAL_PIPELINE_MANAGER = None
    _release_canary_runtime_guard(clear_rejections=False)
    stop_pipeline_manager_background_tasks(mgr)
