"""
modules/worker_portal/rbac.py
=============================
Role-Based Access Control (RBAC) definitions and enforcement for Worker Portal.
"""

from __future__ import annotations

from enum import Enum
from typing import Set

from modules.worker_portal.domain import Job, Worker, WorkerRole, WorkerStatus


class Permission(str, Enum):
    """Granular permissions within the Worker Portal."""

    JOB_VIEW = "JOB_VIEW"
    JOB_CLAIM = "JOB_CLAIM"
    JOB_RELEASE = "JOB_RELEASE"
    JOB_REASSIGN = "JOB_REASSIGN"
    JOB_REVIEW = "JOB_REVIEW"
    JOB_REGENERATE = "JOB_REGENERATE"
    ARTIFACT_VIEW = "ARTIFACT_VIEW"
    AUDIT_VIEW = "AUDIT_VIEW"
    WORKER_MANAGE = "WORKER_MANAGE"
    PIPELINE_ADMIN = "PIPELINE_ADMIN"
    INTAKE_VIEW = "INTAKE_VIEW"
    INTAKE_CREATE = "INTAKE_CREATE"
    INTAKE_APPROVE = "INTAKE_APPROVE"
    INTAKE_REJECT = "INTAKE_REJECT"
    INTAKE_CANCEL = "INTAKE_CANCEL"
    INTAKE_ADMIT = "INTAKE_ADMIT"


ROLE_PERMISSIONS: dict[WorkerRole, Set[Permission]] = {
    WorkerRole.WORKER: {
        Permission.JOB_VIEW,
        Permission.JOB_CLAIM,
        Permission.JOB_RELEASE,
        Permission.JOB_REVIEW,
        Permission.JOB_REGENERATE,
        Permission.ARTIFACT_VIEW,
        Permission.INTAKE_VIEW,
        Permission.INTAKE_CREATE,
    },
    WorkerRole.SUPERVISOR: {
        Permission.JOB_VIEW,
        Permission.JOB_CLAIM,
        Permission.JOB_RELEASE,
        Permission.JOB_REASSIGN,
        Permission.JOB_REVIEW,
        Permission.JOB_REGENERATE,
        Permission.ARTIFACT_VIEW,
        Permission.AUDIT_VIEW,
        Permission.INTAKE_VIEW,
        Permission.INTAKE_CREATE,
        Permission.INTAKE_APPROVE,
        Permission.INTAKE_REJECT,
        Permission.INTAKE_CANCEL,
        Permission.INTAKE_ADMIT,
    },
    WorkerRole.ADMIN: {
        Permission.JOB_VIEW,
        Permission.JOB_CLAIM,
        Permission.JOB_RELEASE,
        Permission.JOB_REASSIGN,
        Permission.JOB_REVIEW,
        Permission.JOB_REGENERATE,
        Permission.ARTIFACT_VIEW,
        Permission.AUDIT_VIEW,
        Permission.WORKER_MANAGE,
        Permission.PIPELINE_ADMIN,
        Permission.INTAKE_VIEW,
        Permission.INTAKE_CREATE,
        Permission.INTAKE_APPROVE,
        Permission.INTAKE_REJECT,
        Permission.INTAKE_CANCEL,
        Permission.INTAKE_ADMIT,
    },
}


class PermissionDeniedError(Exception):
    """Raised when an action violates Worker Portal RBAC policies."""

    pass


class RBACManager:
    """Enforces authorization checks across all Worker Portal operations."""

    @classmethod
    def has_permission(cls, role: WorkerRole, permission: Permission) -> bool:
        """Check if a specific role is granted the requested permission."""
        return permission in ROLE_PERMISSIONS.get(role, set())

    @classmethod
    def verify_permission(cls, worker: Worker, permission: Permission) -> None:
        """
        Verify that an active worker has the required permission.
        Raises PermissionDeniedError if unauthorized or worker is inactive.
        """
        if worker.status != WorkerStatus.ACTIVE:
            raise PermissionDeniedError(
                f"Worker '{worker.worker_id}' is {worker.status.value}; operations prohibited."
            )
        if not cls.has_permission(worker.role, permission):
            raise PermissionDeniedError(
                f"Worker '{worker.worker_id}' with role {worker.role.value} lacks required permission: {permission.value}"
            )

    @classmethod
    def can_access_job(cls, worker: Worker, job: Job) -> bool:
        """Verify worker is allowed to view a specific job."""
        if worker.status != WorkerStatus.ACTIVE:
            return False
        return cls.has_permission(worker.role, Permission.JOB_VIEW)

    @classmethod
    def can_review_job(cls, worker: Worker, job: Job) -> bool:
        """
        Verify worker is authorized to submit a review on the job.
        Admins/Supervisors can review any job; Workers can review assigned jobs.
        """
        if worker.status != WorkerStatus.ACTIVE:
            return False
        if not cls.has_permission(worker.role, Permission.JOB_REVIEW):
            return False
        if worker.role in (WorkerRole.ADMIN, WorkerRole.SUPERVISOR):
            return True
        # Standard worker must be assigned to the job
        return job.assigned_worker_id == worker.worker_id
