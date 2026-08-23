"""
run_real_titan_monitor_read_only_test.py
=========================================
Real Titan Mail Read-Only IMAP Synchronization & Monitoring Acceptance Test.

STRICT SECURITY & READ-ONLY GUARANTEES:
---------------------------------------
1. READ-ONLY ACCESS ONLY: Uses `readonly=True` and `BODY.PEEK[...]`.
2. ZERO SMTP: Does NOT send emails, create drafts, delete messages, or approve prospects.
3. Live Verification against afsar@aithumbnailstudio.in.
"""

import os
import sys
from loguru import logger

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from modules.telegram.titan_imap_watcher import TitanIMAPWatcher
from modules.telegram.titan_monitor_bot import TitanMonitorBot
from modules.telegram.titan_outreach_db import TitanOutreachDB


def run_real_titan_read_only_acceptance_test():
    logger.info("=" * 80)
    logger.info("STARTING REAL TITAN MAIL READ-ONLY ACCEPTANCE TEST")
    logger.info("=" * 80)

    mailbox_email = os.getenv("TITAN_EMAIL", "afsar@aithumbnailstudio.in").strip().lower()
    mailbox_password = os.getenv("TITAN_PASSWORD")

    if not mailbox_password:
        logger.error("TITAN_PASSWORD environment variable not set. Cannot run real IMAP read-only test.")
        return

    db = TitanOutreachDB()
    watcher = TitanIMAPWatcher(mailbox_email=mailbox_email, mailbox_password=mailbox_password, db=db)

    # 1. Perform Read-Only IMAP Synchronization
    sync_res = watcher.sync_mailbox()
    assert sync_res["status"] == "SUCCESS", f"Real IMAP Sync failed: {sync_res.get('error')}"

    stats = db.get_mailbox_stats(mailbox_email)
    sync_info = db.get_sync_status(mailbox_email)

    bot = TitanMonitorBot(mailbox_email=mailbox_email, db=db)

    stats_msg = bot.format_stats_message()
    recent_msg = bot.format_recent_message()
    mailbox_msg = bot.format_mailbox_message()

    print("\n" + "=" * 90)
    print("REAL TITAN MAIL READ-ONLY OUTREACH MONITOR ACCEPTANCE REPORT")
    print("=" * 90)
    print(f"Mailbox Email:        {mailbox_email}")
    print(f"Connection Status:    {sync_info.get('connection_status')}")
    print(f"Last Sync Timestamp:  {sync_info.get('last_sync_at')}")
    print("-" * 90)
    print(f"Drafts (Awaiting Send): {stats['drafts']}")
    print(f"Sent Emails:           {stats['sent']}")
    print(f"Replies Received:      {stats['replies']}")
    print(f"Awaiting Response:     {stats['awaiting_response']}")
    print(f"Bounces / Failures:    {stats['bounces']}")
    print(f"Reply Rate:            {stats['reply_rate_percent']}%")
    print("=" * 90)

    print("\n--- TELEGRAM BOT FORMATTED OUTPUT SAMPLE ---")
    print(stats_msg.encode("utf-8", errors="replace").decode("utf-8"))
    print(recent_msg.encode("utf-8", errors="replace").decode("utf-8"))
    print(mailbox_msg.encode("utf-8", errors="replace").decode("utf-8"))
    print("=" * 90 + "\n")

    logger.info("[TITAN_ACCEPTANCE] REAL TITAN MAIL READ-ONLY ACCEPTANCE TEST COMPLETED SUCCESSFULLY!")


if __name__ == "__main__":
    run_real_titan_read_only_acceptance_test()
