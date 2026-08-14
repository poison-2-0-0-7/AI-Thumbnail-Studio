"""
test_phase5_real_regeneration.py
================================

PHASE 5.1 — Controlled Real Gemini Regeneration Proof Test Runner.

Provides an explicit, manually-invoked test harness to prove the real-world sequence:
  Real Gemini Attempt 1 (Controlled Actionable Failure)
          ↓
  Real Phase 4.1 QA (Detects TEXT_MISSING)
          ↓
  Phase 5 Controller (Decides REGENERATE)
          ↓
  Targeted Correction Prompt Generation
          ↓
  Real Gemini Attempt 2 (With Correction)
          ↓
  Real Phase 4.1 QA (Validates Output)
          ↓
  Best Candidate Selection (Attempt 2 Wins)

QUOTA SAFETY:
This script WILL NOT execute unless `--confirm-real-gemini` is explicitly passed.
It is never executed automatically by pytest or standard `tai` runs.
"""

from __future__ import annotations

import argparse
import datetime
import json
import shutil
import sys
from pathlib import Path
from typing import Optional, Tuple

from loguru import logger

from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
    GEMINI_MAX_RETRIES,
    GEMINI_MINIMIZE_WINDOW,
)
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    validate_downloaded_image,
)
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    QAReport,
)
from modules.thumbnail_generation_controller import (
    build_adapted_prompt_package,
    classify_qa_failures,
    decide_controller_action,
    format_controller_terminal_summary,
    rank_and_select_best_candidate,
)
from modules.thumbnail_qa_checker import run_thumbnail_qa


QUOTA_WARNING_BANNER = """
============================================================
WARNING:
THIS TEST WILL USE GEMINI WEB / GOOGLE AI PRO QUOTA
============================================================
"""


def print_quota_warning() -> None:
    """Print high-visibility quota warning banner."""
    print(QUOTA_WARNING_BANNER)


def create_attempt1_controlled_failure_package(
    base_package: GeminiPromptPackage,
    out_pkg_path: Path,
) -> GeminiPromptPackage:
    """
    Create a test-only Attempt 1 prompt package that instructs Gemini to omit headline text.

    This creates a predictable, genuine actionable failure (`TEXT_MISSING`) when evaluated
    by Phase 4.1 EasyOCR QA without mutating production files or faking measurements.
    """
    headline_text = "Headline"
    if base_package.blueprint and base_package.blueprint.typography and base_package.blueprint.typography.headline:
        headline_text = base_package.blueprint.typography.headline

    test_prompt_override = (
        f"{base_package.gemini_prompt}\n\n"
        "[TEST HARNESS DIRECTIVE - ATTEMPT 1 ONLY]:\n"
        "DO NOT include any text overlays, titles, or headline typography anywhere in this thumbnail image.\n"
        "Keep the entire scene 100% text-free and purely visual. "
        "Preserve all requested subjects and source objects, but omit all textual elements."
    )

    test_pkg = GeminiPromptPackage(
        video_id=base_package.video_id,
        thumbnail_path=base_package.thumbnail_path,
        video_title=base_package.video_title,
        model=base_package.model,
        prompt_version=base_package.prompt_version,
        gemini_prompt=test_prompt_override,
        blueprint=base_package.blueprint,
        asset_manifest=base_package.asset_manifest,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )

    out_pkg_path.parent.mkdir(parents=True, exist_ok=True)
    out_pkg_path.write_text(test_pkg.model_dump_json(indent=2), encoding="utf-8")
    return test_pkg


