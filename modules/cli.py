"""
cli.py
======

TAI CLI Command Interface for AI Thumbnail Studio.
Serves as the main command-line entry point for processing creator leads.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from modules.config import DEFAULT_CSV_PATH, QWEN_MODEL_NAME
from loguru import logger
from modules.pipeline import PipelineSummary, run_pipeline
from modules.qwen_thumbnail_prompt import check_ollama_availability

CLI_VERSION = "2.0.0"


def _print_banner() -> None:
    print("==================================================")
    print("AI THUMBNAIL STUDIO")
    print(f"PIPELINE: M1 → M2 → M3 → Qwen3-VL ({QWEN_MODEL_NAME}) → Gemini → N.8 → N.9")
    print("==================================================\n")


def _print_summary(summary: PipelineSummary) -> None:
    print("\n==================================================")
    print("PIPELINE COMPLETE")
    print("==================================================")
    print(f"Total creators: {summary.total_creators}")
    print(f"Successful: {summary.successful_creators}")
    print(f"Failed: {summary.failed_creators}")
    print(f"Drafts created: {summary.total_drafts_created}")

    if summary.successful_creators > 0:
        print("\nGENERATED THUMBNAILS:")
        for res in summary.results:
            if res.is_success and res.generated_thumbnail_path:
                extra = ""
                if res.controller_result:
                    extra = f" (Attempt {res.controller_result.selected_attempt}/{res.controller_result.total_attempts} — {res.controller_result.final_status}, Score: {res.controller_result.final_score:.0f})"
                print(f"  {res.video_id}{extra}\n  → {res.generated_thumbnail_path}")

        print("\nPROMPT PACKAGES:")
        for res in summary.results:
            if res.qwen_status and res.prompt_package_path:
                print(f"  {res.video_id}\n  → {res.prompt_package_path}")

        print("\nEXTRACTED ASSETS:")
        for res in summary.results:
            if res.asset_extraction_status and res.asset_manifest_path:
                print(f"  {res.video_id}\n  → {res.asset_manifest_path}")

        print("\nGMAIL DRAFTS:")
        for res in summary.results:
            if res.email_draft_result and res.email_draft_result.draft_id:
                print(f"  {res.video_id} → Draft ID: {res.email_draft_result.draft_id} (Recipient: {res.email_draft_result.recipient_email})")

    failures = [r for r in summary.results if not r.is_success]
    if failures:
        print("\nFAILURES:")
        for res in failures:
            stage = res.failed_stage or "UNKNOWN"
            reason = res.error_message or "Unknown error"
            print(f"  {res.video_id}\n  → Stage: {stage}\n  → Reason: {reason}")

    print(f"\nElapsed time: {summary.duration_seconds:.2f}s")
    print("==================================================")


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
    run_parser.add_argument("--fetch-workers", type=int, default=8, help="FetchPool worker count (default: 8)")
    run_parser.add_argument("--vision-workers", type=int, default=2, help="VisionPool worker count (default: 2)")
    run_parser.add_argument("--gemini-workers", type=int, default=2, help="GeminiPool worker count (default: 2)")
    run_parser.add_argument("--outreach-workers", type=int, default=4, help="OutreachPool worker count (default: 4)")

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
    parser.add_argument("--fetch-workers", type=int, default=8, help="FetchPool worker count (default: 8)")
    parser.add_argument("--vision-workers", type=int, default=2, help="VisionPool worker count (default: 2)")
    parser.add_argument("--gemini-workers", type=int, default=2, help="GeminiPool worker count (default: 2)")
    parser.add_argument("--outreach-workers", type=int, default=4, help="OutreachPool worker count (default: 4)")

    # Diagnostics subcommands
    subparsers.add_parser("status", help="Display system status")
    subparsers.add_parser("doctor", help="Run system health check")
    subparsers.add_parser("version", help="Display version info")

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

    # Email Research Queue subcommand
    research_parser = subparsers.add_parser("email-research", help="Launch Email Research Queue workflow")
    research_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    research_parser.add_argument("--headless", action="store_true", help="Run browser in headless mode")
    research_parser.add_argument("--no-gui", action="store_true", help="Run in terminal CLI mode instead of Tkinter GUI")

    # Telegram Titan Outreach Monitor subcommand (Process B)
    subparsers.add_parser("monitor", help="Run standalone Process B: Telegram Titan Outreach Monitor Service")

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


def main(args: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    cmd_args = args if args is not None else sys.argv[1:]
    prog_name = sys.argv[0] if sys.argv else "tai"

    mode, target_n = _extract_tai_command(prog_name, cmd_args)

    if mode == "INVALID":
        invalid_arg = cmd_args[0] if cmd_args else Path(prog_name).stem
        print(f"\n[!] Invalid TAI command: '{invalid_arg}'\n")
        print("Usage:")
        print("  tai       → Module 0B YouTube prospecting")
        print("  tai       → Module 0B Human YouTube Prospecting session\n")
        return 1

    if mode in ("0B", "DEFAULT"):
        print("========================================")
        print("AI THUMBNAIL STUDIO")
        print("MODULE 0B — HUMAN YOUTUBE PROSPECTING")
        print("========================================\n")
        from modules.module_0.prospect_0b.browser_session import launch_module0b_prospecting_session
        headless = "--headless" in cmd_args
        launch_module0b_prospecting_session(headless=headless)
        return 0

    # Default `tai` execution with NO args -> Module 0B
    if not cmd_args:
        print("========================================")
        print("AI THUMBNAIL STUDIO")
        print("MODULE 0B — HUMAN YOUTUBE PROSPECTING")
        print("========================================\n")
        from modules.module_0.prospect_0b.browser_session import launch_module0b_prospecting_session
        launch_module0b_prospecting_session(headless=False)
        return 0

    parser = build_parser()
    parsed_args = parser.parse_args(args)

    if parsed_args.subcommand == "version":
        print(f"thumbnail-ai v{CLI_VERSION}")
        return 0

    if parsed_args.subcommand == "monitor":
        from scripts.run_titan_monitor_service import main as run_monitor
        run_monitor()
        return 0

    if parsed_args.subcommand == "module-0b":
        print("========================================")
        print("AI THUMBNAIL STUDIO")
        print("MODULE 0B — HUMAN YOUTUBE PROSPECTING")
        print("========================================\n")
        from modules.module_0.prospect_0b.browser_session import launch_module0b_prospecting_session
        headless = getattr(parsed_args, "headless", False)
        launch_module0b_prospecting_session(headless=headless)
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

    if parsed_args.subcommand == "status":
        print(f"AI Thumbnail Studio — Pipeline Ready (M1–M3 + Qwen3-VL '{QWEN_MODEL_NAME}' + Gemini Web App + N.8 Personalization + N.9 Gmail Draft Operational)")
        return 0

    if parsed_args.subcommand == "doctor":
        print("Doctor Check:")
        print("  - Python: OK")
        print(f"  - CSV path: {parsed_args.csv or DEFAULT_CSV_PATH}")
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
    fetch_workers = getattr(parsed_args, "fetch_workers", 8)
    vision_workers = getattr(parsed_args, "vision_workers", 2)
    gemini_workers = getattr(parsed_args, "gemini_workers", 2)
    outreach_workers = getattr(parsed_args, "outreach_workers", 4)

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
    )

    stage_names = [
        ("M1", "CSV Reader"),
        ("M2", "YouTube Metadata"),
        ("M3", "Thumbnail Download"),
        ("Qwen", "Gemini Prompt Builder"),
        ("Gemini", "Web App Image Gen"),
        ("N.8", "Outreach Personalization"),
        ("N.9", "Gmail Draft Creator"),
    ]

    for idx, res in enumerate(summary.results, start=1):
        print(f"[{idx}/{summary.total_creators}] {res.video_id}")
        stage_flags = [
            res.m1_status,
            res.m2_status,
            res.m3_status,
            res.qwen_status,
            res.gemini_status,
            res.n8_status,
            res.n9_status or res.skip_drafts,
        ]

        for (code, label), s_ok in zip(stage_names, stage_flags):
            mark = "✓" if s_ok else "✗"
            print(f"  {code:6s} ({label:24s}) {mark}")
            if not s_ok and res.failed_stage == code:
                print(f"      → {res.error_message}")
                break
        print()

    _print_summary(summary)
    return 0 if summary.failed_creators == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
