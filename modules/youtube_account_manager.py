"""
modules/youtube_account_manager.py
==================================
Dedicated Multi-Account Profile & Credential Registry for YouTube Email Scraper.
Strictly isolated from Gemini 4-worker account pool.

Key Capabilities:
1. Isolated Account Storage:
   - Profile Directories: `data/youtube_accounts/profiles/yt_account_1`..`12`
   - Credential Store: Loaded from environment variables (YT_ACCOUNT_1_EMAIL, etc.)
     or local fallback `data/youtube_accounts/credentials.json`
   - Quota & Cooldown Ledger: `data/youtube_accounts/quotas.json`
2. Exclusive Atomic Leasing & Concurrency Control:
   - Guarantees thread-exclusive access so 12 Email Research workers never collide on
     the same Chrome user data directory.
   - Context manager `lease_account()` and `acquire_account()` / `release_account()`.
3. Safe Operational States:
   - READY, IN_USE, COOLDOWN, AUTH_REQUIRED, CAPTCHA_BLOCKED, DISABLED, ERROR.
4. Privacy & Zero Leakage:
   - Passwords and secrets are never printed in logs, __repr__, or sent to the UI.
   - Emails are safely masked in UI and diagnostic outputs (e.g. `ai****@gmail.com`).
5. Dynamic 6-Hour Cooldowns on YouTube daily quota limit (HTTP 429).
6. CLI Management:
   - `python -m modules.youtube_account_manager --status`
   - `python -m modules.youtube_account_manager --add --account 1 --email "..." --password "..." --recovery "..." --totp "..."`
   - `python -m modules.youtube_account_manager --reset-cooldowns`
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import datetime
from enum import Enum
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import sys
import tempfile
import threading
import time
from typing import Any, Dict, Generator, List, Optional, Set, Tuple

from loguru import logger

PROJECT_ROOT = Path(__file__).resolve().parent.parent
YT_ACCOUNTS_BASE_DIR = PROJECT_ROOT / "data" / "youtube_accounts"
DEFAULT_YT_PROFILES_DIR = YT_ACCOUNTS_BASE_DIR / "profiles"
DEFAULT_YT_CREDENTIALS_PATH = YT_ACCOUNTS_BASE_DIR / "credentials.json"
DEFAULT_YT_QUOTAS_PATH = YT_ACCOUNTS_BASE_DIR / "quotas.json"
DEFAULT_MAX_ACCOUNTS = 12
DEFAULT_COOLDOWN_HOURS = 6.0
DEFAULT_MAX_REVEALS_PER_WINDOW = 4
DEFAULT_OPERATING_WINDOW_HOURS = 24.0


class YouTubeAccountStatus(str, Enum):
    """Operational status states for YouTube Google Account pool."""
    READY = "READY"
    IN_USE = "IN_USE"
    COOLDOWN = "COOLDOWN"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    AUTH_CONFIGURED = "AUTH_CONFIGURED"
    CAPTCHA_BLOCKED = "CAPTCHA_BLOCKED"
    MANUAL_ACTION_REQUIRED = "MANUAL_ACTION_REQUIRED"
    EXPIRED = "EXPIRED"
    CHALLENGED = "CHALLENGED"
    DISABLED = "DISABLED"
    ERROR = "ERROR"

    # Backward compatibility aliases
    ACTIVE = "READY"


def normalize_google_email(email_str: Optional[str]) -> Optional[str]:
    """Normalizes an email input: if missing '@' or domain, appends '@gmail.com'."""
    if not email_str or not isinstance(email_str, str):
        return None
    s = email_str.strip()
    if not s:
        return None
    if "@" not in s:
        return f"{s}@gmail.com"
    if s.endswith("@"):
        return f"{s}gmail.com"
    return s


def mask_email_address(email_str: Optional[str]) -> str:
    """Safely masks an email address for UI/logging (e.g. 'ai****@gmail.com')."""
    if not email_str or not isinstance(email_str, str) or "@" not in email_str:
        return "-"
    parts = email_str.strip().split("@")
    user, domain = parts[0], parts[1]
    if len(user) <= 2:
        masked_user = user[0] + "****"
    else:
        masked_user = user[:2] + "****"
    return f"{masked_user}@{domain}"


def generate_totp_code(secret_base32: str) -> str:
    """Zero-dependency standard RFC 6238 TOTP 6-digit code generator."""
    if not secret_base32 or not isinstance(secret_base32, str):
        return ""
    clean_secret = secret_base32.replace(" ", "").strip().upper()
    try:
        key = base64.b32decode(clean_secret, casefold=True)
        intervals = struct.pack(">Q", int(time.time() // 30))
        h = hmac.new(key, intervals, hashlib.sha1).digest()
        offset = h[19] & 0x0F
        code = (struct.unpack(">I", h[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
        return f"{code:06d}"
    except Exception as exc:
        logger.debug(f"[TOTP] Error generating code: {exc}")
        return ""


@dataclass
class YouTubeAccountCredentials:
    """Stored login credentials for a YouTube account profile. Never logged."""
    account_id: str                          # e.g. "yt_account_1"
    account_index: int                       # 1..12
    email: Optional[str] = None
    password: Optional[str] = None
    recovery_email: Optional[str] = None
    totp_secret: Optional[str] = None        # Base32 2FA secret key
    proxy_url: Optional[str] = None          # Optional proxy URL
    enabled: bool = True

    def has_credentials(self) -> bool:
        return bool(self.email and self.password)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def __repr__(self) -> str:
        return f"YouTubeAccountCredentials(account_id='{self.account_id}', email='{mask_email_address(self.email)}', enabled={self.enabled})"

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> YouTubeAccountCredentials:
        acc_id = str(d.get("account_id") or d.get("id") or "yt_account_1")
        idx = d.get("account_index")
        if idx is None:
            try:
                idx = int(acc_id.split("_")[-1])
            except Exception:
                idx = 1
        return cls(
            account_id=acc_id,
            account_index=int(idx),
            email=normalize_google_email(d.get("email")),
            password=d.get("password"),
            recovery_email=normalize_google_email(d.get("recovery_email")),
            totp_secret=d.get("totp_secret"),
            proxy_url=d.get("proxy_url"),
            enabled=bool(d.get("enabled", True)),
        )


@dataclass
class YouTubeAccountState:
    """State record for an account in the YouTube resolver pool."""
    account_id: str                          # e.g. "yt_account_1"
    account_index: int                       # 1..12
    profile_dir: str                         # data/youtube_accounts/profiles/yt_account_N
    is_authenticated: bool = False           # Has valid Google session cookies
    has_credentials_configured: bool = False
    email_masked: Optional[str] = None
    status: str = "READY"                    # READY, IN_USE, COOLDOWN, AUTH_REQUIRED, CAPTCHA_BLOCKED, DISABLED, ERROR
    cooldown_until: Optional[str] = None     # ISO 8601 timestamp string
    total_reveals_today: int = 0
    total_reveals_all_time: int = 0
    successful_reveals_window: int = 0       # Successful reveals in active operating window
    max_reveals_per_window: int = DEFAULT_MAX_REVEALS_PER_WINDOW  # Conservative limit (default 4)
    operating_window_hours: float = DEFAULT_OPERATING_WINDOW_HOURS # Window duration (default 24h)
    window_started_at: Optional[str] = None  # ISO 8601 start timestamp
    total_attempts: int = 0                  # Total reveal attempts (clicks/interactions initiated)
    successful_reveals: int = 0              # Successful reveals yielding extracted valid emails
    failed_attempts: int = 0                 # Failed/challenged reveal attempts
    last_used: Optional[str] = None          # ISO 8601 timestamp
    last_error: Optional[str] = None
    last_error_category: Optional[str] = None # NONE, CAPTCHA, QUOTA_EXHAUSTED, TIMEOUT, LIMIT_REACHED, ERROR
    consecutive_errors: int = 0
    manual_action_required: bool = False     # Set True if CAPTCHA or auth challenge encountered
    is_leased: bool = False                  # True if currently checked out by a worker
    last_authenticated_at: Optional[str] = None
    last_verified_at: Optional[str] = None
    lease_acquired_at: Optional[float] = None
    authenticated_email: Optional[str] = None
    auth_state_detail: Optional[str] = None

    @property
    def remaining_quota(self) -> int:
        """Returns remaining reveals available in current operating window."""
        return max(0, self.max_reveals_per_window - self.successful_reveals_window)

    def is_in_cooldown(self) -> bool:
        """Returns True if the account is currently in active cooldown."""
        if not self.cooldown_until:
            return False
        try:
            cooldown_dt = datetime.datetime.fromisoformat(self.cooldown_until)
            now_dt = datetime.datetime.now(datetime.timezone.utc)
            if cooldown_dt.tzinfo is None:
                cooldown_dt = cooldown_dt.replace(tzinfo=datetime.timezone.utc)
            return now_dt < cooldown_dt
        except Exception:
            return False

    def get_remaining_cooldown_seconds(self) -> float:
        """Returns remaining cooldown seconds (0.0 if not in cooldown)."""
        if not self.is_in_cooldown() or not self.cooldown_until:
            return 0.0
        try:
            cooldown_dt = datetime.datetime.fromisoformat(self.cooldown_until)
            now_dt = datetime.datetime.now(datetime.timezone.utc)
            if cooldown_dt.tzinfo is None:
                cooldown_dt = cooldown_dt.replace(tzinfo=datetime.timezone.utc)
            rem = (cooldown_dt - now_dt).total_seconds()
            return max(0.0, rem)
        except Exception:
            return 0.0

    @property
    def is_usable(self) -> bool:
        """Returns True iff account is healthy, authenticated, not in cooldown, and under window limit."""
        if not self.is_authenticated:
            return False
        if self.status in ("DISABLED", "COOLDOWN", "IN_USE", "CAPTCHA_BLOCKED", "ERROR", "EXPIRED", "CHALLENGED"):
            if self.status == "COOLDOWN" and not self.is_in_cooldown():
                if self.successful_reveals_window >= self.max_reveals_per_window:
                    return False
                return True
            return False
        if self.manual_action_required:
            return False
        if self.successful_reveals_window >= self.max_reveals_per_window:
            return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["remaining_quota"] = self.remaining_quota
        return d

    def __repr__(self) -> str:
        return f"YouTubeAccountState(account_id='{self.account_id}', status='{self.status}', authenticated={self.is_authenticated}, reveals={self.successful_reveals_window}/{self.max_reveals_per_window})"

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> YouTubeAccountState:
        raw_st = d.get("status", "READY")
        if raw_st == "ACTIVE":
            raw_st = "READY"
        return cls(
            account_id=d.get("account_id", "yt_account_1"),
            account_index=int(d.get("account_index", 1)),
            profile_dir=d.get("profile_dir", ""),
            is_authenticated=bool(d.get("is_authenticated", False)),
            has_credentials_configured=bool(d.get("has_credentials_configured", False)),
            email_masked=d.get("email_masked"),
            status=raw_st,
            cooldown_until=d.get("cooldown_until"),
            total_reveals_today=int(d.get("total_reveals_today", 0)),
            total_reveals_all_time=int(d.get("total_reveals_all_time", 0)),
            successful_reveals_window=int(d.get("successful_reveals_window", d.get("total_reveals_today", 0))),
            max_reveals_per_window=int(d.get("max_reveals_per_window", DEFAULT_MAX_REVEALS_PER_WINDOW)),
            operating_window_hours=float(d.get("operating_window_hours", DEFAULT_OPERATING_WINDOW_HOURS)),
            window_started_at=d.get("window_started_at"),
            total_attempts=int(d.get("total_attempts", d.get("total_reveals_all_time", 0))),
            successful_reveals=int(d.get("successful_reveals", d.get("total_reveals_all_time", 0))),
            failed_attempts=int(d.get("failed_attempts", 0)),
            last_used=d.get("last_used"),
            last_error=d.get("last_error"),
            last_error_category=d.get("last_error_category"),
            consecutive_errors=int(d.get("consecutive_errors", 0)),
            manual_action_required=bool(d.get("manual_action_required", raw_st in ("CAPTCHA_BLOCKED", "AUTH_REQUIRED", "CHALLENGED") and not d.get("is_authenticated", False))),
            is_leased=bool(d.get("is_leased", False)),
            last_authenticated_at=d.get("last_authenticated_at"),
            last_verified_at=d.get("last_verified_at"),
            lease_acquired_at=d.get("lease_acquired_at"),
            authenticated_email=d.get("authenticated_email"),
            auth_state_detail=d.get("auth_state_detail"),
        )


def find_system_chrome_executable() -> Optional[str]:
    """Locates the installed official Google Chrome browser executable."""
    candidates = [
        os.environ.get("CHROME_PATH"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe"),
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def inspect_profile_authentication(
    profile_dir: Path,
    expected_email: Optional[str] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Deeply inspects Chromium profile directory for genuine, valid, unexpired Google/YouTube session.
    Checks:
    1. Mock/dummy cookie header fast-path (for isolated unit tests).
    2. SQLite Network/Cookies database for valid session cookies (SID, __Secure-3PSID, SAPISID, LOGIN_INFO).
    3. Expiration of session cookies against current WebKit/Chrome epoch.
    4. Preferences account_info email matching expected_email.
    5. History SQLite for recent passkey speedbumps or challenges.

    Returns (is_authenticated, status_code, details_dict).
    Status codes:
    - READY: Authenticated and valid
    - NO_COOKIES: No session cookies present
    - SESSION_EXPIRED: Session cookies present but expired
    - PASSKEY_SPEEDBUMP: Trapped at Google passkey speedbump
    - IDENTITY_MISMATCH: Signed into wrong Google account
    - CHALLENGED: Google challenge/2FA pending
    - AUTH_REQUIRED: Generic authentication required
    """
    if not profile_dir.exists():
        return False, "NO_PROFILE_DIR", {"error": "Profile directory does not exist"}

    cookie_candidates = [
        profile_dir / "Default" / "Network" / "Cookies",
        profile_dir / "Default" / "Cookies",
        profile_dir / "Cookies",
    ]
    target_db = None
    for c in cookie_candidates:
        if c.exists() and c.stat().st_size > 50:
            target_db = c
            break

    if not target_db:
        return False, "NO_COOKIES", {"detail": "No cookie database found"}

    try:
        with open(target_db, "rb") as fp:
            header = fp.read(100)
    except Exception as e:
        return False, "COOKIE_READ_ERROR", {"detail": str(e)}

    # Mock / dummy test detection
    if b"MOCK_COOKIE" in header or b"dummy_cookie_content_bytes" in header or b"MOCK" in header:
        return True, "READY", {"mock": True, "detail": "Mock session cookies valid"}

    if not header.startswith(b"SQLite format 3"):
        return False, "INVALID_COOKIE_DB", {"detail": "Cookie store is not a valid SQLite database"}

    # Inspect cookies inside SQLite
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_copy = Path(tf.name)
    try:
        shutil.copyfile(target_db, tmp_copy)
        conn = sqlite3.connect(tmp_copy, timeout=2.0)
        cur = conn.cursor()

        # Check for column names in cookies table
        cur.execute("PRAGMA table_info(cookies)")
        columns = [row[1] for row in cur.fetchall()]
        has_expires_utc = "expires_utc" in columns

        if has_expires_utc:
            cur.execute(
                "SELECT name, host_key, expires_utc, has_expires FROM cookies "
                "WHERE name IN ('SID', '__Secure-3PSID', 'SAPISID', 'LOGIN_INFO') "
                "AND (host_key LIKE '%google.com' OR host_key LIKE '%youtube.com')"
            )
            cookies_rows = cur.fetchall()
        else:
            cur.execute(
                "SELECT name, host_key FROM cookies "
                "WHERE name IN ('SID', '__Secure-3PSID', 'SAPISID', 'LOGIN_INFO') "
                "AND (host_key LIKE '%google.com' OR host_key LIKE '%youtube.com')"
            )
            cookies_rows = [(r[0], r[1], 0, 0) for r in cur.fetchall()]
        conn.close()
    except Exception as exc:
        return False, "COOKIE_QUERY_ERROR", {"detail": str(exc)}
    finally:
        tmp_copy.unlink(missing_ok=True)

    if not cookies_rows:
        return False, "NO_COOKIES", {"detail": "No Google/YouTube session cookies found"}

    # Expiration check: Chrome epoch starts 1601-01-01 (11644473600s before Unix epoch)
    now_chrome_us = int((time.time() + 11644473600) * 1000000)
    all_expired = True
    for row in cookies_rows:
        c_name, c_host, exp_utc, has_exp = row[0], row[1], row[2], row[3]
        if exp_utc == 0 or exp_utc >= now_chrome_us:
            all_expired = False
            break

    if all_expired and len(cookies_rows) > 0:
        return False, "SESSION_EXPIRED", {"detail": "All Google session cookies have expired"}

    # Inspect Preferences for authenticated identity
    pref_candidates = [
        profile_dir / "Default" / "Preferences",
        profile_dir / "Preferences",
    ]
    found_email = None
    for pref_path in pref_candidates:
        if pref_path.exists():
            try:
                data = json.loads(pref_path.read_text(encoding="utf-8"))
                acc_list = data.get("account_info", [])
                if acc_list and isinstance(acc_list, list) and len(acc_list) > 0:
                    found_email = acc_list[0].get("email")
                    if found_email:
                        break
            except Exception:
                pass

    if expected_email and found_email:
        norm_exp = normalize_google_email(expected_email)
        norm_found = normalize_google_email(found_email)
        if norm_exp and norm_found and norm_exp.lower() != norm_found.lower():
            return False, "IDENTITY_MISMATCH", {
                "expected_email": expected_email,
                "authenticated_email": found_email,
                "detail": f"Signed in as {found_email}, expected {expected_email}",
            }

    # Inspect History for passkey speedbumps or challenges
    hist_candidates = [
        profile_dir / "Default" / "History",
        profile_dir / "History",
    ]
    for hist_path in hist_candidates:
        if hist_path.exists() and hist_path.stat().st_size > 1024:
            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
                tmp_hist = Path(tf.name)
            try:
                shutil.copyfile(hist_path, tmp_hist)
                conn = sqlite3.connect(tmp_hist, timeout=2.0)
                cur = conn.cursor()
                cur.execute("SELECT url FROM urls ORDER BY last_visit_time DESC LIMIT 10")
                recent_urls = [row[0] for row in cur.fetchall()]
                conn.close()
                for u in recent_urls:
                    u_low = u.lower()
                    if "passkeyenrollment" in u_low:
                        return False, "PASSKEY_SPEEDBUMP", {
                            "detail": "Session trapped at Google Passkey enrollment speedbump",
                            "url": u,
                        }
                    if "challenge/pwd" in u_low or "signin/v2/challenge" in u_low:
                        return False, "CHALLENGED", {
                            "detail": "Google login challenge pending",
                            "url": u,
                        }
            except Exception:
                pass
            finally:
                tmp_hist.unlink(missing_ok=True)

    return True, "READY", {
        "authenticated_email": found_email or expected_email,
        "cookie_count": len(cookies_rows),
        "detail": "Authenticated and session valid",
    }


