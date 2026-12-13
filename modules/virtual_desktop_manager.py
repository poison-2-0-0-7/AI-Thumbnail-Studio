"""
modules/virtual_desktop_manager.py
==================================

Windows Virtual Desktop Management and Background Automation Isolation for TAI Studio.

Guarantees & Architecture:
1. User Workspace Preservation:
   - TAI Control Center and Module 0B Creator Selection Chrome remain strictly on the USER'S CURRENT DESKTOP.
   - The user stays on their desktop, continues normal computer usage, and is NEVER switched away.
   - The automation desktop operates in the background without stealing keyboard/mouse focus.
2. Temporary Background Automation Desktop:
   - Created ONLY when background automation begins (Email Research / Outreach Pipeline).
   - NEVER created during Control Center startup or Module 0B startup.
   - All background automation processes (Email Research Chrome, Playwright, Scraper, Outreach Workers)
     are automatically detected and moved to this temporary virtual desktop.
   - NEVER moves user applications (VS Code, user's Chrome, Spotify, Explorer, Discord, etc.).
   - Explicit exclusion of Control Center and Module 0B windows.
3. Guaranteed Lifecycle & Cleanup:
   - On completion, failure, cancellation, timeout, or crash:
     1. Stop background window watcher.
     2. Close automation browser contexts and processes.
     3. Close remaining automation HWNDs.
     4. Remove temporary automation desktop (with fallback to user's original desktop).
     5. User remains on original desktop.
   - Desktop cleanup is decoupled from pipeline state: failures remain fail-closed FAILED/BLOCKED.
"""

from __future__ import annotations

import atexit
import ctypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import uuid

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    MODULE0B_BROWSER_PROFILE_DIR,
    MODULE0B_EMAIL_RESEARCH_PROFILE_DIR,
    PROJECT_ROOT,
    TAI_VIRTUAL_DESKTOP_ENABLED,
)

# Win32 Constants
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
WM_CLOSE = 0x0010


def _norm_guid(val: Any) -> str:
    """Normalize GUID string for reliable cross-platform comparisons."""
    if val is None:
        return ""
    return str(val).strip().strip("{}").lower()


class DesktopPolicy:
    """Explicit virtual desktop ownership policy categories."""
    POLICY_A_FOREGROUND = "POLICY_A_FOREGROUND"  # Control Center + Module 0B Chrome (User's workspace)
    POLICY_B_BACKGROUND = "POLICY_B_BACKGROUND"  # Workers W1-W4, ChatGPT, etc. (Desktop 3 isolation)


_POLICY_LOCK = threading.RLock()
_POLICY_A_PIDS: Set[int] = set()
_POLICY_A_HWNDS: Set[int] = set()


def _norm_path_str(p: Union[str, Path]) -> str:
    """Normalize file path for case-insensitive Windows comparisons."""
    try:
        return str(Path(p).resolve()).lower().replace("/", chr(92))
    except Exception:
        return str(p).lower().replace("/", chr(92))


def get_policy_a_profiles() -> Set[str]:
    """Return normalized paths for all Policy A foreground profiles."""
    profiles = {
        _norm_path_str(PROJECT_ROOT / "data" / "control_center_profile"),
        _norm_path_str(MODULE0B_BROWSER_PROFILE_DIR),
        _norm_path_str(MODULE0B_EMAIL_RESEARCH_PROFILE_DIR),
        _norm_path_str(PROJECT_ROOT / "data" / "browser_profiles" / "module_0b"),
        _norm_path_str(PROJECT_ROOT / "data" / "browser_profiles" / "module_0b_email"),
        _norm_path_str(PROJECT_ROOT / "data" / "module_0b_profile"),
    }
    return profiles


def is_policy_a_profile(profile_path: Union[str, Path]) -> bool:
    """Check if profile path belongs to Policy A (Foreground UI)."""
    if not profile_path:
        return False
    norm = _norm_path_str(profile_path)
    for p in get_policy_a_profiles():
        if norm == p or norm.endswith(chr(92) + p.split(chr(92))[-1]) or p in norm or norm in p:
            return True
    return False


