"""
youtube_business_email.py
==========================
Dedicated Playwright-based browser resolver for YouTube Channel About-page business emails
with multi-account rotation (4-account pool) and persistent profile management.

Key Capabilities:
- Multi-Account Profile Pool: Rotates across 4 persistent Google browser profiles (account_1 to account_4).
- Automatic Quota Rotation: When an account hits YouTube's daily reveal limit (~10-15/day), it automatically rotates to the next profile.
- Zero-Click Auto-Pass: Established Google profiles auto-clear the verification check on button click.
- Legitimate UI interaction:
  1. Navigate to Channel About page/dialog
  2. Detect "View email address" control
  3. Request email reveal
  4. Detect verification/reCAPTCHA and wait for legitimate completion
  5. Extract & validate revealed email address
- Login CLI helper: `python -m modules.module_0.email_find.youtube_business_email --login <1-4>`
"""

from __future__ import annotations

import argparse
from enum import Enum
import re
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from loguru import logger
from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from modules.config import (
    MODULE0_BROWSER_ACCOUNTS_COUNT,
    MODULE0_BROWSER_HEADLESS,
    MODULE0_BROWSER_PROFILES_DIR,
    MODULE0_ELEMENT_TIMEOUT_SECONDS,
    MODULE0_PAGE_NAV_TIMEOUT_SECONDS,
    MODULE0_VERIFICATION_TIMEOUT_SECONDS,
)
from modules.control_center.pipeline_state import sanitize_browser_profile_locks_and_crash_state
from modules.models import CandidateVideo, CreatorContact
from modules.module_0.email_find.public_email_finder import (
    EMAIL_EXTRACT_REGEX,
    is_valid_creator_email,
)


import asyncio


