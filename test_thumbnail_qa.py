"""
test_thumbnail_qa.py
====================

Standalone CLI Runner for Post-Generation Thumbnail Quality & Source-Fidelity Analysis (Phase 4).

Usage:
    python test_thumbnail_qa.py
    python test_thumbnail_qa.py --video-id Ey_SfwEZPR0
    python test_thumbnail_qa.py --no-vis
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from modules.config import (
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
)
from modules.thumbnail_qa_checker import (
    format_human_readable_report,
    run_thumbnail_qa,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="test_thumbnail_qa",
        description="Phase 4 — Post-Generation Thumbnail Quality & Fidelity QA Analysis",
    )
    parser.add_argument(
        "--video-id",
        type=str,
        default="Ey_SfwEZPR0",
        help="Target video ID fixture to test (default: Ey_SfwEZPR0)",
    )
    parser.add_argument(
        "--generated-path",
        type=str,
        default=None,
        help="Path to generated thumbnail image (default: data/generated_thumbnails/<video_id>.png)",
    )
    parser.add_argument(
        "--source-path",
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
        "--manifest-path",
        type=str,
        default=None,
        help="Path to asset manifest JSON (default: data/extracted_assets/<video_id>/manifest.json)",
    )
    parser.add_argument(
        "--qa-dir",
        type=str,
        default=None,
        help="Output directory for QA reports (default: data/qa)",
    )
    parser.add_argument(
        "--no-vis",
        action="store_true",
        help="Disable generating QA debug visualization image",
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
    gen_path = Path(parsed_args.generated_path) if parsed_args.generated_path else DEFAULT_GENERATED_THUMBNAIL_DIR / f"{vid}.png"
    src_path = Path(parsed_args.source_path) if parsed_args.source_path else DEFAULT_THUMBNAIL_DIR / f"{vid}.jpg"
    pkg_path = Path(parsed_args.prompt_package) if parsed_args.prompt_package else DEFAULT_PROMPT_PACKAGE_DIR / f"{vid}.json"
    man_path = Path(parsed_args.manifest_path) if parsed_args.manifest_path else DEFAULT_EXTRACTED_ASSETS_DIR / vid / "manifest.json"
    qa_dir = Path(parsed_args.qa_dir) if parsed_args.qa_dir else DEFAULT_QA_DIR

    report = run_thumbnail_qa(
        video_id=vid,
        generated_thumbnail_path=gen_path,
        source_thumbnail_path=src_path,
        prompt_package_path=pkg_path,
        manifest_path=man_path,
        qa_dir=qa_dir,
        generate_visualization=not parsed_args.no_vis,
    )

    print(format_human_readable_report(report))
    return 0 if report.overall_status in ("PASS", "REVIEW") else 1


if __name__ == "__main__":
    sys.exit(main())
