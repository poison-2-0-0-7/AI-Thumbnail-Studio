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

    image_base64 = base64.b64encode(image_bytes).decode("utf-8")

    # --------------------------------------------------------
    # User instruction
    # --------------------------------------------------------

    user_prompt = build_qwen_user_prompt(video_title=VIDEO_TITLE)

    # --------------------------------------------------------
    # Qwen call
    # --------------------------------------------------------

    try:
        response = ollama.chat(
            model=MODEL,
            messages=[
                {
                    "role": "system",
                    "content": BLUEPRINT_SYSTEM_PROMPT,
                },
                {
                    "role": "user",
                    "content": user_prompt,
                    "images": [image_base64],
                },
            ],
            options={
                "num_predict": 2048,
                "temperature": 0.2,
            },
        )

    except Exception as e:
        print("=" * 70)
        print("QWEN ERROR")
        print("=" * 70)
        print()
        print(str(e))
        print()
        return

    # --------------------------------------------------------
    # Extract response content
    # --------------------------------------------------------

    content = ""
    try:
        content = response["message"]["content"]
    except Exception:
        pass

    if not content:
        try:
            content = response.message.content
        except Exception:
            pass

    if not content or not content.strip():
        print("=" * 70)
        print("[NO FINAL CONTENT RETURNED]")
        print("=" * 70)
        print()
        print("Raw response:")
        print(response)
        return

    # --------------------------------------------------------
    # Validate and Parse Blueprint
    # --------------------------------------------------------

    is_valid, blueprint, err = extract_redesign_blueprint(content)

    print("=" * 70)
    print("QWEN REDESIGN BLUEPRINT RESULT")
    print("=" * 70)
    print()

    if is_valid and blueprint is not None:
        print("VALID BLUEPRINT EXTRACTED SUCCESSFULLY:")
        print(json.dumps(blueprint.model_dump(), indent=2))
        print("\n" + "=" * 70)
        print("STRUCTURED BLUEPRINT GEMINI PROMPT:")
        print("=" * 70)
        print(blueprint.gemini_prompt)

        print("\n" + "=" * 70)
        print("COMPILED AUTHORITATIVE GEMINI PROMPT (compile_gemini_prompt_from_blueprint):")
        print("=" * 70)
        compiled_prompt = compile_gemini_prompt_from_blueprint(blueprint)
        print(compiled_prompt)
    else:
        print(f"FAILED TO EXTRACT VALID BLUEPRINT: {err}")
        print("RAW CONTENT:")
        print(content)

    print()
    print("=" * 70)
    print("END")
    print("=" * 70)
    print()


if __name__ == "__main__":
    main()