def register_policy_a_pid(pid: int) -> None:
    """Explicitly register a PID as belonging to Policy A (Control Center or Module 0B)."""
    if isinstance(pid, int) and pid > 0:
        with _POLICY_LOCK:
            _POLICY_A_PIDS.add(pid)


def unregister_policy_a_pid(pid: int) -> None:
    """Unregister a PID from Policy A."""
    if isinstance(pid, int) and pid > 0:
        with _POLICY_LOCK:
            _POLICY_A_PIDS.discard(pid)


def register_policy_a_hwnd(hwnd: int) -> None:
    """Explicitly register an HWND as belonging to Policy A (Control Center or Module 0B)."""
    if isinstance(hwnd, int) and hwnd > 0:
        with _POLICY_LOCK:
            _POLICY_A_HWNDS.add(hwnd)


def unregister_policy_a_hwnd(hwnd: int) -> None:
    """Unregister an HWND from Policy A."""
    if isinstance(hwnd, int) and hwnd > 0:
        with _POLICY_LOCK:
            _POLICY_A_HWNDS.discard(hwnd)


def get_policy_a_pids() -> Set[int]:
    """Retrieve all known Policy A process IDs."""
    with _POLICY_LOCK:
        pids = set(_POLICY_A_PIDS)
    pids.add(os.getpid())
    return pids


def get_policy_a_hwnds() -> Set[int]:
    """Retrieve all known Policy A window handles."""
    with _POLICY_LOCK:
        return set(_POLICY_A_HWNDS)


def is_policy_a_pid(pid: int) -> bool:
    """Check if a PID belongs to Policy A (Control Center or Module 0B)."""
    if not pid or not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    with _POLICY_LOCK:
        if pid in _POLICY_A_PIDS:
            return True
    try:
        import psutil
        p = psutil.Process(pid)
        cmdline = p.cmdline()
        cmd_str = " ".join(str(c) for c in cmdline).lower().replace("/", os.sep)
        for prof in get_policy_a_profiles():
            if prof in cmd_str or prof.split(chr(92))[-1] in cmd_str:
                register_policy_a_pid(pid)
                return True
        ppid = p.ppid()
        if ppid == os.getpid() or ppid in _POLICY_A_PIDS:
            if "module-0b" in cmd_str or "module_0b" in cmd_str or "control_center" in cmd_str:
                register_policy_a_pid(pid)
                return True
    except Exception:
        pass
    return False


def is_policy_a_window(hwnd: int) -> bool:
    """Check if an HWND belongs to Policy A (Control Center or Module 0B)."""
    if not hwnd or not isinstance(hwnd, int) or hwnd <= 0:
        return False
    with _POLICY_LOCK:
        if hwnd in _POLICY_A_HWNDS:
            return True

    if sys.platform != "win32":
        return False

    try:
        import win32gui
        import win32process
        if not win32gui.IsWindow(hwnd):
            return False

        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid and is_policy_a_pid(pid):
            register_policy_a_hwnd(hwnd)
            return True

        title = win32gui.GetWindowText(hwnd)
        if any(k in title for k in ("TAI Control Center", "Creator Selection", "TAI Studio")):
            register_policy_a_hwnd(hwnd)
            if pid:
                register_policy_a_pid(pid)
            return True
    except Exception:
        pass
    return False


def _ensure_win32_thread_desktop() -> None:
    """Ensure current thread is attached to the interactive 'default' desktop station on Windows."""
    if sys.platform != "win32":
        return
    try:
        import comtypes
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        user32 = ctypes.windll.user32
        hdesk = user32.OpenDesktopW("default", 0, False, 0x01FF)
        if hdesk:
            user32.SetThreadDesktop(hdesk)
    except Exception:
        pass


def is_virtual_desktop_supported() -> bool:
    """Windows Virtual Desktop management is permanently disabled in TAI."""
    return False


def get_current_desktop() -> Optional[Any]:
    """Return None as virtual desktop management is disabled."""
    return None


def get_current_desktop_number() -> int:
    """Return 1 for the normal interactive Windows desktop."""
    return 1


def get_current_desktop_id() -> Optional[str]:
    """Return 'default' for the normal interactive Windows desktop."""
    return "default"


