"""
modules/generation_v2/stages/session_preparation.py
===================================================

Stage 2: Browser & Account Session Preparation.
Prepares profile lock, checks account readiness, and configures isolation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.generation_v2.stages.base import BaseStage


class SessionPreparationStage(BaseStage):
    """Prepares and validates browser session environment for worker account."""

    def __init__(self, timeout_seconds: float = 45.0):
        super().__init__(stage_name="SessionPreparation", timeout_seconds=timeout_seconds)

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        profile_dir_str = context.get("browser_profile_dir")
        if not profile_dir_str:
            return {}, "PROFILE_DIR_MISSING", "Browser profile directory not specified in context", False

        profile_dir = Path(profile_dir_str)
        if not profile_dir.exists():
            profile_dir.mkdir(parents=True, exist_ok=True)

        # Check account health/auth from client or simulation
        client = context.get("gemini_client")
        if client:
            try:
                auth_ok, auth_msg = client.check_authentication(profile_dir)
                if not auth_ok:
                    return (
                        {},
                        "AUTH_REQUIRED",
                        f"Authentication required for {context.get('account_id')}: {auth_msg}",
                        False,
                    )
            except Exception as e:
                return {}, "SESSION_PREPARATION_FAILED", f"Session preparation error: {e}", True

        output = {
            "session_ready": True,
            "browser_profile_dir": str(profile_dir),
            "prepared_at": exec_id,
        }
        return output, None, None, False
