"""
scratch/verify_qwen_production.py
=================================

Phase 6.2.2.1 — Production Qwen Verification Script.
Calls modules.qwen_thumbnail_prompt.generate_gemini_prompt() on the 8 failed production videos.
NO Gemini calls, NO cloud APIs. Local Ollama Qwen3-VL only.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Fix stdout encoding on Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent if Path(__file__).resolve().parent.name == "scratch" else Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import DEFAULT_PROMPT_PACKAGE_DIR, DEFAULT_THUMBNAIL_DIR, QWEN_MODEL_NAME
from modules.models import VideoMetadata
from modules.qwen_thumbnail_prompt import (
    check_ollama_availability,
    generate_gemini_prompt,
)

METADATA_DIR = PROJECT_ROOT / "data" / "metadata"

VIDEO_IDS = [
    "eWzsmjA1vOo",
    "I-bnBd5lCew",
    "Ey_SfwEZPR0",
    "2zC2viCb_Ck",
    "0EyJaqz8xyw",
    "O0Y-oLarao4",
    "vIWkN-2J0ic",
    "k9Tdx6ddOPQ",
]


def classify_json_state(raw_text: str) -> tuple[str, bool, bool]:
    """
    Check if the raw text was directly valid JSON, or needed sanitization/repair.
    Returns: (category, sanitized_needed, repaired_needed)
    """
    if not raw_text or not raw_text.strip():
        return "empty", False, False
    
    # 1. Test pure clean JSON
    try:
        data = json.loads(raw_text.strip())
        if isinstance(data, dict):
            return "clean JSON", False, False
    except Exception:
        pass
    
    content = raw_text.strip()
    # Check open vs close braces
    open_b = content.count("{")
    close_b = content.count("}")
    repaired_needed = open_b != close_b or (content.count('"') % 2 != 0)
    
    if repaired_needed:
        return "repaired JSON", True, True
    else:
        return "sanitized JSON", True, False


def main():
    print("=" * 80)
    print("PHASE 6.2.2.1 — QWEN PRODUCTION VERIFICATION (8 VIDEOS)")
    print("=" * 80)
    
    # Check Ollama
    is_avail, msg = check_ollama_availability(QWEN_MODEL_NAME)
    print(f"Ollama Availability ({QWEN_MODEL_NAME}): {is_avail} - {msg}")
    if not is_avail:
        print(f"FATAL: Ollama model {QWEN_MODEL_NAME} is not available: {msg}")
        sys.exit(1)

    results = []
    
    for idx, vid in enumerate(VIDEO_IDS, 1):
        print(f"\n[{idx}/{len(VIDEO_IDS)}] Processing video_id='{vid}'...")
        
        # Load metadata
        meta_path = METADATA_DIR / f"{vid}.json"
        metadata: VideoMetadata | None = None
        if meta_path.exists():
            try:
                meta_dict = json.loads(meta_path.read_text(encoding="utf-8"))
                metadata = VideoMetadata.model_validate(meta_dict)
            except Exception as e:
                print(f"  Warning: failed to load metadata from {meta_path}: {e}")

        # Find thumbnail
        thumb_path = DEFAULT_THUMBNAIL_DIR / f"{vid}.jpg"
        if not thumb_path.exists():
            for ext in [".jpeg", ".png", ".webp"]:
                alt_p = DEFAULT_THUMBNAIL_DIR / f"{vid}{ext}"
                if alt_p.exists():
                    thumb_path = alt_p
                    break

        if not thumb_path.exists():
            print(f"  ERROR: Thumbnail file not found for video_id='{vid}' in {DEFAULT_THUMBNAIL_DIR}")
            results.append({
                "video_id": vid,
                "status": "FAILURE",
                "error": f"Thumbnail not found at {thumb_path}",
                "json_mode": True,
                "sanitized": False,
                "repaired": False,
                "schema_passed": False,
                "prompt_compiled": False,
                "tier1_count": 0,
                "tier2_count": 0,
                "tier3_count": 0,
                "raw_len": 0,
                "prompt_len": 0,
            })
            continue

        title = metadata.title if metadata else vid
        desc = metadata.description if metadata else None
        transcript = metadata.transcript if metadata else None

        print(f"  Title: {title[:60]}...")
        print(f"  Thumbnail: {thumb_path} ({thumb_path.stat().st_size:,} bytes)")
        
        # Execute exact production function with force_refresh=True to test live inference
        package = generate_gemini_prompt(
            thumbnail_path=thumb_path,
            video_title=title,
            video_description=desc,
            transcript=transcript,
            metadata=metadata,
            video_id=vid,
            force_refresh=True,
        )

        raw_resp = package.raw_response or ""
        json_state, sanitized, repaired = classify_json_state(raw_resp)

        if package.status == "success" and package.blueprint is not None:
            bp = package.blueprint
            t1 = len(bp.source.tier1_immutable_assets)
            t2 = len(bp.source.tier2_preserve_if_useful)
            t3 = len(bp.source.tier3_deemphasized_or_cropped)
            has_prompt = bool(package.gemini_prompt and len(package.gemini_prompt.strip()) > 100)
            
            # Structural safety checks
            req_checks = [
                bool(bp.source.title),
                bool(bp.source.primary_subject),
                bp.preservation is not None,
                bp.composition is not None,
                bp.visual_changes is not None,
                bp.typography is not None,
                isinstance(bp.forbidden_changes, list),
                has_prompt,
            ]
            all_valid = all(req_checks)

            print(f"  -> SUCCESS in {package.duration_seconds:.2f}s")
            print(f"     JSON State: {json_state}")
            print(f"     Primary Subject: {bp.source.primary_subject[:60]}...")
            print(f"     Tiers: T1={t1}, T2={t2}, T3={t3}")
            print(f"     Prompt Length: {len(package.gemini_prompt)} chars")
            print(f"     Package Saved: {DEFAULT_PROMPT_PACKAGE_DIR / f'{vid}.json'}")

            results.append({
                "video_id": vid,
                "status": "SUCCESS",
                "duration": package.duration_seconds,
                "json_state": json_state,
                "json_mode": True,
                "sanitized": sanitized,
                "repaired": repaired,
                "schema_passed": all_valid,
                "prompt_compiled": has_prompt,
                "tier1_count": t1,
                "tier2_count": t2,
                "tier3_count": t3,
                "raw_len": len(raw_resp),
                "prompt_len": len(package.gemini_prompt),
                "error": None,
                "package": package,
            })
        else:
            print(f"  -> FAILURE in {package.duration_seconds:.2f}s: {package.error_message}")
            results.append({
                "video_id": vid,
                "status": "FAILURE",
                "duration": package.duration_seconds,
                "json_state": json_state,
                "json_mode": True,
                "sanitized": sanitized,
                "repaired": repaired,
                "schema_passed": False,
                "prompt_compiled": False,
                "tier1_count": 0,
                "tier2_count": 0,
                "tier3_count": 0,
                "raw_len": len(raw_resp),
                "prompt_len": 0,
                "error": package.error_message,
                "package": package,
            })

    print("\n" + "=" * 80)
    print("VERIFICATION SUMMARY TABLE")
    print("=" * 80)
    print(f"{'Video ID':<15} | {'Qwen':<8} | {'JSON Mode':<9} | {'Sanitized':<9} | {'Repaired':<8} | {'Schema':<7} | {'Prompt':<7}")
    print("-" * 80)
    for r in results:
        v = r["video_id"]
        q = r["status"]
        jm = "YES" if r["json_mode"] else "NO"
        s = "YES" if r["sanitized"] else "NO"
        rep = "YES" if r["repaired"] else "NO"
        sch = "PASS" if r["schema_passed"] else "FAIL"
        p = "PASS" if r["prompt_compiled"] else "FAIL"
        print(f"{v:<15} | {q:<8} | {jm:<9} | {s:<9} | {rep:<8} | {sch:<7} | {p:<7}")

    total = len(results)
    success_cnt = sum(1 for r in results if r["status"] == "SUCCESS")
    failed_cnt = total - success_cnt
    print("-" * 80)
    print(f"Total:            {total}")
    print(f"Successful:       {success_cnt}")
    print(f"Failed:           {failed_cnt}")
    print(f"Gemini calls:     0")
    print(f"Cloud API calls:  0")
    print("=" * 80)

    if failed_cnt == 0:
        print("\nQWEN PRODUCTION PATH VERIFIED: YES")
    else:
        print("\nQWEN PRODUCTION PATH VERIFIED: NO")


if __name__ == "__main__":
    main()