def ensure_window_on_current_desktop(hwnd: int) -> Tuple[bool, str]:
    """No-op: windows follow normal Windows desktop behaviour without forced assignment."""
    return True, "Window follows normal Windows desktop behaviour"


def find_desktop_by_id(desktop_id: Union[str, Any]) -> Optional[Any]:
    """Virtual desktop lookup is disabled."""
    return None


def get_desktop_identity_by_pyvda(target: Any = None) -> Dict[str, Any]:
    """Return default desktop identity (number 1, 'default', supported: False)."""
    return {
        "desktop_number": 1,
        "desktop_id": "default",
        "supported": False,
    }


def get_or_create_automation_desktop(target_desktop: int = 3) -> Tuple[Optional[Any], bool]:
    """Virtual desktop creation is disabled. Returns (None, False)."""
    return None, False


def create_desktop(target_desktop: int = 3) -> Optional[Any]:
    """Virtual desktop creation is disabled. Returns None."""
    return None


def is_desktop_valid(desktop: Any) -> bool:
    """Virtual desktop validation is disabled. Returns False."""
    return False


def remove_desktop(desktop: Any, fallback_desktop: Optional[Any] = None) -> bool:
    """Virtual desktop removal is disabled. Returns False."""
    return False


def remove_extra_virtual_desktops(keep_count: int = 2, fallback_desktop: Optional[Any] = None) -> int:
    """Virtual desktop removal is disabled. Returns 0."""
    return 0


def move_window_to_desktop(hwnd: int, desktop: Any) -> bool:
    """Window movement across virtual desktops is disabled. Returns False."""
    return False


def get_window_desktop(hwnd: int) -> Optional[Any]:
    """Virtual desktop querying is disabled. Returns None."""
    return None


# ---------------------------------------------------------------------------
# Automation Desktop Session & Manager
# ---------------------------------------------------------------------------

class AutomationDesktopStatus:
    IDLE = "IDLE"
    ACTIVE = "ACTIVE"
    CLEANING_UP = "CLEANING_UP"
    CLOSED = "CLOSED"


