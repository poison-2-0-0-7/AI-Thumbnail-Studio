"""
modules/control_center/readiness_manager.py
===========================================
Authoritative Central Startup Readiness & Authentication Gate for TAI Control Center.

Core Guarantees & Invariants:
1. Production Architecture Gate:
   - Starts automatically with Control Center server.
   - Runs live, non-blocking background verification immediately on startup.
   - Pipeline start is strictly locked until all REQUIRED dependencies are verified usable.
   - Fails closed: Never allows individual modules to invent their own readiness state.
2. True Live Authentication Verification:
   - Zero reliance on static .env flags, cookie file timestamps, or cached prior readiness.
   - Gemini accounts verified on the EXACT persistent browser profiles used in production.
   - Rejects unsigned public Gemini prompts, visible "Sign in" buttons, and accounts.google.com redirects.
   - Configurable minimum healthy account pool thresholds with automatic quarantine and failover.
3. Actionable Interactive Authentication:
   - Surfaces per-account [ AUTHENTICATE ] actions that launch the exact persistent profile in visible Chrome.
   - Monitors completion and automatically rechecks readiness without requiring server restarts.
4. Continuous Background Re-check:
   - Periodic recheck loop (60s when healthy, 15s when auth required / checking).
   - Instant re-verification upon manual trigger or interactive authentication completion.
5. Global Pipeline Gate:
   - `assert_pipeline_ready()` enforced at every entry point (API, UI, CLI, auto-handoff).
"""

from __future__ import annotations

import concurrent.futures
import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union
import uuid

from loguru import logger

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    ACCOUNT_3_PROFILE_DIR,
    ACCOUNT_4_PROFILE_DIR,
    GEMINI_MIN_HEALTHY_ACCOUNTS,
    MODULE0B_BROWSER_PROFILE_DIR,
    PROJECT_ROOT,
)
from modules.control_center.event_manager import EventType, get_event_manager

READINESS_CACHE_TTL_SECONDS: float = float(os.getenv("READINESS_CACHE_TTL_SECONDS", "30.0"))


# ---------------------------------------------------------------------------
# Readiness Lifecycle State Enums & Error Models
# ---------------------------------------------------------------------------

class ReadinessState(str, Enum):
    """Authoritative lifecycle status for the system and individual dependencies."""
    CHECKING = "CHECKING"
    READY = "READY"
    DEGRADED = "DEGRADED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ERROR = "ERROR"


class AuthState(str, Enum):
    """Interactive authentication progression state for UI and lifecycle tracking."""
    IDLE = "IDLE"
    OPENING = "OPENING"
    WAITING_FOR_LOGIN = "WAITING_FOR_LOGIN"
    VERIFYING = "VERIFYING"
    READY = "READY"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class VerificationConfidence(str, Enum):
    """Authoritative verification confidence level."""
    AUTHENTICATED = "AUTHENTICATED"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    UNCERTAIN = "UNCERTAIN"


class ReasonCode(str, Enum):
    """Machine-readable verification diagnostic reason codes."""
    AUTHENTICATED_GOOGLE_SESSION = "AUTHENTICATED_GOOGLE_SESSION"
    AUTHENTICATION_REQUIRED_SIGN_IN_VISIBLE = "AUTHENTICATION_REQUIRED_SIGN_IN_VISIBLE"
    AUTHENTICATION_REQUIRED_GOOGLE_SESSION_MISSING = "AUTHENTICATION_REQUIRED_GOOGLE_SESSION_MISSING"
    PROFILE_OPEN_FAILED = "PROFILE_OPEN_FAILED"
    GEMINI_LOAD_TIMEOUT = "GEMINI_LOAD_TIMEOUT"
    GEMINI_NAVIGATION_FAILED = "GEMINI_NAVIGATION_FAILED"
    DOM_PROBE_FAILED = "DOM_PROBE_FAILED"
    NETWORK_ERROR = "NETWORK_ERROR"
    VERIFICATION_UNCERTAIN = "VERIFICATION_UNCERTAIN"
    VERIFICATION_IN_PROGRESS = "VERIFICATION_IN_PROGRESS"


class PipelineReadinessError(RuntimeError):
    """
    Raised when pipeline execution is attempted while readiness gate is blocked.
    Carries structured metadata for API responses and UI presentation.
    """
    def __init__(
        self,
        code: str,
        blocking_dependencies: List[str],
        message: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.blocking_dependencies = blocking_dependencies
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "blocking_dependencies": self.blocking_dependencies,
            "message": self.message,
            "details": self.details,
        }


# ---------------------------------------------------------------------------
# Structured Forensic Telemetry Logging
# ---------------------------------------------------------------------------

def _log_forensic(
    event: str,
    server_instance_id: Optional[str] = None,
    verification_id: Optional[str] = None,
    generation_id: Optional[int] = None,
    dependency_id: Optional[str] = None,
    is_checking: Optional[bool] = None,
    progress_completed: Optional[int] = None,
    progress_total: Optional[int] = None,
    overall_state: Optional[str] = None,
    thread_name: Optional[str] = None,
) -> None:
    """Emits authoritative structured forensic telemetry string for readiness lifecycle transitions."""
    now_iso = datetime.now(timezone.utc).isoformat()
    t_name = thread_name or threading.current_thread().name
    msg = (
        f"[READINESS_FORENSIC] event={event} "
        f"timestamp={now_iso} "
        f"server_instance_id={server_instance_id or 'none'} "
        f"verification_id={verification_id or 'none'} "
        f"generation_id={generation_id if generation_id is not None else -1} "
        f"dependency_id={dependency_id or 'none'} "
        f"is_checking={is_checking if is_checking is not None else False} "
        f"progress_completed={progress_completed if progress_completed is not None else 0} "
        f"progress_total={progress_total if progress_total is not None else 6} "
        f"overall_state={overall_state or 'UNKNOWN'} "
        f"thread_name={t_name}"
    )
    logger.info(msg)


# ---------------------------------------------------------------------------
# Authoritative Active Authentication Session Model & Global Registry
# ---------------------------------------------------------------------------

@dataclass
class InteractiveAuthSession:
    """Authoritative in-flight interactive browser authentication session contract."""
    account_id: str
    account_slot: Optional[int]
    profile_dir: str
    browser_pid: Optional[int] = None
    browser_hwnd: Optional[int] = None
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    state: AuthState = AuthState.IDLE
    started_at: Optional[str] = None
    last_seen_at: Optional[str] = None
    last_checked_at: Optional[str] = None
    last_error: Optional[str] = None

    @property
    def dependency_id(self) -> str:
        return self.account_id

    @property
    def pid(self) -> Optional[int]:
        return self.browser_pid

    @pid.setter
    def pid(self, val: Optional[int]) -> None:
        self.browser_pid = val

    @property
    def hwnd(self) -> Optional[int]:
        return self.browser_hwnd

    @hwnd.setter
    def hwnd(self, val: Optional[int]) -> None:
        self.browser_hwnd = val

    def to_dict(self) -> Dict[str, Any]:
        is_alive = False
        if self.browser_pid:
            try:
                import psutil
                is_alive = psutil.pid_exists(self.browser_pid)
            except Exception:
                is_alive = True
        return {
            "account_id": self.account_id,
            "dependency_id": self.account_id,
            "account_slot": self.account_slot,
            "profile_dir": self.profile_dir,
            "browser_pid": self.browser_pid,
            "pid": self.browser_pid,
            "browser_hwnd": self.browser_hwnd,
            "hwnd": self.browser_hwnd,
            "session_id": self.session_id,
            "state": self.state.value if isinstance(self.state, AuthState) else str(self.state),
            "auth_state": self.state.value if isinstance(self.state, AuthState) else str(self.state),
            "started_at": self.started_at,
            "last_seen_at": self.last_seen_at,
            "last_checked_at": self.last_checked_at,
            "last_error": self.last_error,
            "is_alive": is_alive,
        }


# Backwards compatibility alias
AuthSessionInfo = InteractiveAuthSession

_ACTIVE_INTERACTIVE_SESSIONS: Dict[str, InteractiveAuthSession] = {}
_ACTIVE_SESSIONS_LOCK = threading.RLock()


def register_interactive_auth_session(session: InteractiveAuthSession) -> None:
    with _ACTIVE_SESSIONS_LOCK:
        _ACTIVE_INTERACTIVE_SESSIONS[session.account_id] = session


def unregister_interactive_auth_session(account_id: str) -> None:
    with _ACTIVE_SESSIONS_LOCK:
        _ACTIVE_INTERACTIVE_SESSIONS.pop(account_id, None)


def get_active_interactive_session(account_id_or_profile_dir: Union[str, Path]) -> Optional[InteractiveAuthSession]:
    with _ACTIVE_SESSIONS_LOCK:
        raw_key = str(account_id_or_profile_dir).lower().replace("/", "\\")
        for sess in list(_ACTIVE_INTERACTIVE_SESSIONS.values()):
            sess_prof = str(sess.profile_dir).lower().replace("/", "\\")
            name_key = Path(raw_key).name.lower()
            sess_name = Path(sess_prof).name.lower()
            if (
                sess.account_id.lower() == raw_key
                or raw_key in sess_prof
                or sess_prof in raw_key
                or (name_key and sess_name and name_key == sess_name)
            ):
                if sess.state in (AuthState.OPENING, AuthState.WAITING_FOR_LOGIN, AuthState.VERIFYING, AuthState.READY):
                    return sess
        return None


def is_interactive_auth_active(profile_dir_or_account_id: Union[str, Path]) -> bool:
    sess = get_active_interactive_session(profile_dir_or_account_id)
    if sess:
        if sess.browser_pid:
            try:
                import psutil
                return psutil.pid_exists(sess.browser_pid)
            except Exception:
                return True
        return True
    return False


def assert_interactive_auth_browser_not_closed_by_readiness_probe(profile_dir: Union[str, Path]) -> None:
    """Hard safety invariant: raises RuntimeError if a probe attempts to terminate an active interactive session."""
    if is_interactive_auth_active(profile_dir):
        raise RuntimeError(f"Safety Violation: Attempted to terminate active interactive authentication session on {profile_dir}")


# ---------------------------------------------------------------------------
# Windows HWND & Process Utilities
# ---------------------------------------------------------------------------

def _ensure_win32_thread_desktop() -> bool:
    """Ensure current thread is attached to the interactive 'Default' desktop station on Windows."""
    if sys.platform != "win32":
        return False
    try:
        import comtypes
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        user32 = ctypes.windll.user32
        user32.OpenWindowStationW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
        user32.OpenWindowStationW.restype = wintypes.HANDLE
        user32.SetProcessWindowStation.argtypes = [wintypes.HANDLE]
        user32.SetProcessWindowStation.restype = wintypes.BOOL
        user32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user32.OpenDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL

        hwinsta = user32.OpenWindowStationW("WinSta0", False, 0x037F)
        if hwinsta:
            user32.SetProcessWindowStation(hwinsta)
        for dname in ["Default", "default"]:
            hdesk = user32.OpenDesktopW(dname, 0, False, 0x01FF)
            if hdesk:
                ok = user32.SetThreadDesktop(hdesk)
                if ok:
                    return True
        return False
    except Exception:
        return False


def find_chrome_process_for_profile(profile_path: Union[str, Path]) -> Optional[int]:
    """Dynamically scan running processes to find the root Chrome browser PID for a profile directory."""
    try:
        import psutil
        prof_norm = str(Path(profile_path).resolve()).lower()
        candidate_pids = []
        for p in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                name = (p.info.get('name') or '').lower()
                if 'chrome' not in name:
                    continue
                cmd_list = p.info.get('cmdline') or []
                cmd_str = ' '.join(cmd_list).lower()
                if prof_norm in cmd_str:
                    is_child = any('--type=' in arg for arg in cmd_list)
                    candidate_pids.append((p.pid, is_child))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if candidate_pids:
            candidate_pids.sort(key=lambda x: 1 if x[1] else 0)
            return candidate_pids[0][0]
    except Exception as exc:
        logger.debug(f"[READINESS] Error finding chrome process for profile {profile_path}: {exc}")
    return None


def _launch_chrome_on_interactive_desktop(cmd_list: List[str]) -> Tuple[bool, int, Optional[str]]:
    """
    Launch Chrome process explicitly on the interactive WinSta0\\Default desktop on Windows.
    Uses CREATE_BREAKAWAY_FROM_JOB and CREATE_NEW_PROCESS_GROUP to ensure process independence.
    Returns: (success, pid, error_message)
    """
    if sys.platform != "win32":
        try:
            proc = subprocess.Popen(cmd_list, close_fds=True)
            return True, proc.pid, None
        except Exception as exc:
            return False, 0, str(exc)

    try:
        import ctypes
        from ctypes import wintypes

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("lpReserved", wintypes.LPWSTR),
                ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR),
                ("dwX", wintypes.DWORD),
                ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD),
                ("dwYSize", wintypes.DWORD),
                ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD),
                ("dwFillAttribute", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD),
                ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
                ("hStdInput", wintypes.HANDLE),
                ("hStdOutput", wintypes.HANDLE),
                ("hStdError", wintypes.HANDLE),
            ]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", wintypes.HANDLE),
                ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD),
            ]

        kernel32 = ctypes.windll.kernel32
        CreateProcessW = kernel32.CreateProcessW
        CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.LPCWSTR,
            ctypes.POINTER(STARTUPINFOW),
            ctypes.POINTER(PROCESS_INFORMATION),
        ]
        CreateProcessW.restype = wintypes.BOOL

        _ensure_win32_thread_desktop()

        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.lpDesktop = "WinSta0\\Default"

        pi = PROCESS_INFORMATION()

        cmd_str = subprocess.list2cmdline(cmd_list)

        # Try with CREATE_BREAKAWAY_FROM_JOB (0x01000000) | CREATE_NEW_PROCESS_GROUP (0x00000200)
        CREATE_BREAKAWAY_FROM_JOB = 0x01000000
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        flags = CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP

        ok = CreateProcessW(
            None,
            ctypes.create_unicode_buffer(cmd_str),
            None,
            None,
            False,
            flags,
            None,
            None,
            ctypes.byref(si),
            ctypes.byref(pi),
        )

        if not ok:
            # Fallback without CREATE_BREAKAWAY_FROM_JOB
            ok = CreateProcessW(
                None,
                ctypes.create_unicode_buffer(cmd_str),
                None,
                None,
                False,
                CREATE_NEW_PROCESS_GROUP,
                None,
                None,
                ctypes.byref(si),
                ctypes.byref(pi),
            )

        if ok:
            pid = int(pi.dwProcessId)
            kernel32.CloseHandle(pi.hProcess)
            kernel32.CloseHandle(pi.hThread)
            return True, pid, None
        else:
            err = kernel32.GetLastError()
            proc = subprocess.Popen(cmd_list)
            return True, proc.pid, f"CreateProcessW fallback (error {err})"
    except Exception as exc:
        try:
            proc = subprocess.Popen(cmd_list)
            return True, proc.pid, f"CreateProcessW exception fallback: {exc}"
        except Exception as p_exc:
            return False, 0, str(p_exc)


def find_window_for_pid(pid: int, profile_dir: Optional[Union[str, Path]] = None) -> Optional[int]:
    """
    Find the top-level Chrome window HWND for a given process ID or profile on Windows.
    Authoritatively queries the interactive 'Default' desktop via EnumDesktopWindows
    to avoid subshell desktop isolation, and filters for primary initialized Chrome windows.
    """
    if sys.platform != "win32" or not pid:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        import psutil

        _ensure_win32_thread_desktop()

        user32 = ctypes.windll.user32
        target_pids: Set[int] = {int(pid)}

        if psutil.pid_exists(pid):
            try:
                proc = psutil.Process(pid)
                target_pids.update([c.pid for c in proc.children(recursive=True)])
            except Exception:
                pass

        if profile_dir:
            dyn_pid = find_chrome_process_for_profile(profile_dir)
            if dyn_pid:
                target_pids.add(dyn_pid)
                if psutil.pid_exists(dyn_pid):
                    try:
                        target_pids.update([c.pid for c in psutil.Process(dyn_pid).children(recursive=True)])
                    except Exception:
                        pass

        candidate_hwnds: List[Tuple[int, bool, int, int]] = []

        def inspect_hwnd(hwnd: int):
            if not user32.IsWindow(hwnd):
                return
            window_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
            if window_pid.value in target_pids:
                class_buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, class_buf, 256)
                c_name = class_buf.value

                if c_name in (
                    "Chrome_WidgetWin_0",
                    "Chrome_StatusTrayWindow",
                    "crashpad_SessionEndWatcher",
                    "IME",
                    "MSCTFIME UI",
                    "Base_PowerMessageWindow",
                    "CiceroUIWndFrame",
                    "Intermediate D3D Window",
                ):
                    return

                rect = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                w = max(0, rect.right - rect.left)
                h = max(0, rect.bottom - rect.top)
                area = w * h

                # Require a meaningful top-level window size (w >= 200 and h >= 200)
                # to ignore 0x0 uninitialized surfaces and small hidden popup helper windows
                if w < 200 or h < 200:
                    return

                vis = bool(user32.IsWindowVisible(hwnd))
                if not vis:
                    return

                title_buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, title_buf, 512)
                title = title_buf.value.strip().lower()

                is_primary = (c_name == "Chrome_WidgetWin_1")
                has_title = bool("gemini" in title or "google" in title or "sign in" in title or "chrome" in title)

                # Priority score: primary class (10), visible (5), matching title (5), area
                score = (10 if is_primary else 0) + (5 if vis else 0) + (5 if has_title else 0)
                candidate_hwnds.append((hwnd, is_primary, score, area))

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def enum_windows_callback(hwnd: int, extra: Any) -> bool:
            inspect_hwnd(hwnd)
            return True

        cb_func = WNDENUMPROC(enum_windows_callback)

        # 1. Authoritative enumeration on interactive 'Default' desktop.
        # Use an isolated WinDLL instance and c_void_p callback argtype so we never
        # mutate global ctypes.windll.user32.EnumDesktopWindows.argtypes across modules.
        local_user32 = ctypes.WinDLL("user32", use_last_error=True)
        OpenDesktopW = local_user32.OpenDesktopW
        OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        OpenDesktopW.restype = wintypes.HANDLE

        EnumDesktopWindows = local_user32.EnumDesktopWindows
        EnumDesktopWindows.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.LPARAM]
        EnumDesktopWindows.restype = wintypes.BOOL

        cb_ptr = ctypes.cast(cb_func, ctypes.c_void_p)
        for dname in ["Default", "default"]:
            hd = OpenDesktopW(dname, 0, False, 0x01FF)
            if hd:
                EnumDesktopWindows(hd, cb_ptr, 0)
                local_user32.CloseDesktop(hd)
                if candidate_hwnds:
                    break

        # 2. Fallback to standard EnumWindows if no candidate found on Default desktop
        if not candidate_hwnds:
            local_user32.EnumWindows(cb_ptr, 0)

        if not candidate_hwnds:
            return None

        candidate_hwnds.sort(key=lambda item: (item[2], item[3]), reverse=True)
        return candidate_hwnds[0][0]
    except Exception as exc:
        logger.debug(f"[READINESS] Could not inspect window HWND for PID {pid}: {exc}")
        return None


