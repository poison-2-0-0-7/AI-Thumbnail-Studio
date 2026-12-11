"""
modules/ois_client.py
=====================

Dedicated Client for TAI Outreach Integrity System (OIS) Gatekeeper API.

Architectural Guarantees:
1. Mandatory Gatekeeper Consultation: Every creator outreach operation must verify
   eligibility with OIS prior to draft creation or email delivery.
2. Fail-Closed Posture: If OIS is unreachable, unauthenticated, rate-limited, or returning
   an error, all outreach operations MUST FAIL CLOSED (allowed=False). Outreach is never assumed safe.
3. Single-Flight Request Deduplication & Short TTL Status Caching: Concurrent callers share
   in-flight Gatekeeper status/health probes; successful status verifications are cached
   for a configurable short TTL and invalidated immediately on unavailability or state change.
   Mandatory fresh security decisions (check_creator, reserve_creator, etc.) are NEVER cached.
4. Rate-Limit-Aware Retry: Honors server Retry-After headers, uses bounded exponential
   backoff with jitter when absent, enforces shared cooldown across callers to prevent retry
   storms, and records structured rate-limit telemetry.
5. Separated Health vs Gatekeeper Verification: HTTP 200 from /health establishes service
   reachability (CONNECTED), NEVER Gatekeeper READY. Gatekeeper READY requires an
   authoritative 200 HEALTHY response from /api/v1/gatekeeper/status.
6. Atomic Reservation & Idempotency: Uses operation_id as unique idempotency key.
7. Shadow Mode Option: If TAI_OIS_SHADOW_MODE=1 (non-production only), decisions are logged
   but allowed=True is returned to facilitate non-disruptive staged rollouts.
8. Zero Credential Exposure: Never sends raw Titan passwords to OIS.
"""

from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
import json
import os
import random
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from loguru import logger
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_OIS_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_OIS_API_KEY = "tai-ois-secret-key-prod"
DEFAULT_OIS_TIMEOUT_SECONDS = 5.0
DEFAULT_OIS_MAX_RETRIES = 3
DEFAULT_OIS_STATUS_CACHE_TTL_SECONDS = float(os.getenv("TAI_OIS_STATUS_CACHE_TTL_SECONDS", "15.0"))
DEFAULT_OIS_RETRY_BASE_DELAY_SECONDS = float(os.getenv("TAI_OIS_RETRY_BASE_DELAY_SECONDS", "1.0"))
DEFAULT_OIS_RETRY_MAX_DELAY_SECONDS = float(os.getenv("TAI_OIS_RETRY_MAX_DELAY_SECONDS", "10.0"))
DEFAULT_OIS_STARTUP_DEADLINE_SECONDS = float(
    os.getenv("TAI_OIS_STARTUP_DEADLINE_SECONDS", os.getenv("TAI_OIS_READINESS_TIMEOUT", "15.0"))
)


class GatekeeperState(str, Enum):
    """Explicit operational & security verification states for OIS Gatekeeper."""
    CONNECTED = "CONNECTED"
    VERIFYING = "VERIFYING"
    RATE_LIMITED = "RATE_LIMITED"
    UNAVAILABLE = "UNAVAILABLE"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    READY = "READY"
    BLOCKED = "BLOCKED"
    UNVERIFIED = "UNVERIFIED"


OIS_STATUS_BANNER_CONNECTED = "OIS: CONNECTED — OPTIONAL INTEGRATION"
OIS_STATUS_BANNER_DISCONNECTED = "OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY"


def is_ois_required() -> bool:
    """
    Returns True only when strict mandatory OIS enforcement is explicitly enabled
    via TAI_OIS_REQUIRED=1 or OIS_REQUIRED=1. Defaults to False (standalone TAI).
    """
    raw = (os.getenv("TAI_OIS_REQUIRED") or os.getenv("OIS_REQUIRED") or "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def get_ois_integration_mode() -> str:
    """Returns 'REQUIRED' if explicit OIS enforcement is enabled, else 'OPTIONAL'."""
    return "REQUIRED" if is_ois_required() else "OPTIONAL"


def get_ois_status_banner(connected_and_ready: bool) -> str:
    """Authoritative optional OIS display string for TAI startup and Control Center."""
    return OIS_STATUS_BANNER_CONNECTED if connected_and_ready else OIS_STATUS_BANNER_DISCONNECTED


def is_ois_unconfigured() -> bool:
    """
    Returns True if optional OIS endpoint configuration is explicitly cleared/disabled
    (e.g., TAI_OIS_BASE_URL="", OIS_BASE_URL="", or TAI_OIS_PORT="0").
    """
    for var in ("TAI_OIS_BASE_URL", "OIS_BASE_URL"):
        if var in os.environ and not str(os.environ.get(var) or "").strip():
            return True
    port_raw = os.environ.get("TAI_OIS_PORT")
    if port_raw is not None:
        try:
            if int(str(port_raw).strip() or "0") <= 0:
                return True
        except ValueError:
            return True
    return False


def parse_retry_after(
    headers: Optional[Mapping[str, Any]],
    max_delay: float = 30.0,
) -> Tuple[Optional[float], bool]:
    """
    Parse HTTP Retry-After header (numeric seconds or RFC 7231 HTTP-date).
    Returns (delay_seconds_or_None, was_header_present_and_valid).
    """
    if not headers:
        return None, False

    raw_val: Optional[str] = None
    for k, v in headers.items():
        if str(k).lower() == "retry-after" and v is not None:
            raw_val = str(v).strip()
            break

    if not raw_val:
        return None, False

    try:
        numeric = float(raw_val)
        if numeric < 0:
            numeric = 0.0
        return min(numeric, max(0.0, max_delay)), True
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(raw_val)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        if delta < 0:
            delta = 0.0
        return min(delta, max(0.0, max_delay)), True
    except Exception:
        return None, False


def compute_backoff_with_jitter(
    attempt: int,
    base_delay: float = DEFAULT_OIS_RETRY_BASE_DELAY_SECONDS,
    max_delay: float = DEFAULT_OIS_RETRY_MAX_DELAY_SECONDS,
    jitter_ratio: float = 0.25,
) -> float:
    """
    Compute bounded exponential backoff with non-negative jitter.
    Prevents immediate retry loops and synchronized retry storms.
    """
    safe_base = max(0.05, float(base_delay))
    safe_max = max(safe_base, float(max_delay))
    exp_delay = min(safe_max, safe_base * (2 ** max(0, int(attempt))))
    jitter = random.uniform(0.0, exp_delay * max(0.0, float(jitter_ratio)))
    return min(safe_max, exp_delay + jitter)


@dataclass
class OISDecision:
    """Outreach authorization decision returned by OIS Gatekeeper."""
    allowed: bool
    decision: str  # AUTHORIZED, ALREADY_CONTACTED, ACTIVE_DRAFT_EXISTS, RESERVATION_PENDING, BLOCKED, FAIL_CLOSED_ERROR
    reason: str
    suggested_action: str = "PROCEED"  # PROCEED, SKIP, ABORT, RETRY_LATER
    reservation_token: Optional[str] = None
    reservation_id: Optional[int] = None
    expires_at: Optional[str] = None
    contact_history: List[Dict[str, Any]] = field(default_factory=list)
    matched_identifiers: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)
    shadow_mode_active: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "decision": self.decision,
            "reason": self.reason,
            "suggested_action": self.suggested_action,
            "reservation_token": self.reservation_token,
            "reservation_id": self.reservation_id,
            "expires_at": self.expires_at,
            "contact_history": self.contact_history,
            "matched_identifiers": self.matched_identifiers,
            "details": self.details,
            "shadow_mode_active": self.shadow_mode_active,
        }


@dataclass
class OISReservationResult:
    """Outcome of creator reservation request."""
    allowed: bool
    decision: str
    reason: str
    suggested_action: str = "PROCEED"
    reservation_token: Optional[str] = None
    reservation_id: Optional[int] = None
    expires_at: Optional[str] = None
    operation_id: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)
    shadow_mode_active: bool = False


@dataclass
class OISConfirmResult:
    """Outcome of outreach confirmation."""
    confirmed: bool
    status: str
    folder: str = "Drafts"
    record_id: Optional[int] = None
    reservation_id: Optional[int] = None
    account_id: Optional[int] = None
    recipient_email: Optional[str] = None
    error: Optional[str] = None


def normalize_account_identifier(account_id: Any) -> Union[int, str]:
    """Normalizes account identifier (int, email, or account ID) for OIS Gatekeeper."""
    if isinstance(account_id, int):
        return account_id
    acc_str = str(account_id or "").strip()
    if acc_str.isdigit():
        return int(acc_str)
    lower = acc_str.lower()
    if "thahasin" in lower:
        return 2
    if "afsar" in lower:
        return 1
    return acc_str or 1


