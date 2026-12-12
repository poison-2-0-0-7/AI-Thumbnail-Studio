"""
modules/runtime_cleanup.py
===========================

Phase 5.8.36 & Phase 10 — Authoritative Startup Cleanup & Storage Lifecycle Manager.

Guarantees:
1. Unique Run-ID isolation for every pipeline execution.
2. Safe background startup detection and cleanup of abandoned/stale run residues.
3. Strict 10-point hard protection rules (browser profiles, worker accounts, credentials,
   databases, creators.csv, active runs, review results, and pending Titan drafts).
4. Pruning of unbounded dead-PID process logs in `logs/` with safe retention.
5. Accurate lifecycle reconciliation for crashed/abandoned runs (status set to INTERRUPTED/ABANDONED,
   manifest and diagnostic history strictly preserved, never falsely marked COMPLETED).
6. Cross-process and cross-thread lock synchronization preventing concurrent cleanup runs.
7. Path traversal and symlink escape rejection.
8. Idempotent and fail-safe: failures never crash Control Center startup.
9. Structured observability reporting persisted to JSON and JSONL.
"""

from __future__ import annotations

import atexit
import datetime
import json
import os
import secrets
import shutil
import signal
import sqlite3
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

import psutil
from loguru import logger

# Base Project Paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RUNTIME_DIR = DATA_DIR / "runtime"
RUNS_DIR = RUNTIME_DIR / "runs"
GENERATED_THUMBNAILS_DIR = DATA_DIR / "generated_thumbnails"
QA_DIR = DATA_DIR / "qa"
EXTRACTED_ASSETS_DIR = DATA_DIR / "extracted_assets"
PROMPT_PACKAGES_DIR = DATA_DIR / "prompt_packages"
SOURCE_CACHE_DIR = DATA_DIR / "cache" / "thumbnails"
LOGS_DIR = PROJECT_ROOT / "logs"
CLEANUP_REPORTS_DIR = RUNTIME_DIR / "cleanup_reports"
CLEANUP_LOCK_FILE = RUNTIME_DIR / "cleanup.lock"

# Approved Cleanup Roots (Files outside these roots are NEVER touched)
APPROVED_CLEANUP_ROOTS = [
    LOGS_DIR,
    RUNS_DIR,
    DATA_DIR,
]


def format_size(size_bytes: int) -> str:
    """Format bytes to human-readable size string."""
    if size_bytes >= 1024**3:
        return f"{size_bytes / (1024**3):.2f} GB"
    elif size_bytes >= 1024**2:
        return f"{size_bytes / (1024**2):.2f} MB"
    elif size_bytes >= 1024:
        return f"{size_bytes / 1024:.2f} KB"
    else:
        return f"{size_bytes} B"


import threading as _manifest_threading

DEFAULT_FAILED_EVIDENCE_RETENTION_DAYS = 7
_MANIFEST_FILE_LOCK = _manifest_threading.RLock()


def _parse_iso_to_epoch(ts_val: Optional[str]) -> Optional[float]:
    """Parse an ISO-8601 timestamp string to UTC epoch seconds, or return None."""
    if not ts_val or not isinstance(ts_val, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(ts_val.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _atomic_write_json_file(
    target_path: Path,
    payload: Dict[str, Any],
    keep_backup: bool = False,
) -> None:
    """
    Atomically write JSON payload using write + flush + os.fsync + os.replace.
    When keep_backup=True and target_path already contains valid JSON, preserves
    the prior valid copy in `<target>.bak` before replacing target_path.
    """
    target_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2)
    with _MANIFEST_FILE_LOCK:
        if keep_backup and target_path.exists():
            try:
                existing_txt = target_path.read_text(encoding="utf-8")
                parsed_existing = json.loads(existing_txt)
                if isinstance(parsed_existing, dict) and parsed_existing.get("run_id"):
                    bak_path = target_path.parent / f"{target_path.name}.bak"
                    bak_tmp = target_path.parent / f"{target_path.name}.bak.{os.getpid()}.{threading.get_ident()}.tmp"
                    try:
                        with open(bak_tmp, "w", encoding="utf-8") as bf:
                            bf.write(existing_txt)
                            bf.flush()
                            os.fsync(bf.fileno())
                        os.replace(bak_tmp, bak_path)
                    finally:
                        if bak_tmp.exists():
                            bak_tmp.unlink(missing_ok=True)
            except Exception:
                # Never overwrite a good .bak with a corrupted current file
                pass

        tmp_file = target_path.parent / f"{target_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                f.write(serialized)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_file, target_path)
        finally:
            if tmp_file.exists():
                try:
                    tmp_file.unlink(missing_ok=True)
                except Exception:
                    pass


@dataclass
class RunManifest:
    """Crash-safe metadata manifest for a pipeline execution run."""
    run_id: str
    pid: int
    start_time: str
    status: str  # STARTING, RUNNING, COMPLETED, FAILED, INTERRUPTED, ABANDONED
    command: str = ""
    titan_sender_account_id: Optional[str] = None
    titan_sender_email: Optional[str] = None
    active_video_ids: List[str] = field(default_factory=list)
    completed_video_ids: List[str] = field(default_factory=list)
    failed_video_ids: List[str] = field(default_factory=list)
    last_heartbeat: str = field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat())
    last_error: Optional[str] = None
    workflow_state: str = ""
    generation_mode: Optional[str] = None
    start_time_utc: Optional[str] = None
    end_time_utc: Optional[str] = None
    job_ids: List[str] = field(default_factory=list)
    review_required_video_ids: List[str] = field(default_factory=list)
    skipped_video_ids: List[str] = field(default_factory=list)
    worker_assignments: Dict[str, Any] = field(default_factory=dict)
    stage_transitions: List[Dict[str, Any]] = field(default_factory=list)
    artifact_references: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    missing_evidence: List[str] = field(default_factory=list)
    is_canary_run: bool = False
    execution_policy: Optional[str] = None
    prohibited_stage_rejections: List[Dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any], default_run_id: str = "") -> "RunManifest":
        gen_mode = data.get("generation_mode")
        is_canary = bool(data.get("is_canary_run")) or (str(gen_mode or "").strip().upper() == "GENERATION_ONLY_CANARY")
        return cls(
            run_id=str(data.get("run_id") or default_run_id or ""),
            pid=int(data.get("pid") or 0),
            start_time=str(data.get("start_time") or data.get("start_time_utc") or ""),
            status=str(data.get("status") or "INTERRUPTED"),
            command=str(data.get("command") or ""),
            titan_sender_account_id=data.get("titan_sender_account_id"),
            titan_sender_email=data.get("titan_sender_email"),
            active_video_ids=list(data.get("active_video_ids") or []),
            completed_video_ids=list(data.get("completed_video_ids") or []),
            failed_video_ids=list(data.get("failed_video_ids") or []),
            last_heartbeat=str(data.get("last_heartbeat") or datetime.datetime.now(datetime.timezone.utc).isoformat()),
            last_error=data.get("last_error"),
            workflow_state=str(data.get("workflow_state") or ""),
            generation_mode=gen_mode,
            start_time_utc=data.get("start_time_utc"),
            end_time_utc=data.get("end_time_utc"),
            job_ids=list(data.get("job_ids") or []),
            review_required_video_ids=list(data.get("review_required_video_ids") or []),
            skipped_video_ids=list(data.get("skipped_video_ids") or []),
            worker_assignments=dict(data.get("worker_assignments") or {}),
            stage_transitions=list(data.get("stage_transitions") or []),
            artifact_references=dict(data.get("artifact_references") or {}),
            missing_evidence=list(data.get("missing_evidence") or []),
            is_canary_run=is_canary,
            execution_policy=data.get("execution_policy") or ("GENERATION_ONLY_CANARY" if is_canary else None),
            prohibited_stage_rejections=list(data.get("prohibited_stage_rejections") or []),
        )

    def save(self, run_dir: Path) -> None:
        """Persist manifest atomically with flush, fsync, and backup retention."""
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest_file = run_dir / "manifest.json"
        self.last_heartbeat = datetime.datetime.now(datetime.timezone.utc).isoformat()
        try:
            _atomic_write_json_file(manifest_file, asdict(self), keep_backup=True)
        except Exception as exc:
            logger.debug(f"[RUNTIME_CLEANUP] Failed to write manifest: {exc}")


