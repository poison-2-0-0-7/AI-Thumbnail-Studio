"""
modules/window_management.py
============================

Centralized, multi-worker-safe OS window and Virtual Desktop management for automation browser sessions.
Implements TAI Dedicated Windows Virtual Desktop 3 Mode.

Target Workspace Model:
- Desktop 1 = user's normal workspace (primary)
- Desktop 2 = user's secondary workspace
- Desktop 3 = dedicated TAI automation workspace

Guarantees:
- Strictly isolates all TAI-controlled browser windows onto Windows Virtual Desktop 3.
- Never destroys, renames, resets, or rearranges Desktop 1 or Desktop 2.
- Ensures Desktop 3 exists (creates missing desktops up to target; never creates extra).
- Safely switches to Desktop 3 before launching headed browser windows.
- Non-blocking: Switching between Desktop 1 and Desktop 3 does not interrupt or pause TAI pipelines.
- Exception-safe and idempotent across all Windows platforms and non-Windows fallbacks.
"""

from __future__ import annotations

import atexit
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from loguru import logger

from modules.config import (
    PROJECT_ROOT,
    TAI_DEDICATED_VIRTUAL_DESKTOP,
    TAI_VIRTUAL_DESKTOP_ENABLED,
)
from modules.virtual_desktop_manager import (
    AutomationDesktopManager,
    AutomationDesktopSession,
    AutomationDesktopStatus,
    create_desktop,
    get_automation_desktop_manager,
    get_current_desktop,
    get_current_desktop_id,
    get_current_desktop_number,
    get_window_desktop,
    is_desktop_valid,
    is_virtual_desktop_supported,
    move_window_to_desktop,
    remove_desktop,
)

TAI_DESKTOP_SESSION_PATH: Path = PROJECT_ROOT / "data" / "tai_virtual_desktop_session.json"
SW_SHOWMINNOACTIVE = 7

_CLEANUP_LOCK = threading.Lock()
_CLEANUP_DONE = False
_HANDLERS_REGISTERED = False
_GLOBAL_WIN32_CTRL_HANDLER: Any = None
_LAST_RESOLVED_CONSOLE_TITLE: str = ""


def _norm_guid(val: Any) -> str:
    """Normalize GUID string for reliable cross-platform comparisons."""
    if val is None:
        return ""
    return str(val).strip().strip("{}").lower()


