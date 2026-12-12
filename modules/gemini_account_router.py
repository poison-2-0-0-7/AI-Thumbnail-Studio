"""
gemini_account_router.py
========================

Multi-Account & Multi-Slot Gemini Browser Profile Router.

Provides deterministic round-robin routing across isolated persistent browser profiles
and generation slots supporting up to 4 concurrent generation workers (1 per account):
  - Account 1: data/browser_profiles/account_1/
  - Account 2: data/browser_profiles/account_2/
  - Account 3: data/browser_profiles/account_3/
  - Account 4: data/browser_profiles/account_4/

Guarantees:
- Strict profile isolation (zero profile sharing / zero cross-profile cookie copying).
- Resource lifecycle model: AVAILABLE -> IN_USE / GENERATING -> RELEASED / AVAILABLE.
- Deterministic round-robin rotation across sequential video generations.
- Thread-safe mutual exclusion and account runtime state management.
- Failsafe release and exception safety.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Set, Tuple, Union

from loguru import logger
from pydantic import BaseModel, Field as PydanticField

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_BROWSER_PROFILES_DIR,
    GEMINI_ACCOUNT_PREFLIGHT_TIMEOUT_SECONDS,
    GEMINI_ACTIVE_GENERATION_GRACE_SECONDS,
    GEMINI_GENERATION_TIMEOUT_SECONDS,
    MAX_CONCURRENT_IMAGE_GENERATIONS,
    PROJECT_ROOT,
)


@dataclass
class GeminiAccountLease:
    """Authoritative contract representing an acquired Gemini browser account lease."""
    slot_id: int
    account_id: str
    profile_dir: Path
    health_state: AccountHealthState
    lease_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    video_id: str = ""
    acquired_at: str = field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat())


import json
import shutil
import tempfile

class AccountRuntimeState(str, Enum):
    """Runtime lifecycle states for a Gemini account generation slot."""
    AVAILABLE = "AVAILABLE"
    RESERVED = "RESERVED"
    GENERATING = "GENERATING"
    RELEASED = "RELEASED"
    FAILED = "FAILED"
    IN_USE = "IN_USE"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


class AccountAuthState(str, Enum):
    """Independent authentication state for a Gemini account."""
    AUTHENTICATED = "AUTHENTICATED"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    AUTH_CHECK_PENDING = "AUTH_CHECK_PENDING"
    AUTH_CHECK_FAILED = "AUTH_CHECK_FAILED"


class AccountQuarantineState(str, Enum):
    """Independent quarantine state for a Gemini account."""
    QUARANTINED = "QUARANTINED"
    NOT_QUARANTINED = "NOT_QUARANTINED"


class AccountHealthState(str, Enum):
    """Explicit authentication and operational health states for a Gemini account."""
    READY = "READY"
    HEALTHY = "READY"  # Backwards compatibility alias
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    AUTH_REQUIRED = "LOGIN_REQUIRED"  # Backwards compatibility alias
    PROBE_TIMEOUT = "PROBE_TIMEOUT"
    BROWSER_UNAVAILABLE = "BROWSER_UNAVAILABLE"
    PROFILE_LOCKED = "PROFILE_LOCKED"
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    QUARANTINED = "QUARANTINED"
    AUTHENTICATED_QUARANTINED = "QUARANTINED"  # Backwards compatibility alias
    AUTH_UNKNOWN = "AUTH_UNKNOWN"
    UNKNOWN = "AUTH_UNKNOWN"  # Backwards compatibility alias


_DISALLOWED_ACCOUNT_HEALTH_STATES = (
    AccountHealthState.AUTH_REQUIRED,
    AccountHealthState.LOGIN_REQUIRED,
    AccountHealthState.QUARANTINED,
    AccountHealthState.CAPABILITY_UNAVAILABLE,
)

_INCAPABLE_CAPABILITY_STATUSES = frozenset({
    "NEON_HIGH_UNAVAILABLE",
    "GEMINI_UI_UNAVAILABLE",
    "AUTHENTICATION_FAILURE",
})


class NoHealthyGeminiAccountsError(RuntimeError):
    """Raised when all Gemini browser accounts are unauthenticated, quarantined, or disabled."""
    pass


class AccountCapabilityStatus(str, Enum):
    """Explicit account capability preflight states (Phase 15.1.4)."""
    AUTHENTICATION_FAILURE = "AUTHENTICATION_FAILURE"
    GEMINI_UI_UNAVAILABLE = "GEMINI_UI_UNAVAILABLE"
    NEON_HIGH_UNAVAILABLE = "NEON_HIGH_UNAVAILABLE"
    ACCOUNT_CAPABILITY_UNCONFIRMED = "ACCOUNT_CAPABILITY_UNCONFIRMED"
    READY = "READY"


class CapabilityEvidenceSource(str, Enum):
    """Explicit provenance taxonomy for Gemini account capability evidence (Phase 15.1.6)."""
    LIVE_GEMINI_IMAGES_DOM = "LIVE_GEMINI_IMAGES_DOM"
    OFFLINE_FIXTURE = "OFFLINE_FIXTURE"
    HISTORICAL_SNAPSHOT = "HISTORICAL_SNAPSHOT"
    COOKIE_ONLY = "COOKIE_ONLY"
    SYNTHETIC_TELEMETRY = "SYNTHETIC_TELEMETRY"
    UNSPECIFIED = "UNSPECIFIED"


DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS: float = 300.0

# Canonical production capability policy for Gemini Images image generation (Phase 16.3 / 16.4):
# - Thinking High is NOT required for image generation and is tracked separately.
# - Canonical account identity, 4 Neon available+selected, ready Images composer,
#   attachment readiness, and <=300s live DOM TTL ARE required.
PRODUCTION_GEMINI_IMAGES_POLICY: Dict[str, bool] = {
    "require_thinking_high_available": False,
    "require_thinking_high_selected": False,
    "require_neon_selected": True,
    "require_attachment_ready": True,
}
PRODUCTION_GEMINI_IMAGES_POLICY_VERSION: str = "PRODUCTION_GEMINI_IMAGES_POLICY_V2_PHASE16_8"


def _normalize_account_id(account_id: Optional[str]) -> str:
    return str(account_id or "").strip().upper()


def is_masked_account_identity(identity: Optional[str]) -> bool:
    """Return True if an identity string contains masking characters (e.g. 'v***2@gmail.com')."""
    raw = str(identity or "").strip()
    return bool(raw and ("*" in raw or "•" in raw))


def mask_account_email(email_or_str: Optional[str]) -> str:
    """Mask email addresses safely for UI display and logging (e.g. v***2@gmail.com)."""
    if not email_or_str:
        return ""
    if is_masked_account_identity(email_or_str):
        return str(email_or_str).strip()

    def _mask(match: re.Match[str]) -> str:
        em = match.group(0)
        parts = em.split("@", 1)
        if len(parts) != 2:
            return em
        name, domain = parts
        if len(name) <= 2:
            masked_name = f"{name[0]}*" if name else "*"
        else:
            masked_name = f"{name[0]}***{name[-1]}"
        return f"{masked_name}@{domain}"

    return re.sub(r"(?<![*•])[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9-.]+", _mask, str(email_or_str))


def _extract_all_emails_from_identity(identity: Optional[str]) -> List[str]:
    """
    Extract complete, unmasked email addresses from an identity string.
    Returns [] immediately if the input is masked (never extracts substrings like '2@gmail.com').
    """
    raw = str(identity or "").strip()
    if not raw or is_masked_account_identity(raw):
        return []
    matches = re.findall(
        r"(?<![A-Za-z0-9._%+*•-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
        raw,
    )
    unique: List[str] = []
    for m in matches:
        em = m.strip().lower()
        if em and ".." not in em and em not in unique:
            unique.append(em)
    return unique


def _extract_email_from_identity(identity: Optional[str]) -> str:
    """
    Extract a single unambiguous canonical email from an identity string.
    Returns '' for missing, masked, or ambiguous multi-email values.
    """
    emails = _extract_all_emails_from_identity(identity)
    if len(emails) != 1:
        return ""
    return emails[0]


def validate_canonical_identity(
    identity: Optional[str],
    *,
    ambiguous_flag: bool = False,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Strictly validate a canonical account identity.
    Never derives canonical identity from a masked value and rejects ambiguous identities.
    Returns (normalized_email, error_reason).
    """
    if ambiguous_flag:
        return None, "ambiguous canonical account identity (multiple accounts detected)"
    raw = str(identity or "").strip()
    if not raw:
        return None, "missing canonical account identity"
    if is_masked_account_identity(raw):
        return None, "masked display identity cannot be used as canonical identity"
    emails = _extract_all_emails_from_identity(raw)
    if len(emails) > 1:
        return None, f"ambiguous canonical account identity ({len(emails)} distinct emails found)"
    if not emails:
        return None, "invalid canonical account identity (no complete email found)"
    return emails[0], None


def _read_chrome_profile_canonical_identity(profile_path: Path) -> Tuple[Optional[str], bool, Optional[str]]:
    """
    Read the canonical Google email from Chrome Default/Preferences cleanly.
    Returns (canonical_email, is_ambiguous, error_reason).
    """
    pref_file = Path(profile_path) / "Default" / "Preferences"
    if not pref_file.exists():
        return None, False, "Chrome Preferences file not found"
    try:
        p_data = json.loads(pref_file.read_text(encoding="utf-8", errors="ignore"))
    except Exception as exc:
        return None, False, f"Chrome Preferences unreadable: {exc}"
    account_info = p_data.get("account_info", [])
    if not isinstance(account_info, list) or not account_info:
        return None, False, "Chrome Preferences account_info empty"

    found_emails: List[str] = []
    saw_masked_or_invalid = False
    for entry in account_info:
        if not isinstance(entry, dict):
            continue
        raw_em = entry.get("email")
        if not raw_em:
            continue
        canon, _ = validate_canonical_identity(str(raw_em))
        if canon:
            if canon not in found_emails:
                found_emails.append(canon)
        else:
            saw_masked_or_invalid = True

    if len(found_emails) > 1:
        return None, True, f"Ambiguous Chrome profile account_info ({len(found_emails)} distinct accounts)"
    if len(found_emails) == 1:
        return found_emails[0], False, None
    if saw_masked_or_invalid:
        return None, False, "Chrome Preferences account_info contained masked/invalid email"
    return None, False, "No email in Chrome Preferences account_info"


def _check_capability_identity_binding(
    *,
    acc_id: str,
    expected_identity: Optional[str],
    expected_ambiguous: bool,
    ev_identity: str,
    evidence_dict: Dict[str, Any],
    checked_at: Optional[str],
    source_type: str,
    is_live: bool,
    require_live_evidence: bool,
    auth_explicitly_failed: bool = False,
    ev_status_is_ready: bool = True,
) -> Optional[AccountCapabilityResult]:
    """
    Enforce exact canonical identity binding between the selected router account and capability evidence.
    Rejects missing (under require_live_evidence), masked, ambiguous, or mismatched identities fail-closed.
    """
    def _fail(reason_text: str) -> AccountCapabilityResult:
        return AccountCapabilityResult(
            account_id=acc_id,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason=reason_text,
            evidence=evidence_dict,
            checked_at=checked_at,
            source_type=source_type,
            is_live=False,
            account_identity=ev_identity,
        )

    if expected_ambiguous or (expected_identity and validate_canonical_identity(expected_identity)[0] is None):
        _, canon_err = validate_canonical_identity(expected_identity, ambiguous_flag=expected_ambiguous)
        return _fail(
            f"ACCOUNT_CAPABILITY_UNCONFIRMED: Canonical identity error for selected account '{acc_id}' ({canon_err})."
        )

    if ev_identity and (
        is_masked_account_identity(ev_identity) or len(_extract_all_emails_from_identity(ev_identity)) > 1
    ):
        return _fail(
            f"ACCOUNT_CAPABILITY_UNCONFIRMED: Capability evidence Google identity is masked or ambiguous "
            f"and cannot bind canonically to selected account '{acc_id}'."
        )

    exp_email = _extract_email_from_identity(expected_identity)
    ev_email = _extract_email_from_identity(ev_identity)

    if exp_email and ev_email and exp_email != ev_email:
        return _fail(
            f"ACCOUNT_CAPABILITY_UNCONFIRMED: Capability evidence Google identity '{mask_account_email(ev_email)}' "
            f"does not match selected account '{acc_id}' ('{mask_account_email(exp_email)}')."
        )

    if auth_explicitly_failed:
        return None

    if require_live_evidence:
        if not exp_email:
            return _fail(
                f"ACCOUNT_CAPABILITY_UNCONFIRMED: Missing canonical account identity for selected account '{acc_id}'."
            )
        if ev_status_is_ready and not ev_email:
            return _fail(
                f"ACCOUNT_CAPABILITY_UNCONFIRMED: Live capability evidence lacks canonical Google account identity "
                f"binding for selected account '{acc_id}' ('{mask_account_email(exp_email)}')."
            )

    return None


@dataclass(frozen=True)
class AccountCapabilityResult:
    """Verified Gemini Images capability preflight verdict for a single account."""
    account_id: str
    status: AccountCapabilityStatus
    is_ready: bool
    authenticated: bool
    images_ui_available: bool
    mode_picker_available: bool
    neon_available: bool
    thinking_high_available: bool
    reason: str
    evidence: Dict[str, Any] = field(default_factory=dict)
    checked_at: Optional[str] = None
    source_type: str = CapabilityEvidenceSource.UNSPECIFIED.value
    is_live: bool = False
    account_identity: str = ""


def _extract_dom_capability_telemetry_from_html(html_snapshot: str, url: str = "") -> Dict[str, Any]:
    """
    Offline BeautifulSoup extractor converting saved Gemini Images HTML snapshots
    into structured capability telemetry without launching a browser.
    """
    raw = str(html_snapshot or "")
    stripped = raw.strip()
    if not stripped:
        return {"empty_html": True, "url": url}

    from bs4 import BeautifulSoup
    soup = BeautifulSoup(stripped, "html.parser")
    norm_url = str(url or "").lower()
    body_text = " ".join(soup.get_text(" ", strip=True).split()).lower()

    is_accounts_url = ("accounts.google.com" in norm_url) or ("servicelogin" in norm_url)
    is_insecure = (
        "this browser or app may not be secure" in body_text
        or "couldn't sign you in" in body_text
    )
    is_terms_modal = (
        "terms of service" in body_text
        and "agree" in body_text
        and bool(soup.select('mat-dialog-container, [role="dialog"]'))
    )

    sign_in_visible = False
    for el in soup.select('button, a, div.signed-out-buttons, gem-button[data-test-id="mavatar-sign-in-button"]'):
        txt = el.get_text(" ", strip=True).lower()
        aria = (el.get("aria-label") or "").strip().lower()
        href = (el.get("href") or "").strip().lower()
        if txt in ("sign in", "sign-in") or aria in ("sign in", "sign-in") or "servicelogin" in href or el.get("data-test-id") == "mavatar-sign-in-button":
            sign_in_visible = True
            break

    auth_markers = soup.select(
        'a[aria-label*="Google Account" i], button[aria-label*="Google Account" i], '
        '[aria-label*="Account Information" i], a.mavatar-footer-left, a[href*="SignOutOptions"]'
    )
    account_identity = ""
    for m in auth_markers:
        cand = (m.get("aria-label") or m.get("title") or m.get_text(" ", strip=True) or "").strip()
        if cand:
            account_identity = cand
            break

    has_auth_marker = bool(auth_markers)
    tier_label_el = soup.select_one(".mavatar-tier-label")
    tier_label = tier_label_el.get_text(" ", strip=True) if tier_label_el else ""

    has_composer = bool(soup.select('div[contenteditable="true"], textarea, div[role="textbox"], rich-textarea, div[data-test-id="prompt-input"]'))
    has_react_images_composer = bool(soup.select('form[data-compact-mode], button[aria-label*="Deselect Create images" i], button[aria-label*="Open input menu" i]'))
    has_remy_route = bool(soup.select('chat-app.remy-route, a[href="/image"][aria-current="page"], form[data-compact-mode]'))
    has_images_zero_state = bool(soup.select("chat-window.images-page-zero-state, input-area-v2, form[data-compact-mode]")) or (
        "create images" in body_text or "/images" in norm_url or "/image" in norm_url
    )
    has_toolbox_drawer = bool(soup.select("toolbox-drawer"))
    has_simplified_input_menu = bool(soup.select("simplified-input-menu"))
    has_model_picker_wrapper = bool(
        soup.select(".leading-actions-wrapper.has-model-picker, .trailing-actions-wrapper.with-model-picker")
    )
    ia_el = soup.select_one("input-area-v2 .input-area, .input-area")
    ia_classes = {str(c).lower() for c in (ia_el.get("class") or [])} if ia_el else set()
    iv2_el = soup.select_one("input-area-v2")
    iv2_classes = {str(c).lower() for c in (iv2_el.get("class") or [])} if iv2_el else set()
    is_compact_mode = bool(
        "compact-mode" in ia_classes
        or "compact-mode" in iv2_classes
        or soup.select("form[data-compact-mode], .text-input-field.compact-mode, input-area-v2.compact-mode")
    )
    has_children_ready = "children-ready" in ia_classes
    has_children_not_ready = ("children-not-ready" in ia_classes) and (not has_children_ready)

    has_upload_and_tools = bool(soup.select(
        'button[aria-label*="Upload & tools" i], button[aria-label*="Upload and tools" i], '
        'button[aria-label*="Open input menu" i]'
    ))
    has_add_files_only = bool(soup.select('button[aria-label="Add files"]')) and not has_upload_and_tools

    def _in_excluded_container(el: Any) -> bool:
        """Exclude conversation turns, sidebar chat history, and /images style template cards."""
        curr = el
        while curr is not None and getattr(curr, "name", None):
            tname = str(curr.name).lower()
            if tname in ("model-response", "user-query", "conversation-container", "bard-sidenav", "conversations-list"):
                return True
            dt = str(curr.get("data-test-id") or "").lower()
            if dt in ("model-response", "user-query", "conversation"):
                return True
            aria_c = str(curr.get("aria-label") or "").lower()
            if aria_c == "image templates":
                return True
            cls_c = {str(c).lower() for c in (curr.get("class") or [])}
            if "template-card" in cls_c or "conversations-list" in cls_c:
                return True
            curr = getattr(curr, "parent", None)
        return False

    # Detect mode-picker / model-selection trigger using accessible & redesigned selectors first,
    # strictly scoped away from conversation turns, sidebar history, and gallery template cards.
    mode_buttons_raw = soup.select(
        'button[data-test-id="bard-mode-menu-button"], '
        'bard-mode-switcher button[aria-haspopup], '
        'bard-mode-switcher button, '
        '.model-picker-container button, '
        'button[aria-label*="Selected model" i], '
        'button[aria-label*="mode picker" i], '
        'button[aria-haspopup="true"][aria-label*="mode" i], '
        'button[aria-haspopup="menu"][aria-label*="mode" i], '
        'button.quality-selector'
    )
    seen_mode_ids = {id(b) for b in mode_buttons_raw if not _in_excluded_container(b)}
    mode_buttons_all = [b for b in mode_buttons_raw if not _in_excluded_container(b)]
    for b in soup.select('button[aria-haspopup="true"], button[aria-haspopup="menu"], button[aria-haspopup="listbox"]'):
        if id(b) in seen_mode_ids or _in_excluded_container(b):
            continue
        b_txt = b.get_text(" ", strip=True).lower()
        b_aria = (b.get("aria-label") or "").lower()
        comb_btn = f"{b_txt} {b_aria}"
        if any(tok in comb_btn for tok in ("neon", "hydrogen", "carbon", "deeper analysis", "mode picker", "selected model")):
            mode_buttons_all.append(b)
            seen_mode_ids.add(id(b))

    def _item_is_locked(el: Any) -> bool:
        if el.has_attr("disabled") or str(el.get("aria-disabled", "")).lower() == "true":
            return True
        return bool(el.select('mat-icon[fonticon*="lock" i], [data-mat-icon-name*="lock" i]'))

    def _item_is_selected(el: Any) -> bool:
        if str(el.get("aria-checked", "")).lower() == "true" or str(el.get("aria-selected", "")).lower() == "true":
            return True
        cls_set = {str(c).lower() for c in (el.get("class") or [])}
        return "selected" in cls_set

    def _item_is_hidden(el: Any) -> bool:
        curr = el
        while curr is not None and getattr(curr, "name", None):
            if curr.has_attr("hidden") or curr.has_attr("inert") or str(curr.get("aria-hidden", "")).lower() == "true":
                return True
            st = str(curr.get("style", "") or "").lower().replace(" ", "")
            if "display:none" in st or "visibility:hidden" in st:
                return True
            curr = getattr(curr, "parent", None)
        return False

    mode_buttons = [b for b in mode_buttons_all if not _item_is_hidden(b)]
    hidden_mode_buttons = [b for b in mode_buttons_all if _item_is_hidden(b)]
    mode_picker_hidden_inert = bool(hidden_mode_buttons) and not bool(mode_buttons)

    mode_picker_present = len(mode_buttons) > 0
    mode_text = " ".join(b.get_text(" ", strip=True) for b in mode_buttons).lower()
    mode_aria = " ".join((b.get("aria-label") or "") for b in mode_buttons).lower()
    hidden_mode_text = " ".join(b.get_text(" ", strip=True) for b in hidden_mode_buttons).lower()
    hidden_mode_aria = " ".join((b.get("aria-label") or "") for b in hidden_mode_buttons).lower()
    combined_mode = f"{mode_text} {mode_aria}".strip()
    combined_hidden_mode = f"{hidden_mode_text} {hidden_mode_aria}".strip()

    menu_els = [
        el
        for el in soup.select('[role="menuitemradio"], gem-menu-item, [role="menuitem"], [role="option"]')
        if not _item_is_hidden(el)
    ]
    checked_radios_list: List[str] = []
    all_menu_texts: List[str] = []
    neon_item_unlocked = False
    neon_item_locked = False
    neon_selected: Optional[bool] = None
    thinking_menu_present = False
    thinking_menu_expanded = False
    high_item_unlocked = False
    high_item_locked = False
    thinking_high_selected: Optional[bool] = None
    thinking_other_present = False

    for el in menu_els:
        txt = " ".join(el.get_text(" ", strip=True).split()).lower()
        if not txt and not el.get("value"):
            continue
        all_menu_texts.append(txt)
        locked = _item_is_locked(el)
        selected = _item_is_selected(el)
        if selected and el.get("role") in ("menuitemradio", None) or (selected and el.name == "gem-menu-item"):
            checked_radios_list.append(txt)

        if ("4 neon" in txt or ("neon" in txt and "deeper analysis" in txt)) and "thinking" not in txt:
            if locked:
                neon_item_locked = True
            else:
                neon_item_unlocked = True
                if selected:
                    neon_selected = True
                elif neon_selected is None:
                    neon_selected = False

        val_attr = str(el.get("value") or "").lower()
        if val_attr == "thinking_level" or "thinking level" in txt:
            thinking_menu_present = True
            if str(el.get("aria-expanded", "")).lower() == "true":
                thinking_menu_expanded = True

        if ("high" in txt and "thorough" in txt) or txt in ("high", "high extra thorough", "high — extra thorough"):
            if locked:
                high_item_locked = True
            else:
                high_item_unlocked = True
                if selected:
                    thinking_high_selected = True
                elif thinking_high_selected is None:
                    thinking_high_selected = False
        elif any(tok in txt for tok in ("fast and efficient", "balanced depth")):
            thinking_other_present = True

    checked_radios = " ".join(checked_radios_list)
    all_menu_items = " ".join(all_menu_texts)

    mode_picker_available: Optional[bool] = mode_picker_present
    neon_available: Optional[bool] = None
    thinking_high_available: Optional[bool] = None

    if neon_item_unlocked:
        neon_available = True
    elif neon_item_locked:
        neon_available = False

    if high_item_unlocked:
        thinking_high_available = True
    elif high_item_locked or ((thinking_menu_expanded or thinking_other_present) and not high_item_unlocked):
        thinking_high_available = False

    failure_kind: Optional[str] = None
    if mode_picker_present:
        if neon_available is None:
            if "neon" in combined_mode:
                neon_available = True
                if neon_selected is None:
                    neon_selected = True
        if thinking_high_available is None:
            if "neon" in combined_mode and "high" in combined_mode:
                thinking_high_available = True
                if thinking_high_selected is None:
                    thinking_high_selected = True
            elif "neon" in combined_mode or "4 neon" in all_menu_items:
                # 4 Neon does NOT prove Thinking Level High is available or selected
                thinking_high_available = None
    else:
        if neon_item_unlocked or high_item_unlocked or thinking_menu_present:
            # Menu opened/rendered directly without closed trigger pill
            mode_picker_available = True
        elif has_composer and has_images_zero_state:
            has_redesigned_or_compact = bool(
                mode_picker_hidden_inert
                or is_compact_mode
                or has_react_images_composer
                or has_remy_route
                or has_simplified_input_menu
                or has_toolbox_drawer
                or has_model_picker_wrapper
                or has_upload_and_tools
            )
            if has_children_not_ready:
                # Redesigned composer (.input-area.children-not-ready) is still hydrating;
                # report UNKNOWN (None -> ACCOUNT_CAPABILITY_UNCONFIRMED) instead of false NEON_HIGH_UNAVAILABLE.
                mode_picker_available = None
                neon_available = None
                thinking_high_available = None
                failure_kind = "INSPECTION_FAILURE"
            elif mode_picker_hidden_inert:
                # Mode trigger exists in active DOM (e.g., React form[data-compact-mode]) inside hidden/inert wrapper.
                # Missing interactive access MUST NOT be misclassified as NEON_HIGH_UNAVAILABLE.
                mode_picker_available = False
                neon_available = True if "neon" in combined_hidden_mode else None
                thinking_high_available = None
                failure_kind = "INSPECTION_FAILURE"
            elif has_redesigned_or_compact and not has_add_files_only:
                # Redesigned/compact /image surface rendered without mode-picker controls in DOM:
                # treat as unconfirmed capability inspection (fail-closed) rather than proof account lacks capability.
                mode_picker_available = False
                neon_available = None
                thinking_high_available = None
                failure_kind = "INSPECTION_FAILURE"
            else:
                # Legacy stripped UI (e.g. Add files only without redesigned/compact wrapper) -> unavailable
                mode_picker_available = False
                neon_available = False
                thinking_high_available = False
                failure_kind = "CAPABILITY_UNAVAILABLE"

    authenticated: Optional[bool]
    if is_accounts_url or sign_in_visible or is_insecure:
        authenticated = False
    elif has_auth_marker:
        authenticated = True
    else:
        authenticated = None

    return {
        "url": url,
        "authenticated": authenticated,
        "account_identity": account_identity,
        "tier_label": tier_label,
        "is_accounts_url": is_accounts_url,
        "is_insecure": is_insecure,
        "is_terms_modal": is_terms_modal,
        "sign_in_visible": sign_in_visible,
        "has_composer": has_composer,
        "images_ui_available": bool(has_composer and has_images_zero_state),
        "has_toolbox_drawer": has_toolbox_drawer,
        "has_simplified_input_menu": has_simplified_input_menu,
        "has_model_picker_wrapper": has_model_picker_wrapper,
        "has_react_images_composer": has_react_images_composer,
        "has_remy_route": has_remy_route,
        "is_compact_mode": is_compact_mode,
        "has_children_ready": has_children_ready,
        "has_children_not_ready": has_children_not_ready,
        "has_upload_and_tools": has_upload_and_tools,
        "has_add_files_only": has_add_files_only,
        "mode_picker_available": mode_picker_available,
        "mode_picker_hidden_inert": mode_picker_hidden_inert,
        "hidden_mode_button_text": hidden_mode_text,
        "hidden_mode_button_aria": hidden_mode_aria,
        "mode_button_text": mode_text,
        "mode_button_aria": mode_aria,
        "neon_available": neon_available,
        "neon_selected": neon_selected,
        "thinking_menu_present": thinking_menu_present,
        "thinking_high_available": thinking_high_available,
        "thinking_high_selected": thinking_high_selected,
        "failure_kind": failure_kind,
    }


def _classify_thinking_high_status(
    thinking_high_available: Optional[bool],
    thinking_high_selected: Optional[bool],
) -> str:
    """Explicitly classify Thinking High availability vs selection independently of image-model readiness."""
    if thinking_high_available is True:
        return "AVAILABLE_AND_SELECTED" if thinking_high_selected is True else "AVAILABLE_UNSELECTED"
    if thinking_high_available is False:
        return "UNAVAILABLE"
    return "UNCONFIRMED"


def _normalize_profile_binding(profile_val: Any) -> str:
    """Normalize a browser profile path for deterministic cross-platform comparison."""
    raw = str(profile_val or "").strip()
    if not raw:
        return ""
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(raw)))
    except Exception:
        return os.path.normcase(os.path.normpath(raw))


def _check_session_profile_run_binding(
    data: Dict[str, Any],
    *,
    expected_profile: Optional[str] = None,
    current_profile: Optional[str] = None,
    expected_session_id: Optional[str] = None,
    current_session_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    current_run_id: Optional[str] = None,
    require_session_if_current: bool = False,
    label: str = "Capability evidence",
) -> Optional[str]:
    """Verify same-profile, same-session, and same-run binding on capability evidence."""
    ev_prof = _normalize_profile_binding(data.get("browser_profile_dir") or data.get("profile_dir"))
    ind_prof = _normalize_profile_binding(data.get("independent_mode_profile_dir"))
    exp_prof = _normalize_profile_binding(expected_profile)
    cur_prof = _normalize_profile_binding(current_profile)

    if exp_prof and (not ev_prof or ev_prof != exp_prof):
        return f"{label} browser profile '{ev_prof or 'MISSING'}' != expected '{exp_prof}'."
    if cur_prof and ev_prof and ev_prof != cur_prof:
        return f"{label} browser profile '{ev_prof}' != active '{cur_prof}'."
    if ev_prof and ind_prof and ev_prof != ind_prof:
        return f"{label} mode profile '{ind_prof}' != /image profile '{ev_prof}'."

    ev_sess = str(data.get("browser_session_id") or data.get("session_id") or "").strip()
    ind_sess = str(data.get("independent_mode_session_id") or "").strip()
    exp_sess = str(expected_session_id or "").strip()
    cur_sess = str(current_session_id or "").strip()

    if exp_sess and (not ev_sess or ev_sess != exp_sess):
        return f"{label} session '{ev_sess or 'MISSING'}' != expected session '{exp_sess}'."
    if cur_sess and ((ev_sess and ev_sess != cur_sess) or (require_session_if_current and not ev_sess)):
        return f"{label} session '{ev_sess or 'MISSING'}' invalidated by active session '{cur_sess}'."
    if ev_sess and ind_sess and ev_sess != ind_sess:
        return f"{label} mode session '{ind_sess}' != /image session '{ev_sess}'."

    ev_run = str(data.get("run_id") or "").strip()
    ind_run = str(data.get("independent_mode_run_id") or "").strip()
    exp_run = str(expected_run_id or "").strip()
    cur_run = str(current_run_id or "").strip()

    if exp_run and (not ev_run or ev_run != exp_run):
        return f"{label} run '{ev_run or 'MISSING'}' != expected run '{exp_run}'."
    if cur_run and ev_run and ev_run != cur_run:
        return f"{label} run '{ev_run}' != active run '{cur_run}'."
    if ev_run and ind_run and ev_run != ind_run:
        return f"{label} mode run '{ind_run}' != /image run '{ev_run}'."

    return None


