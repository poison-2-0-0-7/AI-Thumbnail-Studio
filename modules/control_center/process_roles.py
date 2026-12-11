"""
modules/control_center/process_roles.py
=======================================
Authoritative Process Role Management and Single-Owner Pipeline Guard.

Enforces strict single-owner architecture across TAI processes:
- Only CONTROL_CENTER_SERVER processes are authorized to instantiate PipelineManager,
  coordinate downstream pipeline stages, and dispatch multi-worker Gemini generations.
- Standalone Module 0B child processes (MODULE_0B_STANDALONE) are strictly confined
  to the human selection interface and prevented from creating a local PipelineManager
  or launching downstream workers.
"""

from __future__ import annotations

import os
import sys
from enum import Enum
from typing import Optional, Union
from loguru import logger


class ProcessRole(str, Enum):
    CONTROL_CENTER_SERVER = "CONTROL_CENTER_SERVER"
    MODULE_0B_STANDALONE = "MODULE_0B_STANDALONE"
    CLI_WORKER = "CLI_WORKER"
    UNKNOWN = "UNKNOWN"


ENV_PROCESS_ROLE = "TAI_PROCESS_ROLE"
ENV_STANDALONE_MODULE0B = "TAI_STANDALONE_MODULE0B"
ENV_MODULE0B_SESSION_ID = "TAI_MODULE0B_SESSION_ID"


def set_process_role(role: Union[str, ProcessRole]) -> None:
    """Explicitly assign the authoritative process role for the current OS process."""
    role_str = role.value if isinstance(role, ProcessRole) else str(role)
    os.environ[ENV_PROCESS_ROLE] = role_str
    logger.debug(f"[PROCESS_ROLES] PID {os.getpid()} authoritative role set to: {role_str}")


def reset_process_roles() -> None:
    """
    Completely clear all process role environment flags, standalone markers,
    and stale session IDs to ensure fresh run isolation.
    """
    for var in (ENV_PROCESS_ROLE, ENV_STANDALONE_MODULE0B, ENV_MODULE0B_SESSION_ID):
        os.environ.pop(var, None)
    logger.debug("[PROCESS_ROLES] Cleared all process role and session environment variables.")


def clear_standalone_session() -> None:
    """
    Clear standalone session markers (TAI_STANDALONE_MODULE0B, TAI_MODULE0B_SESSION_ID)
    while preserving the explicit server role if configured.
    """
    for var in (ENV_STANDALONE_MODULE0B, ENV_MODULE0B_SESSION_ID):
        os.environ.pop(var, None)
    logger.debug("[PROCESS_ROLES] Cleared standalone Module 0B session environment markers.")


def get_process_role() -> str:
    """
    Authoritatively resolve the current process role using environment flags,
    session indicators, and command-line arguments.
    """
    explicit_role = os.environ.get(ENV_PROCESS_ROLE)
    if explicit_role:
        return explicit_role

    # Check standalone environment indicators
    if os.environ.get(ENV_STANDALONE_MODULE0B) == "1":
        return ProcessRole.MODULE_0B_STANDALONE.value

    # If a session ID is present without explicit server role, it indicates standalone Module 0B
    if os.environ.get(ENV_MODULE0B_SESSION_ID) and explicit_role != ProcessRole.CONTROL_CENTER_SERVER.value:
        return ProcessRole.MODULE_0B_STANDALONE.value

    # Check sys.argv for standalone Module 0B invocation
    argv_str = " ".join(sys.argv).lower()
    if "--standalone" in argv_str and ("module-0b" in argv_str or "module_0b" in argv_str):
        return ProcessRole.MODULE_0B_STANDALONE.value

    return ProcessRole.UNKNOWN.value


def is_standalone_module0b_process() -> bool:
    """
    Returns True if the current process is a standalone Module 0B child process.
    Detects role using authoritative environment variables, session markers, and CLI parameters.
    """
    role = get_process_role()
    if role == ProcessRole.MODULE_0B_STANDALONE.value:
        return True
    if os.environ.get(ENV_STANDALONE_MODULE0B) == "1":
        return True
    if os.environ.get(ENV_MODULE0B_SESSION_ID) and role != ProcessRole.CONTROL_CENTER_SERVER.value:
        return True
    argv_str = " ".join(sys.argv).lower()
    if "--standalone" in argv_str and ("module-0b" in argv_str or "module_0b" in argv_str):
        return True
    return False


def is_server_process() -> bool:
    """Returns True if the current process is the Control Center server."""
    return get_process_role() == ProcessRole.CONTROL_CENTER_SERVER.value


def assert_pipeline_owner(action_name: str = "pipeline operation") -> None:
    """
    Fail-closed ownership guard.

    Raises RuntimeError if called from a standalone Module 0B process.
    Guarantees that rogue or child processes cannot instantiate PipelineManager
    or launch concurrent browser sessions on shared profiles.
    """
    if is_standalone_module0b_process():
        err_msg = (
            f"Fail-closed guard active: Standalone Module 0B process (PID {os.getpid()}) "
            f"is forbidden from performing '{action_name}'. Downstream pipeline execution, "
            f"generation worker dispatch, and PipelineManager lifecycle are strictly reserved "
            f"for the single-owner Control Center server process."
        )
        logger.critical(f"[FAIL_CLOSED_GUARD] {err_msg}")
        raise RuntimeError(err_msg)
