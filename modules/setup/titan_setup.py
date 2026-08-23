"""
titan_setup.py
==============
Stage 11: Titan Mail Outreach Configuration & Health Check for TAI Setup Wizard.

Detects existing Titan Mail IMAP configuration (TITAN_EMAIL, TITAN_PASSWORD, TITAN_IMAP_HOST, TITAN_IMAP_PORT, TITAN_DRAFTS_FOLDER),
tests IMAP SSL connectivity, verifies authentication, checks Drafts folder availability, and performs safe draft-only health validation.
NEVER sends outreach emails.
"""

from __future__ import annotations

import imaplib
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from loguru import logger

from modules.config import (
    TITAN_DRAFTS_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
)
from modules.email_drafter import TitanImapDraftProvider
from modules.setup.config_manager import mask_secret, update_env_variable


def validate_titan_mail_configuration() -> Dict[str, Any]:
    """
    Stage 11: Inspects Titan Mail environment configuration and tests IMAP SSL connectivity.
    """
    titan_email = os.getenv("TITAN_EMAIL", TITAN_EMAIL).strip()
    titan_password = os.getenv("TITAN_PASSWORD", "").strip()
    imap_host = os.getenv("TITAN_IMAP_HOST", TITAN_IMAP_HOST).strip()
    imap_port = int(os.getenv("TITAN_IMAP_PORT", str(TITAN_IMAP_PORT)))
    drafts_folder = os.getenv("TITAN_DRAFTS_FOLDER", TITAN_DRAFTS_FOLDER).strip()

    res = {
        "titan_email": titan_email,
        "titan_password_configured": bool(titan_password),
        "imap_host": imap_host,
        "imap_port": imap_port,
        "drafts_folder": drafts_folder,
        "connection_successful": False,
        "auth_successful": False,
        "drafts_folder_verified": False,
        "checks": [],
        "passed": True,
    }

    res["checks"].append({"name": "Titan Email Account", "status": "✓", "detail": f"Account: {titan_email}", "type": "pass"})
    res["checks"].append({"name": "Titan IMAP Server", "status": "✓", "detail": f"Host: {imap_host}:{imap_port} (SSL)", "type": "pass"})

    if not titan_password:
        res["checks"].append({"name": "Titan Password", "status": "⚠", "detail": "TITAN_PASSWORD is not set in .env (Configure in Stage 11)", "type": "warn"})
        return res

    res["checks"].append({"name": "Titan Password", "status": "✓", "detail": f"Password configured ({mask_secret(titan_password)})", "type": "pass"})

    # Perform safe IMAP SSL Connection & Auth Test
    try:
        logger.info(f"[SETUP_TITAN] Connecting to IMAP SSL server {imap_host}:{imap_port}...")
        mail = imaplib.IMAP4_SSL(imap_host, imap_port)
        res["connection_successful"] = True

        logger.info(f"[SETUP_TITAN] Authenticating Titan Email {titan_email}...")
        mail.login(titan_email, titan_password)
        res["auth_successful"] = True

        # Check Drafts folder availability
        status, folders = mail.list()
        status_sel, _ = mail.select(f'"{drafts_folder}"')
        if status_sel == "OK":
            res["drafts_folder_verified"] = True
            res["checks"].append({"name": "Titan Mail IMAP Auth", "status": "✓", "detail": f"Authenticated & selected '{drafts_folder}' folder", "type": "pass"})
        else:
            res["checks"].append({"name": "Titan Mail IMAP Auth", "status": "⚠", "detail": f"Authenticated, but folder '{drafts_folder}' missing", "type": "warn"})

        try:
            mail.logout()
        except Exception:
            pass

    except imaplib.IMAP4.error as err:
        logger.error(f"[SETUP_TITAN] Titan IMAP login error: {err}")
        res["checks"].append({"name": "Titan Mail IMAP Auth", "status": "✗", "detail": f"Authentication failed: {err}", "type": "fail"})
        res["passed"] = False
    except Exception as exc:
        logger.error(f"[SETUP_TITAN] Titan IMAP connection error: {exc}")
        res["checks"].append({"name": "Titan Mail IMAP Auth", "status": "✗", "detail": f"Connection error: {exc}", "type": "fail"})
        res["passed"] = False

    return res


def configure_titan_password(password: str) -> bool:
    """
    Saves user-provided Titan Mail password to .env file securely.
    """
    return update_env_variable("TITAN_PASSWORD", password.strip())