def _validate_prior_mode_evidence_for_suppressed_image(
    *,
    prior_mode_evidence: Any,
    account_id: str,
    current_identity: str,
    expected_identity: Optional[str],
    expected_ambiguous: bool,
    require_live_evidence: bool,
    max_age_seconds: Optional[float],
    require_thinking_high_available: bool,
    require_thinking_high_selected: bool,
    expected_browser_profile: Optional[str] = None,
    current_browser_profile: Optional[str] = None,
    expected_session_id: Optional[str] = None,
    current_session_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    current_run_id: Optional[str] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Validate independently obtained account-bound mode-picker evidence (e.g. from /app)
    for combining with an active /image route where Google suppresses <bard-mode-switcher>.
    Never infers Neon from cookies, offline fixtures, historical snapshots, stale evidence,
    or another account's identity.
    """
    if isinstance(prior_mode_evidence, AccountCapabilityResult):
        pev = dict(prior_mode_evidence.evidence or {})
        p_menu = pev.get("accessible_menu_verification") if isinstance(pev.get("accessible_menu_verification"), dict) else {}
        p_data: Dict[str, Any] = {
            **pev,
            "account_id": prior_mode_evidence.account_id or pev.get("account_id") or "",
            "account_identity": prior_mode_evidence.account_identity or pev.get("account_identity") or "",
            "authenticated": bool(prior_mode_evidence.authenticated),
            "mode_picker_available": bool(prior_mode_evidence.mode_picker_available),
            "neon_available": prior_mode_evidence.neon_available if "neon_available" not in pev else pev.get("neon_available"),
            "neon_selected": pev.get("neon_selected") if pev.get("neon_selected") is not None else p_menu.get("neon_selected"),
            "thinking_high_available": pev.get("thinking_high_available") if pev.get("thinking_high_available") is not None else prior_mode_evidence.thinking_high_available,
            "thinking_high_selected": pev.get("thinking_high_selected") if pev.get("thinking_high_selected") is not None else p_menu.get("thinking_high_selected"),
            "checked_at": prior_mode_evidence.checked_at or pev.get("snapshot_timestamp") or pev.get("checked_at"),
            "source_type": prior_mode_evidence.source_type or pev.get("source_type") or CapabilityEvidenceSource.UNSPECIFIED.value,
            "is_live": bool(prior_mode_evidence.is_live),
        }
    elif isinstance(prior_mode_evidence, dict):
        pev = dict(prior_mode_evidence.get("evidence") or {}) if isinstance(prior_mode_evidence.get("evidence"), dict) else {}
        p_data = {**pev, **prior_mode_evidence}
    else:
        return False, "INSPECTION_FAILURE", {"reason": "Unsupported prior_mode_evidence type."}

    if (
        p_data.get("cookie_only")
        or p_data.get("is_historical_snapshot")
        or p_data.get("is_historical")
        or p_data.get("is_offline_fixture")
        or p_data.get("is_fixture")
        or str(p_data.get("source_type") or "") in (CapabilityEvidenceSource.COOKIE_ONLY.value, CapabilityEvidenceSource.HISTORICAL_SNAPSHOT.value, CapabilityEvidenceSource.OFFLINE_FIXTURE.value)
    ):
        return False, "INSPECTION_FAILURE", {"reason": "Non-live/cookie-only/historical mode evidence rejected."}

    p_live = bool(p_data.get("is_live", False))
    p_src = str(p_data.get("source_type") or CapabilityEvidenceSource.UNSPECIFIED.value)
    if require_live_evidence and (not p_live or p_src != CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value):
        return False, "INSPECTION_FAILURE", {"reason": f"Mode evidence must be live DOM ({p_src}, is_live={p_live})."}

    p_ts = p_data.get("checked_at") or p_data.get("snapshot_timestamp") or p_data.get("captured_at")
    if p_ts or require_live_evidence:
        if not p_ts:
            return False, "INSPECTION_FAILURE", {"reason": "Mode evidence is missing timestamp."}
        try:
            eff_max_age_limit = (
                float(max_age_seconds)
                if max_age_seconds is not None
                else float(DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS)
            )
            dt = datetime.datetime.fromisoformat(str(p_ts).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            age_s = (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds()
            if age_s > eff_max_age_limit or age_s < -60.0:
                return False, "INSPECTION_FAILURE", {"reason": f"Mode evidence expired (age={age_s:.0f}s > {eff_max_age_limit:.0f}s)."}
        except Exception:
            return False, "INSPECTION_FAILURE", {"reason": "Mode evidence timestamp invalid."}

    norm_acc = _normalize_account_id(account_id)
    p_acc = _normalize_account_id(p_data.get("account_id"))
    if p_acc and norm_acc and norm_acc != "UNKNOWN" and p_acc != norm_acc:
        return False, "INSPECTION_FAILURE", {"reason": f"Mode evidence account '{p_acc}' != '{norm_acc}'."}

    p_ident = str(p_data.get("account_identity") or "").strip()
    p_em = _extract_email_from_identity(p_ident)
    cur_em = _extract_email_from_identity(current_identity)
    exp_em = _extract_email_from_identity(expected_identity)
    if expected_ambiguous or not p_ident or is_masked_account_identity(p_ident) or not p_em:
        return False, "INSPECTION_FAILURE", {"reason": "Mode evidence lacks unmasked canonical email identity."}
    if cur_em and p_em != cur_em:
        return False, "INSPECTION_FAILURE", {"reason": f"Mode evidence identity '{p_em}' != /image identity '{cur_em}'."}
    if exp_em and p_em != exp_em:
        return False, "INSPECTION_FAILURE", {"reason": f"Mode evidence identity '{p_em}' != expected '{exp_em}'."}

    bind_err = _check_session_profile_run_binding(
        p_data,
        expected_profile=expected_browser_profile,
        current_profile=current_browser_profile,
        expected_session_id=expected_session_id,
        current_session_id=current_session_id,
        expected_run_id=expected_run_id,
        current_run_id=current_run_id,
        require_session_if_current=bool(current_session_id and require_live_evidence),
        label="Mode evidence",
    )
    if bind_err:
        return False, "INSPECTION_FAILURE", {"reason": bind_err}

    if p_data.get("authenticated") is not True:
        return False, "INSPECTION_FAILURE", {"reason": "Mode evidence is not authenticated."}
    if p_data.get("mode_picker_available") is not True:
        return False, "INSPECTION_FAILURE", {"reason": "Independent mode evidence did not expose a mode picker."}
    if p_data.get("neon_available") is False:
        return False, "CAPABILITY_UNAVAILABLE", {"reason": "Independent mode evidence proved 4 Neon unavailable."}
    if p_data.get("neon_available") is not True or p_data.get("neon_selected") is not True:
        return False, "INSPECTION_FAILURE", {"reason": f"Independent mode evidence did not confirm 4 Neon selected (neon_available={p_data.get('neon_available')!r}, neon_selected={p_data.get('neon_selected')!r})."}

    p_high_avail = p_data.get("thinking_high_available")
    p_high_sel = p_data.get("thinking_high_selected")
    if require_thinking_high_available and p_high_avail is not True:
        cls_k = "CAPABILITY_UNAVAILABLE" if p_high_avail is False else "INSPECTION_FAILURE"
        return False, cls_k, {"reason": "Independent mode evidence did not confirm Thinking Level High available."}
    if require_thinking_high_selected and p_high_sel is not True:
        return False, "INSPECTION_FAILURE", {"reason": "Independent mode evidence did not confirm Thinking Level High selected."}

    p_prof_norm = _normalize_profile_binding(p_data.get("browser_profile_dir") or p_data.get("profile_dir"))
    p_sess_id = str(p_data.get("browser_session_id") or p_data.get("session_id") or "").strip()
    p_run_id = str(p_data.get("run_id") or "").strip()
    return True, "NONE", {
        "neon_available": True,
        "neon_selected": True,
        "thinking_high_available": p_high_avail,
        "thinking_high_selected": p_high_sel,
        "thinking_high_status": _classify_thinking_high_status(p_high_avail, p_high_sel),
        "independent_mode_checked_at": str(p_ts) if p_ts else None,
        "independent_mode_url": str(p_data.get("url") or ""),
        "independent_mode_profile_dir": p_prof_norm or None,
        "independent_mode_session_id": p_sess_id or None,
        "independent_mode_run_id": p_run_id or None,
    }


def evaluate_gemini_images_capability(
    *,
    account_id: str = "",
    html_snapshot: Optional[str] = None,
    telemetry: Optional[Dict[str, Any]] = None,
    url: str = "",
    cookie_only: bool = False,
    is_historical_snapshot: bool = False,
    snapshot_timestamp: Optional[str] = None,
    max_snapshot_age_seconds: Optional[float] = None,
    source_type: Optional[str] = None,
    is_live: Optional[bool] = None,
    is_offline_fixture: bool = False,
    expected_account_identity: Optional[str] = None,
    expected_identity_ambiguous: bool = False,
    require_live_evidence: bool = False,
    require_thinking_high_selected: bool = False,
    require_thinking_high_available: bool = True,
    require_neon_selected: bool = False,
    require_attachment_ready: bool = False,
    prior_mode_evidence: Optional[Any] = None,
    expected_browser_profile: Optional[str] = None,
    current_browser_profile: Optional[str] = None,
    expected_session_id: Optional[str] = None,
    current_session_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    current_run_id: Optional[str] = None,
) -> AccountCapabilityResult:
    """
    Fail-closed capability preflight evaluator using current DOM telemetry or saved DOM HTML fixtures.
    Never infers entitlement from cookie validity or historical UI snapshots.
    Never accepts offline fixtures, stale timestamps, or cross-account evidence when
    `require_live_evidence=True`. Never downgrades quality or switches accounts.
    """
    acc = str(account_id or "").strip() or "UNKNOWN"
    tel_dict = telemetry if isinstance(telemetry, dict) else {}

    eff_cookie_only = bool(cookie_only or tel_dict.get("cookie_only"))
    eff_is_historical = bool(
        is_historical_snapshot or tel_dict.get("is_historical_snapshot") or tel_dict.get("is_historical")
    )
    eff_is_offline_fixture = bool(
        is_offline_fixture
        or tel_dict.get("is_offline_fixture")
        or tel_dict.get("is_fixture")
        or tel_dict.get("offline_fixture")
    )
    eff_ts = (
        snapshot_timestamp
        or tel_dict.get("snapshot_timestamp")
        or tel_dict.get("checked_at")
        or tel_dict.get("captured_at")
    )
    eff_source = str(source_type or tel_dict.get("source_type") or "").strip()
    if not eff_source:
        if eff_cookie_only:
            eff_source = CapabilityEvidenceSource.COOKIE_ONLY.value
        elif eff_is_historical:
            eff_source = CapabilityEvidenceSource.HISTORICAL_SNAPSHOT.value
        elif eff_is_offline_fixture:
            eff_source = CapabilityEvidenceSource.OFFLINE_FIXTURE.value
        elif is_live is True or tel_dict.get("is_live") is True:
            eff_source = CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value
        elif html_snapshot is not None:
            eff_source = CapabilityEvidenceSource.OFFLINE_FIXTURE.value
        else:
            eff_source = CapabilityEvidenceSource.UNSPECIFIED.value

    eff_is_live = bool(
        (is_live is True or tel_dict.get("is_live") is True or eff_source == CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value)
        and not eff_cookie_only
        and not eff_is_historical
        and not eff_is_offline_fixture
    )
    eff_max_age = (
        float(max_snapshot_age_seconds)
        if max_snapshot_age_seconds is not None
        else (DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS if require_live_evidence else None)
    )

    # Reject cookie-only or historical evidence fail-closed
    if eff_cookie_only:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=True,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Cannot infer Gemini Images Neon High capability from local Google cookies alone.",
            evidence={"cookie_only": True},
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=CapabilityEvidenceSource.COOKIE_ONLY.value,
            is_live=False,
        )

    if eff_is_historical:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Historical UI snapshots cannot verify current Gemini Images capability.",
            evidence={"is_historical_snapshot": True, "snapshot_timestamp": eff_ts},
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=CapabilityEvidenceSource.HISTORICAL_SNAPSHOT.value,
            is_live=False,
        )

    if telemetry is None and html_snapshot is None:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason="ACCOUNT_CAPABILITY_UNCONFIRMED: No current DOM fixture or capability telemetry supplied.",
            evidence={},
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=False,
        )

    if require_live_evidence:
        if (
            eff_is_offline_fixture
            or not eff_is_live
            or eff_source != CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value
        ):
            return AccountCapabilityResult(
                account_id=acc,
                status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                is_ready=False,
                authenticated=False,
                images_ui_available=False,
                mode_picker_available=False,
                neon_available=False,
                thinking_high_available=False,
                reason=(
                    f"ACCOUNT_CAPABILITY_UNCONFIRMED: Offline fixture or non-live capability evidence "
                    f"(source_type={eff_source}) cannot authorize a live production account."
                ),
                evidence={"source_type": eff_source, "is_live": eff_is_live, "is_offline_fixture": eff_is_offline_fixture},
                checked_at=str(eff_ts) if eff_ts else None,
                source_type=eff_source,
                is_live=False,
            )
        if not eff_ts:
            return AccountCapabilityResult(
                account_id=acc,
                status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                is_ready=False,
                authenticated=False,
                images_ui_available=False,
                mode_picker_available=False,
                neon_available=False,
                thinking_high_available=False,
                reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Live capability evidence is missing a capture timestamp.",
                evidence={"source_type": eff_source},
                checked_at=None,
                source_type=eff_source,
                is_live=False,
            )

    if eff_ts and eff_max_age is not None:
        try:
            ts_str = str(eff_ts).replace("Z", "+00:00")
            snap_dt = datetime.datetime.fromisoformat(ts_str)
            if snap_dt.tzinfo is None:
                snap_dt = snap_dt.replace(tzinfo=datetime.timezone.utc)
            age_sec = (datetime.datetime.now(datetime.timezone.utc) - snap_dt).total_seconds()
            if age_sec > eff_max_age or age_sec < -60.0:
                return AccountCapabilityResult(
                    account_id=acc,
                    status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                    is_ready=False,
                    authenticated=False,
                    images_ui_available=False,
                    mode_picker_available=False,
                    neon_available=False,
                    thinking_high_available=False,
                    reason=(
                        f"ACCOUNT_CAPABILITY_UNCONFIRMED: Capability snapshot expired or invalid clock "
                        f"(age={age_sec:.0f}s, max={eff_max_age:.0f}s)."
                    ),
                    evidence={"snapshot_timestamp": eff_ts, "age_seconds": round(age_sec, 1)},
                    checked_at=str(eff_ts),
                    source_type=eff_source,
                    is_live=eff_is_live,
                )
        except Exception:
            return AccountCapabilityResult(
                account_id=acc,
                status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                is_ready=False,
                authenticated=False,
                images_ui_available=False,
                mode_picker_available=False,
                neon_available=False,
                thinking_high_available=False,
                reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Invalid snapshot timestamp format.",
                evidence={"snapshot_timestamp": eff_ts},
                checked_at=str(eff_ts),
                source_type=eff_source,
                is_live=False,
            )

    data: Dict[str, Any] = (
        dict(telemetry)
        if telemetry is not None
        else _extract_dom_capability_telemetry_from_html(html_snapshot or "", url=url)
    )
    if current_browser_profile and not data.get("browser_profile_dir"):
        data["browser_profile_dir"] = _normalize_profile_binding(current_browser_profile)
    if current_session_id and not data.get("browser_session_id"):
        data["browser_session_id"] = str(current_session_id).strip()
    if current_run_id and not data.get("run_id"):
        data["run_id"] = str(current_run_id).strip()

    if data.get("empty_html"):
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Empty or unparseable DOM capability snapshot.",
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
        )

    # Exact account-binding checks (account_id and Google Account email identity)
    ev_acc_id = _normalize_account_id(data.get("account_id"))
    norm_target_acc = _normalize_account_id(acc)
    if ev_acc_id and norm_target_acc and norm_target_acc != "UNKNOWN" and ev_acc_id != norm_target_acc:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason=(
                f"ACCOUNT_CAPABILITY_UNCONFIRMED: Capability evidence belongs to account '{ev_acc_id}', "
                f"not selected account '{norm_target_acc}'."
            ),
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=str(data.get("account_identity") or ""),
        )

    ev_identity = str(data.get("account_identity") or "").strip()
    auth_val = data.get("authenticated")
    is_accounts_url = bool(data.get("is_accounts_url", False))
    sign_in_visible = bool(data.get("sign_in_visible", False))
    is_insecure = bool(data.get("is_insecure", False))
    is_terms_modal = bool(data.get("is_terms_modal", False))
    auth_explicitly_failed = bool(auth_val is False or is_accounts_url or sign_in_visible or is_insecure)

    identity_err = _check_capability_identity_binding(
        acc_id=acc,
        expected_identity=expected_account_identity,
        expected_ambiguous=expected_identity_ambiguous,
        ev_identity=ev_identity,
        evidence_dict=data,
        checked_at=str(eff_ts) if eff_ts else None,
        source_type=eff_source,
        is_live=eff_is_live,
        require_live_evidence=require_live_evidence,
        auth_explicitly_failed=auth_explicitly_failed,
        ev_status_is_ready=True,
    )
    if identity_err is not None:
        return identity_err

    cur_bind_err = _check_session_profile_run_binding(
        data,
        expected_profile=expected_browser_profile,
        current_profile=current_browser_profile,
        expected_session_id=expected_session_id,
        current_session_id=current_session_id,
        expected_run_id=expected_run_id,
        current_run_id=current_run_id,
        label="Capability snapshot",
    )
    if cur_bind_err:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason=f"ACCOUNT_CAPABILITY_UNCONFIRMED: {cur_bind_err}",
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    # 1. Explicit authentication failure
    if auth_explicitly_failed:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.AUTHENTICATION_FAILURE,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason=(
                "AUTHENTICATION_FAILURE: Gemini session is signed out, redirected to Google Login, "
                "or rejected as insecure."
            ),
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    # 2. Ambiguous / missing authentication confirmation
    if auth_val is not True:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=bool(data.get("images_ui_available", False)),
            mode_picker_available=bool(data.get("mode_picker_available", False)),
            neon_available=bool(data.get("neon_available") is True),
            thinking_high_available=bool(data.get("thinking_high_available") is True),
            reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Authenticated Gemini user identity could not be confirmed from current DOM.",
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    has_composer = bool(data.get("has_composer", False))
    images_ui_raw = data.get("images_ui_available")
    images_ui_ok = bool(images_ui_raw) if images_ui_raw is not None else has_composer

    menu_diag_data = data.get("accessible_menu_verification") if isinstance(data.get("accessible_menu_verification"), dict) else {}
    eff_high_selected = data.get("thinking_high_selected")
    if eff_high_selected is None:
        eff_high_selected = tel_dict.get("thinking_high_selected")
    if eff_high_selected is None and menu_diag_data:
        eff_high_selected = menu_diag_data.get("thinking_high_selected")

    eff_neon_selected = data.get("neon_selected")
    if eff_neon_selected is None:
        eff_neon_selected = tel_dict.get("neon_selected")
    if eff_neon_selected is None and menu_diag_data:
        eff_neon_selected = menu_diag_data.get("neon_selected")

    raw_attach = data.get("attachment_ready")
    if raw_attach is None:
        raw_attach = data.get("upload_visible")
    if raw_attach is None and "has_upload_and_tools" in data:
        raw_attach = bool(data.get("has_upload_and_tools"))
    eff_attach_ready = raw_attach if isinstance(raw_attach, bool) else None

    high_val_preview = data.get("thinking_high_available")
    if eff_neon_selected is not None:
        data["neon_selected"] = eff_neon_selected
    data["thinking_high_selected"] = eff_high_selected
    data["thinking_high_status"] = _classify_thinking_high_status(high_val_preview, eff_high_selected)
    if eff_attach_ready is not None:
        data["attachment_ready"] = eff_attach_ready
    composer_ready_raw = data.get("composer_ready")
    eff_composer_ready = bool(composer_ready_raw is not False and has_composer and images_ui_ok and not data.get("has_children_not_ready"))
    data.setdefault("composer_ready", eff_composer_ready)

    # 3. Gemini Images UI unavailable (terms interstitial, missing/unready composer, non-Images UI)
    if (
        is_terms_modal
        or not has_composer
        or composer_ready_raw is False
        or images_ui_raw is False
        or not images_ui_ok
    ):
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.GEMINI_UI_UNAVAILABLE,
            is_ready=False,
            authenticated=True,
            images_ui_available=False,
            mode_picker_available=bool(data.get("mode_picker_available", False)),
            neon_available=False,
            thinking_high_available=False,
            reason="GEMINI_UI_UNAVAILABLE: Authenticated session lacks usable Gemini Images composer/interface controls.",
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    # 4. Mode-selection controls & Neon availability
    mode_picker = data.get("mode_picker_available")
    neon_val = data.get("neon_available")
    high_val = data.get("thinking_high_available")

    if mode_picker is False:
        if (
            data.get("failure_kind") == "INSPECTION_FAILURE"
            or data.get("mode_picker_hidden_inert")
            or data.get("is_compact_mode")
            or data.get("has_react_images_composer")
            or data.get("has_remy_route")
        ):
            prior_fail_note = ""
            if prior_mode_evidence is not None:
                p_ok, p_kind, p_info = _validate_prior_mode_evidence_for_suppressed_image(
                    prior_mode_evidence=prior_mode_evidence,
                    account_id=acc,
                    current_identity=ev_identity,
                    expected_identity=expected_account_identity,
                    expected_ambiguous=expected_identity_ambiguous,
                    require_live_evidence=require_live_evidence,
                    max_age_seconds=eff_max_age if eff_max_age is not None else DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
                    require_thinking_high_available=require_thinking_high_available,
                    require_thinking_high_selected=require_thinking_high_selected,
                    expected_browser_profile=expected_browser_profile,
                    current_browser_profile=current_browser_profile or data.get("browser_profile_dir"),
                    expected_session_id=expected_session_id,
                    current_session_id=current_session_id or data.get("browser_session_id"),
                    expected_run_id=expected_run_id,
                    current_run_id=current_run_id or data.get("run_id"),
                )
                if p_ok:
                    if require_attachment_ready and eff_attach_ready is not True:
                        return AccountCapabilityResult(
                            account_id=acc,
                            status=AccountCapabilityStatus.GEMINI_UI_UNAVAILABLE,
                            is_ready=False,
                            authenticated=True,
                            images_ui_available=True,
                            mode_picker_available=False,
                            neon_available=True,
                            thinking_high_available=bool(p_info.get("thinking_high_available") is True),
                            reason="GEMINI_UI_UNAVAILABLE: /image composer lacks verified attachment/upload controls.",
                            evidence={**data, **p_info, "failure_kind": "CAPABILITY_UNAVAILABLE"},
                            checked_at=str(eff_ts) if eff_ts else None,
                            source_type=eff_source,
                            is_live=eff_is_live,
                            account_identity=ev_identity,
                        )
                    combined_ev = {
                        **data,
                        **p_info,
                        "mode_picker_suppressed_on_image_route": True,
                        "independent_neon_verified": True,
                        "independent_neon_source": "ACCOUNT_BOUND_MODE_PICKER_DOM",
                        "composer_ready": eff_composer_ready,
                        "failure_kind": "NONE",
                    }
                    return AccountCapabilityResult(
                        account_id=acc,
                        status=AccountCapabilityStatus.READY,
                        is_ready=True,
                        authenticated=True,
                        images_ui_available=True,
                        mode_picker_available=False,
                        neon_available=True,
                        thinking_high_available=bool(p_info.get("thinking_high_available") is True),
                        reason=(
                            "READY: Authenticated Gemini /image composer & attachment ready with "
                            f"account-bound 4 Neon verified (mode picker suppressed on /image; thinking_high_status={p_info['thinking_high_status']})."
                        ),
                        evidence=combined_ev,
                        checked_at=str(eff_ts) if eff_ts else None,
                        source_type=eff_source,
                        is_live=eff_is_live,
                        account_identity=ev_identity,
                    )
                if p_kind == "CAPABILITY_UNAVAILABLE":
                    return AccountCapabilityResult(
                        account_id=acc,
                        status=AccountCapabilityStatus.NEON_HIGH_UNAVAILABLE,
                        is_ready=False,
                        authenticated=True,
                        images_ui_available=True,
                        mode_picker_available=False,
                        neon_available=False,
                        thinking_high_available=bool(p_info.get("thinking_high_available") is True),
                        reason=f"NEON_HIGH_UNAVAILABLE: {p_info.get('reason')}",
                        evidence={**data, "failure_kind": "CAPABILITY_UNAVAILABLE", "independent_neon_reason": p_info.get("reason")},
                        checked_at=str(eff_ts) if eff_ts else None,
                        source_type=eff_source,
                        is_live=eff_is_live,
                        account_identity=ev_identity,
                    )
                prior_fail_note = f" ({p_info.get('reason')})"

            diag_note = (
                "Mode-picker trigger is hidden/inert in compact-mode DOM."
                if data.get("mode_picker_hidden_inert")
                else "Accessible mode-picker trigger not exposed in redesigned/compact /image composer."
            )
            return AccountCapabilityResult(
                account_id=acc,
                status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                is_ready=False,
                authenticated=True,
                images_ui_available=True,
                mode_picker_available=False,
                neon_available=bool(neon_val is True),
                thinking_high_available=bool(high_val is True),
                reason=f"ACCOUNT_CAPABILITY_UNCONFIRMED: {diag_note} Capability not confirmed (inspection incomplete).{prior_fail_note}",
                evidence={**data, "failure_kind": "INSPECTION_FAILURE"},
                checked_at=str(eff_ts) if eff_ts else None,
                source_type=eff_source,
                is_live=eff_is_live,
                account_identity=ev_identity,
            )
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.NEON_HIGH_UNAVAILABLE,
            is_ready=False,
            authenticated=True,
            images_ui_available=True,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason=(
                "NEON_HIGH_UNAVAILABLE: Authenticated Gemini Images UI rendered without mode-selection "
                "controls (no accessible mode-picker or model-selection trigger after hydration)."
            ),
            evidence={**data, "failure_kind": "CAPABILITY_UNAVAILABLE"},
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    if mode_picker is not True:
        hyd_note = (
            " Composer children are still hydrating (children-not-ready)."
            if data.get("has_children_not_ready")
            else ""
        )
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=True,
            images_ui_available=True,
            mode_picker_available=False,
            neon_available=bool(neon_val is True),
            thinking_high_available=bool(high_val is True),
            reason=f"ACCOUNT_CAPABILITY_UNCONFIRMED: Mode-picker presence is UNKNOWN/unconfirmed.{hyd_note}",
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    # Explicit negative detection of required quality controls -> NEON_HIGH_UNAVAILABLE
    if neon_val is False or (require_thinking_high_available and high_val is False):
        missing_parts = []
        if neon_val is False:
            missing_parts.append("4 Neon model unavailable")
        if require_thinking_high_available and high_val is False:
            missing_parts.append("Thinking Level High — Extra thorough unavailable")
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.NEON_HIGH_UNAVAILABLE,
            is_ready=False,
            authenticated=True,
            images_ui_available=True,
            mode_picker_available=True,
            neon_available=bool(neon_val is True),
            thinking_high_available=bool(high_val is True),
            reason=f"NEON_HIGH_UNAVAILABLE: {', '.join(missing_parts)}.",
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    if require_neon_selected and neon_val is True and eff_neon_selected is not True:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=True,
            images_ui_available=True,
            mode_picker_available=True,
            neon_available=True,
            thinking_high_available=bool(high_val is True),
            reason=(
                "ACCOUNT_CAPABILITY_UNCONFIRMED: 4 Neon is available, but selection state is not confirmed selected "
                f"(neon_selected={eff_neon_selected!r})."
            ),
            evidence={**data, "neon_selected": eff_neon_selected},
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    if require_thinking_high_selected and neon_val is True and (high_val is True or not require_thinking_high_available) and eff_high_selected is not True:
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=True,
            images_ui_available=True,
            mode_picker_available=True,
            neon_available=True,
            thinking_high_available=bool(high_val is True),
            reason=(
                "ACCOUNT_CAPABILITY_UNCONFIRMED: Thinking Level High selection state is not confirmed selected "
                f"(thinking_high_selected={eff_high_selected!r})."
            ),
            evidence={**data, "thinking_high_selected": eff_high_selected},
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    if neon_val is True and (high_val is True or not require_thinking_high_available):
        if require_attachment_ready and eff_attach_ready is not True:
            return AccountCapabilityResult(
                account_id=acc,
                status=AccountCapabilityStatus.GEMINI_UI_UNAVAILABLE,
                is_ready=False,
                authenticated=True,
                images_ui_available=False,
                mode_picker_available=True,
                neon_available=False,
                thinking_high_available=False,
                reason="GEMINI_UI_UNAVAILABLE: Authenticated Gemini Images UI lacks verified attachment/upload controls.",
                evidence=data,
                checked_at=str(eff_ts) if eff_ts else None,
                source_type=eff_source,
                is_live=eff_is_live,
                account_identity=ev_identity,
            )
        ready_reason = (
            "READY: Authenticated Gemini Images access, mode-picker, 4 Neon, and Thinking Level High verified."
            if high_val is True
            else f"READY: Authenticated Gemini Images access, mode-picker, and 4 Neon verified (thinking_high_status={data['thinking_high_status']})."
        )
        return AccountCapabilityResult(
            account_id=acc,
            status=AccountCapabilityStatus.READY,
            is_ready=True,
            authenticated=True,
            images_ui_available=True,
            mode_picker_available=True,
            neon_available=True,
            thinking_high_available=bool(high_val is True),
            reason=ready_reason,
            evidence=data,
            checked_at=str(eff_ts) if eff_ts else None,
            source_type=eff_source,
            is_live=eff_is_live,
            account_identity=ev_identity,
        )

    # Ambiguous / partial verification (e.g. mode button says "Neon" or "Fast" without confirming High)
    return AccountCapabilityResult(
        account_id=acc,
        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
        is_ready=False,
        authenticated=True,
        images_ui_available=True,
        mode_picker_available=True,
        neon_available=bool(neon_val is True),
        thinking_high_available=bool(high_val is True),
        reason=(
            "ACCOUNT_CAPABILITY_UNCONFIRMED: Mode-picker found, but both 4 Neon and Thinking Level "
            "High — Extra thorough were not positively confirmed."
        ),
        evidence=data,
        checked_at=str(eff_ts) if eff_ts else None,
        source_type=eff_source,
        is_live=eff_is_live,
        account_identity=ev_identity,
    )


# ---------------------------------------------------------------------------
# Persistent Account Quarantine Management (Fail-Closed & Atomic)
# ---------------------------------------------------------------------------
_DEFAULT_GEMINI_ACCOUNT_QUARANTINE_FILE = PROJECT_ROOT / "data" / "cache" / "gemini_account_quarantine.json"
GEMINI_ACCOUNT_QUARANTINE_FILE = _DEFAULT_GEMINI_ACCOUNT_QUARANTINE_FILE
_QUARANTINE_FILE_LOCK = threading.RLock()
_PYTEST_SESSION_NONCE = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"

OPERATOR_UNQUARANTINE_TOKEN = "OPERATOR_AUTHENTICATED_UNQUARANTINE_TOKEN_M23"


def _get_active_quarantine_file() -> Path:
    """
    Returns active quarantine JSON path. Under pytest without explicit monkeypatching of
    GEMINI_ACCOUNT_QUARANTINE_FILE, redirects to an isolated per-process per-test temp cache directory
    so tests never mutate live data/cache/ or leak state across test functions or pytest runs.
    """
    if GEMINI_ACCOUNT_QUARANTINE_FILE != _DEFAULT_GEMINI_ACCOUNT_QUARANTINE_FILE:
        return GEMINI_ACCOUNT_QUARANTINE_FILE
    pytest_node = os.environ.get("PYTEST_CURRENT_TEST")
    if pytest_node:
        node_key = pytest_node.split(" ")[0].encode("utf-8")
        digest = hashlib.sha256(node_key).hexdigest()[:12]
        return Path(tempfile.gettempdir()) / "tai_pytest_account_cache" / _PYTEST_SESSION_NONCE / digest / "gemini_account_quarantine.json"
    return GEMINI_ACCOUNT_QUARANTINE_FILE

# Mandatory baseline quarantine enforced fail-closed across restarts, missing/empty/corrupted cache files
ENFORCED_QUARANTINED_ACCOUNTS: Dict[str, Dict[str, Any]] = {
    "ACCOUNT_2": {
        "account_id": "ACCOUNT_2",
        "reason": "Mandatory operator quarantine (Incident remediation) - Generation disabled pending operator review",
        "profile_dir": str(PROJECT_ROOT / "data" / "browser_profiles" / "account_2"),
        "quarantined_at": "2026-11-06T00:00:00+00:00",
        "operator_locked": True,
    }
}
_OPERATOR_RELEASED_ACCOUNTS: Set[str] = set()


def _get_operator_releases_file() -> Path:
    """Returns the persistent audit file path for operator-released accounts."""
    return _get_active_quarantine_file().parent / "gemini_operator_releases.json"


def _get_capability_state_file() -> Path:
    """Returns the persistent audit file path for per-account Gemini Images capability state."""
    return _get_active_quarantine_file().parent / "gemini_account_capability_state.json"


def _get_release_journal_file() -> Path:
    """Returns the WAL transaction journal path for atomic operator release commits."""
    return _get_active_quarantine_file().parent / "gemini_operator_release_journal.json"


def _atomic_write_json_file(target_path: Path, payload: Any, prefix: str) -> None:
    """Write JSON payload atomically with flush, fsync, and os.replace."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_file = target_path.parent / f"{prefix}_{os.getpid()}_{time.time_ns()}.tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp_file, target_path)