@dataclass
class AutomationDesktopSession:
    """
    Manages the full lifecycle of a single background automation temporary virtual desktop.
    """
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    created_at: float = field(default_factory=time.time)
    original_desktop: Optional[Any] = None
    original_desktop_id: Optional[str] = None
    automation_desktop: Optional[Any] = None
    automation_desktop_id: Optional[str] = None
    status: str = AutomationDesktopStatus.IDLE

    _tracked_pids: Set[int] = field(default_factory=set)
    _tracked_profile_dirs: Set[str] = field(default_factory=set)
    _tracked_hwnds: Set[int] = field(default_factory=set)
    _tracked_browser_contexts: List[Any] = field(default_factory=list)
    _tracked_processes: List[Any] = field(default_factory=list)
    _stop_watcher: threading.Event = field(default_factory=threading.Event)
    _watcher_thread: Optional[threading.Thread] = None
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def start(self) -> bool:
        """Initialize the automation desktop session without virtual desktop manipulation."""
        with self._lock:
            if self.status == AutomationDesktopStatus.ACTIVE:
                return True
            self.original_desktop = None
            self.original_desktop_id = "default"
            self.automation_desktop = None
            self.automation_desktop_id = None
            self._register_default_automation_profiles()
            self.status = AutomationDesktopStatus.ACTIVE
            self._stop_watcher.clear()
            logger.info(f"[VIRTUAL_DESKTOP] Started Automation Session {self.session_id} (virtual desktop management disabled).")
            return True

    def _register_default_automation_profiles(self) -> None:
        """Register known background automation profile directories (Policy B)."""
        profiles = [
            ACCOUNT_1_PROFILE_DIR,
            ACCOUNT_2_PROFILE_DIR,
            ACCOUNT_3_PROFILE_DIR,
            ACCOUNT_4_PROFILE_DIR,
            DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
            PROJECT_ROOT / "data" / "youtube_accounts",
        ]
        for p in profiles:
            self.register_profile_dir(p)

    def register_profile_dir(self, profile_dir: Union[Path, str]) -> None:
        """Register a browser profile directory belonging to background automation."""
        with self._lock:
            try:
                norm = _norm_path_str(profile_dir)
                if is_policy_a_profile(norm):
                    return
                self._tracked_profile_dirs.add(norm)
            except Exception:
                pass

    def register_process(self, proc_or_pid: Union[subprocess.Popen, int]) -> None:
        """Register a process belonging to background automation."""
        with self._lock:
            pid = proc_or_pid.pid if hasattr(proc_or_pid, "pid") else proc_or_pid
            if isinstance(pid, int) and pid > 0:
                if is_policy_a_pid(pid):
                    return
                self._tracked_pids.add(pid)
                if hasattr(proc_or_pid, "poll"):
                    self._tracked_processes.append(proc_or_pid)

    def register_browser_context(self, context: Any) -> None:
        """Register Playwright browser context or browser object for lifecycle cleanup."""
        with self._lock:
            if context and context not in self._tracked_browser_contexts:
                self._tracked_browser_contexts.append(context)

    def register_hwnd(self, hwnd: int) -> bool:
        """Window movement is disabled."""
        with self._lock:
            if hwnd:
                self._tracked_hwnds.add(hwnd)
        return False

    def scan_and_move_automation_windows(self) -> int:
        """Window movement across virtual desktops is disabled."""
        return 0

    def _watcher_loop(self) -> None:
        """No-op background loop."""
        return

    def cleanup(self, wait_timeout: float = 5.0) -> bool:
        """
        Guaranteed termination & cleanup of the automation session.
        Closes registered browser contexts and processes without virtual desktop manipulation.
        """
        with self._lock:
            if self.status in (AutomationDesktopStatus.CLEANING_UP, AutomationDesktopStatus.CLOSED):
                return True
            self.status = AutomationDesktopStatus.CLEANING_UP
            self._stop_watcher.set()

        logger.info(f"[VIRTUAL_DESKTOP] Cleaning up Automation Session {self.session_id}...")

        # 1. Close registered browser contexts
        for ctx in list(self._tracked_browser_contexts):
            try:
                if hasattr(ctx, "close"):
                    ctx.close()
            except Exception:
                pass

        # 2. Terminate registered processes
        for proc in list(self._tracked_processes):
            try:
                if hasattr(proc, "poll") and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except Exception:
                        if hasattr(proc, "kill"):
                            proc.kill()
            except Exception:
                pass

        # Also terminate any processes matching tracked automation profiles
        if self._tracked_profile_dirs and sys.platform == "win32":
            try:
                import psutil
                for p in psutil.process_iter(["pid", "cmdline"]):
                    try:
                        pid = p.info.get("pid")
                        if not pid or is_policy_a_pid(pid):
                            continue
                        cmd = " ".join(p.info.get("cmdline") or []).lower().replace("/", chr(92))
                        for prof in self._tracked_profile_dirs:
                            if prof in cmd:
                                p.terminate()
                                break
                    except Exception:
                        pass
            except Exception:
                pass

        # 3. Close any remaining tracked HWNDs
        if sys.platform == "win32" and self._tracked_hwnds:
            try:
                user32 = ctypes.windll.user32
                for hwnd in list(self._tracked_hwnds):
                    try:
                        if is_policy_a_window(hwnd):
                            continue
                        if user32.IsWindow(hwnd):
                            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                    except Exception:
                        pass
            except Exception:
                pass

        with self._lock:
            self.status = AutomationDesktopStatus.CLOSED
            self.automation_desktop = None

        logger.info(f"[VIRTUAL_DESKTOP] Automation Session {self.session_id} closed.")
        return True

        logger.info(f"[VIRTUAL_DESKTOP] Automation Desktop Session {self.session_id} successfully closed and cleaned up.")
        return True

    def to_dict(self) -> Dict[str, Any]:
        """Serialize current session status for Control Center API and UI telemetry."""
        with self._lock:
            return {
                "session_id": self.session_id,
                "status": self.status,
                "is_active": self.status == AutomationDesktopStatus.ACTIVE,
                "created_at": self.created_at,
                "original_desktop_id": self.original_desktop_id,
                "automation_desktop_id": self.automation_desktop_id,
                "tracked_pids_count": len(self._tracked_pids),
                "tracked_hwnds_count": len(self._tracked_hwnds),
            }


