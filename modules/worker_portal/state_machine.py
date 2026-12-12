"""
modules/worker_portal/state_machine.py
======================================
Deterministic State Machine and Transition Guard for Worker Portal Jobs.
"""

from __future__ import annotations

from typing import Dict, Set

from modules.worker_portal.domain import JobStatus


class StateTransitionError(Exception):
    """Raised when an illegal or out-of-order job state transition is attempted."""

    pass


# Authoritative Job State Transition Matrix
ALLOWED_TRANSITIONS: Dict[JobStatus, Set[JobStatus]] = {
    JobStatus.QUEUED: {
        JobStatus.ASSIGNED,
        JobStatus.PROCESSING,
        JobStatus.FAILED,
    },
    JobStatus.ASSIGNED: {
        JobStatus.PROCESSING,
        JobStatus.READY_FOR_REVIEW,
        JobStatus.QUEUED,  # Voluntary release back to queue
        JobStatus.FAILED,
    },
    JobStatus.PROCESSING: {
        JobStatus.GENERATION_COMPLETE,
        JobStatus.QA_FAILED,
        JobStatus.READY_FOR_REVIEW,
        JobStatus.TITAN_DRAFT_CREATED,
        JobStatus.COMPLETED,
        JobStatus.FAILED,
    },
    JobStatus.GENERATION_COMPLETE: {
        JobStatus.READY_FOR_REVIEW,
        JobStatus.QA_FAILED,
        JobStatus.TITAN_DRAFT_CREATED,
        JobStatus.COMPLETED,
        JobStatus.FAILED,
    },
    JobStatus.QA_FAILED: {
        JobStatus.RETRY_PENDING,
        JobStatus.READY_FOR_REVIEW,
        JobStatus.FAILED,
    },
    JobStatus.READY_FOR_REVIEW: {
        JobStatus.APPROVED,
        JobStatus.REJECTED,
        JobStatus.RETRY_PENDING,
        JobStatus.FAILED,
    },
    JobStatus.APPROVED: {
        JobStatus.TITAN_DRAFT_CREATED,
        JobStatus.COMPLETED,
        JobStatus.FAILED,
    },
    JobStatus.REJECTED: {
        JobStatus.RETRY_PENDING,
        JobStatus.FAILED,
    },
    JobStatus.RETRY_PENDING: {
        JobStatus.QUEUED,
        JobStatus.PROCESSING,
        JobStatus.FAILED,
    },
    JobStatus.TITAN_DRAFT_CREATED: set(),  # Terminal state
    JobStatus.COMPLETED: set(),  # Terminal state
    JobStatus.FAILED: {
        JobStatus.RETRY_PENDING,  # Controlled supervisor recovery
    },
}

TERMINAL_STATES: Set[JobStatus] = {
    JobStatus.COMPLETED,
    JobStatus.TITAN_DRAFT_CREATED,
}

REVIEW_REQUIRED_STATES: Set[JobStatus] = {
    JobStatus.READY_FOR_REVIEW,
}


class JobStateMachine:
    """Validates and enforces deterministic state transitions for Jobs."""

    @classmethod
    def is_valid_transition(cls, from_status: JobStatus, to_status: JobStatus) -> bool:
        """Return True if transitioning from from_status to to_status is legal."""
        if from_status == to_status:
            return True  # Idempotent state re-affirmation
        allowed = ALLOWED_TRANSITIONS.get(from_status, set())
        return to_status in allowed

    @classmethod
    def validate_transition(cls, from_status: JobStatus, to_status: JobStatus) -> None:
        """
        Validate transition or raise StateTransitionError.
        """
        if not cls.is_valid_transition(from_status, to_status):
            raise StateTransitionError(
                f"Illegal job state transition: {from_status.value} -> {to_status.value}. "
                f"Allowed target states: {[s.value for s in ALLOWED_TRANSITIONS.get(from_status, set())]}"
            )

    @classmethod
    def is_terminal(cls, status: JobStatus) -> bool:
        """Return True if the state is terminal."""
        return status in TERMINAL_STATES

    @classmethod
    def requires_worker_action(cls, status: JobStatus) -> bool:
        """Return True if human worker review is required for this state."""
        return status in REVIEW_REQUIRED_STATES
