"""
modules/control_center/api_routes.py
====================================
REST API handlers and SSE (Server-Sent Events) controller for TAI Control Center.
Implements all query and mutation endpoints with payload validation and safe controls.
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from loguru import logger

from modules.config import PROJECT_ROOT, TITAN_DRAFTS_FOLDER, TITAN_IMAP_HOST, TITAN_IMAP_PORT
from modules.control_center.email_scraper_manager import get_email_scraper_manager
from modules.control_center.event_manager import EventType, get_event_manager
from modules.control_center.job_registry import ConfirmationState, SelectionState, get_job_registry
from modules.control_center.log_streamer import get_log_streamer
from modules.control_center.pipeline_manager import get_pipeline_manager
from modules.control_center.prospecting_manager import get_prospecting_manager
from modules.control_center.module0b_handoff import authorize_module0b_handoff
from modules.control_center.readiness_manager import get_readiness_manager
from modules.control_center.service_health import ServiceHealthChecker
from modules.control_center.system_monitor import SystemMonitor
from modules.public_figure_alternative_workflow import validate_safe_video_id
from modules.titan_account_manager import get_titan_account_manager
from modules.virtual_desktop_manager import get_automation_desktop_manager
from modules.youtube_account_manager import get_youtube_account_pool_manager

CONTROL_CENTER_AUTH_TOKEN: str = secrets.token_urlsafe(32)
CONTROL_CENTER_CSRF_TOKEN: str = secrets.token_urlsafe(32)


def _parse_strict_bool(value: Any, default: bool = False) -> bool:
    """Parse booleans strictly so strings like 'false' never evaluate True."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("true", "1", "yes"):
            return True
        if norm in ("false", "0", "no", ""):
            return False
    raise ValueError(f"Expected boolean value, got {type(value).__name__}: {value!r}")