def load_or_recover_run_manifest(run_dir: Path) -> Tuple[Optional[RunManifest], Dict[str, Any]]:
    """
    Load manifest.json (or recover safely from interrupted update artifacts without
    ever silently reconstructing or fabricating unpersisted execution events).
    Handles:
    - Clean manifest.json with leftover corrupt .tmp -> cleans stale .tmp, notes recovery.
    - Corrupt/truncated manifest.json with valid manifest.json.bak -> restores from .bak and records missing_evidence.
    - Missing/corrupt manifest.json with valid complete .tmp -> promotes valid .tmp and records missing_evidence.
    - Unrecoverable corrupt manifest without valid backup -> returns INTERRUPTED placeholder with explicit missing_evidence.
    """
    recovery_info: Dict[str, Any] = {
        "recovered": False,
        "recovery_source": None,
        "cleaned_tmp_files": [],
        "missing_evidence": [],
    }
    manifest_file = run_dir / "manifest.json"
    legacy_file = run_dir / "run_manifest.json"
    bak_file = run_dir / "manifest.json.bak"
    tmp_candidates: List[Path] = []
    if run_dir.exists() and run_dir.is_dir():
        for p in sorted(run_dir.glob("manifest*.tmp"), key=lambda x: x.stat().st_mtime if x.exists() else 0.0, reverse=True):
            if p.is_file():
                tmp_candidates.append(p)

    def _try_parse(p: Path) -> Optional[Dict[str, Any]]:
        if not p.exists() or not p.is_file():
            return None
        try:
            txt = p.read_text(encoding="utf-8").strip()
            if not txt:
                return None
            obj = json.loads(txt)
            if isinstance(obj, dict) and (obj.get("run_id") or obj.get("status") or "pid" in obj):
                return obj
        except Exception:
            return None
        return None

    with _MANIFEST_FILE_LOCK:
        primary_data = _try_parse(manifest_file)
        if primary_data is not None:
            manifest = RunManifest.from_dict(primary_data, default_run_id=run_dir.name)
            # Clean any leftover interrupted .tmp files while preserving valid manifest.json
            if tmp_candidates:
                for tp in tmp_candidates:
                    recovery_info["cleaned_tmp_files"].append(tp.name)
                    try:
                        tp.unlink(missing_ok=True)
                    except Exception:
                        pass
                note = f"Recovered from interrupted temporary manifest update ({', '.join(recovery_info['cleaned_tmp_files'])}); preserved valid manifest.json."
                recovery_info["recovered"] = True
                recovery_info["recovery_source"] = "primary_with_stale_tmp_cleaned"
                recovery_info["missing_evidence"].append(note)
                if note not in manifest.missing_evidence:
                    manifest.missing_evidence.append(note)
                    manifest.save(run_dir)
            return manifest, recovery_info

        # Check legacy filename run_manifest.json if manifest.json wasn't present/valid
        legacy_data = _try_parse(legacy_file)
        if legacy_data is not None and not manifest_file.exists():
            return RunManifest.from_dict(legacy_data, default_run_id=run_dir.name), recovery_info

        # Primary manifest.json missing or corrupted -> attempt backup recovery
        corrupt_present = manifest_file.exists()
        if corrupt_present:
            try:
                corrupt_bak = run_dir / f"manifest.json.corrupt_{int(time.time())}"
                shutil.copy2(manifest_file, corrupt_bak)
            except Exception:
                pass

        bak_data = _try_parse(bak_file)
        if bak_data is not None:
            manifest = RunManifest.from_dict(bak_data, default_run_id=run_dir.name)
            note = "Recovered manifest.json from backup after interrupted update; unpersisted events were not reconstructed."
            recovery_info["recovered"] = True
            recovery_info["recovery_source"] = "manifest.json.bak"
            recovery_info["missing_evidence"].append(note)
            if note not in manifest.missing_evidence:
                manifest.missing_evidence.append(note)
            for tp in tmp_candidates:
                recovery_info["cleaned_tmp_files"].append(tp.name)
                try:
                    tp.unlink(missing_ok=True)
                except Exception:
                    pass
            manifest.save(run_dir)
            return manifest, recovery_info

        # Next check complete valid .tmp file (e.g. crash right before os.replace)
        for tp in tmp_candidates:
            tmp_data = _try_parse(tp)
            if tmp_data is not None:
                manifest = RunManifest.from_dict(tmp_data, default_run_id=run_dir.name)
                note = f"Promoted complete temporary manifest {tp.name} after interrupted write; unpersisted subsequent events not reconstructed."
                recovery_info["recovered"] = True
                recovery_info["recovery_source"] = tp.name
                recovery_info["missing_evidence"].append(note)
                if note not in manifest.missing_evidence:
                    manifest.missing_evidence.append(note)
                for other_tp in tmp_candidates:
                    recovery_info["cleaned_tmp_files"].append(other_tp.name)
                    try:
                        other_tp.unlink(missing_ok=True)
                    except Exception:
                        pass
                manifest.save(run_dir)
                return manifest, recovery_info

        # Neither manifest.json nor .bak nor any .tmp is valid
        if corrupt_present or tmp_candidates or bak_file.exists():
            note = "Manifest update was interrupted and file is corrupted/unreadable; missing execution events were not reconstructed or fabricated."
            recovery_info["recovered"] = False
            recovery_info["recovery_source"] = "unrecoverable_corrupt"
            recovery_info["missing_evidence"].append(note)
            placeholder = RunManifest(
                run_id=run_dir.name,
                pid=0,
                start_time="",
                status="INTERRUPTED",
                last_error=note,
                missing_evidence=[note],
            )
            return placeholder, recovery_info

        return None, recovery_info


