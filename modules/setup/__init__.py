"""
modules/setup package
=====================
Production-Grade First-Run Setup & Repair Architecture for AI Thumbnail Studio (TAI).
"""

from modules.setup.orchestrator import SetupOrchestrator
from modules.setup.state_manager import SetupStateManager
from modules.setup.wizard_ui import SetupWizardGUI

__all__ = [
    "SetupStateManager",
    "SetupOrchestrator",
    "SetupWizardGUI",
]
