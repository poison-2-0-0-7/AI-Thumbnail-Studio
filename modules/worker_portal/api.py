"""
modules/worker_portal/api.py
============================
HTTP API Layer and WSGI Application for Worker Portal.
Exposes hardened REST JSON endpoints, health/readiness checks, and serves the Operator UI.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from loguru import logger

from modules.worker_portal.artifact_service import (
    ArtifactNotFoundError,
    PathTraversalSecurityError,
)
from modules.worker_portal.assignment import AssignmentConflictError
from modules.worker_portal.config import PortalConfig
from modules.worker_portal.domain import (
    IntakeFilter,
    IntakeStatus,
    JobFilter,
    JobStatus,
    ReviewDecision,
    Worker,
    WorkerRole,
)
from modules.worker_portal.rbac import Permission, PermissionDeniedError
from modules.worker_portal.service import WorkerPortalService
from modules.worker_portal.state_machine import StateTransitionError
from modules.worker_portal.ui import PORTAL_HTML

SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("X-XSS-Protection", "1; mode=block"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
]


class JSONResponse:
    """Helper for constructing WSGI JSON responses with production security headers."""

    def __init__(self, data: Any, status_code: int = 200, headers: Optional[List[Tuple[str, str]]] = None) -> None:
        self.data = data
        self.status_code = status_code
        self.headers = headers or []

    def to_wsgi(self, start_response: Callable) -> List[bytes]:
        body = json.dumps(self.data, default=str).encode("utf-8")
        status_line = f"{self.status_code} OK" if self.status_code == 200 else f"{self.status_code} Error"
        resp_headers = [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
        ] + SECURITY_HEADERS + self.headers
        start_response(status_line, resp_headers)
        return [body]


class BinaryResponse:
    """Helper for serving binary file payloads (e.g. thumbnail images) with security headers."""

    def __init__(self, data: bytes, mime_type: str = "image/png", status_code: int = 200) -> None:
        self.data = data
        self.mime_type = mime_type
        self.status_code = status_code

    def to_wsgi(self, start_response: Callable) -> List[bytes]:
        status_line = "200 OK" if self.status_code == 200 else f"{self.status_code} Error"
        resp_headers = [
            ("Content-Type", self.mime_type),
            ("Content-Length", str(len(self.data))),
            ("Cache-Control", "no-cache"),
        ] + SECURITY_HEADERS
        start_response(status_line, resp_headers)
        return [self.data]


class HTMLResponse:
    """Helper for serving HTML page with security headers."""

    def __init__(self, html_str: str, status_code: int = 200) -> None:
        self.body = html_str.encode("utf-8")
        self.status_code = status_code

    def to_wsgi(self, start_response: Callable) -> List[bytes]:
        status_line = "200 OK" if self.status_code == 200 else f"{self.status_code} Error"
        resp_headers = [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(self.body))),
        ] + SECURITY_HEADERS
        start_response(status_line, resp_headers)
        return [self.body]


class WorkerPortalAPI:
    """WSGI Application handling Worker Portal HTTP API routing, observability, and security."""

    def __init__(
        self,
        service: Optional[WorkerPortalService] = None,
        config: Optional[PortalConfig] = None,
    ) -> None:
        self.config = config or PortalConfig.from_env()
        self.service = service or WorkerPortalService()

    def __call__(self, environ: Dict[str, Any], start_response: Callable) -> List[bytes]:
        """WSGI entrypoint."""
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET").upper()
        query_str = environ.get("QUERY_STRING", "")
        params = parse_qs(query_str)

        try:
            # 1. Observability: Health and Readiness Endpoints
            if path == "/health" and method == "GET":
                return JSONResponse({
                    "status": "HEALTHY",
                    "service": "AI Thumbnail Studio Worker Portal",
                    "version": "1.0.0",
                    "environment": self.config.env,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }).to_wsgi(start_response)

            if path == "/ready" and method == "GET":
                try:
                    stats = self.service.db.get_dashboard_counts()
                    return JSONResponse({
                        "status": "READY",
                        "database": "CONNECTED",
                        "environment": self.config.env,
                        "stats": stats,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }).to_wsgi(start_response)
                except Exception as ex:
                    logger.error(f"Readiness check failed: {ex}")
                    return JSONResponse({
                        "status": "UNREADY",
                        "database": "DISCONNECTED",
                        "error": str(ex),
                    }, status_code=503).to_wsgi(start_response)

            # 2. UI Root Route
            if path in ("/", "/index.html", "/ui"):
                return HTMLResponse(PORTAL_HTML).to_wsgi(start_response)

            # 3. Public Auth Route
            if path == "/api/auth/login" and method == "POST":
                body = self._parse_json_body(environ)
                email = body.get("email", "")
                pwd = body.get("password", "")
                worker = self.service.authenticate(email, pwd)
                if not worker:
                    return JSONResponse({"error": "Invalid email or password"}, status_code=401).to_wsgi(start_response)
                token = self.service.db.create_session(worker.worker_id, ttl_hours=self.config.session_ttl_hours)
                return JSONResponse({"token": token, "worker": worker.model_dump()}).to_wsgi(start_response)

            # 4. Authenticated Session Resolution
            actor = self._resolve_actor(environ, params)

            # 5. Auth Session Actions
            if path == "/api/auth/logout" and method == "POST":
                token = self._extract_token(environ, params)
                if token:
                    self.service.db.delete_session(token)
                return JSONResponse({"status": "logged_out"}).to_wsgi(start_response)

            if not actor:
                return JSONResponse({"error": "Authentication required. Bearer token missing or expired."}, status_code=401).to_wsgi(start_response)

            # 6. Worker Profile Route
            if path == "/api/worker/me" and method == "GET":
                return JSONResponse(actor.model_dump()).to_wsgi(start_response)

            # 7. Dashboard Stats Route
            if path == "/api/dashboard/stats" and method == "GET":
                stats = self.service.db.get_dashboard_counts(worker_id=actor.worker_id)
                return JSONResponse(stats).to_wsgi(start_response)

            # 8. Job List Route
            if path == "/api/jobs" and method == "GET":
                raw_status = params.get("status", [None])[0]
                status = JobStatus(raw_status) if raw_status else None
                assigned_id = params.get("assigned_worker_id", [None])[0]
                unassigned = params.get("unassigned_only", ["false"])[0].lower() == "true"
                search = params.get("search", [None])[0]
                limit = int(params.get("limit", [50])[0])
                offset = int(params.get("offset", [0])[0])

                filter_obj = JobFilter(
                    status=status,
                    assigned_worker_id=assigned_id,
                    unassigned_only=unassigned,
                    search_query=search,
                    limit=limit,
                    offset=offset,
                )
                jobs = self.service.list_jobs(actor, filter_obj)
                return JSONResponse([j.model_dump() for j in jobs]).to_wsgi(start_response)

            # 9. Intake Endpoints
            if path == "/api/intake" and method == "GET":
                raw_status = params.get("status", [None])[0]
                status = IntakeStatus(raw_status) if raw_status else None
                creator_email = params.get("creator_email", [None])[0]
                video_id = params.get("video_id", [None])[0]
                search = params.get("search", [None])[0]
                limit = int(params.get("limit", [50])[0])
                offset = int(params.get("offset", [0])[0])

                filter_obj = IntakeFilter(
                    status=status,
                    creator_email=creator_email,
                    video_id=video_id,
                    search_query=search,
                    limit=limit,
                    offset=offset,
                )
                intakes = self.service.intake.list_intakes(actor, filter_obj)
                return JSONResponse([i.model_dump() for i in intakes]).to_wsgi(start_response)

            if path == "/api/intake" and method == "POST":
                body = self._parse_json_body(environ)
                record = self.service.intake.submit_intake(
                    creator_email=body.get("creator_email", ""),
                    video_id=body.get("video_id", ""),
                    creator_name=body.get("creator_name"),
                    channel_name=body.get("channel_name"),
                    video_title=body.get("video_title"),
                    video_url=body.get("video_url"),
                    source_thumbnail_url=body.get("source_thumbnail_url"),
                    source_thumbnail_path=body.get("source_thumbnail_path"),
                    metadata=body.get("metadata"),
                    actor=actor,
                )
                return JSONResponse(record.model_dump(), status_code=201).to_wsgi(start_response)

            if path.startswith("/api/intake/"):
                parts = path.strip("/").split("/")
                intake_id = parts[2]

                if len(parts) == 3:
                    if method == "GET":
                        intake = self.service.intake.get_intake(actor, intake_id)
                        if not intake:
                            return JSONResponse({"error": f"Intake record not found: {intake_id}"}, status_code=404).to_wsgi(start_response)
                        return JSONResponse(intake.model_dump()).to_wsgi(start_response)

                elif len(parts) == 4:
                    action = parts[3]

                    if action == "approve" and method == "POST":
                        body = self._parse_json_body(environ)
                        notes = body.get("notes")
                        approved = self.service.intake.approve_intake(actor, intake_id, notes=notes)
                        return JSONResponse(approved.model_dump()).to_wsgi(start_response)

                    if action == "reject" and method == "POST":
                        body = self._parse_json_body(environ)
                        reason = body.get("reason", "Rejected by operator")
                        rejected = self.service.intake.reject_intake(actor, intake_id, reason=reason)
                        return JSONResponse(rejected.model_dump()).to_wsgi(start_response)

                    if action == "cancel" and method == "POST":
                        body = self._parse_json_body(environ)
                        reason = body.get("reason", "Cancelled by operator")
                        cancelled = self.service.intake.cancel_intake(actor, intake_id, reason=reason)
                        return JSONResponse(cancelled.model_dump()).to_wsgi(start_response)

                    if action == "admit" and method == "POST":
                        body = self._parse_json_body(environ)
                        run_id = body.get("run_id")
                        intake_rec, admitted_job = self.service.intake.admit_to_production(actor, intake_id, run_id=run_id)
                        return JSONResponse({
                            "intake": intake_rec.model_dump(),
                            "job": admitted_job.model_dump(),
                        }).to_wsgi(start_response)

                    if action == "audit" and method == "GET":
                        events = self.service.intake.get_intake_audit(actor, intake_id)
                        return JSONResponse([e.model_dump() for e in events]).to_wsgi(start_response)

            # 10. Single Job Endpoints: /api/jobs/{job_id}/...
            if path.startswith("/api/jobs/"):
                parts = path.strip("/").split("/")
                job_id = parts[2]

                if len(parts) == 3:
                    if method == "GET":
                        job, artifacts, reviews, events = self.service.get_job_detail(actor, job_id)
                        return JSONResponse({
                            "job": job.model_dump(),
                            "artifacts": [a.model_dump() for a in artifacts],
                            "reviews": [r.model_dump() for r in reviews],
                            "events": [e.model_dump() for e in events],
                        }).to_wsgi(start_response)

                elif len(parts) == 4:
                    action = parts[3]

                    if action == "claim" and method == "POST":
                        claimed = self.service.claim_job(actor, job_id)
                        return JSONResponse(claimed.model_dump()).to_wsgi(start_response)

                    if action == "release" and method == "POST":
                        released = self.service.release_job(actor, job_id)
                        return JSONResponse(released.model_dump()).to_wsgi(start_response)

                    if action == "reassign" and method == "POST":
                        body = self._parse_json_body(environ)
                        target_id = body.get("target_worker_id")
                        target_worker = self.service.db.get_worker(target_id)
                        if not target_worker:
                            return JSONResponse({"error": f"Target worker not found: {target_id}"}, status_code=404).to_wsgi(start_response)
                        reassigned = self.service.reassign_job(actor, job_id, target_worker)
                        return JSONResponse(reassigned.model_dump()).to_wsgi(start_response)

                    if action == "review" and method == "POST":
                        body = self._parse_json_body(environ)
                        decision = ReviewDecision(body.get("decision"))
                        notes = body.get("notes")
                        job, review = self.service.submit_review(actor, job_id, decision, notes)
                        return JSONResponse({
                            "job": job.model_dump(),
                            "review": review.model_dump(),
                        }).to_wsgi(start_response)

                    if action == "regenerate" and method == "POST":
                        body = self._parse_json_body(environ)
                        reason = body.get("reason", "Operator requested regeneration")
                        job = self.service.request_regeneration(actor, job_id, reason)
                        return JSONResponse(job.model_dump()).to_wsgi(start_response)

                    if action == "events" and method == "GET":
                        events = self.service.db.get_events_for_job(job_id)
                        return JSONResponse([e.model_dump() for e in events]).to_wsgi(start_response)

            # 10. Artifact Retrieval Endpoint: /api/artifacts/{artifact_id}
            if path.startswith("/api/artifacts/") and method == "GET":
                art_id = path.strip("/").split("/")[2]
                file_path, mime_type = self.service.artifacts.resolve_artifact(actor, art_id)
                data = file_path.read_bytes()
                return BinaryResponse(data, mime_type=mime_type).to_wsgi(start_response)

            return JSONResponse({"error": f"Endpoint not found: {method} {path}"}, status_code=404).to_wsgi(start_response)

        except PermissionDeniedError as e:
            return JSONResponse({"error": f"Permission denied: {str(e)}"}, status_code=403).to_wsgi(start_response)
        except PermissionError as e:
            return JSONResponse({"error": f"Forbidden: {str(e)}"}, status_code=403).to_wsgi(start_response)
        except AssignmentConflictError as e:
            return JSONResponse({"error": f"Conflict: {str(e)}"}, status_code=409).to_wsgi(start_response)
        except StateTransitionError as e:
            return JSONResponse({"error": f"Invalid State Transition: {str(e)}"}, status_code=422).to_wsgi(start_response)
        except PathTraversalSecurityError as e:
            return JSONResponse({"error": f"Security Violation: {str(e)}"}, status_code=400).to_wsgi(start_response)
        except ArtifactNotFoundError as e:
            return JSONResponse({"error": f"Artifact Not Found: {str(e)}"}, status_code=404).to_wsgi(start_response)
        except ValueError as e:
            return JSONResponse({"error": f"Bad Request: {str(e)}"}, status_code=400).to_wsgi(start_response)
        except Exception as e:
            logger.error(f"Worker Portal API Internal Error: {e}")
            return JSONResponse({"error": "Internal Server Error"}, status_code=500).to_wsgi(start_response)

    def _extract_token(self, environ: Dict[str, Any], params: Dict[str, List[str]]) -> Optional[str]:
        """Extract token from Authorization header or URL query string."""
        auth_header = environ.get("HTTP_AUTHORIZATION", "")
        if auth_header.startswith("Bearer "):
            return auth_header[7:].strip()
        # Fallback for <img> tags requesting binary artifacts
        if "token" in params:
            return params["token"][0].strip()
        return None

    def _resolve_actor(self, environ: Dict[str, Any], params: Dict[str, List[str]]) -> Optional[Worker]:
        """Resolve active worker from session token."""
        token = self._extract_token(environ, params)
        if not token:
            return None
        return self.service.db.get_session_worker(token)

    def _parse_json_body(self, environ: Dict[str, Any]) -> Dict[str, Any]:
        """Read and parse incoming JSON payload from wsgi.input."""
        try:
            content_length = int(environ.get("CONTENT_LENGTH", 0))
        except (ValueError, TypeError):
            content_length = 0

        if content_length <= 0:
            return {}

        wsgi_input = environ.get("wsgi.input")
        if not wsgi_input:
            return {}

        raw_bytes = wsgi_input.read(content_length)
        if not raw_bytes:
            return {}

        return json.loads(raw_bytes.decode("utf-8"))
