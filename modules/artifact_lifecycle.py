"""
artifact_lifecycle.py
=====================

Creator Artifact Lifecycle & Project Hygiene Service.

Responsibility:
---------------
Provides safe, deterministic, atomic cleanup of creator-specific temporary runtime artifacts
AFTER successful outreach pipeline execution (Titan draft creation + post-append verification + CSV removal).

Safety & Integrity Principles:
------------------------------
1. Strict Video ID Scoping: Deletes ONLY files and directories tied directly to video_id.
2. Deliverables Protection: PRESERVES the three final visual deliverables:
   - Redesigned thumbnail (`data/generated_thumbnails/{video_id}.png`)
   - Before/After comparison image (`data/qa/{video_id}/{video_id}_before_after.png`)
   - YouTube homepage mockup (`data/qa/{video_id}/{video_id}_youtube_mockup.png`)
3. Audit Trail Protection: PRESERVES `data/qa/{video_id}/email_draft_result.json`.
4. Failure Safety: Cleanup is NEVER invoked on pipeline, verification, or CSV failures.
5. Idempotent: Running cleanup multiple times is safe and produces identical state.
6. Dry-Run Support: Allows inspecting proposed deletions without altering disk state.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Union

from loguru import logger

from modules.config import PROJECT_ROOT


def _validate_video_id(video_id: str) -> str:
    """Validate video_id string for path safety."""
    if not video_id or not isinstance(video_id, str):
        raise ValueError("video_id must be a non-empty string")
    clean_id = video_id.strip()
    if not clean_id:
        raise ValueError("video_id must not be whitespace")
    if "/" in clean_id or "\\" in clean_id or ".." in clean_id:
        raise ValueError(f"Invalid video_id path traversal pattern: '{video_id}'")
    return clean_id


def resolve_creator_artifact_manifest(
    video_id: str,
    project_root: Optional[Union[str, Path]] = None,
) -> Dict[str, List[Path]]:
    """
    Resolve all known disk paths associated with video_id into PRESERVED vs TEMPORARY categories.

    Returns:
        Dict with keys "preserved" (list of Path objects) and "temporary" (list of Path objects).
    """
    clean_vid = _validate_video_id(video_id)
    root = Path(project_root).resolve() if project_root else PROJECT_ROOT

    preserved: List[Path] = []
    temporary: List[Path] = []

    # -----------------------------------------------------------------------
    # 1. PRESERVED DELIVERABLES & AUDIT ARTIFACTS
    # -----------------------------------------------------------------------
    # Redesigned Thumbnail deliverable
    gen_thumb_dir = root / "data" / "generated_thumbnails"
    if gen_thumb_dir.exists():
        for ext in [".png", ".jpg", ".jpeg"]:
            cand = gen_thumb_dir / f"{clean_vid}{ext}"
            if cand.exists():
                preserved.append(cand)
                break

    # Before/After comparison image deliverable
    qa_dir = root / "data" / "qa" / clean_vid
    if qa_dir.exists():
        ba_cand = qa_dir / f"{clean_vid}_before_after.png"
        if ba_cand.exists():
            preserved.append(ba_cand)

        yt_cand = qa_dir / f"{clean_vid}_youtube_mockup.png"
        if yt_cand.exists():
            preserved.append(yt_cand)

        email_audit_cand = qa_dir / "email_draft_result.json"
        if email_audit_cand.exists():
            preserved.append(email_audit_cand)

    # -----------------------------------------------------------------------
    # 2. TEMPORARY ARTIFACT DIRECTORIES & FILES
    # -----------------------------------------------------------------------
    # Single-file temporary artifacts
    file_locs = [
        ("data/thumbnails", [f"{clean_vid}.jpg", f"{clean_vid}.png", f"{clean_vid}.jpeg"]),
        ("data/videos", [f"{clean_vid}.mp4", f"{clean_vid}.mkv", f"{clean_vid}.webm"]),
        ("data/transcripts", [f"{clean_vid}.json", f"{clean_vid}.txt"]),
        ("data/metadata", [f"{clean_vid}.json"]),
        ("data/analysis", [f"{clean_vid}.json"]),
        ("data/redesign_strategies", [f"{clean_vid}.json"]),
    ]

    for rel_dir, filenames in file_locs:
        target_dir = root / rel_dir
        if target_dir.exists():
            for fname in filenames:
                cand = target_dir / fname
                if cand.exists() and cand.is_file():
                    temporary.append(cand)

    # Temporary candidate directories
    dir_locs = [
        "data/extracted_assets",
        "data/compositions",
        "data/prompt_packages",
        "data/gemini_automation_debug",
        "data/prospect_qa",
    ]

    for rel_dir in dir_locs:
        cand_dir = root / rel_dir / clean_vid
        if cand_dir.exists() and cand_dir.is_dir():
            temporary.append(cand_dir)

    # Selective cleanup inside data/qa/{video_id}
    if qa_dir.exists() and qa_dir.is_dir():
        preserved_set = {p.resolve() for p in preserved}
        for item in qa_dir.iterdir():
            if item.resolve() in preserved_set:
                continue
            temporary.append(item)

    return {
        "preserved": preserved,
        "temporary": temporary,
    }


def cleanup_creator_artifacts(
    video_id: str,
    dry_run: bool = False,
    project_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Safely delete temporary runtime artifacts for a successfully processed creator while
    preserving final visual deliverables (Redesigned thumbnail, Before/After image, YouTube mockup)
    and email audit artifacts.

    Args:
        video_id: Unique YouTube video ID.
        dry_run: If True, simulates cleanup without removing files.
        project_root: Optional project root path override.

    Returns:
        Dict detailing cleanup status, deleted paths, and preserved paths.
    """
    clean_vid = _validate_video_id(video_id)
    root = Path(project_root).resolve() if project_root else PROJECT_ROOT

    logger.info(f"[ARTIFACT_LIFECYCLE] CLEANUP_STARTED video_id={clean_vid} dry_run={dry_run}")

    manifest = resolve_creator_artifact_manifest(clean_vid, project_root=root)
    preserved_paths = manifest["preserved"]
    temporary_paths = manifest["temporary"]

    # Log preserved artifacts
    for p in preserved_paths:
        art_type = p.name
        logger.info(f"[ARTIFACT_LIFECYCLE] PRESERVED video_id={clean_vid} artifact={art_type} path={p}")

    deleted_str_paths: List[str] = []
    preserved_str_paths: List[str] = [str(p) for p in preserved_paths]

    if dry_run:
        would_delete_str_paths = [str(p) for p in temporary_paths]
        logger.info(
            f"[ARTIFACT_LIFECYCLE] DRY_RUN_SUMMARY video_id={clean_vid} "
            f"would_delete={len(would_delete_str_paths)} would_preserve={len(preserved_str_paths)}"
        )
        return {
            "video_id": clean_vid,
            "dry_run": True,
            "status": "COMPLETED",
            "deleted_paths": [],
            "preserved_paths": preserved_str_paths,
            "would_delete_paths": would_delete_str_paths,
            "would_preserve_paths": preserved_str_paths,
        }

    # Perform actual safe deletions
    deletion_count = 0
    for p in temporary_paths:
        if not p.exists():
            continue
        try:
            if p.is_dir():
                shutil.rmtree(p)
                logger.info(f"[ARTIFACT_LIFECYCLE] DELETED video_id={clean_vid} artifact=dir path={p}")
            else:
                p.unlink()
                logger.info(f"[ARTIFACT_LIFECYCLE] DELETED video_id={clean_vid} artifact=file path={p}")
            deleted_str_paths.append(str(p))
            deletion_count += 1
        except Exception as exc:
            logger.error(f"[ARTIFACT_LIFECYCLE] CLEANUP_FAILED video_id={clean_vid} path={p} error={exc}")

    # Remove empty qa_dir if it only contained temporary files and no preserved deliverables
    qa_dir = root / "data" / "qa" / clean_vid
    if qa_dir.exists() and qa_dir.is_dir():
        remaining = list(qa_dir.iterdir())
        if not remaining:
            try:
                qa_dir.rmdir()
                logger.info(f"[ARTIFACT_LIFECYCLE] DELETED video_id={clean_vid} artifact=empty_qa_dir path={qa_dir}")
            except Exception:
                pass

    logger.info(
        f"[ARTIFACT_LIFECYCLE] CLEANUP_COMPLETED video_id={clean_vid} "
        f"deleted_count={deletion_count} preserved_count={len(preserved_str_paths)}"
    )

    return {
        "video_id": clean_vid,
        "dry_run": False,
        "status": "COMPLETED",
        "deleted_paths": deleted_str_paths,
        "preserved_paths": preserved_str_paths,
        "would_delete_paths": [],
        "would_preserve_paths": preserved_str_paths,
    }