class RunContext:
    """Manages lifecycle and isolated working directories for a single pipeline run."""

    def __init__(
        self,
        run_id: Optional[str] = None,
        command: str = "",
        execution_mode: Optional[str] = None,
    ) -> None:
        if not run_id:
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
            rand_suffix = secrets.token_hex(4)
            run_id = f"run_{ts}_{rand_suffix}"

        self.run_id: str = run_id
        self.pid: int = os.getpid()
        self.run_dir: Path = RUNS_DIR / self.run_id
        self.ephemeral_dir: Path = self.run_dir / "ephemeral"
        self.titan_sender_account_id: Optional[str] = None
        self.titan_sender_email: Optional[str] = None
        eff_mode = str(execution_mode).strip().upper() if execution_mode else None
        is_canary = bool(eff_mode == "GENERATION_ONLY_CANARY")
        self.manifest: RunManifest = RunManifest(
            run_id=self.run_id,
            pid=self.pid,
            start_time=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            status="STARTING",
            command=command,
            generation_mode=eff_mode,
            is_canary_run=is_canary,
            execution_policy="GENERATION_ONLY_CANARY" if is_canary else "STANDARD_PRODUCTION",
        )
        self._is_active: bool = False

    def set_titan_sender(self, account_id: str, email: str) -> None:
        """Record run-level selected Titan sender account."""
        self.titan_sender_account_id = account_id
        self.titan_sender_email = email
        self.manifest.titan_sender_account_id = account_id
        self.manifest.titan_sender_email = email
        if self._is_active:
            self.manifest.save(self.run_dir)

    def start(self, video_ids: Optional[List[str]] = None) -> None:
        """Initialize run context and register manifest."""
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.ephemeral_dir.mkdir(parents=True, exist_ok=True)
        self.manifest.status = "RUNNING"
        if video_ids:
            self.manifest.active_video_ids = list(video_ids)
        self.manifest.save(self.run_dir)
        self._is_active = True
        logger.info(f"[RUNTIME_CONTEXT] Initialized isolated run_id={self.run_id} (pid={self.pid})")

    def record_creator_success(self, video_id: str) -> None:
        """Update creator status in run manifest."""
        if video_id not in self.manifest.completed_video_ids:
            self.manifest.completed_video_ids.append(video_id)
        if video_id in self.manifest.active_video_ids:
            self.manifest.active_video_ids.remove(video_id)
        self.manifest.save(self.run_dir)

    def record_creator_failure(self, video_id: str) -> None:
        """Update creator failure in run manifest."""
        if video_id not in self.manifest.failed_video_ids:
            self.manifest.failed_video_ids.append(video_id)
        if video_id in self.manifest.active_video_ids:
            self.manifest.active_video_ids.remove(video_id)
        self.manifest.save(self.run_dir)

    def finish(self, status: str = "COMPLETED") -> None:
        """Mark run as completed or failed and perform normal run cleanup."""
        self.manifest.status = status
        self.manifest.save(self.run_dir)
        self._is_active = False
        self._cleanup_ephemeral()
        logger.info(f"[RUNTIME_CONTEXT] Run finished with status={status} for run_id={self.run_id}")

    @property
    def is_active(self) -> bool:
        """Indicate whether this run is currently actively running."""
        return bool(self._is_active)

    def _cleanup_ephemeral(self) -> None:
        """Clean ephemeral intermediate working files for this run."""
        try:
            if self.ephemeral_dir.exists():
                shutil.rmtree(self.ephemeral_dir, ignore_errors=True)
        except Exception as exc:
            logger.debug(f"[RUNTIME_CONTEXT] Ephemeral cleanup note: {exc}")


_GLOBAL_RUN_CONTEXT: Optional[RunContext] = None


def get_global_run_context() -> Optional[RunContext]:
    """Retrieve active global RunContext instance if initialized."""
    return _GLOBAL_RUN_CONTEXT


def reset_global_run_context() -> None:
    """Reset active global RunContext instance (used across runs and tests)."""
    global _GLOBAL_RUN_CONTEXT
    _GLOBAL_RUN_CONTEXT = None


def initialize_run_context(
    run_id: Optional[str] = None,
    command: str = "",
    execution_mode: Optional[str] = None,
) -> RunContext:
    """Create, register, and start the global RunContext."""
    global _GLOBAL_RUN_CONTEXT
    ctx = RunContext(run_id=run_id, command=command, execution_mode=execution_mode)
    ctx.start()
    _GLOBAL_RUN_CONTEXT = ctx
    return ctx


def is_process_alive(pid: int) -> bool:
    """Determine whether a given OS PID is currently active."""
    if pid <= 0:
        return False
    try:
        return psutil.pid_exists(pid)
    except Exception:
        return False


def is_tai_process_alive(pid: int, expected_command: Optional[str] = None) -> bool:
    """
    Robust process liveness check accounting for Windows PID reuse, zombie state,
    and process ownership.
    """
    if pid <= 0:
        return False
    try:
        if not psutil.pid_exists(pid):
            return False
        proc = psutil.Process(pid)
        if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
            return False
        # Process must be a relevant executable (python, chrome, msedge, pytest)
        pname = proc.name().lower()
        if not any(x in pname for x in ["python", "chrome", "msedge", "pytest"]):
            return False
        if expected_command:
            try:
                cmdline = " ".join(proc.cmdline())
                cmd_tokens = [t for t in expected_command.split() if not t.startswith("-")][:2]
                if cmd_tokens and not any(tok.lower() in cmdline.lower() for tok in cmd_tokens):
                    return False
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                pass
        return True
    except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
        return False


def promote_artifact_safely(temp_path: Path, destination_path: Path) -> bool:
    """
    Atomically promotes an artifact from a temporary working path to its retained
    destination. Ensures the temporary copy is cleaned only after successful promotion.
    """
    if not temp_path.exists():
        logger.error(f"[STORAGE_PROMOTION] Temporary artifact does not exist: {temp_path}")
        return False
    try:
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        # Check size / validity before promoting
        if temp_path.stat().st_size == 0:
            logger.warning(f"[STORAGE_PROMOTION] Temporary artifact is 0 bytes: {temp_path}")
            return False
        shutil.copy2(temp_path, destination_path)
        temp_path.unlink(missing_ok=True)
        logger.debug(f"[STORAGE_PROMOTION] Safely promoted {temp_path.name} -> {destination_path}")
        return True
    except Exception as exc:
        logger.error(f"[STORAGE_PROMOTION] Failed to promote artifact: {exc}")
        return False


# =========================================================================
# Phase 2 & 5: Authoritative Artifact Protection Registry
# =========================================================================

