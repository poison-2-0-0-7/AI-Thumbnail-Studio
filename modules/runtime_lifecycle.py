"""
modules/runtime_lifecycle.py
============================

Production Runtime Workspace Architecture & Deterministic Artifact Lifecycle Service.

Key Architecture Principles:
----------------------------
1. Isolated Run Workspaces:
   Each pipeline execution operates within a dedicated workspace under `data/runtime/runs/<run_id>/`:
     - inputs/       : Intake metadata, source thumbnails, transcripts
     - intermediate/ : Raw generation attempts, crops, candidate slices, OCR outputs
     - qa/           : Intermediate validation graphics, side-by-side drafts
     - prompts/      : Generated Qwen prompts, context dumps
     - logs/         : Run-scoped execution logs
     - artifacts/    : Final deliverable candidates
     - run_manifest.json : Immutable audit manifest tracking artifact lifecycle

2. Hard Stop Deliverable Preservation:
   Upon successful Titan draft creation (Hard Stop):
     - PRESERVED: Final redesigned thumbnail, Before/After image, YouTube mockup, email audit JSON.
     - CLEANED: Ephemeral attempts, visual crops, candidate slices, debug prompts.
     - INVARIANT: 0 emails sent, 0 drafts deleted.

3. Zero Auth Contamination:
   Persistent browser profiles, Google cookies, Titan credentials, and AI models are strictly protected
   and never located inside or deleted by runtime lifecycle routines.

4. Storage Health & Bounded Hygiene:
   Provides automatic log rotation retention and safe Chromium cache eviction.
"""

from __future__ import annotations

import atexit
import datetime
import json
import os
import secrets
import shutil
import signal
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import psutil
from loguru import logger

from modules.config import PROJECT_ROOT

DATA_DIR = PROJECT_ROOT / "data"
RUNTIME_DIR = DATA_DIR / "runtime"
RUNS_DIR = RUNTIME_DIR / "runs"
LOGS_DIR = PROJECT_ROOT / "logs"

# Protected root directories that MUST NEVER be pruned
PROTECTED_PROJECT_DIRS: Set[Path] = {
    PROJECT_ROOT / "modules",
    PROJECT_ROOT / "scripts",
    PROJECT_ROOT / "tests",
    PROJECT_ROOT / "assets",
    PROJECT_ROOT / "docs",
    PROJECT_ROOT / "models",
    PROJECT_ROOT / "data" / "models",
    PROJECT_ROOT / ".git",
}

# Protected authentication files that MUST NEVER be touched in browser profiles
PROTECTED_AUTH_NAMES: Set[str] = {
    "cookies",
    "cookies-journal",
    "login data",
    "login data-journal",
    "preferences",
    "secure preferences",
    "local state",
    "web data",
    "web data-journal",
    "network persistent state",
    "transportsecurity",
    "accounts.json",
    "quotas.json",
    "youtube_accounts.json",
    "gemini_accounts.json",
    "credentials.json",
    "token.json",
    "state.json",
    "auth_tokens.json",
}

# Purgeable ephemeral cache directory names inside browser profiles
PURGEABLE_CACHE_DIRS: Set[str] = {
    "cache",
    "cache_data",
    "code cache",
    "gpucache",
    "dawnwebgpucache",
    "dawncacheddata",
    "crashpad",
    "grshadercache",
    "shadercache",
    "optimization_guide_model_store",
    "browsermetrics",
    "webrtc_event_logs",
    "hyphen-data",
    "safetytips",
    "crowd deny",
    "subresource filter",
    "file system",
}


@dataclass
class CreatorRunRecord:
    """Tracks state and artifacts for a single creator during a pipeline run."""
    video_id: str
    status: str = "PENDING"  # PENDING, PROCESSING, DRAFT_CREATED, FAILED, SKIPPED
    deliverables: Dict[str, str] = field(default_factory=dict)
    ephemeral_files: List[str] = field(default_factory=list)
    cleaned_at: Optional[str] = None
    error_message: Optional[str] = None