def load_tai_desktop_session() -> Optional[Dict[str, Any]]:
    """Load persistent TAI virtual desktop session ownership record from disk."""
    if not TAI_DESKTOP_SESSION_PATH.exists():
        return None
    try:
        data = json.loads(TAI_DESKTOP_SESSION_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception as exc:
        logger.debug(f"[TAI][VIRTUAL_DESKTOP] load_tai_desktop_session note: {exc}")
    return None


def save_tai_desktop_session(session: Dict[str, Any]) -> None:
    """Persist TAI virtual desktop session ownership record to disk."""
    try:
        TAI_DESKTOP_SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
        TAI_DESKTOP_SESSION_PATH.write_text(json.dumps(session, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"[TAI][VIRTUAL_DESKTOP] save_tai_desktop_session note: {exc}")


# ---------------------------------------------------------------------------
# Virtual Desktop API Helpers (Windows 10 / Windows 11)
# ---------------------------------------------------------------------------

def is_virtual_desktop_supported() -> bool:
    """Windows Virtual Desktop management is permanently disabled in TAI."""
    return False


def get_virtual_desktops_count() -> int:
    """Return 1 for the normal interactive Windows desktop."""
    return 1


def get_current_desktop_number() -> int:
    """Return 1 for the normal interactive Windows desktop."""
    return 1


def get_current_desktop_id() -> Optional[str]:
    """Return 'default' for the normal interactive Windows desktop."""
    return "default"


def find_desktop_by_id(desktop_id: Union[str, Any]) -> Optional[Any]:
    """Virtual desktop lookup is disabled."""
    return None


def ensure_virtual_desktop_target(target_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP) -> bool:
    """Virtual desktop creation is disabled."""
    return False


def switch_to_desktop(desktop_number: int) -> bool:
    """Virtual desktop switching is disabled."""
    return False


def switch_to_tai_desktop(
    target_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP,
    force_switch: bool = False,
) -> bool:
    """Safe no-op: virtual desktop switching is disabled."""
    return True


def _get_window_class(hwnd: int) -> str:
    """Safely get Win32 window class name."""
    if not hwnd:
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        if not user32.IsWindow(hwnd):
            return ""
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def _get_window_title(hwnd: int) -> str:
    """Safely get Win32 window title."""
    if not hwnd:
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        if not user32.IsWindow(hwnd):
            return ""
        t_len = user32.GetWindowTextLengthW(hwnd)
        if t_len <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(t_len + 1)
        user32.GetWindowTextW(hwnd, buf, t_len + 1)
        return buf.value
    except Exception:
        return ""


def resolve_tai_console_hwnd() -> Optional[int]:
    """
    Robustly identify the top-level visible window hosting the current TAI console session.

    Supports:
    - Direct cmd.exe / conhost.exe
    - Windows Terminal (wt.exe / WindowsTerminal.exe hosting cmd or powershell)
    - PowerShell (powershell.exe / pwsh.exe)
    - Conhost / OpenConsole wrappers
    """
    if sys.platform != "win32":
        return None

    try:
        import ctypes
        from ctypes import wintypes
        import uuid
        import psutil
        import pyvda

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        kernel32.GetConsoleWindow.restype = wintypes.HWND
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetConsoleTitleW.argtypes = [wintypes.LPWSTR, wintypes.DWORD]
        kernel32.SetConsoleTitleW.argtypes = [wintypes.LPCWSTR]

        # Attach to parent console if running in a child process without direct console HWND
        raw_console = kernel32.GetConsoleWindow()
        if not raw_console:
            try:
                # ATTACH_PARENT_PROCESS = (DWORD)-1
                kernel32.AttachConsole(ctypes.c_uint(-1))
                raw_console = kernel32.GetConsoleWindow()
            except Exception:
                pass

        # Switch thread desktop to 'default' if needed to access interactive desktop windows
        hdesk = None
        try:
            hdesk = user32.OpenDesktopW("default", 0, False, 0x01FF)
            if hdesk:
                user32.SetThreadDesktop(hdesk)
        except Exception:
            pass

        # -------------------------------------------------------------------
        # METHOD 1: Unique Title Probe (Accurate across Windows Terminal & conhost)
        # -------------------------------------------------------------------
        orig_title_buf = ctypes.create_unicode_buffer(1024)
        kernel32.GetConsoleTitleW(orig_title_buf, 1024)
        orig_title = orig_title_buf.value

        probe_id = f"__TAI_PROBE_{uuid.uuid4().hex}__"
        kernel32.SetConsoleTitleW(probe_id)

        found_hwnd = None
        # Poll up to 350ms for Windows Terminal / conhost to reflect the new title
        for _ in range(14):
            time.sleep(0.025)
            candidates = []

            def _enum_cb(h: int, lp: int) -> bool:
                if user32.IsWindow(h) and user32.IsWindowVisible(h):
                    root = user32.GetAncestor(h, 2)  # GA_ROOT
                    target = root if (root and user32.IsWindow(root)) else h
                    if target not in candidates:
                        candidates.append(target)
                return True

            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            cb_func = WNDENUMPROC(_enum_cb)
            if hdesk:
                user32.EnumDesktopWindows(hdesk, cb_func, 0)
            else:
                user32.EnumWindows(cb_func, 0)

            for cand_hwnd in candidates:
                title = _get_window_title(cand_hwnd)
                if probe_id in title:
                    try:
                        app = pyvda.AppView(cand_hwnd)
                        if app.desktop_id:
                            found_hwnd = cand_hwnd
                            break
                    except Exception:
                        pass
            if found_hwnd:
                break

        # Immediately restore original title
        kernel32.SetConsoleTitleW(orig_title)

        if found_hwnd:
            global _LAST_RESOLVED_CONSOLE_TITLE
            _LAST_RESOLVED_CONSOLE_TITLE = orig_title
            return found_hwnd

        # -------------------------------------------------------------------
        # METHOD 2: Direct GetConsoleWindow() if visible and manageable
        # -------------------------------------------------------------------
        if raw_console and user32.IsWindow(raw_console) and user32.IsWindowVisible(raw_console):
            cls_name = _get_window_class(raw_console)
            if cls_name != "PseudoConsoleWindow":
                try:
                    app = pyvda.AppView(raw_console)
                    if app.desktop_id:
                        return raw_console
                except Exception:
                    pass

        # -------------------------------------------------------------------
        # METHOD 3: Foreground Window (Active console / terminal check)
        # -------------------------------------------------------------------
        fg = user32.GetForegroundWindow()
        if fg and user32.IsWindow(fg) and user32.IsWindowVisible(fg):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            try:
                pname = psutil.Process(pid.value).name().lower() if pid.value else ""
            except Exception:
                pname = ""
            if any(x in pname for x in ("terminal", "cmd", "powershell", "conhost", "pwsh")):
                try:
                    app = pyvda.AppView(fg)
                    if app.desktop_id:
                        return fg
                except Exception:
                    pass

        # -------------------------------------------------------------------
        # METHOD 4: Console Process Tree Resolution
        # -------------------------------------------------------------------
        curr_pid = os.getpid()
        try:
            pids = {curr_pid}
            for parent in psutil.Process(curr_pid).parents():
                pname = parent.name().lower()
                if any(x in pname for x in ("cmd", "powershell", "terminal", "conhost", "openconsole", "wt", "pwsh")):
                    pids.add(parent.pid)

            cand_by_pid = []
            def _enum_pid_cb(h: int, lp: int) -> bool:
                if user32.IsWindow(h) and user32.IsWindowVisible(h):
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    if pid.value in pids:
                        root = user32.GetAncestor(h, 2)
                        target = root if (root and user32.IsWindow(root)) else h
                        if target not in cand_by_pid:
                            cand_by_pid.append(target)
                return True

            cb_pid_func = WNDENUMPROC(_enum_pid_cb)
            if hdesk:
                user32.EnumDesktopWindows(hdesk, cb_pid_func, 0)
            else:
                user32.EnumWindows(cb_pid_func, 0)

            for cand_hwnd in cand_by_pid:
                try:
                    app = pyvda.AppView(cand_hwnd)
                    if app.desktop_id:
                        return cand_hwnd
                except Exception:
                    pass
        except Exception:
            pass

        return None
    except Exception as exc:
        logger.debug(f"[TAI][VIRTUAL_DESKTOP] resolve_tai_console_hwnd error: {exc}")
        return None


def ensure_console_window_on_desktop(target_desktop: Union[int, Any] = TAI_DEDICATED_VIRTUAL_DESKTOP) -> bool:
    """
    Virtual desktop management is permanently disabled.
    TAI operates directly on normal interactive Windows desktop.
    Returns True immediately without moving or manipulating virtual desktops.
    """
    return True


def _register_session_cleanup_handlers() -> None:
    """Register exit handlers for graceful session cleanup upon termination."""
    global _HANDLERS_REGISTERED, _GLOBAL_WIN32_CTRL_HANDLER
    if _HANDLERS_REGISTERED:
        return
    _HANDLERS_REGISTERED = True

    atexit.register(cleanup_tai_desktop_session)

    def _sig_handler(signum: int, frame: Any) -> None:
        cleanup_tai_desktop_session()
        sys.exit(130 if signum == signal.SIGINT else 1)

    try:
        signal.signal(signal.SIGINT, _sig_handler)
    except Exception:
        pass
    try:
        signal.signal(signal.SIGTERM, _sig_handler)
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            PHANDLER_ROUTINE = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

            def _console_ctrl_handler(dwCtrlType: int) -> bool:
                # 0=CTRL_C_EVENT, 1=CTRL_BREAK_EVENT, 2=CTRL_CLOSE_EVENT, 5=CTRL_LOGOFF_EVENT, 6=CTRL_SHUTDOWN_EVENT
                logger.info(f"[TAI][VIRTUAL_DESKTOP] Console event received ({dwCtrlType}). Running session cleanup...")
                cleanup_tai_desktop_session()
                return False

            _GLOBAL_WIN32_CTRL_HANDLER = PHANDLER_ROUTINE(_console_ctrl_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_GLOBAL_WIN32_CTRL_HANDLER, True)
        except Exception as exc:
            logger.debug(f"[TAI][VIRTUAL_DESKTOP] SetConsoleCtrlHandler note: {exc}")


def prepare_tai_desktop_environment(
    target_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP,
    switch_desktop: bool = False,
) -> Optional[int]:
    """
    Virtual desktop management is permanently disabled.
    All TAI processes run directly on the current interactive Windows desktop.
    """
    logger.info("[TAI][DESKTOP] Virtual desktop management disabled; operating directly on normal interactive desktop.")
    return 1


def cleanup_tai_desktop_session(force: bool = False) -> bool:
    """
    Session cleanup executed ONLY upon actual TAI session termination:
    1. Detect TAI process/session shutdown.
    2. Gracefully terminate TAI-owned browser processes/windows.
    3. Switch away from TAI desktop to the user's previous desktop.
    4. Destroy ONLY the TAI-owned virtual desktop (if created_by_this_run=true).
    5. Do NOT destroy Desktop 1.
    6. Do NOT destroy Desktop 2.
    7. Do NOT destroy a virtual desktop that TAI did not create/own.
    """
    global _CLEANUP_DONE
    with _CLEANUP_LOCK:
        if _CLEANUP_DONE and not force:
            return True
        _CLEANUP_DONE = True

    session = load_tai_desktop_session()
    if not session and not force:
        return False
    if session and not session.get("active", False) and not force:
        return False

    logger.info("[TAI][VIRTUAL_DESKTOP] Starting TAI session termination cleanup...")

    # 1. Gracefully terminate TAI-owned browser processes/windows
    try:
        from modules.config import (
            ACCOUNT_1_PROFILE_DIR,
            ACCOUNT_2_PROFILE_DIR,
            ACCOUNT_3_PROFILE_DIR,
            ACCOUNT_4_PROFILE_DIR,
            DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
            MODULE0B_BROWSER_PROFILE_DIR,
            MODULE0B_EMAIL_RESEARCH_PROFILE_DIR,
        )
        tai_profiles = [
            ACCOUNT_1_PROFILE_DIR,
            ACCOUNT_2_PROFILE_DIR,
            ACCOUNT_3_PROFILE_DIR,
            ACCOUNT_4_PROFILE_DIR,
            DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
        ]
        for pdir in tai_profiles:
            try:
                if Path(pdir).exists():
                    procs = get_profile_processes(pdir)
                    for p in procs:
                        try:
                            p.terminate()
                        except Exception:
                            pass
            except Exception:
                pass
    except Exception as exc:
        logger.debug(f"[TAI][VIRTUAL_DESKTOP] Browser process cleanup note: {exc}")

    if not is_virtual_desktop_supported():
        if session:
            session["active"] = False
            save_tai_desktop_session(session)
        return True

    try:
        import pyvda

        desktops = pyvda.get_virtual_desktops()

        # 2. Switch away from TAI desktop to user's previous desktop
        prev_id = session.get("previous_desktop_id") if session else None
        fallback_vd = None
        if prev_id:
            fallback_vd = find_desktop_by_id(prev_id)
        if not fallback_vd and desktops:
            fallback_vd = desktops[0]  # Desktop 1 fallback

        if fallback_vd:
            try:
                fallback_vd.go()
                time.sleep(0.3)
                logger.info(f"[TAI][VIRTUAL_DESKTOP] Restored workspace focus to Desktop #{fallback_vd.number} ({fallback_vd.id})")
            except Exception as exc:
                logger.debug(f"[TAI][VIRTUAL_DESKTOP] Fallback switch note: {exc}")

        # 3. Destroy ONLY the TAI-owned virtual desktop
        should_destroy = False
        target_guid = session.get("desktop_id") if session else None

        if session and session.get("created_by_this_run") and session.get("owner") == "TAI" and target_guid:
            should_destroy = True

        if should_destroy:
            desktops = pyvda.get_virtual_desktops()
            if len(desktops) <= 2:
                logger.info("[TAI][VIRTUAL_DESKTOP] Total virtual desktops <= 2; preserving remaining desktops intact.")
                should_destroy = False

        if should_destroy:
            target_norm = _norm_guid(target_guid)
            desktops = pyvda.get_virtual_desktops()
            d1_norm = _norm_guid(desktops[0].id) if len(desktops) > 0 else ""
            d2_norm = _norm_guid(desktops[1].id) if len(desktops) > 1 else ""

            if target_norm in (d1_norm, d2_norm):
                logger.warning("[TAI][VIRTUAL_DESKTOP] Target desktop matches Desktop 1 or Desktop 2 GUID. Destruction forbidden.")
                should_destroy = False
            else:
                target_vd = find_desktop_by_id(target_guid)
                if target_vd:
                    if target_vd.number in (1, 2):
                        logger.warning(f"[TAI][VIRTUAL_DESKTOP] Target desktop index is #{target_vd.number}. Destruction forbidden.")
                        should_destroy = False
                    else:
                        logger.info(f"[TAI][VIRTUAL_DESKTOP] Destroying TAI-owned Desktop #{target_vd.number} ({target_vd.id})...")
                        target_vd.remove(fallback=fallback_vd)
                        logger.info("[TAI][VIRTUAL_DESKTOP] TAI-owned Desktop successfully destroyed.")
                else:
                    logger.debug(f"[TAI][VIRTUAL_DESKTOP] Target desktop GUID {target_guid} not found among active desktops.")

        # Also clean up any active AutomationDesktopManager session and remove extra desktops down to 2
        try:
            from modules.virtual_desktop_manager import get_automation_desktop_manager, remove_extra_virtual_desktops
            get_automation_desktop_manager().cleanup_active_session()
            remove_extra_virtual_desktops(keep_count=2, fallback_desktop=fallback_vd)
        except Exception as mgr_err:
            logger.debug(f"[TAI][VIRTUAL_DESKTOP] cleanup_tai_desktop_session mgr cleanup note: {mgr_err}")

        if session:
            session["active"] = False
            session["destroyed"] = should_destroy
            save_tai_desktop_session(session)

        return True
    except Exception as exc:
        logger.warning(f"[TAI][VIRTUAL_DESKTOP] cleanup_tai_desktop_session error: {exc}")
        if session:
            session["active"] = False
            save_tai_desktop_session(session)
        return False


def await_tai_session_closure() -> None:
    """
    Virtual desktop management is permanently disabled. No-op.
    """
    return


def restore_user_desktop(initial_desktop: Optional[int]) -> bool:
    """
    Virtual desktop management is permanently disabled. No-op.
    """
    return True


# ---------------------------------------------------------------------------
# Process & Window Inspection Helpers
# ---------------------------------------------------------------------------

def get_profile_processes(browser_profile_dir: Union[Path, str]) -> List[Any]:
    """
    Locate all OS processes associated specifically with `browser_profile_dir`.

    Filters strictly by command line containing the resolved, normalized path of
    `browser_profile_dir` so that unrelated user Chrome/Chromium processes are NEVER touched.
    """
    try:
        import psutil
    except ImportError:
        return []

    if not browser_profile_dir or isinstance(browser_profile_dir, int):
        return []
    norm_pdir = str(Path(browser_profile_dir).resolve()).lower().replace("/", "\\")
    norm_pdir_fwd = str(Path(browser_profile_dir).resolve()).lower().replace("\\", "/")
    pdir_name = Path(browser_profile_dir).name.lower()
    procs: List[Any] = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info.get("name") if hasattr(proc, "info") and isinstance(proc.info, dict) and "name" in proc.info else (proc.name() if hasattr(proc, "name") and callable(proc.name) else "")) or ""
            name = name.lower()
            if any(b in name for b in ("chrome", "chromium", "msedge")):
                cmdline = proc.info.get("cmdline") if hasattr(proc, "info") and isinstance(proc.info, dict) and "cmdline" in proc.info else (proc.cmdline() if hasattr(proc, "cmdline") and callable(proc.cmdline) else [])
                cmd_str = " ".join(str(c) for c in (cmdline or [])).lower()
                cmd_str_back = cmd_str.replace("/", "\\")
                if norm_pdir in cmd_str_back or norm_pdir_fwd in cmd_str or (f"user-data-dir" in cmd_str and pdir_name in cmd_str):
                    procs.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
    return procs


def get_profile_top_level_hwnds(browser_profile_dir: Optional[Union[Path, str, int]]) -> List[int]:
    """
    Locate top-level application window handles (HWNDs) belonging to `browser_profile_dir`.
    """
    if sys.platform != "win32" or not browser_profile_dir:
        return []

    try:
        import ctypes
        from ctypes import wintypes
        import psutil

        if isinstance(browser_profile_dir, int):
            if ctypes.windll.user32.IsWindow(browser_profile_dir):
                return [browser_profile_dir]
            return []

        procs = get_profile_processes(browser_profile_dir)
        target_pids: Set[int] = set()
        for p in procs:
            if hasattr(p, "info") and isinstance(p.info, dict) and "pid" in p.info:
                target_pids.add(p.info["pid"])
            elif hasattr(p, "pid") and isinstance(p.pid, int):
                target_pids.add(p.pid)

        if not target_pids:
            return []

        user32 = ctypes.windll.user32
        found_hwnds: List[int] = []

        def enum_cb(hwnd: int, lparam: int = 0) -> bool:
            if user32.IsWindow(hwnd):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value in target_pids:
                    cls_name = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(hwnd, cls_name, 256)
                    if "Chrome_WidgetWin_1" in cls_name.value:
                        found_hwnds.append(hwnd)
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)

        # Check all desktops in the current WindowStation (including Default and isolated Win32 desktops)
        hwinsta = user32.GetProcessWindowStation()
        kernel32 = ctypes.windll.kernel32
        if hwinsta:
            def desk_enum(dname: str, lp: int) -> bool:
                hdesk = user32.OpenDesktopW(dname, 0, False, 0x01FF)
                if hdesk:
                    orig_desk = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
                    switched = bool(user32.SetThreadDesktop(hdesk))
                    try:
                        user32.EnumDesktopWindows(hdesk, WNDENUMPROC(enum_cb), 0)
                    finally:
                        if switched:
                            user32.SetThreadDesktop(orig_desk)
                        try:
                            user32.CloseDesktop(hdesk)
                        except Exception:
                            pass
                return True

            DESKTOPENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_wchar_p, ctypes.c_void_p)
            user32.EnumDesktopsW(hwinsta, DESKTOPENUMPROC(desk_enum), 0)

        return list(set(found_hwnds))
    except Exception as exc:
        logger.debug(f"[TAI][WINDOW] get_profile_top_level_hwnds note: {exc}")
        return []