class ArtifactProtectionRegistry:
    """
    Enforces Phase 5 Hard Protection Rules and checks authoritative database,
    active run, unresolved submission ledger, and failed-job retention state.
    Guarantees that browser profiles, worker accounts, credentials, databases,
    active runs, incomplete-run diagnostics, unresolved REVIEW_REQUIRED ledgers,
    original/generated thumbnail artifacts, and failed-job evidence within retention
    are never deleted.
    """

    def __init__(
        self,
        root_dir: Path = PROJECT_ROOT,
        data_dir: Optional[Path] = None,
        failed_evidence_retention_days: int = DEFAULT_FAILED_EVIDENCE_RETENTION_DAYS,
    ) -> None:
        self.root_dir = root_dir.resolve()
        self.data_dir = (data_dir or (self.root_dir / "data")).resolve()
        self.failed_evidence_retention_days = max(0, int(failed_evidence_retention_days))
        self.protected_paths: Set[Path] = set()
        self.protected_run_ids: Set[str] = set()
        self.active_run_ids: Set[str] = set()
        self.protected_video_ids: Set[str] = set()
        self.unresolved_review_video_ids: Set[str] = set()
        self._build_registry()

    def _protect_video_evidence(self, vid: str) -> None:
        clean_vid = str(vid or "").strip()
        if not clean_vid:
            return
        self.protected_video_ids.add(clean_vid)
        for p in (
            self.data_dir / "qa" / clean_vid,
            self.data_dir / "metadata" / f"{clean_vid}.json",
        ):
            self.protected_paths.add(p.resolve())
        thumb_dir = self.data_dir / "thumbnails"
        if thumb_dir.exists():
            for tf in thumb_dir.glob(f"{clean_vid}*"):
                self.protected_paths.add(tf.resolve())
        gen_dir = self.data_dir / "generated_thumbnails"
        if gen_dir.exists():
            for gf in gen_dir.glob(f"{clean_vid}*"):
                self.protected_paths.add(gf.resolve())
        debug_dir = self.data_dir / "debug" / "p5_engine"
        if debug_dir.exists():
            for df in debug_dir.glob(f"{clean_vid}*"):
                self.protected_paths.add(df.resolve())

    def _is_within_failed_retention(self, ts_str: Optional[str] = None, file_path: Optional[Path] = None) -> bool:
        if self.failed_evidence_retention_days <= 0:
            return False
        cutoff = time.time() - (self.failed_evidence_retention_days * 86400.0)
        ep = _parse_iso_to_epoch(ts_str)
        if ep is not None:
            return ep >= cutoff
        if file_path is not None and file_path.exists():
            try:
                return file_path.stat().st_mtime >= cutoff
            except Exception:
                return True
        return True

    def _build_registry(self) -> None:
        # 1. Base persistent directories (strict allowlist + creator/generated artifacts & diagnostics)
        static_roots = [
            self.data_dir / "browser_profiles",
            self.data_dir / "control_center_profile",
            self.data_dir / "youtube_accounts",
            self.data_dir / "browser_profile",
            self.data_dir / "credentials",
            self.data_dir / "assets",
            self.data_dir / "thumbnails",
            self.data_dir / "generated_thumbnails",
            self.data_dir / "metadata",
            self.data_dir / "prompt_packages",
            self.data_dir / "run_history",
            self.data_dir / "cache",
            self.data_dir / "runtime" / "exports",
            self.root_dir / "assets",
            self.root_dir / "models",
            self.root_dir / ".git",
            self.root_dir / "modules",
            self.root_dir / "tests",
            self.root_dir / "scripts",
            self.root_dir / "docs",
            self.root_dir / "dist",
        ]
        for p in static_roots:
            if p.exists():
                self.protected_paths.add(p.resolve())

        # 2. Key configuration, state, and database files
        static_files = [
            self.data_dir / "creators.csv",
            self.data_dir / "worker_portal.db",
            self.data_dir / "tai_active_run_state.json",
            self.data_dir / "tai_last_run_summary.json",
            self.root_dir / "worker_portal.db",
            self.root_dir / ".env",
            self.root_dir / ".env.example",
            self.root_dir / "requirements.txt",
            self.root_dir / "pytest.ini",
            self.data_dir / "runtime" / "production_audit.jsonl",
            self.data_dir / "runtime" / "batch_state.json",
        ]
        for f in static_files:
            if f.exists():
                self.protected_paths.add(f.resolve())

        # 3. Active run state snapshot (Control Center PipelineManager runs)
        active_state_path = self.data_dir / "tai_active_run_state.json"
        if active_state_path.exists():
            try:
                st_data = json.loads(active_state_path.read_text(encoding="utf-8"))
                if isinstance(st_data, dict):
                    rid = str(st_data.get("run_id") or "").strip()
                    wf_state = str(st_data.get("workflow_state") or "").upper()
                    is_active_or_incomplete = wf_state in (
                        "STARTING",
                        "RUNNING",
                        "PAUSED",
                        "SELECTION_ACTIVE",
                        "EMAIL_RESEARCH_RUNNING",
                        "OUTREACH_INITIALIZATION_PENDING",
                        "OUTREACH_PIPELINE",
                        "GENERATION_RUNNING",
                        "RECOVERABLE",
                        "INTERRUPTED",
                    )
                    if rid:
                        self.protected_run_ids.add(rid)
                        run_dir = self.data_dir / "runtime" / "runs" / rid
                        if is_active_or_incomplete:
                            self.active_run_ids.add(rid)
                            self.protected_paths.add(run_dir.resolve())
                            # Protect in-flight atomic save temp file for active run state
                            self.protected_paths.add((self.data_dir / "tai_active_run_state.tmp").resolve())
                    for vid, job_info in (st_data.get("video_jobs") or {}).items():
                        if isinstance(job_info, dict):
                            jst = str(job_info.get("status") or "").upper()
                            if (
                                is_active_or_incomplete
                                or jst in ("RUNNING", "QUEUED", "REVIEW_REQUIRED", "GENERATION_REVIEW_REQUIRED", "POLICY_BLOCKED_PUBLIC_FIGURE")
                                or (jst == "FAILED" and self._is_within_failed_retention(st_data.get("updated_at"), active_state_path))
                            ):
                                self._protect_video_evidence(str(vid))
            except Exception as exc:
                logger.debug(f"[PROTECTION_REGISTRY] Note scanning tai_active_run_state.json: {exc}")

        # 4. Unresolved REVIEW_REQUIRED / in-flight / policy-blocked submission ledgers in data/qa/*
        qa_root = self.data_dir / "qa"
        if qa_root.exists():
            try:
                for ledger_p in qa_root.glob("*/gemini_submission_record.json"):
                    try:
                        ldata = json.loads(ledger_p.read_text(encoding="utf-8"))
                        if not isinstance(ldata, dict):
                            continue
                        st = str(ldata.get("state") or "").upper()
                        vid = str(ldata.get("video_id") or ledger_p.parent.name).strip()
                        if st in (
                            "REVIEW_REQUIRED",
                            "SUBMISSION_INTENT",
                            "SUBMITTED",
                            "GENERATION_COMPLETED",
                            "DOWNLOADED",
                            "POLICY_BLOCKED_PUBLIC_FIGURE",
                        ) or bool(ldata.get("is_policy_blocked")):
                            self.unresolved_review_video_ids.add(vid)
                            self._protect_video_evidence(vid)
                            self.protected_paths.add(ledger_p.parent.resolve())
                            self.protected_paths.add(ledger_p.resolve())
                    except Exception:
                        # Unreadable/corrupted ledger must NEVER be deleted
                        self.protected_paths.add(ledger_p.parent.resolve())
                        self.protected_paths.add(ledger_p.resolve())
            except Exception as exc:
                logger.debug(f"[PROTECTION_REGISTRY] Note scanning QA submission ledgers: {exc}")

        # 5. Runtime runs manifests (active runs, incomplete diagnostics, and failed-job retention)
        runs_root = self.data_dir / "runtime" / "runs"
        if runs_root.exists():
            try:
                for run_p in runs_root.iterdir():
                    if not run_p.is_dir():
                        continue
                    manifest_obj, _ = load_or_recover_run_manifest(run_p)
                    for fname in ("manifest.json", "manifest.json.bak", "run_manifest.json"):
                        fpath = run_p / fname
                        if fpath.exists():
                            self.protected_paths.add(fpath.resolve())
                    if manifest_obj is None:
                        continue
                    rid = manifest_obj.run_id or run_p.name
                    st_up = str(manifest_obj.status or "").upper()
                    live_pid = is_tai_process_alive(manifest_obj.pid, expected_command=manifest_obj.command) if manifest_obj.pid else False
                    if live_pid or st_up in ("STARTING", "RUNNING", "PAUSED") and rid in self.active_run_ids:
                        self.active_run_ids.add(rid)
                        self.protected_run_ids.add(rid)
                        self.protected_paths.add(run_p.resolve())
                        for vid in manifest_obj.active_video_ids + manifest_obj.job_ids:
                            self._protect_video_evidence(vid)
                    if st_up in ("INTERRUPTED", "ABANDONED", "STARTING", "RUNNING", "PAUSED", "INCOMPLETE", "RECOVERABLE"):
                        self.protected_run_ids.add(rid)
                        for vid in manifest_obj.active_video_ids + manifest_obj.review_required_video_ids:
                            self._protect_video_evidence(vid)
                    for vid in manifest_obj.review_required_video_ids:
                        self.unresolved_review_video_ids.add(vid)
                        self._protect_video_evidence(vid)
                    # Retain failed-job evidence and canary run evidence until configured retention expires
                    ref_ts = manifest_obj.end_time_utc or manifest_obj.last_heartbeat or manifest_obj.start_time_utc or manifest_obj.start_time
                    manifest_file = run_p / "manifest.json"
                    is_canary_manifest = bool(
                        manifest_obj.is_canary_run
                        or str(manifest_obj.generation_mode or "").strip().upper() == "GENERATION_ONLY_CANARY"
                    )
                    if (st_up == "FAILED" or manifest_obj.failed_video_ids or is_canary_manifest) and self._is_within_failed_retention(ref_ts, manifest_file):
                        self.protected_run_ids.add(rid)
                        self.protected_paths.add(run_p.resolve())
                        for vid in manifest_obj.failed_video_ids + (manifest_obj.job_ids if is_canary_manifest else []):
                            self._protect_video_evidence(vid)
            except Exception as exc:
                logger.debug(f"[PROTECTION_REGISTRY] Note scanning runtime runs: {exc}")

        # 6. Run history records (retain failed-job evidence until retention expires)
        hist_dir = self.data_dir / "run_history"
        if hist_dir.exists():
            try:
                for hp in hist_dir.glob("*.json"):
                    try:
                        hdata = json.loads(hp.read_text(encoding="utf-8"))
                        if not isinstance(hdata, dict):
                            continue
                        rid = str(hdata.get("run_id") or hp.stem).strip()
                        ref_ts = hdata.get("run_completed_at") or hdata.get("completed_at") or hdata.get("generated_at")
                        has_fail_or_review = False
                        for crow in (hdata.get("creators") or []):
                            if not isinstance(crow, dict):
                                continue
                            cst = str(crow.get("status") or "").upper()
                            vid = str(crow.get("video_id") or "").strip()
                            if not vid:
                                continue
                            if "REVIEW" in cst or "POLICY_BLOCKED" in cst:
                                self._protect_video_evidence(vid)
                                has_fail_or_review = True
                            elif cst in ("FAILED", "ERROR", "GENERATION_FAILED") and self._is_within_failed_retention(ref_ts, hp):
                                self._protect_video_evidence(vid)
                                has_fail_or_review = True
                        if has_fail_or_review and self._is_within_failed_retention(ref_ts, hp):
                            self.protected_run_ids.add(rid)
                    except Exception:
                        pass
            except Exception as exc:
                logger.debug(f"[PROTECTION_REGISTRY] Note scanning run_history: {exc}")

        # 7. Artifacts registered in worker_portal.db (jobs, review thumbnails, drafts)
        wp_db = self.data_dir / "worker_portal.db"
        if wp_db.exists():
            try:
                conn = sqlite3.connect(str(wp_db))
                cursor = conn.cursor()
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='artifacts';")
                if cursor.fetchone():
                    cursor.execute("SELECT relative_path FROM artifacts")
                    for row in cursor.fetchall():
                        if row[0]:
                            self.protected_paths.add((self.root_dir / row[0]).resolve())
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='jobs';")
                if cursor.fetchone():
                    cursor.execute("SELECT video_id FROM jobs")
                    for row in cursor.fetchall():
                        vid = row[0]
                        if vid:
                            self.protected_paths.add((self.data_dir / "generated_thumbnails" / f"{vid}.png").resolve())
                            self.protected_paths.add((self.data_dir / "thumbnails" / f"{vid}.jpg").resolve())
                            self.protected_paths.add((self.data_dir / "qa" / vid).resolve())
                conn.close()
            except Exception as exc:
                logger.debug(f"[PROTECTION_REGISTRY] Note scanning worker_portal.db: {exc}")

    def is_protected(self, path: Path) -> Tuple[bool, str]:
        """
        Check if path is protected under Hard Protection Rules.
        Returns (is_protected: bool, reason: str).
        """
        try:
            resolved = path.resolve()
        except Exception as exc:
            return True, f"Failed to resolve path safely: {exc}"

        # Direct file or directory match
        if resolved in self.protected_paths:
            return True, "Directly registered in protected paths"

        # Check if path is inside any protected parent directory
        for prot in self.protected_paths:
            if prot in resolved.parents:
                return True, f"Child of protected root: {prot.name}"

        # Protect all browser profile directories unconditionally
        if "browser_profiles" in resolved.parts or "control_center_profile" in resolved.parts or "youtube_accounts" in resolved.parts:
            return True, "Browser profile protection rule"

        return False, "Not protected"


