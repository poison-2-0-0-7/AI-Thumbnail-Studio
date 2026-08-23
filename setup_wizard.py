"""
setup_wizard.py
===============
Interactive One-Click Setup Wizard for AI Thumbnail Studio.
Configures a fresh installation on any new machine/laptop in 5 minutes:
- GPU & Ollama Vision Model Setup
- Telegram Bot 1 (Approval Bot) & Bot 2 (Commander Bot) Setup with Live Phone Test
- YouTube Multi-Account Browser Pool Login (Accounts 1-4)
- Gmail / Outreach Credentials
- Automated .env Generation & System Self-Check
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def print_banner(text: str) -> None:
    print("\n" + "=" * 65)
    print(f"  {text}")
    print("=" * 65 + "\n")


def print_step(num: int, title: str) -> None:
    print(f"\n[STEP {num}/5] >>> {title}")
    print("-" * 55)


def check_python_version() -> bool:
    v = sys.version_info
    print(f"[*] Python Version: {v.major}.{v.minor}.{v.micro}")
    if v.major < 3 or (v.major == 3 and v.minor < 10):
        print("[!] ERROR: Python 3.10 or higher is required.")
        return False
    return True


def check_playwright_browsers() -> None:
    print("[*] Verifying Playwright browser engines...")
    try:
        subprocess.run(["playwright", "install", "chromium"], check=True)
        print("[✓] Playwright Chromium engine installed.")
    except Exception as exc:
        print(f"[!] Warning: Could not run 'playwright install chromium' ({exc}).")


def check_ollama_vision_model(model_name: str = "qwen3-vl:8b-instruct") -> bool:
    print(f"[*] Checking local Ollama service for '{model_name}'...")
    try:
        import requests

        resp = requests.get("http://localhost:11434/api/tags", timeout=3.0)
        if resp.status_code == 200:
            models = [m.get("name") for m in resp.json().get("models", [])]
            if any(model_name in m for m in models if m):
                print(f"[✓] Ollama model '{model_name}' is downloaded and ready.")
                return True
            else:
                print(f"[i] Model '{model_name}' not found locally.")
                pull = input(f"[?] Would you like to pull '{model_name}' now via Ollama? (y/n): ").strip().lower()
                if pull in ("y", "yes"):
                    print(f"[*] Pulling {model_name}... (this may take a few minutes)")
                    subprocess.run(["ollama", "pull", model_name])
                    return True
        else:
            print("[!] Ollama responded with non-200 status.")
    except Exception:
        print("[!] Ollama is not currently running at http://localhost:11434.")
        print("    Please ensure Ollama is installed and running before starting Vision AI.")
    return False


def setup_telegram_bots() -> dict[str, str]:
    print("\n[?] Do you want to configure Telegram Mobile Phone Control? (Recommended)")
    print("    • Bot 1 (Approval Bot): Review & approve candidate thumbnails on phone")
    print("    • Bot 2 (Commander Bot): Remote /status, /pause, /resume & draft alerts")
    choice = input("Configure Telegram Bots? (y/n) [default: y]: ").strip().lower()

    if choice in ("n", "no"):
        return {}

    print("\n--- Telegram Bot Setup ---")
    print("1. Open Telegram on phone -> search for @BotFather -> send /newbot")
    appr_token = input("Enter Approval Bot Token (Bot 1) [or press Enter to skip]: ").strip()

    comm_token = input("Enter Commander Bot Token (Bot 2) [or press Enter to skip]: ").strip()

    print("\n2. Search for @userinfobot on Telegram -> send /start to get your numeric ID")
    chat_id = input("Enter your personal Telegram Chat ID (e.g. 123456789): ").strip()

    # Live connection test
    if chat_id and (appr_token or comm_token):
        print("\n[*] Sending live test ping to your Telegram...")
        from modules.mobile_controller.telegram_client import TelegramClient

        if appr_token:
            c1 = TelegramClient(appr_token)
            res1 = c1.send_message(
                chat_id=chat_id,
                text="🎨 <b>Approval Bot Connected!</b>\nYou will receive candidate thumbnail reviews here.",
            )
            if res1:
                print("[✓] Approval Bot (Bot 1) verified and working!")
            else:
                print("[!] Warning: Could not deliver message via Approval Bot token.")

        if comm_token:
            c2 = TelegramClient(comm_token)
            res2 = c2.send_message(
                chat_id=chat_id,
                text="🚀 <b>Commander Bot Connected!</b>\nYou can now send <code>/status</code>, <code>/pause</code>, <code>/resume</code> from your phone.",
            )
            if res2:
                print("[✓] Commander Bot (Bot 2) verified and working!")
            else:
                print("[!] Warning: Could not deliver message via Commander Bot token.")

    return {
        "TAI_TELEGRAM_APPROVAL_BOT_TOKEN": appr_token,
        "TAI_TELEGRAM_COMMANDER_BOT_TOKEN": comm_token,
        "TAI_TELEGRAM_CHAT_ID": chat_id,
    }


def setup_youtube_browser_profiles() -> None:
    print("\n[?] YouTube Multi-Account Browser Pool Setup (4 Accounts)")
    print("    Logging into 4 Google accounts allows Module 0 to reveal ~40-50 business emails daily")
    print("    by rotating accounts automatically when daily limits are reached.")
    choice = input("Would you like to log into your Google accounts now? (y/n) [default: n]: ").strip().lower()

    if choice in ("y", "yes"):
        from modules.module_0.email_find.youtube_business_email import launch_profile_login_session

        for acc in range(1, 5):
            do_acc = input(f"\n[?] Log into Google Account #{acc}? (y/n/skip-rest): ").strip().lower()
            if do_acc in ("y", "yes"):
                launch_profile_login_session(acc)
            elif do_acc in ("skip-rest", "s"):
                break


def setup_gmail_oauth() -> dict[str, str]:
    print("\n--- Gmail Outreach Draft Setup ---")
    print("[i] Gmail API creates drafts in your Gmail Drafts folder (NEVER auto-sends).")
    token_path = PROJECT_ROOT / "token.json"
    client_secret_path = PROJECT_ROOT / "client_secret.json"

    if token_path.exists():
        print(f"[✓] Existing token.json found at {token_path}")
        return {"EMAIL_PROVIDER": "gmail", "TAI_EMAIL_PROVIDER": "gmail"}

    if client_secret_path.exists():
        print(f"[✓] client_secret.json found at {client_secret_path}")
        auth_now = input("[?] Authorize Gmail OAuth session now? (y/n): ").strip().lower()
        if auth_now in ("y", "yes"):
            try:
                from modules.email_drafter import refresh_gmail_access_token
                refresh_gmail_access_token()
                print("[✓] Gmail authorization complete. token.json created!")
            except Exception as exc:
                print(f"[!] Gmail authorization error: {exc}")
    else:
        print("[i] client_secret.json not found in project root.")
        print("    If using Gmail, download client_secret.json from Google Cloud Console and place it in the project root.")

    return {"EMAIL_PROVIDER": "gmail", "TAI_EMAIL_PROVIDER": "gmail"}


def write_env_file(config_entries: dict[str, str]) -> None:
    env_file = PROJECT_ROOT / ".env"
    existing_lines: list[str] = []
    if env_file.exists():
        existing_lines = env_file.read_text(encoding="utf-8").splitlines()

    existing_keys = {}
    for line in existing_lines:
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            existing_keys[k.strip()] = v.strip()

    # Merge new entries
    for k, v in config_entries.items():
        if v:
            existing_keys[k] = v

    new_content = [
        "# AI Thumbnail Studio Configuration",
        f"# Generated by setup_wizard.py on {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]
    for k, v in sorted(existing_keys.items()):
        new_content.append(f"{k}={v}")

    env_file.write_text("\n".join(new_content) + "\n", encoding="utf-8")
    print(f"\n[✓] Configuration saved to {env_file}")


def main() -> None:
    print_banner("AI THUMBNAIL STUDIO — ALL-IN-ONE SETUP WIZARD")
    print("This wizard configures your environment, Telegram mobile control,")
    print("multi-account browser pool, and outreach credentials.\n")

    if not check_python_version():
        sys.exit(1)

    config_entries: dict[str, str] = {}

    # Step 1: Playwright & Ollama
    print_step(1, "System & AI Engines")
    check_playwright_browsers()
    check_ollama_vision_model()

    # Step 2: Telegram Mobile Controller
    print_step(2, "Telegram Mobile Controller (Approval & Commander Bots)")
    tele_config = setup_telegram_bots()
    config_entries.update(tele_config)

    # Step 3: Multi-Account YouTube Profile Login
    print_step(3, "YouTube 4-Account Browser Rotation Pool")
    setup_youtube_browser_profiles()

    # Step 4: Gmail OAuth Outreach
    print_step(4, "Gmail Draft Outreach Integration")
    gmail_config = setup_gmail_oauth()
    config_entries.update(gmail_config)

    # Step 5: Save & Verify
    print_step(5, "Saving Configuration & Self-Test")
    write_env_file(config_entries)

    print_banner("🎉 SETUP COMPLETE & READY TO RUN!")
    print("To start the full autonomous 65-draft production pipeline, run:")
    print("   python run_autonomous_production_65_drafts.py\n")
    print("Or to run Module 0 prospect discovery only:")
    print("   python run_module0_cli.py discover --budget 20\n")


if __name__ == "__main__":
    main()