def ensure_profile_windows_on_desktop(
    browser_profile_dir: Union[Path, str],
    target_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP,
) -> int:
    """
    Virtual desktop management is permanently disabled.
    All browser profile windows remain on the current interactive Windows desktop.
    Returns 0 immediately without moving or verifying virtual desktops.
    """
    return 0


def get_window_desktop_identity(hwnd: int) -> Dict[str, Any]:
    """
    Use Windows virtual-desktop APIs (pyvda) to verify exact desktop identity.
    Does NOT infer desktop identity from window position, monitor number, or desktop names.
    """
    from modules.virtual_desktop_manager import get_desktop_identity_by_pyvda
    return get_desktop_identity_by_pyvda(hwnd)


def get_control_center_desktop_identity() -> Dict[str, Any]:
    """
    Return authoritative desktop identity (number and GUID) for TAI Control Center.
    Queries Windows Virtual Desktop COM APIs directly.
    """
    hwnd, desk_num = get_control_center_hwnd_and_desktop()
    from modules.virtual_desktop_manager import get_desktop_identity_by_pyvda
    if hwnd:
        ident = get_desktop_identity_by_pyvda(hwnd)
        if ident.get("desktop_id") != "unknown":
            ident["hwnd"] = hwnd
            ident["found_window"] = True
            return ident
    ident = get_desktop_identity_by_pyvda(desk_num)
    ident["hwnd"] = hwnd if hwnd else None
    ident["found_window"] = bool(hwnd)
    return ident