def is_path_persistent_protected(path: Path) -> bool:
    """Global helper for persistent protection."""
    registry = ArtifactProtectionRegistry()
    is_prot, _ = registry.is_protected(path)
    return is_prot


def is_safe_cleanup_target(target_path: Path, approved_roots: Optional[List[Path]] = None) -> Tuple[bool, str]:
    """
    Strictly verifies that target_path is within approved cleanup roots,
    is not a symlink, and does not escape via directory traversal.
    """
    roots = approved_roots or APPROVED_CLEANUP_ROOTS
    try:
        # Prohibit symlinks
        if target_path.is_symlink():
            return False, "Symlinks are prohibited"

        resolved = target_path.resolve()

        # Must reside within one of the approved roots
        in_approved_root = False
        for root in roots:
            root_resolved = root.resolve()
            if resolved == root_resolved or root_resolved in resolved.parents:
                in_approved_root = True
                break

        if not in_approved_root:
            return False, "Path is outside approved cleanup roots"

        return True, "OK"
    except Exception as exc:
        return False, f"Path validation error: {exc}"


# =========================================================================
# Phase 3 & 4: Concurrency Lock & Cleanup Manager
# =========================================================================

class CleanupLock:
    """
    Cross-process and cross-thread lock preventing concurrent cleanup sweeps.
    Accounts for crashed processes by checking lock-holder PID liveness.
    """

    def __init__(self, lock_file: Path = CLEANUP_LOCK_FILE) -> None:
        self.lock_file = lock_file
        self._acquired = False

    def acquire(self, timeout_sec: float = 2.0) -> bool:
        start_time = time.time()
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        my_pid = os.getpid()

        while time.time() - start_time <= timeout_sec:
            try:
                # Use exclusive file creation
                fd = os.open(str(self.lock_file), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                payload = json.dumps({"pid": my_pid, "timestamp": datetime.datetime.now().isoformat()})
                os.write(fd, payload.encode("utf-8"))
                os.close(fd)
                self._acquired = True
                return True
            except FileExistsError:
                # Lock exists; check if holder is still alive
                try:
                    content = self.lock_file.read_text(encoding="utf-8")
                    data = json.loads(content)
                    holder_pid = data.get("pid", 0)
                    if not is_tai_process_alive(holder_pid):
                        # Stale lock from crashed process: break lock
                        self.lock_file.unlink(missing_ok=True)
                        continue
                except Exception:
                    pass
                time.sleep(0.1)
            except Exception:
                time.sleep(0.1)

        return False

    def release(self) -> None:
        if self._acquired:
            try:
                if self.lock_file.exists():
                    self.lock_file.unlink(missing_ok=True)
            except Exception:
                pass
            self._acquired = False

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()


@dataclass
class CleanupReport:
    """Structured report documenting the execution and outcome of a cleanup sweep."""
    cleanup_run_id: str
    startup_timestamp: str
    duration_seconds: float = 0.0
    dry_run: bool = False
    directories_inspected: List[str] = field(default_factory=list)
    candidate_files_discovered: int = 0
    files_actually_removed: int = 0
    bytes_reclaimed: int = 0
    bytes_reclaimed_fmt: str = "0 B"
    files_retained_protected: int = 0
    files_skipped_uncertain: int = 0
    abandoned_runs_reconciled: int = 0
    active_run_detected: bool = False
    errors: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)

    def save(self, reports_dir: Path = CLEANUP_REPORTS_DIR) -> None:
        """Persist structured report to latest JSON and history JSONL."""
        try:
            reports_dir.mkdir(parents=True, exist_ok=True)
            latest_file = reports_dir / "latest_cleanup_report.json"
            history_file = reports_dir / "cleanup_history.jsonl"

            data = asdict(self)
            latest_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

            with open(history_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(data) + "\n")
        except Exception as exc:
            logger.debug(f"[CLEANUP_REPORT] Failed to save report: {exc}")


