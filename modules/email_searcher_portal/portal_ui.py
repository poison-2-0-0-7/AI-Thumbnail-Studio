"""
modules/email_searcher_portal/portal_ui.py
==========================================
Email Searcher Portal UI & CLI interfaces for manual creator email research.
Launches the Creator Outreach Workspace (split-screen embedded Playwright YouTube browser
and dark AI Thumbnail Studio control dashboard) for reviewing and verifying public creator emails.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from loguru import logger

from modules.config import DEFAULT_CSV_PATH
from modules.email_searcher_portal.models import (
    EmailSearcherItem,
    EmailSearcherStatus,
)
from modules.email_searcher_portal.queue_manager import EmailSearcherQueueManager
from modules.email_searcher_portal.validation import (
    VALID_EMAIL_SOURCES,
    validate_manual_email,
)


class EmailSearcherPortalGUI:
    """Creator Outreach Workspace GUI (Email Searcher Portal)."""

    def __init__(
        self,
        queue_manager: EmailSearcherQueueManager,
        on_complete: Optional[Callable[[], None]] = None,
        csv_path: Optional[Path] = None,
        headless: bool = False,
        no_browser: bool = False,
        cohort_video_ids: Optional[Any] = None,
    ) -> None:
        self.queue_manager = queue_manager
        self.on_complete = on_complete
        self.csv_path = Path(csv_path or DEFAULT_CSV_PATH)
        self.headless = headless
        self.no_browser = no_browser
        self.cohort_video_ids = set(cohort_video_ids) if cohort_video_ids is not None else None
        if self.cohort_video_ids and hasattr(self.queue_manager, "set_active_cohort"):
            self.queue_manager.set_active_cohort(self.cohort_video_ids)
        self.controller: Optional[Any] = None

    def start(self) -> None:
        """Initializes and runs the Creator Outreach Workspace loop."""
        pending_items = self.queue_manager.get_pending_items()
        if not pending_items:
            logger.info("[EMAIL_SEARCHER_PORTAL] No pending items in queue. Workspace closing.")
            if self.on_complete:
                self.on_complete()
            return

        from modules.email_research_queue.service import EmailResearchQueueService
        from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

        service = EmailResearchQueueService(
            csv_path=self.csv_path,
            queue_manager=self.queue_manager,
            headless=self.headless,
            no_browser=self.no_browser,
            cohort_video_ids=self.cohort_video_ids,
        )
        try:
            self.controller = EmailResearchControllerGUI(service=service)
            self.controller.start()
        finally:
            self.controller = None
            import gc
            gc.collect()

        if self.on_complete:
            try:
                self.on_complete()
            except Exception as exc:
                logger.debug(f"[EMAIL_SEARCHER_PORTAL] on_complete callback error: {exc}")


class EmailSearcherCLI:
    """CLI / programmatic interface for Email Searcher review."""

    def __init__(self, queue_manager: EmailSearcherQueueManager) -> None:
        self.queue_manager = queue_manager

    def run_interactive(self) -> None:
        pending = self.queue_manager.get_pending_items()
        if not pending:
            print("[EMAIL SEARCHER] No unresolved creators in queue.")
            return

        print(f"\n[EMAIL SEARCHER PORTAL] {len(pending)} unresolved creator(s) in queue.")
        for idx, item in enumerate(pending, 1):
            print("=" * 60)
            print(f"[{idx}/{len(pending)}] {item.channel_name} | '{item.title}'")
            print(f"Video URL   : {item.video_url}")
            print(f"State       : {item.contact_state}")
            print(f"Alternate   : {item.alternate_routes}")
            print(f"Rejection   : {item.rejection_reason or 'No public email found'}")
            print("=" * 60)
            print("Actions: [1] Enter Email  [2] Mark NO PUBLIC EMAIL  [3] Skip  [4] Done")

            try:
                choice = input("Select Action (1/2/3/4): ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\n[!] Exiting Email Searcher queue.")
                break

            if choice == "1":
                try:
                    email = input("Public Business Email: ").strip()
                    source = input("Source (YouTube Channel About/Instagram/Website Contact/Twitter/Other) [YouTube Channel About]: ").strip() or "YouTube Channel About"
                    evidence = input("Evidence/Notes (optional): ").strip()
                except (KeyboardInterrupt, EOFError):
                    break
                ok, msg = self.queue_manager.mark_manually_verified(item.video_id, email, source, evidence)
                print(f"Result: {msg}")
            elif choice == "2":
                try:
                    evidence = input("Reason/Evidence (optional): ").strip()
                except (KeyboardInterrupt, EOFError):
                    break
                ok, msg = self.queue_manager.mark_no_public_email(item.video_id, evidence=evidence)
                print(f"Result: {msg}")
            elif choice == "3":
                ok, msg = self.queue_manager.mark_skipped(item.video_id)
                print(f"Result: {msg}")
            elif choice == "4":
                print("Exiting Email Searcher queue...")
                break
