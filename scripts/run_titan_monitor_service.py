"""
run_titan_monitor_service.py
=============================
Standalone Daemon Entry Point for Process B: Telegram Titan Outreach Monitor Service.

Operates as a completely independent process from Process A (the AI Thumbnail Studio pipeline).

Operational Rules:
-------------------
1. Zero imports of pipeline execution code (modules.pipeline, Qwen, Gemini, etc.).
2. Continuous long-polling of Telegram updates and non-blocking background IMAP polling.
3. Completely isolated process lifecycle — remains responsive regardless of pipeline state.
"""

import sys
import time
import threading
from loguru import logger

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from modules.config import TELEGRAM_CHAT_ID, TELEGRAM_MONITOR_BOT_TOKEN, TITAN_MONITOR_POLL_INTERVAL_SECONDS
from modules.telegram.titan_monitor_bot import TitanMonitorBot


def bg_sync_task(bot: TitanMonitorBot) -> None:
    """Non-blocking background IMAP synchronization task."""
    try:
        logger.info("[PROCESS_B] Triggering background Titan IMAP synchronization...")
        bot.watcher.sync_mailbox()
    except Exception as exc:
        logger.error(f"[PROCESS_B] Background IMAP sync exception: {exc}")


def main():
    import os
    import inspect

    logger.info("=" * 80)
    logger.info("STARTING STANDALONE PROCESS B: TELEGRAM TITAN OUTREACH MONITOR SERVICE")
    logger.info("=" * 80)

    bot = TitanMonitorBot()
    if not bot.is_configured:
        logger.error("[PROCESS_B] Telegram Titan Monitor is not fully configured (token/chat_id/email missing). Exiting.")
        sys.exit(1)

    bot_info = bot.client.get_me()
    if not bot_info:
        logger.error("[PROCESS_B] Failed to connect to Telegram Bot API. Exiting.")
        sys.exit(1)

    monitor_bot_path = os.path.abspath(inspect.getfile(bot.__class__))
    service_path = os.path.abspath(__file__)
    db_path = os.path.abspath(str(bot.db.db_path))
    py_exec = os.path.abspath(sys.executable)

    logger.info("\n[PRODUCTION_RUNTIME]")
    logger.info(f"bot_module={monitor_bot_path}")
    logger.info(f"monitor_service={service_path}")
    logger.info(f"database={db_path}")
    logger.info(f"python_executable={py_exec}")
    logger.info(f"PID={os.getpid()}\n")

    logger.info("[TELEGRAM_MONITOR_BUILD]")
    logger.info(f"version=2026-08-21.V2_FINAL_AUDIT")
    logger.info(f"source_file={monitor_bot_path}\n")

    logger.info(f"[PROCESS_B] Connected to @{bot_info.get('username')} (ID: {bot_info.get('id')})")
    logger.info(f"[PROCESS_B] Monitoring mailbox: {bot.mailbox_email}")

    # Set last_bg_sync to current time so startup is fast and immediate for polling
    last_bg_sync = time.time()
    poll_interval = TITAN_MONITOR_POLL_INTERVAL_SECONDS or 30

    # Initial non-blocking background sync
    threading.Thread(target=bg_sync_task, args=(bot,), daemon=True).start()

    bot._running = True
    try:
        while bot._running:
            # 1. Process Telegram user commands / buttons instantly (twice per second)
            try:
                bot.poll_updates_once()
            except Exception as exc:
                logger.error(f"[PROCESS_B] Exception in poll_updates_once: {exc}")

            # 2. Periodic background IMAP sync in daemon thread
            now = time.time()
            if now - last_bg_sync >= poll_interval:
                last_bg_sync = now
                threading.Thread(target=bg_sync_task, args=(bot,), daemon=True).start()

            time.sleep(0.5)

    except KeyboardInterrupt:
        logger.info("[PROCESS_B] Received stop signal. Shutting down Telegram Titan Outreach Monitor Service.")
    except Exception as exc:
        logger.error(f"[PROCESS_B] Unhandled service exception: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
