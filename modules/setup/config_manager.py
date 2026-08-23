"""
config_manager.py
=================
Stage 5: Environment & Configuration Manager for TAI Setup Wizard.

Manages safe loading, creation of .env files from templates, secret masking, and environment validation.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from loguru import logger

from modules.config import PROJECT_ROOT


def mask_secret(val: Optional[str]) -> str:
    """
    Masks sensitive token/password string safely for UI/logging display.
    Example: 'sk-1234567890abcdef' -> 'sk-************cdef'
    """
    if not val:
        return "Not Configured"
    val = val.strip()
    if len(val) <= 6:
        return "******"
    prefix = val[:3]
    suffix = val[-4:]
    return f"{prefix}{'*' * (len(val) - 7)}{suffix}"


def initialize_environment_configuration() -> Dict[str, Any]:
    """
    Stage 5: Inspects .env file, creates .env template if missing, and reports configuration keys.
    """
    env_file = PROJECT_ROOT / ".env"
    env_example = PROJECT_ROOT / ".env.example"

    res = {
        "env_exists": env_file.exists(),
        "created_from_example": False,
        "checks": [],
        "passed": True,
    }

    if not env_file.exists():
        if env_example.exists():
            try:
                env_file.write_text(env_example.read_text(encoding="utf-8"), encoding="utf-8")
                res["created_from_example"] = True
                res["checks"].append({"name": "Configuration File (.env)", "status": "✓", "detail": "Created .env from .env.example", "type": "pass"})
            except Exception as exc:
                res["checks"].append({"name": "Configuration File (.env)", "status": "✗", "detail": f"Failed creating .env: {exc}", "type": "fail"})
                res["passed"] = False
        else:
            # Create fresh minimal .env template
            default_env = """# AI THUMBNAIL STUDIO (TAI) ENVIRONMENT CONFIGURATION
# Set your API keys and service configurations below.

# Active Email Provider strategy ("titan" or "gmail")
TAI_EMAIL_PROVIDER=titan

# Titan Mail Account Configuration
TITAN_EMAIL=afsar@aithumbnailstudio.in
TITAN_PASSWORD=
TITAN_IMAP_HOST=imap.titan.email
TITAN_IMAP_PORT=993
TITAN_DRAFTS_FOLDER=Drafts

# Telegram Bot Configuration
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=

# AI API Keys
GEMINI_API_KEY=
GROQ_API_KEY=
"""
            try:
                env_file.write_text(default_env, encoding="utf-8")
                res["checks"].append({"name": "Configuration File (.env)", "status": "✓", "detail": "Created fresh .env template", "type": "pass"})
            except Exception as exc:
                res["checks"].append({"name": "Configuration File (.env)", "status": "✗", "detail": f"Failed creating .env: {exc}", "type": "fail"})
                res["passed"] = False
    else:
        res["checks"].append({"name": "Configuration File (.env)", "status": "✓", "detail": f".env file verified at {env_file}", "type": "pass"})

    return res


def update_env_variable(key: str, value: str) -> bool:
    """
    Safely updates or appends a key=value pair in .env file without destroying comments.
    """
    env_file = PROJECT_ROOT / ".env"
    lines = []
    if env_file.exists():
        lines = env_file.read_text(encoding="utf-8").splitlines()

    updated = False
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k, _ = stripped.split("=", 1)
            if k.strip() == key:
                new_lines.append(f"{key}={value}")
                updated = True
                continue
        new_lines.append(line)

    if not updated:
        new_lines.append(f"{key}={value}")

    try:
        env_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        os.environ[key] = value
        logger.info(f"[CONFIG] Updated environment variable '{key}' in .env (Value: {mask_secret(value)})")
        return True
    except Exception as exc:
        logger.error(f"[CONFIG] Failed updating .env key '{key}': {exc}")
        return False
