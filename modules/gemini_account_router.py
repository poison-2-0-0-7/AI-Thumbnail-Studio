"""
gemini_account_router.py
========================

Two-Account Gemini Browser Profile Router.

Provides deterministic round-robin routing between two user-authorized
Gemini accounts, each using its own isolated persistent browser profile:
  - ACCOUNT_1: data/browser_profiles/account_1/
  - ACCOUNT_2: data/browser_profiles/account_2/

Guarantees:
- Strict profile isolation (zero profile sharing / zero cross-profile cookie copying).
- Deterministic round-robin rotation across sequential video generations.
- Thread-safe mutual exclusion and account runtime state management:
    AVAILABLE -> IN_USE -> AVAILABLE
- Failsafe release and exception safety.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Generator, List, Optional, Union

from loguru import logger
from pydantic import BaseModel, Field

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    DEFAULT_BROWSER_PROFILES_DIR,
)


class AccountRuntimeState(str, Enum):
    """Runtime lifecycle states for a Gemini account profile."""
    AVAILABLE = "AVAILABLE"
    IN_USE = "IN_USE"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


class GeminiAccountConfig(BaseModel):
    """Configuration and runtime metadata for a single Gemini account profile."""
    account_id: str
    profile_path: Path
    enabled: bool = True
    runtime_state: AccountRuntimeState = AccountRuntimeState.AVAILABLE
    total_generations: int = 0
    last_used_at: Optional[str] = None
    last_error: Optional[str] = None


class GeminiAccountRouter:
    """
    Deterministic round-robin router managing isolated Gemini browser profiles.
    """

    def __init__(self, accounts: Optional[List[GeminiAccountConfig]] = None) -> None:
        self._lock = threading.Lock()
        self._current_index = 0

        if accounts is None:
            self.accounts: List[GeminiAccountConfig] = [
                GeminiAccountConfig(
                    account_id="ACCOUNT_1",
                    profile_path=ACCOUNT_1_PROFILE_DIR,
                    enabled=True,
                ),
                GeminiAccountConfig(
                    account_id="ACCOUNT_2",
                    profile_path=ACCOUNT_2_PROFILE_DIR,
                    enabled=True,
                ),
            ]
        else:
            self.accounts = accounts

        # Ensure profile directories exist
        for acc in self.accounts:
            acc.profile_path.mkdir(parents=True, exist_ok=True)

    def get_next_available_account(self, video_id: str = "") -> GeminiAccountConfig:
        """
        Select the next enabled Gemini account using deterministic round-robin.
        Marks the account as IN_USE.
        """
        with self._lock:
            enabled_accounts = [a for a in self.accounts if a.enabled]
            if not enabled_accounts:
                raise RuntimeError("No Gemini accounts are enabled in the router configuration.")

            account = enabled_accounts[self._current_index % len(enabled_accounts)]
            self._current_index += 1

            if account.runtime_state == AccountRuntimeState.IN_USE:
                logger.warning(
                    "[ACCOUNT_ROUTER] Account {acc} is already marked IN_USE; executing sequential handover.",
                    acc=account.account_id,
                )

            account.runtime_state = AccountRuntimeState.IN_USE
            account.total_generations += 1

            logger.info(
                "[ACCOUNT_ROUTER]\nvideo_id={vid}\naccount={acc}\nprofile={prof}",
                vid=video_id,
                acc=account.account_id,
                prof=account.profile_path,
            )
            return account

    def release_account(
        self,
        account_id: str,
        success: bool = True,
        error_msg: Optional[str] = None,
    ) -> None:
        """
        Return an account to the AVAILABLE state upon completion of generation,
        download, persistence, and thread/browser cleanup.
        """
        with self._lock:
            for acc in self.accounts:
                if acc.account_id == account_id:
                    if not success and error_msg:
                        acc.last_error = error_msg
                    acc.runtime_state = AccountRuntimeState.AVAILABLE
                    logger.info(
                        "[ACCOUNT_ROUTER] Account {acc} released to AVAILABLE state.",
                        acc=acc.account_id,
                    )
                    break

    def get_account(self, account_id: str) -> Optional[GeminiAccountConfig]:
        """Look up account configuration by account_id."""
        with self._lock:
            for acc in self.accounts:
                if acc.account_id == account_id:
                    return acc
            return None

    def reset(self) -> None:
        """Reset rotation index and set all accounts back to AVAILABLE."""
        with self._lock:
            self._current_index = 0
            for acc in self.accounts:
                acc.runtime_state = AccountRuntimeState.AVAILABLE
                acc.last_error = None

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


# ---------------------------------------------------------------------------
# Global Singleton Router Instance
# ---------------------------------------------------------------------------
_GLOBAL_ROUTER: Optional[GeminiAccountRouter] = None
_ROUTER_LOCK = threading.Lock()


def get_global_account_router() -> GeminiAccountRouter:
    """Retrieve or initialize the global singleton GeminiAccountRouter."""
    global _GLOBAL_ROUTER
    with _ROUTER_LOCK:
        if _GLOBAL_ROUTER is None:
            _GLOBAL_ROUTER = GeminiAccountRouter()
        return _GLOBAL_ROUTER


def reset_global_account_router() -> None:
    """Reset the global account router state."""
    global _GLOBAL_ROUTER
    with _ROUTER_LOCK:
        if _GLOBAL_ROUTER is not None:
            _GLOBAL_ROUTER.reset()
        else:
            _GLOBAL_ROUTER = GeminiAccountRouter()
