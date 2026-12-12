"""
modules/generation_v2/stages/gemini_submission.py
=================================================

Stage 7: Gemini Image Submission Stage.
Paces inter-worker submission via SubmissionStaggerGate, submits prompt to Gemini session,
and verifies submission confirmation.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple
from loguru import logger

from modules.generation_v2.stages.base import BaseStage
from modules.generation_v2.submission_stagger import (
    SubmissionStaggerGate,
    get_submission_stagger_gate,
)


class GeminiSubmissionStage(BaseStage):
    """Submits the image redesign request into the active Gemini browser session."""

    def __init__(
        self,
        timeout_seconds: float = 30.0,
        stagger_gate: Optional[SubmissionStaggerGate] = None,
    ):
        super().__init__(stage_name="GeminiSubmission", timeout_seconds=timeout_seconds)
        self.stagger_gate = stagger_gate

    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        vid = str(context.get("video_id") or "").strip()
        if vid:
            from pathlib import Path
            from modules.gemini_submission_ledger import authorize_gemini_submission
            qa_dir_ctx = context.get("qa_dir")
            out_p = context.get("output_image_path")
            qa_hint = Path(qa_dir_ctx) if qa_dir_ctx else (Path(out_p).parent if out_p else None)
            auth_res = authorize_gemini_submission(video_id=vid, qa_dir=qa_hint, allow_artifact_recovery=False)
            if auth_res.is_policy_blocked:
                return {}, "POLICY_BLOCKED_PUBLIC_FIGURE", auth_res.reason, False

        prompt = context.get("image_prompt")
        if not prompt:
            return {}, "MISSING_IMAGE_PROMPT", "Image prompt is required for submission", False

        worker_id = context.get("worker_id", "W1")

        # Stagger prompt submission to prevent simultaneous burst to Gemini backend
        gate = self.stagger_gate or get_submission_stagger_gate()
        delay_applied = gate.acquire_submission_slot(worker_id=worker_id)
        logger.info(f"[STAGE][GeminiSubmission][{worker_id}] Acquired submission slot (stagger delay: {delay_applied:.2f}s)")

        client = context.get("gemini_client")
        if client and hasattr(client, "submit_prompt"):
            try:
                ok, sub_msg = client.submit_prompt(prompt, timeout_seconds=self.timeout_seconds)
                if not ok:
                    return {}, "SUBMISSION_TIMEOUT", f"Gemini submission timed out: {sub_msg}", True
            except Exception as exc:
                return {}, "SUBMISSION_FAILED", f"Submission error: {exc}", True

        output = {
            "prompt_submitted": True,
            "submission_timestamp": exec_id,
            "stagger_delay_seconds": delay_applied,
        }
        return output, None, None, False
