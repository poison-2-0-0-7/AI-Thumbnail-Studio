"""
modules/titan_account_manager.py
=================================

Persistent Titan Email Account Manager & Dynamic TAI Sender Selection.

Architectural Guarantees:
1. Dynamic Scaling: Supports arbitrary number of Titan accounts (1, 2, 5, 10, 50+) with zero code modification.
2. Zero Plaintext Passwords: Credential references stored securely; passwords never exposed in UI, logs, or JSON reports.
3. Strict Account Status Lifecycle: READY, AUTH_REQUIRED, AUTHENTICATION_FAILED, DISABLED, CONNECTION_ERROR, REMOVED.
   Only (enabled == True and status == "READY") accounts are selectable for production runs.
4. Run-Scoped Immutability: Selected Titan account remains fixed for the entire production cohort run.
5. Mailbox Authenticity: Drafts are created directly in the selected account's authentic Titan IMAP mailbox.
6. Non-Destructive Migration: Automatically discovers and registers existing .env configurations without invalidating sessions.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import imaplib
import json
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.config import (
    PROJECT_ROOT,
    TITAN_ACCOUNTS_REGISTRY_PATH,
    TITAN_CREDENTIALS_VAULT_PATH,
    TITAN_DRAFTS_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
    TITAN_SOCKET_TIMEOUT,
)


# ---------------------------------------------------------------------------
# Account Status Enum
# ---------------------------------------------------------------------------

class TitanAccountStatus(str, Enum):
    """Lifecycle status of a configured Titan email account."""
    READY = "READY"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    DISABLED = "DISABLED"
    CONNECTION_ERROR = "CONNECTION_ERROR"
    REMOVED = "REMOVED"


# ---------------------------------------------------------------------------
# Account Dataclass
# ---------------------------------------------------------------------------

@dataclass
class TitanAccount:
    """Registered Titan email account metadata entity."""
    id: str
    email: str
    display_name: str
    enabled: bool = True
    status: TitanAccountStatus = TitanAccountStatus.AUTH_REQUIRED
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    last_verified_at: Optional[str] = None
    auth_reference: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_usable(self) -> bool:
        """Determines if the account is admitted for production drafting."""
        st = self.status.value if isinstance(self.status, TitanAccountStatus) else str(self.status)
        return self.enabled and (st == TitanAccountStatus.READY.value)

    def to_dict(self) -> Dict[str, Any]:
        st = self.status.value if isinstance(self.status, TitanAccountStatus) else str(self.status)
        return {
            "id": self.id,
            "email": self.email,
            "display_name": self.display_name,
            "enabled": self.enabled,
            "status": st,
            "created_at": self.created_at,
            "last_verified_at": self.last_verified_at,
            "auth_reference": self.auth_reference,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> TitanAccount:
        raw_status = data.get("status", TitanAccountStatus.AUTH_REQUIRED.value)
        try:
            status_enum = TitanAccountStatus(raw_status)
        except ValueError:
            status_enum = TitanAccountStatus.AUTH_REQUIRED

        return cls(
            id=str(data.get("id", "")),
            email=str(data.get("email", "")).strip().lower(),
            display_name=str(data.get("display_name") or data.get("email") or "Titan Account"),
            enabled=bool(data.get("enabled", True)),
            status=status_enum,
            created_at=str(data.get("created_at") or datetime.now(timezone.utc).isoformat()),
            last_verified_at=data.get("last_verified_at"),
            auth_reference=str(data.get("auth_reference", "")),
            metadata=dict(data.get("metadata") or {}),
        )

    def __repr__(self) -> str:
        st = self.status.value if isinstance(self.status, TitanAccountStatus) else str(self.status)
        return f"<TitanAccount id='{self.id}' email='{self.email}' status='{st}' enabled={self.enabled}>"


# ---------------------------------------------------------------------------
# Windows DPAPI Ctypes Engine
# ---------------------------------------------------------------------------

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _dpapi_encrypt(plaintext: str, description: str = "TAI Titan Credential") -> str:
    """
    Encrypt plaintext string using Windows DPAPI (CryptProtectData).
    Returns Base64-encoded ciphertext bound to the current Windows user security context.
    """
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI credential encryption is only supported on Windows.")
    if not plaintext:
        return ""

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    raw_data = plaintext.encode("utf-8")
    in_blob = _DATA_BLOB(len(raw_data), ctypes.cast(ctypes.create_string_buffer(raw_data), ctypes.POINTER(ctypes.c_byte)))
    out_blob = _DATA_BLOB()

    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    success = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        description,
        None,
        None,
        None,
        0x1,
        ctypes.byref(out_blob),
    )
    if not success:
        raise ctypes.WinError()

    try:
        encrypted_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return base64.b64encode(encrypted_bytes).decode("ascii")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_decrypt(ciphertext_b64: str) -> str:
    """
    Decrypt Base64-encoded DPAPI ciphertext using Windows DPAPI (CryptUnprotectData).
    Returns UTF-8 plaintext string.
    """
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI credential decryption is only supported on Windows.")
    if not ciphertext_b64:
        return ""

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    raw_data = base64.b64decode(ciphertext_b64.encode("ascii"))
    in_blob = _DATA_BLOB(len(raw_data), ctypes.cast(ctypes.create_string_buffer(raw_data), ctypes.POINTER(ctypes.c_byte)))
    out_blob = _DATA_BLOB()

    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    success = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(out_blob),
    )
    if not success:
        raise ctypes.WinError()

    try:
        decrypted_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return decrypted_bytes.decode("utf-8")
    finally:
        kernel32.LocalFree(out_blob.pbData)


# ---------------------------------------------------------------------------
# LEGACY MIGRATION DECODER ONLY (Isolated; NEVER used for new writes)
# ---------------------------------------------------------------------------
_LEGACY_XOR_SALT_V1 = b"tai_titan_secret_v1_salt_92834"

def _legacy_xor_decode(encoded: str) -> Optional[str]:
    """
    Decodes legacy XOR-obfuscated credential strings ONLY for migration to DPAPI.
    NEVER call this function for new credentials.
    """
    if not encoded:
        return None
    try:
        raw = base64.b64decode(encoded.encode("ascii"))
        orig = bytearray()
        for i, b in enumerate(raw):
            k = _LEGACY_XOR_SALT_V1[i % len(_LEGACY_XOR_SALT_V1)]
            orig.append(b ^ k)
        return orig.decode("utf-8")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Secure Credential Vault (Windows DPAPI)
# ---------------------------------------------------------------------------

class TitanCredentialVault:
    """
    Secure file-backed credential storage for Titan account passwords using Windows DPAPI.
    Guarantees that stored credentials cannot be decrypted without the user's Windows security context.
    """

    def __init__(self, vault_path: Optional[Path] = None) -> None:
        self.vault_path = vault_path or TITAN_CREDENTIALS_VAULT_PATH
        self._lock = threading.RLock()

    def _load_vault(self) -> Dict[str, Any]:
        """
        Loads the vault file, handling schema version 1 and 2 transparently,
        and automatically migrating any legacy XOR entries to DPAPI.
        """
        with self._lock:
            if not self.vault_path.exists():
                return {"version": 2, "entries": {}}
            try:
                data = json.loads(self.vault_path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning(f"[TITAN_VAULT] Could not parse vault JSON: {exc}")
                return {"version": 2, "entries": {}}

            entries: Dict[str, Dict[str, str]] = {}
            needs_migration_save = False

            if isinstance(data, dict) and "entries" in data and isinstance(data["entries"], dict):
                # Version 2 format
                raw_entries = data["entries"]
                for acc_id, val in raw_entries.items():
                    if isinstance(val, dict) and "format" in val and "data" in val:
                        entries[acc_id] = val
                    elif isinstance(val, str):
                        # Flat string inside v2
                        entries[acc_id] = {"format": "legacy_xor", "data": val}
                        needs_migration_save = True
            elif isinstance(data, dict):
                # Legacy version 1 format: { "account_id": "legacy_xor_base64" }
                for acc_id, val in data.items():
                    if isinstance(val, str):
                        entries[acc_id] = {"format": "legacy_xor", "data": val}
                        needs_migration_save = True
                    elif isinstance(val, dict) and "format" in val:
                        entries[acc_id] = val

            # Check and migrate any legacy entries to DPAPI
            migrated_any = False
            for acc_id, entry in list(entries.items()):
                fmt = entry.get("format", "legacy_xor")
                raw_payload = entry.get("data", "")
                if fmt == "legacy_xor" and raw_payload:
                    try:
                        plaintext = _legacy_xor_decode(raw_payload)
                        if plaintext:
                            dpapi_data = _dpapi_encrypt(plaintext)
                            entries[acc_id] = {"format": "dpapi", "data": dpapi_data}
                            migrated_any = True
                            # Immediately discard plaintext variable
                            del plaintext
                        else:
                            logger.warning(f"[TITAN_VAULT] Legacy XOR decode returned empty for {acc_id}; preserving legacy entry.")
                    except Exception as mig_exc:
                        logger.warning(f"[TITAN_VAULT] Migration of legacy credential failed for {acc_id}: {mig_exc}; preserving legacy entry.")

            vault_obj = {"version": 2, "entries": entries}
            if needs_migration_save or migrated_any:
                self._save_vault(vault_obj)

            return vault_obj

    def _save_vault(self, data: Dict[str, Any]) -> None:
        """Atomic write to vault file."""
        with self._lock:
            self.vault_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_p = self.vault_path.with_suffix(".tmp")
            tmp_p.write_text(json.dumps(data, indent=2), encoding="utf-8")
            if os.name == "nt":
                if self.vault_path.exists():
                    self.vault_path.unlink()
                tmp_p.rename(self.vault_path)
            else:
                tmp_p.replace(self.vault_path)

    def store_credential(self, account_id: str, password: str) -> str:
        """
        Store password for account using Windows DPAPI and return auth_reference.
        Every new write is strictly DPAPI (never XOR).
        """
        with self._lock:
            vault_obj = self._load_vault()
            ref_key = f"vault:{account_id}"
            dpapi_blob = _dpapi_encrypt(password)
            vault_obj["entries"][account_id] = {
                "format": "dpapi",
                "data": dpapi_blob,
            }
            self._save_vault(vault_obj)
            return ref_key

    def get_credential(
        self,
        auth_reference: str,
        account_id: Optional[str] = None,
        email: Optional[str] = None,
    ) -> Optional[str]:
        """
        Retrieve password using auth_reference, account_id, or email.
        Decodes using DPAPI (or legacy decoder if migration was deferred).
        """
        with self._lock:
            if not auth_reference:
                if account_id:
                    vault_obj = self._load_vault()
                    entries = vault_obj.get("entries", {})
                    if account_id in entries:
                        entry = entries[account_id]
                        fmt = entry.get("format", "dpapi")
                        data_b64 = entry.get("data", "")
                        if fmt == "dpapi":
                            try:
                                return _dpapi_decrypt(data_b64)
                            except Exception:
                                return None
                        elif fmt == "legacy_xor":
                            return _legacy_xor_decode(data_b64)
                env_pass = os.getenv("TITAN_PASSWORD") or os.getenv("TITAN_APP_PASSWORD") or os.getenv("TITAN_IMAP_PASSWORD")
                return env_pass or None

            if auth_reference.startswith("env:"):
                var_name = auth_reference.split("env:", 1)[1].strip()
                val = os.getenv(var_name)
                if val:
                    return val
                return None

            if auth_reference.startswith("vault:"):
                target_key = auth_reference.split("vault:", 1)[1].strip()
                vault_obj = self._load_vault()
                entries = vault_obj.get("entries", {})
                if target_key in entries:
                    entry = entries[target_key]
                    fmt = entry.get("format", "dpapi")
                    data_b64 = entry.get("data", "")
                    if fmt == "dpapi":
                        try:
                            return _dpapi_decrypt(data_b64)
                        except Exception as dec_exc:
                            logger.error(f"[TITAN_VAULT] DPAPI decryption failed for {target_key}: {dec_exc}")
                            return None
                    elif fmt == "legacy_xor":
                        return _legacy_xor_decode(data_b64)
                return None

            vault_obj = self._load_vault()
            entries = vault_obj.get("entries", {})
            target_key = account_id or auth_reference
            if target_key in entries:
                entry = entries[target_key]
                fmt = entry.get("format", "dpapi")
                data_b64 = entry.get("data", "")
                if fmt == "dpapi":
                    try:
                        return _dpapi_decrypt(data_b64)
                    except Exception as dec_exc:
                        logger.error(f"[TITAN_VAULT] DPAPI decryption failed for {target_key}: {dec_exc}")
                        return None
                elif fmt == "legacy_xor":
                    return _legacy_xor_decode(data_b64)

            # Fallback: check environment TITAN_PASSWORD / TITAN_APP_PASSWORD / TITAN_IMAP_PASSWORD
            env_pass = os.getenv("TITAN_PASSWORD") or os.getenv("TITAN_APP_PASSWORD") or os.getenv("TITAN_IMAP_PASSWORD")
            if env_pass:
                return env_pass

            return None

    def delete_credential(self, auth_reference: str, account_id: Optional[str] = None) -> bool:
        with self._lock:
            vault_obj = self._load_vault()
            entries = vault_obj.get("entries", {})
            target_key = None
            if auth_reference.startswith("vault:"):
                target_key = auth_reference.split("vault:", 1)[1].strip()
            elif account_id:
                target_key = account_id

            if target_key and target_key in entries:
                del entries[target_key]
                vault_obj["entries"] = entries
                self._save_vault(vault_obj)
                return True
            return False


# ---------------------------------------------------------------------------
# Titan Account Manager
# ---------------------------------------------------------------------------

class TitanAccountManager:
    """
    Centralized, persistent manager for Titan email accounts.
    Thread-safe, crash-resilient, and non-destructive.
    """

    def __init__(
        self,
        registry_path: Optional[Path] = None,
        vault_path: Optional[Path] = None,
        auto_migrate_legacy: bool = True,
    ) -> None:
        self.registry_path = registry_path or TITAN_ACCOUNTS_REGISTRY_PATH
        self.vault = TitanCredentialVault(vault_path=vault_path)
        self.auto_migrate_legacy = auto_migrate_legacy
        self._lock = threading.RLock()
        self._account_locks: Dict[str, threading.Lock] = {}
        self._accounts: Dict[str, TitanAccount] = {}
        self._selected_sender_id: Optional[str] = None
        self._last_loaded_mtime: float = 0.0
        self.load_registry()

    def _get_account_lock(self, account_id: str) -> threading.Lock:
        """Returns dedicated concurrency lock for a specific account identifier."""
        with self._lock:
            if account_id not in self._account_locks:
                self._account_locks[account_id] = threading.Lock()
            return self._account_locks[account_id]

    def _generate_account_id(self, email: str) -> str:
        """Generate a stable, unique internal account ID based on normalized email."""
        norm = email.strip().lower()
        hash_digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]
        clean_prefix = re.sub(r"[^a-zA-Z0-9_]", "_", norm.split("@")[0])[:12]
        return f"titan_acc_{clean_prefix}_{hash_digest}"

    def _reload_if_modified(self) -> None:
        """Reload registry from disk if the persistent file was modified by another process."""
        try:
            if self.registry_path.exists():
                mtime = self.registry_path.stat().st_mtime
                if mtime > self._last_loaded_mtime:
                    self.load_registry()
        except Exception:
            pass

    def load_registry(self) -> List[TitanAccount]:
        """Load registered accounts from persistent JSON file."""
        with self._lock:
            self._accounts.clear()
            if self.registry_path.exists() and self.registry_path.stat().st_size > 0:
                try:
                    self._last_loaded_mtime = self.registry_path.stat().st_mtime
                    data = json.loads(self.registry_path.read_text(encoding="utf-8"))
                    raw_list = data.get("accounts", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
                    for item in raw_list:
                        if isinstance(item, dict):
                            acc = TitanAccount.from_dict(item)
                            if acc.id:
                                self._accounts[acc.id] = acc
                    if isinstance(data, dict):
                        self._selected_sender_id = data.get("selected_sender_id") or data.get("selected_sender")
                except Exception as exc:
                    logger.warning(f"[TITAN_ACCOUNT_MGR] Error loading registry ({self.registry_path}): {exc}")

            # If empty or not yet migrated, attempt automatic migration of legacy environment configuration
            if not self._accounts and self.auto_migrate_legacy:
                self.migrate_legacy_env_account()

            return list(self._accounts.values())

    def save_registry(self) -> None:
        """Atomically persist registered accounts to JSON file."""
        with self._lock:
            self.registry_path.parent.mkdir(parents=True, exist_ok=True)
            selected_acc = self.get_account(self._selected_sender_id) if self._selected_sender_id else None
            payload = {
                "version": "1.0",
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "selected_sender_id": self._selected_sender_id,
                "selected_sender": selected_acc.email if selected_acc else None,
                "accounts": [acc.to_dict() for acc in self._accounts.values()],
            }
            tmp_p = self.registry_path.with_suffix(".tmp")
            tmp_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            if os.name == "nt":
                if self.registry_path.exists():
                    self.registry_path.unlink()
                tmp_p.rename(self.registry_path)
            else:
                tmp_p.replace(self.registry_path)
            try:
                self._last_loaded_mtime = self.registry_path.stat().st_mtime
            except Exception:
                pass

    def list_accounts(
        self,
        include_removed: bool = False,
        enabled_only: bool = False,
    ) -> List[TitanAccount]:
        """List all registered accounts with optional filtering."""
        with self._lock:
            self._reload_if_modified()
            res: List[TitanAccount] = []
            for acc in self._accounts.values():
                st = acc.status.value if isinstance(acc.status, TitanAccountStatus) else str(acc.status)
                if not include_removed and st == TitanAccountStatus.REMOVED.value:
                    continue
                if enabled_only and not acc.enabled:
                    continue
                res.append(acc)
            # Sort stably: enabled first, then by email
            res.sort(key=lambda a: (not a.enabled, a.email))
            return res

    def get_ready_accounts(self) -> List[TitanAccount]:
        """Return all accounts where enabled is True and status is READY."""
        with self._lock:
            return [acc for acc in self.list_accounts() if acc.is_usable]

    def get_selected_sender(self) -> Optional[TitanAccount]:
        """
        Return the currently selected Titan sender account.
        If none selected or selected is not usable, returns default usable account or None.
        """
        with self._lock:
            self._reload_if_modified()
            if self._selected_sender_id:
                # Lookup by ID or email via get_account to avoid key mismatch
                acc = self.get_account(self._selected_sender_id)
                if acc and acc.is_usable:
                    if self._selected_sender_id != acc.id:
                        self._selected_sender_id = acc.id
                        self.save_registry()
                    return acc
            usable = [a for a in self.list_accounts(enabled_only=True) if a.is_usable]
            if usable:
                return usable[0]
            return None

    def set_selected_sender(self, identifier: Optional[str]) -> Optional[TitanAccount]:
        """
        Persist the selected Titan sender account.
        Raises ValueError if account not found or not usable.
        If identifier is None or empty string, clears the selected sender.
        """
        with self._lock:
            self._reload_if_modified()
            if not identifier:
                self._selected_sender_id = None
                self.save_registry()
                os.environ.pop("TITAN_EMAIL", None)
                logger.info("[TITAN_ACCOUNT_MGR] Selected Titan sender cleared")
                return None

            acc = self.get_account(identifier)
            if not acc:
                raise ValueError(f"Titan account '{identifier}' not found in registry.")
            if not acc.is_usable:
                st = acc.status.value if isinstance(acc.status, TitanAccountStatus) else str(acc.status)
                raise ValueError(
                    f"Titan account '{acc.email}' is not READY for sending (status={st}, enabled={acc.enabled})."
                )
            self._selected_sender_id = acc.id
            self.save_registry()
            # Synchronize process environment for downstream workers
            os.environ["TITAN_EMAIL"] = acc.email
            logger.info(f"[TITAN_ACCOUNT_MGR] Selected Titan sender updated: {acc.email} ({acc.id})")
            return acc

    def get_selected_sender_account(self) -> Optional[TitanAccount]:
        """Return the selected account entity regardless of usable status (for UI diagnostic display)."""
        with self._lock:
            self._reload_if_modified()
            if self._selected_sender_id:
                return self.get_account(self._selected_sender_id)
            usable = [a for a in self.list_accounts(enabled_only=True) if a.is_usable]
            if usable:
                return usable[0]
            return None

    def get_account(self, identifier: str) -> Optional[TitanAccount]:
        """Find an account by ID or email."""
        if not identifier:
            return None
        clean_id = identifier.strip().lower()
        with self._lock:
            self._reload_if_modified()
            # Check by exact ID
            for acc in self._accounts.values():
                if acc.id.lower() == clean_id:
                    return acc
            # Check by email
            for acc in self._accounts.values():
                if acc.email.lower() == clean_id:
                    return acc
        return None

    def verify_creator_for_account(
        self,
        creator_email: str,
        target_account_id: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Queries OIS Gatekeeper to verify whether creator can be assigned to the given Titan account.
        Enforces cross-account deduplication: rejects if creator was contacted by ANY Titan account.
        """
        try:
            from modules.ois_client import get_ois_client
            client = get_ois_client()
            acc = self.get_account(target_account_id) if target_account_id else None
            acc_id = acc.id if acc else (target_account_id or 1)
            decision = client.check_creator(email=creator_email, account_id=acc_id)
            return decision.allowed, decision.reason
        except Exception as exc:
            logger.error(f"[TITAN_ACCOUNT_MGR] OIS cross-account check error: {exc}")
            return False, f"OIS Gatekeeper check failed: {exc}"

    def get_account_password(self, identifier: str) -> Optional[str]:
        """Resolve password for a given account ID or email."""
        acc = self.get_account(identifier)
        if not acc:
            return None
        return self.vault.get_credential(
            auth_reference=acc.auth_reference,
            account_id=acc.id,
            email=acc.email,
        )

    def add_account(
        self,
        email: str,
        password: str,
        display_name: Optional[str] = None,
        imap_host: str = TITAN_IMAP_HOST,
        imap_port: int = TITAN_IMAP_PORT,
        drafts_folder: str = TITAN_DRAFTS_FOLDER,
        enabled: bool = True,
        verify_immediately: bool = True,
    ) -> Tuple[TitanAccount, bool, str]:
        """
        Add or update a Titan email account.

        Returns:
            Tuple of (TitanAccount, verification_success: bool, detail_message: str).
        """
        clean_email = email.strip().lower()
        if not clean_email or "@" not in clean_email or "." not in clean_email:
            raise ValueError(f"Invalid email address format: '{email}'")

        with self._lock:
            existing = self.get_account(clean_email)
            if existing:
                acc_id = existing.id
            else:
                acc_id = self._generate_account_id(clean_email)

            d_name = display_name.strip() if display_name and display_name.strip() else clean_email

            # Store password in secure vault
            auth_ref = self.vault.store_credential(acc_id, password)

            metadata = {
                "imap_host": imap_host,
                "imap_port": int(imap_port),
                "drafts_folder": drafts_folder,
            }

            acc = TitanAccount(
                id=acc_id,
                email=clean_email,
                display_name=d_name,
                enabled=enabled,
                status=TitanAccountStatus.AUTH_REQUIRED,
                created_at=existing.created_at if existing else datetime.now(timezone.utc).isoformat(),
                auth_reference=auth_ref,
                metadata=metadata,
            )

            self._accounts[acc_id] = acc
            self.save_registry()

            if verify_immediately:
                ok, status, msg = self.test_account(acc_id)
                acc.status = status if isinstance(status, TitanAccountStatus) else TitanAccountStatus(str(status))
                self.save_registry()
                return acc, ok, msg

            return acc, False, "Account added without immediate verification"

    def update_account(
        self,
        identifier: str,
        display_name: Optional[str] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
        enabled: Optional[bool] = None,
        metadata_updates: Optional[Dict[str, Any]] = None,
    ) -> Optional[TitanAccount]:
        """Update an existing account's fields and save registry."""
        with self._lock:
            acc = self.get_account(identifier)
            if not acc:
                return None

            if display_name is not None and display_name.strip():
                acc.display_name = display_name.strip()

            email_changed = False
            if email is not None and email.strip():
                clean_email = email.strip().lower()
                if "@" not in clean_email or "." not in clean_email or len(clean_email) < 5:
                    raise ValueError(f"Invalid email address format: '{email}'")
                if clean_email != acc.email.lower():
                    # Check duplicate
                    other = self.get_account(clean_email)
                    if other and other.id != acc.id:
                        raise ValueError(f"Account with email '{clean_email}' already exists.")
                    acc.email = clean_email
                    email_changed = True
                    acc.status = TitanAccountStatus.AUTH_REQUIRED

            if enabled is not None:
                acc.enabled = enabled
                if not enabled and acc.status == TitanAccountStatus.READY:
                    acc.status = TitanAccountStatus.DISABLED
                elif enabled and acc.status == TitanAccountStatus.DISABLED:
                    acc.status = TitanAccountStatus.READY

            if metadata_updates:
                acc.metadata.update(metadata_updates)

            if password is not None and str(password).strip():
                auth_ref = self.vault.store_credential(acc.id, password)
                acc.auth_reference = auth_ref
                acc.status = TitanAccountStatus.AUTH_REQUIRED
                # Re-verify with new password
                ok, st, msg = self.test_account(acc.id)
                acc.status = st if isinstance(st, TitanAccountStatus) else TitanAccountStatus(str(st))
            elif email_changed:
                # Re-verify existing password with updated email
                ok, st, msg = self.test_account(acc.id)
                acc.status = st if isinstance(st, TitanAccountStatus) else TitanAccountStatus(str(st))

            self.save_registry()
            return acc

    def enable_account(self, identifier: str) -> bool:
        """Enable an account."""
        with self._lock:
            acc = self.get_account(identifier)
            if not acc:
                return False
            acc.enabled = True
            if acc.status == TitanAccountStatus.DISABLED:
                acc.status = TitanAccountStatus.READY
            self.save_registry()
            return True

    def disable_account(self, identifier: str) -> bool:
        """Disable an account so it cannot be selected by TAI."""
        with self._lock:
            acc = self.get_account(identifier)
            if not acc:
                return False
            acc.enabled = False
            acc.status = TitanAccountStatus.DISABLED
            self.save_registry()
            return True

    def remove_account(self, identifier: str, hard_delete: bool = False) -> bool:
        """Remove an account from registry."""
        with self._lock:
            acc = self.get_account(identifier)
            if not acc:
                return False
            if self._selected_sender_id == acc.id:
                self._selected_sender_id = None
                os.environ.pop("TITAN_EMAIL", None)
            if hard_delete:
                self.vault.delete_credential(acc.auth_reference, account_id=acc.id)
                if acc.id in self._accounts:
                    del self._accounts[acc.id]
            else:
                acc.enabled = False
                acc.status = TitanAccountStatus.REMOVED
            self.save_registry()
            return True

    @staticmethod
    def _select_imap_mailbox(mail: Any, folder: str, *, readonly: bool = False) -> Optional[str]:
        """Select an IMAP folder, passing readonly=True (EXAMINE) when requested and supported."""
        try:
            res = mail.select(folder, readonly=True) if readonly else mail.select(folder)
        except TypeError:
            res = mail.select(folder)
        if isinstance(res, (tuple, list)) and len(res) > 0:
            return res[0]
        return None

    def verify_mailbox_readonly(
        self,
        identifier: Optional[str] = None,
        *,
        timeout: int = 8,
        correlation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Verify Titan IMAP connectivity and read-only Drafts folder access for the
        selected or explicitly named READY account without creating or sending drafts.
        """
        from modules.generation_canary_policy import enforce_canary_boundary

        enforce_canary_boundary(
            "titan_imap_operation",
            details={"method": "TitanAccountManager.verify_mailbox_readonly", "identifier": str(identifier or "SELECTED")},
        )
        acc = self.get_account(identifier) if identifier else self.get_selected_sender()
        if not acc:
            checked_at = datetime.now(timezone.utc).isoformat()
            return {
                "verified": False,
                "account_id": str(identifier or ""),
                "email": "",
                "status": TitanAccountStatus.CONNECTION_ERROR.value,
                "drafts_folder": TITAN_DRAFTS_FOLDER,
                "connectivity_ok": False,
                "drafts_accessible": False,
                "read_only": True,
                "draft_created": False,
                "message_sent": False,
                "checked_at": checked_at,
                "message": "No enabled READY Titan sender account selected or found.",
            }
        if not acc.is_usable:
            st_val = acc.status.value if hasattr(acc.status, "value") else str(acc.status)
            checked_at = datetime.now(timezone.utc).isoformat()
            return {
                "verified": False,
                "account_id": acc.id,
                "email": acc.email,
                "status": st_val,
                "drafts_folder": acc.metadata.get("drafts_folder", TITAN_DRAFTS_FOLDER) or "Drafts",
                "connectivity_ok": False,
                "drafts_accessible": False,
                "read_only": True,
                "draft_created": False,
                "message_sent": False,
                "checked_at": checked_at,
                "message": f"Selected Titan account '{acc.email}' is not usable (status={st_val}, enabled={acc.enabled}).",
            }
        ok, status, msg = self.test_account(
            acc.id,
            timeout=timeout,
            correlation_id=correlation_id,
            readonly=True,
        )
        checked_at = datetime.now(timezone.utc).isoformat()
        return {
            "verified": bool(ok),
            "account_id": acc.id,
            "email": acc.email,
            "status": status.value if hasattr(status, "value") else str(status),
            "drafts_folder": acc.metadata.get("drafts_folder", TITAN_DRAFTS_FOLDER) or "Drafts",
            "connectivity_ok": bool(ok),
            "drafts_accessible": bool(ok),
            "read_only": True,
            "draft_created": False,
            "message_sent": False,
            "checked_at": checked_at,
            "message": msg,
        }

    def test_account(
        self,
        identifier: str,
        timeout: int = 8,
        correlation_id: Optional[str] = None,
        readonly: bool = False,
    ) -> Tuple[bool, TitanAccountStatus, str]:
        """
        Authenticate account using existing Titan IMAP SSL mechanism and verify Drafts mailbox.
        Enforces bounded timeout, dynamic folder discovery fallback, robust error handling,
        account-level concurrency locks, correlation ID instrumentation, and guaranteed cleanup of IMAP SSL connection.
        NEVER sends any email.

        Returns:
            Tuple of (success: bool, status: TitanAccountStatus, detail_message: str).
        """
        from modules.generation_canary_policy import enforce_canary_boundary
        enforce_canary_boundary(
            "titan_imap_operation",
            details={"method": "TitanAccountManager.test_account", "identifier": str(identifier)},
        )
        acc = self.get_account(identifier)
        if not acc:
            return False, TitanAccountStatus.CONNECTION_ERROR, f"Account '{identifier}' not found in registry"

        corr_prefix = f"[{correlation_id}] " if correlation_id else ""
        account_lock = self._get_account_lock(acc.id)

        with account_lock:
            t_start = time.time()
            password = self.get_account_password(acc.id)
            if not password:
                acc.status = TitanAccountStatus.AUTH_REQUIRED
                acc.metadata["last_error"] = "Password not configured"
                acc.metadata["last_verification_result"] = "Password not configured"
                self.save_registry()
                logger.warning(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Account {acc.email}: Password not configured")
                return False, TitanAccountStatus.AUTH_REQUIRED, "Password not configured. Please enter password in Titan Settings."

            imap_host = acc.metadata.get("imap_host", TITAN_IMAP_HOST) or "imap.titan.email"
            imap_port = int(acc.metadata.get("imap_port", TITAN_IMAP_PORT) or 993)
            drafts_folder = acc.metadata.get("drafts_folder", TITAN_DRAFTS_FOLDER) or "Drafts"

            mail: Optional[imaplib.IMAP4_SSL] = None
            try:
                logger.info(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 1: Connecting IMAP SSL for {acc.email} ({imap_host}:{imap_port}, timeout={timeout}s)...")
                t_conn_start = time.time()
                mail = imaplib.IMAP4_SSL(imap_host, imap_port, timeout=timeout)
                if hasattr(mail, "sock") and mail.sock:
                    mail.sock.settimeout(float(timeout))
                t_conn = time.time()
                conn_ms = int((t_conn - t_conn_start) * 1000)
                logger.info(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 1 COMPLETE: IMAP SSL socket connected in {conn_ms}ms")

                logger.info(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 2: Authenticating credentials for {acc.email}...")
                status, auth_resp = mail.login(acc.email, password)
                t_auth = time.time()
                auth_ms = int((t_auth - t_conn) * 1000)
                if status != "OK":
                    acc.status = TitanAccountStatus.AUTHENTICATION_FAILED
                    auth_detail = str(auth_resp[0]) if isinstance(auth_resp, (list, tuple)) and auth_resp else str(auth_resp)
                    msg = f"IMAP authentication failed for {acc.email}: {auth_detail}"
                    acc.metadata["last_error"] = msg
                    acc.metadata["last_verification_result"] = msg
                    acc.last_verified_at = datetime.now(timezone.utc).isoformat()
                    self.save_registry()
                    logger.warning(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 2 FAILED ({auth_ms}ms): {msg}")
                    return False, TitanAccountStatus.AUTHENTICATION_FAILED, msg

                logger.info(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 2 COMPLETE: IMAP authenticated in {auth_ms}ms")

                # Stage 3: Verify Drafts mailbox folder access with dynamic discovery fallback
                logger.info(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 3: Discovering and selecting Drafts mailbox ('{drafts_folder}', readonly={readonly})...")
                t_drafts_start = time.time()
                sel_status = None
                try:
                    sel_status = self._select_imap_mailbox(mail, f'"{drafts_folder}"', readonly=readonly)
                except Exception:
                    sel_status = None

                if sel_status != "OK":
                    try:
                        sel_status = self._select_imap_mailbox(mail, drafts_folder, readonly=readonly)
                    except Exception:
                        sel_status = None

                if sel_status != "OK":
                    # Fallback: dynamically discover authentic Drafts folder from LIST attributes
                    try:
                        from modules.email_drafter import discover_drafts_mailbox
                        discovered = discover_drafts_mailbox(mail, drafts_folder)
                        if discovered:
                            sel_status = self._select_imap_mailbox(mail, discovered, readonly=readonly)
                            if sel_status == "OK":
                                drafts_folder = discovered
                                acc.metadata["drafts_folder"] = discovered
                    except Exception as disc_err:
                        logger.debug(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Dynamic drafts discovery note: {disc_err}")

                t_drafts = time.time()
                drafts_ms = int((t_drafts - t_drafts_start) * 1000)

                if sel_status != "OK":
                    acc.status = TitanAccountStatus.CONNECTION_ERROR
                    err_msg = f"Drafts folder '{drafts_folder}' missing or inaccessible on IMAP server"
                    acc.metadata["last_error"] = err_msg
                    acc.metadata["last_verification_result"] = err_msg
                    acc.last_verified_at = datetime.now(timezone.utc).isoformat()
                    self.save_registry()
                    logger.warning(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 3 FAILED ({drafts_ms}ms): {err_msg}")
                    return False, TitanAccountStatus.CONNECTION_ERROR, err_msg

                # Success: Mark READY
                total_ms = int((time.time() - t_start) * 1000)
                acc.status = TitanAccountStatus.READY if acc.enabled else TitanAccountStatus.DISABLED
                acc.last_verified_at = datetime.now(timezone.utc).isoformat()
                acc.metadata.pop("last_error", None)
                msg = f"IMAP SSL authenticated ({acc.email}) & '{drafts_folder}' folder verified"
                acc.metadata["last_verification_result"] = msg
                self.save_registry()

                logger.info(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Stage 3 COMPLETE ({drafts_ms}ms). Account {acc.email}: {msg} (Total: {total_ms}ms)")
                return True, acc.status, msg

            except (socket.timeout, TimeoutError) as t_err:
                total_ms = int((time.time() - t_start) * 1000)
                msg = f"IMAP connection timed out ({timeout}s) connecting to {imap_host}:{imap_port}"
                logger.warning(f"[TITAN_ACCOUNT_MGR] {corr_prefix}Timeout for {acc.email} after {total_ms}ms: {msg}")
                acc.status = TitanAccountStatus.CONNECTION_ERROR
                acc.metadata["last_error"] = msg
                acc.metadata["last_verification_result"] = msg
                acc.last_verified_at = datetime.now(timezone.utc).isoformat()
                self.save_registry()
                return False, TitanAccountStatus.CONNECTION_ERROR, msg

            except imaplib.IMAP4.error as imap_err:
                total_ms = int((time.time() - t_start) * 1000)
                err_str = str(imap_err)
                logger.warning(f"[TITAN_ACCOUNT_MGR] {corr_prefix}IMAP auth error for {acc.email} after {total_ms}ms: {err_str}")
                acc.status = TitanAccountStatus.AUTHENTICATION_FAILED
                acc.metadata["last_error"] = f"IMAP authentication failed: {err_str}"
                acc.metadata["last_verification_result"] = f"IMAP authentication failed: {err_str}"
                acc.last_verified_at = datetime.now(timezone.utc).isoformat()
                self.save_registry()
                return False, TitanAccountStatus.AUTHENTICATION_FAILED, f"IMAP authentication failed: {err_str}"

            except Exception as exc:
                total_ms = int((time.time() - t_start) * 1000)
                err_str = str(exc)
                logger.warning(f"[TITAN_ACCOUNT_MGR] {corr_prefix}IMAP connection exception for {acc.email} after {total_ms}ms: {err_str}")
                acc.status = TitanAccountStatus.CONNECTION_ERROR
                acc.metadata["last_error"] = f"Connection error: {err_str}"
                acc.metadata["last_verification_result"] = f"Connection error ({imap_host}:{imap_port}): {err_str}"
                acc.last_verified_at = datetime.now(timezone.utc).isoformat()
                self.save_registry()
                return False, TitanAccountStatus.CONNECTION_ERROR, f"Connection error ({imap_host}:{imap_port}): {err_str}"

            finally:
                if mail:
                    # LOGOUT ends the selected-mailbox session on its own.
                    # A separate CLOSE adds a round trip and can expunge messages.
                    try:
                        mail.logout()
                    except Exception:
                        pass
                    try:
                        if hasattr(mail, "sock") and mail.sock:
                            mail.sock.close()
                    except Exception:
                        pass
                    mail = None

    def test_all_accounts(self, timeout: int = 10, correlation_id: Optional[str] = None) -> Dict[str, Tuple[bool, TitanAccountStatus, str]]:
        """Test all registered non-removed accounts."""
        from modules.generation_canary_policy import enforce_canary_boundary
        enforce_canary_boundary(
            "titan_imap_operation",
            details={"method": "TitanAccountManager.test_all_accounts"},
        )
        results = {}
        for acc in self.list_accounts():
            results[acc.id] = self.test_account(acc.id, timeout=timeout, correlation_id=correlation_id)
        return results
        results = {}
        for acc in self.list_accounts():
            results[acc.id] = self.test_account(acc.id, timeout=timeout)
        return results

    def migrate_legacy_env_account(self) -> Optional[TitanAccount]:
        """
        Safely migrate legacy .env configuration into registry without duplicates.
        Preserves existing session and authentication.
        """
        env_email = (os.getenv("TITAN_EMAIL") or TITAN_EMAIL).strip().lower()
        env_password = (os.getenv("TITAN_PASSWORD") or "").strip()

        if not env_email or "@" not in env_email:
            return None

        with self._lock:
            existing = self.get_account(env_email)
            if existing:
                return existing

            logger.info(f"[TITAN_ACCOUNT_MGR] Migrating legacy Titan account from .env ({env_email})...")
            acc_id = self._generate_account_id(env_email)

            if env_password:
                auth_ref = self.vault.store_credential(acc_id, env_password)
            else:
                auth_ref = "env:TITAN_PASSWORD"

            acc = TitanAccount(
                id=acc_id,
                email=env_email,
                display_name=f"{env_email.split('@')[0].capitalize()} (Default)",
                enabled=True,
                status=TitanAccountStatus.READY if env_password else TitanAccountStatus.AUTH_REQUIRED,
                created_at=datetime.now(timezone.utc).isoformat(),
                auth_reference=auth_ref,
                metadata={
                    "imap_host": TITAN_IMAP_HOST,
                    "imap_port": TITAN_IMAP_PORT,
                    "drafts_folder": TITAN_DRAFTS_FOLDER,
                },
            )

            self._accounts[acc_id] = acc
            self.save_registry()

            # Perform non-blocking verification if password exists (skip live network test during test runs)
            if env_password and not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    self.test_account(acc_id, timeout=5)
                except Exception as ex:
                    logger.debug(f"[TITAN_ACCOUNT_MGR] Migration background test notice: {ex}")

            return acc


# ---------------------------------------------------------------------------
# Global Singleton Accessor
# ---------------------------------------------------------------------------

_GLOBAL_TITAN_MANAGER: Optional[TitanAccountManager] = None
_MGR_LOCK = threading.Lock()


def get_titan_account_manager() -> TitanAccountManager:
    """Get or initialize global TitanAccountManager singleton."""
    global _GLOBAL_TITAN_MANAGER
    with _MGR_LOCK:
        if _GLOBAL_TITAN_MANAGER is None:
            _GLOBAL_TITAN_MANAGER = TitanAccountManager()
        return _GLOBAL_TITAN_MANAGER


# ---------------------------------------------------------------------------
# TAI Dynamic Sender Selection
# ---------------------------------------------------------------------------

def select_titan_sender_interactive(
    ready_accounts: List[TitanAccount],
    manager: TitanAccountManager,
) -> Optional[TitanAccount]:
    """
    Renders clean interactive Titan sender account selection menu.
    """
    if not ready_accounts:
        return None

    # Stably sort by email
    sorted_accounts = sorted(ready_accounts, key=lambda a: a.email.lower())

    while True:
        print("\n" + "=" * 50)
        print("TITAN SENDER SELECTION")
        print("TITAN SENDER ACCOUNT")
        print("=" * 50)
        print("\nMultiple Titan accounts are READY.\n")

        for idx, acc in enumerate(sorted_accounts, 1):
            st_val = acc.status.value if isinstance(acc.status, TitanAccountStatus) else str(acc.status)
            print(f"  [{idx}] {acc.email:<32} {st_val}")

        print(f"\nSelect Titan sender [1-{len(sorted_accounts)}]: ", end="", flush=True)
        try:
            choice = input().strip()
        except (KeyboardInterrupt, EOFError):
            print("\n[TAI] Sender selection canceled by user.")
            return None

        if not choice:
            continue

        c_upper = choice.upper()
        if c_upper in ("Q", "QUIT", "EXIT"):
            print("\n[TAI] Production run aborted by user.")
            return None

        if c_upper in ("R", "REFRESH"):
            print("\nRefreshing and re-verifying Titan accounts...")
            manager.test_all_accounts()
            sorted_accounts = sorted(manager.get_ready_accounts(), key=lambda a: a.email.lower())
            if not sorted_accounts:
                print("\n[!] No accounts are currently READY after refresh.")
                return None
            continue

        try:
            selected_idx = int(choice)
            if 1 <= selected_idx <= len(sorted_accounts):
                chosen = sorted_accounts[selected_idx - 1]
                print(f"\nTitan sender selected:\n  {chosen.email}\n")
                print(f"[PASS] Titan Sender Selected:\n       {chosen.email}\n")
                return chosen
            else:
                print(f"[!] Invalid selection: {selected_idx}. Please choose between 1 and {len(sorted_accounts)}.")
        except ValueError:
            # Check if user typed an email directly
            matched = next((a for a in sorted_accounts if a.email.lower() == choice.lower()), None)
            if matched:
                print(f"\nTitan sender selected:\n  {matched.email}\n")
                print(f"[PASS] Titan Sender Selected:\n       {matched.email}\n")
                return matched
            print(f"[!] Invalid option: '{choice}'. Enter a number (1-{len(sorted_accounts)}), 'R', or 'Q'.")


def get_titan_sender_for_run(
    account_hint: Optional[str] = None,
    interactive: bool = True,
    manager: Optional[TitanAccountManager] = None,
) -> TitanAccount:
    """
    Authoritative entry point for resolving the run-level Titan sender account.

    Guarantees:
    - 0 READY accounts: STOP before thumbnail generation with clear error.
    - 1 READY account: Auto-selected with clear display.
    - >1 READY accounts: Prompts user explicitly (No silent default).
    - Immutable for the entire production cohort run.
    """
    mgr = manager or get_titan_account_manager()
    ready_accounts = mgr.get_ready_accounts()

    # Case 1: Explicit hint provided (via CLI flag --titan-sender or env override)
    if account_hint:
        hint_clean = account_hint.strip().lower()
        matched = mgr.get_account(hint_clean)
        if matched and matched.is_usable:
            print(f"\nTitan Sender:\n  {matched.email}\n  Status: {matched.status.value}\n  Explicitly selected via CLI override\n")
            print(f"[PASS] Titan Sender Selected:\n       {matched.email}\n")
            return matched
        elif matched:
            raise RuntimeError(
                f"Specified Titan sender '{account_hint}' is not READY (status={matched.status.value}, enabled={matched.enabled}). "
                f"Please verify account credentials in Titan Email Manager."
            )
        else:
            raise RuntimeError(
                f"Specified Titan sender '{account_hint}' is not registered in Titan Email Manager. "
                f"Use 'tai accounts' or 'tai titan-accounts' to add this account."
            )

    # Case 2: Zero READY accounts -> HARD STOP
    if len(ready_accounts) == 0:
        err_banner = (
            "\n" + "=" * 50 + "\n"
            "TITAN SENDER SELECTION ERROR\n"
            "=" * 50 + "\n"
            "No Titan sender account is READY.\n\n"
            "Please add or authenticate an account using:\n"
            "  tai accounts\n"
            "  or: tai titan-accounts\n\n"
            "Do NOT launch Module 0B.\n"
            "Do NOT generate thumbnails.\n"
            "Do NOT create drafts.\n"
            "Do NOT send emails.\n"
            "=" * 50 + "\n"
        )
        print(err_banner, file=sys.stderr)
        raise RuntimeError("No usable Titan sender accounts are configured. Halting pipeline safely before Module 0B.")

    # Case 3: Exactly 1 READY account -> Automatic selection with clear confirmation
    if len(ready_accounts) == 1:
        single_acc = ready_accounts[0]
        print("\n" + "=" * 50)
        print("TITAN SENDER SELECTION")
        print("TITAN SENDER ACCOUNT")
        print("=" * 50 + "\n")
        print(f"Titan Sender:\n  {single_acc.email}\n  Status: {single_acc.status.value}\n  Automatically selected (only READY account)\n")
        print(f"[PASS] Titan Sender Selected:\n       {single_acc.email}\n")
        return single_acc

    # Case 4: Multiple READY accounts -> Check configured sender or prompt
    if not interactive:
        # Non-interactive mode with multiple accounts requires explicit --titan-sender
        acc_list_str = ", ".join(a.email for a in ready_accounts)
        raise RuntimeError(
            f"Multiple READY Titan accounts available ({acc_list_str}). "
            f"Explicit selection required in non-interactive mode. Use --titan-sender <email> or select in Control Center."
        )

    selected = select_titan_sender_interactive(ready_accounts, mgr)
    if not selected:
        raise RuntimeError("Titan sender selection was aborted. Halting before Module 0B.")

    return selected


# ---------------------------------------------------------------------------
# Titan Account Management Portal / Interactive CLI
# ---------------------------------------------------------------------------

def _format_status_badge(status: Union[TitanAccountStatus, str]) -> str:
    st_val = status.value if isinstance(status, TitanAccountStatus) else str(status)
    return st_val


def render_accounts_table(accounts: List[TitanAccount]) -> None:
    print("\n" + "=" * 74)
    print(" TITAN EMAIL ACCOUNTS")
    print("=" * 74)

    if not accounts:
        print("\n [No Titan email accounts configured.]\n")
        print(" Choose '[A] Add Email Account' below to configure your first account.")
    else:
        print(f" {'#':<3} {'Account':<32} {'Status':<22} {'Enabled':<8}")
        print(" " + "-" * 70)
        for idx, acc in enumerate(accounts, 1):
            st_badge = _format_status_badge(acc.status)
            en_badge = "YES" if acc.enabled else "NO"
            print(f" [{idx}] {acc.email:<30} {st_badge:<22} {en_badge:<8}")

    print("=" * 74)


def handle_add_account(manager: TitanAccountManager) -> None:
    print("\n--- + Add Titan Email Account ---")
    try:
        email = input("Email address (e.g. outreach@aithumbnailstudio.in): ").strip()
    except (KeyboardInterrupt, EOFError):
        print("\nCanceled.")
        return

    if not email:
        print("[!] Email cannot be empty.")
        return

    if "@" not in email or "." not in email:
        print(f"[!] '{email}' does not appear to be a valid email format.")
        return

    try:
        display_name = input("Display Name (optional, press Enter to default): ").strip()
    except (KeyboardInterrupt, EOFError):
        print("\nCanceled.")
        return

    try:
        password = input("Password: ").strip()
    except (KeyboardInterrupt, EOFError):
        print("\nCanceled.")
        return

    if not password:
        print("[!] Password cannot be empty.")
        return

    print(f"\nAdding account '{email}' and verifying IMAP SSL connection...")
    try:
        acc, ok, msg = manager.add_account(
            email=email,
            password=password,
            display_name=display_name if display_name else None,
            enabled=True,
            verify_immediately=True,
        )

        st_val = acc.status.value if isinstance(acc.status, TitanAccountStatus) else str(acc.status)
        if ok:
            print(f"\n[✓] Account added and VERIFIED successfully:")
            print(f"    {acc.email}")
            print(f"    IMAP SSL authenticated")
            print(f"    '{acc.metadata.get('drafts_folder', 'Drafts')}' folder verified")
        else:
            print(f"\n[!] Account added, but verification returned status {st_val}:")
            print(f"    Detail: {msg}")
            print("    You can re-test or update password using the menu actions.")
    except Exception as exc:
        print(f"\n[✗] Error adding account: {exc}")


def handle_test_account(manager: TitanAccountManager) -> None:
    accounts = manager.list_accounts()
    if not accounts:
        print("\n[!] No accounts to test.")
        return

    print("\nSelect account to test:")
    for idx, acc in enumerate(accounts, 1):
        print(f" [{idx}] {acc.email} (Current: {_format_status_badge(acc.status)})")
    print(" [A] Test All Accounts")
    print(" [C] Cancel")

    try:
        choice = input("\nSelection: ").strip().upper()
    except (KeyboardInterrupt, EOFError):
        print("\nCanceled.")
        return

    if choice in ("C", "CANCEL", ""):
        return

    if choice in ("A", "ALL"):
        print("\nTesting all accounts...")
        for acc in accounts:
            print(f"Testing {acc.email}...")
            ok, st, msg = manager.test_account(acc.id)
            symbol = "✓" if ok else "✗"
            print(f" [{symbol}] {acc.email:<30} -> {st.value:<22} ({msg})")
        return

    try:
        sel_idx = int(choice)
        if 1 <= sel_idx <= len(accounts):
            target = accounts[sel_idx - 1]
            print(f"\nTesting connection for {target.email}...")
            ok, st, msg = manager.test_account(target.id)
            symbol = "✓" if ok else "✗"
            print(f"[{symbol}] Status: {st.value} | Detail: {msg}")
        else:
            print(f"[!] Invalid selection: {sel_idx}")
    except ValueError:
        print(f"[!] Invalid option: '{choice}'")


def handle_toggle_enable(manager: TitanAccountManager) -> None:
    accounts = manager.list_accounts()
    if not accounts:
        print("\n[!] No accounts configured.")
        return

    print("\nSelect account to toggle Enable/Disable:")
    for idx, acc in enumerate(accounts, 1):
        en_str = "ENABLED" if acc.enabled else "DISABLED"
        print(f" [{idx}] {acc.email:<30} (Currently: {en_str})")
    print(" [C] Cancel")

    try:
        choice = input("\nSelection: ").strip().upper()
    except (KeyboardInterrupt, EOFError):
        print("\nCanceled.")
        return

    if choice in ("C", "CANCEL", ""):
        return

    try:
        sel_idx = int(choice)
        if 1 <= sel_idx <= len(accounts):
            target = accounts[sel_idx - 1]
            if target.enabled:
                manager.disable_account(target.id)
                print(f"[✓] Disabled account: {target.email}")
            else:
                manager.enable_account(target.id)
                print(f"[✓] Enabled account: {target.email}")
        else:
            print(f"[!] Invalid selection: {sel_idx}")
    except ValueError:
        print(f"[!] Invalid option: '{choice}'")


def handle_update_password(manager: TitanAccountManager) -> None:
    accounts = manager.list_accounts()
    if not accounts:
        print("\n[!] No accounts configured.")
        return

    print("\nSelect account to update password:")
    for idx, acc in enumerate(accounts, 1):
        print(f" [{idx}] {acc.email}")
    print(" [C] Cancel")

    try:
        choice = input("\nSelection: ").strip().upper()
    except (KeyboardInterrupt, EOFError):
        print("\nCanceled.")
        return

    if choice in ("C", "CANCEL", ""):
        return

    try:
        sel_idx = int(choice)
        if 1 <= sel_idx <= len(accounts):
            target = accounts[sel_idx - 1]
            try:
                new_pass = input(f"New Password for {target.email}: ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nCanceled.")
                return

            if not new_pass:
                print("[!] Password cannot be empty.")
                return

            print(f"Updating credentials and verifying connection for {target.email}...")
            manager.update_account(target.id, password=new_pass)
            ok, st, msg = manager.test_account(target.id)
            symbol = "✓" if ok else "✗"
            print(f"[{symbol}] Result: {st.value} | Detail: {msg}")
        else:
            print(f"[!] Invalid selection: {sel_idx}")
    except ValueError:
        print(f"[!] Invalid option: '{choice}'")


def handle_remove_account(manager: TitanAccountManager) -> None:
    accounts = manager.list_accounts()
    if not accounts:
        print("\n[!] No accounts configured.")
        return

    print("\nSelect account to remove:")
    for idx, acc in enumerate(accounts, 1):
        print(f" [{idx}] {acc.email}")
    print(" [C] Cancel")

    try:
        choice = input("\nSelection: ").strip().upper()
    except (KeyboardInterrupt, EOFError):
        print("\nCanceled.")
        return

    if choice in ("C", "CANCEL", ""):
        return

    try:
        sel_idx = int(choice)
        if 1 <= sel_idx <= len(accounts):
            target = accounts[sel_idx - 1]
            confirm = input(f"Are you sure you want to remove '{target.email}'? (y/N): ").strip().lower()
            if confirm in ("y", "yes"):
                manager.remove_account(target.id, hard_delete=True)
                print(f"[✓] Removed account: {target.email}")
            else:
                print("Removal canceled.")
        else:
            print(f"[!] Invalid selection: {sel_idx}")
    except ValueError:
        print(f"[!] Invalid option: '{choice}'")


def run_interactive_portal(manager: Optional[TitanAccountManager] = None) -> None:
    """
    Launches the interactive Titan Email Account Manager terminal portal.
    """
    mgr = manager or get_titan_account_manager()

    while True:
        accounts = mgr.list_accounts()
        render_accounts_table(accounts)

        print("\n Actions:")
        print(" [A] + Add Email Account")
        print(" [T] Test Account(s)")
        print(" [E] Toggle Enable / Disable")
        print(" [P] Update Password / Credentials")
        print(" [R] Remove Account")
        print(" [V] Refresh / Test All")
        print(" [Q] Quit\n")

        try:
            cmd = input("Choice: ").strip().upper()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting Titan Email Account Manager.")
            break

        if cmd in ("Q", "QUIT", "EXIT"):
            print("\nExiting Titan Email Account Manager.")
            break
        elif cmd in ("A", "ADD", "+"):
            handle_add_account(mgr)
        elif cmd in ("T", "TEST"):
            handle_test_account(mgr)
        elif cmd in ("E", "ENABLE", "DISABLE"):
            handle_toggle_enable(mgr)
        elif cmd in ("P", "PASSWORD", "PASS"):
            handle_update_password(mgr)
        elif cmd in ("R", "REMOVE", "DELETE"):
            handle_remove_account(mgr)
        elif cmd in ("V", "REFRESH"):
            print("\nRefreshing all accounts...")
            mgr.test_all_accounts()
        else:
            print(f"[!] Unknown action: '{cmd}'. Choose A, T, E, P, R, V, or Q.")


def manage_accounts_cli(
    args: Optional[List[str]] = None,
    manager: Optional[TitanAccountManager] = None,
) -> int:
    """
    Scriptable and interactive CLI entrypoint for Titan account management.
    """
    parser = argparse.ArgumentParser(description="Titan Email Account Manager CLI")
    parser.add_argument("--list", action="store_true", help="List all configured Titan accounts")
    parser.add_argument("--test", action="store_true", help="Test configured accounts")
    parser.add_argument("--account", type=str, default=None, help="Target account email or ID")
    parser.add_argument("--add", action="store_true", help="Add an account via CLI flags")
    parser.add_argument("--email", type=str, default=None, help="Account email address")
    parser.add_argument("--password", type=str, default=None, help="Account password")
    parser.add_argument("--display-name", type=str, default=None, help="Account display name")
    parser.add_argument("--enable", action="store_true", help="Enable an account")
    parser.add_argument("--disable", action="store_true", help="Disable an account")
    parser.add_argument("--remove", action="store_true", help="Remove an account")

    parsed_args = parser.parse_args(args)
    mgr = manager or get_titan_account_manager()

    if parsed_args.list:
        accounts = mgr.list_accounts()
        render_accounts_table(accounts)
        return 0

    if parsed_args.add:
        if not parsed_args.email or not parsed_args.password:
            print("[!] Error: --add requires --email and --password arguments.", file=sys.stderr)
            return 1
        acc, ok, msg = mgr.add_account(
            email=parsed_args.email,
            password=parsed_args.password,
            display_name=parsed_args.display_name,
            verify_immediately=True,
        )
        print(f"Account: {acc.email} | Status: {acc.status.value} | Result: {msg}")
        return 0 if ok else 1

    if parsed_args.test:
        if parsed_args.account:
            ok, st, msg = mgr.test_account(parsed_args.account)
            print(f"Account: {parsed_args.account} | Status: {st.value} | Message: {msg}")
            return 0 if ok else 1
        else:
            res = mgr.test_all_accounts()
            for acc_id, (ok, st, msg) in res.items():
                print(f"Account: {acc_id} | Status: {st.value} | Message: {msg}")
            return 0

    if parsed_args.enable:
        if not parsed_args.account:
            print("[!] Error: --enable requires --account argument.", file=sys.stderr)
            return 1
        ok = mgr.enable_account(parsed_args.account)
        print(f"Account '{parsed_args.account}' enabled: {ok}")
        return 0 if ok else 1

    if parsed_args.disable:
        if not parsed_args.account:
            print("[!] Error: --disable requires --account argument.", file=sys.stderr)
            return 1
        ok = mgr.disable_account(parsed_args.account)
        print(f"Account '{parsed_args.account}' disabled: {ok}")
        return 0 if ok else 1

    if parsed_args.remove:
        if not parsed_args.account:
            print("[!] Error: --remove requires --account argument.", file=sys.stderr)
            return 1
        ok = mgr.remove_account(parsed_args.account, hard_delete=True)
        print(f"Account '{parsed_args.account}' removed: {ok}")
        return 0 if ok else 1

    run_interactive_portal(manager=mgr)
    return 0