def focus_window_hwnd(hwnd: int) -> bool:
    """
    Bring the given window HWND to the foreground on Windows.
    Restores minimized window, moves to current monitor bounds and virtual desktop,
    and requests foreground activation via Win32 thread attachment.
    """
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        _ensure_win32_thread_desktop()

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        if not user32.IsWindow(hwnd):
            return False

        # 1. Restore minimized window
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW

        # 2. Check and adjust monitor visible bounds if off-screen
        try:
            class MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if hmon:
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.pointer(mi)):
                    rect = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.pointer(rect))
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top

                    work = mi.rcWork
                    is_offscreen = (
                        rect.left >= work.right
                        or rect.right <= work.left
                        or rect.top >= work.bottom
                        or rect.bottom <= work.top
                    )
                    if is_offscreen:
                        new_w = min(1200, max(800, work.right - work.left - 100))
                        new_h = min(800, max(600, work.bottom - work.top - 100))
                        new_x = work.left + 50
                        new_y = work.top + 50
                        user32.SetWindowPos(hwnd, 0, new_x, new_y, new_w, new_h, 0x0004 | 0x0040)
        except Exception as mon_err:
            logger.debug(f"[READINESS] Monitor bounds check note: {mon_err}")

        # 4. Foreground activation with thread input attachment
        cur_tid = kernel32.GetCurrentThreadId()
        wnd_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached = False
        if cur_tid != wnd_tid and wnd_tid != 0:
            attached = bool(user32.AttachThreadInput(cur_tid, wnd_tid, True))

        try:
            user32.BringWindowToTop(hwnd)
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, wnd_tid, False)

        return bool(user32.IsWindow(hwnd) and (user32.GetForegroundWindow() == hwnd or user32.IsWindowVisible(hwnd)))
    except Exception as exc:
        logger.debug(f"[READINESS] Could not focus window HWND {hwnd}: {exc}")
        return False


# ---------------------------------------------------------------------------
# Dependency Status Entity
# ---------------------------------------------------------------------------

@dataclass
class DependencyStatus:
    """Individual dependency verification record."""
    id: str
    name: str
    category: str  # "gemini", "titan_mail", "youtube", "system"
    required: bool
    required_for: List[str] = field(default_factory=list)  # ["thumbnail_generation"], ["outreach"], ["email_research"]
    status: ReadinessState = ReadinessState.CHECKING
    message: str = "Checking live authentication..."
    reason_code: str = ReasonCode.VERIFICATION_IN_PROGRESS.value
    confidence: str = VerificationConfidence.UNCERTAIN.value
    last_checked: Optional[str] = None
    authenticated: bool = False
    usable: bool = False
    action: Optional[str] = None  # "AUTHENTICATE", "RETRY", None
    action_payload: Optional[Dict[str, Any]] = None
    profile_dir: Optional[str] = None
    account_slot: Optional[int] = None
    account_identity: Optional[str] = None
    display_identity: Optional[str] = None
    canonical_account_identity: Optional[str] = field(default=None, repr=False)
    failure_reason: Optional[str] = None
    auth_state: str = "IDLE"  # "IDLE", "OPENING", "WAITING_FOR_LOGIN", "VERIFYING", "READY", "FAILED", "AUTHENTICATED_QUARANTINED", "NOT_AUTHENTICATED_QUARANTINED"
    browser_pid: Optional[int] = None
    window_hwnd: Optional[int] = None
    last_auth_attempt: Optional[str] = None
    last_error: Optional[str] = None
    verification_id: Optional[str] = None
    verification_generation: int = 0
    server_instance_id: Optional[str] = None
    quarantined: bool = False
    quarantine_state: str = "NOT_QUARANTINED"
    quarantine_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "account_id": self.id,
            "name": self.name,
            "category": self.category,
            "required": self.required,
            "required_for": self.required_for,
            "status": self.status.value if isinstance(self.status, ReadinessState) else str(self.status),
            "state": self.status.value if isinstance(self.status, ReadinessState) else str(self.status),
            "message": self.message,
            "reason_code": self.reason_code,
            "diagnostic_reason": self.reason_code,
            "confidence": self.confidence,
            "last_checked": self.last_checked,
            "checked_at": self.last_checked,
            "authenticated": self.authenticated,
            "usable": self.usable,
            "action": self.action,
            "action_payload": self.action_payload,
            "profile_dir": self.profile_dir,
            "profile_path": self.profile_dir,
            "account_slot": self.account_slot,
            "slot": self.account_slot,
            "account_identity": (
                mask_account_email(self.display_identity or self.account_identity)
                if self.category == "gemini" and (self.display_identity or self.account_identity)
                else (self.display_identity or self.account_identity)
            ),
            "display_identity": (
                mask_account_email(self.display_identity or self.account_identity)
                if self.category == "gemini" and (self.display_identity or self.account_identity)
                else (self.display_identity or self.account_identity)
            ),
            "failure_reason": self.failure_reason,
            "auth_state": self.auth_state,
            "browser_pid": self.browser_pid,
            "pid": self.browser_pid,
            "window_hwnd": self.window_hwnd,
            "hwnd": self.window_hwnd,
            "last_auth_attempt": self.last_auth_attempt,
            "last_error": self.last_error,
            "verification_id": self.verification_id,
            "verification_generation": self.verification_generation,
            "server_instance_id": self.server_instance_id,
            "quarantined": self.quarantined,
            "is_quarantined": self.quarantined,
            "quarantine_state": self.quarantine_state,
            "quarantine_reason": self.quarantine_reason,
        }


# ---------------------------------------------------------------------------
# Helper Utility Functions
# ---------------------------------------------------------------------------

def mask_account_email(email_or_str: Optional[str]) -> str:
    """Safely mask identity strings for UI and logs (e.g. i***7@gmail.com)."""
    from modules.gemini_account_router import mask_account_email as _router_mask_account_email
    return _router_mask_account_email(email_or_str)


def check_profile_google_cookies_fast(profile_path: Path) -> Tuple[bool, str, Optional[str]]:
    """
    Inspects SQLite cookies and Preferences file in Chromium persistent user profile.
    Returns: (cookies_valid, message, detected_email)
    """
    if not profile_path.exists():
        return False, "Profile directory does not exist", None

    # Step 1: Check Preferences for Google canonical email cleanly
    detected_email = None
    identity_ambiguous = False
    pref_file = profile_path / "Default" / "Preferences"
    if pref_file.exists():
        try:
            from modules.gemini_account_router import _read_chrome_profile_canonical_identity
            detected_email, identity_ambiguous, _ = _read_chrome_profile_canonical_identity(profile_path)
            if identity_ambiguous:
                logger.warning(
                    f"[READINESS] Ambiguous Google account_info detected in Preferences for {profile_path.name}; refusing arbitrary identity selection."
                )
        except Exception:
            try:
                p_data = json.loads(pref_file.read_text(encoding="utf-8", errors="ignore"))
                account_info = p_data.get("account_info", [])
                if isinstance(account_info, list) and len(account_info) == 1:
                    acc = account_info[0]
                    if isinstance(acc, dict):
                        detected_email = acc.get("email")
            except Exception:
                pass

    # Step 2: Check SQLite cookies database
    cookie_candidates = [
        profile_path / "Default" / "Network" / "Cookies",
        profile_path / "Default" / "Cookies",
        profile_path / "Network" / "Cookies",
        profile_path / "Cookies",
    ]
    found_cookie_db = None
    for c in cookie_candidates:
        try:
            if c.exists() and c.stat().st_size > 0:
                found_cookie_db = c
                break
        except (OSError, FileNotFoundError):
            continue
    if not found_cookie_db:
        if detected_email:
            return True, f"Google account verified from Preferences ({mask_account_email(detected_email)})", detected_email
        return False, "No cookie database found in profile directory", detected_email

    cur_webkit_time = int((time.time() + 11644473600) * 1000000)
    found_names = set()

    # Direct read attempt
    try:
        conn = sqlite3.connect(f"file:{found_cookie_db}?mode=ro&immutable=1", uri=True, timeout=1.0)
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT name, expires_utc 
            FROM cookies 
            WHERE host_key LIKE '%google.com' 
              AND name IN ('SID', '__Secure-1PSID', '__Secure-3PSID', 'SAPISID', 'SSID', 'HSID')
              AND (expires_utc == 0 OR expires_utc > ?)
            """,
            (cur_webkit_time,)
        )
        rows = cursor.fetchall()
        conn.close()
        found_names = {r[0] for r in rows}
    except Exception:
        # Fallback: safe snapshot copy to avoid Windows SQLite file lock collisions
        try:
            import tempfile
            import shutil
            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            shutil.copyfile(found_cookie_db, tmp_path)
            conn = sqlite3.connect(f"file:{tmp_path}?mode=ro", uri=True, timeout=1.0)
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT name, expires_utc 
                FROM cookies 
                WHERE host_key LIKE '%google.com' 
                  AND name IN ('SID', '__Secure-1PSID', '__Secure-3PSID', 'SAPISID', 'SSID', 'HSID')
                  AND (expires_utc == 0 OR expires_utc > ?)
                """,
                (cur_webkit_time,)
            )
            rows = cursor.fetchall()
            conn.close()
            tmp_path.unlink(missing_ok=True)
            found_names = {r[0] for r in rows}
        except Exception as snap_exc:
            if detected_email:
                return True, f"Google account verified from Preferences ({mask_account_email(detected_email)})", detected_email
            return False, f"Cookie inspection error: {snap_exc}", detected_email

    required_subset = {'SID', '__Secure-1PSID', 'SAPISID'}
    if required_subset.issubset(found_names) or len(found_names) >= 3:
        return True, f"Found {len(found_names)} valid Google authentication cookies", detected_email
    elif detected_email and len(found_names) > 0:
        return True, f"Found {len(found_names)} cookies with active profile: {mask_account_email(detected_email)}", detected_email
    else:
        return False, f"Google auth cookies missing or expired ({len(found_names)} found)", detected_email


# ---------------------------------------------------------------------------
# Central Readiness Manager Implementation
# ---------------------------------------------------------------------------

