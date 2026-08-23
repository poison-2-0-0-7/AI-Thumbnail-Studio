"""
creators_exporter.py
====================
Bridge exporter connecting Module 0 qualified prospects to the existing creators.csv file.

Exports qualified prospects using modules.csv_reader.add_creator_detailed,
leveraging process-safe file locking (portalocker), atomic writes (os.replace), and schema validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import time
from typing import Optional

from loguru import logger

from modules.config import DEFAULT_CSV_PATH
from modules.csv_reader import Creator, add_creator_detailed, remove_creator_by_video_id
from modules.models import ProspectRecord
from modules.module_0.email_find import is_valid_creator_email


def remove_exported_creator_from_csv(
    video_id: str,
    csv_path: Path = DEFAULT_CSV_PATH,
) -> bool:
    """
    Remove a creator row from creators.csv by video_id after confirmed Titan draft creation.
    Reuses modules.csv_reader.remove_creator_by_video_id for process locking and atomic writes.
    """
    return remove_creator_by_video_id(csv_path, video_id)


class ExportStatus(str, Enum):
    """Structured status outcome for prospect CSV export."""

    SUCCESS = "SUCCESS"
    DUPLICATE = "DUPLICATE"
    FAILURE = "FAILURE"


@dataclass
class ExportResult:
    """Unambiguous structured result returned by export_prospect()."""

    status: ExportStatus
    message: str
    email: Optional[str] = None
    video_url: Optional[str] = None
    csv_path: Optional[Path] = None

    @property
    def is_success(self) -> bool:
        return self.status == ExportStatus.SUCCESS

    @property
    def is_duplicate(self) -> bool:
        return self.status == ExportStatus.DUPLICATE

    @property
    def is_failure(self) -> bool:
        return self.status == ExportStatus.FAILURE

    def __bool__(self) -> bool:
        return self.is_success


class CreatorsCsvExporter:
    """
    Safely exports qualified Module 0 prospects into creators.csv.
    """

    def export_prospect(
        self,
        prospect: ProspectRecord,
        csv_path: Path = DEFAULT_CSV_PATH,
        max_retries: int = 3,
    ) -> ExportResult:
        """
        Export a qualified prospect into creators.csv with structured status and safe retries.

        Guarantees:
        - Returns structured ExportResult: SUCCESS / DUPLICATE / FAILURE.
        - Only exports if prospect.qualification_status == "QUALIFIED".
        - Only exports if prospect.contact and prospect.contact.email is non-empty and valid.
        - Leverages csv_reader.add_creator_detailed for process locking and atomic writes.
        - Retries safe write attempts with exponential backoff on I/O or lock failures.
        """
        if prospect.qualification_status != "QUALIFIED":
            msg = f"Cannot export unqualified prospect for video_id={prospect.candidate.video_id} (status='{prospect.qualification_status}')"
            logger.warning(f"[MODULE_0][EXPORT] {msg}")
            return ExportResult(status=ExportStatus.FAILURE, message=msg, csv_path=Path(csv_path))

        if not prospect.contact or not prospect.contact.email:
            msg = f"Cannot export prospect for video_id={prospect.candidate.video_id}: missing contact email"
            logger.warning(f"[MODULE_0][EXPORT] {msg}")
            return ExportResult(status=ExportStatus.FAILURE, message=msg, csv_path=Path(csv_path))

        email = prospect.contact.email.strip().lower()
        if not is_valid_creator_email(email):
            msg = f"Cannot export prospect for video_id={prospect.candidate.video_id}: invalid email '{email}'"
            logger.warning(f"[MODULE_0][EXPORT] {msg}")
            return ExportResult(status=ExportStatus.FAILURE, message=msg, email=email, csv_path=Path(csv_path))

        creator_lead = Creator(
            email=email,
            video_url=str(prospect.candidate.video_url).strip(),
        )

        last_status = ExportStatus.FAILURE
        last_msg = "Export attempted"

        for attempt in range(1, max_retries + 1):
            raw_status, raw_msg = add_creator_detailed(csv_path, creator_lead)

            if raw_status == "SUCCESS":
                logger.info(
                    f"[MODULE_0][EXPORT] Successfully exported qualified lead email='{email}', video_url='{prospect.candidate.video_url}' to {csv_path}"
                )
                return ExportResult(
                    status=ExportStatus.SUCCESS,
                    message=raw_msg,
                    email=email,
                    video_url=prospect.candidate.video_url,
                    csv_path=Path(csv_path),
                )
            elif raw_status == "DUPLICATE":
                logger.warning(
                    f"[MODULE_0][EXPORT] Lead email='{email}' already present in {csv_path} (Duplicate)"
                )
                return ExportResult(
                    status=ExportStatus.DUPLICATE,
                    message=raw_msg,
                    email=email,
                    video_url=prospect.candidate.video_url,
                    csv_path=Path(csv_path),
                )

            last_status = ExportStatus.FAILURE
            last_msg = raw_msg

            if attempt < max_retries:
                backoff = 0.2 * (2 ** (attempt - 1))
                logger.warning(
                    f"[MODULE_0][EXPORT] Retry {attempt}/{max_retries} exporting email='{email}' to {csv_path} after failure: {raw_msg}. Retrying in {backoff:.2f}s..."
                )
                time.sleep(backoff)

        logger.error(
            f"[MODULE_0][EXPORT] CRITICAL: Failed to export lead email='{email}' to {csv_path} after {max_retries} retries: {last_msg}"
        )
        return ExportResult(
            status=last_status,
            message=last_msg,
            email=email,
            video_url=prospect.candidate.video_url,
            csv_path=Path(csv_path),
        )