class StorageCleanupManager:
    """
    Authoritative storage cleanup manager implementing Phases 1 through 7
    with retention guarantees for active runs, unresolved REVIEW_REQUIRED ledgers,
    incomplete-run diagnostics, creator/generated artifacts, and failed-job evidence.
    """

    def __init__(
        self,
        root_dir: Path = PROJECT_ROOT,
        data_dir: Optional[Path] = None,
        logs_dir: Optional[Path] = None,
        dry_run: bool = False,
        failed_evidence_retention_days: int = DEFAULT_FAILED_EVIDENCE_RETENTION_DAYS,
    ) -> None:
        self.root_dir = root_dir.resolve()
        self.data_dir = (data_dir or (self.root_dir / "data")).resolve()
        self.runtime_dir = (self.data_dir / "runtime").resolve()
        self.runs_dir = (self.runtime_dir / "runs").resolve()
        self.logs_dir = (logs_dir or (self.root_dir / "logs")).resolve()
        self.dry_run = dry_run
        env_ret = os.environ.get("TAI_FAILED_EVIDENCE_RETENTION_DAYS")
        eff_ret = int(env_ret) if (env_ret is not None and env_ret.strip().isdigit()) else int(failed_evidence_retention_days)
        self.failed_evidence_retention_days = max(0, eff_ret)
        self.protection_registry = ArtifactProtectionRegistry(
            root_dir=self.root_dir,
            data_dir=self.data_dir,
            failed_evidence_retention_days=self.failed_evidence_retention_days,
        )
        self.alive_pids = set(psutil.pids())

    def run_cleanup(
        self,
        max_log_age_days: int = 3,
        max_retained_logs: int = 100,
        approved_roots: Optional[List[Path]] = None,
        failed_evidence_retention_days: Optional[int] = None,
    ) -> CleanupReport:
        """
        Execute safe, idempotent cleanup sweep.
        """
        if failed_evidence_retention_days is not None:
            self.failed_evidence_retention_days = max(0, int(failed_evidence_retention_days))
        self.protection_registry = ArtifactProtectionRegistry(
            root_dir=self.root_dir,
            data_dir=self.data_dir,
            failed_evidence_retention_days=self.failed_evidence_retention_days,
        )
        self.alive_pids = set(psutil.pids())

        t0 = time.time()
        run_id = f"cleanup_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
        now_iso = datetime.datetime.now().isoformat()

        report = CleanupReport(
            cleanup_run_id=run_id,
            startup_timestamp=now_iso,
            dry_run=self.dry_run,
            directories_inspected=[
                str(self.logs_dir),
                str(self.runs_dir),
                str(self.data_dir),
            ]
        )

        app_roots = approved_roots or [self.logs_dir, self.runs_dir, self.data_dir]
        lock_file = self.runtime_dir / "cleanup.lock"
        lock = CleanupLock(lock_file)

        if not lock.acquire(timeout_sec=2.0):
            report.errors.append("Could not acquire cleanup lock; concurrent cleanup active or serialized.")
            logger.info("[STARTUP_CLEANUP] Another cleanup task is active; skipping sweep.")
            return report

        try:
            # 1. Reconcile crashed & abandoned runs in runs_dir (Phase 4)
            self._reconcile_runs(report)

            # 2. Prune old dead-PID process logs in logs_dir (Phase 1 & 6)
            self._prune_logs(report, max_log_age_days, max_retained_logs, app_roots)

            # 3. Clean stale temporary files & expired scratch residue in data_dir
            self._clean_temporary_artifacts(report, app_roots)

            # 4. Finalize metrics
            report.duration_seconds = round(time.time() - t0, 3)
            report.bytes_reclaimed_fmt = format_size(report.bytes_reclaimed)
            report.save(self.runtime_dir / "cleanup_reports")
            logger.info(
                f"[STARTUP_CLEANUP] Completed sweep (dry_run={self.dry_run}): "
                f"reclaimed={report.bytes_reclaimed_fmt}, removed={report.files_actually_removed}, "
                f"reconciled_runs={report.abandoned_runs_reconciled}, protected={report.files_retained_protected}"
            )
        except Exception as exc:
            report.errors.append(f"Unexpected cleanup exception: {exc}")
            logger.error(f"[STARTUP_CLEANUP] Exception during cleanup sweep: {exc}")
        finally:
            lock.release()

        return report

    def _reconcile_runs(self, report: CleanupReport) -> None:
        """
        Inspect persisted run state. Recover any interrupted manifest updates cleanly,
        mark crashed dead-PID runs as INTERRUPTED atomically, and preserve active runs,
        history, incomplete-run diagnostic records, REVIEW_REQUIRED evidence, and
        failed-job evidence within retention.
        """
        if not self.runs_dir.exists():
            return

        for run_p in self.runs_dir.iterdir():
            if not run_p.is_dir():
                continue
            manifest_p = run_p / "manifest.json"
            if not manifest_p.exists() and not (run_p / "manifest.json.bak").exists() and not (run_p / "run_manifest.json").exists():
                continue

            try:
                manifest_obj, rec_info = load_or_recover_run_manifest(run_p)
                if manifest_obj is None:
                    continue
                pid = manifest_obj.pid
                cmd = manifest_obj.command
                status = str(manifest_obj.status or "").upper()
                rid = manifest_obj.run_id or run_p.name

                is_live_run = (
                    is_tai_process_alive(pid, expected_command=cmd)
                    or rid in self.protection_registry.active_run_ids
                )
                if is_live_run:
                    report.active_run_detected = True
                    report.files_retained_protected += 1
                    continue

                # Process is dead
                if status in ("RUNNING", "STARTING"):
                    # Transition to INTERRUPTED (Never COMPLETED) atomically
                    manifest_obj.status = "INTERRUPTED"
                    manifest_obj.last_error = manifest_obj.last_error or "Process terminated unexpectedly (reconciled by startup cleanup)"
                    if not self.dry_run:
                        manifest_obj.save(run_p)
                    report.abandoned_runs_reconciled += 1

                # Retain ephemeral/evidence if protected (active run, unresolved REVIEW_REQUIRED, or within failed-job retention)
                run_prot, _ = self.protection_registry.is_protected(run_p)
                if run_prot or any(v in self.protection_registry.unresolved_review_video_ids for v in (manifest_obj.job_ids + manifest_obj.active_video_ids + manifest_obj.failed_video_ids + manifest_obj.review_required_video_ids)):
                    report.files_retained_protected += 1
                    continue

                # Clean disposable ephemeral working directory inside unprotected dead run
                eph_dir = run_p / "ephemeral"
                if eph_dir.exists():
                    for item in eph_dir.iterdir():
                        is_prot, _ = self.protection_registry.is_protected(item)
                        if is_prot:
                            report.files_retained_protected += 1
                            continue
                        sz = item.stat().st_size if item.is_file() else sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                        report.candidate_files_discovered += 1
                        if not self.dry_run:
                            try:
                                if item.is_file():
                                    item.unlink()
                                else:
                                    shutil.rmtree(item, ignore_errors=True)
                                report.files_actually_removed += 1
                                report.bytes_reclaimed += sz
                            except Exception as e:
                                report.errors.append(f"Failed to remove ephemeral item {item.name}: {e}")
                        else:
                            report.bytes_reclaimed += sz
            except Exception as exc:
                report.errors.append(f"Failed to reconcile run {run_p.name}: {exc}")

    def _prune_logs(
        self,
        report: CleanupReport,
        max_age_days: int,
        max_retained_logs: int,
        approved_roots: List[Path],
    ) -> None:
        """
        Safely prune dead-PID logs while preserving active process logs, failed-run
        diagnostic logs within failed_evidence_retention_days, and the most recent
        diagnostic files.
        """
        if not self.logs_dir.exists():
            return

        all_logs = []
        for f in self.logs_dir.iterdir():
            if f.is_file() and f.name.endswith(".log"):
                try:
                    st = f.stat()
                    all_logs.append((f, st.st_size, st.st_mtime))
                except Exception:
                    pass

        # Sort by mtime descending (most recent first)
        all_logs.sort(key=lambda x: x[2], reverse=True)
        cutoff_time = (datetime.datetime.now() - datetime.timedelta(days=max_age_days)).timestamp()
        failed_cutoff = (
            datetime.datetime.now() - datetime.timedelta(days=self.failed_evidence_retention_days)
        ).timestamp()

        for idx, (fpath, sz, mtime) in enumerate(all_logs):
            # 1. Protection check: active PID logs
            is_active_pid_log = False
            if "_pid" in fpath.name:
                try:
                    pid_str = fpath.name.split("_pid")[1].split(".")[0].split("_")[0]
                    pid = int(pid_str)
                    if pid in self.alive_pids:
                        is_active_pid_log = True
                except Exception:
                    pass

            if is_active_pid_log:
                report.files_retained_protected += 1
                continue

            # 2. Protect logs associated with protected/failed runs within retention window
            if self.protection_registry.protected_run_ids and mtime >= failed_cutoff:
                try:
                    # Check filename or quick header/tail match for protected run IDs
                    fname_match = any(rid in fpath.name for rid in self.protection_registry.protected_run_ids)
                    if fname_match:
                        report.files_retained_protected += 1
                        continue
                except Exception:
                    pass

            # 3. Retain top recent logs for debugging
            if idx < max_retained_logs and mtime >= cutoff_time:
                report.files_retained_protected += 1
                continue

            # 4. Path safety check
            safe_target, reason = is_safe_cleanup_target(fpath, approved_roots)
            if not safe_target:
                report.files_skipped_uncertain += 1
                continue

            # 5. Protection registry check
            is_prot, _ = self.protection_registry.is_protected(fpath)
            if is_prot:
                report.files_retained_protected += 1
                continue

            # Candidate for deletion
            report.candidate_files_discovered += 1
            if not self.dry_run:
                try:
                    fpath.unlink()
                    report.files_actually_removed += 1
                    report.bytes_reclaimed += sz
                except PermissionError:
                    # File currently held open by another process
                    report.files_skipped_uncertain += 1
                except Exception as exc:
                    report.errors.append(f"Failed to delete {fpath.name}: {exc}")
            else:
                report.bytes_reclaimed += sz

    def _clean_temporary_artifacts(self, report: CleanupReport, approved_roots: List[Path]) -> None:
        """
        Clean stale lock files, unreferenced .tmp files, debug screenshots outside retention,
        and verified test scratch folders in data_dir while strictly enforcing protection rules.
        """
        # 1. Stale temporary files in data/
        if self.data_dir.exists():
            for f in self.data_dir.glob("*.tmp"):
                is_prot, _ = self.protection_registry.is_protected(f)
                if is_prot:
                    report.files_retained_protected += 1
                    continue
                self._remove_single_file(f, report, approved_roots)
            for f in self.data_dir.glob("ACCOUNT_*_screen.png"):
                self._remove_single_file(f, report, approved_roots)
            for f in self.data_dir.glob("*.lock"):
                if f.name in ("cleanup.lock", ".tai_instance.lock"):
                    continue
                # If lock file contains dead PID or is 0 bytes, clean it
                try:
                    holder_pid = 0
                    if f.stat().st_size > 0:
                        content = f.read_text(encoding="utf-8")
                        data = json.loads(content)
                        holder_pid = data.get("owner_pid") or data.get("pid", 0)
                    if holder_pid == 0 or holder_pid not in self.alive_pids:
                        self._remove_single_file(f, report, approved_roots)
                except Exception:
                    self._remove_single_file(f, report, approved_roots)

        # 2. Expired debug snapshots in data/debug/p5_engine (only past failed_evidence_retention_days and unprotected)
        p5_debug_dir = self.data_dir / "debug" / "p5_engine"
        if p5_debug_dir.exists() and p5_debug_dir.is_dir():
            cutoff = time.time() - (self.failed_evidence_retention_days * 86400.0)
            for df in p5_debug_dir.iterdir():
                if not df.is_file():
                    continue
                is_prot, _ = self.protection_registry.is_protected(df)
                if is_prot:
                    report.files_retained_protected += 1
                    continue
                try:
                    if df.stat().st_mtime < cutoff:
                        self._remove_single_file(df, report, approved_roots)
                    else:
                        report.files_retained_protected += 1
                except Exception:
                    pass

        # 3. Verified disposable test scratch folders in data/ (strictly excluding browser profiles)
        test_scratch_dirs = [
            self.data_dir / "test_scratch_profile",
            self.data_dir / "test_scratch_guardian",
            self.data_dir / "test_run_e2e",
            self.root_dir / "tmp_progress_bot_real_test",
            self.root_dir / "temp_bench",
        ]
        for td in test_scratch_dirs:
            if td.exists():
                safe_target, _ = is_safe_cleanup_target(td, approved_roots)
                is_prot, _ = self.protection_registry.is_protected(td)
                if safe_target and not is_prot:
                    sz = sum(fp.stat().st_size for fp in td.rglob("*") if fp.is_file())
                    file_cnt = sum(1 for fp in td.rglob("*") if fp.is_file())
                    report.candidate_files_discovered += file_cnt
                    if not self.dry_run:
                        try:
                            shutil.rmtree(td, ignore_errors=True)
                            report.files_actually_removed += file_cnt
                            report.bytes_reclaimed += sz
                        except Exception as exc:
                            report.errors.append(f"Failed to remove test scratch dir {td.name}: {exc}")
                    else:
                        report.bytes_reclaimed += sz

    def _remove_single_file(self, fpath: Path, report: CleanupReport, approved_roots: List[Path]) -> None:
        """Safely removes a single file after all protection and safety verifications."""
        safe_target, _ = is_safe_cleanup_target(fpath, approved_roots)
        if not safe_target:
            report.files_skipped_uncertain += 1
            return
        is_prot, _ = self.protection_registry.is_protected(fpath)
        if is_prot:
            report.files_retained_protected += 1
            return
        try:
            sz = fpath.stat().st_size
            report.candidate_files_discovered += 1
            if not self.dry_run:
                fpath.unlink()
                report.files_actually_removed += 1
                report.bytes_reclaimed += sz
            else:
                report.bytes_reclaimed += sz
        except Exception as exc:
            report.errors.append(f"Failed to remove {fpath.name}: {exc}")