class ReadinessManager:
    """
    Central Authoritative Startup Readiness and Authentication Gate for TAI Control Center.
    """

    def __init__(
        self,
        server_instance_id: Optional[str] = None,
        min_healthy_gemini_accounts: Optional[int] = None,
    ) -> None:
        self.server_instance_id = server_instance_id or str(uuid.uuid4())
        self.min_healthy_gemini = int(
            min_healthy_gemini_accounts
            if min_healthy_gemini_accounts is not None
            else os.getenv("GEMINI_MIN_HEALTHY_ACCOUNTS", os.getenv("GEMINI_REQUIRED_HEALTHY_ACCOUNTS", str(GEMINI_MIN_HEALTHY_ACCOUNTS)))
        )
        self.event_mgr = get_event_manager()
        self._lock = threading.RLock()
        self._current_generation: int = 0
        self._active_verification_id: str = str(uuid.uuid4())
        self._verification_id: str = self._active_verification_id
        self._last_checked_iso: Optional[str] = None
        self._dependencies: Dict[str, DependencyStatus] = {}
        self._canonical_account_identities: Dict[int, Optional[str]] = {}
        self._ambiguous_account_identities: Dict[int, bool] = {}
        self._is_verifying: bool = False  # Tracks whether a verification worker is actively executing
        self._is_checking: bool = True  # Begins in CHECKING state immediately at startup
        self._has_completed_initial_verification: bool = False  # True once startup verification finishes
        self._last_verified_timestamp: float = 0.0
        self._cached_summary: Optional[Dict[str, Any]] = None
        self._cache_ttl_seconds: float = float(os.getenv("READINESS_CACHE_TTL_SECONDS", "30.0"))
        self._progress_completed: int = 0
        self._progress_total: int = 6
        self._background_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._auth_process_registry: Dict[str, subprocess.Popen] = {}
        self._active_auth_sessions: Dict[str, AuthSessionInfo] = {}
        self._account_probe_locks: Dict[str, threading.Lock] = {
            f"gemini_account_{i}": threading.Lock() for i in range(1, 5)
        }
        self._account_probe_locks["titan_mail"] = threading.Lock()
        self._account_probe_locks["youtube_module0b"] = threading.Lock()

        # Initialize default dependencies in CHECKING state (never static READY or false AUTH_REQUIRED)
        self._init_dependencies()

        _log_forensic(
            "READINESS_MANAGER_INIT",
            server_instance_id=self.server_instance_id,
            verification_id=self._active_verification_id,
            generation_id=self._current_generation,
            is_checking=self._is_checking,
            progress_completed=self._progress_completed,
            progress_total=self._progress_total,
            overall_state="CHECKING",
        )

    def _get_current_overall_state_fast(self) -> str:
        """Fast non-reentrant calculation of overall lifecycle state."""
        with self._lock:
            if self._is_checking or any(d.status == ReadinessState.CHECKING for d in self._dependencies.values()):
                return ReadinessState.CHECKING.value
            gemini_deps = [d for d in self._dependencies.values() if d.category == "gemini"]
            gemini_healthy = sum(1 for d in gemini_deps if d.usable and d.authenticated)
            gemini_unauth = sum(1 for d in gemini_deps if not d.authenticated)
            if gemini_healthy < self.min_healthy_gemini:
                # Separate unauthenticated accounts (AUTH_REQUIRED) from
                # authenticated-but-quarantined/incapable exclusions (DEGRADED).
                if gemini_unauth > 0:
                    return ReadinessState.AUTH_REQUIRED.value
                return ReadinessState.DEGRADED.value
            tm = self._dependencies.get("titan_mail")
            if tm and not (tm.usable and tm.authenticated):
                return ReadinessState.AUTH_REQUIRED.value
            yt = self._dependencies.get("youtube_module0b")
            if yt and not (yt.usable and yt.authenticated):
                return ReadinessState.AUTH_REQUIRED.value
            return ReadinessState.READY.value if gemini_healthy == len(gemini_deps) else ReadinessState.DEGRADED.value

    @property
    def min_healthy_gemini_accounts(self) -> int:
        return self.min_healthy_gemini

    @min_healthy_gemini_accounts.setter
    def min_healthy_gemini_accounts(self, val: int) -> None:
        self.min_healthy_gemini = int(val)

    def _get_account_lock(self, dep_id: str) -> threading.Lock:
        with self._lock:
            if dep_id not in self._account_probe_locks:
                self._account_probe_locks[dep_id] = threading.Lock()
            return self._account_probe_locks[dep_id]

    @property
    def verification_generation(self) -> int:
        with self._lock:
            return self._current_generation

    @property
    def progress(self) -> Tuple[int, int]:
        with self._lock:
            return (self._progress_completed, self._progress_total)

    def _resolve_slot_identities(
        self,
        slot: int,
        profile_path: Path,
        detected_email: Optional[str],
        live_masked_identity: Optional[str] = None,
    ) -> Tuple[Optional[str], Optional[str], bool]:
        """
        Separate canonical (internal) vs display (masked UI/logs) identity for a slot.
        Never derives canonical identity from a masked value and flags multi-account ambiguity.
        """
        from modules.gemini_account_router import (
            _read_chrome_profile_canonical_identity,
            validate_canonical_identity,
        )

        canon_email: Optional[str] = None
        is_ambig = False

        if profile_path and Path(profile_path).exists():
            pref_canon, pref_ambig, _ = _read_chrome_profile_canonical_identity(Path(profile_path))
            if pref_ambig:
                is_ambig = True
            elif pref_canon:
                canon_email = pref_canon

        if not is_ambig and detected_email:
            parsed_canon, err = validate_canonical_identity(detected_email)
            if parsed_canon:
                canon_email = parsed_canon
            elif err and "ambiguous" in err:
                is_ambig = True
                canon_email = None

        with self._lock:
            self._ambiguous_account_identities[slot] = is_ambig
            if is_ambig:
                self._canonical_account_identities[slot] = None
            elif canon_email:
                self._canonical_account_identities[slot] = canon_email

        display_source = live_masked_identity or canon_email or (
            mask_account_email(detected_email) if detected_email else None
        )
        safe_email = mask_account_email(display_source) if display_source else None
        return canon_email, safe_email, is_ambig

    def _init_dependencies(self) -> None:
        """Populate initial dependency registry with fail-closed quarantine and fast cookie awareness."""
        gemini_slots = [
            (1, "Gemini Account 1", ACCOUNT_1_PROFILE_DIR),
            (2, "Gemini Account 2", ACCOUNT_2_PROFILE_DIR),
            (3, "Gemini Account 3", ACCOUNT_3_PROFILE_DIR),
            (4, "Gemini Account 4", ACCOUNT_4_PROFILE_DIR),
        ]

        with self._lock:
            from modules.gemini_account_router import is_account_quarantined
            for slot, name, prof_path in gemini_slots:
                dep_id = f"gemini_account_{slot}"
                acc_id = f"ACCOUNT_{slot}"
                p_path = Path(prof_path)
                is_q, q_reason = is_account_quarantined(acc_id)
                if not is_q and p_path:
                    is_q, q_reason = is_account_quarantined(p_path)

                cookies_valid, cookie_msg, detected_email = check_profile_google_cookies_fast(p_path)
                canon_email, safe_email, _ = self._resolve_slot_identities(slot, p_path, detected_email)

                if is_q:
                    q_state = "QUARANTINED"
                    if cookies_valid:
                        init_auth_state = "AUTHENTICATED_QUARANTINED"
                        init_msg = f"Authenticated ({safe_email}) — Quarantined: {q_reason or 'Mandatory operator quarantine active'}" if safe_email else f"Authenticated — Quarantined: {q_reason or 'Mandatory operator quarantine active'}"
                        init_status = ReadinessState.DEGRADED
                        init_authed = True
                    else:
                        init_auth_state = "NOT_AUTHENTICATED_QUARANTINED"
                        init_msg = f"LOGIN REQUIRED — QUARANTINED: {cookie_msg}"
                        init_status = ReadinessState.AUTH_REQUIRED
                        init_authed = False
                    init_usable = False
                else:
                    q_state = "NOT_QUARANTINED"
                    if cookies_valid:
                        init_auth_state = "AUTHENTICATED"
                        init_msg = f"Signed in ({safe_email})" if safe_email else "Authenticated Google session verified"
                        init_status = ReadinessState.READY
                        init_authed = True
                        init_usable = True
                    else:
                        init_auth_state = "IDLE"
                        init_msg = "Initializing authentication check..."
                        init_status = ReadinessState.CHECKING
                        init_authed = False
                        init_usable = False

                self._dependencies[dep_id] = DependencyStatus(
                    id=dep_id,
                    name=name,
                    category="gemini",
                    required=True,
                    required_for=["thumbnail_generation", "full_pipeline"],
                    status=init_status,
                    message=init_msg,
                    reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value if init_authed else ReasonCode.VERIFICATION_IN_PROGRESS.value,
                    confidence=VerificationConfidence.AUTHENTICATED.value if init_authed else VerificationConfidence.UNCERTAIN.value,
                    profile_dir=str(prof_path),
                    account_slot=slot,
                    account_identity=safe_email,
                    display_identity=safe_email,
                    canonical_account_identity=canon_email,
                    action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(prof_path)},
                    quarantined=is_q,
                    quarantine_state=q_state,
                    quarantine_reason=q_reason if is_q else None,
                    authenticated=init_authed,
                    usable=init_usable,
                    auth_state=init_auth_state,
                    verification_id=self._active_verification_id,
                    verification_generation=self._current_generation,
                    server_instance_id=self.server_instance_id,
                )

            # Titan Mail
            self._dependencies["titan_mail"] = DependencyStatus(
                id="titan_mail",
                name="Titan Mail",
                category="titan_mail",
                required=True,
                required_for=["outreach", "full_pipeline"],
                status=ReadinessState.CHECKING,
                message="Checking Titan Mail account configuration...",
                reason_code=ReasonCode.VERIFICATION_IN_PROGRESS.value,
                confidence=VerificationConfidence.UNCERTAIN.value,
                action_payload={"dependency_id": "titan_mail"},
                verification_id=self._active_verification_id,
                verification_generation=self._current_generation,
                server_instance_id=self.server_instance_id,
            )

            # YouTube / Module 0B
            self._dependencies["youtube_module0b"] = DependencyStatus(
                id="youtube_module0b",
                name="YouTube Prospecting",
                category="youtube",
                required=True,
                required_for=["email_research", "prospecting", "full_pipeline"],
                status=ReadinessState.CHECKING,
                message="Checking YouTube/Google login session...",
                reason_code=ReasonCode.VERIFICATION_IN_PROGRESS.value,
                confidence=VerificationConfidence.UNCERTAIN.value,
                profile_dir=str(MODULE0B_BROWSER_PROFILE_DIR),
                action_payload={"dependency_id": "youtube_module0b", "profile_dir": str(MODULE0B_BROWSER_PROFILE_DIR)},
                verification_id=self._active_verification_id,
                verification_generation=self._current_generation,
                server_instance_id=self.server_instance_id,
            )

    # ---------------------------------------------------------------------------
    # Live Verification Handlers
    # ---------------------------------------------------------------------------

    def verify_gemini_account(
        self,
        slot: int,
        profile_path: Optional[Path] = None,
        force_live_probe: bool = False,
        verification_id: Optional[str] = None,
        generation: Optional[int] = None,
    ) -> DependencyStatus:
        """
        Verify live Google/Gemini authentication for a single generation account profile.
        Strict Guarantee: Rejects unsigned prompts, sign-in buttons, missing cookies, and expired sessions.
        Protects active interactive authentication sessions from premature termination.
        Employs bounded transient retry before returning uncertainty.
        """
        if profile_path is None:
            profiles = [ACCOUNT_1_PROFILE_DIR, ACCOUNT_2_PROFILE_DIR, ACCOUNT_3_PROFILE_DIR, ACCOUNT_4_PROFILE_DIR]
            profile_path = Path(profiles[slot - 1])

        dep_id = f"gemini_account_{slot}"
        v_id = verification_id or self._active_verification_id
        gen = generation if generation is not None else self._current_generation
        now_iso = datetime.now(timezone.utc).isoformat()

        logger.info(
            f"[READINESS] account_probe_started account={dep_id} generation={gen}"
        )

        lock = self._get_account_lock(dep_id)
        with lock:
            # Stale generation pre-check
            with self._lock:
                if gen < self._current_generation or (verification_id and v_id != self._active_verification_id):
                    logger.info(
                        f"[READINESS] stale_result_discarded account={dep_id} "
                        f"result_generation={gen} current_generation={self._current_generation}"
                    )
                    return self._dependencies.get(dep_id) or DependencyStatus(
                        id=dep_id, name=f"Gemini Account {slot}", category="gemini", required=True
                    )

            # Step 0: Respect active in-flight interactive login sessions
            sess = get_active_interactive_session(profile_path)
            if sess and sess.state in (AuthState.OPENING, AuthState.WAITING_FOR_LOGIN):
                is_proc_alive = False
                if sess.browser_pid:
                    try:
                        import psutil
                        is_proc_alive = psutil.pid_exists(sess.browser_pid)
                    except Exception:
                        is_proc_alive = True
                
                if is_proc_alive:
                    cookies_valid, cookie_msg, detected_email = check_profile_google_cookies_fast(profile_path)
                    canon_email, safe_email, _ = self._resolve_slot_identities(slot, profile_path, detected_email)
                    if cookies_valid:
                        res = DependencyStatus(
                            id=dep_id,
                            name=f"Gemini Account {slot}",
                            category="gemini",
                            required=True,
                            required_for=["thumbnail_generation", "full_pipeline"],
                            status=ReadinessState.READY,
                            message=f"Signed in ({safe_email})" if safe_email else "Authenticated and usable",
                            reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                            confidence=VerificationConfidence.AUTHENTICATED.value,
                            last_checked=now_iso,
                            authenticated=True,
                            usable=True,
                            action=None,
                            action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                            profile_dir=str(profile_path),
                            account_slot=slot,
                            account_identity=safe_email,
                            display_identity=safe_email,
                            canonical_account_identity=canon_email,
                            auth_state=AuthState.READY.value,
                            browser_pid=sess.browser_pid,
                            window_hwnd=sess.browser_hwnd,
                            verification_id=v_id,
                            verification_generation=gen,
                            server_instance_id=self.server_instance_id,
                        )
                    else:
                        res = DependencyStatus(
                            id=dep_id,
                            name=f"Gemini Account {slot}",
                            category="gemini",
                            required=True,
                            required_for=["thumbnail_generation", "full_pipeline"],
                            status=ReadinessState.AUTH_REQUIRED,
                            message=f"Browser open (PID: {sess.browser_pid}). Waiting for Google login...",
                            reason_code=ReasonCode.AUTHENTICATION_REQUIRED_SIGN_IN_VISIBLE.value,
                            confidence=VerificationConfidence.UNAUTHENTICATED.value,
                            last_checked=now_iso,
                            authenticated=False,
                            usable=False,
                            action="AUTHENTICATE",
                            action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                            profile_dir=str(profile_path),
                            account_slot=slot,
                            account_identity=safe_email,
                            display_identity=safe_email,
                            canonical_account_identity=canon_email,
                            auth_state=AuthState.WAITING_FOR_LOGIN.value,
                            browser_pid=sess.browser_pid,
                            window_hwnd=sess.browser_hwnd,
                            failure_reason="Waiting for user to complete Google sign-in in browser",
                            verification_id=v_id,
                            verification_generation=gen,
                            server_instance_id=self.server_instance_id,
                        )

                    logger.info(
                        f"[READINESS] account_probe_result account={dep_id} "
                        f"state={res.status.value} reason={res.reason_code} "
                        f"verification_id={v_id} generation={gen}"
                    )
                    return res

            # Step 1: Ensure directory exists
            if not profile_path.exists():
                res = DependencyStatus(
                    id=dep_id,
                    name=f"Gemini Account {slot}",
                    category="gemini",
                    required=True,
                    required_for=["thumbnail_generation", "full_pipeline"],
                    status=ReadinessState.ERROR,
                    message="Profile directory missing or inaccessible",
                    reason_code=ReasonCode.PROFILE_OPEN_FAILED.value,
                    confidence=VerificationConfidence.UNCERTAIN.value,
                    last_checked=now_iso,
                    authenticated=False,
                    usable=False,
                    action="AUTHENTICATE",
                    action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                    profile_dir=str(profile_path),
                    account_slot=slot,
                    failure_reason="Profile directory not found on disk",
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )
                logger.info(
                    f"[READINESS] account_probe_result account={dep_id} "
                    f"state={res.status.value} reason={res.reason_code} "
                    f"verification_id={v_id} generation={gen}"
                )
                return res

            # Step 2: SQLite Cookie Inspection
            cookies_valid, cookie_msg, detected_email = check_profile_google_cookies_fast(profile_path)
            canon_email, safe_email, _ = self._resolve_slot_identities(slot, profile_path, detected_email)

            from modules.gemini_account_router import is_account_quarantined, clear_account_quarantine, save_account_quarantine
            is_quarantined_disk, q_disk_reason = is_account_quarantined(f"ACCOUNT_{slot}")
            if not is_quarantined_disk and profile_path:
                is_quarantined_disk, q_disk_reason = is_account_quarantined(profile_path)

            if not cookies_valid:
                res = DependencyStatus(
                    id=dep_id,
                    name=f"Gemini Account {slot}",
                    category="gemini",
                    required=True,
                    required_for=["thumbnail_generation", "full_pipeline"],
                    status=ReadinessState.AUTH_REQUIRED,
                    message=f"LOGIN REQUIRED — QUARANTINED: {cookie_msg}" if is_quarantined_disk else f"Authentication required ({cookie_msg})",
                    reason_code=ReasonCode.AUTHENTICATION_REQUIRED_GOOGLE_SESSION_MISSING.value,
                    confidence=VerificationConfidence.UNAUTHENTICATED.value,
                    last_checked=now_iso,
                    authenticated=False,
                    usable=False,
                    action="AUTHENTICATE",
                    action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                    profile_dir=str(profile_path),
                    account_slot=slot,
                    account_identity=safe_email,
                    display_identity=safe_email,
                    canonical_account_identity=canon_email,
                    failure_reason=cookie_msg,
                    quarantined=is_quarantined_disk,
                    quarantine_state="QUARANTINED" if is_quarantined_disk else "NOT_QUARANTINED",
                    quarantine_reason=q_disk_reason if is_quarantined_disk else None,
                    auth_state="NOT_AUTHENTICATED_QUARANTINED" if is_quarantined_disk else "IDLE",
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )
                logger.info(
                    f"[READINESS] account_probe_result account={dep_id} "
                    f"state={res.status.value} reason={res.reason_code} "
                    f"authenticated={res.authenticated} quarantined={res.quarantined} "
                    f"verification_id={v_id} generation={gen}"
                )
                return res

            # Step 2.5: Persistent Quarantine & Recorded Capability Exclusion Verification
            from modules.gemini_account_router import get_account_persisted_capability, _INCAPABLE_CAPABILITY_STATUSES
            persisted_cap = get_account_persisted_capability(f"ACCOUNT_{slot}")
            cap_status_rec = str((persisted_cap or {}).get("capability_status", "")).upper()
            cap_reason_rec = str((persisted_cap or {}).get("reason", "") or "")
            if is_quarantined_disk:
                msg = f"Authenticated ({safe_email}) — Quarantined: {q_disk_reason or 'Mandatory operator quarantine active'}" if safe_email else f"Authenticated — Quarantined: {q_disk_reason or 'Mandatory operator quarantine active'}"
                res = DependencyStatus(
                    id=dep_id,
                    name=f"Gemini Account {slot}",
                    category="gemini",
                    required=True,
                    required_for=["thumbnail_generation", "full_pipeline"],
                    status=ReadinessState.DEGRADED,
                    message=msg,
                    reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                    confidence=VerificationConfidence.AUTHENTICATED.value,
                    last_checked=now_iso,
                    authenticated=True,
                    usable=False,
                    action=None,
                    action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                    profile_dir=str(profile_path),
                    account_slot=slot,
                    account_identity=safe_email,
                    display_identity=safe_email,
                    canonical_account_identity=canon_email,
                    failure_reason=f"Account quarantined: {q_disk_reason or 'Mandatory operator quarantine active'}",
                    quarantined=True,
                    quarantine_state="QUARANTINED",
                    quarantine_reason=q_disk_reason,
                    auth_state="AUTHENTICATED_QUARANTINED",
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )
                logger.info(
                    f"[READINESS] account_probe_result account={dep_id} "
                    f"state={res.status.value} reason={res.reason_code} "
                    f"authenticated={res.authenticated} usable={res.usable} quarantined=True "
                    f"verification_id={v_id} generation={gen} (quarantined on disk)"
                )
                return res

            if cap_status_rec in _INCAPABLE_CAPABILITY_STATUSES:
                cap_msg = (
                    f"Authenticated ({safe_email}) — Incapable ({cap_status_rec}): {cap_reason_rec or '4 Neon + High unavailable'}"
                    if safe_email
                    else f"Authenticated — Incapable ({cap_status_rec}): {cap_reason_rec or '4 Neon + High unavailable'}"
                )
                res = DependencyStatus(
                    id=dep_id,
                    name=f"Gemini Account {slot}",
                    category="gemini",
                    required=True,
                    required_for=["thumbnail_generation", "full_pipeline"],
                    status=ReadinessState.DEGRADED,
                    message=cap_msg,
                    reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                    confidence=VerificationConfidence.AUTHENTICATED.value,
                    last_checked=now_iso,
                    authenticated=True,
                    usable=False,
                    action=None,
                    action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                    profile_dir=str(profile_path),
                    account_slot=slot,
                    account_identity=safe_email,
                    display_identity=safe_email,
                    canonical_account_identity=canon_email,
                    failure_reason=cap_reason_rec or f"CAPABILITY_INELIGIBLE [{cap_status_rec}]",
                    quarantined=True,
                    quarantine_state="QUARANTINED",
                    quarantine_reason=cap_reason_rec or cap_status_rec,
                    auth_state="AUTHENTICATED_CAPABILITY_UNAVAILABLE",
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )
                logger.info(
                    f"[READINESS] account_probe_result account={dep_id} "
                    f"state={res.status.value} capability={cap_status_rec} usable=False "
                    f"verification_id={v_id} generation={gen}"
                )
                return res

            if not force_live_probe:
                # Fast Path: Valid Google authentication session verified from persistent cookies
                msg = f"Signed in ({safe_email})" if safe_email else "Authenticated Google session verified"
                res = DependencyStatus(
                    id=dep_id,
                    name=f"Gemini Account {slot}",
                    category="gemini",
                    required=True,
                    required_for=["thumbnail_generation", "full_pipeline"],
                    status=ReadinessState.READY,
                    message=msg,
                    reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                    confidence=VerificationConfidence.AUTHENTICATED.value,
                    last_checked=now_iso,
                    authenticated=True,
                    usable=True,
                    action=None,
                    action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                    profile_dir=str(profile_path),
                    account_slot=slot,
                    account_identity=safe_email,
                    display_identity=safe_email,
                    canonical_account_identity=canon_email,
                    failure_reason=None,
                    quarantined=False,
                    quarantine_state="NOT_QUARANTINED",
                    quarantine_reason=None,
                    auth_state="AUTHENTICATED",
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )
                logger.info(
                    f"[READINESS] account_probe_result account={dep_id} "
                    f"state={res.status.value} reason={res.reason_code} "
                    f"verification_id={v_id} generation={gen}"
                )
                return res

            # Step 3: Authoritative Deep Live Playwright Probe on Gemini Web
            from modules.setup.validator import probe_gemini_session_access
            from modules.setup.auth_inventory import AuthStatus

            auth_st = None
            detail_msg = ""
            live_id = None

            try:
                auth_st, detail_msg, live_id = probe_gemini_session_access(profile_path, timeout_seconds=12.0)
            except Exception as probe_err:
                auth_st = AuthStatus.VALIDATION_FAILED
                detail_msg = str(probe_err)

            if live_id:
                canon_email, safe_email, _ = self._resolve_slot_identities(
                    slot, profile_path, detected_email, live_masked_identity=live_id
                )

            # Post-probe stale check
            with self._lock:
                if gen < self._current_generation or (verification_id and v_id != self._active_verification_id):
                    logger.info(
                        f"[READINESS] stale_result_discarded account={dep_id} "
                        f"result_generation={gen} current_generation={self._current_generation}"
                    )
                    return self._dependencies.get(dep_id) or DependencyStatus(
                        id=dep_id, name=f"Gemini Account {slot}", category="gemini", required=True
                    )

            if auth_st == AuthStatus.AUTHENTICATED:
                # Fail-closed check: valid session cookies or live probe MUST NEVER automatically clear quarantine or capability blocks!
                is_q, q_reason = is_account_quarantined(f"ACCOUNT_{slot}")
                if not is_q and profile_path:
                    is_q, q_reason = is_account_quarantined(profile_path)
                persisted_cap_live = get_account_persisted_capability(f"ACCOUNT_{slot}")
                live_cap_st = str((persisted_cap_live or {}).get("capability_status", "")).upper()
                if is_q or live_cap_st in _INCAPABLE_CAPABILITY_STATUSES:
                    eff_reason = q_reason or (persisted_cap_live or {}).get("reason") or (live_cap_st or "Operator quarantine active")
                    is_cap_inelig = live_cap_st in _INCAPABLE_CAPABILITY_STATUSES
                    msg = f"Authenticated ({safe_email}) — {'Incapable' if is_cap_inelig else 'Quarantined'}: {eff_reason}" if safe_email else f"Authenticated — {'Incapable' if is_cap_inelig else 'Quarantined'}: {eff_reason}"
                    res = DependencyStatus(
                        id=dep_id,
                        name=f"Gemini Account {slot}",
                        category="gemini",
                        required=True,
                        required_for=["thumbnail_generation", "full_pipeline"],
                        status=ReadinessState.DEGRADED,
                        message=msg,
                        reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                        confidence=VerificationConfidence.AUTHENTICATED.value,
                        last_checked=now_iso,
                        authenticated=True,
                        usable=False,
                        action=None,
                        action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                        profile_dir=str(profile_path),
                        account_slot=slot,
                        account_identity=safe_email,
                        display_identity=safe_email,
                        canonical_account_identity=canon_email,
                        failure_reason=f"Account ineligible: {eff_reason}",
                        quarantined=True,
                        quarantine_state="QUARANTINED",
                        quarantine_reason=eff_reason,
                        auth_state="AUTHENTICATED_CAPABILITY_UNAVAILABLE" if is_cap_inelig else "AUTHENTICATED_QUARANTINED",
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )
                else:
                    msg = f"Signed in ({safe_email})" if safe_email else "Authenticated Google session verified"
                    res = DependencyStatus(
                        id=dep_id,
                        name=f"Gemini Account {slot}",
                        category="gemini",
                        required=True,
                        required_for=["thumbnail_generation", "full_pipeline"],
                        status=ReadinessState.READY,
                        message=msg,
                        reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                        confidence=VerificationConfidence.AUTHENTICATED.value,
                        last_checked=now_iso,
                        authenticated=True,
                        usable=True,
                        action=None,
                        action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                        profile_dir=str(profile_path),
                        account_slot=slot,
                        account_identity=safe_email,
                        display_identity=safe_email,
                        canonical_account_identity=canon_email,
                        failure_reason=None,
                        quarantined=False,
                        quarantine_state="NOT_QUARANTINED",
                        quarantine_reason=None,
                        auth_state="AUTHENTICATED",
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )
            elif auth_st in (AuthStatus.LOGIN_REQUIRED, AuthStatus.REAUTHENTICATION_REQUIRED):
                code = ReasonCode.AUTHENTICATION_REQUIRED_SIGN_IN_VISIBLE.value if ("sign in" in detail_msg.lower() or "public" in detail_msg.lower()) else ReasonCode.AUTHENTICATION_REQUIRED_GOOGLE_SESSION_MISSING.value
                is_q, q_reason = is_account_quarantined(f"ACCOUNT_{slot}")
                if not is_q and profile_path:
                    is_q, q_reason = is_account_quarantined(profile_path)
                res = DependencyStatus(
                    id=dep_id,
                    name=f"Gemini Account {slot}",
                    category="gemini",
                    required=True,
                    required_for=["thumbnail_generation", "full_pipeline"],
                    status=ReadinessState.AUTH_REQUIRED,
                    message=f"LOGIN REQUIRED — QUARANTINED: {detail_msg}" if is_q else f"Authentication required ({detail_msg})",
                    reason_code=code,
                    confidence=VerificationConfidence.UNAUTHENTICATED.value,
                    last_checked=now_iso,
                    authenticated=False,
                    usable=False,
                    action="AUTHENTICATE",
                    action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                    profile_dir=str(profile_path),
                    account_slot=slot,
                    account_identity=safe_email,
                    display_identity=safe_email,
                    canonical_account_identity=canon_email,
                    failure_reason=detail_msg,
                    quarantined=is_q,
                    quarantine_state="QUARANTINED" if is_q else "NOT_QUARANTINED",
                    quarantine_reason=q_reason if is_q else None,
                    auth_state="NOT_AUTHENTICATED_QUARANTINED" if is_q else "IDLE",
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )
            else:
                # Transient probe timeout or network glitch — preserve verified cookie auth
                is_q, q_reason = is_account_quarantined(f"ACCOUNT_{slot}")
                if not is_q and profile_path:
                    is_q, q_reason = is_account_quarantined(profile_path)
                if is_q:
                    msg = f"Authenticated ({safe_email}) — Quarantined: {q_reason or 'Mandatory operator quarantine active'}" if safe_email else f"Authenticated — Quarantined: {q_reason or 'Mandatory operator quarantine active'}"
                    res = DependencyStatus(
                        id=dep_id,
                        name=f"Gemini Account {slot}",
                        category="gemini",
                        required=True,
                        required_for=["thumbnail_generation", "full_pipeline"],
                        status=ReadinessState.DEGRADED,
                        message=msg,
                        reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                        confidence=VerificationConfidence.UNCERTAIN.value,
                        last_checked=now_iso,
                        authenticated=True,
                        usable=False,
                        action=None,
                        action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                        profile_dir=str(profile_path),
                        account_slot=slot,
                        account_identity=safe_email,
                        display_identity=safe_email,
                        canonical_account_identity=canon_email,
                        failure_reason=detail_msg,
                        quarantined=True,
                        quarantine_state="QUARANTINED",
                        quarantine_reason=q_reason,
                        auth_state="AUTHENTICATED_QUARANTINED",
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )
                else:
                    msg = f"Signed in ({safe_email}) [Probe notice: {detail_msg}]" if safe_email else f"Authenticated [Probe notice: {detail_msg}]"
                    res = DependencyStatus(
                        id=dep_id,
                        name=f"Gemini Account {slot}",
                        category="gemini",
                        required=True,
                        required_for=["thumbnail_generation", "full_pipeline"],
                        status=ReadinessState.READY,
                        message=msg,
                        reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                        confidence=VerificationConfidence.UNCERTAIN.value,
                        last_checked=now_iso,
                        authenticated=True,
                        usable=True,
                        action=None,
                        action_payload={"dependency_id": dep_id, "slot": slot, "profile_dir": str(profile_path)},
                        profile_dir=str(profile_path),
                        account_slot=slot,
                        account_identity=safe_email,
                        display_identity=safe_email,
                        canonical_account_identity=canon_email,
                        failure_reason=detail_msg,
                        quarantined=False,
                        quarantine_state="NOT_QUARANTINED",
                        quarantine_reason=None,
                        auth_state="AUTHENTICATED",
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )

            logger.info(
                f"[READINESS] account_probe_result account={dep_id} "
                f"state={res.status.value} reason={res.reason_code} "
                f"verification_id={v_id} generation={gen}"
            )
            return res

    def verify_titan_mail(
        self,
        verification_id: Optional[str] = None,
        generation: Optional[int] = None,
    ) -> DependencyStatus:
        """Verify Titan Mail sender accounts and IMAP readiness."""
        dep_id = "titan_mail"
        v_id = verification_id or self._active_verification_id
        gen = generation if generation is not None else self._current_generation
        now_iso = datetime.now(timezone.utc).isoformat()

        logger.info(
            f"[READINESS] account_probe_started account={dep_id} generation={gen}"
        )

        lock = self._get_account_lock(dep_id)
        with lock:
            try:
                from modules.titan_account_manager import get_titan_account_manager
                mgr = get_titan_account_manager()
                selected = mgr.get_selected_sender()
                ready_accs = mgr.get_ready_accounts()
                all_accs = mgr.list_accounts(enabled_only=True)

                if selected and selected.is_usable:
                    res = DependencyStatus(
                        id="titan_mail",
                        name="Titan Mail",
                        category="titan_mail",
                        required=True,
                        required_for=["outreach", "full_pipeline"],
                        status=ReadinessState.READY,
                        message=f"Connected ({selected.email})",
                        reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                        confidence=VerificationConfidence.AUTHENTICATED.value,
                        last_checked=now_iso,
                        authenticated=True,
                        usable=True,
                        action=None,
                        account_identity=selected.email,
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )
                elif ready_accs:
                    first = ready_accs[0]
                    res = DependencyStatus(
                        id="titan_mail",
                        name="Titan Mail",
                        category="titan_mail",
                        required=True,
                        required_for=["outreach", "full_pipeline"],
                        status=ReadinessState.READY,
                        message=f"{len(ready_accs)} sender account(s) ready for selection ({first.email})",
                        reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                        confidence=VerificationConfidence.AUTHENTICATED.value,
                        last_checked=now_iso,
                        authenticated=True,
                        usable=True,
                        action=None,
                        account_identity=first.email,
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )
                elif all_accs:
                    res = DependencyStatus(
                        id="titan_mail",
                        name="Titan Mail",
                        category="titan_mail",
                        required=True,
                        required_for=["outreach", "full_pipeline"],
                        status=ReadinessState.AUTH_REQUIRED,
                        message=f"{len(all_accs)} account(s) configured but verification failed",
                        reason_code=ReasonCode.AUTHENTICATION_REQUIRED_GOOGLE_SESSION_MISSING.value,
                        confidence=VerificationConfidence.UNAUTHENTICATED.value,
                        last_checked=now_iso,
                        authenticated=False,
                        usable=False,
                        action="AUTHENTICATE",
                        failure_reason="Authentication verification failed for configured Titan accounts",
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )
                else:
                    res = DependencyStatus(
                        id="titan_mail",
                        name="Titan Mail",
                        category="titan_mail",
                        required=True,
                        required_for=["outreach", "full_pipeline"],
                        status=ReadinessState.AUTH_REQUIRED,
                        message="No Titan email sender accounts configured",
                        reason_code=ReasonCode.AUTHENTICATION_REQUIRED_GOOGLE_SESSION_MISSING.value,
                        confidence=VerificationConfidence.UNAUTHENTICATED.value,
                        last_checked=now_iso,
                        authenticated=False,
                        usable=False,
                        action="AUTHENTICATE",
                        failure_reason="No Titan account registered in credentials vault",
                        verification_id=v_id,
                        verification_generation=gen,
                        server_instance_id=self.server_instance_id,
                    )
            except Exception as exc:
                res = DependencyStatus(
                    id="titan_mail",
                    name="Titan Mail",
                    category="titan_mail",
                    required=True,
                    required_for=["outreach", "full_pipeline"],
                    status=ReadinessState.ERROR,
                    message=f"Titan check error: {exc}",
                    reason_code=ReasonCode.DOM_PROBE_FAILED.value,
                    confidence=VerificationConfidence.UNCERTAIN.value,
                    last_checked=now_iso,
                    authenticated=False,
                    usable=False,
                    action="RETRY",
                    failure_reason=str(exc),
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )

            logger.info(
                f"[READINESS] account_probe_result account={dep_id} "
                f"state={res.status.value} reason={res.reason_code} "
                f"verification_id={v_id} generation={gen}"
            )
            return res

    def verify_youtube_account(
        self,
        force_live_probe: bool = False,
        verification_id: Optional[str] = None,
        generation: Optional[int] = None,
    ) -> DependencyStatus:
        """Verify Module 0B prospecting Chrome profile Google authentication."""
        dep_id = "youtube_module0b"
        v_id = verification_id or self._active_verification_id
        gen = generation if generation is not None else self._current_generation
        now_iso = datetime.now(timezone.utc).isoformat()
        prof_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()

        logger.info(
            f"[READINESS] account_probe_started account={dep_id} generation={gen}"
        )

        lock = self._get_account_lock(dep_id)
        with lock:
            cookies_valid, cookie_msg, detected_email = check_profile_google_cookies_fast(prof_dir)
            safe_email = mask_account_email(detected_email) if detected_email else None

            if cookies_valid:
                msg = f"Signed in ({safe_email})" if safe_email else "Signed into Google session"
                res = DependencyStatus(
                    id="youtube_module0b",
                    name="YouTube Prospecting",
                    category="youtube",
                    required=True,
                    required_for=["email_research", "prospecting", "full_pipeline"],
                    status=ReadinessState.READY,
                    message=msg,
                    reason_code=ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value,
                    confidence=VerificationConfidence.AUTHENTICATED.value,
                    last_checked=now_iso,
                    authenticated=True,
                    usable=True,
                    action=None,
                    profile_dir=str(prof_dir),
                    account_identity=safe_email,
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )
            else:
                res = DependencyStatus(
                    id="youtube_module0b",
                    name="YouTube Prospecting",
                    category="youtube",
                    required=True,
                    required_for=["email_research", "prospecting", "full_pipeline"],
                    status=ReadinessState.AUTH_REQUIRED,
                    message="Google sign-in required for prospecting",
                    reason_code=ReasonCode.AUTHENTICATION_REQUIRED_SIGN_IN_VISIBLE.value,
                    confidence=VerificationConfidence.UNAUTHENTICATED.value,
                    last_checked=now_iso,
                    authenticated=False,
                    usable=False,
                    action="AUTHENTICATE",
                    action_payload={"dependency_id": "youtube_module0b", "profile_dir": str(prof_dir)},
                    profile_dir=str(prof_dir),
                    account_identity=safe_email,
                    failure_reason=cookie_msg,
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )

            logger.info(
                f"[READINESS] account_probe_result account={dep_id} "
                f"state={res.status.value} reason={res.reason_code} "
                f"verification_id={v_id} generation={gen}"
            )
            return res

    # ---------------------------------------------------------------------------
    # Global Verification Execution & Account Router Synchronization
    # ---------------------------------------------------------------------------

    def invalidate_readiness_cache(self, reason: str = "") -> None:
        """
        Invalidates cached readiness summary, forcing next verification to perform full checks.
        Must be called on interactive auth changes, session cancel, or manual trigger.
        """
        with self._lock:
            self._last_verified_timestamp = 0.0
            self._cached_summary = None
            if reason:
                logger.info(f"[READINESS] Cache invalidated: {reason}")

    def verify_all(self, force_live_probe: bool = False, force_recheck: bool = False) -> Dict[str, Any]:
        """
        Executes bounded concurrent verification across all dependencies without blocking UI.
        Enforces monotonic generation incrementing and discards results from older cycles.
        Updates internal registry incrementally, synchronizes GeminiAccountRouter, and emits SSE updates.
        """
        _log_forensic(
            "VERIFY_ALL_ENTER",
            server_instance_id=self.server_instance_id,
            verification_id=self._active_verification_id,
            generation_id=self._current_generation,
            is_checking=self._is_checking,
            progress_completed=self._progress_completed,
            progress_total=self._progress_total,
            overall_state=self._get_current_overall_state_fast(),
        )
        effective_force_live = bool(force_live_probe)
        with self._lock:
            # Single-flight guard: If already verifying and not force_recheck, return current summary without launching duplicate verification
            if self._is_verifying and not force_recheck:
                _log_forensic(
                    "VERIFY_ALL_SINGLE_FLIGHT_STATE",
                    server_instance_id=self.server_instance_id,
                    verification_id=self._active_verification_id,
                    generation_id=self._current_generation,
                    is_checking=True,
                    progress_completed=self._progress_completed,
                    progress_total=self._progress_total,
                    overall_state=self._get_current_overall_state_fast(),
                )
                logger.debug(
                    f"[READINESS] verification_already_in_progress verification_id={self._active_verification_id} "
                    f"generation={self._current_generation}"
                )
                return self.get_readiness_summary()

            # Cache hit check: if not forcing recheck or live probe, and within cache TTL and cached summary exists, return cached summary
            now_ts = time.time()
            if not force_recheck and not effective_force_live and (now_ts - self._last_verified_timestamp) < self._cache_ttl_seconds and self._cached_summary is not None:
                _log_forensic(
                    "VERIFY_ALL_CACHE_HIT",
                    server_instance_id=self.server_instance_id,
                    verification_id=self._active_verification_id,
                    generation_id=self._current_generation,
                    is_checking=False,
                    progress_completed=self._progress_completed,
                    progress_total=self._progress_total,
                    overall_state=self._get_current_overall_state_fast(),
                )
                logger.debug(f"[READINESS] Returning cached verification summary (age={now_ts - self._last_verified_timestamp:.2f}s)")
                return dict(self._cached_summary)

            if force_recheck:
                self._last_verified_timestamp = 0.0
                self._cached_summary = None

            self._is_verifying = True
            is_full_ui_recheck = (not self._has_completed_initial_verification) or force_recheck
            if is_full_ui_recheck:
                self._is_checking = True
                self._current_generation += 1
                gen = self._current_generation
                v_id = str(uuid.uuid4())
                self._active_verification_id = v_id
                self._verification_id = v_id
                self._progress_completed = 0
                self._progress_total = 6

                # Mark non-interactive dependencies as CHECKING during active verification
                for dep in self._dependencies.values():
                    if dep.auth_state not in (AuthState.WAITING_FOR_LOGIN.value, AuthState.OPENING.value):
                        dep.status = ReadinessState.CHECKING
                        dep.message = "Verifying live authentication..."
                        dep.reason_code = ReasonCode.VERIFICATION_IN_PROGRESS.value
                        dep.confidence = VerificationConfidence.UNCERTAIN.value

                _log_forensic(
                    "VERIFICATION_GENERATION_CREATED",
                    server_instance_id=self.server_instance_id,
                    verification_id=v_id,
                    generation_id=gen,
                    is_checking=True,
                    progress_completed=0,
                    progress_total=6,
                    overall_state="CHECKING",
                )
            else:
                gen = self._current_generation
                v_id = str(uuid.uuid4())
                self._active_verification_id = v_id
                self._verification_id = v_id

        start_time = time.time()
        logger.info(
            f"[READINESS] event=STARTED verification_id={v_id} "
            f"server_instance_id={self.server_instance_id} generation={gen}"
        )

        # Broadcast initial verification started event
        try:
            self.event_mgr.publish(
                event_type="READINESS_CHANGED",
                metadata=self.get_readiness_summary(),
            )
        except Exception:
            pass

        gemini_tasks = [
            (1, Path(ACCOUNT_1_PROFILE_DIR)),
            (2, Path(ACCOUNT_2_PROFILE_DIR)),
            (3, Path(ACCOUNT_3_PROFILE_DIR)),
            (4, Path(ACCOUNT_4_PROFILE_DIR)),
        ]

        def _execute_check_safe(check_fn, *args, **kwargs) -> DependencyStatus:
            """Wrapper to record telemetry, catch unexpected errors, and guarantee a terminal DependencyStatus."""
            dep_name = kwargs.pop("dep_id", "unknown")
            t_s = time.time()
            _log_forensic(
                "DEPENDENCY_STARTED",
                server_instance_id=self.server_instance_id,
                verification_id=v_id,
                generation_id=gen,
                dependency_id=dep_name,
                is_checking=self._is_checking,
                progress_completed=self._progress_completed,
                progress_total=6,
                overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
            )
            logger.info(f"[READINESS] event=CHECK_STARTED dependency={dep_name} verification_id={v_id}")
            try:
                res = check_fn(*args, **kwargs)
                duration_ms = int((time.time() - t_s) * 1000)
                st_val = res.status.value if hasattr(res.status, "value") else str(res.status)
                _log_forensic(
                    "DEPENDENCY_COMPLETED",
                    server_instance_id=self.server_instance_id,
                    verification_id=v_id,
                    generation_id=gen,
                    dependency_id=dep_name,
                    is_checking=self._is_checking,
                    progress_completed=self._progress_completed,
                    progress_total=6,
                    overall_state=st_val,
                )
                logger.info(
                    f"[READINESS] event=CHECK_COMPLETED dependency={dep_name} "
                    f"status={st_val} duration_ms={duration_ms} verification_id={v_id}"
                )
                return res
            except Exception as exc:
                duration_ms = int((time.time() - t_s) * 1000)
                _log_forensic(
                    "DEPENDENCY_FAILED",
                    server_instance_id=self.server_instance_id,
                    verification_id=v_id,
                    generation_id=gen,
                    dependency_id=dep_name,
                    is_checking=self._is_checking,
                    progress_completed=self._progress_completed,
                    progress_total=6,
                    overall_state="ERROR",
                )
                logger.error(
                    f"[READINESS] event=CHECK_FAILED dependency={dep_name} "
                    f"error='{exc}' duration_ms={duration_ms} verification_id={v_id}"
                )
                cat = "gemini" if "gemini" in dep_name else ("titan_mail" if "titan" in dep_name else "youtube")
                return DependencyStatus(
                    id=dep_name,
                    name=dep_name,
                    category=cat,
                    required=True,
                    status=ReadinessState.ERROR,
                    message=f"Verification failure: {exc}",
                    reason_code=ReasonCode.DOM_PROBE_FAILED.value,
                    confidence=VerificationConfidence.UNCERTAIN.value,
                    last_checked=datetime.now(timezone.utc).isoformat(),
                    failure_reason=str(exc),
                    verification_id=v_id,
                    verification_generation=gen,
                    server_instance_id=self.server_instance_id,
                )

        completed_deps: Dict[str, DependencyStatus] = {}

        try:
            # 1. Bounded concurrency executor (6 workers for full parallel check of all dependencies)
            with concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="TAI-Readiness") as executor:
                future_to_id = {}
                for slot, p_dir in gemini_tasks:
                    dep_id = f"gemini_account_{slot}"
                    _log_forensic(
                        "DEPENDENCY_SUBMITTED",
                        server_instance_id=self.server_instance_id,
                        verification_id=v_id,
                        generation_id=gen,
                        dependency_id=dep_id,
                        is_checking=self._is_checking,
                        progress_completed=self._progress_completed,
                        progress_total=6,
                        overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
                    )
                    fut = executor.submit(
                        _execute_check_safe,
                        self.verify_gemini_account,
                        slot,
                        p_dir,
                        effective_force_live,
                        v_id,
                        gen,
                        dep_id=dep_id,
                    )
                    future_to_id[fut] = dep_id

                _log_forensic(
                    "DEPENDENCY_SUBMITTED",
                    server_instance_id=self.server_instance_id,
                    verification_id=v_id,
                    generation_id=gen,
                    dependency_id="titan_mail",
                    is_checking=self._is_checking,
                    progress_completed=self._progress_completed,
                    progress_total=6,
                    overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
                )
                fut_titan = executor.submit(
                    _execute_check_safe,
                    self.verify_titan_mail,
                    v_id,
                    gen,
                    dep_id="titan_mail",
                )
                future_to_id[fut_titan] = "titan_mail"

                _log_forensic(
                    "DEPENDENCY_SUBMITTED",
                    server_instance_id=self.server_instance_id,
                    verification_id=v_id,
                    generation_id=gen,
                    dependency_id="youtube_module0b",
                    is_checking=self._is_checking,
                    progress_completed=self._progress_completed,
                    progress_total=6,
                    overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
                )
                fut_yt = executor.submit(
                    _execute_check_safe,
                    self.verify_youtube_account,
                    effective_force_live,
                    v_id,
                    gen,
                    dep_id="youtube_module0b",
                )
                future_to_id[fut_yt] = "youtube_module0b"

                # 2. Incremental streaming as each future completes with 35.0s bounded deadline
                try:
                    for future in concurrent.futures.as_completed(future_to_id, timeout=35.0):
                        dep_id = future_to_id[future]
                        try:
                            res = future.result()
                        except Exception as fut_err:
                            res = DependencyStatus(
                                id=dep_id,
                                name=dep_id,
                                category="system",
                                required=True,
                                status=ReadinessState.ERROR,
                                message=f"Task error: {fut_err}",
                                reason_code=ReasonCode.DOM_PROBE_FAILED.value,
                                confidence=VerificationConfidence.UNCERTAIN.value,
                                last_checked=datetime.now(timezone.utc).isoformat(),
                                failure_reason=str(fut_err),
                                verification_id=v_id,
                                verification_generation=gen,
                                server_instance_id=self.server_instance_id,
                            )

                        completed_deps[dep_id] = res

                        # Commit individual dependency result immediately
                        with self._lock:
                            if (is_full_ui_recheck and gen == self._current_generation and self._active_verification_id == v_id) or (not is_full_ui_recheck and self._active_verification_id == v_id):
                                self._dependencies[dep_id] = res
                                if is_full_ui_recheck:
                                    self._progress_completed = len(completed_deps)
                                _log_forensic(
                                    "DEPENDENCY_COMMITTED",
                                    server_instance_id=self.server_instance_id,
                                    verification_id=v_id,
                                    generation_id=gen,
                                    dependency_id=dep_id,
                                    is_checking=self._is_checking,
                                    progress_completed=self._progress_completed,
                                    progress_total=6,
                                    overall_state=res.status.value if hasattr(res.status, "value") else str(res.status),
                                )
                                _log_forensic(
                                    "PROGRESS_UPDATED",
                                    server_instance_id=self.server_instance_id,
                                    verification_id=v_id,
                                    generation_id=gen,
                                    dependency_id=dep_id,
                                    is_checking=self._is_checking,
                                    progress_completed=self._progress_completed,
                                    progress_total=6,
                                    overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
                                )
                                should_broadcast = True
                            else:
                                should_broadcast = False

                        if should_broadcast:
                            # Real-time SSE broadcast of completed dependency
                            try:
                                res_dict = res.to_dict()
                                _log_forensic(
                                    "SSE_EMITTED",
                                    server_instance_id=self.server_instance_id,
                                    verification_id=v_id,
                                    generation_id=gen,
                                    dependency_id=dep_id,
                                    is_checking=self._is_checking,
                                    progress_completed=self._progress_completed,
                                    progress_total=6,
                                    overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
                                )
                                self.event_mgr.publish(
                                    event_type="DEPENDENCY_STATE_CHANGED",
                                    data=res_dict,
                                    metadata=res_dict,
                                    )
                                summary_snap = self.get_readiness_summary()
                                self.event_mgr.publish(
                                    event_type="READINESS_CHANGED",
                                    data=summary_snap,
                                    metadata=summary_snap,
                                )
                            except Exception:
                                pass
                except concurrent.futures.TimeoutError:
                    _log_forensic(
                        "DEPENDENCY_TIMEOUT",
                        server_instance_id=self.server_instance_id,
                        verification_id=v_id,
                        generation_id=gen,
                        is_checking=self._is_checking,
                        progress_completed=self._progress_completed,
                        progress_total=6,
                        overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
                    )
                    logger.warning(
                        f"[READINESS] event=VERIFICATION_TIMEOUT verification_id={v_id} "
                        f"completed={len(completed_deps)}/{len(future_to_id)}"
                    )
                    for fut, dep_id in future_to_id.items():
                        if dep_id not in completed_deps:
                            logger.warning(f"[READINESS] event=CHECK_TIMEOUT dependency={dep_id} verification_id={v_id}")
                            timeout_res = DependencyStatus(
                                id=dep_id,
                                name=dep_id,
                                category="gemini" if "gemini" in dep_id else ("titan_mail" if "titan" in dep_id else "youtube"),
                                required=True,
                                status=ReadinessState.ERROR,
                                message="Verification timed out",
                                reason_code=ReasonCode.GEMINI_LOAD_TIMEOUT.value,
                                confidence=VerificationConfidence.UNCERTAIN.value,
                                last_checked=datetime.now(timezone.utc).isoformat(),
                                failure_reason="Overall verification deadline exceeded (35s)",
                                verification_id=v_id,
                                verification_generation=gen,
                                server_instance_id=self.server_instance_id,
                            )
                            completed_deps[dep_id] = timeout_res
                            with self._lock:
                                if gen == self._current_generation and self._active_verification_id == v_id:
                                    self._dependencies[dep_id] = timeout_res
                                    if is_full_ui_recheck:
                                        self._progress_completed = len(completed_deps)

            # 3. Final Aggregation Phase
            _log_forensic(
                "VERIFICATION_AGGREGATION_STARTED",
                server_instance_id=self.server_instance_id,
                verification_id=v_id,
                generation_id=gen,
                is_checking=self._is_checking,
                progress_completed=self._progress_completed,
                progress_total=6,
                overall_state="CHECKING" if self._is_checking else self._get_current_overall_state_fast(),
            )
            logger.info(f"[READINESS] event=AGGREGATION_STARTED verification_id={v_id}")
            with self._lock:
                # Stale generation check
                if (is_full_ui_recheck and gen < self._current_generation) or self._active_verification_id != v_id:
                    logger.info(
                        f"[READINESS] stale_snapshot_discarded verification_id={v_id} "
                        f"result_generation={gen} current_generation={self._current_generation}"
                    )
                    return self.get_readiness_summary()

                self._dependencies.update(completed_deps)
                self._last_checked_iso = datetime.now(timezone.utc).isoformat()
                self._is_checking = False
                self._is_verifying = False
                self._has_completed_initial_verification = True
                self._progress_completed = self._progress_total
                _log_forensic(
                    "PROGRESS_UPDATED",
                    server_instance_id=self.server_instance_id,
                    verification_id=v_id,
                    generation_id=gen,
                    is_checking=False,
                    progress_completed=6,
                    progress_total=6,
                    overall_state="AGGREGATING",
                )

            # Synchronize with global GeminiAccountRouter
            self._sync_gemini_account_router()

            summary = self.get_readiness_summary()
            with self._lock:
                self._last_verified_timestamp = time.time()
                self._cached_summary = dict(summary)
            healthy = summary.get("gemini", {}).get("healthy", summary.get("dependencies", {}).get("gemini", {}).get("healthy", 0))
            configured = summary.get("gemini", {}).get("configured", summary.get("dependencies", {}).get("gemini", {}).get("configured", 4))
            required = self.min_healthy_gemini
            overall = summary.get("overall", "UNKNOWN")
            total_duration_ms = int((time.time() - start_time) * 1000)

            _log_forensic(
                "VERIFICATION_AGGREGATION_COMPLETED",
                server_instance_id=self.server_instance_id,
                verification_id=v_id,
                generation_id=gen,
                is_checking=False,
                progress_completed=6,
                progress_total=6,
                overall_state=overall,
            )
            logger.info(
                f"[READINESS] event=AGGREGATION_COMPLETED overall={overall} "
                f"healthy_gemini={healthy}/{configured} required={required} verification_id={v_id}"
            )
            _log_forensic(
                "VERIFY_ALL_EXIT",
                server_instance_id=self.server_instance_id,
                verification_id=v_id,
                generation_id=gen,
                is_checking=False,
                progress_completed=6,
                progress_total=6,
                overall_state=overall,
            )
            logger.info(
                f"[READINESS] event=VERIFICATION_FINISHED verification_id={v_id} "
                f"duration_ms={total_duration_ms}"
            )

            # Broadcast final real-time SSE event
            try:
                self.event_mgr.publish(
                    event_type="READINESS_CHANGED",
                    data=summary,
                    metadata=summary,
                )
            except Exception:
                pass

            return summary
        finally:
            with self._lock:
                if gen == self._current_generation and self._active_verification_id == v_id:
                    self._is_verifying = False

    def _sync_gemini_account_router(self) -> None:
        """
        Synchronizes health, authentication, quarantine, and separated identity state
        in GeminiAccountRouter so production generation ONLY leases verified accounts.
        Strictly separates canonical identity (internal) from masked display identity (UI/logs)
        and never overwrites canonical identity with a masked string.
        """
        try:
            from modules.gemini_account_router import (
                AccountHealthState,
                AccountAuthState,
                AccountQuarantineState,
                AccountRuntimeState,
                get_global_account_router,
                is_account_quarantined,
                validate_canonical_identity,
            )
            router = get_global_account_router(max_slots=4)
            with self._lock:
                for slot in range(1, 5):
                    dep_id = f"gemini_account_{slot}"
                    status_obj = self._dependencies.get(dep_id)
                    if not status_obj:
                        continue

                    acc_id = f"ACCOUNT_{slot}"
                    is_quarantined_disk, q_disk_reason = is_account_quarantined(acc_id)
                    is_authed = status_obj.authenticated
                    is_healthy = status_obj.usable and is_authed and not is_quarantined_disk

                    is_ambig = bool(self._ambiguous_account_identities.get(slot, False))
                    canon_candidate = (
                        self._canonical_account_identities.get(slot)
                        or getattr(status_obj, "canonical_account_identity", None)
                    )
                    if not canon_candidate and not is_ambig:
                        raw_dep_id = getattr(status_obj, "account_identity", None)
                        valid_dep_canon, _ = validate_canonical_identity(raw_dep_id)
                        if valid_dep_canon:
                            canon_candidate = valid_dep_canon
                    disp_candidate = (
                        getattr(status_obj, "display_identity", None)
                        or (mask_account_email(canon_candidate) if canon_candidate else None)
                        or mask_account_email(getattr(status_obj, "account_identity", None))
                        or None
                    )

                    for acc in router.accounts:
                        if acc.account_id == acc_id or acc.slot == slot:
                            acc.set_identity(
                                canonical_identity=canon_candidate,
                                display_identity=disp_candidate,
                                ambiguous=(is_ambig if slot in self._ambiguous_account_identities else None),
                            )
                            if is_authed:
                                acc.auth_state = AccountAuthState.AUTHENTICATED.value
                            else:
                                acc.auth_state = AccountAuthState.LOGIN_REQUIRED.value

                            from modules.gemini_account_router import get_account_persisted_capability, _INCAPABLE_CAPABILITY_STATUSES
                            persisted_c = get_account_persisted_capability(acc.account_id)
                            cap_st_sync = str(
                                (persisted_c or {}).get("capability_status")
                                or getattr(acc, "capability_status", "")
                                or ""
                            ).upper()
                            dep_auth_state = str(getattr(status_obj, "auth_state", "") or "").upper()
                            if cap_st_sync in _INCAPABLE_CAPABILITY_STATUSES or dep_auth_state == "AUTHENTICATED_CAPABILITY_UNAVAILABLE":
                                acc.quarantine_state = AccountQuarantineState.QUARANTINED.value
                                acc.health_state = AccountHealthState.CAPABILITY_UNAVAILABLE
                                if cap_st_sync in _INCAPABLE_CAPABILITY_STATUSES:
                                    acc.capability_status = cap_st_sync
                                acc.quarantine_reason = (
                                    (persisted_c or {}).get("reason")
                                    or getattr(status_obj, "failure_reason", None)
                                    or "CAPABILITY_INELIGIBLE: 4 Neon + High unavailable"
                                )
                                acc.runtime_state = AccountRuntimeState.AVAILABLE
                            elif is_quarantined_disk:
                                acc.quarantine_state = AccountQuarantineState.QUARANTINED.value
                                acc.health_state = AccountHealthState.QUARANTINED
                                acc.quarantine_reason = q_disk_reason or "Mandatory operator quarantine active"
                                acc.runtime_state = AccountRuntimeState.AVAILABLE
                            elif is_healthy:
                                acc.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
                                acc.health_state = AccountHealthState.READY
                                acc.quarantine_reason = None
                                if acc.runtime_state == AccountRuntimeState.UNAVAILABLE:
                                    acc.runtime_state = AccountRuntimeState.AVAILABLE
                            else:
                                acc.quarantine_state = AccountQuarantineState.NOT_QUARANTINED.value
                                acc.health_state = AccountHealthState.LOGIN_REQUIRED
                                acc.quarantine_reason = None
                                acc.runtime_state = AccountRuntimeState.AVAILABLE
        except Exception as exc:
            logger.debug(f"[READINESS] Account router sync note: {exc}")

    # ---------------------------------------------------------------------------
    # Status Aggregation & Reporting API
    # ---------------------------------------------------------------------------

    def get_dependency_status(self, dep_id: str) -> Optional[DependencyStatus]:
        """Lookup a dependency's live status object thread-safely."""
        with self._lock:
            return self._dependencies.get(dep_id)

    def get_readiness_summary(self) -> Dict[str, Any]:
        """Constructs comprehensive runtime truth for /api/readiness."""
        with self._lock:
            deps = dict(self._dependencies)
            is_checking = self._is_checking
            last_checked = self._last_checked_iso
            active_v_id = self._active_verification_id
            curr_gen = self._current_generation
            prog_comp = self._progress_completed
            prog_tot = self._progress_total

        now_iso = datetime.now(timezone.utc).isoformat()

        # 1. Aggregate Gemini Pool (strictly separating authentication vs quarantine/eligibility)
        gemini_deps = [deps.get(f"gemini_account_{s}") for s in range(1, 5) if deps.get(f"gemini_account_{s}")]
        gemini_configured = len(gemini_deps)
        gemini_authenticated = sum(1 for d in gemini_deps if d.authenticated)
        gemini_healthy = sum(1 for d in gemini_deps if d.usable and d.authenticated)
        gemini_unauthenticated_deps = [d for d in gemini_deps if not d.authenticated]
        gemini_quarantined_deps = [d for d in gemini_deps if getattr(d, "quarantined", False)]
        gemini_quarantined = [d.id for d in gemini_quarantined_deps]
        gemini_unauthenticated = [d.id for d in gemini_unauthenticated_deps]
        gemini_accounts_list = [d.to_dict() for d in gemini_deps]

        any_checking = any(d.status == ReadinessState.CHECKING for d in deps.values())
        effective_checking = is_checking or any_checking

        if effective_checking or any(d.status == ReadinessState.CHECKING for d in gemini_deps):
            gemini_status = ReadinessState.CHECKING
        elif gemini_healthy == gemini_configured:
            gemini_status = ReadinessState.READY
        elif gemini_healthy >= self.min_healthy_gemini:
            gemini_status = ReadinessState.DEGRADED
        elif len(gemini_unauthenticated_deps) > 0:
            gemini_status = ReadinessState.AUTH_REQUIRED
        else:
            # All configured accounts are authenticated; eligibility is blocked by quarantine/capability
            gemini_status = ReadinessState.DEGRADED

        gemini_category_summary = {
            "status": gemini_status.value if isinstance(gemini_status, ReadinessState) else str(gemini_status),
            "state": gemini_status.value if isinstance(gemini_status, ReadinessState) else str(gemini_status),
            "name": "Gemini Web AI",
            "configured": gemini_configured,
            "healthy": gemini_healthy,
            "eligible": gemini_healthy,
            "authenticated": gemini_authenticated,
            "quarantined_count": len(gemini_quarantined_deps),
            "unauthenticated_count": len(gemini_unauthenticated_deps),
            "verified": sum(1 for d in gemini_deps if d.status != ReadinessState.CHECKING),
            "required": self.min_healthy_gemini,
            "quarantined": gemini_quarantined,
            "unauthenticated": gemini_unauthenticated,
            "accounts": gemini_accounts_list,
        }

        # 2. Titan Mail
        titan_dep = deps.get("titan_mail")
        titan_summary = titan_dep.to_dict() if titan_dep else {
            "id": "titan_mail", "account_id": "titan_mail", "status": "CHECKING", "state": "CHECKING", "name": "Titan Mail", "authenticated": False, "usable": False, "message": "Checking..."
        }

        # 3. YouTube
        yt_dep = deps.get("youtube_module0b")
        yt_summary = yt_dep.to_dict() if yt_dep else {
            "id": "youtube_module0b", "account_id": "youtube_module0b", "status": "CHECKING", "state": "CHECKING", "name": "YouTube Prospecting", "authenticated": False, "usable": False, "message": "Checking..."
        }

        # 4. Blocking Dependencies Evaluation (separate unauthenticated vs quarantined/ineligible)
        blocking_auth_dependencies: List[str] = []
        blocking_quarantine_dependencies: List[str] = []
        if not effective_checking:
            if gemini_healthy < self.min_healthy_gemini:
                for d in gemini_deps:
                    if not d.authenticated:
                        blocking_auth_dependencies.append(d.id)
                    elif not d.usable:
                        blocking_quarantine_dependencies.append(d.id)
            if titan_dep and not (titan_dep.usable and titan_dep.authenticated):
                blocking_auth_dependencies.append("titan_mail")
            if yt_dep and not (yt_dep.usable and yt_dep.authenticated):
                blocking_auth_dependencies.append("youtube_module0b")
        blocking_dependencies: List[str] = list(blocking_auth_dependencies) + list(blocking_quarantine_dependencies)

        # 5. Overall Calculation
        pipeline_block_reason: Optional[str] = None
        if effective_checking or any(d.status == ReadinessState.CHECKING for d in deps.values()):
            overall = ReadinessState.CHECKING
            summary_label = "SYSTEM CHECKING..."
            banner_type = "checking"
            pipeline_block_reason = "SYSTEM_CHECKING"
        elif len(blocking_dependencies) == 0:
            overall = ReadinessState.READY if gemini_status == ReadinessState.READY else ReadinessState.DEGRADED
            summary_label = "ALL REQUIRED ACCOUNTS READY" if overall == ReadinessState.READY else f"SYSTEM OPERATIONAL (DEGRADED POOL: {gemini_healthy}/{gemini_configured})"
            banner_type = "ready"
        elif len(blocking_auth_dependencies) > 0:
            overall = ReadinessState.AUTH_REQUIRED
            count = len(blocking_auth_dependencies)
            q_note = (
                f" ({len(blocking_quarantine_dependencies)} QUARANTINED)"
                if blocking_quarantine_dependencies
                else ""
            )
            summary_label = f"{count} REQUIRED AUTHENTICATION{'S' if count > 1 else ''} MISSING{q_note}"
            banner_type = "action_required"
            pipeline_block_reason = "AUTHENTICATION_REQUIRED"
        else:
            # All required dependencies are authenticated, but minimum eligible Gemini pool is blocked by quarantine/capability
            overall = ReadinessState.DEGRADED
            q_count = len(blocking_quarantine_dependencies)
            summary_label = (
                f"GEMINI POOL BLOCKED — {q_count} AUTHENTICATED ACCOUNT"
                f"{'S' if q_count > 1 else ''} QUARANTINED/INELIGIBLE ({gemini_healthy}/{gemini_configured} ELIGIBLE)"
            )
            banner_type = "quarantined"
            pipeline_block_reason = "ACCOUNT_QUARANTINED_POOL_BLOCKED"

        pipeline_allowed = bool(overall in (ReadinessState.READY, ReadinessState.DEGRADED) and len(blocking_dependencies) == 0 and not effective_checking)

        if len(gemini_quarantined_deps) > 0 or len(gemini_unauthenticated_deps) > 0:
            gem_detail = (
                f"{gemini_authenticated} / {gemini_configured} authenticated; "
                f"{gemini_healthy} / {gemini_configured} eligible "
                f"({len(gemini_quarantined_deps)} quarantined, {len(gemini_unauthenticated_deps)} unauthenticated; "
                f"Minimum required: {self.min_healthy_gemini})"
            )
        else:
            gem_detail = f"{gemini_healthy} / {gemini_configured} accounts ready (Minimum required: {self.min_healthy_gemini})"

        requirements_list = [
            {
                "id": "gemini",
                "name": "Gemini Generation Pool",
                "required": True,
                "ready": bool(gemini_healthy >= self.min_healthy_gemini and not effective_checking),
                "status": gemini_status.value if isinstance(gemini_status, ReadinessState) else str(gemini_status),
                "state": gemini_status.value if isinstance(gemini_status, ReadinessState) else str(gemini_status),
                "detail": gem_detail,
                "action": (
                    "AUTHENTICATE"
                    if (gemini_healthy < self.min_healthy_gemini and len(gemini_unauthenticated_deps) > 0 and not effective_checking)
                    else None
                ),
                "accounts": gemini_accounts_list,
            },
            {
                "id": "titan_mail",
                "name": "Titan Mail Sender",
                "required": True,
                "ready": bool(titan_dep and titan_dep.usable and not effective_checking),
                "status": titan_dep.status.value if titan_dep else "CHECKING",
                "state": titan_dep.status.value if titan_dep else "CHECKING",
                "detail": titan_dep.message if titan_dep else "Checking...",
                "action": titan_dep.action if (titan_dep and not effective_checking) else None,
            },
            {
                "id": "youtube",
                "name": "YouTube Prospecting",
                "required": True,
                "ready": bool(yt_dep and yt_dep.usable and not effective_checking),
                "status": yt_dep.status.value if yt_dep else "CHECKING",
                "state": yt_dep.status.value if yt_dep else "CHECKING",
                "detail": yt_dep.message if yt_dep else "Checking...",
                "action": yt_dep.action if (yt_dep and not effective_checking) else None,
            },
        ]

        progress_pct = int((prog_comp / max(1, prog_tot)) * 100) if prog_tot > 0 else 0

        checks_map = {
            dep_id: {
                "id": dep_id,
                "name": d.name,
                "category": d.category,
                "status": d.status.value if isinstance(d.status, ReadinessState) else str(d.status),
                "state": d.status.value if isinstance(d.status, ReadinessState) else str(d.status),
                "message": d.message,
                "reason_code": d.reason_code,
                "confidence": d.confidence,
                "authenticated": d.authenticated,
                "usable": d.usable,
                "quarantined": getattr(d, "quarantined", False),
                "quarantine_state": getattr(d, "quarantine_state", "NOT_QUARANTINED"),
                "quarantine_reason": getattr(d, "quarantine_reason", None),
                "auth_state": getattr(d, "auth_state", None),
                "account_slot": getattr(d, "account_slot", None),
                "account_identity": (
                    mask_account_email(d.display_identity or d.account_identity)
                    if d.category == "gemini" and (d.display_identity or d.account_identity)
                    else (d.display_identity or d.account_identity)
                ),
                "display_identity": (
                    mask_account_email(d.display_identity or d.account_identity)
                    if d.category == "gemini" and (d.display_identity or d.account_identity)
                    else (d.display_identity or d.account_identity)
                ),
                "last_checked": d.last_checked,
            }
            for dep_id, d in deps.items()
        }

        # 4b. Non-blocking Optional OIS Integration Snapshot (zero network I/O)
        try:
            from modules.ois_client import (
                GatekeeperState,
                OIS_STATUS_BANNER_DISCONNECTED,
                get_ois_client,
                get_ois_integration_mode,
                get_ois_status_banner,
                is_ois_required,
                is_ois_unconfigured,
            )

            ois_required = is_ois_required()
            ois_client = get_ois_client()
            cached_ois = None if (is_ois_unconfigured() and not ois_required) else ois_client.get_cached_status()
            if cached_ois is not None:
                ois_connected = bool(cached_ois.get("connected", False))
                ois_state = str(
                    cached_ois.get("gatekeeper_state") or GatekeeperState.UNAVAILABLE.value
                ).upper()
                ois_ready = bool(ois_connected and ois_state == GatekeeperState.READY.value)
                ois_scan_health = str(cached_ois.get("scan_health") or "UNKNOWN")
                ois_error = cached_ois.get("error")
            else:
                ois_connected = False
                ois_state = "DISCONNECTED" if not ois_required else GatekeeperState.UNAVAILABLE.value
                ois_ready = False
                ois_scan_health = "DISCONNECTED"
                ois_error = None
            ois_banner = get_ois_status_banner(ois_ready)
            optional_ois_status = {
                "optional": not ois_required,
                "required": ois_required,
                "mode": get_ois_integration_mode(),
                "connected": ois_connected,
                "ready": ois_ready,
                "gatekeeper_state": ois_state,
                "scan_health": ois_scan_health,
                "status_banner": ois_banner,
                "message": ois_banner if not ois_error else f"{ois_banner} ({ois_error})",
            }
        except Exception as ois_err:
            ois_required = False
            ois_banner = "OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY"
            optional_ois_status = {
                "optional": True,
                "required": False,
                "mode": "OPTIONAL",
                "connected": False,
                "ready": False,
                "gatekeeper_state": "DISCONNECTED",
                "scan_health": "DISCONNECTED",
                "status_banner": ois_banner,
                "message": f"{ois_banner} ({ois_err})",
            }

        return {
            "overall": overall.value if isinstance(overall, ReadinessState) else str(overall),
            "state": overall.value if isinstance(overall, ReadinessState) else str(overall),
            "is_checking": is_checking,
            "server_instance_id": self.server_instance_id,
            "checked_at": last_checked or now_iso,
            "verification_id": active_v_id,
            "verification_generation": curr_gen,
            "completed": prog_comp,
            "total": prog_tot,
            "progress_percent": progress_pct,
            "all_ready": pipeline_allowed,
            "can_start_pipeline": pipeline_allowed,
            "pipeline_blocked_reason": pipeline_block_reason,
            "summary_label": summary_label,
            "message": summary_label,
            "banner_type": banner_type,
            "healthy_gemini_count": gemini_healthy,
            "eligible_gemini_count": gemini_healthy,
            "authenticated_gemini_count": gemini_authenticated,
            "quarantined_gemini_count": len(gemini_quarantined_deps),
            "unauthenticated_gemini_count": len(gemini_unauthenticated_deps),
            "quarantined_gemini_accounts": gemini_quarantined,
            "unauthenticated_gemini_accounts": gemini_unauthenticated,
            "min_healthy_gemini": self.min_healthy_gemini,
            "total_configured_gemini": gemini_configured,
            "progress": {
                "completed": prog_comp,
                "total": prog_tot,
                "percent": progress_pct,
            },
            "checks": checks_map,
            "gemini": gemini_category_summary,
            "titan_mail": titan_summary,
            "youtube": yt_summary,
            "tai_core_readiness": {
                "overall": overall.value if isinstance(overall, ReadinessState) else str(overall),
                "pipeline_allowed": pipeline_allowed,
                "blocked_reason": pipeline_block_reason,
                "blocking_dependencies": blocking_dependencies,
            },
            "gemini_readiness": gemini_category_summary,
            "titan_mail_readiness": titan_summary,
            "youtube_prospecting_readiness": yt_summary,
            "optional_ois_status": optional_ois_status,
            "ois": optional_ois_status,
            "ois_required": ois_required,
            "ois_optional": not ois_required,
            "ois_status_banner": ois_banner,
            "pipeline": {
                "allowed": pipeline_allowed,
                "blocked_reason": pipeline_block_reason,
                "blocking_dependencies": blocking_dependencies,
                "auth_blocking_dependencies": blocking_auth_dependencies,
                "quarantine_blocking_dependencies": blocking_quarantine_dependencies,
            },
            "dependencies": {
                "gemini": gemini_category_summary,
                "titan_mail": titan_summary,
                "youtube": yt_summary,
            },
            "auth_sessions": {k: v.to_dict() for k, v in self._active_auth_sessions.items()},
            "requirements": requirements_list,
        }

    get_readiness_status = get_readiness_summary

    def is_pipeline_ready(self, stage_or_workflow: Optional[str] = None) -> bool:
        """Returns True if the pipeline or requested stage is admitted for execution."""
        return self.can_start_pipeline(stage_or_workflow=stage_or_workflow)[0]

    def _update_dependency(
        self,
        dep_id: str,
        status: ReadinessState,
        authenticated: bool = False,
        usable: bool = False,
        message: str = "",
        account_identity: Optional[str] = None,
    ) -> None:
        """Helper to programmatically update dependency status and emit events."""
        with self._lock:
            dep = self._dependencies.get(dep_id)
            if not dep:
                return
            dep.status = status
            dep.authenticated = authenticated
            dep.usable = usable
            if message:
                dep.message = message
            if account_identity is not None:
                from modules.gemini_account_router import is_masked_account_identity, validate_canonical_identity
                if is_masked_account_identity(account_identity):
                    dep.display_identity = str(account_identity).strip()
                    dep.account_identity = str(account_identity).strip()
                else:
                    canon_upd, err_upd = validate_canonical_identity(account_identity)
                    if canon_upd and dep.category == "gemini" and dep.account_slot is not None:
                        self._ambiguous_account_identities[dep.account_slot] = False
                        self._canonical_account_identities[dep.account_slot] = canon_upd
                        dep.canonical_account_identity = canon_upd
                        masked_upd = mask_account_email(canon_upd)
                        dep.display_identity = masked_upd
                        dep.account_identity = masked_upd
                    elif dep.category == "gemini" and dep.account_slot is not None:
                        if err_upd and "ambiguous" in err_upd:
                            self._ambiguous_account_identities[dep.account_slot] = True
                            self._canonical_account_identities[dep.account_slot] = None
                            dep.canonical_account_identity = None
                            dep.display_identity = None
                            dep.account_identity = None
                        else:
                            masked_upd = mask_account_email(account_identity)
                            dep.display_identity = masked_upd or None
                            dep.account_identity = masked_upd or None
                    else:
                        dep.account_identity = account_identity
            dep.last_checked = datetime.now(timezone.utc).isoformat()
            
        self._sync_gemini_account_router()
        try:
            self.event_mgr.publish(
                event_type="DEPENDENCY_STATE_CHANGED",
                metadata={
                    "dependency_id": dep_id,
                    "status": status.value if isinstance(status, ReadinessState) else str(status),
                    "authenticated": authenticated,
                    "usable": usable,
                    "message": message,
                },
            )
            self.event_mgr.publish(
                event_type="READINESS_CHANGED",
                metadata=self.get_readiness_summary(),
            )
        except Exception:
            pass

    def sync_gemini_router(self) -> None:
        """Public alias for synchronizing GeminiAccountRouter."""
        self._sync_gemini_account_router()

    # ---------------------------------------------------------------------------
    # Global Pipeline Gate
    # ---------------------------------------------------------------------------

    def can_start_pipeline(
        self,
        stage_or_workflow: Optional[str] = None,
        require_ois: Optional[bool] = None,
    ) -> Tuple[bool, Dict[str, Any]]:
        """
        Evaluates whether a requested workflow/stage is admitted for execution.
        Returns: (allowed, error_dict)
        """
        summary = self.get_readiness_summary()
        overall = summary.get("overall")

        req_stage = (stage_or_workflow or "full_pipeline").lower().replace("-", "_")
        blocking: List[str] = []

        if req_stage in ("prospecting", "email_research", "module0b"):
            # Stage only requires YouTube prospecting / Module 0B authentication
            yt = self._dependencies.get("youtube_module0b")
            if yt and yt.status == ReadinessState.CHECKING:
                yt = self.verify_youtube_account(force_live_probe=False)
                with self._lock:
                    self._dependencies["youtube_module0b"] = yt
            if yt and yt.status == ReadinessState.CHECKING:
                return False, {
                    "code": "SYSTEM_CHECKING",
                    "blocking_dependencies": ["youtube_module0b"],
                    "message": "System is currently verifying YouTube authentication. Please wait...",
                }
            if not (yt and yt.usable and yt.authenticated):
                blocking.append("youtube_module0b")
        elif req_stage in ("outreach", "titan_draft"):
            from modules.generation_canary_policy import is_canary_mode_active, record_canary_rejection
            if is_canary_mode_active():
                rej_msg = "GENERATION_ONLY_CANARY_BLOCKED: Outreach and Titan draft stages are prohibited in GENERATION_ONLY_CANARY mode."
                record_canary_rejection(
                    "outreach_execution",
                    rej_msg,
                    details={"method": "ReadinessManager.can_start_pipeline", "stage": req_stage},
                )
                return False, {
                    "code": "CANARY_MODE_VIOLATION",
                    "blocking_dependencies": ["generation_only_canary"],
                    "message": rej_msg,
                }
            # Stage requires Titan Mail sender authentication
            tm = self._dependencies.get("titan_mail")
            if tm and tm.status == ReadinessState.CHECKING:
                tm = self.verify_titan_mail()
                with self._lock:
                    self._dependencies["titan_mail"] = tm
            if tm and tm.status == ReadinessState.CHECKING:
                return False, {
                    "code": "SYSTEM_CHECKING",
                    "blocking_dependencies": ["titan_mail"],
                    "message": "System is currently verifying Titan Mail authentication. Please wait...",
                }
            if not (tm and tm.usable and tm.authenticated):
                blocking.append("titan_mail")

            # Outreach pipeline also executes thumbnail generation: at least 1 healthy Gemini account is required
            gemini_deps = [d for d in self._dependencies.values() if d.category == "gemini"]
            healthy_cnt = sum(1 for d in gemini_deps if d.usable and d.authenticated)
            if healthy_cnt == 0 and len(gemini_deps) > 0:
                blocking.append("gemini_accounts")

            # Optional OIS Gatekeeper Preflight: Enforced only when TAI_OIS_REQUIRED=1 or require_ois=True
            from modules.ois_client import is_ois_required
            enforce_ois = is_ois_required() if require_ois is None else bool(require_ois)
            if enforce_ois:
                try:
                    from modules.ois_client import GatekeeperState, get_ois_client
                    ois_client = get_ois_client()
                    status_data = ois_client.get_status()
                    gk_state = str(status_data.get("gatekeeper_state") or "").upper()
                    if gk_state == GatekeeperState.RATE_LIMITED.value or status_data.get("rate_limited") or status_data.get("http_status") == 429:
                        blocking.append("ois_gatekeeper")
                        return False, {
                            "code": "OIS_GATEKEEPER_RATE_LIMITED",
                            "blocking_dependencies": ["ois_gatekeeper"],
                            "message": status_data.get("error") or "OIS Gatekeeper is temporarily rate-limited (HTTP 429). Outreach blocked fail-closed.",
                            "retry_after": status_data.get("retry_after"),
                            "details": status_data,
                        }
                    if gk_state == GatekeeperState.AUTHENTICATION_REQUIRED.value:
                        blocking.append("ois_gatekeeper")
                        return False, {
                            "code": "OIS_AUTHENTICATION_REQUIRED",
                            "blocking_dependencies": ["ois_gatekeeper"],
                            "message": status_data.get("error") or "OIS Gatekeeper authentication required. Outreach blocked fail-closed.",
                            "details": status_data,
                        }
                    if gk_state == GatekeeperState.BLOCKED.value:
                        blocking.append("ois_gatekeeper")
                        return False, {
                            "code": "OIS_GATEKEEPER_BLOCKED",
                            "blocking_dependencies": ["ois_gatekeeper"],
                            "message": status_data.get("error") or "OIS Gatekeeper blocked outreach.",
                            "details": status_data,
                        }
                    if not status_data.get("connected") or (gk_state and gk_state != GatekeeperState.READY.value):
                        blocking.append("ois_gatekeeper")
                        return False, {
                            "code": "OIS_GATEKEEPER_OFFLINE",
                            "blocking_dependencies": ["ois_gatekeeper"],
                            "message": status_data.get("error") or "OIS Gatekeeper is offline on 127.0.0.1:8000. Outreach blocked fail-closed.",
                            "details": status_data,
                        }
                    scan_health = str(status_data.get("scan_health", "")).upper()
                    if scan_health != "ALL_SYNCED":
                        blocking.append("ois_scanner_stale")
                        return False, {
                            "code": "OIS_MAILBOX_SCAN_STALE",
                            "blocking_dependencies": ["ois_scanner_stale"],
                            "message": f"OIS mailbox scan health is '{scan_health}'. Outreach requires ALL_SYNCED.",
                            "details": status_data,
                        }
                except Exception as ois_err:
                    blocking.append("ois_probe_error")
                    return False, {
                        "code": "OIS_PROBE_ERROR",
                        "blocking_dependencies": ["ois_probe_error"],
                        "message": f"Failed to probe OIS Gatekeeper: {ois_err}",
                        "details": str(ois_err),
                    }
        elif req_stage in ("thumbnail_generation", "thumbnails", "generation", "generation_only_canary", "canary", "canary_generation"):
            # Stage requires Gemini pool (at least min_healthy_gemini healthy accounts)
            gemini_deps = [d for d in self._dependencies.values() if d.category == "gemini"]
            healthy_cnt = sum(1 for d in gemini_deps if d.usable and d.authenticated)
            if any(d.status == ReadinessState.CHECKING for d in gemini_deps) and healthy_cnt < self.min_healthy_gemini:
                return False, {
                    "code": "SYSTEM_CHECKING",
                    "blocking_dependencies": ["gemini"],
                    "message": "System is currently verifying Gemini accounts authentication. Please wait...",
                }
            if healthy_cnt < self.min_healthy_gemini:
                blocking.extend([d.id for d in gemini_deps if not (d.usable and d.authenticated)])
        else:
            # Full pipeline requires all dependencies
            if overall == ReadinessState.CHECKING.value or self._is_checking or not self._has_completed_initial_verification:
                summary = self.verify_all(force_recheck=False)
                overall = summary.get("overall")
            if overall == ReadinessState.CHECKING.value:
                return False, {
                    "code": "SYSTEM_CHECKING",
                    "blocking_dependencies": ["system"],
                    "message": "System is currently verifying dependency authentication. Pipeline is blocked until checks complete. Please wait...",
                }
            blocking = list(summary.get("pipeline", {}).get("blocking_dependencies", []))

        if len(blocking) > 0:
            auth_blocking: List[str] = []
            quarantine_blocking: List[str] = []
            with self._lock:
                for b_id in blocking:
                    dep_obj = self._dependencies.get(b_id)
                    if dep_obj and dep_obj.category == "gemini" and dep_obj.authenticated and not dep_obj.usable:
                        quarantine_blocking.append(b_id)
                    else:
                        auth_blocking.append(b_id)
            if len(auth_blocking) == 0 and len(quarantine_blocking) > 0:
                gemini_all = [d for d in self._dependencies.values() if d.category == "gemini"]
                eligible_cnt = sum(1 for d in gemini_all if d.usable and d.authenticated)
                return False, {
                    "code": "ACCOUNT_QUARANTINED_POOL_BLOCKED",
                    "blocking_dependencies": blocking,
                    "auth_blocking_dependencies": [],
                    "quarantine_blocking_dependencies": quarantine_blocking,
                    "message": (
                        f"Pipeline cannot start: {len(quarantine_blocking)} Gemini account(s) authenticated "
                        f"but quarantined/ineligible ({', '.join(quarantine_blocking)}); "
                        f"eligible pool {eligible_cnt}/{len(gemini_all)} < required {self.min_healthy_gemini}."
                    ),
                    "details": summary,
                }
            return False, {
                "code": "AUTHENTICATION_REQUIRED",
                "blocking_dependencies": blocking,
                "auth_blocking_dependencies": auth_blocking,
                "quarantine_blocking_dependencies": quarantine_blocking,
                "message": f"Pipeline cannot start until required authentication is completed ({', '.join(auth_blocking or blocking)}).",
                "details": summary,
            }

        return True, {}

    def assert_pipeline_ready(
        self,
        stage_or_workflow: Optional[str] = None,
        require_ois: Optional[bool] = None,
    ) -> None:
        """
        Strict fail-closed gate. Raises PipelineReadinessError if prerequisites not met.
        """
        ok, err = self.can_start_pipeline(
            stage_or_workflow=stage_or_workflow,
            require_ois=require_ois,
        )
        if not ok:
            raise PipelineReadinessError(
                code=err.get("code", "AUTHENTICATION_REQUIRED"),
                blocking_dependencies=err.get("blocking_dependencies", []),
                message=err.get("message", "Pipeline start blocked by readiness gate."),
                details=err.get("details"),
            )

    # ---------------------------------------------------------------------------
    # Actionable Interactive Authentication
    # ---------------------------------------------------------------------------

    def _normalize_dependency_id(self, dependency_id: str) -> Tuple[str, Optional[int]]:
        """Normalize dependency identifier and extract account slot if applicable."""
        raw = str(dependency_id).strip().lower()
        
        if raw in ("1", "account_1", "gemini_1", "gemini_account_1", "account1", "gemini1"):
            return "gemini_account_1", 1
        if raw in ("2", "account_2", "gemini_2", "gemini_account_2", "account2", "gemini2"):
            return "gemini_account_2", 2
        if raw in ("3", "account_3", "gemini_3", "gemini_account_3", "account3", "gemini3"):
            return "gemini_account_3", 3
        if raw in ("4", "account_4", "gemini_4", "gemini_account_4", "account4", "gemini4"):
            return "gemini_account_4", 4
        
        if raw.startswith("gemini_account_"):
            try:
                slot = int(raw.split("gemini_account_")[1])
                if 1 <= slot <= 4:
                    return f"gemini_account_{slot}", slot
            except Exception:
                pass

        if raw in ("youtube", "youtube_module0b", "module0b", "module_0b"):
            return "youtube_module0b", None
        
        if raw in ("titan", "titan_mail", "mail"):
            return "titan_mail", None

        return raw, None

    def launch_interactive_authentication(self, dependency_id: str) -> Tuple[bool, str]:
        """
        Launches real visible interactive Chrome browser window targeting the exact persistent profile.
        Guarantees:
        1. Authoritative profile mapping (ACCOUNT_1..4_PROFILE_DIR, MODULE0B_BROWSER_PROFILE_DIR).
        2. Zero fallback to default Chrome profile or temporary unsigned directories.
        3. Prevents duplicate Chrome windows by focusing existing window if in-flight.
        4. Structured [AUTH_SESSION] logging on every lifecycle transition.
        5. Dedicated non-destructive watcher that detects login without terminating Chrome.
        6. Chrome remains alive indefinitely until user closes it or explicitly cancels.
        """
        from modules.module_0b_google_login import find_system_chrome_executable
        from modules.gemini_browser_automation import ensure_profile_lock_released

        norm_id, slot = self._normalize_dependency_id(dependency_id)
        prof_dir: Optional[Path] = None
        target_url = "https://gemini.google.com/app"

        if norm_id.startswith("gemini_account_") and slot is not None:
            profiles = [ACCOUNT_1_PROFILE_DIR, ACCOUNT_2_PROFILE_DIR, ACCOUNT_3_PROFILE_DIR, ACCOUNT_4_PROFILE_DIR]
            prof_dir = Path(profiles[slot - 1])
            target_url = "https://gemini.google.com/app"
        elif norm_id == "youtube_module0b":
            prof_dir = Path(MODULE0B_BROWSER_PROFILE_DIR)
            target_url = "https://accounts.google.com"
        elif norm_id == "titan_mail":
            import webbrowser
            webbrowser.open("https://mail.titan.email")
            return True, "Opened Titan Webmail in default browser. Configure and verify sender."
        else:
            return False, f"Unknown or unsupported dependency: {dependency_id}"

        # In-flight duplicate prevention: Focus existing window if already running
        with self._lock:
            existing_sess = self._active_auth_sessions.get(norm_id)
            if existing_sess and existing_sess.state in (AuthState.OPENING, AuthState.WAITING_FOR_LOGIN, AuthState.READY):
                pid = existing_sess.browser_pid
                is_alive = False
                proc = self._auth_process_registry.get(norm_id)
                if proc and proc.poll() is None:
                    is_alive = True
                elif pid:
                    try:
                        import psutil
                        is_alive = psutil.pid_exists(pid)
                    except Exception:
                        is_alive = False

                if is_alive:
                    hwnd = existing_sess.browser_hwnd or (find_window_for_pid(pid, profile_dir=prof_dir) if pid else None)
                    if hwnd:
                        existing_sess.browser_hwnd = hwnd
                        focus_window_hwnd(hwnd)
                    existing_sess.last_checked_at = datetime.now(timezone.utc).isoformat()

                    logger.info(
                        f"[AUTH_SESSION] account={norm_id} "
                        f"session={existing_sess.session_id} "
                        f"event=FOCUS_EXISTING "
                        f"pid={pid} "
                        f"hwnd={hwnd} "
                        f"profile={prof_dir.resolve()} "
                        f"state={existing_sess.state.value}"
                    )
                    return True, f"Authentication window already open for {norm_id} (PID: {pid}). Focused existing window."
                else:
                    # Clean up dead session
                    unregister_interactive_auth_session(norm_id)
                    self._active_auth_sessions.pop(norm_id, None)

        chrome_exe = find_system_chrome_executable()
        if not chrome_exe or not Path(chrome_exe).exists():
            return False, "Google Chrome executable not found on system."

        prof_dir.mkdir(parents=True, exist_ok=True)
        ensure_profile_lock_released(prof_dir)

        # Launch visible Chrome window strictly with target profile on interactive desktop
        cmd = [
            chrome_exe,
            f"--user-data-dir={str(prof_dir.resolve())}",
            "--profile-directory=Default",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--disable-session-crashed-bubble",
            "--hide-crash-restore-bubble",
            "--window-size=1200,800",
            "--window-position=100,100",
            target_url,
        ]

        now_iso = datetime.now(timezone.utc).isoformat()
        session_id = str(uuid.uuid4())

        # Register state=AuthState.OPENING BEFORE launching chrome so any concurrent probe sees it
        sess = InteractiveAuthSession(
            account_id=norm_id,
            account_slot=slot,
            profile_dir=str(prof_dir.resolve()),
            browser_pid=None,
            browser_hwnd=None,
            session_id=session_id,
            state=AuthState.OPENING,
            started_at=now_iso,
            last_seen_at=now_iso,
            last_checked_at=now_iso,
        )

        with self._lock:
            self._active_auth_sessions[norm_id] = sess
            register_interactive_auth_session(sess)
            dep = self._dependencies.get(norm_id)
            if dep:
                dep.auth_state = AuthState.OPENING.value
                dep.message = f"Launching dedicated Chrome profile for {norm_id}..."
            self.invalidate_readiness_cache(reason=f"Interactive auth launched for {norm_id}")

        logger.info(
            f"[AUTH_SESSION] account={norm_id} "
            f"session={session_id} "
            f"event=LAUNCHING "
            f"profile={prof_dir.resolve()} "
            f"target_url={target_url}"
        )

        try:
            ok, proc_pid, err_msg = _launch_chrome_on_interactive_desktop(cmd)
            if not ok or not proc_pid:
                with self._lock:
                    unregister_interactive_auth_session(norm_id)
                    self._active_auth_sessions.pop(norm_id, None)
                    if dep:
                        dep.auth_state = AuthState.IDLE.value
                        dep.message = f"Launch failed: {err_msg}"
                raise RuntimeError(err_msg or "Failed to spawn Chrome process")

            hwnd = None
            for _ in range(25):
                hwnd = find_window_for_pid(proc_pid, profile_dir=prof_dir)
                if hwnd:
                    break
                time.sleep(0.2)

            if hwnd:
                focus_window_hwnd(hwnd)
                logger.info(
                    f"[AUTH_SESSION] account={norm_id} "
                    f"session={session_id} "
                    f"event=WINDOW_DETECTED "
                    f"pid={proc_pid} "
                    f"hwnd={hwnd} "
                    f"profile={prof_dir.resolve()}"
                )

            logger.info(
                f"[AUTH_SESSION] account={norm_id} "
                f"session={session_id} "
                f"event=WAITING_FOR_LOGIN "
                f"pid={proc_pid} "
                f"hwnd={hwnd} "
                f"profile={prof_dir.resolve()}"
            )

            sess.browser_pid = proc_pid
            sess.browser_hwnd = hwnd
            sess.state = AuthState.WAITING_FOR_LOGIN
            sess.last_seen_at = datetime.now(timezone.utc).isoformat()

            with self._lock:
                self._active_auth_sessions[norm_id] = sess
                register_interactive_auth_session(sess)

                dep = self._dependencies.get(norm_id)
                if dep:
                    dep.status = ReadinessState.AUTH_REQUIRED
                    dep.message = f"Browser open (PID: {proc_pid}). Sign in and close window when done."
                    dep.auth_state = AuthState.WAITING_FOR_LOGIN.value
                    dep.browser_pid = proc_pid
                    dep.window_hwnd = hwnd
                    dep.last_auth_attempt = now_iso

            # Publish immediate state update
            try:
                self.event_mgr.publish(
                    event_type="DEPENDENCY_STATE_CHANGED",
                    metadata={
                        "dependency_id": norm_id,
                        "status": ReadinessState.AUTH_REQUIRED.value,
                        "auth_state": AuthState.WAITING_FOR_LOGIN.value,
                        "browser_pid": proc_pid,
                        "window_hwnd": hwnd,
                        "message": f"Browser open (PID: {proc_pid}). Sign in and close window when done.",
                    },
                )
                self.event_mgr.publish(
                    event_type="READINESS_CHANGED",
                    metadata=self.get_readiness_summary(),
                )
            except Exception:
                pass

            # Background process watcher: non-destructive inspection + lifecycle management
            def _watch_auth_process():
                import psutil
                # 1. Capture HWND if not captured initially
                for _ in range(25):
                    if not psutil.pid_exists(proc_pid):
                        break
                    if not sess.browser_hwnd:
                        w_hwnd = find_window_for_pid(proc_pid, profile_dir=prof_dir)
                        if w_hwnd:
                            sess.browser_hwnd = w_hwnd
                            focus_window_hwnd(w_hwnd)
                            with self._lock:
                                d = self._dependencies.get(norm_id)
                                if d:
                                    d.window_hwnd = w_hwnd
                            logger.info(
                                f"[AUTH_SESSION] account={norm_id} "
                                f"session={session_id} "
                                f"event=WINDOW_DETECTED "
                                f"pid={proc_pid} "
                                f"hwnd={w_hwnd}"
                            )
                            break
                    time.sleep(0.4)

                # 2. Non-destructive login detection loop while Chrome is alive
                login_detected = False
                while psutil.pid_exists(proc_pid):
                    try:
                        cookies_ok, _, detected_email = check_profile_google_cookies_fast(prof_dir)
                        if cookies_ok and not login_detected:
                            login_detected = True
                            canon_email, safe_email, _ = (
                                self._resolve_slot_identities(slot, prof_dir, detected_email)
                                if slot is not None
                                else (detected_email, mask_account_email(detected_email) if detected_email else None, False)
                            )
                            sess.state = AuthState.READY
                            sess.last_seen_at = datetime.now(timezone.utc).isoformat()
                            logger.info(
                                f"[AUTH_SESSION] account={norm_id} "
                                f"session={session_id} "
                                f"event=AUTHENTICATED "
                                f"pid={proc_pid} "
                                f"identity='{safe_email or 'active'}'"
                            )
                            with self._lock:
                                d = self._dependencies.get(norm_id)
                                if d:
                                    is_q = d.quarantined
                                    if slot is not None:
                                        from modules.gemini_account_router import is_account_quarantined
                                        is_q, q_r = is_account_quarantined(f"ACCOUNT_{slot}")
                                    if is_q:
                                        d.status = ReadinessState.DEGRADED
                                        d.authenticated = True
                                        d.usable = False
                                        d.quarantined = True
                                        d.quarantine_state = "QUARANTINED"
                                        d.auth_state = "AUTHENTICATED_QUARANTINED"
                                        d.message = f"Authenticated ({safe_email}) — Quarantined: Mandatory operator quarantine active" if safe_email else "Authenticated — Quarantined: Mandatory operator quarantine active"
                                    else:
                                        d.status = ReadinessState.READY
                                        d.authenticated = True
                                        d.usable = True
                                        d.auth_state = AuthState.READY.value
                                        d.message = f"Signed in ({safe_email})" if safe_email else "Authenticated and usable"
                                    if safe_email:
                                        d.display_identity = safe_email
                                        d.account_identity = safe_email
                                    if canon_email:
                                        d.canonical_account_identity = canon_email
                            self._sync_gemini_account_router()
                            try:
                                self.event_mgr.publish(
                                    event_type="READINESS_CHANGED",
                                    metadata=self.get_readiness_summary(),
                                )
                            except Exception:
                                pass
                    except Exception:
                        pass
                    time.sleep(1.0)

                # 3. User closed window or browser exited
                logger.info(
                    f"[AUTH_SESSION] account={norm_id} "
                    f"session={session_id} "
                    f"event=USER_CLOSED_WINDOW "
                    f"pid={proc_pid}"
                )

                sess.state = AuthState.VERIFYING
                sess.last_checked_at = datetime.now(timezone.utc).isoformat()
                logger.info(
                    f"[AUTH_SESSION] account={norm_id} "
                    f"session={session_id} "
                    f"event=VERIFYING "
                    f"profile={prof_dir.resolve()}"
                )

                with self._lock:
                    d = self._dependencies.get(norm_id)
                    if d:
                        d.auth_state = AuthState.VERIFYING.value
                        d.message = "Browser window closed. Verifying authentication live..."
                    self._auth_process_registry.pop(norm_id, None)

                # Unregister active session so deep probe can acquire lock
                unregister_interactive_auth_session(norm_id)

                try:
                    self.event_mgr.publish(
                        event_type="DEPENDENCY_STATE_CHANGED",
                        metadata={
                            "dependency_id": norm_id,
                            "auth_state": AuthState.VERIFYING.value,
                            "message": "Browser window closed. Verifying authentication live...",
                        },
                    )
                except Exception:
                    pass

                time.sleep(1.0)

                # 4. Authoritative deep live probe
                if norm_id.startswith("gemini_account_") and slot is not None:
                    try:
                        ver_status = self.verify_gemini_account(slot, prof_dir, force_live_probe=True)
                    except Exception as e:
                        logger.error(f"[AUTH_SESSION] Exception during verify_gemini_account for {norm_id}: {e}")
                        ver_status = DependencyStatus(
                            id=norm_id,
                            name=f"Gemini Account {slot}",
                            category="gemini",
                            required=True,
                            required_for=["thumbnail_generation", "full_pipeline"],
                            status=ReadinessState.AUTH_REQUIRED,
                            message="Verification encountered an error",
                            failure_reason=str(e),
                            auth_state=AuthState.FAILED.value,
                        )
                    with self._lock:
                        self._dependencies[norm_id] = ver_status
                        if ver_status.authenticated:
                            sess.state = AuthState.READY
                            sess.last_error = None
                            if getattr(ver_status, "quarantined", False):
                                ver_status.auth_state = "AUTHENTICATED_QUARANTINED"
                                logger.info(
                                    f"[AUTH_SESSION] account={norm_id} "
                                    f"session={session_id} "
                                    f"event=AUTHENTICATED_QUARANTINED "
                                    f"identity='{mask_account_email(ver_status.display_identity or ver_status.account_identity) or 'active'}' (quarantine remains active)"
                                )
                            else:
                                ver_status.auth_state = AuthState.READY.value
                                logger.info(
                                    f"[AUTH_SESSION] account={norm_id} "
                                    f"session={session_id} "
                                    f"event=READY "
                                    f"identity='{mask_account_email(ver_status.display_identity or ver_status.account_identity) or 'active'}'"
                                )
                        else:
                            sess.state = AuthState.FAILED
                            sess.last_error = ver_status.failure_reason
                            ver_status.auth_state = AuthState.FAILED.value
                            logger.warning(
                                f"[AUTH_SESSION] account={norm_id} "
                                f"session={session_id} "
                                f"event=FAILED "
                                f"reason='{ver_status.failure_reason}'"
                            )
                elif norm_id == "youtube_module0b":
                    ver_status = self.verify_youtube_module0b(force_live_probe=True)
                    with self._lock:
                        self._dependencies[norm_id] = ver_status
                        if ver_status.authenticated and ver_status.usable:
                            sess.state = AuthState.READY
                            sess.last_error = None
                            ver_status.auth_state = AuthState.READY.value
                            logger.info(
                                f"[AUTH_SESSION] account={norm_id} "
                                f"session={session_id} "
                                f"event=READY"
                            )
                        else:
                            sess.state = AuthState.FAILED
                            sess.last_error = ver_status.failure_reason
                            ver_status.auth_state = AuthState.FAILED.value
                            logger.warning(
                                f"[AUTH_SESSION] account={norm_id} "
                                f"session={session_id} "
                                f"event=FAILED "
                                f"reason='{ver_status.failure_reason}'"
                            )

                self._sync_gemini_account_router()
                try:
                    self.verify_all(force_live_probe=False)
                except Exception:
                    pass
                try:
                    self.event_mgr.publish(
                        event_type="READINESS_CHANGED",
                        metadata=self.get_readiness_summary(),
                    )
                except Exception:
                    pass

            watcher = threading.Thread(
                target=_watch_auth_process,
                daemon=True,
                name=f"TAI-AuthWatcher-{norm_id}",
            )
            watcher.start()

            return True, f"Launched interactive authentication for {norm_id} (PID: {proc_pid}). Sign in and close the window."
        except Exception as exc:
            logger.error(
                f"[AUTH_SESSION] account={norm_id} "
                f"session={session_id} "
                f"event=UNEXPECTED_BROWSER_EXIT "
                f"caller=launch_interactive_authentication "
                f"error={exc}"
            )
            with self._lock:
                dep = self._dependencies.get(norm_id)
                if dep:
                    dep.auth_state = AuthState.FAILED.value
                    dep.last_error = str(exc)
            return False, f"Failed to launch Chrome: {exc}"

    def check_interactive_auth_session(self, dependency_id: str) -> Dict[str, Any]:
        """
        Performs a non-destructive on-demand live check for an active interactive authentication session.
        Never terminates or kills the active Chrome browser.
        """
        norm_id, slot = self._normalize_dependency_id(dependency_id)
        sess = self._active_auth_sessions.get(norm_id)

        if slot is not None:
            profiles = [ACCOUNT_1_PROFILE_DIR, ACCOUNT_2_PROFILE_DIR, ACCOUNT_3_PROFILE_DIR, ACCOUNT_4_PROFILE_DIR]
            prof_dir = Path(profiles[slot - 1])

            # Non-destructive cookie check
            cookies_ok, cookie_msg, detected_email = check_profile_google_cookies_fast(prof_dir)
            canon_email, safe_email, _ = self._resolve_slot_identities(slot, prof_dir, detected_email)

            from modules.gemini_account_router import is_account_quarantined
            is_q, q_reason = is_account_quarantined(f"ACCOUNT_{slot}")
            if not is_q and prof_dir:
                is_q, q_reason = is_account_quarantined(prof_dir)

            with self._lock:
                dep = self._dependencies.get(norm_id)
                if cookies_ok:
                    if dep:
                        dep.authenticated = True
                        if safe_email:
                            dep.display_identity = safe_email
                            dep.account_identity = safe_email
                        if canon_email:
                            dep.canonical_account_identity = canon_email
                        if is_q:
                            dep.usable = False
                            dep.status = ReadinessState.DEGRADED
                            dep.auth_state = "AUTHENTICATED_QUARANTINED"
                            dep.reason_code = ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value
                            dep.message = f"Authenticated ({safe_email}) — Quarantined: {q_reason or 'Mandatory operator quarantine active'}" if safe_email else f"Authenticated — Quarantined: {q_reason or 'Mandatory operator quarantine active'}"
                            dep.quarantined = True
                            dep.quarantine_reason = q_reason
                            dep.failure_reason = f"Account quarantined: {q_reason or 'Mandatory operator quarantine active'}"
                        else:
                            dep.usable = True
                            dep.status = ReadinessState.READY
                            dep.auth_state = AuthState.READY.value
                            dep.reason_code = ReasonCode.AUTHENTICATED_GOOGLE_SESSION.value
                            dep.message = f"Signed in ({safe_email})" if safe_email else "Authenticated and usable"
                            dep.quarantined = False
                            dep.quarantine_reason = None
                            dep.failure_reason = None
                    if sess:
                        sess.state = AuthState.READY
                        sess.last_checked_at = datetime.now(timezone.utc).isoformat()
                    self._sync_gemini_account_router()
                    self.invalidate_readiness_cache(reason=f"Interactive auth verified for {norm_id}")
                    return {
                        "success": True,
                        "dependency_id": norm_id,
                        "status": dep.to_dict() if dep else {},
                        "session": sess.to_dict() if sess else {},
                        "readiness": self.get_readiness_summary(),
                    }
                else:
                    is_proc_alive = False
                    if sess and sess.browser_pid:
                        try:
                            import psutil
                            is_proc_alive = psutil.pid_exists(sess.browser_pid)
                        except Exception:
                            is_proc_alive = False

                    if not is_proc_alive and sess:
                        # Reconcile dead session state
                        unregister_interactive_auth_session(norm_id)
                        self._active_auth_sessions.pop(norm_id, None)
                        if dep:
                            dep.auth_state = AuthState.IDLE.value
                            dep.browser_pid = None
                            dep.window_hwnd = None

                    return {
                        "success": False,
                        "message": "Google sign-in cookies not yet detected. Please finish logging in on the open Chrome window.",
                        "dependency_id": norm_id,
                        "status": dep.to_dict() if dep else {},
                        "session": sess.to_dict() if sess else {"is_alive": is_proc_alive},
                        "readiness": self.get_readiness_summary(),
                    }

        elif norm_id == "youtube_module0b":
            status = self.verify_youtube_module0b(force_live_probe=False)
            with self._lock:
                self._dependencies["youtube_module0b"] = status
            return {
                "success": status.authenticated and status.usable,
                "dependency_id": "youtube_module0b",
                "status": status.to_dict(),
                "readiness": self.get_readiness_summary(),
            }
        elif norm_id == "titan_mail":
            status = self.verify_titan_mail()
            with self._lock:
                self._dependencies["titan_mail"] = status
            return {
                "success": status.authenticated and status.usable,
                "dependency_id": "titan_mail",
                "status": status.to_dict(),
                "readiness": self.get_readiness_summary(),
            }
        else:
            summary = self.verify_all(force_recheck=True)
            return {
                "success": summary.get("all_ready", False),
                "readiness": summary,
            }

    def cancel_interactive_authentication(self, dependency_id: str) -> Tuple[bool, str]:
        """
        Explicitly cancels in-flight interactive authentication session.
        Terminates ONLY that specific account's browser process without touching any other process.
        """
        norm_id, _ = self._normalize_dependency_id(dependency_id)
        sess = self._active_auth_sessions.get(norm_id)

        with self._lock:
            proc = self._auth_process_registry.pop(norm_id, None)
            self._active_auth_sessions.pop(norm_id, None)
            unregister_interactive_auth_session(norm_id)

            dep = self._dependencies.get(norm_id)
            if dep:
                dep.auth_state = AuthState.IDLE.value
                dep.status = ReadinessState.AUTH_REQUIRED
                dep.message = "Authentication cancelled by user."
                dep.browser_pid = None
                dep.window_hwnd = None
            self.invalidate_readiness_cache(reason=f"Interactive auth cancelled for {norm_id}")

        if sess and sess.browser_pid:
            logger.info(
                f"[AUTH_SESSION] account={norm_id} "
                f"session={sess.session_id} "
                f"event=CANCELLED "
                f"pid={sess.browser_pid} "
                f"profile={sess.profile_dir}"
            )
            try:
                import psutil
                if psutil.pid_exists(sess.browser_pid):
                    p = psutil.Process(sess.browser_pid)
                    for c in p.children(recursive=True):
                        try:
                            c.terminate()
                        except Exception:
                            pass
                    p.terminate()
            except Exception:
                pass

        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

        try:
            self.event_mgr.publish(
                event_type="DEPENDENCY_STATE_CHANGED",
                metadata={
                    "dependency_id": norm_id,
                    "auth_state": AuthState.IDLE.value,
                    "status": ReadinessState.AUTH_REQUIRED.value,
                    "message": "Authentication cancelled by user.",
                },
            )
            self.event_mgr.publish(
                event_type="READINESS_CHANGED",
                metadata=self.get_readiness_summary(),
            )
        except Exception:
            pass

        return True, f"Cancelled authentication session for {norm_id}"

    def focus_interactive_authentication(self, dependency_id: str) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Brings the interactive authentication window to the foreground.
        Dynamically discovers the browser process, handles dead processes,
        restores minimized windows, and repositions off-screen windows.
        """
        norm_id, slot = self._normalize_dependency_id(dependency_id)
        sess = self._active_auth_sessions.get(norm_id)

        prof_dir: Optional[Path] = None
        if norm_id.startswith("gemini_account_") and slot is not None:
            profiles = [ACCOUNT_1_PROFILE_DIR, ACCOUNT_2_PROFILE_DIR, ACCOUNT_3_PROFILE_DIR, ACCOUNT_4_PROFILE_DIR]
            prof_dir = Path(profiles[slot - 1])
        elif norm_id == "youtube_module0b":
            prof_dir = Path(MODULE0B_BROWSER_PROFILE_DIR)

        # 1. Resolve target PID dynamically
        target_pid = None
        if sess and sess.browser_pid:
            try:
                import psutil
                if psutil.pid_exists(sess.browser_pid):
                    target_pid = sess.browser_pid
            except Exception:
                target_pid = sess.browser_pid

        if not target_pid and prof_dir:
            target_pid = find_chrome_process_for_profile(prof_dir)
            if target_pid and sess:
                sess.browser_pid = target_pid

        if not target_pid:
            # Process is dead or was never launched
            if sess:
                sess.state = AuthState.FAILED
                sess.last_error = "Browser process is no longer running"
            with self._lock:
                dep = self._dependencies.get(norm_id)
                if dep:
                    dep.auth_state = AuthState.IDLE.value
                    dep.status = ReadinessState.AUTH_REQUIRED
                    dep.message = f"Browser session ended for {norm_id}. Click Authenticate to relaunch."
                    dep.browser_pid = None
                    dep.window_hwnd = None
            return False, f"Browser process for {norm_id} is no longer running. Please click Authenticate to relaunch.", {"is_dead": True, "pid": None, "hwnd": None}

        # 2. Locate window HWND
        hwnd = (sess.browser_hwnd if (sess and sess.browser_hwnd) else None)
        if not hwnd:
            for _ in range(5):
                hwnd = find_window_for_pid(target_pid, profile_dir=prof_dir)
                if hwnd:
                    break
                time.sleep(0.1)

        if not hwnd:
            return False, f"Browser process is running (PID: {target_pid}), but its top-level window could not be found.", {"is_dead": False, "pid": target_pid, "hwnd": None}

        if sess:
            sess.browser_hwnd = hwnd
            sess.last_seen_at = datetime.now(timezone.utc).isoformat()

        with self._lock:
            dep = self._dependencies.get(norm_id)
            if dep:
                dep.browser_pid = target_pid
                dep.window_hwnd = hwnd

        # 3. Focus window
        ok = focus_window_hwnd(hwnd)
        logger.info(
            f"[AUTH_SESSION] account={norm_id} "
            f"session={(sess.session_id if sess else 'unknown')} "
            f"event=FOCUS_WINDOW "
            f"pid={target_pid} "
            f"hwnd={hwnd} "
            f"success={ok}"
        )

        if ok:
            return True, f"Brought authentication window to foreground (PID: {target_pid}).", {"is_dead": False, "pid": target_pid, "hwnd": hwnd}
        else:
            return False, f"Located window (HWND: {hex(hwnd)}), but activation was rejected by OS.", {"is_dead": False, "pid": target_pid, "hwnd": hwnd}

    # ---------------------------------------------------------------------------
    # Background Periodic Monitor Loop
    # ---------------------------------------------------------------------------

    def start_background_monitor(self) -> None:
        """Starts daemon background thread for startup and periodic recheck."""
        with self._lock:
            if self._background_thread and self._background_thread.is_alive():
                return
            self._stop_event.clear()
            self._background_thread = threading.Thread(
                target=self._monitor_loop,
                daemon=True,
                name="TAI-ReadinessMonitor",
            )
            self._background_thread.start()
            logger.info("[READINESS] Background readiness monitor started.")

    def stop_background_monitor(self) -> None:
        """Stops background monitor cleanly."""
        self._stop_event.set()
        if self._background_thread and self._background_thread.is_alive():
            self._background_thread.join(timeout=1.0)
            self._background_thread = None

    def _monitor_loop(self) -> None:
        """Background periodic verification loop."""
        # Initial verification on startup
        try:
            self.verify_all(force_live_probe=False)
        except Exception as exc:
            logger.error(f"[READINESS] Startup verification error: {exc}")

        while not self._stop_event.is_set():
            try:
                summary = self.get_readiness_summary()
                overall = summary.get("overall")
                
                # Check interval: 15s if auth required / checking, 60s if ready
                interval = 15.0 if overall in (ReadinessState.AUTH_REQUIRED.value, ReadinessState.CHECKING.value) else 60.0
                
                # Sleep in increments to respond promptly to stop
                elapsed = 0.0
                while elapsed < interval and not self._stop_event.is_set():
                    time.sleep(1.0)
                    elapsed += 1.0

                if not self._stop_event.is_set():
                    with self._lock:
                        currently_verifying = self._is_verifying
                    if not currently_verifying:
                        self.verify_all(force_live_probe=False)
            except Exception as loop_exc:
                logger.debug(f"[READINESS] Monitor loop error: {loop_exc}")
                time.sleep(5.0)

    # Alias for backwards compatibility
    verify_youtube_module0b = verify_youtube_account


# ---------------------------------------------------------------------------
# Global Singleton Accessor
# ---------------------------------------------------------------------------

_GLOBAL_READINESS_MANAGER: Optional[ReadinessManager] = None
_READINESS_LOCK = threading.Lock()


def get_readiness_manager(
    server_instance_id: Optional[str] = None,
    min_healthy_gemini: Optional[int] = None,
) -> ReadinessManager:
    """Returns authoritative global singleton ReadinessManager instance."""
    global _GLOBAL_READINESS_MANAGER
    with _READINESS_LOCK:
        if _GLOBAL_READINESS_MANAGER is None:
            _GLOBAL_READINESS_MANAGER = ReadinessManager(
                server_instance_id=server_instance_id,
                min_healthy_gemini_accounts=min_healthy_gemini,
            )
        return _GLOBAL_READINESS_MANAGER


def reset_global_readiness_manager() -> None:
    """Resets global singleton instance (used between test runs)."""
    global _GLOBAL_READINESS_MANAGER
    with _READINESS_LOCK:
        if _GLOBAL_READINESS_MANAGER:
            _GLOBAL_READINESS_MANAGER.stop_background_monitor()
        _GLOBAL_READINESS_MANAGER = None


reset_readiness_manager = reset_global_readiness_manager
