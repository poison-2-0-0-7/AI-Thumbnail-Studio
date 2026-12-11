"""
modules/control_center/diagnostic_export/bundler.py
=================================================
ZIP Diagnostic Bundle builder, SHA-256 MANIFEST generator, integrity verifier,
and background export job manager for TAI Control Center.
"""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.config import PROJECT_ROOT
from modules.control_center.diagnostic_export.collector import (
    EXPORT_SCHEMA_VERSION,
    DiagnosticCollector,
    RunNotFoundError,
)
from modules.control_center.diagnostic_export.redaction import DiagnosticRedactor
from modules.control_center.diagnostic_export.renderer import (
    render_chatgpt_review_markdown,
    render_executive_summary_markdown,
    render_failures_and_errors_markdown,
    render_quick_report_markdown,
)


def _json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_zip_bundle(zip_source: Union[Path, bytes]) -> Dict[str, Any]:
    """
    Validate ZIP archive integrity:
    - Runs zipfile.testzip() CRC verification on all entries.
    - Parses MANIFEST.json and validates required schema fields.
    - Verifies exact size_bytes and SHA-256 hash of every listed archive file.
    """
    stream = io.BytesIO(zip_source) if isinstance(zip_source, (bytes, bytearray)) else None
    try:
        with zipfile.ZipFile(stream if stream is not None else Path(zip_source), "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                return {"valid": False, "error": f"ZIP CRC check failed on member '{bad_member}'"}

            names = set(zf.namelist())
            if "MANIFEST.json" not in names:
                return {"valid": False, "error": "MANIFEST.json missing from ZIP bundle"}

            manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
            for req_key in ("export_schema_version", "export_timestamp_utc", "source_run_id", "collection_status", "files"):
                if req_key not in manifest or manifest[req_key] in (None, ""):
                    return {"valid": False, "error": f"MANIFEST.json missing required field '{req_key}'"}

            verified_files = 0
            hash_mismatches: List[str] = []
            size_mismatches: List[str] = []
            for entry in manifest["files"]:
                rel = entry.get("path")
                if not rel or rel not in names:
                    return {
                        "valid": False,
                        "error": f"Manifest file '{rel}' missing from ZIP archive",
                        "hash_mismatches": hash_mismatches,
                        "size_mismatches": size_mismatches,
                    }
                raw = zf.read(rel)
                if len(raw) != int(entry.get("size_bytes", -1)):
                    size_mismatches.append(rel)
                actual_sha = _sha256_bytes(raw)
                if actual_sha != entry.get("sha256"):
                    hash_mismatches.append(rel)
                if rel not in size_mismatches and rel not in hash_mismatches:
                    verified_files += 1

            if hash_mismatches or size_mismatches:
                parts = []
                if hash_mismatches:
                    parts.append(f"SHA-256 mismatch for {hash_mismatches}")
                if size_mismatches:
                    parts.append(f"Size mismatch for {size_mismatches}")
                return {
                    "valid": False,
                    "error": "; ".join(parts),
                    "hash_mismatches": hash_mismatches,
                    "size_mismatches": size_mismatches,
                }

            return {
                "valid": True,
                "verified_files": verified_files,
                "hash_mismatches": [],
                "size_mismatches": [],
                "source_run_id": manifest.get("source_run_id"),
                "export_schema_version": manifest.get("export_schema_version"),
            }
    except Exception as exc:
        return {"valid": False, "error": f"ZIP verification error: {exc}"}


def _resolve_dynamic_project_root(explicit: Optional[Path]) -> Path:
    if explicit is not None:
        return Path(explicit).resolve()
    try:
        import modules.control_center.pipeline_manager as pm_mod
        return Path(getattr(pm_mod, "PROJECT_ROOT", PROJECT_ROOT)).resolve()
    except Exception:
        return Path(PROJECT_ROOT).resolve()


class DiagnosticExporter:
    """
    Coordinates redaction, collection, Markdown rendering, ZIP archive assembly,
    and SHA-256 integrity verification for a single TAI run.
    """

    def __init__(
        self,
        pipeline_mgr: Optional[Any] = None,
        project_root: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        logs_dir: Optional[Path] = None,
        export_dir: Optional[Path] = None,
        extra_secrets: Optional[List[Optional[str]]] = None,
    ) -> None:
        self.pipeline_mgr = pipeline_mgr
        self._explicit_project_root = Path(project_root).resolve() if project_root else None
        self._explicit_data_dir = Path(data_dir).resolve() if data_dir else None
        self._explicit_logs_dir = Path(logs_dir).resolve() if logs_dir else None
        self._explicit_export_dir = Path(export_dir).resolve() if export_dir else None
        self.project_root = _resolve_dynamic_project_root(project_root)
        self.data_dir = Path(data_dir or (self.project_root / "data")).resolve()
        self.logs_dir = Path(logs_dir or (self.project_root / "logs")).resolve()
        self.export_dir = Path(export_dir or (self.data_dir / "runtime" / "exports")).resolve()
        self.extra_secrets = extra_secrets

    def _build_redactor(self) -> DiagnosticRedactor:
        return DiagnosticRedactor(extra_secrets=self.extra_secrets)

    def _build_collector(self, redactor: DiagnosticRedactor) -> DiagnosticCollector:
        eff_root = _resolve_dynamic_project_root(self._explicit_project_root)
        eff_data = self._explicit_data_dir or (eff_root / "data")
        eff_logs = self._explicit_logs_dir or (eff_root / "logs")
        return DiagnosticCollector(
            pipeline_mgr=self.pipeline_mgr,
            project_root=eff_root,
            data_dir=eff_data,
            logs_dir=eff_logs,
            redactor=redactor,
        )

    def list_runs(self) -> List[Dict[str, Any]]:
        redactor = self._build_redactor()
        collector = self._build_collector(redactor)
        return redactor.redact_json(collector.list_exportable_runs())

    def export_quick_report(
        self,
        run_id: Optional[str] = None,
        output_dir: Optional[Path] = None,
        write_to_disk: bool = False,
    ) -> Dict[str, Any]:
        """Generate a redacted Quick Report Markdown string (and optionally write to disk)."""
        redactor = self._build_redactor()
        collector = self._build_collector(redactor)
        evidence = collector.collect_run_evidence(requested_run_id=run_id)
        resolved_rid = evidence["run_metadata"]["run_id"]
        md_text = render_quick_report_markdown(evidence, redactor=redactor)
        md_bytes = md_text.encode("utf-8")
        sha = _sha256_bytes(md_bytes)
        safe_rid = redactor.redact_filename(resolved_rid).replace("/", "_")
        filename = f"TAI_QUICK_REPORT_{safe_rid}.md"

        out_path: Optional[Path] = None
        if write_to_disk:
            target_dir = Path(output_dir or self.export_dir).resolve()
            target_dir.mkdir(parents=True, exist_ok=True)
            out_path = target_dir / filename
            tmp = target_dir / f".{filename}.{uuid.uuid4().hex[:8]}.tmp"
            try:
                tmp.write_bytes(md_bytes)
                tmp.replace(out_path)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise

        return {
            "success": True,
            "export_type": "quick_report",
            "export_schema_version": EXPORT_SCHEMA_VERSION,
            "export_timestamp_utc": evidence["export_timestamp_utc"],
            "run_id": resolved_rid,
            "filename": filename,
            "content_type": "text/markdown; charset=utf-8",
            "size_bytes": len(md_bytes),
            "sha256": sha,
            "markdown": md_text,
            "file_path": str(out_path) if out_path else None,
            "collection_status": evidence["collection_status"],
            "missing_evidence": evidence["missing_evidence"],
            "redaction_stats": redactor.stats.to_dict(),
            "evidence": evidence,
        }

    def export_full_bundle(
        self,
        run_id: Optional[str] = None,
        output_dir: Optional[Path] = None,
        progress_cb: Optional[Callable[[int, str], None]] = None,
    ) -> Dict[str, Any]:
        """
        Assemble, redact, hash, and verify a complete ZIP Diagnostic Bundle.
        Uses atomic temp-file replacement so partial/corrupted ZIPs are never left behind.
        """
        def _prog(pct: int, msg: str) -> None:
            if progress_cb:
                try:
                    progress_cb(pct, msg)
                except Exception:
                    pass

        _prog(10, "Collecting run-scoped pipeline evidence...")
        redactor = self._build_redactor()
        collector = self._build_collector(redactor)
        evidence = collector.collect_run_evidence(requested_run_id=run_id)
        resolved_rid = evidence["run_metadata"]["run_id"]
        export_id = f"EXP-{uuid.uuid4().hex[:12]}"

        _prog(40, "Rendering diagnostic Markdown summaries...")
        exec_md = render_executive_summary_markdown(evidence, redactor=redactor).encode("utf-8")
        fail_md = render_failures_and_errors_markdown(evidence, redactor=redactor).encode("utf-8")
        chatgpt_md = render_chatgpt_review_markdown(evidence, redactor=redactor).encode("utf-8")

        stage_reports = evidence.get("stage_reports") or {}
        gen_rep = evidence.get("generation_report") or {}
        email_res = evidence.get("email_research") or {}
        deliv = evidence.get("deliverables") or {}
        sys_diag = evidence.get("system_diagnostics") or {}

        # Build PIPELINE_REPORT.json (complete structured summary)
        pipeline_report = {
            "export_schema_version": EXPORT_SCHEMA_VERSION,
            "export_timestamp_utc": evidence["export_timestamp_utc"],
            "run_metadata": evidence["run_metadata"],
            "diagnostic_counts": evidence["diagnostic_counts"],
            "creators": evidence["creators"],
            "failures": evidence["failures"],
            "policy_blocks": evidence["policy_blocks"],
            "incomplete_items": evidence["incomplete_items"],
            "skipped_items": evidence["skipped_items"],
            "warnings": evidence["warnings"],
            "collection_status": evidence["collection_status"],
            "missing_evidence": evidence["missing_evidence"],
            "recommendations": evidence["recommendations"],
            "redaction_stats": redactor.stats.to_dict(),
        }

        _prog(65, "Packaging diagnostic files and computing SHA-256 hashes...")
        archive_entries: List[Tuple[str, str, bytes]] = [
            ("EXECUTIVE_SUMMARY.md", "text/markdown", exec_md),
            ("PIPELINE_REPORT.json", "application/json", _json_bytes(redactor.redact_json(pipeline_report))),
            ("PIPELINE_TIMELINE.json", "application/json", _json_bytes({
                "run_id": resolved_rid,
                "events_count": len(evidence.get("timeline") or []),
                "events": evidence.get("timeline") or [],
            })),
            ("FAILURES_AND_ERRORS.md", "text/markdown", fail_md),
            ("CHATGPT_REVIEW.md", "text/markdown", chatgpt_md),
            ("STAGE_REPORTS/module_0b_selection.json", "application/json", _json_bytes(stage_reports.get("module_0b_selection") or {})),
            ("STAGE_REPORTS/email_research.json", "application/json", _json_bytes(stage_reports.get("email_research") or {})),
            ("STAGE_REPORTS/metadata_and_thumbnails.json", "application/json", _json_bytes(stage_reports.get("metadata_and_thumbnails") or {})),
            ("STAGE_REPORTS/gemini_generation.json", "application/json", _json_bytes(stage_reports.get("gemini_generation") or {})),
            ("STAGE_REPORTS/email_drafting_and_titan.json", "application/json", _json_bytes(stage_reports.get("email_drafting_and_titan") or {})),
            ("STAGE_REPORTS/results_summary.json", "application/json", _json_bytes(stage_reports.get("results_summary") or {})),
            ("STAGE_REPORTS/stage_transitions.json", "application/json", _json_bytes(stage_reports.get("stage_transitions") or {})),
            ("TEST_RESULTS/test_results.json", "application/json", _json_bytes(evidence.get("test_results") or {})),
            ("GENERATION_REPORT/generation_overview.json", "application/json", _json_bytes(gen_rep.get("overview") or {})),
            ("GENERATION_REPORT/submission_ledgers.json", "application/json", _json_bytes(gen_rep.get("submission_ledgers") or {})),
            ("GENERATION_REPORT/qa_and_factual_audits.json", "application/json", _json_bytes(gen_rep.get("qa_and_factual_audits") or {})),
            ("GENERATION_REPORT/account_pool_and_capability.json", "application/json", _json_bytes(gen_rep.get("account_pool_and_capability") or [])),
            ("EMAIL_RESEARCH/research_summary.json", "application/json", _json_bytes(email_res.get("summary") or {})),
            ("EMAIL_RESEARCH/creator_research_records.json", "application/json", _json_bytes(email_res.get("creator_research_records") or {})),
            ("DELIVERABLES/deliverables_inventory.json", "application/json", _json_bytes(deliv.get("inventory") or {})),
            ("DELIVERABLES/draft_preparation_outcomes.json", "application/json", _json_bytes(deliv.get("draft_outcomes") or {})),
            ("SYSTEM_DIAGNOSTICS/system_telemetry.json", "application/json", _json_bytes((sys_diag.get("system") or {}).get("hardware_and_processes") or {})),
            ("SYSTEM_DIAGNOSTICS/service_health.json", "application/json", _json_bytes((sys_diag.get("system") or {}).get("services") or {})),
            ("SYSTEM_DIAGNOSTICS/environment_and_safeguards.json", "application/json", _json_bytes({
                "environment": (sys_diag.get("system") or {}).get("environment") or {},
                "latest_cleanup_report": (sys_diag.get("system") or {}).get("latest_cleanup_report"),
            })),
            ("SYSTEM_DIAGNOSTICS/execution_logs.json", "application/json", _json_bytes(sys_diag.get("execution_logs") or {})),
            ("SYSTEM_DIAGNOSTICS/attention_events.json", "application/json", _json_bytes({
                "attention_events": sys_diag.get("attention_events") or [],
                "event_bus_events": sys_diag.get("event_bus_events") or [],
            })),
        ]

        manifest_files: List[Dict[str, Any]] = []
        total_uncompressed = 0
        sanitized_entries: List[Tuple[str, bytes]] = []
        for rel_path, ctype, payload in archive_entries:
            safe_rel = redactor.redact_filename(rel_path)
            sha = _sha256_bytes(payload)
            size_b = len(payload)
            total_uncompressed += size_b
            sanitized_entries.append((safe_rel, payload))
            manifest_files.append({
                "path": safe_rel,
                "size_bytes": size_b,
                "sha256": sha,
                "content_type": ctype,
            })

        manifest: Dict[str, Any] = {
            "export_schema_version": EXPORT_SCHEMA_VERSION,
            "export_id": export_id,
            "export_type": "full_diagnostic_bundle",
            "export_timestamp_utc": evidence["export_timestamp_utc"],
            "source_run_id": resolved_rid,
            "run_status": evidence["run_metadata"]["workflow_state"],
            "overall_outcome": evidence["run_metadata"]["overall_outcome"],
            "is_historical": evidence["run_metadata"]["is_historical"],
            "is_incomplete": evidence["run_metadata"]["is_incomplete"],
            "ois_status": ((sys_diag.get("system") or {}).get("services") or {}).get("ois", {}).get("status", "UNAVAILABLE"),
            "redaction_applied": True,
            "redaction_stats": redactor.stats.to_dict(),
            "collection_status": evidence["collection_status"],
            "missing_evidence": evidence["missing_evidence"],
            "archive_integrity": {
                "file_count": len(manifest_files) + 1,
                "hashed_entries_count": len(manifest_files),
                "total_uncompressed_bytes": total_uncompressed,
                "zip_testzip_passed": True,
            },
            "files": manifest_files,
        }
        manifest_bytes = _json_bytes(redactor.redact_json(manifest))

        target_dir = Path(output_dir or self.export_dir).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        ts_slug = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
        safe_rid = redactor.redact_filename(resolved_rid).replace("/", "_")
        zip_filename = f"TAI_DIAGNOSTIC_BUNDLE_{safe_rid}_{ts_slug}.zip"
        final_zip_path = target_dir / zip_filename
        tmp_zip_path = target_dir / f".{zip_filename}.{uuid.uuid4().hex[:8]}.tmp"

        _prog(85, "Writing and verifying ZIP archive integrity...")
        try:
            with zipfile.ZipFile(tmp_zip_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for safe_rel, payload in sanitized_entries:
                    zf.writestr(safe_rel, payload)
                zf.writestr("MANIFEST.json", manifest_bytes)

            ver = verify_zip_bundle(tmp_zip_path)
            if not ver.get("valid"):
                raise RuntimeError(f"Generated ZIP failed integrity verification: {ver.get('error')}")

            zip_bytes = tmp_zip_path.read_bytes()
            bundle_sha256 = _sha256_bytes(zip_bytes)
            tmp_zip_path.replace(final_zip_path)
        except Exception:
            tmp_zip_path.unlink(missing_ok=True)
            raise

        _prog(100, "Diagnostic bundle ready.")
        return {
            "success": True,
            "export_id": export_id,
            "export_type": "full_bundle",
            "export_schema_version": EXPORT_SCHEMA_VERSION,
            "export_timestamp_utc": evidence["export_timestamp_utc"],
            "run_id": resolved_rid,
            "filename": zip_filename,
            "content_type": "application/zip",
            "file_path": str(final_zip_path),
            "size_bytes": len(zip_bytes),
            "bundle_sha256": bundle_sha256,
            "integrity_verified": True,
            "verified_files_count": ver.get("verified_files", len(manifest_files)),
            "collection_status": evidence["collection_status"],
            "missing_evidence": evidence["missing_evidence"],
            "redaction_stats": redactor.stats.to_dict(),
            "manifest": manifest,
        }


class ExportJobManager:
    """
    Thread-safe background job coordinator for non-blocking Control Center exports.
    Ensures large diagnostic bundles never freeze the UI or HTTP server thread.
    """

    def __init__(
        self,
        pipeline_mgr: Optional[Any] = None,
        export_dir: Optional[Path] = None,
        project_root: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        logs_dir: Optional[Path] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self.pipeline_mgr = pipeline_mgr
        self._explicit_project_root = Path(project_root).resolve() if project_root else None
        self._explicit_data_dir = Path(data_dir).resolve() if data_dir else None
        self._explicit_logs_dir = Path(logs_dir).resolve() if logs_dir else None
        self._explicit_export_dir = Path(export_dir).resolve() if export_dir else None
        self.project_root = _resolve_dynamic_project_root(project_root)
        self.data_dir = Path(data_dir or (self.project_root / "data")).resolve()
        self.logs_dir = Path(logs_dir or (self.project_root / "logs")).resolve()
        if export_dir:
            self.export_dir = Path(export_dir).resolve()
        elif "pytest" in os.sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
            self.export_dir = Path(tempfile.gettempdir()) / f"tai_test_exports_{os.getpid()}"
        else:
            self.export_dir = (self.data_dir / "runtime" / "exports").resolve()

    def _make_exporter(self, extra_secrets: Optional[List[Optional[str]]] = None) -> DiagnosticExporter:
        eff_root = _resolve_dynamic_project_root(self._explicit_project_root)
        eff_data = self._explicit_data_dir or (eff_root / "data")
        eff_logs = self._explicit_logs_dir or (eff_root / "logs")
        eff_export = self._explicit_export_dir or (
            Path(tempfile.gettempdir()) / f"tai_test_exports_{os.getpid()}"
            if ("pytest" in os.sys.modules or os.environ.get("PYTEST_CURRENT_TEST"))
            else (eff_data / "runtime" / "exports")
        )
        return DiagnosticExporter(
            pipeline_mgr=self.pipeline_mgr,
            project_root=eff_root,
            data_dir=eff_data,
            logs_dir=eff_logs,
            export_dir=eff_export,
            extra_secrets=extra_secrets,
        )

    def start_export_job(
        self,
        run_id: Optional[str] = None,
        export_format: str = "full_bundle",
        extra_secrets: Optional[List[Optional[str]]] = None,
    ) -> Dict[str, Any]:
        """Start an asynchronous diagnostic export job in a background daemon thread."""
        fmt = str(export_format or "full_bundle").strip().lower()
        if fmt not in ("quick_report", "full_bundle"):
            raise ValueError(f"Unsupported export format '{export_format}'. Expected 'quick_report' or 'full_bundle'.")

        # Validate run existence upfront so invalid run IDs fail fast with 404
        exporter = self._make_exporter(extra_secrets=extra_secrets)
        collector = exporter._build_collector(exporter._build_redactor())
        resolved_run_id = collector.resolve_target_run_id(run_id)

        export_id = f"EXP-{uuid.uuid4().hex[:12]}"
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self._lock:
            self._jobs[export_id] = {
                "export_id": export_id,
                "run_id": resolved_run_id,
                "format": fmt,
                "status": "PENDING",
                "progress_percent": 0,
                "current_step": "Queued for background export...",
                "created_at": now_iso,
                "completed_at": None,
                "filename": None,
                "content_type": None,
                "file_path": None,
                "size_bytes": 0,
                "sha256": None,
                "bundle_sha256": None,
                "integrity_verified": False,
                "missing_evidence": [],
                "collection_status": {},
                "error": None,
                "_payload_bytes": None,
            }

        def _worker() -> None:
            try:
                with self._lock:
                    self._jobs[export_id]["status"] = "RUNNING"
                    self._jobs[export_id]["progress_percent"] = 10
                    self._jobs[export_id]["current_step"] = "Collecting run diagnostics..."

                def _cb(pct: int, step: str) -> None:
                    with self._lock:
                        if export_id in self._jobs:
                            self._jobs[export_id]["progress_percent"] = pct
                            self._jobs[export_id]["current_step"] = step

                if fmt == "quick_report":
                    res = exporter.export_quick_report(
                        run_id=resolved_run_id,
                        output_dir=self.export_dir,
                        write_to_disk=True,
                    )
                    payload_bytes = res["markdown"].encode("utf-8")
                    sha = res["sha256"]
                else:
                    res = exporter.export_full_bundle(
                        run_id=resolved_run_id,
                        output_dir=self.export_dir,
                        progress_cb=_cb,
                    )
                    payload_bytes = Path(res["file_path"]).read_bytes()
                    sha = res["bundle_sha256"]

                with self._lock:
                    job = self._jobs[export_id]
                    job["status"] = "COMPLETED"
                    job["progress_percent"] = 100
                    job["current_step"] = "Export ready for download."
                    job["completed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    job["filename"] = res["filename"]
                    job["content_type"] = res["content_type"]
                    job["file_path"] = res.get("file_path")
                    job["size_bytes"] = res["size_bytes"]
                    job["sha256"] = sha
                    job["bundle_sha256"] = sha
                    job["integrity_verified"] = bool(res.get("integrity_verified", True))
                    job["missing_evidence"] = res.get("missing_evidence") or []
                    job["collection_status"] = res.get("collection_status") or {}
                    job["_payload_bytes"] = payload_bytes
            except Exception as exc:
                redactor = DiagnosticRedactor(extra_secrets=extra_secrets)
                safe_err = redactor.redact_text(str(exc))
                logger.error(f"[DIAGNOSTIC_EXPORT] Background job {export_id} failed: {safe_err}")
                with self._lock:
                    if export_id in self._jobs:
                        job = self._jobs[export_id]
                        job["status"] = "FAILED"
                        job["current_step"] = "Export failed"
                        job["completed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                        job["error"] = safe_err

        thr = threading.Thread(target=_worker, daemon=True, name=f"TAI-Export-{export_id}")
        thr.start()
        return self.get_job_status(export_id)  # type: ignore[return-value]

    def get_job_status(self, export_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(export_id)
            if not job:
                return None
            view = {k: v for k, v in job.items() if k != "_payload_bytes"}
            if view["status"] == "COMPLETED":
                view["download_url"] = f"/api/results/export/download?export_id={export_id}"
            return view

    def get_job_download(self, export_id: str) -> Optional[Tuple[str, str, bytes, Optional[str]]]:
        """Return (filename, content_type, bytes, sha256) for a completed export job."""
        with self._lock:
            job = self._jobs.get(export_id)
            if not job or job.get("status") != "COMPLETED":
                return None
            raw = job.get("_payload_bytes")
            if raw is None and job.get("file_path"):
                fp = Path(job["file_path"])
                if fp.exists():
                    raw = fp.read_bytes()
            if raw is None:
                return None
            return str(job["filename"]), str(job["content_type"]), raw, job.get("sha256")