def startup_cleanup(clean_logs: bool = True, dry_run: bool = False) -> Dict[str, Any]:
    """
    Public entry point for startup cleanup.
    Maintains backward compatibility while executing the authoritative StorageCleanupManager.
    """
    mgr = StorageCleanupManager(dry_run=dry_run)
    report = mgr.run_cleanup()
    return {
        "abandoned_runs_cleaned": report.abandoned_runs_reconciled,
        "lock_files_removed": report.files_actually_removed,
        "debug_files_removed": report.files_actually_removed,
        "temporary_dirs_cleaned": 1 if report.files_actually_removed > 0 else 0,
        "bytes_reclaimed": report.bytes_reclaimed,
        "bytes_reclaimed_fmt": report.bytes_reclaimed_fmt,
        "report": asdict(report),
    }


def start_background_startup_cleanup() -> threading.Thread:
    """
    Spawns startup cleanup in a non-blocking daemon thread.
    Allows normal server startup to proceed without delay.
    """
    def _worker():
        try:
            mgr = StorageCleanupManager(dry_run=False)
            mgr.run_cleanup()
        except Exception as exc:
            logger.warning(f"[STARTUP_CLEANUP] Background execution note: {exc}")

    t = threading.Thread(target=_worker, daemon=True, name="TAI-StartupCleanup")
    t.start()
    return t


