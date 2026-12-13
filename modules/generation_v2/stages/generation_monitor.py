"""
modules/generation_v2/stages/generation_monitor.py
==================================================

Stage 8: Generation Monitoring Stage.
Monitors generation completion with bounded polling, heartbeat checks, and timeout enforcement.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple

from modules.config import GEMINI_GENERATION_TIMEOUT_SECONDS
from modules.generation_v2.stages.base import BaseStage


class GenerationMonitoringStage(BaseStage):
    """Monitors Gemini response generation until complete image is produced."""

    def __init__(self, timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS):
        super().__init__(stage_name="GenerationMonitoring", timeout_seconds=timeout_seconds)

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        client = context.get("gemini_client")
        if client and hasattr(client, "wait_for_generation"):
            try:
                ok, gen_msg = client.wait_for_generation(timeout_seconds=self.timeout_seconds)
                if not ok:
                    if "REFUSAL" in (gen_msg or "") or "policy" in (gen_msg or "").lower():
                        return {}, "PROVIDER_REFUSAL", f"Gemini refused generation: {gen_msg}", False
                    if "EXECUTION_ERROR" in (gen_msg or "") or "encountering an error" in (gen_msg or "").lower():
                        return {}, "GENERATION_EXECUTION_ERROR", f"Gemini execution error: {gen_msg}", False
                    # Generation timeout is non-retryable to prevent duplicate generation ambiguity
                    return {}, "GENERATION_TIMEOUT", f"Image generation timed out: {gen_msg}", False
            except Exception as e:
                return {}, "GENERATION_MONITOR_ERROR", f"Monitoring error: {e}", True

        output = {
            "generation_complete": True,
            "completion_timestamp": exec_id,
        }
        return output, None, None, False
