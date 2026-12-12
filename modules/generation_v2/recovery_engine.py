"""
modules/generation_v2/recovery_engine.py
========================================

Recovery Engine for Generation Engine V2.
Classifies errors into explicit recovery actions and enforces bounded retry limits.
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple
from loguru import logger

from modules.generation_v2.models import FailureCategory, GenerationJob, JobState


NON_RETRYABLE_CATEGORIES = {
    FailureCategory.AUTH_EXPIRED,
    FailureCategory.PROVIDER_REFUSAL,
    FailureCategory.PUBLIC_FIGURE_REFUSAL,
    FailureCategory.INSUFFICIENT_METADATA,
    FailureCategory.VIDEO_INACCESSIBLE,
    FailureCategory.DUPLICATE_SOURCE,
    FailureCategory.APPLICATION_SHUTDOWN,
    FailureCategory.GENERATION_TIMEOUT,  # Ambiguous outcome - zero automatic retry
    FailureCategory.GENERATION_EXECUTION_ERROR,  # Gemini backend internal error - zero automatic retry
}

RETRYABLE_CATEGORIES = {
    FailureCategory.BROWSER_CRASH,
    FailureCategory.SUBMISSION_TIMEOUT,
    FailureCategory.MISSING_IMAGE,
    FailureCategory.INVALID_OUTPUT,
    FailureCategory.WORKER_CRASH,
    FailureCategory.UNKNOWN,
}


class RecoveryDecision:
    """Actionable decision from recovery engine."""
    def __init__(
        self,
        category: FailureCategory,
        should_retry: bool,
        target_state: JobState,
        recovery_message: str,
    ):
        self.category = category
        self.should_retry = should_retry
        self.target_state = target_state
        self.recovery_message = recovery_message


class RecoveryEngine:
    """Classifies failures and decides retry eligibility and terminal state."""

    @staticmethod
    def classify_error(error_str: Optional[str]) -> FailureCategory:
        """Classifies raw error string into FailureCategory enum."""
        if not error_str:
            return FailureCategory.UNKNOWN

        err = error_str.lower()
        if "quarantine" in err or "auth" in err or "not signed in" in err or "login" in err:
            return FailureCategory.AUTH_EXPIRED
        if "public figure" in err:
            return FailureCategory.PUBLIC_FIGURE_REFUSAL
        if "refusal" in err or "policy" in err:
            return FailureCategory.PROVIDER_REFUSAL
        if "duplicate" in err:
            return FailureCategory.DUPLICATE_SOURCE
        if "insufficient" in err or "metadata" in err:
            return FailureCategory.INSUFFICIENT_METADATA
        if "inaccessible" in err or "private" in err:
            return FailureCategory.VIDEO_INACCESSIBLE
        if "submission" in err and "timeout" in err:
            return FailureCategory.SUBMISSION_TIMEOUT
        if "generation" in err and "timeout" in err:
            return FailureCategory.GENERATION_TIMEOUT
        if "execution_error" in err or "encountering an error" in err or "try something else" in err or "encountered an error" in err or "doing what you asked" in err:
            return FailureCategory.GENERATION_EXECUTION_ERROR
        if "missing" in err and "image" in err:
            return FailureCategory.MISSING_IMAGE
        if "validation" in err or "invalid" in err:
            return FailureCategory.INVALID_OUTPUT
        if "crash" in err or "terminated" in err:
            return FailureCategory.WORKER_CRASH
        if "shutdown" in err or "cancel" in err:
            return FailureCategory.APPLICATION_SHUTDOWN

        return FailureCategory.UNKNOWN

    def evaluate_recovery(
        self,
        job: GenerationJob,
        error_msg: str,
        explicit_category: Optional[str] = None,
    ) -> RecoveryDecision:
        """
        Determines whether job can be retried or must terminate in FAILED or REVIEW_REQUIRED.
        Never retries indefinitely.
        """
        if explicit_category:
            try:
                category = FailureCategory(explicit_category)
            except Exception:
                category = self.classify_error(explicit_category)
        else:
            category = self.classify_error(error_msg)

        # 1. Review Required (Policy / Public Figure Refusals)
        if category in (FailureCategory.PROVIDER_REFUSAL, FailureCategory.PUBLIC_FIGURE_REFUSAL):
            return RecoveryDecision(
                category=category,
                should_retry=False,
                target_state=JobState.REVIEW_REQUIRED,
                recovery_message=f"Review Required: {category.value} - {error_msg}",
            )

        # 2. Ambiguous Generation Timeout (Zero automatic retry)
        if category == FailureCategory.GENERATION_TIMEOUT:
            return RecoveryDecision(
                category=category,
                should_retry=False,
                target_state=JobState.FAILED,
                recovery_message=f"Ambiguous generation outcome: {error_msg}. Automatic retry disallowed to prevent duplicate generation.",
            )

        # 2b. Gemini Backend Execution Error (Zero automatic retry)
        if category == FailureCategory.GENERATION_EXECUTION_ERROR:
            return RecoveryDecision(
                category=category,
                should_retry=False,
                target_state=JobState.FAILED,
                recovery_message=f"Gemini backend execution failure: {error_msg}. Non-retryable to prevent prompt loops.",
            )

        # 3. Non-Retryable Failures
        if category in NON_RETRYABLE_CATEGORIES:
            return RecoveryDecision(
                category=category,
                should_retry=False,
                target_state=JobState.FAILED,
                recovery_message=f"Non-retryable failure: {category.value} - {error_msg}",
            )

        # 3. Check attempt limit
        if job.attempt >= job.max_attempts:
            return RecoveryDecision(
                category=category,
                should_retry=False,
                target_state=JobState.FAILED,
                recovery_message=f"Max attempts ({job.max_attempts}) reached: {category.value} - {error_msg}",
            )

        # 4. Retryable within attempt limit
        return RecoveryDecision(
            category=category,
            should_retry=True,
            target_state=JobState.QUEUED,
            recovery_message=f"Retrying (attempt {job.attempt + 1}/{job.max_attempts}): {category.value} - {error_msg}",
        )