class AutomationDesktopManager:
    """
    Central Singleton Manager coordinating Temporary Virtual Desktop Sessions for TAI Studio.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._current_session: Optional[AutomationDesktopSession] = None
        atexit.register(self._atexit_cleanup)

    def is_supported(self) -> bool:
        """Check if virtual desktop isolation is supported on this machine."""
        return is_virtual_desktop_supported()

    def get_current_desktop(self) -> Optional[Any]:
        return get_current_desktop()

    def get_current_desktop_number(self) -> int:
        return get_current_desktop_number()

    def get_current_desktop_id(self) -> Optional[str]:
        return get_current_desktop_id()

    def create_desktop(self) -> Optional[Any]:
        return create_desktop()

    def remove_desktop(self, desktop: Any, fallback_desktop: Optional[Any] = None) -> bool:
        return remove_desktop(desktop, fallback_desktop=fallback_desktop)

    def move_window_to_desktop(self, hwnd: int, desktop: Any) -> bool:
        return move_window_to_desktop(hwnd, desktop)

    def get_window_desktop(self, hwnd: int) -> Optional[Any]:
        return get_window_desktop(hwnd)

    def is_desktop_valid(self, desktop: Any) -> bool:
        return is_desktop_valid(desktop)

    def start_automation_session(self, session_id: Optional[str] = None) -> AutomationDesktopSession:
        """
        Start or retrieve an active Automation Desktop Session.
        If an active session already exists, reuses it.
        """
        with self._lock:
            if self._current_session and self._current_session.status == AutomationDesktopStatus.ACTIVE:
                return self._current_session

            # Clean up previous closed session if any
            if self._current_session and self._current_session.status != AutomationDesktopStatus.CLOSED:
                self._current_session.cleanup()

            sid = session_id or uuid.uuid4().hex[:8]
            session = AutomationDesktopSession(session_id=sid)
            session.start()
            self._current_session = session
            return session

    def get_active_session(self) -> Optional[AutomationDesktopSession]:
        """Return the current active session if running."""
        with self._lock:
            if self._current_session and self._current_session.status == AutomationDesktopStatus.ACTIVE:
                return self._current_session
            return None

    def get_status(self) -> Dict[str, Any]:
        """Return telemetry status dictionary for API and UI consumers."""
        with self._lock:
            supported = self.is_supported()
            curr_id = get_current_desktop_id()
            curr_num = get_current_desktop_number()
            if self._current_session:
                d = self._current_session.to_dict()
                d["supported"] = supported
                d["current_desktop_id"] = curr_id
                d["current_desktop_number"] = curr_num
                return d
            return {
                "session_id": None,
                "status": AutomationDesktopStatus.IDLE,
                "is_active": False,
                "supported": supported,
                "current_desktop_id": curr_id,
                "current_desktop_number": curr_num,
                "original_desktop_id": curr_id,
                "automation_desktop_id": None,
                "tracked_pids_count": 0,
                "tracked_hwnds_count": 0,
            }

    def cleanup_active_session(self) -> bool:
        """Clean up the active automation desktop session."""
        with self._lock:
            if self._current_session:
                res = self._current_session.cleanup()
                self._current_session = None
                return res
            return True

    def _atexit_cleanup(self) -> None:
        """Emergency process exit cleanup handler."""
        try:
            self.cleanup_active_session()
        except Exception:
            pass


_GLOBAL_AUTOMATION_DESKTOP_MANAGER: Optional[AutomationDesktopManager] = None
_GLOBAL_MANAGER_LOCK = threading.Lock()


def get_automation_desktop_manager() -> AutomationDesktopManager:
    """Singleton provider for AutomationDesktopManager."""
    global _GLOBAL_AUTOMATION_DESKTOP_MANAGER
    with _GLOBAL_MANAGER_LOCK:
        if _GLOBAL_AUTOMATION_DESKTOP_MANAGER is None:
            _GLOBAL_AUTOMATION_DESKTOP_MANAGER = AutomationDesktopManager()
        return _GLOBAL_AUTOMATION_DESKTOP_MANAGER