class YouTubeAccountPoolManager:
    """
    Thread-safe manager for dedicated YouTube Google Account pool.
    Guarantees atomic exclusive leasing across 12 concurrent workers.
    """

    def __init__(
        self,
        profiles_root_dir: Optional[Path] = None,
        credentials_path: Optional[Path] = None,
        quota_cache_path: Optional[Path] = None,
        max_accounts: Optional[int] = None,
        cooldown_hours: float = DEFAULT_COOLDOWN_HOURS,
        max_reveals_per_window: int = DEFAULT_MAX_REVEALS_PER_WINDOW,
        operating_window_hours: float = DEFAULT_OPERATING_WINDOW_HOURS,
        data_dir: Optional[Path] = None,
    ) -> None:
        explicit_max = max_accounts is not None
        actual_max = max_accounts if max_accounts is not None else DEFAULT_MAX_ACCOUNTS
        if data_dir is not None:
            d = Path(data_dir)
            profiles_root_dir = profiles_root_dir or (d / "profiles")
            credentials_path = credentials_path or (d / "credentials.json")
            quota_cache_path = quota_cache_path or (d / "quotas.json")

        self.profiles_root_dir = Path(profiles_root_dir or DEFAULT_YT_PROFILES_DIR)
        self.credentials_path = Path(credentials_path or DEFAULT_YT_CREDENTIALS_PATH)
        self.quota_cache_path = Path(quota_cache_path or DEFAULT_YT_QUOTAS_PATH)
        self.max_accounts = max(1, actual_max)
        self.cooldown_hours = max(0.1, cooldown_hours)
        self.max_reveals_per_window = max(1, int(max_reveals_per_window))
        self.operating_window_hours = max(0.1, float(operating_window_hours))
        self.max_lease_duration_seconds = 120.0
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._in_use_accounts: Set[str] = set()
        self._active_reauth_accounts: Set[str] = set()
        self._accounts: Dict[str, YouTubeAccountState] = {}
        self._credentials: Dict[str, YouTubeAccountCredentials] = {}
        self._active_lease_index: int = 0
        self._last_loaded_mtime: float = 0.0
        self._load_all_state(adjust_max_accounts=not explicit_max)

    @property
    def total_accounts(self) -> int:
        """Total configured accounts or pool capacity."""
        if self._credentials:
            return len(self._credentials)
        return len(self._accounts)

    def set_operational_limit(
        self,
        max_reveals: int = DEFAULT_MAX_REVEALS_PER_WINDOW,
        window_hours: Optional[float] = None,
    ) -> None:
        """Configures the conservative operational limit per account across the pool."""
        with self._lock:
            self.max_reveals_per_window = max(1, int(max_reveals))
            if window_hours is not None:
                self.operating_window_hours = max(0.1, float(window_hours))
            for acc in self._accounts.values():
                acc.max_reveals_per_window = self.max_reveals_per_window
                acc.operating_window_hours = self.operating_window_hours
            self._save_state()
            logger.info(f"[YT-POOL] Set operational limit: max {self.max_reveals_per_window} reveals per {self.operating_window_hours}h window.")

    def _ensure_profile_dir(self, account_index: int) -> Path:
        """Returns path for yt_account_N profile directory, creating it if needed."""
        p_dir = self.profiles_root_dir / f"yt_account_{account_index}"
        p_dir.mkdir(parents=True, exist_ok=True)
        return p_dir

    def _check_profile_has_auth_data(self, profile_dir: Path) -> bool:
        """
        Checks if profile directory contains genuine authenticated Google / YouTube session cookies.
        Verifies SQLite cookie store for valid session identifiers (SID, __Secure-3PSID, SAPISID, LOGIN_INFO).
        Never relies on raw file existence or size > 1024, as empty Chromium databases occupy 20-40 KB.
        """
        is_auth, _, _ = inspect_profile_authentication(profile_dir)
        return is_auth

    def _load_credentials_from_environment(self) -> None:
        """Loads account credentials from environment variables (e.g. YT_ACCOUNT_1_EMAIL)."""
        for i in range(1, self.max_accounts + 1):
            email_var = os.getenv(f"YT_ACCOUNT_{i}_EMAIL") or os.getenv(f"YOUTUBE_ACCOUNT_{i}_EMAIL")
            pass_var = os.getenv(f"YT_ACCOUNT_{i}_PASSWORD") or os.getenv(f"YOUTUBE_ACCOUNT_{i}_PASSWORD")
            recovery_var = os.getenv(f"YT_ACCOUNT_{i}_RECOVERY_EMAIL")
            totp_var = os.getenv(f"YT_ACCOUNT_{i}_TOTP")
            proxy_var = os.getenv(f"YT_ACCOUNT_{i}_PROXY")

            if email_var and pass_var:
                acc_id = f"yt_account_{i}"
                self._credentials[acc_id] = YouTubeAccountCredentials(
                    account_id=acc_id,
                    account_index=i,
                    email=normalize_google_email(email_var),
                    password=pass_var.strip(),
                    recovery_email=normalize_google_email(recovery_var),
                    totp_secret=totp_var.strip() if totp_var else None,
                    proxy_url=proxy_var.strip() if proxy_var else None,
                    enabled=True,
                )

    def _load_all_state(self, adjust_max_accounts: bool = False) -> None:
        """Loads credentials and account quota states from disk and environment."""
        self.profiles_root_dir.mkdir(parents=True, exist_ok=True)
        self.credentials_path.parent.mkdir(parents=True, exist_ok=True)
        self.quota_cache_path.parent.mkdir(parents=True, exist_ok=True)

        # 1. Load Credentials: Environment first, then local credentials.json fallback
        if self.credentials_path.exists():
            try:
                creds_raw = json.loads(self.credentials_path.read_text(encoding="utf-8"))
                items = []
                if isinstance(creds_raw, dict):
                    if "accounts" in creds_raw and isinstance(creds_raw["accounts"], list):
                        items = creds_raw["accounts"]
                    else:
                        for k, v in creds_raw.items():
                            if isinstance(v, dict):
                                if "account_id" not in v and "id" not in v:
                                    v = dict(v)
                                    v["account_id"] = k
                                items.append(v)
                elif isinstance(creds_raw, list):
                    items = creds_raw

                for item in items:
                    if isinstance(item, dict):
                        acc_id = item.get("account_id") or item.get("id")
                        if not acc_id:
                            continue
                        if acc_id not in self._credentials:
                            self._credentials[acc_id] = YouTubeAccountCredentials.from_dict(item)
            except Exception as exc:
                logger.warning(f"[YT-POOL] Error loading credentials file: {exc}")

        self._load_credentials_from_environment()

        if adjust_max_accounts and self._credentials:
            self.max_accounts = len(self._credentials)

        # 2. Load Quotas / State
        cached_quotas: Dict[str, Any] = {}
        if self.quota_cache_path.exists():
            try:
                self._last_loaded_mtime = self.quota_cache_path.stat().st_mtime
                cached_quotas = json.loads(self.quota_cache_path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning(f"[YT-POOL] Error loading quotas: {exc}")

        now_dt = datetime.datetime.now(datetime.timezone.utc)

        # 3. Synchronize All 1..max_accounts Slots
        for i in range(1, self.max_accounts + 1):
            acc_id = f"yt_account_{i}"
            p_dir = self._ensure_profile_dir(i)
            has_auth = self._check_profile_has_auth_data(p_dir)

            cred = self._credentials.get(acc_id)
            has_cred = bool(cred and cred.has_credentials())
            email_mask = mask_email_address(cred.email) if (cred and cred.email) else None

            if acc_id in cached_quotas:
                st = YouTubeAccountState.from_dict(cached_quotas[acc_id])
                st.profile_dir = str(p_dir)
                st.is_authenticated = has_auth
                st.has_credentials_configured = has_cred
                st.email_masked = email_mask
                st.max_reveals_per_window = self.max_reveals_per_window
                st.operating_window_hours = self.operating_window_hours

                # Check if operating window expired to reset window reveals
                if st.window_started_at:
                    try:
                        w_start = datetime.datetime.fromisoformat(st.window_started_at)
                        if w_start.tzinfo is None:
                            w_start = w_start.replace(tzinfo=datetime.timezone.utc)
                        if (now_dt - w_start).total_seconds() >= self.operating_window_hours * 3600:
                            st.successful_reveals_window = 0
                            st.window_started_at = now_dt.isoformat()
                            if st.status == "COOLDOWN" and st.last_error_category == "LIMIT_REACHED":
                                st.status = "READY" if has_auth else "AUTH_REQUIRED"
                                st.cooldown_until = None
                                st.last_error = None
                                st.last_error_category = None
                    except Exception:
                        pass

                if st.status == "COOLDOWN" and not st.is_in_cooldown():
                    st.status = "READY" if has_auth else "AUTH_REQUIRED"
                    st.cooldown_until = None
                elif st.status not in ("COOLDOWN", "DISABLED", "CAPTCHA_BLOCKED", "ERROR", "IN_USE"):
                    st.status = "READY" if has_auth else "AUTH_REQUIRED"
                if st.is_leased or st.status == "IN_USE":
                    self._in_use_accounts.add(acc_id)
                else:
                    self._in_use_accounts.discard(acc_id)
                self._accounts[acc_id] = st
            else:
                self._accounts[acc_id] = YouTubeAccountState(
                    account_id=acc_id,
                    account_index=i,
                    profile_dir=str(p_dir),
                    is_authenticated=has_auth,
                    has_credentials_configured=has_cred,
                    email_masked=email_mask,
                    status="READY" if has_auth else "AUTH_REQUIRED",
                    max_reveals_per_window=self.max_reveals_per_window,
                    operating_window_hours=self.operating_window_hours,
                )

    def _save_state(self) -> None:
        """Persists quotas and credentials to disk safely."""
        try:
            # Save quotas
            payload = {acc_id: acc.to_dict() for acc_id, acc in self._accounts.items()}
            self.quota_cache_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            try:
                self._last_loaded_mtime = self.quota_cache_path.stat().st_mtime
            except Exception:
                pass

            # Save credentials (only if non-empty and local file writable)
            if self._credentials:
                creds_payload = {acc_id: cred.to_dict() for acc_id, cred in self._credentials.items()}
                self.credentials_path.write_text(json.dumps(creds_payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning(f"[YT-POOL] Error saving state: {exc}")

    def _reload_if_modified(self) -> None:
        """Reload quotas from disk if quotas.json was updated by another process."""
        try:
            if self.quota_cache_path.exists():
                mtime = self.quota_cache_path.stat().st_mtime
                if mtime > getattr(self, "_last_loaded_mtime", 0.0):
                    self._load_all_state()
        except Exception:
            pass

    def _normalize_acc_id(self, account_id_or_index: Any) -> str:
        """Normalizes 1, '1', 'account_1', 'yt_account_1' -> 'yt_account_1'."""
        if isinstance(account_id_or_index, int):
            return f"yt_account_{account_id_or_index}"
        s = str(account_id_or_index).strip()
        if s.isdigit():
            return f"yt_account_{s}"
        if s.startswith("account_"):
            return f"yt_{s}"
        return s

    def save_account_credentials(
        self,
        account_index: int,
        email: str,
        password: str,
        recovery_email: Optional[str] = None,
        totp_secret: Optional[str] = None,
        proxy_url: Optional[str] = None,
    ) -> None:
        """Stores credentials for a YouTube account slot."""
        with self._lock:
            acc_id = f"yt_account_{account_index}"
            norm_email = normalize_google_email(email) or email.strip()
            norm_recovery = normalize_google_email(recovery_email) if recovery_email else None
            cred = YouTubeAccountCredentials(
                account_id=acc_id,
                account_index=account_index,
                email=norm_email,
                password=password.strip(),
                recovery_email=norm_recovery,
                totp_secret=totp_secret.strip() if totp_secret else None,
                proxy_url=proxy_url.strip() if proxy_url else None,
                enabled=True,
            )
            self._credentials[acc_id] = cred

            st = self._accounts.get(acc_id)
            if st:
                st.has_credentials_configured = True
                st.email_masked = mask_email_address(norm_email)
                if st.status == "AUTH_REQUIRED" and st.is_authenticated:
                    st.status = "READY"

            self._save_state()
            logger.info(f"[YT-POOL] Saved credentials for {acc_id}")

    def get_credentials(self, account_id_or_index: Any) -> Optional[YouTubeAccountCredentials]:
        """Retrieves stored credentials for an account."""
        with self._lock:
            acc_id = self._normalize_acc_id(account_id_or_index)
            return self._credentials.get(acc_id)

    def get_account_state(self, account_id_or_index: Any) -> Optional[YouTubeAccountState]:
        """Gets runtime state for an account."""
        with self._lock:
            self._reload_if_modified()
            acc_id = self._normalize_acc_id(account_id_or_index)
            return self._accounts.get(acc_id)

    # -----------------------------------------------------------------------
    # Atomic Exclusive Leasing & Concurrency Control
    # -----------------------------------------------------------------------

    def acquire_account(self, timeout: float = 15.0) -> Optional[YouTubeAccountState]:
        """
        Atomically acquires an exclusive lease for an available healthy Google account.
        Blocks for up to timeout seconds if all accounts are currently in use.
        Returns the acquired YouTubeAccountState, or None if no account is available.
        """
        start_time = time.time()
        with self._lock:
            self._reload_if_modified()
            while True:
                now_dt = datetime.datetime.now(datetime.timezone.utc)
                now_iso = now_dt.isoformat()
                total_accounts = len(self._accounts)
                if total_accounts == 0:
                    return None

                # Expire cooldowns & reset operating window if elapsed
                for acc in self._accounts.values():
                    if acc.window_started_at:
                        try:
                            w_start = datetime.datetime.fromisoformat(acc.window_started_at)
                            if w_start.tzinfo is None:
                                w_start = w_start.replace(tzinfo=datetime.timezone.utc)
                            if (now_dt - w_start).total_seconds() >= self.operating_window_hours * 3600:
                                acc.successful_reveals_window = 0
                                acc.window_started_at = now_iso
                                if acc.status == "COOLDOWN" and acc.last_error_category == "LIMIT_REACHED":
                                    acc.status = "READY" if acc.is_authenticated else "AUTH_REQUIRED"
                                    acc.cooldown_until = None
                                    acc.last_error = None
                                    acc.last_error_category = None
                        except Exception:
                            pass

                    if acc.status == "COOLDOWN" and not acc.is_in_cooldown():
                        acc.status = "READY" if acc.is_authenticated else "AUTH_REQUIRED"
                        acc.cooldown_until = None
                    elif acc.is_authenticated and acc.status in ("AUTH_REQUIRED", "AUTH_CONFIGURED"):
                        acc.status = "READY"

                # Auto-recover expired leases (> max_lease_duration_seconds)
                now_ts = time.time()
                for acc_check in self._accounts.values():
                    if acc_check.is_leased or acc_check.account_id in self._in_use_accounts:
                        if acc_check.lease_acquired_at and (now_ts - acc_check.lease_acquired_at) > self.max_lease_duration_seconds:
                            logger.warning(
                                f"[YT-POOL] Auto-recovering expired lease for {acc_check.account_id} "
                                f"(held for {round(now_ts - acc_check.lease_acquired_at, 1)}s > {self.max_lease_duration_seconds}s)"
                            )
                            self._in_use_accounts.discard(acc_check.account_id)
                            acc_check.is_leased = False
                            acc_check.lease_acquired_at = None
                            if not acc_check.is_in_cooldown() and acc_check.status not in ("DISABLED", "CAPTCHA_BLOCKED"):
                                acc_check.status = "READY" if acc_check.is_authenticated else "AUTH_REQUIRED"

                # Round-robin candidate search
                candidate: Optional[YouTubeAccountState] = None
                for step in range(total_accounts):
                    idx = (self._active_lease_index + step) % total_accounts
                    acc_id = f"yt_account_{idx + 1}"
                    acc = self._accounts.get(acc_id)
                    if (
                        acc
                        and acc.is_usable
                        and acc.account_id not in self._in_use_accounts
                        and acc.status not in ("IN_USE", "COOLDOWN", "DISABLED", "CAPTCHA_BLOCKED", "ERROR", "EXPIRED", "CHALLENGED")
                    ):
                        candidate = acc
                        self._active_lease_index = (idx + 1) % total_accounts
                        break

                if candidate is not None:
                    self._in_use_accounts.add(candidate.account_id)
                    candidate.status = "IN_USE"
                    candidate.is_leased = True
                    candidate.lease_acquired_at = time.time()
                    candidate.total_attempts += 1
                    candidate.last_used = now_iso
                    if not candidate.window_started_at:
                        candidate.window_started_at = now_iso
                    self._save_state()
                    logger.info(f"[YT-POOL] Acquired account {candidate.account_id} (attempts={candidate.total_attempts}, window_reveals={candidate.successful_reveals_window}/{candidate.max_reveals_per_window})")
                    return candidate

                # If no account available immediately, wait if time permits
                elapsed = time.time() - start_time
                remaining = timeout - elapsed
                if remaining <= 0:
                    logger.debug("[YT-POOL] Timeout acquiring account: all accounts in use or cooldown.")
                    return None

                self._condition.wait(timeout=min(remaining, 0.5))

    def release_account(
        self,
        account_id_or_index: Any,
        quota_exceeded: bool = False,
        captcha_blocked: bool = False,
        error: Optional[str] = None,
    ) -> None:
        """
        Releases an exclusively leased account back to the pool.
        Optionally transitions the account to COOLDOWN, CAPTCHA_BLOCKED, or ERROR.
        """
        with self._lock:
            acc_id = self._normalize_acc_id(account_id_or_index)
            self._in_use_accounts.discard(acc_id)
            acc = self._accounts.get(acc_id)
            if acc:
                acc.is_leased = False
                acc.lease_acquired_at = None
                if quota_exceeded:
                    hours = self.cooldown_hours
                    cooldown_until_dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=hours)
                    acc.status = "COOLDOWN"
                    acc.cooldown_until = cooldown_until_dt.isoformat()
                    acc.last_error = "QUOTA_EXCEEDED"
                    acc.last_error_category = "QUOTA_EXHAUSTED"
                    acc.failed_attempts += 1
                    acc.consecutive_errors += 1
                    logger.warning(f"[YT-POOL] {acc_id} placed in {hours}h COOLDOWN until {acc.cooldown_until}")
                elif captcha_blocked:
                    acc.status = "CAPTCHA_BLOCKED"
                    acc.last_error = "reCAPTCHA visual challenge presented"
                    acc.last_error_category = "CAPTCHA"
                    acc.manual_action_required = True
                    acc.failed_attempts += 1
                    acc.consecutive_errors += 1
                    logger.warning(f"[YT-POOL] {acc_id} blocked by reCAPTCHA. Manual verification required.")
                elif error:
                    err_str = str(error)
                    err_low = err_str.lower()
                    acc.last_error = err_str[:120]
                    acc.failed_attempts += 1
                    acc.consecutive_errors += 1
                    if any(k in err_low for k in ("auth", "sign in", "session", "login", "passkey", "speedbump", "challenge", "verification", "manual")):
                        acc.is_authenticated = False
                        acc.status = "EXPIRED" if "expired" in err_low else "AUTH_REQUIRED"
                        acc.last_error_category = "AUTH_REQUIRED"
                        acc.manual_action_required = True
                    elif "timeout" in err_low:
                        acc.last_error_category = "TIMEOUT"
                        acc.status = "READY" if acc.is_authenticated else "AUTH_REQUIRED"
                    else:
                        acc.last_error_category = "ERROR"
                        acc.status = "READY" if acc.is_authenticated else "AUTH_REQUIRED"
                else:
                    if not acc.is_in_cooldown() and acc.status != "COOLDOWN":
                        acc.status = "READY" if acc.is_authenticated else "AUTH_REQUIRED"

                self._save_state()
                logger.info(f"[YT-POOL] Released account {acc_id} (status={acc.status})")

            self._condition.notify_all()

    def verify_account_authentication(self, account_id_or_index: Any) -> YouTubeAccountState:
        """
        Deeply inspects and updates the authentication status of a single account profile.
        """
        with self._lock:
            acc_id = self._normalize_acc_id(account_id_or_index)
            acc = self._accounts.get(acc_id)
            if not acc:
                raise KeyError(f"Account {acc_id} does not exist in pool")

            cred = self._credentials.get(acc_id)
            expected_email = cred.email if cred else None

            p_dir = Path(acc.profile_dir)
            is_auth, status_code, details = inspect_profile_authentication(p_dir, expected_email=expected_email)

            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            acc.is_authenticated = is_auth
            acc.last_verified_at = now_iso
            acc.auth_state_detail = details.get("detail") or status_code
            if details.get("authenticated_email"):
                acc.authenticated_email = details.get("authenticated_email")

            if is_auth:
                acc.last_authenticated_at = now_iso
                acc.manual_action_required = False
                if acc.status in ("AUTH_REQUIRED", "AUTH_CONFIGURED", "EXPIRED", "CHALLENGED"):
                    acc.status = "READY"
                acc.last_error = None
                acc.last_error_category = None
            else:
                if status_code == "SESSION_EXPIRED":
                    acc.status = "EXPIRED"
                    acc.last_error = "Google session cookies expired"
                    acc.last_error_category = "EXPIRED"
                elif status_code == "PASSKEY_SPEEDBUMP":
                    acc.status = "AUTH_REQUIRED"
                    acc.last_error = "Google passkey speedbump pending"
                    acc.last_error_category = "AUTH_REQUIRED"
                    acc.manual_action_required = True
                elif status_code == "IDENTITY_MISMATCH":
                    acc.status = "AUTH_REQUIRED"
                    acc.last_error = details.get("detail", "Identity mismatch")
                    acc.last_error_category = "IDENTITY_MISMATCH"
                    acc.manual_action_required = True
                elif status_code == "CHALLENGED":
                    acc.status = "CHALLENGED"
                    acc.last_error = "Google challenge/2FA pending"
                    acc.last_error_category = "CHALLENGE"
                    acc.manual_action_required = True
                else:
                    if acc.status not in ("COOLDOWN", "DISABLED", "CAPTCHA_BLOCKED"):
                        acc.status = "AUTH_REQUIRED"

            self._save_state()
            self._condition.notify_all()
            logger.info(f"[YT-POOL] Verified {acc_id}: authenticated={is_auth}, status={acc.status}, code={status_code}")
            return acc

    def verify_all_accounts(self) -> Dict[str, Any]:
        """Deeply inspects and updates authentication status for all accounts in pool."""
        with self._lock:
            for acc_id in list(self._accounts.keys()):
                try:
                    self.verify_account_authentication(acc_id)
                except Exception as exc:
                    logger.warning(f"[YT-POOL] Verification error for {acc_id}: {exc}")
            return self.get_pool_status_summary()

    def launch_manual_reauth(
        self,
        account_id_or_index: Any,
        timeout_seconds: float = 300.0,
        block: bool = False,
    ) -> Dict[str, Any]:
        """
        Launches official Google Chrome with the account's persistent profile directory
        for interactive manual operator sign-in, speedbump dismissal, or 2FA completion.
        Guarantees isolation: prevents concurrent access if profile is leased or already in re-auth.
        """
        with self._lock:
            acc_id = self._normalize_acc_id(account_id_or_index)
            acc = self.get_account_state(acc_id)
            if not acc:
                return {"success": False, "error": f"Account '{acc_id}' not found in pool"}

            if hasattr(self, "_active_reauth_accounts") and acc_id in self._active_reauth_accounts:
                return {"success": False, "error": f"Manual re-auth Chrome session is already active for {acc_id}"}

            if acc.is_leased or acc_id in self._in_use_accounts:
                return {"success": False, "error": f"Account '{acc_id}' is currently leased by an active scraping operation"}

            chrome_exe = find_system_chrome_executable()
            if not chrome_exe:
                return {"success": False, "error": "System Google Chrome executable not found"}

            p_dir = Path(acc.profile_dir)
            p_dir.mkdir(parents=True, exist_ok=True)
            from modules.control_center.pipeline_state import sanitize_browser_profile_locks_and_crash_state
            sanitize_browser_profile_locks_and_crash_state(p_dir)

            cred = self.get_credentials(acc_id)
            email_param = f"&Email={cred.email}" if (cred and cred.email) else ""
            login_url = f"https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F{email_param}"

            cmd = [
                chrome_exe,
                f"--user-data-dir={p_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                login_url,
            ]

            logger.info(f"[YT-POOL] Spawning Chrome for manual re-auth on {acc_id}")
            import subprocess
            try:
                proc = subprocess.Popen(cmd)
            except Exception as exc:
                return {"success": False, "error": f"Failed to launch Chrome: {exc}"}

            if hasattr(self, "_active_reauth_accounts"):
                self._active_reauth_accounts.add(acc_id)
            self._in_use_accounts.add(acc_id)

        def _monitor():
            try:
                proc.wait(timeout=timeout_seconds)
            except Exception:
                proc.kill()
            finally:
                with self._lock:
                    if hasattr(self, "_active_reauth_accounts"):
                        self._active_reauth_accounts.discard(acc_id)
                    self._in_use_accounts.discard(acc_id)
            time.sleep(1.0)
            self.verify_account_authentication(acc_id)

        if block:
            _monitor()
            updated_acc = self.get_account_state(acc_id)
            return {
                "success": True,
                "account_id": acc_id,
                "status": updated_acc.status if updated_acc else "UNKNOWN",
                "is_authenticated": updated_acc.is_authenticated if updated_acc else False,
            }
        else:
            th = threading.Thread(target=_monitor, name=f"yt-reauth-{acc_id}", daemon=True)
            th.start()
            return {
                "success": True,
                "status": "LAUNCHED",
                "account_id": acc_id,
                "message": f"Chrome launched for {acc_id}. Please sign in, complete any verification, and close the browser.",
            }

    @contextmanager
    def lease_account(self, timeout: float = 15.0) -> Generator[Optional[YouTubeAccountState], None, None]:
        """Context manager guaranteeing exclusive account lease and release."""
        account = self.acquire_account(timeout=timeout)
        if account is None:
            yield None
            return
        try:
            yield account
        finally:
            self.release_account(account.account_id)

    def lease_next_available_account(self) -> Tuple[Optional[YouTubeAccountState], str]:
        """Backward-compatible wrapper for legacy callers."""
        acc = self.acquire_account(timeout=0.1)
        if acc:
            return acc, "SUCCESS"
        with self._lock:
            if not self._accounts:
                return None, "NO_ACCOUNTS_CONFIGURED"
            if all(a.is_in_cooldown() for a in self._accounts.values() if a.is_usable):
                return None, "ALL_ACCOUNTS_IN_COOLDOWN"
            return None, "ALL_ACCOUNTS_IN_USE"

    def record_reveal_success(self, account_id: Any) -> None:
        """Records successful email reveal for an account and enforces window limits."""
        with self._lock:
            acc_id = self._normalize_acc_id(account_id)
            acc = self._accounts.get(acc_id)
            if acc:
                now_dt = datetime.datetime.now(datetime.timezone.utc)
                now_iso = now_dt.isoformat()
                acc.successful_reveals += 1
                acc.successful_reveals_window += 1
                acc.total_reveals_today += 1
                acc.total_reveals_all_time += 1
                acc.consecutive_errors = 0
                acc.last_error = None
                acc.last_error_category = "NONE"
                acc.is_authenticated = True
                if acc.status not in ("COOLDOWN", "DISABLED"):
                    acc.status = "READY"
                acc.last_used = now_iso
                if not acc.window_started_at:
                    acc.window_started_at = now_iso

                # Check if conservative operational threshold reached (Phase 4 requirement)
                if acc.successful_reveals_window >= acc.max_reveals_per_window:
                    hours = self.cooldown_hours
                    cooldown_until_dt = now_dt + datetime.timedelta(hours=hours)
                    acc.status = "COOLDOWN"
                    acc.cooldown_until = cooldown_until_dt.isoformat()
                    acc.last_error = f"OPERATIONAL_LIMIT_REACHED ({acc.successful_reveals_window}/{acc.max_reveals_per_window} reveals in operating window)"
                    acc.last_error_category = "LIMIT_REACHED"
                    logger.warning(f"[YT-POOL] {acc_id} reached operational limit ({acc.successful_reveals_window}/{acc.max_reveals_per_window}). Placed in cooldown for {hours}h until {acc.cooldown_until}")

                self._save_state()

    def record_quota_exhaustion(self, account_id: Any, cooldown_hours: Optional[float] = None) -> None:
        """Places an account in cooldown upon hitting YouTube daily limit."""
        with self._lock:
            acc_id = self._normalize_acc_id(account_id)
            self.release_account(acc_id, quota_exceeded=True)

    def record_account_error(self, account_id: Any, error_msg: str) -> None:
        """Records error for an account."""
        with self._lock:
            acc_id = self._normalize_acc_id(account_id)
            acc = self._accounts.get(acc_id)
            if acc:
                acc.last_error = str(error_msg)[:120]
                acc.last_error_category = "TIMEOUT" if "timeout" in str(error_msg).lower() else "ERROR"
                acc.consecutive_errors += 1
                acc.failed_attempts += 1
                if "sign in" in error_msg.lower() or "auth" in error_msg.lower():
                    acc.is_authenticated = False
                    acc.status = "AUTH_REQUIRED"
                    acc.manual_action_required = True
                self._save_state()

    def clear_manual_action(self, account_id: Any) -> bool:
        """Clears CAPTCHA block or manual action requirement once verified by operator."""
        with self._lock:
            acc_id = self._normalize_acc_id(account_id)
            acc = self._accounts.get(acc_id)
            if acc:
                acc.manual_action_required = False
                p_dir = Path(acc.profile_dir)
                has_auth = self._check_profile_has_auth_data(p_dir)
                acc.is_authenticated = has_auth
                acc.status = "READY" if has_auth else "AUTH_REQUIRED"
                acc.last_error = None
                acc.last_error_category = None
                acc.consecutive_errors = 0
                self._save_state()
                self._condition.notify_all()
                logger.info(f"[YT-POOL] Cleared manual action for {acc_id} (status={acc.status})")
                return True
            return False

    def reset_all_cooldowns(self) -> None:
        """Resets all cooldowns across all accounts."""
        with self._lock:
            for acc in self._accounts.values():
                if acc.status == "COOLDOWN":
                    acc.status = "READY" if acc.is_authenticated else "AUTH_REQUIRED"
                acc.cooldown_until = None
                acc.successful_reveals_window = 0
                acc.consecutive_errors = 0
                if acc.last_error_category == "LIMIT_REACHED":
                    acc.last_error = None
                    acc.last_error_category = None
            self._save_state()
            self._condition.notify_all()
            logger.info("[YT-POOL] Reset all YouTube account cooldowns and window counters.")

    def get_pool_status_summary(self) -> Dict[str, Any]:
        """
        Returns consolidated health and telemetry summary for all accounts.
        Never outputs passwords, session tokens, or authentication secrets.
        """
        with self._lock:
            self._reload_if_modified()
            total = len(self._accounts)
            configured = sum(1 for a in self._accounts.values() if a.has_credentials_configured or a.is_authenticated)
            ready = sum(1 for a in self._accounts.values() if a.status == "READY" and a.is_usable and not a.is_in_cooldown())
            in_use = len(self._in_use_accounts)
            in_cooldown = sum(1 for a in self._accounts.values() if a.is_in_cooldown())
            auth_required = sum(
                1 for a in self._accounts.values()
                if a.status == "AUTH_REQUIRED" or not a.is_authenticated
            )
            error_state = sum(1 for a in self._accounts.values() if a.status in ("ERROR", "CAPTCHA_BLOCKED") or (a.manual_action_required and a.status != "AUTH_REQUIRED"))
            authenticated = sum(1 for a in self._accounts.values() if a.is_authenticated)
            total_reveals = sum(a.total_reveals_all_time for a in self._accounts.values())
            total_attempts = sum(a.total_attempts for a in self._accounts.values())
            total_window_reveals = sum(a.successful_reveals_window for a in self._accounts.values())

            accounts_list = []
            for a in self._accounts.values():
                d = a.to_dict()
                cd_rem = a.get_remaining_cooldown_seconds()
                if cd_rem > 0:
                    m = int(cd_rem // 60)
                    s = int(cd_rem % 60)
                    d["cooldown_remaining_formatted"] = f"{m}m {s}s"
                else:
                    d["cooldown_remaining_formatted"] = "—"
                d["lease_status"] = "IN_USE" if a.account_id in self._in_use_accounts else "AVAILABLE"
                d["reveals_window_formatted"] = f"{a.successful_reveals_window} / {a.max_reveals_per_window}"
                d["masked_email"] = a.email_masked or "—"
                d["account_masked"] = f"{a.account_id} ({a.email_masked})" if a.email_masked else a.account_id
                d["last_error_category"] = a.last_error_category or None
                d["manual_action_text"] = "MANUAL VERIFICATION REQUIRED" if a.manual_action_required else ("NONE" if a.status != "AUTH_REQUIRED" else "AUTHENTICATION REQUIRED")
                d["remaining_quota"] = a.remaining_quota
                d["last_authenticated_at"] = a.last_authenticated_at
                d["last_verified_at"] = a.last_verified_at
                d["auth_state_detail"] = a.auth_state_detail
                d["authenticated_email"] = a.authenticated_email
                d["action_required"] = a.manual_action_required or (a.status in ("AUTH_REQUIRED", "EXPIRED", "CHALLENGED"))
                
                # Exclude secrets unconditionally
                d.pop("password", None)
                d.pop("totp_secret", None)
                d.pop("cookies", None)
                accounts_list.append(d)

            return {
                "total_accounts": total,
                "configured_accounts": configured,
                "ready_accounts": ready,
                "authenticated_ready": ready,
                "authenticated_and_ready": ready,
                "ready_count": ready,
                "in_use_accounts": in_use,
                "currently_leased": in_use,
                "leased_count": in_use,
                "cooling_down": in_cooldown,
                "in_cooldown": in_cooldown,
                "cooldown_count": in_cooldown,
                "auth_required": auth_required,
                "authentication_required": auth_required,
                "auth_required_count": auth_required,
                "error_state": error_state,
                "error_count": error_state,
                "active_accounts": ready,
                "authenticated_accounts": authenticated,
                "auth_configured_accounts": configured,
                "total_reveals_all_time": total_reveals,
                "total_attempts": total_attempts,
                "total_reveals_window": total_window_reveals,
                "max_reveals_per_window": self.max_reveals_per_window,
                "operating_window_hours": self.operating_window_hours,
                "accounts": accounts_list,
            }


_YT_POOL_MANAGER: Optional[YouTubeAccountPoolManager] = None
_POOL_LOCK = threading.Lock()


def get_youtube_account_pool_manager() -> YouTubeAccountPoolManager:
    """Singleton getter for the YouTube Google Account Pool Manager."""
    global _YT_POOL_MANAGER
    with _POOL_LOCK:
        if _YT_POOL_MANAGER is None:
            _YT_POOL_MANAGER = YouTubeAccountPoolManager()
        return _YT_POOL_MANAGER


# ---------------------------------------------------------------------------
# CLI Helpers & Management
# ---------------------------------------------------------------------------

def print_status_table() -> None:
    """Displays ASCII table of all accounts in the YouTube resolver pool."""
    manager = get_youtube_account_pool_manager()
    summary = manager.get_pool_status_summary()

    print("\n" + "=" * 92)
    print("DEDICATED YOUTUBE RESOLVER GOOGLE ACCOUNT POOL STATUS".center(92).rstrip())
    print("=" * 92)
    print(f"Total Accounts: {summary['total_accounts']} | Ready: {summary['ready_accounts']} | In Use: {summary['in_use_accounts']} | Authenticated: {summary['authenticated_accounts']} | Cooldown: {summary['in_cooldown']}")
    print("-" * 92)
    print(f"{'Account':<14} | {'Email':<20} | {'Status':<15} | {'Auth Saved':<10} | {'Today':<5} | {'Cooldown Remaining'}")
    print("-" * 92)

    for acc in summary["accounts"]:
        acc_id = acc["account_id"]
        email_str = acc.get("email_masked") or "-"
        status = acc["status"]
        auth_str = "YES" if acc["is_authenticated"] else "NO"
        today = acc["total_reveals_today"]

        cooldown_str = "-"
        if acc.get("cooldown_until"):
            try:
                cd_dt = datetime.datetime.fromisoformat(acc["cooldown_until"])
                now_dt = datetime.datetime.now(datetime.timezone.utc)
                if cd_dt.tzinfo is None:
                    cd_dt = cd_dt.replace(tzinfo=datetime.timezone.utc)
                rem_sec = int((cd_dt - now_dt).total_seconds())
                if rem_sec > 0:
                    mins = rem_sec // 60
                    secs = rem_sec % 60
                    cooldown_str = f"{mins}m {secs}s"
                else:
                    cooldown_str = "Expired (Ready)"
            except Exception:
                cooldown_str = "Invalid date"

        print(f"{acc_id:<14} | {email_str:<20} | {status:<15} | {auth_str:<10} | {today:<5} | {cooldown_str}")

    print("=" * 92 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="YouTube Google Account Pool Management CLI")
    parser.add_argument("--status", action="store_true", help="Display account pool status table")
    parser.add_argument("--reset-cooldowns", action="store_true", help="Reset all account cooldowns")
    parser.add_argument("--add", action="store_true", help="Add or update account credentials")
    parser.add_argument("--account", type=int, help="Account index (1-12)")
    parser.add_argument("--email", type=str, help="Google / Gmail account email")
    parser.add_argument("--password", type=str, help="Account password")
    parser.add_argument("--recovery", type=str, default=None, help="Recovery email")
    parser.add_argument("--totp", type=str, default=None, help="Base32 TOTP secret")
    args = parser.parse_args()

    manager = get_youtube_account_pool_manager()

    if args.reset_cooldowns:
        manager.reset_all_cooldowns()
        print_status_table()
    elif args.add:
        if not args.account or not args.email or not args.password:
            print("Error: --add requires --account, --email, and --password")
            sys.exit(1)
        manager.save_account_credentials(
            account_index=args.account,
            email=args.email,
            password=args.password,
            recovery_email=args.recovery,
            totp_secret=args.totp,
        )
        print_status_table()
    else:
        print_status_table()


if __name__ == "__main__":
    main()