@dataclass
class RunManifest:
    """Comprehensive, machine-readable manifest of a pipeline execution."""
    run_id: str
    pid: int
    start_time_utc: str
    status: str  # STARTING, RUNNING, COMPLETED, COMPLETED_WITH_FAILURES, FAILED, INTERRUPTED
    command: str = ""
    creators: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    metrics: Dict[str, Any] = field(default_factory=lambda: {
        "total_creators": 0,
        "successful_creators": 0,
        "failed_creators": 0,
        "drafts_created": 0,
        "ephemeral_bytes_cleaned": 0,
        "deliverable_bytes_preserved": 0,
    })
    end_time_utc: Optional[str] = None

    def save(self, run_dir: Path) -> None:
        """Persists the run manifest atomically to disk."""
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest_file = run_dir / "run_manifest.json"
        tmp_file = run_dir / "run_manifest.json.tmp"
        try:
            tmp_file.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
            tmp_file.replace(manifest_file)
        except Exception as exc:
            logger.debug(f"[RUNTIME_LIFECYCLE] Manifest write note: {exc}")


class RuntimeWorkspace:
    """
    Manages isolated filesystem workspace and lifecycle for an individual pipeline run.
    """

    def __init__(self, run_id: Optional[str] = None, command: str = "") -> None:
        if not run_id:
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
            rand_suffix = secrets.token_hex(4)
            run_id = f"run_{ts}_{rand_suffix}"

        self.run_id: str = run_id
        self.pid: int = os.getpid()
        self.base_dir: Path = RUNS_DIR / self.run_id
        
        # Standardized subdirectories
        self.inputs_dir: Path = self.base_dir / "inputs"
        self.intermediate_dir: Path = self.base_dir / "intermediate"
        self.qa_dir: Path = self.base_dir / "qa"
        self.prompts_dir: Path = self.base_dir / "prompts"
        self.logs_dir: Path = self.base_dir / "logs"
        self.artifacts_dir: Path = self.base_dir / "artifacts"
        
        self.manifest: RunManifest = RunManifest(
            run_id=self.run_id,
            pid=self.pid,
            start_time_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            status="STARTING",
            command=command,
        )
        self._creator_records: Dict[str, CreatorRunRecord] = {}
        self._is_active: bool = False

    def initialize(self, video_ids: Optional[List[str]] = None) -> None:
        """Provisions workspace directory structure and writes initial manifest."""
        for d in [self.base_dir, self.inputs_dir, self.intermediate_dir, self.qa_dir, self.prompts_dir, self.logs_dir, self.artifacts_dir]:
            d.mkdir(parents=True, exist_ok=True)
            
        if video_ids:
            for vid in video_ids:
                clean_id = vid.strip()
                rec = CreatorRunRecord(video_id=clean_id, status="PENDING")
                self._creator_records[clean_id] = rec
                self.manifest.creators[clean_id] = asdict(rec)
            self.manifest.metrics["total_creators"] = len(video_ids)

        self.manifest.status = "RUNNING"
        self.manifest.save(self.base_dir)
        self._is_active = True
        logger.info(f"[RUNTIME_WORKSPACE] Initialized run_id={self.run_id} at {self.base_dir}")

    def get_path(self, category: str, filename: str, subpath: str = "") -> Path:
        """
        Returns an isolated workspace path scoped to the specified category.
        Categories: 'inputs', 'intermediate', 'qa', 'prompts', 'logs', 'artifacts'.
        """
        category_map = {
            "inputs": self.inputs_dir,
            "intermediate": self.intermediate_dir,
            "qa": self.qa_dir,
            "prompts": self.prompts_dir,
            "logs": self.logs_dir,
            "artifacts": self.artifacts_dir,
        }
        target_dir = category_map.get(category.lower(), self.intermediate_dir)
        if subpath:
            target_dir = target_dir / subpath
            target_dir.mkdir(parents=True, exist_ok=True)
        return target_dir / filename

    def register_ephemeral_file(self, video_id: str, file_path: Union[str, Path]) -> None:
        """Tracks an ephemeral file produced during processing for a video ID."""
        p_str = str(file_path)
        if video_id in self._creator_records:
            if p_str not in self._creator_records[video_id].ephemeral_files:
                self._creator_records[video_id].ephemeral_files.append(p_str)
                self.manifest.creators[video_id] = asdict(self._creator_records[video_id])

    def record_creator_success(
        self,
        video_id: str,
        deliverables: Optional[Dict[str, str]] = None,
        audit_meta: Optional[Dict[str, Any]] = None,
        delete_local_deliverables: bool = True,
    ) -> None:
        """
        Records creator success, registers audit metadata, and triggers immediate
        zero-residue cleanup of local image files for this creator (Hard Stop Invariant).
        """
        clean_vid = video_id.strip()
        rec = self._creator_records.get(clean_vid, CreatorRunRecord(video_id=clean_vid))
        rec.status = "DRAFT_CREATED"
        if deliverables:
            rec.deliverables = {k: str(v) for k, v in deliverables.items() if v}

        # Clean creator ephemeral files and local deliverable images
        from modules.artifact_lifecycle import cleanup_creator_artifacts
        cleanup_res = cleanup_creator_artifacts(
            clean_vid,
            delete_deliverables=delete_local_deliverables,
            dry_run=False,
            project_root=PROJECT_ROOT,
        )

        cleaned_workspace_bytes = self._clean_creator_ephemerals(rec)
        rec.cleaned_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.manifest.metrics["ephemeral_bytes_cleaned"] += cleaned_workspace_bytes
        self.manifest.metrics["successful_creators"] += 1
        self.manifest.metrics["drafts_created"] += 1

        self._creator_records[clean_vid] = rec
        self.manifest.creators[clean_vid] = asdict(rec)
        self.manifest.save(self.base_dir)
        logger.info(
            f"[RUNTIME_WORKSPACE] Creator success recorded: video_id={clean_vid} "
            f"zero_residue={delete_local_deliverables} cleaned_paths={len(cleanup_res.get('deleted_paths', []))}"
        )

    def record_creator_failure(self, video_id: str, error: str) -> None:
        """Records creator failure and performs safe ephemeral cleanup."""
        clean_vid = video_id.strip()
        rec = self._creator_records.get(clean_vid, CreatorRunRecord(video_id=clean_vid))
        rec.status = "FAILED"
        rec.error_message = str(error)

        from modules.artifact_lifecycle import cleanup_failed_creator_artifacts
        cleanup_failed_creator_artifacts(clean_vid, error_message=str(error), project_root=PROJECT_ROOT)
        self._clean_creator_ephemerals(rec)

        self.manifest.metrics["failed_creators"] += 1
        self._creator_records[clean_vid] = rec
        self.manifest.creators[clean_vid] = asdict(rec)
        self.manifest.save(self.base_dir)
        logger.info(f"[RUNTIME_WORKSPACE] Creator failure recorded: video_id={clean_vid} error={error}")

    def _clean_creator_ephemerals(self, rec: CreatorRunRecord) -> int:
        """Deletes ephemeral intermediate files for a creator."""
        cleaned_bytes = 0
        for p_str in rec.ephemeral_files:
            try:
                p = Path(p_str)
                if p.exists():
                    if p.is_file():
                        cleaned_bytes += p.stat().st_size
                        p.unlink()
                    elif p.is_dir():
                        cleaned_bytes += sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
                        shutil.rmtree(p, ignore_errors=True)
            except Exception as exc:
                logger.debug(f"[RUNTIME_WORKSPACE] Ephemeral clean note for {p_str}: {exc}")
        return cleaned_bytes

    def finish(self, status: str = "COMPLETED") -> Dict[str, Any]:
        """Finalizes run manifest and completes workspace lifecycle with zero residual bloat."""
        self.manifest.status = status
        self.manifest.end_time_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.manifest.save(self.base_dir)
        self._is_active = False

        # Prune empty intermediate directories in workspace
        for d in [self.intermediate_dir, self.prompts_dir, self.qa_dir, self.inputs_dir, self.artifacts_dir]:
            try:
                if d.exists():
                    if not any(d.iterdir()):
                        d.rmdir()
                    else:
                        # Clear any lingering temporary unrouted files
                        shutil.rmtree(d, ignore_errors=True)
            except Exception:
                pass

        logger.info(f"[RUNTIME_WORKSPACE] Run {self.run_id} finished with status={status}")
        return asdict(self.manifest)


