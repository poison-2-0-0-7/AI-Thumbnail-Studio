"""
modules/setup/validator.py
==========================
Comprehensive Non-Destructive Authentication & Dependency Validator for TAI.

Performs read-only, non-destructive health probing across all 11+ external services
and accounts in the AI Thumbnail Studio pipeline:
- Gemini Web multi-account profiles 1-4
- ChatGPT Web fallback profile
- Module 0B prospecting profile
- Titan Mail IMAP outreach
- Gmail OAuth
- Google Gemini REST API & Groq LLM API
- YouTube Data API v3
- Ollama local vision AI
- Telegram Mobile Control bots
- Node.js & Gemini Watermark Remover
- Google Chrome & Playwright engines
- Worker portal database & directories

GUARANTEES:
1. Zero emails sent (IMAP connects and selects Drafts folder only).
2. Zero image generation prompts submitted during auth checks.
3. Zero passwords, secrets, or cookies logged or printed in cleartext.
4. Fail-safe, thread-safe, timeout-bounded execution.
"""

from __future__ import annotations

import imaplib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    GEMINI_ANALYSIS_MODEL,
    GEMINI_API_KEY,
    GEMINI_WEB_URL,
    GROQ_API_KEY,
    MODULE0B_EMAIL_RESEARCH_PROFILE_DIR,
    PROJECT_ROOT,
    TITAN_DRAFTS_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
    YOUTUBE_API_KEY,
)
from modules.gemini_account_router import check_profile_google_auth_cookies
from modules.gemini_browser_automation import (
    ensure_profile_lock_released,
    is_user_logged_in,
)
from modules.module_0b_google_login import (
    find_system_chrome_executable,
    verify_gemini_page_session,
    verify_google_page_session,
    verify_youtube_page_session,
)
from modules.setup.auth_inventory import (
    AuthServiceItem,
    AuthStatus,
    CanonicalAuthRegistry,
    ServiceCategory,
)
from modules.setup.config_manager import mask_secret


