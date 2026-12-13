"""
modules/control_center/readiness_checkpoints.py
=================================================
Operator-Controlled Live Readiness Checkpoint Workflow (Phase 15.9).

Provides a strictly manual, single-checkpoint interface (`A` through `F`) and
Stage 5 Canary Readiness Gate:
  - A: Titan Mailbox Verification (read-only IMAP connectivity & Drafts access)
  - B: Gemini Capability Inspection — ACCOUNT_1
  - C: Gemini Capability Inspection — ACCOUNT_2
  - D: Gemini Capability Inspection — ACCOUNT_3
  - E: Gemini Capability Inspection — ACCOUNT_4
  - F: Final Readiness Assessment (read-only local aggregation & gate verdict)

Core Safety Invariants:
  1. Zero automatic chaining: running checkpoint X never runs or authorizes Y.
  2. Explicit per-checkpoint operator authorization required prior to execution.
  3. Zero auto-execution on import, initialization, or status GET requests.
  4. Gemini capability verification requires identity match, authenticated session,
     4 Neon availability, Thinking Level High available AND selected, and fresh
     timestamped live evidence — authentication alone is never sufficient.
  5. Quarantine and operator-release files are never mutated by inspection checkpoints.
  6. Titan verification is strictly limited to read-only connectivity and Drafts access;
     draft creation, IMAP append/mutations, and email sending are blocked fail-closed.
  7. Canary Readiness Gate enforces 1 explicitly selected video, 1 eligible freshly
     verified account, valid original thumbnail identity, max 1 Generate submission,
     zero retries/replacements/clarifications, hard stop before email drafting & Titan,
     and post-canary Full Diagnostic Bundle export.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple, Union

from filelock import FileLock
from loguru import logger

from modules.config import PROJECT_ROOT, get_canonical_gemini_profile_path
from modules.gemini_account_router import (
    DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
    PRODUCTION_GEMINI_IMAGES_POLICY,
    PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
    AccountCapabilityResult,
    AccountCapabilityStatus,
    CapabilityEvidenceSource,
    _check_session_profile_run_binding,
    _classify_thinking_high_status,
    _extract_email_from_identity,
    _get_active_quarantine_file,
    _get_operator_releases_file,
    _save_persisted_capability_state,
    is_account_quarantined,
    is_masked_account_identity,
)


CHECKPOINT_IDS: Tuple[str, ...] = ("A", "B", "C", "D", "E", "F")
GEMINI_CHECKPOINT_ACCOUNTS: Dict[str, str] = {
    "B": "ACCOUNT_1",
    "C": "ACCOUNT_2",
    "D": "ACCOUNT_3",
    "E": "ACCOUNT_4",
}
DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS: float = float(DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS)
DEFAULT_JIT_MIN_REMAINING_TTL_SECONDS: float = 120.0
DEFAULT_AUTHORIZATION_MAX_AGE_SECONDS: float = 3600.0
_DEFAULT_CHECKPOINTS_STATE_FILE = PROJECT_ROOT / "data" / "runtime" / "tai_readiness_checkpoints.json"
_PYTEST_SESSION_NONCE = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
_STATE_FILE_LOCK = threading.RLock()


class CheckpointStatus(str, Enum):
    NOT_RUN = "NOT_RUN"
    PASSED = "PASSED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    BLOCKED = "BLOCKED"


class CheckpointAuthorizationError(PermissionError):
    """Raised when explicit operator authorization for a single checkpoint is missing or invalid."""


class CheckpointValidationError(ValueError):
    """Raised when checkpoint input, identifier, or precondition fails fail-closed."""


class CanaryReadinessGateError(PermissionError):
    """Raised when one or more Stage 5 canary readiness gate preconditions fail."""


@dataclass(frozen=True)
class CheckpointDefinition:
    checkpoint_id: str
    title: str
    category: str
    target_account_id: str
    preconditions: Tuple[str, ...]
    exact_action: str
    expected_evidence: Tuple[str, ...]
    failure_conditions: Tuple[str, ...]
    safe_stopping_behavior: str
    evidence_ttl_seconds: Optional[float] = DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS

    def to_metadata_dict(self) -> Dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "title": self.title,
            "category": self.category,
            "target_account_id": self.target_account_id,
            "preconditions": list(self.preconditions),
            "exact_action": self.exact_action,
            "expected_evidence": list(self.expected_evidence),
            "failure_conditions": list(self.failure_conditions),
            "safe_stopping_behavior": self.safe_stopping_behavior,
            "evidence_ttl_seconds": self.evidence_ttl_seconds,
        }


def _make_gemini_checkpoint_spec(checkpoint_id: str, account_id: str) -> CheckpointDefinition:
    slot = account_id.split("_")[-1]
    extra_pre: Tuple[str, ...] = (
        ("Confirm ACCOUNT_2 quarantine/release files are snapshotted and left unmutated.",)
        if account_id == "ACCOUNT_2"
        else ()
    )
    return CheckpointDefinition(
        checkpoint_id=checkpoint_id,
        title=f"Gemini Capability Inspection — {account_id}",
        category="gemini",
        target_account_id=account_id,
        preconditions=(
            f"Explicit operator authorization record issued for checkpoint '{checkpoint_id}' only.",
            f"Dedicated browser profile for {account_id} available without lingering lock conflicts.",
            "Strict read-only probe policy active (no file upload, prompt entry, Generate click, or account release).",
            *extra_pre,
        ),
        exact_action=(
            f"Run single-account read-only Gemini Images DOM inspection for {account_id} (slot {slot}) "
            "verifying account identity, authenticated session, mode-picker presence, 4 Neon availability/selection, "
            "and Thinking Level High availability/selection, then close browser context without mutating quarantine state."
        ),
        expected_evidence=(
            f"Unmasked Google account identity matching {account_id} profile.",
            "Authenticated Gemini Images session (source_type=LIVE_GEMINI_IMAGES_DOM, is_live=True).",
            "4 Neon model option available and selected (neon_available=True, neon_selected=True).",
            "Thinking Level High available and selected (thinking_high_available=True, thinking_high_selected=True).",
            f"Fresh UTC timestamp and explicit expires_at (TTL={int(DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS)}s).",
            "Cryptographic confirmation that quarantine and operator-release files were not modified.",
        ),
        failure_conditions=(
            "Missing, mismatched, wildcarded, or stale operator authorization.",
            "Authentication-only session without confirmed UI, 4 Neon, or Thinking Level High selection.",
            "Account identity missing, masked, or conflicting with configured profile identity.",
            "Expired timestamp, offline fixture, cookie-only evidence, or historical snapshot.",
            "Any mutation to gemini_account_quarantine.json or gemini_operator_releases.json.",
        ),
        safe_stopping_behavior=(
            f"Closes {account_id} browser context cleanly, persists ONLY Checkpoint {checkpoint_id} outcome, "
            "leaves quarantine/release files unmodified, and halts without invoking any other checkpoint."
        ),
        evidence_ttl_seconds=DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS,
    )


CHECKPOINT_SPECS: Dict[str, CheckpointDefinition] = {
    "A": CheckpointDefinition(
        checkpoint_id="A",
        title="Titan Mailbox Verification",
        category="titan",
        target_account_id="SELECTED_READY_TITAN_ACCOUNT",
        preconditions=(
            "Explicit operator authorization record issued for checkpoint 'A' only.",
            "Selected Titan sender account is configured, enabled, and READY with vault credentials.",
            "Active execution mode is NOT GENERATION_ONLY_CANARY (Titan operations blocked in canary scope).",
            "Read-only IMAP/SMTP mutation guards active (zero draft creation, zero message sending).",
        ),
        exact_action=(
            "Connect via IMAP4_SSL to selected READY Titan account, authenticate once, and open the "
            "Drafts mailbox folder in strictly read-only mode (verify connectivity and Drafts access only), "
            "then close and logout cleanly without creating drafts or connecting SMTP."
        ),
        expected_evidence=(
            "Selected READY Titan account email/ID verified enabled.",
            "IMAP4_SSL TCP/TLS connectivity and authentication succeeded.",
            "Drafts folder SELECT/EXAMINE returned OK with read_only=True.",
            "Zero draft creation (draft_created=False) and zero email sending (message_sent=False).",
            f"Fresh UTC timestamp and explicit expires_at (TTL={int(DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS)}s).",
        ),
        failure_conditions=(
            "Missing, mismatched, or wildcarded operator authorization.",
            "No enabled READY Titan account selected or password missing from vault.",
            "IMAP SSL connection error, timeout, auth failure, or Drafts folder inaccessible.",
            "Any attempted draft append/write or SMTP connection.",
            "Called while GENERATION_ONLY_CANARY scope is active.",
        ),
        safe_stopping_behavior=(
            "Closes and logs out IMAP connection immediately, guarantees zero mailbox mutations, "
            "records ONLY Checkpoint A result, and halts without invoking Checkpoints B–F."
        ),
        evidence_ttl_seconds=DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS,
    ),
    "B": _make_gemini_checkpoint_spec("B", "ACCOUNT_1"),
    "C": _make_gemini_checkpoint_spec("C", "ACCOUNT_2"),
    "D": _make_gemini_checkpoint_spec("D", "ACCOUNT_3"),
    "E": _make_gemini_checkpoint_spec("E", "ACCOUNT_4"),
    "F": CheckpointDefinition(
        checkpoint_id="F",
        title="Final Readiness Assessment",
        category="gate",
        target_account_id="ALL",
        preconditions=(
            "Explicit operator authorization record issued for checkpoint 'F' only.",
            "Local checkpoint state readable with zero leftover live execution triggers.",
            "Applicable readiness checkpoints evaluated locally against freshness and quarantine rules.",
        ),
        exact_action=(
            "Perform purely local, read-only aggregation of persisted Checkpoint A–E evidence, "
            "verify freshness (<300s) and quarantine/release invariance, and compute Canary Readiness Gate eligibility "
            "with zero network, IMAP, SMTP, Chrome, Gemini, YouTube, or OIS operations."
        ),
        expected_evidence=(
            "Per-checkpoint pass/fail/expired matrix for A–E with exact remaining TTL seconds.",
            "Explicit list of eligible non-quarantined freshly verified Gemini accounts and blocked accounts.",
            "Titan mailbox readiness confirmation when applicable.",
            "Boolean canary_gate_allowed verdict plus earliest evidence expires_at timestamp.",
        ),
        failure_conditions=(
            "Missing, mismatched, or wildcarded operator authorization for checkpoint 'F'.",
            "Required Titan Checkpoint A missing, failed, or expired (when Titan check applies).",
            "Zero eligible non-quarantined Gemini accounts with fresh 4 Neon + Thinking Level High verification.",
            "Any stale/expired evidence (>300s) or auth-only checkpoint result.",
        ),
        safe_stopping_behavior=(
            "Mandatory Hard Stop after persisting Checkpoint F assessment; never auto-selects a video "
            "and never automatically launches a generation-only canary."
        ),
        evidence_ttl_seconds=DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS,
    ),
}


def get_default_checkpoints_state_path() -> Path:
    """
    Returns default persisted checkpoint JSON path.
    Under pytest, isolates automatically under per-process temp storage so offline
    tests never read or mutate production runtime checkpoint artifacts.
    """
    pytest_node = os.environ.get("PYTEST_CURRENT_TEST")
    if pytest_node:
        node_key = pytest_node.split(" ")[0].encode("utf-8")
        digest = hashlib.sha256(node_key).hexdigest()[:12]
        return Path(tempfile.gettempdir()) / "tai_pytest_checkpoints" / _PYTEST_SESSION_NONCE / digest / "tai_readiness_checkpoints.json"
    return _DEFAULT_CHECKPOINTS_STATE_FILE


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime.datetime]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def _compute_expires_at(checked_at_iso: Optional[str], ttl_seconds: float) -> Optional[str]:
    dt = _parse_iso_utc(checked_at_iso)
    if dt is None:
        return None
    return (dt + datetime.timedelta(seconds=float(ttl_seconds))).isoformat()


def _snapshot_file_sha256(path: Path) -> Dict[str, Any]:
    resolved = Path(path).resolve()
    if not resolved.exists():
        return {"path": str(resolved), "exists": False, "sha256": None, "size_bytes": 0}
    data = resolved.read_bytes()
    return {
        "path": str(resolved),
        "exists": True,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{os.getpid()}.{time.time_ns()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False, default=str)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def normalize_checkpoint_id(raw: Any) -> str:
    cid = str(raw or "").strip().upper()
    if cid in CHECKPOINT_IDS:
        return cid
    raise CheckpointValidationError(
        f"Invalid checkpoint_id {raw!r}. Must be one of: {', '.join(CHECKPOINT_IDS)}."
    )


def normalize_operator_authorization(
    authorization: Optional[Dict[str, Any]],
    *,
    expected_checkpoint_id: str,
    max_age_seconds: float = DEFAULT_AUTHORIZATION_MAX_AGE_SECONDS,
) -> Dict[str, Any]:
    """
    Fail-closed validator for explicit single-checkpoint or single-canary operator authorization.
    Rejects missing records, wildcard scopes ('ALL', '*'), boolean-false approvals, missing
    operator identity/reason, and stale/future timestamps.
    """
    if not isinstance(authorization, dict):
        raise CheckpointAuthorizationError(
            f"Operator authorization dictionary is required for '{expected_checkpoint_id}'."
        )

    auth_cp = str(authorization.get("checkpoint_id") or "").strip().upper()
    if not auth_cp or auth_cp in ("*", "ALL", "BATCH"):
        raise CheckpointAuthorizationError(
            f"Wildcard or missing authorization checkpoint_id {auth_cp!r} is prohibited; "
            f"must explicitly match '{expected_checkpoint_id}'."
        )
    if auth_cp != expected_checkpoint_id:
        raise CheckpointAuthorizationError(
            f"Authorization issued for '{auth_cp}' cannot authorize '{expected_checkpoint_id}'."
        )

    if authorization.get("authorized") is not True:
        raise CheckpointAuthorizationError(
            f"Operator authorization for '{expected_checkpoint_id}' requires authorized=True explicitly."
        )

    operator_id = str(authorization.get("operator_id") or "").strip()
    if len(operator_id) < 2:
        raise CheckpointAuthorizationError(
            f"Operator authorization for '{expected_checkpoint_id}' requires non-empty operator_id."
        )

    reason = str(authorization.get("reason") or authorization.get("authorization_reason") or "").strip()
    if len(reason) < 3:
        raise CheckpointAuthorizationError(
            f"Operator authorization for '{expected_checkpoint_id}' requires descriptive reason (>=3 chars)."
        )

    raw_ts = str(authorization.get("authorized_at") or "").strip()
    now = _utc_now()
    if not raw_ts:
        raise CheckpointAuthorizationError(
            f"Operator authorization for '{expected_checkpoint_id}' requires ISO-8601 UTC 'authorized_at' timestamp."
        )
    auth_dt = _parse_iso_utc(raw_ts)
    if auth_dt is None:
        raise CheckpointAuthorizationError(
            f"Operator authorization has invalid authorized_at timestamp {raw_ts!r}."
        )
    age = (now - auth_dt).total_seconds()
    if age < -60.0 or age > float(max_age_seconds):
        raise CheckpointAuthorizationError(
            f"Operator authorization for '{expected_checkpoint_id}' is expired or future-dated "
            f"(age={age:.0f}s, max={max_age_seconds:.0f}s)."
        )

    return {
        "checkpoint_id": expected_checkpoint_id,
        "operator_id": operator_id,
        "authorized": True,
        "reason": reason,
        "authorized_at": auth_dt.isoformat(),
        "authorization_id": str(authorization.get("authorization_id") or uuid.uuid4().hex[:12]),
    }


def _evaluate_freshness(
    checked_at_iso: Optional[str],
    expires_at_iso: Optional[str],
    *,
    max_age_seconds: float,
    now_dt: Optional[datetime.datetime] = None,
) -> Tuple[bool, float, Optional[str], str]:
    now = now_dt or _utc_now()
    checked_dt = _parse_iso_utc(checked_at_iso)
    if checked_dt is None:
        return False, float("inf"), None, "Evidence is missing a valid checked_at UTC timestamp."
    age_seconds = (now - checked_dt).total_seconds()
    computed_exp_dt = checked_dt + datetime.timedelta(seconds=float(max_age_seconds))
    explicit_exp_dt = _parse_iso_utc(expires_at_iso)
    effective_exp_dt = min(computed_exp_dt, explicit_exp_dt) if explicit_exp_dt is not None else computed_exp_dt
    remaining = (effective_exp_dt - now).total_seconds()
    if age_seconds < -60.0:
        return False, -1.0, effective_exp_dt.isoformat(), f"Evidence timestamp is in the future (skew={-age_seconds:.0f}s)."
    if remaining <= 0.0 or age_seconds > float(max_age_seconds):
        return False, 0.0, effective_exp_dt.isoformat(), (
            f"Evidence expired (age={age_seconds:.0f}s > ttl={float(max_age_seconds):.0f}s)."
        )
    return True, round(remaining, 2), effective_exp_dt.isoformat(), "Evidence fresh."


def _extract_cap_dict(raw_result: Any, account_id: str) -> Dict[str, Any]:
    if isinstance(raw_result, AccountCapabilityResult):
        ev = dict(raw_result.evidence or {})
        menu_diag = ev.get("accessible_menu_verification") if isinstance(ev.get("accessible_menu_verification"), dict) else {}
        return {
            "account_id": raw_result.account_id or account_id,
            "account_identity": raw_result.account_identity or ev.get("account_identity") or "",
            "status": raw_result.status.value,
            "is_ready": bool(raw_result.is_ready),
            "authenticated": bool(raw_result.authenticated),
            "images_ui_available": bool(raw_result.images_ui_available),
            "mode_picker_available": bool(raw_result.mode_picker_available),
            "neon_available": bool(raw_result.neon_available),
            "neon_selected": (
                ev.get("neon_selected")
                if ev.get("neon_selected") is not None
                else menu_diag.get("neon_selected")
            ),
            "thinking_high_available": bool(raw_result.thinking_high_available),
            "thinking_high_selected": (
                ev.get("thinking_high_selected")
                if ev.get("thinking_high_selected") is not None
                else menu_diag.get("thinking_high_selected")
            ),
            "thinking_high_status": ev.get("thinking_high_status"),
            "composer_ready": (
                ev.get("composer_ready")
                if ev.get("composer_ready") is not None
                else ev.get("has_composer")
            ),
            "attachment_ready": (
                ev.get("attachment_ready")
                if ev.get("attachment_ready") is not None
                else (
                    ev.get("upload_visible")
                    if ev.get("upload_visible") is not None
                    else ev.get("has_upload_and_tools")
                )
            ),
            "reason": str(raw_result.reason or ""),
            "checked_at": raw_result.checked_at,
            "expires_at": ev.get("expires_at"),
            "source_type": raw_result.source_type,
            "is_live": bool(raw_result.is_live),
            "browser_profile_dir": ev.get("browser_profile_dir") or ev.get("profile_dir") or "",
            "browser_session_id": ev.get("browser_session_id") or ev.get("session_id") or "",
            "run_id": ev.get("run_id") or "",
            "independent_mode_profile_dir": ev.get("independent_mode_profile_dir") or "",
            "independent_mode_session_id": ev.get("independent_mode_session_id") or "",
            "independent_mode_run_id": ev.get("independent_mode_run_id") or "",
            "evidence": ev,
        }
    if isinstance(raw_result, dict):
        d = dict(raw_result)
        ev = dict(d.get("evidence") or {}) if isinstance(d.get("evidence"), dict) else {}
        menu_diag = ev.get("accessible_menu_verification") if isinstance(ev.get("accessible_menu_verification"), dict) else {}
        merged = {**ev, **d}
        if "neon_selected" not in merged and "neon_selected" in menu_diag:
            merged["neon_selected"] = menu_diag.get("neon_selected")
        if "thinking_high_selected" not in merged and "thinking_high_selected" in menu_diag:
            merged["thinking_high_selected"] = menu_diag.get("thinking_high_selected")
        if "composer_ready" not in merged and "has_composer" in merged:
            merged["composer_ready"] = merged.get("has_composer")
        if "attachment_ready" not in merged:
            if "upload_visible" in merged:
                merged["attachment_ready"] = merged.get("upload_visible")
            elif "has_upload_and_tools" in merged:
                merged["attachment_ready"] = merged.get("has_upload_and_tools")
        merged.setdefault("account_id", account_id)
        merged["evidence"] = ev
        return merged
    raise CheckpointValidationError(f"Unsupported capability inspection result type: {type(raw_result).__name__}")


def validate_gemini_checkpoint_evidence(
    raw_result: Any,
    *,
    account_id: str,
    expected_identity: Optional[str] = None,
    expected_browser_profile: Optional[str] = None,
    expected_session_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    max_age_seconds: float = DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS,
    now_dt: Optional[datetime.datetime] = None,
    require_thinking_high_available: bool = True,
    require_thinking_high_selected: bool = True,
    require_attachment_ready: bool = False,
) -> Dict[str, Any]:
    """
    Stage 3 fail-closed Gemini capability validator.

    Verifies ALL required guarantees:
      1. Live Gemini Images DOM provenance (never cookie-only, historical, or offline fixture).
      2. Authenticated session + Gemini Images UI + accessible mode picker.
      3. Authentication alone NEVER passes capability verification.
      4. Correct unmasked account identity matching expected_identity (when configured/provided).
      5. 4 Neon model option available AND selected (neon_available=True, neon_selected=True).
      6. Thinking Level High available AND selected (thinking_high_available=True, thinking_high_selected=True).
      7. Valid UTC timestamp and non-expired TTL.
    """
    data = _extract_cap_dict(raw_result, account_id=account_id)
    ev = dict(data.get("evidence") or {})
    source_type = str(data.get("source_type") or "")
    is_live = bool(data.get("is_live"))
    checked_at = str(data.get("checked_at") or data.get("snapshot_timestamp") or "").strip() or None
    expires_at = str(data.get("expires_at") or "").strip() or None

    res_acc = str(data.get("account_id") or "").strip().upper()
    norm_acc = str(account_id).strip().upper()

    base_out: Dict[str, Any] = {
        "valid": False,
        "account_id": norm_acc,
        "account_identity": str(data.get("account_identity") or "").strip(),
        "status": str(data.get("status") or "").upper(),
        "is_ready": bool(data.get("is_ready")),
        "authenticated": bool(data.get("authenticated")),
        "images_ui_available": bool(data.get("images_ui_available")),
        "mode_picker_available": bool(data.get("mode_picker_available")),
        "neon_available": bool(data.get("neon_available")),
        "neon_selected": data.get("neon_selected") is True,
        "thinking_high_available": bool(data.get("thinking_high_available")),
        "thinking_high_selected": data.get("thinking_high_selected") is True,
        "thinking_high_status": str(
            data.get("thinking_high_status")
            or _classify_thinking_high_status(
                data.get("thinking_high_available"),
                data.get("thinking_high_selected"),
            )
        ),
        "composer_ready": (
            bool(data.get("composer_ready"))
            if data.get("composer_ready") is not None
            else bool(data.get("images_ui_available"))
        ),
        "attachment_ready": (
            data.get("attachment_ready") is True
            if data.get("attachment_ready") is not None
            else (
                data.get("upload_visible") is True
                if data.get("upload_visible") is not None
                else (True if data.get("has_upload_and_tools") is True else None)
            )
        ),
        "source_type": source_type,
        "is_live": is_live,
        "browser_profile_dir": str(data.get("browser_profile_dir") or data.get("profile_dir") or ev.get("browser_profile_dir") or ev.get("profile_dir") or "").strip(),
        "browser_session_id": str(data.get("browser_session_id") or data.get("session_id") or ev.get("browser_session_id") or ev.get("session_id") or "").strip(),
        "run_id": str(data.get("run_id") or ev.get("run_id") or "").strip(),
        "independent_mode_profile_dir": str(data.get("independent_mode_profile_dir") or ev.get("independent_mode_profile_dir") or "").strip(),
        "independent_mode_session_id": str(data.get("independent_mode_session_id") or ev.get("independent_mode_session_id") or "").strip(),
        "independent_mode_run_id": str(data.get("independent_mode_run_id") or ev.get("independent_mode_run_id") or "").strip(),
        "mode_picker_suppressed_on_image_route": bool(
            ev.get("mode_picker_suppressed_on_image_route") or data.get("mode_picker_suppressed_on_image_route")
        ),
        "independent_neon_verified": bool(
            ev.get("independent_neon_verified") or data.get("independent_neon_verified")
        ),
        "independent_neon_source": str(
            ev.get("independent_neon_source") or data.get("independent_neon_source") or ""
        ).strip(),
        "independent_mode_checked_at": (
            ev.get("independent_mode_checked_at") or data.get("independent_mode_checked_at")
        ),
        "failure_kind": str(
            ev.get("failure_kind")
            or data.get("failure_kind")
            or (
                "INSPECTION_FAILURE"
                if str(data.get("status") or "").upper() == AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED.value
                else (
                    "CAPABILITY_UNAVAILABLE"
                    if str(data.get("status") or "").upper() == AccountCapabilityStatus.NEON_HIGH_UNAVAILABLE.value
                    else ""
                )
            )
        ),
        "checked_at": checked_at,
        "expires_at": _compute_expires_at(checked_at, max_age_seconds),
        "ttl_remaining_seconds": 0.0,
        "failure_code": "",
        "reason": "",
    }

    if not res_acc or res_acc != norm_acc:
        base_out["failure_code"] = "ACCOUNT_ID_MISMATCH"
        base_out["reason"] = f"Capability result account_id '{res_acc}' does not match '{norm_acc}'."
        return base_out

    if (
        ev.get("cookie_only")
        or data.get("cookie_only")
        or ev.get("is_historical_snapshot")
        or data.get("is_historical_snapshot")
        or ev.get("is_offline_fixture")
        or data.get("is_offline_fixture")
        or not is_live
        or source_type != CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value
    ):
        base_out["failure_code"] = "NON_LIVE_OR_COOKIE_ONLY_EVIDENCE"
        base_out["reason"] = (
            f"PROHIBITED_EVIDENCE_PROVENANCE: Require live DOM evidence ({CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value}, is_live=True); "
            f"got source_type={source_type!r}, is_live={is_live}."
        )
        return base_out

    if not base_out["authenticated"]:
        base_out["failure_code"] = "AUTHENTICATION_FAILURE"
        base_out["reason"] = str(data.get("reason") or "Google account session is not authenticated.")
        return base_out

    obs_ident = base_out["account_identity"]
    obs_email = _extract_email_from_identity(obs_ident)
    if not obs_ident or is_masked_account_identity(obs_ident) or not obs_email:
        base_out["failure_code"] = "IDENTITY_UNCONFIRMED"
        base_out["reason"] = (
            f"IDENTITY_UNCONFIRMED: Capability evidence lacks a valid unmasked Google email identity ({obs_ident!r})."
        )
        return base_out

    if expected_identity:
        exp_email = _extract_email_from_identity(expected_identity)
        if not exp_email or exp_email != obs_email:
            base_out["failure_code"] = "ACCOUNT_IDENTITY_MISMATCH"
            base_out["reason"] = (
                f"ACCOUNT_IDENTITY_MISMATCH: Observed '{obs_email}' does not match expected identity '{expected_identity}'."
            )
            return base_out

    bind_err = _check_session_profile_run_binding(
        base_out,
        expected_profile=expected_browser_profile,
        expected_session_id=expected_session_id,
        expected_run_id=expected_run_id,
        label=f"Checkpoint evidence ({norm_acc})",
    )
    if bind_err:
        base_out["failure_code"] = "SESSION_PROFILE_RUN_BINDING_MISMATCH"
        base_out["reason"] = f"SESSION_PROFILE_RUN_BINDING_MISMATCH: {bind_err}"
        return base_out

    mode_verified_via_independent_dom = bool(
        (ev.get("mode_picker_suppressed_on_image_route") or data.get("mode_picker_suppressed_on_image_route"))
        and (ev.get("independent_neon_verified") or data.get("independent_neon_verified"))
        and str(ev.get("independent_neon_source") or data.get("independent_neon_source") or "") == "ACCOUNT_BOUND_MODE_PICKER_DOM"
        and base_out["neon_available"]
        and data.get("neon_selected") is True
    )
    if not base_out["images_ui_available"] or (not base_out["mode_picker_available"] and not mode_verified_via_independent_dom):
        base_out["failure_code"] = "AUTHENTICATION_ALONE_INSUFFICIENT"
        base_out["reason"] = (
            "AUTHENTICATION_ALONE_INSUFFICIENT: Authenticated session confirmed, but Gemini Images UI "
            f"or mode-picker controls are missing (images_ui={base_out['images_ui_available']}, "
            f"mode_picker={base_out['mode_picker_available']})."
        )
        return base_out

    if data.get("composer_ready") is False:
        base_out["failure_code"] = "COMPOSER_UNREADY"
        base_out["reason"] = "COMPOSER_UNREADY: Gemini Images composer is not ready."
        return base_out

    if require_attachment_ready and base_out["attachment_ready"] is not True:
        base_out["failure_code"] = "ATTACHMENT_UNREADY"
        base_out["reason"] = (
            "ATTACHMENT_UNREADY: Gemini Images attachment/upload control is not confirmed ready "
            f"(attachment_ready={base_out['attachment_ready']!r})."
        )
        return base_out

    if not base_out["neon_available"] or data.get("neon_selected") is not True:
        base_out["failure_code"] = "NEON_UNAVAILABLE_OR_UNSELECTED"
        base_out["reason"] = (
            f"NEON_UNAVAILABLE_OR_UNSELECTED: 4 Neon must be both available and selected "
            f"(neon_available={base_out['neon_available']}, neon_selected={data.get('neon_selected')!r})."
        )
        return base_out

    if require_thinking_high_available and not base_out["thinking_high_available"]:
        base_out["failure_code"] = "THINKING_HIGH_UNAVAILABLE_OR_UNSELECTED"
        base_out["reason"] = (
            "THINKING_HIGH_UNAVAILABLE_OR_UNSELECTED: Thinking Level High must be available "
            f"(thinking_high_available={base_out['thinking_high_available']}, "
            f"thinking_high_selected={data.get('thinking_high_selected')!r})."
        )
        return base_out

    if require_thinking_high_selected and (
        not base_out["thinking_high_available"] or data.get("thinking_high_selected") is not True
    ):
        base_out["failure_code"] = "THINKING_HIGH_UNAVAILABLE_OR_UNSELECTED"
        base_out["reason"] = (
            "THINKING_HIGH_UNAVAILABLE_OR_UNSELECTED: Thinking Level High must be both available and selected "
            f"(thinking_high_available={base_out['thinking_high_available']}, "
            f"thinking_high_selected={data.get('thinking_high_selected')!r})."
        )
        return base_out

    raw_status = str(data.get("status") or "").upper()
    only_thinking_selection_unconfirmed = bool(
        not require_thinking_high_selected
        and raw_status == AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED.value
        and "thinking level high" in str(data.get("reason") or "").lower()
        and base_out["neon_available"]
        and data.get("neon_selected") is True
        and (base_out["thinking_high_available"] or not require_thinking_high_available)
    )
    if (raw_status != AccountCapabilityStatus.READY.value or not data.get("is_ready")) and not only_thinking_selection_unconfirmed:
        base_out["failure_code"] = "CAPABILITY_STATUS_NOT_READY"
        base_out["reason"] = str(data.get("reason") or f"Capability status is {data.get('status')!r}, expected READY.")
        return base_out

    fresh, remaining, exp_iso, fresh_msg = _evaluate_freshness(
        checked_at,
        expires_at,
        max_age_seconds=max_age_seconds,
        now_dt=now_dt,
    )
    base_out["expires_at"] = exp_iso
    base_out["ttl_remaining_seconds"] = remaining
    if not fresh:
        base_out["failure_code"] = "CAPABILITY_EVIDENCE_EXPIRED"
        base_out["reason"] = f"CAPABILITY_EVIDENCE_EXPIRED: {fresh_msg}"
        return base_out

    base_out["valid"] = True
    base_out["failure_code"] = "OK"
    base_out["reason"] = (
        f"READY: {norm_acc} ({obs_email}) authenticated with 4 Neon and Thinking Level High selected "
        f"(expires_at={exp_iso})."
        if require_thinking_high_selected
        else f"READY: {norm_acc} ({obs_email}) authenticated with 4 Neon selected and Gemini Images UI verified "
        f"(thinking_high_status={base_out['thinking_high_status']}, expires_at={exp_iso})."
    )
    return base_out


@contextmanager
def _readonly_titan_mutation_guard() -> Iterator[List[str]]:
    """
    Blocks IMAP write operations and any SMTP connections during Titan Checkpoint A
    verification so draft creation and message sending remain impossible even under driver bugs.
    """
    import imaplib
    import smtplib

    blocked_attempts: List[str] = []
    mutators = ("append", "store", "create", "delete", "expunge", "copy", "rename")
    orig_imap_attrs = {name: getattr(imaplib.IMAP4, name, None) for name in mutators}
    orig_smtp = getattr(smtplib, "SMTP", None)
    orig_smtp_ssl = getattr(smtplib, "SMTP_SSL", None)

    def _forbid(op_name: str) -> Callable[..., Any]:
        def _blocked(*_args: Any, **_kwargs: Any) -> None:
            blocked_attempts.append(op_name)
            raise PermissionError(f"TITAN_READONLY_GUARD: '{op_name}' is prohibited during Checkpoint A verification.")
        return _blocked

    for name in mutators:
        if hasattr(imaplib.IMAP4, name):
            setattr(imaplib.IMAP4, name, _forbid(f"IMAP4.{name}"))
    if orig_smtp is not None:
        smtplib.SMTP = _forbid("smtplib.SMTP")  # type: ignore[assignment]
    if orig_smtp_ssl is not None:
        smtplib.SMTP_SSL = _forbid("smtplib.SMTP_SSL")  # type: ignore[assignment]
    try:
        yield blocked_attempts
    finally:
        for name, orig in orig_imap_attrs.items():
            if orig is not None:
                setattr(imaplib.IMAP4, name, orig)
        if orig_smtp is not None:
            smtplib.SMTP = orig_smtp  # type: ignore[assignment]
        if orig_smtp_ssl is not None:
            smtplib.SMTP_SSL = orig_smtp_ssl  # type: ignore[assignment]


class ReadinessCheckpointManager:
    """
    Manages the six operator-controlled live readiness checkpoints (A–F) and Stage 5 Canary Gate.
    """

    def __init__(
        self,
        *,
        state_path: Optional[Path] = None,
        readiness_mgr: Optional[Any] = None,
        titan_mgr: Optional[Any] = None,
        max_evidence_age_seconds: float = DEFAULT_CHECKPOINT_EVIDENCE_MAX_AGE_SECONDS,
        expected_account_identities: Optional[Dict[str, str]] = None,
        require_thinking_high_available: bool = True,
        require_thinking_high_selected: bool = True,
        require_attachment_ready: bool = False,
    ) -> None:
        self.state_path = Path(state_path).resolve() if state_path else get_default_checkpoints_state_path()
        self.readiness_mgr = readiness_mgr
        self.titan_mgr = titan_mgr
        self.max_evidence_age_seconds = float(max_evidence_age_seconds)
        self.require_thinking_high_available = bool(require_thinking_high_available)
        self.require_thinking_high_selected = bool(require_thinking_high_selected)
        self.require_attachment_ready = bool(require_attachment_ready)
        self.expected_account_identities: Dict[str, str] = {
            str(k).strip().upper(): str(v).strip()
            for k, v in (expected_account_identities or {}).items()
            if k and v
        }
        self._lock = threading.RLock()

    def _policy_metadata(self) -> Dict[str, Any]:
        flags = {
            "require_thinking_high_available": self.require_thinking_high_available,
            "require_thinking_high_selected": self.require_thinking_high_selected,
            "require_neon_selected": True,
            "require_attachment_ready": self.require_attachment_ready,
        }
        is_prod = flags == dict(PRODUCTION_GEMINI_IMAGES_POLICY)
        return {
            "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION if is_prod else "STRICT_OR_CUSTOM_POLICY",
            "policy_flags": flags,
        }

    def _apply_policy_metadata(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(rec)
        cid = str(out.get("checkpoint_id") or "")
        if not self.require_thinking_high_selected and cid in ("B", "C", "D", "E"):
            acc_id = GEMINI_CHECKPOINT_ACCOUNTS[cid]
            out["exact_action"] = (
                f"Run single-account read-only Gemini Images DOM inspection for {acc_id} "
                "verifying account identity, authenticated session, 4 Neon availability/selection, "
                "composer readiness, attachment readiness, and Thinking Level status (reported separately), "
                "then close browser context without mutating quarantine state."
            )
            exp = [
                f"Unmasked Google account identity matching {acc_id} profile.",
                "Authenticated Gemini Images session (source_type=LIVE_GEMINI_IMAGES_DOM, is_live=True).",
                "4 Neon model option available and selected (neon_available=True, neon_selected=True).",
                "Gemini Images composer ready and attachment/upload control ready (attachment_ready=True)."
                if self.require_attachment_ready
                else "Gemini Images composer ready.",
                "Thinking Level High status classified separately (AVAILABLE_UNSELECTED / UNAVAILABLE permitted).",
                f"Fresh UTC timestamp and explicit expires_at (TTL={int(self.max_evidence_age_seconds)}s).",
                "Cryptographic confirmation that quarantine and operator-release files were not modified.",
            ]
            fail_conds = [
                "Missing, mismatched, wildcarded, or stale operator authorization.",
                "Authentication-only session without confirmed UI, 4 Neon, or attachment readiness.",
                "Account identity missing, masked, or conflicting with configured profile identity.",
                "Profile, browser session, or run-id binding mismatch across /app and /image evidence.",
                "Expired timestamp, offline fixture, cookie-only evidence, or historical snapshot.",
                "Any mutation to gemini_account_quarantine.json or gemini_operator_releases.json.",
            ]
            out["expected_evidence"] = exp
            out["failure_conditions"] = fail_conds
        elif not self.require_thinking_high_selected and cid == "F":
            out["failure_conditions"] = [
                "Missing, mismatched, or wildcarded operator authorization for checkpoint 'F'.",
                "Required Titan Checkpoint A missing, failed, or expired (when Titan check applies).",
                "Zero eligible non-quarantined Gemini accounts with fresh 4 Neon + Gemini Images capability verification.",
                "Any stale/expired evidence (>300s) or auth-only checkpoint result.",
            ]
        return out

    @contextmanager
    def _registry_file_lock(self) -> Iterator[None]:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(f"{self.state_path}.lock", timeout=10.0, is_singleton=True)
        with _STATE_FILE_LOCK:
            with lock:
                yield

    def _empty_checkpoint_record(self, cid: str) -> Dict[str, Any]:
        spec = CHECKPOINT_SPECS[cid]
        base = self._apply_policy_metadata(spec.to_metadata_dict())
        base.update(
            {
                "status": CheckpointStatus.NOT_RUN.value,
                "timestamp": None,
                "checked_at": None,
                "expires_at": None,
                "operator_authorization": None,
                "evidence": {},
                "failure_reason": None,
                "quarantine_mutated": False,
            }
        )
        return base

    def _build_initial_registry_payload(self) -> Dict[str, Any]:
        pol = self._policy_metadata()
        return {
            "schema_version": "1.0",
            **pol,
            "checkpoints": {cid: self._empty_checkpoint_record(cid) for cid in CHECKPOINT_IDS},
            "execution_history": [],
        }

    def initialize_registry(self, *, force: bool = False) -> Dict[str, Any]:
        """
        Atomically initialize the checkpoint registry file with all checkpoints A-F
        as NOT_RUN when missing (or corrupted). Never overwrites valid existing state
        unless force=True, and never fabricates PASSED evidence.
        """
        with self._registry_file_lock():
            if self.state_path.exists() and not force:
                try:
                    existing = json.loads(self.state_path.read_text(encoding="utf-8"))
                    if isinstance(existing, dict) and isinstance(existing.get("checkpoints"), dict):
                        return self._load_state_raw()
                except Exception as exc:
                    logger.warning(f"[READINESS_CHECKPOINTS] Corrupt checkpoint registry during initialize_registry, reinitializing cleanly: {exc}")
            payload = self._build_initial_registry_payload()
            _atomic_write_json(self.state_path, payload)
            return payload

    def _load_state_raw(self) -> Dict[str, Any]:
        with _STATE_FILE_LOCK:
            if not self.state_path.exists():
                return self._build_initial_registry_payload()
            with self._registry_file_lock():
                try:
                    raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                    if not isinstance(raw, dict):
                        raise ValueError("Checkpoint state root must be JSON object.")
                except Exception as exc:
                    logger.warning(f"[READINESS_CHECKPOINTS] Corrupt checkpoint state, resetting clean view: {exc}")
                    raw = {}
                cps = raw.get("checkpoints") if isinstance(raw.get("checkpoints"), dict) else {}
                normalized_cps = {}
                for cid in CHECKPOINT_IDS:
                    rec = self._empty_checkpoint_record(cid)
                    if isinstance(cps.get(cid), dict):
                        rec.update(cps[cid])
                    rec.update(self._apply_policy_metadata(CHECKPOINT_SPECS[cid].to_metadata_dict()))
                    normalized_cps[cid] = rec
                history = raw.get("execution_history") if isinstance(raw.get("execution_history"), list) else []
                return {
                    "schema_version": "1.0",
                    **self._policy_metadata(),
                    "checkpoints": normalized_cps,
                    "execution_history": history[-100:],
                }

    def _save_single_checkpoint(self, cid: str, record: Dict[str, Any], history_entry: Dict[str, Any]) -> None:
        with self._registry_file_lock():
            state = self._load_state_raw()
            state.update(self._policy_metadata())
            state["checkpoints"][cid] = record
            hist = list(state.get("execution_history") or [])
            hist.append(history_entry)
            state["execution_history"] = hist[-100:]
            _atomic_write_json(self.state_path, state)

    def _refresh_effective_record_status(self, rec: Dict[str, Any], now_dt: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        out = dict(rec)
        spec = CHECKPOINT_SPECS[out["checkpoint_id"]]
        out.update(self._apply_policy_metadata(spec.to_metadata_dict()))
        ttl = spec.evidence_ttl_seconds
        if out.get("status") == CheckpointStatus.PASSED.value and ttl is not None:
            fresh, remaining, exp_iso, fresh_msg = _evaluate_freshness(
                out.get("checked_at") or out.get("timestamp"),
                out.get("expires_at"),
                max_age_seconds=min(float(ttl), self.max_evidence_age_seconds),
                now_dt=now_dt,
            )
            out["expires_at"] = exp_iso
            out["ttl_remaining_seconds"] = remaining
            if not fresh:
                out["status"] = CheckpointStatus.EXPIRED.value
                out["failure_reason"] = fresh_msg
        else:
            out.setdefault("ttl_remaining_seconds", 0.0 if out.get("status") != CheckpointStatus.PASSED.value else None)
        return out

    def get_checkpoint(self, checkpoint_id: str, *, now_dt: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        """Pure read-only lookup of one checkpoint's metadata, status, authorization, and evidence."""
        cid = normalize_checkpoint_id(checkpoint_id)
        with self._lock:
            state = self._load_state_raw()
            return self._refresh_effective_record_status(state["checkpoints"][cid], now_dt=now_dt)

    def get_all_checkpoints(self, *, now_dt: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        """Pure read-only overview of all six checkpoints (A–F); triggers zero live operations."""
        now = now_dt or _utc_now()
        with self._lock:
            state = self._load_state_raw()
            refreshed = {
                cid: self._refresh_effective_record_status(state["checkpoints"][cid], now_dt=now)
                for cid in CHECKPOINT_IDS
            }
            return {
                "schema_version": "1.0",
                **self._policy_metadata(),
                "evaluated_at": now.isoformat(),
                "state_path": str(self.state_path),
                "auto_chaining_enabled": False,
                "checkpoints": refreshed,
            }

    def _resolve_expected_identity(self, account_id: str) -> Optional[str]:
        norm = str(account_id).strip().upper()
        if norm in self.expected_account_identities:
            return self.expected_account_identities[norm]
        if self.readiness_mgr and hasattr(self.readiness_mgr, "get_readiness_summary"):
            try:
                summary = self.readiness_mgr.get_readiness_summary()
                deps = summary.get("dependencies") if isinstance(summary, dict) else []
                if isinstance(deps, dict):
                    deps = list(deps.values())
                for dep in deps or []:
                    if not isinstance(dep, dict):
                        continue
                    slot = dep.get("account_slot")
                    dep_acc = f"ACCOUNT_{slot}" if slot else str(dep.get("id") or "").upper()
                    if norm in dep_acc or dep_acc == norm:
                        ident = dep.get("canonical_account_identity") or dep.get("account_identity")
                        if ident and not is_masked_account_identity(str(ident)):
                            return str(ident).strip()
            except Exception:
                pass
        return None

    def _get_titan_manager(self) -> Any:
        if self.titan_mgr is not None:
            return self.titan_mgr
        from modules.titan_account_manager import get_titan_account_manager
        return get_titan_account_manager()

    def _default_titan_probe(
        self,
        *,
        account_identifier: Optional[str] = None,
        timeout_seconds: int = 8,
    ) -> Dict[str, Any]:
        from modules.generation_canary_policy import enforce_canary_boundary

        enforce_canary_boundary(
            "titan_imap_operation",
            details={"checkpoint": "A", "account_identifier": str(account_identifier or "SELECTED")},
        )
        tm = self._get_titan_manager()
        acc = tm.get_account(account_identifier) if account_identifier else tm.get_selected_sender()
        if not acc:
            raise CheckpointValidationError(
                "No enabled READY Titan sender account available for Checkpoint A verification."
            )
        if not acc.is_usable:
            st = acc.status.value if hasattr(acc.status, "value") else str(acc.status)
            raise CheckpointValidationError(
                f"Titan account '{acc.email}' ({acc.id}) is not READY/enabled (status={st}, enabled={acc.enabled})."
            )
        if hasattr(tm, "verify_mailbox_readonly"):
            return tm.verify_mailbox_readonly(acc.id, timeout=int(timeout_seconds), correlation_id="CHECKPOINT_A")
        ok, status, msg = tm.test_account(acc.id, timeout=int(timeout_seconds), correlation_id="CHECKPOINT_A", readonly=True)
        now_iso = _utc_now().isoformat()
        return {
            "verified": bool(ok),
            "account_id": acc.id,
            "email": acc.email,
            "status": status.value if hasattr(status, "value") else str(status),
            "drafts_folder": acc.metadata.get("drafts_folder", "Drafts"),
            "drafts_accessible": bool(ok),
            "connectivity_ok": bool(ok),
            "read_only": True,
            "draft_created": False,
            "message_sent": False,
            "checked_at": now_iso,
            "message": msg,
        }

    def _default_gemini_probe(
        self,
        *,
        account_id: str,
        profile_dir: Path,
        expected_identity: Optional[str] = None,
        timeout_seconds: float = 20.0,
        browser_session_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> AccountCapabilityResult:
        """
        Single-account live read-only Gemini capability inspection.
        Invoked ONLY when the operator explicitly executes Checkpoint B/C/D/E.
        Inspects /app mode-picker state read-only before navigating to /image so
        suppressed compact /image mode controls can be verified via account-bound /app DOM.
        Never mutates quarantine files, uploads images, enters prompts, or clicks Generate.
        """
        from playwright.sync_api import sync_playwright
        from modules.config import GEMINI_WEB_URL
        from modules.gemini_browser_automation import (
            ensure_authenticated,
            ensure_profile_lock_released,
            get_gemini_browser_launch_args,
        )
        from modules.gemini_images_automation import (
            inspect_gemini_app_mode_capability,
            inspect_gemini_images_page_capability,
            navigate_to_gemini_images,
        )

        ensure_profile_lock_released(browser_profile_dir=profile_dir)
        launch_args, ignore_default_args = get_gemini_browser_launch_args(
            account_id=account_id,
            browser_profile_dir=profile_dir,
            minimize_window=False,
        )
        context = None
        req_high = bool(self.require_thinking_high_available and self.require_thinking_high_selected)
        eff_session_id = str(browser_session_id or f"ckpt_sess_{account_id.lower()}_{uuid.uuid4().hex[:8]}").strip()
        eff_run_id = str(run_id or f"ckpt_run_{account_id.lower()}_{uuid.uuid4().hex[:8]}").strip()
        with sync_playwright() as p:
            try:
                try:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(profile_dir),
                        headless=False,
                        channel="chrome",
                        args=launch_args,
                        ignore_default_args=ignore_default_args,
                        no_viewport=True,
                    )
                except Exception:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(profile_dir),
                        headless=False,
                        args=launch_args,
                        ignore_default_args=ignore_default_args,
                        viewport={"width": 1366, "height": 850},
                    )
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(GEMINI_WEB_URL, timeout=int(max(timeout_seconds, 10.0) * 1000), wait_until="domcontentloaded")
                ensure_authenticated(page, login_timeout_seconds=min(float(timeout_seconds), 15.0), browser_profile_dir=profile_dir)

                app_cap = inspect_gemini_app_mode_capability(
                    page,
                    account_id=account_id,
                    timeout_seconds=timeout_seconds,
                    select_neon_if_available=False,
                    require_thinking_high=req_high,
                    browser_profile_dir=str(profile_dir),
                    browser_session_id=eff_session_id,
                    run_id=eff_run_id,
                )
                navigate_to_gemini_images(page, timeout_seconds=timeout_seconds)
                cap = inspect_gemini_images_page_capability(
                    page,
                    account_id=account_id,
                    timeout_seconds=timeout_seconds,
                    probe_quality_selection=False,
                    require_thinking_high=req_high,
                    require_neon_selected=True,
                    require_attachment_ready=self.require_attachment_ready,
                    prior_mode_evidence=app_cap,
                    browser_profile_dir=str(profile_dir),
                    browser_session_id=eff_session_id,
                    run_id=eff_run_id,
                    expected_browser_profile=str(profile_dir),
                    expected_session_id=eff_session_id,
                    expected_run_id=eff_run_id,
                )
                if isinstance(cap, AccountCapabilityResult) and not cap.account_identity and expected_identity:
                    pass  # Fail closed when unconfirmed identity cannot be extracted from live session
                return cap
            finally:
                try:
                    if context is not None:
                        context.close()
                except Exception as close_exc:
                    logger.warning(f"[READINESS_CHECKPOINTS] Clean close note for {account_id}: {close_exc}")

    def _run_checkpoint_a(
        self,
        *,
        auth_record: Dict[str, Any],
        account_identifier: Optional[str] = None,
        live_executor: Optional[Callable[..., Dict[str, Any]]] = None,
        timeout_seconds: int = 8,
    ) -> Dict[str, Any]:
        from modules.generation_canary_policy import enforce_canary_boundary

        enforce_canary_boundary(
            "titan_imap_operation",
            details={"checkpoint": "A", "operator_id": auth_record["operator_id"]},
        )
        with _readonly_titan_mutation_guard() as blocked_writes:
            raw = (
                live_executor(account_identifier=account_identifier, timeout_seconds=timeout_seconds)
                if live_executor is not None
                else self._default_titan_probe(account_identifier=account_identifier, timeout_seconds=timeout_seconds)
            )
        if not isinstance(raw, dict):
            raise CheckpointValidationError("Titan verification result must be a dictionary.")
        if blocked_writes or raw.get("draft_created") or raw.get("message_sent"):
            raise PermissionError(
                f"Titan Checkpoint A violated read-only invariant (blocked_writes={blocked_writes}, "
                f"draft_created={raw.get('draft_created')}, message_sent={raw.get('message_sent')})."
            )
        verified = bool(raw.get("verified") and raw.get("connectivity_ok", True) and raw.get("drafts_accessible", True))
        checked_at = str(raw.get("checked_at") or _utc_now().isoformat())
        ttl = float(CHECKPOINT_SPECS["A"].evidence_ttl_seconds or self.max_evidence_age_seconds)
        expires_at = _compute_expires_at(checked_at, ttl)
        sanitized_evidence = {
            "account_id": str(raw.get("account_id") or ""),
            "email": str(raw.get("email") or ""),
            "drafts_folder": str(raw.get("drafts_folder") or "Drafts"),
            "connectivity_ok": bool(raw.get("connectivity_ok", verified)),
            "drafts_accessible": bool(raw.get("drafts_accessible", verified)),
            "read_only": True,
            "draft_created": False,
            "message_sent": False,
            "imap_status": str(raw.get("status") or ("READY" if verified else "FAILED")),
            "message": str(raw.get("message") or ""),
        }
        status = CheckpointStatus.PASSED.value if verified else CheckpointStatus.FAILED.value
        return {
            "status": status,
            "timestamp": checked_at,
            "checked_at": checked_at,
            "expires_at": expires_at,
            "evidence": sanitized_evidence,
            "failure_reason": None if verified else (sanitized_evidence["message"] or "Titan mailbox check failed."),
            "quarantine_mutated": False,
        }

    def _run_gemini_checkpoint(
        self,
        *,
        cid: str,
        auth_record: Dict[str, Any],
        expected_identity: Optional[str] = None,
        live_executor: Optional[Callable[..., Any]] = None,
        persist_live_capability: bool = True,
        require_thinking_high_available: Optional[bool] = None,
        require_thinking_high_selected: Optional[bool] = None,
        require_attachment_ready: Optional[bool] = None,
    ) -> Dict[str, Any]:
        eff_req_high_avail = (
            self.require_thinking_high_available
            if require_thinking_high_available is None
            else bool(require_thinking_high_available)
        )
        eff_req_high_sel = (
            self.require_thinking_high_selected
            if require_thinking_high_selected is None
            else bool(require_thinking_high_selected)
        )
        eff_req_attach = (
            self.require_attachment_ready
            if require_attachment_ready is None
            else bool(require_attachment_ready)
        )
        account_id = GEMINI_CHECKPOINT_ACCOUNTS[cid]
        eff_expected = expected_identity or self._resolve_expected_identity(account_id)
        profile_dir = get_canonical_gemini_profile_path(account_id)

        q_file = _get_active_quarantine_file()
        r_file = _get_operator_releases_file()
        pre_q = _snapshot_file_sha256(q_file)
        pre_r = _snapshot_file_sha256(r_file)
        pre_q_state, pre_q_reason = is_account_quarantined(account_id)

        try:
            probe_session_id: Optional[str] = None
            probe_run_id: Optional[str] = None
            if live_executor is not None:
                raw_cap = live_executor(account_id=account_id, expected_identity=eff_expected, profile_dir=profile_dir)
            else:
                probe_session_id = f"ckpt_sess_{cid.lower()}_{uuid.uuid4().hex[:8]}"
                probe_run_id = f"ckpt_run_{cid.lower()}_{uuid.uuid4().hex[:8]}"
                raw_cap = self._default_gemini_probe(
                    account_id=account_id,
                    profile_dir=profile_dir,
                    expected_identity=eff_expected,
                    browser_session_id=probe_session_id,
                    run_id=probe_run_id,
                )
            raw_dict = _extract_cap_dict(raw_cap, account_id=account_id)
            exp_prof = str(profile_dir) if (probe_session_id is not None or raw_dict.get("browser_profile_dir")) else None
            validation = validate_gemini_checkpoint_evidence(
                raw_cap,
                account_id=account_id,
                expected_identity=eff_expected,
                expected_browser_profile=exp_prof,
                expected_session_id=probe_session_id,
                expected_run_id=probe_run_id,
                max_age_seconds=self.max_evidence_age_seconds,
                require_thinking_high_available=eff_req_high_avail,
                require_thinking_high_selected=eff_req_high_sel,
                require_attachment_ready=eff_req_attach,
            )
        finally:
            post_q = _snapshot_file_sha256(q_file)
            post_r = _snapshot_file_sha256(r_file)
            post_q_state, _ = is_account_quarantined(account_id)

        q_mutated = (
            pre_q != post_q
            or pre_r != post_r
            or pre_q_state != post_q_state
        )

        checked_at = str(validation.get("checked_at") or _utc_now().isoformat())
        expires_at = validation.get("expires_at") or _compute_expires_at(checked_at, self.max_evidence_age_seconds)
        passed = bool(validation.get("valid")) and not q_mutated
        failure_reason = None
        if q_mutated:
            passed = False
            failure_reason = (
                f"QUARANTINE_STATE_MUTATION_FORBIDDEN: Quarantine or release files mutated during read-only inspection of {account_id}."
            )
        elif not validation.get("valid"):
            failure_reason = validation.get("reason")

        if (
            persist_live_capability
            and isinstance(raw_cap, AccountCapabilityResult)
            and raw_cap.is_live
            and raw_cap.source_type == CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value
            and not q_mutated
        ):
            try:
                _save_persisted_capability_state(account_id, raw_cap)
            except Exception as rec_exc:
                logger.warning(f"[READINESS_CHECKPOINTS] Non-fatal capability mirror note for {account_id}: {rec_exc}")

        evidence = {
            **validation,
            "quarantined": bool(post_q_state),
            "quarantine_reason": pre_q_reason if post_q_state else None,
            "quarantine_mutated": bool(q_mutated),
            "profile_dir": str(profile_dir),
            "operator_id": auth_record["operator_id"],
        }
        return {
            "status": CheckpointStatus.PASSED.value if passed else CheckpointStatus.FAILED.value,
            "timestamp": checked_at,
            "checked_at": checked_at,
            "expires_at": expires_at,
            "evidence": evidence,
            "failure_reason": failure_reason,
            "quarantine_mutated": bool(q_mutated),
        }

    def _evaluate_final_readiness_local(
        self,
        *,
        require_titan_checkpoint: bool = True,
        now_dt: Optional[datetime.datetime] = None,
        require_thinking_high_available: Optional[bool] = None,
        require_thinking_high_selected: Optional[bool] = None,
        require_attachment_ready: Optional[bool] = None,
    ) -> Dict[str, Any]:
        now = now_dt or _utc_now()
        eff_req_high_avail = (
            self.require_thinking_high_available
            if require_thinking_high_available is None
            else bool(require_thinking_high_available)
        )
        eff_req_high_sel = (
            self.require_thinking_high_selected
            if require_thinking_high_selected is None
            else bool(require_thinking_high_selected)
        )
        eff_req_attach = (
            self.require_attachment_ready
            if require_attachment_ready is None
            else bool(require_attachment_ready)
        )
        state = self._load_state_raw()
        refreshed = {
            cid: self._refresh_effective_record_status(state["checkpoints"][cid], now_dt=now)
            for cid in ("A", "B", "C", "D", "E")
        }

        titan_rec = refreshed["A"]
        titan_ok = (
            titan_rec["status"] == CheckpointStatus.PASSED.value
            and bool(titan_rec.get("evidence", {}).get("read_only", True))
            and not bool(titan_rec.get("evidence", {}).get("draft_created"))
            and not bool(titan_rec.get("evidence", {}).get("message_sent"))
        )

        eligible_accounts: List[str] = []
        blocked_accounts: Dict[str, str] = {}
        expiry_candidates: List[str] = []
        if titan_ok and titan_rec.get("expires_at"):
            expiry_candidates.append(str(titan_rec["expires_at"]))

        for cid in ("B", "C", "D", "E"):
            acc_id = GEMINI_CHECKPOINT_ACCOUNTS[cid]
            rec = refreshed[cid]
            st = rec["status"]
            q_active, q_reason = is_account_quarantined(acc_id)
            if q_active:
                blocked_accounts[acc_id] = f"Account quarantined: {q_reason}"
                continue
            if st != CheckpointStatus.PASSED.value:
                blocked_accounts[acc_id] = f"Checkpoint {cid} is {st}: {rec.get('failure_reason') or 'not freshly verified'}"
                continue
            ev = rec.get("evidence") or {}
            # Re-verify Stage 3 evidence completeness on stored evidence
            recheck = validate_gemini_checkpoint_evidence(
                ev,
                account_id=acc_id,
                expected_identity=None,
                max_age_seconds=self.max_evidence_age_seconds,
                now_dt=now,
                require_thinking_high_available=eff_req_high_avail,
                require_thinking_high_selected=eff_req_high_sel,
                require_attachment_ready=eff_req_attach,
            )
            if not recheck.get("valid"):
                blocked_accounts[acc_id] = recheck.get("reason") or "Capability evidence failed Stage 3 check."
                continue
            if rec.get("quarantine_mutated"):
                blocked_accounts[acc_id] = "Quarantine state mutation detected during inspection."
                continue
            eligible_accounts.append(acc_id)
            if recheck.get("expires_at"):
                expiry_candidates.append(str(recheck["expires_at"]))

        reasons: List[str] = []
        if require_titan_checkpoint and not titan_ok:
            reasons.append(
                f"Titan Checkpoint A is {titan_rec['status']}: {titan_rec.get('failure_reason') or 'not verified'}"
            )
        if not eligible_accounts:
            reasons.append(
                "No eligible non-quarantined Gemini account holds fresh verified 4 Neon + Thinking High capability."
                if eff_req_high_sel
                else "No eligible non-quarantined Gemini account holds fresh verified 4 Neon + Gemini Images capability."
            )

        canary_gate_allowed = (len(reasons) == 0)
        earliest_expiry: Optional[str] = None
        parsed_exps = [(_parse_iso_utc(e), e) for e in expiry_candidates if _parse_iso_utc(e) is not None]
        if parsed_exps:
            earliest_expiry = min(parsed_exps, key=lambda pair: pair[0])[1]

        return {
            "timestamp": now.isoformat(),
            "checked_at": now.isoformat(),
            "expires_at": earliest_expiry,
            **self._policy_metadata(),
            "titan_checkpoint_required": bool(require_titan_checkpoint),
            "titan_verified": bool(titan_ok),
            "eligible_accounts": eligible_accounts,
            "blocked_accounts": blocked_accounts,
            "checkpoint_statuses": {cid: refreshed[cid]["status"] for cid in ("A", "B", "C", "D", "E")},
            "canary_gate_allowed": canary_gate_allowed,
            "blocking_reasons": reasons,
        }

    def run_checkpoint(
        self,
        checkpoint_id: str,
        *,
        authorization: Optional[Dict[str, Any]],
        account_identifier: Optional[str] = None,
        expected_identity: Optional[str] = None,
        live_executor: Optional[Callable[..., Any]] = None,
        timeout_seconds: int = 8,
        require_titan_checkpoint: bool = True,
        persist_live_capability: bool = True,
        require_thinking_high_available: Optional[bool] = None,
        require_thinking_high_selected: Optional[bool] = None,
        require_attachment_ready: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        Execute strictly ONE explicitly authorized checkpoint (`A`, `B`, `C`, `D`, `E`, or `F`).
        Never chains into any subsequent checkpoint or generation execution.
        """
        cid = normalize_checkpoint_id(checkpoint_id)
        auth_record = normalize_operator_authorization(authorization, expected_checkpoint_id=cid)
        spec = CHECKPOINT_SPECS[cid]

        with self._lock:
            outcome: Dict[str, Any]
            try:
                if cid == "A":
                    outcome = self._run_checkpoint_a(
                        auth_record=auth_record,
                        account_identifier=account_identifier,
                        live_executor=live_executor,
                        timeout_seconds=timeout_seconds,
                    )
                elif cid in ("B", "C", "D", "E"):
                    outcome = self._run_gemini_checkpoint(
                        cid=cid,
                        auth_record=auth_record,
                        expected_identity=expected_identity,
                        live_executor=live_executor,
                        persist_live_capability=persist_live_capability,
                        require_thinking_high_available=require_thinking_high_available,
                        require_thinking_high_selected=require_thinking_high_selected,
                        require_attachment_ready=require_attachment_ready,
                    )
                else:  # cid == "F"
                    agg = self._evaluate_final_readiness_local(
                        require_titan_checkpoint=require_titan_checkpoint,
                        require_thinking_high_available=require_thinking_high_available,
                        require_thinking_high_selected=require_thinking_high_selected,
                        require_attachment_ready=require_attachment_ready,
                    )
                    passed = bool(agg["canary_gate_allowed"])
                    outcome = {
                        "status": CheckpointStatus.PASSED.value if passed else CheckpointStatus.FAILED.value,
                        "timestamp": agg["timestamp"],
                        "checked_at": agg["checked_at"],
                        "expires_at": agg["expires_at"],
                        "evidence": agg,
                        "failure_reason": None if passed else "; ".join(agg["blocking_reasons"]),
                        "quarantine_mutated": False,
                    }
            except Exception as exc:
                now_iso = _utc_now().isoformat()
                outcome = {
                    "status": CheckpointStatus.FAILED.value,
                    "timestamp": now_iso,
                    "checked_at": now_iso,
                    "expires_at": None,
                    "evidence": {"error": str(exc)},
                    "failure_reason": str(exc),
                    "quarantine_mutated": False,
                }

            record = {
                **spec.to_metadata_dict(),
                "status": outcome["status"],
                "timestamp": outcome["timestamp"],
                "checked_at": outcome["checked_at"],
                "expires_at": outcome["expires_at"],
                "operator_authorization": auth_record,
                "evidence": outcome["evidence"],
                "failure_reason": outcome["failure_reason"],
                "quarantine_mutated": bool(outcome.get("quarantine_mutated", False)),
            }
            history_entry = {
                "checkpoint_id": cid,
                "status": record["status"],
                "timestamp": record["timestamp"],
                "operator_id": auth_record["operator_id"],
                "authorization_id": auth_record["authorization_id"],
                "failure_reason": record["failure_reason"],
            }
            self._save_single_checkpoint(cid, record, history_entry)
            return self._refresh_effective_record_status(record)

    def _collect_required_checkpoint_ttls(
        self,
        *,
        now: datetime.datetime,
        require_titan_checkpoint: bool,
        require_checkpoint_f_passed: bool,
        target_account: Optional[str],
        min_remaining_ttl_seconds: float,
    ) -> Tuple[Dict[str, Optional[float]], List[str], List[str], Dict[str, Any]]:
        """
        Compute exact remaining TTLs for every checkpoint (A-F) and bind the
        evidence provenance required for CANARY_START.
        """
        all_cp = self.get_all_checkpoints(now_dt=now)["checkpoints"]
        ttl_map: Dict[str, Optional[float]] = {
            cid: (
                round(float(all_cp[cid]["ttl_remaining_seconds"]), 2)
                if all_cp[cid].get("ttl_remaining_seconds") is not None
                else None
            )
            for cid in CHECKPOINT_IDS
        }
        acc_to_cid = {acc: cid for cid, acc in GEMINI_CHECKPOINT_ACCOUNTS.items()}
        required_cids: List[str] = []
        if require_titan_checkpoint:
            required_cids.append("A")
        gemini_cid = acc_to_cid.get(str(target_account or "").strip().upper())
        if gemini_cid:
            required_cids.append(gemini_cid)
        else:
            # Determine any non-quarantined Gemini account checkpoint when no eligible account was found
            for cid, acc in GEMINI_CHECKPOINT_ACCOUNTS.items():
                q_active, _ = is_account_quarantined(acc)
                if not q_active:
                    required_cids.append(cid)
        if require_checkpoint_f_passed:
            required_cids.append("F")

        needing_refresh: List[str] = []
        ttl_reasons: List[str] = []
        eff_min_ttl = max(0.0, float(min_remaining_ttl_seconds or 0.0))
        for cid in required_cids:
            rec = all_cp[cid]
            st = rec.get("status")
            rem = ttl_map.get(cid)
            if st != CheckpointStatus.PASSED.value:
                if cid not in needing_refresh:
                    needing_refresh.append(cid)
                continue
            if rem is None or float(rem) <= 0.0:
                if cid not in needing_refresh:
                    needing_refresh.append(cid)
                ttl_reasons.append(f"Checkpoint {cid} has expired (ttl_remaining=0.0s); refresh Checkpoint {cid}.")
            elif eff_min_ttl > 0.0 and float(rem) < eff_min_ttl:
                if cid not in needing_refresh:
                    needing_refresh.append(cid)
                ttl_reasons.append(
                    f"Checkpoint {cid} remaining TTL ({float(rem):.2f}s) is below required freshness threshold "
                    f"({eff_min_ttl:.1f}s); refresh Checkpoint {cid} before CANARY_START."
                )

        bound_gemini_cid = gemini_cid or "B"
        rec_a = all_cp["A"]
        rec_g = all_cp[bound_gemini_cid]
        rec_f = all_cp["F"]
        ev_a = rec_a.get("evidence") or {}
        ev_g = rec_g.get("evidence") or {}
        binding = {
            "A": {
                "status": rec_a.get("status"),
                "checked_at": rec_a.get("checked_at"),
                "expires_at": rec_a.get("expires_at"),
                "ttl_remaining_seconds": ttl_map.get("A"),
                "authorization_id": (rec_a.get("operator_authorization") or {}).get("authorization_id"),
                "account_id": ev_a.get("account_id"),
                "email": ev_a.get("email"),
                "read_only": ev_a.get("read_only"),
            },
            bound_gemini_cid: {
                "checkpoint_id": bound_gemini_cid,
                "status": rec_g.get("status"),
                "checked_at": rec_g.get("checked_at"),
                "expires_at": rec_g.get("expires_at"),
                "ttl_remaining_seconds": ttl_map.get(bound_gemini_cid),
                "authorization_id": (rec_g.get("operator_authorization") or {}).get("authorization_id"),
                "account_id": ev_g.get("account_id"),
                "account_identity": ev_g.get("account_identity"),
                "browser_profile_dir": ev_g.get("browser_profile_dir"),
                "browser_session_id": ev_g.get("browser_session_id"),
                "run_id": ev_g.get("run_id"),
                "neon_selected": ev_g.get("neon_selected"),
                "attachment_ready": ev_g.get("attachment_ready"),
                "thinking_high_status": ev_g.get("thinking_high_status"),
            },
            "F": {
                "status": rec_f.get("status"),
                "checked_at": rec_f.get("checked_at"),
                "expires_at": rec_f.get("expires_at"),
                "ttl_remaining_seconds": ttl_map.get("F"),
                "authorization_id": (rec_f.get("operator_authorization") or {}).get("authorization_id"),
                "titan_checkpoint_required": bool(require_titan_checkpoint),
            },
        }
        return ttl_map, needing_refresh, ttl_reasons, binding

    def evaluate_canary_readiness_gate(
        self,
        *,
        candidates: Optional[List[Dict[str, Any]]] = None,
        pinned_account_id: Optional[str] = None,
        authorization: Optional[Dict[str, Any]] = None,
        metadata_dir: Optional[Path] = None,
        thumbnails_dir: Optional[Path] = None,
        require_titan_checkpoint: bool = True,
        require_checkpoint_f_passed: bool = True,
        require_operator_authorization: bool = True,
        min_remaining_ttl_seconds: float = 0.0,
        now_dt: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        """
        Stage 5 fail-closed Canary Readiness Gate.

        Requires BEFORE permitting a GENERATION_ONLY_CANARY request:
          1. Checkpoint F (when required) & all applicable A–E readiness checks freshly PASSED.
          2. Explicit operator authorization record for 'CANARY_START' (when required).
          3. Exactly ONE explicitly selected candidate video (`len(candidates) == 1`).
          4. Validated original thumbnail identity (identity binding + readable source thumbnail + SHA-256).
          5. Exactly ONE eligible, freshly verified, non-quarantined Gemini account.
          6. Canary policy constraints locked: max 1 Generate submission, 0 retries,
             0 replacements, 0 clarifications, stop before email drafting & Titan, Full Diagnostic Bundle afterward.
        """
        now = now_dt or _utc_now()
        blocking_reasons: List[str] = []
        auth_record: Optional[Dict[str, Any]] = None

        if require_operator_authorization:
            try:
                auth_record = normalize_operator_authorization(
                    authorization,
                    expected_checkpoint_id="CANARY_START",
                )
            except Exception as auth_exc:
                blocking_reasons.append(f"Canary operator authorization invalid: {auth_exc}")

        agg = self._evaluate_final_readiness_local(
            require_titan_checkpoint=require_titan_checkpoint,
            now_dt=now,
        )
        checkpoint_f = self.get_checkpoint("F", now_dt=now)
        if require_checkpoint_f_passed:
            if checkpoint_f["status"] != CheckpointStatus.PASSED.value:
                blocking_reasons.append(
                    f"Checkpoint F (Final Readiness Assessment) must be PASSED; current status is {checkpoint_f['status']}."
                )
        blocking_reasons.extend(agg["blocking_reasons"])

        selected_account: Optional[str] = None
        eligible = list(agg["eligible_accounts"])
        if pinned_account_id:
            norm_pin = str(pinned_account_id).strip().upper()
            if norm_pin not in eligible:
                reason_detail = agg["blocked_accounts"].get(norm_pin) or f"{norm_pin} lacks fresh verified capability."
                blocking_reasons.append(f"Selected canary account '{norm_pin}' is ineligible: {reason_detail}")
            else:
                selected_account = norm_pin
        elif eligible:
            selected_account = eligible[0]

        eff_target_acc = selected_account or (str(pinned_account_id).strip().upper() if pinned_account_id else None)
        ttl_map, needing_refresh, ttl_reasons, ckpt_binding = self._collect_required_checkpoint_ttls(
            now=now,
            require_titan_checkpoint=require_titan_checkpoint,
            require_checkpoint_f_passed=require_checkpoint_f_passed,
            target_account=eff_target_acc,
            min_remaining_ttl_seconds=min_remaining_ttl_seconds,
        )
        blocking_reasons.extend(ttl_reasons)

        candidate_info: Dict[str, Any] = {}
        if candidates is not None:
            if not isinstance(candidates, list) or len(candidates) != 1 or not isinstance(candidates[0], dict):
                blocking_reasons.append(
                    f"Canary requires exactly 1 explicitly selected candidate video (received {len(candidates) if isinstance(candidates, list) else type(candidates).__name__})."
                )
            else:
                cand = dict(candidates[0])
                from modules.public_figure_alternative_workflow import validate_safe_video_id
                raw_vid = str(cand.get("video_id") or "").strip()
                try:
                    safe_vid = validate_safe_video_id(raw_vid)
                    cand["video_id"] = safe_vid
                    eff_meta_dir = Path(metadata_dir) if metadata_dir else (PROJECT_ROOT / "data" / "metadata")
                    from modules.identity_binding_validator import validate_identity_binding
                    ident_res = validate_identity_binding(candidate=cand, metadata_dir=eff_meta_dir)
                    if not ident_res.is_valid:
                        blocking_reasons.append(
                            f"Original video identity validation failed for '{safe_vid}': {ident_res.error_message}"
                        )

                    thumb_path_raw = cand.get("source_thumbnail_path") or cand.get("original_thumbnail_path")
                    eff_thumb_dir = Path(thumbnails_dir) if thumbnails_dir else (PROJECT_ROOT / "data" / "thumbnails")
                    resolved_thumb: Optional[Path] = None
                    if thumb_path_raw and Path(thumb_path_raw).exists():
                        resolved_thumb = Path(thumb_path_raw)
                    else:
                        for ext in (".jpg", ".png", ".webp", ".jpeg"):
                            cand_p = eff_thumb_dir / f"{safe_vid}{ext}"
                            if cand_p.exists():
                                resolved_thumb = cand_p
                                break

                    if resolved_thumb is None or not resolved_thumb.exists():
                        blocking_reasons.append(
                            f"Original thumbnail file missing for candidate '{safe_vid}'."
                        )
                    else:
                        from modules.thumbnail_downloader import validate_image
                        validate_image(resolved_thumb, min_std=1.0)
                        thumb_sha256 = hashlib.sha256(resolved_thumb.read_bytes()).hexdigest()
                        candidate_info = {
                            "video_id": safe_vid,
                            "source_thumbnail_path": str(resolved_thumb.resolve()),
                            "original_thumbnail_sha256": thumb_sha256,
                            "identity_status": ident_res.status.value,
                        }
                except Exception as cand_exc:
                    blocking_reasons.append(f"Candidate/original thumbnail validation failed: {cand_exc}")

        # Deduplicate preserving order
        seen: set = set()
        unique_reasons: List[str] = []
        for msg in blocking_reasons:
            if msg not in seen:
                seen.add(msg)
                unique_reasons.append(msg)

        from modules.generation_canary_policy import DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS
        allowed = len(unique_reasons) == 0
        return {
            "allowed": allowed,
            "evaluated_at": now.isoformat(),
            "expires_at": agg["expires_at"],
            **self._policy_metadata(),
            "selected_account": selected_account,
            "eligible_accounts": eligible,
            "blocked_accounts": agg["blocked_accounts"],
            "titan_verified": agg["titan_verified"],
            "checkpoint_f_status": checkpoint_f["status"],
            "checkpoint_statuses": agg["checkpoint_statuses"],
            "checkpoint_ttl_remaining_seconds": ttl_map,
            "checkpoints_needing_refresh": needing_refresh,
            "min_remaining_ttl_seconds": float(min_remaining_ttl_seconds or 0.0),
            "checkpoint_evidence_binding": ckpt_binding,
            "candidate": candidate_info,
            "operator_authorization": auth_record,
            "blocking_reasons": unique_reasons,
            "execution_constraints": {
                "execution_mode": "GENERATION_ONLY_CANARY",
                "max_videos": 1,
                "max_generate_submissions": 1,
                "generation_timeout_seconds": float(DEFAULT_CANARY_GENERATION_TIMEOUT_SECONDS),
                "allow_retries": False,
                "allow_replacements": False,
                "allow_clarifications": False,
                "allow_email_drafting": False,
                "allow_titan_operations": False,
                "require_full_diagnostic_bundle": True,
            },
        }


_GLOBAL_CHECKPOINT_MGR: Optional[ReadinessCheckpointManager] = None
_CHECKPOINT_MGR_LOCK = threading.Lock()


def get_readiness_checkpoint_manager() -> ReadinessCheckpointManager:
    global _GLOBAL_CHECKPOINT_MGR
    with _CHECKPOINT_MGR_LOCK:
        if _GLOBAL_CHECKPOINT_MGR is None:
            from modules.gemini_account_router import PRODUCTION_GEMINI_IMAGES_POLICY
            _GLOBAL_CHECKPOINT_MGR = ReadinessCheckpointManager(
                require_thinking_high_available=PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_available"],
                require_thinking_high_selected=PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_selected"],
                require_attachment_ready=PRODUCTION_GEMINI_IMAGES_POLICY["require_attachment_ready"],
            )
        return _GLOBAL_CHECKPOINT_MGR
