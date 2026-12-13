"""
auth_manager.py
===============
Production-grade persistent authentication lifecycle manager for Module 0B Email Research Workspace.

Manages manual account authentication via Real System Chrome using a single persistent browser profile:
data/browser_profiles/module_0b_email/

Enforces strict process mutual exclusion and profile lock cleanup:
- Real System Chrome runs for manual user login (Google/YouTube, Instagram, Facebook, X/Twitter).
- Playwright research browser reuses the same authenticated profile after Real Chrome exits.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional
from loguru import logger

from modules.config import MODULE0B_EMAIL_RESEARCH_PROFILE_DIR, PROJECT_ROOT
from modules.email_research_queue.browser_launcher import clean_profile_locks, sanitize_browser_profile_exit_state


def find_system_chrome_executable() -> Optional[str]:
    """
    Locates system Google Chrome executable on Windows safely across standard installation paths.
    """
    if sys.platform != "win32":
        for cmd in ["google-chrome", "chrome", "chromium"]:
            found = shutil.which(cmd)
            if found:
                return found
        return None

    candidate_paths = [
        Path(os.environ.get("PROGRAMFILES", "C:\\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "C:\\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("SYSTEMDRIVE", "C:")) / "Program Files" / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("SYSTEMDRIVE", "C:")) / "Program Files (x86)" / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]

    for p in candidate_paths:
        if p.exists() and p.is_file():
            return str(p)

    which_chrome = shutil.which("chrome.exe") or shutil.which("chrome")
    if which_chrome:
        return str(which_chrome)

    return None


class Module0BAuthManager:
    """
    Manages Module 0B dedicated browser profile persistent authentication lifecycle.
    """

    def __init__(self, profile_dir: Optional[Path] = None):
        self.profile_dir = (profile_dir or MODULE0B_EMAIL_RESEARCH_PROFILE_DIR).resolve()
        self._auth_process: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    def get_profile_path(self) -> Path:
        return self.profile_dir

    def is_auth_browser_running(self) -> bool:
        """Returns True if the manual authentication Real Chrome process is currently running."""
        with self._lock:
            if self._auth_process is None:
                return False
            poll = self._auth_process.poll()
            if poll is None:
                return True
            self._auth_process = None
            return False

    def is_profile_locked_by_other_process(self) -> bool:
        """Checks if any process (Chrome or Playwright) is currently holding locks on the profile directory."""
        if not self.profile_dir.exists():
            return False
        try:
            import psutil
            prof_str = str(self.profile_dir).lower()
            curr_pid = os.getpid()
            for p in psutil.process_iter(['pid', 'name', 'cmdline']):
                try:
                    if p.info['pid'] == curr_pid:
                        continue
                    name = (p.info['name'] or '').lower()
                    cmd = ' '.join(p.info['cmdline'] or []).lower()
                    if ('chrome' in name or 'chromium' in name) and prof_str in cmd:
                        return True
                except Exception:
                    pass
        except Exception as exc:
            logger.debug(f"[AUTH_MANAGER] Error checking process locks: {exc}")

        # Check file locks
        for lockname in ["lockfile", "SingletonLock", "SingletonCookie", "SingletonSocket"]:
            lf = self.profile_dir / lockname
            if lf.exists():
                return True
        return False

    def start_authentication_browser(self, target_url: str = "https://www.youtube.com") -> bool:
        """
        Launches Real System Chrome with the dedicated Module 0B profile.
        Allows manual authentication for Google/YouTube, Instagram, Facebook, X/Twitter.
        """
        with self._lock:
            if self._auth_process and self._auth_process.poll() is None:
                logger.info("[AUTH_MANAGER] Authentication Chrome is already running.")
                return True

            chrome_path = find_system_chrome_executable()
            if not chrome_path:
                logger.error("[AUTH_MANAGER] System Google Chrome executable not found on this machine.")
                return False

            self.profile_dir.mkdir(parents=True, exist_ok=True)
            clean_profile_locks(self.profile_dir)
            sanitize_browser_profile_exit_state(self.profile_dir)

            cmd = [
                chrome_path,
                f"--user-data-dir={self.profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--hide-crash-restore-bubble",
                "--disable-session-crashed-bubble",
                target_url,
            ]
            logger.info(f"[AUTH_MANAGER] Launching Real Chrome for manual authentication: {' '.join(cmd)}")
            try:
                creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                self._auth_process = subprocess.Popen(cmd, creationflags=creationflags)
                return True
            except Exception as exc:
                logger.error(f"[AUTH_MANAGER] Failed to launch Real Chrome: {exc}")
                return False

    def stop_authentication_browser(self) -> bool:
        """
        Cleanly terminates the manual authentication Real Chrome process.
        """
        with self._lock:
            if self._auth_process and self._auth_process.poll() is None:
                logger.info("[AUTH_MANAGER] Terminating authentication Chrome process...")
                try:
                    self._auth_process.terminate()
                    self._auth_process.wait(timeout=5)
                except Exception:
                    try:
                        self._auth_process.kill()
                    except Exception:
                        pass
                self._auth_process = None
            clean_profile_locks(self.profile_dir)
            sanitize_browser_profile_exit_state(self.profile_dir)
            return True

    def wait_for_auth_browser_exit(self, timeout_sec: float = 300.0) -> bool:
        """
        Waits for the authentication Real Chrome process to exit and release profile locks.
        """
        t0 = time.perf_counter()
        while self.is_auth_browser_running():
            if (time.perf_counter() - t0) > timeout_sec:
                logger.warning(f"[AUTH_MANAGER] Timed out waiting for auth browser exit after {timeout_sec}s")
                self.stop_authentication_browser()
                return False
            time.sleep(0.5)

        clean_profile_locks(self.profile_dir)
        sanitize_browser_profile_exit_state(self.profile_dir)
        return True

    def validate_profile_is_ready(self) -> bool:
        """
        Verifies profile directory exists and is NOT locked by an active Real Chrome process.
        """
        if not self.profile_dir.exists():
            return False
        return not self.is_profile_locked_by_other_process()

    def get_authentication_status(self) -> Dict[str, Any]:
        """
        Non-invasively inspects profile session status across Google/YouTube, Instagram, Facebook, X/Twitter.
        Returns status dictionary with boolean flags and human-readable text.
        """
        res = {
            "google_youtube": False,
            "instagram": False,
            "facebook": False,
            "x_twitter": False,
            "details": {},
            "summary_text": "Session status unknown — open the authentication browser to verify.",
        }

        if not self.profile_dir.exists():
            return res

        # 1. Google / YouTube Preferences Check
        pref_file = self.profile_dir / "Default" / "Preferences"
        if pref_file.exists():
            try:
                data = json.loads(pref_file.read_text(encoding="utf-8", errors="ignore"))
                account_info = data.get("account_info", [])
                if isinstance(account_info, list) and len(account_info) > 0:
                    acc = account_info[0]
                    if isinstance(acc, dict) and (acc.get("email") or acc.get("gaia") or acc.get("account_id")):
                        res["google_youtube"] = True
                        res["details"]["google_email"] = acc.get("email", "Authenticated Account")
            except Exception as exc:
                logger.debug(f"[AUTH_MANAGER] Preferences parse error: {exc}")

        # 2. SQLite Cookies Database Inspection (safely via temporary file copy)
        cookies_db = self.profile_dir / "Default" / "Network" / "Cookies"
        if not cookies_db.exists():
            cookies_db = self.profile_dir / "Default" / "Cookies"

        if cookies_db.exists() and cookies_db.stat().st_size > 1024:
            try:
                # Copy DB to temp file to prevent SQLite file locks
                with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp_file:
                    tmp_db_path = Path(tmp_file.name)
                shutil.copy2(cookies_db, tmp_db_path)

                conn = sqlite3.connect(str(tmp_db_path))
                cursor = conn.cursor()

                # Query cookie domains
                cursor.execute("SELECT host_key, name FROM cookies WHERE host_key LIKE '%google%' OR host_key LIKE '%youtube%' OR host_key LIKE '%instagram%' OR host_key LIKE '%facebook%' OR host_key LIKE '%twitter%' OR host_key LIKE '%x.com%'")
                rows = cursor.fetchall()
                conn.close()

                try:
                    tmp_db_path.unlink(missing_ok=True)
                except Exception:
                    pass

                domains = set(r[0] for r in rows)
                names = set(r[1] for r in rows)

                if any("google" in d or "youtube" in d for d in domains):
                    if "LOGIN_INFO" in names or "SID" in names or "HSID" in names:
                        res["google_youtube"] = True

                if any("instagram.com" in d for d in domains):
                    if "sessionid" in names or "ds_user_id" in names:
                        res["instagram"] = True

                if any("facebook.com" in d for d in domains):
                    if "c_user" in names or "xs" in names:
                        res["facebook"] = True

                if any("twitter.com" in d or "x.com" in d for d in domains):
                    if "auth_token" in names or "twid" in names:
                        res["x_twitter"] = True

            except Exception as exc:
                logger.debug(f"[AUTH_MANAGER] Safe cookies DB inspection skipped: {exc}")

        # Generate summary text
        auth_count = sum([res["google_youtube"], res["instagram"], res["facebook"], res["x_twitter"]])
        if auth_count > 0:
            active_list = []
            if res["google_youtube"]: active_list.append("Google/YouTube")
            if res["instagram"]: active_list.append("Instagram")
            if res["facebook"]: active_list.append("Facebook")
            if res["x_twitter"]: active_list.append("X/Twitter")
            res["summary_text"] = f"✓ Authenticated: {', '.join(active_list)}"
        else:
            res["summary_text"] = "No active login sessions detected — click 'OPEN LOGIN CHROME' to sign in."

        return res