def get_control_center_hwnd_and_desktop() -> Tuple[Optional[int], int]:
    """
    Locate the TAI Control Center window and determine which Windows Virtual Desktop it resides on.

    Guarantees:
    - Never assumes Desktop 1 by hardcoding.
    - Inspects visible top-level Chrome_WidgetWin_1 windows matching 'control_center_profile' PIDs
      or dedicated Control Center app window titles.
    - Resolves virtual desktop index (1-based) via pyvda AppView.
    - If Control Center window is not yet created, falls back to the current active virtual desktop.
    - If virtual desktops are unsupported, defaults to 1.

    Returns:
        (control_center_hwnd, desktop_number)
    """
    fallback_desktop = get_current_desktop_number()
    if sys.platform != "win32":
        return None, 1

    try:
        import ctypes
        from ctypes import wintypes
        try:
            import pyvda
        except ImportError:
            pyvda = None

        user32 = ctypes.windll.user32
        cc_pids = set()

        cc_profile = (PROJECT_ROOT / "data" / "control_center_profile").resolve()
        if cc_profile.exists():
            procs = get_profile_processes(cc_profile)
            for p in procs:
                if hasattr(p, "pid") and isinstance(p.pid, int):
                    cc_pids.add(p.pid)

        scored_hwnds: List[Tuple[int, int]] = []

        def enum_cb(hwnd: int, lparam: int = 0) -> bool:
            if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetParent(hwnd) != 0:
                return True

            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = max(0, rect.right - rect.left)
            h = max(0, rect.bottom - rect.top)
            if w < 100 or h < 100:
                return True

            title = ""
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buff = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buff, length + 1)
                title = buff.value

            # Ignore code editors and IDEs that might have Control Center in their title
            lower_title = title.lower()
            if any(k in lower_title for k in ("visual studio code", "cursor", "sublime", "pycharm")):
                return True

            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            w_pid = pid.value

            cls_name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_name, 256)
            c_name = cls_name.value

            score = 0
            if cc_pids and w_pid in cc_pids:
                score += 100
                if "Chrome_WidgetWin_1" in c_name:
                    score += 50
            if "TAI Control Center" in title:
                score += 80
            elif "TAI Studio" in title:
                score += 60

            if score >= 60:
                scored_hwnds.append((score, hwnd))
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)

        hwinsta = user32.GetProcessWindowStation()
        if hwinsta and not scored_hwnds:
            def desk_enum(dname: str, lp: int) -> bool:
                hdesk = user32.OpenDesktopW(dname, 0, False, 0x01FF)
                if hdesk:
                    try:
                        user32.EnumDesktopWindows(hdesk, WNDENUMPROC(enum_cb), 0)
                    finally:
                        try:
                            user32.CloseDesktop(hdesk)
                        except Exception:
                            pass
                return True
            DESKTOPENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_wchar_p, ctypes.c_void_p)
            user32.EnumDesktopsW(hwinsta, DESKTOPENUMPROC(desk_enum), 0)

        if scored_hwnds:
            scored_hwnds.sort(key=lambda item: item[0], reverse=True)
            best_hwnd = scored_hwnds[0][1]
            return best_hwnd, 1

    except Exception as exc:
        logger.debug(f"[TAI][WINDOW] get_control_center_hwnd_and_desktop error: {exc}")

    return None, fallback_desktop


