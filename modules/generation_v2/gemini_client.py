"""
modules/generation_v2/gemini_client.py
======================================

Gemini Integration client for Generation Engine V2.
Preserves existing authenticated profiles, provides isolated browser sessions,
account health checks, bounded polling, image extraction, and clean session cleanup.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from loguru import logger

from modules.config import (
    DEFAULT_GEMINI_DEBUG_DIR,
    GEMINI_GENERATION_TIMEOUT_SECONDS,
    GEMINI_LOGIN_TIMEOUT_SECONDS,
    GEMINI_MINIMIZE_WINDOW,
    GEMINI_WEB_URL,
    PROJECT_ROOT,
)
from modules.gemini_browser_automation import (
    capture_debug_snapshot,
    cleanup_gemini_thread_ui,
    ensure_authenticated,
    ensure_gemini_flash_mode,
    ensure_profile_lock_released,
    insert_prompt_and_submit,
    upload_source_and_assets,
    wait_for_generation_and_extract_image,
)
from modules.window_management import (
    get_worker_slot_window_rect,
    place_browser_window_on_current_desktop,
)


class GeminiBrowserSession:
    """Manages an isolated Playwright browser session for a single worker account."""

    def __init__(
        self,
        account_id: str,
        profile_dir: Path,
        headless: bool = False,
        minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
        debug_dir: Optional[Path] = None,
    ):
        self.account_id = account_id
        self.profile_dir = Path(profile_dir)
        self.headless = headless
        self.minimize_window = minimize_window
        self.debug_dir = debug_dir or DEFAULT_GEMINI_DEBUG_DIR
        self.debug_dir.mkdir(parents=True, exist_ok=True)

        self._playwright = None
        self._context = None
        self._page = None
        self._is_active = False

    def start_session(self) -> Tuple[bool, str]:
        """Launches isolated persistent Chromium context for this account."""
        if self._is_active and self._page and not self._page.is_closed():
            return True, "Session already active"

        try:
            from playwright.sync_api import sync_playwright

            ensure_profile_lock_released(self.profile_dir)
            self._playwright = sync_playwright().start()

            launch_args = [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-infobars",
                "--disable-features=TranslateUI",
            ]
            if self.minimize_window:
                slot_x, slot_y, slot_w, slot_h = get_worker_slot_window_rect(self.account_id or self.profile_dir)
                launch_args.extend([
                    f"--window-position={slot_x},{slot_y}",
                    f"--window-size={slot_w},{slot_h}",
                    "--no-first-run",
                    "--no-default-browser-check",
                ])

            ignore_default_args = ["--enable-automation"]

            try:
                self._context = self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    channel="chrome",
                    headless=self.headless,
                    args=launch_args,
                    ignore_default_args=ignore_default_args,
                    viewport={"width": 1366, "height": 850},
                )
            except Exception as chrome_exc:
                logger.warning(f"[GEMINI_V2][{self.account_id}] Chrome channel launch failed ({chrome_exc}); falling back to Chromium...")
                ensure_profile_lock_released(self.profile_dir)
                self._context = self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    headless=self.headless,
                    args=launch_args,
                    ignore_default_args=ignore_default_args,
                    viewport={"width": 1366, "height": 850},
                )

            if self.minimize_window and sys.platform == "win32":
                place_browser_window_on_current_desktop(self.profile_dir, self.account_id)

            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
            self._page.goto(GEMINI_WEB_URL, timeout=60000, wait_until="domcontentloaded")
            time.sleep(1.5)
            self._is_active = True
            return True, "Session launched successfully"

        except Exception as exc:
            self.close()
            return False, f"Failed to start browser session: {exc}"

    def check_authentication(self, profile_dir: Optional[Path] = None) -> Tuple[bool, str]:
        """Verifies that the browser profile is authenticated to Gemini."""
        if not self._page or self._page.is_closed():
            ok, msg = self.start_session()
            if not ok:
                return False, msg

        target_prof = profile_dir or self.profile_dir
        is_authed = ensure_authenticated(
            self._page,
            login_timeout_seconds=GEMINI_LOGIN_TIMEOUT_SECONDS,
            browser_profile_dir=target_prof,
        )
        if not is_authed:
            return False, f"Account {self.account_id} not signed in"

        # Verify flash mode
        flash_ok, flash_msg = ensure_gemini_flash_mode(self._page)
        if not flash_ok:
            return False, f"Flash mode unverified: {flash_msg}"

        return True, "Authenticated and ready"

    def reset_conversation(self) -> bool:
        """Starts a clean conversation state."""
        if not self._page or self._page.is_closed():
            return False
        try:
            new_chat_btn = self._page.locator('button[aria-label*="New chat" i], a[href="/app"], a[href*="/app"]').first
            if new_chat_btn.is_visible(timeout=1000):
                new_chat_btn.click()
                time.sleep(1.0)
                return True
        except Exception:
            pass
        try:
            self._page.goto(GEMINI_WEB_URL, timeout=30000, wait_until="domcontentloaded")
            time.sleep(1.0)
            return True
        except Exception:
            return False

    def upload_reference_image(self, thumbnail_path: Path, timeout_seconds: float = 30.0) -> Tuple[bool, str, str]:
        """Uploads source thumbnail reference to Gemini."""
        if not self._page or self._page.is_closed():
            ok, msg = self.start_session()
            if not ok:
                return False, "", msg

        is_uploaded, uploaded_ids, failed_ids = upload_source_and_assets(
            page=self._page,
            thumbnail_path=thumbnail_path,
        )
        if not is_uploaded:
            return False, "", f"Failed to upload reference image: {failed_ids}"
        return True, "uploaded", "Thumbnail uploaded successfully"

    def submit_prompt(
        self,
        prompt: str,
        timeout_seconds: float = 30.0,
        video_id: Optional[str] = None,
        qa_dir: Optional[Path] = None,
    ) -> Tuple[bool, str]:
        """Submits image generation prompt."""
        if video_id and str(video_id).strip():
            from modules.gemini_submission_ledger import authorize_gemini_submission
            auth_res = authorize_gemini_submission(video_id=str(video_id).strip(), qa_dir=qa_dir, allow_artifact_recovery=False)
            if auth_res.is_policy_blocked:
                return False, auth_res.reason

        if not self._page or self._page.is_closed():
            ok, msg = self.start_session()
            if not ok:
                return False, msg

        submitted = insert_prompt_and_submit(self._page, prompt, video_id=video_id, qa_dir=qa_dir)
        if not submitted:
            return False, "Failed to insert prompt and submit"
        return True, "Prompt submitted"

    def wait_for_generation(self, timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS) -> Tuple[bool, str]:
        """Monitors for generation completion."""
        # Completion check is handled during image extraction
        return True, "Generation completed"

    def extract_image(self, dest_path: Path, timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS) -> Tuple[bool, Optional[Path], str]:
        """Extracts generated image to dest_path."""
        if not self._page or self._page.is_closed():
            return False, None, "No active page to extract image"

        img_ok, saved_path, img_msg = wait_for_generation_and_extract_image(
            self._page,
            dest_path=dest_path,
            timeout_seconds=timeout_seconds,
            debug_dir=self.debug_dir,
        )
        if not img_ok or not saved_path:
            return False, None, f"Image extraction failed: {img_msg}"

        try:
            cleanup_gemini_thread_ui(self._page, account_id=self.account_id)
        except Exception:
            pass

        return True, saved_path, "Image extracted successfully"

    def close(self) -> None:
        """Closes browser context and Playwright process cleanly."""
        self._is_active = False
        if self._context:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        if self._playwright:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        self._page = None
        ensure_profile_lock_released(self.profile_dir)
