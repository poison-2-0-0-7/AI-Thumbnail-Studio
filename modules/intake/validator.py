"""
modules/intake/validator.py
===========================
Deterministic validation engine for creator onboarding and intake requests.
Enforces format correctness, duplicate detection, and source availability
without calling external generation providers.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from modules.worker_portal.domain import IntakeRecord, IntakeStatus, JobStatus
from modules.worker_portal.persistence import WorkerPortalDB


class IntakeValidationResult:
    """Outcome of an intake validation execution."""

    def __init__(
        self,
        is_valid: bool,
        errors: List[str],
        is_duplicate: bool = False,
        duplicate_of_id: Optional[str] = None,
        existing_job_id: Optional[str] = None,
    ) -> None:
        self.is_valid = is_valid
        self.errors = errors
        self.is_duplicate = is_duplicate
        self.duplicate_of_id = duplicate_of_id
        self.existing_job_id = existing_job_id


class IntakeValidator:
    """
    Validates creator intake payloads before operator review and production admission.
    """

    EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
    VIDEO_ID_REGEX = re.compile(r"^[a-zA-Z0-9_-]{5,20}$")

    def __init__(self, db: WorkerPortalDB, thumbnails_dir: Optional[Path] = None) -> None:
        self.db = db
        self.thumbnails_dir = thumbnails_dir or Path("data/thumbnails")

    def validate(
        self,
        creator_email: str,
        video_id: str,
        video_title: Optional[str] = None,
        source_thumbnail_path: Optional[str] = None,
        source_thumbnail_url: Optional[str] = None,
        current_intake_id: Optional[str] = None,
    ) -> IntakeValidationResult:
        """
        Execute comprehensive pre-approval validation checks.
        """
        errors: List[str] = []
        is_duplicate = False
        duplicate_of_id: Optional[str] = None
        existing_job_id: Optional[str] = None

        # 1. Creator Email Format
        clean_email = (creator_email or "").strip()
        if not clean_email:
            errors.append("Creator email is required.")
        elif not self.EMAIL_REGEX.match(clean_email):
            errors.append(f"Invalid email format: '{clean_email}'")

        # 2. Video ID Format
        clean_vid = (video_id or "").strip()
        if not clean_vid:
            errors.append("Video ID is required.")
        elif not self.VIDEO_ID_REGEX.match(clean_vid):
            errors.append(f"Invalid video_id format: '{clean_vid}' (expected 5-20 alphanumeric characters, hyphens, or underscores).")

        # 3. Video Title Format
        if video_title is not None and not video_title.strip():
            errors.append("video_title is required.")

        # 4. Source Thumbnail Availability Check (local path or valid url reference)
        has_local = False
        if clean_vid:
            local_src = self.thumbnails_dir / f"{clean_vid}.jpg"
            has_local = local_src.exists() and local_src.stat().st_size > 0
        has_specified_path = bool(source_thumbnail_path and Path(source_thumbnail_path).exists())
        has_url = bool(source_thumbnail_url and (source_thumbnail_url.startswith("http://") or source_thumbnail_url.startswith("https://")))

        if not has_local and not has_specified_path and not has_url:
            errors.append("Either source_thumbnail_url or source_thumbnail_path is required.")

        # 5. Check for existing production job in WorkerPortalDB
        if clean_vid:
            existing_job = self.db.get_job_by_video_id(clean_vid)
            if existing_job:
                existing_job_id = existing_job.job_id
                errors.append(f"Job already exists in Worker Portal for video_id '{clean_vid}' (job_id: {existing_job.job_id}, status: {existing_job.status.value}).")

        # 6. Check for duplicate active intake in DB
        if clean_vid:
            existing_intake = self.db.get_intake_by_video_id(clean_vid)
            if existing_intake and existing_intake.intake_id != current_intake_id:
                if existing_intake.status in (
                    IntakeStatus.AWAITING_OPERATOR_APPROVAL,
                    IntakeStatus.APPROVED,
                    IntakeStatus.QUEUED_FOR_PRODUCTION,
                    IntakeStatus.PRODUCTION_ACTIVE,
                    IntakeStatus.COMPLETED,
                ):
                    is_duplicate = True
                    duplicate_of_id = existing_intake.intake_id
                    errors.append(f"Duplicate intake: Video '{clean_vid}' already registered under intake '{existing_intake.intake_id}' with status '{existing_intake.status.value}'.")

        is_valid = len(errors) == 0
        return IntakeValidationResult(
            is_valid=is_valid,
            errors=errors,
            is_duplicate=is_duplicate,
            duplicate_of_id=duplicate_of_id,
            existing_job_id=existing_job_id,
        )