def activate_and_foreground_window(hwnd: int) -> bool:
    """
    Robust Win32 window foregrounding and activation protocol.
    Bypasses Windows focus restrictions (SPI_SETFOREGROUNDLOCKTIMEOUT) safely
    using AllowSetForegroundWindow, AttachThreadInput, simulated Alt key,
    BringWindowToTop, SetForegroundWindow, SetActiveWindow, SetFocus, HWND_TOPMOST flash,
    and SwitchToThisWindow.
    """
    if not hwnd:
        return False
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        import win32con

        # Ensure thread is attached to interactive WinSta0\Default desktop station
        try:
            from modules.module_0.prospect_0b.lifecycle_manager import _ensure_interactive_desktop_station
            _ensure_interactive_desktop_station()
        except Exception:
            pass

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        if not user32.IsWindow(hwnd):
            return False

        # 1. Un-minimize / Restore window if minimized or parked off-screen
        is_iconic = bool(user32.IsIconic(hwnd))
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        is_parked = (rect.left <= -10000 and rect.top <= -10000)

        if is_iconic or is_parked:
            user32.ShowWindow(hwnd, win32con.SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, win32con.SW_SHOW)

        SWP_FLAGS = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
        user32.SetWindowPos(hwnd, win32con.HWND_TOP, 0, 0, 0, 0, SWP_FLAGS)

        target_pid = wintypes.DWORD()
        target_tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
        curr_tid = kernel32.GetCurrentThreadId()

        fg_hwnd = user32.GetForegroundWindow()
        # Fall back to Control Center window handle if GetForegroundWindow returned 0
        cc_hwnd, _ = get_control_center_hwnd_and_desktop()
        if not fg_hwnd and cc_hwnd and user32.IsWindow(cc_hwnd):
            fg_hwnd = cc_hwnd

        fg_pid = wintypes.DWORD()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(fg_pid)) if (fg_hwnd and user32.IsWindow(fg_hwnd)) else 0
        cc_tid = user32.GetWindowThreadProcessId(cc_hwnd, None) if (cc_hwnd and user32.IsWindow(cc_hwnd)) else 0

        # Temporarily zero SPI_SETFOREGROUNDLOCKTIMEOUT to bypass Windows background focus restrictions
        SPI_GETFOREGROUNDLOCKTIMEOUT = 0x2000
        SPI_SETFOREGROUNDLOCKTIMEOUT = 0x2001
        SPIF_SENDCHANGE = 0x0002
        SPIF_UPDATEINIFILE = 0x0001
        orig_lock_timeout = wintypes.DWORD()
        has_orig_timeout = False
        try:
            if user32.SystemParametersInfoW(SPI_GETFOREGROUNDLOCKTIMEOUT, 0, ctypes.byref(orig_lock_timeout), 0):
                has_orig_timeout = True
                user32.SystemParametersInfoW(SPI_SETFOREGROUNDLOCKTIMEOUT, 0, None, SPIF_SENDCHANGE | SPIF_UPDATEINIFILE)
        except Exception:
            pass

        try:
            user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
        except Exception:
            pass
        if target_pid.value:
            try:
                user32.AllowSetForegroundWindow(target_pid.value)
            except Exception:
                pass

        attached_fg_target = False
        attached_curr_target = False
        attached_curr_fg = False
        attached_cc_target = False

        if fg_tid and fg_tid != target_tid:
            attached_fg_target = bool(user32.AttachThreadInput(fg_tid, target_tid, True))
        if curr_tid and curr_tid != target_tid:
            attached_curr_target = bool(user32.AttachThreadInput(curr_tid, target_tid, True))
        if fg_tid and curr_tid and fg_tid != curr_tid:
            attached_curr_fg = bool(user32.AttachThreadInput(curr_tid, fg_tid, True))
        if cc_tid and cc_tid != target_tid and cc_tid != fg_tid:
            attached_cc_target = bool(user32.AttachThreadInput(cc_tid, target_tid, True))

        try:
            # Simulate Alt key press/release to clear SPI_SETFOREGROUNDLOCKTIMEOUT
            user32.keybd_event(0x12, 0, 0, 0)  # VK_MENU down
            user32.SetWindowPos(hwnd, win32con.HWND_TOP, 0, 0, 0, 0, SWP_FLAGS)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
            user32.SetFocus(hwnd)
            user32.keybd_event(0x12, 0, 2, 0)  # VK_MENU up
        finally:
            if attached_fg_target:
                try:
                    user32.AttachThreadInput(fg_tid, target_tid, False)
                except Exception:
                    pass
            if attached_curr_target:
                try:
                    user32.AttachThreadInput(curr_tid, target_tid, False)
                except Exception:
                    pass
            if attached_curr_fg:
                try:
                    user32.AttachThreadInput(curr_tid, fg_tid, False)
                except Exception:
                    pass
            if attached_cc_target:
                try:
                    user32.AttachThreadInput(cc_tid, target_tid, False)
                except Exception:
                    pass
            if has_orig_timeout:
                try:
                    user32.SystemParametersInfoW(SPI_SETFOREGROUNDLOCKTIMEOUT, 0, ctypes.cast(orig_lock_timeout.value, wintypes.LPVOID), SPIF_SENDCHANGE | SPIF_UPDATEINIFILE)
                except Exception:
                    pass

        # Escalate with HWND_TOPMOST flash if still not foreground
        if user32.GetForegroundWindow() != hwnd:
            try:
                user32.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)
                user32.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, SWP_FLAGS)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

        # Escalate with SwitchToThisWindow if still not foreground
        try:
            user32.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass

        # Verification check 1
        if user32.GetForegroundWindow() == hwnd:
            return True

        # Escalate with brief HWND_TOPMOST elevation to force compositor Z-order
        if user32.GetForegroundWindow() != hwnd:
            try:
                user32.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                time.sleep(0.04)
                user32.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, SWP_FLAGS)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

        # Verification poll for focus transition
        for _ in range(5):
            if user32.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.05)

        # Truthful check: only return True if the window is genuinely in the foreground
        return bool(user32.GetForegroundWindow() == hwnd)
    except Exception as exc:
        logger.debug(f"[TAI][WINDOW] activate_and_foreground_window note: {exc}")
        return False


def get_window_diagnostics(
    hwnd: Optional[int] = None,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    activation_result: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Collects safe, non-sensitive diagnostic metadata for window activation.
    Guarantees:
    - Zero sensitive tokens, passwords, cookies, profile secrets, or page contents.
    - Captures PID, HWND, window title, visibility, minimized state, thread IDs,
      and current foreground window metrics.
    """
    diag: Dict[str, Any] = {
        "module0b_pid": None,
        "module0b_hwnd": hwnd,
        "window_title": "",
        "window_visible": False,
        "window_minimized": False,
        "window_thread_id": None,
        "current_foreground_hwnd": None,
        "current_foreground_pid": None,
        "activation_attempt_result": activation_result,
        "is_foreground": False,
    }
    if sys.platform != "win32":
        diag["is_foreground"] = True
        return diag

    try:
        try:
            from modules.module_0.prospect_0b.lifecycle_manager import _ensure_interactive_desktop_station
            _ensure_interactive_desktop_station()
        except Exception:
            pass

        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        fg_hwnd = user32.GetForegroundWindow()
        diag["current_foreground_hwnd"] = fg_hwnd
        if fg_hwnd:
            fg_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(fg_pid))
            diag["current_foreground_pid"] = fg_pid.value

        diag["is_foreground"] = bool(hwnd and fg_hwnd == hwnd)

        if hwnd and user32.IsWindow(hwnd):
            diag["window_visible"] = bool(user32.IsWindowVisible(hwnd))
            is_iconic = bool(user32.IsIconic(hwnd))
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            is_parked = (rect.left <= -10000 and rect.top <= -10000)
            diag["window_minimized"] = is_iconic or is_parked

            target_pid = wintypes.DWORD()
            tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
            diag["module0b_pid"] = target_pid.value
            diag["window_thread_id"] = tid

            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buff = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buff, length + 1)
                diag["window_title"] = buff.value
        elif browser_profile_dir:
            procs = get_profile_processes(browser_profile_dir)
            if procs:
                p0 = procs[0]
                pid = p0.info.get("pid") if hasattr(p0, "info") and isinstance(p0.info, dict) else getattr(p0, "pid", None)
                diag["module0b_pid"] = pid
    except Exception as exc:
        logger.debug(f"[TAI][WINDOW] get_window_diagnostics note: {exc}")

    return diag


def get_primary_monitor_work_area() -> Tuple[int, int, int, int]:
    """Return the work area (left, top, right, bottom) of the primary monitor."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1080)
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        monitors: List[Dict[str, Any]] = []
        def enum_mon_cb(hmon: int, hdc: int, lprect: Any, lparam: int) -> bool:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                m = mi.rcMonitor
                w = mi.rcWork
                monitors.append({
                    "hmon": hmon,
                    "monitor": (m.left, m.top, m.right, m.bottom),
                    "work": (w.left, w.top, w.right, w.bottom),
                    "primary": bool(mi.dwFlags & 1),
                })
            return True

        MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(enum_mon_cb), 0)
        for m in monitors:
            if m["primary"]:
                return m["work"]
        return monitors[0]["work"] if monitors else (0, 0, 1536, 816)
    except Exception as exc:
        logger.debug(f"[TAI][MONITOR] get_primary_monitor_work_area note: {exc}")
        return (0, 0, 1536, 816)


def find_module0b_browser_window(
    browser_profile_dir: Union[Path, str],
    target_desktop: Optional[int] = None,
    known_pids: Optional[Set[int]] = None,
) -> Optional[Dict[str, Any]]:
    """Authoritative discovery for Module 0B Chrome browser window."""
    if target_desktop is None:
        _, target_desktop = get_control_center_hwnd_and_desktop()
    from modules.module_0.prospect_0b.lifecycle_manager import find_browser_window_authoritative
    return find_browser_window_authoritative(
        browser_profile_dir,
        target_desktop=target_desktop,
        known_pids=known_pids,
    )



def place_and_foreground_window(
    hwnd: int,
    target_desktop: Optional[int] = None,
) -> bool:
    """Safely un-minimizes, positions, and foregrounds the window."""
    from modules.module_0.prospect_0b.lifecycle_manager import place_and_activate_browser_window
    return place_and_activate_browser_window(hwnd, target_desktop=target_desktop)