def _atomic_write_capability_states_payload(state: Dict[str, Any]) -> None:
    """Atomically persist capability states dictionary to disk with fsync."""
    _atomic_write_json_file(_get_capability_state_file(), state, "gemini_account_capability_state")


def _atomic_write_release_journal(payload: Dict[str, Any]) -> None:
    """Atomically persist operator release WAL journal to disk with fsync."""
    _atomic_write_json_file(_get_release_journal_file(), payload, "gemini_operator_release_journal")


def _load_release_journal_payload() -> Dict[str, Any]:
    """Load operator release WAL journal payload safely."""
    jpath = _get_release_journal_file()
    if not jpath.exists():
        return {}
    try:
        raw = jpath.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception as exc:
        logger.error(f"[ACCOUNT_ROUTER] Corrupt release journal detected: {exc}. Failing closed.")
        return {"pending_transaction": {"status": "CORRUPT_JOURNAL", "account_ids": []}}
    return {}


def _get_pending_release_transaction() -> Optional[Dict[str, Any]]:
    """Return active PENDING_COMMIT transaction dict if an interrupted/in-flight release exists."""
    payload = _load_release_journal_payload()
    pending = payload.get("pending_transaction")
    if not isinstance(pending, dict):
        return None
    status = str(pending.get("status", "")).upper()
    if status in ("PENDING_COMMIT", "CORRUPT_JOURNAL"):
        return pending
    return None


def _pending_release_account_ids() -> Set[str]:
    """Return account IDs currently locked by an uncommitted PENDING_COMMIT release transaction."""
    pending = _get_pending_release_transaction()
    if not pending:
        return set()
    return {
        str(x).strip().upper()
        for x in (pending.get("account_ids") or [])
        if isinstance(x, str) and str(x).strip()
    }


def _pending_release_quarantine_records() -> Dict[str, Dict[str, Any]]:
    """Return preserved pre-release quarantine records for any uncommitted release transaction."""
    pending = _get_pending_release_transaction()
    if not pending:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    pre_q = pending.get("pre_quarantine_records")
    if isinstance(pre_q, dict):
        for k, v in pre_q.items():
            if isinstance(v, dict):
                out[str(k).upper()] = dict(v)
    for acc_id in _pending_release_account_ids():
        if acc_id not in out:
            if acc_id in ENFORCED_QUARANTINED_ACCOUNTS:
                out[acc_id] = dict(ENFORCED_QUARANTINED_ACCOUNTS[acc_id])
            else:
                out[acc_id] = {
                    "account_id": acc_id,
                    "reason": f"PENDING_RELEASE_TRANSACTION_INCOMPLETE (tx_id={pending.get('tx_id')})",
                    "quarantined_at": pending.get("started_at") or datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "operator_locked": True,
                }
    return out


def _load_raw_quarantine_file_dict() -> Dict[str, Dict[str, Any]]:
    """Read raw quarantine JSON dictionary from disk without merging enforced defaults."""
    q_file = _get_active_quarantine_file()
    if not q_file.exists():
        return {}
    try:
        raw = q_file.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except Exception as exc:
        logger.warning(f"[ACCOUNT_ROUTER] Could not read raw quarantine file during snapshot: {exc}")
    return {}


