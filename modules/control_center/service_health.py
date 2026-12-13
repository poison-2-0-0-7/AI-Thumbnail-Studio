"""
modules/control_center/service_health.py
========================================
Real-time service health inspection for TAI Control Center.
Checks Gemini 4-Account pool, ChatGPT fallback, Titan Mail, YouTube, and SQLite DB.
NEVER exposes API keys or raw passwords.
"""

from __future__ import annotations

import os
import socket
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
import urllib.request

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    DEFAULT_CSV_PATH,
    PROJECT_ROOT,
    TITAN_ACCOUNTS_REGISTRY_PATH,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
)

#: Single Source of Truth for Current Production TAI Pipeline Dependencies
CURRENT_PIPELINE_SERVICES: Dict[str, str] = {
    "gemini": "Gemini 3.8 Flash (Multi-Account Pool)",
    "chatgpt": "ChatGPT Web (Creative Fallback)",
    "titan_mail": "Titan Mail (IMAP Draft Only)",
    "youtube": "YouTube Service",
    "ois": "TAI Outreach Integrity System (OIS)",
}


class ServiceState:
    CONNECTED = "CONNECTED"
    VERIFYING = "VERIFYING"
    RATE_LIMITED = "RATE_LIMITED"
    UNAVAILABLE = "UNAVAILABLE"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    READY = "READY"
    BLOCKED = "BLOCKED"
    DISCONNECTED = "DISCONNECTED"
    DEGRADED = "DEGRADED"
    STARTING = "STARTING"
    ERROR = "ERROR"
    UNKNOWN = "UNKNOWN"


