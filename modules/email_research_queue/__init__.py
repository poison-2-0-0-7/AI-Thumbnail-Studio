"""
Email Research Queue Package
============================
Human Manual Email Research Workflow & Real-Time CSV Synchronization.
"""

from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
from modules.email_research_queue.controller_ui import EmailResearchControllerCLI, EmailResearchControllerGUI
from modules.email_research_queue.models import QueueItem, QueueStatus, QueueSummary
from modules.email_research_queue.queue_manager import EmailResearchQueueManager
from modules.email_research_queue.service import EmailResearchQueueService, launch_email_research_controller
from modules.email_research_queue.url_resolver import resolve_channel_home_url

__all__ = [
    "QueueItem",
    "QueueStatus",
    "QueueSummary",
    "EmailResearchQueueManager",
    "EmailResearchQueueService",
    "ResearchBrowserLauncher",
    "EmailResearchControllerGUI",
    "EmailResearchControllerCLI",
    "resolve_channel_home_url",
    "launch_email_research_controller",
]