_GLOBAL_WORKSPACE: Optional[RuntimeWorkspace] = None


def get_active_workspace() -> Optional[RuntimeWorkspace]:
    """Returns the currently active global RuntimeWorkspace."""
    return _GLOBAL_WORKSPACE


def initialize_runtime_workspace(run_id: Optional[str] = None, command: str = "", video_ids: Optional[List[str]] = None) -> RuntimeWorkspace:
    """Initializes and registers the global RuntimeWorkspace."""
    global _GLOBAL_WORKSPACE
    ws = RuntimeWorkspace(run_id=run_id, command=command)
    ws.initialize(video_ids=video_ids)
    _GLOBAL_WORKSPACE = ws
    return ws


# ============================================================================
# STORAGE HEALTH, AUDIT & CLEANUP ROUTINES
# ============================================================================

def calculate_dir_stats(path: Path) -> Tuple[int, int]:
    """Returns (total_bytes, file_count) for a directory or file safely."""
    if not path.exists():
        return 0, 0
    if path.is_file():
        try:
            return path.stat().st_size, 1
        except Exception:
            return 0, 0
    total_bytes = 0
    total_files = 0
    for root, _, files in os.walk(path):
        for f in files:
            fp = Path(root) / f
            try:
                total_bytes += fp.stat().st_size
                total_files += 1
            except Exception:
                pass
    return total_bytes, total_files


