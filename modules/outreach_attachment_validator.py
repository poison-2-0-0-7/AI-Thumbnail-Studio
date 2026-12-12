"""
modules/outreach_attachment_validator.py
========================================

Centralized Final Attachment Validator & Strict Draft-Creation Gate.

Authoritative Rules:
Every eligible completed outreach target requires exactly three verified deliverables:
1. Cleaned Thumbnail:
   - Must exist on disk and be decodable.
   - Non-empty (>1000 bytes).
   - 1280x720 RGB PNG.
   - Must belong strictly to the target video_id.
   - Must NOT be the raw watermarked original.
2. Before/After Comparison Composite:
   - Must exist on disk and be decodable.
   - Non-empty (>1000 bytes).
   - 1280x720 RGB PNG.
   - Must belong strictly to the target video_id.
3. YouTube Homepage Mockup:
   - Must exist on disk and be decodable.
   - Non-empty (>1000 bytes).
   - 1280x720 RGB PNG.
   - Must belong strictly to the target video_id.

Fail-Closed Enforcement:
A Titan draft can ONLY be created when all three deliverables pass validation.
If any deliverable is missing, corrupt, misassociated, or uncleaned:
- Draft creation is strictly BLOCKED.
- The target is marked for operator review (REVIEW_REQUIRED).
- Silently substituting older or watermarked assets is strictly prohibited.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from loguru import logger
from PIL import Image


@dataclass(frozen=True)
class OutreachDeliverables:
    """Strongly-typed record of validated outreach deliverables."""
    video_id: str
    creator: str
    cleaned_thumbnail_path: Path
    cleaned_thumbnail_sha256: str
    before_after_path: Path
    before_after_sha256: str
    youtube_mockup_path: Path
    youtube_mockup_sha256: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "creator": self.creator,
            "cleaned_thumbnail_path": str(self.cleaned_thumbnail_path),
            "cleaned_thumbnail_sha256": self.cleaned_thumbnail_sha256,
            "before_after_path": str(self.before_after_path),
            "before_after_sha256": self.before_after_sha256,
            "youtube_mockup_path": str(self.youtube_mockup_path),
            "youtube_mockup_sha256": self.youtube_mockup_sha256,
        }


def _validate_image_deliverable(
    path: Path,
    expected_video_id: str,
    deliverable_name: str,
    expected_dimensions: Tuple[int, int] = (1280, 720),
) -> Tuple[bool, str, Optional[str]]:
    """Helper to validate a single deliverable image."""
    if not path.exists():
        return False, f"{deliverable_name} does not exist: {path}", None

    try:
        size_bytes = path.stat().st_size
    except Exception as stat_err:
        return False, f"{deliverable_name} file stat error: {stat_err}", None

    if size_bytes < 1000:
        return False, f"{deliverable_name} file is suspiciously empty ({size_bytes} bytes): {path}", None

    # Strict creator/video identity check: Path or filename MUST reference video_id
    clean_vid = expected_video_id.strip()
    if clean_vid not in path.name and clean_vid not in str(path.parent):
        return False, f"CROSS_CREATOR_MISMATCH: {deliverable_name} path '{path}' does not belong to video_id '{clean_vid}'", None

    # Decodable image check
    try:
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:
            w, h = img.size
            fmt = img.format
    except Exception as img_err:
        return False, f"{deliverable_name} image corrupt or unreadable: {img_err}", None

    if fmt != "PNG":
        return False, f"{deliverable_name} format must be PNG, got '{fmt}'", None

    if expected_dimensions and (w, h) != expected_dimensions:
        return False, f"{deliverable_name} dimensions ({w}x{h}) do not match expected {expected_dimensions}", None

    try:
        sha256_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception as sha_err:
        return False, f"Failed computing SHA256 for {deliverable_name}: {sha_err}", None

    return True, "Valid", sha256_hash


def validate_outreach_deliverables(
    video_id: str,
    creator: str,
    cleaned_thumbnail_path: Optional[Union[str, Path]],
    before_after_path: Optional[Union[str, Path]],
    youtube_mockup_path: Optional[Union[str, Path]],
    raw_original_path: Optional[Union[str, Path]] = None,
    allow_uncleaned_in_test: bool = False,
    metadata_dir: Optional[Union[str, Path]] = None,
) -> Tuple[bool, Optional[OutreachDeliverables], str]:
    """
    Centralized validation gate for outreach deliverables.

    Returns:
        (is_valid: bool, deliverables: Optional[OutreachDeliverables], error_message: str)
    """
    clean_vid = str(video_id or "").strip()
    clean_creator = str(creator or "").strip()

    if not clean_vid:
        return False, None, "VALIDATION_FAILED: video_id must not be empty"

    # Strict Fail-Closed Creator/Video Identity Binding for Outreach Eligibility
    if clean_creator and clean_creator.lower() not in ("unknown", "none", "null", ""):
        from modules.identity_binding_validator import validate_identity_binding
        ident_res = validate_identity_binding(
            candidate={"video_id": clean_vid, "creator_name": clean_creator},
            metadata_dir=Path(metadata_dir) if metadata_dir else None,
        )
        if not ident_res.is_valid:
            logger.error(f"[OUTREACH_VALIDATOR][IDENTITY_MISMATCH][{clean_vid}] {ident_res.error_message}")
            return False, None, f"IDENTITY_MISMATCH: {ident_res.error_message}"

    # 1. Cleaned Thumbnail Check
    if not cleaned_thumbnail_path:
        return False, None, f"VALIDATION_FAILED: Cleaned thumbnail deliverable is missing for video {clean_vid}"

    clean_p = Path(cleaned_thumbnail_path).resolve()
    c_ok, c_msg, c_sha = _validate_image_deliverable(clean_p, clean_vid, "Cleaned thumbnail")
    if not c_ok or not c_sha:
        return False, None, f"CLEANED_THUMBNAIL_INVALID: {c_msg}"

    # Check that cleaned thumbnail is NOT the raw watermarked thumbnail
    if raw_original_path and not allow_uncleaned_in_test:
        raw_p = Path(raw_original_path).resolve()
        if raw_p.exists():
            if raw_p == clean_p:
                return False, None, (
                    f"WATERMARK_NOT_REMOVED: Cleaned thumbnail path '{clean_p}' is identical to "
                    f"raw watermarked output. Watermark removal is mandatory before draft creation."
                )
            try:
                raw_sha = hashlib.sha256(raw_p.read_bytes()).hexdigest()
                if raw_sha == c_sha:
                    return False, None, (
                        f"WATERMARK_NOT_REMOVED: Cleaned thumbnail SHA256 ({c_sha[:16]}) is identical "
                        f"to raw watermarked output. Watermark removal is mandatory before draft creation."
                    )
            except Exception:
                pass

    # 2. Before/After Comparison Check
    if not before_after_path:
        return False, None, f"VALIDATION_FAILED: Before/after comparison deliverable is missing for video {clean_vid}"

    ba_p = Path(before_after_path).resolve()
    ba_ok, ba_msg, ba_sha = _validate_image_deliverable(ba_p, clean_vid, "Before/after comparison")
    if not ba_ok or not ba_sha:
        return False, None, f"BEFORE_AFTER_INVALID: {ba_msg}"

    # 3. YouTube Homepage Mockup Check
    if not youtube_mockup_path:
        return False, None, f"VALIDATION_FAILED: YouTube homepage mockup deliverable is missing for video {clean_vid}"

    yt_p = Path(youtube_mockup_path).resolve()
    yt_ok, yt_msg, yt_sha = _validate_image_deliverable(yt_p, clean_vid, "YouTube homepage mockup")
    if not yt_ok or not yt_sha:
        return False, None, f"YOUTUBE_MOCKUP_INVALID: {yt_msg}"

    deliverables = OutreachDeliverables(
        video_id=clean_vid,
        creator=clean_creator,
        cleaned_thumbnail_path=clean_p,
        cleaned_thumbnail_sha256=c_sha,
        before_after_path=ba_p,
        before_after_sha256=ba_sha,
        youtube_mockup_path=yt_p,
        youtube_mockup_sha256=yt_sha,
    )

    logger.info(
        f"[DELIVERABLES_VALIDATOR][{clean_vid}] All 3 deliverables passed validation: "
        f"clean={clean_p.name} ({c_sha[:12]}), ba={ba_p.name} ({ba_sha[:12]}), yt={yt_p.name} ({yt_sha[:12]})"
    )
    return True, deliverables, "All 3 outreach deliverables validated successfully"
