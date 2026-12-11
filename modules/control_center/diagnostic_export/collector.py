"""
modules/control_center/diagnostic_export/collector.py
===================================================
Read-only, run-scoped diagnostic evidence collector for TAI Control Center.

Invariants:
- Strictly passive and read-only: NEVER mutates active pipeline records, CSVs,
  ledgers, quarantine states, or databases.
- Zero external side effects: NEVER submits Gemini generations, NEVER triggers
  YouTube requests, NEVER opens Titan IMAP sessions or sends/writes drafts.
- Strict run-ID isolation: Every export is bound to a single resolved run ID
  and never silently substitutes evidence from another run.
- Explicit missing-evidence reporting: Missing or unavailable artifacts/logs are
  explicitly recorded rather than fabricated.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import platform
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from loguru import logger

from modules.config import PROJECT_ROOT
from modules.control_center.diagnostic_export.redaction import (
    DiagnosticRedactor,
    extract_email_domain,
    mask_email_address,
)
from modules.public_figure_alternative_workflow import validate_safe_video_id


EXPORT_SCHEMA_VERSION = "1.0.0"

_DIAGNOSTIC_CATEGORIES = (
    "FAILURE",
    "WARNING",
    "POLICY_BLOCKED",
    "SKIPPED",
    "INCOMPLETE",
    "RECOVERED",
    "SUCCESS",
)

# Log line parser for Loguru default format: YYYY-MM-DD HH:MM:SS.mmm | LEVEL | ...
_LOGURU_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
_RUN_ID_TAG_RE = re.compile(r"\brun_id=([A-Za-z0-9_.-]+)")


class RunNotFoundError(LookupError):
    """Raised when a requested run ID cannot be located in any TAI store."""


def _parse_timestamp_utc(value: Any, *, assume_local_if_naive: bool = False) -> Tuple[Optional[str], Optional[float]]:
    """Normalize an ISO string or epoch timestamp into (iso_utc, epoch_seconds)."""
    if value is None or value == "":
        return None, None
    if isinstance(value, (int, float)):
        ep = float(value)
        if ep <= 0:
            return None, None
        try:
            iso = datetime.datetime.fromtimestamp(ep, tz=datetime.timezone.utc).isoformat()
            return iso, ep
        except Exception:
            return None, None
    raw = str(value).strip()
    if not raw:
        return None, None
    try:
        # Handle trailing Z and space-separated timestamps
        norm = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = datetime.datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            if assume_local_if_naive:
                dt = dt.astimezone().astimezone(datetime.timezone.utc)
            else:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
        else:
            dt = dt.astimezone(datetime.timezone.utc)
        return dt.isoformat(), dt.timestamp()
    except Exception:
        return raw, None


def _safe_read_json(path: Optional[Path]) -> Tuple[Optional[Any], Optional[str]]:
    """Read JSON safely without raising; returns (parsed_or_None, error_or_None)."""
    if not path or not path.exists() or not path.is_file():
        return None, None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            return None, f"Empty JSON file: {path.name}"
        return json.loads(text), None
    except Exception as exc:
        return None, f"Malformed JSON in {path.name}: {exc}"


def _open_sqlite_readonly(db_path: Path) -> Optional[sqlite3.Connection]:
    """Open an existing SQLite database in read-only URI mode when possible."""
    if not db_path.exists() or not db_path.is_file() or db_path.stat().st_size == 0:
        return None
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=5.0, check_same_thread=False)
        con.row_factory = sqlite3.Row
        return con
    except Exception:
        try:
            con = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)
            con.row_factory = sqlite3.Row
            return con
        except Exception:
            return None


def _safe_run_id(run_id: str) -> str:
    """Reject path traversal or malformed run IDs."""
    rid = str(run_id or "").strip()
    if not rid or len(rid) > 128:
        raise ValueError("Invalid run_id")
    if ".." in rid or "/" in rid or "\\" in rid or not re.fullmatch(r"[A-Za-z0-9._-]+", rid):
        raise ValueError(f"Unsafe run_id rejected: {rid!r}")
    return rid


def _base_run_id_from_history_filename(path: Path) -> str:
    stem = path.stem
    for suffix in ("_interrupted_summary", "_recoverable_snapshot"):
        if stem.endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def _inspect_image_file_readonly(path: Optional[Path]) -> Dict[str, Any]:
    """Inspect a local image file strictly read-only without network requests."""
    if not path or not path.exists() or not path.is_file():
        return {"exists": False, "status": "MISSING", "size_bytes": 0, "sha256": None, "dimensions": None}
    try:
        size = int(path.stat().st_size)
        if size <= 0:
            return {"exists": True, "status": "INVALID", "size_bytes": 0, "sha256": None, "dimensions": None, "error": "Empty file (0 bytes)"}
        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        dims: Optional[List[int]] = None
        fmt: Optional[str] = None
        try:
            from PIL import Image
            with Image.open(path) as img:
                dims = [int(img.size[0]), int(img.size[1])]
                fmt = img.format
        except Exception as img_exc:
            return {
                "exists": True,
                "status": "INVALID",
                "size_bytes": size,
                "sha256": sha,
                "dimensions": None,
                "error": f"Image unreadable: {img_exc}",
            }
        return {
            "exists": True,
            "status": "VERIFIED" if size >= 100 else "INVALID",
            "size_bytes": size,
            "sha256": sha,
            "dimensions": dims,
            "format": fmt,
        }
    except Exception as exc:
        return {"exists": False, "status": "ERROR", "size_bytes": 0, "sha256": None, "error": str(exc)}


def classify_creator_outcome(row: Dict[str, Any]) -> str:
    """
    Classify a creator outcome using Stage 4 taxonomy:
    FAILURE, WARNING, POLICY_BLOCKED, SKIPPED, INCOMPLETE, RECOVERED, SUCCESS.
    Strictly distinguishes policy blocks from software defects.
    """
    status = str(row.get("status") or "").strip().upper()
    adm_status = str(row.get("admission_status") or "").strip().upper()
    gen_status = str(row.get("thumbnail_generation_status") or row.get("generation_status") or "").strip().upper()
    draft_status = str(row.get("outreach_draft_status") or row.get("draft_status") or "").strip().upper()
    failure_stage = str(row.get("failure_stage") or "").strip()

    # 1. Policy blocks are NEVER classified as software failures
    if (
        row.get("is_refusal")
        or status in ("POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE", "GEMINI_PUBLIC_FIGURE_REFUSAL", "PUBLIC_FIGURE_UNSUPPORTED")
        or adm_status in ("POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE")
        or gen_status in ("POLICY_BLOCKED", "POLICY_BLOCKED_PUBLIC_FIGURE")
    ):
        return "POLICY_BLOCKED"

    # 2. Intentional skips (no email, OIS cooldown, already-submitted guard, operator cancel)
    if (
        "NO_EMAIL" in status
        or "SKIPPED" in status
        or status in ("NO_PUBLIC_EMAIL", "OIS_OUTREACH_INELIGIBLE", "VIDEO_ALREADY_SUBMITTED", "CANCELLED")
        or row.get("result_category") == "NO_EMAIL_FOUND"
        or (
            draft_status in ("OIS_OUTREACH_INELIGIBLE", "SKIPPED_OUTREACH_DISABLED", "SKIPPED_OPERATOR_DIRECTIVE")
            and status == "OIS_OUTREACH_INELIGIBLE"
        )
    ):
        return "SKIPPED"

    # 3. Genuine software/technical failures
    if (
        status in ("FAILED", "GENERATION_FAILED", "ERROR", "INVALID_VIDEO_IDENTITY", "FAILED — SEARCH TIMEOUT", "FAILED — RESEARCH ERROR", "SEARCH_FAILED", "RESEARCH_FAILED", "SEARCH_TIMEOUT")
        or row.get("result_category") in ("RESEARCH_FAILED", "SEARCH_TIMEOUT", "INVALID_VIDEO_IDENTITY")
        or (status == "MISSING_OR_INVALID_ARTIFACT")
        or (failure_stage == "Titan Draft" and draft_status in ("DRAFT_FAILED", "DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED"))
    ):
        return "FAILURE"

    # 4. Incomplete / held / auth-required / in-flight
    if (
        status in ("QUEUED", "RUNNING", "PENDING", "RECOVERABLE", "INTERRUPTED", "PAUSED", "REVIEW_REQUIRED", "GENERATION_REVIEW_REQUIRED", "HOLD_FOR_HUMAN_REVIEW", "RECOVERABLE_AUTH", "BLOCKED — AUTH REQUIRED", "AUTH_REQUIRED", "RESEARCH_BLOCKED", "APPEND_OUTCOME_UNRESOLVED", "MANUAL_REVIEW_REQUIRED")
        or row.get("result_category") in ("REVIEW_REQUIRED", "AUTH_REQUIRED")
    ):
        return "INCOMPLETE"

    # 5. Recovered / Success
    if status == "RECOVERED" or (
        status in ("COMPLETED", "READY", "SUCCESS", "DRAFT_CREATED", "GENERATED", "OUTREACH_READY")
        and (row.get("recovered") or row.get("recovery_applied") or row.get("is_recovered"))
    ):
        return "RECOVERED"
    if (
        status in ("COMPLETED", "READY", "SUCCESS", "DRAFT_CREATED", "GENERATED", "OUTREACH_READY")
        or bool(row.get("has_draft"))
    ):
        return "SUCCESS"

    return "INCOMPLETE"


def _resolve_master_prompt_hash() -> Dict[str, Any]:
    """Read-only inspection of MASTER_PROMPT_HASH without triggering any browser automation."""
    try:
        from modules.gemini_images_automation import MASTER_PROMPT_HASH
        return {"present": bool(MASTER_PROMPT_HASH), "master_prompt_sha256": MASTER_PROMPT_HASH}
    except Exception as exc:
        return {"present": False, "master_prompt_sha256": None, "error": str(exc)}


def _is_path_sensitive(path: Path) -> bool:
    """Return True if a file path points to credential/cookie/secret stores that must never be exported."""
    low = str(path).replace("\\", "/").lower()
    name = path.name.lower()
    if "/data/credentials" in low or "/browser_profile" in low or "/browser_profiles" in low:
        return True
    if name in (".env", ".titan_vault.json", "titan_accounts.json", "credentials.json", "gmail_token.json", "cookies", "login data", "local state", "preferences", "secure preferences", "titan_intent.journal"):
        return True
    if path.suffix.lower() in (".pem", ".key", ".pfx", ".p12", ".kdbx"):
        return True
    return False


def _default_project_root() -> Path:
    try:
        import modules.control_center.pipeline_manager as pm_mod
        return Path(getattr(pm_mod, "PROJECT_ROOT", PROJECT_ROOT)).resolve()
    except Exception:
        return Path(PROJECT_ROOT).resolve()


class DiagnosticCollector:
    """
    Collects complete, run-scoped, non-mutating diagnostic evidence across TAI.
    """

    def __init__(
        self,
        pipeline_mgr: Optional[Any] = None,
        project_root: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        logs_dir: Optional[Path] = None,
        redactor: Optional[DiagnosticRedactor] = None,
    ) -> None:
        self.pm = pipeline_mgr
        self.project_root = Path(project_root).resolve() if project_root else _default_project_root()
        self.data_dir = Path(data_dir or (self.project_root / "data")).resolve()
        self.logs_dir = Path(logs_dir or (self.project_root / "logs")).resolve()
        self.redactor = redactor or DiagnosticRedactor()

    def _candidate_active_state_paths(self) -> List[Path]:
        paths: List[Path] = []
        if self.pm and getattr(self.pm, "active_run_state_path", None):
            paths.append(Path(self.pm.active_run_state_path))
        default_p = self.data_dir / "tai_active_run_state.json"
        if default_p not in paths:
            paths.append(default_p)
        return paths

    def _candidate_summary_paths(self) -> List[Path]:
        paths: List[Path] = []
        if self.pm and getattr(self.pm, "summary_path", None):
            paths.append(Path(self.pm.summary_path))
        default_p = self.data_dir / "tai_last_run_summary.json"
        if default_p not in paths:
            paths.append(default_p)
        return paths

    def _candidate_run_history_dirs(self) -> List[Path]:
        dirs: List[Path] = []
        if self.pm and getattr(self.pm, "active_run_state_path", None):
            p_hist = Path(self.pm.active_run_state_path).parent / "run_history"
            dirs.append(p_hist)
        default_hist = self.data_dir / "run_history"
        if default_hist not in dirs:
            dirs.append(default_hist)
        return dirs

    def _candidate_job_registry_dbs(self) -> List[Path]:
        dbs: List[Path] = []
        if self.pm and getattr(self.pm, "job_registry", None) and getattr(self.pm.job_registry, "db_path", None):
            dbs.append(Path(self.pm.job_registry.db_path))
        default_db = self.data_dir / "authoritative_jobs.db"
        if default_db not in dbs:
            dbs.append(default_db)
        return dbs

    @staticmethod
    def _has_started_in_memory_run(pm: Optional[Any]) -> bool:
        if not pm:
            return False
        rid = getattr(pm, "_current_run_id", None)
        if not rid:
            return False
        return bool(
            getattr(pm, "_session_run_started", False)
            or (hasattr(pm, "has_active_run") and pm.has_active_run())
            or getattr(pm, "_video_jobs", None)
            or getattr(pm, "_all_selected_candidates", None)
            or getattr(pm, "_run_started_at", None)
            or getattr(pm, "_workflow_state", "READY") not in ("READY", "IDLE")
        )

    def list_exportable_runs(self) -> List[Dict[str, Any]]:
        """
        Discover all active, historical, failed, and incomplete runs across:
        - In-memory PipelineManager (active / last completed)
        - active_run_state / last_run_summary JSONs
        - data/run_history/*.json (including _interrupted_summary & _recoverable_snapshot)
        - SQLite JobRegistry (creator_jobs & creator_job_events)
        - data/runtime/runs/*/manifest.json
        """
        runs_map: Dict[str, Dict[str, Any]] = {}

        def _ensure_entry(rid: str) -> Dict[str, Any]:
            if rid not in runs_map:
                runs_map[rid] = {
                    "run_id": rid,
                    "status": "UNKNOWN",
                    "run_outcome": None,
                    "started_at": None,
                    "completed_at": None,
                    "total_creators": 0,
                    "generated_successfully": 0,
                    "reused_successfully": 0,
                    "failed": 0,
                    "policy_blocked": 0,
                    "skipped": 0,
                    "review_required": 0,
                    "drafts_created": 0,
                    "is_active": False,
                    "is_historical": True,
                    "is_incomplete": False,
                    "sort_epoch": 0.0,
                    "sources_available": [],
                }
            return runs_map[rid]

        def _mark_source(entry: Dict[str, Any], src: str) -> None:
            if src not in entry["sources_available"]:
                entry["sources_available"].append(src)

        def _update_ts(entry: Dict[str, Any], ts_raw: Any, field_name: str) -> None:
            iso, ep = _parse_timestamp_utc(ts_raw)
            if iso and not entry[field_name]:
                entry[field_name] = iso
            if ep and ep > entry["sort_epoch"]:
                entry["sort_epoch"] = ep

        # 1. In-memory PipelineManager
        if self._has_started_in_memory_run(self.pm):
            rid = str(self.pm._current_run_id)
            e = _ensure_entry(rid)
            _mark_source(e, "in_memory_pipeline_manager")
            e["is_active"] = bool(
                getattr(self.pm, "is_pipeline_running", lambda: False)()
                or getattr(self.pm, "_workflow_state", "") in ("RUNNING", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE", "PAUSED", "SELECTION_ACTIVE")
            )
            e["is_historical"] = not e["is_active"]
            wf_st = str(getattr(self.pm, "_workflow_state", "UNKNOWN") or "UNKNOWN")
            e["status"] = wf_st
            vjobs = getattr(self.pm, "_video_jobs", {}) or {}
            cands = getattr(self.pm, "_all_selected_candidates", []) or []
            e["total_creators"] = max(len(vjobs), len(cands))
            e["failed"] = sum(1 for j in vjobs.values() if str(j.get("status", "")).upper() == "FAILED")
            e["policy_blocked"] = sum(1 for j in vjobs.values() if "POLICY_BLOCKED" in str(j.get("status", "")).upper() or j.get("is_refusal"))
            e["generated_successfully"] = sum(1 for j in vjobs.values() if j.get("has_generated_thumbnail") or str(j.get("thumbnail_generation_status", "")).upper() == "COMPLETED")
            e["drafts_created"] = sum(1 for j in vjobs.values() if j.get("titan_draft_status") in ("DRAFT_CREATED", "CREATED"))
            e["is_incomplete"] = wf_st in ("RUNNING", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE", "PAUSED", "RECOVERABLE", "INTERRUPTED", "STOPPED", "SELECTION_ACTIVE")
            _update_ts(e, getattr(self.pm, "_run_started_at", None), "started_at")
            _update_ts(e, getattr(self.pm, "_run_completed_at", None), "completed_at")

        # 2. run_history directories
        for hdir in self._candidate_run_history_dirs():
            if not hdir.exists():
                continue
            for p in sorted(hdir.glob("*.json")):
                data, _ = _safe_read_json(p)
                if not isinstance(data, dict):
                    continue
                rid = str(data.get("run_id") or _base_run_id_from_history_filename(p)).strip()
                if not rid or rid in ("No active run", "TAI-RUN-CURRENT"):
                    continue
                e = _ensure_entry(rid)
                _mark_source(e, f"run_history:{p.name}")
                try:
                    st_ep = p.stat().st_mtime
                    if st_ep > e["sort_epoch"]:
                        e["sort_epoch"] = st_ep
                except Exception:
                    pass

                if "creators" in data and isinstance(data["creators"], list):
                    creators = data["creators"]
                    e["total_creators"] = max(e["total_creators"], len(creators), int(data.get("total_jobs") or 0))
                    e["generated_successfully"] = int(data.get("generated_successfully") or 0)
                    e["reused_successfully"] = int(data.get("reused_successfully") or 0)
                    e["failed"] = int(data.get("failed") or 0)
                    e["policy_blocked"] = int(data.get("policy_blocked") or 0)
                    e["skipped"] = int(data.get("skipped") or 0)
                    e["review_required"] = int(data.get("review_required") or 0)
                    e["drafts_created"] = int(data.get("titan_drafts_created") or data.get("drafts_created") or 0)
                    e["run_outcome"] = data.get("run_outcome") or e["run_outcome"]
                    p_st = str(data.get("pipeline_run_state") or data.get("workflow_state") or "").upper()
                    if p_st:
                        e["status"] = p_st
                    elif p.name.endswith("_interrupted_summary.json"):
                        e["status"] = "INTERRUPTED"
                    elif e["status"] == "UNKNOWN":
                        e["status"] = "COMPLETED" if e["failed"] == 0 else "COMPLETED_WITH_FAILURES"
                    e["is_incomplete"] = e["status"] in ("INTERRUPTED", "PAUSED", "RECOVERABLE", "STOPPED", "RUNNING", "INCOMPLETE")
                elif "video_jobs" in data and isinstance(data["video_jobs"], dict):
                    vjobs = data["video_jobs"]
                    e["total_creators"] = max(e["total_creators"], len(vjobs))
                    wf_st = str(data.get("workflow_state") or "RECOVERABLE").upper()
                    if e["status"] == "UNKNOWN" or p.name.endswith("_recoverable_snapshot.json"):
                        if e["status"] == "UNKNOWN":
                            e["status"] = wf_st
                    e["is_incomplete"] = e["status"] in ("INTERRUPTED", "PAUSED", "RECOVERABLE", "STOPPED", "RUNNING", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE")
                    _update_ts(e, data.get("run_started_at"), "started_at")
                    _update_ts(e, data.get("run_completed_at") or data.get("updated_at"), "completed_at")

        # 3. active_run_state & last_run_summary
        for ap in self._candidate_active_state_paths():
            ad, _ = _safe_read_json(ap)
            if isinstance(ad, dict) and ad.get("run_id"):
                rid = str(ad["run_id"]).strip()
                if rid and rid != "No active run":
                    e = _ensure_entry(rid)
                    _mark_source(e, f"active_run_state:{ap.name}")
                    vjobs = ad.get("video_jobs") or {}
                    e["total_creators"] = max(e["total_creators"], len(vjobs))
                    wf_st = str(ad.get("workflow_state") or e["status"] or "UNKNOWN").upper()
                    e["status"] = wf_st
                    e["is_incomplete"] = wf_st in ("RUNNING", "PAUSED", "RECOVERABLE", "INTERRUPTED", "STOPPED", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE")
                    _update_ts(e, ad.get("run_started_at"), "started_at")
                    _update_ts(e, ad.get("run_completed_at") or ad.get("updated_at"), "completed_at")

        for sp in self._candidate_summary_paths():
            sd, _ = _safe_read_json(sp)
            if isinstance(sd, dict) and sd.get("run_id") and sd.get("run_id") not in ("No active run", "TAI-RUN-CURRENT"):
                rid = str(sd["run_id"]).strip()
                e = _ensure_entry(rid)
                _mark_source(e, f"last_run_summary:{sp.name}")
                creators = sd.get("creators") or []
                e["total_creators"] = max(e["total_creators"], len(creators), int(sd.get("total_jobs") or 0))
                e["generated_successfully"] = max(e["generated_successfully"], int(sd.get("generated_successfully") or 0))
                e["failed"] = max(e["failed"], int(sd.get("failed") or 0))
                e["policy_blocked"] = max(e["policy_blocked"], int(sd.get("policy_blocked") or 0))
                e["skipped"] = max(e["skipped"], int(sd.get("skipped") or 0))
                e["drafts_created"] = max(e["drafts_created"], int(sd.get("titan_drafts_created") or 0))
                if sd.get("pipeline_run_state"):
                    e["status"] = str(sd["pipeline_run_state"]).upper()
                if sd.get("run_outcome"):
                    e["run_outcome"] = sd.get("run_outcome")
                try:
                    st_ep = sp.stat().st_mtime
                    if st_ep > e["sort_epoch"]:
                        e["sort_epoch"] = st_ep
                except Exception:
                    pass

        # 4. SQLite JobRegistry
        for db_p in self._candidate_job_registry_dbs():
            con = _open_sqlite_readonly(db_p)
            if not con:
                continue
            try:
                for row in con.execute(
                    "SELECT run_id, COUNT(*) AS cnt, MIN(selected_at) AS min_sel, MAX(updated_at) AS max_upd "
                    "FROM creator_jobs WHERE run_id IS NOT NULL AND run_id != '' GROUP BY run_id"
                ):
                    rid = str(row["run_id"]).strip()
                    e = _ensure_entry(rid)
                    _mark_source(e, "job_registry:creator_jobs")
                    e["total_creators"] = max(e["total_creators"], int(row["cnt"] or 0))
                    _update_ts(e, row["min_sel"], "started_at")
                    _update_ts(e, row["max_upd"], "completed_at")
                    if e["status"] == "UNKNOWN":
                        e["status"] = "INCOMPLETE"
                        e["is_incomplete"] = True

                for row in con.execute(
                    "SELECT run_id, COUNT(*) AS cnt, MIN(created_at) AS min_ev, MAX(created_at) AS max_ev "
                    "FROM creator_job_events WHERE run_id IS NOT NULL AND run_id != '' GROUP BY run_id"
                ):
                    rid = str(row["run_id"]).strip()
                    e = _ensure_entry(rid)
                    _mark_source(e, "job_registry:creator_job_events")
                    _update_ts(e, row["min_ev"], "started_at")
                    _update_ts(e, row["max_ev"], "completed_at")
                    if e["status"] == "UNKNOWN":
                        e["status"] = "INCOMPLETE"
                        e["is_incomplete"] = True
            except Exception as db_exc:
                logger.debug(f"[DIAGNOSTIC_EXPORT] JobRegistry scan note: {db_exc}")
            finally:
                con.close()

        # 5. Runtime runs directories (data/runtime/runs/<run_id>/manifest.json)
        rt_runs_dir = self.data_dir / "runtime" / "runs"
        if rt_runs_dir.exists():
            from modules.runtime_cleanup import load_or_recover_run_manifest
            from dataclasses import asdict as _dc_asdict
            for d in rt_runs_dir.iterdir():
                if not d.is_dir():
                    continue
                found_m = False
                for mname in ("run_manifest.json", "manifest.json"):
                    mp = d / mname
                    mdata, _ = _safe_read_json(mp)
                    if isinstance(mdata, dict):
                        rid = str(mdata.get("run_id") or d.name).strip()
                        e = _ensure_entry(rid)
                        _mark_source(e, f"runtime_runs:{mname}")
                        if mdata.get("status"):
                            e["status"] = str(mdata["status"]).upper()
                        e["is_incomplete"] = e["status"] in ("INTERRUPTED", "STARTING", "RUNNING", "PAUSED", "INCOMPLETE")
                        _update_ts(e, mdata.get("start_time_utc") or mdata.get("start_time"), "started_at")
                        _update_ts(e, mdata.get("end_time_utc") or mdata.get("last_heartbeat"), "completed_at")
                        found_m = True
                        break
                if not found_m:
                    rec_m, _ = load_or_recover_run_manifest(d)
                    if rec_m is not None and rec_m.run_id:
                        mdata = _dc_asdict(rec_m)
                        rid = str(mdata.get("run_id") or d.name).strip()
                        e = _ensure_entry(rid)
                        _mark_source(e, "runtime_runs:manifest.json(recovered)")
                        e["status"] = str(mdata.get("status") or "INTERRUPTED").upper()
                        e["is_incomplete"] = e["status"] in ("INTERRUPTED", "STARTING", "RUNNING", "PAUSED", "INCOMPLETE")
                        _update_ts(e, mdata.get("start_time_utc") or mdata.get("start_time"), "started_at")
                        _update_ts(e, mdata.get("end_time_utc") or mdata.get("last_heartbeat"), "completed_at")

        runs = list(runs_map.values())
        runs.sort(key=lambda r: (float(r.get("sort_epoch") or 0.0), str(r.get("run_id") or "")), reverse=True)
        return runs

    def resolve_target_run_id(self, requested_run_id: Optional[str]) -> str:
        """
        Resolve 'latest' / None to the newest concrete run ID, or validate an explicit run_id.
        Raises RunNotFoundError if no matching run exists.
        """
        if requested_run_id is None or str(requested_run_id).strip().lower() in ("", "latest", "current"):
            if self._has_started_in_memory_run(self.pm):
                return str(self.pm._current_run_id)
            runs = self.list_exportable_runs()
            if runs:
                return str(runs[0]["run_id"])
            raise RunNotFoundError("No pipeline runs are available to export.")

        rid = _safe_run_id(str(requested_run_id))
        known = {r["run_id"] for r in self.list_exportable_runs()}
        if self.pm and getattr(self.pm, "_current_run_id", None) == rid and self._has_started_in_memory_run(self.pm):
            known.add(rid)
        if rid not in known:
            raise RunNotFoundError(f"Run ID '{rid}' was not found in active state, run history, or job registry.")
        return rid

    def _collect_run_scoped_logs(
        self,
        run_id: str,
        start_epoch: Optional[float],
        end_epoch: Optional[float],
        in_memory_matches: bool,
        max_total_entries: int = 1200,
        max_bytes_per_file: int = 2 * 1024 * 1024,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        Collect bounded, redacted, run-correlated logs from LogStreamer and logs/*.log.
        Never includes lines tagged with a different run_id.
        """
        collected: List[Dict[str, Any]] = []
        seen_keys: Set[Tuple[str, str]] = set()
        truncated = False
        files_inspected: List[str] = []

        def _line_belongs_to_run(msg: str, ts_epoch: Optional[float]) -> bool:
            m = _RUN_ID_TAG_RE.search(msg)
            if m:
                return m.group(1) == run_id
            if run_id in msg:
                return True
            if start_epoch is not None and ts_epoch is not None:
                upper = (end_epoch + 15.0) if end_epoch is not None else (start_epoch + 86400.0)
                if (start_epoch - 15.0) <= ts_epoch <= upper:
                    return True
            return False

        # 1. In-memory LogStreamer (only if active session or timestamps match)
        if self.pm and getattr(self.pm, "log_streamer", None):
            try:
                mem_logs = self.pm.log_streamer.get_logs(limit=600)
                for entry in mem_logs:
                    msg = str(entry.get("message") or "")
                    t_iso, t_ep = _parse_timestamp_utc(entry.get("time"), assume_local_if_naive=True)
                    if in_memory_matches or _line_belongs_to_run(msg, t_ep):
                        m = _RUN_ID_TAG_RE.search(msg)
                        if m and m.group(1) != run_id:
                            continue
                        clean_msg = self.redactor.redact_text(msg)
                        key = (t_iso or "", clean_msg[:180])
                        if key not in seen_keys:
                            seen_keys.add(key)
                            collected.append({
                                "timestamp_utc": t_iso,
                                "timestamp_epoch": t_ep,
                                "level": str(entry.get("level") or "INFO"),
                                "source": "log_streamer",
                                "location": self.redactor.redact_text(str(entry.get("file") or "")),
                                "message": clean_msg,
                            })
            except Exception as exc:
                logger.debug(f"[DIAGNOSTIC_EXPORT] LogStreamer read note: {exc}")

        # 2. Disk logs/*.log (bounded tail read per file so huge logs never freeze UI)
        if self.logs_dir.exists() and self.logs_dir.is_dir():
            non_empty_logs = [
                p for p in self.logs_dir.glob("*.log")
                if p.exists() and p.is_file() and p.stat().st_size > 0
            ]
            log_files = sorted(
                non_empty_logs,
                key=lambda p: (
                    1 if p.name == "launcher.log" else 0,
                    p.stat().st_mtime,
                ),
                reverse=True,
            )[:20]
            for lf in log_files:
                if _is_path_sensitive(lf):
                    self.redactor.stats.excluded_sensitive_files += 1
                    continue
                try:
                    fsize = lf.stat().st_size
                    if fsize <= 0:
                        continue
                    with open(lf, "rb") as fp:
                        if fsize > max_bytes_per_file:
                            fp.seek(fsize - max_bytes_per_file)
                            fp.readline()  # discard partial first line
                            truncated = True
                        chunk = fp.read(max_bytes_per_file).decode("utf-8", errors="replace")
                    files_inspected.append(self.redactor.redact_filename(lf.name))

                    lines = chunk.splitlines()
                    idx = 0
                    while idx < len(lines):
                        line = lines[idx]
                        t_match = _LOGURU_TS_RE.match(line)
                        t_iso, t_ep = (
                            _parse_timestamp_utc(t_match.group(1), assume_local_if_naive=True)
                            if t_match
                            else (None, None)
                        )
                        # Capture multi-line tracebacks immediately following a matched line
                        block_lines = [line]
                        j = idx + 1
                        while j < len(lines) and not _LOGURU_TS_RE.match(lines[j]) and len(block_lines) < 40:
                            block_lines.append(lines[j])
                            j += 1
                        idx = j

                        full_block = "\n".join(block_lines)
                        if not _line_belongs_to_run(full_block, t_ep):
                            continue
                        m_rid = _RUN_ID_TAG_RE.search(full_block)
                        if m_rid and m_rid.group(1) != run_id:
                            continue

                        level = "INFO"
                        for lvl in ("CRITICAL", "ERROR", "WARNING", "SUCCESS", "INFO", "DEBUG"):
                            if f"| {lvl}" in line:
                                level = lvl
                                break
                        # Prioritize warnings, errors, transitions, or explicit run_id mentions
                        if level not in ("ERROR", "CRITICAL", "WARNING") and run_id not in full_block and "[TRANSITION]" not in full_block and "Traceback" not in full_block:
                            continue

                        clean_msg = self.redactor.redact_text(full_block)
                        key = (t_iso or "", clean_msg[:180])
                        if key not in seen_keys:
                            seen_keys.add(key)
                            collected.append({
                                "timestamp_utc": t_iso,
                                "timestamp_epoch": t_ep,
                                "level": level,
                                "source": self.redactor.redact_filename(lf.name),
                                "message": clean_msg,
                            })
                        if len(collected) >= max_total_entries:
                            truncated = True
                            break
                except Exception as lf_exc:
                    logger.debug(f"[DIAGNOSTIC_EXPORT] Log read note for {lf.name}: {lf_exc}")
                if len(collected) >= max_total_entries:
                    break

        collected.sort(key=lambda e: (e.get("timestamp_epoch") or float("inf"), str(e.get("source") or "")))
        meta = {
            "entries_count": len(collected),
            "files_inspected": files_inspected,
            "truncated": truncated,
            "run_scoped": True,
        }
        return collected, meta

    def _collect_system_diagnostics(self, in_memory_matches: bool) -> Dict[str, Any]:
        """Collect strictly passive, offline-safe system & service diagnostics (no live network probes)."""
        telemetry: Dict[str, Any] = {}
        try:
            from modules.control_center.system_monitor import SystemMonitor
            telemetry = {
                "cpu": SystemMonitor.get_cpu_telemetry(),
                "memory": SystemMonitor.get_memory_telemetry(),
                "disk": SystemMonitor.get_disk_telemetry(self.project_root),
                "gpu": SystemMonitor.get_gpu_telemetry(),
                "processes": SystemMonitor.get_active_tai_processes(),
            }
            telemetry["health"] = SystemMonitor.get_system_health(telemetry)
        except Exception as exc:
            telemetry = {"error": str(exc)}

        # Passive OIS status (no network call)
        ois_info: Dict[str, Any] = {"integration_mode": "OPTIONAL", "status": "UNAVAILABLE"}
        try:
            from modules.ois_client import get_ois_integration_mode, is_ois_required, is_ois_unconfigured
            ois_req = is_ois_required()
            ois_unconf = is_ois_unconfigured()
            cached_ois = None
            if self.pm and getattr(self.pm, "readiness_mgr", None):
                try:
                    snap = self.pm.readiness_mgr.get_status_snapshot() if hasattr(self.pm.readiness_mgr, "get_status_snapshot") else None
                    if isinstance(snap, dict):
                        cached_ois = snap.get("ois")
                except Exception:
                    pass
            ois_info = {
                "integration_mode": get_ois_integration_mode(),
                "required": ois_req,
                "unconfigured": ois_unconf,
                "status": "DISCONNECTED_OPTIONAL" if not ois_req else "UNVERIFIED_REQUIRED",
                "cached_snapshot": cached_ois,
                "note": "Export does not issue live HTTP probes; OIS remains an optional external product.",
            }
        except Exception as exc:
            ois_info = {"integration_mode": "OPTIONAL", "status": "UNAVAILABLE", "error": str(exc)}

        # Passive Gemini account pool health / quarantine / capability provenance (no browser launch, no cookies exported)
        gemini_accounts: List[Dict[str, Any]] = []
        try:
            from modules.gemini_account_router import (
                check_profile_google_auth_cookies,
                get_account_persisted_capability,
                is_account_quarantined,
            )
            from modules.config import (
                ACCOUNT_1_PROFILE_DIR,
                ACCOUNT_2_PROFILE_DIR,
                ACCOUNT_3_PROFILE_DIR,
                ACCOUNT_4_PROFILE_DIR,
            )
            for acc_id, p_dir in (
                ("ACCOUNT_1", ACCOUNT_1_PROFILE_DIR),
                ("ACCOUNT_2", ACCOUNT_2_PROFILE_DIR),
                ("ACCOUNT_3", ACCOUNT_3_PROFILE_DIR),
                ("ACCOUNT_4", ACCOUNT_4_PROFILE_DIR),
            ):
                p_path = Path(p_dir)
                exists = p_path.exists()
                has_cookies = False
                if exists:
                    try:
                        has_cookies, _ = check_profile_google_auth_cookies(p_path)
                    except Exception:
                        has_cookies = (p_path / "Default" / "Network" / "Cookies").exists()
                is_q, q_reason = is_account_quarantined(acc_id)
                if not is_q and exists:
                    is_q, q_reason = is_account_quarantined(p_path)
                cap = get_account_persisted_capability(acc_id) or {}
                in_mem_cap = None
                if in_memory_matches and self.pm and isinstance(getattr(self.pm, "_account_capability_evidence", None), dict):
                    ev = self.pm._account_capability_evidence.get(acc_id)
                    if ev is not None:
                        in_mem_cap = ev.to_dict() if hasattr(ev, "to_dict") else (dict(ev) if isinstance(ev, dict) else str(ev))
                from modules.gemini_account_router import get_account_release_status, resolve_masked_account_identity
                rel_st = get_account_release_status(acc_id) or {}
                masked_ident = resolve_masked_account_identity(acc_id, p_path)
                gemini_accounts.append({
                    "account_id": acc_id,
                    "account_identity": masked_ident,
                    "profile_dir": str(p_path),
                    "profile_configured": exists,
                    "has_cookies": bool(has_cookies),
                    "quarantined": bool(is_q),
                    "quarantine_reason": q_reason,
                    "operator_released": bool(rel_st.get("operator_released", False)) and not bool(is_q),
                    "eligible_for_generation": bool(exists and not is_q and (cap.get("is_ready") is True or bool(rel_st.get("operator_released")))),
                    "persisted_capability": cap,
                    "in_memory_capability": in_mem_cap,
                })
        except Exception as exc:
            gemini_accounts = [{"error": f"Failed reading Gemini account router state: {exc}"}]

        # Passive Titan registry metadata (never passwords, never vault blobs)
        titan_accounts_info: List[Dict[str, Any]] = []
        try:
            titan_reg_path = self.data_dir / "credentials" / "titan_accounts.json"
            tdata, terr = _safe_read_json(titan_reg_path)
            if isinstance(tdata, dict):
                for acc in tdata.get("accounts", []):
                    if not isinstance(acc, dict):
                        continue
                    meta = dict(acc.get("metadata") or {})
                    titan_accounts_info.append({
                        "account_id": acc.get("id"),
                        "email_masked": mask_email_address(acc.get("email")),
                        "email_domain": extract_email_domain(acc.get("email")),
                        "display_name": acc.get("display_name"),
                        "enabled": bool(acc.get("enabled", True)),
                        "status": acc.get("status"),
                        "last_verified_at": acc.get("last_verified_at"),
                        "last_verification_result": meta.get("last_verification_result"),
                    })
        except Exception as exc:
            titan_accounts_info = [{"error": str(exc)}]

        # Passive SQLite DB health (PRAGMA quick_check read-only, never writes)
        db_checks: Dict[str, Any] = {}
        for db_name, rel_p in (
            ("authoritative_jobs.db", self.data_dir / "authoritative_jobs.db"),
            ("worker_portal.db", self.data_dir / "worker_portal.db"),
            ("outbox.db", self.data_dir / "runtime" / "outbox.db"),
            ("generation_v2.db", self.data_dir / "runtime" / "generation_v2.db"),
        ):
            if not rel_p.exists():
                db_checks[db_name] = {"exists": False, "status": "MISSING"}
                continue
            con = _open_sqlite_readonly(rel_p)
            if not con:
                db_checks[db_name] = {"exists": True, "status": "UNREADABLE"}
                continue
            try:
                qc = con.execute("PRAGMA quick_check;").fetchone()
                db_checks[db_name] = {
                    "exists": True,
                    "size_bytes": rel_p.stat().st_size,
                    "status": "OK" if (qc and qc[0] == "ok") else f"CHECK:{qc[0] if qc else 'UNKNOWN'}",
                }
            except Exception as exc:
                db_checks[db_name] = {"exists": True, "status": f"ERROR: {exc}"}
            finally:
                con.close()

        cleanup_data, _ = _safe_read_json(self.data_dir / "runtime" / "cleanup_reports" / "latest_cleanup_report.json")
        prompt_hash_info = _resolve_master_prompt_hash()

        return self.redactor.redact_json({
            "environment": {
                "python_version": sys.version.split()[0],
                "platform": platform.platform(),
                "project_root": str(self.project_root),
                "master_prompt_hash": prompt_hash_info,
            },
            "hardware_and_processes": telemetry,
            "services": {
                "ois": ois_info,
                "gemini_pool": gemini_accounts,
                "titan_accounts": titan_accounts_info,
                "databases": db_checks,
            },
            "latest_cleanup_report": cleanup_data,
        })

    def _collect_test_results(self, run_id: str) -> Dict[str, Any]:
        """Collect genuine validation/test artifacts on disk without fabricating test runs."""
        evidence_files: List[Dict[str, Any]] = []
        candidates: List[Path] = []

        te_dir = self.project_root / "test_evidence"
        if te_dir.exists() and te_dir.is_dir():
            for p in sorted(te_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in (".json", ".txt", ".log") and not _is_path_sensitive(p):
                    candidates.append(p)

        for p in sorted(self.data_dir.glob("*validation_report*.json")):
            if not _is_path_sensitive(p):
                candidates.append(p)

        run_scoped_found = False
        for p in candidates[:25]:
            stat = p.stat() if p.exists() else None
            entry: Dict[str, Any] = {
                "filename": self.redactor.redact_filename(p.name),
                "size_bytes": stat.st_size if stat else 0,
                "modified_at_utc": _parse_timestamp_utc(stat.st_mtime)[0] if stat else None,
                "run_id_matched": False,
            }
            if p.suffix.lower() == ".json":
                parsed, err = _safe_read_json(p)
                if err:
                    entry["read_error"] = err
                elif isinstance(parsed, dict):
                    p_rid = parsed.get("run_id")
                    entry["run_id"] = p_rid
                    entry["run_id_matched"] = bool(p_rid == run_id)
                    if p_rid == run_id:
                        run_scoped_found = True
                    entry["summary_keys"] = sorted(list(parsed.keys()))[:25]
                    if "status" in parsed:
                        entry["status"] = parsed.get("status")
                    if "summary" in parsed:
                        entry["summary"] = parsed.get("summary")
            evidence_files.append(entry)

        return self.redactor.redact_json({
            "run_id": run_id,
            "run_scoped_test_results_found": run_scoped_found,
            "status": "COLLECTED" if run_scoped_found else "NO_RUN_SCOPED_TEST_RESULTS",
            "note": (
                "Genuine test/validation records found on disk are indexed here; "
                "no synthetic test outcomes are fabricated during export."
            ),
            "workspace_validation_artifacts": evidence_files,
        })

    def collect_run_evidence(self, requested_run_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Collect complete, redacted, run-scoped diagnostic evidence for a single pipeline run.
        Returns a structured dictionary ready for Markdown rendering and ZIP bundling.
        """
        target_run_id = self.resolve_target_run_id(requested_run_id)
        export_ts_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()

        missing_evidence: List[str] = []
        warnings: List[str] = []
        collection_status: Dict[str, str] = {}

        in_memory_matches = bool(
            self._has_started_in_memory_run(self.pm)
            and str(getattr(self.pm, "_current_run_id", "")) == target_run_id
        )

        # ------------------------------------------------------------------
        # 1. Load Run-Scoped State, Summary, and Recoverable Snapshots
        # ------------------------------------------------------------------
        active_state: Optional[Dict[str, Any]] = None
        for ap in self._candidate_active_state_paths():
            d, err = _safe_read_json(ap)
            if err:
                warnings.append(err)
            if isinstance(d, dict) and d.get("run_id") == target_run_id:
                active_state = d
                break

        summary_data: Optional[Dict[str, Any]] = None
        recoverable_snapshot: Optional[Dict[str, Any]] = None

        if in_memory_matches and self.pm:
            try:
                summary_data = self.pm.get_run_results(run_id=target_run_id)
            except Exception as exc:
                warnings.append(f"Failed reading in-memory get_run_results: {exc}")

        if not summary_data and self.pm and getattr(self.pm, "_last_completed_run_id", None) == target_run_id:
            if isinstance(getattr(self.pm, "_last_completed_results", None), dict):
                summary_data = dict(self.pm._last_completed_results)

        for hdir in self._candidate_run_history_dirs():
            if not summary_data:
                for fname in (f"{target_run_id}.json", f"{target_run_id}_interrupted_summary.json"):
                    d, err = _safe_read_json(hdir / fname)
                    if err:
                        warnings.append(err)
                    if isinstance(d, dict) and (d.get("run_id") == target_run_id or "creators" in d):
                        summary_data = d
                        break
            if not recoverable_snapshot:
                rs, rerr = _safe_read_json(hdir / f"{target_run_id}_recoverable_snapshot.json")
                if rerr:
                    warnings.append(rerr)
                if isinstance(rs, dict) and (rs.get("run_id") == target_run_id or not rs.get("run_id")):
                    recoverable_snapshot = rs

        if not summary_data:
            for sp in self._candidate_summary_paths():
                d, err = _safe_read_json(sp)
                if err:
                    warnings.append(err)
                if isinstance(d, dict) and d.get("run_id") == target_run_id:
                    summary_data = d
                    break

        runtime_manifest: Optional[Dict[str, Any]] = None
        rt_dir = self.data_dir / "runtime" / "runs" / target_run_id
        if rt_dir.exists() and rt_dir.is_dir():
            from modules.runtime_cleanup import load_or_recover_run_manifest
            from dataclasses import asdict as _dc_asdict
            for mname in ("run_manifest.json", "manifest.json"):
                md, merr = _safe_read_json(rt_dir / mname)
                if merr:
                    warnings.append(merr)
                if isinstance(md, dict):
                    runtime_manifest = md
                    break
            if runtime_manifest is None:
                rec_m, rec_info = load_or_recover_run_manifest(rt_dir)
                if rec_m is not None:
                    runtime_manifest = _dc_asdict(rec_m)
                    for note in (rec_info.get("missing_evidence") or []):
                        if note not in missing_evidence:
                            missing_evidence.append(note)
                    warnings.append(f"Recovered interrupted runtime manifest ({rec_info.get('recovery_source')}).")
            if isinstance(runtime_manifest, dict):
                for me_note in (runtime_manifest.get("missing_evidence") or []):
                    if me_note and str(me_note) not in missing_evidence:
                        missing_evidence.append(str(me_note))

        # ------------------------------------------------------------------
        # 2. Load JobRegistry Records & Events Strictly Scoped by run_id
        # ------------------------------------------------------------------
        registry_jobs: Dict[str, Dict[str, Any]] = {}
        registry_events: List[Dict[str, Any]] = []
        for db_p in self._candidate_job_registry_dbs():
            con = _open_sqlite_readonly(db_p)
            if not con:
                continue
            try:
                for row in con.execute("SELECT * FROM creator_jobs WHERE run_id = ? ORDER BY selected_at ASC", (target_run_id,)):
                    rd = dict(row)
                    vid = str(rd.get("video_id") or "").strip()
                    if vid:
                        registry_jobs[vid] = rd
                for row in con.execute(
                    "SELECT * FROM creator_job_events WHERE run_id = ? ORDER BY created_at ASC, event_id ASC",
                    (target_run_id,),
                ):
                    registry_events.append(dict(row))
                if registry_jobs or registry_events:
                    break
            except Exception as exc:
                warnings.append(f"SQLite JobRegistry query note: {exc}")
            finally:
                con.close()

        # ------------------------------------------------------------------
        # 3. Run-level Timestamps, Mode, Outcome, and State Transitions
        # ------------------------------------------------------------------
        in_mem_jobs: Dict[str, Dict[str, Any]] = dict(getattr(self.pm, "_video_jobs", {}) or {}) if in_memory_matches else {}
        in_mem_cands: List[Dict[str, Any]] = list(getattr(self.pm, "_all_selected_candidates", []) or []) if in_memory_matches else []

        state_src = active_state or recoverable_snapshot or {}
        run_started_iso, run_started_ep = _parse_timestamp_utc(
            (getattr(self.pm, "_run_started_at", None) if in_memory_matches else None)
            or state_src.get("run_started_at")
            or (runtime_manifest.get("start_time_utc") or runtime_manifest.get("start_time") if runtime_manifest else None)
        )
        gen_started_iso, gen_started_ep = _parse_timestamp_utc(
            (getattr(self.pm, "_generation_started_at", None) if in_memory_matches else None)
            or state_src.get("generation_started_at")
        )
        gen_completed_iso, gen_completed_ep = _parse_timestamp_utc(
            (getattr(self.pm, "_generation_completed_at", None) if in_memory_matches else None)
            or state_src.get("generation_completed_at")
        )
        paused_iso, paused_ep = _parse_timestamp_utc(
            (getattr(self.pm, "_paused_at", None) if in_memory_matches else None)
            or state_src.get("paused_at")
        )
        run_completed_iso, run_completed_ep = _parse_timestamp_utc(
            (getattr(self.pm, "_run_completed_at", None) if in_memory_matches else None)
            or state_src.get("run_completed_at")
            or (runtime_manifest.get("end_time_utc") or runtime_manifest.get("last_heartbeat") if runtime_manifest else None)
        )

        # Fallback start/end timestamps from registry events if run state JSON was archived/unavailable
        if registry_events:
            ev_epochs = [float(ev["created_at"]) for ev in registry_events if ev.get("created_at")]
            if ev_epochs:
                if run_started_ep is None:
                    run_started_ep = min(ev_epochs)
                    run_started_iso = _parse_timestamp_utc(run_started_ep)[0]
                if run_completed_ep is None and (summary_data or (state_src.get("workflow_state") in ("COMPLETED", "FAILED", "INTERRUPTED", "STOPPED"))):
                    run_completed_ep = max(ev_epochs)
                    run_completed_iso = _parse_timestamp_utc(run_completed_ep)[0]

        total_paused_seconds = float(
            (getattr(self.pm, "_total_paused_seconds", 0.0) if in_memory_matches else 0.0)
            or state_src.get("total_paused_seconds")
            or 0.0
        )
        duration_seconds: Optional[float] = None
        if run_started_ep is not None and run_completed_ep is not None and run_completed_ep >= run_started_ep:
            duration_seconds = round(run_completed_ep - run_started_ep, 2)

        workflow_state = str(
            (getattr(self.pm, "_workflow_state", None) if in_memory_matches else None)
            or state_src.get("workflow_state")
            or (summary_data.get("pipeline_run_state") if summary_data else None)
            or (runtime_manifest.get("status") if runtime_manifest else None)
            or "UNKNOWN"
        ).upper()
        generation_mode = (
            (self.pm.get_generation_mode_value() if in_memory_matches and hasattr(self.pm, "get_generation_mode_value") else None)
            or state_src.get("generation_mode")
            or (summary_data.get("generation_mode") if summary_data else None)
            or (runtime_manifest.get("generation_mode") if isinstance(runtime_manifest, dict) else None)
        )
        is_canary_run = bool(
            (str(generation_mode or "").strip().upper() == "GENERATION_ONLY_CANARY")
            or (isinstance(runtime_manifest, dict) and runtime_manifest.get("is_canary_run"))
            or (isinstance(state_src, dict) and state_src.get("is_canary_run"))
        )
        prohibited_stage_rejections: List[Dict[str, Any]] = []
        _seen_rej = set()
        for src_rejs in (
            runtime_manifest.get("prohibited_stage_rejections") if isinstance(runtime_manifest, dict) else None,
            state_src.get("canary_rejections") if isinstance(state_src, dict) else None,
            summary_data.get("prohibited_stage_rejections") if isinstance(summary_data, dict) else None,
            (self.pm.get_canary_rejections() if (in_memory_matches and hasattr(self.pm, "get_canary_rejections")) else None),
        ):
            if not isinstance(src_rejs, list):
                continue
            for r in src_rejs:
                if not isinstance(r, dict):
                    continue
                sig = (r.get("timestamp"), r.get("operation"), r.get("video_id"), r.get("reason"))
                if sig not in _seen_rej:
                    _seen_rej.add(sig)
                    prohibited_stage_rejections.append(dict(r))
        titan_sender_raw = (
            (self.pm.get_selected_titan_sender() if in_memory_matches and hasattr(self.pm, "get_selected_titan_sender") else None)
            or state_src.get("titan_sender")
            or (summary_data.get("titan_sender") if summary_data else None)
            or (runtime_manifest.get("titan_sender_email") if runtime_manifest else None)
        )
        titan_sender_account_id = runtime_manifest.get("titan_sender_account_id") if runtime_manifest else None
        if not titan_sender_account_id and titan_sender_raw:
            titan_reg, _ = _safe_read_json(self.data_dir / "credentials" / "titan_accounts.json")
            if isinstance(titan_reg, dict):
                for acc in titan_reg.get("accounts", []):
                    if isinstance(acc, dict) and str(acc.get("email", "")).strip().lower() == str(titan_sender_raw).strip().lower():
                        titan_sender_account_id = acc.get("id")
                        break

        # ------------------------------------------------------------------
        # 4. Assemble Cohort Video IDs (Union across authoritative run-scoped sources)
        # ------------------------------------------------------------------
        summary_creators_by_vid: Dict[str, Dict[str, Any]] = {}
        if summary_data and isinstance(summary_data.get("creators"), list):
            for c in summary_data["creators"]:
                if isinstance(c, dict) and c.get("video_id"):
                    summary_creators_by_vid[str(c["video_id"]).strip()] = dict(c)

        state_jobs_by_vid: Dict[str, Dict[str, Any]] = {}
        if isinstance(state_src.get("video_jobs"), dict):
            for vid, j in state_src["video_jobs"].items():
                if isinstance(j, dict):
                    state_jobs_by_vid[str(vid).strip()] = dict(j)

        state_cands_by_vid: Dict[str, Dict[str, Any]] = {}
        for cand_list in (in_mem_cands, state_src.get("all_selected_candidates") or []):
            for c in cand_list:
                if isinstance(c, dict) and c.get("video_id"):
                    state_cands_by_vid[str(c["video_id"]).strip()] = dict(c)

        ordered_vids: List[str] = []
        seen_vids: Set[str] = set()
        for source_keys in (
            summary_creators_by_vid.keys(),
            state_jobs_by_vid.keys(),
            in_mem_jobs.keys(),
            state_cands_by_vid.keys(),
            registry_jobs.keys(),
            [str(ev.get("video_id")).strip() for ev in registry_events if ev.get("video_id")],
            (runtime_manifest.get("creators") or {}).keys() if isinstance(runtime_manifest, dict) and isinstance(runtime_manifest.get("creators"), dict) else [],
        ):
            for vid in source_keys:
                if vid and vid not in seen_vids:
                    seen_vids.add(vid)
                    ordered_vids.append(vid)

        # ------------------------------------------------------------------
        # 5. Email Research Stage Record (only if matching target_run_id)
        # ------------------------------------------------------------------
        email_stage_rec: Optional[Dict[str, Any]] = None
        if self.pm and getattr(self.pm, "email_scraper_mgr", None):
            try:
                esm = self.pm.email_scraper_mgr
                sr = getattr(esm, "_stage_record", None)
                if sr is not None and getattr(sr, "run_id", None) == target_run_id:
                    email_stage_rec = sr.to_dict() if hasattr(sr, "to_dict") else None
            except Exception:
                pass

        # ------------------------------------------------------------------
        # 6. Outbox & Generation V2 Read-Only Lookup (filtered by cohort)
        # ------------------------------------------------------------------
        outbox_by_vid: Dict[str, List[Dict[str, Any]]] = {}
        outbox_db = self.data_dir / "runtime" / "outbox.db"
        if ordered_vids and outbox_db.exists():
            con = _open_sqlite_readonly(outbox_db)
            if con:
                try:
                    placeholders = ",".join("?" for _ in ordered_vids)
                    for row in con.execute(
                        f"SELECT outreach_identity_key, campaign_id, creator_id, video_id, creator_name, "
                        f"channel_email, status, drafting_substate, retry_count, max_retries, "
                        f"mailbox_name, verified_draft_uid, created_at, updated_at, error_message "
                        f"FROM outbox_jobs WHERE video_id IN ({placeholders})",
                        ordered_vids,
                    ):
                        rd = dict(row)
                        outbox_by_vid.setdefault(str(rd["video_id"]), []).append(rd)
                except Exception as exc:
                    warnings.append(f"outbox.db read note: {exc}")
                finally:
                    con.close()

        audit_by_vid: Dict[str, List[Dict[str, Any]]] = {}
        audit_jsonl = self.data_dir / "runtime" / "production_audit.jsonl"
        if ordered_vids and audit_jsonl.exists() and audit_jsonl.is_file():
            try:
                with open(audit_jsonl, "r", encoding="utf-8", errors="replace") as afp:
                    for raw_line in afp:
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except Exception:
                            continue
                        if not isinstance(row, dict):
                            continue
                        r_vid = str(row.get("video_id") or "").strip()
                        if r_vid not in seen_vids:
                            continue
                        _, rec_ep = _parse_timestamp_utc(row.get("timestamp_utc"))
                        if run_started_ep is not None and rec_ep is not None:
                            if rec_ep < (run_started_ep - 60.0):
                                continue
                            if run_completed_ep is not None and rec_ep > (run_completed_ep + 120.0):
                                continue
                        audit_entry = {
                            "video_id": r_vid,
                            "timestamp_utc": row.get("timestamp_utc"),
                            "status": row.get("status"),
                            "titan_draft_id": row.get("titan_draft_id"),
                            "recipient_email_masked": mask_email_address(row.get("recipient_email")) if row.get("recipient_email") else None,
                            "error_message": self.redactor.redact_text(str(row.get("error_message"))) if row.get("error_message") else None,
                            "metrics": self.redactor.redact_value(row.get("metrics") or {}),
                        }
                        bucket = audit_by_vid.setdefault(r_vid, [])
                        if len(bucket) < 25:
                            bucket.append(audit_entry)
            except Exception as exc:
                warnings.append(f"production_audit.jsonl read note: {exc}")

        # ------------------------------------------------------------------
        # 7. Per-Creator Comprehensive Evidence Collection
        # ------------------------------------------------------------------
        creators_evidence: List[Dict[str, Any]] = []
        submission_ledgers: Dict[str, Any] = {}
        qa_audits: Dict[str, Any] = {}
        email_research_records: Dict[str, Any] = {}
        deliverables_inventory: Dict[str, Any] = {}
        draft_outcomes: Dict[str, Any] = {}
        metadata_thumbnail_records: Dict[str, Any] = {}

        # Optional Module 0B snapshot when inspecting current run
        mod0b_sel_state, _ = _safe_read_json(self.data_dir / "module0b_selection_state.json")
        mod0b_selections, _ = _safe_read_json(self.data_dir / "module_0b_selections.json")

        for vid in ordered_vids:
            try:
                safe_vid = validate_safe_video_id(vid)
            except Exception:
                safe_vid = re.sub(r"[^A-Za-z0-9_-]", "_", vid)

            s_row = summary_creators_by_vid.get(vid, {})
            j_row = in_mem_jobs.get(vid) or state_jobs_by_vid.get(vid, {})
            c_row = state_cands_by_vid.get(vid, {})
            r_row = registry_jobs.get(vid, {})
            vid_events = [ev for ev in registry_events if str(ev.get("video_id") or "") == vid]

            merged: Dict[str, Any] = {}
            merged.update(c_row)
            merged.update(r_row)
            merged.update(j_row)
            merged.update(s_row)

            channel_name = (
                merged.get("channel_name")
                or merged.get("creator_name")
                or merged.get("uploader")
                or f"Creator {safe_vid[:6]}"
            )
            video_title = merged.get("video_title") or merged.get("title") or f"Video {safe_vid}"
            raw_email = merged.get("email")
            if raw_email in ("Not Found", "Not Disclosed"):
                raw_email = None
            has_email = bool(merged.get("has_email") or (raw_email and "@" in str(raw_email)))
            email_domain = extract_email_domain(raw_email) if has_email else None

            # Stage 0 / contact discovery cache
            contact_cache, cc_err = _safe_read_json(self.data_dir / "cache" / "contact_discovery" / f"{safe_vid}.json")
            if cc_err:
                warnings.append(cc_err)

            # Metadata JSON
            meta_json, meta_err = _safe_read_json(self.data_dir / "metadata" / f"{safe_vid}.json")
            if meta_err:
                warnings.append(meta_err)

            # QA dir artifacts (strictly read-only, skip body/secrets)
            qa_dir = self.data_dir / "qa" / safe_vid
            ledger_data, led_err = _safe_read_json(qa_dir / "gemini_submission_record.json")
            pre_diag_data, pre_diag_err = _safe_read_json(qa_dir / "pre_submission_diagnostic.json")
            tombstone_data, tomb_err = _safe_read_json(qa_dir / "policy_refusal_tombstone.json")
            clar_data, clar_err = _safe_read_json(qa_dir / "gemini_clarification_record.json")
            alt_concept, alt_err = _safe_read_json(qa_dir / "safe_alternative_concept.json")
            qa_rep, qa_err = _safe_read_json(qa_dir / "qa_report.json")
            creative_rep, cqa_err = _safe_read_json(qa_dir / "creative_qa_report.json")
            p5_audit, p5_err = _safe_read_json(qa_dir / "p5_factual_audit_report.json")
            ctrl_summary, ctrl_err = _safe_read_json(qa_dir / "controller_summary.json")
            draft_res_json, dr_err = _safe_read_json(qa_dir / "email_draft_result.json")
            assets_manifest, am_err = _safe_read_json(self.data_dir / "extracted_assets" / safe_vid / "manifest.json")
            for artifact_err in (led_err, pre_diag_err, tomb_err, clar_err, alt_err, qa_err, cqa_err, p5_err, ctrl_err, dr_err, am_err):
                if artifact_err:
                    warnings.append(f"[{safe_vid}] {artifact_err}")

            # Personalized message metadata ONLY (never export full email body)
            pmsg_path = None
            for cand_pmsg in (qa_dir / f"{safe_vid}_personalized_message.json", qa_dir / "personalized_message.json"):
                if cand_pmsg.exists():
                    pmsg_path = cand_pmsg
                    break
            pmsg_raw, _ = _safe_read_json(pmsg_path)
            pmsg_meta: Optional[Dict[str, Any]] = None
            if isinstance(pmsg_raw, dict):
                pmsg_meta = {
                    "exists": True,
                    "status": pmsg_raw.get("status"),
                    "subject_line": pmsg_raw.get("subject_line"),
                    "email_composition_method": pmsg_raw.get("email_composition_method"),
                    "has_message_body": bool(pmsg_raw.get("message_body")),
                    "message_body_length": len(str(pmsg_raw.get("message_body") or "")),
                    "message_body": "[REDACTED_EMAIL_BODY]",
                }

            # Run provenance check for shared per-video ledger & draft files
            ledger_provenance = "MISSING"
            if isinstance(ledger_data, dict):
                l_rid = ledger_data.get("run_id")
                _, l_ep = _parse_timestamp_utc(ledger_data.get("updated_at") or ledger_data.get("created_at"))
                if l_rid == target_run_id:
                    ledger_provenance = "MATCHED_RUN_ID"
                elif l_rid and l_rid != target_run_id:
                    ledger_provenance = f"PRIOR_OR_OTHER_RUN ({l_rid})"
                elif run_started_ep and l_ep and (run_started_ep - 120.0) <= l_ep <= ((run_completed_ep or l_ep) + 120.0):
                    ledger_provenance = "MATCHED_RUN_TIME_WINDOW"
                else:
                    ledger_provenance = "UNSCOPED_ON_DISK"

            draft_provenance = "MISSING"
            if isinstance(draft_res_json, dict):
                mid = str(draft_res_json.get("message_id") or "")
                _, d_ep = _parse_timestamp_utc(draft_res_json.get("created_at"))
                if f"-{target_run_id}-" in mid or target_run_id in mid:
                    draft_provenance = "MATCHED_RUN_ID"
                elif run_started_ep and d_ep and (run_started_ep - 120.0) <= d_ep <= ((run_completed_ep or d_ep) + 120.0):
                    draft_provenance = "MATCHED_RUN_TIME_WINDOW"
                else:
                    draft_provenance = "UNSCOPED_OR_OTHER_RUN"

            # Inspect disk visual deliverables read-only
            src_thumb_candidates = [
                Path(j_row["source_thumbnail_path"]) if j_row.get("source_thumbnail_path") else None,
                self.data_dir / "thumbnails" / f"{safe_vid}.jpg",
                self.data_dir / "thumbnails" / f"{safe_vid}.png",
                self.data_dir / "thumbnails" / f"{safe_vid}.webp",
                qa_dir / f"{safe_vid}_source.jpg",
                qa_dir / f"{safe_vid}_source.png",
            ]
            src_thumb_path = next((p for p in src_thumb_candidates if p and p.exists() and p.is_file()), None)
            src_thumb_info = _inspect_image_file_readonly(src_thumb_path)

            gen_thumb_candidates = [
                Path(j_row["generated_thumbnail_path"]) if j_row.get("generated_thumbnail_path") else None,
                self.data_dir / "generated_thumbnails" / f"{safe_vid}.png",
                qa_dir / f"{safe_vid}_redesign.png",
                qa_dir / f"{safe_vid}.png",
                self.data_dir / "compositions" / safe_vid / "native_thumbnail.png",
            ]
            gen_thumb_path = next((p for p in gen_thumb_candidates if p and p.exists() and p.is_file()), None)
            gen_thumb_info = _inspect_image_file_readonly(gen_thumb_path)

            ba_candidates = [
                Path(j_row["before_after_path"]) if j_row.get("before_after_path") else None,
                qa_dir / f"{safe_vid}_before_after.png",
                self.data_dir / "generated_thumbnails" / f"{safe_vid}_before_after.png",
            ]
            ba_path = next((p for p in ba_candidates if p and p.exists() and p.is_file()), None)
            ba_info = _inspect_image_file_readonly(ba_path)

            yt_candidates = [
                qa_dir / f"{safe_vid}_youtube_mockup.png",
                qa_dir / "mockup.png",
                self.data_dir / "generated_thumbnails" / f"{safe_vid}_youtube_mockup.png",
            ]
            yt_path = next((p for p in yt_candidates if p and p.exists() and p.is_file()), None)
            yt_info = _inspect_image_file_readonly(yt_path)

            diag_category = classify_creator_outcome(merged)
            # Check recovery history or retry attempts
            retry_events = [
                ev for ev in vid_events
                if any(k in str(ev.get("event_type", "")).upper() for k in ("RETRY", "RECLAIM", "RESURRECT"))
            ]
            attempt_count = int(r_row.get("attempt_count") or merged.get("attempt_count") or (1 if vid_events else 0))

            fail_reason_text = str(merged.get("failure_reason") or merged.get("error") or "")
            raw_st_text = str(merged.get("status") or "").upper()
            is_known_pre_sub = bool(
                isinstance(pre_diag_data, dict)
                or isinstance(tombstone_data, dict)
                or raw_st_text in ("SKIPPED", "SKIPPED_NO_EMAIL", "NO_EMAIL_FOUND", "INVALID_VIDEO_IDENTITY", "OIS_OUTREACH_INELIGIBLE")
                or any(
                    tok in fail_reason_text.upper()
                    for tok in (
                        "NEON_HIGH_UNAVAILABLE",
                        "ACCOUNT_CAPABILITY_UNCONFIRMED",
                        "ACCOUNT_CAPABILITY_PREFLIGHT_FAILED",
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
            if isinstance(ledger_data, dict):
                ledger_expected = True
                ledger_status = "RECORDED"
                ledger_diagnosis = f"Submission ledger recorded (state={ledger_data.get('state')}, provenance={ledger_provenance})."
            elif isinstance(pre_diag_data, dict):
                ledger_expected = bool(pre_diag_data.get("ledger_expected", False))
                ledger_status = "PRE_SUBMISSION_ABORTED"
                ledger_diagnosis = (
                    f"Pre-submission failure recorded at stage={pre_diag_data.get('stage')} "
                    f"({pre_diag_data.get('capability_status') or pre_diag_data.get('failure_classification')}); "
                    "aborted before upload and submission intent (ledger_expected=False)."
                )
            elif is_known_pre_sub:
                ledger_expected = False
                ledger_status = "PRE_SUBMISSION_ABORTED"
                ledger_diagnosis = (
                    f"Aborted before thumbnail upload / Gemini submission intent ({fail_reason_text or raw_st_text}); "
                    "no submission ledger expected (ledger_expected=False)."
                )
            else:
                ledger_expected = True
                ledger_status = "MISSING"
                ledger_diagnosis = "No gemini_submission_record.json or pre_submission_diagnostic.json found on disk."

            # Build structured stage snapshots for this creator
            creators_evidence.append({
                "video_id": vid,
                "channel_id": merged.get("channel_id") or (meta_json.get("channel_id") if isinstance(meta_json, dict) else None),
                "channel_name": channel_name,
                "channel_handle": merged.get("channel_handle"),
                "video_title": video_title,
                "video_url": merged.get("video_url") or f"https://www.youtube.com/watch?v={vid}",
                "diagnostic_category": diag_category,
                "raw_status": merged.get("status"),
                "result_category": merged.get("result_category"),
                "admission_status": merged.get("admission_status"),
                "worker": merged.get("worker"),
                "duration_seconds": merged.get("duration_seconds"),
                "failure_stage": merged.get("failure_stage"),
                "failure_reason": merged.get("failure_reason") or merged.get("error"),
                "review_reason": merged.get("review_reason"),
                "skip_reason": merged.get("skip_reason"),
                "recovery_action": merged.get("recovery_action"),
                "is_refusal": bool(merged.get("is_refusal") or diag_category == "POLICY_BLOCKED"),
                "is_reused": bool(merged.get("is_reused")),
                "email_research": {
                    "has_email": has_email,
                    "email_masked": mask_email_address(raw_email) if has_email else None,
                    "email_domain": email_domain,
                    "research_state": r_row.get("research_state") or merged.get("email_status"),
                    "discovery_method": merged.get("discovery_method") or (contact_cache.get("discovery_method") if isinstance(contact_cache, dict) else None),
                    "discovery_source": r_row.get("discovery_source") or (contact_cache.get("discovery_source") if isinstance(contact_cache, dict) else None),
                    "discovery_platform": r_row.get("discovery_platform") or (contact_cache.get("discovery_platform") if isinstance(contact_cache, dict) else None),
                    "search_account_id": merged.get("search_account_id") or r_row.get("search_account_id"),
                    "attempt_count": attempt_count,
                    "failure_reason": merged.get("email_failure_reason") or r_row.get("failure_reason") or r_row.get("error_message"),
                },
                "gemini_generation": {
                    "generation_status": merged.get("thumbnail_generation_status") or merged.get("generation_status"),
                    "account_id": merged.get("gemini_account") or (ledger_data.get("account_id") if isinstance(ledger_data, dict) and ledger_provenance.startswith("MATCHED") else None),
                    "lease_id": merged.get("gemini_lease_id"),
                    "p5_input_strategy": merged.get("p5_input_strategy"),
                    "ledger_present": isinstance(ledger_data, dict),
                    "ledger_expected": ledger_expected,
                    "ledger_status": ledger_status,
                    "ledger_diagnosis": ledger_diagnosis,
                    "ledger_provenance": ledger_provenance,
                    "ledger_state": ledger_data.get("state") if isinstance(ledger_data, dict) else None,
                    "pre_submission_diagnostic_present": isinstance(pre_diag_data, dict),
                    "pre_submission_diagnostic": pre_diag_data,
                    "policy_tombstone_present": isinstance(tombstone_data, dict),
                    "safe_alternative_concept_present": isinstance(alt_concept, dict) or bool(merged.get("safe_alternative_concept")),
                },
                "outreach_and_titan": {
                    "outreach_status": merged.get("outreach_status"),
                    "outreach_draft_status": merged.get("outreach_draft_status"),
                    "draft_status": merged.get("draft_status") or merged.get("titan_draft_status"),
                    "has_draft": bool(merged.get("has_draft")),
                    "titan_draft_id": merged.get("titan_draft_id"),
                    "titan_draft_uid": merged.get("titan_draft_uid"),
                    "ois_decision": merged.get("ois_decision"),
                    "ois_cooldown_status": merged.get("ois_cooldown_status"),
                    "ois_ineligible_reason": merged.get("ois_ineligible_reason"),
                    "draft_result_provenance": draft_provenance,
                    "personalized_message": pmsg_meta,
                },
                "deliverables": {
                    "source_thumbnail": src_thumb_info,
                    "generated_thumbnail": gen_thumb_info,
                    "before_after": ba_info,
                    "youtube_mockup": yt_info,
                    "has_source_thumbnail": bool(merged.get("has_source_thumbnail") or src_thumb_info.get("exists")),
                    "has_generated_thumbnail": bool(merged.get("has_generated_thumbnail") or gen_thumb_info.get("exists")),
                    "has_before_after": bool(merged.get("has_before_after") or ba_info.get("exists")),
                    "has_youtube_mockup": bool(yt_info.get("exists")),
                },
                "retry_events_count": len(retry_events),
            })

            email_research_records[vid] = {
                "video_id": vid,
                "channel_name": channel_name,
                "selection_state": r_row.get("selection_state") or "SELECTED",
                "confirmation_state": r_row.get("confirmation_state"),
                "research_state": r_row.get("research_state") or merged.get("email_status"),
                "has_email": has_email,
                "email_masked": mask_email_address(raw_email) if has_email else None,
                "email_domain": email_domain,
                "discovery_source": r_row.get("discovery_source") or (contact_cache.get("discovery_source") if isinstance(contact_cache, dict) else None),
                "discovery_platform": r_row.get("discovery_platform") or (contact_cache.get("discovery_platform") if isinstance(contact_cache, dict) else None),
                "discovery_path": r_row.get("discovery_path") or (contact_cache.get("discovery_path") if isinstance(contact_cache, dict) else None),
                "all_discovery_paths": contact_cache.get("all_discovery_paths") if isinstance(contact_cache, dict) else [],
                "platforms_accessible": contact_cache.get("platforms_accessible") if isinstance(contact_cache, dict) else {},
                "discovery_method": merged.get("discovery_method") or (contact_cache.get("discovery_method") if isinstance(contact_cache, dict) else None),
                "search_status": r_row.get("search_status") or (contact_cache.get("search_status") if isinstance(contact_cache, dict) else None),
                "search_account_id": r_row.get("search_account_id") or merged.get("search_account_id"),
                "reveal_attempted": contact_cache.get("reveal_attempted") if isinstance(contact_cache, dict) else None,
                "reveal_succeeded": contact_cache.get("reveal_succeeded") if isinstance(contact_cache, dict) else None,
                "is_system_failure": bool(r_row.get("is_system_failure")),
                "error_category": r_row.get("error_category"),
                "error_message": merged.get("email_failure_reason") or r_row.get("error_message") or r_row.get("failure_reason"),
                "duration_seconds": r_row.get("duration_seconds") or (contact_cache.get("duration_seconds") if isinstance(contact_cache, dict) else None),
                "stage_record_entry": (email_stage_rec.get("creator_results") or {}).get(vid) if isinstance(email_stage_rec, dict) else None,
            }

            metadata_thumbnail_records[vid] = {
                "video_id": vid,
                "channel_id": merged.get("channel_id") or (meta_json.get("channel_id") if isinstance(meta_json, dict) else None),
                "channel_name": channel_name,
                "metadata_file_present": isinstance(meta_json, dict),
                "metadata_status": meta_json.get("status") if isinstance(meta_json, dict) else "MISSING",
                "metadata_title": meta_json.get("title") if isinstance(meta_json, dict) else None,
                "metadata_uploader": meta_json.get("uploader") if isinstance(meta_json, dict) else None,
                "identity_status": merged.get("identity_status") or ("INVALID_VIDEO_IDENTITY" if merged.get("status") == "INVALID_VIDEO_IDENTITY" else "UNRECORDED"),
                "source_thumbnail": src_thumb_info,
                "extracted_assets_manifest_present": isinstance(assets_manifest, dict),
                "processing_error": merged.get("failure_reason") if merged.get("failure_stage") in ("Authoritative Metadata Extraction", "Identity Validation", "Thumbnail Download") else None,
            }

            submission_ledgers[vid] = {
                "video_id": vid,
                "provenance": ledger_provenance,
                "ledger_present": isinstance(ledger_data, dict),
                "ledger_expected": ledger_expected,
                "ledger_status": ledger_status,
                "ledger_diagnosis": ledger_diagnosis,
                "record": ledger_data,
                "pre_submission_diagnostic": pre_diag_data,
                "policy_refusal_tombstone": tombstone_data,
                "clarification_record": clar_data,
                "safe_alternative_concept": alt_concept or merged.get("safe_alternative_concept"),
            }

            qa_audits[vid] = {
                "video_id": vid,
                "qa_report": qa_rep,
                "creative_qa_report": creative_rep,
                "p5_factual_audit_report": p5_audit,
                "controller_summary": ctrl_summary,
            }

            missing_expected: List[str] = []
            if diag_category in ("SUCCESS", "RECOVERED") or merged.get("has_generated_thumbnail"):
                if not src_thumb_info.get("exists"):
                    missing_expected.append("source_thumbnail")
                if not gen_thumb_info.get("exists"):
                    missing_expected.append("generated_thumbnail")
                if not ba_info.get("exists"):
                    missing_expected.append("before_after_composite")
                if not yt_info.get("exists"):
                    missing_expected.append("youtube_mockup")
                if has_email and not merged.get("has_draft") and merged.get("outreach_status") != "OIS_OUTREACH_INELIGIBLE":
                    missing_expected.append("titan_draft")

            deliverables_inventory[vid] = {
                "video_id": vid,
                "channel_name": channel_name,
                "diagnostic_category": diag_category,
                "source_thumbnail": src_thumb_info,
                "generated_thumbnail": gen_thumb_info,
                "before_after": ba_info,
                "youtube_mockup": yt_info,
                "personalized_message": pmsg_meta,
                "missing_expected_artifacts": missing_expected,
            }

            draft_outcomes[vid] = {
                "video_id": vid,
                "channel_name": channel_name,
                "titan_sender_account_id": titan_sender_account_id,
                "titan_sender_masked": mask_email_address(titan_sender_raw) if titan_sender_raw else None,
                "has_email": has_email,
                "outreach_status": merged.get("outreach_status"),
                "outreach_draft_status": merged.get("outreach_draft_status"),
                "draft_status": merged.get("draft_status") or merged.get("titan_draft_status"),
                "has_draft": bool(merged.get("has_draft")),
                "titan_draft_id": merged.get("titan_draft_id"),
                "titan_draft_uid": merged.get("titan_draft_uid"),
                "ois_decision": merged.get("ois_decision"),
                "ois_cooldown_status": merged.get("ois_cooldown_status"),
                "ois_ineligible_reason": merged.get("ois_ineligible_reason"),
                "attachment_validation": {
                    "cleaned_thumbnail_status": gen_thumb_info.get("status"),
                    "before_after_status": ba_info.get("status"),
                    "youtube_mockup_status": yt_info.get("status"),
                    "all_three_present_and_verified": bool(
                        gen_thumb_info.get("status") == "VERIFIED"
                        and ba_info.get("status") == "VERIFIED"
                        and yt_info.get("status") == "VERIFIED"
                    ),
                },
                "disk_draft_result_provenance": draft_provenance,
                "disk_draft_result": draft_res_json,
                "outbox_records": outbox_by_vid.get(vid, []),
                "production_audit_records": audit_by_vid.get(vid, []),
                "error_message": merged.get("failure_reason") if merged.get("failure_stage") in ("Titan Draft", "OIS Outreach Gate", "Artifact Validation") else (draft_res_json.get("error_message") if isinstance(draft_res_json, dict) and draft_provenance.startswith("MATCHED") else None),
            }

        # ------------------------------------------------------------------
        # 8. Logs, EventManager, and AttentionEvents (Run-Scoped)
        # ------------------------------------------------------------------
        run_logs, logs_meta = self._collect_run_scoped_logs(
            run_id=target_run_id,
            start_epoch=run_started_ep,
            end_epoch=run_completed_ep,
            in_memory_matches=in_memory_matches,
        )

        event_bus_events: List[Dict[str, Any]] = []
        if self.pm and getattr(self.pm, "event_manager", None):
            try:
                for ev in self.pm.event_manager.get_recent_events(limit=500):
                    ev_meta = ev.get("metadata") or {}
                    ev_rid = ev_meta.get("run_id") or (ev.get("data") or {}).get("run_id")
                    if ev_rid and ev_rid != target_run_id:
                        continue
                    if ev_rid == target_run_id or (in_memory_matches and ev.get("event") != "LOG_EMITTED"):
                        event_bus_events.append(ev)
            except Exception as exc:
                warnings.append(f"EventManager read note: {exc}")

        attention_events: List[Dict[str, Any]] = []
        if self.pm and getattr(self.pm, "state_manager", None) and hasattr(self.pm.state_manager, "get_attention_events"):
            try:
                for aev in self.pm.state_manager.get_attention_events():
                    a_vid = getattr(aev, "video_id", None)
                    _, a_ep = _parse_timestamp_utc(getattr(aev, "created_at", None))
                    in_window = bool(
                        run_started_ep
                        and a_ep
                        and (run_started_ep - 60.0) <= a_ep <= ((run_completed_ep or a_ep) + 60.0)
                    )
                    if in_memory_matches or (a_vid in seen_vids and in_window):
                        attention_events.append({
                            "event_id": getattr(aev, "event_id", None),
                            "event_type": getattr(aev, "event_type", None),
                            "creator_name": getattr(aev, "creator_name", None),
                            "video_id": a_vid,
                            "title": getattr(aev, "title", None),
                            "reason": getattr(aev, "reason", None),
                            "created_at": getattr(aev, "created_at", None),
                            "details": getattr(aev, "details", None),
                        })
            except Exception as exc:
                warnings.append(f"AttentionEvents read note: {exc}")

        # ------------------------------------------------------------------
        # 9. Build Chronological PIPELINE_TIMELINE.json
        # ------------------------------------------------------------------
        timeline: List[Dict[str, Any]] = []
        seq_counter = 0

        def _add_timeline_event(
            *,
            ts_raw: Any,
            source: str,
            stage: str,
            event_type: str,
            diagnostic_category: str,
            summary: str,
            video_id: Optional[str] = None,
            worker_id: Optional[str] = None,
            state_before: Optional[str] = None,
            state_after: Optional[str] = None,
            details: Optional[Dict[str, Any]] = None,
        ) -> None:
            nonlocal seq_counter
            seq_counter += 1
            iso, ep = _parse_timestamp_utc(ts_raw)
            timeline.append({
                "seq": seq_counter,
                "timestamp_utc": iso,
                "timestamp_epoch": ep,
                "source": source,
                "stage": stage,
                "event_type": event_type,
                "diagnostic_category": diagnostic_category,
                "video_id": video_id,
                "worker_id": worker_id,
                "state_before": state_before,
                "state_after": state_after,
                "summary": summary,
                "details": details or {},
            })

        if run_started_iso:
            _add_timeline_event(
                ts_raw=run_started_iso,
                source="pipeline_lifecycle",
                stage="PIPELINE_START",
                event_type="RUN_STARTED",
                diagnostic_category="SUCCESS",
                summary=f"Pipeline run {target_run_id} started (mode={generation_mode or 'UNSPECIFIED'}).",
            )
        if gen_started_iso:
            _add_timeline_event(
                ts_raw=gen_started_iso,
                source="pipeline_lifecycle",
                stage="OUTREACH_PIPELINE",
                event_type="GENERATION_STARTED",
                diagnostic_category="SUCCESS",
                summary="Generation/Outreach phase started.",
            )
        if paused_iso:
            _add_timeline_event(
                ts_raw=paused_iso,
                source="pipeline_lifecycle",
                stage="PAUSE",
                event_type="PIPELINE_PAUSED",
                diagnostic_category="WARNING",
                summary="Pipeline paused.",
            )
        if gen_completed_iso:
            _add_timeline_event(
                ts_raw=gen_completed_iso,
                source="pipeline_lifecycle",
                stage="GENERATION",
                event_type="GENERATION_COMPLETED",
                diagnostic_category="SUCCESS",
                summary="Generation phase completed.",
            )
        if run_completed_iso:
            cat_end = "FAILURE" if workflow_state in ("FAILED", "ERROR") else ("INCOMPLETE" if workflow_state in ("INTERRUPTED", "RECOVERABLE", "STOPPED", "PAUSED") else "SUCCESS")
            _add_timeline_event(
                ts_raw=run_completed_iso,
                source="pipeline_lifecycle",
                stage="PIPELINE_END",
                event_type=f"RUN_{workflow_state}",
                diagnostic_category=cat_end,
                summary=f"Pipeline run {target_run_id} ended in state {workflow_state}.",
            )

        for ev in registry_events:
            ev_t = str(ev.get("event_type") or "")
            s_after = str(ev.get("state_after") or "")
            if any(k in ev_t or k in s_after for k in ("FAIL", "TIMEOUT", "ERROR")):
                cat = "FAILURE"
            elif any(k in ev_t or k in s_after for k in ("CANCEL", "DESELECT", "NO_PUBLIC_EMAIL")):
                cat = "SKIPPED"
            elif any(k in ev_t for k in ("RETRY", "RECLAIM", "RESURRECT")):
                cat = "RECOVERED"
            elif "AUTH" in s_after or "BLOCKED" in s_after:
                cat = "INCOMPLETE"
            else:
                cat = "SUCCESS"
            ev_details, _ = (None, None)
            if isinstance(ev.get("details"), str) and ev["details"].strip():
                try:
                    ev_details = json.loads(ev["details"])
                except Exception:
                    ev_details = {"raw": ev["details"]}
            elif isinstance(ev.get("details"), dict):
                ev_details = ev["details"]

            _add_timeline_event(
                ts_raw=ev.get("created_at"),
                source="job_registry",
                stage="MODULE_0B_AND_EMAIL_RESEARCH",
                event_type=ev_t,
                diagnostic_category=cat,
                video_id=ev.get("video_id"),
                worker_id=ev.get("worker_id"),
                state_before=ev.get("state_before"),
                state_after=ev.get("state_after"),
                summary=f"{ev.get('video_id')}: {ev_t} ({ev.get('state_before')} -> {ev.get('state_after')})",
                details=ev_details,
            )

        for vid, led_info in submission_ledgers.items():
            rec = led_info.get("record")
            if not isinstance(rec, dict) or not str(led_info.get("provenance", "")).startswith("MATCHED"):
                continue
            if rec.get("intent_timestamp"):
                _add_timeline_event(
                    ts_raw=rec["intent_timestamp"],
                    source="gemini_submission_ledger",
                    stage="P5_RECREATION",
                    event_type="SUBMISSION_INTENT",
                    diagnostic_category="SUCCESS",
                    video_id=vid,
                    worker_id=rec.get("account_id"),
                    summary=f"{vid}: Durable Gemini submission intent recorded ({rec.get('account_id')}).",
                )
            if rec.get("submission_timestamp"):
                _add_timeline_event(
                    ts_raw=rec["submission_timestamp"],
                    source="gemini_submission_ledger",
                    stage="P5_RECREATION",
                    event_type="PROMPT_SUBMITTED",
                    diagnostic_category="SUCCESS",
                    video_id=vid,
                    worker_id=rec.get("account_id"),
                    summary=f"{vid}: Prompt submitted to Gemini ({rec.get('account_id')}).",
                )
            if rec.get("generation_completion_timestamp"):
                _add_timeline_event(
                    ts_raw=rec["generation_completion_timestamp"],
                    source="gemini_submission_ledger",
                    stage="P5_RECREATION",
                    event_type="GENERATION_COMPLETED",
                    diagnostic_category="SUCCESS",
                    video_id=vid,
                    worker_id=rec.get("account_id"),
                    summary=f"{vid}: Gemini image generation completed ({rec.get('state')}).",
                )
            elif rec.get("state") in ("REVIEW_REQUIRED", "POLICY_BLOCKED_PUBLIC_FIGURE") and rec.get("updated_at"):
                is_pol = rec.get("state") == "POLICY_BLOCKED_PUBLIC_FIGURE" or rec.get("is_policy_blocked")
                _add_timeline_event(
                    ts_raw=rec["updated_at"],
                    source="gemini_submission_ledger",
                    stage="P5_RECREATION",
                    event_type=str(rec.get("state")),
                    diagnostic_category="POLICY_BLOCKED" if is_pol else "FAILURE",
                    video_id=vid,
                    worker_id=rec.get("account_id"),
                    summary=f"{vid}: {rec.get('failure_reason') or rec.get('error_message') or rec.get('state')}",
                )
            for rh in rec.get("recovery_history") or []:
                if isinstance(rh, dict):
                    _add_timeline_event(
                        ts_raw=rh.get("timestamp") or rec.get("updated_at"),
                        source="gemini_submission_ledger",
                        stage="RECOVERY",
                        event_type=str(rh.get("strategy") or "RECOVERY_ATTEMPT"),
                        diagnostic_category="RECOVERED" if rh.get("success") else "WARNING",
                        video_id=vid,
                        summary=f"{vid}: Recovery {rh.get('strategy')} -> success={rh.get('success')} ({rh.get('notes') or ''})",
                        details=rh,
                    )

        for ev in event_bus_events:
            ev_type = str(ev.get("event_type") or ev.get("event") or "")
            meta = ev.get("metadata") or {}
            st_u = str(meta.get("status") or "").upper()
            if "POLICY_BLOCKED" in st_u or "REFUSAL" in st_u:
                cat = "POLICY_BLOCKED"
            elif "FAIL" in ev_type or st_u == "FAILED":
                cat = "FAILURE"
            elif "PAUSE" in ev_type:
                cat = "WARNING"
            elif "SKIP" in ev_type or "CANCEL" in ev_type:
                cat = "SKIPPED"
            else:
                cat = "SUCCESS"
            _add_timeline_event(
                ts_raw=ev.get("timestamp"),
                source="event_manager",
                stage=str(ev.get("stage") or "EVENT"),
                event_type=ev_type,
                diagnostic_category=cat,
                video_id=ev.get("job_id") or meta.get("video_id") or None,
                worker_id=meta.get("worker"),
                summary=str(meta.get("error") or meta.get("reason") or f"{ev_type} ({ev.get('stage') or ''})"),
                details=meta,
            )

        for le in run_logs:
            lvl = str(le.get("level") or "INFO").upper()
            msg = str(le.get("message") or "")
            if lvl in ("ERROR", "CRITICAL") or "Traceback" in msg:
                cat = "POLICY_BLOCKED" if ("POLICY_BLOCKED" in msg or "PUBLIC_FIGURE" in msg) else "FAILURE"
            elif lvl == "WARNING":
                cat = "WARNING"
            elif "[TRANSITION]" in msg:
                cat = "SUCCESS"
            else:
                continue
            vid_m = re.search(r"\b(?:video_id|job_id)=([A-Za-z0-9_-]{4,32})", msg)
            _add_timeline_event(
                ts_raw=le.get("timestamp_utc"),
                source=f"log:{le.get('source')}",
                stage="EXECUTION_LOG",
                event_type=f"LOG_{lvl}",
                diagnostic_category=cat,
                video_id=vid_m.group(1) if vid_m else None,
                summary=msg.splitlines()[0][:240],
                details={"message": msg},
            )

        timeline.sort(key=lambda item: (item["timestamp_epoch"] if item["timestamp_epoch"] is not None else float("inf"), item["seq"]))

        # ------------------------------------------------------------------
        # 10. Compute Stage Reports, Counts, Failures, and Causal Windows
        # ------------------------------------------------------------------
        category_counts: Dict[str, int] = {k: 0 for k in _DIAGNOSTIC_CATEGORIES}
        for c in creators_evidence:
            cat = c["diagnostic_category"]
            category_counts[cat] = category_counts.get(cat, 0) + 1

        # Build failure & issue records with preceding/subsequent timeline context
        failure_records: List[Dict[str, Any]] = []
        policy_block_records: List[Dict[str, Any]] = []
        incomplete_records: List[Dict[str, Any]] = []
        skipped_records: List[Dict[str, Any]] = []
        warning_records: List[Dict[str, Any]] = []

        for c in creators_evidence:
            vid = c["video_id"]
            cat = c["diagnostic_category"]
            # Find matching timeline anchor for this creator's failure/block
            anchor_idx = None
            for idx_t, tev in enumerate(timeline):
                if tev.get("video_id") == vid and tev.get("diagnostic_category") in ("FAILURE", "POLICY_BLOCKED", "INCOMPLETE"):
                    anchor_idx = idx_t
            if anchor_idx is None:
                for idx_t, tev in enumerate(timeline):
                    if tev.get("video_id") == vid:
                        anchor_idx = idx_t
            preceding = timeline[max(0, anchor_idx - 4) : anchor_idx] if anchor_idx is not None else []
            subsequent = timeline[anchor_idx + 1 : anchor_idx + 5] if anchor_idx is not None else []

            record_entry = {
                "video_id": vid,
                "channel_name": c["channel_name"],
                "diagnostic_category": cat,
                "raw_status": c["raw_status"],
                "stage": c["failure_stage"] or c["raw_status"],
                "worker": c["worker"],
                "reason": c["failure_reason"] or c["review_reason"] or c["skip_reason"] or c["email_research"].get("failure_reason"),
                "recovery_action": c["recovery_action"],
                "preceding_events": [{"timestamp_utc": p.get("timestamp_utc"), "event_type": p.get("event_type"), "summary": p.get("summary")} for p in preceding],
                "subsequent_events": [{"timestamp_utc": s.get("timestamp_utc"), "event_type": s.get("event_type"), "summary": s.get("summary")} for s in subsequent],
            }
            if cat == "FAILURE":
                failure_records.append(record_entry)
            elif cat == "POLICY_BLOCKED":
                policy_block_records.append(record_entry)
            elif cat == "INCOMPLETE":
                incomplete_records.append(record_entry)
            elif cat == "SKIPPED":
                skipped_records.append(record_entry)

        # Log-level stack traces / errors not tied to a single creator or adding traceback detail
        log_errors = [
            le for le in run_logs
            if str(le.get("level", "")).upper() in ("ERROR", "CRITICAL") or "Traceback" in str(le.get("message", ""))
        ]
        log_warnings = [le for le in run_logs if str(le.get("level", "")).upper() == "WARNING"]
        for lw in log_warnings[:30]:
            warning_records.append({
                "source": lw.get("source"),
                "timestamp_utc": lw.get("timestamp_utc"),
                "message": lw.get("message"),
            })

        # Stage-by-stage summary reports (STAGE_REPORTS/)
        total_creators = len(creators_evidence)
        emails_found_cnt = sum(1 for c in creators_evidence if c["email_research"]["has_email"])
        no_email_cnt = sum(1 for c in creators_evidence if not c["email_research"]["has_email"] and c["diagnostic_category"] == "SKIPPED")
        research_fail_cnt = sum(1 for c in creators_evidence if not c["email_research"]["has_email"] and c["diagnostic_category"] == "FAILURE")
        gen_ok_cnt = sum(1 for c in creators_evidence if c["deliverables"]["has_generated_thumbnail"] or str(c["gemini_generation"].get("generation_status", "")).upper() == "COMPLETED")
        gen_policy_cnt = category_counts["POLICY_BLOCKED"]
        gen_fail_cnt = sum(1 for c in creators_evidence if c["diagnostic_category"] == "FAILURE" and c["failure_stage"] not in ("Titan Draft", "Preflight (Email Research)"))
        draft_created_cnt = sum(1 for c in creators_evidence if c["outreach_and_titan"]["has_draft"])
        draft_fail_cnt = sum(1 for c in creators_evidence if c["failure_stage"] == "Titan Draft" or str(c["outreach_and_titan"].get("outreach_draft_status", "")).upper() in ("DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED", "DRAFT_FAILED"))

        def _stage_status(ok_cnt: int, fail_cnt: int, blocked_cnt: int = 0, total_cnt: int = 0) -> str:
            if total_cnt == 0:
                return "INCOMPLETE"
            if fail_cnt > 0 and ok_cnt == 0:
                return "FAILURE"
            if fail_cnt > 0 and ok_cnt > 0:
                return "WARNING"
            if blocked_cnt > 0 and ok_cnt == 0:
                return "POLICY_BLOCKED"
            if ok_cnt > 0:
                return "SUCCESS"
            return "INCOMPLETE"

        sys_diag = self._collect_system_diagnostics(in_memory_matches=in_memory_matches)
        test_results = self._collect_test_results(target_run_id)

        # Record explicit missing evidence
        if not active_state and not in_memory_matches and not recoverable_snapshot:
            missing_evidence.append(f"Active/recoverable run-state snapshot unavailable for historical run {target_run_id}.")
        if not runtime_manifest:
            missing_evidence.append(f"Runtime workspace manifest data/runtime/runs/{target_run_id}/manifest.json not present.")
        if not registry_jobs and not registry_events:
            missing_evidence.append(f"No JobRegistry SQLite rows/events recorded for run_id={target_run_id}.")
        if not run_logs:
            missing_evidence.append(f"No run-scoped log entries matched run_id={target_run_id} (logs may be rotated or run predates current logs).")
        if not test_results.get("run_scoped_test_results_found"):
            missing_evidence.append(f"No run-scoped automated test results found on disk for {target_run_id}.")
        if sys_diag.get("services", {}).get("ois", {}).get("status", "").startswith("DISCONNECTED"):
            warnings.append("OIS is unavailable/disconnected; TAI operated independently (optional integration).")

        is_incomplete_run = bool(
            workflow_state in ("RUNNING", "EMAIL_RESEARCH_RUNNING", "OUTREACH_PIPELINE", "PAUSED", "RECOVERABLE", "INTERRUPTED", "STOPPED", "SELECTION_ACTIVE", "UNKNOWN")
            or category_counts["INCOMPLETE"] > 0
            or (run_started_iso is not None and run_completed_iso is None)
        )
        if workflow_state in ("FAILED", "ERROR") or (total_creators > 0 and gen_ok_cnt == 0 and category_counts["FAILURE"] > 0):
            overall_outcome = "FAILURE"
        elif is_incomplete_run and category_counts["FAILURE"] == 0 and gen_ok_cnt == 0 and category_counts["POLICY_BLOCKED"] == 0:
            overall_outcome = "INCOMPLETE"
        elif category_counts["FAILURE"] > 0 or draft_fail_cnt > 0:
            overall_outcome = "WARNING" if gen_ok_cnt > 0 else "FAILURE"
        elif category_counts["POLICY_BLOCKED"] > 0 and gen_ok_cnt == 0:
            overall_outcome = "POLICY_BLOCKED"
        elif category_counts["RECOVERED"] > 0 and category_counts["FAILURE"] == 0:
            overall_outcome = "RECOVERED"
        elif total_creators > 0 and category_counts["SKIPPED"] == total_creators:
            overall_outcome = "SKIPPED"
        elif total_creators == 0:
            overall_outcome = "INCOMPLETE"
        else:
            overall_outcome = "SUCCESS"

        # Normalize missing_evidence so pre-submission aborted jobs (ledger_expected=False)
        # are not falsely flagged as missing post-submission ledgers.
        cleaned_missing: List[str] = []
        for me in missing_evidence:
            m_str = str(me)
            matched_pre_vid = None
            if m_str.startswith("Missing Gemini submission ledger for job "):
                for cand_vid, led_info in submission_ledgers.items():
                    if f"for job {cand_vid} " in m_str and led_info.get("ledger_expected") is False:
                        matched_pre_vid = cand_vid
                        break
            if matched_pre_vid is not None:
                diag_note = submission_ledgers[matched_pre_vid].get("ledger_diagnosis") or (
                    f"Pre-submission failure for {matched_pre_vid}; no submission ledger expected (ledger_expected=False)."
                )
                if diag_note not in cleaned_missing:
                    warnings.append(diag_note)
                continue
            if m_str not in cleaned_missing:
                cleaned_missing.append(m_str)
        missing_evidence = cleaned_missing

        collection_status = {
            "pipeline_execution": "COLLECTED" if (summary_data or active_state or in_memory_matches or runtime_manifest) else ("PARTIAL" if registry_jobs or registry_events else "MISSING"),
            "module_0b": "COLLECTED" if (registry_jobs or registry_events or state_cands_by_vid or mod0b_sel_state) else "MISSING",
            "email_research": "COLLECTED" if (email_stage_rec or any(v.get("research_state") for v in email_research_records.values())) else ("PARTIAL" if ordered_vids else "MISSING"),
            "metadata_and_thumbnails": "COLLECTED" if any(v.get("metadata_file_present") or v["source_thumbnail"].get("exists") for v in metadata_thumbnail_records.values()) else "MISSING",
            "gemini_generation": (
                "COLLECTED"
                if any(v.get("ledger_present") or v.get("pre_submission_diagnostic") for v in submission_ledgers.values())
                else ("PARTIAL" if ordered_vids else "MISSING")
            ),
            "email_drafting_and_titan": (
                "PROHIBITED_CANARY_MODE"
                if is_canary_run
                else ("COLLECTED" if any(v.get("has_draft") or v.get("disk_draft_result") for v in draft_outcomes.values()) else ("PARTIAL" if ordered_vids else "MISSING"))
            ),
            "deliverables": "COLLECTED" if any(v["generated_thumbnail"].get("exists") or v["source_thumbnail"].get("exists") for v in deliverables_inventory.values()) else "MISSING",
            "test_results": "COLLECTED" if test_results.get("run_scoped_test_results_found") else "MISSING",
            "logs_and_events": "COLLECTED" if (run_logs or event_bus_events or registry_events) else "MISSING",
            "system_diagnostics": "COLLECTED",
        }

        stage_reports = {
            "module_0b_selection": {
                "stage_name": "Module 0B Selection & Confirmation",
                "status": "SUCCESS" if total_creators > 0 else "MISSING",
                "selected_count": total_creators,
                "selected_video_ids": ordered_vids,
                "deselected_or_cancelled_count": sum(1 for r in registry_jobs.values() if str(r.get("selection_state", "")).upper() == "DESELECTED" or str(r.get("research_state", "")).upper() == "CANCELLED"),
                "admission_rejected_count": sum(1 for c in creators_evidence if c["raw_status"] in ("VIDEO_ALREADY_SUBMITTED", "INVALID_VIDEO_IDENTITY")),
                "validation_failures": [c for c in creators_evidence if c["raw_status"] == "INVALID_VIDEO_IDENTITY"],
                "selection_events": [ev for ev in registry_events if "SELECT" in str(ev.get("event_type", "")) or "CONFIRM" in str(ev.get("event_type", ""))],
                "current_workspace_selection_snapshot_included": bool(in_memory_matches and (mod0b_sel_state or mod0b_selections)),
            },
            "email_research": {
                "stage_name": "Creator Email Research",
                "status": _stage_status(emails_found_cnt, research_fail_cnt, total_cnt=total_creators),
                "total_researched": total_creators,
                "emails_found": emails_found_cnt,
                "no_public_email": no_email_cnt,
                "failed_or_timeout": research_fail_cnt,
                "auth_blocked": sum(1 for c in creators_evidence if "AUTH" in str(c["raw_status"] or "").upper()),
                "stage_execution_record": email_stage_rec,
                "creator_records": email_research_records,
            },
            "metadata_and_thumbnails": {
                "stage_name": "Metadata & Source Thumbnail Processing",
                "status": _stage_status(
                    sum(1 for m in metadata_thumbnail_records.values() if m["metadata_file_present"] and m["source_thumbnail"].get("exists")),
                    sum(1 for m in metadata_thumbnail_records.values() if m.get("processing_error") or m.get("identity_status") == "INVALID_VIDEO_IDENTITY"),
                    total_cnt=total_creators,
                ),
                "records": metadata_thumbnail_records,
            },
            "gemini_generation": {
                "stage_name": "Gemini P5 Thumbnail Generation",
                "status": _stage_status(gen_ok_cnt, gen_fail_cnt, blocked_cnt=gen_policy_cnt, total_cnt=emails_found_cnt or total_creators),
                "master_prompt_hash": sys_diag.get("environment", {}).get("master_prompt_hash"),
                "generated_or_reused": gen_ok_cnt,
                "policy_blocked": gen_policy_cnt,
                "failed": gen_fail_cnt,
                "one_submission_per_video_preserved": True,
                "export_triggered_generations": 0,
            },
            "email_drafting_and_titan": {
                "stage_name": "Email Personalization & Titan IMAP Draft Creation",
                "status": "PROHIBITED_CANARY_MODE" if is_canary_run else _stage_status(draft_created_cnt, draft_fail_cnt, total_cnt=emails_found_cnt),
                "execution_policy": "GENERATION_ONLY_CANARY" if is_canary_run else "PRODUCTION",
                "prohibited_stage_rejections_count": len(prohibited_stage_rejections),
                "titan_sender_account_id": None if is_canary_run else titan_sender_account_id,
                "titan_sender_masked": None if is_canary_run else (mask_email_address(titan_sender_raw) if titan_sender_raw else None),
                "drafts_created": draft_created_cnt,
                "drafts_failed": draft_fail_cnt,
                "ois_ineligible": sum(1 for c in creators_evidence if c["outreach_and_titan"].get("outreach_status") == "OIS_OUTREACH_INELIGIBLE"),
                "draft_outcomes": draft_outcomes,
            },
            "results_summary": {
                "stage_name": "Final Run Results",
                "status": overall_outcome,
                "workflow_state": workflow_state,
                "run_outcome": (summary_data.get("run_outcome") if summary_data else None) or overall_outcome,
                "diagnostic_category_counts": category_counts,
                "total_creators": total_creators,
                "generated_successfully": gen_ok_cnt,
                "drafts_created": draft_created_cnt,
            },
            "stage_transitions": {
                "run_id": target_run_id,
                "transition_events_count": len(timeline),
                "transitions": timeline,
            },
        }

        # Recommended investigation areas for ChatGPT / AGY
        recommendations = _build_recommendations(
            overall_outcome=overall_outcome,
            workflow_state=workflow_state,
            failures=failure_records,
            policy_blocks=policy_block_records,
            incomplete=incomplete_records,
            missing_evidence=missing_evidence,
            sys_diag=sys_diag,
            creators_evidence=creators_evidence,
        )

        # Redact the entire assembled evidence tree centrally before returning
        bundle = {
            "export_schema_version": EXPORT_SCHEMA_VERSION,
            "export_timestamp_utc": export_ts_utc,
            "run_metadata": {
                "run_id": target_run_id,
                "workflow_state": workflow_state,
                "overall_outcome": overall_outcome,
                "run_outcome": (summary_data.get("run_outcome") if summary_data else None) or overall_outcome,
                "generation_mode": generation_mode,
                "is_canary_run": is_canary_run,
                "execution_policy": (
                    (runtime_manifest.get("execution_policy") if isinstance(runtime_manifest, dict) else None)
                    or ("GENERATION_ONLY_CANARY" if is_canary_run else "PRODUCTION")
                ),
                "prohibited_stage_rejections": prohibited_stage_rejections,
                "titan_sender_account_id": titan_sender_account_id,
                "titan_sender_masked": mask_email_address(titan_sender_raw) if titan_sender_raw else None,
                "started_at_utc": run_started_iso,
                "generation_started_at_utc": gen_started_iso,
                "generation_completed_at_utc": gen_completed_iso,
                "paused_at_utc": paused_iso,
                "completed_at_utc": run_completed_iso,
                "duration_seconds": duration_seconds,
                "total_paused_seconds": total_paused_seconds,
                "is_historical": not in_memory_matches,
                "is_incomplete": is_incomplete_run,
            },
            "diagnostic_counts": category_counts,
            "stage_reports": stage_reports,
            "creators": creators_evidence,
            "failures": failure_records,
            "policy_blocks": policy_block_records,
            "incomplete_items": incomplete_records,
            "skipped_items": skipped_records,
            "warnings": warning_records + [{"source": "collector", "message": w} for w in warnings],
            "log_errors": log_errors,
            "attention_events": attention_events,
            "timeline": timeline,
            "generation_report": {
                "overview": stage_reports["gemini_generation"],
                "submission_ledgers": submission_ledgers,
                "pre_submission_diagnostics": {
                    vid: info["pre_submission_diagnostic"]
                    for vid, info in submission_ledgers.items()
                    if info.get("pre_submission_diagnostic") is not None
                },
                "qa_and_factual_audits": qa_audits,
                "account_pool_and_capability": sys_diag.get("services", {}).get("gemini_pool", []),
            },
            "email_research": {
                "summary": {k: v for k, v in stage_reports["email_research"].items() if k != "creator_records"},
                "creator_research_records": email_research_records,
            },
            "deliverables": {
                "inventory": deliverables_inventory,
                "draft_outcomes": draft_outcomes,
            },
            "test_results": test_results,
            "system_diagnostics": {
                "system": sys_diag,
                "execution_logs": {
                    "metadata": logs_meta,
                    "entries": run_logs,
                },
                "attention_events": attention_events,
                "event_bus_events": event_bus_events,
            },
            "collection_status": collection_status,
            "missing_evidence": missing_evidence,
            "recommendations": recommendations,
        }

        redacted_bundle = self.redactor.redact_json(bundle)
        redacted_bundle["redaction_stats"] = self.redactor.stats.to_dict()
        return redacted_bundle


def _build_recommendations(
    *,
    overall_outcome: str,
    workflow_state: str,
    failures: List[Dict[str, Any]],
    policy_blocks: List[Dict[str, Any]],
    incomplete: List[Dict[str, Any]],
    missing_evidence: List[str],
    sys_diag: Dict[str, Any],
    creators_evidence: List[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Generate concrete, evidence-backed next-investigation items without guessing."""
    recs: List[Dict[str, str]] = []
    reasons_blob = " | ".join(str(f.get("reason") or "") for f in failures)

    if "ACCOUNT_CAPABILITY_UNCONFIRMED" in reasons_blob or "ACCOUNT_CAPABILITY_PREFLIGHT_FAILED" in reasons_blob:
        recs.append({
            "priority": "P0",
            "area": "Gemini Account Capability Preflight",
            "finding": "Jobs failed with ACCOUNT_CAPABILITY_UNCONFIRMED / capability preflight failure.",
            "next_step": "Inspect modules/gemini_account_router.py and modules/gemini_generation_orchestrator.py capability evidence freshness (300s TTL) and run supervised Control Center readiness verification.",
        })
    if "transient model error" in reasons_blob.lower() or "encountered an error" in reasons_blob.lower():
        recs.append({
            "priority": "P1",
            "area": "Gemini Browser Prompt Submission / Transient Model Error",
            "finding": "Gemini web UI returned transient model/service errors during P5 generation.",
            "next_step": "Inspect logs/gemini_browser_*.log and data/qa/<vid>/gemini_submission_record.json alongside modules/gemini_images_automation.py error detection.",
        })
    if any(f.get("stage") == "Titan Draft" for f in failures):
        recs.append({
            "priority": "P0",
            "area": "Titan IMAP Draft Creation / Post-Append Verification",
            "finding": "One or more creators failed during Titan Draft creation.",
            "next_step": "Inspect modules/titan_mail_writer.py, modules/email_drafter.py, and DELIVERABLES/draft_outcomes.json (error_category & attachment validation).",
        })
    if any(c["raw_status"] == "INVALID_VIDEO_IDENTITY" for c in creators_evidence):
        recs.append({
            "priority": "P1",
            "area": "Identity Binding Validation",
            "finding": "One or more candidates were rejected by Identity Binding Validation.",
            "next_step": "Compare data/metadata/<vid>.json against candidate fields via modules/identity_binding_validator.py.",
        })
    if policy_blocks:
        recs.append({
            "priority": "INFO",
            "area": "Public Figure Policy Blocks (Non-Defect)",
            "finding": f"{len(policy_blocks)} creator(s) were halted by Gemini public-figure policy.",
            "next_step": "Do NOT treat as software bugs; review safe_alternative_concept.json in Control Center if operator approval is desired.",
        })
    if incomplete or workflow_state in ("INTERRUPTED", "RECOVERABLE", "PAUSED"):
        recs.append({
            "priority": "P1",
            "area": "Incomplete / Interrupted Run State",
            "finding": f"Run state is {workflow_state} with {len(incomplete)} incomplete item(s).",
            "next_step": "Review PIPELINE_TIMELINE.json around the last recorded event and inspect data/runtime/runs/<run_id>/ or tai_active_run_state.json.",
        })
    if missing_evidence:
        recs.append({
            "priority": "INFO",
            "area": "Missing Diagnostic Evidence",
            "finding": f"{len(missing_evidence)} expected diagnostic source(s) were unavailable on disk.",
            "next_step": "Review MANIFEST.json -> missing_evidence to understand which runtime logs or per-run artifacts were not present.",
        })
    if not recs:
        recs.append({
            "priority": "INFO",
            "area": "Run Healthy",
            "finding": f"Run completed with outcome {overall_outcome} and zero recorded software failures.",
            "next_step": "Verify Titan Drafts in Titan Email Application and confirm deliverable visual quality.",
        })
    return recs