def _run_in_isolated_thread(target_fn, *args, **kwargs):
    """
    Executes target_fn in a dedicated thread free of running asyncio event loops.
    Prevents 'Playwright Sync API inside the asyncio loop' errors when invoked
    from async or asyncio execution contexts.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None and loop.is_running():
        result_holder = {}
        exception_holder = {}

        def worker():
            try:
                result_holder["res"] = target_fn(*args, **kwargs)
            except Exception as exc:
                exception_holder["exc"] = exc

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        thread.join()

        if "exc" in exception_holder:
            raise exception_holder["exc"]
        return result_holder.get("res")
    else:
        return target_fn(*args, **kwargs)


class YouTubeBusinessEmailStatus(str, Enum):
    """Structured status outcomes for YouTube About business email resolution."""

    BUSINESS_EMAIL_FOUND = "BUSINESS_EMAIL_FOUND"
    NO_BUSINESS_EMAIL = "NO_BUSINESS_EMAIL"
    VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED"
    VERIFICATION_TIMEOUT = "VERIFICATION_TIMEOUT"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    PAGE_LOAD_ERROR = "PAGE_LOAD_ERROR"
    BROWSER_LAUNCH_ERROR = "BROWSER_LAUNCH_ERROR"
    NAVIGATION_ERROR = "NAVIGATION_ERROR"
    YOUTUBE_ERROR = "YOUTUBE_ERROR"
    EMAIL_EXTRACTION_ERROR = "EMAIL_EXTRACTION_ERROR"
    INVALID_EMAIL = "INVALID_EMAIL"


class YouTubeBusinessEmailResult:
    """Structured container returned by YouTube business email resolution."""

    def __init__(
        self,
        status: YouTubeBusinessEmailStatus,
        contact: Optional[CreatorContact] = None,
        raw_email: Optional[str] = None,
        reason: Optional[str] = None,
        account_index: int = 1,
        verification_occurred: bool = False,
        view_email_control_present: bool = False,
    ) -> None:
        self.status = status
        self.contact = contact
        self.raw_email = raw_email
        self.reason = reason
        self.account_index = account_index
        self.verification_occurred = verification_occurred
        self.view_email_control_present = view_email_control_present

    @property
    def has_email(self) -> bool:
        return self.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND and bool(
            self.contact and self.contact.email
        )

    def __repr__(self) -> str:
        return (
            f"YouTubeBusinessEmailResult(status={self.status.value}, "
            f"email={self.contact.email if self.contact else None}, "
            f"account={self.account_index}, reason={self.reason})"
        )


class YouTubeBusinessEmailResolver:
    """
    Automates YouTube Channel About-page business email extraction using a 4-account persistent browser pool.
    """

    def __init__(
        self,
        profiles_root_dir: Path = MODULE0_BROWSER_PROFILES_DIR,
        accounts_count: int = MODULE0_BROWSER_ACCOUNTS_COUNT,
        headless: bool = MODULE0_BROWSER_HEADLESS,
        nav_timeout_seconds: float = MODULE0_PAGE_NAV_TIMEOUT_SECONDS,
        element_timeout_seconds: float = MODULE0_ELEMENT_TIMEOUT_SECONDS,
        verification_timeout_seconds: float = MODULE0_VERIFICATION_TIMEOUT_SECONDS,
    ) -> None:
        self.profiles_root_dir = Path(profiles_root_dir)
        self.accounts_count = max(1, accounts_count)
        self.headless = headless
        self.nav_timeout = int(nav_timeout_seconds * 1000)
        self.element_timeout = int(element_timeout_seconds * 1000)
        self.verification_timeout_seconds = verification_timeout_seconds

        self._active_account_idx = 0
        self._account_reveal_counts: Dict[int, int] = {i: 0 for i in range(self.accounts_count)}
        self._quota_exhausted_accounts: set[int] = set()

        self._local = threading.local()
        self._global_lock = threading.Lock()
        self._all_sessions: List[Tuple[Playwright, BrowserContext]] = []
        self._is_closed = False

    def _get_active_profile_dir(self) -> Path:
        """Return profile directory for the currently active account index."""
        with self._global_lock:
            idx = self._active_account_idx
        p_dir = self.profiles_root_dir / f"account_{idx + 1}"
        p_dir.mkdir(parents=True, exist_ok=True)
        return p_dir

    def rotate_to_next_account(self, mark_quota_exhausted: bool = False) -> int:
        """Rotate to the next available account profile in the pool."""
        with self._global_lock:
            if mark_quota_exhausted:
                self._quota_exhausted_accounts.add(self._active_account_idx)
                logger.warning(
                    f"[YOUTUBE_BUSINESS_EMAIL] Account #{self._active_account_idx + 1} daily quota exhausted. Rotating..."
                )

            # Find next non-exhausted account
            for step in range(1, self.accounts_count + 1):
                next_idx = (self._active_account_idx + step) % self.accounts_count
                if next_idx not in self._quota_exhausted_accounts or len(self._quota_exhausted_accounts) >= self.accounts_count:
                    self._active_account_idx = next_idx
                    break

            logger.info(
                f"[YOUTUBE_BUSINESS_EMAIL] Switched to active browser profile Account #{self._active_account_idx + 1}"
            )
            # Reset thread local context so next call re-initializes with the new account
            if hasattr(self._local, "context") and self._local.context is not None:
                try:
                    self._local.context.close()
                except Exception:
                    pass
                self._local.context = None
            return self._active_account_idx + 1

    def _clean_profile_locks(self, p_dir: Path) -> None:
        """Removes stale Chromium lock files from profile directory if present."""
        if not p_dir.exists():
            return
        for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "LOCK"):
            lf = p_dir / lock_name
            if lf.exists() or lf.is_symlink():
                try:
                    if lf.is_dir():
                        shutil.rmtree(lf, ignore_errors=True)
                    else:
                        lf.unlink(missing_ok=True)
                except Exception as exc:
                    logger.debug(f"[YOUTUBE_BUSINESS_EMAIL] Lock cleanup notice ({lock_name}): {exc}")

    def close_active_thread_session(self) -> None:
        """Safely closes the active thread's Playwright context and stops Playwright instance."""
        if hasattr(self._local, "context") and self._local.context is not None:
            try:
                self._local.context.close()
            except Exception:
                pass
            self._local.context = None
        if hasattr(self._local, "playwright") and self._local.playwright is not None:
            try:
                self._local.playwright.stop()
            except Exception:
                pass
            self._local.playwright = None

    def _ensure_browser_context(self) -> BrowserContext:
        """Lazily initialize thread-confined Playwright session with the active account profile."""
        if hasattr(self._local, "context") and self._local.context is not None:
            return self._local.context

        profile_dir = self._get_active_profile_dir()
        self._clean_profile_locks(profile_dir)
        sanitize_browser_profile_locks_and_crash_state(profile_dir)

        thread_id = threading.get_ident()
        pw = sync_playwright().start()

        launch_args = [
            "--disable-infobars",
            "--disable-dev-shm-usage",
            "--disable-session-crashed-bubble",
            "--hide-crash-restore-bubble",
        ]

        ignore_flags = ["--enable-automation"]
        if sys.platform == "win32" and os.getenv("TAI_NO_SANDBOX") != "1":
            ignore_flags.append("--no-sandbox")

        fallback_dir = profile_dir.parent / f"{profile_dir.name}_fallback"
        fallback_dir.mkdir(parents=True, exist_ok=True)
        self._clean_profile_locks(fallback_dir)
        sanitize_browser_profile_locks_and_crash_state(fallback_dir)

        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=self.headless,
                channel="chrome",
                args=launch_args,
                ignore_default_args=ignore_flags,
                viewport={"width": 1280, "height": 800},
            )
            logger.info(
                f"[YOUTUBE_BUSINESS_EMAIL] Launched Chrome persistent context for Account #{self._active_account_idx + 1} (thread={thread_id})"
            )
        except Exception as exc:
            logger.warning(
                f"[YOUTUBE_BUSINESS_EMAIL] System Chrome launch failed ({exc}), attempting isolated bundled Chromium fallback..."
            )
            try:
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(fallback_dir),
                    headless=self.headless,
                    args=launch_args,
                    ignore_default_args=ignore_flags,
                    viewport={"width": 1280, "height": 800},
                )
            except Exception as exc2:
                logger.error(f"[YOUTUBE_BUSINESS_EMAIL] All persistent browser launch attempts failed: {exc2}")
                pw.stop()
                raise RuntimeError(f"Browser persistent context launch failure: {exc2}") from exc2

        self._local.playwright = pw
        self._local.context = ctx

        with self._global_lock:
            self._all_sessions.append((pw, ctx))

        return ctx

    def is_account_authenticated(self, account_number: Optional[int] = None) -> bool:
        """Check if active or specified account profile has saved authentication session data."""
        idx = (account_number - 1) if account_number is not None else self._active_account_idx
        p_dir = self.profiles_root_dir / f"account_{idx + 1}"
        return is_account_profile_authenticated(p_dir)

    def resolve_business_email(
        self,
        candidate: CandidateVideo,
        channel_url: Optional[str] = None,
        page_override: Optional[Page] = None,
    ) -> YouTubeBusinessEmailResult:
        """
        Public entrypoint to resolve business email.
        Safely isolates sync Playwright execution if called from an asyncio loop thread.
        """
        return _run_in_isolated_thread(
            self._resolve_business_email_impl,
            candidate=candidate,
            channel_url=channel_url,
            page_override=page_override,
        )

    def _multi_strategy_email_extraction(self, page: Page) -> Optional[str]:
        """
        Execute multi-strategy email extraction across modal, mailto links, visible text, and DOM:
        Strategy A: View Email dialog/modal container text (#details-container, #business-email, etc.)
        Strategy B: mailto: links (a[href^='mailto:'])
        Strategy C: Visible email text in dialog/modal elements
        Strategy D: Regex scan across DOM text
        """
        try:
            import urllib.parse

            # Strategy B: mailto: links & redirect query emails
            all_links = page.locator("a[href]").all()
            for elem in all_links:
                try:
                    href = elem.get_attribute("href") or ""
                    if "mailto:" in href.lower():
                        raw = href.split("mailto:")[1].split("?")[0].strip()
                        if is_valid_creator_email(raw):
                            return raw.lower()
                    elif "redirect?" in href.lower() or "q=" in href.lower():
                        parsed = urllib.parse.urlparse(href)
                        qs = urllib.parse.parse_qs(parsed.query)
                        if "q" in qs:
                            for q_val in qs["q"]:
                                unquoted_q = urllib.parse.unquote(q_val).strip()
                                if is_valid_creator_email(unquoted_q):
                                    return unquoted_q.lower()
                except Exception:
                    continue

            # Strategy A & C: Modal / Dialog specific text elements & Link View Models
            modal_locators = [
                "#details-container",
                "#business-email",
                "ytd-channel-about-metadata-renderer",
                "ytd-sheet-view-model",
                "#about-container",
                "yt-formatted-string#email",
                "#email-btn",
                "#view-email-button",
                "tp-yt-paper-dialog",
                "yt-channel-external-link-view-model",
                "ytd-channel-external-link-renderer",
                "#links-section",
                "#link-list-container",
            ]
            for loc in modal_locators:
                try:
                    texts = page.locator(loc).all_text_contents()
                    combined = " ".join(texts)
                    matches = EMAIL_EXTRACT_REGEX.findall(combined)
                    for m in matches:
                        if is_valid_creator_email(m):
                            return m.strip().lower()
                except Exception:
                    continue

            # Strategy D: Page-wide body text scan
            try:
                body_text = page.locator("body").inner_text(timeout=1000)
                matches = EMAIL_EXTRACT_REGEX.findall(body_text)
                for m in matches:
                    if is_valid_creator_email(m):
                        return m.strip().lower()
            except Exception:
                pass

        except Exception as exc:
            logger.debug(f"[YOUTUBE_BUSINESS_EMAIL] Exception during multi-strategy email extraction: {exc}")

        return None

    def _execute_single_extraction_attempt(
        self,
        page: Page,
        about_url: str,
        candidate: CandidateVideo,
        attempt: int,
        max_attempts: int,
    ) -> YouTubeBusinessEmailResult:
        """
        Perform a single complete reveal/extraction cycle for the candidate.
        """
        try:
            # 1. Ensure navigation to canonical About URL
            current_url = page.url or ""
            if not current_url or ("about:blank" not in current_url and "data:" not in current_url and about_url not in current_url):
                try:
                    page.goto(about_url, timeout=self.nav_timeout, wait_until="domcontentloaded")
                    page.wait_for_timeout(1000)
                except Exception as exc:
                    return YouTubeBusinessEmailResult(
                        status=YouTubeBusinessEmailStatus.PAGE_LOAD_ERROR,
                        reason=f"Failed to navigate to About URL: {exc}",
                        account_index=self._active_account_idx + 1,
                    )

            # 2. Ensure About section/dialog is open
            self._ensure_about_section_open(page)

            # 3. Pre-click check: is email already directly visible?
            directly_exposed = self._multi_strategy_email_extraction(page)
            if directly_exposed and is_valid_creator_email(directly_exposed):
                logger.info(
                    f"[YOUTUBE_BUSINESS_EMAIL] Business email directly exposed for {candidate.channel_name}: {directly_exposed}"
                )
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                    contact=CreatorContact(
                        email=directly_exposed,
                        source="youtube_business_email",
                        confidence_score=0.95,
                        raw_snippet=f"YouTube About business email: {directly_exposed}",
                    ),
                    raw_email=directly_exposed,
                    account_index=self._active_account_idx + 1,
                )

            # 4. Locate "View email address" control
            email_btn_selector = (
                "button:has-text('View email address'), "
                "yt-button-shape:has-text('View email address'), "
                "ytd-button-renderer:has-text('View email address'), "
                "tp-yt-paper-button:has-text('View email address'), "
                "yt-formatted-string:has-text('View email address'), "
                "button[aria-label*='View email' i], "
                "button[aria-label*='email address' i], "
                "#business-email-button, "
                "#email-btn, "
                "#view-email-button"
            )
            email_btn = page.locator(email_btn_selector).first
            try:
                has_btn = email_btn.is_visible(timeout=self.element_timeout)
            except Exception:
                has_btn = False

            # Bounded hydration check: if button not immediately visible, allow About page dynamic components to hydrate
            if not has_btn:
                start_w = time.time()
                while time.time() - start_w < 3.0:
                    try:
                        if email_btn.is_visible(timeout=500):
                            has_btn = True
                            break
                    except Exception:
                        pass
                    try:
                        page.wait_for_timeout(300)
                    except Exception:
                        break

            if not has_btn:
                # Re-check if email text became directly exposed during hydration
                exposed_after_hydration = self._multi_strategy_email_extraction(page)
                if exposed_after_hydration and is_valid_creator_email(exposed_after_hydration):
                    return YouTubeBusinessEmailResult(
                        status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                        contact=CreatorContact(
                            email=exposed_after_hydration,
                            source="youtube_business_email",
                            confidence_score=0.95,
                            raw_snippet=f"YouTube About business email: {exposed_after_hydration}",
                        ),
                        raw_email=exposed_after_hydration,
                        account_index=self._active_account_idx + 1,
                        view_email_control_present=True,
                    )

                if self._is_quota_limit_reached(page):
                    self.rotate_to_next_account(mark_quota_exhausted=True)
                    return YouTubeBusinessEmailResult(
                        status=YouTubeBusinessEmailStatus.QUOTA_EXHAUSTED,
                        reason="YouTube daily request limit reached on current account",
                        account_index=self._active_account_idx + 1,
                    )

                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
                    reason="NO_YOUTUBE_BUSINESS_EMAIL",
                    account_index=self._active_account_idx + 1,
                    view_email_control_present=False,
                )

            # 5. Click "View email address" button
            logger.info(
                f"[YOUTUBE_BUSINESS_EMAIL] Attempt {attempt}/{max_attempts}: Clicking 'View email address' for {candidate.channel_name}..."
            )
            try:
                email_btn.click(timeout=self.element_timeout)
            except Exception as exc:
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.YOUTUBE_ERROR,
                    reason=f"Failed to click View email address button: {exc}",
                    account_index=self._active_account_idx + 1,
                    view_email_control_present=True,
                )

            # 6. Check for quota exhaustion post-click
            if self._is_quota_limit_reached(page):
                self.rotate_to_next_account(mark_quota_exhausted=True)
                return YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.QUOTA_EXHAUSTED,
                    reason="YouTube daily request limit reached after button click",
                    account_index=self._active_account_idx + 1,
                    view_email_control_present=True,
                )

            # 7. Check for verification / reCAPTCHA challenge
            verification_detected = self._is_verification_present(page)
            if verification_detected:
                logger.info(
                    f"[YOUTUBE_BUSINESS_EMAIL] Verification challenge detected for {candidate.channel_name}. Waiting for completion..."
                )
                verified_ok = self._wait_for_verification_completion(page)
                if not verified_ok:
                    return YouTubeBusinessEmailResult(
                        status=YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT,
                        verification_occurred=True,
                        reason="VERIFICATION_TIMEOUT",
                        account_index=self._active_account_idx + 1,
                        view_email_control_present=True,
                    )

                submit_btn = page.locator(
                    "button:has-text('Submit'), yt-button-shape:has-text('Submit'), ytd-button-renderer:has-text('Submit')"
                ).first
                try:
                    if submit_btn.is_visible(timeout=2000):
                        submit_btn.click(timeout=2000)
                        page.wait_for_timeout(1000)
                except Exception:
                    pass

            # 8. Dynamic Polling for Revealed Email Post-Click (0.5s -> 1.0s -> 1.5s)
            poll_intervals = [0.5, 1.0, 1.5]
            for delay in poll_intervals:
                page.wait_for_timeout(int(delay * 1000))
                extracted_email = self._multi_strategy_email_extraction(page)
                if extracted_email:
                    clean_email = extracted_email.strip().lower()
                    if is_valid_creator_email(clean_email):
                        with self._global_lock:
                            self._account_reveal_counts[self._active_account_idx] = (
                                self._account_reveal_counts.get(self._active_account_idx, 0) + 1
                            )
                            reveals = self._account_reveal_counts[self._active_account_idx]

                        return YouTubeBusinessEmailResult(
                            status=YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND,
                            contact=CreatorContact(
                                email=clean_email,
                                source="youtube_business_email",
                                confidence_score=0.95,
                                raw_snippet=f"YouTube About business email: {clean_email}",
                            ),
                            raw_email=clean_email,
                            verification_occurred=verification_detected,
                            account_index=self._active_account_idx + 1,
                            view_email_control_present=True,
                        )
                    else:
                        return YouTubeBusinessEmailResult(
                            status=YouTubeBusinessEmailStatus.INVALID_EMAIL,
                            raw_email=clean_email,
                            verification_occurred=verification_detected,
                            reason=f"Extracted email '{clean_email}' failed domain or format validation",
                            account_index=self._active_account_idx + 1,
                            view_email_control_present=True,
                        )

            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
                verification_occurred=verification_detected,
                reason="Business email was not revealed after clicking 'View email address' and polling DOM",
                account_index=self._active_account_idx + 1,
                view_email_control_present=True,
            )

        except Exception as exc:
            logger.warning(
                f"[YOUTUBE_BUSINESS_EMAIL] Exception during extraction attempt {attempt} for {candidate.channel_name}: {exc}"
            )
            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
                reason=f"Attempt {attempt} exception: {exc}",
                account_index=self._active_account_idx + 1,
            )

    def _resolve_business_email_impl(
        self,
        candidate: CandidateVideo,
        channel_url: Optional[str] = None,
        page_override: Optional[Page] = None,
    ) -> YouTubeBusinessEmailResult:
        """
        Navigate to creator's YouTube About page/dialog, interact with the business email UI,
        handle verification, and extract the verified email with up to 3 total retries.
        """
        target_channel_url = (channel_url or candidate.channel_url or "").strip()
        if not target_channel_url and candidate.channel_id and candidate.channel_id.startswith("UC"):
            target_channel_url = f"https://www.youtube.com/channel/{candidate.channel_id}"

        if not target_channel_url or "/watch" in target_channel_url.lower() or "v=" in target_channel_url.lower():
            from modules.module_0.email_find.public_email_finder import resolve_canonical_channel_url
            resolved = resolve_canonical_channel_url(candidate)
            if resolved:
                target_channel_url = resolved

        if not target_channel_url or "/watch" in target_channel_url.lower() or "v=" in target_channel_url.lower():
            logger.warning(
                f"[EMAIL_DISCOVERY][RETRY] creator='{candidate.channel_name}' video_id={candidate.video_id} Invalid channel URL '{target_channel_url}'"
            )
            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.NAVIGATION_ERROR,
                reason=f"Invalid or missing creator channel URL: '{target_channel_url}'",
                account_index=self._active_account_idx + 1,
            )

        about_url = self._format_about_url(target_channel_url)
        if not about_url:
            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.NAVIGATION_ERROR,
                reason=f"Could not format About URL from channel URL: '{target_channel_url}'",
                account_index=self._active_account_idx + 1,
            )

        max_attempts = 3
        last_result = None
        page = page_override
        should_close_page = (page_override is None)
        view_email_control_confirmed_present = False

        for attempt in range(1, max_attempts + 1):
            logger.info(
                f"[EMAIL_DISCOVERY][RETRY] creator='{candidate.channel_name}' video_id={candidate.video_id} attempt={attempt}/{max_attempts} stage=VIEW_EMAIL status=STARTED"
            )

            try:
                if page is None or page.is_closed():
                    context = self._ensure_browser_context()
                    page = context.new_page()
                    should_close_page = True
            except Exception as b_exc:
                logger.error(
                    f"[EMAIL_DISCOVERY][RETRY] creator='{candidate.channel_name}' video_id={candidate.video_id} attempt={attempt}/{max_attempts} stage=BROWSER_INIT status=FAILED reason='{b_exc}'"
                )
                last_result = YouTubeBusinessEmailResult(
                    status=YouTubeBusinessEmailStatus.BROWSER_LAUNCH_ERROR,
                    reason=f"Browser context launch failure: {b_exc}",
                    account_index=self._active_account_idx + 1,
                )
                page = None
                continue

            attempt_res = self._execute_single_extraction_attempt(
                page=page,
                about_url=about_url,
                candidate=candidate,
                attempt=attempt,
                max_attempts=max_attempts,
            )

            last_result = attempt_res
            if attempt_res.view_email_control_present:
                view_email_control_confirmed_present = True

            if attempt_res.status == YouTubeBusinessEmailStatus.BUSINESS_EMAIL_FOUND and attempt_res.has_email:
                email = attempt_res.contact.email if attempt_res.contact else attempt_res.raw_email
                logger.info(
                    f"[EMAIL_DISCOVERY][RETRY] creator='{candidate.channel_name}' video_id={candidate.video_id} attempt={attempt}/{max_attempts} stage=EMAIL_EXTRACTION status=FOUND email={email}"
                )
                if should_close_page and page and not page.is_closed():
                    try:
                        page.close()
                    except Exception:
                        pass
                return attempt_res

            # Terminal non-retryable conditions: QUOTA_EXHAUSTED, VERIFICATION_REQUIRED, VERIFICATION_TIMEOUT, INVALID_EMAIL
            if attempt_res.status in (
                YouTubeBusinessEmailStatus.QUOTA_EXHAUSTED,
                YouTubeBusinessEmailStatus.VERIFICATION_REQUIRED,
                YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT,
                YouTubeBusinessEmailStatus.INVALID_EMAIL,
            ):
                logger.info(
                    f"[EMAIL_DISCOVERY][RETRY] creator='{candidate.channel_name}' video_id={candidate.video_id} attempt={attempt}/{max_attempts} stage=EMAIL_EXTRACTION status=STOP_RETRY reason='{attempt_res.status.value}: {attempt_res.reason}'"
                )
                if should_close_page and page and not page.is_closed():
                    try:
                        page.close()
                    except Exception:
                        pass
                return attempt_res

            # CASE A: View Email control was confirmed absent on page -> stop retries immediately!
            if attempt_res.status == YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL and not view_email_control_confirmed_present:
                logger.info(
                    f"[EMAIL_DISCOVERY][RETRY] creator='{candidate.channel_name}' video_id={candidate.video_id} attempt={attempt}/{max_attempts} stage=EMAIL_EXTRACTION status=STOP_RETRY reason='View Email control absent on page'"
                )
                if should_close_page and page and not page.is_closed():
                    try:
                        page.close()
                    except Exception:
                        pass
                return attempt_res

            # CASE B: View Email control IS present (or transient attempt error), continue retrying!
            logger.warning(
                f"[EMAIL_DISCOVERY][RETRY] creator='{candidate.channel_name}' video_id={candidate.video_id} attempt={attempt}/{max_attempts} stage=EMAIL_EXTRACTION status=NOT_FOUND reason='{attempt_res.reason}' -> Retrying attempt {attempt + 1}/{max_attempts}"
            )

            if page and page.is_closed():
                page = None
            elif page and not page.is_closed() and attempt < max_attempts:
                try:
                    page.wait_for_timeout(1000)
                except Exception:
                    page = None

        if should_close_page and page and not page.is_closed():
            try:
                page.close()
            except Exception:
                pass

        if view_email_control_confirmed_present:
            return YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
                reason=f"View Email control present but extraction failed after {max_attempts} retries",
                account_index=self._active_account_idx + 1,
                view_email_control_present=True,
            )

        return last_result or YouTubeBusinessEmailResult(
            status=YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL,
            reason="NO_YOUTUBE_BUSINESS_EMAIL",
            account_index=self._active_account_idx + 1,
        )

    def _wait_for_about_page_hydration(self, page: Page, timeout_seconds: float = 3.0) -> bool:
        """
        Bounded wait ensuring YouTube About page dynamic metadata & Polymer components have hydrated.
        Returns True if hydrated container present, False if timed out.
        """
        hydration_selectors = [
            "ytd-channel-about-metadata-renderer",
            "ytd-sheet-view-model",
            "tp-yt-paper-dialog",
            "#about-container",
            "#description-container",
            "#details-container",
        ]
        start_t = time.time()
        while time.time() - start_t < timeout_seconds:
            for sel in hydration_selectors:
                try:
                    if page.locator(sel).first.is_visible(timeout=300):
                        return True
                except Exception:
                    continue
            try:
                page.wait_for_timeout(300)
            except Exception:
                break
        return False

    def _ensure_about_section_open(self, page: Page) -> None:
        """Handle modern YouTube UI where About details reside in a popup dialog or dedicated tab."""
        try:
            more_btn = page.locator(
                "tp-yt-paper-button#description-button, "
                "button[aria-label*='about' i], "
                "button:has-text('...more'), "
                "yt-formatted-string:has-text('...more')"
            ).first
            if more_btn.is_visible(timeout=2000):
                more_btn.click(timeout=3000)
                page.wait_for_timeout(1000)
        except Exception:
            pass

    def _is_quota_limit_reached(self, page: Page) -> bool:
        """Detect YouTube's daily rate limit text on About page."""
        try:
            page_text = page.locator("body").inner_text(timeout=1000).lower()
            if "maximum number of requests" in page_text or "try again tomorrow" in page_text:
                return True
        except Exception:
            pass
        return False

    def _is_verification_present(self, page: Page) -> bool:
        """Detect whether YouTube verification/reCAPTCHA challenge element is currently displayed."""
        captcha_selectors = [
            "iframe[src*='recaptcha']",
            "iframe[title*='reCAPTCHA']",
            "#recaptcha",
            ".g-recaptcha",
            "div[class*='captcha']",
            "#captcha-box",
        ]
        for sel in captcha_selectors:
            try:
                if page.locator(sel).first.is_visible(timeout=1500):
                    return True
            except Exception:
                continue
        return False

    def _wait_for_verification_completion(self, page: Page) -> bool:
        """Polls until verification challenge completes or timeout expires."""
        start_t = time.time()
        while time.time() - start_t < self.verification_timeout_seconds:
            page.wait_for_timeout(1000)
            if not self._is_verification_present(page):
                return True
            if self._extract_visible_email_from_page(page):
                return True
        return False

    def _extract_visible_email_from_page(self, page: Page) -> Optional[str]:
        """Look for mailto link or explicit email element in DOM."""
        try:
            mailto_loc = page.locator("a[href^='mailto:']").first
            if mailto_loc.is_visible(timeout=1000):
                href = mailto_loc.get_attribute("href") or ""
                email = href.replace("mailto:", "").split("?")[0].strip()
                if email and is_valid_creator_email(email):
                    return email
        except Exception:
            pass

        try:
            email_elem = page.locator("#email, yt-formatted-string#email, #business-email").first
            if email_elem.is_visible(timeout=1000):
                txt = (email_elem.text_content() or "").strip()
                matches = EMAIL_EXTRACT_REGEX.findall(txt)
                if matches and is_valid_creator_email(matches[0]):
                    return matches[0].strip().lower()
        except Exception:
            pass

        return None

    def _format_about_url(self, channel_url: Optional[str]) -> Optional[str]:
        """
        Format canonical About URL from handle, custom, or ID channel URL.
        NEVER construct an About URL from a video watch URL (e.g. /watch?v=...).
        """
        if not channel_url or not isinstance(channel_url, str):
            return None
        clean = channel_url.strip().rstrip("/")
        if "/watch" in clean.lower() or "v=" in clean.lower():
            logger.error(f"[YOUTUBE_BUSINESS_EMAIL] Refusing to construct About URL from video watch URL: {channel_url}")
            return None
        if clean.endswith("/about"):
            return clean
        return f"{clean}/about"

    def close(self) -> None:
        """Safely close browser contexts and Playwright instances across all threads."""
        with self._global_lock:
            if self._is_closed:
                return
            self._is_closed = True
            for pw, ctx in self._all_sessions:
                try:
                    ctx.close()
                except Exception:
                    pass
                try:
                    pw.stop()
                except Exception:
                    pass
            self._all_sessions.clear()
            logger.info("[YOUTUBE_BUSINESS_EMAIL] Closed all persistent browser contexts in pool.")

    def __enter__(self) -> YouTubeBusinessEmailResolver:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


