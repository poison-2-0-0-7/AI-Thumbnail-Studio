"""
modules/generation_v2/state_machine.py
======================================

Strictly validated authoritative state machine for Generation Engine V2.
Enforces legal transitions and prevents state corruption or hallucination.
"""

from __future__ import annotations

import datetime
from typing import Callable, Dict, List, Optional, Set
from loguru import logger

from modules.generation_v2.models import GenerationJob, JobState


class InvalidStateTransitionError(ValueError):
    """Raised when an illegal lifecycle state transition is attempted."""
    def __init__(self, current_state: JobState, target_state: JobState, video_id: str):
        super().__init__(
            f"Illegal state transition for video_id='{video_id}': "
            f"cannot transition from {current_state.value} to {target_state.value}"
        )
        self.current_state = current_state
        self.target_state = target_state
        self.video_id = video_id


# Explicit directed graph of permissible lifecycle transitions
VALID_TRANSITIONS: Dict[JobState, Set[JobState]] = {
    JobState.CREATED: {JobState.ADMITTED, JobState.CANCELLED},
    JobState.ADMITTED: {JobState.QUEUED, JobState.CANCELLED, JobState.FAILED},
    JobState.QUEUED: {JobState.CLAIMED, JobState.CANCELLED},
    JobState.CLAIMED: {JobState.PREPARING, JobState.QUEUED, JobState.FAILED, JobState.CANCELLED, JobState.COMPLETED},
    JobState.PREPARING: {JobState.ANALYZING, JobState.QUEUED, JobState.FAILED, JobState.REVIEW_REQUIRED, JobState.CANCELLED},
    JobState.ANALYZING: {JobState.BRIEFING, JobState.QUEUED, JobState.FAILED, JobState.REVIEW_REQUIRED, JobState.CANCELLED},
    JobState.BRIEFING: {JobState.ATTACHING, JobState.QUEUED, JobState.FAILED, JobState.REVIEW_REQUIRED, JobState.CANCELLED},
    JobState.ATTACHING: {JobState.SUBMITTING, JobState.QUEUED, JobState.FAILED, JobState.CANCELLED},
    JobState.SUBMITTING: {JobState.GENERATING, JobState.QUEUED, JobState.FAILED, JobState.REVIEW_REQUIRED, JobState.CANCELLED},
    JobState.GENERATING: {JobState.EXTRACTING, JobState.QUEUED, JobState.FAILED, JobState.REVIEW_REQUIRED, JobState.CANCELLED},
    JobState.EXTRACTING: {JobState.VALIDATING, JobState.QUEUED, JobState.FAILED, JobState.CANCELLED},
    JobState.VALIDATING: {JobState.COMPLETED, JobState.QUEUED, JobState.FAILED, JobState.REVIEW_REQUIRED, JobState.CANCELLED},
    # Retry transitions:
    JobState.FAILED: {JobState.QUEUED},
    JobState.REVIEW_REQUIRED: set(),
    JobState.CANCELLED: set(),
    JobState.COMPLETED: set(),
}


class GenerationStateMachine:
    """Validates and applies transitions on GenerationJob instances."""

    def __init__(self, on_transition: Optional[Callable[[GenerationJob, JobState, JobState], None]] = None):
        self._on_transition = on_transition

    def can_transition(self, current: JobState, target: JobState) -> bool:
        """Check if transition from current to target is allowed."""
        return target in VALID_TRANSITIONS.get(current, set())

    def transition(
        self,
        job: GenerationJob,
        target_state: JobState,
        reason: Optional[str] = None,
        error_classification: Optional[str] = None,
    ) -> JobState:
        """
        Transition job to target state if legal.
        Updates appropriate timestamps and telemetry fields.
        """
        current_state = job.state
        if not self.can_transition(current_state, target_state):
            raise InvalidStateTransitionError(current_state, target_state, job.video_id)

        now = datetime.datetime.now().timestamp()

        # Update timestamps
        if target_state == JobState.ADMITTED:
            job.admitted_at = now
        elif target_state == JobState.CLAIMED:
            job.claimed_at = now
        elif target_state == JobState.COMPLETED:
            job.completed_at = now
        elif target_state == JobState.FAILED:
            job.failed_at = now
            if reason:
                job.error_message = reason
            if error_classification:
                job.failure_classification = error_classification
        elif target_state == JobState.REVIEW_REQUIRED:
            if reason:
                job.error_message = reason
            if error_classification:
                job.failure_classification = error_classification
        elif target_state == JobState.CANCELLED:
            if reason:
                job.error_message = reason

        job.state = target_state

        logger.info(
            f"[STATE_MACHINE] video_id={job.video_id} {current_state.value} -> {target_state.value} "
            f"(reason: {reason or 'NORMAL'})"
        )

        if self._on_transition:
            try:
                self._on_transition(job, current_state, target_state)
            except Exception as exc:
                logger.debug(f"[STATE_MACHINE] Transition callback note: {exc}")

        return target_state
