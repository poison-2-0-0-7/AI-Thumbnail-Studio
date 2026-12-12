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
        queue_manager: Optional[Any] = None,
        cohort_video_ids: Optional[Any] = None,
    ) -> None:
        self.csv_path = Path(csv_path)
        self.headless = headless
        self.cohort_video_ids = set(cohort_video_ids) if cohort_video_ids is not None else None
        if queue_manager is not None:
            self.queue_manager = queue_manager
            if self.cohort_video_ids and hasattr(self.queue_manager, "set_active_cohort"):
                self.queue_manager.set_active_cohort(self.cohort_video_ids)
        else:
            q_path = queue_path or (self.csv_path.parent / "email_searcher_queue.json")
            from modules.email_searcher_portal.queue_manager import EmailSearcherQueueManager
            self.queue_manager = EmailSearcherQueueManager(queue_path=q_path, cohort_video_ids=self.cohort_video_ids)
        self.no_browser = no_browser

        if not self.no_browser:
            self.browser_launcher = ResearchBrowserLauncher(
                profile_dir=profile_dir,
                headless=headless,
                on_browser_closed=self.on_browser_closed_event,
            )
        else:
            self.browser_launcher = None

        self.current_item: Optional[Any] = None
        self.is_completed: bool = False
        self._is_initialized: bool = False
        self.completed_video_ids: set[str] = set()
        self._handed_off_video_ids: set[str] = set()

    def initialize_queue(self) -> Any:
        """
        Reconciles queue state with creators.csv and returns summary.
        Prevents duplicate initialization within the same service session.
        """
        if self._is_initialized:
            logger.debug("[SERVICE] Queue already initialized, skipping duplicate reconciliation.")
            return self.queue_manager.get_summary()

        log_perf("queue_initialize_started")
        if hasattr(self.queue_manager, "reconcile_with_csv"):
            summary = self.queue_manager.reconcile_with_csv(self.csv_path)
        else:
            summary = self.queue_manager.get_summary()
        self._is_initialized = True
        total_n = getattr(summary, "total", 0)
        pending_n = getattr(summary, "pending", 0)
        log_perf("queue_initialize_completed", total=total_n, pending=pending_n)
        return summary

    def get_summary(self) -> Any:
        return self.queue_manager.get_summary()

    def get_fast_candidate_item(self) -> Tuple[Optional[Any], Any]:
        """Reads first pending candidate item from queue in <1ms without network oEmbed calls."""
        if not self._is_initialized:
            self.initialize_queue()

        if hasattr(self.queue_manager, "get_next_pending"):
            item = self.queue_manager.get_next_pending()
            if item:
                from modules.email_research_queue.queue_manager import enrich_queue_item_metadata
                enrich_queue_item_metadata(item)
                self.current_item = item
                return item, self.queue_manager.get_summary()

        if hasattr(self.queue_manager, "get_pending_items"):
            pending = self.queue_manager.get_pending_items()
            if pending:
                item = pending[0]
                from modules.email_research_queue.queue_manager import enrich_queue_item_metadata
                enrich_queue_item_metadata(item)
                self.current_item = item
                return item, self.queue_manager.get_summary()

        items = getattr(self.queue_manager, "items", [])
        if self.cohort_video_ids is not None:
            items = [it for it in items if getattr(it, "video_id", "") in self.cohort_video_ids]
        for item in items:
            st = getattr(item, "status", None)
            st_val = st.value if hasattr(st, "value") else str(st)
            if st_val in ("PENDING", "RESEARCHING", "SKIPPED"):
                from modules.email_research_queue.queue_manager import enrich_queue_item_metadata
                enrich_queue_item_metadata(item)
                self.current_item = item
                return item, self.queue_manager.get_summary()

        return None, self.queue_manager.get_summary()

    def prepare_next_creator(self) -> Tuple[Optional[Any], Any]:
        """
        Prepares next pending candidate item without blocking on browser navigation.
        Allows UI shell to open immediately.
        """
        from modules.email_research_queue.url_resolver import is_valid_channel_home_url, resolve_channel_home_url
        from modules.email_research_queue.queue_manager import enrich_queue_item_metadata

        while True:
            next_item = self.queue_manager.get_next_pending()

            if next_item is None:
                self.current_item = None
                self.is_completed = True
                if self.browser_launcher:
                    self.browser_launcher.close_browser()
                logger.info("[SERVICE] Email Research Queue complete! No pending creators remaining.")
                return None, self.queue_manager.get_summary()

            self.current_item = next_item
            # Resolve canonical YouTube channel home URL
            channel_home = resolve_channel_home_url(next_item)

            if not channel_home or not is_valid_channel_home_url(channel_home):
                c_url = getattr(next_item, "channel_url", "")
                if c_url and is_valid_channel_home_url(c_url):
                    channel_home = c_url
                else:
                    logger.warning(
                        f"[SERVICE][RESOLUTION_FAILED] Skipping creator '{next_item.channel_name}' (video_id={next_item.video_id}, video_url={next_item.video_url}): "
                        f"Could not resolve channel URL."
                    )
                    from modules.email_research_queue.models import QueueStatus
                    if hasattr(next_item, "status"):
                        next_item.status = QueueStatus.UNRESOLVED
                    next_item.updated_at = datetime.now(timezone.utc).isoformat()
                    if hasattr(self.queue_manager, "_save_queue"):
                        self.queue_manager._save_queue()
                    continue

            next_item.channel_url = channel_home
            enrich_queue_item_metadata(next_item)
            self.current_item = next_item
            if hasattr(self.queue_manager, "mark_researching"):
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

    def validate_and_save_email(
        self,
        email: str,
        source: str = "YouTube Channel About",
        notes: str = "",
        force_duplicate: bool = False,
    ) -> Tuple[str, str, Any]:
        """
        Validates email, checks for duplicates, updates creators.csv, marks item COMPLETED / MANUALLY_VERIFIED,
        and advances to next creator.

        Returns:
            (status_code, message, queue_summary)
            status_code can be: "SUCCESS", "INVALID_EMAIL", "DUPLICATE_WARNING", "ERROR"
        """
        if not self.current_item:
            return "ERROR", "No active creator selected in research queue", self.get_summary()

        clean_email = str(email).strip()
        if not is_valid_email_syntax(clean_email):
            return "INVALID_EMAIL", "Malformed email syntax. Must be in format user@domain.tld", self.get_summary()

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
        if hasattr(self.queue_manager, "mark_manually_verified"):
            self.queue_manager.mark_manually_verified(self.current_item.video_id, clean_email, source=source, evidence=notes, force=True)
        elif hasattr(self.queue_manager, "mark_completed"):
            self.queue_manager.mark_completed(self.current_item.video_id, clean_email)

        if hasattr(self, "completed_video_ids"):
            self.completed_video_ids.add(self.current_item.video_id)
        logger.info(f"[SERVICE] Saved email {clean_email} for {self.current_item.channel_name}")

        # Advance queue
        next_item, summary = self.start_next_creator()
        return "SUCCESS", f"Email saved for {clean_email}", summary

    def reject_creator(self, notes: str = "") -> Tuple[str, str, Any]:
        """
        Rejects current creator, removes from creators.csv, marks item REJECTED / NO_PUBLIC_EMAIL,
        and advances to next creator.
        """
        if not self.current_item:
            return "ERROR", "No active creator selected in research queue", self.get_summary()

        v_id = self.current_item.video_id
        c_name = self.current_item.channel_name

        # Update persistent queue state
        if hasattr(self.queue_manager, "mark_no_public_email"):
            self.queue_manager.mark_no_public_email(v_id, evidence=notes)
        elif hasattr(self.queue_manager, "mark_rejected"):
            self.queue_manager.mark_rejected(v_id)

        # Remove from CSV safely
        remove_creator_by_video_id(self.csv_path, v_id)
        logger.info(f"[SERVICE] Rejected creator {c_name} ({v_id}) and removed from creators.csv")

        # Advance queue
        next_item, summary = self.start_next_creator()
        return "SUCCESS", f"Rejected creator {c_name}", summary

    def skip_creator(self) -> Tuple[str, str, Any]:
        """
        Skips current creator without deleting, marks item SKIPPED in queue,
        and advances to next creator.
        """
        if not self.current_item:
            return "ERROR", "No active creator selected in research queue", self.get_summary()

        v_id = self.current_item.video_id
        c_name = self.current_item.channel_name

        # Update persistent queue state
        if hasattr(self.queue_manager, "mark_skipped"):
            self.queue_manager.mark_skipped(v_id)

        logger.info(f"[SERVICE] Skipped creator {c_name} ({v_id}) - preserved in queue.")

        # Advance queue
        next_item, summary = self.start_next_creator()
        return "SUCCESS", f"Skipped creator {c_name}", summary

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
    to_hand_off = [vid for vid in list(completed_vids) if vid not in already_handed_off]

    if not to_hand_off:
        logger.info("[DOWNSTREAM_HANDOFF] All completed creators have already been handed off.")
        return stats

    logger.info(f"[DOWNSTREAM_HANDOFF] ★ Concurrent handoff for {len(to_hand_off)} creators to downstream production pipeline: {to_hand_off}")
    for vid in to_hand_off:
        already_handed_off.add(vid)

    stats["downstream_attempted"] = len(to_hand_off)

    try:
        pipe_summary = run_pipeline(
            csv_path=service.csv_path,
            video_id_filter=to_hand_off,
            max_attempts=1,
            concurrent=True,
            gemini_workers=4,
            skip_drafts=False,
            dry_run=service.headless,
        )

        if pipe_summary and getattr(pipe_summary, "results", None):
            for v_res in pipe_summary.results:
                if v_res.is_success:
                    stats["downstream_succeeded"] += 1
                    if v_res.email_draft_result and getattr(v_res.email_draft_result, "draft_id", None):
                        stats["titan_drafts_created"] += 1
                        logger.info(f"[DOWNSTREAM_HANDOFF] ★ Downstream pipeline SUCCESS for {v_res.video_id}! Titan Draft ID: {v_res.email_draft_result.draft_id}")
                    else:
                        logger.info(f"[DOWNSTREAM_HANDOFF] ★ Downstream pipeline SUCCESS for {v_res.video_id} (No draft ID).")
                else:
                    stats["downstream_failed"] += 1
                    logger.error(f"[DOWNSTREAM_HANDOFF] Downstream pipeline failed for {v_res.video_id} at stage '{v_res.failed_stage}': {v_res.error_message}")
        else:
            stats["downstream_failed"] = len(to_hand_off)
    except Exception as exc:
        stats["downstream_failed"] = len(to_hand_off)
        logger.error(f"[DOWNSTREAM_HANDOFF] Downstream pipeline exception during concurrent handoff: {exc}")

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