def find_system_chrome_executable() -> Optional[str]:
    """
    Find local system Chrome binary for unautomated persistent profile login.
    Launching real system Chrome directly via subprocess without Playwright CDP automation flags
    allows Google OAuth sign-in to proceed 100% legitimately without security blocks.
    """
    import os
    import platform
    import shutil

    sys_type = platform.system()

    if sys_type == "Windows":
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            candidates.append(os.path.join(local_appdata, r"Google\Chrome\Application\chrome.exe"))
        for cand in candidates:
            if os.path.exists(cand):
                return cand

    elif sys_type == "Darwin":
        cand = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if os.path.exists(cand):
            return cand

    else:
        for cmd in ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]:
            found = shutil.which(cmd)
            if found:
                return found

    return None


def is_account_profile_authenticated(profile_dir: Union[str, Path]) -> bool:
    """
    Check whether a persistent browser profile directory contains saved Google authentication session data.
    """
    p = Path(profile_dir)
    if not p.exists() or not p.is_dir():
        return False

    cookies_db = p / "Default" / "Network" / "Cookies"
    cookies_legacy = p / "Default" / "Cookies"
    local_storage_ldb = p / "Default" / "Local Storage" / "leveldb"

    has_cookies = (cookies_db.exists() and cookies_db.stat().st_size > 0) or (
        cookies_legacy.exists() and cookies_legacy.stat().st_size > 0
    )
    has_storage = local_storage_ldb.exists() and any(local_storage_ldb.iterdir())

    return has_cookies or has_storage


