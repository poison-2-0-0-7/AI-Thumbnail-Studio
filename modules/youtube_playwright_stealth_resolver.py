"""
modules/youtube_playwright_stealth_resolver.py
==============================================
Stealth Playwright Browser Resolver for YouTube "View email address" Button.

Key Features:
1. Dynamic Exclusive Account Pool Leasing with 6-Hour Cooldown on Quota Exhaustion.
2. Anti-Detection Stealth Layer:
   - Masks `navigator.webdriver`.
   - Realistic viewports and DOM interaction.
   - Profile isolation in `data/youtube_accounts/profiles/yt_account_N`.
3. Zero-Click Auto-Pass & 6-Second reCAPTCHA Circuit Breaker:
   - Detects reCAPTCHA v2 challenge frames.
   - Auto-passes established Google profile sessions.
   - Aborts gracefully after 6 seconds if an unresolved visual puzzle is presented.
4. Multi-Strategy DOM & Modal Extraction:
   - Extracts revealed plaintext, `mailto:`, and redirect query strings.
5. Strict Privacy & Logging Standards:
   - Zero credential or password logging.
   - Standardized safe operational log format.
"""

from __future__ import annotations

from dataclasses import dataclass
import datetime
from enum import Enum
import os
from pathlib import Path
import random
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from playwright.sync_api import BrowserContext, Page, sync_playwright

from modules.control_center.pipeline_state import sanitize_browser_profile_locks_and_crash_state
from modules.creator_contact_discovery import CandidateEmail, is_valid_email_syntax, normalize_email
from modules.youtube_account_manager import (
    YouTubeAccountPoolManager,
    YouTubeAccountState,
    get_youtube_account_pool_manager,
)


class PlaywrightRevealStatus(str, Enum):
    EMAIL_REVEALED = "EMAIL_REVEALED"
    EMAIL_FOUND = "EMAIL_REVEALED"            # Phase 3 alias
    NO_BUTTON = "NO_BUTTON"
    EMAIL_NOT_FOUND = "NO_BUTTON"              # Phase 3 alias
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    RATE_LIMITED = "QUOTA_EXHAUSTED"          # Phase 3 alias
    CAPTCHA_BLOCKED = "CAPTCHA_BLOCKED"
    MANUAL_VERIFICATION_REQUIRED = "CAPTCHA_BLOCKED" # Phase 3 alias
    NO_ACCOUNT_AVAILABLE = "NO_ACCOUNT_AVAILABLE"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    AUTHENTICATION_REQUIRED = "AUTH_REQUIRED" # Phase 3 alias
    NAVIGATION_ERROR = "NAVIGATION_ERROR"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"
    EXTRACTION_ERROR = "ERROR"                # Phase 3 alias


@dataclass
class PlaywrightRevealResult:
    status: PlaywrightRevealStatus
    email: Optional[str] = None
    account_id: Optional[str] = None
    account_email: Optional[str] = None
    account_index: Optional[int] = None
    candidate: Optional[CandidateEmail] = None
    error_message: Optional[str] = None
    duration_seconds: float = 0.0
    verification_occurred: bool = False
    reveal_attempted: bool = False
    reveal_succeeded: bool = False
    outcome_category: Optional[str] = None
    failure_reason: Optional[str] = None
    extraction_timestamp: Optional[str] = None
    channel_url: Optional[str] = None
    video_id: Optional[str] = None
    validation_status: Optional[str] = None

    @property
    def is_success(self) -> bool:
        return self.status == PlaywrightRevealStatus.EMAIL_REVEALED and bool(self.email)


