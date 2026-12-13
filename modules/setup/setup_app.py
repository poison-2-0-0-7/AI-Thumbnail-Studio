"""
modules/setup/setup_app.py
==========================
State-Aware Setup & Bootstrap Application for AI Thumbnail Studio (TAI).

Coordinates inspection, interactive guided login, non-destructive validation,
and persistence for all authentication and runtime dependencies.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    PROJECT_ROOT,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
)
from modules.setup.auth_inventory import (
    AuthServiceItem,
    AuthStatus,
    CanonicalAuthRegistry,
    ServiceCategory,
)
from modules.setup.browser_auth_flow import BrowserAuthFlow
from modules.setup.config_manager import mask_secret, update_env_variable
from modules.setup.state_manager import SetupStateManager
from modules.setup.validator import (
    run_full_system_audit,
    validate_chatgpt_account,
    validate_gemini_account,
    validate_groq_api_key,
    validate_module0b_account,
    validate_node_tools,
    validate_ollama_vision,
    validate_playwright_chromium,
    validate_system_chrome,
    validate_telegram_bots,
    validate_titan_mail,
    validate_worker_portal_db,
    validate_youtube_api_key,
)


class SetupApplication:
    """
    Main setup and bootstrap application controller.
    """

    def __init__(self):
        self.state_manager = SetupStateManager()
        self.items: List[AuthServiceItem] = []
        self.log_path = PROJECT_ROOT / "logs" / "setup.log"

    def audit_all(self, quick_only: bool = True) -> List[AuthServiceItem]:
        """Perform non-destructive system-wide audit."""
        self.items = run_full_system_audit(quick_only=quick_only)
        self._persist_state()
        return self.items

    def print_banner(self) -> None:
        """Render application banner."""
        print("\n" + "=" * 76)
        print("  +------------------------------------------------------------------------+")
        print("  |         AI THUMBNAIL STUDIO (TAI) -- WINDOWS SETUP & BOOTSTRAP         |")
        print("  |        Production Authentication & Runtime Dependency Manager          |")
        print("  +------------------------------------------------------------------------+")
        print("=" * 76)

    def render_status_table(self) -> None:
        """Render a formatted matrix of all services and their current status."""
        if not self.items:
            self.audit_all(quick_only=True)

        print("\n" + "-" * 76)
        print(f" {'SERVICE / DEPENDENCY':<34} | {'REQUIRED':<9} | {'STATUS':<26}")
        print("-" * 76)

        current_cat = None
        for item in self.items:
            if item.category != current_cat:
                current_cat = item.category
                print(f"\n >> [{current_cat.value.upper()}]")

            req_str = "REQUIRED" if item.required else "OPTIONAL"
            status_disp = item.status.display_symbol()

            print(f"   {item.display_name:<32} | {req_str:<9} | {status_disp:<26}")
            if item.detail:
                print(f"     -> {item.detail}")

        print("-" * 76)

    def render_concise_status(self) -> None:
        """Render clean, concise status lines for all production services."""
        if not self.items:
            self.audit_all(quick_only=True)

        print("\nChecking authentication status...")
        for item in self.items:
            name = item.display_name
            if item.status == AuthStatus.AUTHENTICATED:
                print(f"  ✓ {name:<36} — Already logged in")
            elif item.status == AuthStatus.READY:
                print(f"  ✓ {name:<36} — Ready")
            elif item.status == AuthStatus.REAUTHENTICATION_REQUIRED:
                print(f"  ⚠ {name:<36} — Reauthentication required")
            elif item.status == AuthStatus.LOGIN_REQUIRED:
                print(f"  → {name:<36} — Login required")
            elif item.status == AuthStatus.NOT_INSTALLED:
                print(f"  ✗ {name:<36} — Not installed ({item.detail})")
            elif item.status == AuthStatus.VALIDATION_FAILED:
                print(f"  ✗ {name:<36} — Validation failed ({item.detail})")
            elif item.status == AuthStatus.OPTIONAL:
                print(f"  - {name:<36} — Optional (Not configured)")
            else:
                print(f"  ? {name:<36} — {item.status.value}")

    def get_pending_actions(self) -> List[AuthServiceItem]:
        """
        Identify services that require user action / login / configuration.
        Includes required failing services, plus any browser profiles marked
        LOGIN_REQUIRED, REAUTHENTICATION_REQUIRED, or VALIDATION_FAILED.
        """
        pending = []
        for item in self.items:
            if item.required and not item.status.is_passing():
                pending.append(item)
            elif item.category == ServiceCategory.BROWSER_PROFILE and item.status in (
                AuthStatus.LOGIN_REQUIRED,
                AuthStatus.REAUTHENTICATION_REQUIRED,
                AuthStatus.VALIDATION_FAILED,
            ):
                pending.append(item)
        return pending

    def is_production_ready(self) -> Tuple[bool, List[str]]:
        """Check if all required services are passing."""
        blocking_issues = []
        for item in self.items:
            if item.required and not item.status.is_passing():
                blocking_issues.append(f"{item.display_name}: {item.detail}")

        ready = (len(blocking_issues) == 0)
        return ready, blocking_issues

    def run_state_aware_launcher(self) -> None:
        """
        State-aware authentication launcher wizard.
        Audits state -> displays concise status overview -> if ready, presents success;
        if missing/expired, automatically opens ONLY the required login pages in real Chrome.
        """
        self.print_banner()
        self.audit_all(quick_only=False)
        self.render_concise_status()

        pending = self.get_pending_actions()

        if not pending:
            print("\n" + "=" * 76)
            print("  [✓] ALL PRODUCTION SERVICES ARE ALREADY AUTHENTICATED AND READY!")
            print("=" * 76)
            print("  You can run the AI Thumbnail Studio production pipeline anytime:")
            print("     python main.py")
            print("=" * 76)
            try:
                ans = input("\nPress ENTER to exit (or type 'm' for manual account menu): ").strip().lower()
                if ans in ("m", "menu"):
                    self.run_menu()
            except (KeyboardInterrupt, EOFError):
                pass
            return

        print("\n" + "-" * 76)
        print(f"  [!] {len(pending)} service{'s' if len(pending) > 1 else ''} require{'s' if len(pending) == 1 else ''} authentication / attention:")
        for p in pending:
            print(f"      → {p.display_name} ({p.status.value})")
        print("-" * 76)

        try:
            choice = input("\nPress ENTER to launch login for required accounts (or 'm' for menu, 'q' to quit): ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print("\nSetup cancelled.")
            return

        if choice in ("q", "quit", "exit"):
            print("\nSetup exited.")
            return
        elif choice in ("m", "menu"):
            self.run_menu()
            return

        # Execute logins only for pending items
        for item in pending:
            if item.service_id.startswith("gemini_account_"):
                acc_num = int(item.service_id.split("_")[-1])
                BrowserAuthFlow.launch_gemini_login(acc_num)
            elif item.service_id == "chatgpt_fallback":
                BrowserAuthFlow.launch_chatgpt_login()
            elif item.service_id == "module0b_google":
                BrowserAuthFlow.launch_module0b_login()
            elif item.service_id == "titan_mail_imap":
                self.interactive_titan_setup()
            elif item.service_id == "system_chrome":
                print("\n[STEP] Google Chrome is required for clean sign-in.")
                print("  Please install Google Chrome at https://www.google.com/chrome/")
                try:
                    input("  Press ENTER once Chrome is installed...")
                except (KeyboardInterrupt, EOFError):
                    pass
            elif item.service_id == "playwright_chromium":
                print("\n[STEP] Installing Playwright Chromium browser engine...")
                try:
                    subprocess.run(["playwright", "install", "chromium"], check=True)
                except Exception as e:
                    print(f"  [!] Playwright install notice: {e}")

        # Re-audit and summary
        print("\n[*] Revalidating authentication status across all services...")
        self.audit_all(quick_only=False)
        self.render_concise_status()

        remaining_pending = self.get_pending_actions()
        if not remaining_pending:
            self.state_manager.mark_completed()
            print("\n" + "=" * 76)
            print("  [✓] SETUP COMPLETED! All production services are authenticated and ready.")
            print("=" * 76 + "\n")
        else:
            print("\n" + "=" * 76)
            print(f"  [!] SETUP FINISHED WITH {len(remaining_pending)} UNRESOLVED ITEM(S).")
            print("=" * 76 + "\n")

    def run_guided_auto_setup(self) -> None:
        """Alias to run_state_aware_launcher for guided setup invocations."""
        self.run_state_aware_launcher()

    def interactive_telegram_setup(self) -> None:
        """Interactive setup for Telegram bot tokens & chat ID."""
        print("\n--- Telegram Mobile Control Setup ---")
        print("1. In Telegram, talk to @BotFather to create your bots.")
        appr_token = input("Approval Bot Token [Enter to skip]: ").strip()
        comm_token = input("Commander Bot Token [Enter to skip]: ").strip()
        chat_id = input("Your Telegram Chat ID (from @userinfobot) [Enter to skip]: ").strip()

        if appr_token:
            update_env_variable("TELEGRAM_APPROVAL_BOT_TOKEN", appr_token)
            update_env_variable("TELEGRAM_BOT_TOKEN", appr_token)
        if comm_token:
            update_env_variable("TELEGRAM_COMMANDER_BOT_TOKEN", comm_token)
        if chat_id:
            update_env_variable("TELEGRAM_CHAT_ID", chat_id)

        t_res = validate_telegram_bots()
        print(f"  Result: {t_res.status.display_symbol()} - {t_res.detail}")

    def interactive_titan_setup(self) -> None:
        """Interactive setup for Titan Mail password/host."""
        print("\n--- Titan Mail IMAP Setup ---")
        email_val = input(f"Titan Email [{os.getenv('TITAN_EMAIL', TITAN_EMAIL)}]: ").strip()
        if email_val:
            update_env_variable("TITAN_EMAIL", email_val)

        pwd = input("Titan Mail Password: ").strip()
        if pwd:
            update_env_variable("TITAN_PASSWORD", pwd)

        print("\n[*] Testing IMAP connection...")
        res = validate_titan_mail()
        print(f"  Result: {res.status.display_symbol()} - {res.detail}")

    def export_report(self) -> Path:
        """Export comprehensive setup audit report to markdown & JSON."""
        rep_path = PROJECT_ROOT / "setup_health_report.md"
        json_path = PROJECT_ROOT / "setup_health_report.json"

        if not self.items:
            self.audit_all(quick_only=True)

        lines = [
            "# AI Thumbnail Studio — System Setup & Health Report",
            f"**Generated:** {time.strftime('%Y-%m-%d %H:%M:%S %Z')}",
            "",
            "## Summary Matrix",
            "",
            "| Service / Dependency | Category | Required | Status | Details |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]

        json_data = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "services": [],
        }

        for item in self.items:
            req_str = "Yes" if item.required else "No"
            lines.append(f"| **{item.display_name}** | {item.category.value} | {req_str} | `{item.status.display_symbol()}` | {item.detail} |")
            json_data["services"].append({
                "service_id": item.service_id,
                "display_name": item.display_name,
                "category": item.category.value,
                "required": item.required,
                "status": item.status.value,
                "detail": item.detail,
                "last_checked": item.last_checked,
            })

        rep_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        json_path.write_text(json.dumps(json_data, indent=2), encoding="utf-8")
        print(f"\n[PASS] Exported reports to:\n  - {rep_path}\n  - {json_path}")
        return rep_path

    def _persist_state(self) -> None:
        """Persist sanitized setup state to data/setup_state.json and logs/setup.log."""
        try:
            state_data = {
                "last_checked": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "services": {item.service_id: item.status.value for item in self.items},
            }
            self.state_manager.save_state(state_data)

            # Write log
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            log_lines = [
                "=" * 60,
                f"TAI SETUP AUDIT LOG - {time.strftime('%Y-%m-%d %H:%M:%S')}",
                "=" * 60,
            ]
            for item in self.items:
                log_lines.append(f"[{item.status.value:<20}] {item.display_name}: {item.detail}")
            self.log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        except Exception as exc:
            logger.debug(f"[SETUP_APP] Persist state error: {exc}")

    def run_menu(self) -> None:
        """Main interactive console menu."""
        while True:
            self.print_banner()
            print("  1. Run Guided Auto-Setup (Recommended -- Fixes missing dependencies)")
            print("  2. System Health Audit (Inspect all browser profiles & APIs)")
            print("  3. Gemini Multi-Account Pool Login (Accounts 1-4)")
            print("  4. ChatGPT Web Fallback Account Login")
            print("  5. Module 0B Prospecting Profile Login")
            print("  6. Configure Titan Mail IMAP Outreach")
            print("  7. Configure Telegram Mobile Control")
            print("  8. Pull Ollama Vision Model (qwen3-vl:8b-instruct)")
            print("  9. Install Playwright Chromium Browser Engine")
            print(" 10. Export Setup Health Report (Markdown & JSON)")
            print("  0. Exit")
            print("-" * 76)

            try:
                choice = input("Select an option (0-10) [default: 1]: ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nExiting setup assistant.")
                break

            if choice in ("", "1"):
                self.run_guided_auto_setup()
                input("\nPress ENTER to return to menu...")
            elif choice == "2":
                print("\n[*] Running thorough health audit...")
                self.audit_all(quick_only=False)
                self.render_status_table()
                input("\nPress ENTER to return to menu...")
            elif choice == "3":
                print("\nGemini Account Selection:")
                print("  1. Account 1 (Primary Slot)")
                print("  2. Account 2 (Secondary Slot)")
                print("  3. Account 3 (Tertiary Slot)")
                print("  4. Account 4 (Quaternary Slot)")
                acc_sel = input("Select account number (1-4): ").strip()
                if acc_sel in ("1", "2", "3", "4"):
                    BrowserAuthFlow.launch_gemini_login(int(acc_sel))
                input("\nPress ENTER to return to menu...")
            elif choice == "4":
                BrowserAuthFlow.launch_chatgpt_login()
                input("\nPress ENTER to return to menu...")
            elif choice == "5":
                BrowserAuthFlow.launch_module0b_login()
                input("\nPress ENTER to return to menu...")
            elif choice == "6":
                self.interactive_titan_setup()
                input("\nPress ENTER to return to menu...")
            elif choice == "7":
                self.interactive_telegram_setup()
                input("\nPress ENTER to return to menu...")
            elif choice == "8":
                print("\n[*] Pulling Ollama model 'qwen3-vl:8b-instruct'...")
                try:
                    subprocess.run(["ollama", "pull", "qwen3-vl:8b-instruct"])
                    print("  [PASS] Model pull complete.")
                except Exception as e:
                    print(f"  [!] Ollama pull failed: {e}")
                input("\nPress ENTER to return to menu...")
            elif choice == "9":
                print("\n[*] Installing Playwright Chromium browser engine...")
                try:
                    subprocess.run(["playwright", "install", "chromium"])
                    print("  [PASS] Installation complete.")
                except Exception as e:
                    print(f"  [!] Installation failed: {e}")
                input("\nPress ENTER to return to menu...")
            elif choice == "10":
                self.export_report()
                input("\nPress ENTER to return to menu...")
            elif choice in ("0", "q", "quit", "exit"):
                print("\nExiting AI Thumbnail Studio Setup Assistant.")
                break
            else:
                print("\n[!] Invalid selection. Please enter a valid number (0-10).")
                time.sleep(1.0)
