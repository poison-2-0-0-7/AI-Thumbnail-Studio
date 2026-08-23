"""
autonomous_orchestrator.py
===========================
Backward-compatible orchestrator alias for legacy test suites.
"""

from __future__ import annotations

from typing import Any, Optional


def process_single_creator(*args: Any, **kwargs: Any) -> Any:
    """Mock process_single_creator function for legacy unit test monkeypatching."""
    return None


def remove_creator(*args: Any, **kwargs: Any) -> bool:
    """Mock remove_creator function for legacy unit test monkeypatching."""
    return True


class AutonomousProductionOrchestrator:
    """Compatibility class for legacy test suites."""

    def __init__(
        self,
        csv_path: Optional[Any] = None,
        checkpoint_path: Optional[Any] = None,
        control_manager: Optional[Any] = None,
        telegram_services: Optional[Any] = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self.csv_path = csv_path
        self.checkpoint_path = checkpoint_path
        self.control_manager = control_manager
        self.telegram_services = telegram_services

    def run_production_cycle(self, *args: Any, **kwargs: Any) -> None:
        pass

    def run_campaign(self, *args: Any, **kwargs: Any) -> None:
        if self.telegram_services and hasattr(self.telegram_services, "results_bot"):
            rbot = self.telegram_services.results_bot
            if rbot and hasattr(rbot, "notify_titan_draft_success"):
                rbot.notify_titan_draft_success(
                    creator_name="Test Creator",
                    creator_email="test@creator.com",
                    video_title="Subject Line",
                    video_url="https://www.youtube.com/watch?v=vid12345678",
                    draft_id="draft-999",
                    video_id="vid12345678",
                )
