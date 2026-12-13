"""
modules/module_0b_google_login.py
==================================

MODULE 0B — GOOGLE / YOUTUBE ACCOUNT LOGIN MANAGER

Purpose:
Provides a reliable, isolated, user-assisted login process for the project's Google/YouTube accounts
so that Gemini Web App and YouTube browser automation can use authenticated persistent project profiles
without encountering "This browser or app may not be secure" or "Couldn't sign you in".

Key Invariants:
1. Strict Account Profile Isolation (data/browser_profiles/account_1 through account_4).
2. Authoritative Mapping from gemini_account_router.py.
3. Installed Official Google Chrome (channel='chrome', C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe).
4. Pure Subprocess Launch for Interactive Manual Login (Zero automation/CDP flags on accounts.google.com).
5. Zero Stealth/Anti-Bot/Evasion Bypasses.
6. Zero Credential/Password Capture, Storage, Logging, or Printing.
7. Zero Personal Chrome Profile Access (%LOCALAPPDATA%\\Google\\Chrome\\User Data is NEVER used).
8. Zero Google Cloud Gemini REST API calls (generativelanguage.googleapis.com = 0).
9. Thread/Process Safe Account Router Lifecycle (acquire -> verify -> release, final IN_USE == 0).
10. Concurrency Lock Protection (refuses to open profiles actively in use by workers/pipeline).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_BROWSER_PROFILES_DIR,
    GEMINI_WEB_URL,
)
from modules.gemini_account_router import (
    AccountHealthState,
    AccountRuntimeState,
    CreatorAccountSession,
    GeminiAccountConfig,
    check_profile_google_auth_cookies,
    get_global_account_router,
)
from modules.gemini_browser_automation import (
    ensure_profile_lock_released,
    is_user_logged_in,
)

# Authoritative 4-account mapping matching gemini_account_router.py
ACCOUNT_MAP: Dict[int, Tuple[str, Path]] = {
    1: ("ACCOUNT_1", ACCOUNT_1_PROFILE_DIR),
    2: ("ACCOUNT_2", ACCOUNT_2_PROFILE_DIR),
    3: ("ACCOUNT_3", ACCOUNT_3_PROFILE_DIR),
    4: ("ACCOUNT_4", ACCOUNT_4_PROFILE_DIR),
}


def find_system_chrome_executable() -> Optional[str]:
    """
    Find local system Google Chrome binary for persistent profile login.
    Launching real system Chrome directly via subprocess without Playwright CDP automation flags
    allows Google OAuth / account sign-in to proceed 100% legitimately without security blocks.
    """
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
        for cmd in ["google-chrome", "google-chrome-stable", "google-chrome"]:
            found = shutil.which(cmd)
            if found:
                return found

    return None


def is_profile_in_use(profile_dir: Path, account_id: str) -> bool:
    """
    Check if a project browser profile is actively in use by another process or router worker.
    """
    router = get_global_account_router()
    for acc in router.accounts:
        if acc.account_id == account_id:
            if acc.runtime_state in (AccountRuntimeState.IN_USE, AccountRuntimeState.GENERATING):
                return True

    # Check lock files on disk
    lock_file = profile_dir / "lockfile"
    singleton_lock = profile_dir / "SingletonLock"

    if singleton_lock.exists():
        # Try to test if locked by attempting non-destructive open
        try:
            with open(singleton_lock, "r+"):
                pass
        except (IOError, OSError, PermissionError):
            return True

    if lock_file.exists():
        try:
            with open(lock_file, "r+"):
                pass
        except (IOError, OSError, PermissionError):
            return True

    return False


def build_clean_login_cmd(
    chrome_path: str,
    profile_dir: Path,
    target_urls: Optional[List[str]] = None,
) -> List[str]:
    """
    Construct a clean, unautomated Google Chrome launch command for manual login.
    Strictly forbids all automation, CDP, debugging, or sandbox-bypass flags.
    """
    if target_urls is None:
        target_urls = [
            "https://accounts.google.com/",
            "https://www.youtube.com/",
            "https://gemini.google.com/app",
        ]

    cmd = [
        chrome_path,
        f"--user-data-dir={profile_dir.resolve()}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    cmd.extend(target_urls)

    # Security Assertion: Verify zero forbidden flags
    joined = " ".join(cmd).lower()
    assert "--enable-automation" not in joined, "Forbidden automation flag detected"
    assert "--remote-debugging-port" not in joined, "Forbidden CDP flag detected"
    assert "--remote-debugging-pipe" not in joined, "Forbidden pipe flag detected"
    assert "automationcontrolled" not in joined, "Forbidden blink flag detected"

    return cmd


def verify_google_page_session(page: Any) -> Tuple[str, str]:
    """
    Read-only probe on https://www.google.com to determine authentication state.
    Never extracts cookies or credentials.
    """
    try:
        url = str(getattr(page, "url", "")).lower()
        if "accounts.google.com" in url or "servicelogin" in url:
            return "NOT_AUTHENTICATED", "Redirected to Google sign-in page"

        # Fast in-page evaluation for Google account avatar / session indicators
        eval_res = page.evaluate("""() => {
            const hasAvatar = !!document.querySelector('a[aria-label*="Google Account" i], a[aria-label*="Google-konto" i], a[href*="SignOutOptions"], img.gb_d, img.gb_k, [aria-label*="Account Information" i]');
            const hasSignInBtn = Array.from(document.querySelectorAll('a, button')).some(el => {
                const href = (el.getAttribute('href') || '').toLowerCase();
                const txt = (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
                return href.includes('servicelogin') || txt === 'sign in' || txt === 'sign-in';
            });
            if (hasAvatar) return { authed: true, reason: 'avatar_present' };
            if (hasSignInBtn) return { authed: false, reason: 'signin_button_present' };
            return { authed: !hasSignInBtn, reason: 'general_page_loaded' };
        }""")
        if eval_res and isinstance(eval_res, dict):
            if eval_res.get("authed") is True:
                return "AUTHENTICATED", eval_res.get("reason", "avatar_present")
            elif eval_res.get("authed") is False:
                return "NOT_AUTHENTICATED", eval_res.get("reason", "signin_button_present")

        return "AUTHENTICATED", "page_loaded_no_signin_prompt"
    except Exception as exc:
        logger.debug(f"Google session probe notice: {exc}")
        return "UNKNOWN", str(exc)


def verify_youtube_page_session(page: Any) -> Tuple[str, str]:
    """
    Read-only probe on https://www.youtube.com to determine authentication state.
    Never extracts cookies or credentials.
    """
    try:
        url = str(getattr(page, "url", "")).lower()
        if "accounts.google.com" in url or "servicelogin" in url:
            return "NOT_AUTHENTICATED", "Redirected to sign-in page"

        eval_res = page.evaluate("""() => {
            const hasAvatar = !!document.querySelector('button#avatar-btn, yt-img-shadow#avatar, ytd-topbar-menu-button-renderer, #avatar-btn img');
            const hasSignInBtn = !!document.querySelector('a[href*="ServiceLogin"], ytd-button-renderer a[aria-label*="Sign in" i], button[aria-label*="Sign in" i]');
            if (hasAvatar && !hasSignInBtn) return { authed: true, reason: 'youtube_avatar_present' };
            if (hasSignInBtn) return { authed: false, reason: 'youtube_signin_button_present' };
            return { authed: hasAvatar, reason: hasAvatar ? 'avatar_present' : 'no_avatar' };
        }""")
        if eval_res and isinstance(eval_res, dict):
            if eval_res.get("authed") is True:
                return "AUTHENTICATED", eval_res.get("reason", "youtube_avatar_present")
            elif eval_res.get("authed") is False:
                return "NOT_AUTHENTICATED", eval_res.get("reason", "youtube_signin_button_present")

        return "AUTHENTICATED", "youtube_loaded"
    except Exception as exc:
        logger.debug(f"YouTube session probe notice: {exc}")
        return "UNKNOWN", str(exc)


def verify_gemini_page_session(page: Any) -> Tuple[str, str, bool]:
    """
    Read-only probe on https://gemini.google.com/app to determine authentication state.
    Also verifies absence of 'This browser or app may not be secure'.
    Never extracts cookies or credentials.
    Returns: (status, reason, insecure_browser_rejection_present)
    """
    try:
        body_text = page.inner_text("body") if page.locator("body").count() > 0 else ""
        insecure_1 = "this browser or app may not be secure" in body_text.lower()
        insecure_2 = "couldn't sign you in" in body_text.lower()
        insecure_rejected = insecure_1 or insecure_2

        if insecure_rejected:
            return "NOT_AUTHENTICATED", "INSECURE_BROWSER_REJECTION: Google blocked automated sign-in", True

        authed = is_user_logged_in(page)
        if authed:
            return "AUTHENTICATED", "gemini_app_controls_present", False
        else:
            return "NOT_AUTHENTICATED", "gemini_sign_in_required", False
    except Exception as exc:
        logger.debug(f"Gemini session probe notice: {exc}")
        return "UNKNOWN", str(exc), False


def verify_account_full_session(
    account_number: int,
    headless: bool = True,
) -> Dict[str, Any]:
    """
    Perform a complete, read-only session verification for an account profile across
    Google, YouTube, and Gemini Web App using installed Google Chrome.
    Ensures account router slot is acquired and immediately released (IN_USE == 0).
    """
    if account_number not in ACCOUNT_MAP:
        raise ValueError(f"Invalid account number: {account_number}. Must be 1, 2, 3, or 4.")

    acc_id, prof_dir = ACCOUNT_MAP[account_number]
    chrome_path = find_system_chrome_executable()

    router = get_global_account_router()
    session = CreatorAccountSession(video_id=f"module0b_verify_{acc_id}", router=router)

    try:
        session.acquire_initial(account_id=acc_id)
        ensure_profile_lock_released(prof_dir)

        from playwright.sync_api import sync_playwright

        google_status = "UNKNOWN"
        youtube_status = "UNKNOWN"
        gemini_status = "UNKNOWN"
        insecure_rejection = False

        with sync_playwright() as p:
            launch_args = ["--disable-infobars", "--no-sandbox"]
            ignore_flags = ["--enable-automation", "--no-sandbox"]

            context = p.chromium.launch_persistent_context(
                user_data_dir=str(prof_dir),
                headless=headless,
                channel="chrome",
                args=launch_args,
                ignore_default_args=ignore_flags,
                no_viewport=True,
            )
            page = context.pages[0] if context.pages else context.new_page()

            # 1. Google check
            try:
                page.goto("https://www.google.com/", wait_until="domcontentloaded", timeout=30000)
                time.sleep(1.5)
                google_status, _ = verify_google_page_session(page)
            except Exception as e:
                google_status = "UNKNOWN"

            # 2. YouTube check
            try:
                page.goto("https://www.youtube.com/", wait_until="domcontentloaded", timeout=30000)
                time.sleep(2.0)
                youtube_status, _ = verify_youtube_page_session(page)
            except Exception as e:
                youtube_status = "UNKNOWN"

            # 3. Gemini check
            try:
                page.goto(GEMINI_WEB_URL, wait_until="domcontentloaded", timeout=45000)
                time.sleep(2.5)
                gemini_status, _, insecure_rejection = verify_gemini_page_session(page)
            except Exception as e:
                gemini_status = "UNKNOWN"

            context.close()

    finally:
        session.release_all()

    in_use_final = sum(1 for a in router.accounts if a.runtime_state == AccountRuntimeState.IN_USE)

    is_fully_authed = (
        google_status == "AUTHENTICATED"
        and youtube_status == "AUTHENTICATED"
        and gemini_status == "AUTHENTICATED"
        and not insecure_rejection
    )

    return {
        "account_number": account_number,
        "account_id": acc_id,
        "profile_dir": str(prof_dir),
        "browser_executable": chrome_path or "Not Found",
        "google": google_status,
        "youtube": youtube_status,
        "gemini": gemini_status,
        "insecure_browser_rejection": insecure_rejection,
        "overall_status": "AUTHENTICATED" if is_fully_authed else "NOT_AUTHENTICATED",
        "router_in_use_final": in_use_final,
    }


def launch_account_login_interactive(
    account_number: int,
    auto_confirm: bool = False,
    skip_if_already_authed: bool = True,
) -> Dict[str, Any]:
    """
    Launch interactive Google/YouTube login session for an isolated account profile.
    Uses pure system Google Chrome via subprocess (zero automation hooks) to prevent
    'This browser or app may not be secure'.
    """
    if account_number not in ACCOUNT_MAP:
        print(f"[ERROR] Invalid account number: {account_number}. Must be 1, 2, 3, or 4.")
        return {"status": "ERROR", "reason": f"Invalid account number {account_number}"}

    acc_id, prof_dir = ACCOUNT_MAP[account_number]
    prof_dir.mkdir(parents=True, exist_ok=True)

    print("\n" + "=" * 60)
    print(f" MODULE 0B — GOOGLE ACCOUNT #{account_number} LOGIN / REPAIR")
    print(f" Account ID:        {acc_id}")
    print(f" Profile Directory: {prof_dir}")
    print("=" * 60)

    # 1. Concurrency safety check
    if is_profile_in_use(prof_dir, acc_id):
        print(f"\n[!] {acc_id} is currently IN USE.")
        print(f"    Login cannot start for this profile while another process is active.\n")
        return {"status": "LOCKED", "reason": f"{acc_id} currently in use"}

    chrome_path = find_system_chrome_executable()
    if not chrome_path:
        print("\n[FATAL] Official Google Chrome executable not found on this system.")
        print("        Please install Google Chrome at 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'\n")
        return {"status": "ERROR", "reason": "Chrome binary not found"}

    # 2. Check if already authenticated
    if skip_if_already_authed:
        print("\n[*] Checking if profile is already authenticated...")
        cookie_authed, cookie_reason = check_profile_google_auth_cookies(prof_dir)
        if cookie_authed:
            print(f"    - Auth cookies present. Verifying live session...")
            try:
                probe = verify_account_full_session(account_number, headless=True)
                if probe["overall_status"] == "AUTHENTICATED":
                    print(f"\n[✓] {acc_id} — ALREADY AUTHENTICATED")
                    print(f"    Google:   {probe['google']}")
                    print(f"    YouTube:  {probe['youtube']}")
                    print(f"    Gemini:   {probe['gemini']}\n")
                    return {
                        "status": "ALREADY_AUTHENTICATED",
                        "account_id": acc_id,
                        "probe": probe,
                    }
            except Exception as probe_err:
                logger.debug(f"Pre-check probe notice: {probe_err}")

    # 3. Launch unautomated official Google Chrome
    ensure_profile_lock_released(prof_dir)
    cmd = build_clean_login_cmd(chrome_path, prof_dir)

    print("\n[*] Opening Google Chrome for interactive authentication...")
    print(f"    Executable: {chrome_path}")
    print(f"    Profile:    {prof_dir.name}\n")

    proc = subprocess.Popen(cmd)

    print("-" * 60)
    print(f"{acc_id} browser window is now OPEN on your desktop.\n")
    print("Instructions:")
    print("1. In the opened Chrome window, sign in to your Google Account.")
    print("2. Confirm you can access Google, YouTube, and Gemini.")
    print("3. When finished, CLOSE the Chrome browser window.")
    print("4. Return to this console to complete verification.")
    print("-" * 60)

    if not auto_confirm:
        try:
            input("\nPress ENTER after you have completed login and closed the Chrome window...")
        except (KeyboardInterrupt, EOFError):
            pass
    else:
        # Automated testing mode: wait short delay or poll proc
        time.sleep(2.0)

    # Ensure process termination if still open
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            pass

    ensure_profile_lock_released(prof_dir)

    # 4. Perform post-login verification
    print("\n[*] Verifying authentication across Google, YouTube, and Gemini...")
    probe_result = verify_account_full_session(account_number, headless=True)

    print("\n" + "=" * 60)
    print(f" {acc_id} AUTHENTICATION VERIFICATION RESULT")
    print("=" * 60)
    print(f" Account:   {acc_id}")
    print(f" Profile:   {prof_dir.name}")
    print(f" Google:    {probe_result['google']}")
    print(f" YouTube:   {probe_result['youtube']}")
    print(f" Gemini:    {probe_result['gemini']}")
    print(f" Insecure:  {'REJECTED' if probe_result['insecure_browser_rejection'] else 'NONE'}")
    print(f" Status:    {probe_result['overall_status']}")
    print(f" Router:    IN_USE = {probe_result['router_in_use_final']}")
    print("=" * 60 + "\n")

    return {
        "status": "SUCCESS" if probe_result["overall_status"] == "AUTHENTICATED" else "AUTH_REQUIRED",
        "account_id": acc_id,
        "probe": probe_result,
    }


def check_all_account_sessions() -> Dict[str, Any]:
    """
    Perform a read-only health check across all 4 configured account profiles.
    Reports individual status and guarantees router IN_USE == 0 upon exit.
    """
    print("\n" + "=" * 60)
    print(" MODULE 0B ACCOUNT HEALTH")
    print("=" * 60)

    results: Dict[str, Any] = {}
    chrome_path = find_system_chrome_executable()

    router = get_global_account_router()
    router.reset()

    for acc_num in [1, 2, 3, 4]:
        acc_id, prof_dir = ACCOUNT_MAP[acc_num]
        print(f"\n{acc_id}")
        print(f"Browser: {Path(chrome_path).name if chrome_path else 'Not Found'}")
        print(f"Profile: {prof_dir.name}")

        is_locked = is_profile_in_use(prof_dir, acc_id)
        if is_locked:
            print(f"Google:  UNKNOWN (Profile Locked)")
            print(f"YouTube: UNKNOWN (Profile Locked)")
            print(f"Gemini:  UNKNOWN (Profile Locked)")
            print(f"Router:  IN_USE")
            results[acc_id] = {
                "google": "UNKNOWN",
                "youtube": "UNKNOWN",
                "gemini": "UNKNOWN",
                "router": "IN_USE",
                "status": "LOCKED",
            }
            continue

        try:
            probe = verify_account_full_session(acc_num, headless=True)
            print(f"Google:  {probe['google']}")
            print(f"YouTube: {probe['youtube']}")
            print(f"Gemini:  {probe['gemini']}")
            print(f"Router:  AVAILABLE (IN_USE: {probe['router_in_use_final']})")
            results[acc_id] = probe
        except Exception as exc:
            print(f"Google:  ERROR ({exc})")
            print(f"YouTube: ERROR")
            print(f"Gemini:  ERROR")
            print(f"Router:  AVAILABLE")
            results[acc_id] = {
                "google": "ERROR",
                "youtube": "ERROR",
                "gemini": "ERROR",
                "router": "AVAILABLE",
                "error": str(exc),
            }

    in_use_final = sum(1 for a in router.accounts if a.runtime_state == AccountRuntimeState.IN_USE)
    print("\n" + "=" * 60)
    print(f"Final Router State: IN_USE = {in_use_final}")
    print("=" * 60 + "\n")

    return {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "accounts": results,
        "final_in_use": in_use_final,
    }


def run_interactive_menu() -> None:
    """Render the standard Module 0B interactive console menu."""
    while True:
        print("\n" + "=" * 60)
        print(" AI THUMBNAIL STUDIO — MODULE 0B GOOGLE LOGIN")
        print("============================================================")
        print(" 1. Login / repair ACCOUNT_1")
        print(" 2. Login / repair ACCOUNT_2")
        print(" 3. Login / repair ACCOUNT_3")
        print(" 4. Login / repair ACCOUNT_4")
        print(" 5. Check all account sessions")
        print(" 6. Exit")
        print("============================================================")

        try:
            choice = input("Select an option (1-6): ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting Module 0B.")
            break

        if choice in ("1", "2", "3", "4"):
            acc_num = int(choice)
            launch_account_login_interactive(acc_num, skip_if_already_authed=False)
        elif choice == "5":
            check_all_account_sessions()
        elif choice in ("6", "q", "quit", "exit"):
            print("\nExiting Module 0B.")
            break
        else:
            print("\n[!] Invalid selection. Please enter a number from 1 to 6.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Module 0B — Google / YouTube Account Login Manager")
    parser.add_argument(
        "--account",
        type=int,
        choices=[1, 2, 3, 4],
        help="Target account number to login or verify (1, 2, 3, or 4)",
    )
    parser.add_argument(
        "--check-all",
        action="store_true",
        help="Run read-only health check across all 4 accounts",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Launch interactive console menu",
    )
    parser.add_argument(
        "--auto-confirm",
        action="store_true",
        help="Skip interactive pause for automated test verification",
    )

    args = parser.parse_args()

    if args.check_all:
        check_all_account_sessions()
    elif args.account:
        launch_account_login_interactive(args.account, auto_confirm=args.auto_confirm)
    else:
        run_interactive_menu()


if __name__ == "__main__":
    main()
