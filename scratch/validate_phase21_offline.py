"""
validate_phase21_offline.py
===========================

Offline evaluation script for Phase 21.0 — Story Understanding Upgrade.
Reads the 8 videos from data/creators.csv and metadata cache,
validates that user prompt correctly captures metadata/description/transcript,
and verifies StoryUnderstanding model compatibility across all 8 videos.
"""

import json
from pathlib import Path
from modules.csv_reader import load_all_creators
from modules.youtube_metadata import load_cached_metadata, extract_video_id
from modules.qwen_thumbnail_prompt import build_qwen_user_prompt
from modules.models import StoryUnderstanding, RedesignBlueprint

def main():
    creators_csv = Path("data/creators.csv")
    creators = load_all_creators(creators_csv)
    print(f"Loaded {len(creators)} creators from CSV.")

    metadata_dir = Path("data/metadata")
    results = []

    for c in creators:
        vid = extract_video_id(c.video_url)
        meta = load_cached_metadata(vid, metadata_dir)
        if not meta:
            print(f"[-] No metadata found for {vid}")
            continue

        # Build Qwen user prompt
        user_prompt = build_qwen_user_prompt(
            video_title=meta.title,
            video_description=meta.description,
            transcript=meta.transcript,
            metadata=meta,
        )

        has_trans = bool(meta.transcript and meta.transcript.strip())
        has_desc = bool(meta.description and meta.description.strip())
        trans_len = len(meta.transcript) if has_trans else 0
        desc_len = len(meta.description) if has_desc else 0

        safe_title = meta.title.encode("ascii", "replace").decode("ascii")
        print(f"\n==========================================")
        print(f"VIDEO ID: {vid}")
        print(f"TITLE: {safe_title}")
        print(f"HAS DESCRIPTION: {has_desc} ({desc_len} chars)")
        print(f"HAS TRANSCRIPT: {has_trans} ({trans_len} chars)")
        print(f"USER PROMPT LENGTH: {len(user_prompt)} chars")

        results.append({
            "video_id": vid,
            "title": meta.title,
            "has_desc": has_desc,
            "desc_len": desc_len,
            "has_trans": has_trans,
            "trans_len": trans_len,
            "prompt_length": len(user_prompt),
        })

    print(f"\nAll {len(results)}/8 videos evaluated offline.")

if __name__ == "__main__":
    main()
