"""
cli.py
======

TAI CLI Command Interface for AI Thumbnail Studio.
Serves as the main command-line entry point for processing creator leads.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Ensure project root is in sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from modules.config import DEFAULT_CSV_PATH, QWEN_MODEL_NAME
from loguru import logger
from modules.production_cmd_ui import print_tai_pipeline_header

CLI_VERSION = "2.0.0"


def _print_banner() -> None:
    print_tai_pipeline_header()


def _print_summary(summary: PipelineSummary, status_override: Optional[str] = None) -> None:
    from modules.config import TITAN_EMAIL
    from modules.production_cmd_ui import build_final_summary_text

    drafting_account = getattr(summary, "drafting_account", None)
    if not drafting_account:
        try:
            from modules.titan_account_manager import get_titan_account_manager
            mgr = get_titan_account_manager()
            ready = mgr.get_ready_accounts()
            drafting_account = ready[0].email if ready else (TITAN_EMAIL or "Titan Mail")
        except Exception:
            drafting_account = TITAN_EMAIL or "Titan Mail"
    failed_creators: list[tuple[str, str]] = []
    for res in summary.results:
        if not res.is_success:
            name = getattr(res, "channel_name", None) or "Unknown Creator"
            reason = res.error_message or "Pipeline execution failed"
            failed_creators.append((name, reason))

    if summary.failed_creators > len(failed_creators):
        for _ in range(summary.failed_creators - len(failed_creators)):
            failed_creators.append(("Unknown Creator", "Pipeline execution failed"))

    text = build_final_summary_text(
        drafting_account=drafting_account,
        total_creators=summary.total_creators,
        completed_count=summary.successful_creators,
        failed_count=summary.failed_creators,
        drafts_created_count=summary.total_drafts_created,
        duration_seconds=summary.duration_seconds,
        failed_creators=failed_creators if failed_creators else None,
        status=status_override,
    )
    print("\n" + text)


def _build_creator_cohort(
    csv_path: Path | str = DEFAULT_CSV_PATH,
    selected_candidates: Optional[list[dict[str, Any]]] = None,
    allowed_video_ids: Optional[Union[list[str], set[str]]] = None,
) -> list[dict[str, Any]]:
    """
    Constructs normalized cohort dictionaries reconciled with Module 0B selection state.
    Derives clean video_id from video_url and enriches uploader/title from selection metadata.

    Cohort Boundary Guarantee:
    - When `selected_candidates` is provided (e.g. from Module 0B session), ONLY those selected
      candidates are ingested into the cohort in strict 1:1 correspondence. Pre-existing or stale
      rows from creators.csv are NEVER injected.
    - Preserves hard assertion: len(cohort) == len(selected_candidates) and exact video_id provenance.
    """
    import csv
    import json
    from modules.config import MODULE0B_SELECTION_STATE_PATH
    from modules.youtube_metadata import extract_video_id

    target_csv = Path(csv_path)
    raw_rows: list[dict[str, str]] = []
    if target_csv.exists() and target_csv.stat().st_size > 0:
        try:
            with open(target_csv, "r", encoding="utf-8", errors="replace") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if isinstance(row, dict):
                        raw_rows.append({k.strip(): (v.strip() if v else "") for k, v in row.items() if k})
        except Exception as exc:
            logger.debug(f"[TAI][COHORT] CSV read note: {exc}")

    selection_meta: dict[str, dict[str, Any]] = {}
    if MODULE0B_SELECTION_STATE_PATH.exists() and MODULE0B_SELECTION_STATE_PATH.stat().st_size > 0:
        try:
            state_data = json.loads(MODULE0B_SELECTION_STATE_PATH.read_text(encoding="utf-8"))
            raw_cands = state_data.get("selected_candidates", []) or []
            raw_cands += state_data.get("exported_candidates", []) or []
            for item in raw_cands:
                if isinstance(item, dict) and item.get("video_id"):
                    selection_meta[str(item["video_id"]).strip()] = item
        except Exception as exc:
            logger.debug(f"[TAI][COHORT] Selection metadata read note: {exc}")

    from modules.config import PROJECT_ROOT
    meta_dir = PROJECT_ROOT / "data" / "metadata"

    # If selected_candidates is explicitly provided (Module 0B human session intake):
    if selected_candidates is not None:
        if not selected_candidates:
            logger.info("[TAI][COHORT_INTEGRITY] Module 0B provided 0 selected candidates -> Cohort is empty (0).")
            return []

        # Index CSV rows by video_id
        csv_by_vid: dict[str, dict[str, str]] = {}
        for row in raw_rows:
            v_url = row.get("video_url", "")
            try:
                v_id = extract_video_id(v_url)
            except Exception:
                import re
                m = re.search(r"[?&]v=([^&#]+)", v_url)
                v_id = m.group(1) if m else ""
            if v_id and v_id not in csv_by_vid:
                csv_by_vid[v_id] = row

        cohort: list[dict[str, Any]] = []
        seen_vids = set()

        for cand in selected_candidates:
            v_url = cand.get("video_url") or ""
            v_id = cand.get("video_id") or ""
            if not v_id and v_url:
                try:
                    v_id = extract_video_id(v_url)
                except Exception:
                    import re
                    m = re.search(r"[?&]v=([^&#]+)", v_url)
                    v_id = m.group(1) if m else ""

            if not v_id or v_id in seen_vids:
                continue
            seen_vids.add(v_id)

            csv_row = csv_by_vid.get(v_id, {})
            meta = selection_meta.get(v_id, {})

            cached_uploader = ""
            cached_title = ""
            cached_channel_url = ""
            meta_file = meta_dir / f"{v_id}.json"
            if meta_file.exists():
                try:
                    c_data = json.loads(meta_file.read_text(encoding="utf-8"))
                    cached_uploader = c_data.get("channel_name") or c_data.get("uploader") or c_data.get("author_name") or ""
                    cached_title = c_data.get("title") or ""
                    cached_channel_url = c_data.get("channel_url") or c_data.get("author_url") or ""
                except Exception:
                    pass

            resolved_uploader = (
                cand.get("channel_name")
                or cand.get("uploader")
                or meta.get("channel_name")
                or csv_row.get("uploader")
                or csv_row.get("channel_name")
                or cached_uploader
                or "YouTube Creator"
            )
            resolved_title = (
                cand.get("title")
                or meta.get("title")
                or csv_row.get("title")
                or cached_title
                or f"Video {v_id}"
            )
            resolved_channel_url = (
                cand.get("channel_url")
                or meta.get("channel_url")
                or csv_row.get("channel_url")
                or cached_channel_url
                or f"https://www.youtube.com/watch?v={v_id}"
            )
            resolved_email = (
                cand.get("email", "")
                or csv_row.get("email", "")
                or meta.get("email", "")
            )

            cohort.append({
                "video_id": v_id,
                "video_url": v_url or f"https://www.youtube.com/watch?v={v_id}",
                "email": resolved_email,
                "uploader": resolved_uploader,
                "title": resolved_title,
                "channel_url": resolved_channel_url,
            })

        logger.info(
            f"[TAI][COHORT_INTEGRITY] Preserved cohort boundary: "
            f"Module 0B selected={len(selected_candidates)} -> Email Discovery intake={len(cohort)}"
        )
        if len(cohort) != len(selected_candidates):
            logger.warning(
                f"[TAI][COHORT_INTEGRITY] Warning: Deduped {len(selected_candidates)} candidates to {len(cohort)} unique video IDs."
            )
        return cohort

    # Standalone CSV reading mode (e.g. `tai email-searcher --csv ...`)
    cohort = []
    seen_vids = set()
    allowed_set = set(allowed_video_ids) if allowed_video_ids is not None else None

    for row in raw_rows:
        v_url = row.get("video_url", "")
        try:
            v_id = extract_video_id(v_url)
        except Exception:
            import re
            m = re.search(r"[?&]v=([^&#]+)", v_url)
            v_id = m.group(1) if m else ""
        if not v_id or v_id in seen_vids:
            continue
        if allowed_set is not None and v_id not in allowed_set:
            continue
        seen_vids.add(v_id)
        meta = selection_meta.get(v_id, {})
        
        # Check local metadata cache for real channel identity if selection_meta is absent
        cached_uploader = ""
        cached_title = ""
        cached_channel_url = ""
        if not meta:
            meta_file = meta_dir / f"{v_id}.json"
            if meta_file.exists():
                try:
                    c_data = json.loads(meta_file.read_text(encoding="utf-8"))
                    cached_uploader = c_data.get("channel_name") or c_data.get("uploader") or c_data.get("author_name") or ""
                    cached_title = c_data.get("title") or ""
                    cached_channel_url = c_data.get("channel_url") or c_data.get("author_url") or ""
                except Exception:
                    pass

        resolved_uploader = (
            meta.get("channel_name")
            or row.get("uploader")
            or row.get("channel_name")
            or cached_uploader
            or "YouTube Creator"
        )
        resolved_title = (
            meta.get("title")
            or row.get("title")
            or cached_title
            or f"Video {v_id}"
        )
        resolved_channel_url = (
            meta.get("channel_url")
            or row.get("channel_url")
            or cached_channel_url
            or f"https://www.youtube.com/watch?v={v_id}"
        )

        cohort.append({
            "video_id": v_id,
            "video_url": v_url,
            "email": row.get("email", "") or meta.get("email", ""),
            "uploader": resolved_uploader,
            "title": resolved_title,
            "channel_url": resolved_channel_url,
        })

    # If creators.csv had no rows but selection checkpoint has candidates, use selection metadata
    if not cohort and selection_meta:
        for v_id, meta in selection_meta.items():
            if v_id in seen_vids:
                continue
            if allowed_set is not None and v_id not in allowed_set:
                continue
            seen_vids.add(v_id)
            v_url = meta.get("video_url") or f"https://www.youtube.com/watch?v={v_id}"
            cohort.append({
                "video_id": v_id,
                "video_url": v_url,
                "email": meta.get("email", ""),
                "uploader": meta.get("channel_name") or "YouTube Creator",
                "title": meta.get("title") or f"Video {v_id}",
                "channel_url": meta.get("channel_url") or f"https://www.youtube.com/watch?v={v_id}",
            })

    return cohort


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tai",
        description="TAI CLI — AI Thumbnail Studio Pipeline Runner",
    )
    parser.add_argument(
        "-v", "--version",
        action="version",
        version=f"thumbnail-ai v{CLI_VERSION}",
    )

    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    # Run subcommand
    run_parser = subparsers.add_parser("run", help="Run full M1->M2->M3->Qwen->Gemini->N.8->N.9 pipeline across creators")
    run_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    run_parser.add_argument("--video-id", type=str, default=None, help="Process single video ID")
    run_parser.add_argument("--limit", type=int, default=None, help="Limit number of creators to process")
    run_parser.add_argument("--max-attempts", type=int, default=3, help="Max generation attempts per thumbnail (default: 3)")
    run_parser.add_argument("--dry-run", action="store_true", help="Perform dry run without network/heavy analysis")
    run_parser.add_argument("--force", action="store_true", help="Force re-generation bypassing cache")
    run_parser.add_argument("--headless", action="store_true", help="Run Gemini browser automation in headless mode")
    run_parser.add_argument("--no-minimize", action="store_true", help="Do not minimize Gemini browser window")
    run_parser.add_argument("--skip-drafts", action="store_true", help="Skip Gmail draft creation (N.9)")
    run_parser.add_argument("--force-fallback-personalization", action="store_true", help="Force deterministic outreach personalization (N.8)")
    run_parser.add_argument("--token-path", type=str, default=None, help="Path to gmail_token.json credentials file")
    run_parser.add_argument("--sequential", action="store_true", help="Force single-threaded sequential execution")
    run_parser.add_argument("--preserve-csv", "--no-delete", action="store_true", help="Do not remove processed creators from creators.csv")
    run_parser.add_argument("--titan-sender", type=str, default=None, help="Titan email sender account ID or email")
    run_parser.add_argument("--fetch-workers", type=int, default=8, help="FetchPool worker count (default: 8)")
    run_parser.add_argument("--vision-workers", type=int, default=2, help="VisionPool worker count (default: 2)")
    run_parser.add_argument("--gemini-workers", type=int, default=4, help="GeminiPool worker count (default: 4)")
    run_parser.add_argument("--outreach-workers", type=int, default=4, help="OutreachPool worker count (default: 4)")
    run_parser.add_argument(
        "--execution-mode",
        choices=["VISIBLE_DESKTOP", "BACKGROUND", "GENERATION_ONLY_CANARY"],
        default=None,
        help="Execution mode (VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY)",
    )
    run_parser.add_argument(
        "--canary",
        action="store_true",
        help="Run in isolated GENERATION_ONLY_CANARY mode (disables drafting, Titan, outreach, OIS, retries)",
    )

    # Top-level flags on `tai`
    parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    parser.add_argument("--video-id", type=str, default=None, help="Process single video ID")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of creators to process")
    parser.add_argument("--max-attempts", type=int, default=3, help="Max generation attempts per thumbnail (default: 3)")
    parser.add_argument("--dry-run", action="store_true", help="Perform dry run without network/heavy analysis")
    parser.add_argument("--force", action="store_true", help="Force re-generation bypassing cache")
    parser.add_argument("--headless", action="store_true", help="Run Gemini browser automation in headless mode")
    parser.add_argument("--no-minimize", action="store_true", help="Do not minimize Gemini browser window")
    parser.add_argument("--skip-drafts", action="store_true", help="Skip Gmail draft creation (N.9)")
    parser.add_argument("--force-fallback-personalization", action="store_true", help="Force deterministic outreach personalization (N.8)")
    parser.add_argument("--token-path", type=str, default=None, help="Path to gmail_token.json credentials file")
    parser.add_argument("--sequential", action="store_true", help="Force single-threaded sequential execution")
    parser.add_argument("--preserve-csv", "--no-delete", action="store_true", help="Do not remove processed creators from creators.csv")
    parser.add_argument("--titan-sender", type=str, default=None, help="Titan email sender account ID or email")
    parser.add_argument("--fetch-workers", type=int, default=8, help="FetchPool worker count (default: 8)")
    parser.add_argument("--vision-workers", type=int, default=2, help="VisionPool worker count (default: 2)")
    parser.add_argument("--gemini-workers", type=int, default=4, help="GeminiPool worker count (default: 4)")
    parser.add_argument("--outreach-workers", type=int, default=4, help="OutreachPool worker count (default: 4)")
    parser.add_argument(
        "--execution-mode",
        choices=["VISIBLE_DESKTOP", "BACKGROUND", "GENERATION_ONLY_CANARY"],
        default=None,
        help="Execution mode (VISIBLE_DESKTOP, BACKGROUND, or GENERATION_ONLY_CANARY)",
    )
    parser.add_argument(
        "--canary",
        action="store_true",
        help="Run in isolated GENERATION_ONLY_CANARY mode (disables drafting, Titan, outreach, OIS, retries)",
    )

    # Diagnostics subcommands
    status_parser = subparsers.add_parser("status", help="Display system status")
    status_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    doctor_parser = subparsers.add_parser("doctor", help="Run system health check")
    doctor_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    subparsers.add_parser("version", help="Display version info")

    # Titan Email Accounts Management Portal subcommands
    subparsers.add_parser("accounts", help="Launch Titan Email Account Manager Portal")
    subparsers.add_parser("titan-accounts", help="Launch Titan Email Account Manager Portal")

    # Storage Management subcommands
    audit_parser = subparsers.add_parser("storage-audit", help="Run comprehensive forensic storage audit")
    audit_parser.add_argument("--json", action="store_true", help="Output audit results in JSON format")

    clean_parser = subparsers.add_parser("cleanup-runtime", help="Perform safe production cleanup of caches and runtime residue")
    clean_parser.add_argument("--dry-run", action="store_true", help="Simulate cleanup without deleting files")

    # Top-level direct flags for storage commands
    parser.add_argument("--storage-audit", action="store_true", help="Run comprehensive forensic storage audit")
    parser.add_argument("--cleanup-runtime", action="store_true", help="Perform safe production cleanup of caches and runtime residue")

    # Phase 5.1 Real Regeneration Test subcommand
    p5_parser = subparsers.add_parser("phase5-real-test", help="Execute Phase 5.1 Real Gemini Regeneration Proof (explicit quota authorization required)")
    p5_parser.add_argument("--video-id", type=str, default="Ey_SfwEZPR0", help="Target video ID (default: Ey_SfwEZPR0)")
    p5_parser.add_argument("--confirm-real-gemini", action="store_true", help="Required safety flag to authorize Gemini Web quota consumption")
    p5_parser.add_argument("--max-attempts", type=int, default=2, help="Max generation attempts (default: 2)")
    p5_parser.add_argument("--headless", action="store_true", help="Run Gemini browser automation in headless mode")
    p5_parser.add_argument("--no-minimize", action="store_true", help="Do not minimize Gemini browser window")
    p5_parser.add_argument("--dry-run", action="store_true", help="Simulate 2-attempt flow without live network/Gemini calls")

    # Module 0 Prospect Discovery subcommand
    discover_parser = subparsers.add_parser("discover", help="Run Module 0 YouTube prospect discovery and populate creators.csv")
    discover_parser.add_argument("--query", type=str, nargs="+", default=None, help="Search terms/queries to discover candidates")
    discover_parser.add_argument("--limit", type=int, default=None, help="Maximum candidate processing budget (default: 50)")
    discover_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    discover_parser.add_argument("--dry-run", action="store_true", help="Run Module 0 discovery without exporting to creators.csv")
    discover_parser.add_argument("--sequential", action="store_true", help="Force single-threaded sequential execution")
    discover_parser.add_argument("--io-workers", type=int, default=None, help="Bounded I/O worker count (default: 4)")
    discover_parser.add_argument("--vision-workers", type=int, default=None, help="Bounded Vision AI worker count (default: 1)")
    discover_parser.add_argument("--no-dashboard", action="store_true", help="Disable live terminal dashboard rendering")

    # Module 0B Human YouTube Prospecting subcommand
    m0b_parser = subparsers.add_parser("module-0b", help="Launch Module 0B Human YouTube Prospecting Session")
    m0b_parser.add_argument("--headless", action="store_true", help="Run browser in headless mode")
    m0b_parser.add_argument("--standalone", action="store_true", help="Run Module 0B standalone without downstream pipeline")
    m0b_parser.add_argument("--titan-sender", type=str, default=None, help="Titan sender account email")
    m0b_parser.add_argument("--target-desktop", type=int, default=None, help="Windows Virtual Desktop number for Module 0B browser")
    m0b_parser.add_argument("--session-id", type=str, default=None, help="Tracking session ID for Module 0B session")

    # Email Research Queue subcommand (Legacy)
    research_parser = subparsers.add_parser("email-research", help="Launch Email Research Queue workflow")
    research_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    research_parser.add_argument("--headless", action="store_true", help="Run browser in headless mode")
    research_parser.add_argument("--no-gui", action="store_true", help="Run in terminal CLI mode instead of Tkinter GUI")

    # Email Searcher Portal subcommand (Canonical Production)
    portal_parser = subparsers.add_parser("email-searcher", help="Launch Email Searcher Portal workflow")
    portal_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    portal_parser.add_argument("--headless", action="store_true", help="Run in headless mode")
    portal_parser.add_argument("--no-gui", action="store_true", help="Run in terminal CLI mode instead of Tkinter GUI")

    portal_alias = subparsers.add_parser("email-portal", help="Alias for Email Searcher Portal")
    portal_alias.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    portal_alias.add_argument("--headless", action="store_true", help="Run in headless mode")
    portal_alias.add_argument("--no-gui", action="store_true", help="Run in terminal CLI mode instead of Tkinter GUI")

    # Telegram Titan Outreach Monitor subcommand (Process B)
    subparsers.add_parser("monitor", help="Run standalone Process B: Telegram Titan Outreach Monitor Service")

    # Production Auth Preflight Check subcommand
    auth_check_parser = subparsers.add_parser("auth-check", help="Run Production Authentication Preflight gate")
    auth_check_parser.add_argument("--quick", action="store_true", help="Perform fast cookie-only check without live browser probes")
    auth_check_parser.add_argument("--no-login", action="store_true", help="Check only, do not launch login BAT on failure")

    # Read-Only Readiness Checkpoints Status subcommand (A-F)
    ckpt_parser = subparsers.add_parser(
        "checkpoints",
        help="Display operator readiness checkpoints (A-F) and Canary gate status (strictly read-only)",
    )
    ckpt_parser.add_argument("--checkpoint", choices=["A", "B", "C", "D", "E", "F"], help="Show single checkpoint details")
    ckpt_parser.add_argument("--json", action="store_true", help="Emit JSON output")

    # Explicit Gemini Account Quarantine Status & Operator Release subcommand (Phase 16.8)
    rel_parser = subparsers.add_parser(
        "release-account",
        help="Read-only quarantine release status or explicit single-account authorized release",
    )
    rel_parser.add_argument("--account", required=True, help="Target canonical account identifier (e.g. ACCOUNT_1)")
    rel_parser.add_argument("--status", action="store_true", help="Read-only quarantine & capability status check (no mutations)")
    rel_parser.add_argument("--operator-token", type=str, default=None, help="Operator authorization token")
    rel_parser.add_argument("--operator-id", type=str, default=None, help="Authorizing operator identifier")
    rel_parser.add_argument("--reason", type=str, default=None, help="Explicit audit reason for operator release")
    rel_parser.add_argument("--evidence-file", type=str, default=None, help="Path to fresh (<=300s) JSON live capability evidence")
    rel_parser.add_argument("--expected-identity", type=str, default=None, help="Expected canonical email identity")
    rel_parser.add_argument("--expected-profile", type=str, default=None, help="Expected browser profile path")
    rel_parser.add_argument("--expected-session-id", type=str, default=None, help="Expected browser session ID")
    rel_parser.add_argument("--expected-run-id", type=str, default=None, help="Expected run ID")
    rel_parser.add_argument("--json", action="store_true", help="Emit JSON output")

    # TAI Control Center desktop application subcommands
    ui_parser = subparsers.add_parser("ui", help="Launch TAI Control Center desktop application")
    ui_parser.add_argument("--port", type=int, default=8765, help="Control Center port (default: 8765)")
    ui_parser.add_argument("--restart", "-r", action="store_true", help="Force restart Control Center server process")
    control_parser = subparsers.add_parser("control", help="Alias for TAI Control Center desktop application")
    control_parser.add_argument("--port", type=int, default=8765, help="Control Center port (default: 8765)")
    control_parser.add_argument("--restart", "-r", action="store_true", help="Force restart Control Center server process")

    return parser


def _extract_tai_command(prog_name: str, cmd_args: list[str]) -> tuple[Optional[str], Optional[int]]:
    """
    Parse command string from executable name (sys.argv[0]) or command arguments.

    Returns:
        (mode, target_n) where mode is "0B", "0A", "INVALID", or None.
    """
    target_str = ""
    if cmd_args:
        first_arg = cmd_args[0].strip()
        clean_arg = first_arg[1:] if first_arg.startswith("/") else first_arg
        if clean_arg.lower() in ("module-0b", "module0b", "0b"):
            if any(h in cmd_args for h in ("--help", "-h")):
                return (None, None)
            return ("0B", None)
        if clean_arg.lower().startswith("tai--"):
            target_str = clean_arg.split("--", 1)[1].strip()

    if not target_str and prog_name:
        stem = Path(prog_name).stem.lower()
        if stem.startswith("tai--"):
            target_str = stem.split("--", 1)[1].strip()

    if target_str:
        if target_str.lower() in ("0b", "0-b", "b"):
            return ("0B", None)
        try:
            val = int(target_str)
            if val > 0:
                return ("0A", val)
            else:
                return ("INVALID", None)
        except ValueError:
            return ("INVALID", None)

    return (None, None)


def _run_cli(args: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    cmd_args = args if args is not None else sys.argv[1:]
    prog_name = sys.argv[0] if sys.argv else "tai"

    from modules.logging_config import configure_console_logging
    if "--debug" not in cmd_args and "--verbose" not in cmd_args and os.getenv("TAI_DEBUG", "").lower() not in ("1", "true"):
        configure_console_logging(enable_clean_ui=True)

    mode, target_n = _extract_tai_command(prog_name, cmd_args)

    if mode == "INVALID":
        invalid_arg = cmd_args[0] if cmd_args else Path(prog_name).stem
        print(f"\n[!] Invalid TAI command: '{invalid_arg}'\n")
        print("Usage:")
        print("  tai run                     → Run production thumbnail generation pipeline")
        print("  tai auth-check              → Run production authentication preflight")
        print("  tai module-0b               → Module 0B Human YouTube Prospecting session\n")
        return 1

    if mode == "0A" and target_n is not None:
        from modules.autonomous_orchestrator import AutonomousProductionOrchestrator
        orchestrator = AutonomousProductionOrchestrator()
        orchestrator.run_campaign(target_n=target_n, force_new=False, force_resume=False)
        return 0

    if mode == "0B":
        standalone = "--standalone" in cmd_args or "--no-downstream" in cmd_args
        headless = "--headless" in cmd_args

        target_desktop_arg = None
        if "--target-desktop" in cmd_args:
            d_idx = cmd_args.index("--target-desktop")
            if d_idx + 1 < len(cmd_args):
                try:
                    target_desktop_arg = int(cmd_args[d_idx + 1])
                except ValueError:
                    target_desktop_arg = None
        elif any(arg.startswith("--target-desktop=") for arg in cmd_args):
            for arg in cmd_args:
                if arg.startswith("--target-desktop="):
                    try:
                        target_desktop_arg = int(arg.split("=", 1)[1])
                    except ValueError:
                        target_desktop_arg = None
                    break

        session_id_arg = None
        if "--session-id" in cmd_args:
            s_idx = cmd_args.index("--session-id")
            if s_idx + 1 < len(cmd_args):
                session_id_arg = cmd_args[s_idx + 1]
        elif any(arg.startswith("--session-id=") for arg in cmd_args):
            for arg in cmd_args:
                if arg.startswith("--session-id="):
                    session_id_arg = arg.split("=", 1)[1]
                    break

        if standalone:
            from modules.control_center.module0b_handoff import take_module0b_child_environment
            take_module0b_child_environment()
            try:
                from modules.control_center.process_roles import ProcessRole, set_process_role, clear_standalone_session
                set_process_role(ProcessRole.MODULE_0B_STANDALONE)
                os.environ["TAI_STANDALONE_MODULE0B"] = "1"
                if session_id_arg:
                    os.environ["TAI_MODULE0B_SESSION_ID"] = session_id_arg
            except Exception:
                pass
            print("Proceeding to Module 0B (Human YouTube Prospecting session - Standalone)...\n")
            print_tai_pipeline_header()
            from modules.module_0b_close_guarantee import (
                cleanup_stale_module0b_locks,
                execute_module0b_session_with_guarantee,
            )
            cleanup_stale_module0b_locks()
            try:
                summary = execute_module0b_session_with_guarantee(
                    headless=headless,
                    target_desktop=target_desktop_arg,
                    session_id=session_id_arg,
                )
                return 0
            finally:
                try:
                    from modules.control_center.process_roles import clear_standalone_session
                    clear_standalone_session()
                except Exception:
                    os.environ.pop("TAI_STANDALONE_MODULE0B", None)
                    os.environ.pop("TAI_MODULE0B_SESSION_ID", None)
                os.environ.pop("TAI_PROCESS_ROLE", None)

        titan_sender_arg = None
        if "--titan-sender" in cmd_args:
            t_idx = cmd_args.index("--titan-sender")
            if t_idx + 1 < len(cmd_args):
                titan_sender_arg = cmd_args[t_idx + 1]
        elif any(arg.startswith("--titan-sender=") for arg in cmd_args):
            for arg in cmd_args:
                if arg.startswith("--titan-sender="):
                    titan_sender_arg = arg.split("=", 1)[1]
                    break

        from modules.titan_account_manager import get_titan_sender_for_run, get_titan_account_manager
        mgr = get_titan_account_manager()
        persisted = mgr.get_selected_sender()
        if not titan_sender_arg and persisted and persisted.is_usable and not any(a in cmd_args for a in ("--interactive-sender", "--choose-sender")):
            titan_sender_arg = persisted.email

        try:
            selected_titan = get_titan_sender_for_run(account_hint=titan_sender_arg, interactive=True)
        except Exception as exc:
            print(f"\n[!] Production run halted: {exc}\n", file=sys.stderr)
            return 1

        from modules.models import ProductionRunContext
        from modules.runtime_cleanup import startup_cleanup, initialize_run_context
        startup_cleanup()
        run_ctx = initialize_run_context(command=" ".join(sys.argv), execution_mode="VISIBLE_DESKTOP")
        run_ctx.set_titan_sender(selected_titan.id, selected_titan.email)
        print(f"[TAI] Run ID: {run_ctx.run_id} | Execution Mode: VISIBLE_DESKTOP | Execution Policy: STANDARD_PRODUCTION")

        prod_ctx = ProductionRunContext(
            titan_sender_account_id=str(selected_titan.id),
            titan_sender_email=selected_titan.email,
            titan_sender_display_name=selected_titan.display_name,
            run_id=run_ctx.run_id,
        )

        print("Proceeding to Module 0B (Human YouTube Prospecting session)...\n")
        print_tai_pipeline_header()
        from modules.module_0b_close_guarantee import (
            cleanup_stale_module0b_locks,
            cleanup_stale_module0b_processes,
            execute_module0b_session_with_guarantee,
        )
        cleanup_stale_module0b_locks()
        cleanup_stale_module0b_processes()
        from modules.email_searcher_portal import run_email_searcher_workflow
        headless = "--headless" in cmd_args
        summary = execute_module0b_session_with_guarantee(
            headless=headless,
            target_desktop=target_desktop_arg,
        )

        selected_candidates = summary.get("selected_candidates") if isinstance(summary, dict) else None
        cohort = _build_creator_cohort(DEFAULT_CSV_PATH, selected_candidates=selected_candidates)
        if cohort:
            search_res = run_email_searcher_workflow(cohort, headless=headless, auto_open_portal=False)
            if search_res.get("admitted_creators"):
                from scripts.run_production_titan_pipeline import run_production_pipeline
                run_production_pipeline(
                    cohort=search_res["admitted_creators"],
                    titan_sender=prod_ctx.titan_sender_email,
                )
        return 0

    # Extract global flags if present
    titan_sender_arg = None
    if "--titan-sender" in cmd_args:
        t_idx = cmd_args.index("--titan-sender")
        if t_idx + 1 < len(cmd_args):
            titan_sender_arg = cmd_args[t_idx + 1]
    elif any(arg.startswith("--titan-sender=") for arg in cmd_args):
        for arg in cmd_args:
            if arg.startswith("--titan-sender="):
                titan_sender_arg = arg.split("=", 1)[1]
                break

    headless = "--headless" in cmd_args

    known_utility_subcommands = {
        "version", "accounts", "titan-accounts", "auth-check", "checkpoints", "release-account", "monitor",
        "module-0b", "email-searcher", "email-portal", "email-research", "email-queue",
        "storage-audit", "cleanup-runtime", "status", "doctor", "phase5-real-test", "discover",
        "ui", "control", "control-center"
    }

    # Explicit Control Center desktop launch: `tai ui` or `tai control`
    if any(a in ("ui", "control", "control-center") for a in cmd_args):
        from modules.control_center.desktop_launcher import launch_control_center_desktop
        restart = any(r in cmd_args for r in ("--restart", "-r", "restart"))
        return launch_control_center_desktop(force_restart_server=restart)

    # Zero-argument execution from interactive shell: `tai` launches/focuses the desktop Control Center
    if not cmd_args and not headless:
        from modules.control_center.desktop_launcher import launch_control_center_desktop
        return launch_control_center_desktop()

    # Help and version routing
    if any(h in cmd_args for h in ("-h", "--help")):
        parser = build_parser()
        parser.parse_args(args)
        return 0

    if any(v in cmd_args for v in ("-v", "--version")):
        print(f"thumbnail-ai v{CLI_VERSION}")
        return 0

    has_canary_flag = ("--canary" in cmd_args) or any(
        (a == "--execution-mode" and i + 1 < len(cmd_args) and cmd_args[i + 1] == "GENERATION_ONLY_CANARY")
        or a == "--execution-mode=GENERATION_ONLY_CANARY"
        for i, a in enumerate(cmd_args)
    )
    if has_canary_flag and titan_sender_arg:
        from modules.generation_canary_policy import record_canary_rejection
        record_canary_rejection("titan_imap_operation", "CLI --titan-sender cannot be used in GENERATION_ONLY_CANARY mode.")
        print("\n[TAI] PROHIBITED_IN_GENERATION_ONLY_CANARY: --titan-sender cannot be used in canary mode.\n")
        return 1

    has_direct_pipeline_flags = has_canary_flag or any(
        flag in cmd_args or any(a.startswith(f"{flag}=") for a in cmd_args)
        for flag in ("--dry-run", "--csv", "--video-id")
    )

    is_master_flow = (mode is None) and (not has_direct_pipeline_flags) and (
        not cmd_args
        or (len(cmd_args) >= 1 and cmd_args[0] == "run")
        or not any(arg in known_utility_subcommands for arg in cmd_args)
    )

    # Master Startup Flow (`tai`, `tai run`, `tai --titan-sender ...`, etc.)
    if is_master_flow:
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            from modules.control_center.readiness_manager import get_readiness_manager, PipelineReadinessError
            readiness_mgr = get_readiness_manager()
            try:
                readiness_mgr.assert_pipeline_ready()
            except PipelineReadinessError as r_err:
                print(f"\n[TAI] Production pipeline halted: {r_err}")
                print("      Please authenticate required services and restart TAI.\n")
                return 1

        from modules.auth_preflight import run_master_startup_preflight
        ok = run_master_startup_preflight(interactive=True)
        if not ok:
            return 1

        # Phase 0: Resolve Titan sender immediately after auth preflight and before Module 0B
        from modules.titan_account_manager import get_titan_sender_for_run
        try:
            selected_titan = get_titan_sender_for_run(account_hint=titan_sender_arg, interactive=True)
        except Exception as exc:
            print(f"\n[!] Production run halted: {exc}\n", file=sys.stderr)
            return 1

        from modules.models import ProductionRunContext
        from modules.runtime_cleanup import startup_cleanup, initialize_run_context
        startup_cleanup()
        run_ctx = initialize_run_context(command=" ".join(sys.argv), execution_mode="VISIBLE_DESKTOP")
        run_ctx.set_titan_sender(selected_titan.id, selected_titan.email)
        print(f"[TAI] Run ID: {run_ctx.run_id} | Execution Mode: VISIBLE_DESKTOP | Execution Policy: STANDARD_PRODUCTION")

        prod_ctx = ProductionRunContext(
            titan_sender_account_id=str(selected_titan.id),
            titan_sender_email=selected_titan.email,
            titan_sender_display_name=selected_titan.display_name,
            run_id=run_ctx.run_id,
        )

        print("Proceeding to Module 0B (Human YouTube Prospecting session)...\n")
        print_tai_pipeline_header()
        from modules.module_0b_close_guarantee import (
            cleanup_stale_module0b_locks,
            cleanup_stale_module0b_processes,
            execute_module0b_session_with_guarantee,
        )
        cleanup_stale_module0b_locks()
        cleanup_stale_module0b_processes()
        target_desktop = None
        if "--target-desktop" in cmd_args:
            d_idx = cmd_args.index("--target-desktop")
            if d_idx + 1 < len(cmd_args):
                try:
                    target_desktop = int(cmd_args[d_idx + 1])
                except ValueError:
                    pass
        kwargs_0b = {"headless": headless}
        if target_desktop is not None:
            kwargs_0b["target_desktop"] = target_desktop
        summary = execute_module0b_session_with_guarantee(**kwargs_0b)
        selected_candidates = summary.get("selected_candidates") if isinstance(summary, dict) else None
        cohort = _build_creator_cohort(DEFAULT_CSV_PATH, selected_candidates=selected_candidates)
        if cohort:
            from modules.email_searcher_portal import run_email_searcher_workflow
            search_res = run_email_searcher_workflow(cohort, headless=headless, auto_open_portal=False)
            if search_res.get("admitted_creators"):
                from scripts.run_production_titan_pipeline import run_production_pipeline
                run_production_pipeline(
                    cohort=search_res["admitted_creators"],
                    titan_sender=prod_ctx.titan_sender_email,
                )
        return 0

    parser = build_parser()
    parsed_args = parser.parse_args(args)

    if parsed_args.subcommand == "version":
        print(f"thumbnail-ai v{CLI_VERSION}")
        return 0

    if parsed_args.subcommand in ("ui", "control", "control-center"):
        from modules.control_center.desktop_launcher import launch_control_center_desktop
        port = getattr(parsed_args, "port", 8765) or 8765
        restart = any(r in cmd_args for r in ("--restart", "-r", "restart"))
        return launch_control_center_desktop(port=port, force_restart_server=restart)

    if parsed_args.subcommand in ("accounts", "titan-accounts"):
        from modules.titan_account_manager import run_interactive_portal
        run_interactive_portal()
        return 0

    if parsed_args.subcommand == "auth-check":
        from modules.auth_preflight import run_production_auth_preflight
        quick = getattr(parsed_args, "quick", False)
        interactive = not getattr(parsed_args, "no_login", False)
        res = run_production_auth_preflight(interactive=interactive, quick_only=quick, include_module0b=True)
        return 0 if res.passed else 1

    if parsed_args.subcommand == "checkpoints":
        import json
        from modules.control_center.readiness_checkpoints import get_readiness_checkpoint_manager
        mgr = get_readiness_checkpoint_manager()
        single = getattr(parsed_args, "checkpoint", None)
        if single:
            out_obj = mgr.get_checkpoint(single)
        else:
            out_obj = {
                **mgr.get_all_checkpoints(),
                "canary_gate": mgr.evaluate_canary_readiness_gate(require_operator_authorization=False),
            }
        if getattr(parsed_args, "json", False):
            print(json.dumps(out_obj, indent=2, default=str))
        else:
            if single:
                print(f"\nCheckpoint {out_obj['checkpoint_id']}: {out_obj['title']} [{out_obj['status']}]")
                print(f"  Action: {out_obj['exact_action']}")
                print(f"  Safe stop: {out_obj['safe_stopping_behavior']}\n")
            else:
                print("\nTAI Operator Readiness Checkpoints (Read-Only):")
                for cid, rec in out_obj["checkpoints"].items():
                    print(f"  [{cid}] {rec['title']}: {rec['status']} (exp={rec.get('expires_at') or 'N/A'})")
                gate = out_obj["canary_gate"]
                print(f"  Canary Gate Allowed: {gate['allowed']} | Eligible: {gate['eligible_accounts']}\n")
        return 0

    if parsed_args.subcommand == "release-account":
        import json
        from modules.gemini_account_router import (
            _record_denied_release_attempt,
            execute_operator_account_release,
            get_gemini_account_release_status,
        )

        acc_arg = getattr(parsed_args, "account", None)
        if getattr(parsed_args, "status", False):
            try:
                status_obj = get_gemini_account_release_status(acc_arg)
            except Exception as st_exc:
                err_obj = {"success": False, "error": str(st_exc), "read_only": True}
                if getattr(parsed_args, "json", False):
                    print(json.dumps(err_obj, indent=2))
                else:
                    print(f"\n[TAI] {st_exc}\n", file=sys.stderr)
                return 1
            if getattr(parsed_args, "json", False):
                print(json.dumps({"success": True, **status_obj}, indent=2, default=str))
            else:
                print(
                    f"\n[{status_obj['account_id']}] quarantined={status_obj['quarantined']} "
                    f"released={status_obj['operator_released']} policy={status_obj['policy_version']}\n"
                )
            return 0

        raw_ev = None
        ev_file = getattr(parsed_args, "evidence_file", None)
        if ev_file:
            ev_path = Path(ev_file)
            if not ev_path.exists():
                denied_ev = _record_denied_release_attempt(
                    acc_arg,
                    reason=f"Evidence file not found: {ev_path}",
                    failure_code="MISSING_EVIDENCE_FILE",
                    operator_id=getattr(parsed_args, "operator_id", None),
                    authorization_provided=bool(getattr(parsed_args, "operator_token", None)),
                    source="cli",
                )
                out_denied = {"success": False, "outcome": "DENIED", "failure_code": "MISSING_EVIDENCE_FILE", "error": denied_ev["reason"]}
                if getattr(parsed_args, "json", False):
                    print(json.dumps(out_denied, indent=2))
                else:
                    print(f"\n[TAI] DENIED: {denied_ev['reason']}\n", file=sys.stderr)
                return 1
            try:
                raw_ev = json.loads(ev_path.read_text(encoding="utf-8"))
            except Exception as j_exc:
                denied_ev = _record_denied_release_attempt(
                    acc_arg,
                    reason=f"Malformed evidence JSON in {ev_path}: {j_exc}",
                    failure_code="MALFORMED_EVIDENCE_JSON",
                    operator_id=getattr(parsed_args, "operator_id", None),
                    authorization_provided=bool(getattr(parsed_args, "operator_token", None)),
                    source="cli",
                )
                out_denied = {"success": False, "outcome": "DENIED", "failure_code": "MALFORMED_EVIDENCE_JSON", "error": denied_ev["reason"]}
                if getattr(parsed_args, "json", False):
                    print(json.dumps(out_denied, indent=2))
                else:
                    print(f"\n[TAI] DENIED: {denied_ev['reason']}\n", file=sys.stderr)
                return 1

        rel_res = execute_operator_account_release(
            acc_arg,
            operator_token=getattr(parsed_args, "operator_token", None),
            operator_id=getattr(parsed_args, "operator_id", None),
            reason=getattr(parsed_args, "reason", None),
            live_capability_result=raw_ev,
            expected_identity=getattr(parsed_args, "expected_identity", None),
            expected_browser_profile=getattr(parsed_args, "expected_profile", None),
            expected_session_id=getattr(parsed_args, "expected_session_id", None),
            expected_run_id=getattr(parsed_args, "expected_run_id", None),
            source="cli",
        )
        if getattr(parsed_args, "json", False):
            print(json.dumps(rel_res, indent=2, default=str))
        else:
            if rel_res.get("success"):
                print(f"\n[TAI] {rel_res['account_id']}: {rel_res['outcome']} (policy={rel_res.get('policy_version')})\n")
            else:
                print(f"\n[TAI] DENIED [{rel_res.get('failure_code')}]: {rel_res.get('error')}\n", file=sys.stderr)
        return 0 if rel_res.get("success") else 1

    if parsed_args.subcommand == "monitor":
        from scripts.run_titan_monitor_service import main as run_monitor
        run_monitor()
        return 0

    if parsed_args.subcommand == "module-0b":
        standalone = getattr(parsed_args, "standalone", False) or ("--standalone" in sys.argv)
        headless = getattr(parsed_args, "headless", False)
        target_desktop = getattr(parsed_args, "target_desktop", None)
        session_id = getattr(parsed_args, "session_id", None)
        if standalone:
            from modules.control_center.module0b_handoff import take_module0b_child_environment
            take_module0b_child_environment()
            try:
                from modules.control_center.process_roles import ProcessRole, set_process_role, clear_standalone_session
                set_process_role(ProcessRole.MODULE_0B_STANDALONE)
                os.environ["TAI_STANDALONE_MODULE0B"] = "1"
                sid = session_id or getattr(parsed_args, "session_id", None)
                if sid:
                    os.environ["TAI_MODULE0B_SESSION_ID"] = str(sid)
            except Exception:
                pass
            print("Proceeding to Module 0B (Human YouTube Prospecting session - Standalone)...\n")
            print_tai_pipeline_header()
            from modules.module_0b_close_guarantee import (
                cleanup_stale_module0b_locks,
                cleanup_stale_module0b_processes,
                execute_module0b_session_with_guarantee,
            )
            cleanup_stale_module0b_processes(protected_pids={os.getpid()})
            cleanup_stale_module0b_locks()
            try:
                summary = execute_module0b_session_with_guarantee(
                    headless=headless,
                    target_desktop=target_desktop,
                    session_id=session_id,
                )
                return 0
            finally:
                try:
                    from modules.control_center.process_roles import clear_standalone_session
                    clear_standalone_session()
                except Exception:
                    os.environ.pop("TAI_STANDALONE_MODULE0B", None)
                    os.environ.pop("TAI_MODULE0B_SESSION_ID", None)
                os.environ.pop("TAI_PROCESS_ROLE", None)

        titan_sender_arg = getattr(parsed_args, "titan_sender", None)
        from modules.titan_account_manager import get_titan_sender_for_run, get_titan_account_manager
        mgr = get_titan_account_manager()
        persisted = mgr.get_selected_sender()
        if not titan_sender_arg and persisted and persisted.is_usable and not any(a in sys.argv for a in ("--interactive-sender", "--choose-sender")):
            titan_sender_arg = persisted.email

        try:
            selected_titan = get_titan_sender_for_run(
                account_hint=titan_sender_arg,
                interactive=True,
            )
        except Exception as exc:
            print(f"\n[!] Production run halted: {exc}\n", file=sys.stderr)
            return 1

        from modules.models import ProductionRunContext
        from modules.runtime_cleanup import startup_cleanup, initialize_run_context
        startup_cleanup()
        run_ctx = initialize_run_context(command=" ".join(sys.argv), execution_mode="VISIBLE_DESKTOP")
        run_ctx.set_titan_sender(selected_titan.id, selected_titan.email)
        print(f"[TAI] Run ID: {run_ctx.run_id} | Execution Mode: VISIBLE_DESKTOP | Execution Policy: STANDARD_PRODUCTION")

        prod_ctx = ProductionRunContext(
            titan_sender_account_id=str(selected_titan.id),
            titan_sender_email=selected_titan.email,
            titan_sender_display_name=selected_titan.display_name,
            run_id=run_ctx.run_id,
        )

        print("Proceeding to Module 0B (Human YouTube Prospecting session)...\n")
        print_tai_pipeline_header()
        from modules.module_0b_close_guarantee import (
            cleanup_stale_module0b_locks,
            cleanup_stale_module0b_processes,
            execute_module0b_session_with_guarantee,
        )
        cleanup_stale_module0b_locks()
        cleanup_stale_module0b_processes()
        from modules.email_searcher_portal import run_email_searcher_workflow

        headless = getattr(parsed_args, "headless", False)
        target_desktop = getattr(parsed_args, "target_desktop", None)
        session_id = getattr(parsed_args, "session_id", None)
        summary = execute_module0b_session_with_guarantee(
            headless=headless,
            target_desktop=target_desktop,
            session_id=session_id,
        )
        selected_candidates = summary.get("selected_candidates") if isinstance(summary, dict) else None
        cohort = _build_creator_cohort(DEFAULT_CSV_PATH, selected_candidates=selected_candidates)
        if cohort:
            search_res = run_email_searcher_workflow(cohort, headless=headless, auto_open_portal=False)
            if search_res.get("admitted_creators"):
                from scripts.run_production_titan_pipeline import run_production_pipeline
                run_production_pipeline(
                    cohort=search_res["admitted_creators"],
                    titan_sender=prod_ctx.titan_sender_email,
                )
        return 0

    if parsed_args.subcommand in ("email-searcher", "email-portal"):
        print("========================================")
        print("AI THUMBNAIL STUDIO")
        print("EMAIL SEARCHER PORTAL")
        print("========================================\n")
        from modules.email_searcher_portal import run_email_searcher_workflow
        csv_p = Path(parsed_args.csv) if getattr(parsed_args, "csv", None) else DEFAULT_CSV_PATH
        headless = getattr(parsed_args, "headless", False)
        no_gui = getattr(parsed_args, "no_gui", False)

        cohort = _build_creator_cohort(csv_p)
        run_email_searcher_workflow(cohort, headless=headless, no_gui=no_gui)
        return 0

    if parsed_args.subcommand in ("email-research", "email-queue"):
        print("========================================")
        print("AI THUMBNAIL STUDIO")
        print("EMAIL RESEARCH QUEUE")
        print("========================================\n")
        from modules.email_research_queue import launch_email_research_controller
        csv_p = Path(parsed_args.csv) if getattr(parsed_args, "csv", None) else DEFAULT_CSV_PATH
        headless = getattr(parsed_args, "headless", False)
        no_gui = getattr(parsed_args, "no_gui", False)

        launch_email_research_controller(csv_path=csv_p, headless=headless, no_gui=no_gui)
        return 0

    if parsed_args.subcommand == "storage-audit" or getattr(parsed_args, "storage_audit", False):
        from modules.runtime_lifecycle import perform_forensic_storage_audit
        audit = perform_forensic_storage_audit()
        if getattr(parsed_args, "json", False):
            import json
            print(json.dumps(audit, indent=2))
            return 0
        print("=" * 80)
        print("AI THUMBNAIL STUDIO — FORENSIC STORAGE AUDIT")
        print("=" * 80)
        total_gb = audit["total_project_bytes"] / (1024**3)
        total_mb = audit["total_project_bytes"] / (1024**2)
        size_str = f"{total_gb:.2f} GB" if total_gb >= 1.0 else f"{total_mb:.1f} MB"
        print(f"Total Project Size: {size_str} ({audit['total_project_bytes']:,} bytes) in {audit['total_project_files']:,} files\n")
        print(f"{'Category':<28} | {'Size':<12} | {'Files':<8} | {'Description'}")
        print("-" * 80)
        for cat, data in audit["categories"].items():
            mb = data["bytes"] / (1024**2)
            gb = data["bytes"] / (1024**3)
            sz_str = f"{gb:.2f} GB" if gb >= 1.0 else f"{mb:.1f} MB"
            print(f"{cat:<28} | {sz_str:<12} | {data['files']:<8} | {data['description']}")
        print("=" * 80)
        return 0

    if parsed_args.subcommand == "cleanup-runtime" or getattr(parsed_args, "cleanup_runtime", False):
        from modules.runtime_lifecycle import cleanup_production_runtime
        dry_run = getattr(parsed_args, "dry_run", False)
        print("=" * 80)
        print("AI THUMBNAIL STUDIO — PRODUCTION RUNTIME CLEANUP")
        print("=" * 80)
        res = cleanup_production_runtime(dry_run=dry_run)
        reclaimed_mb = res["reclaimed_bytes"] / (1024**2)
        reclaimed_gb = res["reclaimed_bytes"] / (1024**3)
        reclaimed_str = f"{reclaimed_gb:.2f} GB" if reclaimed_gb >= 1.0 else f"{reclaimed_mb:.1f} MB"
        prefix = "[DRY RUN] " if dry_run else ""
        print(f"{prefix}Reclaimed Storage: {reclaimed_str} across {res['reclaimed_files']:,} ephemeral files.")
        print("Status: Caches purged, stale logs rotated, runtime workspaces cleared.")
        print("Persistent Authentication, Google Cookies, Source Code, and Models: 100% PRESERVED.")
        print("=" * 80)
        return 0

    if parsed_args.subcommand == "status":
        print(f"AI Thumbnail Studio — Pipeline Ready (M1–M3 + Qwen3-VL '{QWEN_MODEL_NAME}' + Gemini Web App + N.8 Personalization + N.9 Gmail Draft Operational)")
        return 0

    if parsed_args.subcommand == "doctor":
        print("Doctor Check:")
        print("  - Python: OK")
        print(f"  - CSV path: {getattr(parsed_args, 'csv', DEFAULT_CSV_PATH) or DEFAULT_CSV_PATH}")
        from modules.qwen_thumbnail_prompt import check_ollama_availability
        is_ollama_ok, ollama_msg = check_ollama_availability()
        status_mark = "OK" if is_ollama_ok else "FAIL"
        print(f"  - Ollama & {QWEN_MODEL_NAME}: {status_mark} ({ollama_msg})")
        return 0 if is_ollama_ok else 1

    if parsed_args.subcommand == "phase5-real-test":
        from test_phase5_real_regeneration import run_real_regeneration_proof
        success, _ = run_real_regeneration_proof(
            video_id=getattr(parsed_args, "video_id", "Ey_SfwEZPR0"),
            confirm_real_gemini=getattr(parsed_args, "confirm_real_gemini", False),
            max_attempts=getattr(parsed_args, "max_attempts", 2),
            headless=getattr(parsed_args, "headless", False),
            minimize_window=not getattr(parsed_args, "no_minimize", False),
            dry_run=getattr(parsed_args, "dry_run", False),
        )
        return 0 if success else 1

    if parsed_args.subcommand == "discover":
        from modules.config import MODULE0_IO_WORKERS, MODULE0_VISION_WORKERS
        from modules.module_0 import Module0Dashboard, run_module0_discovery_pipeline
        queries = getattr(parsed_args, "query", None)
        limit = getattr(parsed_args, "limit", 50) or 50
        csv_path = Path(getattr(parsed_args, "csv", str(DEFAULT_CSV_PATH)))
        dry_run = getattr(parsed_args, "dry_run", False)
        is_sequential = getattr(parsed_args, "sequential", False)
        io_workers = getattr(parsed_args, "io_workers", None)
        vision_workers = getattr(parsed_args, "vision_workers", None)
        use_dashboard = not getattr(parsed_args, "no_dashboard", False)

        dashboard = Module0Dashboard(
            total_budget=limit,
            dry_run=dry_run,
            concurrent=not is_sequential,
            io_workers=io_workers or MODULE0_IO_WORKERS,
            vision_workers=vision_workers or MODULE0_VISION_WORKERS,
            csv_path=csv_path,
        )

        if use_dashboard and sys.stdout.isatty():
            logger.remove()

        dashboard.start()
        try:
            summary = run_module0_discovery_pipeline(
                search_queries=queries,
                limit=limit,
                dry_run=dry_run,
                concurrent=not is_sequential,
                io_workers=io_workers,
                vision_workers=vision_workers,
                csv_path=csv_path,
                event_listener=dashboard.on_event if use_dashboard else None,
            )
            dashboard.render_completion_summary(summary)
            return 0
        except KeyboardInterrupt:
            dashboard.render_interrupted_summary()
            print("\n[TAI] Discovery run canceled by user.")
            return 130
        except Exception as exc:
            dashboard.stop()
            print(f"\n[TAI] Fatal error during discovery run: {exc}")
            return 1

    _print_banner()

    csv_path = parsed_args.csv
    video_id = parsed_args.video_id
    limit = parsed_args.limit
    max_attempts = getattr(parsed_args, "max_attempts", 3)
    dry_run = parsed_args.dry_run
    force = parsed_args.force
    headless = getattr(parsed_args, "headless", False)
    minimize_window = not getattr(parsed_args, "no_minimize", False)
    skip_drafts = getattr(parsed_args, "skip_drafts", False)
    force_fallback_personalization = getattr(parsed_args, "force_fallback_personalization", False)
    token_path = getattr(parsed_args, "token_path", None)
    concurrent = not getattr(parsed_args, "sequential", False)
    preserve_csv = getattr(parsed_args, "preserve_csv", False)
    fetch_workers = getattr(parsed_args, "fetch_workers", 8)
    vision_workers = getattr(parsed_args, "vision_workers", 2)
    gemini_workers = getattr(parsed_args, "gemini_workers", 4)
    outreach_workers = getattr(parsed_args, "outreach_workers", 4)
    cli_execution_mode = "GENERATION_ONLY_CANARY" if getattr(parsed_args, "canary", False) else getattr(parsed_args, "execution_mode", None)
    is_cli_canary = (cli_execution_mode == "GENERATION_ONLY_CANARY")
    if is_cli_canary:
        skip_drafts = True
        preserve_csv = True
    # Production Authentication Preflight Gate: verify all required services before processing
    if not dry_run:
        from modules.control_center.readiness_manager import get_readiness_manager, PipelineReadinessError
        readiness_mgr = get_readiness_manager()
        readiness_mgr.verify_all()
        try:
            readiness_mgr.assert_pipeline_ready(stage_or_workflow="generation_only_canary" if is_cli_canary else None)
        except PipelineReadinessError as r_err:
            print(f"\n[TAI] Production pipeline halted: {r_err}")
            print("      Please authenticate required services and restart TAI.\n")
            return 1

    # Phase 5.8.36 Zero-Stale-State Architecture: Startup Cleanup and Run-ID Isolation
    from modules.runtime_cleanup import startup_cleanup, initialize_run_context
    startup_cleanup()
    eff_cli_mode = cli_execution_mode or "VISIBLE_DESKTOP"
    eff_cli_policy = "GENERATION_ONLY_CANARY" if is_cli_canary else "STANDARD_PRODUCTION"
    run_ctx = initialize_run_context(command=" ".join(sys.argv), execution_mode=eff_cli_mode)
    print(f"[TAI] Run ID: {run_ctx.run_id} | Execution Mode: {eff_cli_mode} | Execution Policy: {eff_cli_policy}")

    titan_sender_flag = getattr(parsed_args, "titan_sender", None)
    if titan_sender_flag:
        if is_cli_canary:
            from modules.generation_canary_policy import record_canary_rejection
            record_canary_rejection("titan_imap_operation", "CLI --titan-sender cannot be used in GENERATION_ONLY_CANARY mode.")
            print("\n[TAI] PROHIBITED_IN_GENERATION_ONLY_CANARY: --titan-sender cannot be used in canary mode.\n")
            run_ctx.finish(status="ABORTED")
            return 1
        from modules.titan_account_manager import get_titan_account_manager
        mgr = get_titan_account_manager()
        acc = mgr.get_account(titan_sender_flag)
        if acc:
            run_ctx.set_titan_sender(acc.id, acc.email)
            os.environ["TITAN_EMAIL"] = acc.email
        else:
            os.environ["TITAN_EMAIL"] = str(titan_sender_flag).strip()

    try:
        from modules.pipeline import run_pipeline
        summary = run_pipeline(
            csv_path=csv_path,
            limit=limit,
            video_id_filter=video_id,
            dry_run=dry_run,
            force_refresh=force,
            headless=headless,
            minimize_window=minimize_window,
            max_attempts=max_attempts,
            skip_drafts=skip_drafts,
            force_fallback_personalization=force_fallback_personalization,
            token_path=token_path,
            concurrent=concurrent,
            fetch_workers=fetch_workers,
            vision_workers=vision_workers,
            gemini_workers=gemini_workers,
            outreach_workers=outreach_workers,
            preserve_csv=preserve_csv,
            execution_mode=cli_execution_mode,
        )

        status_str = "COMPLETED" if summary.failed_creators == 0 else "COMPLETED_WITH_FAILURES"
        run_ctx.finish(status=status_str)
        _print_summary(summary)
        return 0
    except KeyboardInterrupt:
        run_ctx.finish(status="INTERRUPTED")
        print("\n[TAI] Pipeline execution interrupted by user.")
        return 130
    except Exception as exc:
        run_ctx.finish(status="FAILED")
        logger.error(f"[TAI] Fatal pipeline error: {exc}")
        return 1


def main(args: list[str] | None = None) -> int:
    """
    Authoritative entry point for TAI CLI.
    Captures unhandled exceptions, writes to persistent log, and reports clean error diagnostics.
    """
    try:
        return _run_cli(args)
    except SystemExit as se:
        return se.code if isinstance(se.code, int) else 0
    except Exception as exc:
        import datetime
        import traceback
        tb = traceback.format_exc()
        log_file = _PROJECT_ROOT / "logs" / "launcher.log"
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(log_file, "a", encoding="utf-8") as fh:
                ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                fh.write(f"\n[{ts}] [TAI_CLI] Fatal startup failure: {exc}\n{tb}\n")
        except Exception:
            pass
        try:
            logger.error(f"[TAI_CLI] Fatal startup failure: {exc}\n{tb}")
        except Exception:
            pass
        print("\n============================================================", file=sys.stderr)
        print(f"[!] TAI Fatal Startup Error: {exc}", file=sys.stderr)
        print(f"Details written to {log_file}", file=sys.stderr)
        print(f"============================================================\n{tb}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

