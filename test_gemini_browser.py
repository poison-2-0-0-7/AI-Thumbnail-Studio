"""
test_gemini_browser.py
======================

Standalone Proof-of-Concept CLI Runner for Gemini Web App Thumbnail Generation.
Takes a downloaded original thumbnail and its Qwen-generated Gemini prompt package,
then automates the Gemini Web Application (https://gemini.google.com) to produce
the final redesign thumbnail.

Usage:
    python test_gemini_browser.py
    python test_gemini_browser.py --video-id Ey_SfwEZPR0
    python test_gemini_browser.py --headless
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_THUMBNAIL_DIR,
    GEMINI_MAX_RETRIES,
)
from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="test_gemini_browser",
        description="Standalone POC for Gemini Web App Image Generation Automation",
    )
    parser.add_argument(
        "--video-id",
        type=str,
        default="Ey_SfwEZPR0",
        help="Target video ID fixture to test (default: Ey_SfwEZPR0)",
    )
    parser.add_argument(
        "--thumbnail-path",
        type=str,
        default=None,
        help="Path to source thumbnail image (default: data/thumbnails/<video_id>.jpg)",
    )
    parser.add_argument(
        "--prompt-package",
        type=str,
        default=None,
        help="Path to prompt package JSON (default: data/prompt_packages/<video_id>.json)",
    )
    parser.add_argument(
        "--output-path",
        type=str,
        default=None,
        help="Destination path for generated image (default: data/generated_thumbnails/<video_id>.png)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser in headless mode (use with caution if authentication is required)",
    )
    parser.add_argument(
        "--login-timeout",
        type=float,
        default=300.0,
        help="Seconds to wait for manual Google login (default: 300)",
    )
    parser.add_argument(
        "--generation-timeout",
        type=float,
        default=240.0,
        help="Seconds to wait for image generation (default: 240)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=GEMINI_MAX_RETRIES,
        help=f"Maximum automatic retry attempts on generation failure (default: {GEMINI_MAX_RETRIES})",
    )
    parser.add_argument(
        "--no-minimize",
        action="store_true",
        help="Do not minimize Gemini browser window",
    )
    return parser


def main(args: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = build_parser()
    parsed_args = parser.parse_args(args)

    vid = parsed_args.video_id.strip()

    thumb_path = (
        Path(parsed_args.thumbnail_path)
        if parsed_args.thumbnail_path
        else DEFAULT_THUMBNAIL_DIR / f"{vid}.jpg"
    )

    prompt_pkg_path = (
        Path(parsed_args.prompt_package)
        if parsed_args.prompt_package
        else DEFAULT_PROMPT_PACKAGE_DIR / f"{vid}.json"
    )

    out_path = (
        Path(parsed_args.output_path)
        if parsed_args.output_path
        else DEFAULT_GENERATED_THUMBNAIL_DIR / f"{vid}.png"
    )

    minimize_window = not parsed_args.no_minimize

    print()
    print("=" * 70)
    print("GEMINI WEB APP AUTOMATION — PROOF OF CONCEPT")
    print("=" * 70)
    print(f"Target Video ID : {vid}")
    print(f"Source Thumbnail: {thumb_path}")
    print(f"Prompt Package  : {prompt_pkg_path}")
    print(f"Output Target   : {out_path}")
    print(f"Browser Profile : {DEFAULT_BROWSER_PROFILE_DIR}")
    print(f"Headless Mode   : {parsed_args.headless}")
    print(f"Minimize Window : {minimize_window}")
    print("=" * 70)
    print()

    if not thumb_path.exists():
        print(f"ERROR: Source thumbnail not found at: {thumb_path}")
        return 1

    if not prompt_pkg_path.exists():
        print(f"ERROR: Prompt package JSON not found at: {prompt_pkg_path}")
        return 1

    t_start = time.perf_counter()

    success, saved_image, status_msg = generate_thumbnail_via_gemini_web(
        thumbnail_path=thumb_path,
        prompt_package_path=prompt_pkg_path,
        output_image_path=out_path,
        headless=parsed_args.headless,
        minimize_window=minimize_window,
        login_timeout_seconds=parsed_args.login_timeout,
        generation_timeout_seconds=parsed_args.generation_timeout,
        max_retries=parsed_args.max_retries,
    )

    elapsed = time.perf_counter() - t_start

    print()
    print("=" * 70)
    if success and saved_image:
        print("GEMINI GENERATION COMPLETE — SUCCESS")
        print(f"Generated Image: {saved_image}")
        print(f"Status Details : {status_msg}")
        print(f"Elapsed Time   : {elapsed:.2f}s")
        print("=" * 70)
        return 0
    else:
        print("GEMINI GENERATION FAILED")
        print(f"Reason: {status_msg}")
        print(f"Elapsed Time: {elapsed:.2f}s")
        print("=" * 70)
        return 1


if __name__ == "__main__":
    sys.exit(main())