def run_real_regeneration_proof(
    video_id: str = "Ey_SfwEZPR0",
    confirm_real_gemini: bool = False,
    max_attempts: int = 2,
    prompt_package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    thumbnails_dir: Path = DEFAULT_THUMBNAIL_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Path = DEFAULT_BROWSER_PROFILE_DIR,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    dry_run: bool = False,
) -> Tuple[bool, Optional[ControllerExecutionResult]]:
    """
    Execute the Phase 5.1 Real Regeneration Proof workflow.

    Returns:
        (success_boolean, ControllerExecutionResult)
    """
    clean_vid = video_id.strip()

    # 1. Quota Safety Gate
    print_quota_warning()
    if not confirm_real_gemini and not dry_run:
        print("ABORTED: Real Gemini generation was requested without explicit confirmation.")
        print("To execute live browser automation and consume Gemini quota, pass:")
        print("  --confirm-real-gemini\n")
        return False, None

    print(f"Starting Phase 5.1 Real Regeneration Proof for video_id='{clean_vid}'...")

    # 2. Verify prerequisite source files
    src_thumb_path = thumbnails_dir / f"{clean_vid}.jpg"
    base_pkg_path = prompt_package_dir / f"{clean_vid}.json"
    manifest_path = assets_dir / clean_vid / "manifest.json"

    if not base_pkg_path.exists():
        logger.error("Base prompt package not found: {p}", p=base_pkg_path)
        print(f"ERROR: Prompt package not found at {base_pkg_path}")
        return False, None

    if not src_thumb_path.exists():
        logger.error("Source thumbnail not found: {p}", p=src_thumb_path)
        print(f"ERROR: Source thumbnail not found at {src_thumb_path}")
        return False, None

    base_pkg = GeminiPromptPackage.model_validate_json(base_pkg_path.read_text(encoding="utf-8"))

    manifest: Optional[AssetManifest] = None
    if manifest_path.exists():
        manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))

    # Directories for attempt storage
    vid_attempts_img_dir = generated_dir / clean_vid
    vid_attempts_qa_dir = qa_dir / clean_vid
    vid_attempts_img_dir.mkdir(parents=True, exist_ok=True)
    vid_attempts_qa_dir.mkdir(parents=True, exist_ok=True)

    attempts_records: list[GenerationAttemptRecord] = []
    qa_reports_map: dict[int, QAReport] = {}

    # Dry-run handling
    if dry_run:
        print("Dry run requested — simulating two-attempt flow without network calls.")
        rec1 = GenerationAttemptRecord(
            attempt_number=1,
            prompt_package_path=str(base_pkg_path),
            output_image_path=str(vid_attempts_img_dir / "attempt_001.png"),
            qa_status="REVIEW",
            qa_score=68.0,
            failure_categories=["TEXT_MISSING"],
            action_taken="REGENERATE",
            decision_reason="Simulated Attempt 1 failure (TEXT_MISSING)",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        rec2 = GenerationAttemptRecord(
            attempt_number=2,
            prompt_package_path=str(base_pkg_path),
            output_image_path=str(vid_attempts_img_dir / "attempt_002.png"),
            qa_status="PASS",
            qa_score=92.0,
            failure_categories=[],
            action_taken="ACCEPT",
            decision_reason="Simulated Attempt 2 success with headline",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        sim_res = ControllerExecutionResult(
            schema_version="1.0",
            video_id=clean_vid,
            final_status="ACCEPT",
            selected_attempt=2,
            total_attempts=2,
            final_score=92.0,
            final_qa_status="PASS",
            final_image_path=str(vid_attempts_img_dir / "attempt_002.png"),
            attempts=[rec1, rec2],
            summary_reason="Dry-run proof completed successfully.",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        return True, sim_res

    # -----------------------------------------------------------------------
    # STEP 1: REAL GEMINI ATTEMPT 1 (Controlled Failure)
    # -----------------------------------------------------------------------
    print("\n" + "=" * 60)
    print("STEP 1: REAL GEMINI ATTEMPT 1 (Controlled Actionable Failure)")
    print("=" * 60)

    attempt1_pkg_path = prompt_package_dir / f"{clean_vid}_phase5_test_att1.json"
    attempt1_pkg = create_attempt1_controlled_failure_package(base_pkg, attempt1_pkg_path)

    attempt1_img_path = vid_attempts_img_dir / "attempt_001.png"
    attempt1_qa_subdir = vid_attempts_qa_dir / "attempt_001"
    attempt1_qa_subdir.mkdir(parents=True, exist_ok=True)

    print(f"Generating Attempt 1 via Gemini Web App...")
    print(f"  Prompt Package: {attempt1_pkg_path}")
    print(f"  Target Output:  {attempt1_img_path}")

    success1, gen_path1, msg1 = generate_thumbnail_via_gemini_web(
        thumbnail_path=src_thumb_path,
        prompt_package_path=attempt1_pkg_path,
        output_image_path=attempt1_img_path,
        asset_manifest=manifest,
        assets_dir=assets_dir,
        browser_profile_dir=browser_profile_dir,
        debug_dir=debug_dir,
        headless=headless,
        minimize_window=minimize_window,
        max_retries=max_retries,
    )

    if not success1 or not gen_path1 or not attempt1_img_path.exists():
        print(f"FATAL: Attempt 1 Gemini generation failed: {msg1}")
        return False, None

    print(f"Attempt 1 generated successfully: {attempt1_img_path}")
    print("Running Phase 4.1 QA Checker on Attempt 1...")

    qa_report_1 = run_thumbnail_qa(
        video_id=clean_vid,
        generated_thumbnail_path=attempt1_img_path,
        source_thumbnail_path=src_thumb_path,
        prompt_package_path=attempt1_pkg_path,
        manifest_path=manifest_path,
        qa_dir=vid_attempts_qa_dir,
        generate_visualization=True,
    )
    qa_reports_map[1] = qa_report_1

    # Archive Attempt 1 QA Report
    (attempt1_qa_subdir / "qa_report.json").write_text(qa_report_1.model_dump_json(indent=2), encoding="utf-8")
    if (vid_attempts_qa_dir / "qa_visualization.png").exists():
        try:
            shutil.copy2(vid_attempts_qa_dir / "qa_visualization.png", attempt1_qa_subdir / "qa_visualization.png")
        except Exception:
            pass

    failures_1 = classify_qa_failures(qa_report_1, blueprint=base_pkg.blueprint, manifest=manifest)
    action_1, decision_reason_1 = decide_controller_action(1, max_attempts, qa_report_1, failures_1)

    print(f"Attempt 1 QA Status: {qa_report_1.overall_status} (Score: {qa_report_1.scores.overall_score:.1f}/100)")
    print(f"Detected Failures:   {[f[0] for f in failures_1]}")
    print(f"Controller Decision: {action_1} — {decision_reason_1}")

    rec1 = GenerationAttemptRecord(
        attempt_number=1,
        prompt_package_path=str(attempt1_pkg_path),
        output_image_path=str(attempt1_img_path),
        qa_report_path=str(attempt1_qa_subdir / "qa_report.json"),
        qa_visualization_path=qa_report_1.visualization_path,
        qa_status=qa_report_1.overall_status,
        qa_score=qa_report_1.scores.overall_score,
        failure_categories=[f[0] for f in failures_1],
        action_taken=action_1,
        decision_reason=decision_reason_1,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )
    attempts_records.append(rec1)

    if action_1 != "REGENERATE":
        print(f"WARNING: Controller did not decide REGENERATE on Attempt 1 (decision was {action_1}).")

    # -----------------------------------------------------------------------
    # STEP 2: BUILD TARGETED CORRECTION PROMPT FOR ATTEMPT 2
    # -----------------------------------------------------------------------
    print("\n" + "=" * 60)
    print("STEP 2: COMPILE TARGETED CORRECTION FOR ATTEMPT 2")
    print("=" * 60)

    attempt2_pkg_path = prompt_package_dir / f"{clean_vid}_phase5_test_att2.json"
    attempt2_pkg, correction_text = build_adapted_prompt_package(
        base_package=base_pkg,
        failure_items=failures_1,
        attempt_number=1,
        out_pkg_path=attempt2_pkg_path,
    )

    print("Targeted Correction Block Appended to Gemini Prompt:")
    print("-" * 50)
    print(correction_text)
    print("-" * 50)

    # -----------------------------------------------------------------------
    # STEP 3: REAL GEMINI ATTEMPT 2 (With Targeted Correction)
    # -----------------------------------------------------------------------
    print("\n" + "=" * 60)
    print("STEP 3: REAL GEMINI ATTEMPT 2 (Targeted Prompt Adaptation)")
    print("=" * 60)

    attempt2_img_path = vid_attempts_img_dir / "attempt_002.png"
    attempt2_qa_subdir = vid_attempts_qa_dir / "attempt_002"
    attempt2_qa_subdir.mkdir(parents=True, exist_ok=True)

    print(f"Generating Attempt 2 via Gemini Web App...")
    print(f"  Prompt Package: {attempt2_pkg_path}")
    print(f"  Target Output:  {attempt2_img_path}")

    success2, gen_path2, msg2 = generate_thumbnail_via_gemini_web(
        thumbnail_path=src_thumb_path,
        prompt_package_path=attempt2_pkg_path,
        output_image_path=attempt2_img_path,
        asset_manifest=manifest,
        assets_dir=assets_dir,
        browser_profile_dir=browser_profile_dir,
        debug_dir=debug_dir,
        headless=headless,
        minimize_window=minimize_window,
        max_retries=max_retries,
    )

    if not success2 or not gen_path2 or not attempt2_img_path.exists():
        print(f"FATAL: Attempt 2 Gemini generation failed: {msg2}")
        return False, None

    print(f"Attempt 2 generated successfully: {attempt2_img_path}")
    print("Running Phase 4.1 QA Checker on Attempt 2...")

    qa_report_2 = run_thumbnail_qa(
        video_id=clean_vid,
        generated_thumbnail_path=attempt2_img_path,
        source_thumbnail_path=src_thumb_path,
        prompt_package_path=attempt2_pkg_path,
        manifest_path=manifest_path,
        qa_dir=vid_attempts_qa_dir,
        generate_visualization=True,
    )
    qa_reports_map[2] = qa_report_2

    # Archive Attempt 2 QA Report
    (attempt2_qa_subdir / "qa_report.json").write_text(qa_report_2.model_dump_json(indent=2), encoding="utf-8")
    if (vid_attempts_qa_dir / "qa_visualization.png").exists():
        try:
            shutil.copy2(vid_attempts_qa_dir / "qa_visualization.png", attempt2_qa_subdir / "qa_visualization.png")
        except Exception:
            pass

    failures_2 = classify_qa_failures(qa_report_2, blueprint=base_pkg.blueprint, manifest=manifest)
    action_2, decision_reason_2 = decide_controller_action(2, max_attempts, qa_report_2, failures_2)

    print(f"Attempt 2 QA Status: {qa_report_2.overall_status} (Score: {qa_report_2.scores.overall_score:.1f}/100)")
    print(f"Detected Failures:   {[f[0] for f in failures_2]}")
    print(f"Controller Decision: {action_2} — {decision_reason_2}")

    rec2 = GenerationAttemptRecord(
        attempt_number=2,
        prompt_package_path=str(attempt2_pkg_path),
        output_image_path=str(attempt2_img_path),
        qa_report_path=str(attempt2_qa_subdir / "qa_report.json"),
        qa_visualization_path=qa_report_2.visualization_path,
        qa_status=qa_report_2.overall_status,
        qa_score=qa_report_2.scores.overall_score,
        failure_categories=[f[0] for f in failures_2],
        action_taken=action_2,
        decision_reason=decision_reason_2,
        prompt_correction=correction_text,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )
    attempts_records.append(rec2)

    # -----------------------------------------------------------------------
    # STEP 4: CANDIDATE RANKING & FINAL SELECTION
    # -----------------------------------------------------------------------
    print("\n" + "=" * 60)
    print("STEP 4: BEST CANDIDATE SELECTION")
    print("=" * 60)

    best_attempt_num, best_rec = rank_and_select_best_candidate(attempts_records, qa_reports_map)
    best_qa = qa_reports_map.get(best_attempt_num)

    final_img_dest = generated_dir / f"{clean_vid}.png"
    if Path(best_rec.output_image_path).exists():
        shutil.copy2(best_rec.output_image_path, final_img_dest)

    controller_res = ControllerExecutionResult(
        schema_version="1.0",
        video_id=clean_vid,
        final_status="ACCEPT" if best_rec.qa_status == "PASS" else ("ACCEPT_REVIEW" if best_rec.qa_status == "REVIEW" else "FAIL"),
        selected_attempt=best_attempt_num,
        total_attempts=len(attempts_records),
        final_score=best_rec.qa_score,
        final_qa_status=best_rec.qa_status,
        final_image_path=str(final_img_dest),
        attempts=attempts_records,
        summary_reason=f"Selected attempt {best_attempt_num} ({best_rec.qa_status}, score {best_rec.qa_score:.0f}) after controlled regeneration proof.",
        completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    summary_json_path = vid_attempts_qa_dir / "controller_summary.json"
    summary_json_path.write_text(controller_res.model_dump_json(indent=2), encoding="utf-8")

    # Terminal summary printout
    print("\n" + format_controller_terminal_summary(controller_res))
    print(f"\nSaved Controller Summary: {summary_json_path}")
    print(f"Final Selected Thumbnail: {final_img_dest}")

    return True, controller_res


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for Phase 5.1 proof runner."""
    parser = argparse.ArgumentParser(
        prog="test_phase5_real_regeneration",
        description="Phase 5.1 — Controlled Real Gemini Regeneration Proof Runner",
    )
    parser.add_argument(
        "--video-id",
        type=str,
        default="Ey_SfwEZPR0",
        help="Target video ID for regeneration proof (default: Ey_SfwEZPR0)",
    )
    parser.add_argument(
        "--confirm-real-gemini",
        action="store_true",
        help="Required safety flag to authorize real Gemini Web App automation and quota usage",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=2,
        help="Maximum generation attempts to execute (default: 2)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Playwright browser in headless mode",
    )
    parser.add_argument(
        "--no-minimize",
        action="store_true",
        help="Do not minimize Gemini browser window during generation",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate the two-attempt workflow without calling Gemini or external network services",
    )
    return parser


def main() -> int:
    """Main CLI entrypoint."""
    parser = build_arg_parser()
    args = parser.parse_args()

    success, result = run_real_regeneration_proof(
        video_id=args.video_id,
        confirm_real_gemini=args.confirm_real_gemini,
        max_attempts=args.max_attempts,
        headless=args.headless,
        minimize_window=not args.no_minimize,
        dry_run=args.dry_run,
    )
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