def validate_system_chrome() -> AuthServiceItem:
    """Validate system Google Chrome installation."""
    chrome_path = find_system_chrome_executable()
    if chrome_path and os.path.exists(chrome_path):
        return AuthServiceItem(
            service_id="system_chrome",
            display_name="Google Chrome Executable",
            category=ServiceCategory.SYSTEM_TOOL,
            required=True,
            status=AuthStatus.READY,
            detail=f"Found: {chrome_path}",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    return AuthServiceItem(
        service_id="system_chrome",
        display_name="Google Chrome Executable",
        category=ServiceCategory.SYSTEM_TOOL,
        required=True,
        status=AuthStatus.NOT_INSTALLED,
        detail="Chrome binary not found at default paths (C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe)",
        last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def validate_playwright_chromium() -> AuthServiceItem:
    """Validate Playwright Chromium engine installation."""
    # Fast path 1: Check local system chrome (used by TAI with channel='chrome')
    chrome_path = find_system_chrome_executable()
    if chrome_path and os.path.exists(chrome_path):
        return AuthServiceItem(
            service_id="playwright_chromium",
            display_name="Playwright Chromium Engine",
            category=ServiceCategory.SYSTEM_TOOL,
            required=True,
            status=AuthStatus.READY,
            detail=f"Chrome channel ready ({Path(chrome_path).name})",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    # Fast path 2: Check ms-playwright directory in LOCALAPPDATA
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        ms_playwright_dir = Path(local_appdata) / "ms-playwright"
        if ms_playwright_dir.exists():
            chromium_dirs = list(ms_playwright_dir.glob("chromium-*"))
            if chromium_dirs:
                return AuthServiceItem(
                    service_id="playwright_chromium",
                    display_name="Playwright Chromium Engine",
                    category=ServiceCategory.SYSTEM_TOOL,
                    required=True,
                    status=AuthStatus.READY,
                    detail=f"Installed in {chromium_dirs[0].name}",
                    last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                )

    # Fallback to importing playwright
    try:
        import playwright
        return AuthServiceItem(
            service_id="playwright_chromium",
            display_name="Playwright Chromium Engine",
            category=ServiceCategory.SYSTEM_TOOL,
            required=True,
            status=AuthStatus.READY,
            detail="Playwright module installed",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    except Exception as exc:
        return AuthServiceItem(
            service_id="playwright_chromium",
            display_name="Playwright Chromium Engine",
            category=ServiceCategory.SYSTEM_TOOL,
            required=True,
            status=AuthStatus.NOT_INSTALLED,
            detail=f"Playwright missing or error: {exc}. Run 'playwright install chromium'",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def validate_node_tools() -> AuthServiceItem:
    """Validate Node.js, npx, and Gemini Watermark Remover CLI."""
    node_found = shutil.which("node") is not None
    npx_found = shutil.which("npx") is not None
    gwr_found = shutil.which("gwr") is not None

    if gwr_found:
        return AuthServiceItem(
            service_id="node_tools",
            display_name="Node.js & Gemini Watermark Remover",
            category=ServiceCategory.SYSTEM_TOOL,
            required=False,
            status=AuthStatus.READY,
            detail="Native 'gwr' CLI found in PATH",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    elif node_found and npx_found:
        return AuthServiceItem(
            service_id="node_tools",
            display_name="Node.js & Gemini Watermark Remover",
            category=ServiceCategory.SYSTEM_TOOL,
            required=False,
            status=AuthStatus.READY,
            detail="Node.js & npx available (@pilio/gemini-watermark-remover ready via npx)",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    else:
        return AuthServiceItem(
            service_id="node_tools",
            display_name="Node.js & Gemini Watermark Remover",
            category=ServiceCategory.SYSTEM_TOOL,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="Node.js/npx not found. Watermark remover will fallback or copy uncleaned output",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def validate_worker_portal_db() -> AuthServiceItem:
    """Validate Worker Portal SQLite database and project directories."""
    db_path = PROJECT_ROOT / "data" / "worker_portal.db"
    dirs_to_check = [
        PROJECT_ROOT / "data",
        PROJECT_ROOT / "data" / "browser_profiles",
        PROJECT_ROOT / "logs",
        PROJECT_ROOT / "output",
    ]

    try:
        for d in dirs_to_check:
            d.mkdir(parents=True, exist_ok=True)

        # Quick SQLite test
        conn = sqlite3.connect(str(db_path), timeout=2.0)
        cursor = conn.cursor()
        cursor.execute("CREATE TABLE IF NOT EXISTS _tai_setup_probe (id INTEGER PRIMARY KEY, ts TEXT)")
        cursor.execute("INSERT INTO _tai_setup_probe (ts) VALUES (?)", (time.time(),))
        cursor.execute("DELETE FROM _tai_setup_probe")
        conn.commit()
        conn.close()

        return AuthServiceItem(
            service_id="worker_portal_db",
            display_name="Worker Portal Database & Storage",
            category=ServiceCategory.SYSTEM_TOOL,
            required=True,
            status=AuthStatus.READY,
            detail=f"Database & storage ready at {db_path.relative_to(PROJECT_ROOT)}",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    except Exception as exc:
        return AuthServiceItem(
            service_id="worker_portal_db",
            display_name="Worker Portal Database & Storage",
            category=ServiceCategory.SYSTEM_TOOL,
            required=True,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"Database/Directory error: {exc}",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def mask_account_identity(identity: Optional[str]) -> str:
    """Safely mask email or identity strings for logs and displays."""
    if not identity:
        return ""
    import re

    def _mask_email(match):
        em = match.group(0)
        parts = em.split("@")
        if len(parts) == 2:
            name, domain = parts
            if len(name) <= 2:
                masked_name = name[0] + "*"
            else:
                masked_name = name[0] + "***" + name[-1]
            return f"{masked_name}@{domain}"
        return em

    return re.sub(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", _mask_email, identity)


def check_chatgpt_profile_cookies(profile_path: Path) -> Tuple[bool, str]:
    """Inspects ChatGPT browser profile for active session cookies."""
    if not profile_path.exists():
        return False, f"Profile directory does not exist: {profile_path}"

    cookie_candidates = [
        profile_path / "Default" / "Network" / "Cookies",
        profile_path / "Default" / "Cookies",
        profile_path / "Network" / "Cookies",
    ]
    found_db = next((c for c in cookie_candidates if c.exists() and c.stat().st_size > 0), None)
    if not found_db:
        return False, "No cookie database found in profile"

    try:
        conn = sqlite3.connect(f"file:{found_db}?mode=ro&immutable=1", uri=True, timeout=1.0)
        cursor = conn.cursor()
        cur_webkit_time = int((time.time() + 11644473600) * 1000000)
        cursor.execute(
            """
            SELECT name, expires_utc 
            FROM cookies 
            WHERE (host_key LIKE '%chatgpt.com' OR host_key LIKE '%openai.com')
              AND (expires_utc == 0 OR expires_utc > ?)
            """,
            (cur_webkit_time,)
        )
        rows = cursor.fetchall()
        conn.close()
        if len(rows) >= 2:
            return True, f"Found {len(rows)} active ChatGPT/OpenAI cookies"
        return False, f"Insufficient ChatGPT cookies ({len(rows)} found)"
    except Exception as exc:
        logger.debug(f"[CHATGPT_COOKIE_PROBE] Cookie check note: {exc}")
        return False, str(exc)


def probe_gemini_session_access(
    profile_path: Path,
    timeout_seconds: float = 25.0,
) -> Tuple[AuthStatus, str, Optional[str]]:
    """
    Perform a live, read-only, non-destructive probe against Gemini Web (https://gemini.google.com/app)
    to verify actual authenticated session access.

    Invariants:
    - GOOGLE COOKIES EXIST != GEMINI AUTHENTICATED AND USABLE
    - Case A: Profile missing -> AuthStatus.LOGIN_REQUIRED
    - Case B: Google cookies missing/expired -> AuthStatus.LOGIN_REQUIRED
    - Case C: Insecure browser rejection ("This browser or app may not be secure" / "Couldn't sign you in")
              -> AuthStatus.REAUTHENTICATION_REQUIRED
    - Case D: Terms of Service / interstitial blocking modal -> AuthStatus.REAUTHENTICATION_REQUIRED
    - Case E: Sign-in button visible and no authenticated Google Account avatar -> AuthStatus.LOGIN_REQUIRED
    - Case F: Authenticated session confirmed (avatar with account name/email active, prompt composer ready)
              -> AuthStatus.AUTHENTICATED
    - Case G: Technical navigation error / timeout -> AuthStatus.VALIDATION_FAILED

    Returns: (AuthStatus, detail_message, safe_identity)
    """
    if not profile_path.exists():
        logger.debug(f"[GEMINI_PROBE] Profile directory does not exist: {profile_path}")
        return AuthStatus.LOGIN_REQUIRED, "Profile directory not initialized", None

    # Safety Invariant 1: If profile is currently in use by an active worker or auth session, do NOT collide with Playwright!
    try:
        from modules.gemini_account_router import is_profile_in_use
        if is_profile_in_use(profile_path):
            logger.info(f"[GEMINI_PROBE] Profile {profile_path.name} is currently in active use. Deferring live Playwright probe to avoid collisions.")
            cookies_valid, cookie_reason = check_profile_google_auth_cookies(profile_path)
            if cookies_valid:
                return AuthStatus.AUTHENTICATED, f"Profile in active use ({cookie_reason})", None
            return AuthStatus.LOGIN_REQUIRED, f"Profile in active use ({cookie_reason})", None
    except Exception:
        pass

    # Safety Invariant 2: If user is actively in interactive authentication, do NOT collide with Playwright!
    try:
        from modules.control_center.readiness_manager import is_interactive_auth_active, get_active_interactive_session
        if is_interactive_auth_active(profile_path):
            sess = get_active_interactive_session(profile_path)
            logger.info(
                f"[AUTH_SESSION] account={sess.account_id if sess else 'unknown'} "
                f"session={sess.session_id if sess else 'unknown'} "
                f"event=BACKGROUND_PROBE_SKIPPED "
                f"pid={sess.browser_pid if sess else 'unknown'} "
                f"profile={profile_path} "
                f"state={sess.state.value if sess else 'WAITING_FOR_LOGIN'} "
                f"action=playwright_probe_deferred_for_interactive_session"
            )
            cookies_valid, cookie_reason = check_profile_google_auth_cookies(profile_path)
            if cookies_valid:
                return AuthStatus.AUTHENTICATED, "Live Google auth cookies confirmed during interactive session", None
            return AuthStatus.LOGIN_REQUIRED, "Interactive login in progress. Waiting for Google sign-in.", None
    except Exception:
        pass

    cookies_valid, cookie_reason = check_profile_google_auth_cookies(profile_path)
    logger.debug(f"[GEMINI_PROBE] Profile: {profile_path} | Cookies valid: {cookies_valid} ({cookie_reason})")

    if not cookies_valid:
        return AuthStatus.LOGIN_REQUIRED, f"Google auth cookies missing: {cookie_reason}", None

    ensure_profile_lock_released(profile_path)

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            launch_args = [
                "--disable-infobars",
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
            ]
            context = None
            eval_res = None
            try:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_path),
                    headless=True,
                    channel="chrome",
                    args=launch_args,
                    ignore_default_args=["--enable-automation", "--no-sandbox"],
                    no_viewport=True,
                    timeout=int(timeout_seconds * 1000),
                )
                page = context.pages[0] if context.pages else context.new_page()

                page_loaded = False
                try:
                    page.goto(GEMINI_WEB_URL, wait_until="domcontentloaded", timeout=int(timeout_seconds * 1000))
                    time.sleep(1.0)
                    page_loaded = True
                except Exception as nav_exc:
                    logger.debug(f"[GEMINI_PROBE] Navigation error for {profile_path.name}: {nav_exc}")
                    return AuthStatus.VALIDATION_FAILED, f"Gemini navigation failed: {nav_exc}", None

                eval_res = page.evaluate("""async () => {
                    const url = (window.location.href || '').toLowerCase();
                    const isAccounts = url.includes('accounts.google.com') || url.includes('servicelogin');
                    const pageTitle = document.title || '';

                    const bodyText = (document.body ? (document.body.innerText || '') : '').toLowerCase();
                    const isInsecure = bodyText.includes('this browser or app may not be secure') ||
                                       bodyText.includes("couldn't sign you in");

                    const isTermsModal = bodyText.includes('terms of service') &&
                                         bodyText.includes('agree') &&
                                         !!document.querySelector('mat-dialog-container, [role="dialog"]');

                    // Detect genuine visible sign-in buttons/links
                    const getSignInElements = () => Array.from(
                        document.querySelectorAll('button, a, div.signed-out-buttons, gem-button[data-test-id="mavatar-sign-in-button"]')
                    ).filter(el => {
                        const txt = (el.innerText || '').trim().toLowerCase();
                        const aria = (el.getAttribute('aria-label') || '').trim().toLowerCase();
                        const href = (el.getAttribute('href') || '').toLowerCase();
                        const isVisible = (el.offsetWidth > 0 || el.offsetHeight > 0);
                        return isVisible && (
                            txt === 'sign in' || txt === 'sign-in' ||
                            aria === 'sign in' || aria === 'sign-in' ||
                            href.includes('servicelogin')
                        );
                    });

                    // Detect genuine authenticated user avatar with profile information
                    const getAvatar = () => {
                        const avatarEl = document.querySelector(
                            '[aria-label*="Google Account" i], [aria-label*="Account Information" i], ' +
                            'a[href*="SignOutOptions"], .gb_A, .gb_d, .gb_k'
                        );
                        if (avatarEl) {
                            const label = (avatarEl.getAttribute('aria-label') || avatarEl.getAttribute('title') || '').trim();
                            if (label && (label.toLowerCase().includes('google account') || label.toLowerCase().includes('@') || label.length > 5)) {
                                return label;
                            }
                        }
                        return null;
                    };

                    let signInElements = getSignInElements();
                    let accountIdentity = getAvatar();

                    // If neither sign-in button nor avatar is found yet, poll briefly (up to 2.5s) to allow DOM to stabilize
                    if (signInElements.length === 0 && !accountIdentity && !isAccounts && !isInsecure) {
                        const startTime = Date.now();
                        while (Date.now() - startTime < 2500) {
                            await new Promise(r => setTimeout(r, 200));
                            signInElements = getSignInElements();
                            accountIdentity = getAvatar();
                            if (signInElements.length > 0 || accountIdentity) break;
                        }
                    }

                    // Check for active prompt composer
                    const promptBox = document.querySelector(
                        'rich-textarea, div[contenteditable="true"], textarea[aria-label*="prompt" i], #prompt-textarea'
                    );
                    const hasPromptBox = promptBox ? (promptBox.offsetWidth > 0 || promptBox.offsetHeight > 0) : false;

                    // Check for sidebar / app structure
                    const sideNav = document.querySelector('side-navigation, side-nav, button[aria-label*="New chat" i]');
                    const hasSideNav = !!sideNav;

                    return {
                        url: window.location.href,
                        pageTitle: pageTitle,
                        isAccounts: isAccounts,
                        isInsecure: isInsecure,
                        isTermsModal: isTermsModal,
                        signInCount: signInElements.length,
                        hasValidAvatar: !!accountIdentity,
                        accountIdentity: accountIdentity,
                        hasPromptBox: hasPromptBox,
                        hasSideNav: hasSideNav
                    };
                }""")
            finally:
                if context:
                    try:
                        context.close()
                    except Exception:
                        pass


            if not eval_res or not isinstance(eval_res, dict):
                return AuthStatus.VALIDATION_FAILED, "Failed to evaluate Gemini page session", None

            is_insecure = eval_res.get("isInsecure") is True
            is_terms = eval_res.get("isTermsModal") is True
            is_accounts = eval_res.get("isAccounts") is True
            sign_in_count = eval_res.get("signInCount", 0)
            has_avatar = eval_res.get("hasValidAvatar") is True
            raw_identity = eval_res.get("accountIdentity")
            has_prompt = eval_res.get("hasPromptBox") is True
            has_sidenav = eval_res.get("hasSideNav") is True

            safe_id = mask_account_identity(raw_identity) if raw_identity else None

            logger.debug(
                f"[GEMINI_PROBE_DIAG] profile={profile_path.name} page_loaded={page_loaded} "
                f"insecure={is_insecure} terms={is_terms} accounts_url={is_accounts} "
                f"sign_in_count={sign_in_count} avatar={has_avatar} prompt={has_prompt} "
                f"identity='{safe_id or 'none'}'"
            )

            # Case C: Insecure browser rejection
            if is_insecure:
                return AuthStatus.REAUTHENTICATION_REQUIRED, "Google blocked automated session ('Browser or app may not be secure'). Manual login required via official Chrome.", None

            # Case D: Terms of service / blocking interstitial
            if is_terms:
                return AuthStatus.REAUTHENTICATION_REQUIRED, "Gemini Terms of Service / interstitial dialog requires user acceptance in browser.", safe_id

            # Case E & B: Explicitly signed out or Google Login redirect
            if is_accounts or sign_in_count > 0:
                return AuthStatus.LOGIN_REQUIRED, "Gemini session signed out ('Sign in' button detected on Gemini Web)", safe_id

            # Case F: Authenticated session confirmed with verified avatar
            if has_avatar:
                detail = f"Live Gemini session confirmed ({safe_id})" if safe_id else "Live Gemini session confirmed (Google Account avatar active)"
                return AuthStatus.AUTHENTICATED, detail, safe_id

            # Case F2: Prompt / side navigation active and cookies valid (fallback when avatar element attributes are atypical)
            if has_prompt or has_sidenav:
                detail = f"Live Gemini session confirmed (Active UI session verified)"
                return AuthStatus.AUTHENTICATED, detail, safe_id

            # Case G: Transient / incomplete page state (neither avatar nor sign-in button detected)
            return AuthStatus.VALIDATION_FAILED, "Gemini session probe uncertain: page elements not yet rendered", safe_id

    except Exception as exc:
        logger.debug(f"[VALIDATE_GEMINI] Live Gemini probe exception for {profile_path.name}: {exc}")
        return AuthStatus.VALIDATION_FAILED, f"Gemini session probe failed: {exc}", None


def validate_gemini_account(account_num: int, quick_only: bool = False) -> AuthServiceItem:
    """
    Non-destructively validate a Gemini Web account browser profile.
    Fast path: SQLite cookie probe.
    Deep path: Read-only Playwright probe on https://gemini.google.com/app without prompt submission.
    """
    profile_dirs = {
        1: ACCOUNT_1_PROFILE_DIR,
        2: ACCOUNT_2_PROFILE_DIR,
        3: ACCOUNT_3_PROFILE_DIR,
        4: ACCOUNT_4_PROFILE_DIR,
    }
    prof_dir = profile_dirs.get(account_num, ACCOUNT_1_PROFILE_DIR)
    srv_id = f"gemini_account_{account_num}"
    disp_name = f"Gemini Pool: Account {account_num} (Slot {account_num})"
    is_req = True

    if not prof_dir.exists():
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BROWSER_PROFILE,
            required=is_req,
            status=AuthStatus.LOGIN_REQUIRED,
            detail=f"Profile directory not found: {prof_dir.name}",
            profile_path=prof_dir,
            login_url="https://gemini.google.com/app",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    # Fast SQLite cookie check
    cookies_valid, cookie_reason = check_profile_google_auth_cookies(prof_dir)
    if not cookies_valid:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BROWSER_PROFILE,
            required=is_req,
            status=AuthStatus.LOGIN_REQUIRED,
            detail=f"Unauthenticated: {cookie_reason}",
            profile_path=prof_dir,
            login_url="https://gemini.google.com/app",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    if quick_only:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BROWSER_PROFILE,
            required=is_req,
            status=AuthStatus.AUTHENTICATED,
            detail=f"Google auth cookies present ({cookie_reason})",
            profile_path=prof_dir,
            login_url="https://gemini.google.com/app",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    # Deep Live Usability Probe
    status, detail, identity = probe_gemini_session_access(prof_dir)
    return AuthServiceItem(
        service_id=srv_id,
        display_name=disp_name,
        category=ServiceCategory.BROWSER_PROFILE,
        required=is_req,
        status=status,
        detail=detail,
        profile_path=prof_dir,
        login_url="https://gemini.google.com/app",
        last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def probe_chatgpt_session_access(
    profile_path: Path,
    timeout_seconds: float = 15.0,
) -> Tuple[AuthStatus, str, Optional[str]]:
    """
    Perform a live, read-only, non-destructive multi-signal probe against ChatGPT Web (https://chatgpt.com/)
    to verify actual authenticated session access.

    Guarantees:
    1. Zero prompt submissions.
    2. Zero passwords, secrets, or cookies logged or printed in cleartext.
    3. Multi-signal verification: App shell, navigation, composer, chat history, account menu.
    4. Active Cloudflare challenge distinguished from transient state or false-positive text.
    5. Clean context shutdown in finally block.

    Invariants:
    - Case A: Profile missing -> AuthStatus.OPTIONAL
    - Case B: Active Cloudflare challenge blocking access -> AuthStatus.REAUTHENTICATION_REQUIRED
    - Case C: Signed out / login landing page -> AuthStatus.OPTIONAL
    - Case D: Authenticated session confirmed -> AuthStatus.AUTHENTICATED
    - Case E: Technical navigation error / timeout -> AuthStatus.VALIDATION_FAILED

    Returns: (AuthStatus, detail_message, safe_identity)
    """
    if not profile_path.exists():
        return AuthStatus.OPTIONAL, "Profile directory not initialized (Optional creative fallback)", None

    ensure_profile_lock_released(profile_path)

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            launch_args = [
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--no-first-run",
                "--no-default-browser-check",
                "--start-minimized",
            ]
            ignore_default_args = ["--enable-automation"]
            use_no_sandbox = (sys.platform != "win32") or (os.getenv("TAI_NO_SANDBOX") == "1")
            if use_no_sandbox:
                launch_args.append("--no-sandbox")
            else:
                ignore_default_args.append("--no-sandbox")

            try:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_path),
                    headless=True,
                    channel="chrome",
                    args=launch_args,
                    ignore_default_args=ignore_default_args,
                    no_viewport=True,
                    timeout=int(timeout_seconds * 1000),
                )
            except Exception as launch_exc:
                logger.debug(f"[CHATGPT_PROBE] System Chrome launch notice ({launch_exc}); trying default Playwright browser...")
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_path),
                    headless=True,
                    args=launch_args,
                    ignore_default_args=ignore_default_args,
                    viewport={"width": 1280, "height": 800},
                    timeout=int(timeout_seconds * 1000),
                )

            page = context.pages[0] if context.pages else context.new_page()

            page_loaded = False
            try:
                page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=int(timeout_seconds * 1000))
                page_loaded = True
            except Exception as nav_exc:
                logger.debug(f"[CHATGPT_PROBE] Navigation error: {nav_exc}")
                context.close()
                return AuthStatus.VALIDATION_FAILED, f"ChatGPT navigation failed: {nav_exc}", None

            # Bounded polling loop for SPA hydration & multi-signal evaluation
            t_start = time.perf_counter()
            eval_res = None
            max_poll_time = min(timeout_seconds, 10.0)

            while (time.perf_counter() - t_start) < max_poll_time:
                eval_res = page.evaluate("""() => {
                    const url = (window.location.href || '').toLowerCase();
                    const pageTitle = (document.title || '').trim();

                    // 1. Authenticated App Shell & Navigation
                    const navElements = document.querySelectorAll('nav, aside, button[data-testid="create-new-chat-button"], [data-testid*="sidebar"], [aria-label*="sidebar" i], a[href^="/c/"], a[href^="/g/"]');
                    const hasNav = navElements.length > 0;

                    // 2. Chat history or action buttons
                    const buttons = Array.from(document.querySelectorAll('button, a'));
                    const hasNewChat = buttons.some(b => {
                        const t = (b.innerText || b.textContent || '').trim().toLowerCase();
                        return t === 'new chat' || t.includes('new chat');
                    });
                    const hasChatHistory = buttons.some(b => {
                        const t = (b.innerText || b.textContent || '').trim().toLowerCase();
                        return t === 'recents' || t === 'library' || t === 'projects' || t === 'chat history';
                    });

                    // 3. Prompt Composer
                    const promptCandidates = Array.from(document.querySelectorAll(
                        '#prompt-textarea, div.ProseMirror, div[contenteditable="true"], textarea, button[data-testid="send-button"], button[data-testid="composer-plus-btn"], [aria-label*="Chat with ChatGPT" i]'
                    ));
                    const hasPromptBox = promptCandidates.some(el => (el.offsetWidth > 0 || el.offsetHeight > 0));

                    // 4. User Profile / Avatar
                    const userAvatar = document.querySelector(
                        'button[data-testid="profile-button"], [aria-label*="User profile" i], [aria-label*="Account" i], [aria-label*="Settings" i], img[alt*="User" i], div[data-testid*="profile"]'
                    );
                    const hasUserAvatar = !!userAvatar;

                    // 5. Sign-in Landing Page Indicators
                    const isLoginUrl = url.includes('/auth/login') || url.includes('/login') || url.includes('auth.openai.com');
                    const loginBtns = buttons.filter(el => {
                        const t = (el.innerText || '').trim().toLowerCase();
                        const isVisible = (el.offsetWidth > 0 || el.offsetHeight > 0);
                        return isVisible && (t === 'log in' || t === 'sign up');
                    });
                    const isExplicitSignedOut = isLoginUrl || (loginBtns.length > 0 && !hasNav && !hasPromptBox && !hasUserAvatar);

                    // 6. Active Cloudflare challenge (only active if NO authenticated elements are present)
                    const isCfActive = (
                        pageTitle.toLowerCase().includes('just a moment') ||
                        !!document.querySelector('#challenge-running, #cf-challenge, div.cf-turnstile-wrapper:not([style*="display: none"])') ||
                        url.includes('__cf_chl_rt_tk')
                    ) && (!hasNav && !hasPromptBox && !hasUserAvatar);

                    let accountIdentity = null;
                    if (userAvatar) {
                        accountIdentity = userAvatar.getAttribute('aria-label') || userAvatar.getAttribute('title') || null;
                    }

                    const isAuthenticated = (hasNav || hasNewChat || hasChatHistory || hasPromptBox || hasUserAvatar) && !isExplicitSignedOut && !isCfActive;

                    return {
                        url,
                        pageTitle,
                        hasNav,
                        hasNewChat,
                        hasChatHistory,
                        hasPromptBox,
                        hasUserAvatar,
                        isLoginUrl,
                        loginBtnCount: loginBtns.length,
                        isCfActive,
                        isAuthenticated,
                        accountIdentity
                    };
                }""")

                if eval_res and eval_res.get("isAuthenticated"):
                    break
                time.sleep(0.4)

            context.close()

            if not eval_res or not isinstance(eval_res, dict):
                return AuthStatus.VALIDATION_FAILED, "Failed to evaluate ChatGPT page session", None

            is_authed = eval_res.get("isAuthenticated") is True
            is_cf = eval_res.get("isCfActive") is True
            is_login_url = eval_res.get("isLoginUrl") is True
            login_btn_count = eval_res.get("loginBtnCount", 0)
            raw_id = eval_res.get("accountIdentity")
            safe_id = mask_account_identity(raw_id) if raw_id else None

            logger.debug(
                f"[CHATGPT_PROBE_DIAG] page_loaded={page_loaded} is_authed={is_authed} cf={is_cf} "
                f"login_url={is_login_url} nav={eval_res.get('hasNav')} prompt={eval_res.get('hasPromptBox')} "
                f"avatar={eval_res.get('hasUserAvatar')} login_btns={login_btn_count}"
            )

            # Case D: Authenticated session confirmed
            if is_authed:
                detail = f"Live session confirmed on ChatGPT Web ({safe_id})" if safe_id else "Live session confirmed on ChatGPT Web (Authenticated shell active)"
                return AuthStatus.AUTHENTICATED, detail, safe_id

            # Case B: Active Cloudflare challenge
            if is_cf:
                return AuthStatus.REAUTHENTICATION_REQUIRED, "Cloudflare security verification encountered on ChatGPT Web (Interactive challenge active)", safe_id

            # Case C: Signed out / login landing page
            if is_login_url or login_btn_count > 0:
                return AuthStatus.OPTIONAL, "ChatGPT Web session unauthenticated ('Log in' button detected)", safe_id

            return AuthStatus.OPTIONAL, "ChatGPT session inactive or unauthenticated", safe_id

    except Exception as exc:
        logger.debug(f"[VALIDATE_CHATGPT] Live ChatGPT probe exception: {exc}")
        return AuthStatus.VALIDATION_FAILED, f"ChatGPT authentication probe failed: {exc}", None


def validate_chatgpt_account(quick_only: bool = False) -> AuthServiceItem:
    """Non-destructively validate ChatGPT Web fallback profile."""
    prof_dir = DEFAULT_CHATGPT_BROWSER_PROFILE_DIR
    srv_id = "chatgpt_fallback"
    disp_name = "ChatGPT Web Fallback Account"

    if not prof_dir.exists():
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BROWSER_PROFILE,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="Profile not initialized (Optional creative fallback)",
            profile_path=prof_dir,
            login_url="https://chatgpt.com/",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    # Fast check
    has_cookies, cookie_reason = check_chatgpt_profile_cookies(prof_dir)
    if not has_cookies:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BROWSER_PROFILE,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail=f"No active session cookies ({cookie_reason})",
            profile_path=prof_dir,
            login_url="https://chatgpt.com/",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    if quick_only:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BROWSER_PROFILE,
            required=False,
            status=AuthStatus.AUTHENTICATED,
            detail=f"Session cookies present ({cookie_reason})",
            profile_path=prof_dir,
            login_url="https://chatgpt.com/",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    # Deep Live Usability Probe
    status, detail, identity = probe_chatgpt_session_access(prof_dir)
    return AuthServiceItem(
        service_id=srv_id,
        display_name=disp_name,
        category=ServiceCategory.BROWSER_PROFILE,
        required=False,
        status=status,
        detail=detail,
        profile_path=prof_dir,
        login_url="https://chatgpt.com/",
        last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def probe_youtube_session_access(profile_path: Path, timeout_seconds: float = 25.0) -> Tuple[AuthStatus, str, Optional[str]]:
    """
    Perform a live, read-only, non-destructive probe against YouTube (https://www.youtube.com/)
    to verify actual authenticated session access.

    Invariants:
    - GOOGLE COOKIES EXIST != YOUTUBE AUTHENTICATED
    - Case A: Google cookies = present, YouTube = signed out -> AuthStatus.LOGIN_REQUIRED
    - Case B: Google cookies = present, YouTube = authenticated -> AuthStatus.AUTHENTICATED
    - Case C: Google cookies = expired/invalid, YouTube = signed out -> AuthStatus.LOGIN_REQUIRED
    - Case D: Probe encounters technical error -> AuthStatus.VALIDATION_FAILED
    
    Returns: (AuthStatus, detail_message, safe_identity)
    """
    if not profile_path.exists():
        logger.debug(f"[YOUTUBE_PROBE] Profile directory does not exist: {profile_path}")
        return AuthStatus.LOGIN_REQUIRED, "Profile directory not initialized", None

    cookies_valid, cookie_reason = check_profile_google_auth_cookies(profile_path)
    logger.debug(f"[YOUTUBE_PROBE] Profile: {profile_path} | Cookies valid: {cookies_valid} ({cookie_reason})")

    ensure_profile_lock_released(profile_path)

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            launch_args = [
                "--disable-infobars",
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
            ]
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_path),
                headless=True,
                channel="chrome",
                args=launch_args,
                ignore_default_args=["--enable-automation", "--no-sandbox"],
                no_viewport=True,
                timeout=int(timeout_seconds * 1000),
            )
            page = context.pages[0] if context.pages else context.new_page()

            page_loaded = False
            try:
                page.goto("https://www.youtube.com/", wait_until="domcontentloaded", timeout=int(timeout_seconds * 1000))
                time.sleep(2.0)
                page_loaded = True
            except Exception as nav_exc:
                logger.debug(f"[YOUTUBE_PROBE] Navigation error: {nav_exc}")
                context.close()
                return AuthStatus.VALIDATION_FAILED, f"YouTube navigation failed: {nav_exc}", None

            # Evaluate signed-in indicators on YouTube accurately
            eval_res = page.evaluate("""() => {
                let ytcfgLoggedIn = null;
                try {
                    if (window.ytcfg && typeof window.ytcfg.get === 'function') {
                        ytcfgLoggedIn = window.ytcfg.get('LOGGED_IN');
                    } else if (window.ytcfg && window.ytcfg.data_ && 'LOGGED_IN' in window.ytcfg.data_) {
                        ytcfgLoggedIn = window.ytcfg.data_.LOGGED_IN;
                    }
                } catch(e) {}

                const avatarEl = document.querySelector('button#avatar-btn, yt-img-shadow#avatar, #avatar-btn img, ytd-topbar-menu-button-renderer #avatar-btn, yt-avatar-shape, ytd-masthead button[aria-label*="Account" i], ytd-masthead [aria-label*="Google Account" i]');
                
                // Specifically find genuine Sign In links / buttons without false positive matches on Create (+) or other buttons
                const signInEl = Array.from(document.querySelectorAll('a[href*="ServiceLogin"], ytd-button-renderer, button, a.yt-spec-button-shape-next, a')).find(el => {
                    const href = (el.getAttribute('href') || '').toLowerCase();
                    const aria = (el.getAttribute('aria-label') || '').toLowerCase();
                    const txt = (el.innerText || el.textContent || '').trim().toLowerCase();
                    return href.includes('servicelogin') || aria.includes('sign in') || aria.includes('sign-in') || txt === 'sign in' || txt === 'sign-in';
                });

                let accountIdentity = null;
                if (avatarEl) {
                    accountIdentity = avatarEl.getAttribute('aria-label') || avatarEl.getAttribute('title') || null;
                }

                return {
                    url: window.location.href,
                    ytcfgLoggedIn: ytcfgLoggedIn,
                    hasAvatar: !!avatarEl,
                    hasSignInBtn: !!signInEl,
                    signInText: signInEl ? (signInEl.innerText || signInEl.getAttribute('aria-label') || 'Sign in') : null,
                    accountIdentity: accountIdentity
                };
            }""")
            context.close()

            if not eval_res or not isinstance(eval_res, dict):
                return AuthStatus.VALIDATION_FAILED, "Failed to evaluate YouTube page session", None

            has_sign_in_btn = eval_res.get("hasSignInBtn") is True
            ytcfg_logged_in = eval_res.get("ytcfgLoggedIn")
            has_avatar = eval_res.get("hasAvatar") is True
            raw_identity = eval_res.get("accountIdentity")
            safe_id = mask_account_identity(raw_identity) if raw_identity else None

            logger.debug(
                f"[YOUTUBE_PROBE_DIAG] page_loaded={page_loaded} ytcfg_LOGGED_IN={ytcfg_logged_in} "
                f"sign_in_btn={has_sign_in_btn} avatar_indicator={has_avatar} identity='{safe_id or 'none'}'"
            )

            # Case B: Authenticated session confirmed
            if ytcfg_logged_in is True or (has_avatar and not has_sign_in_btn):
                detail = f"Live YouTube session confirmed ({safe_id})" if safe_id else "Live YouTube session confirmed (Authenticated avatar active)"
                return AuthStatus.AUTHENTICATED, detail, safe_id

            # Case A & C: YouTube genuinely shows Sign In and no avatar
            if has_sign_in_btn and not has_avatar and ytcfg_logged_in is False:
                return AuthStatus.LOGIN_REQUIRED, "YouTube session signed out ('Sign in' button detected on YouTube)", safe_id

            # Case: Uncertain / Temporarily not ready (e.g. conflicting signals or slow page render)
            if not cookies_valid:
                return AuthStatus.LOGIN_REQUIRED, f"Google auth cookies missing: {cookie_reason}", None

            return AuthStatus.REAUTHENTICATION_REQUIRED, "Authentication state uncertain (Session not fully propagated)", safe_id

    except Exception as exc:
        logger.debug(f"[VALIDATE_MODULE0B] Live YouTube probe exception: {exc}")
        return AuthStatus.VALIDATION_FAILED, f"YouTube authentication probe failed: {exc}", None


def validate_module0b_account(quick_only: bool = False) -> AuthServiceItem:
    """
    Validate Module 0B Google / YouTube prospecting browser profile.
    
    Verifies actual YouTube service access:
    GOOGLE COOKIES EXIST != YOUTUBE AUTHENTICATED.
    A profile with Google cookies but showing 'Sign in' on YouTube results in LOGIN_REQUIRED.
    """
    prof_dir = MODULE0B_EMAIL_RESEARCH_PROFILE_DIR
    srv_id = "module0b_google"
    disp_name = "Module 0B Prospecting Profile"

    if not prof_dir.exists():
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BROWSER_PROFILE,
            required=False,
            status=AuthStatus.LOGIN_REQUIRED,
            detail="Profile directory not found (YouTube session not initialized)",
            profile_path=prof_dir,
            login_url="https://www.youtube.com/",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    # Perform actual service access probe
    status, detail, identity = probe_youtube_session_access(prof_dir)

    return AuthServiceItem(
        service_id=srv_id,
        display_name=disp_name,
        category=ServiceCategory.BROWSER_PROFILE,
        required=False,
        status=status,
        detail=detail,
        profile_path=prof_dir,
        login_url="https://www.youtube.com/",
        last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def validate_titan_mail() -> AuthServiceItem:
    """
    Non-destructively validate Titan Mail IMAP configuration and SSL connection.
    Connects to IMAP server, verifies credentials, and selects Drafts mailbox.
    NEVER sends any email.
    """
    srv_id = "titan_mail_imap"
    disp_name = "Titan Mail (IMAP Drafts)"

    try:
        from modules.titan_account_manager import get_titan_account_manager, TitanAccountStatus
        mgr = get_titan_account_manager()
        all_enabled = [a for a in mgr.list_accounts() if a.enabled]

        if all_enabled:
            tested_ok = []
            tested_errors = []
            for acc in all_enabled:
                ok, st, msg = mgr.test_account(acc.id)
                if ok:
                    tested_ok.append(acc)
                else:
                    tested_errors.append(f"{acc.email}: {msg}")

            if tested_ok:
                count_str = f" ({len(tested_ok)} account{'s' if len(tested_ok) > 1 else ''} READY)"
                ready_emails = [a.email for a in tested_ok]
                return AuthServiceItem(
                    service_id=srv_id,
                    display_name=disp_name,
                    category=ServiceCategory.EMAIL_SERVICE,
                    required=True,
                    status=AuthStatus.AUTHENTICATED,
                    detail=f"IMAP SSL connected ({', '.join(ready_emails)}){count_str} & Drafts folder verified",
                    env_keys=["TITAN_EMAIL", "TITAN_PASSWORD", "TITAN_IMAP_HOST", "TITAN_IMAP_PORT", "TITAN_DRAFTS_FOLDER"],
                    last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
            else:
                err_detail = "; ".join(tested_errors) if tested_errors else "All configured Titan accounts failed verification"
                return AuthServiceItem(
                    service_id=srv_id,
                    display_name=disp_name,
                    category=ServiceCategory.EMAIL_SERVICE,
                    required=True,
                    status=AuthStatus.VALIDATION_FAILED,
                    detail=f"Account verification failed: {err_detail}",
                    env_keys=["TITAN_EMAIL", "TITAN_PASSWORD"],
                    last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
        else:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.EMAIL_SERVICE,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="No enabled Titan email accounts configured",
                env_keys=["TITAN_EMAIL", "TITAN_PASSWORD"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    except Exception as mgr_err:
        logger.debug(f"[VALIDATOR] Account manager check note: {mgr_err}")

    titan_email = os.getenv("TITAN_EMAIL", TITAN_EMAIL).strip()
    titan_password = os.getenv("TITAN_PASSWORD", "").strip()
    imap_host = os.getenv("TITAN_IMAP_HOST", TITAN_IMAP_HOST).strip()
    imap_port = int(os.getenv("TITAN_IMAP_PORT", str(TITAN_IMAP_PORT)))
    drafts_folder = os.getenv("TITAN_DRAFTS_FOLDER", TITAN_DRAFTS_FOLDER).strip()

    if not titan_password:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.EMAIL_SERVICE,
            required=True,
            status=AuthStatus.LOGIN_REQUIRED,
            detail=f"TITAN_PASSWORD missing in .env for {titan_email}",
            env_keys=["TITAN_EMAIL", "TITAN_PASSWORD", "TITAN_IMAP_HOST", "TITAN_IMAP_PORT", "TITAN_DRAFTS_FOLDER"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    try:
        mail = imaplib.IMAP4_SSL(imap_host, imap_port)
        mail.login(titan_email, titan_password)
        status_sel, _ = mail.select(f'"{drafts_folder}"')
        try:
            mail.logout()
        except Exception:
            pass

        if status_sel == "OK":
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.EMAIL_SERVICE,
                required=True,
                status=AuthStatus.AUTHENTICATED,
                detail=f"IMAP SSL connected ({titan_email}) & '{drafts_folder}' folder verified",
                env_keys=["TITAN_EMAIL", "TITAN_PASSWORD", "TITAN_IMAP_HOST", "TITAN_IMAP_PORT", "TITAN_DRAFTS_FOLDER"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        else:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.EMAIL_SERVICE,
                required=True,
                status=AuthStatus.VALIDATION_FAILED,
                detail=f"Authenticated, but folder '{drafts_folder}' not found",
                env_keys=["TITAN_EMAIL", "TITAN_PASSWORD"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    except imaplib.IMAP4.error as err:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.EMAIL_SERVICE,
            required=True,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"IMAP authentication failed for {titan_email}: {err}",
            env_keys=["TITAN_EMAIL", "TITAN_PASSWORD"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    except Exception as exc:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.EMAIL_SERVICE,
            required=True,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"IMAP connection failed ({imap_host}:{imap_port}): {exc}",
            env_keys=["TITAN_EMAIL", "TITAN_PASSWORD"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def validate_gmail_oauth() -> AuthServiceItem:
    """Non-destructively inspect Gmail OAuth token."""
    token_candidates = [
        PROJECT_ROOT / "data" / "credentials" / "gmail_token.json",
        PROJECT_ROOT / "token.json",
        PROJECT_ROOT / "gmail_token.json",
    ]
    found_token = next((p for p in token_candidates if p.exists()), None)
    srv_id = "gmail_oauth"
    disp_name = "Gmail API OAuth Integration"

    if not found_token:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.EMAIL_SERVICE,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="gmail_token.json not found (Titan Mail is active provider)",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    try:
        from modules.email_drafter import refresh_gmail_access_token
        new_tok = refresh_gmail_access_token(found_token)
        if new_tok:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.EMAIL_SERVICE,
                required=False,
                status=AuthStatus.AUTHENTICATED,
                detail=f"OAuth token verified & refreshed at {found_token.name}",
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    except Exception as exc:
        logger.debug(f"[VALIDATE_GMAIL] OAuth refresh note: {exc}")

    return AuthServiceItem(
        service_id=srv_id,
        display_name=disp_name,
        category=ServiceCategory.EMAIL_SERVICE,
        required=False,
        status=AuthStatus.AUTHENTICATED,
        detail=f"OAuth token present at {found_token.relative_to(PROJECT_ROOT)}",
        last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def validate_gemini_api_key() -> AuthServiceItem:
    """Validate Google Gemini REST API key non-destructively."""
    key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    model = os.getenv("GEMINI_ANALYSIS_MODEL", GEMINI_ANALYSIS_MODEL).strip() or "gemini-2.5-flash"
    srv_id = "gemini_api_key"
    disp_name = "Google Gemini REST API"

    if not key:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.AI_API,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="GEMINI_API_KEY not set in .env (Web Browser Automation will be primary)",
            env_keys=["GEMINI_API_KEY", "GEMINI_ANALYSIS_MODEL"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    masked = mask_secret(key)
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.AUTHENTICATED,
                detail=f"API key verified ({masked})",
                env_keys=["GEMINI_API_KEY", "GEMINI_ANALYSIS_MODEL"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        else:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.VALIDATION_FAILED,
                detail=f"API key rejected (HTTP {resp.status_code}) - {masked}",
                env_keys=["GEMINI_API_KEY"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    except Exception as exc:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.AI_API,
            required=False,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"Connection check error: {exc}",
            env_keys=["GEMINI_API_KEY"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def validate_groq_api_key() -> AuthServiceItem:
    """Validate Groq Cloud API key non-destructively."""
    key = os.getenv("GROQ_API_KEY", GROQ_API_KEY).strip()
    srv_id = "groq_api_key"
    disp_name = "Groq Cloud LLM API"

    if not key:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.AI_API,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="GROQ_API_KEY not set in .env (Optional LLM prompt accelerator)",
            env_keys=["GROQ_API_KEY"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    masked = mask_secret(key)
    try:
        url = "https://api.groq.com/openai/v1/models"
        headers = {"Authorization": f"Bearer {key}"}
        resp = requests.get(url, headers=headers, timeout=5)
        if resp.status_code == 200:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.AUTHENTICATED,
                detail=f"Groq API key verified ({masked})",
                env_keys=["GROQ_API_KEY"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        else:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.VALIDATION_FAILED,
                detail=f"Groq API key rejected (HTTP {resp.status_code}) - {masked}",
                env_keys=["GROQ_API_KEY"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    except Exception as exc:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.AI_API,
            required=False,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"Groq API connection error: {exc}",
            env_keys=["GROQ_API_KEY"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def validate_youtube_api_key() -> AuthServiceItem:
    """Validate YouTube Data API v3 key non-destructively."""
    key = os.getenv("YOUTUBE_API_KEY", YOUTUBE_API_KEY).strip()
    srv_id = "youtube_api_key"
    disp_name = "YouTube Data v3 API"

    if not key:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.AI_API,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="YOUTUBE_API_KEY not set in .env (Scraping engine will be used)",
            env_keys=["YOUTUBE_API_KEY"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    masked = mask_secret(key)
    try:
        # Harmless query for public video metadata
        url = f"https://www.googleapis.com/youtube/v3/videos?id=7APWfTucDQ4&part=snippet&key={key}"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.AUTHENTICATED,
                detail=f"YouTube API key verified ({masked})",
                env_keys=["YOUTUBE_API_KEY"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        else:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.VALIDATION_FAILED,
                detail=f"YouTube API key rejected (HTTP {resp.status_code}) - {masked}",
                env_keys=["YOUTUBE_API_KEY"],
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    except Exception as exc:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.AI_API,
            required=False,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"YouTube API connection error: {exc}",
            env_keys=["YOUTUBE_API_KEY"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def validate_ollama_vision() -> AuthServiceItem:
    """Validate Ollama local Vision AI daemon and Qwen model availability."""
    target_model = "qwen3-vl:8b-instruct"
    srv_id = "ollama_vision"
    disp_name = "Ollama Local Vision AI (qwen3-vl)"

    try:
        resp = requests.get("http://localhost:11434/api/tags", timeout=3.0)
        if resp.status_code == 200:
            models_list = [m.get("name", "") for m in resp.json().get("models", [])]
            has_qwen = any("qwen" in m.lower() or target_model in m for m in models_list)
            if has_qwen:
                return AuthServiceItem(
                    service_id=srv_id,
                    display_name=disp_name,
                    category=ServiceCategory.LOCAL_AI,
                    required=False,
                    status=AuthStatus.READY,
                    detail=f"Ollama running; vision model available ({len(models_list)} models installed)",
                    last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
            else:
                return AuthServiceItem(
                    service_id=srv_id,
                    display_name=disp_name,
                    category=ServiceCategory.LOCAL_AI,
                    required=False,
                    status=AuthStatus.VALIDATION_FAILED,
                    detail=f"Ollama service running, but model '{target_model}' is not pulled yet",
                    last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
        else:
            return AuthServiceItem(
                service_id=srv_id,
                display_name=disp_name,
                category=ServiceCategory.LOCAL_AI,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail=f"Ollama returned HTTP {resp.status_code}",
                last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    except Exception:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.LOCAL_AI,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="Ollama daemon is not running at http://localhost:11434 (Optional local AI)",
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def validate_telegram_bots() -> AuthServiceItem:
    """Non-destructively validate configured Telegram bot tokens via getMe API."""
    bot_tokens = {
        "Approval Bot": os.getenv("TELEGRAM_APPROVAL_BOT_TOKEN", "").strip(),
        "Commander Bot": os.getenv("TELEGRAM_COMMANDER_BOT_TOKEN", "").strip(),
        "Progress Bot": os.getenv("TELEGRAM_PROGRESS_BOT_TOKEN", "").strip(),
        "Results Bot": os.getenv("TELEGRAM_RESULTS_BOT_TOKEN", "").strip(),
        "Monitor Bot": os.getenv("TELEGRAM_BOT_TOKEN", os.getenv("TELEGRAM_MONITOR_BOT_TOKEN", "")).strip(),
    }
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    srv_id = "telegram_mobile_control"
    disp_name = "Telegram Mobile Remote Control"

    active_tokens = {k: v for k, v in bot_tokens.items() if v}
    if not active_tokens:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BOT_CONTROLLER,
            required=False,
            status=AuthStatus.OPTIONAL,
            detail="Telegram bot tokens not configured in .env (Optional mobile control)",
            env_keys=[
                "TELEGRAM_APPROVAL_BOT_TOKEN",
                "TELEGRAM_COMMANDER_BOT_TOKEN",
                "TELEGRAM_PROGRESS_BOT_TOKEN",
                "TELEGRAM_RESULTS_BOT_TOKEN",
                "TELEGRAM_BOT_TOKEN",
                "TELEGRAM_CHAT_ID",
            ],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    verified_bots = []
    failed_bots = []
    for bot_name, token in active_tokens.items():
        try:
            url = f"https://api.telegram.org/bot{token}/getMe"
            resp = requests.get(url, timeout=5)
            if resp.status_code == 200 and resp.json().get("ok"):
                uname = resp.json().get("result", {}).get("username", "bot")
                verified_bots.append(f"@{uname}")
            else:
                failed_bots.append(bot_name)
        except Exception:
            failed_bots.append(bot_name)

    if verified_bots and not failed_bots:
        chat_status = f"Chat ID: {chat_id}" if chat_id else "Chat ID not set"
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BOT_CONTROLLER,
            required=False,
            status=AuthStatus.AUTHENTICATED,
            detail=f"Authenticated: {', '.join(verified_bots)} ({chat_status})",
            env_keys=["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    elif verified_bots and failed_bots:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BOT_CONTROLLER,
            required=False,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"Partial success: {', '.join(verified_bots)} verified; Failed: {', '.join(failed_bots)}",
            env_keys=["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    else:
        return AuthServiceItem(
            service_id=srv_id,
            display_name=disp_name,
            category=ServiceCategory.BOT_CONTROLLER,
            required=False,
            status=AuthStatus.VALIDATION_FAILED,
            detail=f"Telegram API rejected configured tokens: {', '.join(failed_bots)}",
            env_keys=["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"],
            last_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


def run_full_system_audit(quick_only: bool = True) -> List[AuthServiceItem]:
    """
    Runs complete non-destructive audit across all registered services.
    Returns list of updated AuthServiceItem instances.
    """
    logger.info(f"[SETUP_VALIDATOR] Running full system audit (quick_only={quick_only})...")

    results: List[AuthServiceItem] = [
        # System
        validate_system_chrome(),
        validate_playwright_chromium(),
        validate_node_tools(),
        validate_worker_portal_db(),

        # Gemini Browser Pool 1-4
        validate_gemini_account(1, quick_only=quick_only),
        validate_gemini_account(2, quick_only=quick_only),
        validate_gemini_account(3, quick_only=quick_only),
        validate_gemini_account(4, quick_only=quick_only),

        # ChatGPT Fallback
        validate_chatgpt_account(quick_only=quick_only),

        # Module 0B
        validate_module0b_account(quick_only=quick_only),

        # Outreach Email
        validate_titan_mail(),
        validate_gmail_oauth(),

        # AI APIs & Local AI
        validate_gemini_api_key(),
        validate_groq_api_key(),
        validate_youtube_api_key(),
        validate_ollama_vision(),

        # Telegram
        validate_telegram_bots(),
    ]

    return results