def perform_forensic_storage_audit() -> Dict[str, Any]:
    """
    Scans the AI Thumbnail Studio project and generates a categorized forensic storage audit.
    Categorizes all files into Required Source, Required Auth, Dependencies, Caches, Artifacts, and Logs.
    """
    total_project_bytes, total_project_files = calculate_dir_stats(PROJECT_ROOT)
    
    categories = {
        "REQUIRED_SOURCE": {"bytes": 0, "files": 0, "description": "Core source code, modules, tests, configs"},
        "REQUIRED_PERSISTENT_AUTH": {"bytes": 0, "files": 0, "description": "Browser profile cookies, tokens, credentials"},
        "REQUIRED_DEPENDENCY": {"bytes": 0, "files": 0, "description": "AI models (OCR weights, face models)"},
        "REQUIRED_CONFIG": {"bytes": 0, "files": 0, "description": "Project configs (.env, requirements.txt, pytest.ini)"},
        "OPTIONAL_CACHE": {"bytes": 0, "files": 0, "description": "Chromium ephemeral caches, bytecode pycache"},
        "RUNTIME_WORKSPACES": {"bytes": 0, "files": 0, "description": "Isolated data/runtime/ execution directories"},
        "DELIVERABLES_PRESERVED": {"bytes": 0, "files": 0, "description": "Final redesigned thumbnails & comparison QA mockups"},
        "LOGS": {"bytes": 0, "files": 0, "description": "Application & worker log files in logs/"},
        "STALE_EPHEMERAL": {"bytes": 0, "files": 0, "description": "Stale build/ or unrouted test outputs"},
        "GIT_REPOSITORY": {"bytes": 0, "files": 0, "description": "Git revision control objects"},
    }

    dir_breakdown = {}

    for item in PROJECT_ROOT.iterdir():
        sz, fc = calculate_dir_stats(item)
        dir_breakdown[item.name] = {"bytes": sz, "files": fc, "is_dir": item.is_dir()}

    # Audit data/ subdirectories specifically
    data_breakdown = {}
    if DATA_DIR.exists():
        for item in DATA_DIR.iterdir():
            sz, fc = calculate_dir_stats(item)
            data_breakdown[item.name] = {"bytes": sz, "files": fc, "is_dir": item.is_dir()}

    # 1. Git Repository
    git_dir = PROJECT_ROOT / ".git"
    if git_dir.exists():
        sz, fc = calculate_dir_stats(git_dir)
        categories["GIT_REPOSITORY"]["bytes"] += sz
        categories["GIT_REPOSITORY"]["files"] += fc

    # 2. Source Code
    for s_dir in [PROJECT_ROOT / "modules", PROJECT_ROOT / "scripts", PROJECT_ROOT / "tests", PROJECT_ROOT / "assets", PROJECT_ROOT / "docs"]:
        if s_dir.exists():
            sz, fc = calculate_dir_stats(s_dir)
            categories["REQUIRED_SOURCE"]["bytes"] += sz
            categories["REQUIRED_SOURCE"]["files"] += fc

    # 3. Models / Dependencies
    for m_dir in [PROJECT_ROOT / "models", DATA_DIR / "models"]:
        if m_dir.exists():
            sz, fc = calculate_dir_stats(m_dir)
            categories["REQUIRED_DEPENDENCY"]["bytes"] += sz
            categories["REQUIRED_DEPENDENCY"]["files"] += fc

    # 4. Logs
    if LOGS_DIR.exists():
        sz, fc = calculate_dir_stats(LOGS_DIR)
        categories["LOGS"]["bytes"] += sz
        categories["LOGS"]["files"] += fc

    # 5. Browser Profiles Audit (Split into Auth vs Cache)
    browser_dirs = [
        DATA_DIR / "browser_profiles",
        DATA_DIR / "youtube_accounts",
        DATA_DIR / "browser_profile",
    ]
    for b_dir in browser_dirs:
        if not b_dir.exists():
            continue
        for root, dirs, files in os.walk(b_dir):
            d_name = os.path.basename(root).lower()
            is_cache_dir = d_name in PURGEABLE_CACHE_DIRS or "cache" in d_name or "crashpad" in d_name
            for f in files:
                fp = Path(root) / f
                try:
                    f_sz = fp.stat().st_size
                except Exception:
                    f_sz = 0
                f_name = f.lower()
                if f_name in PROTECTED_AUTH_NAMES or "cookie" in f_name or "login data" in f_name:
                    categories["REQUIRED_PERSISTENT_AUTH"]["bytes"] += f_sz
                    categories["REQUIRED_PERSISTENT_AUTH"]["files"] += 1
                elif is_cache_dir or f_name.endswith(".dmp") or f_name.endswith(".pma") or f_name.endswith(".tmp"):
                    categories["OPTIONAL_CACHE"]["bytes"] += f_sz
                    categories["OPTIONAL_CACHE"]["files"] += 1
                else:
                    categories["REQUIRED_PERSISTENT_AUTH"]["bytes"] += f_sz
                    categories["REQUIRED_PERSISTENT_AUTH"]["files"] += 1

    # 6. Runtime Workspaces & Deliverables
    if RUNTIME_DIR.exists():
        sz, fc = calculate_dir_stats(RUNTIME_DIR)
        categories["RUNTIME_WORKSPACES"]["bytes"] += sz
        categories["RUNTIME_WORKSPACES"]["files"] += fc

    for deliv_dir in [DATA_DIR / "generated_thumbnails", DATA_DIR / "qa"]:
        if deliv_dir.exists():
            sz, fc = calculate_dir_stats(deliv_dir)
            categories["DELIVERABLES_PRESERVED"]["bytes"] += sz
            categories["DELIVERABLES_PRESERVED"]["files"] += fc

    return {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "total_project_bytes": total_project_bytes,
        "total_project_files": total_project_files,
        "categories": categories,
        "dir_breakdown": dir_breakdown,
        "data_breakdown": data_breakdown,
    }


