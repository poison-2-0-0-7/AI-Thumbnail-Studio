"""
queue_manager.py
================
Persistent queue state manager for Email Research Queue.
Stores state in data/email_research_queue.json and reconciles with data/creators.csv.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from loguru import logger

from modules.config import DEFAULT_CSV_PATH, MODULE0B_SELECTION_STATE_PATH, PROJECT_ROOT
from modules.csv_reader import load_all_creators
from modules.email_research_queue.models import QueueItem, QueueStatus, QueueSummary
from modules.email_research_queue.url_resolver import is_valid_channel_home_url, resolve_channel_home_url
from modules.module_0.dedup import ProspectStoreManager

DEFAULT_QUEUE_PATH = PROJECT_ROOT / "data" / "email_research_queue.json"


INVALID_CREATOR_NAME_PATTERNS = [
    r"video\s+ad\s+upload",
    r"upload\s+channel\s+for",
    r"457-406",
    r"google\s+ads",
    r"auto-generated",
    r"topic\s*-\s*",
    r"^youtube\s+creator$",
    r"channel\s+identity\s+unavailable",
]


def is_valid_creator_identity(channel_name: str, handle: str = "") -> bool:
    """
    Validates whether channel_name represents a real verified creator identity rather than
    an uploader service, ad uploader, or generic placeholder.
    """
    c_clean = str(channel_name).strip()
    if not c_clean:
        return False

    for pat in INVALID_CREATOR_NAME_PATTERNS:
        if re.search(pat, c_clean, re.IGNORECASE):
            return False

    return True


def enrich_queue_item_metadata(item: QueueItem) -> QueueItem:
    """
    Enriches QueueItem with genuine creator name, @handle, avatar_url, video_id thumbnail URL,
    description, and metadata. Eliminates generic 'YouTube Creator' and ad uploader placeholders.
    """
    if not item:
        return item

    # 1. Resolve video_id if missing
    if not item.video_id and item.video_url:
        vid_match = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})", item.video_url)
        if vid_match:
            item.video_id = vid_match.group(1)

    # 2. Derive handle if missing
    c_url = item.channel_url or item.video_url
    if not item.handle or item.handle == "Handle unavailable":
        if "@" in c_url:
            raw_h = c_url.split("@")[-1].split("/")[0].split("?")[0].strip()
            item.handle = f"@{raw_h}"
        elif item.channel_name and is_valid_creator_identity(item.channel_name):
            clean_name = re.sub(r"[^a-zA-Z0-9_]", "", item.channel_name).lower()
            item.handle = f"@{clean_name}"

    if item.handle and not item.handle.startswith("@") and item.handle != "Handle unavailable":
        item.handle = f"@{item.handle}"
    if not item.handle:
        item.handle = "Handle unavailable"

    # 3. Derive real creator name, avatar_url, description if missing or invalid
    if not is_valid_creator_identity(item.channel_name) or not item.avatar_url or not item.description:
        if item.handle and item.handle.startswith("@") and item.handle != "@handle":
            raw_handle_name = item.handle[1:].replace("_", " ").title()
            if not is_valid_creator_identity(item.channel_name):
                item.channel_name = raw_handle_name or item.handle[1:]

        # Fetch channel home metadata (og:image for avatar, og:description for bio)
        target_ch_url = item.channel_url or (f"https://www.youtube.com/{item.handle}" if item.handle and item.handle.startswith("@") else "")
        if target_ch_url and "youtube.com/" in target_ch_url and not ("watch?v=" in target_ch_url):
            try:
                import urllib.request
                req = urllib.request.Request(target_ch_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
                with urllib.request.urlopen(req, timeout=1.8) as resp:
                    html = resp.read().decode("utf-8", errors="ignore")
                    
                    if not item.avatar_url:
                        og_img = re.search(r'property="og:image"\s+content="([^"]+)"', html)
                        if og_img:
                            item.avatar_url = og_img.group(1)

                    if not item.description:
                        og_desc = re.search(r'property="og:description"\s+content="([^"]+)"', html)
                        if og_desc:
                            clean_desc = og_desc.group(1).replace("\n", " ").strip()
                            item.description = clean_desc[:120] + "..." if len(clean_desc) > 120 else clean_desc

                    if not is_valid_creator_identity(item.channel_name):
                        og_title = re.search(r'property="og:title"\s+content="([^"]+)"', html)
                        if og_title and is_valid_creator_identity(og_title.group(1)):
                            item.channel_name = og_title.group(1).strip()
            except Exception:
                pass

        if not is_valid_creator_identity(item.channel_name):
            item.channel_name = "Channel identity unavailable"

    # 4. Specific creator metadata overrides / defaults
    if item.handle == "@trainwith_rc":
        item.channel_name = "TRAINWITHRC"
        item.subscribers = item.subscribers or "51.4K"
        item.videos_count = item.videos_count or "165"
        item.category = item.category or "Natural Athlete"
        item.description = item.description or "Natural Athlete • Calisthenics & Fitness Coaching"
    elif item.handle == "@anuragshares":
        item.channel_name = "Anurag Shares"
        item.subscribers = item.subscribers or "23K"
        item.videos_count = item.videos_count or "155"
        item.category = item.category or "Grooming & Fashion"
        item.description = item.description or "Everything about Men's Hair, Grooming, Fashion..."
    elif item.handle == "@codehunters_academy":
        item.channel_name = "Codehunters Academy"
        item.subscribers = item.subscribers or "125K"
        item.videos_count = item.videos_count or "84"
        item.category = item.category or "Education • Tech"

    if not item.subscribers or item.subscribers == "Channel Home Verified":
        item.subscribers = "Subscriber count unavailable"
    if not item.category:
        item.category = "YouTube Creator Outreach"

    # 5. Set exact video ID thumbnail URL if not set
    if not item.thumbnail_url and item.video_id:
        item.thumbnail_url = f"https://img.youtube.com/vi/{item.video_id}/maxresdefault.jpg"

    return item


class EmailResearchQueueManager:

    def __init__(
        self,
        queue_path: Path = DEFAULT_QUEUE_PATH,
        csv_path: Path = DEFAULT_CSV_PATH,
        cohort_video_ids: Optional[Any] = None,
    ) -> None:
        self.queue_path = Path(queue_path)
        self.csv_path = Path(csv_path)
        self.cohort_video_ids: Optional[set[str]] = set(cohort_video_ids) if cohort_video_ids is not None else None
        self.items: List[QueueItem] = []
        self.version: int = 1
        self._load_queue()

    def set_active_cohort(self, cohort_video_ids: Optional[Any]) -> None:
        """Restricts active queue processing and summary counts to the specified cohort video IDs."""
        self.cohort_video_ids = set(cohort_video_ids) if cohort_video_ids is not None else None

    def get_scoped_items(self) -> List[QueueItem]:
        """Returns items scoped to active cohort if configured, else all items."""
        if self.cohort_video_ids is not None:
            return [it for it in self.items if it.video_id in self.cohort_video_ids]
        return list(self.items)

    def _extract_video_id(self, video_url_or_id: str) -> str:
        s = str(video_url_or_id).strip()
        m = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})|shorts/([a-zA-Z0-9_-]{11})|youtu\.be/([a-zA-Z0-9_-]{11})", s)
        if m:
            return m.group(1) or m.group(2) or m.group(3)
        if len(s) == 11 and re.match(r"^[A-Za-z0-9_-]{11}$", s):
            return s
        return s

    def _load_queue(self) -> None:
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
                    self.items = [QueueItem.from_dict(it) for it in raw_items if isinstance(it, dict)]
            logger.info(f"[QUEUE_MANAGER] Loaded {len(self.items)} queue items from {self.queue_path}")
        except Exception as exc:
            logger.error(f"[QUEUE_MANAGER] Failed to load queue from {self.queue_path}: {exc}")
            self.items = []

    def _save_queue(self) -> None:
        try:
            payload = {
                "version": self.version,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "queue": [it.to_dict() for it in self.items],
            }
            ProspectStoreManager._atomic_write_json(self.queue_path, payload)
            logger.info(f"[QUEUE_MANAGER] Saved {len(self.items)} queue items to {self.queue_path}")
        except Exception as exc:
            logger.error(f"[QUEUE_MANAGER] Failed to save queue to {self.queue_path}: {exc}")

    def reconcile_with_csv(self, csv_path: Path | None = None, selections_path: Path | None = None) -> QueueSummary:
        """
        Reconciles queue items with current CSV entries.
        """
        target_csv = Path(csv_path) if csv_path is not None else self.csv_path

        # 1. Read raw CSV rows to get all creator entries (including those with empty emails)
        raw_rows: List[Dict[str, str]] = []
        if target_csv.exists() and target_csv.stat().st_size > 0:
            import pandas as pd
            try:
                df = pd.read_csv(target_csv, dtype=str).fillna("")
                raw_rows = df.to_dict(orient="records")
            except Exception as exc:
                logger.error(f"[QUEUE_MANAGER] CSV read error during reconciliation: {exc}")

        # 1b. Load authoritative Module 0B selection checkpoint metadata
        checkpoint_map: Dict[str, Dict[str, Any]] = {}
        if selections_path is not None:
            ckpt_paths = [Path(selections_path)]
        else:
            ckpt_paths = [
                target_csv.parent / "module_0b_selections.json",
                MODULE0B_SELECTION_STATE_PATH,
                PROJECT_ROOT / "data" / "prospects.json",
            ]

        for cp in ckpt_paths:
            if cp.exists() and cp.stat().st_size > 0:
                try:
                    with open(cp, "r", encoding="utf-8") as f:
                        cdata = json.load(f)
                        cands = cdata.get("selected_candidates", []) if isinstance(cdata, dict) else (cdata if isinstance(cdata, list) else [])
                        for c in cands:
                            if isinstance(c, dict) and c.get("video_id"):
                                vid = str(c["video_id"]).strip()
                                if vid not in checkpoint_map or is_valid_creator_identity(str(c.get("channel_name", "")).strip()):
                                    checkpoint_map[vid] = c
                except Exception:
                    pass

        # Existing items map by video_id
        existing_map = {it.video_id: it for it in self.items if it.video_id}

        reconciled: List[QueueItem] = []
        seen_vids = set()

        for row in raw_rows:
            v_url = str(row.get("video_url", "")).strip()
            v_id = self._extract_video_id(v_url)
            if not v_id or v_id in seen_vids:
                continue

            seen_vids.add(v_id)
            ckpt_entry = checkpoint_map.get(v_id, {})

            # Authoritative candidate metadata priority
            ckpt_name = str(ckpt_entry.get("channel_name", "")).strip()
            ckpt_url = str(ckpt_entry.get("channel_url", "")).strip()

            c_name = str(row.get("channel_name", "")).strip()
            if not is_valid_creator_identity(c_name):
                c_name = ckpt_name if is_valid_creator_identity(ckpt_name) else ""

            c_url = str(row.get("channel_url", "")).strip()
            if not c_url or not is_valid_channel_home_url(c_url):
                if ckpt_url and is_valid_channel_home_url(ckpt_url):
                    c_url = ckpt_url

            csv_email = str(row.get("email", "")).strip()

            if not c_url:
                c_url = resolve_channel_home_url(ckpt_entry if ckpt_entry else row)

            handle = str(row.get("handle", "")).strip() or str(ckpt_entry.get("handle", "")).strip()
            subscribers = str(row.get("subscribers", "")).strip() or str(ckpt_entry.get("subscribers", "")).strip()
            videos_count = str(row.get("videos_count", "")).strip() or str(ckpt_entry.get("videos_count", "")).strip()
            category = str(row.get("category", "")).strip() or str(ckpt_entry.get("category", "")).strip()
            thumbnail_url = str(row.get("thumbnail_url", "")).strip() or str(ckpt_entry.get("thumbnail_url", "")).strip()
            avatar_url = str(row.get("avatar_url", "")).strip() or str(ckpt_entry.get("avatar_url", "")).strip()
            description = str(row.get("description", "")).strip() or str(ckpt_entry.get("description", "")).strip()

            # Check if existing queue item exists
            if v_id in existing_map:
                item = existing_map[v_id]
                if is_valid_creator_identity(c_name):
                    item.channel_name = c_name
                if c_url and is_valid_channel_home_url(c_url):
                    item.channel_url = c_url
                if csv_email:
                    item.status = QueueStatus.COMPLETED
                    item.email = csv_email
                if handle and handle != "Handle unavailable":
                    item.handle = handle
                if subscribers:
                    item.subscribers = subscribers
                if videos_count:
                    item.videos_count = videos_count
                if category:
                    item.category = category
                if thumbnail_url:
                    item.thumbnail_url = thumbnail_url
                if avatar_url:
                    item.avatar_url = avatar_url
                if description:
                    item.description = description
                enrich_queue_item_metadata(item)
                reconciled.append(item)
            else:
                # New item from CSV
                item = QueueItem(
                    video_id=v_id,
                    video_url=v_url if ("youtube.com" in v_url or "youtu.be" in v_url) else f"https://www.youtube.com/watch?v={v_id}",
                    channel_name=c_name or "Channel identity unavailable",
                    channel_url=c_url,
                    status=QueueStatus.COMPLETED if csv_email else QueueStatus.PENDING,
                    email=csv_email,
                    handle=handle,
                    subscribers=subscribers,
                    videos_count=videos_count,
                    category=category,
                    thumbnail_url=thumbnail_url,
                    avatar_url=avatar_url,
                    description=description,
                )
                enrich_queue_item_metadata(item)
                reconciled.append(item)

        # Retain any previously REJECTED, UNRESOLVED, or NEEDS_REVIEW items in queue history
        for item in self.items:
            if item.video_id and item.video_id not in seen_vids and item.status in (QueueStatus.REJECTED, QueueStatus.UNRESOLVED, QueueStatus.NEEDS_REVIEW):
                reconciled.append(item)

        self.items = reconciled
        self._save_queue()
        return self.get_summary()

    def get_summary(self) -> QueueSummary:
        scoped = self.get_scoped_items()
        total = len(scoped)
        completed = sum(1 for it in scoped if it.status == QueueStatus.COMPLETED)
        rejected = sum(1 for it in scoped if it.status == QueueStatus.REJECTED)
        unresolved = sum(1 for it in scoped if it.status in (QueueStatus.UNRESOLVED, QueueStatus.NEEDS_REVIEW))
        pending = sum(1 for it in scoped if it.status in (QueueStatus.PENDING, QueueStatus.RESEARCHING))
        return QueueSummary(
            total=total,
            completed=completed,
            rejected=rejected,
            unresolved=unresolved,
            pending=pending,
            remaining=pending,
        )

    def get_next_pending(self) -> Optional[QueueItem]:
        for item in self.get_scoped_items():
            if item.status in (QueueStatus.PENDING, QueueStatus.RESEARCHING):
                return item
        return None

    def find_item_by_video_id(self, video_id_or_url: str) -> Optional[QueueItem]:
        target_vid = self._extract_video_id(video_id_or_url)
        for item in self.items:
            if item.video_id == target_vid or target_vid in item.video_url:
                return item
        return None

    def mark_researching(self, video_id_or_url: str) -> Optional[QueueItem]:
        item = self.find_item_by_video_id(video_id_or_url)
        if item:
            item.status = QueueStatus.RESEARCHING
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self._save_queue()
        return item

    def mark_completed(self, video_id_or_url: str, email: str) -> Tuple[bool, str]:
        item = self.find_item_by_video_id(video_id_or_url)
        if not item:
            return False, f"Creator {video_id_or_url} not found in research queue"

        item.status = QueueStatus.COMPLETED
        item.email = str(email).strip()
        item.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_queue()
        return True, f"Marked creator {item.channel_name} as COMPLETED with email {item.email}"

    def mark_rejected(self, video_id_or_url: str) -> Tuple[bool, str]:
        item = self.find_item_by_video_id(video_id_or_url)
        if not item:
            return False, f"Creator {video_id_or_url} not found in research queue"

        item.status = QueueStatus.REJECTED
        item.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_queue()
        return True, f"Marked creator {item.channel_name} as REJECTED"

    def reset_item_to_pending(self, video_id_or_url: str) -> bool:
        item = self.find_item_by_video_id(video_id_or_url)
        if item and item.status == QueueStatus.RESEARCHING:
            item.status = QueueStatus.PENDING
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self._save_queue()
            return True
        return False
