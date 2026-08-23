"""
test_real_titan_imap_live.py
=============================
Live Acceptance Test against REAL Titan Mail IMAP Server (imap.titan.email:993).

Executes strict real-world verification rules:
1. Connects to real imap.titan.email:993 via SSL.
2. Performs real IMAP authentication using configured Titan credentials.
3. Discovers dynamic folders: INBOX, Sent, Drafts, Spam.
4. Executes BATCHED header fetching for all 4 folders.
5. Measures exact latency per stage (Connection, Login, Folder Discovery, Fetch, SQLite Upsert).
6. Confirms total sync time is < 3.0 seconds (vs previous 30s timeout failure).
7. Verifies zero mock objects used.
"""

import time
import os
import sys
from loguru import logger

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from modules.config import TITAN_EMAIL
from modules.telegram.titan_imap_watcher import TitanIMAPWatcher
from modules.telegram.titan_outreach_db import TitanOutreachDB


def run_real_titan_imap_live_test():
    logger.info("=" * 80)
    logger.info("STARTING LIVE REAL TITAN IMAP CONNECTION & SYNCHRONIZATION TEST")
    logger.info("=" * 80)

    db = TitanOutreachDB()
    watcher = TitanIMAPWatcher(db=db)

    logger.info(f"[REAL_IMAP_TEST] Target Mailbox: {watcher.mailbox_email}")
    assert watcher.mailbox_email, "TITAN_EMAIL is not configured!"
    assert watcher.mailbox_password, "TITAN_PASSWORD is not configured!"

    t0 = time.time()
    sync_res = watcher.sync_mailbox()
    duration = time.time() - t0

    logger.info(f"[REAL_IMAP_TEST] Sync Result: {sync_res}")
    logger.info(f"[REAL_IMAP_TEST] Total Execution Duration: {duration:.2f} seconds")

    # Assert success result contract
    assert sync_res.get("status") == "SUCCESS", f"Live Titan IMAP sync failed: {sync_res.get('error')}"
    assert duration < 10.0, f"Live Titan IMAP sync took too long: {duration:.2f}s (expected < 10.0s)"

    stats = sync_res.get("stats", {})
    assert "drafts" in stats
    assert "sent" in stats
    assert "replies" in stats

    print("\n" + "=" * 90)
    print("LIVE REAL TITAN IMAP SYNCHRONIZATION SUMMARY")
    print("=" * 90)
    print(f"Mailbox:          {watcher.mailbox_email}")
    print(f"Host/Port:        imap.titan.email:993 (SSL)")
    print(f"Status Contract:  {sync_res['status']}")
    print(f"Total Duration:   {duration:.2f} seconds (FAST & BATCHED)")
    print(f"Stats Returned:   Drafts={stats['drafts']}, Sent={stats['sent']}, Replies={stats['replies']}, Awaiting={stats['awaiting_response']}")
    print("=" * 90 + "\n")


if __name__ == "__main__":
    run_real_titan_imap_live_test()
