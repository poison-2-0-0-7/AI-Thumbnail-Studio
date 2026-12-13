"""
modules/intake/service.py
=========================
Application service orchestrating creator onboarding, deterministic validation,
operator approval workflow, and controlled admission to production.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Optional, Tuple

from modules.intake.admission_adapter import IntakeAdmissionAdapter
from modules.intake.validator import IntakeValidationResult, IntakeValidator
from modules.worker_portal.domain import (
    IntakeFilter,
    IntakeRecord,
    IntakeStatus,
    Job,
    PortalEvent,
    PortalEventType,
    Worker,
    WorkerRole,
)
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.pipeline_adapter import PipelineIntegrationAdapter
from modules.worker_portal.rbac import Permission, RBACManager


class IntakeService:
    """Core domain service for Creator Intake & Onboarding."""

    def __init__(
        self,
        db: Optional[WorkerPortalDB] = None,
        pipeline_adapter: Optional[PipelineIntegrationAdapter] = None,
        validator: Optional[IntakeValidator] = None,
        admission_adapter: Optional[IntakeAdmissionAdapter] = None,
    ) -> None:
        self.db = db or WorkerPortalDB()
        self.pipeline_adapter = pipeline_adapter
        self.validator = validator or IntakeValidator(self.db)
        self.admission_adapter = admission_adapter or IntakeAdmissionAdapter(self.db, self.pipeline_adapter)

    def submit_intake(
        self,
        creator_email: str,
        video_id: str,
        creator_name: Optional[str] = None,
        channel_name: Optional[str] = None,
        video_title: Optional[str] = None,
        video_url: Optional[str] = None,
        source_thumbnail_url: Optional[str] = None,
        source_thumbnail_path: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        actor: Optional[Worker] = None,
    ) -> IntakeRecord:
        """
        Submit a new creator intake request, perform deterministic validation,
        and stage for operator review.
        """
        if actor:
            RBACManager.verify_permission(actor, Permission.INTAKE_CREATE)

        clean_email = (creator_email or "").strip().lower()
        clean_vid = (video_id or "").strip()

        # 1. Check for exact duplicate existing intake (Idempotency)
        existing = self.db.get_intake_by_video_id(clean_vid)
        if existing and existing.status not in (IntakeStatus.REJECTED, IntakeStatus.CANCELLED):
            self.db.record_event(
                event_type=PortalEventType.INTAKE_DUPLICATE_DETECTED,
                video_id=clean_vid,
                actor_id=actor.worker_id if actor else "SYSTEM",
                actor_role=actor.role if actor else None,
                payload={
                    "intake_id": existing.intake_id,
                    "existing_status": existing.status.value,
                    "submitted_email": clean_email,
                },
            )
            return existing.model_copy(update={"is_duplicate": True, "duplicate_of_intake_id": existing.intake_id})

        # 2. Run Validation
        v_result = self.validator.validate(
            creator_email=clean_email,
            video_id=clean_vid,
            video_title=video_title,
            source_thumbnail_path=source_thumbnail_path,
            source_thumbnail_url=source_thumbnail_url,
        )

        initial_status = IntakeStatus.AWAITING_OPERATOR_APPROVAL if v_result.is_valid else IntakeStatus.REJECTED

        # 3. Create persistent intake record
        intake = self.db.create_intake(
            video_id=clean_vid,
            creator_email=clean_email,
            creator_name=creator_name,
            channel_name=channel_name,
            video_title=video_title,
            video_url=video_url,
            source_thumbnail_url=source_thumbnail_url,
            source_thumbnail_path=source_thumbnail_path,
            status=initial_status,
            metadata=metadata or {},
        )

        updated_intake = intake.model_copy(update={
            "validation_passed": v_result.is_valid,
            "validation_errors": v_result.errors,
            "is_duplicate": v_result.is_duplicate,
            "duplicate_of_intake_id": v_result.duplicate_of_id,
        })
        intake = self.db.update_intake(updated_intake)

        # 4. Record Audit Events
        actor_id = actor.worker_id if actor else "SYSTEM"
        actor_role = actor.role if actor else None

        self.db.record_event(
            event_type=PortalEventType.INTAKE_CREATED,
            video_id=clean_vid,
            actor_id=actor_id,
            actor_role=actor_role,
            payload={"intake_id": intake.intake_id, "creator_email": clean_email},
        )

        if v_result.is_valid:
            self.db.record_event(
                event_type=PortalEventType.INTAKE_VALIDATED,
                video_id=clean_vid,
                actor_id=actor_id,
                actor_role=actor_role,
                payload={"intake_id": intake.intake_id},
            )
        else:
            self.db.record_event(
                event_type=PortalEventType.INTAKE_VALIDATION_FAILED,
                video_id=clean_vid,
                actor_id=actor_id,
                actor_role=actor_role,
                payload={"intake_id": intake.intake_id, "errors": v_result.errors},
            )

        return intake

    def get_intake(self, actor: Worker, intake_id: str) -> Optional[IntakeRecord]:
        """Fetch single intake record with RBAC."""
        RBACManager.verify_permission(actor, Permission.INTAKE_VIEW)
        return self.db.get_intake(intake_id)

    def list_intakes(self, actor: Worker, filter_params: Optional[IntakeFilter] = None) -> List[IntakeRecord]:
        """List intake records with filtering."""
        RBACManager.verify_permission(actor, Permission.INTAKE_VIEW)
        return self.db.list_intakes(filter_params)

    def approve_intake(self, actor: Worker, intake_id: str, notes: Optional[str] = None) -> IntakeRecord:
        """
        Approve a validated intake record (Supervisor/Admin only).
        Transitions status to APPROVED.
        """
        RBACManager.verify_permission(actor, Permission.INTAKE_APPROVE)

        intake = self.db.get_intake(intake_id)
        if not intake:
            raise ValueError(f"Intake not found: '{intake_id}'")

        # Idempotent return if already approved or queued
        if intake.status in (IntakeStatus.APPROVED, IntakeStatus.QUEUED_FOR_PRODUCTION, IntakeStatus.PRODUCTION_ACTIVE, IntakeStatus.COMPLETED):
            return intake

        if intake.status not in (IntakeStatus.AWAITING_OPERATOR_APPROVAL, IntakeStatus.VALIDATED):
            raise ValueError(f"Cannot approve intake '{intake_id}' in state '{intake.status.value}'. Must be 'AWAITING_OPERATOR_APPROVAL'.")

        now_iso = datetime.now(timezone.utc).isoformat()
        updated = intake.model_copy(update={
            "status": IntakeStatus.APPROVED,
            "approved_by": actor.worker_id,
            "approved_at": now_iso,
        })
        intake = self.db.update_intake(updated)

        self.db.record_event(
            event_type=PortalEventType.INTAKE_APPROVED,
            video_id=intake.video_id,
            actor_id=actor.worker_id,
            actor_role=actor.role,
            payload={"intake_id": intake_id, "notes": notes},
        )
        return intake

    def reject_intake(self, actor: Worker, intake_id: str, reason: str) -> IntakeRecord:
        """Reject an intake request with reason."""
        RBACManager.verify_permission(actor, Permission.INTAKE_REJECT)

        intake = self.db.get_intake(intake_id)
        if not intake:
            raise ValueError(f"Intake not found: '{intake_id}'")

        if intake.status in (IntakeStatus.QUEUED_FOR_PRODUCTION, IntakeStatus.PRODUCTION_ACTIVE, IntakeStatus.COMPLETED):
            raise ValueError(f"Cannot reject intake '{intake_id}' already admitted to production.")

        now_iso = datetime.now(timezone.utc).isoformat()
        updated = intake.model_copy(update={
            "status": IntakeStatus.REJECTED,
            "rejected_by": actor.worker_id,
            "rejected_at": now_iso,
            "rejection_reason": reason,
        })
        intake = self.db.update_intake(updated)

        self.db.record_event(
            event_type=PortalEventType.INTAKE_REJECTED,
            video_id=intake.video_id,
            actor_id=actor.worker_id,
            actor_role=actor.role,
            payload={"intake_id": intake_id, "reason": reason},
        )
        return intake

    def cancel_intake(self, actor: Worker, intake_id: str, reason: str) -> IntakeRecord:
        """Cancel an intake request prior to production processing."""
        RBACManager.verify_permission(actor, Permission.INTAKE_CANCEL)

        intake = self.db.get_intake(intake_id)
        if not intake:
            raise ValueError(f"Intake not found: '{intake_id}'")

        if intake.status in (IntakeStatus.PRODUCTION_ACTIVE, IntakeStatus.COMPLETED):
            raise ValueError(f"Cannot cancel intake '{intake_id}' actively in production or completed.")

        now_iso = datetime.now(timezone.utc).isoformat()
        updated = intake.model_copy(update={
            "status": IntakeStatus.CANCELLED,
            "cancelled_by": actor.worker_id,
            "cancelled_at": now_iso,
            "cancellation_reason": reason,
        })
        intake = self.db.update_intake(updated)

        self.db.record_event(
            event_type=PortalEventType.INTAKE_CANCELLED,
            video_id=intake.video_id,
            actor_id=actor.worker_id,
            actor_role=actor.role,
            payload={"intake_id": intake_id, "reason": reason},
        )
        return intake

    def admit_to_production(self, actor: Worker, intake_id: str, run_id: Optional[str] = None) -> Tuple[IntakeRecord, Job]:
        """
        Admit an approved intake into the production queue.
        Enforces single admission boundary and idempotency.
        """
        RBACManager.verify_permission(actor, Permission.INTAKE_ADMIT)

        intake = self.db.get_intake(intake_id)
        if not intake:
            raise ValueError(f"Intake not found: '{intake_id}'")

        return self.admission_adapter.admit_to_production(intake=intake, actor=actor, run_id=run_id)

    def get_intake_audit(self, actor: Worker, intake_id: str) -> List[PortalEvent]:
        """Fetch audit events for an intake."""
        RBACManager.verify_permission(actor, Permission.AUDIT_VIEW)
        intake = self.db.get_intake(intake_id)
        if not intake:
            raise ValueError(f"Intake not found: '{intake_id}'")

        # Events matching video_id or payload containing intake_id
        all_events = self.db.get_events_for_job(intake.linked_job_id) if intake.linked_job_id else []
        with self.db._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM portal_events WHERE video_id = ? OR payload_json LIKE ? ORDER BY timestamp ASC;",
                (intake.video_id, f'%"{intake_id}"%'),
            ).fetchall()
            events = [
                PortalEvent(
                    event_id=r["event_id"],
                    event_type=PortalEventType(r["event_type"]),
                    job_id=r["job_id"],
                    video_id=r["video_id"],
                    actor_id=r["actor_id"],
                    actor_role=WorkerRole(r["actor_role"]) if r["actor_role"] else None,
                    payload=json.loads(r["payload_json"]) if r["payload_json"] else {},
                    timestamp=r["timestamp"],
                )
                for r in rows
            ]
        return events