class OISClient:
    """
    HTTP Client interacting with TAI Outreach Integrity System (OIS).
    Enforces fail-closed semantics, single-flight status deduplication,
    rate-limit-aware retry/backoff, and strict separation of health vs Gatekeeper auth.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = DEFAULT_OIS_TIMEOUT_SECONDS,
        shadow_mode: Optional[bool] = None,
        max_retries: int = DEFAULT_OIS_MAX_RETRIES,
        status_cache_ttl: Optional[float] = None,
        retry_base_delay: Optional[float] = None,
        retry_max_delay: Optional[float] = None,
        startup_deadline: Optional[float] = None,
    ) -> None:
        self.base_url = (base_url or os.getenv("TAI_OIS_BASE_URL") or os.getenv("OIS_BASE_URL") or DEFAULT_OIS_BASE_URL).rstrip("/")
        self.api_key = api_key or os.getenv("TAI_OIS_API_KEY") or os.getenv("OIS_API_KEY") or DEFAULT_OIS_API_KEY
        self.timeout = float(os.getenv("TAI_OIS_TIMEOUT", str(timeout)))

        self.status_cache_ttl = float(
            status_cache_ttl
            if status_cache_ttl is not None
            else os.getenv("TAI_OIS_STATUS_CACHE_TTL_SECONDS", str(DEFAULT_OIS_STATUS_CACHE_TTL_SECONDS))
        )
        self.retry_base_delay = float(
            retry_base_delay
            if retry_base_delay is not None
            else os.getenv("TAI_OIS_RETRY_BASE_DELAY_SECONDS", str(DEFAULT_OIS_RETRY_BASE_DELAY_SECONDS))
        )
        self.retry_max_delay = float(
            retry_max_delay
            if retry_max_delay is not None
            else os.getenv("TAI_OIS_RETRY_MAX_DELAY_SECONDS", str(DEFAULT_OIS_RETRY_MAX_DELAY_SECONDS))
        )
        self.startup_deadline = float(
            startup_deadline
            if startup_deadline is not None
            else os.getenv("TAI_OIS_STARTUP_DEADLINE_SECONDS", str(DEFAULT_OIS_STARTUP_DEADLINE_SECONDS))
        )

        # Check shadow mode configuration
        env_shadow = os.getenv("TAI_OIS_SHADOW_MODE", "").strip().lower()
        if shadow_mode is not None:
            self.shadow_mode = shadow_mode
        else:
            self.shadow_mode = env_shadow in ("1", "true", "yes", "on")

        # Configure resilient session: never multiply GET health/status probes via urllib3
        # connection or status retries (status/startup probes handle bounded backoff explicitly).
        self.session = requests.Session()
        retries = Retry(
            total=max_retries,
            connect=0,
            read=0,
            backoff_factor=0.3,
            status_forcelist=[502, 503, 504],
            allowed_methods=frozenset(["POST"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retries)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

        # Centralized single-flight, cache, and rate-limit cooldown state
        self._status_lock = threading.RLock()
        self._cached_status: Optional[Dict[str, Any]] = None
        self._cached_status_at: float = 0.0
        self._cached_health: Optional[Dict[str, Any]] = None
        self._cached_health_at: float = 0.0
        self._last_gatekeeper_state: Optional[str] = None
        self._rate_limit_until: float = 0.0
        self._rate_limit_retry_after: float = 0.0
        self._consecutive_429: int = 0
        self._inflight_status_future: Optional[concurrent.futures.Future] = None
        self._inflight_health_future: Optional[concurrent.futures.Future] = None
        self._inflight_startup_future: Optional[concurrent.futures.Future] = None
        self._tls = threading.local()

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "TAI-OIS-Client/2.0",
        }
        if self.api_key:
            headers["X-OIS-API-KEY"] = self.api_key
        return headers

    # -----------------------------------------------------------------------
    # Centralized Cache, Cooldown & Telemetry Helpers
    # -----------------------------------------------------------------------

    def invalidate_status_cache(self, reason: str = "", clear_rate_limit: bool = False) -> None:
        """Invalidate cached health/status verification so stale state is never reused."""
        with self._status_lock:
            had_cache = (self._cached_status is not None) or (self._cached_health is not None)
            self._cached_status = None
            self._cached_status_at = 0.0
            self._cached_health = None
            self._cached_health_at = 0.0
            if clear_rate_limit:
                self._rate_limit_until = 0.0
                self._rate_limit_retry_after = 0.0
                self._consecutive_429 = 0
            if reason and had_cache:
                logger.info(f"[OIS_CACHE] Invalidated cached Gatekeeper status: {reason}")

    def get_cached_status(self) -> Optional[Dict[str, Any]]:
        """
        Return fresh in-memory cached OIS status or active rate-limit state without
        performing any network I/O. Never returns stale cached status past TTL.
        """
        with self._status_lock:
            now = time.monotonic()
            if self._rate_limit_until > now:
                remaining = max(0.0, self._rate_limit_until - now)
                return self._build_rate_limited_status(retry_after=remaining, cached=True)
            if self._cached_status is not None and (now - self._cached_status_at) < self.status_cache_ttl:
                cached = dict(self._cached_status)
                cached["cached"] = True
                cached["cache_age_seconds"] = round(now - self._cached_status_at, 2)
                return cached
        return None

    def _record_rate_limit(
        self,
        endpoint: str,
        headers: Optional[Mapping[str, Any]] = None,
        attempt: Optional[int] = None,
    ) -> Tuple[float, bool]:
        """Record HTTP 429 rate-limit telemetry, compute delay, and set shared cooldown."""
        with self._status_lock:
            self._consecutive_429 += 1
            eff_attempt = attempt if attempt is not None else (self._consecutive_429 - 1)
            parsed_ra, from_header = parse_retry_after(headers, max_delay=self.retry_max_delay)
            if parsed_ra is not None and parsed_ra > 0:
                delay = parsed_ra
            else:
                delay = compute_backoff_with_jitter(
                    attempt=eff_attempt,
                    base_delay=self.retry_base_delay,
                    max_delay=self.retry_max_delay,
                )
            now = time.monotonic()
            self._rate_limit_until = max(self._rate_limit_until, now + delay)
            self._rate_limit_retry_after = delay
            self._last_gatekeeper_state = GatekeeperState.RATE_LIMITED.value
            self.invalidate_status_cache(reason=f"HTTP 429 on {endpoint}", clear_rate_limit=False)
            consecutive = self._consecutive_429

        logger.warning(
            f"[OIS_RATE_LIMIT] event=HTTP_429 endpoint={endpoint} "
            f"retry_after={delay:.2f}s retry_after_header={from_header} "
            f"consecutive_429={consecutive} base_url={self.base_url}"
        )
        return delay, from_header

    def _build_rate_limited_status(
        self,
        retry_after: float,
        cached: bool = False,
        health_ok: Optional[bool] = None,
    ) -> Dict[str, Any]:
        safe_ra = max(0.0, round(float(retry_after), 2))
        payload: Dict[str, Any] = {
            "connected": False,
            "gatekeeper_verified": False,
            "gatekeeper_state": GatekeeperState.RATE_LIMITED.value,
            "status": "HTTP_429",
            "service_status": "RATE_LIMITED",
            "error_category": "RATE_LIMITED",
            "rate_limited": True,
            "retry_after": safe_ra,
            "http_status": 429,
            "cached": cached,
            "checked_at": time.time(),
            "error": f"OIS Gatekeeper temporarily rate-limited (HTTP 429). Retry after {safe_ra:.1f}s.",
        }
        if health_ok is not None:
            payload["health_ok"] = bool(health_ok)
        return payload

    def _build_error_status(
        self,
        gatekeeper_state: GatekeeperState,
        status_label: str,
        service_status: str,
        error_category: str,
        error: str,
        http_status: Optional[int] = None,
        health_ok: Optional[bool] = None,
        verification_inconclusive: bool = False,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "connected": False,
            "gatekeeper_verified": False,
            "gatekeeper_state": gatekeeper_state.value,
            "status": status_label,
            "service_status": service_status,
            "error_category": error_category,
            "rate_limited": False,
            "http_status": http_status,
            "verification_inconclusive": verification_inconclusive,
            "cached": False,
            "checked_at": time.time(),
            "error": error,
        }
        if health_ok is not None:
            payload["health_ok"] = bool(health_ok)
        if extra:
            payload.update(extra)
        return payload

    # -----------------------------------------------------------------------
    # Mandatory Fresh Security Decisions (NEVER cached)
    # -----------------------------------------------------------------------

    def check_creator(
        self,
        email: str,
        account_id: Optional[int] = None,
        creator_id: Optional[int] = None,
        skip_scan_check: bool = False,
    ) -> OISDecision:
        """
        Check if creator is eligible for outreach across all Titan accounts.
        FAIL-CLOSED: If OIS is unreachable or rate-limited, returns allowed=False.
        Never reads or returns a cached authorization decision.
        """
        clean_email = (email or "").strip().lower()
        if not clean_email:
            return OISDecision(
                allowed=False,
                decision="BLOCKED",
                reason="Invalid creator email address (empty).",
                suggested_action="ABORT",
            )

        url = f"{self.base_url}/api/v1/gatekeeper/check-creator"
        payload = {
            "creator_email": clean_email,
            "account_id": account_id,
            "creator_id": creator_id,
            "skip_scan_check": skip_scan_check,
        }

        try:
            resp = self.session.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 200:
                data = resp.json()
                decision = OISDecision(
                    allowed=data.get("allowed", False),
                    decision=data.get("decision", "BLOCKED"),
                    reason=data.get("reason", "No reason provided by OIS"),
                    suggested_action=data.get("suggested_action", "SKIP"),
                    reservation_token=data.get("reservation_token"),
                    reservation_id=data.get("reservation_id"),
                    contact_history=data.get("contact_history", []),
                    matched_identifiers=data.get("matched_identifiers", []),
                    details=data.get("details", {}),
                    shadow_mode_active=False,
                )

                if self.shadow_mode and not decision.allowed:
                    raw_env = (os.getenv("ENVIRONMENT") or os.getenv("TAI_ENV") or "production").strip().lower()
                    is_production = raw_env not in ("test", "development", "dev")
                    if is_production:
                        logger.critical(
                            f"[OIS_SHADOW_MODE_REJECTED] Shadow mode cannot override BLOCKED decision in production mode for '{clean_email}'! Enforcing fail-closed."
                        )
                        return decision
                    logger.warning(
                        f"[OIS_SHADOW_MODE] Creator '{clean_email}' WOULD_BE_BLOCKED [{decision.decision}]: "
                        f"{decision.reason}. Shadow mode permitting outreach in {raw_env} mode."
                    )
                    return OISDecision(
                        allowed=True,
                        decision=decision.decision,
                        reason=f"[SHADOW_MODE] Would block: {decision.reason}",
                        suggested_action="PROCEED",
                        contact_history=decision.contact_history,
                        matched_identifiers=decision.matched_identifiers,
                        details=decision.details,
                        shadow_mode_active=True,
                    )

                return decision

            elif resp.status_code == 429:
                delay, _ = self._record_rate_limit(url, getattr(resp, "headers", None))
                err_msg = f"OIS Gatekeeper temporarily rate-limited (HTTP 429). Retry after {delay:.1f}s."
                return self._fail_closed_decision(clean_email, err_msg)
            elif resp.status_code in (401, 403):
                self.invalidate_status_cache(f"HTTP {resp.status_code} on check_creator")
                err_msg = f"OIS Authentication Failed: Invalid API key (HTTP {resp.status_code})"
                logger.error(f"[OIS_CLIENT] {err_msg}")
                return self._fail_closed_decision(clean_email, err_msg)
            else:
                self.invalidate_status_cache(f"HTTP {resp.status_code} on check_creator")
                err_msg = f"OIS Gatekeeper returned HTTP {resp.status_code}: {resp.text}"
                logger.error(f"[OIS_CLIENT] {err_msg}")
                return self._fail_closed_decision(clean_email, err_msg)

        except Exception as exc:
            self.invalidate_status_cache(f"Connection failure on check_creator: {exc}")
            err_msg = f"OIS Gatekeeper connection failed: {exc}"
            logger.error(f"[OIS_CLIENT] {err_msg}")
            return self._fail_closed_decision(clean_email, err_msg)

    def reserve_creator(
        self,
        email: str,
        account_id: int,
        operation_id: str,
        ttl_minutes: int = 30,
        video_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        skip_scan_check: bool = False,
    ) -> OISReservationResult:
        """
        Atomically reserve a creator for outreach under a time-bounded lease.
        FAIL-CLOSED: If OIS is unreachable or rate-limited, returns allowed=False.
        Never reads or returns a cached reservation decision.
        """
        clean_email = (email or "").strip().lower()
        norm_acc_id = normalize_account_identifier(account_id)
        url = f"{self.base_url}/api/v1/gatekeeper/reserve-creator"
        payload = {
            "creator_email": clean_email,
            "account_id": norm_acc_id,
            "operation_id": operation_id,
            "ttl_minutes": ttl_minutes,
            "target_video_id": video_id,
            "metadata": metadata or {},
            "skip_scan_check": skip_scan_check,
        }

        try:
            resp = self.session.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 200:
                data = resp.json()
                res = OISReservationResult(
                    allowed=data.get("allowed", False),
                    decision=data.get("decision", "BLOCKED"),
                    reason=data.get("reason", "No reason provided"),
                    suggested_action=data.get("suggested_action", "SKIP"),
                    reservation_token=data.get("reservation_token"),
                    reservation_id=data.get("reservation_id"),
                    expires_at=data.get("expires_at"),
                    operation_id=operation_id,
                    details=data.get("details", {}),
                    shadow_mode_active=False,
                )

                if self.shadow_mode and not res.allowed:
                    raw_env = (os.getenv("ENVIRONMENT") or os.getenv("TAI_ENV") or "production").strip().lower()
                    is_production = raw_env not in ("test", "development", "dev")
                    if is_production:
                        logger.critical(
                            f"[OIS_SHADOW_MODE_REJECTED] Shadow mode cannot override BLOCKED reservation in production mode for '{clean_email}'! Enforcing fail-closed."
                        )
                        return res
                    logger.warning(
                        f"[OIS_SHADOW_MODE] Reservation for '{clean_email}' WOULD_BE_BLOCKED [{res.decision}]: "
                        f"{res.reason}. Shadow mode permitting operation in {raw_env} mode."
                    )
                    return OISReservationResult(
                        allowed=True,
                        decision=res.decision,
                        reason=f"[SHADOW_MODE] Would reject reservation: {res.reason}",
                        suggested_action="PROCEED",
                        reservation_token=f"shadow_token_{operation_id}",
                        operation_id=operation_id,
                        shadow_mode_active=True,
                    )

                return res

            elif resp.status_code == 429:
                delay, _ = self._record_rate_limit(url, getattr(resp, "headers", None))
                err_msg = f"OIS Gatekeeper temporarily rate-limited (HTTP 429). Retry after {delay:.1f}s."
                return self._fail_closed_reservation(clean_email, operation_id, err_msg)
            elif resp.status_code in (401, 403):
                self.invalidate_status_cache(f"HTTP {resp.status_code} on reserve_creator")
                err_msg = f"OIS Authentication Failed: Invalid API key (HTTP {resp.status_code})"
                logger.error(f"[OIS_CLIENT] {err_msg}")
                return self._fail_closed_reservation(clean_email, operation_id, err_msg)
            else:
                self.invalidate_status_cache(f"HTTP {resp.status_code} on reserve_creator")
                err_msg = f"OIS Gatekeeper returned HTTP {resp.status_code}: {resp.text}"
                logger.error(f"[OIS_CLIENT] {err_msg}")
                return self._fail_closed_reservation(clean_email, operation_id, err_msg)

        except Exception as exc:
            self.invalidate_status_cache(f"Connection failure on reserve_creator: {exc}")
            err_msg = f"OIS Gatekeeper connection failed: {exc}"
            logger.error(f"[OIS_CLIENT] {err_msg}")
            return self._fail_closed_reservation(clean_email, operation_id, err_msg)

    def confirm_outreach(
        self,
        identifier: str,
        account_id: int,
        email: str,
        message_id: Optional[str] = None,
        draft_uid: Optional[str] = None,
        folder: str = "Drafts",
        subject: Optional[str] = None,
        video_id: Optional[str] = None,
    ) -> OISConfirmResult:
        """
        Record verified outreach completion into OIS Central Registry.
        """
        clean_email = (email or "").strip().lower()
        norm_acc_id = normalize_account_identifier(account_id)
        url = f"{self.base_url}/api/v1/gatekeeper/confirm-outreach"
        payload = {
            "identifier": identifier,
            "account_id": norm_acc_id,
            "recipient_email": clean_email,
            "message_id": message_id,
            "draft_uid": str(draft_uid) if draft_uid is not None else None,
            "folder": folder,
            "subject": subject,
            "target_video_id": video_id,
        }

        try:
            resp = self.session.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 200:
                data = resp.json()
                return OISConfirmResult(
                    confirmed=data.get("confirmed", False),
                    status=data.get("status", "CONFIRMED"),
                    folder=data.get("folder", folder),
                    record_id=data.get("record_id"),
                    reservation_id=data.get("reservation_id"),
                    account_id=account_id,
                    recipient_email=clean_email,
                    error=data.get("error"),
                )
            elif resp.status_code == 429:
                delay, _ = self._record_rate_limit(url, getattr(resp, "headers", None))
                return OISConfirmResult(
                    confirmed=False,
                    status="RATE_LIMITED",
                    error=f"HTTP 429: Rate limited. Retry after {delay:.1f}s",
                )
            else:
                self.invalidate_status_cache(f"HTTP {resp.status_code} on confirm_outreach")
                logger.error(f"[OIS_CLIENT] confirm_outreach failed (HTTP {resp.status_code}): {resp.text}")
                return OISConfirmResult(
                    confirmed=False,
                    status="FAILED",
                    error=f"HTTP {resp.status_code}: {resp.text}",
                )
        except Exception as exc:
            self.invalidate_status_cache(f"Network error on confirm_outreach: {exc}")
            logger.error(f"[OIS_CLIENT] confirm_outreach network exception: {exc}")
            return OISConfirmResult(
                confirmed=False,
                status="FAILED",
                error=str(exc),
            )

    def release_reservation(
        self,
        identifier: str,
        reason: str = "OPERATION_FAILED",
    ) -> bool:
        """
        Release a reservation upon failed or cancelled operation.
        """
        if not identifier:
            return False

        url = f"{self.base_url}/api/v1/gatekeeper/release-reservation"
        payload = {
            "identifier": identifier,
            "reason": reason,
        }

        try:
            resp = self.session.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 200:
                return bool(resp.json().get("released", False))
            if resp.status_code == 429:
                self._record_rate_limit(url, getattr(resp, "headers", None))
            return False
        except Exception as exc:
            logger.warning(f"[OIS_CLIENT] release_reservation failed: {exc}")
            return False

    def report_uncertain_send(
        self,
        identifier: str,
        account_id: Union[int, str],
        email: str,
        message_id: Optional[str] = None,
        reason: str = "TIMEOUT_DURING_SEND",
    ) -> Dict[str, Any]:
        """Reports ambiguous delivery outcome (e.g., SMTP timeout) to lock creator in UNCERTAIN_SEND."""
        clean_email = (email or "").strip().lower()
        norm_acc_id = normalize_account_identifier(account_id)
        url = f"{self.base_url}/api/v1/gatekeeper/report-uncertain-send"
        payload = {
            "identifier": identifier,
            "account_id": norm_acc_id,
            "recipient_email": clean_email,
            "message_id": message_id,
            "reason": reason,
        }
        try:
            resp = self.session.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429:
                self._record_rate_limit(url, getattr(resp, "headers", None))
            return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text}"}
        except Exception as exc:
            logger.error(f"[OIS_CLIENT] report_uncertain_send failed: {exc}")
            return {"success": False, "error": str(exc)}

    def reconcile_send(
        self,
        identifier: str,
        account_id: Union[int, str],
        email: str,
        confirmed_delivered: bool,
        message_id: Optional[str] = None,
        draft_uid: Optional[str] = None,
        subject: Optional[str] = None,
        video_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Reconciles uncertain send following IMAP Sent-folder verification."""
        clean_email = (email or "").strip().lower()
        norm_acc_id = normalize_account_identifier(account_id)
        url = f"{self.base_url}/api/v1/gatekeeper/reconcile-send"
        payload = {
            "identifier": identifier,
            "account_id": norm_acc_id,
            "recipient_email": clean_email,
            "confirmed_delivered": confirmed_delivered,
            "message_id": message_id,
            "draft_uid": str(draft_uid) if draft_uid is not None else None,
            "subject": subject,
            "target_video_id": video_id,
        }
        try:
            resp = self.session.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429:
                self._record_rate_limit(url, getattr(resp, "headers", None))
            return {"reconciled": False, "error": f"HTTP {resp.status_code}: {resp.text}"}
        except Exception as exc:
            logger.error(f"[OIS_CLIENT] reconcile_send failed: {exc}")
            return {"reconciled": False, "error": str(exc)}

    def check_operation(self, operation_id: str) -> Optional[Dict[str, Any]]:
        """Query state and outcome of an existing operation by idempotency key."""
        if not operation_id:
            return None
        url = f"{self.base_url}/api/v1/gatekeeper/check-operation/{operation_id}"
        try:
            resp = self.session.get(url, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429:
                self._record_rate_limit(url, getattr(resp, "headers", None))
            return None
        except Exception:
            return None

    # -----------------------------------------------------------------------
    # Separated Health Probe (/health & /api/v1/health; NEVER GET /)
    # -----------------------------------------------------------------------

    def check_health(
        self,
        force: bool = False,
        include_api_health: bool = False,
        retry_on_429: bool = False,
        retry_on_connection_error: bool = False,
        max_attempts: int = 2,
        deadline_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Perform a bounded OIS service health check on documented /health (and optionally /api/v1/health).
        NEVER requests root '/'.
        NEVER marks Gatekeeper READY based solely on HTTP 200 from /health (returns CONNECTED at most).
        """
        with self._status_lock:
            now = time.monotonic()
            if getattr(self._tls, "in_health", False):
                return {
                    "health_ok": False,
                    "connected": False,
                    "state": GatekeeperState.VERIFYING.value,
                    "error_category": "RECURSIVE_CHECK",
                    "error": "Recursive OIS health check prevented.",
                }
            if self._rate_limit_until > now:
                remaining = max(0.0, round(self._rate_limit_until - now, 2))
                return {
                    "health_ok": False,
                    "connected": False,
                    "state": GatekeeperState.RATE_LIMITED.value,
                    "http_status": 429,
                    "rate_limited": True,
                    "retry_after": remaining,
                    "error_category": "RATE_LIMITED",
                    "error": f"OIS temporarily rate-limited. Retry after {remaining:.1f}s.",
                }
            if (
                not force
                and not include_api_health
                and self._cached_health is not None
                and (now - self._cached_health_at) < self.status_cache_ttl
            ):
                cached = dict(self._cached_health)
                cached["cached"] = True
                return cached
            if self._inflight_health_future is not None:
                future = self._inflight_health_future
                is_owner = False
            else:
                future = concurrent.futures.Future()
                self._inflight_health_future = future
                is_owner = True

        if not is_owner:
            return dict(future.result())

        self._tls.in_health = True
        try:
            res = self._fetch_health_live(
                force=force,
                include_api_health=include_api_health,
                retry_on_429=retry_on_429,
                retry_on_connection_error=retry_on_connection_error,
                max_attempts=max_attempts,
                deadline_ts=deadline_ts,
            )
            future.set_result(res)
            return dict(res)
        except Exception as exc:
            err_res = {
                "health_ok": False,
                "connected": False,
                "state": GatekeeperState.UNAVAILABLE.value,
                "error_category": "EXCEPTION",
                "error": str(exc),
            }
            future.set_result(err_res)
            return dict(err_res)
        finally:
            self._tls.in_health = False
            with self._status_lock:
                if self._inflight_health_future is future:
                    self._inflight_health_future = None

    def _fetch_health_live(
        self,
        force: bool,
        include_api_health: bool,
        retry_on_429: bool,
        retry_on_connection_error: bool,
        max_attempts: int,
        deadline_ts: Optional[float],
    ) -> Dict[str, Any]:
        health_url = f"{self.base_url}/health"
        api_health_url = f"{self.base_url}/api/v1/health"
        attempts = max(1, int(max_attempts))
        requests_made = 0

        health_data: Dict[str, Any] = {}
        reused_root_health = False
        if not force:
            with self._status_lock:
                if self._cached_health is not None and (time.monotonic() - self._cached_health_at) < self.status_cache_ttl:
                    if include_api_health and self._cached_health.get("api_health"):
                        cached = dict(self._cached_health)
                        cached["cached"] = True
                        return cached
                    health_data = dict(self._cached_health.get("data", {}))
                    reused_root_health = bool(health_data)

        for att in range(0 if reused_root_health else attempts):
            if deadline_ts is not None and time.monotonic() >= deadline_ts:
                return {
                    "health_ok": False,
                    "connected": False,
                    "state": GatekeeperState.UNAVAILABLE.value,
                    "error_category": "TIMEOUT",
                    "error": "Startup deadline exceeded before /health verification completed.",
                    "requests_made": requests_made,
                }

            try:
                req_timeout = self.timeout
                if deadline_ts is not None:
                    req_timeout = max(0.2, min(self.timeout, deadline_ts - time.monotonic()))
                requests_made += 1
                resp = self.session.get(health_url, headers=self._headers(), timeout=req_timeout)

                if resp.status_code == 200:
                    try:
                        health_data = resp.json()
                    except Exception:
                        health_data = {}

                    # Reject unrelated services masquerading on the port
                    proj = health_data.get("project")
                    if isinstance(proj, str) and proj and ("Outreach Integrity System" not in proj and "OIS" not in proj):
                        return {
                            "health_ok": False,
                            "connected": False,
                            "state": GatekeeperState.BLOCKED.value,
                            "http_status": 200,
                            "error_category": "UNRECOGNIZED_SERVICE",
                            "error": f"UNKNOWN_PROJECT_{proj}",
                            "data": health_data,
                            "requests_made": requests_made,
                        }

                    svc_st = str(health_data.get("status", "")).lower()
                    if svc_st not in ("healthy", "online"):
                        reason = f"UNKNOWN_PROJECT_{proj}" if proj else f"Health status is {health_data.get('status')}"
                        return {
                            "health_ok": False,
                            "connected": False,
                            "state": GatekeeperState.UNAVAILABLE.value,
                            "http_status": 200,
                            "error_category": "UNHEALTHY",
                            "error": reason,
                            "data": health_data,
                            "requests_made": requests_made,
                        }
                    break

                elif resp.status_code == 429:
                    delay, _ = self._record_rate_limit(health_url, getattr(resp, "headers", None), attempt=att)
                    if not retry_on_429 or att >= attempts - 1:
                        return {
                            "health_ok": False,
                            "connected": False,
                            "state": GatekeeperState.RATE_LIMITED.value,
                            "http_status": 429,
                            "rate_limited": True,
                            "retry_after": round(delay, 2),
                            "error_category": "RATE_LIMITED",
                            "error": f"HTTP_429 on /health (retry after {delay:.1f}s)",
                            "requests_made": requests_made,
                        }
                    if deadline_ts is not None and (time.monotonic() + delay) >= deadline_ts:
                        return {
                            "health_ok": False,
                            "connected": False,
                            "state": GatekeeperState.RATE_LIMITED.value,
                            "http_status": 429,
                            "rate_limited": True,
                            "retry_after": round(delay, 2),
                            "error_category": "RATE_LIMITED",
                            "error": f"HTTP_429 on /health; retry delay ({delay:.1f}s) exceeds startup deadline",
                            "requests_made": requests_made,
                        }
                    time.sleep(delay)
                    continue

                elif resp.status_code in (401, 403):
                    self.invalidate_status_cache(f"HTTP {resp.status_code} on /health")
                    return {
                        "health_ok": False,
                        "connected": False,
                        "state": GatekeeperState.AUTHENTICATION_REQUIRED.value,
                        "http_status": resp.status_code,
                        "error_category": "AUTHENTICATION_REQUIRED",
                        "error": f"HTTP_{resp.status_code} on /health",
                        "requests_made": requests_made,
                    }

                else:
                    self.invalidate_status_cache(f"HTTP {resp.status_code} on /health")
                    return {
                        "health_ok": False,
                        "connected": False,
                        "state": GatekeeperState.UNAVAILABLE.value,
                        "http_status": resp.status_code,
                        "error_category": "BACKEND_FAILURE" if resp.status_code >= 500 else "HTTP_ERROR",
                        "error": f"HTTP_{resp.status_code} on /health",
                        "requests_made": requests_made,
                    }

            except requests.exceptions.Timeout as exc:
                self.invalidate_status_cache(f"Timeout on /health: {exc}")
                return {
                    "health_ok": False,
                    "connected": False,
                    "state": GatekeeperState.UNAVAILABLE.value,
                    "error_category": "TIMEOUT",
                    "verification_inconclusive": True,
                    "error": f"TIMEOUT: {exc}",
                    "requests_made": requests_made,
                }
            except requests.exceptions.RequestException as exc:
                self.invalidate_status_cache(f"Connection failure on /health: {exc}")
                if retry_on_connection_error and att < attempts - 1 and deadline_ts is not None:
                    delay = compute_backoff_with_jitter(att, base_delay=min(0.5, self.retry_base_delay), max_delay=2.0)
                    if time.monotonic() + delay < deadline_ts:
                        time.sleep(delay)
                        continue
                return {
                    "health_ok": False,
                    "connected": False,
                    "state": GatekeeperState.UNAVAILABLE.value,
                    "error_category": "CONNECTION_REFUSED",
                    "error": f"CONNECTION_FAILED_{exc}",
                    "requests_made": requests_made,
                }

        api_health_data: Dict[str, Any] = {}
        db_connected: Optional[bool] = health_data.get("database_connected")
        if include_api_health:
            try:
                req_timeout = self.timeout
                if deadline_ts is not None:
                    req_timeout = max(0.2, min(self.timeout, deadline_ts - time.monotonic()))
                requests_made += 1
                resp2 = self.session.get(api_health_url, headers=self._headers(), timeout=req_timeout)
                if resp2.status_code == 200:
                    api_health_data = resp2.json()
                    db_connected = bool(api_health_data.get("database_connected", False))
                    if not db_connected:
                        self.invalidate_status_cache("OIS database disconnected")
                        return {
                            "health_ok": False,
                            "connected": True,
                            "state": GatekeeperState.UNAVAILABLE.value,
                            "http_status": 200,
                            "database_connected": False,
                            "error_category": "DATABASE_DISCONNECTED",
                            "error": "OIS database is disconnected",
                            "data": health_data,
                            "api_health": api_health_data,
                            "requests_made": requests_made,
                        }
                elif resp2.status_code == 429:
                    delay, _ = self._record_rate_limit(api_health_url, getattr(resp2, "headers", None))
                    return {
                        "health_ok": False,
                        "connected": False,
                        "state": GatekeeperState.RATE_LIMITED.value,
                        "http_status": 429,
                        "rate_limited": True,
                        "retry_after": round(delay, 2),
                        "error_category": "RATE_LIMITED",
                        "error": f"HTTP_429 on /api/v1/health (retry after {delay:.1f}s)",
                        "data": health_data,
                        "requests_made": requests_made,
                    }
                else:
                    return {
                        "health_ok": False,
                        "connected": False,
                        "state": GatekeeperState.UNAVAILABLE.value,
                        "http_status": resp2.status_code,
                        "error_category": "BACKEND_FAILURE" if resp2.status_code >= 500 else "HTTP_ERROR",
                        "error": f"/api/v1/health failed: HTTP_{resp2.status_code}",
                        "data": health_data,
                        "requests_made": requests_made,
                    }
            except requests.exceptions.Timeout as exc:
                return {
                    "health_ok": False,
                    "connected": False,
                    "state": GatekeeperState.UNAVAILABLE.value,
                    "error_category": "TIMEOUT",
                    "verification_inconclusive": True,
                    "error": f"/api/v1/health timeout: {exc}",
                    "data": health_data,
                    "requests_made": requests_made,
                }
            except requests.exceptions.RequestException as exc:
                return {
                    "health_ok": False,
                    "connected": False,
                    "state": GatekeeperState.UNAVAILABLE.value,
                    "error_category": "CONNECTION_REFUSED",
                    "error": f"/api/v1/health connection error: {exc}",
                    "data": health_data,
                    "requests_made": requests_made,
                }

        result = {
            "health_ok": True,
            "connected": True,
            "state": GatekeeperState.CONNECTED.value,
            "http_status": 200,
            "database_connected": db_connected,
            "data": health_data,
            "api_health": api_health_data,
            "cached": False,
            "checked_at": time.time(),
            "requests_made": requests_made,
        }
        with self._status_lock:
            self._cached_health = dict(result)
            self._cached_health_at = time.monotonic()
        return result

    # -----------------------------------------------------------------------
    # Centralized Single-Flight Authoritative Gatekeeper Status Verification
    # -----------------------------------------------------------------------

    def get_status(
        self,
        force: bool = False,
        retry_on_429: bool = False,
        max_attempts: int = 3,
        deadline_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Probes OIS Gatekeeper service and scan health via /api/v1/gatekeeper/status.

        Guarantees:
        - Single-flight: Concurrent callers share one in-flight HTTP verification.
        - Short TTL cache: Caches successful READY state for `status_cache_ttl` seconds.
        - Immediate cache invalidation when OIS becomes unavailable, rate-limited, or changes state.
        - Rate-limit awareness: Honors Retry-After and shared cooldown window.
        - Recursion guard: Prevents recursive status/startup checks.
        """
        deadline_ts = (time.monotonic() + deadline_seconds) if deadline_seconds is not None else None

        with self._status_lock:
            now = time.monotonic()
            if getattr(self._tls, "in_status", False):
                return self._build_error_status(
                    gatekeeper_state=GatekeeperState.VERIFYING,
                    status_label="RECURSIVE_CHECK_BLOCKED",
                    service_status="VERIFYING",
                    error_category="RECURSIVE_CHECK",
                    error="Recursive Gatekeeper status check prevented.",
                )

            if self._rate_limit_until > now:
                remaining = max(0.0, self._rate_limit_until - now)
                return self._build_rate_limited_status(retry_after=remaining, cached=True)

            if (
                not force
                and self._cached_status is not None
                and (now - self._cached_status_at) < self.status_cache_ttl
            ):
                cached = dict(self._cached_status)
                cached["cached"] = True
                cached["cache_age_seconds"] = round(now - self._cached_status_at, 2)
                return cached

            if self._inflight_status_future is not None:
                future = self._inflight_status_future
                is_owner = False
            else:
                future = concurrent.futures.Future()
                self._inflight_status_future = future
                is_owner = True

        if not is_owner:
            return dict(future.result())

        self._tls.in_status = True
        try:
            result = self._fetch_status_live(
                retry_on_429=retry_on_429,
                max_attempts=max_attempts,
                deadline_ts=deadline_ts,
            )
            future.set_result(result)
            return dict(result)
        except Exception as exc:
            err_res = self._build_error_status(
                gatekeeper_state=GatekeeperState.UNAVAILABLE,
                status_label="DISCONNECTED",
                service_status="DISCONNECTED",
                error_category="EXCEPTION",
                error=str(exc),
            )
            future.set_result(err_res)
            return dict(err_res)
        finally:
            self._tls.in_status = False
            with self._status_lock:
                if self._inflight_status_future is future:
                    self._inflight_status_future = None

    def _fetch_status_live(
        self,
        retry_on_429: bool,
        max_attempts: int,
        deadline_ts: Optional[float],
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/api/v1/gatekeeper/status"
        attempts = max(1, int(max_attempts)) if retry_on_429 else 1

        for att in range(attempts):
            if deadline_ts is not None and time.monotonic() >= deadline_ts:
                self.invalidate_status_cache("Status check deadline reached")
                return self._build_error_status(
                    gatekeeper_state=GatekeeperState.UNVERIFIED,
                    status_label="DEADLINE_EXCEEDED",
                    service_status="UNVERIFIED",
                    error_category="TIMEOUT",
                    error="Gatekeeper verification deadline exceeded.",
                    verification_inconclusive=True,
                )

            try:
                req_timeout = self.timeout
                if deadline_ts is not None:
                    req_timeout = max(0.2, min(self.timeout, deadline_ts - time.monotonic()))
                resp = self.session.get(url, headers=self._headers(), timeout=req_timeout)

                if resp.status_code == 200:
                    try:
                        data = resp.json()
                    except Exception as json_exc:
                        self.invalidate_status_cache(f"Invalid JSON from Gatekeeper: {json_exc}")
                        return self._build_error_status(
                            gatekeeper_state=GatekeeperState.UNAVAILABLE,
                            status_label="INVALID_RESPONSE",
                            service_status="UNVERIFIED",
                            error_category="INVALID_RESPONSE",
                            error=f"Invalid JSON from /api/v1/gatekeeper/status: {json_exc}",
                            http_status=200,
                        )

                    if not isinstance(data, dict) or "service_status" not in data:
                        proj = data.get("project") if isinstance(data, dict) else None
                        err_reason = f"UNKNOWN_PROJECT_{proj}" if proj else "Missing service_status in Gatekeeper response"
                        self.invalidate_status_cache(err_reason)
                        return self._build_error_status(
                            gatekeeper_state=GatekeeperState.BLOCKED,
                            status_label="UNRECOGNIZED_SERVICE",
                            service_status="BLOCKED",
                            error_category="UNRECOGNIZED_SERVICE",
                            error=err_reason,
                            http_status=200,
                            extra={"raw_response": data} if isinstance(data, dict) else None,
                        )

                    svc_status = str(data.get("service_status", "")).upper()
                    if svc_status == "HEALTHY":
                        enriched = dict(data)
                        enriched.update({
                            "connected": True,
                            "gatekeeper_verified": True,
                            "gatekeeper_state": GatekeeperState.READY.value,
                            "http_status": 200,
                            "rate_limited": False,
                            "cached": False,
                            "checked_at": time.time(),
                        })
                        with self._status_lock:
                            prev = self._last_gatekeeper_state
                            self._last_gatekeeper_state = GatekeeperState.READY.value
                            self._consecutive_429 = 0
                            self._rate_limit_until = 0.0
                            self._rate_limit_retry_after = 0.0
                            self._cached_status = dict(enriched)
                            self._cached_status_at = time.monotonic()
                            if prev and prev != GatekeeperState.READY.value:
                                logger.info(f"[OIS_STATE] Gatekeeper state transitioned {prev} -> READY")
                        return enriched

                    elif svc_status in ("STARTING", "INITIALIZING", "VERIFYING"):
                        self.invalidate_status_cache(f"Gatekeeper state {svc_status}")
                        with self._status_lock:
                            self._last_gatekeeper_state = GatekeeperState.VERIFYING.value
                        return self._build_error_status(
                            gatekeeper_state=GatekeeperState.VERIFYING,
                            status_label=svc_status,
                            service_status=svc_status,
                            error_category="INITIALIZING",
                            error=f"OIS Gatekeeper is {svc_status}",
                            http_status=200,
                            extra={k: v for k, v in data.items() if k not in ("connected", "gatekeeper_verified", "gatekeeper_state")},
                        )

                    else:
                        self.invalidate_status_cache(f"Gatekeeper state {svc_status}")
                        with self._status_lock:
                            self._last_gatekeeper_state = GatekeeperState.BLOCKED.value
                        return self._build_error_status(
                            gatekeeper_state=GatekeeperState.BLOCKED,
                            status_label=f"GATEKEEPER_{svc_status or 'BLOCKED'}",
                            service_status=svc_status or "BLOCKED",
                            error_category="GATEKEEPER_BLOCKED",
                            error=f"OIS Gatekeeper service_status is {svc_status or 'UNKNOWN'}",
                            http_status=200,
                            extra={k: v for k, v in data.items() if k not in ("connected", "gatekeeper_verified", "gatekeeper_state")},
                        )

                elif resp.status_code == 429:
                    delay, _ = self._record_rate_limit(url, getattr(resp, "headers", None), attempt=att)
                    if not retry_on_429 or att >= attempts - 1:
                        return self._build_rate_limited_status(retry_after=delay, cached=False)
                    if deadline_ts is not None and (time.monotonic() + delay) >= deadline_ts:
                        return self._build_rate_limited_status(retry_after=delay, cached=False)
                    time.sleep(delay)
                    continue

                elif resp.status_code in (401, 403):
                    self.invalidate_status_cache(f"HTTP {resp.status_code} on Gatekeeper status")
                    with self._status_lock:
                        self._last_gatekeeper_state = GatekeeperState.AUTHENTICATION_REQUIRED.value
                    logger.error(f"[OIS_AUTH_ERROR] Gatekeeper returned HTTP {resp.status_code}")
                    return self._build_error_status(
                        gatekeeper_state=GatekeeperState.AUTHENTICATION_REQUIRED,
                        status_label=f"HTTP_{resp.status_code}",
                        service_status="AUTHENTICATION_REQUIRED",
                        error_category="AUTHENTICATION_REQUIRED",
                        error=f"OIS Authentication/Authorization failure (HTTP {resp.status_code})",
                        http_status=resp.status_code,
                    )

                elif 500 <= resp.status_code < 600:
                    self.invalidate_status_cache(f"HTTP {resp.status_code} backend failure")
                    with self._status_lock:
                        self._last_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
                    logger.error(f"[OIS_BACKEND_ERROR] Gatekeeper returned HTTP {resp.status_code}")
                    return self._build_error_status(
                        gatekeeper_state=GatekeeperState.UNAVAILABLE,
                        status_label=f"HTTP_{resp.status_code}",
                        service_status="BACKEND_FAILURE",
                        error_category="BACKEND_FAILURE",
                        error=f"OIS backend failure (HTTP {resp.status_code})",
                        http_status=resp.status_code,
                    )

                else:
                    self.invalidate_status_cache(f"HTTP {resp.status_code} on Gatekeeper status")
                    with self._status_lock:
                        self._last_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
                    return self._build_error_status(
                        gatekeeper_state=GatekeeperState.UNAVAILABLE,
                        status_label=f"HTTP_{resp.status_code}",
                        service_status="DEGRADED",
                        error_category="HTTP_ERROR",
                        error=f"OIS Gatekeeper returned HTTP {resp.status_code}",
                        http_status=resp.status_code,
                    )

            except requests.exceptions.Timeout as exc:
                self.invalidate_status_cache(f"Timeout on Gatekeeper status: {exc}")
                with self._status_lock:
                    self._last_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
                logger.warning(f"[OIS_TIMEOUT] Gatekeeper status timed out: {exc}")
                return self._build_error_status(
                    gatekeeper_state=GatekeeperState.UNAVAILABLE,
                    status_label="TIMEOUT",
                    service_status="UNVERIFIED",
                    error_category="TIMEOUT",
                    error=f"OIS verification timed out (inconclusive): {exc}",
                    verification_inconclusive=True,
                )

            except requests.exceptions.RequestException as exc:
                self.invalidate_status_cache(f"Connection failure on Gatekeeper status: {exc}")
                with self._status_lock:
                    self._last_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
                logger.warning(f"[OIS_UNAVAILABLE] Gatekeeper connection failed: {exc}")
                return self._build_error_status(
                    gatekeeper_state=GatekeeperState.UNAVAILABLE,
                    status_label="DISCONNECTED",
                    service_status="DISCONNECTED",
                    error_category="CONNECTION_REFUSED",
                    error=str(exc),
                )

        return self._build_rate_limited_status(retry_after=self.retry_base_delay, cached=False)

    # -----------------------------------------------------------------------
    # Deterministic Startup Verification Sequence (Part D)
    # -----------------------------------------------------------------------

    def verify_startup_gatekeeper(
        self,
        deadline_seconds: Optional[float] = None,
        include_api_health: bool = True,
        force: bool = False,
        max_status_attempts: int = 4,
    ) -> Dict[str, Any]:
        """
        Execute deterministic, bounded startup verification for OIS Gatekeeper:
        1. Deduplicate concurrent startup callers via single-flight future.
        2. Enforce recursion guard.
        3. Reuse cached READY verification if within TTL (and not forced).
        4. Respect shared 429 cooldown without sleeping past startup deadline.
        5. Perform bounded OIS health check (/health and optionally /api/v1/health).
        6. Verify authoritative Gatekeeper status (/api/v1/gatekeeper/status) with
           rate-limit-aware backoff.
        7. Never treat /health HTTP 200 as Gatekeeper READY. Preserve fail-closed.
        """
        deadline_budget = float(deadline_seconds if deadline_seconds is not None else self.startup_deadline)
        deadline_ts = time.monotonic() + max(0.1, deadline_budget)

        with self._status_lock:
            now = time.monotonic()
            if getattr(self._tls, "in_startup_verify", False):
                return {
                    "verified": False,
                    "is_healthy": False,
                    "is_synced": False,
                    "gatekeeper_state": GatekeeperState.VERIFYING.value,
                    "reason": "RECURSIVE_STARTUP_CHECK_PREVENTED",
                    "error": "Recursive startup verification call blocked.",
                    "details": {},
                    "cached": False,
                }

            if self._rate_limit_until > now:
                remaining = self._rate_limit_until - now
                if now + remaining >= deadline_ts:
                    return {
                        "verified": False,
                        "is_healthy": False,
                        "is_synced": False,
                        "gatekeeper_state": GatekeeperState.RATE_LIMITED.value,
                        "reason": f"GATEKEEPER_RATE_LIMITED_RETRY_AFTER_{remaining:.1f}S",
                        "error": f"OIS Gatekeeper is temporarily rate-limited (HTTP 429). Retry after {remaining:.1f}s.",
                        "retry_after": round(remaining, 2),
                        "details": {},
                        "cached": True,
                    }

            if (
                not force
                and self._cached_status is not None
                and (now - self._cached_status_at) < self.status_cache_ttl
                and self._cached_status.get("gatekeeper_state") == GatekeeperState.READY.value
            ):
                cached_gk = dict(self._cached_status)
                cached_gk["cached"] = True
                scan_health = str(cached_gk.get("scan_health", "")).upper()
                return {
                    "verified": True,
                    "is_healthy": True,
                    "is_synced": scan_health == "ALL_SYNCED",
                    "gatekeeper_state": GatekeeperState.READY.value,
                    "reason": "OIS_GATEKEEPER_VERIFIED",
                    "error": "",
                    "details": {
                        "root_health": dict(self._cached_health.get("data", {})) if self._cached_health else {},
                        "api_health": dict(self._cached_health.get("api_health", {})) if self._cached_health else {},
                        "gatekeeper_status": cached_gk,
                    },
                    "gatekeeper_status": cached_gk,
                    "cached": True,
                }

            if self._inflight_startup_future is not None:
                future = self._inflight_startup_future
                is_owner = False
            else:
                future = concurrent.futures.Future()
                self._inflight_startup_future = future
                is_owner = True

        if not is_owner:
            return dict(future.result())

        self._tls.in_startup_verify = True
        try:
            res = self._execute_startup_verification(
                deadline_ts=deadline_ts,
                include_api_health=include_api_health,
                force=force,
                max_status_attempts=max_status_attempts,
            )
            future.set_result(res)
            return dict(res)
        except Exception as exc:
            err_res = {
                "verified": False,
                "is_healthy": False,
                "is_synced": False,
                "gatekeeper_state": GatekeeperState.UNAVAILABLE.value,
                "reason": f"GATEKEEPER_PROBE_ERROR_{exc}",
                "error": str(exc),
                "details": {},
                "cached": False,
            }
            future.set_result(err_res)
            return dict(err_res)
        finally:
            self._tls.in_startup_verify = False
            with self._status_lock:
                if self._inflight_startup_future is future:
                    self._inflight_startup_future = None

    def _execute_startup_verification(
        self,
        deadline_ts: float,
        include_api_health: bool,
        force: bool,
        max_status_attempts: int,
    ) -> Dict[str, Any]:
        # Wait remaining cooldown if within startup deadline
        with self._status_lock:
            now = time.monotonic()
            rl_until = self._rate_limit_until
        if rl_until > now:
            wait_sec = rl_until - now
            if now + wait_sec >= deadline_ts:
                return {
                    "verified": False,
                    "is_healthy": False,
                    "is_synced": False,
                    "gatekeeper_state": GatekeeperState.RATE_LIMITED.value,
                    "reason": f"GATEKEEPER_RATE_LIMITED_RETRY_AFTER_{wait_sec:.1f}S",
                    "error": f"OIS Gatekeeper is temporarily rate-limited (HTTP 429). Retry after {wait_sec:.1f}s.",
                    "retry_after": round(wait_sec, 2),
                    "details": {},
                    "cached": True,
                }
            time.sleep(wait_sec)

        # Step 3: Bounded OIS health check (/health and optionally /api/v1/health)
        health_res = self.check_health(
            force=force,
            include_api_health=include_api_health,
            retry_on_429=True,
            max_attempts=max(2, int(max_status_attempts)),
            deadline_ts=deadline_ts,
        )
        details: Dict[str, Any] = {}
        if health_res.get("data"):
            details["root_health"] = health_res["data"]
        if health_res.get("api_health"):
            details["api_health"] = health_res["api_health"]

        if not health_res.get("health_ok"):
            state_str = str(health_res.get("state") or GatekeeperState.UNAVAILABLE.value)
            err_msg = str(health_res.get("error") or "OIS health check failed")
            err_cat = health_res.get("error_category") or state_str
            reason_str = err_msg if (err_cat == "UNRECOGNIZED_SERVICE" or err_msg.startswith("CONNECTION_FAILED")) else f"{err_cat}_{err_msg}"
            return {
                "verified": False,
                "is_healthy": False,
                "is_synced": False,
                "gatekeeper_state": state_str,
                "reason": reason_str,
                "error": err_msg,
                "error_category": err_cat,
                "retry_after": health_res.get("retry_after"),
                "details": details,
                "cached": False,
            }

        # Step 4 & 5: Authoritative Gatekeeper verification with bounded backoff
        attempts = max(1, int(max_status_attempts))
        last_status: Dict[str, Any] = {}
        for att in range(attempts):
            remaining_budget = deadline_ts - time.monotonic()
            if remaining_budget <= 0:
                break

            gk_status = self.get_status(
                force=True if (force or att > 0) else False,
                retry_on_429=False,
                deadline_seconds=remaining_budget,
            )
            last_status = gk_status
            gk_state = str(gk_status.get("gatekeeper_state") or GatekeeperState.UNAVAILABLE.value)

            if gk_state == GatekeeperState.READY.value and gk_status.get("gatekeeper_verified"):
                details["gatekeeper_status"] = gk_status
                scan_health = str(gk_status.get("scan_health", "")).upper()
                return {
                    "verified": True,
                    "is_healthy": True,
                    "is_synced": scan_health == "ALL_SYNCED",
                    "gatekeeper_state": GatekeeperState.READY.value,
                    "reason": "OIS_GATEKEEPER_VERIFIED",
                    "error": "",
                    "details": details,
                    "gatekeeper_status": gk_status,
                    "cached": bool(gk_status.get("cached", False)),
                }

            # Immediate fail-closed on non-retryable terminal errors
            if gk_state == GatekeeperState.AUTHENTICATION_REQUIRED.value:
                return {
                    "verified": False,
                    "is_healthy": False,
                    "is_synced": False,
                    "gatekeeper_state": GatekeeperState.AUTHENTICATION_REQUIRED.value,
                    "reason": f"GATEKEEPER_HTTP_{gk_status.get('http_status', 401)}",
                    "error": gk_status.get("error") or "OIS authentication required",
                    "error_category": "AUTHENTICATION_REQUIRED",
                    "details": details,
                    "gatekeeper_status": gk_status,
                    "cached": False,
                }

            if gk_state == GatekeeperState.BLOCKED.value:
                svc_st = gk_status.get("service_status", "BLOCKED")
                err_cat = gk_status.get("error_category", "GATEKEEPER_BLOCKED")
                return {
                    "verified": False,
                    "is_healthy": False,
                    "is_synced": False,
                    "gatekeeper_state": GatekeeperState.BLOCKED.value,
                    "reason": gk_status.get("error") if err_cat == "UNRECOGNIZED_SERVICE" else f"GATEKEEPER_STATUS_{svc_st}",
                    "error": gk_status.get("error") or f"Gatekeeper status is {svc_st}",
                    "error_category": err_cat,
                    "details": details,
                    "gatekeeper_status": gk_status,
                    "cached": False,
                }

            # Bounded retry logic for transient states (RATE_LIMITED, VERIFYING, transient 5xx)
            if att >= attempts - 1:
                break

            if gk_state == GatekeeperState.RATE_LIMITED.value:
                delay = float(gk_status.get("retry_after") or compute_backoff_with_jitter(att, self.retry_base_delay, self.retry_max_delay))
            elif gk_state == GatekeeperState.VERIFYING.value:
                delay = compute_backoff_with_jitter(att, base_delay=min(0.5, self.retry_base_delay), max_delay=2.0)
            elif gk_status.get("error_category") == "BACKEND_FAILURE":
                # Allow at most 1 bounded retry for transient startup 5xx, then surface exact 5xx failure
                if att >= 1:
                    break
                delay = compute_backoff_with_jitter(att, base_delay=self.retry_base_delay, max_delay=3.0)
            else:
                break

            if time.monotonic() + delay >= deadline_ts:
                break
            time.sleep(delay)

        final_state = str(last_status.get("gatekeeper_state") or GatekeeperState.UNVERIFIED.value)
        if final_state == GatekeeperState.VERIFYING.value or last_status.get("error_category") == "TIMEOUT":
            final_state = GatekeeperState.UNVERIFIED.value
        elif final_state == GatekeeperState.CONNECTED.value:
            # Never treat /health 200 (CONNECTED) as READY
            final_state = GatekeeperState.UNVERIFIED.value

        http_code = last_status.get("http_status")
        if final_state == GatekeeperState.RATE_LIMITED.value:
            reason = "/api/v1/gatekeeper/status failed: HTTP_429"
        elif http_code:
            reason = f"GATEKEEPER_HTTP_{http_code}"
        else:
            reason = str(last_status.get("error") or "GATEKEEPER_UNVERIFIED")

        return {
            "verified": False,
            "is_healthy": False,
            "is_synced": False,
            "gatekeeper_state": final_state,
            "reason": reason,
            "error": last_status.get("error") or reason,
            "error_category": last_status.get("error_category") or final_state,
            "retry_after": last_status.get("retry_after"),
            "details": details,
            "gatekeeper_status": last_status,
            "cached": False,
        }

    def trigger_sync_recovery(self, timeout: float = 30.0) -> Dict[str, Any]:
        """Triggers authoritative synchronization recovery on OIS Gatekeeper."""
        with self._status_lock:
            now = time.monotonic()
            if self._rate_limit_until > now:
                remaining = max(0.0, round(self._rate_limit_until - now, 2))
                return {
                    "success": False,
                    "rate_limited": True,
                    "retry_after": remaining,
                    "error": f"OIS Gatekeeper temporarily rate-limited. Retry sync recovery after {remaining:.1f}s.",
                }

        endpoints = [
            f"{self.base_url}/api/v1/gatekeeper/sync-recovery",
            f"{self.base_url}/api/v1/accounts/scan-all",
        ]
        for url in endpoints:
            try:
                resp = self.session.post(url, headers=self._headers(), timeout=timeout)
                if resp.status_code == 200:
                    data = resp.json()
                    data["success"] = True
                    self.invalidate_status_cache("Sync recovery completed; refreshing status", clear_rate_limit=True)
                    return data
                if resp.status_code == 429:
                    delay, _ = self._record_rate_limit(url, getattr(resp, "headers", None))
                    return {
                        "success": False,
                        "rate_limited": True,
                        "retry_after": round(delay, 2),
                        "error": f"OIS synchronization recovery rate-limited (HTTP 429). Retry after {delay:.1f}s.",
                    }
            except Exception as exc:
                logger.debug(f"[OIS_CLIENT] Sync recovery attempt on {url} error: {exc}")
        return {"success": False, "error": "OIS synchronization recovery request failed"}

    def _fail_closed_decision(self, email: str, reason: str) -> OISDecision:
        """Constructs a strict fail-closed refusal response."""
        raw_env = (os.getenv("ENVIRONMENT") or os.getenv("TAI_ENV") or "production").strip().lower()
        is_production = raw_env not in ("test", "development", "dev")
        if self.shadow_mode:
            if is_production:
                logger.critical(
                    f"[OIS_SHADOW_MODE_REJECTED] Shadow mode cannot permit outreach during OIS errors in production mode for '{email}'! Enforcing fail-closed."
                )
            else:
                logger.warning(
                    f"[OIS_SHADOW_MODE] OIS unavailable for '{email}': {reason}. Shadow mode permitting outreach in {raw_env} mode."
                )
                return OISDecision(
                    allowed=True,
                    decision="FAIL_CLOSED_ERROR",
                    reason=f"[SHADOW_MODE] OIS error ignored: {reason}",
                    suggested_action="PROCEED",
                    shadow_mode_active=True,
                )
        return OISDecision(
            allowed=False,
            decision="FAIL_CLOSED_ERROR",
            reason=f"OIS_GATEKEEPER_ERROR: {reason}",
            suggested_action="RETRY_LATER",
            shadow_mode_active=False,
        )

    def _fail_closed_reservation(self, email: str, operation_id: str, reason: str) -> OISReservationResult:
        """Constructs a strict fail-closed reservation failure response."""
        raw_env = (os.getenv("ENVIRONMENT") or os.getenv("TAI_ENV") or "production").strip().lower()
        is_production = raw_env not in ("test", "development", "dev")
        if self.shadow_mode:
            if is_production:
                logger.critical(
                    f"[OIS_SHADOW_MODE_REJECTED] Shadow mode cannot permit outreach during OIS errors in production mode for '{email}'! Enforcing fail-closed."
                )
            else:
                logger.warning(
                    f"[OIS_SHADOW_MODE] OIS reservation failed for '{email}': {reason}. Shadow mode permitting in {raw_env} mode."
                )
                return OISReservationResult(
                    allowed=True,
                    decision="FAIL_CLOSED_ERROR",
                    reason=f"[SHADOW_MODE] OIS error ignored: {reason}",
                    suggested_action="PROCEED",
                    reservation_token=f"shadow_{operation_id}",
                    operation_id=operation_id,
                    shadow_mode_active=True,
                )
        return OISReservationResult(
            allowed=False,
            decision="FAIL_CLOSED_ERROR",
            reason=f"OIS_GATEKEEPER_ERROR: {reason}",
            suggested_action="RETRY_LATER",
            operation_id=operation_id,
            shadow_mode_active=False,
        )


# Thread-safe singleton & per-base-url registry
_CLIENT_LOCK = threading.RLock()
_GLOBAL_OIS_CLIENT: Optional[OISClient] = None
_OIS_CLIENT_REGISTRY: Dict[str, OISClient] = {}


def get_ois_client(
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    shadow_mode: Optional[bool] = None,
    force_new: bool = False,
) -> OISClient:
    """
    Returns the thread-safe process-wide singleton instance of OISClient
    (keyed by normalized base_url when an explicit base_url is passed).
    """
    global _GLOBAL_OIS_CLIENT
    resolved_url = (
        base_url or os.getenv("TAI_OIS_BASE_URL") or os.getenv("OIS_BASE_URL") or DEFAULT_OIS_BASE_URL
    ).rstrip("/")

    with _CLIENT_LOCK:
        if base_url is None and api_key is None and shadow_mode is None:
            if _GLOBAL_OIS_CLIENT is None or force_new or _GLOBAL_OIS_CLIENT.base_url != resolved_url:
                client = OISClient(base_url=resolved_url)
                _GLOBAL_OIS_CLIENT = client
                _OIS_CLIENT_REGISTRY[resolved_url] = client
            return _GLOBAL_OIS_CLIENT

        existing = _OIS_CLIENT_REGISTRY.get(resolved_url)
        if existing is None or force_new:
            existing = OISClient(
                base_url=resolved_url,
                api_key=api_key,
                shadow_mode=shadow_mode,
            )
            _OIS_CLIENT_REGISTRY[resolved_url] = existing
            if _GLOBAL_OIS_CLIENT is None or _GLOBAL_OIS_CLIENT.base_url == resolved_url:
                _GLOBAL_OIS_CLIENT = existing
        return existing


def reset_ois_client() -> None:
    """Reset singleton and registry instances (used between isolated tests)."""
    global _GLOBAL_OIS_CLIENT
    with _CLIENT_LOCK:
        _GLOBAL_OIS_CLIENT = None
        _OIS_CLIENT_REGISTRY.clear()