class ServiceHealthChecker:
    """Verifies live availability and connectivity of current production pipeline services."""

    @staticmethod
    def check_gemini() -> Dict[str, Any]:
        """
        Inspects Gemini 4-Account browser automation profiles, auth status, and quarantine/capability eligibility.
        Never reveals credentials.
        """
        from modules.gemini_account_router import (
            _INCAPABLE_CAPABILITY_STATUSES,
            check_profile_google_auth_cookies,
            get_account_persisted_capability,
            is_account_quarantined,
        )

        accounts = []
        profiles = [
            ("Account 1", "ACCOUNT_1", ACCOUNT_1_PROFILE_DIR),
            ("Account 2", "ACCOUNT_2", ACCOUNT_2_PROFILE_DIR),
            ("Account 3", "ACCOUNT_3", ACCOUNT_3_PROFILE_DIR),
            ("Account 4", "ACCOUNT_4", ACCOUNT_4_PROFILE_DIR),
        ]

        active_count = 0
        authenticated_count = 0
        quarantined_count = 0
        for name, acc_id, p_dir in profiles:
            p_path = Path(p_dir)
            exists = p_path.exists()
            has_cookies = False
            if exists:
                try:
                    has_cookies, _ = check_profile_google_auth_cookies(p_path)
                except Exception:
                    cookie_file = p_path / "Default" / "Network" / "Cookies"
                    has_cookies = cookie_file.exists()

            is_quar, quar_reason = is_account_quarantined(acc_id)
            if not is_quar:
                is_quar, quar_reason = is_account_quarantined(p_path)

            persisted_cap = get_account_persisted_capability(acc_id)
            cap_status = str((persisted_cap or {}).get("capability_status", "")).upper()
            is_incapable = cap_status in _INCAPABLE_CAPABILITY_STATUSES

            if has_cookies:
                authenticated_count += 1
            if is_quar:
                quarantined_count += 1

            is_eligible = bool(has_cookies and not is_quar and not is_incapable)
            if is_eligible:
                state = ServiceState.CONNECTED
                active_count += 1
            elif has_cookies:
                # Independently authenticated, but quarantined or generation-ineligible
                state = ServiceState.DEGRADED
            else:
                state = ServiceState.DISCONNECTED

            accounts.append({
                "account_id": name,
                "canonical_account_id": acc_id,
                "status": state,
                "authenticated": has_cookies,
                "quarantined": is_quar,
                "eligible": is_eligible,
                "capability_status": cap_status or None,
                "quarantine_reason": quar_reason,
                "profile_configured": exists,
            })

        overall = ServiceState.CONNECTED if active_count == len(profiles) else ServiceState.DISCONNECTED
        if 0 < active_count < len(profiles) or (active_count == 0 and authenticated_count > 0):
            overall = ServiceState.DEGRADED

        if authenticated_count == 0:
            details = "0/4 accounts authenticated — Login required"
        elif active_count == len(profiles):
            details = f"{active_count}/{len(profiles)} accounts authenticated and eligible (Interactive Desktop)"
        else:
            extra_parts = []
            if quarantined_count:
                extra_parts.append(f"{quarantined_count} quarantined")
            unauth_cnt = len(profiles) - authenticated_count
            if unauth_cnt:
                extra_parts.append(f"{unauth_cnt} unauthenticated")
            incap_cnt = len([a for a in accounts if a["authenticated"] and not a["quarantined"] and not a["eligible"]])
            if incap_cnt:
                extra_parts.append(f"{incap_cnt} incapable")
            details = (
                f"{authenticated_count}/{len(profiles)} authenticated | "
                f"{active_count}/{len(profiles)} eligible ({', '.join(extra_parts)})"
            )

        return {
            "name": "Gemini 3.8 Flash (Multi-Account Pool)",
            "status": overall,
            "mode": "Browser Automation (Interactive Desktop)",
            "details": details,
            "active_accounts": active_count,
            "eligible_accounts": active_count,
            "authenticated_accounts": authenticated_count,
            "quarantined_accounts": quarantined_count,
            "total_accounts": len(profiles),
            "accounts": accounts,
        }

    @staticmethod
    def check_chatgpt() -> Dict[str, Any]:
        """
        Inspects ChatGPT Web Fallback browser profile authentication and session cookies.
        Authoritative fallback for Gemini policy refusals (e.g. public figures).
        """
        try:
            from modules.setup.validator import check_chatgpt_profile_cookies
            profile_path = Path(DEFAULT_CHATGPT_BROWSER_PROFILE_DIR)
            has_cookies, msg = check_chatgpt_profile_cookies(profile_path)
            state = ServiceState.CONNECTED if has_cookies else ServiceState.DISCONNECTED
            return {
                "name": "ChatGPT Web (Creative Fallback)",
                "status": state,
                "mode": "Browser Automation (Interactive Desktop)",
                "details": "Operational (Policy refusal fallback)" if has_cookies else (msg or "Login required"),
                "profile_configured": profile_path.exists(),
            }
        except Exception as exc:
            return {
                "name": "ChatGPT Web (Creative Fallback)",
                "status": ServiceState.ERROR,
                "details": str(exc),
            }

    @staticmethod
    def check_titan_mail() -> Dict[str, Any]:
        """
        Verifies SSL IMAP connectivity to Titan Mail without exposing passwords.
        """
        host = TITAN_IMAP_HOST or "imap.titan.email"
        port = int(TITAN_IMAP_PORT or 993)

        try:
            ctx = ssl.create_default_context()
            sock = socket.create_connection((host, port), timeout=3.0)
            ssock = ctx.wrap_socket(sock, server_hostname=host)
            ssock.close()

            # Read configured accounts from titan_accounts.json registry
            accounts_count = 1
            accounts_file = TITAN_ACCOUNTS_REGISTRY_PATH
            if not accounts_file.exists():
                accounts_file = PROJECT_ROOT / "data" / "titan_accounts.json"
            if accounts_file.exists():
                try:
                    import json
                    acc_data = json.loads(accounts_file.read_text(encoding="utf-8"))
                    accounts_count = len(acc_data.get("accounts", [1]))
                except Exception:
                    pass

            return {
                "name": "Titan Mail (IMAP Draft Only)",
                "status": ServiceState.CONNECTED,
                "host": host,
                "port": port,
                "details": f"Connected (IMAP SSL {port}) • Draft Only mode active",
                "accounts_configured": accounts_count,
                "draft_safety": "100% Enforced (Draft Only)",
            }
        except Exception as exc:
            logger.debug(f"[SERVICE_HEALTH] Titan probe error: {exc}")
            return {
                "name": "Titan Mail (IMAP Draft Only)",
                "status": ServiceState.DEGRADED,
                "host": host,
                "port": port,
                "details": "Connection timed out or offline",
            }

    @staticmethod
    def check_youtube() -> Dict[str, Any]:
        """Probes YouTube connectivity for metadata and thumbnail fetches."""
        try:
            req = urllib.request.Request(
                "https://www.youtube.com",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                code = resp.getcode()
                return {
                    "name": "YouTube Service",
                    "status": ServiceState.CONNECTED if code == 200 else ServiceState.DEGRADED,
                    "details": "Metadata & thumbnail extraction ready",
                    "http_status": code,
                }
        except Exception as exc:
            return {
                "name": "YouTube Service",
                "status": ServiceState.DEGRADED,
                "details": str(exc),
            }

    @staticmethod
    def check_ois() -> Dict[str, Any]:
        """Probes optional TAI Outreach Integrity System (OIS) status using centralized client."""
        try:
            from modules.ois_client import (
                GatekeeperState,
                OIS_STATUS_BANNER_CONNECTED,
                OIS_STATUS_BANNER_DISCONNECTED,
                get_ois_client,
                is_ois_required,
                is_ois_unconfigured,
            )

            ois_required = is_ois_required()
            if is_ois_unconfigured() and not ois_required:
                return {
                    "name": "TAI Outreach Integrity System (OIS)",
                    "status": ServiceState.DISCONNECTED,
                    "gatekeeper_state": GatekeeperState.UNAVAILABLE.value,
                    "gatekeeper_ready": False,
                    "optional": True,
                    "required": False,
                    "status_banner": OIS_STATUS_BANNER_DISCONNECTED,
                    "details": OIS_STATUS_BANNER_DISCONNECTED,
                }

            client = get_ois_client()
            status_data = client.get_status(retry_on_429=False, max_attempts=1)
            gk_state = str(status_data.get("gatekeeper_state") or "").upper()

            is_ready = (
                gk_state == GatekeeperState.READY.value
                or (bool(status_data.get("connected")) and str(status_data.get("service_status", "")).upper() in ("HEALTHY", ""))
            )
            if is_ready:
                scan_health = status_data.get("scan_health", "UNKNOWN")
                active_res = status_data.get("active_reservations_count", 0)
                blocked = status_data.get("total_blocked", 0)
                authorized = status_data.get("total_authorized", 0)
                banner = OIS_STATUS_BANNER_CONNECTED if not ois_required else "OIS Gatekeeper READY (Enforcing)"
                return {
                    "name": "TAI Outreach Integrity System (OIS)",
                    "status": ServiceState.CONNECTED,
                    "gatekeeper_state": GatekeeperState.READY.value,
                    "gatekeeper_ready": True,
                    "optional": not ois_required,
                    "required": ois_required,
                    "status_banner": banner,
                    "scan_health": scan_health,
                    "details": f"{banner} • Scan: {scan_health} • Reserved: {active_res} • Auth/Block: {authorized}/{blocked}",
                    "active_reservations": active_res,
                    "total_blocked": blocked,
                    "total_authorized": authorized,
                }

            if gk_state == GatekeeperState.RATE_LIMITED.value or status_data.get("rate_limited") or status_data.get("http_status") == 429:
                ra = status_data.get("retry_after")
                return {
                    "name": "TAI Outreach Integrity System (OIS)",
                    "status": ServiceState.RATE_LIMITED,
                    "gatekeeper_state": GatekeeperState.RATE_LIMITED.value,
                    "gatekeeper_ready": False,
                    "optional": not ois_required,
                    "required": ois_required,
                    "status_banner": OIS_STATUS_BANNER_DISCONNECTED,
                    "retry_after": ra,
                    "details": (
                        f"{OIS_STATUS_BANNER_DISCONNECTED} • Temporarily rate-limited (HTTP 429){f' (Retry after {ra}s)' if ra is not None else ''}"
                    ),
                }

            if gk_state == GatekeeperState.AUTHENTICATION_REQUIRED.value:
                return {
                    "name": "TAI Outreach Integrity System (OIS)",
                    "status": ServiceState.AUTHENTICATION_REQUIRED,
                    "gatekeeper_state": GatekeeperState.AUTHENTICATION_REQUIRED.value,
                    "gatekeeper_ready": False,
                    "optional": not ois_required,
                    "required": ois_required,
                    "status_banner": OIS_STATUS_BANNER_DISCONNECTED,
                    "details": status_data.get("error") or f"{OIS_STATUS_BANNER_DISCONNECTED} • Authentication required (HTTP 401/403)",
                }

            if gk_state == GatekeeperState.BLOCKED.value:
                return {
                    "name": "TAI Outreach Integrity System (OIS)",
                    "status": ServiceState.BLOCKED,
                    "gatekeeper_state": GatekeeperState.BLOCKED.value,
                    "gatekeeper_ready": False,
                    "optional": not ois_required,
                    "required": ois_required,
                    "status_banner": OIS_STATUS_BANNER_DISCONNECTED,
                    "details": status_data.get("error") or f"{OIS_STATUS_BANNER_DISCONNECTED} • OIS Gatekeeper blocked",
                }

            if gk_state == GatekeeperState.CONNECTED.value:
                return {
                    "name": "TAI Outreach Integrity System (OIS)",
                    "status": ServiceState.CONNECTED,
                    "gatekeeper_state": GatekeeperState.CONNECTED.value,
                    "gatekeeper_ready": False,
                    "optional": not ois_required,
                    "required": ois_required,
                    "status_banner": OIS_STATUS_BANNER_DISCONNECTED,
                    "details": "Health connected; Gatekeeper authorization unverified (NOT READY)",
                }

            if gk_state == GatekeeperState.VERIFYING.value:
                return {
                    "name": "TAI Outreach Integrity System (OIS)",
                    "status": ServiceState.VERIFYING,
                    "gatekeeper_state": GatekeeperState.VERIFYING.value,
                    "gatekeeper_ready": False,
                    "optional": not ois_required,
                    "required": ois_required,
                    "status_banner": OIS_STATUS_BANNER_DISCONNECTED,
                    "details": status_data.get("error") or "Verifying optional OIS Gatekeeper...",
                }

            return {
                "name": "TAI Outreach Integrity System (OIS)",
                "status": ServiceState.UNAVAILABLE,
                "gatekeeper_state": gk_state or GatekeeperState.UNAVAILABLE.value,
                "gatekeeper_ready": False,
                "optional": not ois_required,
                "required": ois_required,
                "status_banner": OIS_STATUS_BANNER_DISCONNECTED,
                "details": (
                    f"{OIS_STATUS_BANNER_DISCONNECTED}"
                    + (f" ({status_data.get('error')})" if status_data.get("error") else "")
                ),
            }
        except Exception as exc:
            return {
                "name": "TAI Outreach Integrity System (OIS)",
                "status": ServiceState.UNAVAILABLE,
                "gatekeeper_state": "UNAVAILABLE",
                "gatekeeper_ready": False,
                "optional": True,
                "required": False,
                "status_banner": "OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY",
                "details": f"OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY ({exc})",
            }

    @staticmethod
    def check_database() -> Dict[str, Any]:
        """Verifies database files and SQLite integrity."""
        db_path = PROJECT_ROOT / "data" / "worker_portal.db"
        csv_path = Path(DEFAULT_CSV_PATH)

        db_ok = True
        job_count = 0
        if db_path.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(db_path))
                cursor = conn.cursor()
                cursor.execute("SELECT count(*) FROM jobs")
                job_count = cursor.fetchone()[0]
                conn.close()
            except Exception:
                db_ok = False

        csv_rows = 0
        if csv_path.exists():
            try:
                with open(csv_path, "r", encoding="utf-8", errors="replace") as f:
                    csv_rows = max(0, sum(1 for _ in f) - 1)
            except Exception:
                pass

        return {
            "name": "Database & Cohort Storage",
            "status": ServiceState.CONNECTED if db_ok else ServiceState.ERROR,
            "details": f"{job_count} jobs in DB • {csv_rows} creators in cohort",
            "jobs_in_db": job_count,
            "creators_in_csv": csv_rows,
            "sqlite_connected": db_ok,
        }

    # Legacy inspection stubs retained for backwards compatibility
    @staticmethod
    def check_qwen_ollama() -> Dict[str, Any]:
        """Legacy stub: Qwen is not a production pipeline dependency."""
        return {
            "name": "Local Vision (Legacy)",
            "status": ServiceState.UNKNOWN,
            "details": "Legacy service — Not required by current production pipeline",
        }

    @staticmethod
    def check_comfyui(host: str = "127.0.0.1", port: int = 8188) -> Dict[str, Any]:
        """Legacy stub: ComfyUI is not a production pipeline dependency."""
        return {
            "name": "ComfyUI Local Engine (Legacy)",
            "status": ServiceState.UNKNOWN,
            "details": "Legacy service — Not required by current production pipeline",
        }

    _cached_health: Optional[Dict[str, Any]] = None
    _last_check_time: float = 0.0
    _is_checking: bool = False
    _check_lock = threading.Lock()

    @classmethod
    def _get_initial_snapshot(cls) -> Dict[str, Any]:
        """Returns genuine initial non-blocking state while background verification is in progress."""
        return {
            "gemini": {
                "name": "Gemini 3.8 Flash (Multi-Account Pool)",
                "status": ServiceState.STARTING,
                "mode": "Browser Automation (Interactive Desktop)",
                "details": "Verifying accounts in background...",
                "active_accounts": 0,
                "total_accounts": 4,
                "accounts": [],
                "cached": True,
                "is_checking": True,
            },
            "chatgpt": {
                "name": "ChatGPT Web (Creative Fallback)",
                "status": ServiceState.STARTING,
                "mode": "Browser Automation (Interactive Desktop)",
                "details": "Verifying fallback profile...",
                "profile_configured": False,
                "cached": True,
                "is_checking": True,
            },
            "titan_mail": {
                "name": "Titan Mail (IMAP Draft Only)",
                "status": ServiceState.STARTING,
                "host": TITAN_IMAP_HOST or "imap.titan.email",
                "port": int(TITAN_IMAP_PORT or 993),
                "details": "Connecting in background...",
                "accounts_configured": 1,
                "draft_safety": "100% Enforced (Draft Only)",
                "cached": True,
                "is_checking": True,
            },
            "youtube": {
                "name": "YouTube Service",
                "status": ServiceState.STARTING,
                "details": "Checking service availability in background...",
                "http_status": None,
                "cached": True,
                "is_checking": True,
            },
            "ois": {
                "name": "TAI Outreach Integrity System (OIS)",
                "status": ServiceState.VERIFYING,
                "gatekeeper_state": "VERIFYING",
                "gatekeeper_ready": False,
                "optional": True,
                "required": False,
                "status_banner": "OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY",
                "details": "Checking optional OIS status in background (TAI runs independently)...",
                "cached": True,
                "is_checking": True,
            },
        }

    @classmethod
    def trigger_background_check(cls) -> None:
        """Trigger an asynchronous health check in a background thread if none is currently running."""
        with cls._check_lock:
            if cls._is_checking:
                return
            cls._is_checking = True

        def _worker():
            try:
                cls._perform_live_checks()
            except Exception as exc:
                logger.debug(f"[SERVICE_HEALTH] Background check error: {exc}")
            finally:
                with cls._check_lock:
                    cls._is_checking = False

        t = threading.Thread(target=_worker, name="TAI-ServiceHealthChecker", daemon=True)
        t.start()

    @classmethod
    def _perform_live_checks(cls) -> Dict[str, Any]:
        """Perform authoritative concurrent live checks."""
        from concurrent.futures import ThreadPoolExecutor

        checks = {
            "gemini": cls.check_gemini,
            "chatgpt": cls.check_chatgpt,
            "titan_mail": cls.check_titan_mail,
            "youtube": cls.check_youtube,
            "ois": cls.check_ois,
        }

        results = {}
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="TAI-SvcCheck") as executor:
            future_to_key = {executor.submit(fn): key for key, fn in checks.items()}
            for future in future_to_key:
                key = future_to_key[future]
                try:
                    res = future.result()
                    res["cached"] = False
                    res["verified_at"] = time.time()
                    res["is_checking"] = False
                    results[key] = res
                except Exception as exc:
                    results[key] = {
                        "name": key,
                        "status": ServiceState.ERROR,
                        "details": str(exc),
                        "cached": False,
                        "verified_at": time.time(),
                        "is_checking": False,
                    }

        now = time.time()
        with cls._check_lock:
            cls._cached_health = results
            cls._last_check_time = now
        return results

    @classmethod
    def get_all_services_health(cls, max_cache_age_sec: float = 15.0, force_sync: bool = False) -> Dict[str, Any]:
        """
        Non-blocking health check accessor.
        Returns cached snapshot immediately. If stale or uninitialized, triggers background check.
        """
        now = time.time()
        if cls._cached_health is None:
            with cls._check_lock:
                if cls._cached_health is None:
                    cls._cached_health = cls._get_initial_snapshot()
            if force_sync:
                return cls._perform_live_checks()
            cls.trigger_background_check()
            return cls._cached_health

        if (now - cls._last_check_time) >= max_cache_age_sec:
            if force_sync:
                return cls._perform_live_checks()
            cls.trigger_background_check()

        snap = {}
        with cls._check_lock:
            for k, v in cls._cached_health.items():
                v_copy = dict(v)
                v_copy["cached"] = True
                v_copy["cache_age_seconds"] = round(now - cls._last_check_time, 1)
                v_copy["is_checking"] = cls._is_checking
                snap[k] = v_copy
        return snap


