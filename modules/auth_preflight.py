"""
modules/auth_preflight.py
=========================

Production Authentication Preflight Gate for AI Thumbnail Studio.

Performs fast, live, non-destructive authentication and usability checks across all
production generation services BEFORE processing any creator leads:
1. Gemini Web 4-Account Generation Pool (Accounts 1-4, deterministic round-robin)
   - Tier A: Authenticated (Google cookies valid in SQLite store)
   - Tier B: Live Usable (Gemini Web loaded, prompt composer ready, avatar active)
   - Tier C: Production Pool Usable (Router slot registered, enabled, un-quarantined)
2. ChatGPT Web Fallback (Policy-refusal creative fallback)
3. Titan Mail IMAP (Outreach drafts mailbox verification — DRAFT ONLY)
   (or Gmail OAuth if configured)

WORKFLOW:
    AUTH PREFLIGHT
          ↓
    CHECK PRODUCTION SERVICES (Live non-destructive probe)
          ↓
    EVALUATE 4-ACCOUNT GEMINI POOL + REQUIRED SERVICES
          ↓
    HEALTHY?
       FULL CAPACITY (4/4) → Continue into production pipeline
       DEGRADED (1-3/4)     → Identify missing accounts, launch login BATs if interactive,
                              proceed with available healthy slots
       EXHAUSTED (0/4)      → STOP safely before any creator download/processing

SAFETY GUARANTEES:
1. Never deletes, overwrites, resets, or clears healthy browser profiles or cookies.
2. Never submits generation prompts or sends emails during preflight.
3. Never logs, prints, or exposes passwords, API keys, or session tokens.
4. Bounded timeouts ensure preflight never hangs indefinitely.
5. Halts execution before loading, downloading, processing, or modifying creators.csv.
6. Isolated from Module 0B (Module 0B login BAT never launched during production generation).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    EMAIL_PROVIDER,
    MODULE0B_EMAIL_RESEARCH_PROFILE_DIR,
    PROJECT_ROOT,
)
from modules.gemini_account_router import (
    AccountHealthState,
    AccountQuarantineState,
    GeminiAccountRouter,
    check_profile_google_auth_cookies,
    get_global_account_router,
)
from modules.setup.auth_inventory import AuthServiceItem, AuthStatus, ServiceCategory
from modules.setup.validator import (
    check_chatgpt_profile_cookies,
    mask_account_identity,
    validate_chatgpt_account,
    validate_gemini_account,
    validate_gmail_oauth,
    validate_module0b_account,
    validate_titan_mail,
)

# Authoritative mapping of service IDs to existing login BAT files in project root
EXISTING_LOGIN_BAT_MAP: Dict[str, str] = {
    "gemini_account_1": "launch_account_1_auth.bat",
    "gemini_account_2": "launch_account_2_auth.bat",
    "gemini_account_3": "launch_account_3_auth.bat",
    "gemini_account_4": "launch_account_4_auth.bat",
    "chatgpt_fallback": "launch_chatgpt_auth1.bat",
    "module0b_google": "module_0B_google_login.bat",
}

# Process-level state memoization to avoid repeating preflight within the same run
_PREFLIGHT_PASSED_IN_PROCESS: bool = False


@dataclass
class ServiceCheckResult:
    service_id: str
    display_name: str
    category: str
    required: bool
    status: AuthStatus
    detail: str
    is_usable: bool
    bat_file: Optional[str] = None
    safe_identity: Optional[str] = None
    # 3-Tier Status Breakdown
    tier_a_authenticated: bool = False  # Cookies present & valid in SQLite store
    tier_b_live_usable: bool = False    # Web session ready & prompt composer active
    tier_c_router_usable: bool = False  # Router slot registered & ready for acquisition


@dataclass
class PreflightSummary:
    passed: bool
    checks: List[ServiceCheckResult] = field(default_factory=list)
    failed_required: List[ServiceCheckResult] = field(default_factory=list)
    recheck_performed: bool = False
    duration_seconds: float = 0.0
    gemini_pool_total: int = 4
    gemini_pool_usable: int = 0
    gemini_pool_status: str = "UNKNOWN"  # "FULL_CAPACITY", "DEGRADED", "EXHAUSTED"

    @property
    def total_checked(self) -> int:
        return len(self.checks)

    @property
    def total_usable(self) -> int:
        return sum(1 for c in self.checks if c.is_usable)

    @property
    def is_degraded(self) -> bool:
        return 0 < self.gemini_pool_usable < self.gemini_pool_total


def is_preflight_passed() -> bool:
    """Returns True if preflight has already succeeded in the current process or if skipped via env."""
    if os.getenv("TAI_SKIP_AUTH_PREFLIGHT", "").lower() in ("true", "1", "yes"):
        return True
    return _PREFLIGHT_PASSED_IN_PROCESS


def set_preflight_passed(passed: bool = True) -> None:
    """Explicitly set process-level preflight success state."""
    global _PREFLIGHT_PASSED_IN_PROCESS
    _PREFLIGHT_PASSED_IN_PROCESS = passed


def reset_preflight_state() -> None:
    """Reset process-level preflight state (used for testing)."""
    global _PREFLIGHT_PASSED_IN_PROCESS
    _PREFLIGHT_PASSED_IN_PROCESS = False


def execute_login_bat(bat_filename: str, project_root: Optional[Path] = None) -> int:
    """
    Executes an existing project login BAT file to allow manual user authentication.
    Does not automate CAPTCHA, 2FA, or login credentials.
    """
    root = project_root or PROJECT_ROOT
    bat_path = root / bat_filename

    if not bat_path.exists():
        logger.error(f"[AUTH_PREFLIGHT] Login BAT file not found: {bat_path}")
        return 1

    print(f"\n[AUTH_PREFLIGHT] Launching existing login tool: {bat_filename}")
    print(f"               Path: {bat_path}")
    print("------------------------------------------------------------")
    print("[ACTION REQUIRED] Google Chrome Authentication Session")
    print("Instructions:")
    print("1. A Google Chrome browser window will open on your normal interactive desktop.")
    print("2. Please sign in manually, solve any CAPTCHA/2FA challenges.")
    print("3. When finished, close the Chrome window to complete authentication.")
    print("------------------------------------------------------------\n")

    try:
        if sys.platform == "win32":
            res = subprocess.run(["cmd.exe", "/c", str(bat_path)], cwd=str(root))
            return res.returncode
        else:
            # Fallback for POSIX testing environments
            res = subprocess.run(["sh", str(bat_path)], cwd=str(root))
            return res.returncode
    except Exception as exc:
        logger.error(f"[AUTH_PREFLIGHT] Exception executing {bat_filename}: {exc}")
        return 1


class GeminiLoginState(str, Enum):
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    BROWSER_OPEN = "BROWSER_OPEN"
    AUTHENTICATION_PENDING = "AUTHENTICATION_PENDING"
    AUTHENTICATED = "AUTHENTICATED"
    AUTHENTICATION_CONFIRMED = "AUTHENTICATION_CONFIRMED"
    BROWSER_CLOSED = "BROWSER_CLOSED"
    PERSISTED_SESSION_CHECK = "PERSISTED_SESSION_CHECK"
    FAILED = "FAILED"


def execute_gemini_account_login(
    account_number: int,
    timeout_seconds: float = 300.0,
    poll_interval: float = 1.5,
) -> bool:
    """
    Dedicated production Gemini account authentication workflow with explicit FSM:
    - LOGIN_REQUIRED -> BROWSER_OPEN -> AUTHENTICATION_PENDING -> AUTHENTICATED -> AUTHENTICATION_CONFIRMED
    - or AUTHENTICATION_PENDING -> BROWSER_CLOSED -> PERSISTED_SESSION_CHECK -> AUTHENTICATION_CONFIRMED / FAILED

    Supports:
    Case A (Browser remains open):
        User completes auth, in-browser poll detects authenticated session, marks AUTHENTICATED,
        confirms authentication, closes browser context, returns True.
    Case B (User closes Chrome after or during auth):
        Detects browser close immediately without infinite polling.
        Transitions to PERSISTED_SESSION_CHECK, verifies the production profile using
        the legitimate multi-signal session validator (validate_gemini_account).
        If persisted session is valid -> confirms authentication and returns True.
        If persisted session is invalid -> displays clear retry prompt and returns False.
    """
    profile_map = {
        1: ACCOUNT_1_PROFILE_DIR,
        2: ACCOUNT_2_PROFILE_DIR,
        3: ACCOUNT_3_PROFILE_DIR,
        4: ACCOUNT_4_PROFILE_DIR,
    }
    if account_number not in profile_map:
        logger.error(f"[TAI][LOGIN] Invalid Gemini account number: {account_number}")
        return False

    prof_dir = profile_map[account_number]
    prof_dir.mkdir(parents=True, exist_ok=True)

    current_state = GeminiLoginState.LOGIN_REQUIRED
    logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} initial state: {current_state}")

    # 1. Ensure profile lock released
    from modules.gemini_browser_automation import ensure_profile_lock_released, is_user_logged_in
    ensure_profile_lock_released(prof_dir)

    print("\n" + "=" * 60)
    print(f"[ACTION REQUIRED] Gemini Account {account_number} Login Required\n")
    print("Browser is open on your normal interactive desktop.")
    print("Complete Google/Gemini login and any 2FA manually.")
    print("TAI is monitoring authentication in the background.")
    print("=" * 60 + "\n")

    launch_args = [
        "--disable-infobars",
        "--no-sandbox",
        "--disable-blink-features=AutomationControlled",
    ]
    ignore_default_args = ["--enable-automation", "--no-sandbox"]

    from playwright.sync_api import sync_playwright

    context = None
    browser_closed_flag = [False]

    def _mark_closed(*_):
        browser_closed_flag[0] = True

    try:
        with sync_playwright() as p:
            with WorkspaceFocusPreserver(prof_dir, 3):
                try:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(prof_dir.resolve()),
                        headless=False,
                        channel="chrome",
                        args=launch_args,
                        ignore_default_args=ignore_default_args,
                        no_viewport=True,
                    )
                except Exception as launch_err:
                    logger.warning(f"[TAI][LOGIN] Chrome channel launch note: {launch_err}. Trying bundled chromium...")
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(prof_dir.resolve()),
                        headless=False,
                        args=launch_args,
                        ignore_default_args=ignore_default_args,
                        viewport={"width": 1366, "height": 850},
                    )

                current_state = GeminiLoginState.BROWSER_OPEN
                logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} state: {current_state}")

                # Register close listeners
                try:
                    if hasattr(context, "on"):
                        context.on("close", _mark_closed)
                except Exception:
                    pass

                page = context.pages[0] if context.pages else context.new_page()
                try:
                    if hasattr(page, "on"):
                        page.on("close", _mark_closed)
                except Exception:
                    pass

                try:
                    page.goto("https://gemini.google.com/app", wait_until="domcontentloaded", timeout=45000)
                except Exception as nav_exc:
                    logger.debug(f"[TAI][LOGIN] Navigation note: {nav_exc}")

            current_state = GeminiLoginState.AUTHENTICATION_PENDING
            logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} state: {current_state}")

            start_t = time.time()

            while time.time() - start_t < timeout_seconds:
                # Check if browser/context/pages were closed
                is_closed = False
                if browser_closed_flag[0]:
                    is_closed = True
                else:
                    try:
                        if callable(getattr(context, "is_closed", None)) and context.is_closed() is True:
                            is_closed = True
                    except Exception:
                        is_closed = True

                if not is_closed:
                    try:
                        pages = context.pages
                        if not pages or all(pg.is_closed() is True for pg in pages):
                            is_closed = True
                    except Exception:
                        is_closed = True

                if is_closed:
                    current_state = GeminiLoginState.BROWSER_CLOSED
                    logger.info(f"[TAI][LOGIN_FSM] Chrome closed detected for Gemini Account {account_number}.")
                    break

                # Inspect alive pages
                alive_pages = []
                try:
                    alive_pages = [pg for pg in context.pages if pg.is_closed() is not True]
                except Exception:
                    current_state = GeminiLoginState.BROWSER_CLOSED
                    break

                for pg in alive_pages:
                    try:
                        if pg.is_closed() is True:
                            continue
                        url = str(getattr(pg, "url", "") or "").lower()
                        if "accounts.google.com" in url or "servicelogin" in url:
                            continue

                        if is_user_logged_in(pg):
                            app_usable = pg.evaluate("""() => {
                                const avatar = document.querySelector('[aria-label*="Google Account" i], [aria-label*="Account Information" i], a[href*="SignOutOptions"], .gb_d, .gb_k, [aria-label*="Google-konto" i]');
                                const promptBox = document.querySelector('rich-textarea, div[contenteditable="true"], textarea[aria-label*="prompt" i], #prompt-textarea');
                                const sideNav = document.querySelector('side-navigation, side-nav, button[aria-label*="New chat" i]');
                                return !!(avatar || promptBox || sideNav);
                            }""")
                            if app_usable:
                                current_state = GeminiLoginState.AUTHENTICATED
                                logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} state: {current_state}")
                                break
                    except Exception as pg_exc:
                        err_str = str(pg_exc).lower()
                        if "closed" in err_str or "target" in err_str or "destroyed" in err_str:
                            current_state = GeminiLoginState.BROWSER_CLOSED
                            break

                if current_state in (GeminiLoginState.AUTHENTICATED, GeminiLoginState.BROWSER_CLOSED):
                    break

                time.sleep(poll_interval)

    except KeyboardInterrupt:
        print(f"\n[!] Gemini Account {account_number} login aborted by user.\n")
        if context:
            try:
                context.close()
            except Exception:
                pass
        return False
    except Exception as exc:
        err_str = str(exc).lower()
        if "closed" in err_str or "target" in err_str or "destroyed" in err_str or "disconnect" in err_str:
            current_state = GeminiLoginState.BROWSER_CLOSED
            logger.info(f"[TAI][LOGIN] Target/browser closed exception caught: {exc}")
        else:
            logger.error(f"[TAI][LOGIN] Exception during Gemini Account {account_number} login: {exc}")
    finally:
        if context:
            try:
                context.close()
            except Exception:
                pass

    # Resolve state outside browser session
    if current_state == GeminiLoginState.AUTHENTICATED:
        current_state = GeminiLoginState.AUTHENTICATION_CONFIRMED
        logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} final state: {current_state}")
        print(f"\n[PASS] Gemini Account {account_number} Authentication Confirmed!")
        print("       Gemini app shell is reachable and session is usable.\n")
        time.sleep(1.0)
        return True

    if current_state == GeminiLoginState.BROWSER_CLOSED:
        current_state = GeminiLoginState.PERSISTED_SESSION_CHECK
        logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} state: {current_state}")
        print(f"\n[*] Chrome window closed. Checking persisted session authentication for Account {account_number}...")

        # Allow Chromium to flush SQLite cookies
        time.sleep(1.0)
        from modules.gemini_browser_automation import ensure_profile_lock_released
        ensure_profile_lock_released(prof_dir)

        from modules.setup.validator import validate_gemini_account, AuthStatus
        val_item = validate_gemini_account(account_number, quick_only=False)

        if val_item.status in (AuthStatus.AUTHENTICATED, AuthStatus.READY):
            current_state = GeminiLoginState.AUTHENTICATION_CONFIRMED
            logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} final state: {current_state}")
            print(f"\n[PASS] Gemini Account {account_number} Authentication Confirmed!")
            print("       Persisted session verified: Gemini app shell is reachable and usable.\n")
            return True
        else:
            current_state = GeminiLoginState.FAILED
            logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} final state: {current_state}")
            print(f"\n[!] Gemini Account {account_number} authentication was not confirmed.")
            if val_item.detail:
                print(f"    Detail: {val_item.detail}")
            print("    Please select Login again.\n")
            return False

    current_state = GeminiLoginState.FAILED
    logger.info(f"[TAI][LOGIN_FSM] Gemini Account {account_number} timed out.")
    print(f"\n[!] Gemini Account {account_number} login timed out ({int(timeout_seconds)}s).")
    print("    Please select Login again.\n")
    return False


def check_production_service(
    service_id: str,
    quick_only: bool = False,
    router: Optional[GeminiAccountRouter] = None,
) -> ServiceCheckResult:
    """
    Probes an individual service using non-destructive validators and verifies 3-tier status.
    """
    bat_file = EXISTING_LOGIN_BAT_MAP.get(service_id)

    # 1. Gemini Web Multi-Account Pool (Accounts 1-4)
    if service_id.startswith("gemini_account_"):
        acc_num = int(service_id.split("_")[-1])
        item = validate_gemini_account(acc_num, quick_only=quick_only)
        
        # Tier A: Cookies in SQLite store
        tier_a, _ = check_profile_google_auth_cookies(item.profile_path) if item.profile_path else (False, "")
        
        # Tier B: Live Gemini session active (or cookies valid in quick mode)
        tier_b = item.status in (AuthStatus.AUTHENTICATED, AuthStatus.READY)

        # Tier C: Router slot registration & un-quarantined status
        r = router or get_global_account_router()
        acc_cfg = r.get_account(f"ACCOUNT_{acc_num}")
        tier_c = False
        from modules.gemini_account_router import is_account_quarantined
        is_q, q_reason = is_account_quarantined(f"ACCOUNT_{acc_num}")
        if not is_q and item.profile_path:
            is_q, q_reason = is_account_quarantined(item.profile_path)

        if acc_cfg and acc_cfg.enabled and tier_a and tier_b:
            if is_q:
                # Authenticated session valid, but slot is quarantined from generation lease
                acc_cfg.health_state = AccountHealthState.QUARANTINED
                tier_c = False
                ident = (
                    acc_cfg.get_display_identity()
                    if hasattr(acc_cfg, "get_display_identity")
                    else None
                ) or getattr(item, "safe_identity", None)
                detail_msg = f"Authenticated ({ident}) — Quarantined: {q_reason or 'Mandatory operator quarantine active'}" if ident else f"Authenticated — Quarantined: {q_reason or 'Mandatory operator quarantine active'}"
            else:
                acc_cfg.health_state = AccountHealthState.HEALTHY
                acc_cfg.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
                acc_cfg.quarantine_reason = None
                tier_c = True
                detail_msg = item.detail
        elif acc_cfg:
            if is_q:
                acc_cfg.health_state = AccountHealthState.QUARANTINED
                tier_c = False
                detail_msg = f"LOGIN REQUIRED — QUARANTINED: {item.detail or 'Google session missing'}"
            else:
                r.mark_account_unhealthy(
                    f"ACCOUNT_{acc_num}",
                    reason=item.detail or "Authentication required",
                    health_state=AccountHealthState.AUTH_REQUIRED,
                )
                tier_c = False
                detail_msg = item.detail
        else:
            detail_msg = item.detail

        is_usable = tier_a and tier_b and tier_c
        return ServiceCheckResult(
            service_id=item.service_id,
            display_name=item.display_name,
            category=item.category.value if hasattr(item.category, "value") else str(item.category),
            required=True,
            status=item.status,
            detail=detail_msg,
            is_usable=is_usable,
            bat_file=bat_file,
            safe_identity=(
                acc_cfg.get_display_identity()
                if acc_cfg and hasattr(acc_cfg, "get_display_identity")
                else None
            ) or getattr(item, "safe_identity", None),
            tier_a_authenticated=tier_a,
            tier_b_live_usable=tier_b,
            tier_c_router_usable=tier_c,
        )

    # 2. ChatGPT Web Fallback
    elif service_id == "chatgpt_fallback":
        item = validate_chatgpt_account(quick_only=quick_only)
        tier_a, _ = check_chatgpt_profile_cookies(item.profile_path) if item.profile_path else (False, "")
        tier_b = item.status in (AuthStatus.AUTHENTICATED, AuthStatus.READY)
        tier_c = True  # Not slot-routed
        is_usable = tier_b
        return ServiceCheckResult(
            service_id=item.service_id,
            display_name=item.display_name,
            category=item.category.value if hasattr(item.category, "value") else str(item.category),
            required=False,
            status=item.status,
            detail=item.detail,
            is_usable=is_usable,
            bat_file=bat_file,
            tier_a_authenticated=tier_a,
            tier_b_live_usable=tier_b,
            tier_c_router_usable=tier_c,
        )

    # 3. Email Outreach (Titan IMAP or Gmail OAuth)
    elif service_id == "titan_mail_imap":
        item = validate_titan_mail()
        is_usable = item.status in (AuthStatus.AUTHENTICATED, AuthStatus.READY)
        return ServiceCheckResult(
            service_id=item.service_id,
            display_name=item.display_name,
            category=item.category.value if hasattr(item.category, "value") else str(item.category),
            required=True,
            status=item.status,
            detail=item.detail,
            is_usable=is_usable,
            bat_file=None,
            tier_a_authenticated=is_usable,
            tier_b_live_usable=is_usable,
            tier_c_router_usable=True,
        )
    elif service_id == "gmail_oauth":
        item = validate_gmail_oauth()
        is_usable = item.status in (AuthStatus.AUTHENTICATED, AuthStatus.READY)
        return ServiceCheckResult(
            service_id=item.service_id,
            display_name=item.display_name,
            category=item.category.value if hasattr(item.category, "value") else str(item.category),
            required=True,
            status=item.status,
            detail=item.detail,
            is_usable=is_usable,
            bat_file=None,
            tier_a_authenticated=is_usable,
            tier_b_live_usable=is_usable,
            tier_c_router_usable=True,
        )

    # 4. Module 0B Prospecting Profile
    elif service_id == "module0b_google":
        item = validate_module0b_account(quick_only=quick_only)
        tier_a, _ = check_profile_google_auth_cookies(item.profile_path) if item.profile_path else (False, "")
        tier_b = item.status in (AuthStatus.AUTHENTICATED, AuthStatus.READY)
        is_usable = tier_a and tier_b
        return ServiceCheckResult(
            service_id=item.service_id,
            display_name=item.display_name,
            category=item.category.value if hasattr(item.category, "value") else str(item.category),
            required=True,
            status=item.status,
            detail=item.detail,
            is_usable=is_usable,
            bat_file=bat_file,
            tier_a_authenticated=tier_a,
            tier_b_live_usable=tier_b,
            tier_c_router_usable=True,
        )
    else:
        raise ValueError(f"Unknown service ID: {service_id}")


def check_all_production_services(
    quick_only: bool = False,
    include_module0b: bool = False,
    router: Optional[GeminiAccountRouter] = None,
    max_workers: int = 7,
) -> List[ServiceCheckResult]:
    """
    Runs live usability checks in PARALLEL across all production generation services:
    - Gemini Accounts 1-4 (Generation Pool)
    - ChatGPT Web Fallback (Creative Refusal Fallback)
    - Email Outreach (Titan IMAP or Gmail OAuth)
    - Module 0B (If explicitly requested)
    """
    from concurrent.futures import ThreadPoolExecutor

    service_ids = [
        "gemini_account_1",
        "gemini_account_2",
        "gemini_account_3",
        "gemini_account_4",
        "chatgpt_fallback",
        "gmail_oauth" if EMAIL_PROVIDER == "gmail" else "titan_mail_imap",
    ]
    if include_module0b:
        service_ids.append("module0b_google")

    results_by_id: Dict[str, ServiceCheckResult] = {}
    with ThreadPoolExecutor(max_workers=min(len(service_ids), max_workers)) as pool:
        future_map = {
            pool.submit(check_production_service, sid, quick_only, router): sid
            for sid in service_ids
        }
        for future in future_map:
            sid = future_map[future]
            try:
                results_by_id[sid] = future.result()
            except Exception as exc:
                logger.error(f"[AUTH_PREFLIGHT] Exception checking {sid}: {exc}")
                results_by_id[sid] = ServiceCheckResult(
                    service_id=sid,
                    display_name=sid,
                    category="unknown",
                    required=(sid != "chatgpt_fallback"),
                    status=AuthStatus.VALIDATION_FAILED,
                    detail=f"Check exception: {exc}",
                    is_usable=False,
                )

    # Return results strictly in canonical order
    return [results_by_id[sid] for sid in service_ids if sid in results_by_id]


def evaluate_production_readiness(
    checks: List[ServiceCheckResult],
    require_full_gemini_pool: bool = False,
) -> Tuple[bool, List[ServiceCheckResult], str, int, int]:
    """
    Evaluates whether the production pipeline can safely execute across all services.

    Gemini Pool Capacity:
    - 4/4 usable -> FULL_CAPACITY (100%) -> PASS
    - 1-3/4 usable -> DEGRADED -> PASS with clear warnings identifying unusable account(s)
    - 0/4 usable -> EXHAUSTED -> FAIL (halt before creator processing)

    Returns:
        (is_ready, failed_required, pool_status, gemini_usable_count, gemini_total_count)
    """
    gemini_checks = [c for c in checks if c.service_id.startswith("gemini_account_")]
    gemini_usable = [c for c in gemini_checks if c.is_usable]
    gemini_total = len(gemini_checks) if gemini_checks else 4
    gemini_usable_cnt = len(gemini_usable)

    if gemini_usable_cnt == gemini_total and gemini_total > 0:
        pool_status = "FULL_CAPACITY"
    elif gemini_usable_cnt > 0:
        pool_status = "DEGRADED"
    else:
        pool_status = "EXHAUSTED"

    # Non-Gemini required services (e.g. Titan IMAP)
    other_required_failed = [
        c for c in checks
        if not c.service_id.startswith("gemini_account_") and c.required and not c.is_usable
    ]

    failed_required: List[ServiceCheckResult] = list(other_required_failed)

    if pool_status == "EXHAUSTED":
        failed_required.extend([c for c in gemini_checks if not c.is_usable])
        is_ready = False
    elif pool_status == "DEGRADED":
        if require_full_gemini_pool:
            failed_required.extend([c for c in gemini_checks if not c.is_usable])
            is_ready = False
        else:
            is_ready = (len(other_required_failed) == 0)
    else:  # FULL_CAPACITY
        is_ready = (len(other_required_failed) == 0)

    return is_ready, failed_required, pool_status, gemini_usable_cnt, gemini_total


def format_preflight_table(
    checks: List[ServiceCheckResult],
    title: str = "PRODUCTION AUTH PREFLIGHT",
    pool_status: str = "UNKNOWN",
    usable_gemini: int = 0,
    total_gemini: int = 4,
) -> str:
    """Renders a clean, formatted ASCII status table with 3-tier status for the console."""
    lines = [
        "",
        "=" * 92,
        f" AI THUMBNAIL STUDIO -- {title}",
        "=" * 92,
        f" {'SERVICE':<34} {'STATUS':<18} {'USABLE':<8} {'TIER A':<8} {'TIER B':<8} {'TIER C':<8} {'DETAIL'}",
        "-" * 92,
    ]

    for c in checks:
        disp = c.display_name
        st_val = c.status.value if hasattr(c.status, "value") else str(c.status)
        usable_str = "YES" if c.is_usable else "NO"
        t_a = "PASS" if c.tier_a_authenticated else "FAIL"
        t_b = "PASS" if c.tier_b_live_usable else "FAIL"
        t_c = "PASS" if c.tier_c_router_usable else ("N/A" if not c.service_id.startswith("gemini_account_") else "FAIL")
        safe_detail = c.detail[:28] + "..." if len(c.detail) > 28 else c.detail

        lines.append(f" {disp:<34} {st_val:<18} {usable_str:<8} {t_a:<8} {t_b:<8} {t_c:<8} {safe_detail}")

    lines.append("-" * 92)

    # Pool Health Summary Banner
    pct = int((usable_gemini / total_gemini) * 100) if total_gemini > 0 else 0
    if pool_status == "FULL_CAPACITY":
        lines.append(f" GEMINI GENERATION POOL: {usable_gemini}/{total_gemini} ACCOUNTS OPERATIONAL ({pct}% FULL CAPACITY)")
    elif pool_status == "DEGRADED":
        unusable_names = [c.display_name for c in checks if c.service_id.startswith("gemini_account_") and not c.is_usable]
        lines.append(f" GEMINI GENERATION POOL: {usable_gemini}/{total_gemini} ACCOUNTS OPERATIONAL ({pct}% CAPACITY - DEGRADED)")
        lines.append(f" [!] Unusable Gemini Account(s): {', '.join(unusable_names)}")
    elif pool_status == "EXHAUSTED":
        lines.append(f" GEMINI GENERATION POOL: 0/{total_gemini} ACCOUNTS OPERATIONAL (0% - POOL EXHAUSTED)")
        lines.append(" [FAIL] No healthy Gemini accounts available for generation.")

    lines.append("=" * 92)
    return "\n".join(lines)


def run_production_auth_preflight(
    interactive: bool = True,
    quick_only: bool = False,
    bat_executor: Optional[Callable[[str], int]] = None,
    include_module0b: bool = False,
    require_full_gemini_pool: bool = False,
) -> PreflightSummary:
    """
    Main Production Authentication Preflight Runner.

    Executes:
    1. First live usability check across all production services.
    2. Evaluates 4-account Gemini pool capacity and required services.
    3. If all required services pass and pool is usable -> returns SUCCESS.
    4. If pool is exhausted or required services fail (or degraded pool in interactive mode) ->
       launches corresponding existing login BATs, awaits completion, and re-checks.
    5. Returns comprehensive PreflightSummary.
    """
    global _PREFLIGHT_PASSED_IN_PROCESS

    if is_preflight_passed() and not quick_only:
        logger.debug("[AUTH_PREFLIGHT] Using memoized preflight success for current process.")
        return PreflightSummary(
            passed=True,
            checks=[],
            failed_required=[],
            recheck_performed=False,
            gemini_pool_total=4,
            gemini_pool_usable=4,
            gemini_pool_status="FULL_CAPACITY",
        )

    t_start = time.perf_counter()
    executor = bat_executor or execute_login_bat

    print("\n[TAI] Running Production Authentication Preflight...")
    print("      Verifying live usability of Gemini 4-Account Pool, ChatGPT Fallback, and Titan Mail...")

    # Step 1: Initial Check
    checks = check_all_production_services(quick_only=quick_only, include_module0b=include_module0b)
    is_ready, failed_required, pool_status, usable_cnt, total_cnt = evaluate_production_readiness(
        checks, require_full_gemini_pool=require_full_gemini_pool
    )

    print(
        format_preflight_table(
            checks,
            title="INITIAL AUTH PREFLIGHT CHECK",
            pool_status=pool_status,
            usable_gemini=usable_cnt,
            total_gemini=total_cnt,
        )
    )

    recheck_done = False

    # Step 2: Handle Unauthenticated Services via Existing Login BATs
    # Launch BAT if:
    # a) Pipeline is not ready (pool exhausted or required service missing), OR
    # b) Interactive mode and Gemini pool is degraded (give user opportunity to restore 4/4 capacity)
    needs_login_action = (not is_ready) or (interactive and pool_status == "DEGRADED" and not quick_only)

    if needs_login_action and interactive:
        targets_to_login = list(failed_required)
        if pool_status == "DEGRADED":
            for c in checks:
                if c.service_id.startswith("gemini_account_") and not c.is_usable and c not in targets_to_login:
                    targets_to_login.append(c)

        if targets_to_login:
            print("\n[!] AUTH PREFLIGHT: LOGIN REQUIRED FOR SERVICES / ACCOUNT SLOTS")
            for f_item in targets_to_login:
                print(f"    • {f_item.display_name}: {f_item.detail}")

            launched_bats: List[str] = []
            for f_item in targets_to_login:
                if f_item.bat_file and f_item.bat_file not in launched_bats:
                    launched_bats.append(f_item.bat_file)
                    if f_item.service_id.startswith("gemini_account_") and bat_executor is None:
                        acc_num = int(f_item.service_id.split("_")[-1])
                        ret_ok = execute_gemini_account_login(acc_num)
                        ret = 0 if ret_ok else 1
                    else:
                        print(f"\n[*] Preparing interactive authentication for {f_item.display_name}...")
                        ret = executor(f_item.bat_file)
                    if ret != 0:
                        logger.warning(f"[AUTH_PREFLIGHT] Login BAT exited with code {ret}")

            # Re-check after login attempts
            print("\n[TAI] Re-running authentication preflight checks after login flow...")
            checks = check_all_production_services(quick_only=quick_only, include_module0b=include_module0b)
            is_ready, failed_required, pool_status, usable_cnt, total_cnt = evaluate_production_readiness(
                checks, require_full_gemini_pool=require_full_gemini_pool
            )
            recheck_done = True
            print(
                format_preflight_table(
                    checks,
                    title="RECHECK AFTER LOGIN",
                    pool_status=pool_status,
                    usable_gemini=usable_cnt,
                    total_gemini=total_cnt,
                )
            )

    elapsed = round(time.perf_counter() - t_start, 2)

    # Step 3: Final Decision
    if is_ready:
        print("\n==========================================================================================")
        if pool_status == "FULL_CAPACITY":
            print(f" [PASS] AUTH PREFLIGHT: PASS -- ALL SERVICES & 4-ACCOUNT POOL OPERATIONAL ({elapsed}s)")
        else:
            print(f" [PASS] AUTH PREFLIGHT: PASS (DEGRADED) -- {usable_cnt}/{total_cnt} GEMINI ACCOUNTS OPERATIONAL ({elapsed}s)")
        print("        Ready for production creator processing.")
        print("==========================================================================================\n")
        _PREFLIGHT_PASSED_IN_PROCESS = True
        return PreflightSummary(
            passed=True,
            checks=checks,
            failed_required=[],
            recheck_performed=recheck_done,
            duration_seconds=elapsed,
            gemini_pool_total=total_cnt,
            gemini_pool_usable=usable_cnt,
            gemini_pool_status=pool_status,
        )
    else:
        print("\n==========================================================================================")
        print(" [FAIL] AUTH PREFLIGHT: FAILED -- PIPELINE HALTED BEFORE CREATOR PROCESSING")
        print("==========================================================================================")
        print(" Unusable / Unauthenticated Required Services:")
        for f_item in failed_required:
            bat_hint = f" (Run '{f_item.bat_file}' to authenticate)" if f_item.bat_file else ""
            print(f"   * {f_item.display_name}: {f_item.detail}{bat_hint}")
        print("\n No creators were downloaded, generated, emailed, or modified in CSV.")
        print("==========================================================================================\n")
        _PREFLIGHT_PASSED_IN_PROCESS = False
        return PreflightSummary(
            passed=False,
            checks=checks,
            failed_required=failed_required,
            recheck_performed=recheck_done,
            duration_seconds=elapsed,
            gemini_pool_total=total_cnt,
            gemini_pool_usable=usable_cnt,
            gemini_pool_status=pool_status,
        )


def run_master_startup_preflight(
    interactive: bool = True,
    quick_only: bool = False,
    bat_executor: Optional[Callable[[str], int]] = None,
    input_fn: Optional[Callable[[str], str]] = None,
    router: Optional[GeminiAccountRouter] = None,
) -> bool:
    """
    Master Startup Authentication Preflight for AI Thumbnail Studio.

    Checks all 7 required production services:
    1. Gemini Account 1
    2. Gemini Account 2
    3. Gemini Account 3
    4. Gemini Account 4
    5. ChatGPT fallback
    6. Titan Mail (IMAP Drafts) / Gmail OAuth
    7. Module 0B Prospecting Profile (YouTube / Google)

    If all services are healthy (100%):
        Outputs PASS summary and returns True (authorizing Module 0B launch).

    If any service is missing/unusable:
        Halts before Module 0B.
        Renders interactive menu:
            1. Login to <Missing Service>
            ...
            N. Quit
        Upon login selection: runs login BAT, waits for completion, and loops to recheck.
        Upon quit: cleanly exits and returns False.
    """
    global _PREFLIGHT_PASSED_IN_PROCESS

    executor = bat_executor or execute_login_bat
    ask_fn = input_fn or input

    service_descriptors = [
        ("gemini_account_1", "Gemini Account 1", True),
        ("gemini_account_2", "Gemini Account 2", True),
        ("gemini_account_3", "Gemini Account 3", True),
        ("gemini_account_4", "Gemini Account 4", True),
        ("chatgpt_fallback", "ChatGPT fallback", False),
        ("gmail_oauth" if EMAIL_PROVIDER == "gmail" else "titan_mail_imap", "Gmail OAuth" if EMAIL_PROVIDER == "gmail" else "Titan Mail", True),
        ("module0b_google", "Module 0B Prospecting Profile", True),
    ]

    while True:
        print("\n============================================================")
        print("       AI THUMBNAIL STUDIO — PRODUCTION PREFLIGHT")
        print("============================================================\n")
        print("Checking required services in parallel...\n")

        t_start = time.perf_counter()

        from concurrent.futures import ThreadPoolExecutor

        results_by_id: Dict[str, ServiceCheckResult] = {}
        with ThreadPoolExecutor(max_workers=len(service_descriptors)) as pool:
            future_to_desc = {
                pool.submit(check_production_service, srv_id, quick_only=quick_only, router=router): (srv_id, disp_label, is_required)
                for srv_id, disp_label, is_required in service_descriptors
            }
            for future in future_to_desc:
                srv_id, disp_label, is_required = future_to_desc[future]
                try:
                    res = future.result()
                    res.display_name = disp_label
                    res.required = is_required
                    results_by_id[srv_id] = res
                except Exception as exc:
                    logger.error(f"[AUTH_PREFLIGHT] Exception during check for {srv_id}: {exc}")
                    results_by_id[srv_id] = ServiceCheckResult(
                        service_id=srv_id,
                        display_name=disp_label,
                        category="unknown",
                        required=is_required,
                        status=AuthStatus.VALIDATION_FAILED,
                        detail=f"Check exception: {exc}",
                        is_usable=False,
                        bat_file=EXISTING_LOGIN_BAT_MAP.get(srv_id),
                    )

        elapsed = round(time.perf_counter() - t_start, 2)

        checks: List[ServiceCheckResult] = []
        failed_services: List[ServiceCheckResult] = []

        for srv_id, disp_label, is_required in service_descriptors:
            check_res = results_by_id.get(srv_id)
            if not check_res:
                check_res = ServiceCheckResult(
                    service_id=srv_id,
                    display_name=disp_label,
                    category="unknown",
                    required=is_required,
                    status=AuthStatus.VALIDATION_FAILED,
                    detail="No check result produced",
                    is_usable=False,
                    bat_file=EXISTING_LOGIN_BAT_MAP.get(srv_id),
                )
            checks.append(check_res)

            if check_res.is_usable:
                print(f"[PASS] {disp_label}")
            elif not is_required:
                print(f"[OPTIONAL] {disp_label}")
                detail_clean = check_res.detail or "Optional creative fallback unauthenticated"
                print(f"           {detail_clean}")
            else:
                print(f"[FAIL] {disp_label}")
                detail_clean = check_res.detail or "Authentication required"
                print(f"       {detail_clean}")
                failed_services.append(check_res)

        # Evaluate Gemini pool health
        gemini_checks = [c for c in checks if c.service_id.startswith("gemini_account_")]
        usable_gemini = sum(1 for c in gemini_checks if c.is_usable)
        total_gemini = len(gemini_checks)

        # Evaluate ChatGPT, Titan, Module 0B
        chatgpt_check = next((c for c in checks if c.service_id == "chatgpt_fallback"), None)
        email_check = next((c for c in checks if c.service_id in ("titan_mail_imap", "gmail_oauth")), None)
        m0b_check = next((c for c in checks if c.service_id == "module0b_google"), None)

        chatgpt_ready = "READY" if (chatgpt_check and chatgpt_check.is_usable) else "OPTIONAL"
        titan_ready = "READY" if (email_check and email_check.is_usable) else "NOT READY"
        m0b_ready = "READY" if (m0b_check and m0b_check.is_usable) else "NOT READY"

        if not failed_services:
            print(f"\n[PASS] ALL REQUIRED AUTHENTICATIONS HEALTHY (Gemini Pool: {usable_gemini}/{total_gemini}, ChatGPT: {chatgpt_ready}, Titan: {titan_ready}, Module 0B: {m0b_ready})")
            print(f"[PREFLIGHT] All checks completed in {elapsed:.2f}s\n")
            _PREFLIGHT_PASSED_IN_PROCESS = True
            return True

        # Failure path: show message and interactive options
        print("\n------------------------------------------------------------")
        print("PRODUCTION CANNOT START")
        if len(failed_services) == 1:
            print(f"Failed service:\n• {failed_services[0].display_name}")
        else:
            print("The following required services are not authenticated:")
            for f_item in failed_services:
                print(f"  • {f_item.display_name}")
        print("------------------------------------------------------------\n")

        if not interactive and input_fn is None:
            print("[FAIL] Authentication preflight failed in non-interactive mode.")
            _PREFLIGHT_PASSED_IN_PROCESS = False
            return False

        # Build interactive menu
        menu_actions: List[Tuple[str, Optional[str], Optional[ServiceCheckResult]]] = []
        for f_item in failed_services:
            if f_item.bat_file:
                menu_actions.append((f"Login to {f_item.display_name}", f_item.bat_file, f_item))
            else:
                menu_actions.append((f"Re-check {f_item.display_name} (after updating .env / credentials)", None, f_item))

        menu_actions.append(("Quit", None, None))

        for idx, (label, _, _) in enumerate(menu_actions, start=1):
            print(f"{idx}. {label}")

        while True:
            try:
                choice = ask_fn("\nSelect option: ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nPreflight aborted by user. Exiting.\n")
                _PREFLIGHT_PASSED_IN_PROCESS = False
                return False

            if not choice:
                continue

            # Check if choice is quit
            quit_index = len(menu_actions)
            if choice == str(quit_index) or choice.lower() in ("q", "quit", "exit"):
                print("\nPreflight aborted by user. Exiting.\n")
                _PREFLIGHT_PASSED_IN_PROCESS = False
                return False

            try:
                choice_idx = int(choice)
                if 1 <= choice_idx < quit_index:
                    action_label, bat_to_run, target_item = menu_actions[choice_idx - 1]
                    if target_item and target_item.service_id.startswith("gemini_account_") and bat_executor is None and not os.environ.get("PYTEST_CURRENT_TEST"):
                        acc_num = int(target_item.service_id.split("_")[-1])
                        ret_ok = execute_gemini_account_login(acc_num)
                        ret = 0 if ret_ok else 1
                    elif bat_to_run:
                        print(f"\n[*] Launching login tool for {target_item.display_name if target_item else 'service'}...")
                        ret = executor(bat_to_run)
                        if ret != 0:
                            logger.warning(f"[AUTH_PREFLIGHT] Login script exited with code {ret}")
                    else:
                        print(f"\n[*] Please ensure credentials for {target_item.display_name if target_item else 'service'} are configured, then press Enter.")
                    print("\nRe-checking required services in parallel...\n")
                    break  # Breaks inner loop to re-run outer while loop
                else:
                    print(f"[!] Invalid option '{choice}'. Please select a number from 1 to {quit_index}.")
            except ValueError:
                print(f"[!] Invalid input '{choice}'. Please select a number from 1 to {quit_index}.")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Production Authentication Preflight")
    parser.add_argument("--login-account", type=int, choices=[1, 2, 3, 4], help="Launch interactive login for Gemini Account 1-4")
    parser.add_argument("--quick", action="store_true", help="Quick cookie-only validation")
    parser.add_argument("--non-interactive", action="store_true", help="Non-interactive check")
    cli_args = parser.parse_args()

    if cli_args.login_account:
        ok = execute_gemini_account_login(cli_args.login_account)
        sys.exit(0 if ok else 1)
    else:
        ok = run_master_startup_preflight(interactive=not cli_args.non_interactive, quick_only=cli_args.quick)
        sys.exit(0 if ok else 1)

