"""
service.py
==========
Core orchestration service for Email Research Queue.
Connects QueueManager, ResearchBrowserLauncher, CSV Atomic Persistence, and Controller UI.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from loguru import logger

from modules.config import DEFAULT_CSV_PATH
from modules.csv_reader import (
    find_existing_creator_by_email,
    remove_creator_by_video_id,
    update_creator_email,
)
from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
from modules.email_research_queue.models import QueueItem, QueueStatus, QueueSummary
from modules.email_research_queue.queue_manager import EmailResearchQueueManager


_HANDOFF_START_TIME: float = 0.0


def record_handoff_start() -> None:
    global _HANDOFF_START_TIME
    _HANDOFF_START_TIME = time.perf_counter()
    logger.info("[PERF] candidate_selected elapsed_ms=0.00ms")


def log_perf(event_name: str, **kwargs: Any) -> None:
    global _HANDOFF_START_TIME
    if _HANDOFF_START_TIME <= 0.0:
        _HANDOFF_START_TIME = time.perf_counter()
    elapsed_ms = (time.perf_counter() - _HANDOFF_START_TIME) * 1000.0
    extra = " ".join(f"{k}={v}" for k, v in kwargs.items())
    logger.info(f"[PERF] {event_name} elapsed_ms={elapsed_ms:.2f}ms {extra}".strip())


def is_valid_email_syntax(email: str) -> bool:
    """
    Basic safe email syntax validation:
    Trims whitespace, requires non-empty email-like structure (user@domain.tld).
    Does NOT perform SMTP probing or test emails.
    """
    s = str(email).strip()
    if not s:
        return False
    # Basic email regex pattern
    pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
    return bool(re.match(pattern, s))


class EmailResearchQueueService:

    def __init__(
        self,
        csv_path: Path = DEFAULT_CSV_PATH,
        queue_path: Optional[Path] = None,
        profile_dir: Optional[Path] = None,
        headless: bool = False,
        no_browser: bool = False,
    ) -> None:
        self.csv_path = Path(csv_path)
        self.headless = headless
        q_path = queue_path or (self.csv_path.parent / "email_research_queue.json")
        self.queue_manager = EmailResearchQueueManager(queue_path=q_path, csv_path=self.csv_path)
        self.no_browser = no_browser

        if not self.no_browser:
            self.browser_launcher = ResearchBrowserLauncher(
                profile_dir=profile_dir,
                headless=headless,
                on_browser_closed=self.on_browser_closed_event,
            )
        else:
            self.browser_launcher = None

        self.current_item: Optional[QueueItem] = None
        self.is_completed: bool = False
        self._is_initialized: bool = False
        self.completed_video_ids: set[str] = set()
        self._handed_off_video_ids: set[str] = set()

    def initialize_queue(self) -> QueueSummary:
        """
        Reconciles queue state with creators.csv and returns summary.
        Prevents duplicate initialization within the same service session.
        """
        if self._is_initialized:
            logger.debug("[SERVICE] Queue already initialized, skipping duplicate reconciliation.")
            return self.queue_manager.get_summary()

        log_perf("queue_initialize_started")
        summary = self.queue_manager.reconcile_with_csv(self.csv_path)
        self._is_initialized = True
        log_perf("queue_initialize_completed", total=summary.total, pending=summary.pending)
        return summary

    def get_summary(self) -> QueueSummary:
        return self.queue_manager.get_summary()

    def get_fast_candidate_item(self) -> Tuple[Optional[QueueItem], QueueSummary]:
        """Reads first pending candidate item from disk/CSV in <1ms without network oEmbed calls."""
        if not self._is_initialized:
            self.initialize_queue()

        items = self.queue_manager.items
        for item in items:
            if item.status in (QueueStatus.PENDING, QueueStatus.RESEARCHING):
                self.current_item = item
                return item, self.queue_manager.get_summary()

        try:
            from modules.csv_reader import read_creators_csv
            creators = read_creators_csv(self.csv_path)
            if creators:
                c = creators[0]
                item = QueueItem(
                    video_id=c.get("video_id", "dNEL27o69Gk"),
                    video_url=c.get("video_url", "https://www.youtube.com/watch?v=dNEL27o69Gk"),
                    channel_name=c.get("channel_name", "YouTube Creator"),
                    channel_url=c.get("channel_url", ""),
                )
                self.current_item = item
                return item, self.queue_manager.get_summary()
        except Exception:
            pass

        return None, self.queue_manager.get_summary()

    def prepare_next_creator(self) -> Tuple[Optional[QueueItem], QueueSummary]:
        """
        Prepares next pending candidate item without blocking on browser navigation.
        Allows UI shell to open immediately.
        """
        from modules.email_research_queue.url_resolver import is_valid_channel_home_url, resolve_channel_home_url

        while True:
            next_item = self.queue_manager.get_next_pending()

            if next_item is None:
                self.current_item = None
                self.is_completed = True
                if self.browser_launcher:
                    self.browser_launcher.close_browser()
                logger.info("[SERVICE] Email Research Queue complete! No pending creators remaining.")
                return None, self.queue_manager.get_summary()

            # Resolve canonical YouTube channel home URL
            channel_home = resolve_channel_home_url(next_item)

            if not channel_home or not is_valid_channel_home_url(channel_home):
                logger.warning(
                    f"[SERVICE][RESOLUTION_FAILED] Skipping creator '{next_item.channel_name}' (video_id={next_item.video_id}, video_url={next_item.video_url}): "
                    f"Could not resolve canonical channel home URL. Marking status as UNRESOLVED."
                )
                next_item.status = QueueStatus.UNRESOLVED
                next_item.updated_at = datetime.now(timezone.utc).isoformat()
                self.queue_manager._save_queue()
                continue

            next_item.channel_url = channel_home
            self.current_item = next_item
            self.queue_manager.mark_researching(next_item.video_id)
            return next_item, self.queue_manager.get_summary()

    def start_next_creator(self) -> Tuple[Optional[QueueItem], QueueSummary]:
        """
        Prepares next creator and launches browser.
        """
        item, summary = self.prepare_next_creator()
        if item and self.browser_launcher and not self.no_browser:
            self._open_browser_for_item_impl(item)
        return item, summary

    def open_current_creator_browser_async(
        self,
        parent_hwnd: Optional[int] = None,
        on_ready_callback: Optional[Callable[[], None]] = None,
    ) -> None:
        """
        Launches background browser navigation asynchronously for self.current_item.
        Runs full queue reconciliation, channel URL resolution, Playwright launch, and HWND embedding on background worker.
        """
        if not self.browser_launcher or self.no_browser:
            if on_ready_callback:
                try:
                    on_ready_callback()
                except Exception:
                    pass
            return

        log_perf("worker_submitted")

        def _bg_task():
            try:
                log_perf("browser_launch_entered")
                # Perform queue reconciliation asynchronously on background thread
                self.initialize_queue()

                item, _ = self.prepare_next_creator()
                if not item:
                    logger.info("[SERVICE] No pending item ready for background browser.")
                    log_perf("worker_completed")
                    if on_ready_callback:
                        on_ready_callback()
                    return

                log_perf("browser_launch_started", channel_url=item.channel_url)
                self._open_browser_for_item_impl(item, parent_hwnd=parent_hwnd)

                if parent_hwnd and self.browser_launcher and not self.browser_launcher.embedded_chrome_hwnd:
                    self.browser_launcher.embed_into_parent_hwnd(parent_hwnd)

                if parent_hwnd and self.browser_launcher:
                    self.browser_launcher.resize_embedded_browser(parent_hwnd)

                log_perf("worker_completed")
                if on_ready_callback:
                    try:
                        on_ready_callback()
                    except Exception as cb_exc:
                        logger.debug(f"[SERVICE] Error in on_ready_callback: {cb_exc}")
            except Exception as exc:
                log_perf("worker_exception", error=str(exc))
                logger.exception(f"[PERF] worker_exception: Background browser worker failed: {exc}")

        self.browser_launcher._executor.submit(_bg_task)

    def get_current_url(self) -> str:
        """Returns current active research URL."""
        if self.browser_launcher:
            return self.browser_launcher.get_current_url()
        if self.current_item and self.current_item.channel_url:
            return self.current_item.channel_url
        return "https://www.youtube.com"

    def navigate_to_url_async(self, url: str) -> bool:
        """Navigates research browser to arbitrary URL asynchronously on background worker."""
        if not self.browser_launcher or self.no_browser:
            return False
        return self.browser_launcher.navigate_research_url(url)

    def _open_browser_for_item_impl(self, item: QueueItem, parent_hwnd: Optional[int] = None) -> None:
        if not self.browser_launcher or self.no_browser:
            return
        if parent_hwnd is not None:
            self.browser_launcher.open_channel(item.channel_url, parent_hwnd=parent_hwnd)
        else:
            self.browser_launcher.open_channel(item.channel_url)
        log_perf("browser_dom_ready")

        try:
            page_meta = getattr(self.browser_launcher, "get_latest_page_metadata", lambda: {})()
            if isinstance(page_meta, dict):
                if page_meta.get("subscribers"):
                    item.subscribers = page_meta["subscribers"]
                if page_meta.get("videos_count"):
                    item.videos_count = page_meta["videos_count"]
                if page_meta.get("avatar_url") and not item.avatar_url:
                    item.avatar_url = page_meta["avatar_url"]
                if page_meta.get("description") and not item.description:
                    item.description = page_meta["description"]
                self.queue_manager._save_queue()
        except Exception as meta_exc:
            logger.debug(f"[SERVICE] Live page metadata extraction update skipped: {meta_exc}")

    def reopen_browser(self) -> bool:
        if self.current_item and self.browser_launcher and not self.no_browser:
            return self.browser_launcher.open_channel(self.current_item.channel_url)
        return False

    def validate_and_save_email(self, email: str, force_duplicate: bool = False) -> Tuple[str, str, QueueSummary]:
        """
        Validates email, checks for duplicates, updates creators.csv, marks item COMPLETED,
        and advances to next creator.

        Returns:
            (status_code, message, queue_summary)
            status_code can be: "SUCCESS", "INVALID_EMAIL", "DUPLICATE_WARNING", "ERROR"
        """
        if not self.current_item:
            return "ERROR", "No active creator selected in research queue", self.get_summary()

        clean_email = str(email).strip()
        if not is_valid_email_syntax(clean_email):
            return "INVALID_EMAIL", "Please enter a valid email address (e.g. name@example.com)", self.get_summary()

        # Check duplicate email
        if not force_duplicate:
            dup = find_existing_creator_by_email(self.csv_path, clean_email, exclude_video_id=self.current_item.video_id)
            if dup:
                other_name = str(dup.get("channel_name", "")).strip() or str(dup.get("video_url", ""))
                return "DUPLICATE_WARNING", f"This email ({clean_email}) already exists for creator '{other_name}'", self.get_summary()

        # Update CSV
        ok = update_creator_email(self.csv_path, self.current_item.video_id, clean_email)
        if not ok:
            return "ERROR", f"Failed to update email in creators.csv for {self.current_item.channel_name}", self.get_summary()

        # Update persistent queue state
        self.queue_manager.mark_completed(self.current_item.video_id, clean_email)
        if hasattr(self, "completed_video_ids"):
            self.completed_video_ids.add(self.current_item.video_id)
        logger.info(f"[SERVICE] Saved email {clean_email} for {self.current_item.channel_name}")

        # Advance queue
        next_item, summary = self.start_next_creator()
        return "SUCCESS", f"Email saved for {clean_email}", summary

    def reject_creator(self) -> Tuple[str, str, QueueSummary]:
        """
        Rejects current creator, removes from creators.csv, marks item REJECTED,
        and advances to next creator.
        """
        if not self.current_item:
            return "ERROR", "No active creator selected in research queue", self.get_summary()

        v_id = self.current_item.video_id
        c_name = self.current_item.channel_name

        # Update persistent queue state
        self.queue_manager.mark_rejected(v_id)

        # Remove from CSV safely
        remove_creator_by_video_id(self.csv_path, v_id)
        logger.info(f"[SERVICE] Rejected creator {c_name} ({v_id}) and removed from creators.csv")

        # Advance queue
        next_item, summary = self.start_next_creator()
        return "SUCCESS", f"Rejected creator {c_name}", summary

    def on_browser_closed_event(self) -> None:
        """
        Callback invoked when research browser closes unexpectedly.
        Preserves creator in PENDING/RESEARCHING state without deleting data.
        """
        if self.current_item and self.current_item.status == QueueStatus.RESEARCHING:
            logger.info(f"[SERVICE] Research browser closed for {self.current_item.channel_name}. Data preserved in queue.")


def quick_has_pending_creators(csv_path: Path) -> bool:
    """Quickly checks if creators.csv has non-empty candidate rows without network calls."""
    if not csv_path.exists():
        return False
    try:
        content = csv_path.read_text(encoding="utf-8").strip()
        lines = [line for line in content.splitlines() if line.strip()]
        return len(lines) > 1
    except Exception:
        return True


def trigger_downstream_handoff_for_completed_creators(service: EmailResearchQueueService) -> dict:
    """
    Executes downstream production pipeline handoff for all creators completed in Email Research Queue.
    Guarantees handoff occurs exactly once per completed creator.
    """
    completed_vids = set(getattr(service, "completed_video_ids", set()))
    if not completed_vids:
        # Fallback: check creators.csv for candidates with non-empty valid emails
        try:
            from modules.csv_reader import load_all_creators
            creators = load_all_creators(service.csv_path)
            for c in creators:
                e = getattr(c, "email", "") or ""
                v_url = getattr(c, "video_url", "") or ""
                if e and "@" in e and is_valid_email_syntax(e):
                    m = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})", v_url)
                    vid = m.group(1) if m else ""
                    if vid:
                        completed_vids.add(vid)
        except Exception:
            pass

    stats = {
        "downstream_attempted": 0,
        "downstream_succeeded": 0,
        "downstream_failed": 0,
        "titan_drafts_created": 0,
    }

    if not completed_vids:
        logger.info("[DOWNSTREAM_HANDOFF] No completed creators ready for downstream pipeline handoff.")
        return stats

    from modules.pipeline import run_pipeline

    already_handed_off = getattr(service, "_handed_off_video_ids", set())

    for vid in list(completed_vids):
        if vid in already_handed_off:
            logger.info(f"[DOWNSTREAM_HANDOFF] Skipping duplicate handoff for video_id={vid}")
            continue

        already_handed_off.add(vid)
        stats["downstream_attempted"] += 1
        logger.info(f"[DOWNSTREAM_HANDOFF] ★ Handoff creator ({vid}) to downstream production pipeline...")

        try:
            pipe_summary = run_pipeline(
                csv_path=service.csv_path,
                video_id_filter=vid,
                max_attempts=1,
                concurrent=False,
                skip_drafts=False,
                dry_run=service.headless,
            )

            if pipe_summary and getattr(pipe_summary, "results", None):
                v_res = pipe_summary.results[0]
                if v_res.is_success:
                    stats["downstream_succeeded"] += 1
                    if v_res.email_draft_result and getattr(v_res.email_draft_result, "draft_id", None):
                        stats["titan_drafts_created"] += 1
                        logger.info(f"[DOWNSTREAM_HANDOFF] ★ Downstream pipeline SUCCESS for {vid}! Titan Draft ID: {v_res.email_draft_result.draft_id}")
                    else:
                        logger.info(f"[DOWNSTREAM_HANDOFF] ★ Downstream pipeline SUCCESS for {vid} (No draft ID).")
                else:
                    stats["downstream_failed"] += 1
                    logger.error(f"[DOWNSTREAM_HANDOFF] Downstream pipeline failed at stage '{v_res.failed_stage}': {v_res.error_message}")
            else:
                stats["downstream_failed"] += 1
        except Exception as exc:
            stats["downstream_failed"] += 1
            logger.error(f"[DOWNSTREAM_HANDOFF] Downstream pipeline exception for video_id={vid}: {exc}")

    setattr(service, "_handed_off_video_ids", already_handed_off)
    return stats


def launch_email_research_controller(
    csv_path: Path = DEFAULT_CSV_PATH,
    headless: bool = False,
    no_gui: bool = False,
) -> bool:
    """
    Initializes and starts the existing Email Research Queue & Controller UI.
    Reconciles pending creators from creators.csv and opens floating Tkinter GUI (or CLI fallback).
    Returns True if queue controller was launched with pending items, False otherwise.
    """
    from modules.email_research_queue.controller_ui import EmailResearchControllerCLI, EmailResearchControllerGUI

    c_path = Path(csv_path)
    service = EmailResearchQueueService(csv_path=c_path, headless=headless)

    if not quick_has_pending_creators(c_path):
        logger.info(f"[EMAIL_RESEARCH] No pending creators requiring research in {c_path}.")
        return False

    logger.info(f"[EMAIL_RESEARCH] Launching Email Research Queue controller.")
    if no_gui:
        service.initialize_queue()
        controller = EmailResearchControllerCLI(service)
    else:
        controller = EmailResearchControllerGUI(service)

    controller.start()

    # Automatically trigger downstream production pipeline handoff for completed creators
    logger.info("[EMAIL_RESEARCH] Workspace finished. Triggering downstream pipeline handoff for completed creators...")
    trigger_downstream_handoff_for_completed_creators(service)
    return True
