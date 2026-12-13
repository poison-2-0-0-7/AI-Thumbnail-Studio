"""
modules/control_center/startup_manager.py
=========================================
Centralized System Startup Manager & Dashboard Status Provider for TAI.

Tracks and aggregates live operational readiness across all 10 core components:
1. TAI Backend: Starting / Healthy / Failed
2. OIS Gatekeeper: Starting / Healthy / Failed
3. OIS Synchronization: Checking / ALL_SYNCED / Stale
4. Database: Healthy / Failed
5. Pipeline Manager: Ready / Failed
6. Gemini Account 1: Ready / Login Required
7. Gemini Account 2: Ready / Login Required
8. Gemini Account 3: Ready / Login Required
9. Gemini Account 4: Ready / Login Required
10. Overall System: Initializing / Ready / Degraded / Failed

Guarantees:
- Never exposes secrets, passwords, or raw tokens.
- Preserves Account 2 operator unquarantine state.
- Separates authentication status from operational readiness.
- Non-intrusive cookie DB inspection (never launches Playwright contexts at startup).
- Fail-closed validation of database integrity.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import sqlite3
import sys
import threading
import time
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    PROJECT_ROOT,
)


class ComponentStatus(str, Enum):
    STARTING = "Starting"
    HEALTHY = "Healthy"
    READY = "Ready"
    GATEKEEPER_READY = "READY"
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    VERIFYING = "VERIFYING"
    RATE_LIMITED = "RATE_LIMITED"
    UNAVAILABLE = "UNAVAILABLE"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    BLOCKED = "BLOCKED"
    ALL_SYNCED = "ALL_SYNCED"
    CHECKING = "Checking"
    STALE = "Stale"
    DEGRADED = "Degraded"
    INITIALIZING = "Initializing"
    AUTHENTICATED_QUARANTINED = "Authenticated — Quarantined"
    LOGIN_REQUIRED = "Login Required"
    FAILED = "Failed"


def validate_production_environment(root_dir: Optional[Path] = None) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Validates the production environment, directory structures, and database integrity.
    Never exposes API keys or credential secrets.
    Returns (is_valid, reason, details).
    """
    base_dir = Path(root_dir or PROJECT_ROOT)
    details: Dict[str, Any] = {
        "directories": {},
        "databases": {},
        "config": {},
    }

    # 1. Directory Structure Verification
    required_dirs = [
        base_dir / "data",
        base_dir / "data" / "runtime",
        base_dir / "data" / "browser_profiles",
        base_dir / "modules",
    ]
    for d in required_dirs:
        exists = d.exists() and d.is_dir()
        details["directories"][d.name] = exists
        if not exists:
            return False, f"Required directory missing: {d.relative_to(base_dir) if d.is_relative_to(base_dir) else d}", details

    # 2. Database Integrity Verification
    outbox_db = base_dir / "data" / "runtime" / "outbox.db"
    if outbox_db.exists():
        try:
            conn = sqlite3.connect(str(outbox_db), timeout=2.0)
            cur = conn.cursor()
            cur.execute("PRAGMA integrity_check;")
            res = cur.fetchone()
            conn.close()
            if not res or res[0] != "ok":
                details["databases"]["outbox.db"] = f"Integrity check failed: {res}"
                return False, f"Database corruption detected in outbox.db: {res}", details
            details["databases"]["outbox.db"] = "INTEGRITY_OK"
        except Exception as exc:
            details["databases"]["outbox.db"] = f"Connection error: {exc}"
            return False, f"Cannot connect to outbox.db: {exc}", details
    else:
        details["databases"]["outbox.db"] = "NOT_FOUND_OPTIONAL"

    # Worker portal DB check if present
    portal_db = base_dir / "data" / "worker_portal.db"
    if portal_db.exists():
        try:
            conn = sqlite3.connect(str(portal_db), timeout=2.0)
            cur = conn.cursor()
            cur.execute("PRAGMA integrity_check;")
            res = cur.fetchone()
            conn.close()
            if not res or res[0] != "ok":
                details["databases"]["worker_portal.db"] = f"Integrity check failed: {res}"
                return False, f"Database corruption detected in worker_portal.db: {res}", details
            details["databases"]["worker_portal.db"] = "INTEGRITY_OK"
        except Exception as exc:
            details["databases"]["worker_portal.db"] = f"Error: {exc}"

    # 3. Configuration File Check (Never exposes secrets)
    env_file = base_dir / ".env"
    env_example = base_dir / ".env.example"
    has_env = env_file.exists() or env_example.exists()
    details["config"]["env_file_present"] = has_env

    # 4. Python Environment Check
    details["config"]["python_version"] = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info < (3, 10):
        return False, f"Python 3.10+ required, found {details['config']['python_version']}", details

    return True, "ENVIRONMENT_VALID", details


