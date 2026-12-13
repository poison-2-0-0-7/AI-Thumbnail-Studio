"""
modules/generation_v2/stages/worker_acquisition.py
==================================================

Stage 1: Worker & Account Lease Acquisition.
Binds worker to dedicated account and profile directory with anti-collision guarantees.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
)
from modules.generation_v2.stages.base import BaseStage


WORKER_ACCOUNT_MAP: Dict[str, Tuple[str, Path]] = {
    "W1": ("ACCOUNT_1", ACCOUNT_1_PROFILE_DIR),
    "W2": ("ACCOUNT_2", ACCOUNT_2_PROFILE_DIR),
    "W3": ("ACCOUNT_3", ACCOUNT_3_PROFILE_DIR),
    "W4": ("ACCOUNT_4", ACCOUNT_4_PROFILE_DIR),
}


class WorkerAcquisitionStage(BaseStage):
    """Acquires worker lease and binds dedicated Gemini account profile."""

    def __init__(self, timeout_seconds: float = 30.0):
        super().__init__(stage_name="WorkerAcquisition", timeout_seconds=timeout_seconds)

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        worker_id = context.get("worker_id")
        if not worker_id:
            return {}, "MISSING_WORKER_ID", "Worker ID was not assigned to context", False

        mapping = WORKER_ACCOUNT_MAP.get(worker_id)
        if not mapping:
            return {}, "INVALID_WORKER_ID", f"Worker ID '{worker_id}' is not in valid worker pool W1..W4", False

        account_id, profile_dir = mapping

        # Operational safeguard: fail-closed if account is quarantined (unless explicit mock client in unit test)
        from modules.gemini_account_router import is_account_quarantined
        is_quar, quar_reason = is_account_quarantined(account_id)
        if is_quar and "gemini_client" not in context:
            return {}, "ACCOUNT_QUARANTINED", f"Account '{account_id}' bound to worker '{worker_id}' is temporarily quarantined: {quar_reason}", False

        # Ensure directory exists
        profile_path = Path(profile_dir)
        profile_path.mkdir(parents=True, exist_ok=True)

        output = {
            "worker_id": worker_id,
            "account_id": account_id,
            "browser_profile_dir": str(profile_path),
            "lease_status": "ACQUIRED",
        }
        return output, None, None, False
