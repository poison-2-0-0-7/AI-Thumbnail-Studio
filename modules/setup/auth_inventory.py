"""
modules/setup/auth_inventory.py
================================
Canonical Authentication & Service Registry for AI Thumbnail Studio Setup & Bootstrap.

Defines all external services, accounts, browser profiles, tokens, and storage dependencies
used across the AI Thumbnail Studio production pipeline.
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    MODULE0B_EMAIL_RESEARCH_PROFILE_DIR,
    PROJECT_ROOT,
    TITAN_DRAFTS_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
)


class AuthStatus(str, Enum):
    """Explicit status indicators for setup and auth validation."""
    AUTHENTICATED = "AUTHENTICATED"                     # Logged in and session active
    READY = "READY"                                     # Configured and healthy
    REAUTHENTICATION_REQUIRED = "REAUTHENTICATION_REQ"  # Expired / challenge encountered
    LOGIN_REQUIRED = "LOGIN_REQUIRED"                   # Never signed in / no profile
    VALIDATION_FAILED = "VALIDATION_FAILED"             # Error connecting / invalid credentials
    NOT_INSTALLED = "NOT_INSTALLED"                     # Missing binary / engine
    OPTIONAL = "OPTIONAL"                               # Optional component not configured

    def display_symbol(self) -> str:
        mapping = {
            AuthStatus.AUTHENTICATED: "[PASS] AUTHENTICATED",
            AuthStatus.READY: "[PASS] READY",
            AuthStatus.REAUTHENTICATION_REQUIRED: "[WARN] REAUTH REQUIRED",
            AuthStatus.LOGIN_REQUIRED: "[REQ]  LOGIN REQUIRED",
            AuthStatus.VALIDATION_FAILED: "[FAIL] VALIDATION FAILED",
            AuthStatus.NOT_INSTALLED: "[FAIL] NOT INSTALLED",
            AuthStatus.OPTIONAL: "[-]    OPTIONAL",
        }
        return mapping.get(self, self.value)

    def is_passing(self) -> bool:
        return self in (AuthStatus.AUTHENTICATED, AuthStatus.READY, AuthStatus.OPTIONAL)


class ServiceCategory(str, Enum):
    BROWSER_PROFILE = "Browser Profile"
    EMAIL_SERVICE = "Email Outreach"
    AI_API = "AI API & Cloud Services"
    LOCAL_AI = "Local Vision AI Engine"
    BOT_CONTROLLER = "Telegram Mobile Control"
    SYSTEM_TOOL = "System Tools & Storage"


class AuthServiceItem(BaseModel):
    """Metadata and live status model for a single auth dependency."""
    service_id: str
    display_name: str
    category: ServiceCategory
    required: bool = True
    status: AuthStatus = AuthStatus.LOGIN_REQUIRED
    detail: str = ""
    profile_path: Optional[Path] = None
    env_keys: List[str] = Field(default_factory=list)
    login_url: Optional[str] = None
    help_url: Optional[str] = None
    last_checked: Optional[str] = None
    quarantine_reason: Optional[str] = None


class CanonicalAuthRegistry:
    """
    Central inventory registry defining all services and profiles.
    """

    @staticmethod
    def get_canonical_inventory() -> List[AuthServiceItem]:
        """Returns full list of all services tracked by the setup engine."""
        return [
            # 1. System Requirements & Runtimes
            AuthServiceItem(
                service_id="system_chrome",
                display_name="Google Chrome Executable",
                category=ServiceCategory.SYSTEM_TOOL,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="Locates official Chrome binary for clean manual login without automation blocks",
            ),
            AuthServiceItem(
                service_id="playwright_chromium",
                display_name="Playwright Chromium Engine",
                category=ServiceCategory.SYSTEM_TOOL,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="Playwright headless browser engine for automated generation",
            ),
            AuthServiceItem(
                service_id="node_tools",
                display_name="Node.js & Gemini Watermark Remover",
                category=ServiceCategory.SYSTEM_TOOL,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="Node/npx CLI tool (@pilio/gemini-watermark-remover) for local watermark removal",
            ),
            AuthServiceItem(
                service_id="worker_portal_db",
                display_name="Worker Portal Database & Storage",
                category=ServiceCategory.SYSTEM_TOOL,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="SQLite database (data/worker_portal.db) & directory structures",
            ),

            # 2. Gemini Multi-Account Browser Rotation Pool (Accounts 1-4)
            AuthServiceItem(
                service_id="gemini_account_1",
                display_name="Gemini Pool: Account 1 (Slot 1)",
                category=ServiceCategory.BROWSER_PROFILE,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="Primary Gemini Web profile (Slot 1)",
                profile_path=ACCOUNT_1_PROFILE_DIR,
                login_url="https://gemini.google.com/app",
            ),
            AuthServiceItem(
                service_id="gemini_account_2",
                display_name="Gemini Pool: Account 2 (Slot 2)",
                category=ServiceCategory.BROWSER_PROFILE,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="Gemini Web profile (Slot 2) for concurrency & rate-limit rotation",
                profile_path=ACCOUNT_2_PROFILE_DIR,
                login_url="https://gemini.google.com/app",
            ),
            AuthServiceItem(
                service_id="gemini_account_3",
                display_name="Gemini Pool: Account 3 (Slot 3)",
                category=ServiceCategory.BROWSER_PROFILE,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="Gemini Web profile (Slot 3) for concurrency & rate-limit rotation",
                profile_path=ACCOUNT_3_PROFILE_DIR,
                login_url="https://gemini.google.com/app",
            ),
            AuthServiceItem(
                service_id="gemini_account_4",
                display_name="Gemini Pool: Account 4 (Slot 4)",
                category=ServiceCategory.BROWSER_PROFILE,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="Gemini Web profile (Slot 4) for concurrency & rate-limit rotation",
                profile_path=ACCOUNT_4_PROFILE_DIR,
                login_url="https://gemini.google.com/app",
            ),

            # 3. ChatGPT Web Creative Fallback
            AuthServiceItem(
                service_id="chatgpt_fallback",
                display_name="ChatGPT Web Fallback Account",
                category=ServiceCategory.BROWSER_PROFILE,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="Dedicated ChatGPT profile for policy-refusal creative thumbnail fallback",
                profile_path=DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
                login_url="https://chatgpt.com/",
            ),

            # 4. Module 0B & YouTube Discovery Profiles
            AuthServiceItem(
                service_id="module0b_google",
                display_name="Module 0B Prospecting Profile",
                category=ServiceCategory.BROWSER_PROFILE,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="Dedicated browser profile for YouTube business email extraction & research",
                profile_path=MODULE0B_EMAIL_RESEARCH_PROFILE_DIR,
                login_url="https://www.youtube.com/",
            ),

            # 5. Email Outreach Providers (Titan IMAP & Gmail OAuth)
            AuthServiceItem(
                service_id="titan_mail_imap",
                display_name="Titan Mail (IMAP Drafts)",
                category=ServiceCategory.EMAIL_SERVICE,
                required=True,
                status=AuthStatus.LOGIN_REQUIRED,
                detail="IMAP SSL credentials for non-destructive outreach draft creation",
                env_keys=["TITAN_EMAIL", "TITAN_PASSWORD", "TITAN_IMAP_HOST", "TITAN_IMAP_PORT", "TITAN_DRAFTS_FOLDER"],
            ),
            AuthServiceItem(
                service_id="gmail_oauth",
                display_name="Gmail API OAuth Integration",
                category=ServiceCategory.EMAIL_SERVICE,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="OAuth token (data/credentials/gmail_token.json) for Gmail draft creation",
                env_keys=["TAI_EMAIL_PROVIDER"],
            ),

            # 6. AI APIs & Local Vision Models
            AuthServiceItem(
                service_id="gemini_api_key",
                display_name="Google Gemini REST API",
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="GEMINI_API_KEY for story analysis & prompt compilation",
                env_keys=["GEMINI_API_KEY", "GEMINI_ANALYSIS_MODEL"],
            ),
            AuthServiceItem(
                service_id="groq_api_key",
                display_name="Groq Cloud LLM API",
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="GROQ_API_KEY for fast prompt generation",
                env_keys=["GROQ_API_KEY"],
            ),
            AuthServiceItem(
                service_id="youtube_api_key",
                display_name="YouTube Data v3 API",
                category=ServiceCategory.AI_API,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="YOUTUBE_API_KEY for channel & video metadata scraping",
                env_keys=["YOUTUBE_API_KEY"],
            ),
            AuthServiceItem(
                service_id="ollama_vision",
                display_name="Ollama Local Vision AI (qwen3-vl)",
                category=ServiceCategory.LOCAL_AI,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="Local Ollama daemon at http://localhost:11434 with qwen3-vl:8b-instruct",
            ),

            # 7. Telegram Mobile Remote Control
            AuthServiceItem(
                service_id="telegram_mobile_control",
                display_name="Telegram Mobile Remote Control",
                category=ServiceCategory.BOT_CONTROLLER,
                required=False,
                status=AuthStatus.OPTIONAL,
                detail="Telegram Approval & Commander bots for mobile notifications & remote control",
                env_keys=[
                    "TELEGRAM_APPROVAL_BOT_TOKEN",
                    "TELEGRAM_COMMANDER_BOT_TOKEN",
                    "TELEGRAM_PROGRESS_BOT_TOKEN",
                    "TELEGRAM_RESULTS_BOT_TOKEN",
                    "TELEGRAM_BOT_TOKEN",
                    "TELEGRAM_CHAT_ID",
                ],
            ),
        ]