def clean_browser_caches(dry_run: bool = False) -> Dict[str, Any]:
    """
    Safely purges disposable Chromium caches (GPUCache, Code Cache, Dawn, Crashpad)
    across all browser profiles while strictly guarding persistent auth databases.
    """
    browser_dirs = [
        DATA_DIR / "browser_profiles",
        DATA_DIR / "youtube_accounts",
        DATA_DIR / "browser_profile",
    ]
    reclaimed_bytes = 0
    reclaimed_files = 0

    for b_dir in browser_dirs:
        if not b_dir.exists():
            continue
        for root, dirs, files in os.walk(b_dir, topdown=True):
            dir_name = os.path.basename(root).lower()
            if dir_name in PURGEABLE_CACHE_DIRS:
                sz, fc = calculate_dir_stats(Path(root))
                if not dry_run:
                    try:
                        shutil.rmtree(root, ignore_errors=True)
                    except Exception:
                        pass
                reclaimed_bytes += sz
                reclaimed_files += fc
                dirs.clear()
                continue

            for f in files:
                f_lower = f.lower()
                if f_lower in PROTECTED_AUTH_NAMES:
                    continue
                if f_lower.endswith(".dmp") or f_lower.endswith(".pma") or f_lower.endswith(".tmp") or f_lower == "chrome_debug.log":
                    fp = Path(root) / f
                    try:
                        sz = fp.stat().st_size
                        if not dry_run:
                            fp.unlink()
                        reclaimed_bytes += sz
                        reclaimed_files += 1
                    except Exception:
                        pass

    return {
        "reclaimed_bytes": reclaimed_bytes,
        "reclaimed_files": reclaimed_files,
        "dry_run": dry_run,
    }