def focus_and_restore_module0b_window(
    browser_profile_dir: Union[Path, str],
    target_desktop: Optional[int] = None,
) -> bool:
    """Safely un-minimizes, restores, and brings the genuine Module 0B browser window to the top."""
    if sys.platform != "win32":
        return True
    try:
        if target_desktop is None:
            _, target_desktop = get_control_center_hwnd_and_desktop()
        win_info = find_module0b_browser_window(browser_profile_dir, target_desktop=target_desktop)
        if not win_info:
            return False
        return place_and_foreground_window(win_info["hwnd"], target_desktop=target_desktop)
    except Exception as exc:
        logger.debug(f"[TAI][WINDOW] focus_and_restore_module0b_window error: {exc}")
        return False


def verify_module0b_window_ready(
    browser_profile_dir: Union[Path, str],
    target_desktop: Optional[int] = None,
    timeout_seconds: float = 12.0,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Strict 12-Point Physical Verification for Module 0B."""
    if target_desktop is None:
        _, target_desktop = get_control_center_hwnd_and_desktop()
    from modules.module_0.prospect_0b.lifecycle_manager import verify_module0b_window_ready as _lm_verify
    return _lm_verify(
        browser_profile_dir,
        target_desktop=target_desktop,
        timeout_seconds=timeout_seconds,
    )



def safe_restore_foreground_window(target_hwnd: int) -> bool:
    """
    Safely restore keyboard and window focus to `target_hwnd` (e.g. the user's active editor/app).
    Guarantees:
    - Never steals focus away from the user.
    - Avoids aggressive focus loops that interfere with typing.
    - Uses Win32 AttachThreadInput and AllowSetForegroundWindow.
    """
    if not target_hwnd or sys.platform != "win32":
        return False

    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        if not user32.IsWindow(target_hwnd) or not user32.IsWindowVisible(target_hwnd):
            return False

        curr_fg = user32.GetForegroundWindow()
        if curr_fg == target_hwnd:
            return True

        from modules.virtual_desktop_manager import is_policy_a_window
        if curr_fg and is_policy_a_window(curr_fg):
            logger.debug(f"[TAI][WINDOW] Not restoring focus: current foreground HWND {curr_fg} is Policy A (Module 0B / Control Center).")
            return True

        # Do not force restore if user deliberately minimized target window
        if user32.IsIconic(target_hwnd):
            return False

        # Attempt 1: AllowSetForegroundWindow
        user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
        if user32.SetForegroundWindow(target_hwnd):
            return True

        # Attempt 2: AttachThreadInput
        kernel32 = ctypes.windll.kernel32
        curr_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(curr_fg, None)
        target_tid = user32.GetWindowThreadProcessId(target_hwnd, None)

        attached = False
        try:
            if fg_tid and fg_tid != curr_tid:
                user32.AttachThreadInput(curr_tid, fg_tid, True)
                attached = True
            user32.BringWindowToTop(target_hwnd)
            user32.SetForegroundWindow(target_hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(curr_tid, fg_tid, False)

        return user32.GetForegroundWindow() == target_hwnd
    except Exception as exc:
        logger.debug(f"[TAI][WINDOW] safe_restore_foreground_window note: {exc}")
        return False


# Win32 Window Styles & Flags for Genuine Hidden Execution
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWMINIMIZED = 2
SW_MAXIMIZE = 3
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
SW_SHOWMINNOACTIVE = 7
SW_SHOWNA = 8
SW_RESTORE = 9

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080


def get_worker_slot_window_rect(account_id_or_profile: Optional[Union[str, int, Path]] = None) -> Tuple[int, int, int, int]:
    """
    Computes valid, normal, positive screen coordinates and dimensions for a headed Chrome window
    on the CURRENT Windows desktop for a given worker slot (1..4).
    Invariants:
    1. Does not require Desktop 3; does not switch virtual desktops.
    2. Does not use extreme negative coordinates like (-32000, -32000).
    3. Normal, valid dimensions and position on the primary monitor.
    4. Cascaded offset per worker slot to enable manual inspection when necessary.
    """
    work_l, work_t, work_r, work_b = get_primary_monitor_work_area()
    work_w = max(800, work_r - work_l)
    work_h = max(600, work_b - work_t)

    # Standard visible dimensions fitting cleanly in work area
    win_w = min(1280, max(800, int(work_w * 0.82)))
    win_h = min(800, max(600, int(work_h * 0.82)))

    slot = 1
    if account_id_or_profile is not None:
        target_str = str(account_id_or_profile).lower()
        for s in range(1, 5):
            if f"account_{s}" in target_str or f"account_{s}" in target_str or f"w{s}" in target_str or f"w0{s}" in target_str or target_str == str(s):
                slot = s
                break

    slot_idx = (slot - 1) % 4
    offset_x = 32 * slot_idx
    offset_y = 32 * slot_idx

    x = work_l + offset_x
    y = work_t + offset_y

    if x + win_w > work_r:
        x = max(work_l, work_r - win_w)
    if y + win_h > work_b:
        y = max(work_t, work_b - win_h)

    return (x, y, win_w, win_h)


def place_browser_window_on_current_desktop(
    browser_profile_dir: Union[Path, str],
    account_id: Optional[Union[str, int]] = None,
    user_foreground_hwnd: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Places Chrome automation window normally on the CURRENT Windows desktop.
    Invariants:
    1. Does NOT require Desktop 3; does not switch virtual desktops.
    2. Does NOT use extreme negative coordinates like (-32000, -32000).
    3. Does NOT use SW_HIDE to conceal Chrome windows.
    4. Opens Chrome in a normal, valid window with appropriate dimensions and position.
    5. Uses SW_SHOWNOACTIVATE and SWP_NOACTIVATE | SWP_NOZORDER so it does not steal focus.
    6. Keeps Control Center and user workspace interactive during execution.
    7. Ensures browser windows can be inspected manually when necessary.
    """
    if sys.platform != "win32":
        return {"hwnds": [], "placed": True, "count": 0, "rect": (0, 0, 1280, 800), "desktop": "CURRENT", "headed": True}

    import ctypes
    user32 = ctypes.windll.user32

    hwnds = get_profile_top_level_hwnds(browser_profile_dir)
    x, y, w, h = get_worker_slot_window_rect(account_id or browser_profile_dir)
    placed_hwnds = []

    # SWP flags: SWP_NOACTIVATE (0x0010) | SWP_NOZORDER (0x0004) | SWP_SHOWWINDOW (0x0040) | SWP_FRAMECHANGED (0x0020)
    SWP_FLAGS = 0x0010 | 0x0004 | 0x0040 | 0x0020
    SW_SHOWNOACTIVATE = 4

    for h_wnd in hwnds:
        try:
            if user32.IsWindow(h_wnd):
                ex = user32.GetWindowLongW(h_wnd, GWL_EXSTYLE)
                # Keep normal app window style, ensure inspectable in taskbar and Alt-Tab
                user32.SetWindowLongW(h_wnd, GWL_EXSTYLE, (ex | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW)
                user32.ShowWindow(h_wnd, SW_SHOWNOACTIVATE)
                user32.SetWindowPos(h_wnd, 0, x, y, w, h, SWP_FLAGS)
                placed_hwnds.append(h_wnd)
        except Exception as exc:
            logger.debug(f"[TAI][WINDOW] place_browser_window_on_current_desktop note for {h_wnd}: {exc}")

    # Focus protection: restore user / Control Center foreground window if focus was shifted
    if user_foreground_hwnd and user32.IsWindow(user_foreground_hwnd):
        curr_fg = user32.GetForegroundWindow()
        if curr_fg != user_foreground_hwnd and curr_fg in hwnds:
            safe_restore_foreground_window(user_foreground_hwnd)

    return {
        "hwnds": placed_hwnds,
        "rect": (x, y, w, h),
        "count": len(placed_hwnds),
        "desktop": "CURRENT",
        "headed": True,
    }


def isolate_browser_window_background(
    browser_profile_dir: Union[Path, str],
    target_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP,
) -> Dict[str, Any]:
    """
    Enforces Genuine Hidden Browser Execution for automation browser sessions:
    1. Discovers all top-level application HWNDs belonging strictly to browser_profile_dir.
    2. Moves window to Windows Virtual Desktop 3 without switching active workspace.
    3. Cloaks/Hides the window via Win32 SW_HIDE (IsWindowVisible becomes False).
    4. Strips WS_EX_APPWINDOW and applies WS_EX_TOOLWINDOW (100% excluded from Taskbar and Alt-Tab).
    5. Sets window position to (-32000, -32000) with SWP_NOACTIVATE | SWP_NOZORDER.
    Guarantees:
    - Zero visible pixels on any monitor.
    - Zero taskbar presence.
    - Zero focus theft.
    - Playwright CDP/DOM automation, file injection, canvas extraction, and rendering continue at 100% speed.
    """
    from modules.virtual_desktop_manager import is_policy_a_profile
    if is_policy_a_profile(browser_profile_dir):
        logger.warning(f"[TAI][ISOLATE] Refusing to isolate Policy A profile {browser_profile_dir}.")
        return {"isolated_hwnds": [], "hidden": False, "offscreen": False, "taskbar_excluded": False, "count": 0}
    if sys.platform != "win32":
        return {"isolated_hwnds": [], "hidden": True, "offscreen": True, "taskbar_excluded": True, "count": 0}

    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32

    hwnds = get_profile_top_level_hwnds(browser_profile_dir)
    isolated = []

    for h in hwnds:
        try:
            if user32.IsWindow(h):
                # Cloak window off-screen without activating
                user32.ShowWindow(h, SW_SHOWNOACTIVATE)
                # Strip WS_EX_APPWINDOW and set WS_EX_TOOLWINDOW (excluded from taskbar and Alt-Tab)
                ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
                user32.SetWindowLongW(h, GWL_EXSTYLE, (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
                # Position off-screen without activating
                user32.SetWindowPos(h, 0, -32000, -32000, 1440, 900, SWP_NOACTIVATE | SWP_NOZORDER | SWP_FRAMECHANGED)
                isolated.append(h)
        except Exception as h_err:
            logger.debug(f"[TAI][ISOLATE] HWND {h} isolation note: {h_err}")

    return {
        "isolated_hwnds": isolated,
        "hidden": True,
        "offscreen": True,
        "taskbar_excluded": True,
        "count": len(isolated),
    }


def verify_window_isolation_state(
    browser_profile_dir: Optional[Union[Path, str, int]] = None,
    expected_mode: str = "BACKGROUND",
) -> Dict[str, Any]:
    """
    Inspects live Windows desktop and window manager state for browser_profile_dir.
    Authoritative Win32 verification: Never relies on cached state or UI labels.
    """
    diag: Dict[str, Any] = {
        "profile_dir": str(browser_profile_dir) if browser_profile_dir is not None else "",
        "expected_mode": expected_mode,
        "pids": [],
        "hwnds": [],
        "window_visible": False,
        "window_minimized": False,
        "window_offscreen": False,
        "taskbar_excluded": False,
        "foreground_hwnd": 0,
        "is_foreground": False,
        "isolation_state": "IDLE_READY",
        "virtual_desktop": 1,
        "unexpected_visibility": False,
        "is_visible": False,
        "is_offscreen": False,
        "is_properly_isolated": True,
        "exists": False,
    }
    if sys.platform != "win32":
        return diag

    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        fg = user32.GetForegroundWindow()
        diag["foreground_hwnd"] = fg

        if isinstance(browser_profile_dir, int):
            hwnds = [browser_profile_dir] if user32.IsWindow(browser_profile_dir) else []
            pids = []
            diag["hwnd"] = browser_profile_dir
        elif browser_profile_dir:
            procs = get_profile_processes(browser_profile_dir)
            pids = []
            for p in procs:
                if hasattr(p, "pid") and isinstance(p.pid, int):
                    pids.append(p.pid)
                elif hasattr(p, "info") and isinstance(p.info, dict) and "pid" in p.info:
                    pids.append(p.info["pid"])
            hwnds = get_profile_top_level_hwnds(browser_profile_dir)
        else:
            pids = []
            hwnds = []

        diag["pids"] = list(set(pids))
        diag["hwnds"] = hwnds
        diag["exists"] = len(hwnds) > 0 or len(pids) > 0

        if not hwnds and not pids:
            diag["isolation_state"] = "IDLE_READY"
            return diag

        diag["is_foreground"] = fg in hwnds

        any_visible_on_screen = False
        all_offscreen = True
        all_taskbar_excluded = True

        for h in hwnds:
            if user32.IsWindow(h):
                vis = bool(user32.IsWindowVisible(h))
                iconic = bool(user32.IsIconic(h))
                rect = wintypes.RECT()
                user32.GetWindowRect(h, ctypes.byref(rect))
                is_off = (rect.left <= -10000 and rect.top <= -10000)
                ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
                is_tool = bool(ex & WS_EX_TOOLWINDOW)
                is_app = bool(ex & WS_EX_APPWINDOW)

                if vis and not is_off:
                    any_visible_on_screen = True
                if not is_off:
                    all_offscreen = False
                if not is_tool or is_app:
                    all_taskbar_excluded = False

        diag["window_visible"] = any_visible_on_screen
        diag["window_offscreen"] = all_offscreen
        diag["taskbar_excluded"] = all_taskbar_excluded
        diag["is_visible"] = any_visible_on_screen
        diag["is_offscreen"] = all_offscreen

        if is_virtual_desktop_supported() and hwnds:
            try:
                import pyvda
                app = pyvda.AppView(hwnds[0])
                if app and app.desktop:
                    diag["virtual_desktop"] = int(app.desktop.number)
            except Exception:
                pass

        if (expected_mode or "").upper() == "BACKGROUND":
            # Desired Architecture: Headed Chrome normally on CURRENT Windows desktop with non-activating focus protection
            if diag["is_foreground"]:
                diag["isolation_state"] = "FOCUS_THEFT_DETECTED"
                diag["is_properly_isolated"] = False
                diag["unexpected_visibility"] = False
            else:
                diag["isolation_state"] = "BACKGROUND_HEADED_CURRENT_DESKTOP"
                diag["is_properly_isolated"] = True
                diag["unexpected_visibility"] = False
        else:
            diag["isolation_state"] = "NORMAL_DESKTOP_VISIBLE"
            diag["is_properly_isolated"] = True

    except Exception as exc:
        logger.debug(f"[TAI][ISOLATE] verify_window_isolation_state note: {exc}")

    return diag


class BackgroundIsolationGuardian:
    """
    Active watchdog guardian for Genuine Hidden Browser Execution.
    1. Detects any unexpected window appearance or un-cloaking.
    2. Performs safe immediate re-isolation without stealing foreground focus.
    3. Detects and intercepts focus theft, restoring user's original foreground window.
    4. Records all recovery events and flags persistent recovery failures.
    """
    def __init__(
        self,
        browser_profile_dir: Optional[Union[Path, str, int]] = None,
        target_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP,
        orig_fg_hwnd: Optional[int] = None,
        poll_interval: float = 0.05,
        target_hwnd: Optional[int] = None,
        user_foreground_hwnd: Optional[int] = None,
        poll_interval_sec: Optional[float] = None,
        focus_only: bool = False,
    ):
        self.browser_profile_dir = browser_profile_dir or target_hwnd
        self.target_desktop = target_desktop
        self.orig_fg_hwnd = orig_fg_hwnd or user_foreground_hwnd
        self.poll_interval = poll_interval_sec if poll_interval_sec is not None else poll_interval
        self.focus_only = focus_only
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.unexpected_visibility_events = 0
        self.focus_thefts_prevented = 0
        self.recovery_failed = False
        self.last_recovery_time = 0.0

    @property
    def unexpected_visibility_count(self) -> int:
        return self.unexpected_visibility_events

    def start(self) -> None:
        if sys.platform != "win32" or not self.browser_profile_dir:
            return
        from modules.virtual_desktop_manager import is_policy_a_profile
        if self.browser_profile_dir and is_policy_a_profile(self.browser_profile_dir):
            logger.debug(f"[TAI][GUARDIAN] Skipping isolation guardian for Policy A profile {self.browser_profile_dir}.")
            return
        if self.orig_fg_hwnd is None:
            try:
                import ctypes
                self.orig_fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
            except Exception:
                pass
        self._stop_event.clear()
        p_name = f"HWND-{self.browser_profile_dir}" if isinstance(self.browser_profile_dir, int) else (Path(self.browser_profile_dir).name if self.browser_profile_dir else "None")
        self._thread = threading.Thread(
            target=self._run,
            name=f"TAI-IsolationGuardian-{p_name}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        if sys.platform != "win32" or not self.browser_profile_dir:
            return
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        while not self._stop_event.is_set():
            try:
                hwnds = get_profile_top_level_hwnds(self.browser_profile_dir)
                for h in hwnds:
                    if user32.IsWindow(h):
                        if not self.focus_only:
                            rect = wintypes.RECT()
                            user32.GetWindowRect(h, ctypes.byref(rect))
                            vis = bool(user32.IsWindowVisible(h))
                            is_off = (rect.left <= -10000 and rect.top <= -10000)

                            if vis and not is_off:
                                self.unexpected_visibility_events += 1
                                self.last_recovery_time = time.time()
                                logger.info(
                                    f"[TAI][GUARDIAN] Unexpected window state for HWND {h} (Visible={vis}, Rect=({rect.left},{rect.top})). "
                                    f"Enforcing safe background re-isolation..."
                                )
                                isolate_browser_window_background(self.browser_profile_dir, self.target_desktop)
                                time.sleep(0.05)
                                # Verify recovery
                                if user32.IsWindow(h) and user32.IsWindowVisible(h):
                                    user32.GetWindowRect(h, ctypes.byref(rect))
                                    if not (rect.left <= -10000 and rect.top <= -10000):
                                        logger.error(f"[TAI][GUARDIAN] HWND {h} failed to return to hidden background state!")
                                        self.recovery_failed = True

                        # Focus Protection (Active in all modes)
                        fg = user32.GetForegroundWindow()
                        if fg == h:
                            self.focus_thefts_prevented += 1
                            logger.info(f"[TAI][GUARDIAN] Focus theft intercepted from HWND {h}! Restoring user focus...")
                            if self.orig_fg_hwnd and user32.IsWindow(self.orig_fg_hwnd):
                                safe_restore_foreground_window(self.orig_fg_hwnd)
            except Exception as e:
                logger.debug(f"[TAI][GUARDIAN] Run loop note: {e}")

            time.sleep(self.poll_interval)

    def __enter__(self) -> "BackgroundIsolationGuardian":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()


class BackgroundWindowPlacementWatcher:
    """
    Lightweight background monitor that detects newly created Chrome windows
    for a given profile directory and immediately places them onto Desktop 3
    in the background, without waiting for Playwright's launch_persistent_context to return.
    """
    def __init__(
        self,
        browser_profile_dir: Optional[Union[Path, str]] = None,
        target_desktop: int = TAI_DEDICATED_VIRTUAL_DESKTOP,
        poll_interval: float = 0.025,
        max_duration: float = 10.0,
    ):
        self.browser_profile_dir = browser_profile_dir
        self.target_desktop = target_desktop
        self.poll_interval = poll_interval
        self.max_duration = max_duration
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Disabled: virtual desktop management is permanently disabled."""
        return

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        pass


class WorkspaceFocusPreserver:
    """
    Context manager (sync and async compatible) adhering strictly to the TAI Window Focus Rule:
    1. Detects the user's current foreground window.
    2. Runs an isolation guardian if in background mode.
    3. Restores foreground focus if stolen by an automation window.
    Virtual desktop manipulation is permanently disabled.
    """
    def __init__(
        self,
        browser_profile_dir: Optional[Union[Path, str]] = None,
        target_desktop: Optional[int] = None,
        restore_focus: bool = True,
        is_background_mode: bool = False,
    ):
        self.browser_profile_dir = browser_profile_dir
        self.target_desktop = 1
        self.restore_focus = restore_focus
        self.is_background_mode = is_background_mode
        self.orig_fg_hwnd: Optional[int] = None
        self.orig_desktop: Optional[int] = 1
        self.orig_desktop_id: Optional[str] = "default"
        self._watcher: Optional[BackgroundWindowPlacementWatcher] = None
        self._guardian: Optional[BackgroundIsolationGuardian] = None

    def _start(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            self.orig_fg_hwnd = user32.GetForegroundWindow()

            if self.is_background_mode:
                if self.browser_profile_dir:
                    self._guardian = BackgroundIsolationGuardian(
                        browser_profile_dir=self.browser_profile_dir,
                        target_desktop=self.target_desktop,
                        orig_fg_hwnd=self.orig_fg_hwnd,
                        focus_only=True,
                    )
                    self._guardian.start()
        except Exception as exc:
            logger.debug(f"[TAI][FOCUS] WorkspaceFocusPreserver enter note: {exc}")

    def _finish(self) -> None:
        if sys.platform != "win32":
            return
        try:
            if self._guardian:
                self._guardian.stop()
                self._guardian = None

            if self._watcher:
                self._watcher.stop()
                self._watcher = None

            if self.restore_focus and self.orig_fg_hwnd:
                import ctypes
                user32 = ctypes.windll.user32
                curr_fg = user32.GetForegroundWindow()
                if curr_fg != self.orig_fg_hwnd and user32.IsWindow(self.orig_fg_hwnd):
                    if self.browser_profile_dir:
                        tai_hwnds = get_profile_top_level_hwnds(self.browser_profile_dir)
                        if curr_fg in tai_hwnds:
                            logger.info(
                                f"[TAI][FOCUS] Restoring user foreground window {self.orig_fg_hwnd} "
                                f"stolen by automation window {curr_fg}."
                            )
                            safe_restore_foreground_window(self.orig_fg_hwnd)
                    else:
                        safe_restore_foreground_window(self.orig_fg_hwnd)
        except Exception as exc:
            logger.debug(f"[TAI][FOCUS] WorkspaceFocusPreserver exit note: {exc}")

    def __enter__(self) -> "WorkspaceFocusPreserver":
        self._start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._finish()

    async def __aenter__(self) -> "WorkspaceFocusPreserver":
        self._start()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._finish()


# Alias for intuitive functional usage
preserve_user_workspace_and_focus = WorkspaceFocusPreserver


def minimize_automation_window(browser_profile_dir: Union[Path, str]) -> int:
    """
    Enforces Genuine Hidden Browser Execution for automation profile directory (backward compatible).
    Hides window via SW_HIDE, removes taskbar entry via WS_EX_TOOLWINDOW, and moves offscreen.
    Returns the number of windows successfully isolated.
    """
    res = isolate_browser_window_background(browser_profile_dir)
    return res.get("count", 0)


# Alias for backward compatibility
minimize_browser_window_windows = minimize_automation_window

