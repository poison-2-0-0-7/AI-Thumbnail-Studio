"""
modules/control_center/diagnostic_export/redaction.py
===================================================
Centralized, defense-in-depth export redaction layer for TAI Diagnostic Exports.

Guarantees that sensitive credentials, tokens, browser cookies, DPAPI secrets,
private keys, unnecessary personal information, and full email bodies / private
mailbox content can NEVER leak into exported JSON, Markdown, logs, stack traces,
or archive filenames, while preserving useful non-secret diagnostic identifiers
and sanitized error context.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple


REDACTED_PLACEHOLDER = "[REDACTED]"
REDACTED_BODY_PLACEHOLDER = "[REDACTED_EMAIL_BODY]"
REDACTED_PATH_USER = "[REDACTED_USER]"

# Sensitive JSON/dict keys (normalized lowercase). Any matching key has its value
# replaced (or deeply masked) before serialization.
_SENSITIVE_EXACT_KEYS: frozenset[str] = frozenset({
    "password",
    "passwd",
    "pwd",
    "pass",
    "titan_password",
    "titan_app_password",
    "titan_imap_password",
    "app_password",
    "imap_password",
    "smtp_password",
    "password_hash",
    "salt",
    "secret",
    "secret_key",
    "signing_key",
    "client_secret",
    "api_key",
    "apikey",
    "x_api_key",
    "gemini_api_key",
    "groq_api_key",
    "youtube_api_key",
    "openai_api_key",
    "ois_api_key",
    "bot_token",
    "telegram_bot_token",
    "telegram_approval_bot_token",
    "telegram_commander_bot_token",
    "telegram_progress_bot_token",
    "telegram_results_bot_token",
    "access_token",
    "refresh_token",
    "id_token",
    "oauth_token",
    "auth_token",
    "csrf_token",
    "session_token",
    "session_id",
    "x_tai_auth_token",
    "x_csrf_token",
    "tai_csrf",
    "authorization",
    "cookie",
    "cookies",
    "set_cookie",
    "raw_cookies",
    "dpapi",
    "dpapi_blob",
    "encrypted_password",
    "encrypted_secret",
    "ciphertext",
    "cipher_text",
    "auth_reference",
    "private_key",
    "totp",
    "totp_secret",
    "recovery_email",
    "personal_email",
    "phone",
    "phone_number",
    "mobile",
    "ssn",
    "credentials",
    "credential",
})

# Keys that represent email/mailbox body payloads that must NEVER be exported.
_SENSITIVE_BODY_KEYS: frozenset[str] = frozenset({
    "message_body",
    "email_body",
    "raw_body",
    "html_body",
    "plain_body",
    "plain_text_body",
    "body_text",
    "body_html",
    "raw_mime",
    "raw_rfc822",
    "mime_bytes",
    "mailbox_content",
    "mailbox_messages",
    "inbox_messages",
    "fetched_raw_bytes",
})

# Key substrings indicating a secret unless explicitly exempted as non-secret metadata.
_SENSITIVE_KEY_SUBSTRINGS: Tuple[str, ...] = (
    "password",
    "passwd",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "oauth_token",
    "auth_token",
    "csrf_token",
    "session_token",
    "client_secret",
    "private_key",
    "signing_key",
    "secret_key",
    "dpapi",
    "totp",
    "cookie",
    "recovery_email",
)

# Keys whose values are non-secret metadata/status despite matching substrings
# (for example, cookie existence booleans or SHA-256 hashes or counts).
_SAFE_METADATA_KEYS: frozenset[str] = frozenset({
    "has_cookies",
    "cookies_present",
    "cookies_valid",
    "has_google_auth_cookies",
    "cookie_check_status",
    "password_configured",
    "has_password",
    "credential_source",
    "credential_status",
    "credentials_present",
    "prompt_sha256",
    "original_prompt_sha256",
    "original_thumbnail_sha256",
    "title_sha256",
    "submitted_payload_sha256",
    "raw_image_sha256",
    "normalized_image_sha256",
    "cleaned_image_sha256",
    "before_after_sha256",
    "youtube_mockup_sha256",
    "cleaned_thumbnail_sha256",
    "sha256",
    "sha256_checksum",
    "bundle_sha256",
    "fetched_body_hash",
    "token_count",
    "tokens_used",
    "selection_token",
    "master_prompt_sha256",
})

# Keys that contain email addresses which should be domain-preservingly masked
# rather than leaked raw as PII, while keeping email_domain/status useful.
_EMAIL_ADDRESS_KEYS: frozenset[str] = frozenset({
    "email",
    "creator_email",
    "recipient_email",
    "channel_email",
    "titan_sender",
    "titan_email",
    "titan_sender_email",
    "search_account_email",
    "original_email",
    "discovered_email",
    "effective_email",
    "all_emails",
    "account_email",
    "sender_email",
    "from_email",
    "to_email",
    "fetched_to",
    "fetched_from",
})

# Environment variable prefixes/names that contain runtime secrets.
_SECRET_ENV_NAMES: Tuple[str, ...] = (
    "TITAN_PASSWORD",
    "TITAN_APP_PASSWORD",
    "TITAN_IMAP_PASSWORD",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "YOUTUBE_API_KEY",
    "OPENAI_API_KEY",
    "OIS_API_KEY",
    "DEFAULT_OIS_API_KEY",
    "GMAIL_ACCESS_TOKEN",
    "GMAIL_REFRESH_TOKEN",
    "GOOGLE_CLIENT_SECRET",
    "TELEGRAM_APPROVAL_BOT_TOKEN",
    "TELEGRAM_COMMANDER_BOT_TOKEN",
    "TELEGRAM_PROGRESS_BOT_TOKEN",
    "TELEGRAM_RESULTS_BOT_TOKEN",
    "CONTROL_CENTER_AUTH_TOKEN",
    "CONTROL_CENTER_CSRF_TOKEN",
    "TAI_AUTH_TOKEN",
    "SECRET_KEY",
)

# Regex rules applied to every exported string, log line, stack trace, and filename.
_PEM_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 _-]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 _-]*PRIVATE KEY-----",
    re.IGNORECASE,
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(Authorization|X-TAI-Auth-Token|X-CSRF-Token|X-OIS-API-KEY|X-API-Key)\s*[:=]\s*(?:Bearer\s+)?([^\s,;\"'<>\]\}]{4,})"
)
_COOKIE_HEADER_RE = re.compile(
    r"(?i)\b(Cookie|Set-Cookie)\s*:\s*([^\r\n]+)"
)
_NAMED_COOKIE_PAIR_RE = re.compile(
    r"(?i)\b(tai_csrf|SID|HSID|SSID|APISID|SAPISID|NID|__Secure-1PSID|__Secure-3PSID|__Secure-1PSIDTS|__Secure-3PSIDTS|session_id|connect\.sid|JSESSIONID)\s*=\s*([^;\s,\"'&\r\n]+)"
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|titan_password|titan_app_password|titan_imap_password|"
    r"api_key|apikey|gemini_api_key|groq_api_key|youtube_api_key|openai_api_key|ois_api_key|"
    r"access_token|refresh_token|id_token|oauth_token|auth_token|csrf_token|session_token|"
    r"client_secret|private_key|secret_key|signing_key|totp|totp_secret|dpapi_blob|encrypted_password|"
    r"bot_token|secret)\b"
    r"(\s*[:=]\s*)(['\"]?)([^\s,;\"'&\)\]\}\r\n]+)\3"
)
_URL_CRED_RE = re.compile(
    r"(https?|imaps?|smtps?)://([^:/@\s]+):([^/@\s]+)@",
    re.IGNORECASE,
)
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:api_key|apikey|key|token|access_token|refresh_token|auth|secret|password|session)=)([^&\s#\"']+)",
    re.IGNORECASE,
)
_GOOGLE_API_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")
_GOOGLE_OAUTH_RE = re.compile(r"\bya29\.[0-9A-Za-z_.-]{20,}\b")
_GOOGLE_REFRESH_RE = re.compile(r"\b1//[0-9A-Za-z_-]{20,}\b")
_GROQ_KEY_RE = re.compile(r"\bgsk_[0-9A-Za-z]{20,}\b")
_OPENAI_KEY_RE = re.compile(r"\bsk-(?:proj-)?[0-9A-Za-z_-]{16,}\b")
_GITHUB_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[0-9A-Za-z]{20,}\b")
_SLACK_TOKEN_RE = re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")
_TELEGRAM_TOKEN_RE = re.compile(r"\b\d{8,12}:[0-9A-Za-z_-]{30,}\b")
_JWT_RE = re.compile(r"\beyJ[0-9A-Za-z_-]{8,}\.eyJ[0-9A-Za-z_-]{8,}\.[0-9A-Za-z_-]{8,}\b")
_DPAPI_B64_RE = re.compile(r"\bAQAAANCMnd8[0-9A-Za-z+/=]{16,}\b")
_OTPAUTH_RE = re.compile(r"otpauth://[^\s\"'<>]+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9_.+-]{1,64})@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\b")
_WIN_USER_PATH_RE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)([^\\/\r\n\"']+)", re.IGNORECASE)
_POSIX_USER_PATH_RE = re.compile(r"(/home/|/Users/)([^/\r\n\"']+)")
_PHONE_INTL_RE = re.compile(r"(?<!\w)(\+91[\s\-]?[6-9]\d{9}|\+\d{1,3}[\s\-]\d{3,4}[\s\-]\d{4,6})(?!\w)")


def mask_email_address(email: Optional[str]) -> str:
    """
    Mask an email address deterministically while preserving domain context
    (e.g. 'yashasvi.official1110@gmail.com' -> 'ya***0@gmail.com').
    Returns empty string if input is empty; preserves already-masked strings.
    """
    if not email:
        return ""
    raw = str(email).strip()
    if "@" not in raw:
        return raw
    local, domain = raw.split("@", 1)
    if "*" in local or "•" in local or "[REDACTED" in raw:
        return raw
    if len(local) <= 1:
        masked_local = "*"
    elif len(local) == 2:
        masked_local = f"{local[0]}*"
    elif len(local) <= 4:
        masked_local = f"{local[0]}***{local[-1]}"
    else:
        masked_local = f"{local[:2]}***{local[-1]}"
    return f"{masked_local}@{domain}"


def extract_email_domain(email: Optional[str]) -> Optional[str]:
    """Return lowercase email domain without local-part PII."""
    if not email or "@" not in str(email):
        return None
    dom = str(email).strip().split("@", 1)[1].strip().lower()
    return dom or None


@dataclass
class RedactionStats:
    """Audit counters recording redactions performed without exposing secret values."""
    redacted_fields: int = 0
    redacted_patterns: int = 0
    redacted_emails: int = 0
    redacted_filenames: int = 0
    excluded_sensitive_files: int = 0

    def to_dict(self) -> Dict[str, int]:
        return {
            "redacted_fields": self.redacted_fields,
            "redacted_patterns": self.redacted_patterns,
            "redacted_emails": self.redacted_emails,
            "redacted_filenames": self.redacted_filenames,
            "excluded_sensitive_files": self.excluded_sensitive_files,
        }


def collect_runtime_secret_literals(extra_secrets: Optional[Iterable[Optional[str]]] = None) -> List[str]:
    """
    Gather known runtime secret values transiently in memory so exact literal matches
    are always scrubbed from exported payloads, traces, and logs.
    Never persists or exposes the returned literals.
    """
    secrets_set: Set[str] = set()
    for name in _SECRET_ENV_NAMES:
        val = os.environ.get(name)
        if val and len(val.strip()) >= 4:
            secrets_set.add(val.strip())

    for k, v in os.environ.items():
        ku = str(k).upper()
        if any(tok in ku for tok in ("PASSWORD", "SECRET", "API_KEY", "TOKEN", "_TOTP")) and v and len(v.strip()) >= 4:
            secrets_set.add(v.strip())

    # Include Control Center in-process tokens if imported
    try:
        from modules.control_center.api_routes import CONTROL_CENTER_AUTH_TOKEN, CONTROL_CENTER_CSRF_TOKEN
        for tok in (CONTROL_CENTER_AUTH_TOKEN, CONTROL_CENTER_CSRF_TOKEN):
            if tok and len(str(tok).strip()) >= 4:
                secrets_set.add(str(tok).strip())
    except Exception:
        pass

    # Include default OIS dev key token if set
    try:
        from modules.ois_client import DEFAULT_OIS_API_KEY
        if DEFAULT_OIS_API_KEY and len(DEFAULT_OIS_API_KEY) >= 4:
            secrets_set.add(DEFAULT_OIS_API_KEY)
    except Exception:
        pass

    if extra_secrets:
        for sec in extra_secrets:
            if sec and isinstance(sec, str) and len(sec.strip()) >= 4:
                secrets_set.add(sec.strip())

    # Longest first so substring matches don't leave partial fragments
    return sorted(secrets_set, key=len, reverse=True)


class DiagnosticRedactor:
    """
    Centralized recursive redactor for JSON objects, logs, exception tracebacks,
    Markdown text, and archive filenames.
    """

    def __init__(
        self,
        extra_secrets: Optional[Iterable[Optional[str]]] = None,
        mask_emails: bool = True,
        mask_user_paths: bool = True,
        include_runtime_env_secrets: bool = True,
    ) -> None:
        self.mask_emails = mask_emails
        self.mask_user_paths = mask_user_paths
        self._literal_secrets: List[str] = (
            collect_runtime_secret_literals(extra_secrets)
            if include_runtime_env_secrets
            else sorted({s.strip() for s in (extra_secrets or []) if s and len(s.strip()) >= 4}, key=len, reverse=True)
        )
        self.stats = RedactionStats()

    def register_secret(self, secret: Optional[str]) -> None:
        """Register an additional literal secret to scrub in subsequent redaction calls."""
        if secret and isinstance(secret, str):
            clean = secret.strip()
            if len(clean) >= 4 and clean not in self._literal_secrets:
                self._literal_secrets.append(clean)
                self._literal_secrets.sort(key=len, reverse=True)

    @staticmethod
    def _norm_key(key: Any) -> str:
        return re.sub(r"[^a-z0-9]+", "_", str(key or "").strip().lower()).strip("_")

    def _is_sensitive_key(self, key: Any) -> bool:
        nk = self._norm_key(key)
        if not nk or nk in _SAFE_METADATA_KEYS:
            return False
        if nk in _SENSITIVE_EXACT_KEYS:
            return True
        if nk.endswith("_hash") and "password" not in nk:
            return False
        if nk.endswith("_count") or nk.endswith("_present") or nk.endswith("_configured") or nk.endswith("_status"):
            return False
        return any(sub in nk for sub in _SENSITIVE_KEY_SUBSTRINGS)

    def _is_body_key(self, key: Any) -> bool:
        nk = self._norm_key(key)
        return nk in _SENSITIVE_BODY_KEYS

    def _is_email_key(self, key: Any) -> bool:
        nk = self._norm_key(key)
        return nk in _EMAIL_ADDRESS_KEYS

    def redact_text(self, text: Optional[str], *, mask_emails: Optional[bool] = None) -> str:
        """Redact secrets, tokens, cookies, DPAPI blobs, private keys, and PII in arbitrary text."""
        if text is None:
            return ""
        s = str(text)
        if not s:
            return s

        do_mask_emails = self.mask_emails if mask_emails is None else mask_emails

        # 1. Exact runtime secret literals first
        for sec in self._literal_secrets:
            if sec in s:
                s = s.replace(sec, REDACTED_PLACEHOLDER)
                self.stats.redacted_patterns += 1

        # 2. Structural & pattern-based redactions
        for pattern, repl in (
            (_PEM_KEY_RE, REDACTED_PLACEHOLDER),
            (_AUTH_HEADER_RE, lambda m: f"{m.group(1)}: {REDACTED_PLACEHOLDER}"),
            (_COOKIE_HEADER_RE, lambda m: f"{m.group(1)}: {REDACTED_PLACEHOLDER}"),
            (_NAMED_COOKIE_PAIR_RE, lambda m: f"{m.group(1)}={REDACTED_PLACEHOLDER}"),
            (_KV_SECRET_RE, lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED_PLACEHOLDER}{m.group(3)}"),
            (_URL_CRED_RE, lambda m: f"{m.group(1)}://{REDACTED_PLACEHOLDER}:{REDACTED_PLACEHOLDER}@"),
            (_QUERY_SECRET_RE, lambda m: f"{m.group(1)}{REDACTED_PLACEHOLDER}"),
            (_GOOGLE_API_KEY_RE, REDACTED_PLACEHOLDER),
            (_GOOGLE_OAUTH_RE, REDACTED_PLACEHOLDER),
            (_GOOGLE_REFRESH_RE, REDACTED_PLACEHOLDER),
            (_GROQ_KEY_RE, REDACTED_PLACEHOLDER),
            (_OPENAI_KEY_RE, REDACTED_PLACEHOLDER),
            (_GITHUB_TOKEN_RE, REDACTED_PLACEHOLDER),
            (_SLACK_TOKEN_RE, REDACTED_PLACEHOLDER),
            (_TELEGRAM_TOKEN_RE, REDACTED_PLACEHOLDER),
            (_JWT_RE, REDACTED_PLACEHOLDER),
            (_DPAPI_B64_RE, REDACTED_PLACEHOLDER),
            (_OTPAUTH_RE, f"otpauth://{REDACTED_PLACEHOLDER}"),
            (_PHONE_INTL_RE, REDACTED_PLACEHOLDER),
        ):
            new_s, count = pattern.subn(repl, s)
            if count:
                s = new_s
                self.stats.redacted_patterns += count

        # 3. Mask OS username in local home paths
        if self.mask_user_paths:
            s, c_win = _WIN_USER_PATH_RE.subn(lambda m: f"{m.group(1)}{REDACTED_PATH_USER}", s)
            s, c_pos = _POSIX_USER_PATH_RE.subn(lambda m: f"{m.group(1)}{REDACTED_PATH_USER}", s)
            self.stats.redacted_patterns += (c_win + c_pos)

        # 4. Mask emails (preserving domain for diagnostics)
        if do_mask_emails and "@" in s:
            def _mask_match(m: re.Match[str]) -> str:
                full = m.group(0)
                # Preserve non-PII synthetic message-id domain tokens like <tai-RUN_ID@aithumbnailstudio.in>
                if full.lower().startswith("tai-") and "@aithumbnailstudio.in" in full.lower():
                    return full
                self.stats.redacted_emails += 1
                return mask_email_address(full)
            s = _EMAIL_RE.sub(_mask_match, s)

        return s

    def redact_filename(self, filename: str) -> str:
        """
        Sanitize an archive-relative path or filename so no secret token, password,
        email address, cookie value, or path traversal can appear in ZIP entry names.
        """
        raw = str(filename or "").replace("\\", "/")
        parts = [p for p in raw.split("/") if p not in ("", ".", "..")]
        cleaned_parts: List[str] = []
        changed = False
        for part in parts:
            orig = part
            # Scrub sensitive filename tokens and emails
            sanitized = self.redact_text(part, mask_emails=True)
            low = sanitized.lower()
            if any(
                tok in low
                for tok in (
                    "cookie",
                    "dpapi",
                    "private_key",
                    "secret",
                    "password",
                    "vault",
                    "credential",
                    "api_key",
                    "apikey",
                    "access_token",
                    "refresh_token",
                    "auth_token",
                    "csrf_token",
                    "session_token",
                    "bearer",
                )
            ):
                stem = Path(sanitized).stem
                suffix = Path(sanitized).suffix
                sanitized = f"[REDACTED_FILE_{abs(hash(stem)) % 10000:04d}]{suffix}"
            # Keep characters safe for cross-platform ZIP archives
            sanitized = re.sub(r'[<>:"|?*\x00-\x1f]', "_", sanitized)
            if sanitized != orig:
                changed = True
            cleaned_parts.append(sanitized)
        if changed:
            self.stats.redacted_filenames += 1
        return "/".join(cleaned_parts) or "redacted_entry"

    def redact_value(self, value: Any, key_hint: Optional[str] = None, _depth: int = 0) -> Any:
        """Recursively redact nested dictionaries, lists, tuples, and strings."""
        if _depth > 32:
            return "[REDACTED_MAX_DEPTH]"

        if key_hint is not None:
            if self._is_body_key(key_hint):
                self.stats.redacted_fields += 1
                if isinstance(value, str) and value:
                    return f"{REDACTED_BODY_PLACEHOLDER} (length={len(value)})"
                return REDACTED_BODY_PLACEHOLDER
            if self._is_sensitive_key(key_hint):
                # Allow benign booleans/ints like has_cookies=True, keep strings/dicts/lists redacted
                if isinstance(value, bool) or value is None:
                    return value
                self.stats.redacted_fields += 1
                return REDACTED_PLACEHOLDER
            if self._is_email_key(key_hint):
                if isinstance(value, str):
                    if not value.strip() or value.strip().lower() in ("not found", "not selected", "none", "n/a"):
                        return value
                    self.stats.redacted_emails += 1
                    return mask_email_address(value)
                if isinstance(value, list):
                    out = []
                    for item in value:
                        if isinstance(item, str):
                            self.stats.redacted_emails += 1
                            out.append(mask_email_address(item))
                        else:
                            out.append(self.redact_value(item, _depth=_depth + 1))
                    return out

        if isinstance(value, dict):
            redacted_dict: Dict[str, Any] = {}
            for k, v in value.items():
                k_str = self.redact_text(str(k)) if isinstance(k, str) else str(k)
                redacted_dict[k_str] = self.redact_value(v, key_hint=str(k), _depth=_depth + 1)
            return redacted_dict

        if isinstance(value, list):
            return [self.redact_value(item, key_hint=key_hint, _depth=_depth + 1) for item in value]

        if isinstance(value, tuple):
            return [self.redact_value(item, key_hint=key_hint, _depth=_depth + 1) for item in value]

        if isinstance(value, set):
            return [self.redact_value(item, key_hint=key_hint, _depth=_depth + 1) for item in sorted(value, key=str)]

        if isinstance(value, bytes):
            self.stats.redacted_fields += 1
            return f"[REDACTED_BINARY bytes={len(value)}]"

        if isinstance(value, Path):
            return self.redact_text(str(value))

        if isinstance(value, str):
            return self.redact_text(value)

        return value

    def redact_json(self, payload: Any) -> Any:
        """Alias for recursive JSON payload redaction."""
        return self.redact_value(payload)
