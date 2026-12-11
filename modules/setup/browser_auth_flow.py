"""
modules/setup/browser_auth_flow.py
==================================
Interactive Browser Authentication & Human Verification / CAPTCHA Manager.

Provides robust, user-assisted login workflows for Google/Gemini and ChatGPT accounts.
Uses pure official system Google Chrome via subprocess (zero Playwright CDP / automation flags)
to guarantee zero security blocks ("This browser or app may not be secure").

HUMAN VERIFICATION / CAPTCHA PROTOCOL:
- Never automates, bypasses, or tampers with CAPTCHA or security challenges.
- Monitors browser session state and detects verification challenges.
- Pauses execution and keeps the browser window open.
- Alerts user with explicit instructions.
- Auto-detects completion or advances on user confirmation.
- Performs post-login non-destructive validation.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    MODULE0B_EMAIL_RESEARCH_PROFILE_DIR,
    PROJECT_ROOT,
)
from modules.gemini_account_router import check_profile_google_auth_cookies
from modules.gemini_browser_automation import ensure_profile_lock_released
from modules.module_0b_google_login import (
    build_clean_login_cmd,
    find_system_chrome_executable,
    is_profile_in_use,
    verify_account_full_session,
)
from modules.setup.auth_inventory import AuthServiceItem, AuthStatus, ServiceCategory
from modules.setup.validator import (
    check_chatgpt_profile_cookies,
    validate_chatgpt_account,
    validate_gemini_account,
    validate_module0b_account,
)


class BrowserAuthFlow:
    """
    Manages interactive login sessions for Gemini, ChatGPT, and Module 0B browser profiles.
    """

    @staticmethod
    def launch_gemini_login(
        account_number: int,
        auto_confirm_timeout: Optional[float] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> AuthServiceItem:
        """
        Interactive Google/Gemini login workflow for accounts 1-4 with
        human verification / CAPTCHA support.
        """
        profile_map = {
            1: ACCOUNT_1_PROFILE_DIR,
            2: ACCOUNT_2_PROFILE_DIR,
            3: ACCOUNT_3_PROFILE_DIR,
            4: ACCOUNT_4_PROFILE_DIR,
        }
        if account_number not in profile_map:
            raise ValueError(f"Invalid account number: {account_number}. Must be 1, 2, 3, or 4.")

        prof_dir = profile_map[account_number]
        acc_id = f"gemini_account_{account_number}"
        prof_dir.mkdir(parents=True, exist_ok=True)

        chrome_path = find_system_chrome_executable()
        if not chrome_path:
            print("\n" + "=" * 68)
            print(f"  [✗ FATAL] Official Google Chrome Executable Not Found")
            print("=" * 68)
            print("  Google Chrome is required to perform clean authentic login.")
            print("  Please install Google Chrome at: https://www.google.com/chrome/")
            print("=" * 68 + "\n")
            return AuthServiceItem(
                service_id=acc_id,
                display_name=f"Gemini Pool: Account {account_number}",
                category=ServiceCategory.BROWSER_PROFILE,
                required=(account_number == 1),
                status=AuthStatus.NOT_INSTALLED,
                detail="Google Chrome executable not found on system",
                profile_path=prof_dir,
                login_url="https://gemini.google.com/app",
            )

        while True:
            if is_profile_in_use(prof_dir, f"ACCOUNT_{account_number}"):
                print(f"\n[!] Notice: Profile for Account #{account_number} is locked or in use.")
                print("    Please close any open Chrome windows using this profile.")
                if auto_confirm_timeout is None:
                    try:
                        resp = input("    Press ENTER once closed to retry (or 's' to skip): ").strip().lower()
                        if resp in ("s", "skip", "q", "quit"):
                            return AuthServiceItem(
                                service_id=acc_id,
                                display_name=f"Gemini Pool: Account {account_number}",
                                category=ServiceCategory.BROWSER_PROFILE,
                                required=(account_number == 1),
                                status=AuthStatus.LOGIN_REQUIRED,
                                detail="Profile locked by another process",
                            )
                    except (KeyboardInterrupt, EOFError):
                        return AuthServiceItem(
                            service_id=acc_id,
                            display_name=f"Gemini Pool: Account {account_number}",
                            category=ServiceCategory.BROWSER_PROFILE,
                            required=(account_number == 1),
                            status=AuthStatus.LOGIN_REQUIRED,
                            detail="Login cancelled",
                        )

            ensure_profile_lock_released(prof_dir)

            cmd = build_clean_login_cmd(
                chrome_path=chrome_path,
                profile_dir=prof_dir,
                target_urls=[
                    "https://accounts.google.com/",
                    "https://gemini.google.com/app",
                ],
            )

            try:
                rel_prof = prof_dir.relative_to(PROJECT_ROOT)
            except Exception:
                rel_prof = prof_dir

            print("\n" + "=" * 68)
            print(f"  GEMINI ACCOUNT {account_number} LOGIN")
            print("=" * 68)
            print(f"  Account:     Gemini Account {account_number}")
            print(f"  Profile:     {rel_prof}")
            print(f"  Target URL:  https://accounts.google.com / https://gemini.google.com/app")
            print("=" * 68)
            print("  HUMAN VERIFICATION / CAPTCHA PROTOCOL:")
            print("  If Google presents 2FA, CAPTCHA, or security challenges:")
            print("  Complete the verification manually in the Chrome window.")
            print("  Setup will keep the browser OPEN and wait.")
            print("-" * 68)
            print("  Press ENTER in this console once you have completed login,")
            print("  or close the Chrome window when done.")
            print("=" * 68)
            print("\n  [ Waiting for authentication... ]\n")

            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            proc = subprocess.Popen(cmd, creationflags=creationflags)
            start_t = time.time()
            has_msvcrt = False
            try:
                import msvcrt
                has_msvcrt = True
            except ImportError:
                has_msvcrt = False

            user_interrupted = False
            try:
                while True:
                    if proc.poll() is not None:
                        print("  [*] Chrome window was closed.")
                        break

                    if has_msvcrt and msvcrt.kbhit():
                        key = msvcrt.getch()
                        if key in (b"\r", b"\n", b" "):
                            print("  [*] Advancing on user confirmation...")
                            break

                    if auto_confirm_timeout and (time.time() - start_t > auto_confirm_timeout):
                        break

                    time.sleep(0.5)
            except (KeyboardInterrupt, EOFError):
                print("\n  [!] User interrupted login session.")
                user_interrupted = True

            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    pass

            ensure_profile_lock_released(prof_dir)

            if user_interrupted:
                return AuthServiceItem(
                    service_id=acc_id,
                    display_name=f"Gemini Pool: Account {account_number}",
                    category=ServiceCategory.BROWSER_PROFILE,
                    required=(account_number == 1),
                    status=AuthStatus.LOGIN_REQUIRED,
                    detail="Login cancelled by user",
                )

            print("  [*] Verifying session state...")
            time.sleep(0.5)
            result_item = validate_gemini_account(account_number, quick_only=False)

            if result_item.status == AuthStatus.AUTHENTICATED:
                print(f"  [✓] SUCCESS: Gemini Account #{account_number} is AUTHENTICATED!\n")
                return result_item
            else:
                print(f"  [!] Notice: Gemini Account #{account_number} status is '{result_item.status.value}': {result_item.detail}\n")

                if auto_confirm_timeout is not None:
                    return result_item

                print("=" * 68)
                print("  [!] LOGIN BROWSER CLOSED / AUTHENTICATION INCOMPLETE")
                print(f"  The authentication window was closed before successful login for Account #{account_number}.")
                print(f"  Status: {result_item.detail}")
                print("=" * 68)
                print("  Options:")
                print("    [1/r] Reopen Login Window")
                print("    [2/s] Return to Setup / Skip for now")
                print("-" * 68)

                try:
                    choice = input("  Select option [default: r]: ").strip().lower()
                except (KeyboardInterrupt, EOFError):
                    choice = "s"

                if choice in ("s", "skip", "q", "quit", "2"):
                    print("  Returning to setup...\n")
                    return result_item

    @staticmethod
    def launch_chatgpt_login(
        auto_confirm_timeout: Optional[float] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> AuthServiceItem:
        """
        Interactive ChatGPT Web fallback login workflow with human verification support.
        """
        prof_dir = DEFAULT_CHATGPT_BROWSER_PROFILE_DIR
        prof_dir.mkdir(parents=True, exist_ok=True)
        acc_id = "chatgpt_fallback"

        chrome_path = find_system_chrome_executable()
        if not chrome_path:
            print("\n" + "=" * 68)
            print("  [✗ FATAL] Official Google Chrome Executable Not Found")
            print("=" * 68)
            print("  Please install Google Chrome at: https://www.google.com/chrome/")
            print("=" * 68 + "\n")
            return AuthServiceItem(
                service_id=acc_id,
                display_name="ChatGPT Web Fallback Account",
                category=ServiceCategory.BROWSER_PROFILE,
                required=False,
                status=AuthStatus.NOT_INSTALLED,
                detail="Google Chrome executable not found on system",
                profile_path=prof_dir,
                login_url="https://chatgpt.com/",
            )

        while True:
            if is_profile_in_use(prof_dir, "chatgpt_fallback"):
                print(f"\n[!] Notice: Profile '{prof_dir.name}' is currently locked or in use.")
                print("    Please close any open Chrome windows using this profile.")
                if auto_confirm_timeout is None:
                    try:
                        resp = input("    Press ENTER once closed to retry (or 's' to skip): ").strip().lower()
                        if resp in ("s", "skip", "q", "quit"):
                            return AuthServiceItem(
                                service_id=acc_id,
                                display_name="ChatGPT Web Fallback Account",
                                category=ServiceCategory.BROWSER_PROFILE,
                                required=False,
                                status=AuthStatus.LOGIN_REQUIRED,
                                detail="Profile locked by another process",
                            )
                    except (KeyboardInterrupt, EOFError):
                        return AuthServiceItem(
                            service_id=acc_id,
                            display_name="ChatGPT Web Fallback Account",
                            category=ServiceCategory.BROWSER_PROFILE,
                            required=False,
                            status=AuthStatus.LOGIN_REQUIRED,
                            detail="Login cancelled",
                        )

            ensure_profile_lock_released(prof_dir)

            cmd = [
                chrome_path,
                f"--user-data-dir={prof_dir.resolve()}",
                "--no-first-run",
                "--no-default-browser-check",
                "https://chatgpt.com/",
            ]

            try:
                rel_prof = prof_dir.relative_to(PROJECT_ROOT)
            except Exception:
                rel_prof = prof_dir

            print("\n" + "=" * 68)
            print("  CHATGPT WEB FALLBACK ACCOUNT LOGIN")
            print("=" * 68)
            print(f"  Account:     ChatGPT Web Fallback Account")
            print(f"  Profile:     {rel_prof}")
            print(f"  Target URL:  https://chatgpt.com/")
            print("=" * 68)
            print("  HUMAN VERIFICATION / CLOUDFLARE PROTOCOL:")
            print("  If Cloudflare or OpenAI presents a challenge, complete it in Chrome.")
            print("  Setup will keep the browser OPEN and wait.")
            print("-" * 68)
            print("  Press ENTER in this console once you have completed login,")
            print("  or close the Chrome window when done.")
            print("=" * 68)
            print("\n  [ Waiting for authentication... ]\n")

            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            proc = subprocess.Popen(cmd, creationflags=creationflags)
            start_t = time.time()
            has_msvcrt = False
            try:
                import msvcrt
                has_msvcrt = True
            except ImportError:
                has_msvcrt = False

            user_interrupted = False
            try:
                while True:
                    if proc.poll() is not None:
                        print("  [*] Chrome window was closed.")
                        break

                    if has_msvcrt and msvcrt.kbhit():
                        key = msvcrt.getch()
                        if key in (b"\r", b"\n", b" "):
                            print("  [*] Advancing on user confirmation...")
                            break

                    if auto_confirm_timeout and (time.time() - start_t > auto_confirm_timeout):
                        break

                    time.sleep(0.5)
            except (KeyboardInterrupt, EOFError):
                print("\n  [!] User interrupted login session.")
                user_interrupted = True

            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    pass

            ensure_profile_lock_released(prof_dir)

            if user_interrupted:
                return AuthServiceItem(
                    service_id=acc_id,
                    display_name="ChatGPT Web Fallback Account",
                    category=ServiceCategory.BROWSER_PROFILE,
                    required=False,
                    status=AuthStatus.LOGIN_REQUIRED,
                    detail="Login cancelled by user",
                )

            print("  [*] Verifying session state...")
            time.sleep(0.5)
            result_item = validate_chatgpt_account(quick_only=False)

            if result_item.status == AuthStatus.AUTHENTICATED:
                print("  [✓] SUCCESS: ChatGPT Web Fallback account is AUTHENTICATED!\n")
                return result_item
            else:
                print(f"  [!] Notice: Status is '{result_item.status.value}': {result_item.detail}\n")

                if auto_confirm_timeout is not None:
                    return result_item

                print("=" * 68)
                print("  [!] LOGIN BROWSER CLOSED / AUTHENTICATION INCOMPLETE")
                print("  The authentication window was closed before successful login.")
                print(f"  Status: {result_item.detail}")
                print("=" * 68)
                print("  Options:")
                print("    [1/r] Reopen Login Window")
                print("    [2/s] Return to Setup / Skip for now")
                print("-" * 68)

                try:
                    choice = input("  Select option [default: r]: ").strip().lower()
                except (KeyboardInterrupt, EOFError):
                    choice = "s"

                if choice in ("s", "skip", "q", "quit", "2"):
                    print("  Returning to setup...\n")
                    return result_item

    @staticmethod
    def launch_module0b_login(
        auto_confirm_timeout: Optional[float] = None,
    ) -> AuthServiceItem:
        """
        Interactive Google/YouTube login for Module 0B prospecting profile.
        Keeps real Google Chrome open until the user finishes authentication or closes Chrome.
        Never terminates prematurely based on background cookie heuristics.
        """
        prof_dir = MODULE0B_EMAIL_RESEARCH_PROFILE_DIR
        prof_dir.mkdir(parents=True, exist_ok=True)
        acc_id = "module0b_google"

        chrome_path = find_system_chrome_executable()
        if not chrome_path:
            return AuthServiceItem(
                service_id=acc_id,
                display_name="Module 0B Prospecting Profile",
                category=ServiceCategory.BROWSER_PROFILE,
                required=False,
                status=AuthStatus.NOT_INSTALLED,
                detail="Chrome executable not found",
            )

        while True:
            if is_profile_in_use(prof_dir, "module0b_google"):
                print(f"\n[!] Notice: Profile '{prof_dir.name}' is currently locked or in use.")
                print("    Please close any open Chrome windows using this profile.")
                if auto_confirm_timeout is None:
                    try:
                        resp = input("    Press ENTER once closed to retry (or 's' to skip): ").strip().lower()
                        if resp in ("s", "skip", "q", "quit"):
                            return AuthServiceItem(
                                service_id=acc_id,
                                display_name="Module 0B Prospecting Profile",
                                category=ServiceCategory.BROWSER_PROFILE,
                                required=False,
                                status=AuthStatus.LOGIN_REQUIRED,
                                detail="Profile locked by another process",
                            )
                    except (KeyboardInterrupt, EOFError):
                        return AuthServiceItem(
                            service_id=acc_id,
                            display_name="Module 0B Prospecting Profile",
                            category=ServiceCategory.BROWSER_PROFILE,
                            required=False,
                            status=AuthStatus.LOGIN_REQUIRED,
                            detail="Login cancelled",
                        )

            ensure_profile_lock_released(prof_dir)
            target_urls = ["https://accounts.google.com/", "https://www.youtube.com/"]
            cmd = build_clean_login_cmd(
                chrome_path=chrome_path,
                profile_dir=prof_dir,
                target_urls=target_urls,
            )

            try:
                rel_prof = prof_dir.relative_to(PROJECT_ROOT)
            except Exception:
                rel_prof = prof_dir

            print("\n" + "=" * 68)
            print("  MODULE 0B LOGIN")
            print("=" * 68)
            print(f"  Account:     Module 0B Prospecting Profile")
            print(f"  Profile:     {rel_prof}")
            print(f"  Executable:  {chrome_path}")
            print(f"  Target URLs: {' '.join(target_urls)}")
            print("=" * 68)
            print("  Chrome has been opened.")
            print("  Complete the Google/YouTube login in the Chrome window.")
            print("  Do not close the Chrome window until login has completed.")
            print("=" * 68)
            print("  HUMAN VERIFICATION / CAPTCHA PROTOCOL:")
            print("  If Google presents CAPTCHA, 2FA, SMS code, or security verification:")
            print("  Complete the verification manually in Chrome.")
            print("  Setup is waiting for authentication.")
            print("-" * 68)
            print("  Press ENTER in this console once you have completed login,")
            print("  or close the Chrome window when done.")
            print("=" * 68)
            print("\n  [ Waiting for authentication... ]\n")

            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            proc = subprocess.Popen(cmd, creationflags=creationflags)
            logger.info(f"[MODULE0B_LOGIN] Launched Chrome PID {proc.pid} for profile: {prof_dir}")

            start_t = time.time()
            has_msvcrt = False
            try:
                import msvcrt
                has_msvcrt = True
            except ImportError:
                has_msvcrt = False

            user_interrupted = False
            cookies_detected_notified = False

            try:
                while True:
                    # 1. Check if Chrome was closed by user
                    if proc.poll() is not None:
                        print("  [*] Chrome window was closed.")
                        break

                    # 2. Check for background Google cookie arrival
                    if not cookies_detected_notified:
                        authed, c_reason = check_profile_google_auth_cookies(prof_dir)
                        if authed:
                            cookies_detected_notified = True
                            print(f"  [✓] Google authentication detected. ({c_reason})")
                            print("  [*] Verifying YouTube session...")

                    # 3. Check for non-blocking keypress in console
                    if has_msvcrt and msvcrt.kbhit():
                        key = msvcrt.getch()
                        if key in (b"\r", b"\n", b" "):
                            print("  [*] Advancing on user confirmation...")
                            break

                    # 4. Check timeout if auto-confirm mode
                    if auto_confirm_timeout and (time.time() - start_t > auto_confirm_timeout):
                        break

                    time.sleep(0.5)
            except (KeyboardInterrupt, EOFError):
                print("\n  [!] User interrupted login session.")
                user_interrupted = True

            # Terminate browser process gracefully if still open
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    pass

            ensure_profile_lock_released(prof_dir)

            if user_interrupted:
                return AuthServiceItem(
                    service_id=acc_id,
                    display_name="Module 0B Prospecting Profile",
                    category=ServiceCategory.BROWSER_PROFILE,
                    required=False,
                    status=AuthStatus.LOGIN_REQUIRED,
                    detail="Login cancelled by user",
                )

            # Probe live YouTube session access with bounded polling / retry
            print("  [*] Verifying live YouTube session access...")
            max_probe_attempts = 3 if auto_confirm_timeout is None else 1
            result_item: Optional[AuthServiceItem] = None

            for attempt in range(1, max_probe_attempts + 1):
                time.sleep(1.0)
                result_item = validate_module0b_account(quick_only=False)

                if result_item.status == AuthStatus.AUTHENTICATED:
                    print(f"  [✓] YouTube authentication verified. ({result_item.detail})")
                    print("  [✓] Module 0B is READY.\n")
                    return result_item

                if attempt < max_probe_attempts:
                    if result_item.status == AuthStatus.REAUTHENTICATION_REQUIRED or "uncertain" in result_item.detail.lower() or "propagated" in result_item.detail.lower():
                        print("  [*] YouTube session not ready yet. Continuing verification...")
                    else:
                        print(f"  [*] Retrying YouTube session verification (attempt {attempt}/{max_probe_attempts})...")

            # If execution reached here, validation failed or required login
            if result_item is None:
                result_item = validate_module0b_account(quick_only=False)

            print(f"  [!] Login failed because: {result_item.detail}\n")

            if auto_confirm_timeout is not None:
                return result_item

            # Interactive prompt to reopen or return
            print("=" * 68)
            print("  [!] LOGIN INCOMPLETE OR REJECTED")
            print("  The authentication window was closed before YouTube authentication completed.")
            print(f"  Reason: {result_item.detail}")
            print("=" * 68)
            print("  Options:")
            print("    [1/r] Reopen Login Window")
            print("    [2/s] Return to Setup / Skip for now")
            print("-" * 68)

            try:
                choice = input("  Select option [default: r]: ").strip().lower()
            except (KeyboardInterrupt, EOFError):
                choice = "s"

            if choice in ("s", "skip", "q", "quit", "2"):
                print("  Returning to setup...\n")
                return result_item
