"""
browser_setup.py
=================
Stage 8 (Chrome Discovery) & Stage 9 (Module 0B Browser Profile) Initializer for TAI Setup Wizard.

Discovers system Google Chrome installation dynamically and verifies Module 0B dedicated browser profile readiness.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict
from loguru import logger

from modules.config import MODULE0B_EMAIL_RESEARCH_PROFILE_DIR, PROJECT_ROOT
from modules.email_research_queue.auth_manager import Module0BAuthManager, find_system_chrome_executable
from modules.email_research_queue.browser_launcher import clean_profile_locks, sanitize_browser_profile_exit_state


def inspect_and_setup_browser() -> Dict[str, Any]:
    """
    Stage 8 & 9: Discovers system Chrome executable and initializes Module 0B persistent browser profile.
    """
    profile_dir = MODULE0B_EMAIL_RESEARCH_PROFILE_DIR.resolve()

    res = {
        "chrome_path": None,
        "chrome_found": False,
        "profile_dir": str(profile_dir),
        "profile_ready": False,
        "checks": [],
        "passed": True,
    }

    # 1. Chrome Executable Discovery
    chrome_path = find_system_chrome_executable()
    if chrome_path:
        res["chrome_path"] = chrome_path
        res["chrome_found"] = True
        res["checks"].append({"name": "System Google Chrome", "status": "✓", "detail": f"Found at '{chrome_path}'", "type": "pass"})
    else:
        res["checks"].append({"name": "System Google Chrome", "status": "✗", "detail": "Google Chrome executable not found. Please install Chrome.", "type": "fail"})
        res["passed"] = False

    # 2. Module 0B Persistent Browser Profile Initialization
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
        clean_profile_locks(profile_dir)
        sanitize_browser_profile_exit_state(profile_dir)

        # Check write permissions
        test_file = profile_dir / ".setup_write_test"
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink(missing_ok=True)

        res["profile_ready"] = True
        res["checks"].append({"name": "Module 0B Browser Profile", "status": "✓", "detail": f"Profile ready & writable at {profile_dir.relative_to(PROJECT_ROOT)}", "type": "pass"})
    except Exception as exc:
        logger.error(f"[SETUP_BROWSER] Profile initialization error: {exc}")
        res["checks"].append({"name": "Module 0B Browser Profile", "status": "✗", "detail": f"Profile creation error: {exc}", "type": "fail"})
        res["passed"] = False

    # 3. Non-Invasive Authentication Check
    auth_mgr = Module0BAuthManager(profile_dir=profile_dir)
    status = auth_mgr.get_authentication_status()
    res["auth_status"] = status
    if status["google_youtube"]:
        res["checks"].append({"name": "Google / YouTube Auth", "status": "✓", "detail": status["summary_text"], "type": "pass"})
    else:
        res["checks"].append({"name": "Google / YouTube Auth", "status": "ℹ", "detail": "Unauthenticated (Click 'Open Login Chrome' during Stage 10 to sign in)", "type": "info"})

    return res
