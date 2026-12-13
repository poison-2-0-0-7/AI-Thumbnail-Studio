"""
modules/control_center/prospecting_manager.py
=============================================
Authoritative Module 0B YouTube Prospecting Controller for TAI Control Center.
Delegates directly to the unified Module0BLifecycleManager subsystem.

Guarantees:
1. Single Authority: Powered by modules.module_0.prospect_0b.lifecycle_manager.
2. Same-Desktop Guarantee: Strict placement on same Windows Virtual Desktop as Control Center.
3. Safe Browser Process Lifecycle: Canonical persistent profile with safe lock checking.
4. Prevents duplicate sessions: Re-focuses existing session on same desktop.
5. Surfaces real-time lifecycle states: READY, STARTING, ACTIVE, FINISHED, STOPPED, ERROR.
6. Synchronizes selected creators/videos into creators.csv and selection state JSON.
7. Clean automatic handoff to Email Research upon selection completion.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from modules.config import (
    DEFAULT_CSV_PATH,
    MODULE0B_BROWSER_PROFILE_DIR,
    MODULE0B_SELECTION_STATE_PATH,
    PROJECT_ROOT,
)
from modules.module_0.prospect_0b.lifecycle_manager import (
    Module0BLifecycleManager,
    Module0BLifecycleState,
    ProspectingStatus,
    cleanup_stale_browser_processes,
    cleanup_stale_profile_locks,
    find_browser_window_authoritative,
    get_module0b_lifecycle_manager,
    get_profile_processes,
    is_profile_locked_by_live_browser,
    place_and_activate_browser_window,
    verify_runtime_window_state,
)
from modules.window_management import (
    activate_and_foreground_window,
    find_module0b_browser_window,
    focus_and_restore_module0b_window,
    get_control_center_hwnd_and_desktop,
    get_window_diagnostics,
    place_and_foreground_window,
    verify_module0b_window_ready,
)

# Re-export helper functions for backwards compatibility with existing tests and scripts
cleanup_stale_module0b_processes = cleanup_stale_browser_processes
cleanup_stale_module0b_locks = cleanup_stale_profile_locks
is_module0b_browser_process_running = is_profile_locked_by_live_browser


def get_module0b_session_forensics(profile_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Forensically inspect running processes and windows for Module 0B."""
    from modules.module_0b_close_guarantee import get_module0b_session_forensics as _fn
    return _fn(profile_dir=profile_dir)


class ProspectingManager(Module0BLifecycleManager):
    """
    Control Center Manager for Module 0B Human YouTube Prospecting sessions.
    Inherits authoritative lifecycle operations from Module0BLifecycleManager.
    """

    def __init__(
        self,
        csv_path: Optional[Union[str, Path]] = None,
        state_path: Optional[Union[str, Path]] = None,
        profile_dir: Optional[Union[str, Path]] = None,
        require_active_pipeline: bool = True,
    ) -> None:
        super().__init__(
            csv_path=csv_path or DEFAULT_CSV_PATH,
            state_path=state_path or MODULE0B_SELECTION_STATE_PATH,
            profile_dir=profile_dir or MODULE0B_BROWSER_PROFILE_DIR,
            require_active_pipeline=require_active_pipeline,
        )


def get_prospecting_manager() -> ProspectingManager:
    """Return the global authoritative ProspectingManager singleton."""
    return get_module0b_lifecycle_manager()