class YouTubePlaywrightStealthResolver:
    """Automates YouTube business email reveals using the exclusive Google account pool."""

    def __init__(
        self,
        account_pool: Optional[YouTubeAccountPoolManager] = None,
        headless: bool = True,
        circuit_breaker_timeout_s: float = 6.0,
    ) -> None:
        self.account_pool = account_pool or get_youtube_account_pool_manager()
        self.headless = headless
        self.circuit_breaker_timeout_s = max(2.0, circuit_breaker_timeout_s)
        self._lock = threading.Lock()

    def _apply_stealth_scripts(self, page: Page) -> None:
        """Injects stealth evasions masking automation artifacts."""
        stealth_js = """
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        window.navigator.chrome = { runtime: {}, loadTimes: function() {}, csi: function() {}, app: {} };
        Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
        Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
        """
        try:
            page.add_init_script(stealth_js)
        except Exception:
            pass

    def _is_quota_exhausted_page(self, page: Page) -> bool:
        """Detects YouTube's quota exhaustion message."""
        quota_patterns = [
            "exceeded the maximum number of email requests",
            "maximum number of requests",
            "please try again later",
            "too many requests",
        ]
        try:
            body_text = page.locator("body").inner_text(timeout=500).lower()
            return any(pat in body_text for pat in quota_patterns)
        except Exception:
            return False

    def _select_recaptcha_anchor_frame(self, page: Page):
        """
        Deterministically select the reCAPTCHA checkbox anchor frame without strict-mode
        multi-frame ambiguity when multiple reCAPTCHA iframes (anchor + bframe) exist.
        Returns ``(frame_locator, selector_used)`` or ``(None, "")`` when none exist.
        """
        candidate_selectors = (
            "iframe[src*='recaptcha'][src*='anchor'], iframe[title='reCAPTCHA']",
            "iframe[src*='recaptcha'], iframe[title*='reCAPTCHA']",
        )
        for sel in candidate_selectors:
            loc = page.locator(sel)
            try:
                cnt = loc.count()
            except Exception:
                cnt = None
            if isinstance(cnt, int) and cnt == 0:
                continue
            try:
                if loc.first.is_visible(timeout=1000):
                    return page.frame_locator(sel).first, sel
            except Exception:
                continue
        return None, ""

    def _detect_and_handle_recaptcha(self, page: Page) -> bool:
        """
        Detects reCAPTCHA v2 / Enterprise challenge.
        Waits up to circuit_breaker_timeout_s for auto-pass.
        Returns True if resolved, False if blocked by visual puzzle.
        """
        try:
            anchor_frame, _ = self._select_recaptcha_anchor_frame(page)
            if anchor_frame is None:
                return True  # No CAPTCHA present

            logger.info("[YT-EMAIL] reCAPTCHA challenge detected. Checking for auto-pass...")
            t_start = time.time()

            # 1. Check if checkbox auto-ticks on click
            anchor_box = anchor_frame.locator(".recaptcha-checkbox-border, #recaptcha-anchor").first
            if anchor_box.is_visible(timeout=1000):
                anchor_box.click()
                time.sleep(1.0)

            # 2. Wait up to remaining circuit breaker timeout for checkmark
            while time.time() - t_start < self.circuit_breaker_timeout_s:
                checked = anchor_frame.locator(".recaptcha-checkbox-checked, [aria-checked='true']").first
                if checked.is_visible(timeout=500):
                    logger.info("[YT-EMAIL] reCAPTCHA auto-pass cleared successfully.")
                    return True
                time.sleep(0.5)

            logger.warning(f"[YT-EMAIL] reCAPTCHA visual puzzle presented. Circuit breaker triggered after {self.circuit_breaker_timeout_s}s.")
            return False

        except Exception as exc:
            logger.debug(f"[YT-EMAIL] reCAPTCHA check note: {exc}")
            return True

    def _extract_email_from_dom(self, page: Page) -> Optional[str]:
        """Extracts revealed email from modal dialog or page DOM."""
        # 1. Check mailto: links
        try:
            for el in page.locator("a[href^='mailto:']").all():
                try:
                    href = el.get_attribute("href") or ""
                    em = href.replace("mailto:", "").split("?")[0].strip()
                    norm = normalize_email(em)
                    if is_valid_email_syntax(norm):
                        return norm
                except Exception:
                    continue
        except Exception:
            pass

        # 2. Check modal & dialog specific text elements
        selectors = [
            "#details-container",
            "#business-email",
            "ytd-channel-about-metadata-renderer",
            "yt-formatted-string#email",
            "#email-btn",
            "#view-email-button",
            "tp-yt-paper-dialog",
            "yt-channel-external-link-view-model",
            "ytd-channel-external-link-renderer",
            "#about-container",
        ]
        disallowed_domains = ("google.com", "youtube.com", "gstatic.com", "example.com", "domain.com", "wix.com", "sentry.io", "wordpress.com")
        for sel in selectors:
            try:
                txt = page.locator(sel).inner_text(timeout=400)
                m = re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", txt)
                for cand in m:
                    norm = normalize_email(cand)
                    if is_valid_email_syntax(norm) and not any(norm.endswith(x) for x in disallowed_domains):
                        return norm
            except Exception:
                continue

        # 3. Full body text fallback
        try:
            body = page.locator("body").inner_text(timeout=500)
            m = re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", body)
            for cand in m:
                norm = normalize_email(cand)
                if is_valid_email_syntax(norm) and not any(norm.endswith(x) for x in disallowed_domains):
                    return norm
        except Exception:
            pass

        return None

    def resolve_creator_email(
        self,
        creator: Dict[str, Any],
        max_account_retries: int = 2,
    ) -> PlaywrightRevealResult:
        """
        Attempts to reveal and extract business email for a creator using rotating Google profiles.
        Guarantees atomic exclusive leasing and safe account release.
        """
        t0 = time.time()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        vid = str(creator.get("video_id", "")).strip()
        name = str(creator.get("creator_name") or creator.get("uploader") or f"Creator_{vid}")
        chan_url = str(creator.get("channel_url") or creator.get("source_url") or f"https://www.youtube.com/watch?v={vid}")

        def _make_res(**kwargs) -> PlaywrightRevealResult:
            kwargs.setdefault("channel_url", chan_url)
            kwargs.setdefault("video_id", vid)
            kwargs.setdefault("extraction_timestamp", now_iso)
            if "validation_status" not in kwargs:
                kwargs["validation_status"] = "VALID" if kwargs.get("email") else "NONE"
            return PlaywrightRevealResult(**kwargs)

        from modules.youtube_about_button_filter import format_channel_about_url
        about_url = format_channel_about_url(chan_url)

        attempts = 0
        last_err = None

        while attempts < max_account_retries:
            attempts += 1
            account_state = self.account_pool.acquire_account(timeout=8.0)
            if not account_state:
                return _make_res(
                    status=PlaywrightRevealStatus.NO_ACCOUNT_AVAILABLE,
                    error_message="No healthy YouTube Google accounts available in pool",
                    duration_seconds=round(time.time() - t0, 2),
                    reveal_attempted=False,
                    reveal_succeeded=False,
                    outcome_category="NO_ACCOUNT_AVAILABLE",
                    failure_reason="No healthy YouTube Google accounts available in pool",
                )

            acc_id = account_state.account_id
            acc_email = None
            if hasattr(self.account_pool, "get_credentials"):
                try:
                    cred = self.account_pool.get_credentials(acc_id)
                    if cred and cred.email:
                        acc_email = cred.email
                except Exception:
                    pass

            p_dir = Path(account_state.profile_dir)
            sanitize_browser_profile_locks_and_crash_state(p_dir)

            try:
                with sync_playwright() as pw:
                    launch_args = [
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--disable-session-crashed-bubble",
                        "--hide-crash-restore-bubble",
                        "--disable-infobars",
                        "--no-service-autorun",
                        "--password-store=basic",
                    ]
                    context = pw.chromium.launch_persistent_context(
                        user_data_dir=str(p_dir),
                        headless=self.headless,
                        channel="chrome",
                        args=launch_args,
                        viewport={"width": random.randint(1260, 1300), "height": random.randint(780, 820)},
                    )
                    page = context.new_page()
                    self._apply_stealth_scripts(page)

                    # 1. Navigate to Channel About
                    try:
                        page.goto(about_url, wait_until="domcontentloaded", timeout=12000)
                        time.sleep(1.0)
                    except Exception as nav_exc:
                        context.close()
                        self.account_pool.release_account(acc_id, error=str(nav_exc))
                        return _make_res(
                            status=PlaywrightRevealStatus.NAVIGATION_ERROR,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            error_message=f"Navigation to {about_url} failed: {nav_exc}",
                            duration_seconds=round(time.time() - t0, 2),
                            reveal_attempted=False,
                            reveal_succeeded=False,
                            outcome_category="NAVIGATION_ERROR",
                            failure_reason=str(nav_exc),
                        )

                    # Check for Google sign-in redirect
                    cur_url = (page.url or "").lower()
                    if "accounts.google.com" in cur_url or "servicelogin" in cur_url:
                        context.close()
                        self.account_pool.release_account(acc_id, error="AUTH_REQUIRED")
                        return _make_res(
                            status=PlaywrightRevealStatus.AUTH_REQUIRED,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            error_message="Google session expired or authentication required",
                            duration_seconds=round(time.time() - t0, 2),
                            reveal_attempted=False,
                            reveal_succeeded=False,
                            outcome_category="AUTH_REQUIRED",
                            failure_reason="Google authentication required",
                        )

                    # 2. Pre-check: is email already visible without reveal click?
                    em_pre = self._extract_email_from_dom(page)
                    if em_pre:
                        cand = CandidateEmail(
                            email=em_pre,
                            source="youtube_channel_about",
                            source_platform="YouTube",
                            source_url=about_url,
                            discovery_path=f"YouTube → Public Channel About → Email",
                            verification_status="VERIFIED",
                            confidence=0.95,
                            is_business_or_management=True,
                            evidence_reason=f"Exposed on YouTube Channel About page without reveal",
                            discovery_method="YOUTUBE_ABOUT",
                            search_account_id=None,
                            search_account_email=None,
                            search_status="FOUND",
                            reveal_attempted=False,
                            reveal_succeeded=False,
                            outcome_category="PUBLIC_DOM_EXTRACTED",
                        )
                        context.close()
                        self.account_pool.release_account(acc_id)
                        logger.info(f"[YT-EMAIL] Email already visible on DOM for '{name}': {em_pre}")
                        return _make_res(
                            status=PlaywrightRevealStatus.EMAIL_REVEALED,
                            email=em_pre,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            candidate=cand,
                            duration_seconds=round(time.time() - t0, 2),
                            reveal_attempted=False,
                            reveal_succeeded=False,
                            outcome_category="PUBLIC_DOM_EXTRACTED",
                            validation_status="VALID",
                        )

                    # 3. Locate and click "View email address"
                    btn_selector = (
                        "button:has-text('View email address'), "
                        "yt-button-shape:has-text('View email address'), "
                        "ytd-button-renderer:has-text('View email address'), "
                        "tp-yt-paper-button:has-text('View email address'), "
                        "button[aria-label*='View email' i], "
                        "#business-email-button, #email-btn, #view-email-button"
                    )
                    btn = page.locator(btn_selector).first

                    try:
                        has_button = btn.is_visible(timeout=3000)
                    except Exception:
                        has_button = False

                    if not has_button:
                        # Try expanding About dialog if sheet layout
                        about_link = page.locator("a:has-text('...more'), yt-formatted-string:has-text('...more')").first
                        if about_link.is_visible(timeout=1000):
                            try:
                                about_link.click()
                                time.sleep(1.0)
                                has_button = btn.is_visible(timeout=2000)
                            except Exception:
                                pass

                    if not has_button:
                        # Check whether YouTube presents a 'Sign in to view email' prompt
                        sign_in_email_prompt = page.locator("yt-formatted-string:has-text('Sign in to view email'), a[href*='ServiceLogin']:has-text('Sign in')").first
                        needs_sign_in_for_email = False
                        try:
                            needs_sign_in_for_email = sign_in_email_prompt.is_visible(timeout=1000)
                        except Exception:
                            needs_sign_in_for_email = False

                        if needs_sign_in_for_email:
                            context.close()
                            self.account_pool.release_account(acc_id, error="AUTH_REQUIRED")
                            return _make_res(
                                status=PlaywrightRevealStatus.AUTH_REQUIRED,
                                account_id=acc_id,
                                account_email=acc_email,
                                account_index=account_state.account_index,
                                error_message="YouTube requires authentication to view email address",
                                duration_seconds=round(time.time() - t0, 2),
                                reveal_attempted=False,
                                reveal_succeeded=False,
                                outcome_category="AUTH_REQUIRED",
                                failure_reason="YouTube authentication required to view email address",
                            )

                        context.close()
                        self.account_pool.release_account(acc_id)
                        return _make_res(
                            status=PlaywrightRevealStatus.NO_BUTTON,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            error_message="View email address control not present on page",
                            duration_seconds=round(time.time() - t0, 2),
                            reveal_attempted=False,
                            reveal_succeeded=False,
                            outcome_category="BUTTON_NOT_PRESENT",
                        )

                    logger.info(f"[YT-EMAIL] View Email detected for '{name}'")
                    btn.click(timeout=3000)
                    time.sleep(1.0)

                    # 4. Check for quota exhaustion post-click
                    if self._is_quota_exhausted_page(page):
                        logger.warning(f"[YT-POOL] {acc_id} hit YouTube quota limit. Setting cooldown...")
                        context.close()
                        self.account_pool.release_account(acc_id, quota_exceeded=True)
                        return _make_res(
                            status=PlaywrightRevealStatus.QUOTA_EXHAUSTED,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            error_message="YouTube email request limit reached on account",
                            duration_seconds=round(time.time() - t0, 2),
                            reveal_attempted=True,
                            reveal_succeeded=False,
                            outcome_category="QUOTA_EXHAUSTED",
                            failure_reason="YouTube quota limit reached",
                        )

                    # 5. Handle reCAPTCHA - stop safely without rotating if puzzle presented
                    captcha_cleared = self._detect_and_handle_recaptcha(page)
                    if not captcha_cleared:
                        context.close()
                        self.account_pool.release_account(acc_id, captcha_blocked=True)
                        return _make_res(
                            status=PlaywrightRevealStatus.CAPTCHA_BLOCKED,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            error_message="reCAPTCHA challenge unresolved within circuit breaker window",
                            duration_seconds=round(time.time() - t0, 2),
                            verification_occurred=True,
                            reveal_attempted=True,
                            reveal_succeeded=False,
                            outcome_category="CHALLENGE_REQUIRED",
                            failure_reason="reCAPTCHA challenge presented",
                        )

                    # Check Submit button if present
                    submit_btn = page.locator("button:has-text('Submit'), yt-button-shape:has-text('Submit')").first
                    try:
                        if submit_btn.is_visible(timeout=1500):
                            submit_btn.click()
                            time.sleep(1.0)
                    except Exception:
                        pass

                    # 6. Extract revealed email (polling 0.5s -> 1.0s -> 1.5s)
                    revealed_email = None
                    for delay in (0.5, 1.0, 1.5):
                        time.sleep(delay)
                        revealed_email = self._extract_email_from_dom(page)
                        if revealed_email:
                            break

                    context.close()

                    if revealed_email and is_valid_email_syntax(revealed_email):
                        self.account_pool.record_reveal_success(acc_id)
                        self.account_pool.release_account(acc_id)
                        cand = CandidateEmail(
                            email=revealed_email,
                            source="youtube_business_email_revealed",
                            source_platform="YouTube",
                            source_url=about_url,
                            discovery_path=f"YouTube → View Email Address ({acc_id}) → Revealed Email",
                            verification_status="VERIFIED",
                            confidence=0.95,
                            is_business_or_management=True,
                            evidence_reason=f"Revealed via YouTube business email control using {acc_id}",
                            discovery_method="YOUTUBE_ABOUT",
                            search_account_id=acc_id,
                            search_account_email=acc_email,
                            search_status="FOUND",
                            reveal_attempted=True,
                            reveal_succeeded=True,
                            outcome_category="REVEAL_SUCCESS",
                        )
                        logger.info(f"[YT-EMAIL] Email successfully extracted for '{name}'")
                        return _make_res(
                            status=PlaywrightRevealStatus.EMAIL_REVEALED,
                            email=revealed_email,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            candidate=cand,
                            duration_seconds=round(time.time() - t0, 2),
                            verification_occurred=True,
                            reveal_attempted=True,
                            reveal_succeeded=True,
                            outcome_category="REVEAL_SUCCESS",
                            validation_status="VALID",
                        )
                    else:
                        self.account_pool.release_account(acc_id, error="NO_EMAIL_AFTER_CLICK")
                        return _make_res(
                            status=PlaywrightRevealStatus.ERROR,
                            account_id=acc_id,
                            account_email=acc_email,
                            account_index=account_state.account_index,
                            error_message="Email was not revealed after clicking View email address",
                            duration_seconds=round(time.time() - t0, 2),
                            reveal_attempted=True,
                            reveal_succeeded=False,
                            outcome_category="EMAIL_NOT_REVEALED",
                            failure_reason="Email was not revealed after clicking View email address",
                            validation_status="INVALID",
                        )

            except Exception as exc:
                last_err = str(exc)
                logger.warning(f"[YT-POOL] Error with {acc_id} for '{name}': {exc}")
                self.account_pool.release_account(acc_id, error=last_err)
                return _make_res(
                    status=PlaywrightRevealStatus.ERROR,
                    account_id=acc_id,
                    account_email=acc_email,
                    account_index=account_state.account_index,
                    error_message=last_err,
                    duration_seconds=round(time.time() - t0, 2),
                    reveal_attempted=True,
                    reveal_succeeded=False,
                    outcome_category="SEARCH_FAILED",
                    failure_reason=last_err,
                    validation_status="INVALID",
                )

        return _make_res(
            status=PlaywrightRevealStatus.ERROR,
            error_message=f"Failed across {attempts} account attempts: {last_err}",
            duration_seconds=round(time.time() - t0, 2),
            reveal_attempted=False,
            reveal_succeeded=False,
            outcome_category="SEARCH_FAILED",
            failure_reason=f"Failed across {attempts} account attempts: {last_err}",
            validation_status="INVALID",
        )


_STEALTH_RESOLVER: Optional[YouTubePlaywrightStealthResolver] = None
_RESOLVER_LOCK = threading.Lock()


def get_youtube_playwright_stealth_resolver() -> YouTubePlaywrightStealthResolver:
    """Singleton getter for the YouTube Playwright Stealth Resolver."""
    global _STEALTH_RESOLVER
    with _RESOLVER_LOCK:
        if _STEALTH_RESOLVER is None:
            _STEALTH_RESOLVER = YouTubePlaywrightStealthResolver()
        return _STEALTH_RESOLVER
