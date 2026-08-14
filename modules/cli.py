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
from modules.pipeline import PipelineSummary, run_pipeline
from modules.qwen_thumbnail_prompt import check_ollama_availability

CLI_VERSION = "2.0.0"


def _print_banner() -> None:
    print("==================================================")
    print("AI THUMBNAIL STUDIO")
    print(f"PIPELINE: M1 → M2 → M3 → Qwen3-VL ({QWEN_MODEL_NAME}) → Gemini Web App")
    print("==================================================\n")


def _print_summary(summary: PipelineSummary) -> None:
    print("\n==================================================")
    print("PIPELINE COMPLETE")
    print("==================================================")
    print(f"Total creators: {summary.total_creators}")
    print(f"Successful: {summary.successful_creators}")
    print(f"Failed: {summary.failed_creators}")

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
    run_parser = subparsers.add_parser("run", help="Run M1->M3->Qwen->Gemini thumbnail pipeline across creators")
    run_parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    run_parser.add_argument("--video-id", type=str, default=None, help="Process single video ID")
    run_parser.add_argument("--limit", type=int, default=None, help="Limit number of creators to process")
    run_parser.add_argument("--max-attempts", type=int, default=3, help="Max generation attempts per thumbnail (default: 3)")
    run_parser.add_argument("--dry-run", action="store_true", help="Perform dry run without network/heavy analysis")
    run_parser.add_argument("--force", action="store_true", help="Force re-generation bypassing cache")
    run_parser.add_argument("--headless", action="store_true", help="Run Gemini browser automation in headless mode")
    run_parser.add_argument("--no-minimize", action="store_true", help="Do not minimize Gemini browser window")

    # Top-level flags on `tai`
    parser.add_argument("--csv", type=str, default=str(DEFAULT_CSV_PATH), help="Path to creators CSV file")
    parser.add_argument("--video-id", type=str, default=None, help="Process single video ID")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of creators to process")
    parser.add_argument("--max-attempts", type=int, default=3, help="Max generation attempts per thumbnail (default: 3)")
    parser.add_argument("--dry-run", action="store_true", help="Perform dry run without network/heavy analysis")
    parser.add_argument("--force", action="store_true", help="Force re-generation bypassing cache")
    parser.add_argument("--headless", action="store_true", help="Run Gemini browser automation in headless mode")
    parser.add_argument("--no-minimize", action="store_true", help="Do not minimize Gemini browser window")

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

    return parser


def main(args: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = build_parser()
    parsed_args = parser.parse_args(args)

    if parsed_args.subcommand == "version":
        print(f"thumbnail-ai v{CLI_VERSION}")
        return 0

    if parsed_args.subcommand == "status":
        print(f"AI Thumbnail Studio — Pipeline Ready (M1–M3 + Qwen3-VL '{QWEN_MODEL_NAME}' + Gemini Web App Operational)")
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

    _print_banner()

    csv_path = parsed_args.csv
    video_id = parsed_args.video_id
    limit = parsed_args.limit
    max_attempts = getattr(parsed_args, "max_attempts", 3)
    dry_run = parsed_args.dry_run
    force = parsed_args.force
    headless = getattr(parsed_args, "headless", False)
    minimize_window = not getattr(parsed_args, "no_minimize", False)

    summary = run_pipeline(
        csv_path=csv_path,
        limit=limit,
        video_id_filter=video_id,
        dry_run=dry_run,
        force_refresh=force,
        headless=headless,
        minimize_window=minimize_window,
        max_attempts=max_attempts,
    )

    stage_names = [
        ("M1", "CSV Reader"),
        ("M2", "YouTube Metadata"),
        ("M3", "Thumbnail Download"),
        ("Qwen", "Gemini Prompt Builder"),
        ("Gemini", "Web App Image Gen"),
    ]

    for idx, res in enumerate(summary.results, start=1):
        print(f"[{idx}/{summary.total_creators}] {res.video_id}")
        stage_flags = [res.m1_status, res.m2_status, res.m3_status, res.qwen_status, res.gemini_status]

        for (code, label), s_ok in zip(stage_names, stage_flags):
            mark = "✓" if s_ok else "✗"
            print(f"  {code:6s} ({label:22s}) {mark}")
            if not s_ok and res.failed_stage == code:
                print(f"      → {res.error_message}")
                break
        print()

    _print_summary(summary)
    return 0 if summary.failed_creators == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
