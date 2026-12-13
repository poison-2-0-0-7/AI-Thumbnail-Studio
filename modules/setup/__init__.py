"""
modules/setup package
=====================
Production-Grade Setup & Bootstrap Architecture for AI Thumbnail Studio (TAI).
"""

from modules.setup.auth_inventory import (
    AuthServiceItem,
    AuthStatus,
    CanonicalAuthRegistry,
    ServiceCategory,
)
from modules.setup.browser_auth_flow import BrowserAuthFlow
from modules.setup.config_manager import (
    initialize_environment_configuration,
    mask_secret,
    update_env_variable,
)
from modules.setup.setup_app import SetupApplication
from modules.setup.state_manager import SetupStateManager
from modules.setup.validator import (
    run_full_system_audit,
    validate_chatgpt_account,
    validate_gemini_account,
    validate_module0b_account,
    validate_node_tools,
    validate_ollama_vision,
    validate_playwright_chromium,
    validate_system_chrome,
    validate_telegram_bots,
    validate_titan_mail,
    validate_worker_portal_db,
)

__all__ = [
    "AuthServiceItem",
    "AuthStatus",
    "CanonicalAuthRegistry",
    "ServiceCategory",
    "BrowserAuthFlow",
    "SetupApplication",
    "SetupStateManager",
    "mask_secret",
    "update_env_variable",
    "initialize_environment_configuration",
    "run_full_system_audit",
    "validate_system_chrome",
    "validate_playwright_chromium",
    "validate_node_tools",
    "validate_worker_portal_db",
    "validate_gemini_account",
    "validate_chatgpt_account",
    "validate_module0b_account",
    "validate_titan_mail",
    "validate_telegram_bots",
    "validate_ollama_vision",
]
