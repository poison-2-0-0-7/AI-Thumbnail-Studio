"""
test_qwen_vision.py
===================

Standalone test script for Qwen3-VL structured thumbnail redesign blueprint generation.
Validates live inference against local Ollama server and prints structured JSON output.
"""

import base64
import json
import sys
from pathlib import Path
import ollama

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from modules.qwen_thumbnail_prompt import (
    BLUEPRINT_SYSTEM_PROMPT,
    build_qwen_user_prompt,
    compile_gemini_prompt_from_blueprint,
    extract_redesign_blueprint,
)


# ============================================================
# CONFIGURATION
# ============================================================

MODEL = "qwen3-vl:8b-instruct"

PROJECT_ROOT = Path(__file__).resolve().parent

THUMBNAIL_DIR = PROJECT_ROOT / "data" / "thumbnails"

VIDEO_TITLE = "Bike license trial nepal"


# ============================================================
# FIND THUMBNAIL
# ============================================================

def find_thumbnail():
    preferred = [
        THUMBNAIL_DIR / "Ey_SfwEZPR0.jpg",
        THUMBNAIL_DIR / "Ey_SfwEZPR0.jpeg",
        THUMBNAIL_DIR / "Ey_SfwEZPR0.png",
    ]

    for path in preferred:
        if path.exists():
            return path

    matches = list(THUMBNAIL_DIR.rglob("*SfwEZPR0*"))

    for path in matches:
        if path.is_file():
            return path

    extensions = {".jpg", ".jpeg", ".png", ".webp"}

    images = [
        p for p in THUMBNAIL_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in extensions
    ]

    if images:
        return images[0]

    return None


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 70)
    print("QWEN PHASE 1 → STRUCTURED THUMBNAIL REDESIGN BLUEPRINT")
    print("=" * 70)
    print()

    thumbnail_path = find_thumbnail()

    if thumbnail_path is None:
        print("ERROR: No thumbnail found.")
        print(f"Checked directory: {THUMBNAIL_DIR}")
        return

    print(f"Image found: {thumbnail_path}")

    image_size = thumbnail_path.stat().st_size

    print(f"Image size: {image_size:,} bytes")
    print(f"Sending thumbnail + title to {MODEL}...")
    print()

    # --------------------------------------------------------
    # Load image
    # --------------------------------------------------------

    with open(thumbnail_path, "rb") as f:
        image_bytes = f.read()

    from modules.qwen_thumbnail_prompt import generate_gemini_prompt

    print("Running generate_gemini_prompt on Ey_SfwEZPR0...")
    pkg = generate_gemini_prompt(
        video_id="Ey_SfwEZPR0",
        video_title="Bike license trial nepal | trial 8 test | bike trial pass kasari garne | motorcycle trial tips",
        thumbnail_path=thumbnail_path,
        package_dir=PROJECT_ROOT / "data" / "prompt_packages",
        force_refresh=True,
    )

    print("=" * 70)
    print("QWEN REDESIGN BLUEPRINT RESULT")
    print("=" * 70)
    print()

    if pkg and pkg.blueprint:
        bp = pkg.blueprint
        print("VALID BLUEPRINT EXTRACTED SUCCESSFULLY:")
        print(json.dumps(bp.model_dump(), indent=2))
        print("\n" + "=" * 70)
        print(f"Hero BBox        : {bp.composition.hero_bbox}")
        print(f"Hero Asset IDs   : {bp.composition.hero_asset_ids}")
        print("=" * 70)
        print("COMPILED AUTHORITATIVE GEMINI PROMPT:")
        print("=" * 70)
        compiled_prompt = compile_gemini_prompt_from_blueprint(bp, pre_composed=True)
        print(compiled_prompt)
    else:
        print("FAILED TO GENERATE PROMPT PACKAGE")

    print()
    print("=" * 70)
    print("END")
    print("=" * 70)
    print()


if __name__ == "__main__":
    main()