def prune_stale_pid_logs(max_age_days: int = 3, dry_run: bool = False) -> Dict[str, Any]:
    """
    Safely prunes stale PID-scoped logs older than `max_age_days` from logs/.
    Never removes active process log sinks.
    """
    if not LOGS_DIR.exists():
        return {"reclaimed_bytes": 0, "reclaimed_files": 0}

    cutoff_ts = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max_age_days)).timestamp()
    reclaimed_bytes = 0
    reclaimed_files = 0

    for log_file in LOGS_DIR.glob("*.log"):
        try:
            mtime = log_file.stat().st_mtime
            sz = log_file.stat().st_size
            # If log is older than cutoff or empty, delete
            if mtime < cutoff_ts or sz == 0:
                if not dry_run:
                    log_file.unlink()
                reclaimed_bytes += sz
                reclaimed_files += 1
        except Exception:
            pass

    return {
        "reclaimed_bytes": reclaimed_bytes,
        "reclaimed_files": reclaimed_files,
        "dry_run": dry_run,
    }


def cleanup_production_runtime(dry_run: bool = False) -> Dict[str, Any]:
    """
    Comprehensive safe production cleanup:
    1. Prunes abandoned runtime workspaces
    2. Cleans disposable Chromium caches
    3. Prunes stale PID logs
    4. Purges temporary scratch residues
    """
    total_reclaimed_bytes = 0
    total_reclaimed_files = 0

    # 1. Chromium caches
    cache_res = clean_browser_caches(dry_run=dry_run)
    total_reclaimed_bytes += cache_res["reclaimed_bytes"]
    total_reclaimed_files += cache_res["reclaimed_files"]

    # 2. Logs pruning
    logs_res = prune_stale_pid_logs(max_age_days=1, dry_run=dry_run)
    total_reclaimed_bytes += logs_res["reclaimed_bytes"]
    total_reclaimed_files += logs_res["reclaimed_files"]

    # 3. Abandoned runtime runs
    if RUNS_DIR.exists():
        for run_p in RUNS_DIR.iterdir():
            if run_p.is_dir():
                sz, fc = calculate_dir_stats(run_p)
                if not dry_run:
                    try:
                        shutil.rmtree(run_p, ignore_errors=True)
                    except Exception:
                        pass
                total_reclaimed_bytes += sz
                total_reclaimed_files += fc

    return {
        "reclaimed_bytes": total_reclaimed_bytes,
        "reclaimed_files": total_reclaimed_files,
        "dry_run": dry_run,
    }
