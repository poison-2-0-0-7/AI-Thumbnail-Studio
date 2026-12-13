"""
modules/email_searcher_portal/__init__.py
=========================================
Production Email Searcher Portal Package.
"""

from modules.email_searcher_portal.models import (
    EmailSearcherItem,
    EmailSearcherQueueSummary,
    EmailSearcherStatus,
)
from modules.email_searcher_portal.portal_ui import (
    EmailSearcherCLI,
    EmailSearcherPortalGUI,
)
from modules.email_searcher_portal.queue_manager import (
    DEFAULT_EMAIL_SEARCHER_QUEUE_PATH,
    EmailSearcherQueueManager,
)
from modules.email_searcher_portal.validation import (
    VALID_EMAIL_SOURCES,
    validate_manual_email,
)
from modules.email_searcher_portal.workflow import (
    print_email_discovery_summary,
    run_automated_discovery_phase,
    run_email_searcher_workflow,
)

__all__ = [
    "EmailSearcherItem",
    "EmailSearcherStatus",
    "EmailSearcherQueueSummary",
    "EmailSearcherQueueManager",
    "DEFAULT_EMAIL_SEARCHER_QUEUE_PATH",
    "EmailSearcherPortalGUI",
    "EmailSearcherCLI",
    "VALID_EMAIL_SOURCES",
    "validate_manual_email",
    "run_automated_discovery_phase",
    "print_email_discovery_summary",
    "run_email_searcher_workflow",
]