def launch_profile_login_session(account_number: int = 1) -> None:
    """
    Open a normal, user-controlled Chrome browser session to authenticate a Google account.
    Saves session persistent state to data/browser_profiles/youtube_pool/account_N.
    Uses zero CDP automation flags so Google sign-in succeeds 100% legitimately.
    """
    import subprocess

    if account_number not in (1, 2, 3, 4):
        raise ValueError("account_number must be between 1 and 4")

    profile_dir = (MODULE0_BROWSER_PROFILES_DIR / f"account_{account_number}").resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n=======================================================")
    print(f"AUTHENTICATING GOOGLE ACCOUNT #{account_number}")
    print(f"Profile Directory: {profile_dir}")
    print(f"=======================================================")
    print(f"1. A normal Chrome window will open.")
    print(f"2. Log into your Google Account in the opened window.")
    print(f"3. Confirm your profile avatar appears on Google/YouTube.")
    print(f"4. CLOSE THE CHROME WINDOW when finished to save your session.")
    print(f"=======================================================\n")

    chrome_path = find_system_chrome_executable()

    if chrome_path:
        # Launch real system Chrome directly via subprocess with NO automation flags
        cmd = [
            chrome_path,
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "https://accounts.google.com",
        ]
        logger.info(f"[YOUTUBE_BUSINESS_EMAIL] Launching system Chrome for Account #{account_number}: {chrome_path}")
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(cmd, creationflags=creationflags)
        proc.wait()
    else:
        # Fallback to Playwright launch if system Chrome binary not in standard location
        logger.warning(f"[YOUTUBE_BUSINESS_EMAIL] System Chrome binary not found in standard path. Launching Playwright browser...")
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=False,
                channel="chrome",
                args=["--no-first-run", "--no-default-browser-check"],
                ignore_default_args=["--enable-automation"],
                viewport={"width": 1280, "height": 800},
            )
            page = ctx.new_page()
            page.goto("https://accounts.google.com")
            while len(ctx.pages) > 0:
                time.sleep(1.0)

    print(f"[✓] Session saved for Account #{account_number} at {profile_dir}!\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="YouTube Business Email Resolver & Account Login")
    parser.add_argument(
        "--login",
        type=int,
        choices=[1, 2, 3, 4],
        help="Open visible browser to log into Google Account (1, 2, 3, or 4)",
    )
    args = parser.parse_args()
    if args.login:
        launch_profile_login_session(args.login)
    else:
        print("Usage: python -m modules.module_0.email_find.youtube_business_email --login <1|2|3|4>")