def _commit_release_journal(tx_id: str) -> None:
    """Atomically mark active release WAL transaction as COMMITTED."""
    payload = _load_release_journal_payload()
    pending = payload.get("pending_transaction")
    committed_rec = dict(pending) if isinstance(pending, dict) else {"tx_id": tx_id}
    committed_rec["tx_id"] = tx_id
    committed_rec["status"] = "COMMITTED"
    committed_rec["committed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Keep last committed summary concise without retaining full rollback blobs
    committed_summary = {
        "tx_id": committed_rec["tx_id"],
        "account_ids": list(committed_rec.get("account_ids") or []),
        "status": "COMMITTED",
        "started_at": committed_rec.get("started_at"),
        "committed_at": committed_rec["committed_at"],
    }
    new_payload: Dict[str, Any] = {
        "pending_transaction": None,
        "last_committed_transaction": committed_summary,
    }
    if isinstance(payload.get("last_rolled_back_transaction"), dict):
        new_payload["last_rolled_back_transaction"] = payload["last_rolled_back_transaction"]
    _atomic_write_release_journal(new_payload)


def recover_incomplete_release_transactions(
    source: str = "startup",
    error: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Crash recovery for interrupted operator-release transactions (Phase 16.10).

    Detects any PENDING_COMMIT transaction in gemini_operator_release_journal.json and
    performs a strictly fail-closed rollback (NEVER auto-releases):
    1. Restores pre-release quarantine records (preserving historical quarantine reason).
    2. Restores pre-release persisted capability state.
    3. Reverts uncommitted operator release provenance and logs an interrupted-rollback audit entry.
    4. Marks WAL journal status=ROLLED_BACK and clears in-memory release set entries.
    """
    with _QUARANTINE_FILE_LOCK:
        payload = _load_release_journal_payload()
        pending = payload.get("pending_transaction")
        if not isinstance(pending, dict) or str(pending.get("status", "")).upper() != "PENDING_COMMIT":
            return {"recovered": False, "reason": "NO_PENDING_TRANSACTION"}

        tx_id = str(pending.get("tx_id") or "")
        acc_ids = [
            str(x).strip().upper()
            for x in (pending.get("account_ids") or [])
            if isinstance(x, str) and str(x).strip()
        ]
        pre_q_records = pending.get("pre_quarantine_records") if isinstance(pending.get("pre_quarantine_records"), dict) else {}
        pre_cap_records = pending.get("pre_capability_records") if isinstance(pending.get("pre_capability_records"), dict) else {}
        pre_rel_flags = pending.get("pre_released_flags") if isinstance(pending.get("pre_released_flags"), dict) else {}
        pre_rel_records = pending.get("pre_release_records") if isinstance(pending.get("pre_release_records"), dict) else {}

        # 1. Restore persistent quarantine entries fail-closed (preserving historical reason)
        raw_q = _load_raw_quarantine_file_dict()
        for q_key, q_val in pre_q_records.items():
            if isinstance(q_val, dict):
                raw_q[q_key] = dict(q_val)
        for acc_id in acc_ids:
            has_acc_entry = any(str(k).upper() == acc_id for k in raw_q.keys())
            if not has_acc_entry:
                fallback = (
                    ENFORCED_QUARANTINED_ACCOUNTS.get(acc_id)
                    or {
                        "account_id": acc_id,
                        "reason": f"Rolled back interrupted operator release (tx_id={tx_id})",
                        "quarantined_at": pending.get("started_at") or datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    }
                )
                raw_q[acc_id] = dict(fallback)
        _atomic_write_quarantine_file(raw_q)

        # 2. Revert uncommitted operator release provenance BEFORE capability cleanup
        # (so even a capability-file I/O fault can never leave active release provenance behind)
        raw_rel_file = _get_operator_releases_file()
        existing_rel_data: Dict[str, Any] = {}
        if raw_rel_file.exists():
            try:
                parsed_rel = json.loads(raw_rel_file.read_text(encoding="utf-8") or "{}")
                if isinstance(parsed_rel, dict):
                    existing_rel_data = parsed_rel
            except Exception:
                existing_rel_data = {}
        raw_released_list = [
            str(x).upper()
            for x in (existing_rel_data.get("released_accounts") or [])
            if isinstance(x, str)
        ]
        raw_recs = (
            {str(k).upper(): dict(v) for k, v in (existing_rel_data.get("release_records") or {}).items() if isinstance(v, dict)}
            if isinstance(existing_rel_data.get("release_records"), dict)
            else {}
        )
        raw_hist = [dict(x) for x in (existing_rel_data.get("release_history") or []) if isinstance(x, dict)]
        raw_denied = [dict(x) for x in (existing_rel_data.get("denied_attempts") or []) if isinstance(x, dict)]

        released_set = set(raw_released_list)
        for acc_id in acc_ids:
            was_rel = bool(pre_rel_flags.get(acc_id, False))
            prev_rel_rec = pre_rel_records.get(acc_id)
            if was_rel and isinstance(prev_rel_rec, dict):
                released_set.add(acc_id)
                raw_recs[acc_id] = dict(prev_rel_rec)
            else:
                released_set.discard(acc_id)
                raw_recs.pop(acc_id, None)
                _OPERATOR_RELEASED_ACCOUNTS.discard(acc_id)

        filtered_hist = [h for h in raw_hist if h.get("release_tx_id") != tx_id]
        rollback_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        rollback_audit = {
            "account_id": ",".join(acc_ids) or "UNKNOWN",
            "outcome": "INTERRUPTED_RELEASE_ROLLED_BACK",
            "failure_code": "INCOMPLETE_RELEASE_TRANSACTION",
            "reason": (
                f"Rolled back interrupted operator release tx_id={tx_id} ({source})"
                + (f": {error}" if error else "")
            ),
            "tx_id": tx_id,
            "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
            "attempted_at": rollback_ts,
        }
        raw_denied.append(rollback_audit)
        new_rel_payload: Dict[str, Any] = {
            "released_accounts": sorted(list(released_set)),
            "release_records": raw_recs,
            "denied_attempts": raw_denied[-100:],
        }
        if filtered_hist:
            new_rel_payload["release_history"] = filtered_hist[-50:]
        if raw_rel_file.exists() or raw_denied or released_set or raw_recs:
            _atomic_write_operator_releases_payload(new_rel_payload)

        # 3. Restore persisted capability state ONLY if it actually diverged from pre-tx snapshot
        cap_state = _load_persisted_capability_states()
        cap_changed = False
        for acc_id in acc_ids:
            prev_cap = pre_cap_records.get(acc_id)
            curr_cap = cap_state.get(acc_id)
            if isinstance(prev_cap, dict):
                if curr_cap != prev_cap:
                    cap_state[acc_id] = dict(prev_cap)
                    cap_changed = True
            elif acc_id in cap_state:
                cap_state.pop(acc_id, None)
                cap_changed = True
        if cap_changed and (_get_capability_state_file().exists() or cap_state):
            _atomic_write_capability_states_payload(cap_state)

        # 4. Finalize WAL journal as ROLLED_BACK
        rolled_back_summary = {
            "tx_id": tx_id,
            "account_ids": acc_ids,
            "status": "ROLLED_BACK",
            "started_at": pending.get("started_at"),
            "rolled_back_at": rollback_ts,
            "recovery_source": source,
            "error": error,
        }
        new_j_payload: Dict[str, Any] = {
            "pending_transaction": None,
            "last_rolled_back_transaction": rolled_back_summary,
        }
        if isinstance(payload.get("last_committed_transaction"), dict):
            new_j_payload["last_committed_transaction"] = payload["last_committed_transaction"]
        _atomic_write_release_journal(new_j_payload)
        logger.warning(
            f"[ACCOUNT_ROUTER][RECOVERY] Rolled back incomplete operator release tx_id={tx_id} "
            f"for {acc_ids} (source={source}; fail-closed quarantine restored)."
        )
        return {
            "recovered": True,
            "outcome": "ROLLED_BACK",
            "tx_id": tx_id,
            "account_ids": acc_ids,
            "audit_entry": rollback_audit,
        }


def _load_persisted_capability_states() -> Dict[str, Dict[str, Any]]:
    """Load persisted per-account live Gemini Images capability state from disk."""
    fpath = _get_capability_state_file()
    if not fpath.exists():
        return {}
    try:
        content = fpath.read_text(encoding="utf-8").strip()
        if not content:
            return {}
        data = json.loads(content)
        if isinstance(data, dict):
            return {str(k).upper(): v for k, v in data.items() if isinstance(v, dict)}
    except Exception as exc:
        logger.warning(f"[ACCOUNT_ROUTER] Failed to read capability state file: {exc}")
    return {}


def get_account_persisted_capability(account_id: str) -> Optional[Dict[str, Any]]:
    """Return persisted live capability state dict for an account, if present."""
    norm_id = _normalize_account_id(account_id)
    with _QUARANTINE_FILE_LOCK:
        return _load_persisted_capability_states().get(norm_id)


def _parse_utc_timestamp(raw: Any) -> Optional[datetime.datetime]:
    """Parse an ISO-8601 timestamp string into timezone-aware UTC datetime."""
    if not raw:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def _compute_capability_evidence_hash(cap_res: AccountCapabilityResult) -> str:
    """Compute canonical SHA-256 reference digest for an AccountCapabilityResult."""
    ev_dict = cap_res.evidence if isinstance(getattr(cap_res, "evidence", None), dict) else {}
    payload = {
        "account_id": _normalize_account_id(getattr(cap_res, "account_id", "")),
        "status": getattr(getattr(cap_res, "status", None), "value", str(getattr(cap_res, "status", ""))),
        "is_ready": bool(getattr(cap_res, "is_ready", False)),
        "authenticated": bool(getattr(cap_res, "authenticated", False)),
        "neon_available": bool(getattr(cap_res, "neon_available", False)),
        "thinking_high_available": bool(getattr(cap_res, "thinking_high_available", False)),
        "source_type": str(getattr(cap_res, "source_type", "") or ""),
        "is_live": bool(getattr(cap_res, "is_live", False)),
        "account_identity": str(getattr(cap_res, "account_identity", "") or ""),
        "checked_at": str(getattr(cap_res, "checked_at", "") or ""),
        "evidence": ev_dict,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _save_persisted_capability_state(
    account_id: str,
    cap_res: AccountCapabilityResult,
    *,
    raise_on_error: bool = False,
) -> None:
    """Persist live capability state atomically while preserving historical failure provenance."""
    norm_id = _normalize_account_id(account_id)
    fpath = _get_capability_state_file()
    with _QUARANTINE_FILE_LOCK:
        try:
            state = _load_persisted_capability_states()
            prev = state.get(norm_id) if isinstance(state.get(norm_id), dict) else {}
            hist_failures: List[Dict[str, Any]] = []
            if isinstance(prev.get("historical_failures"), list):
                hist_failures = [dict(x) for x in prev["historical_failures"] if isinstance(x, dict)]
            prev_st = str(prev.get("capability_status", "")).upper()
            if prev_st in _INCAPABLE_CAPABILITY_STATUSES:
                fail_snap = {
                    "account_id": norm_id,
                    "capability_status": prev_st,
                    "reason": str(prev.get("reason") or ""),
                    "checked_at": prev.get("checked_at"),
                    "account_identity": prev.get("account_identity"),
                    "source_type": prev.get("source_type"),
                    "recorded_as_history_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                }
                if not hist_failures or (
                    hist_failures[-1].get("checked_at") != fail_snap["checked_at"]
                    or hist_failures[-1].get("capability_status") != fail_snap["capability_status"]
                    or hist_failures[-1].get("reason") != fail_snap["reason"]
                ):
                    hist_failures.append(fail_snap)
                hist_failures = hist_failures[-20:]

            ev_dict = cap_res.evidence if isinstance(getattr(cap_res, "evidence", None), dict) else {}
            th_status = ev_dict.get("thinking_high_status") or _classify_thinking_high_status(
                getattr(cap_res, "thinking_high_available", None),
                ev_dict.get("thinking_high_selected"),
            )
            entry: Dict[str, Any] = {
                "account_id": norm_id,
                "capability_status": cap_res.status.value,
                "is_ready": bool(cap_res.is_ready),
                "authenticated": bool(cap_res.authenticated),
                "images_ui_available": bool(cap_res.images_ui_available),
                "mode_picker_available": bool(cap_res.mode_picker_available),
                "neon_available": bool(cap_res.neon_available),
                "neon_selected": ev_dict.get("neon_selected"),
                "thinking_high_available": bool(cap_res.thinking_high_available),
                "thinking_high_status": th_status,
                "composer_ready": ev_dict.get("composer_ready"),
                "attachment_ready": ev_dict.get("attachment_ready"),
                "reason": str(cap_res.reason or ""),
                "source_type": str(getattr(cap_res, "source_type", "") or ""),
                "is_live": bool(getattr(cap_res, "is_live", False)),
                "account_identity": str(getattr(cap_res, "account_identity", "") or ""),
                "checked_at": str(getattr(cap_res, "checked_at", "") or datetime.datetime.now(datetime.timezone.utc).isoformat()),
                "evidence_hash": _compute_capability_evidence_hash(cap_res),
                "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
            }
            if hist_failures:
                entry["historical_failures"] = hist_failures
            state[norm_id] = entry
            _atomic_write_capability_states_payload(state)
        except Exception as exc:
            logger.warning(f"[ACCOUNT_ROUTER] Failed to persist capability state for {norm_id}: {exc}")
            if raise_on_error:
                raise


def _is_valid_structured_release_record(rec: Any) -> bool:
    """Validate structured operator-release metadata completeness and timestamp format."""
    if not isinstance(rec, dict):
        return False
    if rec.get("operator_token_verified") is not True:
        return False
    released_at = str(rec.get("released_at") or "").strip()
    if not released_at:
        return False
    try:
        parsed_ts = datetime.datetime.fromisoformat(released_at.replace("Z", "+00:00"))
        if parsed_ts.tzinfo is None:
            parsed_ts = parsed_ts.replace(tzinfo=datetime.timezone.utc)
    except Exception:
        return False
    if rec.get("capability_verified") is True:
        if str(rec.get("capability_status", "")).upper() != AccountCapabilityStatus.READY.value:
            return False
        if (
            str(rec.get("source_type", "")).upper()
            != CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value
        ):
            return False
        if not str(rec.get("account_identity") or "").strip():
            return False
    return True


def _load_operator_release_metadata() -> Tuple[Set[str], Dict[str, Dict[str, Any]], bool]:
    """
    Loads structured operator release provenance.
    Legacy bare-list JSON files (e.g. ["ACCOUNT_2"]) and incomplete release metadata
    entries lack verified operator/capability provenance and cannot override
    enforced quarantine or capability blocks.
    Returns (verified_released_accounts, release_records_map, has_legacy_unverified_list).
    """
    fpath = _get_operator_releases_file()
    if not fpath.exists():
        return set(), {}, False
    try:
        content = fpath.read_text(encoding="utf-8").strip()
        if not content:
            return set(), {}, False
        data = json.loads(content)
        if isinstance(data, list):
            # Legacy bare list without operator_token/capability verification metadata:
            # NEVER trust bare list entries to override enforced quarantine!
            return set(), {}, bool(data)
        if isinstance(data, dict):
            pending_accs = _pending_release_account_ids()
            raw_recs = data.get("release_records")
            if isinstance(raw_recs, dict):
                recs = {str(k).upper(): v for k, v in raw_recs.items() if isinstance(v, dict)}
                verified = {
                    acc_k
                    for acc_k, rec in recs.items()
                    if _is_valid_structured_release_record(rec) and acc_k not in pending_accs
                }
                return verified, recs, False
            # Backwards-compat dict without release_records -> reject incomplete records
            verified_keys = {
                str(k).upper()
                for k, v in data.items()
                if _is_valid_structured_release_record(v) and str(k).upper() not in pending_accs
            }
            return verified_keys, {}, False
    except Exception as exc:
        logger.warning(f"[ACCOUNT_ROUTER] Failed to read operator releases file: {exc}")
    return set(), {}, False


def _is_stale_negative_overridden_by_release(
    cap_rec: Optional[Dict[str, Any]],
    release_rec: Optional[Dict[str, Any]],
) -> bool:
    """
    Return True when a persisted negative capability record has a timestamp strictly older than
    a verified structured operator release backed by newer capability verification.
    """
    if not isinstance(cap_rec, dict) or not isinstance(release_rec, dict):
        return False
    if not _is_valid_structured_release_record(release_rec):
        return False
    if release_rec.get("capability_verified") is not True:
        return False
    cap_dt = _parse_utc_timestamp(cap_rec.get("checked_at"))
    rel_dt = _parse_utc_timestamp(
        release_rec.get("capability_checked_at") or release_rec.get("released_at")
    )
    if cap_dt is None or rel_dt is None:
        return False
    return rel_dt > cap_dt


def _load_operator_released_accounts() -> Set[str]:
    """
    Load persistent verified operator-released accounts from disk.
    Excludes accounts whose persisted live capability shows a post-release or un-remediated
    NEON_HIGH_UNAVAILABLE, GEMINI_UI_UNAVAILABLE, or AUTHENTICATION_FAILURE.
    """
    verified, recs, _legacy = _load_operator_release_metadata()
    if not verified:
        return set()
    persisted_caps = _load_persisted_capability_states()
    filtered: Set[str] = set()
    for acc_id in verified:
        cap = persisted_caps.get(acc_id)
        if cap and str(cap.get("capability_status", "")).upper() in _INCAPABLE_CAPABILITY_STATUSES:
            if not _is_stale_negative_overridden_by_release(cap, recs.get(acc_id)):
                continue
        filtered.add(acc_id)
    return filtered


def _load_operator_release_extra_audit_data() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Load preserved release_history and denied_attempts lists without altering release records."""
    fpath = _get_operator_releases_file()
    if not fpath.exists():
        return [], []
    try:
        raw = fpath.read_text(encoding="utf-8").strip()
        if not raw:
            return [], []
        data = json.loads(raw)
        if isinstance(data, dict):
            hist = [dict(x) for x in (data.get("release_history") or []) if isinstance(x, dict)]
            denied = [dict(x) for x in (data.get("denied_attempts") or []) if isinstance(x, dict)]
            return hist, denied
    except Exception:
        pass
    return [], []


def _atomic_write_operator_releases_payload(payload: Dict[str, Any]) -> None:
    _atomic_write_json_file(_get_operator_releases_file(), payload, "gemini_operator_releases")


def _save_operator_released_accounts(
    released: Set[str],
    release_records: Optional[Dict[str, Dict[str, Any]]] = None,
    append_history_entry: Optional[Dict[str, Any]] = None,
) -> None:
    """Safely and atomically persist structured operator-released accounts and audit history to disk."""
    verified_existing, existing_recs, _ = _load_operator_release_metadata()
    hist, denied = _load_operator_release_extra_audit_data()
    merged_recs = dict(existing_recs)
    if release_records:
        for k, v in release_records.items():
            merged_recs[str(k).upper()] = v
    # Only retain release_records for currently released keys
    norm_released = {str(x).upper() for x in released}
    merged_recs = {k: v for k, v in merged_recs.items() if k in norm_released}
    for acc_k in norm_released:
        merged_recs.setdefault(
            acc_k,
            {
                "operator_token_verified": True,
                "capability_verified": False,
                "released_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            },
        )
    if isinstance(append_history_entry, dict):
        hist.append(append_history_entry)
        hist = hist[-50:]
    payload: Dict[str, Any] = {
        "released_accounts": sorted(list(norm_released)),
        "release_records": merged_recs,
    }
    if hist:
        payload["release_history"] = hist
    if denied:
        payload["denied_attempts"] = denied[-100:]
    _atomic_write_operator_releases_payload(payload)


def _record_denied_release_attempt(
    account_id: Any,
    *,
    reason: str,
    failure_code: str,
    operator_id: Optional[str] = None,
    authorization_provided: bool = False,
    source: str = "operator_release",
) -> Dict[str, Any]:
    """Record a denied operator-release attempt in audit trail without altering quarantine or released accounts."""
    entry = {
        "account_id": str(account_id or "").strip().upper() or "UNKNOWN",
        "outcome": "DENIED",
        "failure_code": str(failure_code or "DENIED"),
        "reason": str(reason or "Operator release denied."),
        "operator_id": str(operator_id or "").strip() or None,
        "authorization_provided": bool(authorization_provided),
        "source": str(source or "operator_release"),
        "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
        "attempted_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    with _QUARANTINE_FILE_LOCK:
        try:
            verified, recs, _ = _load_operator_release_metadata()
            hist, denied = _load_operator_release_extra_audit_data()
            fpath = _get_operator_releases_file()
            existing_raw_released: List[str] = sorted(list(verified))
            if fpath.exists():
                try:
                    raw_obj = json.loads(fpath.read_text(encoding="utf-8") or "{}")
                    if isinstance(raw_obj, dict) and isinstance(raw_obj.get("released_accounts"), list):
                        existing_raw_released = list(raw_obj["released_accounts"])
                except Exception:
                    pass
            denied.append(entry)
            payload: Dict[str, Any] = {
                "released_accounts": existing_raw_released,
                "release_records": recs,
                "denied_attempts": denied[-100:],
            }
            if hist:
                payload["release_history"] = hist
            _atomic_write_operator_releases_payload(payload)
        except Exception as exc:
            logger.warning(f"[ACCOUNT_ROUTER] Failed to record denied release audit entry: {exc}")
    return entry


def _revoke_operator_release(account_id: str) -> None:
    """Removes any stale operator release entry for an account on capability or auth failure."""
    norm_id = _normalize_account_id(account_id)
    with _QUARANTINE_FILE_LOCK:
        _OPERATOR_RELEASED_ACCOUNTS.discard(norm_id)
        verified, recs, _ = _load_operator_release_metadata()
        if norm_id in verified or norm_id in recs or _get_operator_releases_file().exists():
            verified.discard(norm_id)
            recs.pop(norm_id, None)
            try:
                _save_operator_released_accounts(verified, recs)
            except Exception as exc:
                logger.warning(f"[ACCOUNT_ROUTER] Failed to revoke operator release for {norm_id}: {exc}")


def _atomic_write_quarantine_file(data: Dict[str, Any]) -> None:
    """Safely and atomically persist quarantine dictionary to disk with fsync."""
    _atomic_write_json_file(_get_active_quarantine_file(), data, "gemini_account_quarantine")


def get_quarantined_accounts() -> Dict[str, Dict[str, Any]]:
    """
    Load persistent quarantined Gemini accounts dictionary from disk with fail-closed enforcement.
    Ensures operator-locked accounts (such as ACCOUNT_2), capability-incapable accounts
    (NEON_HIGH_UNAVAILABLE), and accounts in uncommitted PENDING_COMMIT release transactions
    remain quarantined even if legacy release files exist on disk.
    """
    with _QUARANTINE_FILE_LOCK:
        pending_q_recs = _pending_release_quarantine_records()
        pending_accs = set(pending_q_recs.keys())
        persisted_caps = _load_persisted_capability_states()
        _rel_verified, rel_recs, _ = _load_operator_release_metadata()
        disk_released = _load_operator_released_accounts() - pending_accs
        # Only honor in-memory releases if not revoked by a newer persisted capability failure
        # and not currently locked in an uncommitted PENDING_COMMIT release transaction
        in_mem_valid = {
            acc_id
            for acc_id in _OPERATOR_RELEASED_ACCOUNTS
            if acc_id not in pending_accs and (
                str((persisted_caps.get(acc_id) or {}).get("capability_status", "")).upper()
                not in _INCAPABLE_CAPABILITY_STATUSES
                or _is_stale_negative_overridden_by_release(persisted_caps.get(acc_id), rel_recs.get(acc_id))
            )
        }
        released = in_mem_valid.union(disk_released) - pending_accs

        merged: Dict[str, Dict[str, Any]] = {}
        for acc_k, acc_v in ENFORCED_QUARANTINED_ACCOUNTS.items():
            if acc_k not in released:
                merged[acc_k] = dict(acc_v)

        # Any account locked by an uncommitted PENDING_COMMIT release journal MUST fail closed as quarantined
        for p_acc, p_info in pending_q_recs.items():
            merged[p_acc] = dict(p_info)

        # Any account with persisted live capability block remains quarantined unless overridden by a newer verified release
        for cap_acc_id, cap_info in persisted_caps.items():
            cap_st = str(cap_info.get("capability_status", "")).upper()
            if cap_st in _INCAPABLE_CAPABILITY_STATUSES:
                if cap_acc_id in released and _is_stale_negative_overridden_by_release(cap_info, rel_recs.get(cap_acc_id)):
                    continue
                merged[cap_acc_id] = {
                    "account_id": cap_acc_id,
                    "reason": f"CAPABILITY_INELIGIBLE [{cap_st}]: {cap_info.get('reason', '')}",
                    "quarantined_at": cap_info.get("checked_at") or datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "capability_ineligible": True,
                    "capability_status": cap_st,
                }

        q_file = _get_active_quarantine_file()
        if not q_file.exists():
            return merged

        try:
            content = q_file.read_text(encoding="utf-8").strip()
            if not content:
                return merged
            data = json.loads(content)
            if isinstance(data, dict):
                for k, v in data.items():
                    k_upper = str(k).upper()
                    v_reason = str((v or {}).get("reason", "") if isinstance(v, dict) else "").upper()
                    is_cap_block = (
                        isinstance(v, dict)
                        and (
                            bool(v.get("capability_ineligible"))
                            or any(tok in v_reason for tok in _INCAPABLE_CAPABILITY_STATUSES)
                            or "CAPABILITY_INELIGIBLE" in v_reason
                        )
                    )
                    # Persisted disk quarantine cannot be overridden by cached READY state or older releases.
                    rel_info = rel_recs.get(k_upper) if isinstance(rel_recs, dict) else None
                    rel_dt = _parse_utc_timestamp((rel_info or {}).get("released_at")) if isinstance(rel_info, dict) else None
                    quar_dt = _parse_utc_timestamp((v or {}).get("quarantined_at")) if isinstance(v, dict) else None
                    release_is_strictly_newer = bool(
                        k_upper in released
                        and rel_dt is not None
                        and (quar_dt is None or rel_dt > quar_dt)
                    )
                    if is_cap_block or k_upper not in released or not release_is_strictly_newer:
                        merged[k] = v
                for p_acc, p_info in pending_q_recs.items():
                    if not any(str(ek).upper() == p_acc for ek in merged.keys()):
                        merged[p_acc] = dict(p_info)
                for acc_k, acc_v in ENFORCED_QUARANTINED_ACCOUNTS.items():
                    if acc_k not in released:
                        merged[acc_k] = dict(acc_v)
                return merged
        except Exception as exc:
            logger.error(f"[ACCOUNT_ROUTER] Corruption in quarantine file: {exc}. Failing closed.")
            try:
                corrupt_backup = q_file.parent / f"{q_file.name}.corrupt_{int(time.time())}"
                shutil.copy2(q_file, corrupt_backup)
                _atomic_write_quarantine_file(merged)
            except Exception as write_err:
                logger.error(f"[ACCOUNT_ROUTER] Could not write fallback quarantine file: {write_err}")
            return merged

        return merged


def is_account_quarantined(account_id_or_path: Union[str, Path]) -> Tuple[bool, Optional[str]]:
    """
    Check if an account is persistently quarantined on disk.
    Matches case-insensitively by account_id ('ACCOUNT_3', 'account_3', '3') or profile path.
    """
    quarantined = get_quarantined_accounts()
    if not quarantined:
        return False, None

    target_str = str(account_id_or_path).lower().strip()
    for acc_key, info in quarantined.items():
        if acc_key.lower() == target_str or target_str.endswith(acc_key.lower()):
            return True, info.get("reason", "Account quarantined")
        p_dir = str(info.get("profile_dir", "")).lower()
        if p_dir and (p_dir in target_str or target_str in p_dir):
            return True, info.get("reason", "Account quarantined")
        # Check slot suffix
        for slot in range(1, 5):
            if f"account_{slot}" in target_str and f"account_{slot}" in acc_key.lower():
                return True, info.get("reason", "Account quarantined")
    return False, None


def save_account_quarantine(account_id: str, reason: str, profile_path: Optional[Path] = None) -> None:
    """Persist an account quarantine record to disk atomically while preserving prior incident metadata."""
    with _QUARANTINE_FILE_LOCK:
        try:
            recover_incomplete_release_transactions(source="save_account_quarantine")
            quarantined = get_quarantined_accounts()
            norm_key = account_id.upper()
            prev = quarantined.get(norm_key) or ENFORCED_QUARANTINED_ACCOUNTS.get(norm_key)
            original_incident = None
            if isinstance(prev, dict):
                if isinstance(prev.get("original_incident"), dict):
                    original_incident = dict(prev["original_incident"])
                elif prev.get("quarantined_at") or prev.get("reason"):
                    original_incident = {
                        "reason": prev.get("reason"),
                        "quarantined_at": prev.get("quarantined_at"),
                        "operator_locked": bool(prev.get("operator_locked", False)),
                    }
            new_rec: Dict[str, Any] = {
                "account_id": norm_key,
                "reason": reason,
                "profile_dir": str(profile_path) if profile_path else "",
                "quarantined_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            if original_incident:
                new_rec["original_incident"] = original_incident
            if isinstance(prev, dict) and prev.get("operator_locked"):
                new_rec["operator_locked"] = True
            quarantined[norm_key] = new_rec
            _atomic_write_quarantine_file(quarantined)
            logger.warning(f"[ACCOUNT_ROUTER] Persistently quarantined {norm_key}: {reason}")
        except Exception as exc:
            logger.error(f"[ACCOUNT_ROUTER] Failed to write quarantine file: {exc}")


_VALID_SINGLE_ACCOUNT_IDS = {"ACCOUNT_1", "ACCOUNT_2", "ACCOUNT_3", "ACCOUNT_4"}


def _resolve_release_expected_profile_and_identity(
    account_id: str,
    *,
    router: Optional[Any] = None,
    expected_identity: Optional[str] = None,
    expected_browser_profile: Optional[Union[str, Path]] = None,
    quarantine_info: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[GeminiAccountConfig], Optional[str], Optional[str], bool]:
    """Resolve account config, canonical email, and profile path strictly for the target account."""
    norm_acc = _normalize_account_id(account_id)
    cfg: Optional[GeminiAccountConfig] = None
    if router is not None and hasattr(router, "get_account"):
        cfg = router.get_account(norm_acc)
    eff_prof: Optional[str] = (
        str(expected_browser_profile)
        if expected_browser_profile is not None
        else (
            str(cfg.profile_path)
            if cfg is not None and getattr(cfg, "profile_path", None)
            else (str((quarantine_info or {}).get("profile_dir") or "").strip() or None)
        )
    )
    if not eff_prof and norm_acc in _VALID_SINGLE_ACCOUNT_IDS:
        slot_num = norm_acc.split("_")[-1]
        eff_prof = str(DEFAULT_BROWSER_PROFILES_DIR / f"account_{slot_num}")

    eff_identity = expected_identity or (cfg.get_canonical_identity() if cfg is not None else None)
    eff_ambig = bool(getattr(cfg, "identity_ambiguous", False)) if cfg is not None else False
    if not eff_identity and eff_prof:
        prof_em, prof_ambig, _ = _read_chrome_profile_canonical_identity(Path(eff_prof))
        if prof_ambig:
            eff_ambig = True
        elif prof_em:
            eff_identity = prof_em
    return cfg, eff_identity, eff_prof, eff_ambig


def _coerce_release_capability_result(
    raw_evidence: Any,
    *,
    expected_account_id: str,
) -> Tuple[Optional[AccountCapabilityResult], Optional[str]]:
    """Convert raw AccountCapabilityResult or telemetry/serialized result dict to AccountCapabilityResult."""
    if raw_evidence is None:
        return None, "Live capability evidence is required."
    if isinstance(raw_evidence, AccountCapabilityResult):
        return raw_evidence, None
    if not isinstance(raw_evidence, dict):
        return None, f"Unsupported capability_evidence type: {type(raw_evidence).__name__}."

    ev_sub = raw_evidence.get("evidence") if isinstance(raw_evidence.get("evidence"), dict) else {}
    merged_ev = {**ev_sub}
    for k in (
        "url",
        "neon_available",
        "neon_selected",
        "thinking_high_available",
        "thinking_high_selected",
        "thinking_high_status",
        "composer_ready",
        "attachment_ready",
        "upload_visible",
        "has_upload_and_tools",
        "mode_picker_available",
        "mode_picker_suppressed_on_image_route",
        "independent_neon_verified",
        "browser_profile_dir",
        "browser_session_id",
        "run_id",
        "account_identity",
        "independent_mode_checked_at",
        "independent_mode_url",
        "independent_mode_profile_dir",
        "independent_mode_session_id",
        "independent_mode_run_id",
        "cookie_only",
        "is_historical_snapshot",
        "is_historical",
        "is_offline_fixture",
        "is_fixture",
        "accessible_menu_verification",
    ):
        if k in raw_evidence and raw_evidence.get(k) is not None and k not in merged_ev:
            merged_ev[k] = raw_evidence.get(k)

    raw_status = str(raw_evidence.get("status") or raw_evidence.get("capability_status") or "").strip().upper()
    if raw_status:
        try:
            st_enum = AccountCapabilityStatus(raw_status)
        except Exception:
            return None, f"Unknown capability status: {raw_status!r}."
        res = AccountCapabilityResult(
            account_id=str(raw_evidence.get("account_id") or merged_ev.get("account_id") or ""),
            status=st_enum,
            is_ready=bool(raw_evidence.get("is_ready", False)),
            authenticated=bool(raw_evidence.get("authenticated", False)),
            images_ui_available=bool(raw_evidence.get("images_ui_available", False)),
            mode_picker_available=bool(raw_evidence.get("mode_picker_available", False)),
            neon_available=bool(raw_evidence.get("neon_available", merged_ev.get("neon_available", False))),
            thinking_high_available=bool(raw_evidence.get("thinking_high_available", merged_ev.get("thinking_high_available", False))),
            reason=str(raw_evidence.get("reason") or ""),
            evidence=merged_ev,
            checked_at=raw_evidence.get("checked_at") or raw_evidence.get("snapshot_timestamp") or raw_evidence.get("captured_at"),
            source_type=str(raw_evidence.get("source_type") or CapabilityEvidenceSource.UNSPECIFIED.value),
            is_live=bool(raw_evidence.get("is_live", False)),
            account_identity=str(raw_evidence.get("account_identity") or merged_ev.get("account_identity") or ""),
        )
        return res, None

    # Evaluate telemetry dict against PRODUCTION_GEMINI_IMAGES_POLICY
    ev_res = evaluate_gemini_images_capability(
        account_id=str(raw_evidence.get("account_id") or expected_account_id),
        telemetry={**merged_ev, **raw_evidence},
        url=str(raw_evidence.get("url") or merged_ev.get("url") or ""),
        snapshot_timestamp=raw_evidence.get("checked_at") or raw_evidence.get("snapshot_timestamp"),
        source_type=raw_evidence.get("source_type"),
        is_live=raw_evidence.get("is_live"),
        prior_mode_evidence=raw_evidence.get("prior_mode_evidence"),
        require_live_evidence=True,
        **PRODUCTION_GEMINI_IMAGES_POLICY,
    )
    return ev_res, None


def _validate_release_capability_evidence(
    raw_evidence: Any,
    *,
    expected_account_id: str,
    router: Optional[Any] = None,
    expected_identity: Optional[str] = None,
    expected_browser_profile: Optional[Union[str, Path]] = None,
    expected_session_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    quarantine_info: Optional[Dict[str, Any]] = None,
    require_explicit_selection_and_attachment: bool = False,
) -> Tuple[bool, str, str, Optional[AccountCapabilityResult], Dict[str, Any]]:
    """
    Validate live capability evidence for quarantine release using PRODUCTION_GEMINI_IMAGES_POLICY.
    Returns (valid, failure_code, reason, validated_result, capability_evidence_reference).
    """
    norm_acc = _normalize_account_id(expected_account_id)
    cap_res, coerce_err = _coerce_release_capability_result(raw_evidence, expected_account_id=norm_acc)
    if coerce_err or cap_res is None:
        return False, "INVALID_CAPABILITY_EVIDENCE", coerce_err or "Missing capability evidence.", None, {}

    cap_acc = _normalize_account_id(getattr(cap_res, "account_id", ""))
    if not cap_acc or cap_acc != norm_acc:
        return (
            False,
            "ACCOUNT_MISMATCH",
            f"Capability evidence belongs to '{cap_acc or 'UNKNOWN'}', expected '{norm_acc}'.",
            None,
            {},
        )

    cfg, eff_identity, eff_prof, eff_ambig = _resolve_release_expected_profile_and_identity(
        norm_acc,
        router=router,
        expected_identity=expected_identity,
        expected_browser_profile=expected_browser_profile,
        quarantine_info=quarantine_info,
    )
    if eff_ambig:
        return False, "AMBIGUOUS_IDENTITY", f"Canonical profile identity for {norm_acc} is ambiguous.", None, {}

    # Build lightweight isolated validator config if router does not have slot registered
    val_cfg = cfg or GeminiAccountConfig(
        slot=int(norm_acc.split("_")[-1]) if norm_acc.startswith("ACCOUNT_") and norm_acc.split("_")[-1].isdigit() else 1,
        account_id=norm_acc,
        profile_path=Path(eff_prof) if eff_prof else (DEFAULT_BROWSER_PROFILES_DIR / norm_acc.lower()),
        enabled=True,
        account_identity=eff_identity or "",
    )
    if eff_identity and not val_cfg.get_canonical_identity():
        val_cfg.set_identity(canonical_identity=eff_identity)

    val_router = router if (router is not None and hasattr(router, "validate_account_capability_evidence")) else GeminiAccountRouter(accounts=[val_cfg])
    if val_router.get_account(norm_acc) is None:
        val_router = GeminiAccountRouter(accounts=[val_cfg])

    validated = val_router.validate_account_capability_evidence(
        val_cfg,
        cap_res,
        require_live_evidence=True,
        max_age_seconds=DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        expected_browser_profile=str(expected_browser_profile) if expected_browser_profile is not None else None,
        current_browser_profile=eff_prof,
        expected_session_id=expected_session_id,
        expected_run_id=expected_run_id,
        **PRODUCTION_GEMINI_IMAGES_POLICY,
    )
    if validated.status != AccountCapabilityStatus.READY or not validated.is_ready:
        return False, validated.status.value, validated.reason, None, {}
    if not bool(getattr(validated, "authenticated", False)) or not bool(getattr(validated, "neon_available", False)):
        return False, "CAPABILITY_UNAVAILABLE", "Authenticated session with 4 Neon available is required.", None, {}
    ev_ident = str(getattr(validated, "account_identity", "") or "").strip()
    if not ev_ident or is_masked_account_identity(ev_ident) or not _extract_email_from_identity(ev_ident):
        return False, "IDENTITY_UNCONFIRMED", "Release requires unmasked canonical email identity in live capability evidence.", None, {}

    ev_dict = validated.evidence if isinstance(validated.evidence, dict) else {}
    if ev_dict.get("composer_ready") is False or not bool(getattr(validated, "images_ui_available", False)):
        return False, "GEMINI_UI_UNAVAILABLE", "Gemini Images composer is not confirmed ready.", None, {}

    if require_explicit_selection_and_attachment:
        menu_sub = ev_dict.get("accessible_menu_verification") if isinstance(ev_dict.get("accessible_menu_verification"), dict) else {}
        eff_nsel = ev_dict.get("neon_selected")
        if eff_nsel is None and menu_sub:
            eff_nsel = menu_sub.get("neon_selected")
        if eff_nsel is not True:
            return False, "NEON_NOT_SELECTED", "4 Neon must be confirmed selected for release.", None, {}
        if ev_dict.get("composer_ready") is False:
            return False, "COMPOSER_UNREADY", "Gemini Images composer_ready must be confirmed for release.", None, {}
        eff_att = ev_dict.get("attachment_ready")
        if eff_att is None:
            eff_att = ev_dict.get("upload_visible")
        if eff_att is None and "has_upload_and_tools" in ev_dict:
            eff_att = bool(ev_dict.get("has_upload_and_tools"))
        if eff_att is not True:
            return False, "ATTACHMENT_NOT_READY", "Upload/attachment control readiness must be confirmed for release.", None, {}

    ref = {
        "sha256": _compute_capability_evidence_hash(validated),
        "checked_at": validated.checked_at,
        "source_type": validated.source_type,
        "is_live": bool(validated.is_live),
        "thinking_high_status": ev_dict.get("thinking_high_status")
        or _classify_thinking_high_status(getattr(validated, "thinking_high_available", None), ev_dict.get("thinking_high_selected")),
        "browser_profile_dir": ev_dict.get("browser_profile_dir"),
        "browser_session_id": ev_dict.get("browser_session_id"),
        "run_id": ev_dict.get("run_id"),
    }
    return True, "OK", "Capability evidence validated under PRODUCTION_GEMINI_IMAGES_POLICY.", validated, ref


def clear_account_quarantine(
    account_id_or_path: Union[str, Path],
    operator_token: Optional[str] = None,
    live_capability_result: Optional[AccountCapabilityResult] = None,
    *,
    operator_id: Optional[str] = None,
    authorization_reason: Optional[str] = None,
    router: Optional[Any] = None,
    expected_identity: Optional[str] = None,
    expected_browser_profile: Optional[Union[str, Path]] = None,
    expected_session_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
) -> bool:
    """
    Remove an account from persistent quarantine on disk thread-safely and transactionally.
    Fail-closed WAL journal transaction:
    1. Recover any prior incomplete release transactions (fail-closed rollback).
    2. Validate operator authorization, identity, and fresh capability evidence BEFORE touching disk/memory.
    3. Write durable PENDING_COMMIT WAL journal containing pre-release quarantine/capability/release snapshots.
    4. Commit durable release provenance -> capability state -> quarantine removal -> COMMITTED WAL journal
       -> in-memory _OPERATOR_RELEASED_ACCOUNTS update.
    Any interruption before WAL COMMITTED remains fail-closed quarantined and rolls back cleanly.
    """
    with _QUARANTINE_FILE_LOCK:
        try:
            recover_incomplete_release_transactions(source="clear_account_quarantine")
            data = get_quarantined_accounts()
            persisted_caps = _load_persisted_capability_states()
            target_str = str(account_id_or_path).lower().strip()
            keys_to_del = []
            for acc_key, info in data.items():
                if acc_key.lower() == target_str or target_str.endswith(acc_key.lower()):
                    keys_to_del.append(acc_key)
                p_dir = str(info.get("profile_dir", "")).lower()
                if p_dir and (p_dir in target_str or target_str in p_dir):
                    keys_to_del.append(acc_key)
                for slot in range(1, 5):
                    if f"account_{slot}" in target_str and f"account_{slot}" in acc_key.lower():
                        keys_to_del.append(acc_key)

            # Also check enforced keys in case file is absent or empty
            for acc_key in ENFORCED_QUARANTINED_ACCOUNTS.keys():
                if acc_key.lower() == target_str or target_str.endswith(acc_key.lower()) or ("account_2" in target_str and "account_2" in acc_key.lower()):
                    keys_to_del.append(acc_key)

            if not keys_to_del:
                return False

            keys_to_del = list(set(keys_to_del))

            def _is_fresh_account_bound_live_cap(cap: Optional[AccountCapabilityResult], expected_key: str, q_info: Dict[str, Any]) -> Tuple[bool, Optional[AccountCapabilityResult], Dict[str, Any], str]:
                ok_v, _code, msg_v, val_v, ref_v = _validate_release_capability_evidence(
                    cap,
                    expected_account_id=expected_key,
                    router=router,
                    expected_identity=expected_identity,
                    expected_browser_profile=expected_browser_profile,
                    expected_session_id=expected_session_id,
                    expected_run_id=expected_run_id,
                    quarantine_info=q_info,
                    require_explicit_selection_and_attachment=False,
                )
                return ok_v, val_v, ref_v, msg_v

            validated_by_key: Dict[str, Tuple[Optional[AccountCapabilityResult], Dict[str, Any]]] = {}
            planned_rel_records: Dict[str, Dict[str, Any]] = {}

            # Enforce capability and operator security checks per account key BEFORE opening WAL or mutating state
            for k in keys_to_del:
                k_upper = str(k).upper()
                info = data.get(k, {}) if isinstance(data.get(k), dict) else {}
                q_reason = str(info.get("reason", ""))
                q_reason_up = q_reason.upper()
                cap_rec = persisted_caps.get(k_upper, {})
                cap_st = str(cap_rec.get("capability_status", "")).upper()
                is_capability_incapable = (
                    bool(info.get("capability_ineligible"))
                    or cap_st in _INCAPABLE_CAPABILITY_STATUSES
                    or any(tok in q_reason_up for tok in _INCAPABLE_CAPABILITY_STATUSES)
                    or "CAPABILITY_INELIGIBLE" in q_reason_up
                )
                has_valid_live_cap, val_cap, ev_ref, cap_err = _is_fresh_account_bound_live_cap(
                    live_capability_result, k_upper, info
                )

                if live_capability_result is not None and not has_valid_live_cap:
                    logger.warning(
                        f"[ACCOUNT_ROUTER][CAPABILITY_GATE] Rejected unquarantine for '{k_upper}': {cap_err}"
                    )
                    return False

                if is_capability_incapable and not has_valid_live_cap:
                    logger.warning(
                        f"[ACCOUNT_ROUTER][CAPABILITY_GATE] Rejected unquarantine for incapable account '{k_upper}' "
                        f"(capability_status={cap_st or 'INELIGIBLE'}): fresh account-bound LIVE_GEMINI_IMAGES_DOM READY proof required under PRODUCTION_GEMINI_IMAGES_POLICY."
                    )
                    return False

                requires_operator_auth = bool(
                    k_upper in ENFORCED_QUARANTINED_ACCOUNTS
                    or info.get("operator_locked")
                    or is_capability_incapable
                )
                should_record_provenance = bool(
                    requires_operator_auth
                    or (operator_token and operator_id and authorization_reason)
                )
                if requires_operator_auth:
                    token_ok = bool(
                        operator_token
                        and hmac.compare_digest(str(operator_token), OPERATOR_UNQUARANTINE_TOKEN)
                    )
                    if not token_ok:
                        logger.warning(
                            f"[ACCOUNT_ROUTER][SECURITY_ALERT] Blocked unauthorized attempt to clear quarantine "
                            f"for '{k_upper}' without valid operator token!"
                        )
                        return False

                if should_record_provenance and (
                    not operator_token
                    or not hmac.compare_digest(str(operator_token), OPERATOR_UNQUARANTINE_TOKEN)
                ):
                    should_record_provenance = False

                if should_record_provenance:
                    orig_incident = (
                        info.get("original_incident")
                        if isinstance(info.get("original_incident"), dict)
                        else (dict(info) if info else dict(ENFORCED_QUARANTINED_ACCOUNTS.get(k_upper, {})))
                    )
                    eff_op_id = str(operator_id or "AUTHORIZED_OPERATOR_M23").strip()
                    eff_released_by = str(operator_id or "OPERATOR_M23").strip()
                    eff_auth_reason = str(authorization_reason or "Explicit operator quarantine release").strip()
                    released_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    canon_ident = (
                        (val_cap.account_identity if val_cap else None)
                        or _extract_email_from_identity(cap_rec.get("account_identity"))
                        or expected_identity
                    )
                    canon_email = _extract_email_from_identity(canon_ident) or (str(canon_ident).strip().lower() if canon_ident else None)
                    ev_sub = val_cap.evidence if (val_cap and isinstance(val_cap.evidence, dict)) else {}

                    planned_rel_records[k_upper] = {
                        "account_id": k_upper,
                        "account_identity": canon_ident,
                        "canonical_email_identity": canon_email,
                        "previous_quarantine_reason": q_reason or str((orig_incident or {}).get("reason") or ""),
                        "operator_token_verified": True,
                        "operator_identity": eff_op_id,
                        "released_by": eff_released_by,
                        "operator_authorization_evidence": {
                            "operator_token_verified": True,
                            "operator_id": eff_op_id,
                            "authorization_reason": eff_auth_reason,
                            "authorization_method": "OPERATOR_UNQUARANTINE_TOKEN",
                            "authorized_at": released_ts,
                        },
                        "capability_verified": has_valid_live_cap,
                        "capability_status": val_cap.status.value if (has_valid_live_cap and val_cap) else "UNCHECKED",
                        "source_type": val_cap.source_type if (has_valid_live_cap and val_cap) else None,
                        "capability_checked_at": val_cap.checked_at if (has_valid_live_cap and val_cap) else None,
                        "thinking_high_status": ev_ref.get("thinking_high_status") or ev_sub.get("thinking_high_status"),
                        "capability_evidence_reference": ev_ref if has_valid_live_cap else None,
                        "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
                        "policy_flags": dict(PRODUCTION_GEMINI_IMAGES_POLICY),
                        "outcome": "RELEASED",
                        "original_quarantine_incident": orig_incident,
                        "released_at": released_ts,
                    }

                if has_valid_live_cap and val_cap is not None:
                    validated_by_key[k_upper] = (val_cap, ev_ref)

            # Build pre-transaction snapshots & write WAL journal BEFORE any state mutation
            norm_keys = sorted({str(k).upper() for k in keys_to_del})
            raw_q_before = _load_raw_quarantine_file_dict()
            pre_q_snapshot: Dict[str, Dict[str, Any]] = {}
            for k in keys_to_del:
                k_up = str(k).upper()
                if k in raw_q_before and isinstance(raw_q_before[k], dict):
                    pre_q_snapshot[k] = dict(raw_q_before[k])
                elif k_up in data and isinstance(data[k_up], dict):
                    pre_q_snapshot[k_up] = dict(data[k_up])
                elif k in data and isinstance(data[k], dict):
                    pre_q_snapshot[str(k)] = dict(data[k])

            pre_cap_snapshot: Dict[str, Optional[Dict[str, Any]]] = {
                k_up: (dict(persisted_caps[k_up]) if isinstance(persisted_caps.get(k_up), dict) else None)
                for k_up in norm_keys
            }
            prior_verified, prior_recs, _ = _load_operator_release_metadata()
            pre_rel_flags: Dict[str, bool] = {k_up: (k_up in prior_verified) for k_up in norm_keys}
            pre_rel_records: Dict[str, Optional[Dict[str, Any]]] = {
                k_up: (dict(prior_recs[k_up]) if isinstance(prior_recs.get(k_up), dict) else None)
                for k_up in norm_keys
            }

            tx_id = f"reltx_{time.time_ns()}_{uuid.uuid4().hex[:8]}"
            started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            existing_journal = _load_release_journal_payload()
            pending_tx: Dict[str, Any] = {
                "tx_id": tx_id,
                "status": "PENDING_COMMIT",
                "account_ids": norm_keys,
                "started_at": started_at,
                "pre_quarantine_records": pre_q_snapshot,
                "pre_capability_records": pre_cap_snapshot,
                "pre_released_flags": pre_rel_flags,
                "pre_release_records": pre_rel_records,
            }
            journal_payload: Dict[str, Any] = {"pending_transaction": pending_tx}
            if isinstance(existing_journal.get("last_committed_transaction"), dict):
                journal_payload["last_committed_transaction"] = existing_journal["last_committed_transaction"]
            if isinstance(existing_journal.get("last_rolled_back_transaction"), dict):
                journal_payload["last_rolled_back_transaction"] = existing_journal["last_rolled_back_transaction"]

            _atomic_write_release_journal(journal_payload)

            try:
                # Commit Step 1: Durable release provenance (WAL still PENDING_COMMIT -> fail-closed until Step 4)
                if planned_rel_records:
                    current_released, current_recs, _ = _load_operator_release_metadata()
                    for k_up, rel_rec in planned_rel_records.items():
                        current_released.add(k_up)
                        current_recs[k_up] = rel_rec
                        hist_entry = dict(rel_rec)
                        hist_entry["release_tx_id"] = tx_id
                        _save_operator_released_accounts(
                            current_released,
                            current_recs,
                            append_history_entry=hist_entry,
                        )
                        logger.info(
                            f"[ACCOUNT_ROUTER][SECURITY] Operator release provenance persisted under WAL tx={tx_id} "
                            f"for '{k_up}' (capability_verified={rel_rec.get('capability_verified')}, policy={PRODUCTION_GEMINI_IMAGES_POLICY_VERSION})."
                        )

                # Commit Step 2: Persist updated capability state (raise on error to trigger rollback)
                for k_upper, (val_cap, _ev_ref) in validated_by_key.items():
                    if val_cap is not None:
                        _save_persisted_capability_state(k_upper, val_cap, raise_on_error=True)

                # Commit Step 3: Remove account(s) from persistent quarantine file
                for k in keys_to_del:
                    data.pop(k, None)
                _atomic_write_quarantine_file(data)

                # Commit Step 4: Finalize WAL journal to COMMITTED before releasing in-memory flag
                _commit_release_journal(tx_id)

                # Commit Step 5: Update in-memory released set ONLY after durable WAL commit
                for k_up in planned_rel_records.keys():
                    _OPERATOR_RELEASED_ACCOUNTS.add(k_up)

                logger.info(f"[ACCOUNT_ROUTER] Removed persistent quarantine for keys: {keys_to_del} (tx_id={tx_id})")
                return True
            except Exception as commit_exc:
                logger.error(
                    f"[ACCOUNT_ROUTER][ROLLBACK] Interrupted operator release tx_id={tx_id} for {norm_keys}: {commit_exc}"
                )
                try:
                    recover_incomplete_release_transactions(
                        source="clear_account_quarantine_abort",
                        error=str(commit_exc),
                    )
                except Exception as rb_exc:
                    logger.error(f"[ACCOUNT_ROUTER][ROLLBACK] Error during rollback cleanup: {rb_exc}")
                return False
        except Exception as exc:
            logger.error(f"[ACCOUNT_ROUTER] Failed to update quarantine file: {exc}")
        return False


def get_gemini_account_release_status(
    account_id: str,
    *,
    router: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Strictly read-only quarantine, capability, and operator-release status inspection
    for a single Gemini account. Never creates releases, mutates quarantine, or launches browsers.
    """
    raw = str(account_id or "").strip()
    norm_acc = raw.upper()
    if norm_acc not in _VALID_SINGLE_ACCOUNT_IDS:
        raise ValueError(f"Invalid single Gemini account identifier: {account_id!r}.")

    quarantined_map = get_quarantined_accounts()
    persisted_caps = _load_persisted_capability_states()
    verified_released, rel_recs, _legacy = _load_operator_release_metadata()
    hist, denied = _load_operator_release_extra_audit_data()

    q_entry = quarantined_map.get(norm_acc)
    cap_entry = persisted_caps.get(norm_acc)
    rel_entry = rel_recs.get(norm_acc)
    _cfg, canon_identity, prof_dir, is_ambig = _resolve_release_expected_profile_and_identity(
        norm_acc,
        router=router,
        quarantine_info=q_entry,
    )
    cap_age_s: Optional[float] = None
    cap_dt = _parse_utc_timestamp((cap_entry or {}).get("checked_at"))
    if cap_dt is not None:
        cap_age_s = round((datetime.datetime.now(datetime.timezone.utc) - cap_dt).total_seconds(), 2)

    return {
        "account_id": norm_acc,
        "canonical_identity": canon_identity,
        "identity_ambiguous": bool(is_ambig),
        "profile_dir": prof_dir,
        "quarantined": bool(q_entry is not None),
        "quarantine_record": dict(q_entry) if isinstance(q_entry, dict) else None,
        "operator_released": bool(norm_acc in verified_released),
        "release_record": dict(rel_entry) if isinstance(rel_entry, dict) else None,
        "persisted_capability_state": dict(cap_entry) if isinstance(cap_entry, dict) else None,
        "persisted_capability_age_seconds": cap_age_s,
        "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
        "production_policy": dict(PRODUCTION_GEMINI_IMAGES_POLICY),
        "max_evidence_age_seconds": DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        "denied_attempts_count": sum(1 for d in denied if str(d.get("account_id", "")).upper() == norm_acc),
        "release_history_count": sum(1 for h in hist if str(h.get("account_id", "")).upper() == norm_acc),
        "read_only": True,
    }


def execute_operator_account_release(
    account_id: Any,
    *,
    operator_token: Optional[str],
    operator_id: Optional[str],
    reason: Optional[str],
    live_capability_result: Any,
    router: Optional[Any] = None,
    expected_identity: Optional[str] = None,
    expected_browser_profile: Optional[Union[str, Path]] = None,
    expected_session_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    source: str = "operator_release",
) -> Dict[str, Any]:
    """
    Dedicated, explicit, auditable single-account operator release operation (Phase 16.8).
    Strictly requires:
    - Single valid account ID (ACCOUNT_1..ACCOUNT_4; rejects wildcards/batches)
    - Non-empty operator_id and authorization reason
    - Valid OPERATOR_UNQUARANTINE_TOKEN (constant-time comparison)
    - Fresh (<=300s) LIVE_GEMINI_IMAGES_DOM capability evidence satisfying PRODUCTION_GEMINI_IMAGES_POLICY
      with explicit Neon selected, composer + attachment readiness, canonical identity, and profile/session/run match
    Records denied attempts to audit log without altering quarantine or existing release records.
    Idempotent on valid authorized duplicate calls once already released.
    """
    if not isinstance(account_id, str) or not account_id.strip():
        denied_ev = _record_denied_release_attempt(
            account_id, reason="Missing or invalid account_id.", failure_code="INVALID_ACCOUNT",
            operator_id=operator_id, authorization_provided=bool(operator_token), source=source,
        )
        return {"success": False, "outcome": "DENIED", "failure_code": "INVALID_ACCOUNT", "error": denied_ev["reason"], "audit_entry": denied_ev}

    norm_acc = account_id.strip().upper()
    if norm_acc in ("*", "ALL", "BATCH") or "," in norm_acc or norm_acc not in _VALID_SINGLE_ACCOUNT_IDS:
        denied_ev = _record_denied_release_attempt(
            account_id, reason=f"Single canonical account_id required (got {account_id!r}); batch/wildcard release is prohibited.",
            failure_code="INVALID_ACCOUNT_SCOPE", operator_id=operator_id, authorization_provided=bool(operator_token), source=source,
        )
        return {"success": False, "outcome": "DENIED", "failure_code": "INVALID_ACCOUNT_SCOPE", "error": denied_ev["reason"], "audit_entry": denied_ev}

    eff_op_id = str(operator_id or "").strip()
    eff_reason = str(reason or "").strip()
    has_token_arg = bool(operator_token is not None and str(operator_token).strip())
    token_valid = bool(has_token_arg and hmac.compare_digest(str(operator_token), OPERATOR_UNQUARANTINE_TOKEN))

    if not eff_op_id or not eff_reason:
        denied_ev = _record_denied_release_attempt(
            norm_acc, reason="Explicit non-empty operator_id and authorization reason are required.",
            failure_code="MISSING_OPERATOR_METADATA", operator_id=eff_op_id, authorization_provided=has_token_arg, source=source,
        )
        return {"success": False, "outcome": "DENIED", "failure_code": "MISSING_OPERATOR_METADATA", "error": denied_ev["reason"], "audit_entry": denied_ev}

    if not token_valid:
        fcode = "MISSING_OPERATOR_AUTHORIZATION" if not has_token_arg else "INVALID_OPERATOR_AUTHORIZATION"
        msg = "Operator authorization token missing." if not has_token_arg else "Invalid operator authorization token."
        denied_ev = _record_denied_release_attempt(
            norm_acc, reason=msg, failure_code=fcode, operator_id=eff_op_id, authorization_provided=has_token_arg, source=source,
        )
        return {"success": False, "outcome": "DENIED", "failure_code": fcode, "error": msg, "audit_entry": denied_ev}

    with _QUARANTINE_FILE_LOCK:
        recover_incomplete_release_transactions(source="execute_operator_account_release")
        quarantined_map = get_quarantined_accounts()
        q_info = quarantined_map.get(norm_acc) if isinstance(quarantined_map.get(norm_acc), dict) else {}

        ok_cap, cap_code, cap_msg, val_cap, ev_ref = _validate_release_capability_evidence(
            live_capability_result,
            expected_account_id=norm_acc,
            router=router,
            expected_identity=expected_identity,
            expected_browser_profile=expected_browser_profile,
            expected_session_id=expected_session_id,
            expected_run_id=expected_run_id,
            quarantine_info=q_info,
            require_explicit_selection_and_attachment=True,
        )
        if not ok_cap or val_cap is None:
            denied_ev = _record_denied_release_attempt(
                norm_acc, reason=cap_msg, failure_code=cap_code, operator_id=eff_op_id, authorization_provided=True, source=source,
            )
            return {"success": False, "outcome": "DENIED", "failure_code": cap_code, "error": cap_msg, "audit_entry": denied_ev}

        is_q_now = norm_acc in quarantined_map
        if is_q_now:
            cleared = clear_account_quarantine(
                norm_acc,
                operator_token=operator_token,
                live_capability_result=val_cap,
                operator_id=eff_op_id,
                authorization_reason=eff_reason,
                router=router,
                expected_identity=expected_identity,
                expected_browser_profile=expected_browser_profile,
                expected_session_id=expected_session_id,
                expected_run_id=expected_run_id,
            )
            if not cleared:
                denied_ev = _record_denied_release_attempt(
                    norm_acc, reason=f"Quarantine clearance failed for {norm_acc}.", failure_code="CLEARANCE_FAILED",
                    operator_id=eff_op_id, authorization_provided=True, source=source,
                )
                return {"success": False, "outcome": "DENIED", "failure_code": "CLEARANCE_FAILED", "error": denied_ev["reason"], "audit_entry": denied_ev}

            if router is not None and hasattr(router, "get_account"):
                cfg = router.get_account(norm_acc)
                if cfg is not None:
                    cfg.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
                    cfg.quarantine_reason = None
                    cfg.consecutive_probe_failures = 0
                    cfg.runtime_state = AccountRuntimeState.AVAILABLE
                    if hasattr(router, "record_live_capability"):
                        router.record_live_capability(
                            cfg,
                            val_cap,
                            expected_browser_profile=str(expected_browser_profile) if expected_browser_profile is not None else None,
                            expected_session_id=expected_session_id,
                            expected_run_id=expected_run_id,
                            **PRODUCTION_GEMINI_IMAGES_POLICY,
                        )
                    cfg.health_state = AccountHealthState.READY

            _, recs, _ = _load_operator_release_metadata()
            rel_rec = recs.get(norm_acc)
            return {
                "success": True,
                "account_id": norm_acc,
                "outcome": "RELEASED",
                "already_released": False,
                "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
                "release_record": rel_rec,
                "capability_evidence_reference": ev_ref,
            }

        # Idempotent handling: account is already unquarantined
        _save_persisted_capability_state(norm_acc, val_cap)
        if router is not None and hasattr(router, "get_account"):
            cfg = router.get_account(norm_acc)
            if cfg is not None and hasattr(router, "record_live_capability"):
                router.record_live_capability(
                    cfg,
                    val_cap,
                    expected_browser_profile=str(expected_browser_profile) if expected_browser_profile is not None else None,
                    expected_session_id=expected_session_id,
                    expected_run_id=expected_run_id,
                    **PRODUCTION_GEMINI_IMAGES_POLICY,
                )
        verified_set, recs, _ = _load_operator_release_metadata()
        existing_rec = recs.get(norm_acc)
        if norm_acc in verified_set and isinstance(existing_rec, dict):
            return {
                "success": True,
                "account_id": norm_acc,
                "outcome": "ALREADY_RELEASED",
                "already_released": True,
                "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
                "release_record": existing_rec,
                "capability_evidence_reference": ev_ref,
            }

        # Never quarantined previously: idempotent audited confirmation without fabricating fake quarantine incident
        return {
            "success": True,
            "account_id": norm_acc,
            "outcome": "NOT_QUARANTINED",
            "already_released": True,
            "policy_version": PRODUCTION_GEMINI_IMAGES_POLICY_VERSION,
            "release_record": existing_rec,
            "capability_evidence_reference": ev_ref,
        }


# ---------------------------------------------------------------------------
# Per-Profile Mutual Exclusion Registry
# ---------------------------------------------------------------------------

_PROFILE_EXECUTION_LOCKS: Dict[str, threading.RLock] = {}
_PROFILE_LOCKS_GUARD = threading.Lock()
_ACTIVE_PROFILE_OWNERS: Dict[str, Dict[str, Any]] = {}


def get_profile_execution_lock(profile_path: Union[str, Path]) -> threading.RLock:
    """Returns a dedicated re-entrant mutex for a canonical browser profile directory."""
    norm = str(Path(profile_path).resolve()).lower()
    with _PROFILE_LOCKS_GUARD:
        if norm not in _PROFILE_EXECUTION_LOCKS:
            _PROFILE_EXECUTION_LOCKS[norm] = threading.RLock()
        return _PROFILE_EXECUTION_LOCKS[norm]


def is_profile_in_use(profile_path: Union[str, Path]) -> bool:
    """Checks whether a browser profile directory is currently owned by an active worker or auth session."""
    norm = str(Path(profile_path).resolve()).lower()
    with _PROFILE_LOCKS_GUARD:
        if norm in _ACTIVE_PROFILE_OWNERS:
            return True

    # Also check if global router has an active account using this profile
    try:
        global _GLOBAL_ROUTER
        if _GLOBAL_ROUTER is not None:
            with _GLOBAL_ROUTER._condition:
                for acc in _GLOBAL_ROUTER.accounts:
                    if str(acc.profile_path.resolve()).lower() == norm and acc.runtime_state == AccountRuntimeState.IN_USE:
                        return True
    except Exception:
        pass

    return False


def register_profile_owner(profile_path: Union[str, Path], owner_id: str, tag: str = "worker") -> None:
    """Registers active browser ownership for a profile directory."""
    norm = str(Path(profile_path).resolve()).lower()
    with _PROFILE_LOCKS_GUARD:
        _ACTIVE_PROFILE_OWNERS[norm] = {
            "owner_id": owner_id,
            "tag": tag,
            "acquired_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }


def unregister_profile_owner(profile_path: Union[str, Path]) -> None:
    """Unregisters active browser ownership for a profile directory."""
    norm = str(Path(profile_path).resolve()).lower()
    with _PROFILE_LOCKS_GUARD:
        _ACTIVE_PROFILE_OWNERS.pop(norm, None)


def resolve_masked_account_identity(
    account_id: str,
    profile_path: Optional[Union[str, Path]] = None,
) -> Optional[str]:
    """
    Safely resolve a masked Google account identity (e.g. 'i***7@gmail.com') for diagnostics
    and run summaries without leaking raw email addresses.
    """
    acc_norm = str(account_id or "").strip().upper()
    raw_ident: Optional[str] = None
    try:
        cap = get_account_persisted_capability(acc_norm)
        if isinstance(cap, dict):
            raw_ident = cap.get("account_identity")
    except Exception:
        pass
    if not raw_ident and profile_path is not None:
        try:
            pref = Path(profile_path) / "Default" / "Preferences"
            if pref.exists():
                pdata = json.loads(pref.read_text(encoding="utf-8", errors="ignore"))
                ainfo = pdata.get("account_info", [])
                if isinstance(ainfo, list) and ainfo and isinstance(ainfo[0], dict):
                    raw_ident = ainfo[0].get("email")
        except Exception:
            pass
    if not raw_ident:
        try:
            _rel_ok, rel_recs, _ = _load_operator_release_metadata()
            rec = rel_recs.get(acc_norm) if isinstance(rel_recs, dict) else None
            if isinstance(rec, dict):
                raw_ident = rec.get("canonical_email_identity") or rec.get("account_identity")
        except Exception:
            pass
    if not raw_ident:
        return None
    m = re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", str(raw_ident))
    if not m:
        return None
    email_str = m.group(0)
    try:
        from modules.control_center.readiness_manager import mask_account_email
        return mask_account_email(email_str)
    except Exception:
        local, _, domain = email_str.partition("@")
        if len(local) <= 2:
            return f"{local[:1]}***@{domain}"
        return f"{local[:1]}***{local[-1:]}@{domain}"


def validate_worker_account_execution_boundary(
    account_id: Optional[str],
    browser_profile_dir: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str, Optional[str]]:
    """
    Final fail-closed validation executed immediately before browser/Playwright launch.
    Ensures:
    1. Neither account_id nor browser_profile_dir is quarantined on disk (cached READY state cannot override quarantine).
    2. Canonical profile directory naming (account_N) strictly binds to matching ACCOUNT_N identity.
    Returns (allowed, reason, masked_identity).
    """
    eff_acc = str(account_id or "ACCOUNT_1").strip().upper()
    if eff_acc.startswith("W") and eff_acc[1:].isdigit():
        eff_acc = f"ACCOUNT_{eff_acc[1:]}"
    elif eff_acc.isdigit():
        eff_acc = f"ACCOUNT_{eff_acc}"

    is_q_acc, q_reason_acc = is_account_quarantined(eff_acc)
    if is_q_acc:
        return (
            False,
            f"QUARANTINED_ACCOUNT_BLOCKED: Account '{eff_acc}' is quarantined at worker execution boundary ({q_reason_acc}).",
            resolve_masked_account_identity(eff_acc, browser_profile_dir),
        )

    if browser_profile_dir is not None:
        p_path = Path(browser_profile_dir)
        is_q_prof, q_reason_prof = is_account_quarantined(p_path)
        if is_q_prof:
            return (
                False,
                f"QUARANTINED_ACCOUNT_BLOCKED: Profile '{p_path.name}' is quarantined at worker execution boundary ({q_reason_prof}).",
                resolve_masked_account_identity(eff_acc, p_path),
            )
        m_prof = re.fullmatch(r"account_(\d+)", p_path.name.strip().lower())
        m_acc = re.fullmatch(r"ACCOUNT_(\d+)", eff_acc)
        if m_prof and m_acc and m_prof.group(1) != m_acc.group(1):
            return (
                False,
                f"ACCOUNT_PROFILE_MISMATCH: Account '{eff_acc}' cannot execute with mismatched profile '{p_path.name}'.",
                resolve_masked_account_identity(eff_acc, p_path),
            )

    return True, "Eligible at worker execution boundary", resolve_masked_account_identity(eff_acc, browser_profile_dir)


def check_profile_google_auth_cookies(profile_path: Path) -> Tuple[bool, str]:
    """
    Fast, non-locking inspection of the Chromium persistent user data directory.
    Checks Preferences for Google account identity and uses direct SQLite read
    with non-blocking snapshot copy fallback on Windows file locks.
    """
    if not profile_path.exists():
        return False, f"Profile directory does not exist: {profile_path}"

    # Step 1: Check Preferences for Google email
    pref_file = profile_path / "Default" / "Preferences"
    detected_email = None
    if pref_file.exists():
        try:
            p_data = json.loads(pref_file.read_text(encoding="utf-8", errors="ignore"))
            account_info = p_data.get("account_info", [])
            if isinstance(account_info, list) and len(account_info) > 0:
                acc = account_info[0]
                if isinstance(acc, dict):
                    detected_email = acc.get("email")
        except Exception:
            pass

    cookie_candidates = [
        profile_path / "Default" / "Network" / "Cookies",
        profile_path / "Default" / "Cookies",
        profile_path / "Network" / "Cookies",
        profile_path / "Cookies",
    ]
    found_cookie_db = None
    for candidate in cookie_candidates:
        try:
            if candidate.exists() and candidate.stat().st_size > 0:
                found_cookie_db = candidate
                break
        except (OSError, FileNotFoundError):
            continue

    if not found_cookie_db:
        if detected_email:
            return True, f"Google account detected in Preferences ({mask_account_email(detected_email)})"
        return False, f"No cookie database found in profile directory: {profile_path}"

    cur_webkit_time = int((time.time() + 11644473600) * 1000000)
    found_names = set()

    # Direct read attempt
    try:
        conn = sqlite3.connect(f"file:{found_cookie_db}?mode=ro&immutable=1", uri=True, timeout=0.5)
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT name, expires_utc 
            FROM cookies 
            WHERE host_key LIKE '%google.com' 
              AND name IN ('SID', '__Secure-1PSID', '__Secure-3PSID', 'SAPISID', 'SSID', 'HSID')
              AND (expires_utc == 0 OR expires_utc > ?)
            """,
            (cur_webkit_time,)
        )
        rows = cursor.fetchall()
        conn.close()
        found_names = {r[0] for r in rows}
    except Exception:
        # Fallback: safe snapshot copy to avoid Windows SQLite file lock collisions
        try:
            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            shutil.copyfile(found_cookie_db, tmp_path)
            conn = sqlite3.connect(f"file:{tmp_path}?mode=ro", uri=True, timeout=1.0)
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT name, expires_utc 
                FROM cookies 
                WHERE host_key LIKE '%google.com' 
                  AND name IN ('SID', '__Secure-1PSID', '__Secure-3PSID', 'SAPISID', 'SSID', 'HSID')
                  AND (expires_utc == 0 OR expires_utc > ?)
                """,
                (cur_webkit_time,)
            )
            rows = cursor.fetchall()
            conn.close()
            tmp_path.unlink(missing_ok=True)
            found_names = {r[0] for r in rows}
        except Exception as snap_exc:
            if detected_email:
                return True, f"Cookie access notice: {snap_exc} (Authenticated profile in Preferences: {mask_account_email(detected_email)})"
            return False, f"Cookie DB access error: {snap_exc}"

    required_subset = {'SID', '__Secure-1PSID', 'SAPISID'}
    if required_subset.issubset(found_names) or len(found_names) >= 3:
        return True, f"Found {len(found_names)} valid Google authentication cookies: {sorted(found_names)}"
    elif detected_email and len(found_names) > 0:
        return True, f"Found {len(found_names)} cookies with active profile: {mask_account_email(detected_email)}"
    else:
        return False, f"Google auth cookies missing/expired (found {len(found_names)}: {sorted(found_names)})"


class GeminiAccountConfig(BaseModel):
    """
    Configuration and runtime metadata for a single Gemini account generation slot.

    Maintains strict separation between:
    - canonical_account_identity: full verified email (internal binding only)
    - display_identity: masked email (UI and logging only)
    """
    account_id: str
    profile_path: Path
    slot: int = 1
    enabled: bool = True
    runtime_state: AccountRuntimeState = AccountRuntimeState.AVAILABLE
    health_state: AccountHealthState = AccountHealthState.AUTH_UNKNOWN
    auth_state: str = AccountAuthState.AUTH_CHECK_PENDING.value
    quarantine_state: str = AccountQuarantineState.NOT_QUARANTINED.value
    canonical_account_identity: Optional[str] = PydanticField(default=None, repr=False)
    display_identity: Optional[str] = None
    identity_ambiguous: bool = False
    account_identity: Optional[str] = PydanticField(default=None, repr=False)
    health_checked_at: Optional[str] = None
    capability_status: str = AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED.value
    capability_reason: Optional[str] = None
    capability_checked_at: Optional[str] = None
    live_capability_result: Optional[Any] = None
    quarantine_reason: Optional[str] = None
    consecutive_probe_failures: int = 0
    total_generations: int = 0
    last_used_at: Optional[str] = None
    last_error: Optional[str] = None

    def model_post_init(self, __context: Any) -> None:
        raw_canon = self.canonical_account_identity
        raw_compat = self.account_identity
        raw_disp = self.display_identity

        canon: Optional[str] = None
        disp: Optional[str] = mask_account_email(raw_disp) if raw_disp else None
        ambig = bool(self.identity_ambiguous)

        if raw_canon is not None:
            parsed, err = validate_canonical_identity(raw_canon, ambiguous_flag=ambig)
            if parsed:
                canon = parsed
                if not disp:
                    disp = mask_account_email(parsed)
            else:
                if is_masked_account_identity(raw_canon):
                    logger.warning(
                        f"[ACCOUNT_IDENTITY] Ignoring masked value in canonical_account_identity for {self.account_id}."
                    )
                    if not disp:
                        disp = str(raw_canon).strip()
                elif err and "ambiguous" in err:
                    ambig = True
        elif raw_compat is not None:
            if is_masked_account_identity(raw_compat):
                if not disp:
                    disp = str(raw_compat).strip()
            else:
                parsed, err = validate_canonical_identity(raw_compat, ambiguous_flag=ambig)
                if parsed:
                    canon = parsed
                    if not disp:
                        disp = mask_account_email(parsed)
                elif err and "ambiguous" in err:
                    ambig = True

        object.__setattr__(self, "identity_ambiguous", ambig)
        object.__setattr__(self, "canonical_account_identity", None if ambig else canon)
        object.__setattr__(self, "account_identity", None if ambig else canon)
        object.__setattr__(self, "display_identity", disp)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("canonical_account_identity", "account_identity"):
            if value is None:
                super().__setattr__("canonical_account_identity", None)
                super().__setattr__("account_identity", None)
                return
            if is_masked_account_identity(value):
                logger.warning(
                    f"[ACCOUNT_IDENTITY] Blocked attempt to overwrite canonical identity of {self.account_id} with masked display value."
                )
                super().__setattr__("display_identity", str(value).strip())
                return
            canon, err = validate_canonical_identity(str(value))
            if canon:
                super().__setattr__("identity_ambiguous", False)
                super().__setattr__("canonical_account_identity", canon)
                super().__setattr__("account_identity", canon)
                super().__setattr__("display_identity", mask_account_email(canon))
                return
            if err and "ambiguous" in err:
                logger.warning(
                    f"[ACCOUNT_IDENTITY] Ambiguous identity rejected for {self.account_id}; clearing canonical identity."
                )
                super().__setattr__("identity_ambiguous", True)
                super().__setattr__("canonical_account_identity", None)
                super().__setattr__("account_identity", None)
                return
            logger.warning(f"[ACCOUNT_IDENTITY] Invalid non-canonical identity ignored for {self.account_id}.")
            return
        if name == "display_identity":
            masked = mask_account_email(value) if value else None
            super().__setattr__("display_identity", masked)
            return
        super().__setattr__(name, value)

    def set_identity(
        self,
        *,
        canonical_identity: Optional[str] = None,
        display_identity: Optional[str] = None,
        ambiguous: Optional[bool] = None,
    ) -> None:
        """Explicitly update canonical (internal) and/or display (UI/logs) identity safely."""
        if ambiguous is True:
            object.__setattr__(self, "identity_ambiguous", True)
            object.__setattr__(self, "canonical_account_identity", None)
            object.__setattr__(self, "account_identity", None)
        elif ambiguous is False:
            object.__setattr__(self, "identity_ambiguous", False)

        if canonical_identity is not None:
            if is_masked_account_identity(canonical_identity):
                logger.warning(
                    f"[ACCOUNT_IDENTITY] Refused canonical identity update from masked email on {self.account_id}."
                )
                if not display_identity:
                    object.__setattr__(self, "display_identity", str(canonical_identity).strip())
            else:
                canon, err = validate_canonical_identity(canonical_identity, ambiguous_flag=(ambiguous is True))
                if canon:
                    object.__setattr__(self, "identity_ambiguous", False)
                    object.__setattr__(self, "canonical_account_identity", canon)
                    object.__setattr__(self, "account_identity", canon)
                    object.__setattr__(self, "display_identity", mask_account_email(display_identity or canon))
                    return
                if err and "ambiguous" in err:
                    object.__setattr__(self, "identity_ambiguous", True)
                    object.__setattr__(self, "canonical_account_identity", None)
                    object.__setattr__(self, "account_identity", None)

        if display_identity is not None:
            object.__setattr__(self, "display_identity", mask_account_email(display_identity) or None)

    def get_canonical_identity(self) -> Optional[str]:
        """Return validated unmasked canonical email for internal binding checks, else None."""
        if self.identity_ambiguous:
            return None
        cand = self.canonical_account_identity or self.account_identity
        canon, _ = validate_canonical_identity(cand)
        return canon

    def get_display_identity(self) -> Optional[str]:
        """Return masked display email safe for UI rendering and logs."""
        if self.display_identity:
            return mask_account_email(self.display_identity)
        canon = self.get_canonical_identity()
        return mask_account_email(canon) if canon else None

    def has_valid_canonical_identity(self) -> bool:
        return self.get_canonical_identity() is not None


GEMINI_RATE_LIMIT_COOLDOWN_SECONDS = 300.0
ACCOUNT_CLEANUP_ALLOWANCE_SECONDS = GEMINI_ACTIVE_GENERATION_GRACE_SECONDS + 60.0
DEFAULT_ACCOUNT_WAIT_SECONDS = max(300.0, GEMINI_GENERATION_TIMEOUT_SECONDS) + ACCOUNT_CLEANUP_ALLOWANCE_SECONDS


class GeminiAccountRouter:
    """
    Deterministic round-robin router managing 4 isolated Gemini browser profiles and slots
    with fast preflight health probing and dynamic quarantine failover.
    """

    def __init__(
        self,
        accounts: Optional[List[GeminiAccountConfig]] = None,
        max_slots: Optional[int] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._current_index = 0
        self._composer_reset_holds: Dict[str, Set[str]] = {}
        self._rate_limited_until: Dict[str, float] = {}

        if accounts is not None:
            self.accounts = accounts
            self.max_slots = len(accounts)
        elif max_slots is not None:
            self.max_slots = max_slots
            profiles = [ACCOUNT_1_PROFILE_DIR, ACCOUNT_2_PROFILE_DIR, ACCOUNT_3_PROFILE_DIR, ACCOUNT_4_PROFILE_DIR]
            default_slots = []
            for i in range(1, max_slots + 1):
                acc_num = ((i - 1) % 4) + 1
                acc_id = f"ACCOUNT_{acc_num}"
                prof = profiles[acc_num - 1]
                default_slots.append(
                    GeminiAccountConfig(
                        account_id=acc_id,
                        profile_path=prof,
                        slot=i,
                        enabled=True,
                    )
                )
            self.accounts = default_slots
        else:
            self.max_slots = 4
            self.accounts = [
                GeminiAccountConfig(
                    account_id="ACCOUNT_1",
                    profile_path=ACCOUNT_1_PROFILE_DIR,
                    slot=1,
                    enabled=True,
                ),
                GeminiAccountConfig(
                    account_id="ACCOUNT_2",
                    profile_path=ACCOUNT_2_PROFILE_DIR,
                    slot=2,
                    enabled=True,
                ),
                GeminiAccountConfig(
                    account_id="ACCOUNT_3",
                    profile_path=ACCOUNT_3_PROFILE_DIR,
                    slot=3,
                    enabled=True,
                ),
                GeminiAccountConfig(
                    account_id="ACCOUNT_4",
                    profile_path=ACCOUNT_4_PROFILE_DIR,
                    slot=4,
                    enabled=True,
                ),
            ]

        # Recover any incomplete interrupted release transactions fail-closed (NEVER auto-release on startup)
        recover_incomplete_release_transactions(source="router_startup")
        # Ensure profile directories exist and restore persistent quarantine / capability states
        quarantined_map = get_quarantined_accounts()
        persisted_caps = _load_persisted_capability_states()
        verified_releases, release_recs, _ = _load_operator_release_metadata()
        for acc in self.accounts:
            acc.profile_path.mkdir(parents=True, exist_ok=True)
            # Detect initial cookie auth and identity
            is_valid, _ = check_profile_google_auth_cookies(acc.profile_path)
            canon_em, is_ambig, _ = _read_chrome_profile_canonical_identity(acc.profile_path)
            if is_ambig:
                acc.set_identity(ambiguous=True)
            elif canon_em and not acc.get_canonical_identity():
                acc.set_identity(canonical_identity=canon_em)
            acc.auth_state = AccountAuthState.AUTHENTICATED.value if is_valid else AccountAuthState.LOGIN_REQUIRED.value

            # Restore negative capability exclusions ONLY when not superseded by a newer verified operator release
            cap_rec = persisted_caps.get(acc.account_id.upper())
            rel_rec = release_recs.get(acc.account_id.upper())
            if cap_rec and str(cap_rec.get("capability_status", "")).upper() in _INCAPABLE_CAPABILITY_STATUSES:
                if (
                    acc.account_id.upper() in verified_releases
                    and _is_stale_negative_overridden_by_release(cap_rec, rel_rec)
                ):
                    acc.capability_status = "UNCHECKED"
                    acc.capability_reason = "Prior capability failure superseded by verified operator release; live DOM check required."
                    acc.capability_checked_at = rel_rec.get("capability_checked_at") if isinstance(rel_rec, dict) else None
                    acc.live_capability_result = None
                else:
                    acc.capability_status = str(cap_rec["capability_status"]).upper()
                    acc.capability_reason = str(cap_rec.get("reason", ""))
                    acc.capability_checked_at = cap_rec.get("checked_at")
                    acc.live_capability_result = None

            is_q = False
            for q_id, q_info in quarantined_map.items():
                if q_id.lower() == acc.account_id.lower() or q_id.lower() in str(acc.profile_path).lower():
                    is_q = True
                    acc.quarantine_state = AccountQuarantineState.QUARANTINED.value
                    acc.health_state = (
                        AccountHealthState.CAPABILITY_UNAVAILABLE
                        if acc.capability_status in _INCAPABLE_CAPABILITY_STATUSES
                        else AccountHealthState.QUARANTINED
                    )
                    acc.quarantine_reason = q_info.get("reason", "Persistently quarantined")
                    acc.runtime_state = AccountRuntimeState.AVAILABLE
                    logger.warning(
                        f"[ACCOUNT_ROUTER] Restored persistent quarantine for {acc.account_id}: {acc.quarantine_reason} (auth_state={acc.auth_state})"
                    )
                    break
            if not is_q:
                if acc.capability_status in _INCAPABLE_CAPABILITY_STATUSES:
                    acc.quarantine_state = AccountQuarantineState.QUARANTINED.value
                    acc.health_state = AccountHealthState.CAPABILITY_UNAVAILABLE
                    acc.quarantine_reason = acc.capability_reason or f"CAPABILITY_INELIGIBLE [{acc.capability_status}]"
                else:
                    acc.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
                    acc.health_state = AccountHealthState.READY if is_valid else AccountHealthState.LOGIN_REQUIRED

    def probe_account_health(
        self,
        account: Union[str, GeminiAccountConfig],
        deep: bool = True,
        timeout_seconds: float = 12.0,
        force_live_probe: bool = False,
    ) -> Tuple[AccountHealthState, str]:
        """
        Live non-destructive preflight authentication probe.
        Fast path: SQLite cookie check with snapshot fallback.
        Deep path: probe_gemini_session_access live DOM check on Gemini Web.
        Maintains strict separation between authentication and quarantine states.
        """
        if isinstance(account, str):
            cfg = self.get_account(account)
            if not cfg:
                return AccountHealthState.LOGIN_REQUIRED, f"Unknown account ID: {account}"
            account = cfg

        t0 = time.monotonic()

        # If profile is actively in use by a generation worker or interactive auth session, defer probe
        if is_profile_in_use(account.profile_path) or account.runtime_state == AccountRuntimeState.IN_USE:
            state = AccountHealthState.READY if account.health_state == AccountHealthState.READY else AccountHealthState.PROFILE_LOCKED
            reason = "Profile currently active in generation worker or auth session"
            account.health_state = state
            account.health_checked_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            return state, reason

        # Fast path: If recently verified healthy within 15 seconds, avoid redundant SQLite cookie reads
        if not force_live_probe and not deep and account.health_state == AccountHealthState.READY and account.health_checked_at:
            try:
                last_dt = datetime.datetime.fromisoformat(account.health_checked_at)
                age = (datetime.datetime.now(datetime.timezone.utc) - last_dt).total_seconds()
                if age < 15.0:
                    return account.health_state, "Google auth cookies verified (cached)"
            except Exception:
                pass

        # 1. Independent authentication check: SQLite cookies + Preferences canonical identity
        is_cookie_valid, cookie_reason = check_profile_google_auth_cookies(account.profile_path)
        canon_em, is_ambig, _ = _read_chrome_profile_canonical_identity(account.profile_path)
        if is_ambig:
            account.set_identity(ambiguous=True)
        elif canon_em:
            account.set_identity(canonical_identity=canon_em)

        if is_cookie_valid:
            account.auth_state = AccountAuthState.AUTHENTICATED.value
        else:
            account.auth_state = AccountAuthState.LOGIN_REQUIRED.value

        # 2. Independent quarantine check: check persistent quarantine on disk
        is_quarantined_disk, disk_q_reason = is_account_quarantined(account.account_id)
        if not is_quarantined_disk and account.profile_path:
            is_quarantined_disk, disk_q_reason = is_account_quarantined(account.profile_path)

        is_quarantined = is_quarantined_disk
        effective_q_reason = disk_q_reason or "Mandatory operator quarantine active"

        if is_quarantined:
            account.quarantine_state = AccountQuarantineState.QUARANTINED.value
            account.health_state = AccountHealthState.QUARANTINED
            account.quarantine_reason = effective_q_reason
            account.health_checked_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            dt_ms = (time.monotonic() - t0) * 1000.0

            if is_cookie_valid:
                disp = account.get_display_identity() or "valid session"
                reason = f"Authenticated ({disp}) — Quarantined: {effective_q_reason}"
            else:
                reason = f"Login required — Quarantined: {effective_q_reason}"

            logger.info(
                f"\n[ACCOUNT_HEALTH][PROBE]\naccount={account.account_id}\nprofile={account.profile_path}\nstate={account.health_state.value}\nauth_state={account.auth_state}\nquarantine_state={account.quarantine_state}\nreason={reason}\nduration_ms={dt_ms:.2f}"
            )
            return account.health_state, reason

        # 3. Not quarantined: authoritatively clear quarantine reason and state
        account.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
        account.quarantine_reason = None
        if not is_cookie_valid:
            state = AccountHealthState.LOGIN_REQUIRED
            reason = f"Google auth cookies missing/expired: {cookie_reason}"
        elif not deep and not force_live_probe:
            state = AccountHealthState.READY
            reason = f"Google auth cookies verified: {cookie_reason}"
        else:
            try:
                from modules.setup.validator import probe_gemini_session_access, AuthStatus
                status, detail, safe_identity = probe_gemini_session_access(
                    account.profile_path, timeout_seconds=timeout_seconds
                )
                if safe_identity:
                    # Live UI probe returns a masked identity: store ONLY in display_identity, never overwrite canonical
                    account.set_identity(display_identity=safe_identity)
                if status == AuthStatus.AUTHENTICATED:
                    state = AccountHealthState.READY
                    reason = f"Live session verified ({safe_identity or detail})"
                    account.consecutive_probe_failures = 0
                    account.auth_state = AccountAuthState.AUTHENTICATED.value
                elif status in (AuthStatus.LOGIN_REQUIRED, AuthStatus.REAUTHENTICATION_REQUIRED):
                    state = AccountHealthState.LOGIN_REQUIRED
                    reason = f"Live session requires login: {detail}"
                    account.consecutive_probe_failures += 1
                    account.auth_state = AccountAuthState.LOGIN_REQUIRED.value
                else:
                    # Transient error (timeout, network glitch) - do NOT treat as confirmed sign-out!
                    state = AccountHealthState.PROBE_TIMEOUT
                    reason = f"Transient verification timeout: {detail}"
            except Exception as exc:
                state = AccountHealthState.PROBE_TIMEOUT
                reason = f"Live probe transient exception: {exc}"

        dt_ms = (time.monotonic() - t0) * 1000.0
        # Preserve persisted/observed capability exclusion: cookies or /app session never override NEON_HIGH_UNAVAILABLE
        persisted_cap = get_account_persisted_capability(account.account_id)
        cap_st_now = str(
            (persisted_cap or {}).get("capability_status")
            or getattr(account, "capability_status", "")
            or ""
        ).upper()
        if state == AccountHealthState.READY and cap_st_now in _INCAPABLE_CAPABILITY_STATUSES:
            state = AccountHealthState.CAPABILITY_UNAVAILABLE
            account.capability_status = cap_st_now
            account.quarantine_state = AccountQuarantineState.QUARANTINED.value
            reason = f"CAPABILITY_INELIGIBLE [{cap_st_now}]: {account.capability_reason or (persisted_cap or {}).get('reason', reason)}"
        account.health_state = state
        account.health_checked_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if state == AccountHealthState.LOGIN_REQUIRED:
            account.auth_state = AccountAuthState.LOGIN_REQUIRED.value
            account.last_error = reason
        elif state == AccountHealthState.READY:
            account.auth_state = AccountAuthState.AUTHENTICATED.value
            account.consecutive_probe_failures = 0
            # Fail-closed: Quarantine remains until explicit operator unquarantine action

        logger.info(
            f"\n[ACCOUNT_HEALTH][PROBE]\naccount={account.account_id}\nprofile={account.profile_path}\nstate={state.value}\nauth_state={account.auth_state}\nreason={reason}\nduration_ms={dt_ms:.2f}"
        )
        return state, reason

    def probe_all_accounts(self, deep: bool = False) -> Dict[str, AccountHealthState]:
        """Probe all configured accounts and return their health states."""
        with self._condition:
            results = {}
            for acc in self.accounts:
                if acc.enabled:
                    state, _ = self.probe_account_health(acc, deep=deep)
                    results[acc.account_id] = state
            return results

    def probe_account_capability(
        self,
        account: Union[str, GeminiAccountConfig],
        *,
        html_snapshot: Optional[str] = None,
        telemetry: Optional[Dict[str, Any]] = None,
        url: str = "",
        cookie_only: bool = False,
        is_historical_snapshot: bool = False,
        snapshot_timestamp: Optional[str] = None,
        max_snapshot_age_seconds: Optional[float] = None,
        source_type: Optional[str] = None,
        is_live: Optional[bool] = None,
        is_offline_fixture: bool = False,
        expected_account_identity: Optional[str] = None,
        expected_identity_ambiguous: Optional[bool] = None,
        require_live_evidence: bool = False,
        require_thinking_high_selected: bool = False,
        require_thinking_high_available: bool = True,
        require_neon_selected: bool = False,
        require_attachment_ready: bool = False,
        prior_mode_evidence: Optional[Any] = None,
    ) -> AccountCapabilityResult:
        """
        Capability preflight evaluator for a Gemini account.
        Evaluates authenticated Gemini Images access, mode-picker controls, 4 Neon,
        and Thinking Level High without launching a browser or
        inferring entitlement from cookies or historical snapshots.
        When `require_live_evidence=True`, rejects offline fixtures, stale snapshots,
        missing/ambiguous/masked canonical identity, and cross-account evidence fail-closed.
        """
        if isinstance(account, str):
            cfg = self.get_account(account)
            acc_id = cfg.account_id if cfg else account
        else:
            cfg = account
            acc_id = account.account_id

        eff_expected_id = expected_account_identity if expected_account_identity is not None else (cfg.get_canonical_identity() if cfg else None)
        eff_ambig = bool(expected_identity_ambiguous if expected_identity_ambiguous is not None else (getattr(cfg, "identity_ambiguous", False) if cfg else False))
        cap_res = evaluate_gemini_images_capability(
            account_id=acc_id,
            html_snapshot=html_snapshot,
            telemetry=telemetry,
            url=url,
            cookie_only=cookie_only,
            is_historical_snapshot=is_historical_snapshot,
            snapshot_timestamp=snapshot_timestamp,
            max_snapshot_age_seconds=max_snapshot_age_seconds,
            source_type=source_type,
            is_live=is_live,
            is_offline_fixture=is_offline_fixture,
            expected_account_identity=eff_expected_id,
            expected_identity_ambiguous=eff_ambig,
            require_live_evidence=require_live_evidence,
            require_thinking_high_selected=require_thinking_high_selected,
            require_thinking_high_available=require_thinking_high_available,
            require_neon_selected=require_neon_selected,
            require_attachment_ready=require_attachment_ready,
            prior_mode_evidence=prior_mode_evidence,
        )
        if cfg is not None:
            cfg.capability_status = cap_res.status.value
            cfg.capability_reason = cap_res.reason
            cfg.capability_checked_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if not cap_res.is_ready:
                cfg.last_error = cap_res.reason
        return cap_res

    def set_account_identity(
        self,
        account_id: str,
        *,
        canonical_identity: Optional[str] = None,
        display_identity: Optional[str] = None,
        ambiguous: Optional[bool] = None,
    ) -> bool:
        """Safely set canonical (internal) and/or display (UI/logs) identity on a registered account."""
        with self._condition:
            cfg = self.get_account(account_id)
            if not cfg:
                return False
            cfg.set_identity(
                canonical_identity=canonical_identity,
                display_identity=display_identity,
                ambiguous=ambiguous,
            )
            return True

    def validate_account_capability_evidence(
        self,
        account: Union[str, GeminiAccountConfig],
        evidence: Optional[Any] = None,
        *,
        require_live_evidence: bool = False,
        max_age_seconds: float = DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        require_thinking_high_selected: bool = False,
        require_thinking_high_available: bool = True,
        require_neon_selected: bool = False,
        require_attachment_ready: bool = False,
        prior_mode_evidence: Optional[Any] = None,
        expected_browser_profile: Optional[str] = None,
        current_browser_profile: Optional[str] = None,
        expected_session_id: Optional[str] = None,
        current_session_id: Optional[str] = None,
        expected_run_id: Optional[str] = None,
        current_run_id: Optional[str] = None,
    ) -> AccountCapabilityResult:
        """
        Validates explicit or router-registered capability evidence against the exact
        selected account, enforcing provenance, freshness, authentication, and canonical identity.
        """
        if isinstance(account, str):
            cfg = self.get_account(account)
            acc_id = cfg.account_id if cfg else account
        else:
            cfg = account
            acc_id = account.account_id

        expected_identity = cfg.get_canonical_identity() if cfg is not None else None
        expected_ambiguous = bool(getattr(cfg, "identity_ambiguous", False)) if cfg is not None else False
        norm_acc = _normalize_account_id(acc_id)

        # Unwrap per-account evidence map if caller supplied {account_id: evidence}
        resolved_ev = evidence
        if isinstance(resolved_ev, dict) and any(
            _normalize_account_id(k) in ("ACCOUNT_1", "ACCOUNT_2", "ACCOUNT_3", "ACCOUNT_4")
            for k in resolved_ev.keys()
        ):
            matched_val = None
            for k, v in resolved_ev.items():
                if _normalize_account_id(k) == norm_acc:
                    matched_val = v
                    break
            resolved_ev = matched_val

        # Fall back only to explicit live capability result registered on this exact account config
        if resolved_ev is None and cfg is not None and cfg.live_capability_result is not None:
            resolved_ev = cfg.live_capability_result

        if resolved_ev is None:
            return self.probe_account_capability(
                cfg or acc_id,
                require_live_evidence=require_live_evidence,
                max_snapshot_age_seconds=max_age_seconds,
                expected_account_identity=expected_identity,
                expected_identity_ambiguous=expected_ambiguous,
                require_thinking_high_selected=require_thinking_high_selected,
                require_thinking_high_available=require_thinking_high_available,
                require_neon_selected=require_neon_selected,
                require_attachment_ready=require_attachment_ready,
                prior_mode_evidence=prior_mode_evidence,
            )

        if isinstance(resolved_ev, AccountCapabilityResult):
            ev_acc = _normalize_account_id(resolved_ev.account_id)
            if not ev_acc or ev_acc == "UNKNOWN" or ev_acc != norm_acc:
                return AccountCapabilityResult(
                    account_id=acc_id,
                    status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                    is_ready=False,
                    authenticated=False,
                    images_ui_available=False,
                    mode_picker_available=False,
                    neon_available=False,
                    thinking_high_available=False,
                    reason=(
                        f"ACCOUNT_CAPABILITY_UNCONFIRMED: Capability evidence belongs to account "
                        f"'{resolved_ev.account_id}' rather than selected account '{acc_id}'."
                    ),
                    evidence=dict(resolved_ev.evidence or {}),
                    checked_at=resolved_ev.checked_at,
                    source_type=resolved_ev.source_type,
                    is_live=False,
                    account_identity=resolved_ev.account_identity,
                )

            ev_meta = dict(resolved_ev.evidence or {})
            if ev_meta.get("cookie_only") or resolved_ev.source_type == CapabilityEvidenceSource.COOKIE_ONLY.value:
                return AccountCapabilityResult(
                    account_id=acc_id,
                    status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                    is_ready=False,
                    authenticated=resolved_ev.authenticated,
                    images_ui_available=False,
                    mode_picker_available=False,
                    neon_available=False,
                    thinking_high_available=False,
                    reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Cookie-only capability evidence is prohibited.",
                    evidence=ev_meta,
                    checked_at=resolved_ev.checked_at,
                    source_type=CapabilityEvidenceSource.COOKIE_ONLY.value,
                    is_live=False,
                    account_identity=resolved_ev.account_identity,
                )

            if ev_meta.get("is_historical_snapshot") or ev_meta.get("is_historical") or resolved_ev.source_type == CapabilityEvidenceSource.HISTORICAL_SNAPSHOT.value:
                return AccountCapabilityResult(
                    account_id=acc_id,
                    status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                    is_ready=False,
                    authenticated=False,
                    images_ui_available=False,
                    mode_picker_available=False,
                    neon_available=False,
                    thinking_high_available=False,
                    reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Historical capability evidence is prohibited.",
                    evidence=ev_meta,
                    checked_at=resolved_ev.checked_at,
                    source_type=CapabilityEvidenceSource.HISTORICAL_SNAPSHOT.value,
                    is_live=False,
                    account_identity=resolved_ev.account_identity,
                )

            if require_live_evidence:
                if (
                    ev_meta.get("is_offline_fixture")
                    or ev_meta.get("is_fixture")
                    or not resolved_ev.is_live
                    or resolved_ev.source_type != CapabilityEvidenceSource.LIVE_GEMINI_IMAGES_DOM.value
                ):
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                        is_ready=False,
                        authenticated=False,
                        images_ui_available=False,
                        mode_picker_available=False,
                        neon_available=False,
                        thinking_high_available=False,
                        reason=(
                            f"ACCOUNT_CAPABILITY_UNCONFIRMED: Offline fixture or non-live capability result "
                            f"(source_type={resolved_ev.source_type}, is_live={resolved_ev.is_live}) cannot authorize live execution."
                        ),
                        evidence=ev_meta,
                        checked_at=resolved_ev.checked_at,
                        source_type=resolved_ev.source_type,
                        is_live=False,
                        account_identity=resolved_ev.account_identity,
                    )

                ts_val = resolved_ev.checked_at or ev_meta.get("snapshot_timestamp") or ev_meta.get("checked_at")
                if not ts_val:
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                        is_ready=False,
                        authenticated=False,
                        images_ui_available=False,
                        mode_picker_available=False,
                        neon_available=False,
                        thinking_high_available=False,
                        reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Live capability result is missing capture timestamp.",
                        evidence=ev_meta,
                        source_type=resolved_ev.source_type,
                        is_live=False,
                        account_identity=resolved_ev.account_identity,
                    )
                try:
                    snap_dt = datetime.datetime.fromisoformat(str(ts_val).replace("Z", "+00:00"))
                    if snap_dt.tzinfo is None:
                        snap_dt = snap_dt.replace(tzinfo=datetime.timezone.utc)
                    age_sec = (datetime.datetime.now(datetime.timezone.utc) - snap_dt).total_seconds()
                    if age_sec > float(max_age_seconds) or age_sec < -60.0:
                        return AccountCapabilityResult(
                            account_id=acc_id,
                            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                            is_ready=False,
                            authenticated=False,
                            images_ui_available=False,
                            mode_picker_available=False,
                            neon_available=False,
                            thinking_high_available=False,
                            reason=(
                                f"ACCOUNT_CAPABILITY_UNCONFIRMED: Live capability evidence expired "
                                f"(age={age_sec:.0f}s > max={max_age_seconds:.0f}s)."
                            ),
                            evidence=ev_meta,
                            checked_at=str(ts_val),
                            source_type=resolved_ev.source_type,
                            is_live=False,
                            account_identity=resolved_ev.account_identity,
                        )
                except Exception:
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                        is_ready=False,
                        authenticated=False,
                        images_ui_available=False,
                        mode_picker_available=False,
                        neon_available=False,
                        thinking_high_available=False,
                        reason="ACCOUNT_CAPABILITY_UNCONFIRMED: Live capability result has invalid timestamp format.",
                        evidence=ev_meta,
                        checked_at=str(ts_val),
                        source_type=resolved_ev.source_type,
                        is_live=False,
                        account_identity=resolved_ev.account_identity,
                    )

            ev_meta_ident = str(ev_meta.get("account_identity") or "").strip()
            ev_ident = resolved_ev.account_identity or ev_meta_ident
            if resolved_ev.account_identity and ev_meta_ident:
                ev_top_em = _extract_email_from_identity(resolved_ev.account_identity)
                ev_meta_em = _extract_email_from_identity(ev_meta_ident)
                if (
                    is_masked_account_identity(ev_meta_ident)
                    or not ev_meta_em
                    or (ev_top_em and ev_meta_em != ev_top_em)
                ):
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                        is_ready=False,
                        authenticated=False,
                        images_ui_available=False,
                        mode_picker_available=False,
                        neon_available=False,
                        thinking_high_available=False,
                        reason=(
                            f"ACCOUNT_CAPABILITY_UNCONFIRMED: Capability evidence metadata identity conflicts "
                            f"with top-level capability identity on selected account '{acc_id}'."
                        ),
                        evidence=ev_meta,
                        checked_at=resolved_ev.checked_at,
                        source_type=resolved_ev.source_type,
                        is_live=False,
                        account_identity=resolved_ev.account_identity,
                    )
            auth_failed = bool(
                resolved_ev.status == AccountCapabilityStatus.AUTHENTICATION_FAILURE
                or resolved_ev.authenticated is False
                or ev_meta.get("is_accounts_url")
                or ev_meta.get("sign_in_visible")
                or ev_meta.get("is_insecure")
            )
            ident_err = _check_capability_identity_binding(
                acc_id=acc_id,
                expected_identity=expected_identity,
                expected_ambiguous=expected_ambiguous,
                ev_identity=ev_ident,
                evidence_dict=ev_meta,
                checked_at=resolved_ev.checked_at,
                source_type=resolved_ev.source_type,
                is_live=resolved_ev.is_live,
                require_live_evidence=require_live_evidence,
                auth_explicitly_failed=auth_failed,
                ev_status_is_ready=(resolved_ev.status == AccountCapabilityStatus.READY),
            )
            if ident_err is not None:
                return ident_err

            eff_cur_prof = current_browser_profile or (str(cfg.profile_path) if cfg is not None and getattr(cfg, "profile_path", None) else None)
            bind_err = _check_session_profile_run_binding(
                ev_meta,
                expected_profile=expected_browser_profile,
                current_profile=eff_cur_prof,
                expected_session_id=expected_session_id,
                current_session_id=current_session_id,
                expected_run_id=expected_run_id,
                current_run_id=current_run_id,
                label=f"Account {acc_id} capability evidence",
            )
            if bind_err:
                return AccountCapabilityResult(
                    account_id=acc_id,
                    status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                    is_ready=False,
                    authenticated=False,
                    images_ui_available=False,
                    mode_picker_available=False,
                    neon_available=False,
                    thinking_high_available=False,
                    reason=f"ACCOUNT_CAPABILITY_UNCONFIRMED: {bind_err}",
                    evidence=ev_meta,
                    checked_at=resolved_ev.checked_at,
                    source_type=resolved_ev.source_type,
                    is_live=False,
                    account_identity=resolved_ev.account_identity,
                )

            menu_sub = ev_meta.get("accessible_menu_verification") if isinstance(ev_meta.get("accessible_menu_verification"), dict) else {}
            eff_hsel = ev_meta.get("thinking_high_selected")
            if eff_hsel is None and menu_sub:
                eff_hsel = menu_sub.get("thinking_high_selected")
            ev_meta.setdefault("thinking_high_selected", eff_hsel)
            ev_meta.setdefault(
                "thinking_high_status",
                _classify_thinking_high_status(
                    True if resolved_ev.thinking_high_available else ev_meta.get("thinking_high_available"),
                    eff_hsel,
                ),
            )

            if resolved_ev.status != AccountCapabilityStatus.READY or not resolved_ev.is_ready:
                if cfg is not None:
                    cfg.capability_status = resolved_ev.status.value
                    cfg.capability_reason = resolved_ev.reason
                    cfg.capability_checked_at = resolved_ev.checked_at or datetime.datetime.now(datetime.timezone.utc).isoformat()
                return resolved_ev

            has_dom_attach_probe = any(
                k in ev_meta for k in ("attachment_ready", "upload_visible", "has_upload_and_tools", "url")
            )
            has_dom_neon_probe = any(
                k in ev_meta for k in ("neon_selected", "mode_button_text", "mode_button_aria", "url")
            )

            if ev_meta.get("composer_ready") is False:
                return AccountCapabilityResult(
                    account_id=acc_id,
                    status=AccountCapabilityStatus.GEMINI_UI_UNAVAILABLE,
                    is_ready=False,
                    authenticated=bool(resolved_ev.authenticated),
                    images_ui_available=False,
                    mode_picker_available=bool(resolved_ev.mode_picker_available),
                    neon_available=bool(resolved_ev.neon_available),
                    thinking_high_available=bool(resolved_ev.thinking_high_available),
                    reason="GEMINI_UI_UNAVAILABLE: Gemini Images composer is not confirmed ready.",
                    evidence=ev_meta,
                    checked_at=resolved_ev.checked_at,
                    source_type=resolved_ev.source_type,
                    is_live=resolved_ev.is_live,
                    account_identity=resolved_ev.account_identity,
                )

            if require_attachment_ready:
                att_ok = ev_meta.get("attachment_ready")
                if att_ok is None:
                    att_ok = ev_meta.get("upload_visible")
                if att_ok is None and "has_upload_and_tools" in ev_meta:
                    att_ok = bool(ev_meta.get("has_upload_and_tools"))
                if att_ok is False or (has_dom_attach_probe and att_ok is not True):
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.GEMINI_UI_UNAVAILABLE,
                        is_ready=False,
                        authenticated=bool(resolved_ev.authenticated),
                        images_ui_available=bool(resolved_ev.images_ui_available),
                        mode_picker_available=bool(resolved_ev.mode_picker_available),
                        neon_available=bool(resolved_ev.neon_available),
                        thinking_high_available=bool(resolved_ev.thinking_high_available),
                        reason="GEMINI_UI_UNAVAILABLE: Attachment/upload controls must be confirmed ready.",
                        evidence=ev_meta,
                        checked_at=resolved_ev.checked_at,
                        source_type=resolved_ev.source_type,
                        is_live=resolved_ev.is_live,
                        account_identity=resolved_ev.account_identity,
                    )

            if require_neon_selected:
                eff_nsel = ev_meta.get("neon_selected")
                if eff_nsel is None and menu_sub:
                    eff_nsel = menu_sub.get("neon_selected")
                if eff_nsel is False or (has_dom_neon_probe and eff_nsel is not True):
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                        is_ready=False,
                        authenticated=bool(resolved_ev.authenticated),
                        images_ui_available=bool(resolved_ev.images_ui_available),
                        mode_picker_available=bool(resolved_ev.mode_picker_available),
                        neon_available=bool(resolved_ev.neon_available),
                        thinking_high_available=bool(resolved_ev.thinking_high_available),
                        reason=(
                            "ACCOUNT_CAPABILITY_UNCONFIRMED: 4 Neon selection state must be confirmed selected "
                            f"(neon_selected={eff_nsel!r})."
                        ),
                        evidence=ev_meta,
                        checked_at=resolved_ev.checked_at,
                        source_type=resolved_ev.source_type,
                        is_live=resolved_ev.is_live,
                        account_identity=resolved_ev.account_identity,
                    )

            if require_thinking_high_available:
                eff_havail = bool(resolved_ev.thinking_high_available or ev_meta.get("thinking_high_available") is True)
                if not eff_havail:
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.NEON_HIGH_UNAVAILABLE,
                        is_ready=False,
                        authenticated=bool(resolved_ev.authenticated),
                        images_ui_available=bool(resolved_ev.images_ui_available),
                        mode_picker_available=bool(resolved_ev.mode_picker_available),
                        neon_available=bool(resolved_ev.neon_available),
                        thinking_high_available=False,
                        reason="NEON_HIGH_UNAVAILABLE: Thinking Level High must be available.",
                        evidence=ev_meta,
                        checked_at=resolved_ev.checked_at,
                        source_type=resolved_ev.source_type,
                        is_live=resolved_ev.is_live,
                        account_identity=resolved_ev.account_identity,
                    )

            if require_thinking_high_selected:
                if eff_hsel is not True:
                    return AccountCapabilityResult(
                        account_id=acc_id,
                        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                        is_ready=False,
                        authenticated=bool(resolved_ev.authenticated),
                        images_ui_available=bool(resolved_ev.images_ui_available),
                        mode_picker_available=bool(resolved_ev.mode_picker_available),
                        neon_available=bool(resolved_ev.neon_available),
                        thinking_high_available=bool(resolved_ev.thinking_high_available),
                        reason=(
                            "ACCOUNT_CAPABILITY_UNCONFIRMED: Thinking Level High must be confirmed selected "
                            f"(thinking_high_selected={eff_hsel!r})."
                        ),
                        evidence=ev_meta,
                        checked_at=resolved_ev.checked_at,
                        source_type=resolved_ev.source_type,
                        is_live=resolved_ev.is_live,
                        account_identity=resolved_ev.account_identity,
                    )

            if cfg is not None:
                cfg.capability_status = resolved_ev.status.value
                cfg.capability_reason = resolved_ev.reason
                cfg.capability_checked_at = resolved_ev.checked_at or datetime.datetime.now(datetime.timezone.utc).isoformat()
            return resolved_ev

        if isinstance(resolved_ev, dict):
            return self.probe_account_capability(
                cfg or acc_id,
                telemetry=resolved_ev,
                max_snapshot_age_seconds=max_age_seconds if require_live_evidence else resolved_ev.get("max_snapshot_age_seconds"),
                expected_account_identity=expected_identity,
                expected_identity_ambiguous=expected_ambiguous,
                require_live_evidence=require_live_evidence,
                require_thinking_high_selected=require_thinking_high_selected,
                require_thinking_high_available=require_thinking_high_available,
                require_neon_selected=require_neon_selected,
                require_attachment_ready=require_attachment_ready,
                prior_mode_evidence=prior_mode_evidence,
            )

        if isinstance(resolved_ev, str):
            return self.probe_account_capability(
                cfg or acc_id,
                html_snapshot=resolved_ev,
                max_snapshot_age_seconds=max_age_seconds if require_live_evidence else None,
                expected_account_identity=expected_identity,
                expected_identity_ambiguous=expected_ambiguous,
                require_live_evidence=require_live_evidence,
                require_thinking_high_selected=require_thinking_high_selected,
                require_thinking_high_available=require_thinking_high_available,
                require_neon_selected=require_neon_selected,
                require_attachment_ready=require_attachment_ready,
                prior_mode_evidence=prior_mode_evidence,
            )

        return AccountCapabilityResult(
            account_id=acc_id,
            status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
            is_ready=False,
            authenticated=False,
            images_ui_available=False,
            mode_picker_available=False,
            neon_available=False,
            thinking_high_available=False,
            reason=f"ACCOUNT_CAPABILITY_UNCONFIRMED: Unsupported capability evidence type '{type(resolved_ev).__name__}'.",
            evidence={},
        )

    def record_live_capability(
        self,
        account: Union[str, GeminiAccountConfig],
        capability_result: AccountCapabilityResult,
        *,
        max_age_seconds: float = DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        require_thinking_high_selected: bool = False,
        require_thinking_high_available: bool = True,
        require_neon_selected: bool = False,
        require_attachment_ready: bool = False,
        prior_mode_evidence: Optional[Any] = None,
        expected_browser_profile: Optional[str] = None,
        current_browser_profile: Optional[str] = None,
        expected_session_id: Optional[str] = None,
        current_session_id: Optional[str] = None,
        expected_run_id: Optional[str] = None,
        current_run_id: Optional[str] = None,
    ) -> AccountCapabilityResult:
        """
        Registers a live, account-bound Gemini Images capability result on the router.
        Rejects non-live, fixture, cookie-only, stale, or mismatched-account results.
        Immediately marks incapable accounts (NEON_HIGH_UNAVAILABLE, GEMINI_UI_UNAVAILABLE,
        AUTHENTICATION_FAILURE) ineligible and revokes stale operator releases so they
        cannot remain available for generation.
        """
        cfg = self.get_account(account) if isinstance(account, str) else account
        if cfg is None:
            raise ValueError(f"Unknown Gemini account '{account}' cannot record capability result.")
        validated = self.validate_account_capability_evidence(
            cfg,
            capability_result,
            require_live_evidence=True,
            max_age_seconds=max_age_seconds,
            require_thinking_high_selected=require_thinking_high_selected,
            require_thinking_high_available=require_thinking_high_available,
            require_neon_selected=require_neon_selected,
            require_attachment_ready=require_attachment_ready,
            prior_mode_evidence=prior_mode_evidence,
            expected_browser_profile=expected_browser_profile,
            current_browser_profile=current_browser_profile,
            expected_session_id=expected_session_id,
            current_session_id=current_session_id,
            expected_run_id=expected_run_id,
            current_run_id=current_run_id,
        )
        with self._condition:
            cfg.capability_status = validated.status.value
            cfg.capability_reason = validated.reason
            cfg.capability_checked_at = validated.checked_at or datetime.datetime.now(datetime.timezone.utc).isoformat()
            if validated.is_live and validated.status == AccountCapabilityStatus.READY:
                cfg.live_capability_result = validated
                _save_persisted_capability_state(cfg.account_id, validated)
                is_q_still, _ = is_account_quarantined(cfg.account_id)
                if cfg.health_state == AccountHealthState.CAPABILITY_UNAVAILABLE and not is_q_still:
                    cfg.health_state = AccountHealthState.READY
                    cfg.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
                    cfg.quarantine_reason = None
            else:
                cfg.live_capability_result = None
                cfg.last_error = validated.reason
                # Fail-closed exclusion when live DOM proved incapability or auth loss.
                # IMPORTANT: ACCOUNT_CAPABILITY_UNCONFIRMED is an inspection/confirmation failure (still
                # ineligible under fail-closed gate), NEVER auto-quarantined as CAPABILITY_INELIGIBLE.
                if validated.is_live and validated.status == AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED:
                    _save_persisted_capability_state(cfg.account_id, validated)
                    logger.warning(
                        f"[ACCOUNT_ROUTER][CAPABILITY_UNCONFIRMED] Account {cfg.account_id} marked unconfirmed "
                        f"(not quarantined): {validated.reason}"
                    )
                elif validated.status.value in _INCAPABLE_CAPABILITY_STATUSES and validated.is_live:
                    _save_persisted_capability_state(cfg.account_id, validated)
                    _revoke_operator_release(cfg.account_id)
                    if validated.status == AccountCapabilityStatus.AUTHENTICATION_FAILURE:
                        cfg.health_state = AccountHealthState.LOGIN_REQUIRED
                        cfg.auth_state = AccountAuthState.LOGIN_REQUIRED.value
                    else:
                        cfg.health_state = AccountHealthState.CAPABILITY_UNAVAILABLE
                        cfg.quarantine_state = AccountQuarantineState.QUARANTINED.value
                        cfg.quarantine_reason = f"CAPABILITY_INELIGIBLE [{validated.status.value}]: {validated.reason}"
                        save_account_quarantine(
                            cfg.account_id,
                            cfg.quarantine_reason,
                            cfg.profile_path,
                        )
                    logger.warning(
                        f"[ACCOUNT_ROUTER][CAPABILITY_INELIGIBLE] Account {cfg.account_id} marked ineligible "
                        f"[{validated.status.value}]: {validated.reason}"
                    )
        return validated

    def mark_account_unhealthy(
        self,
        account_id: Union[str, GeminiAccountConfig, Path],
        reason: str,
        health_state: AccountHealthState = AccountHealthState.AUTH_REQUIRED,
    ) -> None:
        """
        Quarantine an account immediately upon discovering an authentication failure or
        persistent error during runtime. Automatically excludes it from further dispatch
        and persists the quarantine record to disk.
        """
        target_str = (account_id.account_id if isinstance(account_id, GeminiAccountConfig) else str(account_id)).lower().strip()
        with self._condition:
            matched_any = False
            for acc in self.accounts:
                acc_norm = acc.account_id.lower()
                prof_norm = str(acc.profile_path).lower()
                if (
                    acc_norm == target_str
                    or target_str in acc_norm
                    or acc_norm in target_str
                    or prof_norm == target_str
                    or target_str in prof_norm
                    or prof_norm in target_str
                ):
                    acc.health_state = health_state
                    acc.last_error = reason
                    if health_state == AccountHealthState.QUARANTINED:
                        acc.quarantine_state = AccountQuarantineState.QUARANTINED.value
                        acc.quarantine_reason = reason
                        save_account_quarantine(acc.account_id, reason, acc.profile_path)
                    elif health_state in (AccountHealthState.AUTH_REQUIRED, AccountHealthState.LOGIN_REQUIRED):
                        acc.auth_state = AccountAuthState.LOGIN_REQUIRED.value
                    # If it was IN_USE, return it to AVAILABLE so slot locks aren't held
                    acc.runtime_state = AccountRuntimeState.AVAILABLE
                    logger.warning(
                        f"\n[ACCOUNT_HEALTH][QUARANTINED]\naccount={acc.account_id}\nstate={health_state.value}\nreason={reason}"
                    )
                    matched_any = True
            if matched_any:
                self._condition.notify_all()

    def unquarantine_account(
        self,
        account_id: Union[str, GeminiAccountConfig, Path],
        operator_token: Optional[str] = None,
        live_capability_result: Optional[AccountCapabilityResult] = None,
        *,
        operator_id: Optional[str] = None,
        authorization_reason: Optional[str] = None,
        expected_identity: Optional[str] = None,
        expected_browser_profile: Optional[Union[str, Path]] = None,
        expected_session_id: Optional[str] = None,
        expected_run_id: Optional[str] = None,
    ) -> bool:
        """
        Explicitly clear quarantine status in memory and on disk after explicit authorization.
        Requires valid operator_token for operator-locked AND capability-incapable accounts,
        AND blocks restoration of capability-incapable accounts unless fresh live
        LIVE_GEMINI_IMAGES_DOM READY evidence satisfies PRODUCTION_GEMINI_IMAGES_POLICY.
        Returns True if unquarantine succeeded, False if rejected or unauthorized.
        """
        target_str = (account_id.account_id if isinstance(account_id, GeminiAccountConfig) else str(account_id)).lower().strip()
        with self._condition:
            for acc in self.accounts:
                acc_norm = acc.account_id.lower()
                prof_norm = str(acc.profile_path).lower()
                if (
                    acc_norm == target_str
                    or target_str in acc_norm
                    or acc_norm in target_str
                    or prof_norm == target_str
                    or target_str in prof_norm
                    or prof_norm in target_str
                ):
                    if (
                        acc.capability_status in _INCAPABLE_CAPABILITY_STATUSES
                        or acc.health_state == AccountHealthState.CAPABILITY_UNAVAILABLE
                    ):
                        ok_rel, _code, msg_rel, _val, _ref = _validate_release_capability_evidence(
                            live_capability_result,
                            expected_account_id=acc.account_id,
                            router=self,
                            expected_identity=expected_identity,
                            expected_browser_profile=expected_browser_profile,
                            expected_session_id=expected_session_id,
                            expected_run_id=expected_run_id,
                            require_explicit_selection_and_attachment=False,
                        )
                        if not ok_rel:
                            logger.warning(
                                f"[ACCOUNT_ROUTER] Unquarantine rejected for incapable account {acc.account_id} "
                                f"(capability_status={acc.capability_status}): {msg_rel}"
                            )
                            return False

            cleared = clear_account_quarantine(
                target_str,
                operator_token=operator_token,
                live_capability_result=live_capability_result,
                operator_id=operator_id,
                authorization_reason=authorization_reason,
                router=self,
                expected_identity=expected_identity,
                expected_browser_profile=expected_browser_profile,
                expected_session_id=expected_session_id,
                expected_run_id=expected_run_id,
            )
            if not cleared:
                logger.warning(
                    f"[ACCOUNT_ROUTER] Unquarantine rejected for {target_str} (unauthorized, incapable, or not quarantined)."
                )
                return False

            for acc in self.accounts:
                acc_norm = acc.account_id.lower()
                prof_norm = str(acc.profile_path).lower()
                if (
                    acc_norm == target_str
                    or target_str in acc_norm
                    or acc_norm in target_str
                    or prof_norm == target_str
                    or target_str in prof_norm
                    or prof_norm in target_str
                ):
                    acc.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
                    acc.quarantine_reason = None
                    acc.consecutive_probe_failures = 0
                    acc.runtime_state = AccountRuntimeState.AVAILABLE
                    if live_capability_result is not None and live_capability_result.status == AccountCapabilityStatus.READY:
                        self.record_live_capability(
                            acc,
                            live_capability_result,
                            expected_browser_profile=str(expected_browser_profile) if expected_browser_profile is not None else None,
                            expected_session_id=expected_session_id,
                            expected_run_id=expected_run_id,
                            **PRODUCTION_GEMINI_IMAGES_POLICY,
                        )
                    else:
                        # Do NOT grant capability provenance merely from operator quarantine clearance
                        acc.capability_status = "UNCHECKED"
                        acc.live_capability_result = None
                    if acc.auth_state == AccountAuthState.AUTHENTICATED.value:
                        acc.health_state = AccountHealthState.READY
                    else:
                        acc.health_state = AccountHealthState.LOGIN_REQUIRED
                    logger.info(f"[ACCOUNT_ROUTER] Account {acc.account_id} unquarantined (capability_status={acc.capability_status}).")
            self._condition.notify_all()
            return True

    def operator_release_account(
        self,
        account_id: str,
        *,
        operator_token: Optional[str],
        operator_id: Optional[str],
        reason: Optional[str],
        live_capability_result: Any,
        expected_identity: Optional[str] = None,
        expected_browser_profile: Optional[Union[str, Path]] = None,
        expected_session_id: Optional[str] = None,
        expected_run_id: Optional[str] = None,
        source: str = "operator_release",
    ) -> Dict[str, Any]:
        """Dedicated router-bound explicit operator release wrapper."""
        return execute_operator_account_release(
            account_id,
            operator_token=operator_token,
            operator_id=operator_id,
            reason=reason,
            live_capability_result=live_capability_result,
            router=self,
            expected_identity=expected_identity,
            expected_browser_profile=expected_browser_profile,
            expected_session_id=expected_session_id,
            expected_run_id=expected_run_id,
            source=source,
        )

    def is_account_generation_eligible(
        self,
        account: Union[str, GeminiAccountConfig],
        *,
        require_verified_capability: bool = False,
        capability_evidence: Optional[Any] = None,
        require_live_capability: bool = True,
        max_capability_age_seconds: float = DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        require_thinking_high_selected: bool = False,
        require_thinking_high_available: bool = True,
        require_neon_selected: bool = False,
        require_attachment_ready: bool = False,
    ) -> Tuple[bool, str]:
        """Checks whether an account is healthy, unquarantined, and capability-eligible."""
        cfg = self.get_account(account) if isinstance(account, str) else account
        if cfg is None:
            return False, "Account not found"
        if cfg.account_id.upper() in _pending_release_account_ids():
            return False, f"{cfg.account_id} quarantined: incomplete operator release transaction pending recovery (fail-closed)"
        is_q, q_reason = is_account_quarantined(cfg.account_id)
        if is_q:
            return False, f"{cfg.account_id} quarantined: {q_reason}"
        if not cfg.enabled:
            return False, f"{cfg.account_id} disabled"
        ev_input = capability_evidence if capability_evidence is not None else cfg.live_capability_result
        if require_verified_capability or capability_evidence is not None:
            cap_res = self.validate_account_capability_evidence(
                cfg,
                ev_input,
                require_live_evidence=require_live_capability,
                max_age_seconds=max_capability_age_seconds,
                require_thinking_high_selected=require_thinking_high_selected,
                require_thinking_high_available=require_thinking_high_available,
                require_neon_selected=require_neon_selected,
                require_attachment_ready=require_attachment_ready,
            )
            if cap_res.status != AccountCapabilityStatus.READY or not cap_res.is_ready:
                return False, f"{cfg.account_id} lacks verified capability [{cap_res.status.value}]: {cap_res.reason}"
            if cfg.capability_status in _INCAPABLE_CAPABILITY_STATUSES:
                stale_dt = _parse_utc_timestamp(cfg.capability_checked_at)
                fresh_dt = _parse_utc_timestamp(cap_res.checked_at)
                if stale_dt is not None and fresh_dt is not None and fresh_dt > stale_dt:
                    return True, "Eligible"
                return False, f"{cfg.account_id} capability_status={cfg.capability_status}"
            return True, "Eligible"
        if cfg.health_state in _DISALLOWED_ACCOUNT_HEALTH_STATES:
            return False, f"{cfg.account_id} health_state={cfg.health_state.value}"
        if cfg.capability_status in _INCAPABLE_CAPABILITY_STATUSES:
            return False, f"{cfg.account_id} capability_status={cfg.capability_status}"
        return True, "Eligible"

    def get_healthy_accounts_count(self, *, require_verified_capability: bool = False) -> int:
        """Returns the number of enabled accounts that are not quarantined, unauthenticated, or incapable."""
        with self._condition:
            return sum(
                1 for a in self.accounts
                if self.is_account_generation_eligible(a, require_verified_capability=require_verified_capability)[0]
            )

    def has_available_healthy_account(self) -> bool:
        """Checks if at least one usable healthy account is configured."""
        return self.get_healthy_accounts_count() > 0

    def hold_account_after_composer_reset(self, account_id: str, run_id: str, video_id: str) -> None:
        """Keep a profile with a confirmed Send reset out of the rest of this run."""
        with self._condition:
            held_accounts = self._composer_reset_holds.setdefault(run_id, set())
            if account_id not in held_accounts:
                held_accounts.add(account_id)
                logger.warning(
                    "[ACCOUNT_ROUTER][COMPOSER_RESET_HOLD] run={} account={} video={}",
                    run_id, account_id, video_id,
                )
                self._condition.notify_all()

    def is_account_held_for_run(self, account_id: str, run_id: Optional[str]) -> bool:
        with self._condition:
            held_accounts = self._composer_reset_holds.get(run_id) if run_id else None
            return held_accounts is not None and account_id in held_accounts

    def mark_account_rate_limited(self, account_id: str, video_id: str) -> None:
        """Pause new assignments to a provider-throttled account."""
        with self._condition:
            self._rate_limited_until[account_id] = time.monotonic() + GEMINI_RATE_LIMIT_COOLDOWN_SECONDS
            logger.warning(
                "[ACCOUNT_ROUTER][RATE_LIMIT_COOLDOWN] account={} video={} seconds={}",
                account_id, video_id, GEMINI_RATE_LIMIT_COOLDOWN_SECONDS,
            )
            self._condition.notify_all()

    def seconds_until_rate_limit_clears(self, account_id: str) -> float:
        with self._condition:
            return max(0.0, self._rate_limited_until.get(account_id, 0.0) - time.monotonic())

    def get_next_available_account(
        self,
        video_id: str = "",
        timeout: float = DEFAULT_ACCOUNT_WAIT_SECONDS,
        probe_health: bool = True,
        require_verified_capability: bool = False,
        capability_evidence: Optional[Any] = None,
        require_live_capability: bool = True,
        max_capability_age_seconds: float = DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        require_thinking_high_selected: bool = False,
        require_thinking_high_available: bool = True,
        require_neon_selected: bool = False,
        require_attachment_ready: bool = False,
        run_id: Optional[str] = None,
    ) -> GeminiAccountConfig:
        """
        Select the next available, healthy, enabled Gemini account slot.
        Automatically excludes quarantined, unauthenticated, and capability-incapable accounts
        (e.g. NEON_HIGH_UNAVAILABLE). When require_verified_capability=True or capability_evidence
        is supplied, only selects accounts with fresh, account-bound 4 Neon + High capability
        verification so unconfirmed accounts never receive generation jobs.
        """
        enforce_cap_filter = bool(require_verified_capability or capability_evidence is not None)
        with self._condition:
            start_time = time.monotonic()
            fairness_deadline = start_time + min(1.5, max(0.0, float(timeout)) * 0.25)
            while True:
                # 1. Filter enabled accounts not marked AUTH_REQUIRED, LOGIN_REQUIRED, QUARANTINED, or CAPABILITY_UNAVAILABLE
                eligible_accounts = []
                rejection_diagnostics: List[str] = []
                cooldowns: List[float] = []
                for a in self.accounts:
                    if self.is_account_held_for_run(a.account_id, run_id):
                        rejection_diagnostics.append(f"{a.account_id}: held after an empty-composer reset")
                        continue
                    if not a.enabled:
                        rejection_diagnostics.append(f"{a.account_id}: disabled")
                        continue
                    if a.health_state in _DISALLOWED_ACCOUNT_HEALTH_STATES:
                        rejection_diagnostics.append(f"{a.account_id}: health={a.health_state.value}")
                        continue
                    if a.capability_status in _INCAPABLE_CAPABILITY_STATUSES:
                        rejection_diagnostics.append(f"{a.account_id}: capability={a.capability_status}")
                        continue
                    is_q, q_reason = is_account_quarantined(a.account_id)
                    if is_q:
                        rejection_diagnostics.append(f"{a.account_id}: quarantined({q_reason})")
                        continue
                    if enforce_cap_filter:
                        elig_ok, elig_reason = self.is_account_generation_eligible(
                            a,
                            require_verified_capability=True,
                            capability_evidence=capability_evidence,
                            require_live_capability=require_live_capability,
                            max_capability_age_seconds=max_capability_age_seconds,
                            require_thinking_high_selected=require_thinking_high_selected,
                            require_thinking_high_available=require_thinking_high_available,
                            require_neon_selected=require_neon_selected,
                            require_attachment_ready=require_attachment_ready,
                        )
                        if not elig_ok:
                            rejection_diagnostics.append(elig_reason)
                            continue
                    cooldown = self.seconds_until_rate_limit_clears(a.account_id)
                    if cooldown:
                        cooldowns.append(cooldown)
                        rejection_diagnostics.append(f"{a.account_id}: rate-limited for {cooldown:.0f}s")
                        continue
                    eligible_accounts.append(a)

                if not eligible_accounts and cooldowns:
                    remaining = timeout - (time.monotonic() - start_time)
                    if remaining <= 0:
                        raise TimeoutError(
                            f"GEMINI_ACCOUNT_WAIT_TIMEOUT: Rate-limited pool did not recover within {timeout:g}s "
                            f"for video_id={video_id}. {'; '.join(rejection_diagnostics)}"
                        )
                    self._condition.wait(timeout=min(remaining, min(cooldowns)))
                    continue

                if not eligible_accounts:
                    diag_text = "; ".join(rejection_diagnostics) if rejection_diagnostics else "none configured"
                    has_auth_block = any(
                        tok in diag_text
                        for tok in (
                            AccountHealthState.AUTH_REQUIRED.value,
                            AccountHealthState.LOGIN_REQUIRED.value,
                            "AUTHENTICATION_FAILURE",
                            "AUTHENTICATION_REQUIRED",
                            "AUTH_EXPIRED",
                            "AUTH_ERROR",
                            "LOGIN_REQUIRED",
                        )
                    ) or any(
                        "quarantined(" in entry and "CAPABILITY" not in entry.upper() and "NEON" not in entry.upper()
                        for entry in rejection_diagnostics
                    )
                    if enforce_cap_filter or not has_auth_block:
                        dom_code = "ACCOUNT_CAPABILITY_UNCONFIRMED"
                        for code in (
                            "AUTHENTICATION_FAILURE",
                            "NEON_HIGH_UNAVAILABLE",
                            "GEMINI_UI_UNAVAILABLE",
                            "ACCOUNT_CAPABILITY_UNCONFIRMED",
                            "CAPABILITY_UNAVAILABLE",
                            "CAPABILITY_INELIGIBLE",
                        ):
                            if code in diag_text:
                                dom_code = (
                                    "NEON_HIGH_UNAVAILABLE"
                                    if code in ("CAPABILITY_UNAVAILABLE", "CAPABILITY_INELIGIBLE")
                                    else code
                                )
                                break
                        if has_auth_block and not enforce_cap_filter:
                            raise NoHealthyGeminiAccountsError(
                                f"GENERATION_AUTH_UNAVAILABLE: No healthy capability-eligible Gemini accounts available for video_id={video_id}. "
                                f"All profiles are unauthenticated, quarantined, or lack verified 4 Neon + High capability. Details: {diag_text}"
                            )
                        prefix = (
                            f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [{dom_code}] GENERATION_AUTH_UNAVAILABLE"
                            if (dom_code == "AUTHENTICATION_FAILURE" or has_auth_block)
                            else f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [{dom_code}]"
                        )
                        raise NoHealthyGeminiAccountsError(
                            f"{prefix}: No healthy capability-eligible Gemini accounts available for video_id={video_id}. "
                            f"Rejected accounts: {diag_text}"
                        )
                    raise NoHealthyGeminiAccountsError(
                        f"GENERATION_AUTH_UNAVAILABLE: No healthy capability-eligible Gemini accounts available for video_id={video_id}. "
                        f"All profiles are unauthenticated, quarantined, or lack verified 4 Neon + High capability. Details: {diag_text}"
                    )

                # 2. Try to find an AVAILABLE / RELEASED slot preferring least total_generations,
                # breaking ties by round-robin order starting from current_index.
                min_eligible_gen = min(a.total_generations for a in eligible_accounts)
                has_busy_min_account = any(
                    a.total_generations == min_eligible_gen and a.runtime_state == AccountRuntimeState.IN_USE
                    for a in eligible_accounts
                )
                available_account = None
                chosen_idx = None
                n = len(eligible_accounts)
                ready_candidates = []
                for offset in range(n):
                    idx = (self._current_index + offset) % n
                    candidate = eligible_accounts[idx]
                    if candidate.runtime_state in (AccountRuntimeState.AVAILABLE, AccountRuntimeState.RELEASED):
                        ready_candidates.append((candidate.total_generations, offset, idx, candidate))

                ready_candidates.sort(key=lambda item: (item[0], item[1]))
                for _, _, idx, candidate in ready_candidates:
                    # Preflight probe if state is UNKNOWN or if probe_health is requested
                    if probe_health and candidate.health_state in (AccountHealthState.UNKNOWN, AccountHealthState.AUTH_UNKNOWN):
                        state, reason = self.probe_account_health(candidate, deep=False)
                        if state in _DISALLOWED_ACCOUNT_HEALTH_STATES:
                            # Candidate is logged out / expired -> quarantine and try next
                            candidate.runtime_state = AccountRuntimeState.AVAILABLE
                            logger.warning(
                                f"[ACCOUNT_ROUTER] Candidate {candidate.account_id} excluded during acquisition probe: {reason}"
                            )
                            continue

                    available_account = candidate
                    chosen_idx = idx
                    break

                if (
                    available_account is not None
                    and available_account.total_generations > min_eligible_gen
                    and has_busy_min_account
                ):
                    now = time.monotonic()
                    if now < fairness_deadline and (timeout - (now - start_time)) > 0.05:
                        wait_s = min(
                            fairness_deadline - now,
                            max(0.01, timeout - (now - start_time) - 0.01),
                            0.25,
                        )
                        self._condition.wait(timeout=wait_s)
                        continue

                if available_account is not None:
                    self._current_index = ((chosen_idx if chosen_idx is not None else 0) + 1) % n
                    available_account.runtime_state = AccountRuntimeState.IN_USE
                    available_account.total_generations += 1
                    register_profile_owner(available_account.profile_path, owner_id=f"router_{video_id}", tag="account_router")
                    active_accs = [a.account_id for a in self.accounts if a.runtime_state == AccountRuntimeState.IN_USE]
                    logger.info(
                        f"\n[ACCOUNT_ROUTER][ACQUIRED]\nvideo_id={video_id}\naccount={available_account.account_id}\nslot={available_account.slot}\nhealth={available_account.health_state.value}\nactive_accounts={active_accs}\nprofile={available_account.profile_path}"
                    )
                    try:
                        from modules.production_cmd_ui import get_production_cmd_ui
                        get_production_cmd_ui().on_gemini_account_acquired(video_id, available_account.account_id)
                    except Exception:
                        pass
                    return available_account

                # All eligible slots in use — check timeout or wait for release
                elapsed = time.monotonic() - start_time
                remaining = timeout - elapsed
                if remaining <= 0:
                    states = [f"{a.account_id}: {a.runtime_state.value}" for a in eligible_accounts]
                    states.extend(rejection_diagnostics)
                    raise TimeoutError(
                        f"GEMINI_ACCOUNT_WAIT_TIMEOUT: No eligible Gemini slot became available within {timeout:g}s "
                        f"for video_id={video_id}. {'; '.join(states)}"
                    )

                self._condition.wait(timeout=min(remaining, 1.0))

    def release_account(
        self,
        account_id: Union[str, GeminiAccountConfig],
        success: bool = True,
        error_msg: Optional[str] = None,
    ) -> None:
        """
        Return an account slot to the AVAILABLE state upon completion of generation,
        download, persistence, and thread/browser cleanup.
        """
        target_id = account_id.account_id if isinstance(account_id, GeminiAccountConfig) else str(account_id)
        with self._condition:
            for acc in self.accounts:
                if acc.account_id == target_id:
                    if not success and error_msg:
                        acc.last_error = error_msg
                    acc.runtime_state = AccountRuntimeState.AVAILABLE
                    unregister_profile_owner(acc.profile_path)
                    remaining_active = [a.account_id for a in self.accounts if a.runtime_state == AccountRuntimeState.IN_USE]
                    logger.info(
                        f"\n[ACCOUNT_ROUTER][RELEASED]\naccount={acc.account_id}\nslot={acc.slot}\nactive_accounts={remaining_active}"
                    )
                    try:
                        from modules.production_cmd_ui import get_production_cmd_ui
                        get_production_cmd_ui().on_gemini_account_released("", acc.account_id)
                    except Exception:
                        pass
                    self._condition.notify_all()
                    break

    def get_account(self, account_id: str) -> Optional[GeminiAccountConfig]:
        """Look up account configuration by account_id."""
        with self._condition:
            for acc in self.accounts:
                if acc.account_id == account_id or (
                    account_id in ("ACCOUNT_1", "ACCOUNT_2", "ACCOUNT_3", "ACCOUNT_4") and acc.account_id.startswith(account_id)
                ):
                    return acc
            return None

    def get_account_config(self, account_id: str) -> Optional[GeminiAccountConfig]:
        """Alias for get_account."""
        return self.get_account(account_id)

    def get_healthy_accounts(self, *, require_verified_capability: bool = False) -> List[GeminiAccountConfig]:
        """Returns all configured accounts that are currently healthy, unquarantined, and capability-eligible."""
        with self._condition:
            return [
                a for a in self.accounts
                if self.is_account_generation_eligible(a, require_verified_capability=require_verified_capability)[0]
            ]

    def acquire_account_lease(
        self,
        video_id: str = "",
        preferred_account_id: Optional[str] = None,
        timeout: float = DEFAULT_ACCOUNT_WAIT_SECONDS,
        require_verified_capability: bool = False,
    ) -> GeminiAccountLease:
        """Acquire a dedicated lease on a Gemini account generation slot."""
        with self._condition:
            if preferred_account_id:
                cfg = self.get_account(preferred_account_id)
                if cfg and cfg.enabled and cfg.runtime_state == AccountRuntimeState.AVAILABLE:
                    eligible_ok, _ = self.is_account_generation_eligible(
                        cfg, require_verified_capability=require_verified_capability
                    )
                    if eligible_ok and cfg.quarantine_state != AccountQuarantineState.QUARANTINED.value:
                        cfg.runtime_state = AccountRuntimeState.IN_USE
                        cfg.total_generations += 1
                        return GeminiAccountLease(
                            slot_id=cfg.slot,
                            account_id=cfg.account_id,
                            profile_dir=cfg.profile_path,
                            health_state=cfg.health_state,
                            video_id=video_id,
                        )
            
            acc = self.get_next_available_account(
                video_id=video_id,
                timeout=timeout,
                require_verified_capability=require_verified_capability,
            )
            return GeminiAccountLease(
                slot_id=acc.slot,
                account_id=acc.account_id,
                profile_dir=acc.profile_path,
                health_state=acc.health_state,
                video_id=video_id,
            )

    def release_account_lease(
        self,
        lease: Union[GeminiAccountLease, str],
        success: bool = True,
        error_msg: Optional[str] = None,
    ) -> None:
        """Release an acquired lease on a Gemini account generation slot."""
        acct_id = lease.account_id if isinstance(lease, GeminiAccountLease) else str(lease)
        self.release_account(acct_id, success=success, error_msg=error_msg)

    def reset(self) -> None:
        """Reset rotation index, health states, and set all accounts back to AVAILABLE."""
        with self._condition:
            self._current_index = 0
            self._composer_reset_holds.clear()
            for acc in self.accounts:
                acc.runtime_state = AccountRuntimeState.AVAILABLE
                acc.health_state = AccountHealthState.UNKNOWN
                acc.health_checked_at = None
                acc.quarantine_reason = None
                acc.last_error = None
            self._condition.notify_all()

    @contextmanager
    def acquire_account(self, video_id: str = "") -> Generator[GeminiAccountConfig, None, None]:
        """
        Context manager for acquiring and safely releasing an account profile.
        """
        account = self.get_next_available_account(video_id=video_id)
        try:
            yield account
        except Exception as exc:
            self.release_account(account.account_id, success=False, error_msg=str(exc))
            raise
        else:
            self.release_account(account.account_id, success=True)


class CreatorAccountSession:
    """
    Manages account slot ownership, rotation, dynamic failover, and guaranteed idempotent release
    for a single creator's thumbnail generation execution.

    Invariants:
    - At terminal state, len(owned_account_ids) == 0.
    - An account is only released if currently owned by this session.
    - When switching/failing over, old account is released immediately before acquiring new slot.
    - Releasing is strictly thread-safe and idempotent (duplicate releases are safe no-ops).
    """

    def __init__(
        self,
        video_id: str = "",
        router: Optional[GeminiAccountRouter] = None,
        run_id: Optional[str] = None,
    ) -> None:
        self.video_id = video_id
        self.router = router or get_global_account_router()
        self.run_id: Optional[str] = str(run_id).strip() if run_id else None
        self.browser_session_id: Optional[str] = None
        self.owned_account_ids: set[str] = set()
        self.active_account: Optional[GeminiAccountConfig] = None
        self.active_lease: Optional[GeminiAccountLease] = None
        self.capability_verified: bool = False
        self.capability_result: Optional[AccountCapabilityResult] = None
        self.capability_inspection_only: bool = False
        self._require_capability_preflight: bool = False
        self._capability_evidence: Optional[Any] = None
        self._require_live_capability: bool = False
        self._max_capability_age_seconds: float = DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS
        self._defer_capability_to_session: bool = False
        self._require_thinking_high_available: bool = PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_available"]
        self._require_thinking_high_selected: bool = PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_selected"]
        self._require_neon_selected: bool = PRODUCTION_GEMINI_IMAGES_POLICY["require_neon_selected"]
        self._require_attachment_ready: bool = PRODUCTION_GEMINI_IMAGES_POLICY["require_attachment_ready"]
        self._lock = threading.Lock()

    @property
    def effective_account_id(self) -> str:
        with self._lock:
            if self.active_lease:
                return self.active_lease.account_id
            if self.active_account:
                return self.active_account.account_id
            return "ACCOUNT_1"

    @property
    def effective_profile_dir(self) -> Path:
        with self._lock:
            if self.active_lease:
                return self.active_lease.profile_dir
            if self.active_account:
                return self.active_account.profile_path
            return DEFAULT_BROWSER_PROFILES_DIR / "account_1"

    def acquire_initial(
        self,
        account_id: Optional[str] = None,
        browser_profile_dir: Optional[Union[Path, str]] = None,
        allow_failover: bool = True,
        require_capability_preflight: bool = False,
        capability_evidence: Optional[Union[AccountCapabilityResult, Dict[str, Any], str]] = None,
        require_live_capability: bool = False,
        max_capability_age_seconds: float = DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        defer_capability_to_session: bool = False,
        require_thinking_high_available: Optional[bool] = None,
        require_thinking_high_selected: Optional[bool] = None,
        require_neon_selected: Optional[bool] = None,
        require_attachment_ready: Optional[bool] = None,
        acquisition_timeout: float = DEFAULT_ACCOUNT_WAIT_SECONDS,
    ) -> Tuple[str, Path]:
        """
        Acquire initial account slot or resolve explicitly configured profile.
        Guarantees that unauthenticated/quarantined profiles are never dispatched;
        auto-fails over to healthy slots unless allow_failover=False, in which case
        NoHealthyGeminiAccountsError is raised fail-closed.

        Stage 1 (Phase 15.1.8 two-stage capability architecture):
        - When explicit capability_evidence is supplied, validate it immediately
          against the selected account before browser launch (rejecting stale,
          cookie-only, offline-fixture, historical, or cross-account evidence).
        - When defer_capability_to_session=True and capability_evidence is None,
          acquire the account slot using authentication and session-health checks
          so the caller can open ONE authenticated capability-inspection session
          and run live DOM inspection (authorize_live_capability) prior to upload.
        - When defer_capability_to_session=False and require_capability_preflight=True,
          enforce capability evidence immediately before acquisition returns.
        """
        with self._lock:
            chosen_acc: Optional[GeminiAccountConfig] = None
            chosen_prof: Optional[Path] = None
            has_explicit_evidence = capability_evidence is not None
            self._require_capability_preflight = bool(require_capability_preflight)
            self._capability_evidence = capability_evidence
            self._require_live_capability = bool(require_live_capability)
            self._max_capability_age_seconds = float(max_capability_age_seconds)
            self._defer_capability_to_session = bool(defer_capability_to_session)
            eff_req_high_avail = (
                PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_available"]
                if require_thinking_high_available is None
                else bool(require_thinking_high_available)
            )
            eff_req_high_sel = (
                PRODUCTION_GEMINI_IMAGES_POLICY["require_thinking_high_selected"]
                if require_thinking_high_selected is None
                else bool(require_thinking_high_selected)
            )
            eff_req_neon_sel = (
                PRODUCTION_GEMINI_IMAGES_POLICY["require_neon_selected"]
                if require_neon_selected is None
                else bool(require_neon_selected)
            )
            eff_req_attach = (
                PRODUCTION_GEMINI_IMAGES_POLICY["require_attachment_ready"]
                if require_attachment_ready is None
                else bool(require_attachment_ready)
            )
            self._require_thinking_high_available = eff_req_high_avail
            self._require_thinking_high_selected = eff_req_high_sel
            self._require_neon_selected = eff_req_neon_sel
            self._require_attachment_ready = eff_req_attach
            enforce_cap = bool(
                has_explicit_evidence
                or (require_capability_preflight and not defer_capability_to_session)
            )
            verified_cap_res: Optional[AccountCapabilityResult] = None

            def _assert_account_capable(target_acc: Union[str, GeminiAccountConfig], release_on_fail: bool = False) -> AccountCapabilityResult:
                cap_res = self.router.validate_account_capability_evidence(
                    target_acc,
                    capability_evidence,
                    require_live_evidence=require_live_capability,
                    max_age_seconds=max_capability_age_seconds,
                    require_thinking_high_selected=eff_req_high_sel,
                    require_thinking_high_available=eff_req_high_avail,
                    require_neon_selected=eff_req_neon_sel,
                    require_attachment_ready=eff_req_attach,
                    current_browser_profile=str(browser_profile_dir) if browser_profile_dir is not None else None,
                    current_run_id=self.run_id,
                )
                if cap_res.status != AccountCapabilityStatus.READY or not cap_res.is_ready:
                    if release_on_fail and isinstance(target_acc, GeminiAccountConfig):
                        target_acc.total_generations = max(0, target_acc.total_generations - 1)
                        self.router.release_account(target_acc.account_id, success=False, error_msg=cap_res.reason)
                    target_label = target_acc.account_id if isinstance(target_acc, GeminiAccountConfig) else str(target_acc)
                    # Strictly fail closed: NEVER switch accounts or downgrade quality on capability failure
                    raise NoHealthyGeminiAccountsError(
                        f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [{cap_res.status.value}] "
                        f"for account {target_label}: {cap_res.reason}"
                    )
                return cap_res

            if account_id is not None:
                cfg = self.router.get_account(account_id)
                if cfg:
                    held_for_run = self.router.is_account_held_for_run(cfg.account_id, self.run_id)
                    cooling_down = self.router.seconds_until_rate_limit_clears(cfg.account_id) > 0
                    if cooling_down and not allow_failover:
                        raise NoHealthyGeminiAccountsError(
                            f"GEMINI_RATE_LIMIT: Requested account {cfg.account_id} is cooling down."
                        )
                    if enforce_cap and not (held_for_run or cooling_down):
                        verified_cap_res = _assert_account_capable(cfg, release_on_fail=False)
                    if not (held_for_run or cooling_down) and cfg.health_state in (AccountHealthState.UNKNOWN, AccountHealthState.AUTH_UNKNOWN):
                        self.router.probe_account_health(cfg, deep=False)
                    if (
                        held_for_run
                        or cooling_down
                        or cfg.health_state in _DISALLOWED_ACCOUNT_HEALTH_STATES
                        or cfg.capability_status in _INCAPABLE_CAPABILITY_STATUSES
                        or is_account_quarantined(cfg.account_id)[0]
                    ):
                        if cfg.capability_status in _INCAPABLE_CAPABILITY_STATUSES or cfg.health_state == AccountHealthState.CAPABILITY_UNAVAILABLE:
                            # Strict no-switch-on-capability-failure for explicitly incapable target
                            raise NoHealthyGeminiAccountsError(
                                f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [{cfg.capability_status}] "
                                f"for account {cfg.account_id}: {cfg.capability_reason or cfg.last_error or 'NEON_HIGH_UNAVAILABLE'}; "
                                "account switching is disabled."
                            )
                        unavailable_reason = cfg.quarantine_reason or cfg.last_error
                        if cooling_down:
                            unavailable_reason = "cooling down after a rate limit"
                        elif held_for_run:
                            unavailable_reason = "held after an empty-composer reset"
                        if not allow_failover:
                            raise NoHealthyGeminiAccountsError(
                                f"Pinned Gemini account {account_id} is unavailable "
                                f"(health={cfg.health_state.value}, reason={unavailable_reason}); "
                                "account switching is disabled."
                            )
                        logger.warning(
                            f"[ACCOUNT_SESSION] Requested {account_id} is unavailable ({unavailable_reason}); trying another healthy account."
                        )
                        chosen_acc = self.router.get_next_available_account(
                            video_id=self.video_id,
                            run_id=self.run_id,
                            timeout=acquisition_timeout,
                            probe_health=True,
                            require_verified_capability=has_explicit_evidence,
                            capability_evidence=capability_evidence,
                            require_live_capability=require_live_capability,
                            max_capability_age_seconds=max_capability_age_seconds,
                            require_thinking_high_selected=eff_req_high_sel,
                            require_thinking_high_available=eff_req_high_avail,
                            require_neon_selected=eff_req_neon_sel,
                            require_attachment_ready=eff_req_attach,
                        )
                        chosen_prof = chosen_acc.profile_path
                        if enforce_cap:
                            verified_cap_res = _assert_account_capable(chosen_acc, release_on_fail=True)
                    else:
                        if not allow_failover and cfg.runtime_state not in (AccountRuntimeState.AVAILABLE, AccountRuntimeState.RELEASED):
                            raise NoHealthyGeminiAccountsError(
                                f"Pinned Gemini account {account_id} is currently busy (state={cfg.runtime_state.value})."
                            )
                        cfg.runtime_state = AccountRuntimeState.IN_USE
                        chosen_acc = cfg
                        chosen_prof = Path(browser_profile_dir) if browser_profile_dir is not None else cfg.profile_path
                else:
                    if not allow_failover:
                        raise NoHealthyGeminiAccountsError(
                            f"Pinned Gemini account {account_id} not found in router."
                        )
                    if enforce_cap:
                        verified_cap_res = _assert_account_capable(account_id, release_on_fail=False)
                    chosen_acc = self.router.get_next_available_account(
                        video_id=self.video_id,
                        run_id=self.run_id,
                        timeout=acquisition_timeout,
                        probe_health=True,
                        require_verified_capability=has_explicit_evidence,
                        capability_evidence=capability_evidence,
                        require_live_capability=require_live_capability,
                        max_capability_age_seconds=max_capability_age_seconds,
                        require_thinking_high_selected=eff_req_high_sel,
                        require_thinking_high_available=eff_req_high_avail,
                        require_neon_selected=eff_req_neon_sel,
                        require_attachment_ready=eff_req_attach,
                    )
                    chosen_prof = chosen_acc.profile_path
                    if enforce_cap:
                        verified_cap_res = _assert_account_capable(chosen_acc, release_on_fail=True)

            elif browser_profile_dir is not None:
                prof = Path(browser_profile_dir)
                matched_cfg = None
                for acc_cfg in self.router.accounts:
                    if acc_cfg.profile_path.resolve() == prof.resolve() or acc_cfg.account_id.lower() in str(prof).lower():
                        matched_cfg = acc_cfg
                        break
                if matched_cfg:
                    held_for_run = self.router.is_account_held_for_run(matched_cfg.account_id, self.run_id)
                    cooling_down = self.router.seconds_until_rate_limit_clears(matched_cfg.account_id) > 0
                    if cooling_down and not allow_failover:
                        raise NoHealthyGeminiAccountsError(
                            f"GEMINI_RATE_LIMIT: Requested account {matched_cfg.account_id} is cooling down."
                        )
                    if held_for_run and not allow_failover:
                        raise NoHealthyGeminiAccountsError(
                            f"Pinned Gemini profile {prof} is held after an empty-composer reset."
                        )
                    if enforce_cap and not (held_for_run or cooling_down):
                        verified_cap_res = _assert_account_capable(matched_cfg, release_on_fail=False)
                    if not (held_for_run or cooling_down) and matched_cfg.health_state in (AccountHealthState.UNKNOWN, AccountHealthState.AUTH_UNKNOWN):
                        self.router.probe_account_health(matched_cfg, deep=False)
                    if (
                        held_for_run
                        or cooling_down
                        or matched_cfg.health_state in _DISALLOWED_ACCOUNT_HEALTH_STATES
                        or matched_cfg.capability_status in _INCAPABLE_CAPABILITY_STATUSES
                        or is_account_quarantined(matched_cfg.account_id)[0]
                    ):
                        if matched_cfg.capability_status in _INCAPABLE_CAPABILITY_STATUSES or matched_cfg.health_state == AccountHealthState.CAPABILITY_UNAVAILABLE:
                            raise NoHealthyGeminiAccountsError(
                                f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [{matched_cfg.capability_status}] "
                                f"for profile {prof} ({matched_cfg.account_id}): "
                                f"{matched_cfg.capability_reason or matched_cfg.last_error or 'NEON_HIGH_UNAVAILABLE'}; "
                                "account switching is disabled."
                            )
                        logger.warning(
                            f"[ACCOUNT_SESSION] Requested profile {prof} ({matched_cfg.account_id}) is unavailable; trying another healthy account."
                        )
                        chosen_acc = self.router.get_next_available_account(
                            video_id=self.video_id,
                            run_id=self.run_id,
                            timeout=acquisition_timeout,
                            probe_health=True,
                            require_verified_capability=has_explicit_evidence,
                            capability_evidence=capability_evidence,
                            require_live_capability=require_live_capability,
                            max_capability_age_seconds=max_capability_age_seconds,
                            require_thinking_high_selected=eff_req_high_sel,
                            require_thinking_high_available=eff_req_high_avail,
                            require_neon_selected=eff_req_neon_sel,
                            require_attachment_ready=eff_req_attach,
                        )
                        chosen_prof = chosen_acc.profile_path
                        if enforce_cap:
                            verified_cap_res = _assert_account_capable(chosen_acc, release_on_fail=True)
                    else:
                        matched_cfg.runtime_state = AccountRuntimeState.IN_USE
                        chosen_acc = matched_cfg
                        chosen_prof = prof
                else:
                    chosen_acc = self.router.get_next_available_account(
                        video_id=self.video_id,
                        run_id=self.run_id,
                        timeout=acquisition_timeout,
                        probe_health=True,
                        require_verified_capability=has_explicit_evidence,
                        capability_evidence=capability_evidence,
                        require_live_capability=require_live_capability,
                        max_capability_age_seconds=max_capability_age_seconds,
                        require_thinking_high_selected=eff_req_high_sel,
                        require_thinking_high_available=eff_req_high_avail,
                        require_neon_selected=eff_req_neon_sel,
                        require_attachment_ready=eff_req_attach,
                    )
                    chosen_prof = chosen_acc.profile_path
                    if enforce_cap:
                        verified_cap_res = _assert_account_capable(chosen_acc, release_on_fail=True)
            else:
                chosen_acc = self.router.get_next_available_account(
                    video_id=self.video_id,
                    run_id=self.run_id,
                    timeout=acquisition_timeout,
                    probe_health=True,
                    require_verified_capability=has_explicit_evidence,
                    capability_evidence=capability_evidence,
                    require_live_capability=require_live_capability,
                    max_capability_age_seconds=max_capability_age_seconds,
                    require_thinking_high_selected=eff_req_high_sel,
                    require_thinking_high_available=eff_req_high_avail,
                    require_neon_selected=eff_req_neon_sel,
                    require_attachment_ready=eff_req_attach,
                )
                chosen_prof = chosen_acc.profile_path
                if enforce_cap:
                    verified_cap_res = _assert_account_capable(chosen_acc, release_on_fail=True)

            self.owned_account_ids.add(chosen_acc.account_id)
            self.active_account = chosen_acc
            if verified_cap_res is not None and verified_cap_res.status == AccountCapabilityStatus.READY:
                self.capability_verified = True
                self.capability_result = verified_cap_res
                self.capability_inspection_only = False
            else:
                self.capability_verified = False
                self.capability_result = None
                self.capability_inspection_only = bool(require_capability_preflight and defer_capability_to_session)
            lease = GeminiAccountLease(
                slot_id=chosen_acc.slot,
                account_id=chosen_acc.account_id,
                profile_dir=chosen_prof,
                health_state=chosen_acc.health_state,
                video_id=self.video_id,
            )
            self.active_lease = lease

            logger.info(
                f"\n[FORENSIC][ACCOUNT_ACQUIRED]\n"
                f"slot={chosen_acc.slot}\n"
                f"account_id={chosen_acc.account_id}\n"
                f"profile_dir={chosen_prof}\n"
                f"profile_exists={chosen_prof.exists()}\n"
                f"profile_dir_absolute={chosen_prof.resolve()}\n"
                f"video_id={self.video_id}\n"
                f"lease_id={lease.lease_id}\n"
                f"health_state={chosen_acc.health_state.value}\n"
                f"capability_inspection_only={self.capability_inspection_only}"
            )
            return chosen_acc.account_id, chosen_prof

    def authorize_live_capability(
        self,
        capability_result: Optional[AccountCapabilityResult],
        *,
        expected_account_id: Optional[str] = None,
        max_age_seconds: float = DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS,
        require_thinking_high_available: Optional[bool] = None,
        require_thinking_high_selected: Optional[bool] = None,
        require_neon_selected: Optional[bool] = None,
        require_attachment_ready: Optional[bool] = None,
        prior_mode_evidence: Optional[Any] = None,
        expected_browser_profile: Optional[str] = None,
        expected_session_id: Optional[str] = None,
        expected_run_id: Optional[str] = None,
    ) -> AccountCapabilityResult:
        """
        Stage 2 (Phase 15.1.8): Validate and record LIVE_GEMINI_IMAGES_DOM capability
        evidence produced inside the active capability-inspection browser session.

        Strictly validates:
        - Live DOM provenance (rejects offline fixtures, historical snapshots, cookie-only)
        - Evidence freshness (<= max_age_seconds)
        - Exact binding to active_account / expected_account_id & authenticated email
        - READY status (4 Neon + Thinking Level High — Extra thorough + Gemini Images UI)

        Never triggers account switching or quality downgrade on failure.
        """
        with self._lock:
            active_cfg = self.active_account
            active_id = (
                active_cfg.account_id
                if active_cfg is not None
                else (self.active_lease.account_id if self.active_lease is not None else str(expected_account_id or "").strip().upper())
            )
            if expected_account_id:
                norm_expected = str(expected_account_id).strip().upper()
                if active_id and norm_expected != active_id:
                    res = AccountCapabilityResult(
                        account_id=active_id or norm_expected,
                        status=AccountCapabilityStatus.ACCOUNT_CAPABILITY_UNCONFIRMED,
                        is_ready=False,
                        authenticated=False,
                        images_ui_available=False,
                        mode_picker_available=False,
                        neon_available=False,
                        thinking_high_available=False,
                        reason=(
                            f"ACCOUNT_CAPABILITY_UNCONFIRMED: Session account '{active_id}' "
                            f"does not match inspected account '{norm_expected}'."
                        ),
                        evidence={},
                    )
                    self.capability_verified = False
                    self.capability_result = res
                    return res

        eff_req_high_avail = (
            self._require_thinking_high_available
            if require_thinking_high_available is None
            else bool(require_thinking_high_available)
        )
        eff_req_high_sel = (
            self._require_thinking_high_selected
            if require_thinking_high_selected is None
            else bool(require_thinking_high_selected)
        )
        eff_req_neon_sel = (
            self._require_neon_selected
            if require_neon_selected is None
            else bool(require_neon_selected)
        )
        eff_req_attach = (
            self._require_attachment_ready
            if require_attachment_ready is None
            else bool(require_attachment_ready)
        )
        target_ref: Union[str, GeminiAccountConfig] = active_cfg if active_cfg is not None else (active_id or "UNKNOWN")
        eff_cur_prof = str(self.effective_profile_dir) if (self.active_lease or self.active_account) else None
        eff_cur_sess = expected_session_id or self.browser_session_id
        eff_cur_run = expected_run_id or self.run_id
        if capability_result is not None and active_cfg is not None and self.router.get_account(active_cfg.account_id) is not None:
            validated = self.router.record_live_capability(
                active_cfg,
                capability_result,
                max_age_seconds=max_age_seconds,
                require_thinking_high_selected=eff_req_high_sel,
                require_thinking_high_available=eff_req_high_avail,
                require_neon_selected=eff_req_neon_sel,
                require_attachment_ready=eff_req_attach,
                prior_mode_evidence=prior_mode_evidence,
                expected_browser_profile=expected_browser_profile,
                current_browser_profile=eff_cur_prof,
                expected_session_id=expected_session_id,
                current_session_id=eff_cur_sess,
                expected_run_id=expected_run_id,
                current_run_id=eff_cur_run,
            )
        else:
            validated = self.router.validate_account_capability_evidence(
                target_ref,
                capability_result,
                require_live_evidence=True,
                max_age_seconds=max_age_seconds,
                require_thinking_high_selected=eff_req_high_sel,
                require_thinking_high_available=eff_req_high_avail,
                require_neon_selected=eff_req_neon_sel,
                require_attachment_ready=eff_req_attach,
                prior_mode_evidence=prior_mode_evidence,
                expected_browser_profile=expected_browser_profile,
                current_browser_profile=eff_cur_prof,
                expected_session_id=expected_session_id,
                current_session_id=eff_cur_sess,
                expected_run_id=expected_run_id,
                current_run_id=eff_cur_run,
            )

        with self._lock:
            self.capability_result = validated
            is_authorized = bool(
                validated.status == AccountCapabilityStatus.READY
                and validated.is_ready
                and validated.is_live
            )
            self.capability_verified = is_authorized
            if is_authorized:
                self.capability_inspection_only = False
            return validated

    def rotate_or_failover(
        self,
        reason: str,
        is_auth_error: bool = False,
    ) -> Optional[Tuple[str, Path]]:
        """
        Rotates or fails over to the next available healthy account.
        1. If is_auth_error, marks the currently active account as AUTH_REQUIRED in the router.
        2. Releases the currently active account slot immediately.
        3. Acquires the next available healthy account from the router and registers ownership.
        Returns (new_account_id, new_profile_path) or None if no healthy accounts are available.
        """
        with self._lock:
            old_acc_id = self.active_account.account_id if self.active_account else None
            if old_acc_id:
                if is_auth_error:
                    self.router.mark_account_unhealthy(
                        account_id=old_acc_id,
                        reason=f"Gemini authentication failure for {self.video_id}: {reason}",
                        health_state=AccountHealthState.AUTH_REQUIRED,
                    )
                self._release_account_internal(old_acc_id)

            if not self.router.has_available_healthy_account():
                return None

            self.capability_verified = False
            self.capability_result = None
            req_cap = bool(getattr(self, "_require_capability_preflight", False))
            cap_ev = getattr(self, "_capability_evidence", None)
            req_live = bool(getattr(self, "_require_live_capability", True))
            max_age = float(getattr(self, "_max_capability_age_seconds", DEFAULT_CAPABILITY_EVIDENCE_MAX_AGE_SECONDS))
            defer_cap = bool(getattr(self, "_defer_capability_to_session", False))
            enforce_filter = bool(cap_ev is not None or (req_cap and not defer_cap))

            try:
                next_acc = self.router.get_next_available_account(
                    video_id=self.video_id,
                    run_id=self.run_id,
                    require_verified_capability=enforce_filter,
                    capability_evidence=cap_ev,
                    require_live_capability=req_live,
                    max_capability_age_seconds=max_age,
                    require_thinking_high_selected=self._require_thinking_high_selected,
                    require_thinking_high_available=self._require_thinking_high_available,
                    require_neon_selected=self._require_neon_selected,
                    require_attachment_ready=self._require_attachment_ready,
                )
                if enforce_filter:
                    val_res = self.router.validate_account_capability_evidence(
                        next_acc,
                        cap_ev,
                        require_live_evidence=req_live,
                        max_age_seconds=max_age,
                        require_thinking_high_selected=self._require_thinking_high_selected,
                        require_thinking_high_available=self._require_thinking_high_available,
                        require_neon_selected=self._require_neon_selected,
                        require_attachment_ready=self._require_attachment_ready,
                    )
                    if val_res.status != AccountCapabilityStatus.READY or not val_res.is_ready:
                        next_acc.total_generations = max(0, next_acc.total_generations - 1)
                        self.router.release_account(next_acc.account_id, success=False, error_msg=val_res.reason)
                        logger.warning(f"[ACCOUNT_SESSION] Failover rejected unconfirmed account {next_acc.account_id}: {val_res.reason}")
                        return None
                    self.capability_verified = True
                    self.capability_result = val_res
                    self.capability_inspection_only = False
                else:
                    self.capability_inspection_only = bool(req_cap and defer_cap)

                self.owned_account_ids.add(next_acc.account_id)
                self.active_account = next_acc
                lease = GeminiAccountLease(
                    slot_id=next_acc.slot,
                    account_id=next_acc.account_id,
                    profile_dir=next_acc.profile_path,
                    health_state=next_acc.health_state,
                    video_id=self.video_id,
                )
                self.active_lease = lease

                logger.info(
                    f"\n[FORENSIC][ACCOUNT_ROTATED]\n"
                    f"old_account={old_acc_id}\n"
                    f"new_account={next_acc.account_id}\n"
                    f"new_profile_dir={next_acc.profile_path}\n"
                    f"video_id={self.video_id}\n"
                    f"lease_id={lease.lease_id}\n"
                    f"reason={reason}"
                )
                return next_acc.account_id, next_acc.profile_path
            except (NoHealthyGeminiAccountsError, TimeoutError) as exc:
                logger.warning(f"[ACCOUNT_SESSION] Failover exhausted for {self.video_id}: {exc}")
                return None
            except Exception as exc:
                logger.error(f"[ACCOUNT_SESSION] Unexpected error during failover for {self.video_id}: {exc}")
                return None

    def release_specific(self, account_id: str) -> None:
        """Release a specific owned account slot."""
        with self._lock:
            self._release_account_internal(account_id)

    def _release_account_internal(self, account_id: str) -> None:
        """Internal lock-held account release."""
        if account_id in self.owned_account_ids:
            self.owned_account_ids.discard(account_id)
            self.router.release_account(account_id)
            logger.info(
                f"\n[ACCOUNT_SESSION][RELEASED]\nvideo_id={self.video_id}\naccount={account_id}\nremaining_owned={list(self.owned_account_ids)}"
            )
        if self.active_account and self.active_account.account_id == account_id:
            self.active_account = None

    def release_all(self) -> None:
        """Release all accounts currently owned by this session."""
        with self._lock:
            remaining = list(self.owned_account_ids)
            for acc_id in remaining:
                self._release_account_internal(acc_id)
            self.owned_account_ids.clear()
            self.active_account = None

    def release(self) -> None:
        """Alias for release_all."""
        self.release_all()



# ---------------------------------------------------------------------------
# Global Singleton Router Instance
# ---------------------------------------------------------------------------
_GLOBAL_ROUTER: Optional[GeminiAccountRouter] = None
_ROUTER_LOCK = threading.Lock()
DEFAULT_CONFIGURED_GEMINI_ACCOUNT_COUNT: int = 4


def get_global_account_router(max_slots: int = MAX_CONCURRENT_IMAGE_GENERATIONS) -> GeminiAccountRouter:
    """
    Retrieve or initialize the global singleton GeminiAccountRouter.
    Always registers at least all 4 configured Gemini accounts (ACCOUNT_1..ACCOUNT_4)
    even when a caller requests lower concurrency (e.g. max_slots=1).
    """
    global _GLOBAL_ROUTER
    effective_slots = max(DEFAULT_CONFIGURED_GEMINI_ACCOUNT_COUNT, int(max_slots or MAX_CONCURRENT_IMAGE_GENERATIONS))
    with _ROUTER_LOCK:
        if _GLOBAL_ROUTER is None:
            _GLOBAL_ROUTER = GeminiAccountRouter(max_slots=effective_slots)
        return _GLOBAL_ROUTER


def reset_global_account_router(max_slots: int = MAX_CONCURRENT_IMAGE_GENERATIONS) -> GeminiAccountRouter:
    """Reset the global account router state with all configured accounts registered."""
    global _GLOBAL_ROUTER
    effective_slots = max(DEFAULT_CONFIGURED_GEMINI_ACCOUNT_COUNT, int(max_slots or MAX_CONCURRENT_IMAGE_GENERATIONS))
    with _ROUTER_LOCK:
        _GLOBAL_ROUTER = GeminiAccountRouter(max_slots=effective_slots)
        return _GLOBAL_ROUTER