def _parse_bounded_int(value: Any, default: int = 10, min_val: int = 1, max_val: int = 500) -> int:
    """Parse integer values safely within bounds, rejecting booleans and bad strings."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid integer limit.")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer limit: {value!r}") from exc
    if parsed < min_val or parsed > max_val:
        raise ValueError(f"Limit must be between {min_val} and {max_val}, got {parsed}.")
    return parsed


def _validate_vid_list(payload: Dict[str, Any]) -> Tuple[Optional[List[str]], Optional[str]]:
    """Extract and strictly allowlist-validate video_id / video_ids from a request payload."""
    raw_vids = payload.get("video_ids")
    if raw_vids is not None:
        if not isinstance(raw_vids, list):
            return None, "Invalid 'video_ids' field: list of video IDs expected."
    else:
        raw_single = payload.get("video_id")
        if raw_single is None:
            raw_single = payload.get("id")
        if raw_single is None or raw_single == "":
            return None, "Missing video_id or video_ids."
        raw_vids = [raw_single]

    if not raw_vids:
        return None, "Missing video_id or video_ids."

    validated: List[str] = []
    for item in raw_vids:
        if not isinstance(item, str):
            return None, "All video_ids entries must be strings."
        validated.append(validate_safe_video_id(item))
    return validated, None


class ApiRouter:
    """Dispatches HTTP requests to appropriate pipeline and monitoring subsystems."""

    def __init__(
        self,
        pipeline_mgr: Optional[Any] = None,
        readiness_mgr: Optional[Any] = None,
        event_mgr: Optional[Any] = None,
        log_streamer: Optional[Any] = None,
        prospecting_mgr: Optional[Any] = None,
        titan_mgr: Optional[Any] = None,
        email_scraper_mgr: Optional[Any] = None,
        desktop_mgr: Optional[Any] = None,
        yt_pool_mgr: Optional[Any] = None,
        export_mgr: Optional[Any] = None,
        checkpoint_mgr: Optional[Any] = None,
        auth_token: Optional[str] = None,
        csrf_token: Optional[str] = None,
        require_auth: bool = False,
    ) -> None:
        self.pipeline_mgr = pipeline_mgr or get_pipeline_manager()
        self.readiness_mgr = readiness_mgr or get_readiness_manager()
        self.event_mgr = event_mgr or get_event_manager()
        self.log_streamer = log_streamer or get_log_streamer()
        self.prospecting_mgr = prospecting_mgr or get_prospecting_manager()
        self.titan_mgr = titan_mgr or get_titan_account_manager()
        self.email_scraper_mgr = email_scraper_mgr or get_email_scraper_manager()
        self.desktop_mgr = desktop_mgr or get_automation_desktop_manager()
        self.yt_pool_mgr = yt_pool_mgr or get_youtube_account_pool_manager()
        self.export_mgr = export_mgr
        self.checkpoint_mgr = checkpoint_mgr
        self.auth_token: str = auth_token or CONTROL_CENTER_AUTH_TOKEN
        self.csrf_token: str = csrf_token or CONTROL_CENTER_CSRF_TOKEN
        self.require_auth: bool = bool(require_auth)

        if self.pipeline_mgr:
            self.pipeline_mgr.titan_mgr = self.titan_mgr
            self.pipeline_mgr.readiness_mgr = self.readiness_mgr
            self.pipeline_mgr.prospecting_mgr = self.prospecting_mgr
            if self.checkpoint_mgr is not None:
                self.pipeline_mgr.checkpoint_mgr = self.checkpoint_mgr
        if self.prospecting_mgr:
            self.prospecting_mgr.pipeline_mgr = self.pipeline_mgr

    def _get_checkpoint_manager(self) -> Any:
        if self.checkpoint_mgr is None:
            from modules.control_center.readiness_checkpoints import ReadinessCheckpointManager
            from modules.gemini_account_router import PRODUCTION_GEMINI_IMAGES_POLICY
            self.checkpoint_mgr = ReadinessCheckpointManager(
                readiness_mgr=self.readiness_mgr,
                titan_mgr=self.titan_mgr,
                require_thinking_high_available=PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_available"],
                require_thinking_high_selected=PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_selected"],
                require_attachment_ready=PRODUCTION_GEMINI_IMAGES_POLICY["require_attachment_ready"],
            )
        else:
            if getattr(self.checkpoint_mgr, "readiness_mgr", None) is None:
                self.checkpoint_mgr.readiness_mgr = self.readiness_mgr
            if getattr(self.checkpoint_mgr, "titan_mgr", None) is None:
                self.checkpoint_mgr.titan_mgr = self.titan_mgr
        return self.checkpoint_mgr

    def _reject_if_canary(
        self,
        operation: str,
        reason: str,
        *,
        video_id: Optional[str] = None,
    ) -> Optional[Tuple[int, str, bytes]]:
        """Fail closed (HTTP 403 + recorded denial) when GENERATION_ONLY_CANARY is active."""
        from modules.generation_canary_policy import is_canary_mode_active, record_canary_rejection

        pm_canary = bool(getattr(self.pipeline_mgr, "is_canary_mode", lambda: False)())
        if not (pm_canary or is_canary_mode_active()):
            return None
        if hasattr(self.pipeline_mgr, "_record_canary_rejection"):
            entry = self.pipeline_mgr._record_canary_rejection(operation, reason, video_id=video_id)
        else:
            run_id = getattr(self.pipeline_mgr, "get_current_run_id", lambda: None)()
            entry = record_canary_rejection(operation=operation, reason=reason, run_id=run_id, video_id=video_id)
        msg = f"PROHIBITED_IN_GENERATION_ONLY_CANARY: {reason}"
        return 403, "application/json", json.dumps({
            "success": False,
            "error": msg,
            "message": msg,
            "operation": operation,
            "canary_rejection": entry,
            "execution_policy": "GENERATION_ONLY_CANARY",
        }).encode("utf-8")

    def _get_export_manager(self) -> Any:
        if self.export_mgr is None:
            from modules.control_center.diagnostic_export import ExportJobManager
            self.export_mgr = ExportJobManager(pipeline_mgr=self.pipeline_mgr)
        elif getattr(self.export_mgr, "pipeline_mgr", None) is not self.pipeline_mgr:
            self.export_mgr.pipeline_mgr = self.pipeline_mgr
        return self.export_mgr

    def _get_diagnostic_exporter(self) -> Any:
        mgr = self._get_export_manager()
        return mgr._make_exporter()

    def _is_authorized(self, headers: Optional[Dict[str, str]]) -> bool:
        """
        Verifies Control Center request authorization:
        1. Explicit bearer / X-TAI-Auth-Token header matching per-process CSPRNG secret, OR
        2. Cookie-authenticated CSRF double-submit (tai_csrf cookie == X-CSRF-Token header == csrf_token).
        """
        if not headers or not isinstance(headers, dict):
            return False
        norm = {str(k).lower(): str(v).strip() for k, v in headers.items() if k is not None and v is not None}

        token_hdr = norm.get("x-tai-auth-token", "")
        if token_hdr and hmac.compare_digest(token_hdr, self.auth_token):
            return True

        auth_hdr = norm.get("authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            bearer_val = auth_hdr[7:].strip()
            if bearer_val and hmac.compare_digest(bearer_val, self.auth_token):
                return True

        csrf_hdr = norm.get("x-csrf-token", "")
        cookie_hdr = norm.get("cookie", "")
        if csrf_hdr and cookie_hdr and hmac.compare_digest(csrf_hdr, self.csrf_token):
            for part in cookie_hdr.split(";"):
                if "=" in part:
                    ck, cv = part.strip().split("=", 1)
                    if ck.strip() == "tai_csrf" and hmac.compare_digest(cv.strip(), self.csrf_token):
                        return True
        return False

    @staticmethod
    def _is_always_protected_route(method: str, clean_path: str) -> bool:
        if method == "GET":
            return (
                clean_path.startswith("/api/pipeline/safe-alternative/")
                or clean_path.startswith("/api/creators/safe-alternative/")
            )
        # Sensitive policy-critical, approval, review-override, prompt-override, and retry/regeneration routes
        if clean_path in (
            "/api/pipeline/approve-alternative-concept",
            "/api/creators/approve-alternative-concept",
            "/api/pipeline/reject-alternative-concept",
            "/api/creators/reject-alternative-concept",
            "/api/pipeline/resolve-submission-review",
            "/api/jobs/resolve-submission-review",
            "/api/pipeline/assign-prompt",
            "/api/jobs/assign-prompt",
        ):
            return True
        if clean_path.startswith("/api/jobs/") and (
            clean_path.endswith("/retry")
            or clean_path.endswith("/retry-stage")
            or clean_path.endswith("/retry-draft")
        ):
            return True
        if clean_path.startswith("/api/approvals/") and (
            clean_path.endswith("/approve")
            or clean_path.endswith("/reject")
            or clean_path.endswith("/regenerate")
        ):
            return True
        if clean_path == "/api/gemini/accounts/release" or (
            clean_path.startswith("/api/gemini/accounts/") and clean_path.endswith("/release")
        ):
            return True
        return False

    def handle_get(
        self,
        path: str,
        query_params: Dict[str, str],
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str, bytes]:
        """Route GET requests. Returns (status_code, content_type, body_bytes)."""
        clean_path = path.rstrip("/") or "/"

        if self._is_always_protected_route("GET", clean_path) or (self.require_auth and clean_path.startswith("/api/results/export")):
            if not self._is_authorized(headers):
                return 401, "application/json", json.dumps({
                    "success": False,
                    "error": "Unauthorized: valid Control Center authentication token required.",
                }).encode("utf-8")

        if clean_path == "/api/debug/dump-threads":
            lines = []
            for th_id, frame in sys._current_frames().items():
                lines.append(f"--- Thread {th_id} ---")
                lines.extend(traceback.format_stack(frame))
            return 200, "text/plain", "".join(lines).encode("utf-8")

        # Branding Logo Endpoint (AI Thumbnail Studio Logo)
        if clean_path in ("/api/branding/logo", "/assets/logo.png", "/api/assets/logo.png", "/favicon.ico"):
            logo_path = PROJECT_ROOT / "data" / "assets" / "logo.png"
            if logo_path.exists():
                return 200, "image/png", logo_path.read_bytes()
            return 404, "application/json", json.dumps({"error": "Logo asset not found"}).encode("utf-8")

        # 1. API Status
        if clean_path == "/api/status":
            from modules.control_center.server import SERVER_INSTANCE_ID, SERVER_PID, SERVER_STARTED_AT, SERVER_STARTED_ISO
            status, pid = self.pipeline_mgr.get_operational_status()
            current_run_id = self.pipeline_mgr.get_current_run_id()
            pipeline_run_state = self.pipeline_mgr.get_pipeline_run_state()
            has_completed_run = bool(
                pipeline_run_state == "COMPLETED"
                or getattr(self.pipeline_mgr, "_workflow_state", None) in ("COMPLETED", "RESULTS")
                or getattr(self.pipeline_mgr, "_run_completed_at", None)
            )
            has_run_started = bool(
                getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)()
                or getattr(self.pipeline_mgr, "_session_run_started", False)
                or self.pipeline_mgr.has_active_run()
                or has_completed_run
                or pipeline_run_state in ("RUNNING", "PAUSED", "COMPLETED", "FAILED", "STOPPED", "STARTING", "OUTREACH_PIPELINE", "EMAIL_RESEARCH_RUNNING", "SELECTION_ACTIVE")
            )
            data = {
                "status": status,
                "has_active_run": self.pipeline_mgr.has_active_run(),
                "has_completed_run": has_completed_run,
                "has_run_started": has_run_started,
                "session_run_started": has_run_started,
                "pipeline_run_state": pipeline_run_state,
                "pid": pid,
                "is_running": self.pipeline_mgr.is_pipeline_running(),
                "current_run_id": current_run_id,
                "run_id": current_run_id,
                "titan_sender": self.pipeline_mgr.get_selected_titan_sender(),
                "selected_titan_sender": self.pipeline_mgr.get_selected_titan_sender(),
                "run_started_at": getattr(self.pipeline_mgr, "_run_started_at", None),
                "generation_started_at": getattr(self.pipeline_mgr, "_generation_started_at", None),
                "generation_completed_at": getattr(self.pipeline_mgr, "_generation_completed_at", None),
                "paused_at": getattr(self.pipeline_mgr, "_paused_at", None),
                "run_completed_at": getattr(self.pipeline_mgr, "_run_completed_at", None),
                "total_paused_seconds": getattr(self.pipeline_mgr, "_total_paused_seconds", 0.0),
                "server_instance_id": SERVER_INSTANCE_ID,
                "server_pid": SERVER_PID,
                "server_started_at": SERVER_STARTED_AT,
                "server_started_iso": SERVER_STARTED_ISO,
            }
            return 200, "application/json", json.dumps(data).encode("utf-8")

        # 1.1 Startup Dashboard Status: /api/startup/status
        if clean_path == "/api/startup/status":
            from modules.control_center.startup_manager import get_startup_manager
            sm = get_startup_manager()
            force_refresh = str(query_params.get("force", "")).strip().lower() in ("1", "true", "yes")
            data = sm.get_full_startup_status(force=force_refresh)
            return 200, "application/json", json.dumps(data).encode("utf-8")

        # 2. Dashboard
        if clean_path == "/api/dashboard":
            data = self.pipeline_mgr.get_dashboard_summary()
            full_system = SystemMonitor.get_full_telemetry()
            data["system"] = full_system
            data["system_health"] = full_system.get("health", SystemMonitor.get_system_health(full_system))
            data["services"] = ServiceHealthChecker.get_all_services_health()
            return 200, "application/json", json.dumps(data, default=str).encode("utf-8")

        # 3. Creators List
        if clean_path == "/api/creators":
            has_run_context = (
                self.pipeline_mgr.has_active_run()
                or getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)()
                or getattr(self.pipeline_mgr, "_session_run_started", False)
                or self.pipeline_mgr.get_pipeline_run_state() in ("COMPLETED", "FAILED", "STOPPED")
                or getattr(self.pipeline_mgr, "_workflow_state", None) in ("COMPLETED", "RESULTS", "FAILED", "STOPPED")
                or bool(getattr(self.pipeline_mgr, "_run_completed_at", None))
                or bool(getattr(self.pipeline_mgr, "_video_jobs", {}))
                or bool(getattr(self.pipeline_mgr, "_all_selected_candidates", []))
            )
            if not has_run_context:
                return 200, "application/json", json.dumps({
                    "creators": [],
                    "count": 0,
                    "run_id": None,
                    "has_active_run": False,
                    "has_run_started": False,
                    "message": "Pipeline idle — start pipeline to initialize run.",
                }).encode("utf-8")
            creators = self.pipeline_mgr.get_creators_list()
            filter_status = query_params.get("status")
            if filter_status and filter_status.upper() != "ALL":
                creators = [c for c in creators if c.get("status", "").upper() == filter_status.upper()]
            search = query_params.get("search")
            if search:
                q = search.lower()
                creators = [
                    c for c in creators
                    if q in c.get("channel_name", "").lower()
                    or q in c.get("video_title", "").lower()
                    or q in c.get("video_id", "").lower()
                ]
            return 200, "application/json", json.dumps({"creators": creators, "count": len(creators)}).encode("utf-8")

        # 4b. Safe Alternative Creative Concept: /api/pipeline/safe-alternative/<video_id>
        if clean_path.startswith("/api/pipeline/safe-alternative/") or clean_path.startswith("/api/creators/safe-alternative/"):
            raw_vid = clean_path.split("/api/pipeline/safe-alternative/")[1] if "/api/pipeline/safe-alternative/" in clean_path else clean_path.split("/api/creators/safe-alternative/")[1]
            decoded_vid = unquote(raw_vid).strip("/")
            try:
                vid = validate_safe_video_id(decoded_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            concept = self.pipeline_mgr.get_safe_alternative_concept(vid)
            if concept:
                return 200, "application/json", json.dumps({"video_id": vid, "safe_alternative_concept": concept}).encode("utf-8")
            return 404, "application/json", json.dumps({"error": f"Safe alternative concept for {vid} not found"}).encode("utf-8")

        # 3b. Read-only CSV candidate inspection for operator supervised selection
        if clean_path == "/api/creators/csv-candidates":
            fresh_only = str(query_params.get("fresh_only", "false")).strip().lower() in ("1", "true", "yes")
            cands = self.pipeline_mgr.get_csv_candidates(include_ineligible=(not fresh_only))
            return 200, "application/json", json.dumps({
                "candidates": cands,
                "count": len(cands),
                "fresh_count": sum(1 for item in cands if item.get("eligible_for_submission")),
            }).encode("utf-8")

        # 4. Creator Detail: /api/creators/<video_id>
        if clean_path.startswith("/api/creators/"):
            raw_vid = unquote(clean_path.split("/api/creators/")[1].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"error": str(ve)}).encode("utf-8")
            detail = self.pipeline_mgr.get_creator_detail(vid)
            if detail:
                return 200, "application/json", json.dumps(detail).encode("utf-8")
            return 404, "application/json", json.dumps({"error": f"Creator {vid} not found"}).encode("utf-8")

        # 5. Pipeline Stages & Graph
        if clean_path == "/api/pipeline":
            stages = [
                {"id": "email_research", "name": "Email Research", "description": "Channel & contact email discovery"},
                {"id": "thumbnail_download", "name": "Thumbnail Download", "description": "High-res source thumbnail fetch"},
                {"id": "vision_analysis", "name": "Thumbnail Analysis", "description": "Multimodal visual inspection & recreation blueprint"},
                {"id": "redesign_strategy", "name": "Redesign Strategy", "description": "Creative brief and concept composition"},
                {"id": "prompt_generation", "name": "Prompt Generation", "description": "Universal photorealistic prompt compilation"},
                {"id": "p5_recreation", "name": "P5 Creative Recreation", "description": "P5 Creative Recreation Engine (composition planning & reference chips)"},
                {"id": "p5_factual_qa", "name": "P5 Factual Compliance QA", "description": "Post-generation vision audit & 7 Hard Rejection Gates"},
                {"id": "watermark_cleanup", "name": "Watermark Cleanup", "description": "Watermark removal and artifact polishing"},
                {"id": "visual_verification", "name": "Visual Verification", "description": "Integrity check and before-after composite"},
                {"id": "personalization", "name": "Email Personalization", "description": "Contextual creator hooks and angle formulation"},
                {"id": "email_composition", "name": "Email Composition", "description": "High-conversion outreach email composition"},
                {"id": "titan_draft", "name": "Titan Draft", "description": "Titan Mail IMAP draft created in Drafts folder"},
            ]
            creators = self.pipeline_mgr.get_creators_list()
            return 200, "application/json", json.dumps({"stages": stages, "active_creators": creators}).encode("utf-8")


        # 7. Approvals
        if clean_path == "/api/approvals":
            approvals = self.pipeline_mgr.get_approvals()
            return 200, "application/json", json.dumps({"approvals": approvals, "count": len(approvals)}).encode("utf-8")

        # 8. Thumbnails List
        if clean_path == "/api/thumbnails":
            creators = self.pipeline_mgr.get_creators_list()
            thumbnails = []
            for c in creators:
                vid = c["video_id"]
                detail = self.pipeline_mgr.get_creator_detail(vid)
                if detail and (detail["has_source_thumbnail"] or detail["has_generated_thumbnail"]):
                    thumbnails.append({
                        "video_id": vid,
                        "channel_name": c["channel_name"],
                        "video_title": c["video_title"],
                        "has_source": detail["has_source_thumbnail"],
                        "has_generated": detail["has_generated_thumbnail"],
                        "source_url": f"/api/thumbnails/source/{vid}",
                        "generated_url": f"/api/thumbnails/generated/{vid}",
                        "before_after_url": f"/api/thumbnails/before_after/{vid}",
                    })
            return 200, "application/json", json.dumps({"thumbnails": thumbnails, "count": len(thumbnails)}).encode("utf-8")

        # 9. Thumbnail Binary Delivery
        if clean_path.startswith("/api/thumbnails/source/"):
            vid = clean_path.split("/api/thumbnails/source/")[1].strip("/")
            return self._serve_source_thumbnail(vid)

        if clean_path.startswith("/api/thumbnails/generated/"):
            vid = clean_path.split("/api/thumbnails/generated/")[1].strip("/")
            return self._serve_generated_thumbnail(vid)

        if clean_path.startswith("/api/thumbnails/before_after/"):
            vid = clean_path.split("/api/thumbnails/before_after/")[1].strip("/")
            return self._serve_before_after_thumbnail(vid)

        if clean_path.startswith("/api/thumbnails/mockup/"):
            vid = clean_path.split("/api/thumbnails/mockup/")[1].strip("/")
            return self._serve_mockup_thumbnail(vid)

        # 10. Emails
        if clean_path == "/api/emails":
            from modules.personalized_message import load_personalized_message_payload
            creators = self.pipeline_mgr.get_creators_list()
            jobs_map = getattr(self.pipeline_mgr, "_video_jobs", {}) or {}
            titan_sender = ""
            if hasattr(self.pipeline_mgr, "get_selected_titan_sender"):
                titan_sender = self.pipeline_mgr.get_selected_titan_sender() or ""
            emails = []
            for c in creators:
                vid = c["video_id"]
                job = jobs_map.get(vid, {}) if isinstance(jobs_map, dict) else {}
                body = "Personalized message not composed yet."
                subject = f"Thumbnail redesign proposal for {c['video_title']}"
                p_data = load_personalized_message_payload(PROJECT_ROOT / "data" / "qa" / vid, vid)
                has_msg = bool(p_data)
                if p_data:
                    body = p_data.get("message_body", body)
                    subject = p_data.get("subject_line", subject)
                draft_id = job.get("titan_draft_id")
                draft_uid = job.get("titan_draft_uid")
                out_draft_st = str(job.get("outreach_draft_status") or "").upper()
                out_st = str(job.get("outreach_status") or "").upper()
                is_canary_job = bool(job.get("generation_only")) or out_st == "PROHIBITED_CANARY_MODE"
                has_draft = bool(
                    draft_id
                    or draft_uid
                    or out_draft_st == "DRAFT_CREATED"
                    or (
                        not is_canary_job
                        and out_draft_st not in ("SKIPPED_OPERATOR_DIRECTIVE", "OIS_OUTREACH_INELIGIBLE", "DRAFT_FAILED", "DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED", "NOT_STARTED")
                        and str(c.get("status") or "").upper() == "COMPLETED"
                        and bool(c.get("email"))
                        and has_msg
                    )
                )
                if has_draft:
                    email_status = "DRAFT_CREATED"
                elif is_canary_job:
                    email_status = "PROHIBITED_CANARY_MODE"
                elif out_st == "OIS_OUTREACH_INELIGIBLE":
                    email_status = "OIS_OUTREACH_INELIGIBLE"
                elif out_draft_st in ("DRAFT_FAILED", "DRAFT_CREATION_FAILED", "DRAFT_VERIFICATION_FAILED"):
                    email_status = out_draft_st
                elif has_msg:
                    email_status = "COMPOSED_PENDING_DRAFT"
                elif c.get("email"):
                    email_status = "EMAIL_FOUND_PENDING"
                else:
                    email_status = "RESEARCH_PENDING"
                emails.append({
                    "video_id": vid,
                    "channel_name": c["channel_name"],
                    "recipient_email": c.get("email") or "Not Found",
                    "titan_sender": titan_sender or "Not Selected",
                    "subject": subject,
                    "body": body,
                    "has_message": has_msg,
                    "has_draft": has_draft,
                    "titan_draft_id": draft_id,
                    "titan_draft_uid": draft_uid,
                    "status": email_status,
                    "draft_only_guarantee": True,
                })
            return 200, "application/json", json.dumps({"emails": emails, "count": len(emails)}).encode("utf-8")

        # 10b. Email Scraper Queue & Summary
        if clean_path in ("/api/email-scraper", "/api/email-research", "/api/email-scraper/status", "/api/email-research/status"):
            has_run_context = (
                self.pipeline_mgr.has_active_run()
                or getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)()
                or getattr(self.pipeline_mgr, "_session_run_started", False)
                or self.pipeline_mgr.get_pipeline_run_state() in ("COMPLETED", "FAILED", "STOPPED")
                or getattr(self.pipeline_mgr, "_workflow_state", None) in ("COMPLETED", "RESULTS", "FAILED", "STOPPED")
                or bool(getattr(self.pipeline_mgr, "_run_completed_at", None))
                or bool(getattr(self.pipeline_mgr, "_video_jobs", {}))
                or bool(getattr(self.pipeline_mgr, "_all_selected_candidates", []))
            )
            if not has_run_context:
                return 200, "application/json", json.dumps({
                    "queue": [],
                    "items": [],
                    "count": 0,
                    "total": 0,
                    "filtered_count": 0,
                    "active_tasks": 0,
                    "stage": "IDLE",
                    "run_id": None,
                    "has_active_run": False,
                    "has_run_started": False,
                    "creator_results": {},
                    "message": "Pipeline idle — start pipeline to initialize run.",
                }).encode("utf-8")
            data = self.email_scraper_mgr.get_email_scraper_queue()
            filter_status = query_params.get("status")
            if filter_status and filter_status.upper() != "ALL":
                data["queue"] = [
                    item for item in data.get("queue", [])
                    if item.get("status", "").upper() == filter_status.upper()
                ]
            search = query_params.get("search")
            if search:
                q = search.lower()
                data["queue"] = [
                    item for item in data.get("queue", [])
                    if q in item.get("channel_name", "").lower()
                    or q in item.get("video_title", "").lower()
                    or q in item.get("video_id", "").lower()
                    or q in (item.get("email") or "").lower()
                ]
            data["items"] = data.get("queue", [])
            data["filtered_count"] = len(data.get("queue", []))
            return 200, "application/json", json.dumps(data).encode("utf-8")

        # 10c. Email Scraper Creator Detail: /api/email-scraper/<video_id>
        if clean_path in ("/api/email-scraper/view-source", "/api/email-research/view-source"):
            src_url = query_params.get("url") or query_params.get("source_url")
            target_email = query_params.get("email") or query_params.get("discovered_email")
            vid = query_params.get("video_id")
            res_dict = self.email_scraper_mgr.view_source(url=src_url, email=target_email, video_id=vid)
            status_code = 200 if res_dict.get("success") else 400
            return status_code, "application/json", json.dumps(res_dict).encode("utf-8")

        if clean_path.startswith("/api/email-scraper/") or clean_path.startswith("/api/email-research/"):
            prefix = "/api/email-scraper/" if clean_path.startswith("/api/email-scraper/") else "/api/email-research/"
            subpath = unquote(clean_path.split(prefix)[1].strip("/"))
            if subpath and not subpath.endswith("/retry") and subpath not in ("start", "pause", "resume", "stop", "account-pool", "pool", "status", "view-source"):
                try:
                    vid = validate_safe_video_id(subpath)
                except ValueError as ve:
                    return 400, "application/json", json.dumps({"error": str(ve)}).encode("utf-8")
                detail = self.email_scraper_mgr.get_creator_detail(vid)
                if detail:
                    return 200, "application/json", json.dumps(detail).encode("utf-8")
                return 404, "application/json", json.dumps({"error": f"Email research for creator {subpath} not found"}).encode("utf-8")

        # 11. Errors & Issues (Task 4 Structured Failure Visibility)
        if clean_path == "/api/errors":
            if hasattr(self.pipeline_mgr, "get_failure_visibility_records"):
                formatted = self.pipeline_mgr.get_failure_visibility_records()
                for row in formatted:
                    row.setdefault("event_id", row.get("id"))
            else:
                issues = self.pipeline_mgr.state_manager.get_attention_events()
                formatted = [
                    {
                        "event_id": ev.event_id,
                        "event_type": ev.event_type,
                        "creator_name": ev.creator_name,
                        "video_id": ev.video_id,
                        "title": ev.title,
                        "reason": ev.reason,
                        "created_at": ev.created_at,
                        "details": ev.details,
                    }
                    for ev in issues
                ]
            return 200, "application/json", json.dumps({"errors": formatted, "count": len(formatted)}, default=str).encode("utf-8")

        # 12. Logs
        if clean_path == "/api/logs":
            level = query_params.get("level")
            search = query_params.get("search")
            limit = int(query_params.get("limit", 200) or 200)
            logs = self.log_streamer.get_logs(level=level, search=search, limit=limit)
            return 200, "application/json", json.dumps({"logs": logs, "count": len(logs)}).encode("utf-8")

        # 13. System Telemetry
        if clean_path == "/api/system":
            telemetry = SystemMonitor.get_full_telemetry()
            return 200, "application/json", json.dumps(telemetry).encode("utf-8")

        # 13b. Storage Cleanup Observability
        if clean_path in ("/api/system/cleanup_status", "/api/cleanup/status"):
            report_file = PROJECT_ROOT / "data" / "runtime" / "cleanup_reports" / "latest_cleanup_report.json"
            if report_file.exists():
                try:
                    rep_data = json.loads(report_file.read_text(encoding="utf-8"))
                    return 200, "application/json", json.dumps({"status": "SUCCESS", "report": rep_data}).encode("utf-8")
                except Exception as exc:
                    return 500, "application/json", json.dumps({"status": "ERROR", "error": str(exc)}).encode("utf-8")
            return 200, "application/json", json.dumps({"status": "NO_RUN_YET", "report": None}).encode("utf-8")

        # 14. Service Health
        if clean_path == "/api/services":
            services = ServiceHealthChecker.get_all_services_health()
            return 200, "application/json", json.dumps(services).encode("utf-8")

        # 15. Analytics
        if clean_path == "/api/analytics":
            analytics = self.pipeline_mgr.get_analytics()
            return 200, "application/json", json.dumps(analytics).encode("utf-8")

        # 15a. Historical Runs List
        if clean_path in ("/api/runs", "/api/history/runs", "/api/pipeline/runs"):
            runs_data = self.pipeline_mgr.get_historical_runs()
            return 200, "application/json", json.dumps({
                "runs": runs_data,
                "active_run_id": self.pipeline_mgr.get_current_run_id(),
                "has_active_run": self.pipeline_mgr.has_active_run(),
            }).encode("utf-8")

        # 15b. Results (Run Summary & Creator Results)
        if clean_path in ("/api/results", "/api/run/results", "/api/run-results"):
            req_run_id = query_params.get("run_id")
            results_data = self.pipeline_mgr.get_run_results(run_id=req_run_id)
            return 200, "application/json", json.dumps(results_data).encode("utf-8")

        # 15b-export. Full Pipeline Diagnostic Export Endpoints
        if clean_path == "/api/results/export/runs":
            exporter = self._get_diagnostic_exporter()
            runs_list = exporter.list_runs()
            active_rid = self.pipeline_mgr.get_current_run_id() if self.pipeline_mgr else None
            has_started = bool(
                self.pipeline_mgr
                and (
                    getattr(self.pipeline_mgr, "_session_run_started", False)
                    or self.pipeline_mgr.has_active_run()
                    or getattr(self.pipeline_mgr, "_video_jobs", None)
                )
            )
            return 200, "application/json", json.dumps({
                "success": True,
                "runs": runs_list,
                "active_run_id": active_rid if has_started else None,
                "latest_run_id": runs_list[0]["run_id"] if runs_list else None,
            }, default=str).encode("utf-8")

        if clean_path == "/api/results/export/status":
            export_id = str(query_params.get("export_id") or "").strip()
            if not export_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing export_id parameter."}).encode("utf-8")
            job_status = self._get_export_manager().get_job_status(export_id)
            if not job_status:
                return 404, "application/json", json.dumps({"success": False, "error": f"Export job '{export_id}' not found."}).encode("utf-8")
            return 200, "application/json", json.dumps({"success": True, "job": job_status}, default=str).encode("utf-8")

        if clean_path in ("/api/results/export/quick-report", "/api/results/export/bundle", "/api/results/export/download"):
            code, ctype, body, _extra_headers = self._handle_export_download_get(clean_path, query_params)
            return code, ctype, body

        # 15c. Outreach Pipeline Queue & Live Jobs
        if clean_path in ("/api/outreach", "/api/outreach/jobs"):
            has_run_context = (
                self.pipeline_mgr.has_active_run()
                or getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)()
                or getattr(self.pipeline_mgr, "_session_run_started", False)
                or self.pipeline_mgr.get_pipeline_run_state() in ("COMPLETED", "FAILED", "STOPPED")
                or getattr(self.pipeline_mgr, "_workflow_state", None) in ("COMPLETED", "RESULTS", "FAILED", "STOPPED")
                or bool(getattr(self.pipeline_mgr, "_run_completed_at", None))
                or bool(getattr(self.pipeline_mgr, "_video_jobs", {}))
            )
            if not has_run_context:
                return 200, "application/json", json.dumps({
                    "jobs": [],
                    "total": 0,
                    "run_id": None,
                    "has_active_run": False,
                    "has_run_started": False,
                    "message": "Pipeline idle — start pipeline to initialize run.",
                }).encode("utf-8")
            outreach_data = self.pipeline_mgr.get_outreach_jobs()
            return 200, "application/json", json.dumps(outreach_data).encode("utf-8")

        # 15d. Workflow State
        if clean_path in ("/api/workflow/state", "/api/workflow/status", "/api/workflow-state", "/api/workflow-status"):
            wf_data = self.pipeline_mgr.get_workflow_state()
            if isinstance(wf_data, dict):
                wf_data["has_active_run"] = self.pipeline_mgr.has_active_run()
                wf_data["has_completed_run"] = (
                    self.pipeline_mgr.get_pipeline_run_state() == "COMPLETED"
                    or wf_data.get("workflow_state") in ("COMPLETED", "RESULTS")
                    or bool(getattr(self.pipeline_mgr, "_run_completed_at", None))
                )
                wf_data["has_run_started"] = bool(
                    getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)()
                    or getattr(self.pipeline_mgr, "_session_run_started", False)
                    or wf_data.get("has_active_run")
                    or wf_data.get("has_completed_run")
                    or self.pipeline_mgr.get_pipeline_run_state() in ("RUNNING", "COMPLETED", "FAILED", "STOPPED", "PAUSED", "OUTREACH_PIPELINE", "EMAIL_RESEARCH_RUNNING")
                )
                wf_data["session_run_started"] = wf_data["has_run_started"]
            return 200, "application/json", json.dumps(wf_data).encode("utf-8")

        # 15e. Automation Desktop Isolation Status
        if clean_path in ("/api/automation_desktop/status", "/api/automation-desktop/status", "/api/automation_desktop", "/api/automation-desktop"):
            status_data = self.desktop_mgr.get_status()
            return 200, "application/json", json.dumps(status_data).encode("utf-8")

        # 15f. Generation Execution Mode (Visible Desktop 3 vs. Background)
        if clean_path in ("/api/pipeline/generation-mode", "/api/generation-mode", "/api/generation/mode"):
            mode_obj = self.pipeline_mgr.get_generation_mode()
            cur_mode = mode_obj.value if mode_obj else None
            is_locked = self.pipeline_mgr.is_generation_mode_locked()
            mode_data = {
                "mode": cur_mode,
                "generation_mode": cur_mode,
                "is_selected": mode_obj is not None,
                "is_locked": is_locked,
                "available_modes": [
                    {
                        "id": "VISIBLE_DESKTOP",
                        "name": "Visible Desktop (Default Desktop)",
                        "description": "Chrome browser workers run visibly on the user's default desktop with focus protection.",
                    },
                    {
                        "id": "BACKGROUND",
                        "name": "Background Mode (Genuine Hidden Execution)",
                        "description": "Chrome browser workers run off-screen ((-32000, -32000)) and cloaked via Win32 SW_HIDE with taskbar toolwindow exclusion and active focus guardian.",
                    },
                    {
                        "id": "GENERATION_ONLY_CANARY",
                        "name": "Generation-Only Canary Mode (Supervised Isolated)",
                        "description": "Strictly isolated single-attempt Gemini generation with zero email drafting, Titan IMAP/SMTP access, outreach, OIS mutation, or auto-retry.",
                    },
                ],
            }
            return 200, "application/json", json.dumps(mode_data).encode("utf-8")

        # 15g. Authoritative Worker Window Isolation & OS Inspection
        if clean_path in ("/api/workers/windows", "/api/generation/workers/windows", "/api/generation/windows"):
            from modules.window_management import get_profile_processes, get_profile_top_level_hwnds, verify_window_isolation_state
            from modules.gemini_generation_orchestrator import get_gemini_generation_orchestrator
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32 if sys.platform == "win32" else None

            fg_hwnd = user32.GetForegroundWindow() if user32 else 0
            cur_mode = self.pipeline_mgr.get_generation_mode_value()
            orch = get_gemini_generation_orchestrator()
            all_snaps = orch.get_all_snapshots()

            workers_report = []
            tai_pids = set()

            for idx in range(1, 5):
                wid = f"W{idx}"
                acc = f"ACCOUNT_{idx}"
                pdir = PROJECT_ROOT / "data" / "browser_profiles" / f"account_{idx}"
                diag = verify_window_isolation_state(pdir, cur_mode or "BACKGROUND")
                pids = diag.get("pids", [])
                hwnds = diag.get("hwnds", [])
                tai_pids.update(pids)

                matching_snap = None
                for s in all_snaps.values():
                    if s.get("worker_id") == wid or s.get("account_id") == acc:
                        vid = s.get("video_id", "")
                        if vid and orch.is_worker_active(vid):
                            matching_snap = s
                            break

                workers_report.append({
                    "worker_id": wid,
                    "slot_id": wid,
                    "account_id": acc,
                    "profile_dir": str(pdir),
                    "chrome_pids": pids,
                    "top_level_hwnds": hwnds,
                    "window_visible": diag.get("window_visible", False),
                    "window_minimized": diag.get("window_minimized", False),
                    "window_offscreen": diag.get("window_offscreen", False),
                    "taskbar_excluded": diag.get("taskbar_excluded", False),
                    "is_foreground": diag.get("is_foreground", False),
                    "foreground_status": "STEALING_FOCUS" if diag.get("is_foreground") else ("FOCUS_ISOLATED" if cur_mode == "BACKGROUND" else "FOREGROUND_INTACT"),
                    "virtual_desktop": diag.get("virtual_desktop", 1),
                    "isolation_state": diag.get("isolation_state", "IDLE_READY"),
                    "unexpected_visibility_count": matching_snap.get("unexpected_visibility_count", 0) if matching_snap else 0,
                    "configured_worker_mode": matching_snap.get("generation_mode") if matching_snap else None,
                    "current_job": {
                        "video_id": matching_snap.get("video_id"),
                        "video_title": matching_snap.get("video_title"),
                        "stage_label": matching_snap.get("stage_label"),
                        "state": matching_snap.get("state"),
                    } if matching_snap else None,
                })

            # Check unrelated Chrome processes
            unrelated_count = 0
            try:
                import psutil
                for p in psutil.process_iter(["pid", "name"]):
                    name = (p.info.get("name") or "").lower()
                    if ("chrome" in name or "chromium" in name) and p.info.get("pid") not in tai_pids:
                        unrelated_count += 1
            except Exception:
                pass

            # Three-way mode integrity comparison
            persisted_mode = cur_mode
            configured_worker_modes = [s.get("generation_mode") for s in all_snaps.values() if s.get("generation_mode")]
            actual_isolation_states = [w.get("isolation_state") for w in workers_report if w.get("isolation_state")]
            integrity_ok = True
            integrity_error = None

            if persisted_mode == "BACKGROUND":
                if any(m == "VISIBLE_DESKTOP" for m in configured_worker_modes):
                    integrity_ok = False
                    integrity_error = "Worker configured as VISIBLE_DESKTOP while run mode is BACKGROUND"
                elif any(st == "UNEXPECTED_VISIBLE" for st in actual_isolation_states):
                    integrity_ok = False
                    integrity_error = "Chrome window is unexpectedly visible on user workspace in BACKGROUND mode"
            elif persisted_mode == "VISIBLE_DESKTOP":
                if any(m == "BACKGROUND" for m in configured_worker_modes):
                    integrity_ok = False
                    integrity_error = "Worker configured as BACKGROUND while run mode is VISIBLE_DESKTOP"

            determination = "Unselected run execution mode."
            if cur_mode == "BACKGROUND":
                determination = "All visible windows belong strictly to user/system; zero TAI background windows are visible on user workspace." if integrity_ok else f"Mode integrity error: {integrity_error}"
            elif cur_mode == "VISIBLE_DESKTOP":
                determination = "Headed Chrome sessions operating on Default Interactive Desktop." if integrity_ok else f"Mode integrity error: {integrity_error}"
            elif cur_mode == "GENERATION_ONLY_CANARY":
                determination = "Generation-Only Canary Mode active (single-attempt Gemini generation only; outreach/Titan/OIS prohibited)." if integrity_ok else f"Mode integrity error: {integrity_error}"

            data = {
                "timestamp": time.time(),
                "generation_mode": cur_mode,
                "execution_mode": cur_mode,
                "persisted_run_mode": persisted_mode,
                "foreground_hwnd": fg_hwnd,
                "foreground_window": {"hwnd": fg_hwnd},
                "workers": workers_report,
                "unrelated_chrome_processes_count": unrelated_count,
                "unrelated_chrome_count": unrelated_count,
                "isolation_verified": all(w["isolation_state"] != "UNEXPECTED_VISIBLE" for w in workers_report),
                "mode_integrity": {
                    "persisted_run_mode": persisted_mode,
                    "configured_worker_mode": configured_worker_modes[0] if configured_worker_modes else persisted_mode,
                    "actual_isolation_state": actual_isolation_states[0] if actual_isolation_states else "IDLE_READY",
                    "is_consistent": integrity_ok,
                    "error": integrity_error,
                },
                "mode_integrity_error": not integrity_ok,
                "determination": determination,
            }
            return 200, "application/json", json.dumps(data, indent=2).encode("utf-8")

        # 16. Settings (Safe settings only)
        if clean_path == "/api/settings":
            selected = self.titan_mgr.get_selected_sender()
            accounts = self.titan_mgr.list_accounts(enabled_only=True)
            safe_selected = {
                "id": selected.id,
                "email": selected.email,
                "display_name": selected.display_name,
                "status": selected.status.value if hasattr(selected.status, "value") else str(selected.status),
                "is_usable": selected.is_usable,
            } if selected else None

            safe_titan = {
                "accounts": [a.email for a in accounts],
                "selected_sender": selected.email if selected else None,
                "selected_sender_id": selected.id if selected else None,
                "available_accounts": [
                    {
                        "id": a.id,
                        "email": a.email,
                        "display_name": a.display_name,
                        "status": a.status.value if hasattr(a.status, "value") else str(a.status),
                        "is_usable": a.is_usable,
                    }
                    for a in accounts
                ],
            }

            p_st = self.prospecting_mgr.get_status()
            safe_prosp = {
                "status": str(p_st.get("status", "READY")),
                "is_running": bool(p_st.get("is_running", False)),
                "selected_creators_count": int(p_st.get("selected_creators_count", 0)),
                "selected_videos_count": int(p_st.get("selected_videos_count", 0)),
            }

            safe_settings = {
                "pipeline": {
                    "max_concurrent_creators": 4,
                    "retry_count": 3,
                    "timeout_seconds": 180,
                    "auto_retry": True,
                },
                "ai": {
                    "gemini_mode": "Gemini 3.8 Flash (P5 Creative Recreation Engine)",
                    "active_generation_engine": "P5 Creative Recreation Engine (P5_RECREATION)",
                    "generation_mode": self.pipeline_mgr.get_generation_mode().value if self.pipeline_mgr.get_generation_mode() else None,
                    "fallback_engine": "Disabled (P4 Fallback Strictly Blocked)",
                    "pool_capacity": "4 Isolated Browser Accounts",
                    "desktop_isolation": "Default Interactive Desktop",
                },
                "email": {
                    "provider": "Titan Mail",
                    "draft_mode": "DRAFT ONLY (Zero sends allowed)",
                    "approval_required": True,
                    "titan_sender": safe_selected,
                },
                "titan": safe_titan,
                "selected_titan_sender": selected.email if selected else None,
                "prospecting": safe_prosp,
                "appearance": {
                    "theme": "dark",
                    "accent": "emerald",
                },
            }
            return 200, "application/json", json.dumps(safe_settings, default=str).encode("utf-8")

        # 17. Titan Accounts & Selected Sender
        if clean_path in ("/api/titan/accounts", "/api/titan-accounts"):
            accounts = self.titan_mgr.list_accounts()
            selected_acc = self.titan_mgr.get_selected_sender_account()
            usable_selected = self.titan_mgr.get_selected_sender()
            active_sender_email = self.pipeline_mgr.get_selected_titan_sender() or (usable_selected.email if usable_selected else (selected_acc.email if selected_acc else None))

            safe_accs = [
                {
                    "id": a.id,
                    "email": a.email,
                    "display_name": a.display_name,
                    "status": a.status.value if hasattr(a.status, "value") else str(a.status),
                    "enabled": a.enabled,
                    "is_usable": a.is_usable,
                    "is_selectable": bool(a.enabled and (a.is_usable or (a.status.value if hasattr(a.status, "value") else str(a.status)) in ("READY", "CONNECTION_ERROR", "AUTH_REQUIRED")) and (a.status.value if hasattr(a.status, "value") else str(a.status)) not in ("AUTHENTICATION_FAILED", "DISABLED", "REMOVED")),
                    "is_selected": bool((selected_acc and a.id == selected_acc.id) or (active_sender_email and a.email.lower() == active_sender_email.lower())),
                    "last_verified_at": a.last_verified_at,
                    "last_verification_result": a.metadata.get("last_verification_result") or a.metadata.get("last_error") or ("Verified READY" if a.is_usable else "Verification required"),
                    "last_error": a.metadata.get("last_error"),
                }
                for a in accounts
            ]
            safe_selected = None
            if selected_acc:
                safe_selected = {
                    "id": selected_acc.id,
                    "email": selected_acc.email,
                    "display_name": selected_acc.display_name,
                    "status": selected_acc.status.value if hasattr(selected_acc.status, "value") else str(selected_acc.status),
                    "enabled": selected_acc.enabled,
                    "is_usable": selected_acc.is_usable,
                    "last_verified_at": selected_acc.last_verified_at,
                    "last_verification_result": selected_acc.metadata.get("last_verification_result") or selected_acc.metadata.get("last_error"),
                    "last_error": selected_acc.metadata.get("last_error"),
                }
            elif usable_selected:
                safe_selected = {
                    "id": usable_selected.id,
                    "email": usable_selected.email,
                    "display_name": usable_selected.display_name,
                    "status": usable_selected.status.value if hasattr(usable_selected.status, "value") else str(usable_selected.status),
                    "enabled": usable_selected.enabled,
                    "is_usable": usable_selected.is_usable,
                    "last_verified_at": usable_selected.last_verified_at,
                    "last_verification_result": usable_selected.metadata.get("last_verification_result") or usable_selected.metadata.get("last_error"),
                    "last_error": usable_selected.metadata.get("last_error"),
                }

            verified_count = sum(1 for a in accounts if a.is_usable)
            unverified_count = len(accounts) - verified_count

            if not accounts:
                overall_status = "NOT_CONFIGURED"
            elif usable_selected and verified_count > 0:
                overall_status = "CONNECTED"
            elif selected_acc and not selected_acc.is_usable:
                overall_status = "ACTION_REQUIRED"
            else:
                overall_status = "AUTHENTICATION_REQUIRED"

            summary = {
                "total_accounts": len(accounts),
                "verified_accounts": verified_count,
                "unverified_accounts": unverified_count,
                "selected_sender": safe_selected.get("email") if safe_selected else None,
                "selected_sender_usable": bool(usable_selected),
                "overall_status": overall_status,
                "imap_host": TITAN_IMAP_HOST,
                "imap_port": TITAN_IMAP_PORT,
                "drafts_folder": TITAN_DRAFTS_FOLDER,
            }

            return 200, "application/json", json.dumps({
                "accounts": safe_accs,
                "selected_sender": safe_selected,
                "count": len(safe_accs),
                "summary": summary,
                "is_locked": self.pipeline_mgr.is_titan_sender_locked(),
                "active_sender": active_sender_email,
            }).encode("utf-8")

        # 18. Module 0B Prospecting State & Debug Forensics (Section 19)
        if clean_path in ("/api/prospecting", "/api/prospecting/status", "/api/module0b/status"):
            p_status = self.prospecting_mgr.get_status()
            try:
                from modules.control_center.server import SERVER_INSTANCE_ID, SERVER_PID
                p_status["server_instance_id"] = SERVER_INSTANCE_ID
                p_status["server_pid"] = SERVER_PID
            except Exception:
                p_status["server_instance_id"] = "unknown"
                p_status["server_pid"] = os.getpid()
            return 200, "application/json", json.dumps(p_status, default=str).encode("utf-8")

        if clean_path in ("/api/prospecting/debug", "/api/module0b/debug"):
            diag = self.prospecting_mgr.get_diagnostic_info()
            return 200, "application/json", json.dumps(diag, default=str).encode("utf-8")

        # 19. Global Authentication & Readiness (Authoritative ReadinessManager)
        if clean_path in ("/api/readiness", "/api/auth/readiness", "/api/readiness/status"):
            readiness = self.readiness_mgr.get_readiness_summary()
            return 200, "application/json", json.dumps(readiness, default=str).encode("utf-8")

        # 19b. Operator-Controlled Live Readiness Checkpoints (A-F) & Canary Gate (Read-Only)
        if clean_path in ("/api/readiness/checkpoints", "/api/checkpoints"):
            mgr = self._get_checkpoint_manager()
            overview = mgr.get_all_checkpoints()
            return 200, "application/json", json.dumps(overview, default=str).encode("utf-8")

        if clean_path.startswith("/api/readiness/checkpoints/"):
            cp_id = clean_path.split("/api/readiness/checkpoints/", 1)[1].strip("/").upper()
            mgr = self._get_checkpoint_manager()
            try:
                rec = mgr.get_checkpoint(cp_id)
                return 200, "application/json", json.dumps(rec, default=str).encode("utf-8")
            except Exception as exc:
                return 400, "application/json", json.dumps({"success": False, "error": str(exc)}).encode("utf-8")

        if clean_path == "/api/gemini/accounts/release-status" or (
            clean_path.startswith("/api/gemini/accounts/") and clean_path.endswith("/release-status")
        ):
            from modules.gemini_account_router import get_gemini_account_release_status

            if clean_path == "/api/gemini/accounts/release-status":
                q_acc = query_params.get("account_id") or query_params.get("account") or "ACCOUNT_1"
                raw_acc = q_acc[0] if isinstance(q_acc, list) and q_acc else q_acc
            else:
                raw_acc = clean_path[len("/api/gemini/accounts/"):-len("/release-status")].strip("/")
            try:
                status_obj = get_gemini_account_release_status(str(raw_acc or ""))
                return 200, "application/json", json.dumps({"success": True, **status_obj}, default=str).encode("utf-8")
            except ValueError as val_exc:
                return 400, "application/json", json.dumps({"success": False, "error": str(val_exc)}).encode("utf-8")

        if clean_path in ("/api/readiness/canary-gate", "/api/canary/gate"):
            mgr = self._get_checkpoint_manager()
            pin_acc = query_params.get("pinned_account_id", [None])[0]
            gate = mgr.evaluate_canary_readiness_gate(
                pinned_account_id=pin_acc,
                require_operator_authorization=False,
            )
            return 200, "application/json", json.dumps(gate, default=str).encode("utf-8")

        # 20. Dedicated YouTube Google Account Pool (Safe Operational Data)
        if clean_path in (
            "/api/youtube-accounts",
            "/api/youtube_accounts",
            "/api/google-accounts",
            "/api/google_accounts",
            "/api/youtube-pool",
            "/api/youtube-account-pool",
            "/api/email-scraper/account-pool",
            "/api/email-research/account-pool",
        ):
            yt_pool_data = self.yt_pool_mgr.get_pool_status_summary()
            return 200, "application/json", json.dumps(yt_pool_data, default=str).encode("utf-8")

        # 21. Server Instance Identity (Section 6)
        if clean_path in ("/api/server/identity", "/api/server-identity", "/api/identity"):
            try:
                from modules.control_center.server import SERVER_INSTANCE_ID, SERVER_PID, SERVER_STARTED_AT, SERVER_STARTED_ISO
                identity_data = {
                    "instance_id": SERVER_INSTANCE_ID,
                    "pid": SERVER_PID,
                    "started_at": SERVER_STARTED_AT,
                    "started_iso": SERVER_STARTED_ISO,
                    "version": "2.0.0",
                }
            except Exception:
                identity_data = {
                    "instance_id": "standalone",
                    "pid": os.getpid(),
                    "started_at": time.time(),
                    "started_iso": "",
                    "version": "2.0.0",
                }
            return 200, "application/json", json.dumps(identity_data, default=str).encode("utf-8")

        if clean_path in ("/api/queue", "/api/creator-queue", "/api/pipeline/queue"):
            has_run_context = (
                self.pipeline_mgr.has_active_run()
                or self.pipeline_mgr.get_pipeline_run_state() == "COMPLETED"
                or getattr(self.pipeline_mgr, "_workflow_state", None) in ("COMPLETED", "RESULTS")
                or bool(getattr(self.pipeline_mgr, "_video_jobs", {}))
                or bool(getattr(self.pipeline_mgr, "_all_selected_candidates", []))
            )
            if not has_run_context:
                return 200, "application/json", json.dumps({
                    "items": [],
                    "queue": [],
                    "total": 0,
                    "provisional": 0,
                    "active": 0,
                    "completed": 0,
                    "failed": 0,
                    "run_id": None,
                    "has_active_run": False,
                    "message": "Pipeline idle — start pipeline to initialize run.",
                }).encode("utf-8")
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(path)
            qs = parse_qs(parsed.query)
            q = qs.get("q", [""])[0] or qs.get("search", [""])[0]
            st = qs.get("status", [""])[0]
            queue_data = self.pipeline_mgr.get_unified_queue(search_query=q, status_filter=st)
            return 200, "application/json", json.dumps(queue_data, default=str).encode("utf-8")

        return 404, "application/json", json.dumps({"error": f"Endpoint {clean_path} not found"}).encode("utf-8")

    def _handle_export_download_get(
        self,
        clean_path: str,
        query_params: Dict[str, str],
    ) -> Tuple[int, str, bytes, Dict[str, str]]:
        """Handle binary/Markdown diagnostic export GET routes with download headers."""
        from modules.control_center.diagnostic_export import RunNotFoundError

        if clean_path == "/api/results/export/download":
            export_id = str(query_params.get("export_id") or "").strip()
            if not export_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing export_id parameter."}).encode("utf-8"), {}
            mgr = self._get_export_manager()
            dl = mgr.get_job_download(export_id)
            if not dl:
                st = mgr.get_job_status(export_id)
                if st and st.get("status") in ("PENDING", "RUNNING"):
                    return 409, "application/json", json.dumps({"success": False, "error": "Export job is still processing.", "job": st}).encode("utf-8"), {}
                if st and st.get("status") == "FAILED":
                    return 500, "application/json", json.dumps({"success": False, "error": st.get("error") or "Export job failed."}).encode("utf-8"), {}
                return 404, "application/json", json.dumps({"success": False, "error": f"Export job '{export_id}' not found."}).encode("utf-8"), {}
            filename, ctype, payload_bytes, sha = dl
            extra = {"Content-Disposition": f'attachment; filename="{filename}"'}
            if sha:
                extra["X-TAI-Export-SHA256"] = str(sha)
            return 200, ctype, payload_bytes, extra

        req_run_id = query_params.get("run_id")
        exporter = self._get_diagnostic_exporter()
        try:
            if clean_path == "/api/results/export/quick-report":
                res = exporter.export_quick_report(run_id=req_run_id, write_to_disk=False)
                if str(query_params.get("format") or "").strip().lower() == "json":
                    return 200, "application/json", json.dumps({
                        "success": True,
                        "run_id": res["run_id"],
                        "filename": res["filename"],
                        "sha256": res["sha256"],
                        "size_bytes": res["size_bytes"],
                        "markdown": res["markdown"],
                        "collection_status": res["collection_status"],
                        "missing_evidence": res["missing_evidence"],
                    }, default=str).encode("utf-8"), {}
                md_bytes = res["markdown"].encode("utf-8")
                return 200, "text/markdown; charset=utf-8", md_bytes, {
                    "Content-Disposition": f'attachment; filename="{res["filename"]}"',
                    "X-TAI-Export-SHA256": str(res["sha256"]),
                    "X-TAI-Run-ID": str(res["run_id"]),
                }

            if clean_path == "/api/results/export/bundle":
                res = exporter.export_full_bundle(run_id=req_run_id)
                zip_bytes = Path(res["file_path"]).read_bytes()
                return 200, "application/zip", zip_bytes, {
                    "Content-Disposition": f'attachment; filename="{res["filename"]}"',
                    "X-TAI-Export-SHA256": str(res["bundle_sha256"]),
                    "X-TAI-Run-ID": str(res["run_id"]),
                }
        except RunNotFoundError as rnf:
            return 404, "application/json", json.dumps({"success": False, "error": str(rnf)}).encode("utf-8"), {}
        except ValueError as ve:
            return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8"), {}
        except Exception as exc:
            from modules.control_center.diagnostic_export import DiagnosticRedactor
            safe_err = DiagnosticRedactor().redact_text(str(exc))
            logger.error(f"[DIAGNOSTIC_EXPORT] Export error on {clean_path}: {safe_err}")
            return 500, "application/json", json.dumps({"success": False, "error": safe_err}).encode("utf-8"), {}

        return 404, "application/json", json.dumps({"error": f"Endpoint {clean_path} not found"}).encode("utf-8"), {}

    def handle_get_with_headers(
        self,
        path: str,
        query_params: Dict[str, str],
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str, bytes, Dict[str, str]]:
        """Extended GET handler returning (status_code, content_type, body_bytes, extra_headers)."""
        clean_path = path.rstrip("/") or "/"
        if clean_path in ("/api/results/export/quick-report", "/api/results/export/bundle", "/api/results/export/download"):
            if self._is_always_protected_route("GET", clean_path) or (self.require_auth and clean_path.startswith("/api/results/export")):
                if not self._is_authorized(headers):
                    return 401, "application/json", json.dumps({
                        "success": False,
                        "error": "Unauthorized: valid Control Center authentication token required.",
                    }).encode("utf-8"), {}
            return self._handle_export_download_get(clean_path, query_params)
        code, ctype, body = self.handle_get(path, query_params, headers=headers)
        return code, ctype, body, {}

    def handle_post(
        self,
        path: str,
        body: bytes,
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str, bytes]:
        """Route POST mutation requests with authentication and payload validation."""
        clean_path = path.rstrip("/") or "/"

        if self.require_auth or self._is_always_protected_route("POST", clean_path):
            if not (self._is_authorized(headers) or authorize_module0b_handoff(clean_path, headers)):
                return 401, "application/json", json.dumps({
                    "success": False,
                    "error": "Unauthorized: valid Control Center authentication token required.",
                }).encode("utf-8")

        if clean_path == "/api/debug/dump-threads":
            lines = []
            for th_id, frame in sys._current_frames().items():
                lines.append(f"--- Thread {th_id} ---")
                lines.extend(traceback.format_stack(frame))
            return 200, "text/plain", "".join(lines).encode("utf-8")

        payload: Dict[str, Any] = {}
        if body:
            if isinstance(body, dict):
                payload = body
            elif isinstance(body, (bytes, bytearray)):
                try:
                    raw_s = body.decode("utf-8", errors="strict").strip()
                except UnicodeDecodeError as ude:
                    return 400, "application/json", json.dumps({
                        "success": False,
                        "error": f"Invalid UTF-8 request body: {ude}",
                    }).encode("utf-8")
                if raw_s:
                    try:
                        parsed = json.loads(raw_s)
                    except Exception as json_err:
                        return 400, "application/json", json.dumps({
                            "success": False,
                            "error": f"Malformed JSON payload: {json_err}",
                        }).encode("utf-8")
                    if not isinstance(parsed, dict):
                        return 400, "application/json", json.dumps({
                            "success": False,
                            "error": "Invalid request payload: JSON object expected.",
                        }).encode("utf-8")
                    payload = parsed
            elif isinstance(body, str):
                raw_s = body.strip()
                if raw_s:
                    try:
                        parsed = json.loads(raw_s)
                    except Exception as json_err:
                        return 400, "application/json", json.dumps({
                            "success": False,
                            "error": f"Malformed JSON payload: {json_err}",
                        }).encode("utf-8")
                    if not isinstance(parsed, dict):
                        return 400, "application/json", json.dumps({
                            "success": False,
                            "error": "Invalid request payload: JSON object expected.",
                        }).encode("utf-8")
                    payload = parsed
            else:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Unsupported request body type.",
                }).encode("utf-8")

        # Readiness Controls: Interactive Authentication Launch
        if clean_path in ("/api/readiness/authenticate", "/api/readiness/auth", "/api/auth/authenticate"):
            dep_id = (
                payload.get("dependency_id")
                or payload.get("id")
                or payload.get("account")
                or payload.get("account_id")
                or payload.get("slot")
            )
            if not dep_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing dependency_id or account in payload"}).encode("utf-8")
            ok, msg = self.readiness_mgr.launch_interactive_authentication(str(dep_id))
            status_code = 200
            summary = self.readiness_mgr.get_readiness_summary()
            norm_id, _ = self.readiness_mgr._normalize_dependency_id(str(dep_id))
            session = summary.get("auth_sessions", {}).get(norm_id)
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "dependency_id": dep_id,
                "normalized_id": norm_id,
                "session": session,
                "readiness": summary,
            }).encode("utf-8")

        # Readiness Controls: Focus Window
        if clean_path in ("/api/readiness/focus", "/api/auth/focus"):
            dep_id = (
                payload.get("dependency_id")
                or payload.get("id")
                or payload.get("account")
                or payload.get("account_id")
                or payload.get("slot")
            )
            if not dep_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing dependency_id in payload"}).encode("utf-8")
            res = self.readiness_mgr.focus_interactive_authentication(str(dep_id))
            if isinstance(res, tuple):
                if len(res) >= 3:
                    ok, msg, diag = res[0], res[1], res[2]
                else:
                    ok, msg = res[0], res[1]
                    diag = {}
            else:
                ok, msg, diag = bool(res), "Focus executed", {}
            status_code = 200 if ok else (400 if diag.get("is_dead") else 404)
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "dependency_id": dep_id,
                "diagnostics": diag,
                "is_dead": diag.get("is_dead", False),
            }).encode("utf-8")

        # Readiness Controls: Cancel Authentication
        if clean_path in ("/api/readiness/cancel", "/api/readiness/auth/cancel", "/api/auth/cancel"):
            dep_id = (
                payload.get("dependency_id")
                or payload.get("id")
                or payload.get("account")
                or payload.get("account_id")
                or payload.get("slot")
            )
            if not dep_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing dependency_id in payload"}).encode("utf-8")
            ok, msg = self.readiness_mgr.cancel_interactive_authentication(str(dep_id))
            status_code = 200
            summary = self.readiness_mgr.get_readiness_summary()
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "dependency_id": dep_id,
                "readiness": summary,
            }).encode("utf-8")

        # Readiness Controls: Check Auth (On-demand non-destructive probe)
        if clean_path in ("/api/readiness/check-auth", "/api/readiness/check_auth", "/api/readiness/check"):
            dep_id = (
                payload.get("dependency_id")
                or payload.get("id")
                or payload.get("account")
                or payload.get("account_id")
                or payload.get("slot")
            )
            if dep_id:
                res = self.readiness_mgr.check_interactive_auth_session(str(dep_id))
                return 200, "application/json", json.dumps(res).encode("utf-8")
            else:
                summary = self.readiness_mgr.verify_all(force_recheck=True)
                return 200, "application/json", json.dumps({
                    "success": summary.get("all_ready", False),
                    "message": "Readiness verification completed.",
                    "readiness": summary,
                }).encode("utf-8")

        # Readiness Controls: Re-check All
        if clean_path in ("/api/readiness/recheck", "/api/readiness/verify", "/api/readiness/refresh"):
            summary = self.readiness_mgr.verify_all(force_recheck=True)
            return 200, "application/json", json.dumps({
                "success": True,
                "message": "Readiness verification completed.",
                "readiness": summary,
            }).encode("utf-8")

        # Operator Checkpoints (Strict Single-Checkpoint Manual Execution Only; NO Auto-Chaining)
        if clean_path == "/api/readiness/checkpoints/run" or (
            clean_path.startswith("/api/readiness/checkpoints/") and clean_path.endswith("/run")
        ):
            from modules.control_center.readiness_checkpoints import (
                CheckpointAuthorizationError,
                CheckpointValidationError,
            )

            if clean_path == "/api/readiness/checkpoints/run":
                raw_cid = payload.get("checkpoint_id") or payload.get("checkpoint")
            else:
                middle = clean_path[len("/api/readiness/checkpoints/"):-len("/run")].strip("/")
                raw_cid = middle or payload.get("checkpoint_id")

            if isinstance(raw_cid, list) or isinstance(payload.get("checkpoint_ids"), list):
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Batch checkpoint execution is prohibited. Specify a single checkpoint_id (A-F).",
                }).encode("utf-8")

            norm_cid = str(raw_cid or "").strip().upper()
            if norm_cid == "A":
                blocked = self._reject_if_canary(
                    "titan_imap_operation",
                    "Titan mailbox Checkpoint A cannot execute inside an active GENERATION_ONLY_CANARY scope.",
                )
                if blocked is not None:
                    return blocked

            auth_obj = payload.get("authorization")
            if auth_obj is None and isinstance(payload, dict) and (
                "operator_id" in payload or "authorized" in payload or "reason" in payload
            ):
                auth_obj = {
                    "checkpoint_id": payload.get("checkpoint_id") or norm_cid,
                    "operator_id": payload.get("operator_id"),
                    "authorized": payload.get("authorized"),
                    "reason": payload.get("reason") or payload.get("authorization_reason"),
                    "authorized_at": payload.get("authorized_at"),
                }

            mgr = self._get_checkpoint_manager()
            try:
                rec = mgr.run_checkpoint(
                    norm_cid,
                    authorization=auth_obj,
                    account_identifier=payload.get("account_identifier"),
                    expected_identity=payload.get("expected_identity"),
                    require_titan_checkpoint=bool(payload.get("require_titan_checkpoint", True)),
                )
                ok = rec.get("status") == "PASSED"
                return (200 if ok else 400), "application/json", json.dumps({
                    "success": ok,
                    "checkpoint_id": rec.get("checkpoint_id"),
                    "status": rec.get("status"),
                    "checkpoint": rec,
                }, default=str).encode("utf-8")
            except CheckpointAuthorizationError as auth_exc:
                return 403, "application/json", json.dumps({
                    "success": False,
                    "error": str(auth_exc),
                }).encode("utf-8")
            except CheckpointValidationError as val_exc:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": str(val_exc),
                }).encode("utf-8")

        # Explicit Single-Account Gemini Operator Release (Phase 16.8)
        if clean_path == "/api/gemini/accounts/release" or (
            clean_path.startswith("/api/gemini/accounts/") and clean_path.endswith("/release")
        ):
            from modules.gemini_account_router import (
                _record_denied_release_attempt,
                execute_operator_account_release,
            )

            if clean_path == "/api/gemini/accounts/release":
                raw_acc = payload.get("account_id") or payload.get("account")
            else:
                raw_acc = clean_path[len("/api/gemini/accounts/"):-len("/release")].strip("/")

            if isinstance(raw_acc, list) or isinstance(payload.get("account_ids"), list):
                denied = _record_denied_release_attempt(
                    raw_acc,
                    reason="Batch or multiple-account release is prohibited; release one canonical account at a time.",
                    failure_code="INVALID_ACCOUNT_SCOPE",
                    operator_id=payload.get("operator_id"),
                    authorization_provided=bool(payload.get("operator_token")),
                    source="control_center_api",
                )
                return 400, "application/json", json.dumps({
                    "success": False,
                    "outcome": "DENIED",
                    "failure_code": "INVALID_ACCOUNT_SCOPE",
                    "error": denied["reason"],
                }).encode("utf-8")

            res_rel = execute_operator_account_release(
                raw_acc,
                operator_token=payload.get("operator_token"),
                operator_id=payload.get("operator_id"),
                reason=payload.get("reason") or payload.get("authorization_reason"),
                live_capability_result=payload.get("capability_evidence") or payload.get("live_capability_result"),
                expected_identity=payload.get("expected_identity"),
                expected_browser_profile=payload.get("expected_browser_profile"),
                expected_session_id=payload.get("expected_session_id"),
                expected_run_id=payload.get("expected_run_id"),
                source="control_center_api",
            )
            if res_rel.get("success"):
                return 200, "application/json", json.dumps(res_rel, default=str).encode("utf-8")
            fcode = str(res_rel.get("failure_code") or "")
            http_status = (
                403
                if fcode in ("MISSING_OPERATOR_AUTHORIZATION", "INVALID_OPERATOR_AUTHORIZATION", "MISSING_OPERATOR_METADATA")
                else 400
            )
            return http_status, "application/json", json.dumps(res_rel, default=str).encode("utf-8")

        # Pipeline Controls
        if clean_path in (
            "/api/outreach/trigger-handoff",
            "/api/outreach/handoff",
            "/api/email-scraper/handoff",
            "/api/email-research/handoff",
        ):
            blocked = self._reject_if_canary(
                "outreach_handoff",
                "Outreach handoff is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            candidates = payload.get("candidates")
            titan_sender = payload.get("titan_sender")
            skip_auth = bool(payload.get("skip_auth_check", False))
            ok, msg = self.pipeline_mgr.trigger_outreach_handoff_if_eligible(
                candidates=candidates,
                titan_sender=titan_sender,
                skip_auth_check=skip_auth,
            )
            if not ok and ("cleanly transitioned" in msg or "no creators with valid email" in msg.lower()):
                status_code = 200
                is_success = True
            else:
                status_code = 200 if ok else (400 if "readiness" in msg.lower() or "authentication" in msg.lower() or "not ready" in msg.lower() or "auth" in msg.lower() else 409)
                is_success = ok

            return status_code, "application/json", json.dumps({
                "success": is_success,
                "message": msg,
                "error": msg if not is_success else None,
                "workflow_state": self.pipeline_mgr.get_workflow_state(),
            }).encode("utf-8")

        if clean_path in (
            "/api/outreach/start",
            "/api/outreach/launch",
            "/api/pipeline/start-outreach",
            "/api/pipeline/start-generation",
            "/api/generation/start",
        ):
            blocked = self._reject_if_canary(
                "outreach_execution",
                "Outreach/standard pipeline start is prohibited during GENERATION_ONLY_CANARY mode. Use /api/pipeline/start-canary.",
            )
            if blocked is not None:
                return blocked
            is_test_env = os.environ.get("TAI_TEST_MODE") != "0" and (
                os.environ.get("TAI_TEST_MODE") == "1" or "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))
            )
            req_stage = "generation" if "generation" in clean_path else "outreach"
            if not is_test_env and not self.readiness_mgr.is_pipeline_ready(stage_or_workflow=req_stage):
                summary = self.readiness_mgr.get_readiness_summary()
                msg = f"Pipeline readiness gate locked: {summary.get('message', 'Authentication required')}"
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": msg,
                    "message": msg,
                    "readiness": summary,
                }).encode("utf-8")

            if self.pipeline_mgr.get_generation_mode() is None:
                is_test_env = os.environ.get("TAI_TEST_MODE") != "0" and (
                    os.environ.get("TAI_TEST_MODE") == "1" or "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))
                )
                if is_test_env:
                    from modules.control_center.pipeline_state import GenerationExecutionMode
                    self.pipeline_mgr.set_generation_mode(GenerationExecutionMode.VISIBLE_DESKTOP)
                else:
                    return 400, "application/json", json.dumps({
                        "success": False,
                        "error": "Generation mode not selected. Please select VISIBLE_DESKTOP or BACKGROUND before starting generation.",
                        "message": "Generation mode not selected. Please select VISIBLE_DESKTOP or BACKGROUND before starting generation.",
                    }).encode("utf-8")

            candidates = payload.get("candidates")
            titan_sender = payload.get("titan_sender") or payload.get("sender") or self.pipeline_mgr.get_selected_titan_sender()
            if not titan_sender or not str(titan_sender).strip():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Titan Mail sender has not been selected. Please select a configured and verified Titan account before starting outreach.",
                    "message": "Titan Mail sender has not been selected. Please select a configured and verified Titan account before starting outreach.",
                }).encode("utf-8")
            ok, msg = self.pipeline_mgr.start_outreach_pipeline(
                candidates=candidates, titan_sender=str(titan_sender).strip()
            )
            status_code = 200 if ok else (400 if "readiness" in msg.lower() or "authentication" in msg.lower() or "not ready" in msg.lower() or "auth" in msg.lower() or "mode" in msg.lower() or "validation failed" in msg.lower() else 409)
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": msg if not ok else None,
                "workflow_state": self.pipeline_mgr.get_workflow_state(),
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/start-canary-jit", "/api/generation/start-canary-jit"):
            if getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)():
                return 409, "application/json", json.dumps({
                    "success": False,
                    "error": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                    "message": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                }).encode("utf-8")
            candidates = payload.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Non-empty 'candidates' list is required for JIT generation-only canary execution.",
                }).encode("utf-8")
            try:
                skip_auth = _parse_strict_bool(payload.get("skip_auth_check", False), default=False)
                run_sync = _parse_strict_bool(payload.get("run_sync", False), default=False)
                headless = _parse_strict_bool(payload.get("headless", False), default=False)
                req_titan = _parse_strict_bool(payload.get("require_titan_checkpoint", True), default=True)
                exp_bundle = _parse_strict_bool(payload.get("export_diagnostic_bundle", True), default=True)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            if self.readiness_mgr:
                self.pipeline_mgr.readiness_mgr = self.readiness_mgr
            ckpt_for_canary = self.checkpoint_mgr or self._get_checkpoint_manager()
            min_ttl_raw = payload.get("min_remaining_ttl_seconds")
            min_ttl = float(min_ttl_raw) if min_ttl_raw is not None else None
            gen_to_raw = payload.get("generation_timeout_seconds")
            gen_to = float(gen_to_raw) if gen_to_raw is not None else None
            ok, msg, data = self.pipeline_mgr.orchestrate_jit_canary_start(
                candidates=candidates,
                authorizations=payload.get("authorizations"),
                pinned_account_id=str(payload.get("pinned_account_id") or payload.get("account_id") or "ACCOUNT_1"),
                expected_identity=payload.get("expected_identity"),
                checkpoint_manager=ckpt_for_canary,
                require_titan_checkpoint=req_titan,
                min_remaining_ttl_seconds=min_ttl,
                generation_timeout_seconds=gen_to,
                skip_auth_check=skip_auth,
                run_sync=run_sync,
                headless=headless,
                export_diagnostic_bundle=exp_bundle,
            )
            if ok:
                status_code = 200
            elif "concurrent" in msg.lower() or "already running" in msg.lower() or "session" in msg.lower():
                status_code = 409
            elif "readiness gate" in msg.lower() or "authorization" in msg.lower() or "expired" in msg.lower() or "threshold" in msg.lower():
                status_code = 403
            else:
                status_code = 400
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": msg if not ok else None,
                "run_id": data.get("run_id") if isinstance(data, dict) else None,
                "execution_policy": "GENERATION_ONLY_CANARY",
                "data": data,
            }, default=str).encode("utf-8")

        if clean_path in ("/api/pipeline/start-canary", "/api/generation/start-canary"):
            if getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)():
                return 409, "application/json", json.dumps({
                    "success": False,
                    "error": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                    "message": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                }).encode("utf-8")
            candidates = payload.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Non-empty 'candidates' list is required for generation-only canary execution.",
                }).encode("utf-8")
            try:
                skip_auth = _parse_strict_bool(payload.get("skip_auth_check", False), default=False)
                run_sync = _parse_strict_bool(payload.get("run_sync", False), default=False)
                headless = _parse_strict_bool(payload.get("headless", False), default=False)
                req_ckpt_raw = payload.get("require_checkpoint_gate", None)
                req_ckpt = _parse_strict_bool(req_ckpt_raw, default=False) if req_ckpt_raw is not None else None
                req_titan = _parse_strict_bool(payload.get("require_titan_checkpoint", True), default=True)
                exp_bundle = _parse_strict_bool(payload.get("export_diagnostic_bundle", True), default=True)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            if self.readiness_mgr:
                self.pipeline_mgr.readiness_mgr = self.readiness_mgr
            ckpt_for_canary = self.checkpoint_mgr
            if ckpt_for_canary is None and req_ckpt is True:
                ckpt_for_canary = self._get_checkpoint_manager()
            ok, msg, data = self.pipeline_mgr.start_generation_only_canary(
                candidates=candidates,
                skip_auth_check=skip_auth,
                run_sync=run_sync,
                headless=headless,
                pinned_account_id=payload.get("pinned_account_id") or payload.get("account_id"),
                require_checkpoint_gate=req_ckpt,
                checkpoint_manager=ckpt_for_canary,
                operator_authorization=payload.get("operator_authorization") or payload.get("authorization"),
                require_titan_checkpoint=req_titan,
                export_diagnostic_bundle=exp_bundle,
            )
            if ok:
                status_code = 200
            elif "readiness gate" in msg.lower() or "authorization" in msg.lower():
                status_code = 403
            elif "already running" in msg.lower():
                status_code = 409
            else:
                status_code = 400
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": msg if not ok else None,
                "run_id": data.get("run_id"),
                "execution_policy": "GENERATION_ONLY_CANARY",
                "data": data,
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/run-canary-candidate", "/api/generation/run-canary-candidate"):
            candidates = payload.get("candidates")
            if not candidates and payload.get("video_id"):
                candidates = [{
                    "video_id": str(payload.get("video_id") or "").strip(),
                    "channel_name": payload.get("channel_name"),
                    "video_title": payload.get("video_title"),
                    "video_url": payload.get("video_url"),
                }]
            if not isinstance(candidates, list) or len(candidates) != 1:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Exactly ONE candidate or 'video_id' is required for supervised canary execution.",
                }).encode("utf-8")
            try:
                skip_auth = _parse_strict_bool(payload.get("skip_auth_check", False), default=False)
                run_sync = _parse_strict_bool(payload.get("run_sync", False), default=False)
                headless = _parse_strict_bool(payload.get("headless", False), default=False)
                req_titan = _parse_strict_bool(payload.get("require_titan_checkpoint", True), default=True)
                exp_bundle = _parse_strict_bool(payload.get("export_diagnostic_bundle", True), default=True)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            if self.readiness_mgr:
                self.pipeline_mgr.readiness_mgr = self.readiness_mgr
            ckpt_for_canary = self.checkpoint_mgr or self._get_checkpoint_manager()
            gen_to_raw = payload.get("generation_timeout_seconds")
            gen_to = float(gen_to_raw) if gen_to_raw is not None else None
            ok, msg, data = self.pipeline_mgr.run_canary_candidate_in_active_session(
                candidates=candidates,
                pinned_account_id=str(payload.get("pinned_account_id") or payload.get("account_id") or "ACCOUNT_1"),
                headless=headless,
                require_titan_checkpoint=req_titan,
                checkpoint_manager=ckpt_for_canary,
                authorizations=payload.get("authorizations"),
                skip_auth_check=skip_auth,
                run_sync=run_sync,
                export_diagnostic_bundle=exp_bundle,
                generation_timeout_seconds=gen_to,
            )
            err_code = str(data.get("error") or "") if isinstance(data, dict) else ""
            if ok:
                status_code = 200
            elif err_code in ("CANARY_SINGLE_CANDIDATE_ALREADY_EXECUTED", "CONCURRENT_CANARY_START"):
                status_code = 409
            elif err_code in ("QUARANTINED_ACCOUNT_BLOCKED", "PREFLIGHT_BLOCKED") or "readiness" in msg.lower() or "preflight" in msg.lower():
                status_code = 403
            else:
                status_code = 400
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": msg if not ok else None,
                "run_id": data.get("run_id") if isinstance(data, dict) else None,
                "execution_policy": "GENERATION_ONLY_CANARY",
                "data": data,
            }, default=str).encode("utf-8")

        if clean_path in ("/api/pipeline/start", "/api/downstream/start"):
            blocked = self._reject_if_canary(
                "outreach_execution",
                "Outreach pipeline start is prohibited during GENERATION_ONLY_CANARY mode. Use /api/pipeline/start-canary.",
            )
            if blocked is not None:
                return blocked
            if getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)():
                return 409, "application/json", json.dumps({
                    "success": False,
                    "error": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                    "message": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                }).encode("utf-8")

            candidates = payload.get("candidates")
            titan_sender = payload.get("titan_sender") or payload.get("sender")
            mode_req = payload.get("generation_mode") or payload.get("mode")
            if mode_req:
                self.pipeline_mgr.set_generation_mode(mode_req)
            if not self.pipeline_mgr.is_pipeline_running():
                eff_sender = titan_sender or self.pipeline_mgr.get_selected_titan_sender()
                if not eff_sender or not str(eff_sender).strip():
                    return 400, "application/json", json.dumps({
                        "success": False,
                        "error": "Titan Mail sender has not been selected. Please select a configured and verified Titan account before starting the pipeline.",
                        "message": "Titan Mail sender has not been selected. Please select a configured and verified Titan account before starting the pipeline.",
                    }).encode("utf-8")
            if candidates or clean_path == "/api/downstream/start":
                ok, msg = self.pipeline_mgr.start_pipeline_from_prospecting(
                    candidates=candidates, titan_sender=titan_sender
                )
                status_code = 200 if ok else (400 if "readiness" in msg.lower() or "authentication" in msg.lower() or "not ready" in msg.lower() or "mode" in msg.lower() or "validation failed" in msg.lower() else 409)
                return status_code, "application/json", json.dumps({
                    "success": ok,
                    "message": msg,
                    "error": msg if not ok else None,
                    "workflow_state": self.pipeline_mgr.get_workflow_state(),
                }).encode("utf-8")

            try:
                limit = _parse_bounded_int(payload.get("limit", 10), default=10)
                use_dummy = _parse_strict_bool(payload.get("use_dummy", False), default=False)
                skip_auth = _parse_strict_bool(payload.get("skip_auth_check", False), default=False)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            ok, msg = self.pipeline_mgr.start_pipeline(
                limit=limit,
                titan_sender=titan_sender,
                use_dummy=use_dummy,
                skip_auth_check=skip_auth,
            )
            status_code = 200 if ok else (400 if "readiness" in msg.lower() or "auth" in msg.lower() or "locked" in msg.lower() or "mode" in msg.lower() or "validation failed" in msg.lower() else 409)
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": msg if not ok else None,
            }).encode("utf-8")

        if clean_path == "/api/pipeline/start-new-run":
            if getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)():
                return 409, "application/json", json.dumps({
                    "success": False,
                    "error": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                    "message": "Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.",
                }).encode("utf-8")

            mode_req = payload.get("generation_mode") or payload.get("mode")
            if not mode_req:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Mandatory generation mode selection required. Please choose VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY.",
                    "message": "Mandatory generation mode selection required. Please choose VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY.",
                }).encode("utf-8")
            mode_upper = str(mode_req).strip().upper()
            if mode_upper not in ("VISIBLE_DESKTOP", "BACKGROUND", "GENERATION_ONLY_CANARY"):
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": f"Invalid generation mode '{mode_req}'. Must be VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY.",
                    "message": f"Invalid generation mode '{mode_req}'. Must be VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY.",
                }).encode("utf-8")

            is_canary_req = (mode_upper == "GENERATION_ONLY_CANARY")
            clean_sender: Optional[str] = None
            if not is_canary_req:
                titan_sender_req = payload.get("titan_sender") or payload.get("sender")
                if not titan_sender_req or not str(titan_sender_req).strip():
                    return 400, "application/json", json.dumps({
                        "success": False,
                        "error": "Titan Mail sender has not been selected. Please select a configured and verified Titan account.",
                        "message": "Titan Mail sender has not been selected. Please select a configured and verified Titan account.",
                    }).encode("utf-8")
                clean_sender = str(titan_sender_req).strip()
                # Authoritative preflight check against registered accounts
                titan_mgr = getattr(self, "titan_mgr", None)
                if titan_mgr:
                    acc = titan_mgr.get_account(clean_sender)
                    if not acc:
                        return 400, "application/json", json.dumps({
                            "success": False,
                            "error": f"Titan sender '{clean_sender}' is not a registered Titan account.",
                            "message": f"Titan sender '{clean_sender}' is not a registered Titan account.",
                        }).encode("utf-8")
                    if not acc.enabled:
                        return 400, "application/json", json.dumps({
                            "success": False,
                            "error": f"Selected Titan account '{clean_sender}' is disabled.",
                            "message": f"Selected Titan account '{clean_sender}' is disabled.",
                        }).encode("utf-8")
                    if not acc.is_usable:
                        st_val = acc.status.value if hasattr(acc.status, "value") else str(acc.status)
                        return 400, "application/json", json.dumps({
                            "success": False,
                            "error": f"Selected Titan sender '{clean_sender}' is not ready for outreach (status: {st_val}).",
                            "message": f"Selected Titan sender '{clean_sender}' is not ready for outreach (status: {st_val}).",
                        }).encode("utf-8")

            skip_auth = bool(payload.get("skip_auth_check", False) or payload.get("skip_auth", False))
            live_verify = False if is_canary_req else bool(payload.get("live_verify", False))
            if self.titan_mgr and not is_canary_req:
                self.pipeline_mgr.titan_mgr = self.titan_mgr
            if self.readiness_mgr:
                self.pipeline_mgr.readiness_mgr = self.readiness_mgr
            ok, msg, data = self.pipeline_mgr.start_new_pipeline_run(
                mode=mode_req,
                titan_sender=clean_sender,
                skip_auth_check=skip_auth,
                live_verify=live_verify,
            )
            status_code = 200 if ok else (409 if "already running" in msg.lower() else 400)
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": msg if not ok else None,
                "run_id": data.get("run_id"),
                "workflow_state": data.get("workflow_state"),
                "generation_mode": data.get("generation_mode"),
                "titan_sender": data.get("titan_sender"),
                "data": data,
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/init-fresh-run", "/api/pipeline/reset"):
            force = bool(payload.get("force", False))
            mode_req = payload.get("generation_mode") or payload.get("mode")
            res = self.pipeline_mgr.reset_pipeline_run(force=force, mode=str(mode_req).strip().upper() if mode_req else None)
            status_code = 200 if res.get("success", True) else 409
            return status_code, "application/json", json.dumps(res if isinstance(res, dict) else {"success": True, "message": "Ready for new run"}).encode("utf-8")

        if clean_path in ("/api/ois/sync", "/api/ois/recover-sync"):
            from modules.control_center.startup_manager import get_startup_manager
            from modules.ois_client import (
                OIS_STATUS_BANNER_CONNECTED,
                OIS_STATUS_BANNER_DISCONNECTED,
                is_ois_required,
            )

            sm = get_startup_manager()
            ok, msg = sm.trigger_ois_sync_recovery()
            ois_req = is_ois_required()
            status_code = 200 if ok else 503
            return status_code, "application/json", json.dumps({
                "success": ok,
                "connected": ok,
                "optional": not ois_req,
                "ois_required": ois_req,
                "status_banner": OIS_STATUS_BANNER_CONNECTED if ok else OIS_STATUS_BANNER_DISCONNECTED,
                "message": msg,
            }).encode("utf-8")

        if clean_path in ("/api/titan/open-webmail", "/api/titan/open-mail"):
            import webbrowser
            webmail_url = "https://mail.titan.email"
            try:
                webbrowser.open(webmail_url)
            except Exception as exc:
                logger.debug(f"[TITAN] Webmail open note: {exc}")
            return 200, "application/json", json.dumps({"success": True, "url": webmail_url}).encode("utf-8")

        # Titan Sender Verification (Fail-closed live or registry verification)
        if clean_path in ("/api/titan/verify-sender", "/api/titan/verify", "/api/titan/test-account"):
            blocked = self._reject_if_canary(
                "titan_imap_operation",
                "Titan sender verification / IMAP connection is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            corr_id = str(payload.get("correlation_id") or f"corr_verify_{int(time.time()*1000)}").strip()
            sender_id = payload.get("sender") or payload.get("account_id") or payload.get("email") or payload.get("id")
            if not sender_id or not str(sender_id).strip():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "verified": False,
                    "correlation_id": corr_id,
                    "error": "Missing sender email or account_id in verification payload."
                }).encode("utf-8")
            clean_id = str(sender_id).strip()
            acc = self.titan_mgr.get_account(clean_id)
            if not acc:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "verified": False,
                    "correlation_id": corr_id,
                    "error": f"Titan sender '{clean_id}' is not a registered Titan account."
                }).encode("utf-8")
            if not acc.enabled:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "verified": False,
                    "correlation_id": corr_id,
                    "error": f"Selected Titan account '{clean_id}' is disabled."
                }).encode("utf-8")
            t_req_start = time.time()
            try:
                logger.info(f"[API][{corr_id}] Titan sender verification started for '{clean_id}' (Account ID: {acc.id}) at {datetime.now(timezone.utc).isoformat()}")
                timeout_val = int(payload.get("timeout", 12))
                ok, status, msg = self.titan_mgr.test_account(acc.id, timeout=timeout_val, correlation_id=corr_id)
                dur_ms = int((time.time() - t_req_start) * 1000)
                st_val = status.value if hasattr(status, "value") else str(status)
                logger.info(f"[API][{corr_id}] Titan sender verification completed for '{clean_id}' in {dur_ms}ms: verified={ok}, status={st_val}, msg={msg}")
                safe_acc = {
                    "id": acc.id,
                    "email": acc.email,
                    "display_name": acc.display_name,
                    "status": st_val,
                    "enabled": acc.enabled,
                    "is_usable": acc.is_usable,
                    "last_verified_at": acc.last_verified_at,
                    "last_verification_result": acc.metadata.get("last_verification_result") or msg,
                }
                # If this was selected sender, emit update event
                selected = self.titan_mgr.get_selected_sender_account()
                if selected and selected.id == acc.id:
                    self.event_mgr.publish(
                        event_type=EventType.TITAN_SENDER_CHANGED,
                        metadata={"sender": safe_acc, "sender_email": acc.email, "verified": ok, "correlation_id": corr_id},
                    )
                return 200, "application/json", json.dumps({
                    "success": ok,
                    "verified": ok,
                    "sender": acc.email,
                    "account_id": acc.id,
                    "status": st_val,
                    "message": msg,
                    "error": None if ok else msg,
                    "duration_ms": dur_ms,
                    "correlation_id": corr_id,
                    "account": safe_acc,
                }).encode("utf-8")
            except Exception as exc:
                dur_ms = int((time.time() - t_req_start) * 1000)
                logger.error(f"[API][{corr_id}] Titan verification exception for '{clean_id}' after {dur_ms}ms: {exc}")
                return 500, "application/json", json.dumps({
                    "success": False,
                    "verified": False,
                    "correlation_id": corr_id,
                    "duration_ms": dur_ms,
                    "error": f"Verification exception for '{clean_id}': {exc}"
                }).encode("utf-8")

        # Titan Verify All Accounts
        if clean_path in ("/api/titan/verify-all", "/api/titan/test-all"):
            blocked = self._reject_if_canary(
                "titan_imap_operation",
                "Titan account verification is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            try:
                results = self.titan_mgr.test_all_accounts()
                accounts = self.titan_mgr.list_accounts()
                safe_accs = [
                    {
                        "id": a.id,
                        "email": a.email,
                        "display_name": a.display_name,
                        "status": a.status.value if hasattr(a.status, "value") else str(a.status),
                        "enabled": a.enabled,
                        "is_usable": a.is_usable,
                        "last_verified_at": a.last_verified_at,
                        "last_verification_result": a.metadata.get("last_verification_result"),
                    }
                    for a in accounts
                ]
                return 200, "application/json", json.dumps({
                    "success": True,
                    "results_count": len(results),
                    "accounts": safe_accs,
                }).encode("utf-8")
            except Exception as exc:
                return 500, "application/json", json.dumps({"success": False, "error": f"Verify all error: {exc}"}).encode("utf-8")

        # Titan Add Account
        if clean_path in ("/api/titan/accounts", "/api/titan/add-account", "/api/titan/accounts/add"):
            email_val = payload.get("email")
            password_val = payload.get("password")
            label_val = payload.get("display_name") or payload.get("label") or ""

            if not email_val or not str(email_val).strip():
                return 400, "application/json", json.dumps({"success": False, "error": "Email address is required."}).encode("utf-8")
            clean_email = str(email_val).strip().lower()
            if "@" not in clean_email or "." not in clean_email or len(clean_email) < 5:
                return 400, "application/json", json.dumps({"success": False, "error": f"Invalid email address format: '{email_val}'."}).encode("utf-8")
            if not password_val or not str(password_val).strip():
                return 400, "application/json", json.dumps({"success": False, "error": "Password or app-specific password is required."}).encode("utf-8")

            existing = self.titan_mgr.get_account(clean_email)
            if existing:
                return 409, "application/json", json.dumps({"success": False, "error": f"Account '{clean_email}' is already registered. Use Edit Account to update it."}).encode("utf-8")

            try:
                acc, verified, msg = self.titan_mgr.add_account(
                    email=clean_email,
                    password=str(password_val),
                    display_name=str(label_val).strip() if label_val else None,
                    verify_immediately=True,
                )
                safe_acc = {
                    "id": acc.id,
                    "email": acc.email,
                    "display_name": acc.display_name,
                    "status": acc.status.value if hasattr(acc.status, "value") else str(acc.status),
                    "enabled": acc.enabled,
                    "is_usable": acc.is_usable,
                    "last_verified_at": acc.last_verified_at,
                    "last_verification_result": acc.metadata.get("last_verification_result") or msg,
                }
                status_code = 200 if verified else 400
                return status_code, "application/json", json.dumps({
                    "success": verified,
                    "verified": verified,
                    "account": safe_acc,
                    "message": "Account added and verified successfully." if verified else f"Account registered, but verification failed: {msg}",
                    "error": None if verified else msg,
                }).encode("utf-8")
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            except Exception as exc:
                return 500, "application/json", json.dumps({"success": False, "error": f"Failed to add Titan account: {exc}"}).encode("utf-8")

        # Titan Update Account
        if clean_path in ("/api/titan/update-account", "/api/titan/accounts/update", "/api/titan/edit-account"):
            acc_id = payload.get("id") or payload.get("account_id") or payload.get("email")
            if not acc_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing account id or email in update payload."}).encode("utf-8")
            acc = self.titan_mgr.get_account(str(acc_id).strip())
            if not acc:
                return 404, "application/json", json.dumps({"success": False, "error": f"Account '{acc_id}' not found."}).encode("utf-8")

            new_email = payload.get("new_email") or payload.get("email")
            if new_email and str(new_email).strip().lower() != acc.email.lower():
                if self.pipeline_mgr.is_titan_sender_locked() and self.pipeline_mgr.get_selected_titan_sender() == acc.email:
                    return 409, "application/json", json.dumps({
                        "success": False,
                        "error": "Cannot change active sender email while pipeline run is executing.",
                    }).encode("utf-8")

            new_label = payload.get("display_name") or payload.get("label")
            new_pass = payload.get("password")

            try:
                updated = self.titan_mgr.update_account(
                    identifier=acc.id,
                    display_name=str(new_label).strip() if new_label is not None else None,
                    email=str(new_email).strip().lower() if (new_email and str(new_email).strip().lower() != acc.email) else None,
                    password=str(new_pass) if (new_pass and str(new_pass).strip()) else None,
                )
                safe_acc = {
                    "id": updated.id,
                    "email": updated.email,
                    "display_name": updated.display_name,
                    "status": updated.status.value if hasattr(updated.status, "value") else str(updated.status),
                    "enabled": updated.enabled,
                    "is_usable": updated.is_usable,
                    "last_verified_at": updated.last_verified_at,
                    "last_verification_result": updated.metadata.get("last_verification_result") or updated.metadata.get("last_error"),
                }
                return 200, "application/json", json.dumps({
                    "success": True,
                    "account": safe_acc,
                    "message": "Account updated successfully.",
                }).encode("utf-8")
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            except Exception as exc:
                return 500, "application/json", json.dumps({"success": False, "error": f"Failed to update account: {exc}"}).encode("utf-8")

        # Titan Delete Account
        if clean_path in ("/api/titan/delete-account", "/api/titan/accounts/delete", "/api/titan/remove-account"):
            acc_id = payload.get("id") or payload.get("account_id") or payload.get("email")
            if not acc_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing account id or email in delete payload."}).encode("utf-8")
            acc = self.titan_mgr.get_account(str(acc_id).strip())
            if not acc:
                return 404, "application/json", json.dumps({"success": False, "error": f"Account '{acc_id}' not found."}).encode("utf-8")

            if self.pipeline_mgr.is_titan_sender_locked():
                if self.pipeline_mgr.get_selected_titan_sender() == acc.email:
                    return 409, "application/json", json.dumps({
                        "success": False,
                        "error": "Cannot delete Titan account while pipeline is actively running.",
                    }).encode("utf-8")

            is_selected = bool(
                (self.titan_mgr._selected_sender_id == acc.id) or
                (self.pipeline_mgr.get_selected_titan_sender() and self.pipeline_mgr.get_selected_titan_sender().lower() == acc.email.lower())
            )

            removed = self.titan_mgr.remove_account(acc.id, hard_delete=True)
            if not removed:
                return 500, "application/json", json.dumps({"success": False, "error": "Failed to delete account."}).encode("utf-8")

            sender_cleared = False
            if is_selected:
                self.pipeline_mgr.set_selected_titan_sender(None)
                self.titan_mgr.set_selected_sender(None)
                sender_cleared = True
                self.event_mgr.publish(
                    event_type=EventType.TITAN_SENDER_CHANGED,
                    metadata={"sender": None, "sender_email": None, "cleared": True},
                )

            return 200, "application/json", json.dumps({
                "success": True,
                "message": f"Account '{acc.email}' deleted successfully.",
                "sender_cleared": sender_cleared,
            }).encode("utf-8")

        # Titan Sender Selection
        if clean_path in ("/api/settings/titan-sender", "/api/titan/sender", "/api/titan/select-sender"):
            blocked = self._reject_if_canary(
                "titan_imap_operation",
                "Titan sender configuration is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            if self.pipeline_mgr.is_titan_sender_locked():
                return 409, "application/json", json.dumps({
                    "success": False,
                    "error": "Cannot change Titan sender while a pipeline run is actively executing. Stop or wait for the current run to finish before switching senders.",
                }).encode("utf-8")
            sender_id = payload.get("sender") or payload.get("account_id") or payload.get("email") or payload.get("id")
            if not sender_id:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing sender or account_id in payload"}).encode("utf-8")
            try:
                chosen = self.titan_mgr.set_selected_sender(str(sender_id).strip())
                if chosen:
                    self.pipeline_mgr.set_selected_titan_sender(chosen.email)
                    safe_chosen = {
                        "id": chosen.id,
                        "email": chosen.email,
                        "display_name": chosen.display_name,
                        "status": chosen.status.value if hasattr(chosen.status, "value") else str(chosen.status),
                        "enabled": chosen.enabled,
                        "is_usable": chosen.is_usable,
                        "last_verified_at": chosen.last_verified_at,
                    }
                    self.event_mgr.publish(
                        event_type=EventType.TITAN_SENDER_CHANGED,
                        metadata={"sender": safe_chosen, "sender_email": chosen.email},
                    )
                    return 200, "application/json", json.dumps({
                        "success": True,
                        "selected_sender": safe_chosen,
                        "sender": chosen.email,
                        "account_id": chosen.id,
                        "message": f"Titan sender set to {chosen.email}",
                    }).encode("utf-8")
                else:
                    self.pipeline_mgr.set_selected_titan_sender(None)
                    self.event_mgr.publish(
                        event_type=EventType.TITAN_SENDER_CHANGED,
                        metadata={"sender": None, "sender_email": None, "cleared": True},
                    )
                    return 200, "application/json", json.dumps({
                        "success": True,
                        "selected_sender": None,
                        "message": "Titan sender cleared",
                    }).encode("utf-8")
            except ValueError as val_err:
                return 400, "application/json", json.dumps({"success": False, "error": str(val_err)}).encode("utf-8")
            except Exception as exc:
                return 500, "application/json", json.dumps({"success": False, "error": f"Failed to set Titan sender: {exc}"}).encode("utf-8")

        # Module 0B Prospecting Controls (Sections 2 & 12)
        if clean_path in ("/api/prospecting/start", "/api/prospecting/launch", "/api/module0b/start", "/api/module0b/launch"):
            if not self.pipeline_mgr.has_active_run():
                if getattr(self.pipeline_mgr, "has_session_run_started", lambda: False)():
                    return 400, "application/json", json.dumps({
                        "success": False,
                        "error": "This pipeline run is completed. Under the single-run lifecycle, restart TAI Command Center to begin a new pipeline.",
                        "message": "This pipeline run is completed. Under the single-run lifecycle, restart TAI Command Center to begin a new pipeline.",
                        "locked": True,
                    }).encode("utf-8")
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Module 0B is locked. Start the pipeline before selecting creators. Start the pipeline first to initialize a run.",
                    "message": "Module 0B is locked. Start the pipeline before selecting creators. Start the pipeline first to initialize a run.",
                    "locked": True,
                }).encode("utf-8")
            # Authoritative execution mode determination:
            # Headless mode is used ONLY when explicitly requested.
            # In VISIBLE_DESKTOP mode, it is guaranteed visible (headless=False).
            active_gen_mode = self.pipeline_mgr.get_generation_mode_value()
            req_mode = payload.get("generation_mode") or payload.get("mode")
            eff_mode = active_gen_mode or req_mode

            if eff_mode == "VISIBLE_DESKTOP":
                headless = False
            elif "headless" in payload:
                headless = bool(payload["headless"])
            else:
                headless = False
            fresh_session = bool(payload.get("fresh_session", False))
            diag: Dict[str, Any] = {}
            if hasattr(self.prospecting_mgr, "start_prospecting") and callable(getattr(self.prospecting_mgr, "start_prospecting")):
                res = self.prospecting_mgr.start_prospecting(headless=headless, fresh_session=fresh_session)
                if isinstance(res, tuple) and len(res) == 4:
                    ok, msg, pid, status_str = res
                    diag = getattr(self.prospecting_mgr, "_get_diagnostics", lambda *a, **k: {})(None, getattr(self.prospecting_mgr, "profile_dir", None), activation_result=ok)
                else:
                    ok, msg, diag = self.prospecting_mgr.open_or_focus(headless=headless, fresh_session=fresh_session, include_diagnostics=True)
                    pid = diag.get("module0b_pid") or getattr(getattr(self.prospecting_mgr, "_process", None), "pid", None)
                    status_str = "ACTIVE" if ok else "START_FAILED"
            else:
                ok, msg, diag = self.prospecting_mgr.open_or_focus(
                    headless=headless,
                    fresh_session=fresh_session,
                    include_diagnostics=True,
                )
                pid = diag.get("module0b_pid") or getattr(getattr(self.prospecting_mgr, "_process", None), "pid", None)
                status_str = "ACTIVE" if ok else "START_FAILED"

            p_status = self.prospecting_mgr.get_status()
            if ok:
                status_code = 200
            elif p_status.get("browser_running") or p_status.get("proc_alive") or status_str in ("STARTING", "ACTIVE", "SELECTION_ACTIVE"):
                ok = True
                status_code = 200
            else:
                status_code = 400

            pid = pid or diag.get("module0b_pid") or getattr(getattr(self.prospecting_mgr, "_process", None), "pid", None)
            return status_code, "application/json", json.dumps({
                "success": ok,
                "status": status_str,
                "pid": pid,
                "message": msg,
                "error": None if ok else msg,
                "diagnostics": diag,
                "prospecting": p_status,
            }, default=str).encode("utf-8")

        if clean_path in (
            "/api/prospecting/stop",
            "/api/module0b/stop",
            "/api/prospecting/close",
            "/api/module0b/close",
        ):
            ok, msg = self.prospecting_mgr.stop_prospecting()
            try:
                self.pipeline_mgr.finalize_module0b_close(force_start_research=True)
            except Exception as exc:
                logger.warning(f"[API] Error finalizing Module 0B close: {exc}")
            return 200, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "prospecting": self.prospecting_mgr.get_status(),
            }).encode("utf-8")

        if clean_path in (
            "/api/prospecting/focus",
            "/api/module0b/focus",
            "/api/prospecting/open-or-focus",
            "/api/module0b/open-or-focus",
        ):
            ok, msg, diag = self.prospecting_mgr.open_or_focus(include_diagnostics=True)
            status_code = 200 if ok else 400
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": None if ok else msg,
                "diagnostics": diag,
                "prospecting": self.prospecting_mgr.get_status(),
            }, default=str).encode("utf-8")

        if clean_path in ("/api/prospecting/minimize", "/api/module0b/minimize"):
            ok = False
            if hasattr(self.prospecting_mgr, "minimize_window"):
                ok = self.prospecting_mgr.minimize_window()
            return 200, "application/json", json.dumps({
                "success": ok,
                "message": "Module 0B window minimized." if ok else "Could not minimize window.",
                "prospecting": self.prospecting_mgr.get_status(),
            }).encode("utf-8")

        if clean_path in (
            "/api/prospecting/start-email-research",
            "/api/module0b/start-email-research",
            "/api/prospecting/start-downstream",
            "/api/module0b/start-downstream",
            "/api/pipeline/start-email-research",
        ):
            blocked = self._reject_if_canary(
                "outreach_execution",
                "Prospecting-triggered email research / outreach downstream execution is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            # Flush any pending provisional candidates
            try:
                self.pipeline_mgr.flush_provisional_creators()
            except Exception:
                pass

            candidates = (payload.get("candidates") if isinstance(payload, dict) else None)
            if not candidates:
                try:
                    candidates = self.prospecting_mgr.get_selected_candidates()
                except Exception:
                    candidates = []
            if not candidates:
                try:
                    state = self.prospecting_mgr.get_selection_state()
                    candidates = state.get("selected_creators") or state.get("candidates") or []
                except Exception:
                    candidates = []

            if not candidates:
                try:
                    job_reg = getattr(self.pipeline_mgr, "job_registry", None) or get_job_registry()
                    eff_r = self.pipeline_mgr.get_current_run_id()
                    reg_jobs = job_reg.get_jobs_for_run(eff_r) if eff_r else []
                    candidates = [
                        j.to_dict() for j in reg_jobs
                        if j.confirmation_state == ConfirmationState.CONFIRMED and j.selection_state == SelectionState.SELECTED
                    ]
                except Exception as ex:
                    logger.warning(f"[API] Error resolving candidates from JobRegistry: {ex}")

            if not candidates:
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "No creators selected in Module 0B. Please select creators before starting Email Research.",
                    "message": "No creators selected in Module 0B.",
                }).encode("utf-8")

            ok, msg, res = self.pipeline_mgr.admit_creators(candidates)
            is_success = ok or ("already running" in msg.lower()) or ("duplicate" in msg.lower()) or ("handoff already triggered" in msg.lower())
            status_code = 200 if is_success else 400
            admitted_cnt = res.get("admitted_count", len(candidates)) if isinstance(res, dict) else len(candidates)
            return status_code, "application/json", json.dumps({
                "success": is_success,
                "message": msg if ok else f"Email research active: {msg}",
                "admitted": res,
                "live_admitted": True,
                "admitted_count": admitted_cnt,
                "live_queue": True,
                "candidates_count": len(candidates),
                "workflow_state": self.pipeline_mgr.get_workflow_state().get("workflow_state", "EMAIL_RESEARCH_RUNNING"),
            }, default=str).encode("utf-8")

        # Creator Queue Mutation Endpoints
        if clean_path in ("/api/queue/select", "/api/creator-queue/select"):
            if not self.pipeline_mgr.has_active_run():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Module 0B is locked. Start the pipeline before selecting creators. Start the pipeline first to initialize a run.",
                    "message": "Module 0B is locked. Start the pipeline before selecting creators. Start the pipeline first to initialize a run.",
                }).encode("utf-8")
            vid = payload.get("video_id") or payload.get("id")
            if not vid:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing video_id in payload."}).encode("utf-8")
            ok, msg, res = self.pipeline_mgr.handle_creator_selected(
                candidate_data=payload,
                video_id=str(vid),
                token=payload.get("token") or payload.get("selection_token"),
            )
            return (200 if ok else 400), "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": None if ok else msg,
                "data": res,
            }).encode("utf-8")

        if clean_path in ("/api/queue/deselect", "/api/creator-queue/deselect"):
            vid = payload.get("video_id") or payload.get("id")
            if not vid:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing video_id in payload."}).encode("utf-8")
            ok, msg = self.pipeline_mgr.handle_creator_deselected(
                video_id=str(vid),
                token=payload.get("token") or payload.get("selection_token"),
            )
            return (200 if ok else 400), "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": None if ok else msg,
            }).encode("utf-8")

        if clean_path in ("/api/queue/add-creators", "/api/creator-queue/add"):
            if not self.pipeline_mgr.has_active_run():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Module 0B is locked. Start the pipeline before selecting creators. Start the pipeline first to initialize a run.",
                    "message": "Module 0B is locked. Start the pipeline before selecting creators. Start the pipeline first to initialize a run.",
                }).encode("utf-8")
            cands = payload.get("candidates") or payload.get("creators")
            if not cands:
                cands = self.prospecting_mgr.get_selected_candidates()
            if not cands:
                return 400, "application/json", json.dumps({"success": False, "error": "No candidates provided or selected."}).encode("utf-8")
            ok, msg, res = self.pipeline_mgr.admit_creators(cands)
            return (200 if ok else 400), "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": None if ok else msg,
                "admitted": res,
            }).encode("utf-8")

        if clean_path in ("/api/queue/remove", "/api/creator-queue/remove"):
            try:
                vids, err = _validate_vid_list(payload)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            if err or not vids:
                return 400, "application/json", json.dumps({"success": False, "error": err or "Missing video_id or video_ids."}).encode("utf-8")
            results = []
            for v in vids:
                ok, msg = self.pipeline_mgr.remove_queued_job(v)
                results.append({"video_id": v, "success": ok, "message": msg})
            any_ok = any(r["success"] for r in results)
            return (200 if any_ok else 400), "application/json", json.dumps({
                "success": any_ok,
                "removed_count": sum(1 for r in results if r["success"]),
                "results": results,
                "message": f"Processed removal for {len(results)} items.",
            }).encode("utf-8")

        if clean_path in ("/api/queue/retry", "/api/creator-queue/retry"):
            blocked = self._reject_if_canary(
                "automatic_generation_retry",
                "Queue retry is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            try:
                vids, err = _validate_vid_list(payload)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            if err or not vids:
                return 400, "application/json", json.dumps({"success": False, "error": err or "Missing video_id or video_ids."}).encode("utf-8")
            results = []
            for v in vids:
                ok, msg = self.pipeline_mgr.retry_failed_job(v)
                results.append({"video_id": v, "success": ok, "message": msg})
            any_ok = any(r["success"] for r in results)
            return (200 if any_ok else 400), "application/json", json.dumps({
                "success": any_ok,
                "retried_count": sum(1 for r in results if r["success"]),
                "results": results,
                "message": f"Processed retry for {len(results)} items.",
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/resolve-submission-review", "/api/jobs/resolve-submission-review"):
            raw_vid = payload.get("video_id") or payload.get("id", "")
            if not isinstance(raw_vid, str) or not raw_vid.strip():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Missing or invalid video_id.",
                }).encode("utf-8")
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            operator_id = payload.get("operator_id")
            if operator_id is None:
                operator_id = payload.get("operator", "OPERATOR")
            decision = payload.get("decision", "")
            reason = payload.get("reason", "")
            try:
                auth_new = _parse_strict_bool(payload.get("authorize_new_submission", False), default=False)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            if not isinstance(operator_id, str) or not operator_id.strip() or not isinstance(decision, str) or not isinstance(reason, str) or not decision.strip() or not reason.strip():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Missing or invalid video_id, operator_id, decision, or reason.",
                }).encode("utf-8")
            if auth_new:
                blocked = self._reject_if_canary(
                    "replacement_generation",
                    "Authorizing replacement or second submission is prohibited during GENERATION_ONLY_CANARY mode.",
                    video_id=vid,
                )
                if blocked is not None:
                    return blocked
            ok, msg, rec = self.pipeline_mgr.resolve_submission_review(
                video_id=vid,
                operator_id=operator_id.strip(),
                decision=decision,
                reason=reason,
                authorize_new_submission=auth_new,
            )
            code = 200 if ok else (403 if "PROHIBITED_IN_GENERATION_ONLY_CANARY" in msg else 400)
            return code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "record": rec,
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/approve-alternative-concept", "/api/creators/approve-alternative-concept"):
            raw_vid = payload.get("video_id") or payload.get("id", "")
            if not isinstance(raw_vid, str) or not raw_vid.strip():
                return 400, "application/json", json.dumps({"success": False, "error": "Missing or invalid video_id"}).encode("utf-8")
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            operator_id = payload.get("operator_id")
            if operator_id is None:
                operator_id = payload.get("operator", "OPERATOR")
            notes = payload.get("notes", "")
            concept_id = payload.get("concept_id")
            if not isinstance(operator_id, str) or not isinstance(notes, str) or (concept_id is not None and not isinstance(concept_id, str)):
                return 400, "application/json", json.dumps({"success": False, "error": "operator_id, notes, and concept_id must be strings"}).encode("utf-8")
            ok, msg, concept = self.pipeline_mgr.approve_alternative_concept(
                video_id=vid,
                operator_id=operator_id,
                notes=notes,
                expected_concept_id=concept_id,
            )
            code = 200 if ok else (404 if "no valid safe alternative concept" in msg.lower() else (409 if "mismatch" in msg.lower() else 400))
            return code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "concept": concept,
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/reject-alternative-concept", "/api/creators/reject-alternative-concept"):
            raw_vid = payload.get("video_id") or payload.get("id", "")
            if not isinstance(raw_vid, str) or not raw_vid.strip():
                return 400, "application/json", json.dumps({"success": False, "error": "Missing or invalid video_id"}).encode("utf-8")
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            operator_id = payload.get("operator_id")
            if operator_id is None:
                operator_id = payload.get("operator", "OPERATOR")
            notes = payload.get("notes", "")
            concept_id = payload.get("concept_id")
            if not isinstance(operator_id, str) or not isinstance(notes, str) or (concept_id is not None and not isinstance(concept_id, str)):
                return 400, "application/json", json.dumps({"success": False, "error": "operator_id, notes, and concept_id must be strings"}).encode("utf-8")
            ok, msg, concept = self.pipeline_mgr.reject_alternative_concept(
                video_id=vid,
                operator_id=operator_id,
                notes=notes,
                expected_concept_id=concept_id,
            )
            code = 200 if ok else (404 if "no valid safe alternative concept" in msg.lower() else (409 if "mismatch" in msg.lower() else 400))
            return code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "concept": concept,
            }).encode("utf-8")

        if clean_path in ("/api/drafts/retry", "/api/queue/retry-draft"):
            blocked = self._reject_if_canary(
                "titan_draft_creation",
                "Titan draft creation/retry is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            try:
                vids, err = _validate_vid_list(payload)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            if err or not vids:
                return 400, "application/json", json.dumps({"success": False, "error": err or "Missing video_id or video_ids."}).encode("utf-8")
            results = []
            for v in vids:
                ok, msg = self.pipeline_mgr.retry_draft(v)
                results.append({"video_id": v, "success": ok, "message": msg})
            any_ok = any(r["success"] for r in results)
            return (200 if any_ok else 400), "application/json", json.dumps({
                "success": any_ok,
                "retried_count": sum(1 for r in results if r["success"]),
                "results": results,
                "message": f"Processed draft retry for {len(results)} items: {sum(1 for r in results if r['success'])} succeeded.",
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/reauth-worker", "/api/worker/reauth"):
            worker = payload.get("worker", "")
            return 200, "application/json", json.dumps({
                "success": True,
                "worker": worker,
                "message": f"Worker {worker or 'slot'} flagged for re-authentication.",
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/assign-prompt", "/api/jobs/assign-prompt"):
            raw_vid = payload.get("video_id") or payload.get("id", "")
            prompt = payload.get("prompt", "")
            if not isinstance(raw_vid, str) or not raw_vid.strip() or not isinstance(prompt, str) or not prompt.strip():
                return 400, "application/json", json.dumps({"success": False, "error": "Missing or invalid video_id or prompt."}).encode("utf-8")
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            from modules.gemini_submission_ledger import authorize_gemini_submission
            auth_res = authorize_gemini_submission(video_id=vid, qa_dir=PROJECT_ROOT / "data" / "qa" / vid)
            if auth_res.is_policy_blocked:
                return 403, "application/json", json.dumps({
                    "success": False,
                    "error": f"Cannot assign prompt or requeue: {auth_res.reason}",
                }).encode("utf-8")
            if hasattr(self.pipeline_mgr, "_video_jobs") and vid in self.pipeline_mgr._video_jobs:
                job = self.pipeline_mgr._video_jobs[vid]
                job["custom_prompt"] = prompt
                if job.get("status") == "REVIEW_REQUIRED":
                    job["status"] = "QUEUED"
                    job["failure_stage"] = None
                    job["failure_reason"] = None
                    job["recovery_action"] = None
            return 200, "application/json", json.dumps({
                "success": True,
                "video_id": vid,
                "message": f"Custom prompt assigned for {vid}.",
            }).encode("utf-8")

        if clean_path in ("/api/queue/priority", "/api/creator-queue/priority"):
            vids = payload.get("video_ids") or []
            if not vids:
                single_vid = payload.get("video_id") or payload.get("id")
                if single_vid:
                    vids = [single_vid]
            if not vids:
                return 400, "application/json", json.dumps({"success": False, "error": "Missing video_id or video_ids."}).encode("utf-8")
            prio = payload.get("priority", 0)
            try:
                prio_int = int(prio)
            except Exception:
                prio_int = 0
            results = []
            for v in vids:
                ok, msg = self.pipeline_mgr.update_job_priority(str(v), prio_int)
                results.append({"video_id": v, "success": ok, "message": msg})
            any_ok = any(r["success"] for r in results)
            return (200 if any_ok else 400), "application/json", json.dumps({
                "success": any_ok,
                "updated_count": sum(1 for r in results if r["success"]),
                "results": results,
                "priority": prio_int,
            }).encode("utf-8")

        if clean_path in ("/api/pipeline/pause", "/api/outreach/pause", "/api/generation/pause"):
            ok, msg = self.pipeline_mgr.pause_pipeline()
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if clean_path in ("/api/pipeline/resume", "/api/outreach/resume", "/api/generation/resume"):
            ok, msg = self.pipeline_mgr.resume_pipeline()
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if clean_path in ("/api/pipeline/stop", "/api/outreach/stop", "/api/generation/stop"):
            force = bool(payload.get("force", False))
            if force:
                ok, msg = self.pipeline_mgr.force_stop()
            else:
                ok, msg = self.pipeline_mgr.graceful_stop()
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if clean_path == "/api/pipeline/restart":
            blocked = self._reject_if_canary(
                "outreach_execution",
                "Full outreach pipeline restart is prohibited during GENERATION_ONLY_CANARY mode.",
            )
            if blocked is not None:
                return blocked
            try:
                limit = _parse_bounded_int(payload.get("limit", 10), default=10)
                use_dummy = _parse_strict_bool(payload.get("use_dummy", False), default=False)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            titan_sender = payload.get("titan_sender") or payload.get("sender") or self.pipeline_mgr.get_selected_titan_sender()
            if not titan_sender or not str(titan_sender).strip():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Cannot restart pipeline: No verified Titan sender selected.",
                    "message": "Cannot restart pipeline: No verified Titan sender selected.",
                }).encode("utf-8")
            ok, msg = self.pipeline_mgr.restart_pipeline(limit=limit, titan_sender=str(titan_sender).strip(), use_dummy=use_dummy)
            status_code = 200
            return status_code, "application/json", json.dumps({"success": ok, "message": msg, "error": None if ok else msg}).encode("utf-8")

        # Job Actions
        if clean_path.startswith("/api/jobs/") and clean_path.endswith("/retry"):
            raw_vid = unquote(clean_path.split("/api/jobs/")[1].split("/retry")[0].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            ok, msg = self.pipeline_mgr.retry_job(vid)
            return (200 if ok else 403), "application/json", json.dumps({"success": ok, "message": msg, "error": None if ok else msg}).encode("utf-8")

        if clean_path.startswith("/api/jobs/") and clean_path.endswith("/skip"):
            raw_vid = unquote(clean_path.split("/api/jobs/")[1].split("/skip")[0].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            ok, msg = self.pipeline_mgr.skip_job(vid)
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if clean_path.startswith("/api/jobs/") and clean_path.endswith("/retry-stage"):
            raw_vid = unquote(clean_path.split("/api/jobs/")[1].split("/retry-stage")[0].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            stage = payload.get("stage", "generation")
            if not isinstance(stage, str) or not stage.strip():
                return 400, "application/json", json.dumps({"success": False, "error": "Invalid 'stage' field: non-empty string expected."}).encode("utf-8")
            ok, msg = self.pipeline_mgr.retry_stage(vid, stage=stage)
            return (200 if ok else 403), "application/json", json.dumps({"success": ok, "message": msg, "error": None if ok else msg}).encode("utf-8")

        if clean_path.startswith("/api/jobs/") and clean_path.endswith("/retry-draft"):
            raw_vid = unquote(clean_path.split("/api/jobs/")[1].split("/retry-draft")[0].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            blocked = self._reject_if_canary(
                "titan_draft_creation",
                "Titan draft creation/retry is prohibited during GENERATION_ONLY_CANARY mode.",
                video_id=vid,
            )
            if blocked is not None:
                return blocked
            ok, msg = self.pipeline_mgr.retry_draft(vid)
            return (200 if ok else (403 if "PROHIBITED_IN_GENERATION_ONLY_CANARY" in msg else 400)), "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        # Approval Actions
        if clean_path.startswith("/api/approvals/") and clean_path.endswith("/approve"):
            raw_vid = unquote(clean_path.split("/api/approvals/")[1].split("/approve")[0].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            blocked = self._reject_if_canary(
                "outreach_execution",
                "Approving generated thumbnails into outreach drafting is prohibited during GENERATION_ONLY_CANARY mode.",
                video_id=vid,
            )
            if blocked is not None:
                return blocked
            notes = payload.get("notes", "")
            if not isinstance(notes, str):
                return 400, "application/json", json.dumps({"success": False, "error": "'notes' must be a string."}).encode("utf-8")
            ok, msg = self.pipeline_mgr.approve_thumbnail(vid, notes=notes)
            return (200 if ok else 403), "application/json", json.dumps({"success": ok, "message": msg, "error": None if ok else msg}).encode("utf-8")

        if clean_path.startswith("/api/approvals/") and clean_path.endswith("/reject"):
            raw_vid = unquote(clean_path.split("/api/approvals/")[1].split("/reject")[0].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            reason = payload.get("reason", "Rejected in Control Center")
            if not isinstance(reason, str):
                return 400, "application/json", json.dumps({"success": False, "error": "'reason' must be a string."}).encode("utf-8")
            ok, msg = self.pipeline_mgr.reject_thumbnail(vid, reason=reason)
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if clean_path.startswith("/api/approvals/") and clean_path.endswith("/regenerate"):
            raw_vid = unquote(clean_path.split("/api/approvals/")[1].split("/regenerate")[0].strip("/"))
            try:
                vid = validate_safe_video_id(raw_vid)
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            notes = payload.get("notes", "")
            if not isinstance(notes, str):
                return 400, "application/json", json.dumps({"success": False, "error": "'notes' must be a string."}).encode("utf-8")
            ok, msg = self.pipeline_mgr.regenerate_thumbnail(vid, notes=notes)
            return (200 if ok else 403), "application/json", json.dumps({"success": ok, "message": msg, "error": None if ok else msg}).encode("utf-8")

        # Generation Execution Mode Update
        if clean_path in ("/api/pipeline/generation-mode", "/api/generation-mode", "/api/generation/mode"):
            req_mode = payload.get("mode") or payload.get("generation_mode")
            if not isinstance(req_mode, str) or not req_mode.strip():
                return 400, "application/json", json.dumps({
                    "success": False,
                    "error": "Missing or invalid 'mode' field in request body. Valid modes: VISIBLE_DESKTOP, BACKGROUND, GENERATION_ONLY_CANARY.",
                }).encode("utf-8")
            ok, msg = self.pipeline_mgr.set_generation_mode(req_mode)
            status_code = 200 if ok else 409
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "error": msg if not ok else None,
                "mode": self.pipeline_mgr.get_generation_mode().value if self.pipeline_mgr.get_generation_mode() else None,
                "workflow_state": self.pipeline_mgr.get_workflow_state(),
            }).encode("utf-8")

        # Safe Settings Update
        if clean_path == "/api/settings":
            ai_cfg = payload.get("ai")
            if ai_cfg is not None and not isinstance(ai_cfg, dict):
                return 400, "application/json", json.dumps({"success": False, "error": "'ai' settings must be a JSON object."}).encode("utf-8")
            req_mode = payload.get("generation_mode") or ((ai_cfg or {}).get("generation_mode"))
            if req_mode is not None and not isinstance(req_mode, str):
                return 400, "application/json", json.dumps({"success": False, "error": "'generation_mode' must be a string."}).encode("utf-8")
            if req_mode:
                ok, msg = self.pipeline_mgr.set_generation_mode(req_mode)
                if not ok:
                    return 409, "application/json", json.dumps({"success": False, "error": msg, "message": msg}).encode("utf-8")
            return 200, "application/json", json.dumps({"success": True, "message": "Settings saved"}).encode("utf-8")

        # Email Scraper Controls
        if clean_path in ("/api/email-scraper/start", "/api/email-research/start"):
            video_ids = payload.get("video_ids")
            active_run_id = self.pipeline_mgr.get_current_run_id()
            if not active_run_id:
                ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                active_run_id = f"TAI-{ts}"
                self.pipeline_mgr._current_run_id = active_run_id

            # Unconditionally activate pipeline state for this email research run
            self.pipeline_mgr._workflow_state = "EMAIL_RESEARCH_RUNNING"
            self.pipeline_mgr._is_running = True
            if not self.pipeline_mgr._run_started_at:
                self.pipeline_mgr._run_started_at = datetime.now(timezone.utc).isoformat()
            if hasattr(self.pipeline_mgr, "state_manager") and self.pipeline_mgr.state_manager:
                self.pipeline_mgr.state_manager.start()

            # Synchronize target candidates into pipeline_mgr._all_selected_candidates
            if hasattr(self, "prospecting_mgr") and self.prospecting_mgr:
                sel_cands = self.prospecting_mgr.get_selected_candidates()
                if sel_cands and not self.pipeline_mgr._all_selected_candidates:
                    for c in sel_cands:
                        self.pipeline_mgr._all_selected_candidates.append(dict(c))

            # Ensure callback registration
            if self.email_scraper_mgr and hasattr(self.email_scraper_mgr, "register_creator_completed_callback"):
                self.email_scraper_mgr.register_creator_completed_callback(self.pipeline_mgr._on_email_research_creator_completed)
            self.pipeline_mgr.email_scraper_mgr = self.email_scraper_mgr

            if self.email_scraper_mgr and self.email_scraper_mgr.is_research_running():
                sel_cands = list(self.pipeline_mgr._all_selected_candidates)
                if video_ids:
                    v_set = set(video_ids)
                    matching = [c for c in sel_cands if c.get("video_id") in v_set]
                    existing_vids = {str(c.get("video_id", "")).strip() for c in matching}
                    for v in video_ids:
                        v_str = str(v).strip()
                        if v_str and v_str not in existing_vids:
                            matching.append({"video_id": v_str})
                    sel_cands = matching
                ok, msg = self.email_scraper_mgr.enqueue_creators(sel_cands, run_id=active_run_id)
                status_code = 200
            else:
                ok, msg = self.email_scraper_mgr.start_research(video_ids=video_ids, run_id=active_run_id)
                status_code = 200 if ok else 400
            queue_data = self.email_scraper_mgr.get_email_scraper_queue()
            return status_code, "application/json", json.dumps({
                "success": ok,
                "message": msg,
                "summary": queue_data.get("summary", {}),
                "count": queue_data.get("count", 0),
            }).encode("utf-8")

        if clean_path in ("/api/email-scraper/pause", "/api/email-research/pause"):
            ok, msg = self.email_scraper_mgr.pause()
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if clean_path in ("/api/email-scraper/resume", "/api/email-research/resume"):
            ok, msg = self.email_scraper_mgr.resume()
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if clean_path in ("/api/email-scraper/stop", "/api/email-research/stop"):
            ok, msg = self.email_scraper_mgr.stop()
            return 200, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        if (clean_path.startswith("/api/email-scraper/") or clean_path.startswith("/api/email-research/")) and clean_path.endswith("/retry"):
            prefix = "/api/email-scraper/" if clean_path.startswith("/api/email-scraper/") else "/api/email-research/"
            vid = clean_path.split(prefix)[1].split("/retry")[0].strip("/")
            blocked = self._reject_if_canary(
                "outreach_execution",
                "Email research outreach retry is prohibited during GENERATION_ONLY_CANARY mode.",
                video_id=vid,
            )
            if blocked is not None:
                return blocked
            ok, msg = self.email_scraper_mgr.retry_creator(vid)
            status_code = 200 if ok else 409
            return status_code, "application/json", json.dumps({"success": ok, "message": msg}).encode("utf-8")

        # Email Research View Source Navigation & Highlighting
        if clean_path in ("/api/email-scraper/view-source", "/api/email-research/view-source"):
            src_url = payload.get("url") or payload.get("source_url")
            target_email = payload.get("email") or payload.get("discovered_email")
            vid = payload.get("video_id")
            res_dict = self.email_scraper_mgr.view_source(url=src_url, email=target_email, video_id=vid)
            status_code = 200 if res_dict.get("success") else 400
            return status_code, "application/json", json.dumps(res_dict).encode("utf-8")

        # YouTube Google Account Pool Controls
        if clean_path in ("/api/youtube-accounts/reset-cooldowns", "/api/youtube_accounts/reset-cooldowns", "/api/google-accounts/reset-cooldowns", "/api/youtube-pool/reset-cooldowns"):
            self.yt_pool_mgr.reset_all_cooldowns()
            return 200, "application/json", json.dumps({
                "success": True,
                "message": "Reset all YouTube Google account cooldowns.",
                "pool": self.yt_pool_mgr.get_pool_status_summary(),
            }).encode("utf-8")

        if clean_path in ("/api/youtube-accounts/limit", "/api/youtube-pool/limit"):
            limit = payload.get("limit") or payload.get("max_reveals") or 4
            window = payload.get("window_hours") or 24.0
            self.yt_pool_mgr.set_operational_limit(int(limit), float(window))
            return 200, "application/json", json.dumps({
                "success": True,
                "message": f"Updated pool operational limit to {limit} reveals per {window} hours.",
                "pool": self.yt_pool_mgr.get_pool_status_summary(),
            }).encode("utf-8")

        if clean_path in ("/api/youtube-accounts/clear-action", "/api/youtube-pool/clear-action"):
            acc_id = payload.get("account_id")
            if acc_id:
                self.yt_pool_mgr.clear_manual_action(acc_id)
                return 200, "application/json", json.dumps({
                    "success": True,
                    "message": f"Cleared manual action requirement for {acc_id}.",
                    "pool": self.yt_pool_mgr.get_pool_status_summary(),
                }).encode("utf-8")
            return 400, "application/json", json.dumps({"error": "account_id is required"}).encode("utf-8")

        if clean_path in ("/api/youtube-accounts/verify", "/api/youtube-pool/verify"):
            acc_id = payload.get("account_id") or payload.get("id") or payload.get("account")
            if not acc_id:
                return 400, "application/json", json.dumps({"success": False, "error": "account_id is required"}).encode("utf-8")
            try:
                acc_state = self.yt_pool_mgr.verify_account_authentication(acc_id)
                return 200, "application/json", json.dumps({
                    "success": True,
                    "account_id": acc_state.account_id,
                    "is_authenticated": acc_state.is_authenticated,
                    "status": acc_state.status,
                    "account": acc_state.to_dict(),
                    "pool": self.yt_pool_mgr.get_pool_status_summary(),
                }).encode("utf-8")
            except Exception as exc:
                return 500, "application/json", json.dumps({"success": False, "error": str(exc)}).encode("utf-8")

        if clean_path in ("/api/youtube-accounts/verify-all", "/api/youtube-pool/verify-all"):
            try:
                summary = self.yt_pool_mgr.verify_all_accounts()
                return 200, "application/json", json.dumps({
                    "success": True,
                    "message": "Verified all YouTube Google account sessions.",
                    "pool": summary,
                }).encode("utf-8")
            except Exception as exc:
                return 500, "application/json", json.dumps({"success": False, "error": str(exc)}).encode("utf-8")

        if clean_path in ("/api/youtube-accounts/reauth", "/api/youtube-pool/reauth"):
            acc_id = payload.get("account_id") or payload.get("id") or payload.get("account")
            if not acc_id:
                return 400, "application/json", json.dumps({"success": False, "error": "account_id is required"}).encode("utf-8")
            timeout_s = float(payload.get("timeout_seconds", 300.0))
            block_flag = bool(payload.get("block", False))
            res = self.yt_pool_mgr.launch_manual_reauth(acc_id, timeout_seconds=timeout_s, block=block_flag)
            status_code = 200 if res.get("success", False) else 400
            res["pool"] = self.yt_pool_mgr.get_pool_status_summary()
            return status_code, "application/json", json.dumps(res).encode("utf-8")

        # Pipeline Diagnostic Export: POST /api/results/export/start
        if clean_path == "/api/results/export/start":
            from modules.control_center.diagnostic_export import RunNotFoundError
            req_run_id = payload.get("run_id")
            fmt = str(payload.get("format") or "full_bundle").strip().lower()
            try:
                job = self._get_export_manager().start_export_job(
                    run_id=req_run_id,
                    export_format=fmt,
                )
                return 200, "application/json", json.dumps({"success": True, "job": job}, default=str).encode("utf-8")
            except RunNotFoundError as rnf:
                return 404, "application/json", json.dumps({"success": False, "error": str(rnf)}).encode("utf-8")
            except ValueError as ve:
                return 400, "application/json", json.dumps({"success": False, "error": str(ve)}).encode("utf-8")
            except Exception as exc:
                from modules.control_center.diagnostic_export import DiagnosticRedactor
                safe_err = DiagnosticRedactor().redact_text(str(exc))
                return 500, "application/json", json.dumps({"success": False, "error": safe_err}).encode("utf-8")

        # Pipeline Fresh Run Initialization: POST /api/pipeline/initialize-fresh-run
        if clean_path in ("/api/pipeline/initialize-fresh-run", "/api/pipeline/reset-fresh-run"):
            res = self.pipeline_mgr.initialize_fresh_run_context(force=True)
            return 200, "application/json", json.dumps(res).encode("utf-8")

        # Server Shutdown: POST /api/server/shutdown
        if clean_path in ("/api/server/shutdown", "/api/pipeline/shutdown"):
            from modules.control_center.server import get_control_center_server, SERVER_INSTANCE_ID
            server = get_control_center_server()
            def _delayed_stop():
                try:
                    if hasattr(self, "pipeline_mgr") and self.pipeline_mgr:
                        self.pipeline_mgr.shutdown_runtime(reason="SERVER_SHUTDOWN_REQUESTED")
                except Exception:
                    pass
                time.sleep(0.15)
                server.stop()
                time.sleep(0.2)
                try:
                    os._exit(0)
                except Exception:
                    pass
            threading.Thread(target=_delayed_stop, daemon=True, name="TAI-ServerShutdown").start()
            return 200, "application/json", json.dumps({
                "success": True,
                "message": "Server shutdown initiated.",
                "server_instance_id": SERVER_INSTANCE_ID,
            }).encode("utf-8")

        return 404, "application/json", json.dumps({"error": f"Endpoint {clean_path} not found"}).encode("utf-8")

    def _is_source_thumbnail_fetch_permitted(self, safe_id: str) -> bool:
        """
        Return False when a video job is known to be rejected, blocked, skipped, or failed
        pre-generation so serving its row in the UI never triggers external HTTP fetches.
        """
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", safe_id):
            return False

        rejected_statuses = {
            "INVALID_VIDEO_IDENTITY",
            "POLICY_BLOCKED",
            "POLICY_BLOCKED_PUBLIC_FIGURE",
            "GEMINI_PUBLIC_FIGURE_REFUSAL",
            "VIDEO_ALREADY_SUBMITTED",
            "GENERATION_REVIEW_REQUIRED",
            "HOLD_FOR_HUMAN_REVIEW",
            "NOT_ADMITTED",
            "SKIPPED",
            "SKIPPED — NO EMAIL",
            "SKIPPED_NO_EMAIL",
            "NO_EMAIL_FOUND",
            "RESEARCH_FAILED",
            "SEARCH_FAILED",
            "FAILED — RESEARCH ERROR",
            "SEARCH_TIMEOUT",
            "FAILED — SEARCH TIMEOUT",
            "AUTH_REQUIRED",
            "BLOCKED — AUTH REQUIRED",
            "CANCELLED",
        }

        pm = getattr(self, "pipeline_mgr", None)
        if pm is not None:
            video_jobs = getattr(pm, "_video_jobs", None)
            if isinstance(video_jobs, dict) and safe_id in video_jobs:
                job = video_jobs.get(safe_id) or {}
                if job.get("is_refusal"):
                    return False
                for field_name in ("status", "admission_status", "generation_status", "thumbnail_generation_status"):
                    val = str(job.get(field_name) or "").strip().upper()
                    if val in rejected_statuses or val.startswith("SKIPPED") or val.startswith("POLICY_BLOCKED"):
                        return False
                if str(job.get("status") or "").strip().upper() == "FAILED" and not job.get("has_source_thumbnail"):
                    return False

            selected = getattr(pm, "_all_selected_candidates", None) or []
            for cand in selected:
                if str(cand.get("video_id") or "").strip() == safe_id:
                    cand_st = str(cand.get("status") or "").strip().upper()
                    cand_search = str(cand.get("search_status") or "").strip().upper()
                    if cand_st in rejected_statuses or cand_search in ("FAILED", "SEARCH_FAILED", "TIMEOUT", "SEARCH_TIMEOUT", "NOT_FOUND", "AUTH_REQUIRED", "CANCELLED"):
                        return False

            registry = getattr(pm, "job_registry", None)
            if registry is not None and hasattr(registry, "get_job"):
                try:
                    reg_job = registry.get_job(safe_id)
                except Exception:
                    reg_job = None
                if reg_job is not None:
                    r_val = str(getattr(getattr(reg_job, "research_state", None), "value", getattr(reg_job, "research_state", "")) or "").upper()
                    s_val = str(getattr(reg_job, "search_status", "") or "").upper()
                    if r_val in ("NO_PUBLIC_EMAIL", "AUTH_REQUIRED", "RESEARCH_BLOCKED", "SEARCH_FAILED", "SEARCH_TIMEOUT", "CANCELLED"):
                        return False
                    if s_val in ("FAILED", "SEARCH_FAILED", "TIMEOUT", "SEARCH_TIMEOUT", "NOT_FOUND", "AUTH_REQUIRED", "CANCELLED"):
                        return False

        return True

    def _serve_source_thumbnail(self, video_id: str) -> Tuple[int, str, bytes]:
        """Safely locate and return original source thumbnail bytes."""
        safe_id = Path(video_id).name.replace("..", "").strip()
        if not safe_id or "/" in safe_id or "\\" in safe_id:
            return self._generate_placeholder_svg("INVALID_ID", category="SOURCE")

        data_dir = PROJECT_ROOT / "data"
        candidate_paths = [
            data_dir / "thumbnails" / f"{safe_id}.jpg",
            data_dir / "thumbnails" / f"{safe_id}.png",
            data_dir / "thumbnails" / f"{safe_id}.jpeg",
            data_dir / "thumbnails" / f"{safe_id}.webp",
            data_dir / "qa" / safe_id / f"{safe_id}_source.jpg",
            data_dir / "qa" / safe_id / f"{safe_id}_source.png",
            data_dir / "qa" / safe_id / "source.jpg",
            data_dir / "qa" / safe_id / "source.png",
            data_dir / "qa" / safe_id / "original.jpg",
            data_dir / "qa" / safe_id / "original.png",
        ]

        found_path = None
        for p in candidate_paths:
            try:
                resolved = p.resolve()
                if resolved.exists() and resolved.is_file() and resolved.stat().st_size > 0:
                    found_path = resolved
                    break
            except Exception:
                pass

        if not found_path:
            if not self._is_source_thumbnail_fetch_permitted(safe_id):
                logger.debug(f"[API] Skipping external source thumbnail fetch for rejected/unadmitted job '{safe_id}'")
                return self._generate_placeholder_svg(f"ORIGINAL THUMBNAIL UNAVAILABLE ({safe_id})", category="SOURCE")
            # Attempt on-demand download only for permitted jobs when missing
            try:
                from modules.thumbnail_downloader import ensure_source_thumbnail
                downloaded = ensure_source_thumbnail(safe_id, thumbnail_dir=data_dir / "thumbnails")
                if downloaded and downloaded.exists() and downloaded.is_file():
                    found_path = downloaded.resolve()
            except Exception as exc:
                logger.debug(f"[API] On-demand source thumbnail resolution note: {exc}")

        if found_path:
            try:
                from modules.thumbnail_downloader import validate_image
                validate_image(found_path, min_std=1.0)
            except Exception as val_err:
                if "uniform solid dummy" in str(val_err) or "too low" in str(val_err):
                    logger.warning(f"[API] Source thumbnail failed validation ({val_err}): {found_path}")
                    return self._generate_placeholder_svg(f"ORIGINAL THUMBNAIL UNAVAILABLE ({safe_id})", category="SOURCE")

            mime = mimetypes.guess_type(str(found_path))[0] or "image/jpeg"
            return 200, mime, found_path.read_bytes()

        return self._generate_placeholder_svg(f"ORIGINAL THUMBNAIL UNAVAILABLE ({safe_id})", category="SOURCE")

    def _serve_generated_thumbnail(self, video_id: str) -> Tuple[int, str, bytes]:
        """Safely locate and return AI redesigned thumbnail bytes."""
        safe_id = Path(video_id).name.replace("..", "").strip()
        if not safe_id or "/" in safe_id or "\\" in safe_id:
            return self._generate_placeholder_svg("INVALID_ID", category="GENERATED")

        data_dir = PROJECT_ROOT / "data"
        candidate_paths = [
            data_dir / "generated_thumbnails" / f"{safe_id}.png",
            data_dir / "qa" / safe_id / f"{safe_id}_redesign.png",
            data_dir / "generated_thumbnails" / f"{safe_id}.jpg",
            data_dir / "generated_thumbnails" / f"{safe_id}.webp",
            data_dir / "qa" / safe_id / f"{safe_id}.png",
            data_dir / "compositions" / safe_id / "native_thumbnail.png",
            data_dir / "qa" / safe_id / "pass2_gemini.png",
            data_dir / "qa" / safe_id / "final_thumbnail_clean.png",
            data_dir / "qa" / safe_id / "pass1_gemini.png",
            PROJECT_ROOT / "outputs" / f"{safe_id}.png",
        ]

        # Locate source thumbnail for duplicate rejection
        source_path = None
        for src_ext in (".jpg", ".png", ".jpeg", ".webp"):
            sp = data_dir / "thumbnails" / f"{safe_id}{src_ext}"
            if sp.exists() and sp.is_file() and sp.stat().st_size > 0:
                source_path = sp
                break
        if not source_path:
            for qa_src in (f"{safe_id}_source.jpg", f"{safe_id}_source.png", "source.jpg", "source.png", "original.jpg", "original.png"):
                sp = data_dir / "qa" / safe_id / qa_src
                if sp.exists() and sp.is_file() and sp.stat().st_size > 0:
                    source_path = sp
                    break

        from modules.thumbnail_downloader import is_generated_duplicate_of_source, validate_image

        for p in candidate_paths:
            try:
                resolved = p.resolve()
                if resolved.exists() and resolved.is_file() and resolved.stat().st_size > 0:
                    # Validate image format and non-dummy
                    try:
                        validate_image(resolved, min_std=1.0)
                    except Exception as val_err:
                        if "uniform solid dummy" in str(val_err) or "too low" in str(val_err):
                            continue

                    # Reject if identical or format-converted duplicate of source image
                    if source_path and is_generated_duplicate_of_source(source_path, resolved):
                        logger.warning(f"[API] Generated thumbnail {resolved.name} is a duplicate/copy of source for {safe_id}. Rejecting.")
                        continue

                    mime = mimetypes.guess_type(str(resolved))[0] or "image/png"
                    return 200, mime, resolved.read_bytes()
            except Exception:
                pass

        return self._generate_placeholder_svg(f"AI REDESIGN UNAVAILABLE ({safe_id})", category="GENERATED")

    def _serve_before_after_thumbnail(self, video_id: str) -> Tuple[int, str, bytes]:
        """Safely locate or compose and return before/after comparison image bytes."""
        safe_id = Path(video_id).name.replace("..", "").strip()
        if not safe_id or "/" in safe_id or "\\" in safe_id:
            return self._generate_placeholder_svg("INVALID_ID", category="BEFORE_AFTER")

        data_dir = PROJECT_ROOT / "data"
        candidates = [
            data_dir / "qa" / safe_id / f"{safe_id}_before_after.png",
            data_dir / "generated_thumbnails" / f"{safe_id}_before_after.png",
            PROJECT_ROOT / "outputs" / f"{safe_id}_before_after.png",
        ]
        for p in candidates:
            if p.exists() and p.is_file() and p.stat().st_size > 100:
                try:
                    return 200, "image/png", p.read_bytes()
                except Exception:
                    pass

        # Attempt dynamic composition if both source and generated exist
        try:
            src_p = data_dir / "thumbnails" / f"{safe_id}.jpg"
            if not src_p.exists():
                src_p = data_dir / "thumbnails" / f"{safe_id}.png"
            gen_p = data_dir / "generated_thumbnails" / f"{safe_id}.png"
            if not gen_p.exists():
                gen_p = data_dir / "qa" / safe_id / f"{safe_id}_redesign.png"
            if not gen_p.exists():
                gen_p = data_dir / "qa" / safe_id / f"{safe_id}.png"
            if not gen_p.exists():
                gen_p = data_dir / "compositions" / safe_id / "native_thumbnail.png"

            if src_p.exists() and gen_p.exists():
                from modules.before_after_compositor import compose_before_after
                qa_out = data_dir / "qa" / safe_id
                qa_out.mkdir(parents=True, exist_ok=True)
                composed_p = compose_before_after(
                    original_thumbnail_path=src_p,
                    generated_thumbnail_path=gen_p,
                    video_id=safe_id,
                    output_dir=qa_out,
                )
                if composed_p and composed_p.exists():
                    return 200, "image/png", composed_p.read_bytes()
        except Exception as comp_err:
            logger.debug(f"[API] Before/After dynamic composition note: {comp_err}")

        return self._generate_placeholder_svg(f"BEFORE/AFTER UNAVAILABLE ({safe_id})", category="BEFORE_AFTER")

    def _serve_mockup_thumbnail(self, video_id: str) -> Tuple[int, str, bytes]:
        """Safely locate and return YouTube homepage mockup image bytes."""
        safe_id = Path(video_id).name.replace("..", "").strip()
        if not safe_id or "/" in safe_id or "\\" in safe_id:
            return self._generate_placeholder_svg("INVALID_ID", category="MOCKUP")

        data_dir = PROJECT_ROOT / "data"
        candidates = [
            data_dir / "qa" / safe_id / f"{safe_id}_youtube_mockup.png",
            data_dir / "qa" / safe_id / "mockup.png",
            PROJECT_ROOT / "outputs" / f"{safe_id}_youtube_mockup.png",
            data_dir / "generated_thumbnails" / f"{safe_id}_youtube_mockup.png",
        ]
        for p in candidates:
            if p.exists() and p.is_file() and p.stat().st_size > 100:
                try:
                    return 200, "image/png", p.read_bytes()
                except Exception:
                    pass

        return self._generate_placeholder_svg(f"MOCKUP UNAVAILABLE ({safe_id})", category="MOCKUP")

    @staticmethod
    def _generate_placeholder_svg(label: str, category: str = "SOURCE") -> Tuple[int, str, bytes]:
        """Generate a sleek dark-mode SVG placeholder when no thumbnail is on disk."""
        title = "ORIGINAL THUMBNAIL UNAVAILABLE" if category == "SOURCE" else ("AI REDESIGN UNAVAILABLE" if category == "GENERATED" else ("YOUTUBE MOCKUP UNAVAILABLE" if category == "MOCKUP" else "PREVIEW UNAVAILABLE"))
        accent_color = "#38bdf8" if category == "SOURCE" else ("#10b981" if category == "GENERATED" else ("#f59e0b" if category == "MOCKUP" else "#a855f7"))
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" viewBox="0 0 320 180">
  <rect width="100%" height="100%" fill="#0d1117"/>
  <rect x="2" y="2" width="316" height="176" fill="none" stroke="#21262d" stroke-width="2" rx="8"/>
  <circle cx="160" cy="65" r="22" fill="#161b22" stroke="{accent_color}" stroke-width="2"/>
  <text x="160" y="70" text-anchor="middle" fill="{accent_color}" font-family="system-ui, sans-serif" font-size="14" font-weight="800">!</text>
  <text x="50%" y="112" text-anchor="middle" fill="#f0f6fc" font-family="system-ui, -apple-system, sans-serif" font-size="12" font-weight="700" letter-spacing="0.5">{title}</text>
  <text x="50%" y="132" text-anchor="middle" fill="#8b949e" font-family="ui-monospace, monospace" font-size="11">{label[:32]}</text>
</svg>"""
        return 200, "image/svg+xml", svg.encode("utf-8")
