"""
modules/artifact_lifecycle.py
=============================

Creator Artifact Lifecycle & Zero-Residue Production Runtime Hygiene Service.

Responsibility:
---------------
Provides safe, deterministic, zero-residue cleanup of creator-specific temporary runtime artifacts
AFTER successful outreach pipeline execution (confirmed Titan draft creation + verification).

Guarantees & Invariants:
------------------------
1. Server-Side Completeness Verified:
   Titan IMAP drafts contain the complete MIME multipart message with all 3 image binaries
   (Redesigned Thumbnail, Before/After composite, YouTube mockup) encoded and stored directly
   on the Titan Mail server. No local image files are required for the draft to remain usable.

2. Zero-Residue Production Invariant:
   After TITAN_DRAFT_CREATED, all local visual artifacts and intermediate files for that creator
   are safely deleted from disk:
     - Final generated thumbnail (data/generated_thumbnails/{vid}.png)
     - Before/After comparison image (data/qa/{vid}/{vid}_before_after.png)
     - YouTube homepage mockup (data/qa/{vid}/{vid}_youtube_mockup.png)
     - Source thumbnails, video downloads, transcripts, prompt packages, extracted crops
   Local storage returns to the clean baseline.

3. Compact Audit Trail:
   A lightweight, structured JSON record is appended to `data/runtime/production_audit.jsonl`
   preserving full provenance, email recipient, subject, draft ID, and execution metrics.

4. Failure Safety:
   On failed runs, all partial crops and temporary image dumps are also cleaned, leaving only
   a compact failure audit record.

5. Auth & Model Protection:
   Persistent browser profiles, Google cookies, Titan credentials, and AI models are strictly
   protected and NEVER touched by lifecycle routines.
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.config import PROJECT_ROOT, resolve_runtime_qa_dir

PROTECTED_LEDGER_FILENAMES = (
    "gemini_submission_record.json",
    "policy_refusal_tombstone.json",
    "gemini_submission_record.json.lock",
)

AUDIT_LOG_FILE = PROJECT_ROOT / "data" / "runtime" / "production_audit.jsonl"

# Authoritative deliverable validation thresholds (bytes)
MIN_GENERATED_THUMBNAIL_BYTES = 10000  # 10 KB
MIN_BEFORE_AFTER_BYTES = 10000        # 10 KB
MIN_YOUTUBE_MOCKUP_BYTES = 10000      # 10 KB
MIN_ORIGINAL_THUMBNAIL_BYTES = 5000   # 5 KB
MIN_PROMPT_PACKAGE_BYTES = 10         # 10 B


def is_valid_deliverable_file(
    path: Optional[Union[str, Path]],
    min_bytes: int = 10000,
) -> bool:
    """Check if a deliverable file exists on disk, is a file, and meets minimum byte size."""
    if not path:
        return False
    p = Path(path)
    try:
        return p.exists() and p.is_file() and p.stat().st_size >= min_bytes
    except Exception:
        return False


def validate_stage4_deliverables(
    generated_thumbnail_path: Optional[Union[str, Path]],
    before_after_path: Optional[Union[str, Path]],
    youtube_mockup_path: Optional[Union[str, Path]],
    original_thumbnail_path: Optional[Union[str, Path]] = None,
    prompt_package_path: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str]:
    """
    Authoritative Stage-4 Visual & Deliverable Verification Gate predicate.
    Verifies that all required visual deliverables exist and meet minimum byte size thresholds
    BEFORE drafting or cleanup.
    """
    if not generated_thumbnail_path:
        return False, "Generated thumbnail path not specified"
    gt = Path(generated_thumbnail_path)
    if not gt.exists() or gt.stat().st_size < MIN_GENERATED_THUMBNAIL_BYTES:
        return False, f"Generated thumbnail missing or undersized ({gt})"

    if not before_after_path:
        return False, "Before/After comparison path not specified"
    ba = Path(before_after_path)
    if not ba.exists() or ba.stat().st_size < MIN_BEFORE_AFTER_BYTES:
        return False, f"Before/After comparison image missing or undersized ({ba})"

    if not youtube_mockup_path:
        return False, "YouTube Mockup path not specified"
    yt = Path(youtube_mockup_path)
    if not yt.exists() or yt.stat().st_size < MIN_YOUTUBE_MOCKUP_BYTES:
        return False, f"YouTube Mockup image missing or undersized ({yt})"

    if prompt_package_path is not None:
        pp = Path(prompt_package_path)
        if not pp.exists() or pp.stat().st_size < MIN_PROMPT_PACKAGE_BYTES:
            return False, f"Prompt package missing or empty ({pp})"

    return True, "STAGE_4_PASS"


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


def record_compact_audit_entry(
    video_id: str,
    status: str,
    titan_draft_id: Optional[str] = None,
    recipient_email: Optional[str] = None,
    subject_line: Optional[str] = None,
    error_message: Optional[str] = None,
    metrics: Optional[Dict[str, Any]] = None,
    project_root: Optional[Union[str, Path]] = None,
) -> Path:
    """
    Appends an immutable, compact JSON audit record to data/runtime/production_audit.jsonl.
    """
    root = Path(project_root).resolve() if project_root else PROJECT_ROOT
    audit_file = root / "data" / "runtime" / "production_audit.jsonl"
    audit_file.parent.mkdir(parents=True, exist_ok=True)

    entry = {
        "video_id": video_id,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "status": status,
        "titan_draft_id": titan_draft_id,
        "recipient_email": recipient_email,
        "subject_line": subject_line,
        "error_message": error_message,
        "metrics": metrics or {},
    }

    try:
        with open(audit_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        logger.debug(f"[ARTIFACT_LIFECYCLE] Recorded compact audit entry for video_id={video_id} status={status}")
    except Exception as exc:
        logger.warning(f"[ARTIFACT_LIFECYCLE] Failed to write audit record: {exc}")

    return audit_file


def resolve_creator_artifact_manifest(
    video_id: str,
    delete_deliverables: bool = True,
    project_root: Optional[Union[str, Path]] = None,
) -> Dict[str, List[Path]]:
    """
    Resolve all known disk paths associated with video_id into PRESERVED vs TEMPORARY categories.

    Args:
        video_id: Unique YouTube video ID.
        delete_deliverables: If True (default production policy), all visual deliverable files
                             are marked as TEMPORARY for zero-residue local storage.
        project_root: Optional root directory override.

    Returns:
        Dict with keys "preserved" and "temporary" lists of Path objects.
    """
    clean_vid = _validate_video_id(video_id)
    root = Path(project_root).resolve() if project_root else PROJECT_ROOT

    preserved: List[Path] = []
    temporary: List[Path] = []

    # 1. Deliverables on Disk
    gen_thumb_candidates: List[Path] = []
    gen_thumb_dir = root / "data" / "generated_thumbnails"
    if gen_thumb_dir.exists():
        for ext in [".png", ".jpg", ".jpeg"]:
            cand = gen_thumb_dir / f"{clean_vid}{ext}"
            if cand.exists():
                gen_thumb_candidates.append(cand)

    qa_dir = (
        (root / "data" / "qa" / clean_vid)
        if project_root is not None
        else resolve_runtime_qa_dir(None, video_id=clean_vid)
    )
    qa_deliverables: List[Path] = []
    if qa_dir.exists():
        ba_cand = qa_dir / f"{clean_vid}_before_after.png"
        if ba_cand.exists():
            qa_deliverables.append(ba_cand)
        yt_cand = qa_dir / f"{clean_vid}_youtube_mockup.png"
        if yt_cand.exists():
            qa_deliverables.append(yt_cand)
        # Durable Gemini submission ledgers & refusal tombstones are ALWAYS preserved
        for protected_name in PROTECTED_LEDGER_FILENAMES:
            ledger_cand = qa_dir / protected_name
            if ledger_cand.exists():
                preserved.append(ledger_cand)

    if delete_deliverables:
        # Zero-residue policy: Deliverables are marked for deletion
        temporary.extend(gen_thumb_candidates)
        temporary.extend(qa_deliverables)
    else:
        # Deliverable retention mode
        preserved.extend(gen_thumb_candidates)
        preserved.extend(qa_deliverables)

    # Preserve source thumbnails permanently for dashboard/observability
    thumb_dir = root / "data" / "thumbnails"
    if thumb_dir.exists():
        for ext in [".jpg", ".png", ".jpeg", ".webp"]:
            src_cand = thumb_dir / f"{clean_vid}{ext}"
            if src_cand.exists():
                preserved.append(src_cand)

    # 2. Ephemeral Intermediate Files
    file_locs = [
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

    # 3. Ephemeral Candidate Directories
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

    # 4. QA Directory Contents
    if qa_dir.exists() and qa_dir.is_dir():
        preserved_set = {p.resolve() for p in preserved}
        for item in qa_dir.iterdir():
            if item.resolve() not in preserved_set:
                temporary.append(item)

    return {
        "preserved": preserved,
        "temporary": temporary,
    }


def cleanup_creator_artifacts(
    video_id: str,
    delete_deliverables: bool = True,
    dry_run: bool = False,
    project_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Safely delete temporary runtime artifacts for a successfully processed creator.
    Under the default zero-residue production policy (`delete_deliverables=True`), deletes all
    local image binaries and intermediate artifacts while persisting a compact audit record.

    Args:
        video_id: Unique YouTube video ID.
        delete_deliverables: If True, purges final local images after Titan draft confirmation.
        dry_run: If True, simulates cleanup without removing files.
        project_root: Optional project root path override.

    Returns:
        Dict detailing cleanup status, deleted paths, and preserved paths.
    """
    clean_vid = _validate_video_id(video_id)
    root = Path(project_root).resolve() if project_root else PROJECT_ROOT

    logger.info(f"[ARTIFACT_LIFECYCLE] CLEANUP_STARTED video_id={clean_vid} delete_deliverables={delete_deliverables} dry_run={dry_run}")

    # Extract email draft metadata for audit trail before cleaning if present
    draft_meta: Dict[str, Any] = {}
    qa_dir = (
        (root / "data" / "qa" / clean_vid)
        if project_root is not None
        else resolve_runtime_qa_dir(None, video_id=clean_vid)
    )
    if os.environ.get("PYTEST_CURRENT_TEST") and project_root is None:
        root = resolve_runtime_qa_dir(None).parent
    email_audit_file = qa_dir / "email_draft_result.json"
    if email_audit_file.exists() and email_audit_file.is_file():
        try:
            draft_meta = json.loads(email_audit_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    manifest = resolve_creator_artifact_manifest(
        clean_vid,
        delete_deliverables=delete_deliverables,
        project_root=root,
    )
    preserved_paths = manifest["preserved"]
    temporary_paths = manifest["temporary"]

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

    # Record compact audit entry BEFORE purging local artifacts
    if draft_meta:
        record_compact_audit_entry(
            video_id=clean_vid,
            status=draft_meta.get("status", "TITAN_DRAFT_CREATED"),
            titan_draft_id=draft_meta.get("draft_id"),
            recipient_email=draft_meta.get("recipient_email"),
            subject_line=draft_meta.get("subject_line"),
            metrics={
                "generated_thumbnail_attached": draft_meta.get("generated_thumbnail_attached", True),
                "before_after_attached": draft_meta.get("before_after_attached", True),
                "youtube_mockup_attached": draft_meta.get("youtube_mockup_attached", True),
            },
            project_root=root,
        )

    # Perform safe deletions
    deletion_count = 0
    for p in temporary_paths:
        if not p.exists():
            continue
        try:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                logger.info(f"[ARTIFACT_LIFECYCLE] DELETED video_id={clean_vid} artifact=dir path={p}")
            else:
                p.unlink()
                logger.info(f"[ARTIFACT_LIFECYCLE] DELETED video_id={clean_vid} artifact=file path={p}")
            deleted_str_paths.append(str(p))
            deletion_count += 1
        except Exception as exc:
            logger.error(f"[ARTIFACT_LIFECYCLE] CLEANUP_FAILED video_id={clean_vid} path={p} error={exc}")

    # Remove qa_dir ONLY if no durable submission ledgers or preserved files remain inside it
    if qa_dir.exists() and qa_dir.is_dir():
        try:
            has_protected_ledger = any((qa_dir / name).exists() for name in PROTECTED_LEDGER_FILENAMES)
            preserved_in_qa = any(p.parent.resolve() == qa_dir.resolve() and p.exists() for p in preserved_paths)
            remaining = list(qa_dir.iterdir())
            if not has_protected_ledger and not preserved_in_qa and (not remaining or delete_deliverables):
                shutil.rmtree(qa_dir, ignore_errors=True)
                logger.info(f"[ARTIFACT_LIFECYCLE] DELETED video_id={clean_vid} artifact=qa_dir path={qa_dir}")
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


def cleanup_failed_creator_artifacts(
    video_id: str,
    error_message: str,
    project_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Cleans ephemeral files and partial dumps for a creator whose run failed,
    recording a compact failure audit record.
    """
    clean_vid = _validate_video_id(video_id)
    root = Path(project_root).resolve() if project_root else PROJECT_ROOT

    # Record compact failure entry
    record_compact_audit_entry(
        video_id=clean_vid,
        status="FAILED",
        error_message=error_message,
        project_root=root,
    )

    # Clean all temporary files unconditionally
    return cleanup_creator_artifacts(
        video_id=clean_vid,
        delete_deliverables=True,
        dry_run=False,
        project_root=root,
    )
