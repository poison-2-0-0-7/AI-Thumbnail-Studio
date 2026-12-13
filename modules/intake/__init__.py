"""
modules/intake/__init__.py
==========================
Production Intake & Creator Onboarding Layer.
Provides operator-controlled creator submission, validation, duplicate protection,
operator approval workflow, and transactional admission into the frozen production pipeline.
"""

from modules.intake.validator import IntakeValidator
from modules.intake.service import IntakeService
from modules.worker_portal.domain import IntakeFilter, IntakeRecord, IntakeStatus

__all__ = [
    "IntakeValidator",
    "IntakeService",
    "IntakeRecord",
    "IntakeStatus",
    "IntakeFilter",
]