def reset_creator_ephemeral_artifacts(video_id: str) -> None:
    """
    Hard-reset and purge any stale generated artifacts from previous runs for a video ID.
    Guarantees that a rerun of the same video ID NEVER reuses an old black screen,
    old raw generation, old watermark removal cache, or old before/after composite.
    """
    if not video_id or not video_id.strip():
        return

    clean_vid = video_id.strip()

    # 1. Purge generated thumbnail attempt directories and final output
    vid_attempts_dir = GENERATED_THUMBNAILS_DIR / clean_vid
    if vid_attempts_dir.exists() and not is_path_persistent_protected(vid_attempts_dir):
        try:
            shutil.rmtree(vid_attempts_dir, ignore_errors=True)
            logger.debug(f"[ZERO_STALE_STATE] Purged stale attempt directory for video_id={clean_vid}")
        except Exception as exc:
            logger.debug(f"[ZERO_STALE_STATE] Note purging attempts dir: {exc}")

    final_thumb_path = GENERATED_THUMBNAILS_DIR / f"{clean_vid}.png"
    if final_thumb_path.exists() and not is_path_persistent_protected(final_thumb_path):
        try:
            final_thumb_path.unlink()
            logger.debug(f"[ZERO_STALE_STATE] Purged stale final thumbnail for video_id={clean_vid}")
        except Exception as exc:
            logger.debug(f"[ZERO_STALE_STATE] Note purging final thumbnail: {exc}")

    # 2. Purge stale QA composites and mockups
    qa_vid_dir = QA_DIR / clean_vid
    if qa_vid_dir.exists() and not is_path_persistent_protected(qa_vid_dir):
        try:
            shutil.rmtree(qa_vid_dir, ignore_errors=True)
            logger.debug(f"[ZERO_STALE_STATE] Purged stale QA directory for video_id={clean_vid}")
        except Exception as exc:
            logger.debug(f"[ZERO_STALE_STATE] Note purging QA dir: {exc}")

    # 3. Purge stale extracted asset manifests
    extracted_vid_dir = EXTRACTED_ASSETS_DIR / clean_vid
    if extracted_vid_dir.exists() and not is_path_persistent_protected(extracted_vid_dir):
        try:
            shutil.rmtree(extracted_vid_dir, ignore_errors=True)
            logger.debug(f"[ZERO_STALE_STATE] Purged stale extracted assets for video_id={clean_vid}")
        except Exception as exc:
            logger.debug(f"[ZERO_STALE_STATE] Note purging extracted assets: {exc}")


def cleanup_on_shutdown(status: str = "COMPLETED") -> None:
    """Graceful shutdown hook for normal completion, interrupt, or error."""
    global _GLOBAL_RUN_CONTEXT
    if _GLOBAL_RUN_CONTEXT and _GLOBAL_RUN_CONTEXT._is_active:
        try:
            _GLOBAL_RUN_CONTEXT.finish(status=status)
        except Exception as exc:
            logger.debug(f"[RUNTIME_CLEANUP] Shutdown hook error: {exc}")


def _signal_handler(signum, frame):
    """Signal handler for SIGINT (Ctrl+C) and SIGTERM."""
    logger.warning(f"[RUNTIME_CLEANUP] Interrupted via signal {signum}. Performing crash-safe cleanup...")
    cleanup_on_shutdown(status="INTERRUPTED")
    sys.exit(1)


# Register shutdown and signal hooks
try:
    atexit.register(cleanup_on_shutdown, status="COMPLETED")
    if hasattr(signal, "SIGINT"):
        signal.signal(signal.SIGINT, _signal_handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _signal_handler)
except Exception:
    pass
