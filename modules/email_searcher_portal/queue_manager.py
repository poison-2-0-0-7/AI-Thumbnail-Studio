"""
modules/email_searcher_portal/queue_manager.py
==============================================
Persistent queue state manager for Email Searcher Portal.
Maintains state in data/email_searcher_queue.json.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from loguru import logger

from modules.config import PROJECT_ROOT
from modules.email_searcher_portal.models import (
    EmailSearcherItem,
    EmailSearcherQueueSummary,
    EmailSearcherStatus,
)
from modules.email_searcher_portal.validation import validate_manual_email

DEFAULT_EMAIL_SEARCHER_QUEUE_PATH = PROJECT_ROOT / "data" / "email_searcher_queue.json"


class EmailSearcherQueueManager:
    """Manages persistent manual email research queue state."""

    def __init__(
        self,
        queue_path: Optional[Path] = None,
        cohort_video_ids: Optional[Any] = None,
    ) -> None:
        import threading
        self._lock = threading.RLock()
        self.queue_path = Path(queue_path or DEFAULT_EMAIL_SEARCHER_QUEUE_PATH).resolve()
        self.items: List[EmailSearcherItem] = []
        self.version: int = 1
        self.cohort_video_ids: Optional[set[str]] = set(cohort_video_ids) if cohort_video_ids is not None else None
        self._load_queue()

    def set_active_cohort(self, cohort_video_ids: Optional[Any]) -> None:
        """Restricts active queue processing and summary counts to the specified cohort video IDs."""
        with self._lock:
            self.cohort_video_ids = set(cohort_video_ids) if cohort_video_ids is not None else None

    def get_scoped_items(self) -> List[EmailSearcherItem]:
        """Returns items scoped to active cohort if configured, else all items."""
        with self._lock:
            if self.cohort_video_ids is not None:
                return [it for it in self.items if it.video_id in self.cohort_video_ids]
            return list(self.items)

    def load_queue(self) -> List[EmailSearcherItem]:
        """Reloads and returns the current queue items safely."""
        with self._lock:
            self._load_queue()
            return self.get_scoped_items()

    def _load_queue(self) -> None:
        with self._lock:
            if not self.queue_path.exists() or self.queue_path.stat().st_size == 0:
                self.items = []
                return

            try:
                with open(self.queue_path, "r", encoding="utf-8") as f:
                    data = json.load(f)

                if isinstance(data, dict):
                    self.version = int(data.get("version", 1))
                    raw_items = data.get("queue", [])
                    if isinstance(raw_items, list):
                        self.items = [
                            EmailSearcherItem.from_dict(it)
                            for it in raw_items
                            if isinstance(it, dict)
                        ]
                logger.info(f"[EMAIL_SEARCHER][QUEUE] Loaded {len(self.items)} queue items from {self.queue_path}")
            except Exception as exc:
                logger.error(f"[EMAIL_SEARCHER][QUEUE] Failed to load queue from {self.queue_path}: {exc}")
                self.items = []

    def _save_queue(self) -> None:
        with self._lock:
            try:
                self.queue_path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "version": self.version,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "queue": [it.to_dict() for it in self.items],
                }
                tmp_path = self.queue_path.with_suffix(".tmp")
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(payload, f, indent=2)
                tmp_path.replace(self.queue_path)
                logger.info(f"[EMAIL_SEARCHER][QUEUE] Saved {len(self.items)} items to {self.queue_path}")
            except Exception as exc:
                logger.error(f"[EMAIL_SEARCHER][QUEUE] Failed to save queue to {self.queue_path}: {exc}")

    def get_item(self, video_id: str) -> Optional[EmailSearcherItem]:
        for it in self.items:
            if it.video_id == video_id:
                return it
        return None

    def add_or_update_item(self, item: EmailSearcherItem) -> None:
        existing = self.get_item(item.video_id)
        if existing:
            # Preserve existing manual status if already completed
            if existing.status in (EmailSearcherStatus.MANUALLY_VERIFIED, EmailSearcherStatus.NO_PUBLIC_EMAIL):
                return
            # Update details while keeping status
            existing.title = item.title or existing.title
            existing.channel_name = item.channel_name or existing.channel_name
            existing.channel_url = item.channel_url or existing.channel_url
            existing.contact_state = item.contact_state
            existing.contact_route = item.contact_route
            existing.alternate_routes = item.alternate_routes
            existing.discovered_website = item.discovered_website
            existing.social_links = item.social_links
            existing.management_link = item.management_link
            existing.sources_checked = item.sources_checked
            existing.rejected_candidates = item.rejected_candidates
            existing.rejection_reason = item.rejection_reason
            existing.updated_at = datetime.now(timezone.utc).isoformat()
        else:
            self.items.append(item)
        self._save_queue()

    def mark_auto_verified(
        self,
        video_id: str,
        email: str,
        video_url: str = "",
        channel_name: str = "",
        source: str = "Automated Discovery",
        evidence: str = "Discovered by automated scraper",
    ) -> None:
        """Marks existing queue item as AUTO_VERIFIED or records new item as AUTO_VERIFIED."""
        with self._lock:
            item = self.get_item(video_id)
            if item:
                item.status = EmailSearcherStatus.AUTO_VERIFIED
                item.manual_email = email.strip()
                item.manual_source = source
                item.manual_evidence = evidence
                item.operator_action = "AUTO_VERIFIED"
                item.updated_at = datetime.now(timezone.utc).isoformat()
            else:
                v_url = video_url or f"https://www.youtube.com/watch?v={video_id}"
                c_name = channel_name or "YouTube Creator"
                item = EmailSearcherItem(
                    video_id=video_id,
                    video_url=v_url,
                    channel_name=c_name,
                    status=EmailSearcherStatus.AUTO_VERIFIED,
                    manual_email=email.strip(),
                    manual_source=source,
                    manual_evidence=evidence,
                    operator_action="AUTO_VERIFIED",
                )
                self.items.append(item)
            self._save_queue()
            logger.info(f"[EMAIL_SEARCHER][AUTO_VERIFIED] {video_id} -> {email}")

    def mark_manually_verified(
        self,
        video_id: str,
        email: str,
        source: str = "YouTube",
        evidence: str = "",
        force: bool = False,
    ) -> Tuple[bool, str]:
        """Validates and marks item as MANUALLY_VERIFIED."""
        if not force:
            is_valid, reason = validate_manual_email(email, source=source, evidence=evidence)
            if not is_valid:
                return False, reason

        item = self.get_item(video_id)
        if not item:
            return False, f"Creator {video_id} not found in queue."

        item.status = EmailSearcherStatus.MANUALLY_VERIFIED
        item.manual_email = email.strip()
        item.manual_source = source.strip()
        item.manual_evidence = evidence.strip()
        item.operator_action = "VERIFY_AND_SAVE"
        item.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_queue()
        logger.info(f"[EMAIL_SEARCHER][VERIFIED] {item.channel_name} ({video_id}) -> {email} (source={source})")
        return True, f"Successfully verified email for {item.channel_name}."

    def mark_no_public_email(self, video_id: str, evidence: str = "") -> Tuple[bool, str]:
        """Marks item as NO_PUBLIC_EMAIL."""
        item = self.get_item(video_id)
        if not item:
            return False, f"Creator {video_id} not found in queue."

        item.status = EmailSearcherStatus.NO_PUBLIC_EMAIL
        item.manual_evidence = evidence.strip()
        item.operator_action = "NO_PUBLIC_EMAIL"
        item.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_queue()
        logger.info(f"[EMAIL_SEARCHER][NO_EMAIL] {item.channel_name} ({video_id}) -> NO_PUBLIC_EMAIL")
        return True, f"Marked {item.channel_name} as NO_PUBLIC_EMAIL."

    def mark_skipped(self, video_id: str) -> Tuple[bool, str]:
        """Leaves item unresolved as SKIPPED, preserving queue position."""
        item = self.get_item(video_id)
        if not item:
            return False, f"Creator {video_id} not found in queue."

        item.status = EmailSearcherStatus.SKIPPED
        item.operator_action = "SKIP"
        item.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_queue()
        logger.info(f"[EMAIL_SEARCHER][SKIPPED] {item.channel_name} ({video_id}) -> SKIPPED")
        return True, f"Skipped {item.channel_name} (preserved in queue)."

    def get_pending_items(self) -> List[EmailSearcherItem]:
        """Returns items needing manual operator review (PENDING, RESEARCHING, SKIPPED) within active scope."""
        with self._lock:
            scoped = self.get_scoped_items()
            return [
                it for it in scoped
                if it.status in (EmailSearcherStatus.PENDING, EmailSearcherStatus.RESEARCHING, EmailSearcherStatus.SKIPPED)
            ]

    def get_next_pending(self) -> Optional[EmailSearcherItem]:
        """Returns the first pending/researching item in active scope, or skipped item if none in pending."""
        with self._lock:
            scoped = self.get_scoped_items()
            for it in scoped:
                if it.status in (EmailSearcherStatus.PENDING, EmailSearcherStatus.RESEARCHING):
                    return it
            for it in scoped:
                if it.status == EmailSearcherStatus.SKIPPED:
                    return it
            return None

    def mark_researching(self, video_id_or_url: str) -> Optional[EmailSearcherItem]:
        item = self.find_item_by_video_id(video_id_or_url)
        if item:
            item.status = EmailSearcherStatus.RESEARCHING
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self._save_queue()
        return item

    def mark_completed(
        self,
        video_id: str,
        email: str,
        source: str = "YouTube Channel About",
        evidence: str = "",
    ) -> Tuple[bool, str]:
        """Alias for mark_manually_verified for service compatibility."""
        return self.mark_manually_verified(video_id, email=email, source=source, evidence=evidence, force=True)

    def mark_rejected(self, video_id: str, evidence: str = "") -> Tuple[bool, str]:
        """Alias for mark_no_public_email for service compatibility."""
        return self.mark_no_public_email(video_id, evidence=evidence)

    def find_item_by_video_id(self, video_id_or_url: str) -> Optional[EmailSearcherItem]:
        s = str(video_id_or_url).strip()
        import re
        m = re.search(r"(?:v=|\/shorts\/|youtu\.be\/|embed\/)([a-zA-Z0-9_-]+)", s)
        vid = m.group(1) if m else s
        return self.get_item(vid)

    def reset_item_to_pending(self, video_id_or_url: str) -> bool:
        item = self.find_item_by_video_id(video_id_or_url)
        if item and item.status == EmailSearcherStatus.RESEARCHING:
            item.status = EmailSearcherStatus.PENDING
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self._save_queue()
            return True
        return False

    def reconcile_with_csv(self, csv_path: Optional[Path] = None) -> EmailSearcherQueueSummary:
        """Reconciles queue items with current CSV entries and ensures persistence."""
        self._load_queue()
        if csv_path is not None:
            target_csv = Path(csv_path)
            if target_csv.exists() and target_csv.stat().st_size > 0:
                import pandas as pd
                try:
                    df = pd.read_csv(target_csv, dtype=str).fillna("")
                    raw_rows = df.to_dict(orient="records")
                    existing_vids = {it.video_id for it in self.items if it.video_id}
                    added = False
                    for row in raw_rows:
                        v_url = str(row.get("video_url", "")).strip()
                        vid = str(row.get("video_id", "")).strip()
                        if not vid and v_url:
                            import re
                            m = re.search(r"(?:v=|\/shorts\/|youtu\.be\/|embed\/)([a-zA-Z0-9_-]+)", v_url)
                            vid = m.group(1) if m else ""
                        if not vid or vid in existing_vids:
                            continue
                        if self.cohort_video_ids is not None and vid not in self.cohort_video_ids:
                            continue
                        existing_vids.add(vid)
                        email_val = str(row.get("email", "")).strip()
                        status_val = EmailSearcherStatus.AUTO_VERIFIED if email_val else EmailSearcherStatus.PENDING
                        c_name = str(row.get("channel_name", "")).strip() or str(row.get("uploader", "")).strip() or "YouTube Creator"
                        c_url = str(row.get("channel_url", "")).strip()
                        if not c_url:
                            c_url = f"https://www.youtube.com/watch?v={vid}"
                        item = EmailSearcherItem(
                            video_id=vid,
                            video_url=v_url or f"https://www.youtube.com/watch?v={vid}",
                            channel_name=c_name,
                            channel_url=c_url,
                            title=str(row.get("title", "")).strip() or f"Video {vid}",
                            status=status_val,
                            manual_email=email_val if email_val else "",
                        )
                        self.items.append(item)
                        added = True
                    if added:
                        self._save_queue()
                except Exception as exc:
                    logger.debug(f"[QUEUE_MANAGER] CSV reconciliation note: {exc}")
        return self.get_summary()

    def get_summary(self) -> EmailSearcherQueueSummary:
        with self._lock:
            scoped = self.get_scoped_items()
            total = len(scoped)
            auto_v = sum(1 for it in scoped if it.status == EmailSearcherStatus.AUTO_VERIFIED)
            manual_v = sum(1 for it in scoped if it.status == EmailSearcherStatus.MANUALLY_VERIFIED)
            no_email = sum(1 for it in scoped if it.status == EmailSearcherStatus.NO_PUBLIC_EMAIL)
            skipped = sum(1 for it in scoped if it.status == EmailSearcherStatus.SKIPPED)
            pending = sum(1 for it in scoped if it.status in (EmailSearcherStatus.PENDING, EmailSearcherStatus.RESEARCHING))
            remaining = pending + skipped

            return EmailSearcherQueueSummary(
                total=total,
                auto_verified=auto_v,
                manually_verified=manual_v,
                no_public_email=no_email,
                skipped=skipped,
                pending=pending,
                remaining=remaining,
                unresolved=skipped,
            )
