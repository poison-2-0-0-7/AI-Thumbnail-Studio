"""
state_manager.py
================
Setup State & Version Persistence Manager for AI Thumbnail Studio (TAI).

Tracks setup completion, version compatibility, and component health state in:
data/setup_state.json

NEVER stores passwords, tokens, API keys, or cookies.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional
from loguru import logger

from modules.config import PROJECT_ROOT

SETUP_VERSION = "1.0.0"
SETUP_STATE_PATH = PROJECT_ROOT / "data" / "setup_state.json"


class SetupStateManager:
    """
    Manages persistent setup state and version compatibility checks.
    """

    def __init__(self, state_file: Optional[Path] = None):
        self.state_file = (state_file or SETUP_STATE_PATH).resolve()

    def load_state(self) -> Dict[str, Any]:
        """Loads setup state dictionary or returns default uncompleted state."""
        if not self.state_file.exists():
            return self._default_state()
        try:
            content = self.state_file.read_text(encoding="utf-8")
            data = json.loads(content)
            if isinstance(data, dict):
                return data
        except Exception as exc:
            logger.debug(f"[SETUP_STATE] Error reading state file {self.state_file}: {exc}")
        return self._default_state()

    def _default_state(self) -> Dict[str, Any]:
        return {
            "setup_version": SETUP_VERSION,
            "completed": False,
            "system_requirements_ready": False,
            "python_environment_ready": False,
            "dependencies_ready": False,
            "directories_ready": False,
            "configuration_ready": False,
            "apis_validated": False,
            "chrome_ready": False,
            "browser_profile_ready": False,
            "authentication_configured": False,
            "titan_mail_ready": False,
            "telegram_ready": False,
            "pipeline_health_check_passed": False,
            "last_setup_timestamp": None,
        }

    def save_state(self, updates: Dict[str, Any]) -> bool:
        """
        Saves updated setup state dictionary to disk. Sanitizes any accidentally passed secret keys.
        """
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            current = self.load_state()
            current.update(updates)
            current["setup_version"] = SETUP_VERSION

            # Security Guarantee: Strip any field containing sensitive names
            sanitized = {}
            for k, v in current.items():
                lk = k.lower()
                if any(secret_word in lk for secret_word in ["password", "key", "token", "secret", "cookie", "auth"]):
                    if k not in ["authentication_configured", "apis_validated", "telegram_ready"]:
                        continue
                sanitized[k] = v

            self.state_file.write_text(json.dumps(sanitized, indent=2), encoding="utf-8")
            logger.info(f"[SETUP_STATE] Updated setup state file: {self.state_file}")
            return True
        except Exception as exc:
            logger.error(f"[SETUP_STATE] Failed to save state file: {exc}")
            return False

    def is_setup_complete(self) -> bool:
        """Returns True if setup was completed and setup version matches."""
        state = self.load_state()
        if not state.get("completed", False):
            return False
        if state.get("setup_version") != SETUP_VERSION:
            logger.info(f"[SETUP_STATE] Setup version mismatch: file='{state.get('setup_version')}', required='{SETUP_VERSION}'. Update required.")
            return False
        return True

    def mark_completed(self) -> bool:
        """Marks setup as fully completed."""
        import datetime
        return self.save_state({
            "completed": True,
            "last_setup_timestamp": datetime.datetime.now().isoformat(),
        })

    def reset_state(self) -> bool:
        """Resets setup state for repair or re-installation."""
        return self.save_state(self._default_state())