class StartupManager:
    """
    Manages live status reporting and verification for the TAI Startup Status Dashboard.
    Provides single source of truth for the 10 components required by operator.
    """

    def __init__(self, root_dir: Optional[Path] = None) -> None:
        self.root_dir = Path(root_dir or PROJECT_ROOT)
        self._sync_recovery_lock = threading.Lock()
        self._is_recovering_sync = False
        self._last_recovery_attempt = 0.0
        self._last_recovery_error: Optional[str] = None
        self._cache_lock = threading.Lock()
        self._status_cache: Optional[Dict[str, Any]] = None
        self._status_cache_time: float = 0.0
        self._inflight_status_future: Optional[concurrent.futures.Future] = None

    def trigger_ois_sync_recovery(self) -> Tuple[bool, str]:
        """
        Explicitly triggers authoritative synchronization recovery on OIS Gatekeeper.
        Returns (success: bool, detail_message: str).
        """
        host = os.getenv("TAI_OIS_HOST", "127.0.0.1")
        port = int(os.getenv("TAI_OIS_PORT", "8000"))
        with self._sync_recovery_lock:
            self._is_recovering_sync = True
            self._last_recovery_attempt = time.time()
            self._last_recovery_error = None

        try:
            from modules.ois_client import get_ois_client
            client = get_ois_client(base_url=f"http://{host}:{port}")
            res = client.trigger_sync_recovery(timeout=25.0)
            with self._sync_recovery_lock:
                self._is_recovering_sync = False
                if res.get("success"):
                    self._last_recovery_error = None
                    return True, "Synchronization recovery completed successfully."
                else:
                    err = res.get("error") or res.get("detail") or "Recovery scan failed"
                    self._last_recovery_error = str(err)
                    return False, f"Recovery scan failed: {err}"
        except Exception as exc:
            with self._sync_recovery_lock:
                self._is_recovering_sync = False
                self._last_recovery_error = str(exc)
            return False, f"Recovery request exception: {exc}"

    def _trigger_sync_recovery_if_needed(self, host: str, port: int) -> None:
        """Triggers asynchronous synchronization recovery if stale and cooldown has elapsed."""
        now = time.time()
        with self._sync_recovery_lock:
            if self._is_recovering_sync or (now - self._last_recovery_attempt < 30.0):
                return
            self._is_recovering_sync = True
            self._last_recovery_attempt = now

        def _worker():
            try:
                from modules.ois_client import get_ois_client
                client = get_ois_client(base_url=f"http://{host}:{port}")
                res = client.trigger_sync_recovery(timeout=25.0)
                with self._sync_recovery_lock:
                    self._is_recovering_sync = False
                    if not res.get("success"):
                        self._last_recovery_error = str(res.get("error") or "Recovery failed")
                    else:
                        self._last_recovery_error = None
            except Exception as exc:
                with self._sync_recovery_lock:
                    self._is_recovering_sync = False
                    self._last_recovery_error = str(exc)

        threading.Thread(target=_worker, daemon=True, name="TAI-StartupOISRecovery").start()

    def check_tai_backend(self) -> Tuple[ComponentStatus, str]:
        """Check TAI backend HTTP server status on port 8765."""
        try:
            from modules.control_center.process_roles import get_process_role, ProcessRole
            if get_process_role() == ProcessRole.CONTROL_CENTER_SERVER:
                from modules.control_center.server import SERVER_PID
                return ComponentStatus.HEALTHY, f"Online (PID: {SERVER_PID or os.getpid()}, Port: 8765)"
        except Exception:
            pass

        try:
            import urllib.request
            req = urllib.request.Request("http://127.0.0.1:8765/api/status", headers={"User-Agent": "TAI-StartupManager"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                if resp.getcode() == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    pid = data.get("server_pid") or data.get("pid")
                    return ComponentStatus.HEALTHY, f"Online (PID: {pid or 'N/A'}, Port: 8765)"
                return ComponentStatus.FAILED, f"HTTP Error {resp.getcode()}"
        except Exception as exc:
            # Check if port is in use
            import socket
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            in_use = (sock.connect_ex(("127.0.0.1", 8765)) == 0)
            sock.close()
            if in_use:
                return ComponentStatus.STARTING, "Port bound, awaiting HTTP readiness"
            return ComponentStatus.FAILED, f"Offline ({exc.__class__.__name__})"

    def check_ois_gatekeeper_and_sync(self) -> Tuple[ComponentStatus, ComponentStatus, str, str]:
        """
        Check optional OIS Gatekeeper service health and mailbox scan synchronization
        using the centralized, deduplicated, rate-limit-aware OISClient.
        Never marks Gatekeeper READY based solely on /health HTTP 200.
        Never blocks standalone TAI when OIS is unconfigured, disconnected, or rate-limited.
        Returns (gatekeeper_status, sync_status, gk_details, sync_details).
        """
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
            return (
                ComponentStatus.DISCONNECTED,
                ComponentStatus.DISCONNECTED,
                OIS_STATUS_BANNER_DISCONNECTED,
                "Optional OIS integration not configured",
            )

        host = os.getenv("TAI_OIS_HOST", "127.0.0.1")
        port = int(os.getenv("TAI_OIS_PORT", "8000"))

        try:
            client = get_ois_client(base_url=f"http://{host}:{port}")
            data = client.get_status(force=False, retry_on_429=False, max_attempts=1)
            gk_state = str(data.get("gatekeeper_state") or "").upper()

            if gk_state == GatekeeperState.READY.value or (
                data.get("connected") and str(data.get("service_status", "")).upper() == "HEALTHY"
            ):
                gk_status = ComponentStatus.GATEKEEPER_READY
                gk_msg = (
                    f"Ready (Mode: {data.get('mode', 'ENFORCING')})"
                    if ois_required
                    else OIS_STATUS_BANNER_CONNECTED
                )
                scan_health = str(data.get("scan_health", "")).upper()

                with self._sync_recovery_lock:
                    is_recovering = self._is_recovering_sync
                    last_rec_err = self._last_recovery_error

                if scan_health == "ALL_SYNCED":
                    sync_status = ComponentStatus.ALL_SYNCED
                    sync_msg = "Mailboxes synchronized (Optional integration)" if not ois_required else "Mailboxes synchronized"
                elif is_recovering:
                    sync_status = ComponentStatus.CHECKING
                    sync_msg = "Scan in progress (recovering synchronization...)"
                elif scan_health in ("CHECKING", "PENDING", "INITIALIZING", "SCANNING"):
                    sync_status = ComponentStatus.CHECKING
                    sync_msg = f"Scan in progress ({scan_health})"
                else:
                    sync_status = ComponentStatus.STALE
                    if last_rec_err:
                        sync_msg = f"Scan health: {scan_health or 'STALE'} (Recovery error: {last_rec_err})"
                    else:
                        sync_msg = f"Scan health: {scan_health or 'STALE'}"
                    if ois_required:
                        self._trigger_sync_recovery_if_needed(host, port)

                return gk_status, sync_status, gk_msg, sync_msg

            if gk_state == GatekeeperState.RATE_LIMITED.value or data.get("rate_limited") or data.get("http_status") == 429:
                ra = data.get("retry_after")
                ra_note = f" Retry after {ra}s." if ra is not None else ""
                detail = (
                    f"Temporarily rate-limited (HTTP 429).{ra_note} Backing off automatically."
                    if ois_required
                    else f"{OIS_STATUS_BANNER_DISCONNECTED} (HTTP 429 cooldown{ra_note})"
                )
                return (
                    ComponentStatus.RATE_LIMITED,
                    ComponentStatus.CHECKING,
                    detail,
                    "Paused during OIS rate-limit cooldown",
                )

            if gk_state == GatekeeperState.AUTHENTICATION_REQUIRED.value:
                detail = str(data.get("error") or "OIS authentication required (HTTP 401/403)")
                if not ois_required:
                    detail = f"{OIS_STATUS_BANNER_DISCONNECTED} — {detail}"
                return (
                    ComponentStatus.AUTHENTICATION_REQUIRED,
                    ComponentStatus.STALE,
                    detail,
                    "Authentication required",
                )

            if gk_state == GatekeeperState.BLOCKED.value:
                detail = str(data.get("error") or f"Gatekeeper blocked ({data.get('service_status')})")
                if not ois_required:
                    detail = f"{OIS_STATUS_BANNER_DISCONNECTED} — {detail}"
                return (
                    ComponentStatus.BLOCKED,
                    ComponentStatus.STALE,
                    detail,
                    "Blocked by Gatekeeper",
                )

            if gk_state == GatekeeperState.CONNECTED.value:
                return (
                    ComponentStatus.CONNECTED,
                    ComponentStatus.CHECKING,
                    "Connected to /health, awaiting Gatekeeper status verification",
                    "Verifying",
                )

            if gk_state == GatekeeperState.VERIFYING.value:
                return (
                    ComponentStatus.VERIFYING,
                    ComponentStatus.CHECKING,
                    str(data.get("error") or "Verifying OIS Gatekeeper..."),
                    "Checking",
                )

            if data.get("error_category") == "CONNECTION_REFUSED" and ois_required:
                import socket
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(0.5)
                in_use = (sock.connect_ex((host, port)) == 0)
                sock.close()
                if in_use:
                    return ComponentStatus.VERIFYING, ComponentStatus.CHECKING, "Port active, awaiting Gatekeeper status", "Checking"

            if not ois_required:
                err_note = data.get("error") or "Disconnected"
                return (
                    ComponentStatus.UNAVAILABLE,
                    ComponentStatus.DISCONNECTED,
                    f"{OIS_STATUS_BANNER_DISCONNECTED} ({err_note})",
                    "Optional integration offline",
                )

            err_detail = data.get("error") or "Offline (Fail-Closed active)"
            return ComponentStatus.UNAVAILABLE, ComponentStatus.STALE, str(err_detail), "Unavailable"
        except Exception as exc:
            if not ois_required:
                return (
                    ComponentStatus.UNAVAILABLE,
                    ComponentStatus.DISCONNECTED,
                    f"{OIS_STATUS_BANNER_DISCONNECTED} ({exc})",
                    "Optional integration offline",
                )
            return ComponentStatus.UNAVAILABLE, ComponentStatus.STALE, f"Offline ({exc})", "Offline"

    def check_database(self) -> Tuple[ComponentStatus, str]:
        """Check database file integrity and connection."""
        ok, reason, details = validate_production_environment(self.root_dir)
        if not ok and "database" in reason.lower():
            return ComponentStatus.FAILED, reason
        
        # Explicit integrity check on outbox.db
        outbox_p = self.root_dir / "data" / "runtime" / "outbox.db"
        if outbox_p.exists():
            try:
                conn = sqlite3.connect(str(outbox_p), timeout=2.0)
                cur = conn.cursor()
                cur.execute("PRAGMA integrity_check;")
                res = cur.fetchone()
                cur.execute("SELECT COUNT(*) FROM outbox_jobs;")
                job_count = cur.fetchone()[0]
                conn.close()
                if res and res[0] == "ok":
                    return ComponentStatus.HEALTHY, f"SQLite intact ({job_count} jobs verified)"
                return ComponentStatus.FAILED, f"Integrity check failed: {res}"
            except Exception as exc:
                return ComponentStatus.FAILED, f"DB error: {exc}"
        return ComponentStatus.HEALTHY, "SQLite storage ready"

    def check_pipeline_manager(self) -> Tuple[ComponentStatus, str]:
        """Verify PipelineManager state and single-owner authority."""
        try:
            from modules.control_center.process_roles import get_process_role, ProcessRole
            role = get_process_role()
            if role in (ProcessRole.MODULE_0B_STANDALONE, ProcessRole.UNASSIGNED):
                # If queried from an unauthorized standalone process
                return ComponentStatus.FAILED, f"Unauthorized process role: {role.value}"
        except Exception:
            pass

        try:
            from modules.control_center.pipeline_manager import get_pipeline_manager
            pm = get_pipeline_manager()
            st = pm.get_pipeline_run_state()
            return ComponentStatus.READY, f"Ready (State: {st})"
        except Exception as exc:
            return ComponentStatus.FAILED, f"PipelineManager error: {exc}"

    def check_gemini_account(self, account_num: int) -> Tuple[ComponentStatus, str]:
        """
        Check authentication and profile integrity for Gemini Account N (1..4).
        Non-intrusive cookie probe; never launches Playwright at startup.
        Preserves Account 2 unquarantine state.
        """
        profile_map = {
            1: ACCOUNT_1_PROFILE_DIR,
            2: ACCOUNT_2_PROFILE_DIR,
            3: ACCOUNT_3_PROFILE_DIR,
            4: ACCOUNT_4_PROFILE_DIR,
        }
        profile_dir = profile_map.get(account_num)
        if not profile_dir or not profile_dir.exists():
            return ComponentStatus.LOGIN_REQUIRED, "Profile directory not configured"

        try:
            from modules.gemini_account_router import (
                _INCAPABLE_CAPABILITY_STATUSES,
                check_profile_google_auth_cookies,
                get_account_persisted_capability,
                is_account_quarantined,
            )
            account_id = f"ACCOUNT_{account_num}"

            # 1. Non-intrusive authentication check (independent of quarantine)
            cookie_res = check_profile_google_auth_cookies(profile_dir)
            is_valid = False
            reason = "Cookie check failed"
            if isinstance(cookie_res, tuple) and len(cookie_res) >= 1:
                is_valid = bool(cookie_res[0])
                reason = cookie_res[1] if len(cookie_res) > 1 else ""

            # 2. Independent quarantine & persisted capability checks
            is_quar, quar_reason = is_account_quarantined(account_id)
            if not is_quar:
                is_quar, quar_reason = is_account_quarantined(profile_dir)

            persisted_cap = get_account_persisted_capability(account_id)
            cap_status = str((persisted_cap or {}).get("capability_status", "")).upper()
            cap_reason = str((persisted_cap or {}).get("reason", "") or "")
            is_incapable = cap_status in _INCAPABLE_CAPABILITY_STATUSES

            if is_valid and is_quar:
                return (
                    ComponentStatus.AUTHENTICATED_QUARANTINED,
                    f"Authenticated — Quarantined: {quar_reason or 'Mandatory operator quarantine active'}",
                )
            if is_valid and is_incapable:
                return (
                    ComponentStatus.DEGRADED,
                    f"Authenticated — Incapable ({cap_status}): {cap_reason or '4 Neon + High unavailable'}",
                )
            if is_valid:
                return ComponentStatus.READY, "Authenticated (Google Session Active)"
            if is_quar:
                return (
                    ComponentStatus.LOGIN_REQUIRED,
                    f"Login required — Quarantined: {quar_reason or 'Mandatory operator quarantine active'}",
                )
            return ComponentStatus.LOGIN_REQUIRED, f"Cookies invalid or expired: {reason}"
        except Exception as exc:
            return ComponentStatus.LOGIN_REQUIRED, f"Check error: {exc}"

    def get_full_startup_status(self, force: bool = False) -> Dict[str, Any]:
        """
        Gathers live status for all 10 core components and determines overall system readiness.
        Deduplicates concurrent callers via single-flight future and honors short TTL cache.
        Returns a complete, serializable dictionary formatted for the startup dashboard.
        """
        now = time.time()
        with self._cache_lock:
            if not force and self._status_cache is not None and (now - self._status_cache_time) < 15.0:
                return dict(self._status_cache)
            if self._inflight_status_future is not None:
                future = self._inflight_status_future
                is_owner = False
            else:
                future = concurrent.futures.Future()
                self._inflight_status_future = future
                is_owner = True

        if not is_owner:
            return dict(future.result())

        try:
            if force:
                try:
                    from modules.ois_client import get_ois_client
                    host = os.getenv("TAI_OIS_HOST", "127.0.0.1")
                    port = int(os.getenv("TAI_OIS_PORT", "8000"))
                    get_ois_client(base_url=f"http://{host}:{port}").invalidate_status_cache(
                        "Forced startup status refresh", clear_rate_limit=False
                    )
                except Exception:
                    pass

            result = self._compute_full_startup_status()
            with self._cache_lock:
                self._status_cache = result
                self._status_cache_time = time.time()
            future.set_result(result)
            return dict(result)
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._cache_lock:
                if self._inflight_status_future is future:
                    self._inflight_status_future = None

    def _compute_full_startup_status(self) -> Dict[str, Any]:
        from modules.ois_client import (
            get_ois_status_banner,
            is_ois_required,
        )

        ois_required = is_ois_required()

        # 1. TAI Backend
        tai_st, tai_msg = self.check_tai_backend()

        # 2 & 3. Optional OIS Gatekeeper & Synchronization (non-blocking by default)
        ois_gk_st, ois_sync_st, ois_gk_msg, ois_sync_msg = self.check_ois_gatekeeper_and_sync()

        # 4. Database
        db_st, db_msg = self.check_database()

        # 5. Pipeline Manager
        pm_st, pm_msg = self.check_pipeline_manager()

        # 6-9. Gemini Accounts 1-4
        gemini_statuses: Dict[str, Tuple[ComponentStatus, str]] = {}
        for i in range(1, 5):
            gemini_statuses[f"gemini_account_{i}"] = self.check_gemini_account(i)

        # 10. Overall TAI Readiness Determination (independent of optional OIS unless TAI_OIS_REQUIRED=1)
        is_ois_healthy = ois_gk_st in (ComponentStatus.HEALTHY, ComponentStatus.READY, ComponentStatus.GATEKEEPER_READY)
        is_ois_rate_limited = ois_gk_st == ComponentStatus.RATE_LIMITED
        ois_banner = get_ois_status_banner(is_ois_healthy)

        core_checks = [tai_st, db_st, pm_st]
        init_checks = core_checks + ([ois_gk_st, ois_sync_st] if ois_required else [])
        fail_checks = core_checks + ([ois_gk_st] if ois_required else [])

        # Check for Initializing / Verifying / Connected
        is_initializing = any(
            st in (
                ComponentStatus.STARTING,
                ComponentStatus.CHECKING,
                ComponentStatus.INITIALIZING,
                ComponentStatus.VERIFYING,
                ComponentStatus.CONNECTED,
            )
            for st in init_checks
        )

        # Check for Critical Failures
        is_failed = any(
            st in (
                ComponentStatus.FAILED,
                ComponentStatus.UNAVAILABLE,
                ComponentStatus.AUTHENTICATION_REQUIRED,
                ComponentStatus.BLOCKED,
            )
            for st in fail_checks
        )

        ready_gemini_count = sum(
            1 for st, _ in gemini_statuses.values() if st == ComponentStatus.READY
        )
        authenticated_gemini_count = sum(
            1
            for st, _ in gemini_statuses.values()
            if st in (ComponentStatus.READY, ComponentStatus.AUTHENTICATED_QUARANTINED, ComponentStatus.DEGRADED)
        )
        quarantined_gemini_count = sum(
            1 for st, _ in gemini_statuses.values() if st == ComponentStatus.AUTHENTICATED_QUARANTINED
        )

        tai_core_healthy = (tai_st == ComponentStatus.HEALTHY and db_st == ComponentStatus.HEALTHY and pm_st == ComponentStatus.READY)

        if is_failed or ready_gemini_count == 0:
            overall = ComponentStatus.FAILED
            overall_msg = "Critical TAI core failure or no Gemini accounts ready"
            is_safe = False
        elif ois_required and is_ois_rate_limited:
            overall = ComponentStatus.RATE_LIMITED
            overall_msg = ois_gk_msg
            is_safe = False
        elif is_initializing:
            overall = ComponentStatus.INITIALIZING
            overall_msg = "TAI core services initializing..."
            is_safe = False
        elif ready_gemini_count < 4 or (ois_required and ois_sync_st != ComponentStatus.ALL_SYNCED):
            overall = ComponentStatus.DEGRADED
            reasons = []
            if ready_gemini_count < 4:
                reasons.append(f"{ready_gemini_count}/4 Gemini accounts ready")
            if ois_required and ois_sync_st != ComponentStatus.ALL_SYNCED:
                reasons.append("OIS scan not synced")
            overall_msg = f"System Degraded ({', '.join(reasons)})"
            is_safe = (
                ready_gemini_count >= 1
                and tai_st == ComponentStatus.HEALTHY
                and db_st == ComponentStatus.HEALTHY
                and (is_ois_healthy if ois_required else True)
            )
        else:
            overall = ComponentStatus.READY
            overall_msg = (
                "All services, accounts, and synchronizations live-verified"
                if ois_required
                else "TAI core services and Gemini accounts ready (standalone mode)"
            )
            is_safe = True

        components = {
            "tai_backend": {
                "name": "TAI Backend",
                "status": tai_st.value,
                "details": tai_msg,
                "is_healthy": tai_st == ComponentStatus.HEALTHY,
                "required": True,
            },
            "ois_gatekeeper": {
                "name": "Optional OIS Integration",
                "status": ois_gk_st.value,
                "gatekeeper_state": ois_gk_st.value,
                "details": ois_gk_msg,
                "status_banner": ois_banner,
                "is_healthy": is_ois_healthy,
                "optional": not ois_required,
                "required": ois_required,
            },
            "ois_sync": {
                "name": "OIS Synchronization (Optional)",
                "status": ois_sync_st.value,
                "details": ois_sync_msg,
                "is_healthy": ois_sync_st == ComponentStatus.ALL_SYNCED,
                "optional": not ois_required,
                "required": ois_required,
            },
            "database": {
                "name": "Database",
                "status": db_st.value,
                "details": db_msg,
                "is_healthy": db_st == ComponentStatus.HEALTHY,
                "required": True,
            },
            "pipeline_manager": {
                "name": "Pipeline Manager",
                "status": pm_st.value,
                "details": pm_msg,
                "is_healthy": pm_st == ComponentStatus.READY,
                "required": True,
            },
            "gemini_account_1": {
                "name": "Gemini Account 1",
                "status": gemini_statuses["gemini_account_1"][0].value,
                "details": gemini_statuses["gemini_account_1"][1],
                "is_healthy": gemini_statuses["gemini_account_1"][0] == ComponentStatus.READY,
                "required": True,
            },
            "gemini_account_2": {
                "name": "Gemini Account 2",
                "status": gemini_statuses["gemini_account_2"][0].value,
                "details": gemini_statuses["gemini_account_2"][1],
                "is_healthy": gemini_statuses["gemini_account_2"][0] == ComponentStatus.READY,
                "required": True,
            },
            "gemini_account_3": {
                "name": "Gemini Account 3",
                "status": gemini_statuses["gemini_account_3"][0].value,
                "details": gemini_statuses["gemini_account_3"][1],
                "is_healthy": gemini_statuses["gemini_account_3"][0] == ComponentStatus.READY,
                "required": True,
            },
            "gemini_account_4": {
                "name": "Gemini Account 4",
                "status": gemini_statuses["gemini_account_4"][0].value,
                "details": gemini_statuses["gemini_account_4"][1],
                "is_healthy": gemini_statuses["gemini_account_4"][0] == ComponentStatus.READY,
                "required": True,
            },
            "overall_system": {
                "name": "Overall TAI System",
                "status": overall.value,
                "details": overall_msg,
                "is_healthy": overall == ComponentStatus.READY,
            },
        }

        return {
            "components": components,
            "overall_status": overall.value,
            "overall_details": overall_msg,
            "ois_required": ois_required,
            "ois_optional": not ois_required,
            "ois_gatekeeper_state": ois_gk_st.value,
            "ois_status_banner": ois_banner,
            "tai_core_readiness": {
                "ready": tai_core_healthy,
                "status": ComponentStatus.READY.value if tai_core_healthy else overall.value,
                "backend": tai_st.value,
                "database": db_st.value,
                "pipeline_manager": pm_st.value,
            },
            "gemini_readiness": {
                "ready_count": ready_gemini_count,
                "authenticated_count": authenticated_gemini_count,
                "quarantined_count": quarantined_gemini_count,
                "total_count": 4,
                "ready": ready_gemini_count >= 1,
            },
            "optional_ois_status": {
                "required": ois_required,
                "connected": is_ois_healthy,
                "gatekeeper_state": ois_gk_st.value,
                "sync_status": ois_sync_st.value,
                "status_banner": ois_banner,
                "details": ois_gk_msg,
            },
            "is_safe_to_use": is_safe,
            "ready_gemini_count": ready_gemini_count,
            "authenticated_gemini_count": authenticated_gemini_count,
            "quarantined_gemini_count": quarantined_gemini_count,
            "total_gemini_count": 4,
            "timestamp": time.time(),
        }


# Singleton accessor
_GLOBAL_STARTUP_MANAGER: Optional[StartupManager] = None


def get_startup_manager(root_dir: Optional[Path] = None) -> StartupManager:
    global _GLOBAL_STARTUP_MANAGER
    if _GLOBAL_STARTUP_MANAGER is None:
        _GLOBAL_STARTUP_MANAGER = StartupManager(root_dir=root_dir)
    return _GLOBAL_STARTUP_MANAGER
