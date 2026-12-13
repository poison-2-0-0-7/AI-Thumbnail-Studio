"""
modules/control_center/diagnostic_export/__init__.py
==================================================
Public interface for TAI Full Pipeline Diagnostic Export System.
"""

from __future__ import annotations

from modules.control_center.diagnostic_export.bundler import (
    DiagnosticExporter,
    ExportJobManager,
    verify_zip_bundle,
)
from modules.control_center.diagnostic_export.collector import (
    EXPORT_SCHEMA_VERSION,
    DiagnosticCollector,
    RunNotFoundError,
    classify_creator_outcome,
)
from modules.control_center.diagnostic_export.redaction import (
    DiagnosticRedactor,
    RedactionStats,
    mask_email_address,
)
from modules.control_center.diagnostic_export.renderer import (
    render_chatgpt_review_markdown,
    render_executive_summary_markdown,
    render_failures_and_errors_markdown,
    render_quick_report_markdown,
)

__all__ = [
    "EXPORT_SCHEMA_VERSION",
    "DiagnosticCollector",
    "DiagnosticExporter",
    "DiagnosticRedactor",
    "ExportJobManager",
    "RedactionStats",
    "RunNotFoundError",
    "classify_creator_outcome",
    "mask_email_address",
    "render_chatgpt_review_markdown",
    "render_executive_summary_markdown",
    "render_failures_and_errors_markdown",
    "render_quick_report_markdown",
    "verify_zip_bundle",
]
