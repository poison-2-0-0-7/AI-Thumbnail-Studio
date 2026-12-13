"""
modules/worker_portal/__init__.py
=================================
Worker Portal Foundation & HTTP Service Package for AI Thumbnail Studio.
Architectural operational layer sitting above the production generation pipeline.
"""

from modules.worker_portal.config import PortalConfig
from modules.worker_portal.domain import (
    ArtifactDescriptor,
    ArtifactType,
    Job,
    JobFilter,
    JobStatus,
    PortalEvent,
    PortalEventType,
    ReviewDecision,
    ReviewRecord,
    Worker,
    WorkerRole,
    WorkerStatus,
)
from modules.worker_portal.integration_events import (
    PipelineArtifactPayload,
    PipelineEventType,
    PipelineIntegrationEvent,
    PipelineProviderFailureCategory,
    PipelineQAPayload,
)
from modules.worker_portal.pipeline_adapter import (
    IntegrationResult,
    PipelineIntegrationAdapter,
)
from modules.worker_portal.shadow_sink import (
    SecurityScanViolation,
    ShadowEventSink,
)
from modules.worker_portal.rbac import (
    Permission,
    PermissionDeniedError,
    RBACManager,
)
from modules.worker_portal.state_machine import (
    JobStateMachine,
    StateTransitionError,
)
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.assignment import (
    AssignmentConflictError,
    AssignmentManager,
)
from modules.worker_portal.artifact_service import (
    ArtifactNotFoundError,
    ArtifactService,
    PathTraversalSecurityError,
)
from modules.worker_portal.service import WorkerPortalService
from modules.worker_portal.api import WorkerPortalAPI
from modules.worker_portal.ui import PORTAL_HTML
from modules.worker_portal.server import create_portal_app, run_portal_server

__all__ = [
    "ArtifactDescriptor",
    "ArtifactNotFoundError",
    "ArtifactService",
    "ArtifactType",
    "AssignmentConflictError",
    "AssignmentManager",
    "IntegrationResult",
    "Job",
    "JobFilter",
    "JobStateMachine",
    "JobStatus",
    "PORTAL_HTML",
    "PathTraversalSecurityError",
    "Permission",
    "PermissionDeniedError",
    "PipelineArtifactPayload",
    "PipelineEventType",
    "PipelineIntegrationAdapter",
    "PipelineIntegrationEvent",
    "PipelineProviderFailureCategory",
    "PipelineQAPayload",
    "PortalConfig",
    "PortalEvent",
    "PortalEventType",
    "RBACManager",
    "ReviewDecision",
    "ReviewRecord",
    "StateTransitionError",
    "Worker",
    "WorkerPortalAPI",
    "WorkerPortalDB",
    "WorkerPortalService",
    "WorkerRole",
    "WorkerStatus",
    "create_portal_app",
    "run_portal_server",
]
