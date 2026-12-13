"""
modules/control_center/desktop_launcher.py
=========================================
Authoritative Desktop Application Launcher & Lifecycle Supervisor for TAI Control Center.

Lifecycle Architecture:
`tai` launcher (Parent process)
    |
    +--> Control Center server (Background HTTP daemon)
    |
    +--> Chrome/Edge Control Center app window (Native window)

Guarantees:
1. Launches Control Center server and standalone desktop application window (Edge/Chrome app mode).
2. Establishes explicit parent/child supervisory lifecycle:
   Launcher monitors Control Center app window and server lifecycle.
3. Tracks explicit ownership metadata:
   - launcher_pid
   - server_pid
   - server_instance_id
   - browser_pid
   - browser_hwnds
   - launch_timestamp
4. Lifecycle states:
   - CONTROL_CENTER_OPEN
   - CONTROL_CENTER_CLOSING
   - SERVER_STOPPING
   - LAUNCHER_EXITING
5. Window Closure Detection:
   - Monitors HWND validity (win32gui.IsWindow) and browser process state.
   - When the Control Center window is closed, detects disappearance, stops owned server, and exits launcher automatically.
6. Idempotent shutdown:
   - Browser closes first -> server stopped -> launcher exits.
   - Server dies first -> browser closed -> launcher exits.
   - Ctrl+C in CMD -> browser stopped -> server stopped -> launcher exits.
7. Focuses existing instance if already open.
8. NEVER terminates unrelated CMD, Chrome, or Python processes.
"""

from __future__ import annotations

import datetime
import importlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

_BOOTSTRAP_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_BOOTSTRAP_ROOT) not in sys.path:
    sys.path.insert(0, str(_BOOTSTRAP_ROOT))

_FALLBACK_LOG_DIR = _BOOTSTRAP_ROOT / "logs"
_FALLBACK_LOG_PATH = _FALLBACK_LOG_DIR / "launcher.log"


def _write_fallback_startup_log(level: str, message: str) -> None:
    """Write startup diagnostics using stdlib only so early/dependency failures are always logged."""
    try:
        _FALLBACK_LOG_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(_FALLBACK_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] [{level}] {message}\n")
    except Exception:
        pass


def _show_early_fatal_error(title: str, message: str) -> None:
    _write_fallback_startup_log("ERROR", f"[STARTUP_ERROR] {title}: {message}")
    try:
        print(f"\n[!] {title}: {message}\nDetails logged to: {_FALLBACK_LOG_PATH}", file=sys.stderr)
    except Exception:
        pass
    if sys.platform == "win32" and not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("CI"):
        try:
            is_gui = not sys.stdin or not hasattr(sys.stdin, "isatty") or not sys.stdin.isatty() or "pythonw" in sys.executable.lower()
            if is_gui:
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, message, f"TAI Startup Error — {title}", 0x10 | 0x00)
        except Exception:
            pass


try:
    from loguru import logger
    from modules.config import PROJECT_ROOT, resolve_gui_python_executable
    from modules.control_center.instance_lock import (
        acquire_instance_ownership,
        release_instance_ownership,
        get_instance_ownership_info,
    )
except Exception as _bootstrap_exc:
    _tb = traceback.format_exc()
    _show_early_fatal_error(
        "Missing Dependency or Import Error",
        f"Failed to initialize TAI Control Center modules: {_bootstrap_exc}\n\n{_tb}",
    )
    if __name__ == "__main__":
        sys.exit(1)
    raise

# Configure persistent file logging for Control Center desktop launcher
_LAUNCHER_LOG_DIR = PROJECT_ROOT / "logs"
_LAUNCHER_LOG_DIR.mkdir(parents=True, exist_ok=True)
_LAUNCHER_LOG_PATH = _LAUNCHER_LOG_DIR / "launcher.log"
_SERVER_STARTUP_LOG_PATH = _LAUNCHER_LOG_DIR / "control_center_server.log"

try:
    logger.add(
        str(_LAUNCHER_LOG_PATH),
        rotation="10 MB",
        retention="7 days",
        level="DEBUG",
        encoding="utf-8",
        enqueue=True,
    )
except Exception:
    pass


REQUIRED_STARTUP_PACKAGES: Tuple[Tuple[str, str], ...] = (
    ("loguru", "loguru"),
    ("psutil", "psutil"),
    ("PIL", "Pillow"),
)


def validate_startup_dependencies(
    required_packages: Tuple[Tuple[str, str], ...] = REQUIRED_STARTUP_PACKAGES,
) -> Tuple[bool, str]:
    """Verify core runtime Python packages required to start TAI Control Center."""
    missing: List[str] = []
    for mod_name, pip_name in required_packages:
        try:
            importlib.import_module(mod_name)
        except Exception as exc:
            missing.append(f"{pip_name} ({exc})")
    if missing:
        pkg_list = ", ".join(missing)
        return (
            False,
            f"Missing required Python dependencies: {pkg_list}.\n"
            f"Install missing packages in '{sys.executable}' (e.g., `python -m pip install -r requirements.txt`).",
        )
    return True, "DEPENDENCIES_OK"


# ---------------------------------------------------------------------------
# Lifecycle States & Ownership Data Models
# ---------------------------------------------------------------------------

class LauncherLifecycleState(str, Enum):
    """Explicit lifecycle states for the TAI Control Center desktop launcher."""
    CONTROL_CENTER_OPEN = "CONTROL_CENTER_OPEN"
    CONTROL_CENTER_CLOSING = "CONTROL_CENTER_CLOSING"
    SERVER_STOPPING = "SERVER_STOPPING"
    LAUNCHER_EXITING = "LAUNCHER_EXITING"


@dataclass
class ControlCenterOwnership:
    """Authoritative ownership contract tracking launcher, server, browser, and OIS Gatekeeper processes."""
    launcher_pid: int
    server_pid: Optional[int] = None
    server_instance_id: Optional[str] = None
    browser_pid: Optional[int] = None
    browser_hwnds: List[int] = field(default_factory=list)
    launch_timestamp: float = field(default_factory=time.time)
    owns_server: bool = False
    owns_browser: bool = False
    state: LauncherLifecycleState = LauncherLifecycleState.CONTROL_CENTER_OPEN
    # Optional OIS Integration Lifecycle & Ownership Invariants
    ois_pid: Optional[int] = None
    owns_ois: bool = False
    ois_required: bool = False
    ois_verified: bool = False
    ois_scan_health: Optional[str] = None
    outreach_eligible: bool = True
    ois_gatekeeper_state: str = "DISCONNECTED"
    ois_optional_status_text: str = "OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY"
    ois_last_error: Optional[str] = None
    ois_retry_after: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "launcher_pid": self.launcher_pid,
            "server_pid": self.server_pid,
            "server_instance_id": self.server_instance_id,
            "browser_pid": self.browser_pid,
            "browser_hwnds": self.browser_hwnds,
            "launch_timestamp": self.launch_timestamp,
            "owns_server": self.owns_server,
            "owns_browser": self.owns_browser,
            "state": self.state.value if isinstance(self.state, LauncherLifecycleState) else str(self.state),
            "ois_pid": self.ois_pid,
            "owns_ois": self.owns_ois,
            "ois_required": self.ois_required,
            "ois_verified": self.ois_verified,
            "ois_scan_health": self.ois_scan_health,
            "outreach_eligible": self.outreach_eligible,
            "ois_gatekeeper_state": self.ois_gatekeeper_state,
            "ois_optional_status_text": self.ois_optional_status_text,
            "ois_last_error": self.ois_last_error,
            "ois_retry_after": self.ois_retry_after,
        }


# ---------------------------------------------------------------------------
# Platform & Window Helpers
# ---------------------------------------------------------------------------

def _find_desktop_browser_executable() -> Optional[str]:
    """Locate Microsoft Edge or Google Chrome executable on Windows."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def get_running_profile_pids(profile_dir: Path) -> List[int]:
    """Find PIDs of any running browser processes using our dedicated profile dir."""
    pids = []
    if sys.platform != "win32":
        return pids

    try:
        import psutil
        prof_key = str(profile_dir).lower()
        for p in psutil.process_iter(["pid", "name"]):
            try:
                name = (p.info.get("name") or "").lower()
                if not ("msedge" in name or "chrome" in name or "chromium" in name):
                    continue
                cmdline = p.cmdline() if callable(getattr(p, "cmdline", None)) else (p.info.get("cmdline") or [])
                cmd = " ".join(cmdline).lower()
                if prof_key in cmd:
                    pids.append(p.info["pid"])
            except Exception:
                pass
    except Exception:
        pass
    return pids


def find_control_center_hwnds(pids: Optional[List[int]] = None) -> List[int]:
    """
    Locates top-level visible window handles (HWNDs) for the Control Center.
    Matches top-level visible application windows with 'TAI Control Center' or 'TAI Studio' in title.
    """
    if sys.platform != "win32":
        return []

    found_hwnds: List[int] = []
    try:
        import win32gui
        import win32process
        import win32service
        import win32con

        def _enum_cb(hwnd: int, _: Any) -> bool:
            try:
                if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
                    return True
                if win32gui.GetParent(hwnd) != 0:
                    return True
                title = win32gui.GetWindowText(hwnd) or ""
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                
                is_title_match = any(k in title for k in ("TAI Control Center", "TAI Studio", "AI Thumbnail Studio"))
                cls_name = win32gui.GetClassName(hwnd) if win32gui.IsWindow(hwnd) else ""
                is_pid_match = bool(pid and pids and pid in pids and (
                    any(k in title for k in ("TAI", "Control Center", "127.0.0.1", "8765", "Thumbnail"))
                    or cls_name in ("Chrome_WidgetWin_1", "Chrome_WidgetWin_0")
                ))
                
                if (is_title_match or is_pid_match) and win32gui.GetWindowTextLength(hwnd) >= 0:
                    try:
                        rect = win32gui.GetWindowRect(hwnd)
                        if (rect[2] - rect[0]) > 100 and (rect[3] - rect[1]) > 100:
                            found_hwnds.append(hwnd)
                    except Exception:
                        found_hwnds.append(hwnd)
            except Exception:
                pass
            return True

        try:
            win32gui.EnumWindows(_enum_cb, None)
        except Exception:
            pass

        if not found_hwnds:
            try:
                hdesk = win32service.OpenDesktop("Default", 0, False, win32con.GENERIC_ALL)
                if hdesk:
                    win32gui.EnumDesktopWindows(hdesk, _enum_cb, None)
            except Exception:
                pass
    except Exception as exc:
        logger.debug(f"[CONTROL_CENTER] HWND lookup note: {exc}")

    return found_hwnds


def focus_existing_control_center_window(pids: List[int]) -> bool:
    """
    Search for an existing visible Control Center application window.
    If found, restore if minimized, bring to foreground, and focus it.
    Uses Win32 AttachThreadInput and Alt-key unlock sequence to bypass foreground restrictions.
    """
    if sys.platform != "win32":
        return False

    try:
        import win32gui
        import win32process
        import win32con
        import win32api
        import ctypes

        found_hwnds = [h for h in find_control_center_hwnds(pids) if win32gui.IsWindow(h)]
        if not found_hwnds:
            return False

        target = found_hwnds[0]
        logger.info(f"[CONTROL_CENTER] TAI Control Center window located (HWND: {target}). Activating foreground.")

        # 1. Un-minimize if minimized
        try:
            if win32gui.IsIconic(target):
                win32gui.ShowWindow(target, win32con.SW_RESTORE)
            else:
                win32gui.ShowWindow(target, win32con.SW_SHOW)
        except Exception:
            pass

        # 2. AttachThreadInput dance to bypass Windows foreground restrictions
        target_thread, target_pid = win32process.GetWindowThreadProcessId(target)
        fg_hwnd = win32gui.GetForegroundWindow()
        fg_thread, fg_pid = win32process.GetWindowThreadProcessId(fg_hwnd)
        curr_thread = win32api.GetCurrentThreadId()

        try:
            ctypes.windll.user32.AllowSetForegroundWindow(target_pid)
        except Exception:
            pass

        attached_fg = False
        attached_curr = False
        if fg_thread and fg_thread != target_thread:
            try:
                attached_fg = bool(ctypes.windll.user32.AttachThreadInput(fg_thread, target_thread, True))
            except Exception:
                pass
        if curr_thread and curr_thread != target_thread:
            try:
                attached_curr = bool(ctypes.windll.user32.AttachThreadInput(curr_thread, target_thread, True))
            except Exception:
                pass

        try:
            ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)  # VK_MENU down
            try:
                win32gui.BringWindowToTop(target)
            except Exception:
                pass
            try:
                win32gui.SetForegroundWindow(target)
            except Exception:
                pass
            try:
                win32gui.SetActiveWindow(target)
            except Exception:
                pass
            try:
                win32gui.SetFocus(target)
            except Exception:
                pass
            ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)  # VK_MENU up
        finally:
            if attached_fg:
                try:
                    ctypes.windll.user32.AttachThreadInput(fg_thread, target_thread, False)
                except Exception:
                    pass
            if attached_curr:
                try:
                    ctypes.windll.user32.AttachThreadInput(curr_thread, target_thread, False)
                except Exception:
                    pass

        # 3. Fallback switch if needed
        time.sleep(0.05)
        try:
            if win32gui.GetForegroundWindow() != target:
                ctypes.windll.user32.SwitchToThisWindow(target, True)
        except Exception:
            pass

        return True
    except Exception as exc:
        logger.debug(f"[CONTROL_CENTER] Foreground activation note: {exc}")
        return False


def _cleanup_stale_profile_locks(profile_dir: Path) -> None:
    """Clean up stale Chromium lock files left behind by previous crashes."""
    for lock_name in ("lockfile", "SingletonLock", "SingletonCookie", "SingletonSocket"):
        lock_p = profile_dir / lock_name
        if lock_p.exists():
            try:
                if lock_p.is_file() or lock_p.is_symlink():
                    lock_p.unlink(missing_ok=True)
                elif lock_p.is_dir():
                    import shutil
                    shutil.rmtree(lock_p, ignore_errors=True)
            except Exception:
                pass


def _terminate_stale_profile_browser_processes(profile_dir: Path) -> List[int]:
    """
    Safely terminate orphaned browser processes specifically belonging to control_center_profile
    when NO top-level Control Center window exists.
    NEVER touches user Chrome/Edge processes, Gemini workers, or Module 0B.
    """
    terminated: List[int] = []
    if sys.platform != "win32":
        return terminated
    pids = get_running_profile_pids(profile_dir)
    curr_pid = os.getpid()
    for pid in pids:
        if pid == curr_pid:
            continue
        try:
            import psutil
            if psutil.pid_exists(pid):
                p = psutil.Process(pid)
                cmdline = p.cmdline() if callable(getattr(p, "cmdline", None)) else (p.info.get("cmdline") or [])
                cmd = " ".join(cmdline).lower()
                if str(profile_dir).lower() in cmd:
                    logger.info(f"[CONTROL_CENTER] Terminating orphaned browser process PID {pid} for {profile_dir.name}")
                    p.kill()
                    terminated.append(pid)
        except Exception:
            pass

    for _ in range(10):
        remaining = get_running_profile_pids(profile_dir)
        if not remaining:
            break
        time.sleep(0.05)
    return terminated


def _terminate_stale_server_on_port(port: int = 8765) -> None:
    """Terminate any orphaned server process listening on the target port."""
    if sys.platform != "win32":
        return
    self_pid = os.getpid()
    saw_self_listener = False
    psutil_inspected = False
    try:
        import psutil
        psutil_inspected = True
        killed_pids: set[int] = set()
        for conn in psutil.net_connections(kind="tcp"):
            laddr = getattr(conn, "laddr", None)
            if not laddr or getattr(laddr, "port", None) != port:
                continue
            conn_status = getattr(conn, "status", None)
            listen_status = getattr(psutil, "CONN_LISTEN", None)
            if isinstance(conn_status, str) and isinstance(listen_status, str) and conn_status != listen_status:
                continue
            if not conn.pid:
                continue
            if conn.pid == self_pid:
                saw_self_listener = True
                continue
            if conn.pid not in killed_pids:
                killed_pids.add(conn.pid)
                try:
                    p = psutil.Process(conn.pid)
                    logger.info(f"[CONTROL_CENTER] Terminating orphaned server process PID {conn.pid} on port {port}")
                    p.kill()
                except Exception:
                    pass
        # Wait up to 0.5s for port to be released
        if killed_pids:
            for _ in range(10):
                if not _is_port_in_use(port=port):
                    break
                time.sleep(0.05)
    except Exception as exc:
        psutil_inspected = False
        logger.debug(f"[CONTROL_CENTER] psutil error terminating stale server on port {port}: {exc}")

    # Fallback via PowerShell only if psutil could not inspect or another process still listens (never self_pid)
    if _is_port_in_use(port=port) and not (psutil_inspected and saw_self_listener):
        try:
            ps_script = (
                f"Get-NetTCPConnection -LocalPort {int(port)} -State Listen -ErrorAction SilentlyContinue "
                f"| Select-Object -ExpandProperty OwningProcess -Unique "
                f"| Where-Object {{ $_ -gt 0 -and $_ -ne {self_pid} }} "
                f"| ForEach-Object {{ Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }}"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
            )
            for _ in range(5):
                if not _is_port_in_use(port=port):
                    break
                time.sleep(0.05)
        except Exception:
            pass


def _is_port_in_use(host: str = "127.0.0.1", port: int = 8765) -> bool:
    """Checks if a TCP port is currently bound and listening."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.2)
    try:
        return sock.connect_ex((host, port)) == 0
    finally:
        sock.close()


def _probe_tai_server_status(
    host: str = "127.0.0.1", port: int = 8765, timeout: float = 1.5, *, startup_only: bool = False,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Verify the TAI listener. A freshly spawned server only needs to serve the shell."""
    path = "/api/launcher/ready" if startup_only else "/api/status"
    status_url = f"http://{host}:{port}{path}"
    try:
        req = urllib.request.Request(status_url, headers={"User-Agent": "TAI-Launcher"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.getcode() != 200:
                return False, None, f"HTTP_{resp.getcode()}"
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and ("server_instance_id" in data or "pipeline_run_state" in data):
                return True, data, "TAI_SERVER_OK"
            return False, data if isinstance(data, dict) else None, "NON_TAI_HTTP_RESPONSE"
    except Exception as exc:
        return False, None, str(exc)


def _describe_listening_process_on_port(port: int, host: str = "127.0.0.1") -> Tuple[Optional[int], str, bool]:
    """Inspect PID and executable/cmdline of any listener on target port without terminating it."""
    pid = _get_listening_pid_on_port(port, host)
    if not pid:
        return None, "UNKNOWN", False
    try:
        import psutil
        proc = psutil.Process(pid)
        name = proc.name() or "unknown"
        cmdline = " ".join(proc.cmdline() or [])
        is_tai = "modules.control_center.server" in cmdline.lower()
        desc = f"{name} (PID {pid})"
        return pid, desc, is_tai
    except Exception:
        return pid, f"PID {pid}", False


def _read_recent_server_log(max_lines: int = 25) -> str:
    if _SERVER_STARTUP_LOG_PATH.exists():
        try:
            lines = _SERVER_STARTUP_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-max_lines:])
        except Exception:
            pass
    return ""


# ---------------------------------------------------------------------------
# OIS Gatekeeper Configuration & Lifecycle Helpers
# ---------------------------------------------------------------------------

DEFAULT_OIS_DIR = Path(os.getenv("TAI_OIS_DIR", str(PROJECT_ROOT.parent / "TAI - OIS")))
DEFAULT_OIS_BACKEND_DIR = Path(os.getenv("TAI_OIS_BACKEND_DIR", str(DEFAULT_OIS_DIR / "ois" / "backend")))
DEFAULT_OIS_PYTHON_EXE = Path(os.getenv("TAI_OIS_PYTHON_EXE", str(DEFAULT_OIS_BACKEND_DIR / "venv" / "Scripts" / "python.exe")))
DEFAULT_OIS_HOST = os.getenv("TAI_OIS_HOST", "127.0.0.1")
DEFAULT_OIS_PORT = int(os.getenv("TAI_OIS_PORT", "8000"))
DEFAULT_OIS_READINESS_TIMEOUT = float(os.getenv("TAI_OIS_READINESS_TIMEOUT", "15.0"))
DEFAULT_OIS_STARTUP_LOG = Path(os.getenv("TAI_OIS_STARTUP_LOG", str(PROJECT_ROOT / "logs" / "ois_startup.log")))


def _get_recent_ois_log(log_path: Path, max_lines: int = 25) -> str:
    """Read recent lines from OIS startup log file for actionable diagnostic reporting."""
    if log_path.exists():
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-max_lines:])
        except Exception:
            pass
    return ""


def _get_listening_pid_on_port(port: int, host: str = "127.0.0.1") -> Optional[int]:
    """Finds the PID of the process listening on a given TCP port."""
    if sys.platform != "win32":
        return None
    try:
        import psutil
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == "LISTEN" and conn.laddr.port == port:
                if conn.pid:
                    return conn.pid
    except Exception:
        pass
    try:
        cmd = f'powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -First 1"'
        res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=2.0)
        out = res.stdout.strip()
        if out.isdigit():
            return int(out)
    except Exception:
        pass
    return None


def _verify_ois_identity(
    host: str = DEFAULT_OIS_HOST,
    port: int = DEFAULT_OIS_PORT,
    deadline_seconds: Optional[float] = None,
    force: bool = False,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Verifies that the service on host:port is genuinely the TAI OIS Gatekeeper
    using the centralized OISClient (bounded /health + authoritative /api/v1/gatekeeper/status).
    Never requests root '/'.
    Never fabricates verification or marks Gatekeeper READY on HTTP 429 or /health 200 alone.
    Returns (is_verified, reason, status_data).
    """
    from modules.ois_client import GatekeeperState, get_ois_client

    client = get_ois_client(base_url=f"http://{host}:{port}")
    res = client.verify_startup_gatekeeper(
        deadline_seconds=deadline_seconds or 5.0,
        include_api_health=False,
        force=force,
        max_status_attempts=2,
    )
    if res.get("verified") and res.get("gatekeeper_state") == GatekeeperState.READY.value:
        return True, "OIS_GATEKEEPER_VERIFIED", res.get("gatekeeper_status", {})

    err_payload: Dict[str, Any] = dict(res.get("gatekeeper_status") or {})
    err_payload.setdefault("gatekeeper_state", res.get("gatekeeper_state", GatekeeperState.UNVERIFIED.value))
    if res.get("error"):
        err_payload.setdefault("error", res.get("error"))
    if res.get("error_category"):
        err_payload.setdefault("error_category", res.get("error_category"))
    if res.get("retry_after") is not None:
        err_payload.setdefault("retry_after", res.get("retry_after"))
    return False, str(res.get("reason") or "GATEKEEPER_ENDPOINT_UNRESPONSIVE"), err_payload


def _ois_get_json(url: str, timeout: float = 2.0, max_retries: int = 3) -> Tuple[Optional[int], Optional[Dict[str, Any]], str]:
    """Helper to fetch JSON from OIS with Retry-After and bounded exponential backoff with jitter."""
    from modules.ois_client import compute_backoff_with_jitter, parse_retry_after

    for att in range(max(1, max_retries)):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "TAI-Launcher"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = resp.getcode()
                data = json.loads(resp.read().decode("utf-8"))
                return code, data, ""
        except urllib.error.HTTPError as h_err:
            if h_err.code == 429:
                ra, from_hdr = parse_retry_after(getattr(h_err, "headers", None), max_delay=10.0)
                delay = ra if (ra is not None and ra > 0) else compute_backoff_with_jitter(att, base_delay=1.0, max_delay=10.0)
                logger.warning(
                    f"[OIS_RATE_LIMIT] event=HTTP_429 endpoint={url} retry_after={delay:.2f}s retry_after_header={from_hdr}"
                )
                if att < max_retries - 1:
                    time.sleep(delay)
                    continue
            return h_err.code, None, f"HTTP_{h_err.code}"
        except Exception as exc:
            return None, None, str(exc)
    return None, None, "RETRIES_EXHAUSTED"


def _check_ois_health_and_sync(
    host: str = DEFAULT_OIS_HOST,
    port: int = DEFAULT_OIS_PORT,
    force: bool = False,
) -> Tuple[bool, bool, str, Dict[str, Any]]:
    """
    Examines /health, /api/v1/health, and /api/v1/gatekeeper/status via the centralized OISClient.
    Requires healthy database AND verified Gatekeeper READY status.
    Never marks Gatekeeper healthy/ready based solely on HTTP 200 from /health.
    Returns (is_healthy, is_all_synced, reason, details).
    """
    from modules.ois_client import GatekeeperState, get_ois_client

    client = get_ois_client(base_url=f"http://{host}:{port}")
    details: Dict[str, Any] = {}

    # 1 & 2. Check /health and /api/v1/health (reuses cached /health if valid)
    health_res = client.check_health(force=force, include_api_health=True, retry_on_429=True, max_attempts=2)
    if health_res.get("data"):
        details["root_health"] = health_res["data"]
    if health_res.get("api_health"):
        details["api_health"] = health_res["api_health"]

    if not health_res.get("health_ok"):
        details["gatekeeper_state"] = health_res.get("state", GatekeeperState.UNAVAILABLE.value)
        if health_res.get("retry_after") is not None:
            details["retry_after"] = health_res["retry_after"]
        return False, False, str(health_res.get("error") or "Health check failed"), details

    # 3. Check authoritative /api/v1/gatekeeper/status (reuses cached READY status within TTL unless force=True)
    gk_status = client.get_status(force=force, retry_on_429=True, max_attempts=2)
    details["gatekeeper_status"] = gk_status
    details["gatekeeper_state"] = gk_status.get("gatekeeper_state", GatekeeperState.UNVERIFIED.value)
    if gk_status.get("retry_after") is not None:
        details["retry_after"] = gk_status["retry_after"]

    if gk_status.get("gatekeeper_state") != GatekeeperState.READY.value or gk_status.get("service_status") != "HEALTHY":
        err = gk_status.get("error") or f"Gatekeeper service_status is {gk_status.get('service_status')}"
        if gk_status.get("http_status") == 429 or gk_status.get("rate_limited"):
            err = f"/api/v1/gatekeeper/status failed: HTTP_429"
        return False, False, str(err), details

    scan_health = str(gk_status.get("scan_health", "")).upper()
    is_synced = (scan_health == "ALL_SYNCED")
    return True, is_synced, "OIS_HEALTHY", details


def _terminate_process_tree(pid: int, timeout: float = 3.0) -> None:
    """Terminate the exact process and its child processes by PID. Never kills by name."""
    try:
        import psutil
        if psutil.pid_exists(pid):
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for ch in children:
                try:
                    ch.terminate()
                except Exception:
                    pass
            parent.terminate()
            gone, alive = psutil.wait_procs(children + [parent], timeout=timeout)
            for p in alive:
                try:
                    p.kill()
                except Exception:
                    pass
    except Exception as exc:
        logger.debug(f"[LAUNCHER] psutil process tree termination note for PID {pid}: {exc}")
        if sys.platform == "win32":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                )
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Launcher Lifecycle Supervisor Class
# ---------------------------------------------------------------------------

class LauncherLifecycleSupervisor:
    """
    Supervises the full parent/child lifecycle of the TAI Control Center and OIS Gatekeeper.
    Binds the launcher process lifetime to the Control Center app window and owned daemons.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        profile_dir: Optional[Path] = None,
        ois_host: str = DEFAULT_OIS_HOST,
        ois_port: int = DEFAULT_OIS_PORT,
        ois_backend_dir: Optional[Path] = None,
        ois_python_exe: Optional[Path] = None,
        ois_readiness_timeout: float = DEFAULT_OIS_READINESS_TIMEOUT,
        ois_startup_log: Optional[Path] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.app_url = f"http://{host}:{port}"
        self.profile_dir = Path(profile_dir or (PROJECT_ROOT / "data" / "control_center_profile"))
        self.profile_dir.mkdir(parents=True, exist_ok=True)

        self.ois_host = ois_host
        self.ois_port = ois_port
        self.ois_url = f"http://{ois_host}:{ois_port}"
        self.ois_backend_dir = Path(ois_backend_dir or DEFAULT_OIS_BACKEND_DIR)
        self.ois_python_exe = Path(ois_python_exe or DEFAULT_OIS_PYTHON_EXE)
        self.ois_readiness_timeout = ois_readiness_timeout
        self.ois_startup_log = Path(ois_startup_log or DEFAULT_OIS_STARTUP_LOG)
        self._ois_log_file: Optional[Any] = None

        self.server_proc: Optional[subprocess.Popen] = None
        self.browser_proc: Optional[subprocess.Popen] = None
        self.ois_proc: Optional[subprocess.Popen] = None
        self._server_log_file: Optional[Any] = None
        self.last_startup_error: Optional[str] = None
        self._reuse_server_only: bool = False

        self.ownership = ControlCenterOwnership(
            launcher_pid=os.getpid(),
            launch_timestamp=time.time(),
        )

        self._stop_event = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._is_shutting_down = False

    def check_existing_instance(self, force_restart_server: bool = False) -> bool:
        """
        Check if a Control Center window is already open. If so, focus it and return True.
        Never returns True without a genuinely visible Control Center browser window; recovers
        orphaned locks/headless idle servers or hands port conflicts off to fail-closed startup.
        """
        if force_restart_server:
            return False

        # Check instance ownership lock
        info = get_instance_ownership_info()
        if info and info.get("owner_pid") != os.getpid():
            owner_pid = info.get("owner_pid")
            import psutil
            is_owner_alive = False
            try:
                is_owner_alive = psutil.pid_exists(owner_pid)
            except Exception:
                pass

            if is_owner_alive and _is_port_in_use(self.host, self.port):
                running_pids = get_running_profile_pids(self.profile_dir)
                focused = focus_existing_control_center_window(running_pids)
                if focused:
                    logger.info(f"[CONTROL_CENTER] Existing instance focused (Owner PID: {owner_pid}, URL: {self.app_url}).")
                    print(f"[TAI] TAI Control Center is already running (PID: {owner_pid}). Focused existing window ({self.app_url}).")
                    return True

                # Verify whether an application window actually exists before ever exiting 0
                hwnds = find_control_center_hwnds(running_pids)
                if hwnds:
                    logger.info(f"[CONTROL_CENTER] Control Center window active (Owner PID: {owner_pid}, HWND: {hwnds[0]}).")
                    print(f"[TAI] TAI Control Center is already running (PID: {owner_pid}) at {self.app_url}.")
                    return True

                # No visible Control Center browser window exists! Determine if server is genuine TAI or conflict.
                is_tai_http, status_data, _ = _probe_tai_server_status(self.host, self.port, timeout=1.5)
                owner_is_tai_launcher = False
                owner_desc = f"PID {owner_pid}"
                try:
                    proc = psutil.Process(owner_pid)
                    p_name = proc.name()
                    p_cmd = " ".join(proc.cmdline() or []).lower()
                    owner_desc = f"{p_name} (PID {owner_pid})"
                    owner_is_tai_launcher = (
                        any(
                            tok in p_cmd
                            for tok in (
                                "modules.control_center.desktop_launcher",
                                "desktop_launcher.py",
                                "modules.cli",
                                "main.py",
                                "tai",
                            )
                        )
                        and "pytest" not in p_cmd
                    )
                except Exception:
                    pass

                if is_tai_http and status_data and status_data.get("is_running"):
                    # Preserve active running pipeline; allow launcher to attach/open browser window cleanly.
                    logger.warning(
                        f"[CONTROL_CENTER] Active TAI pipeline running under {owner_desc} without UI window; opening window..."
                    )
                    self._reuse_server_only = True
                    return False

                logger.warning(
                    f"[CONTROL_CENTER] Instance lock owned by {owner_desc} and port {self.port} is open, "
                    "but NO Control Center browser window is open. Recovering clean session..."
                )
                _terminate_stale_profile_browser_processes(self.profile_dir)
                _cleanup_stale_profile_locks(self.profile_dir)
                _, _, port_is_tai = _describe_listening_process_on_port(self.port, self.host)
                if is_tai_http or port_is_tai:
                    _terminate_stale_server_on_port(self.port)
                if not owner_is_tai_launcher or is_tai_http or port_is_tai:
                    release_instance_ownership(owner_pid=owner_pid)
                return False

            # Stale lock from dead or unresponsive instance -> clean up safely
            logger.info(f"[CONTROL_CENTER] Cleaning up stale instance ownership from dead/unresponsive PID {owner_pid}.")
            _terminate_stale_profile_browser_processes(self.profile_dir)
            _cleanup_stale_profile_locks(self.profile_dir)
            _, _, port_is_tai = _describe_listening_process_on_port(self.port, self.host)
            if port_is_tai:
                _terminate_stale_server_on_port(self.port)
            release_instance_ownership(owner_pid=owner_pid)
            return False

        running_pids = get_running_profile_pids(self.profile_dir)
        if running_pids:
            focused = focus_existing_control_center_window(running_pids)
            if focused:
                print(f"[TAI] TAI Control Center is already running. Focused existing window ({self.app_url}).")
                return True
            else:
                logger.info(f"[CONTROL_CENTER] Found orphaned browser processes {running_pids} without visible window. Cleaning up...")
                _terminate_stale_profile_browser_processes(self.profile_dir)
                _cleanup_stale_profile_locks(self.profile_dir)
                return False
        return False

    def _initialize_fresh_run_on_server(self) -> None:
        """Issue authorized POST /api/pipeline/initialize-fresh-run against the active server."""
        try:
            csrf_token = ""
            root_req = urllib.request.Request(f"{self.app_url}/", headers={"User-Agent": "TAI-Launcher"})
            with urllib.request.urlopen(root_req, timeout=2.0) as root_resp:
                set_cookies = root_resp.headers.get_all("Set-Cookie") or []
                for sc in set_cookies:
                    for part in sc.split(";"):
                        part = part.strip()
                        if part.startswith("tai_csrf="):
                            csrf_token = part.split("=", 1)[1].strip()
                            break
            headers = {
                "Content-Type": "application/json",
                "User-Agent": "TAI-Launcher",
            }
            if csrf_token:
                headers["Cookie"] = f"tai_csrf={csrf_token}"
                headers["X-CSRF-Token"] = csrf_token
            init_req = urllib.request.Request(
                f"{self.app_url}/api/pipeline/initialize-fresh-run",
                data=b"{}",
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(init_req, timeout=3.0) as resp:
                if resp.getcode() == 200:
                    init_data = json.loads(resp.read().decode("utf-8"))
                    logger.info(f"[LAUNCHER] Fresh run initialized (Run ID: {init_data.get('run_id')}, State: {init_data.get('workflow_state')})")
        except Exception as init_err:
            logger.debug(f"[LAUNCHER] Fresh run initialization call note: {init_err}")

    def start_server(self, force_restart: bool = False) -> bool:
        """
        Ensures local server is running and ready. Starts background server process if needed.
        Fails closed with explicit port-conflict diagnostics if a foreign application owns the port.
        """
        self.last_startup_error = None
        if force_restart:
            _terminate_stale_profile_browser_processes(self.profile_dir)
        _cleanup_stale_profile_locks(self.profile_dir)

        # Acquire exclusive instance ownership (reuse existing running pipeline lock cleanly if flagged)
        eff_force_lock = bool(force_restart or self._reuse_server_only)
        ok_lock, lock_msg, _ = acquire_instance_ownership(owner_pid=os.getpid(), port=self.port, force=eff_force_lock)
        if not ok_lock:
            running_pids = get_running_profile_pids(self.profile_dir)
            if running_pids and focus_existing_control_center_window(running_pids):
                logger.info(f"[LAUNCHER] {lock_msg}")
                return False
            self.last_startup_error = f"Instance lock conflict: {lock_msg}"
            logger.error(f"[LAUNCHER] {self.last_startup_error}")
            return False

        # If port is in use, verify server identity and pipeline state before touching anything
        server_reused = False
        initialize_reused_server = False
        port_was_in_use = _is_port_in_use(self.host, self.port)
        if port_was_in_use:
            has_tai_shell, _, _ = _probe_tai_server_status(
                self.host, self.port, timeout=0.5, startup_only=True,
            )
            is_tai_http, data, probe_err = _probe_tai_server_status(
                self.host, self.port, timeout=6.0 if has_tai_shell else 1.5,
            )
            port_pid, port_desc, port_is_tai = _describe_listening_process_on_port(self.port, self.host)

            if not is_tai_http and not port_is_tai:
                self.last_startup_error = (
                    f"Port {self.port} is already occupied by another process ({port_desc}; probe: {probe_err}).\n"
                    f"Close that application or run with another port (e.g. `tai ui --port 8766`)."
                )
                logger.error(f"[LAUNCHER] {self.last_startup_error}")
                release_instance_ownership(owner_pid=os.getpid())
                return False

            if force_restart:
                logger.info(f"[LAUNCHER] Force restart requested. Terminating existing TAI server on port {self.port} ({port_desc})...")
                _terminate_stale_server_on_port(self.port)
            elif is_tai_http and isinstance(data, dict):
                is_running = data.get("is_running", False)
                run_id = data.get("current_run_id")
                self.ownership.server_instance_id = data.get("server_instance_id")
                if data.get("server_pid"):
                    self.ownership.server_pid = data.get("server_pid")

                st_val = data.get("pipeline_run_state", "")
                has_completed = bool(data.get("has_completed_run") or st_val == "COMPLETED")
                if is_running or has_completed:
                    logger.info(f"[LAUNCHER] Reconnecting to existing pipeline (Run: {run_id}, State: {st_val}). Server preserved.")
                else:
                    logger.info(f"[LAUNCHER] Existing server on port {self.port} is idle. Initializing fresh runtime...")
                    initialize_reused_server = True
                server_reused = True
            else:
                logger.info(f"[LAUNCHER] Port {self.port} holds an unresponsive TAI server ({port_desc}: {probe_err}). Terminating stale server...")
                _terminate_stale_server_on_port(self.port)

        if port_was_in_use and not server_reused and _is_port_in_use(self.host, self.port):
            _, port_desc, _ = _describe_listening_process_on_port(self.port, self.host)
            self.last_startup_error = (
                f"Port {self.port} remains occupied by {port_desc} after recovery cleanup."
            )
            logger.error(f"[LAUNCHER] {self.last_startup_error}")
            release_instance_ownership(owner_pid=os.getpid())
            return False

        if not server_reused:
            logger.info(f"[LAUNCHER] Spawning local Control Center server process on {self.app_url}...")

            py_exec = resolve_gui_python_executable()
            cmd = [py_exec, "-m", "modules.control_center.server", str(self.port)]
            flags = 0
            startupinfo = None
            if sys.platform == "win32":
                flags = subprocess.CREATE_NO_WINDOW
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0

            env = os.environ.copy()
            # A real desktop server must use the live runtime paths even when
            # the launcher is invoked by a test or diagnostic process.
            env.pop("PYTEST_CURRENT_TEST", None)
            existing_pp = env.get("PYTHONPATH", "")
            proj_str = str(PROJECT_ROOT)
            if proj_str not in existing_pp.split(os.pathsep):
                env["PYTHONPATH"] = proj_str + (os.pathsep + existing_pp if existing_pp else "")

            try:
                _SERVER_STARTUP_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
                with open(_SERVER_STARTUP_LOG_PATH, "a", encoding="utf-8") as sf:
                    sf.write(f"\n--- [TAI CONTROL CENTER SERVER START: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ---\n")
                self._server_log_file = open(_SERVER_STARTUP_LOG_PATH, "a", encoding="utf-8")
            except Exception:
                self._server_log_file = subprocess.DEVNULL

            self.server_proc = subprocess.Popen(
                cmd,
                cwd=proj_str,
                env=env,
                creationflags=flags,
                startupinfo=startupinfo,
                stdout=self._server_log_file,
                stderr=subprocess.STDOUT,
            )
            self.ownership.owns_server = True
            self.ownership.server_pid = self.server_proc.pid

        # Wait until server is genuinely responsive to HTTP status requests
        server_ready = False
        for _ in range(300):  # 300 * 0.05s = 15.0s max wait
            if self.server_proc and self.server_proc.poll() is not None:
                rc = self.server_proc.poll()
                recent_srv = _read_recent_server_log(20)
                detail = f"\nRecent server output:\n{recent_srv}" if recent_srv else ""
                self.last_startup_error = f"Control Center server exited prematurely with code {rc}.{detail}"
                logger.error(f"[LAUNCHER] {self.last_startup_error}")
                release_instance_ownership(owner_pid=os.getpid())
                return False
            ok_srv, data, _ = _probe_tai_server_status(
                self.host, self.port, timeout=0.5, startup_only=not server_reused,
            )
            if ok_srv and isinstance(data, dict):
                if self.server_proc and data.get("server_pid") != self.server_proc.pid:
                    self.last_startup_error = "The Control Center port responded from an unexpected process."
                    release_instance_ownership(owner_pid=os.getpid())
                    return False
                self.ownership.server_instance_id = data.get("server_instance_id")
                if data.get("server_pid"):
                    self.ownership.server_pid = data.get("server_pid")
                server_ready = True
                break
            time.sleep(0.05)

        if not server_ready:
            recent_srv = _read_recent_server_log(20)
            detail = f"\nRecent server output:\n{recent_srv}" if recent_srv else ""
            self.last_startup_error = f"Timed out waiting for Control Center server to become ready on {self.app_url}.{detail}"
            logger.error(f"[LAUNCHER] {self.last_startup_error}")
            release_instance_ownership(owner_pid=os.getpid())
            return False

        logger.info(f"[LAUNCHER] Server ready at {self.app_url} (Instance: {self.ownership.server_instance_id}, Server PID: {self.ownership.server_pid})")

        # A newly spawned server initializes itself. Preserve active and completed reused runs.
        if initialize_reused_server:
            self._initialize_fresh_run_on_server()

        return True

    def launch_browser(self) -> bool:
        """
        Launches dedicated Chrome/Edge standalone application window.
        """
        browser_exe = _find_desktop_browser_executable()
        if not browser_exe:
            logger.warning("[LAUNCHER] Standalone browser executable not found; opening in default browser.")
            import webbrowser
            webbrowser.open(self.app_url)
            return True

        cmd = [
            browser_exe,
            f"--app={self.app_url}",
            "--window-size=1440,900",
            f"--user-data-dir={str(self.profile_dir.resolve())}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-mode",
            "--disable-features=Translate",
        ]

        logger.info(f"[LAUNCHER] Launching application window: {browser_exe}")
        b_flags = 0
        try:
            self.browser_proc = subprocess.Popen(cmd, creationflags=b_flags)
            self.ownership.owns_browser = True
            self.ownership.browser_pid = self.browser_proc.pid
            return True
        except Exception as exc:
            logger.error(f"[LAUNCHER] Failed to launch browser process: {exc}")
            return False

    def discover_and_bind_window(self) -> bool:
        """
        Discovers top-level Control Center window HWNDs and sets initial OPEN state.
        """
        discovered_hwnds: List[int] = []
        discovered_pids: List[int] = []

        for _ in range(40):  # 40 * 0.25s = 10.0s max wait
            running_pids = get_running_profile_pids(self.profile_dir)
            if self.browser_proc and self.browser_proc.pid and self.browser_proc.pid not in running_pids:
                running_pids.append(self.browser_proc.pid)
            discovered_pids = running_pids

            hwnds = find_control_center_hwnds(discovered_pids)
            if hwnds:
                discovered_hwnds = hwnds
                break

            # If browser process crashed during launch
            if self.browser_proc and self.browser_proc.poll() is not None and self.browser_proc.poll() != 0:
                logger.warning(f"[LAUNCHER] Browser process exited with code {self.browser_proc.poll()}")
                return False

            time.sleep(0.25)

        self.ownership.browser_hwnds = discovered_hwnds
        if discovered_pids and not self.ownership.browser_pid:
            self.ownership.browser_pid = discovered_pids[0]

        self.ownership.state = LauncherLifecycleState.CONTROL_CENTER_OPEN

        # Focus window immediately
        focus_existing_control_center_window(discovered_pids)

        hwnd_str = f"HWND: {discovered_hwnds[0]}" if discovered_hwnds else "HWND: N/A"
        print(f"[TAI] TAI Control Center is active at {self.app_url} (Browser PID: {self.ownership.browser_pid or 'N/A'}, {hwnd_str})")
        return True

    def supervise(self) -> int:
        """
        Lightweight supervisory wait loop.
        Monitors HWND and process state, intercepting Ctrl+C or window close.
        """
        def _signal_handler(signum: int, frame: Any) -> None:
            logger.info(f"[LAUNCHER] Signal {signum} received in supervisor. Shutting down...")
            self.shutdown(reason="SIGNAL_RECEIVED")

        orig_sigint = signal.getsignal(signal.SIGINT)
        orig_sigterm = signal.getsignal(signal.SIGTERM) if hasattr(signal, "SIGTERM") else None

        try:
            signal.signal(signal.SIGINT, _signal_handler)
            if hasattr(signal, "SIGTERM"):
                signal.signal(signal.SIGTERM, _signal_handler)
        except Exception:
            pass

        try:
            while not self._stop_event.is_set():
                time.sleep(0.25)

                # Check 1: Did recorded HWND close?
                if self.ownership.browser_hwnds and sys.platform == "win32":
                    import win32gui
                    alive_hwnds = [
                        h for h in self.ownership.browser_hwnds
                        if win32gui.IsWindow(h)
                    ]
                    current_pids = get_running_profile_pids(self.profile_dir)
                    if not alive_hwnds and not current_pids:
                        logger.info("[LAUNCHER] Control Center window HWND closed by user.")
                        self.shutdown(reason="WINDOW_CLOSED")
                        break

                # Check 2: Did browser process terminate?
                current_pids = get_running_profile_pids(self.profile_dir)
                if self.ownership.owns_browser and not current_pids:
                    if self.browser_proc and self.browser_proc.poll() is not None:
                        logger.info("[LAUNCHER] Control Center browser process terminated.")
                        self.shutdown(reason="BROWSER_PROCESS_TERMINATED")
                        break

                # Check 3: Did server process crash?
                if self.ownership.owns_server and self.server_proc and self.server_proc.poll() is not None:
                    logger.warning(f"[LAUNCHER] Control Center server process exited with code {self.server_proc.poll()}.")
                    self.shutdown(reason="SERVER_PROCESS_EXITED")
                    break

        except KeyboardInterrupt:
            logger.info("[LAUNCHER] KeyboardInterrupt received. Shutting down...")
            self.shutdown(reason="KEYBOARD_INTERRUPT")
        finally:
            try:
                signal.signal(signal.SIGINT, orig_sigint)
                if orig_sigterm and hasattr(signal, "SIGTERM"):
                    signal.signal(signal.SIGTERM, orig_sigterm)
            except Exception:
                pass

        return 0

    def shutdown(self, reason: str = "NORMAL") -> int:
        """
        Idempotent graceful shutdown sequence:
        1. Set state to CONTROL_CENTER_CLOSING.
        2. Clean up owned browser processes if still alive.
        3. Set state to SERVER_STOPPING and request server shutdown.
        4. Set state to LAUNCHER_EXITING and clean up profile locks.
        """
        with self._shutdown_lock:
            if self._is_shutting_down:
                return 0
            self._is_shutting_down = True
            self._stop_event.set()

            logger.info(f"[LAUNCHER] Initiating shutdown sequence (Reason: {reason}, State: {self.ownership.state.value})...")

            # 1. State: CONTROL_CENTER_CLOSING
            self.ownership.state = LauncherLifecycleState.CONTROL_CENTER_CLOSING

            # Terminate browser processes belonging to our dedicated profile
            running_pids = get_running_profile_pids(self.profile_dir)
            if self.browser_proc and self.browser_proc.pid and self.browser_proc.pid not in running_pids:
                running_pids.append(self.browser_proc.pid)
            for b_pid in running_pids:
                try:
                    import psutil
                    if psutil.pid_exists(b_pid):
                        p = psutil.Process(b_pid)
                        logger.info(f"[LAUNCHER] Terminating browser process PID {b_pid}...")
                        p.terminate()
                except Exception:
                    pass

            # 2. State: SERVER_STOPPING
            self.ownership.state = LauncherLifecycleState.SERVER_STOPPING

            # Request server coordinated graceful shutdown via API
            shutdown_url = f"{self.app_url}/api/server/shutdown"
            try:
                payload = json.dumps({"server_instance_id": self.ownership.server_instance_id}).encode("utf-8")
                req = urllib.request.Request(shutdown_url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=1.5) as resp:
                    pass
            except Exception:
                pass

            # Wait with bounded timeout for server process to terminate
            if self.server_proc:
                t0 = time.time()
                while time.time() - t0 < 2.5:
                    if self.server_proc.poll() is not None:
                        break
                    time.sleep(0.1)

                if self.server_proc.poll() is None:
                    try:
                        self.server_proc.terminate()
                        self.server_proc.wait(timeout=1.0)
                    except Exception:
                        pass

                if self.server_proc.poll() is None:
                    try:
                        self.server_proc.kill()
                    except Exception:
                        pass

            # Clean up any remaining application-owned processes (Module 0B and Gemini workers)
            try:
                from modules.module_0.prospect_0b.lifecycle_manager import cleanup_stale_browser_processes, cleanup_stale_profile_locks
                from modules.config import MODULE0B_BROWSER_PROFILE_DIR
                cleanup_stale_browser_processes(MODULE0B_BROWSER_PROFILE_DIR)
                cleanup_stale_profile_locks(MODULE0B_BROWSER_PROFILE_DIR)
            except Exception:
                pass

            for idx in range(1, 5):
                pdir = PROJECT_ROOT / "data" / "browser_profiles" / f"account_{idx}"
                if pdir.exists():
                    try:
                        from modules.window_management import get_profile_processes
                        for p in get_profile_processes(pdir):
                            try:
                                p.terminate()
                            except Exception:
                                pass
                        _cleanup_stale_profile_locks(pdir)
                    except Exception:
                        pass

            # If server port is still in use, terminate ONLY an owned/TAI server process on port
            if self._server_log_file and hasattr(self._server_log_file, "close") and self._server_log_file != subprocess.DEVNULL:
                try:
                    self._server_log_file.close()
                except Exception:
                    pass
                self._server_log_file = None

            # A new launcher can already own this port while the old window is cleaning up.
            # Only target the exact server PID recorded by this supervisor.
            server_pid = self.ownership.server_pid
            if server_pid and server_pid != os.getpid():
                listener_pid, _, is_tai = _describe_listening_process_on_port(self.port, self.host)
                if listener_pid == server_pid and is_tai:
                    try:
                        import psutil

                        psutil.Process(server_pid).kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass

            # Clean profile lock files
            _cleanup_stale_profile_locks(self.profile_dir)

            # Release instance ownership lock
            try:
                release_instance_ownership(owner_pid=os.getpid())
            except Exception:
                pass

            # Coordinate OIS Gatekeeper shutdown:
            # Under authoritative lifecycle rules, do NOT terminate OIS merely because the
            # TAI browser window closes or browser process terminates.
            if reason in ("WINDOW_CLOSED", "BROWSER_PROCESS_TERMINATED"):
                logger.info("[LAUNCHER] Control Center window closed by user. Preserving running OIS Gatekeeper service.")
            else:
                self._terminate_owned_ois()

            # 3. State: LAUNCHER_EXITING
            self.ownership.state = LauncherLifecycleState.LAUNCHER_EXITING
            logger.info("[LAUNCHER] Control Center launcher shutdown completed cleanly.")
            return 0

    def probe_optional_ois_status(self) -> bool:
        """
        Non-blocking, standalone-safe optional OIS check for TAI startup.

        Guarantees:
        - NEVER launches or restarts an external OIS subprocess.
        - NEVER blocks or aborts TAI startup if OIS is offline, rate-limited (429),
          returning 500/401/403, connection-refused, or unconfigured.
        - NEVER executes repeated polling retries during startup (at most 1 quick probe
          only if an OIS TCP listener is already open).
        Returns True only if an already-running optional OIS service verified READY.
        """
        from modules.ois_client import (
            GatekeeperState,
            OIS_STATUS_BANNER_CONNECTED,
            OIS_STATUS_BANNER_DISCONNECTED,
            get_ois_client,
            is_ois_unconfigured,
        )

        self.ownership.ois_required = False
        self.ownership.owns_ois = False
        self.ownership.ois_verified = False
        self.ownership.outreach_eligible = True  # Core TAI outreach no longer blocked by OIS

        if is_ois_unconfigured():
            self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_optional_status_text = OIS_STATUS_BANNER_DISCONNECTED
            logger.info(f"[LAUNCHER] {OIS_STATUS_BANNER_DISCONNECTED} (no OIS URL configured)")
            return False

        if not self.ois_host or not self.ois_port or int(self.ois_port) <= 0:
            self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_optional_status_text = OIS_STATUS_BANNER_DISCONNECTED
            logger.info(f"[LAUNCHER] {OIS_STATUS_BANNER_DISCONNECTED} (unconfigured host/port)")
            return False

        try:
            port_open = _is_port_in_use(self.ois_host, self.ois_port)
        except Exception:
            port_open = False

        if not port_open:
            self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_optional_status_text = OIS_STATUS_BANNER_DISCONNECTED
            logger.info(f"[LAUNCHER] {OIS_STATUS_BANNER_DISCONNECTED}")
            return False

        try:
            client = get_ois_client(base_url=self.ois_url)
            status_data = client.get_status(force=False, retry_on_429=False, max_attempts=1, deadline_seconds=2.0)
            gk_state = str(status_data.get("gatekeeper_state") or "").upper()
            if gk_state == GatekeeperState.READY.value and str(status_data.get("service_status", "")).upper() == "HEALTHY":
                self.ownership.ois_verified = True
                self.ownership.ois_gatekeeper_state = GatekeeperState.READY.value
                self.ownership.ois_scan_health = status_data.get("scan_health")
                self.ownership.ois_optional_status_text = OIS_STATUS_BANNER_CONNECTED
                self.ownership.ois_last_error = None
                self.ownership.ois_retry_after = None
                logger.info(f"[LAUNCHER] {OIS_STATUS_BANNER_CONNECTED} (scan_health={self.ownership.ois_scan_health})")
                return True

            self.ownership.ois_verified = False
            self.ownership.ois_gatekeeper_state = gk_state or GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_retry_after = status_data.get("retry_after")
            self.ownership.ois_last_error = status_data.get("error")
            self.ownership.ois_optional_status_text = OIS_STATUS_BANNER_DISCONNECTED
            logger.info(
                f"[LAUNCHER] {OIS_STATUS_BANNER_DISCONNECTED} "
                f"(optional probe state={self.ownership.ois_gatekeeper_state})"
            )
            return False
        except Exception as exc:
            self.ownership.ois_verified = False
            self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_last_error = str(exc)
            self.ownership.ois_optional_status_text = OIS_STATUS_BANNER_DISCONNECTED
            logger.info(f"[LAUNCHER] {OIS_STATUS_BANNER_DISCONNECTED} ({exc})")
            return False

    def ensure_ois_gatekeeper(self) -> bool:
        """
        Orchestrates deterministic OIS Gatekeeper lifecycle on startup:
        1. Initializes the centralized OISClient once.
        2. Checks whether ois_port (8000) is occupied.
        3. If occupied, verifies that the responding service is genuine OIS Gatekeeper.
           - If unknown/unrelated service -> FAILS CLOSED (aborts startup, reports conflict).
           - If rate-limited / unavailable / unauthorized -> FAILS CLOSED with exact state.
           - If healthy OIS already exists -> reuses without claiming ownership (owns_ois = False).
        4. If not occupied, launches uvicorn app.main:app on ois_port.
           - Retains exact subprocess handle and PID (owns_ois = True).
        5. Waits for bounded readiness using rate-limit-aware exponential backoff (never 0.1s storms).
        6. Verifies /health, /api/v1/health (DB connected), and /api/v1/gatekeeper/status (service healthy).
        7. Enforces scan_health == "ALL_SYNCED" for outreach eligibility.
        8. Only allows Control Center startup if mandatory Gatekeeper checks pass.
        Returns True if OIS Gatekeeper is ready and healthy, False if startup/verification failed.
        """
        from modules.ois_client import GatekeeperState, compute_backoff_with_jitter, get_ois_client

        logger.info(f"[LAUNCHER] Verifying OIS Gatekeeper status on {self.ois_url}...")
        client = get_ois_client(base_url=self.ois_url)
        self.ownership.ois_gatekeeper_state = GatekeeperState.VERIFYING.value
        self.ownership.ois_last_error = None
        self.ownership.ois_retry_after = None

        # 1. Check whether port is occupied
        if _is_port_in_use(self.ois_host, self.ois_port):
            # Port is occupied. Verify identity. Never blindly trust an occupied port!
            is_ois, identity_reason, id_data = _verify_ois_identity(self.ois_host, self.ois_port)
            existing_pid = _get_listening_pid_on_port(self.ois_port, self.ois_host)

            if not is_ois:
                gk_state = (id_data.get("gatekeeper_state") if isinstance(id_data, dict) else None) or GatekeeperState.UNVERIFIED.value
                err_cat = (id_data.get("error_category") if isinstance(id_data, dict) else None) or ""
                retry_after = id_data.get("retry_after") if isinstance(id_data, dict) else None

                self.ownership.ois_gatekeeper_state = gk_state
                self.ownership.ois_retry_after = retry_after

                if gk_state == GatekeeperState.RATE_LIMITED.value:
                    msg = (
                        f"Existing OIS Gatekeeper on port {self.ois_port} is temporarily rate-limited (HTTP 429). "
                        f"Retry after {retry_after or 'cooldown'}s. Failing closed."
                    )
                elif gk_state == GatekeeperState.AUTHENTICATION_REQUIRED.value:
                    msg = (
                        f"OIS Gatekeeper on port {self.ois_port} rejected TAI authentication ({identity_reason}). "
                        "Failing closed."
                    )
                elif err_cat == "BACKEND_FAILURE":
                    msg = (
                        f"Existing OIS Gatekeeper on port {self.ois_port} reported backend failure ({identity_reason}). "
                        "Failing closed."
                    )
                else:
                    msg = (
                        f"[CONFLICT] Port {self.ois_port} is occupied by an unrecognized service "
                        f"(PID: {existing_pid or 'UNKNOWN'}, reason: {identity_reason}). "
                        "Expected TAI OIS Gatekeeper. Failing closed to prevent port conflict or security bypass."
                    )
                self.ownership.ois_last_error = msg
                logger.error(f"[LAUNCHER] {msg}")
                print(f"[!] {msg}", file=sys.stderr)
                return False

            # Genuine OIS exists! Externally owned; never terminate.
            self.ownership.owns_ois = False
            self.ownership.ois_pid = existing_pid

            # Verify health and scan synchronization (reuses cached verification when valid)
            is_healthy, is_synced, health_reason, health_details = _check_ois_health_and_sync(self.ois_host, self.ois_port)
            if not is_healthy:
                self.ownership.ois_gatekeeper_state = health_details.get("gatekeeper_state", GatekeeperState.UNVERIFIED.value)
                self.ownership.ois_retry_after = health_details.get("retry_after")
                msg = f"Existing OIS Gatekeeper on port {self.ois_port} failed health checks: {health_reason}"
                self.ownership.ois_last_error = msg
                logger.error(f"[LAUNCHER] {msg}")
                print(f"[!] {msg}", file=sys.stderr)
                return False

            self.ownership.ois_verified = True
            self.ownership.ois_gatekeeper_state = GatekeeperState.READY.value
            gk_st = health_details.get("gatekeeper_status", {})
            self.ownership.ois_scan_health = gk_st.get("scan_health")
            self.ownership.outreach_eligible = is_synced

            if not is_synced:
                logger.warning(
                    f"[LAUNCHER] Existing OIS Gatekeeper scan_health is '{self.ownership.ois_scan_health}' "
                    "(requires ALL_SYNCED). Triggering authoritative synchronization recovery..."
                )
                try:
                    rec_res = client.trigger_sync_recovery(timeout=25.0)
                    if rec_res.get("success"):
                        is_healthy, is_synced, health_reason, health_details = _check_ois_health_and_sync(
                            self.ois_host, self.ois_port, force=True
                        )
                        gk_st = health_details.get("gatekeeper_status", {})
                        self.ownership.ois_scan_health = gk_st.get("scan_health")
                        self.ownership.outreach_eligible = is_synced
                        logger.info(f"[LAUNCHER] OIS synchronization recovery completed. Authoritative scan_health: {self.ownership.ois_scan_health}")
                except Exception as rec_exc:
                    logger.warning(f"[LAUNCHER] OIS synchronization recovery attempt note: {rec_exc}")
            else:
                logger.info(
                    f"[LAUNCHER] Reusing existing healthy OIS Gatekeeper (PID: {existing_pid}, "
                    f"scan_health: {self.ownership.ois_scan_health}). Externally owned; will not terminate on exit."
                )
            return True

        # 2. Port is not occupied -> launch OIS Gatekeeper subprocess
        if not self.ois_backend_dir.exists():
            msg = f"OIS backend directory not found: {self.ois_backend_dir}"
            self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_last_error = msg
            logger.error(f"[LAUNCHER] {msg}")
            print(f"[!] {msg}", file=sys.stderr)
            return False

        if not self.ois_python_exe.exists():
            msg = f"OIS virtualenv Python executable not found: {self.ois_python_exe}"
            self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_last_error = msg
            logger.error(f"[LAUNCHER] {msg}")
            print(f"[!] {msg}", file=sys.stderr)
            return False

        cmd = [
            str(self.ois_python_exe),
            "-m", "uvicorn",
            "app.main:app",
            "--host", str(self.ois_host),
            "--port", str(self.ois_port),
        ]
        flags = 0
        startupinfo = None
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0

        # Configure environment with active virtualenv paths
        env = os.environ.copy()
        venv_dir = self.ois_backend_dir / "venv"
        if venv_dir.exists():
            env["VIRTUAL_ENV"] = str(venv_dir)
            env["PATH"] = str(venv_dir / "Scripts") + os.pathsep + env.get("PATH", "")

        # Open dedicated startup log to capture output and errors
        self.ois_startup_log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.ois_startup_log, "a", encoding="utf-8") as f:
                f.write(f"\n--- [TAI OIS STARTUP: {time.strftime('%Y-%m-%d %H:%M:%S')}] ---\n")
            self._ois_log_file = open(self.ois_startup_log, "a", encoding="utf-8")
        except Exception as log_err:
            logger.warning(f"[LAUNCHER] Could not open OIS startup log: {log_err}")
            self._ois_log_file = subprocess.DEVNULL

        logger.info(f"[LAUNCHER] Spawning TAI-owned OIS Gatekeeper daemon on {self.ois_url}...")
        try:
            self.ois_proc = subprocess.Popen(
                cmd,
                cwd=str(self.ois_backend_dir),
                env=env,
                creationflags=flags,
                startupinfo=startupinfo,
                stdout=self._ois_log_file,
                stderr=subprocess.STDOUT,
            )
            self.ownership.ois_pid = self.ois_proc.pid
            self.ownership.owns_ois = True
            logger.info(f"[LAUNCHER] OIS Gatekeeper process spawned (PID: {self.ois_proc.pid}). Waiting for readiness...")
        except Exception as exc:
            msg = f"Failed to spawn OIS Gatekeeper subprocess: {exc}"
            self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
            self.ownership.ois_last_error = msg
            logger.error(f"[LAUNCHER] {msg}")
            print(f"[!] {msg}", file=sys.stderr)
            return False

        # 3. Wait for bounded readiness with backoff (prevents 0.1s HTTP request storms)
        deadline_ts = time.monotonic() + max(0.2, float(self.ois_readiness_timeout))
        is_ready = False
        probe_attempt = 0
        last_verify_reason = ""
        last_verify_data: Dict[str, Any] = {}

        while time.monotonic() < deadline_ts:
            # Check if process crashed immediately
            if self.ois_proc.poll() is not None:
                recent_err = _get_recent_ois_log(self.ois_startup_log)
                err_detail = f"\nStartup log details:\n{recent_err}" if recent_err else ""
                msg = f"OIS Gatekeeper exited prematurely with code {self.ois_proc.poll()}.{err_detail}"
                self.ownership.ois_gatekeeper_state = GatekeeperState.UNAVAILABLE.value
                self.ownership.ois_last_error = msg
                logger.error(f"[LAUNCHER] {msg}")
                print(f"[!] {msg}", file=sys.stderr)
                self._terminate_owned_ois(force=True)
                return False

            if _is_port_in_use(self.ois_host, self.ois_port):
                is_ois, id_reason, id_data = _verify_ois_identity(self.ois_host, self.ois_port)
                if is_ois:
                    is_ready = True
                    break

                last_verify_reason = id_reason
                last_verify_data = id_data if isinstance(id_data, dict) else {}
                gk_state = last_verify_data.get("gatekeeper_state", GatekeeperState.UNVERIFIED.value)
                err_cat = last_verify_data.get("error_category", "")
                retry_after = last_verify_data.get("retry_after")

                # Abort immediately on terminal / non-transient failures instead of spinning!
                is_terminal = (
                    "UNKNOWN_PROJECT" in str(id_reason)
                    or gk_state in (
                        GatekeeperState.AUTHENTICATION_REQUIRED.value,
                        GatekeeperState.BLOCKED.value,
                    )
                    or err_cat == "BACKEND_FAILURE"
                )
                if is_terminal:
                    recent_err = _get_recent_ois_log(self.ois_startup_log)
                    err_detail = f"\nRecent log details:\n{recent_err}" if recent_err else ""
                    self.ownership.ois_gatekeeper_state = gk_state
                    self.ownership.ois_last_error = last_verify_data.get("error") or id_reason
                    msg = f"Spawned OIS Gatekeeper failed verification ({gk_state}): {self.ownership.ois_last_error}.{err_detail}"
                    logger.error(f"[LAUNCHER] {msg}")
                    print(f"[!] {msg}", file=sys.stderr)
                    self._terminate_owned_ois(force=True)
                    return False

                if gk_state == GatekeeperState.RATE_LIMITED.value:
                    self.ownership.ois_gatekeeper_state = GatekeeperState.RATE_LIMITED.value
                    self.ownership.ois_retry_after = retry_after
                    remaining = deadline_ts - time.monotonic()
                    delay = float(retry_after or compute_backoff_with_jitter(probe_attempt, base_delay=1.0, max_delay=10.0))
                    if delay >= remaining:
                        recent_err = _get_recent_ois_log(self.ois_startup_log)
                        err_detail = f"\nRecent log details:\n{recent_err}" if recent_err else ""
                        msg = (
                            f"Spawned OIS Gatekeeper is temporarily rate-limited (HTTP 429, retry after {delay:.1f}s), "
                            f"exceeding remaining startup deadline.{err_detail}"
                        )
                        self.ownership.ois_last_error = msg
                        logger.error(f"[LAUNCHER] {msg}")
                        print(f"[!] {msg}", file=sys.stderr)
                        self._terminate_owned_ois(force=True)
                        return False
                    time.sleep(delay)
                    probe_attempt += 1
                    continue

                # Transient startup state (e.g., uvicorn listening socket before ASGI ready)
                remaining = deadline_ts - time.monotonic()
                delay = compute_backoff_with_jitter(probe_attempt, base_delay=0.5, max_delay=2.0)
                probe_attempt += 1
                if delay >= remaining:
                    break
                time.sleep(delay)
            else:
                remaining = deadline_ts - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(0.25, remaining))

        if not is_ready:
            recent_err = _get_recent_ois_log(self.ois_startup_log)
            err_detail = f"\nRecent log details:\n{recent_err}" if recent_err else ""
            if last_verify_data.get("gatekeeper_state") == GatekeeperState.RATE_LIMITED.value:
                self.ownership.ois_gatekeeper_state = GatekeeperState.RATE_LIMITED.value
                self.ownership.ois_retry_after = last_verify_data.get("retry_after")
            elif self.ownership.ois_gatekeeper_state == GatekeeperState.VERIFYING.value:
                self.ownership.ois_gatekeeper_state = GatekeeperState.UNVERIFIED.value
            detail_suffix = f" (last reason: {last_verify_reason})" if last_verify_reason else ""
            msg = f"Timed out ({self.ois_readiness_timeout}s) waiting for OIS Gatekeeper readiness on {self.ois_url}{detail_suffix}.{err_detail}"
            self.ownership.ois_last_error = msg
            logger.error(f"[LAUNCHER] {msg}")
            print(f"[!] {msg}", file=sys.stderr)
            self._terminate_owned_ois(force=True)
            return False

        # 4. Rigorous post-launch verification (reuses cached verification when available)
        is_healthy, is_synced, health_reason, health_details = _check_ois_health_and_sync(self.ois_host, self.ois_port)
        if not is_healthy:
            recent_err = _get_recent_ois_log(self.ois_startup_log)
            err_detail = f"\nRecent log details:\n{recent_err}" if recent_err else ""
            self.ownership.ois_gatekeeper_state = health_details.get("gatekeeper_state", GatekeeperState.UNVERIFIED.value)
            self.ownership.ois_retry_after = health_details.get("retry_after")
            msg = f"Spawned OIS Gatekeeper failed health verification: {health_reason}.{err_detail}"
            self.ownership.ois_last_error = msg
            logger.error(f"[LAUNCHER] {msg}")
            print(f"[!] {msg}", file=sys.stderr)
            self._terminate_owned_ois(force=True)
            return False

        self.ownership.ois_verified = True
        self.ownership.ois_gatekeeper_state = GatekeeperState.READY.value
        gk_st = health_details.get("gatekeeper_status", {})
        self.ownership.ois_scan_health = gk_st.get("scan_health")
        self.ownership.outreach_eligible = is_synced

        if not is_synced:
            logger.warning(
                f"[LAUNCHER] OIS Gatekeeper scan_health is '{self.ownership.ois_scan_health}' "
                "(requires ALL_SYNCED). Triggering authoritative synchronization recovery..."
            )
            try:
                rec_res = client.trigger_sync_recovery(timeout=25.0)
                if rec_res.get("success"):
                    is_healthy, is_synced, health_reason, health_details = _check_ois_health_and_sync(
                        self.ois_host, self.ois_port, force=True
                    )
                    gk_st = health_details.get("gatekeeper_status", {})
                    self.ownership.ois_scan_health = gk_st.get("scan_health")
                    self.ownership.outreach_eligible = is_synced
                    logger.info(f"[LAUNCHER] OIS synchronization recovery completed. Authoritative scan_health: {self.ownership.ois_scan_health}")
            except Exception as rec_exc:
                logger.warning(f"[LAUNCHER] OIS synchronization recovery attempt note: {rec_exc}")
        else:
            logger.info(
                f"[LAUNCHER] TAI-owned OIS Gatekeeper is ready and verified (PID: {self.ois_proc.pid}, "
                f"scan_health: {self.ownership.ois_scan_health})."
            )
        return True

    def _terminate_owned_ois(self, force: bool = False) -> None:
        """
        Gracefully terminates the TAI-owned OIS Gatekeeper process.
        Strict Invariants:
        1. NEVER terminates externally owned OIS (owns_ois == False).
        2. Never terminates if another TAI instance is active.
        3. Escalates only to the exact owned PID process tree.
        4. Never kills by broad process name (e.g., python.exe).
        """
        if self._ois_log_file and hasattr(self._ois_log_file, "close") and self._ois_log_file != subprocess.DEVNULL:
            try:
                self._ois_log_file.close()
            except Exception:
                pass
            self._ois_log_file = None

        if not self.ownership.owns_ois or not self.ois_proc:
            if self.ownership.ois_pid and not self.ownership.owns_ois:
                logger.info(
                    f"[LAUNCHER] OIS Gatekeeper (PID: {self.ownership.ois_pid}) was externally owned; "
                    "preserving running instance."
                )
            return

        # Check if another TAI client / instance is active
        try:
            info = get_instance_ownership_info()
            if info and info.get("owner_pid") and info.get("owner_pid") != os.getpid():
                try:
                    import psutil
                    if psutil.pid_exists(info["owner_pid"]):
                        logger.warning(
                            f"[LAUNCHER] Another active TAI instance (PID {info['owner_pid']}) detected. "
                            f"Preserving OIS Gatekeeper (PID {self.ois_proc.pid}) for active client."
                        )
                        return
                except Exception:
                    pass
        except Exception:
            pass

        ois_pid = self.ois_proc.pid
        logger.info(f"[LAUNCHER] Initiating graceful termination of TAI-owned OIS Gatekeeper (PID: {ois_pid})...")
        exited = False
        try:
            self.ois_proc.terminate()
            t0 = time.time()
            while time.time() - t0 < 3.0:
                if self.ois_proc.poll() is not None:
                    exited = True
                    break
                time.sleep(0.1)
        except Exception as exc:
            logger.debug(f"[LAUNCHER] OIS terminate note: {exc}")

        if not exited:
            try:
                if self.ois_proc.poll() is None:
                    logger.warning(f"[LAUNCHER] OIS Gatekeeper PID {ois_pid} did not exit within 3.0s; escalating to exact process tree termination...")
                    _terminate_process_tree(ois_pid, timeout=3.0)
            except Exception:
                pass

        logger.info(f"[LAUNCHER] TAI-owned OIS Gatekeeper (PID: {ois_pid}) shutdown completed successfully.")
        self.ois_proc = None
        self.ownership.owns_ois = False
        self.ownership.ois_pid = None


# ---------------------------------------------------------------------------
# Startup Error & User Alert Helpers
# ---------------------------------------------------------------------------

def show_startup_error(title: str, message: str) -> None:
    """
    Displays an actionable startup error message:
    1. Writes to loguru (log file + console).
    2. Writes to stderr.
    3. If running on Windows in desktop/GUI mode (pythonw.exe, no console, or interactive),
       displays a native Windows MessageBox so the double-click operator is never left with silence.
    """
    logger.error(f"[STARTUP_ERROR] {title}: {message}")
    if sys.platform == "win32":
        try:
            # Never show blocking modal dialogs during automated tests or CI runs
            if not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("CI"):
                import ctypes
                # Check if running under pythonw.exe or without an attached interactive console
                is_gui = not sys.stdin or not hasattr(sys.stdin, "isatty") or not sys.stdin.isatty() or "pythonw" in sys.executable.lower()
                if is_gui:
                    ctypes.windll.user32.MessageBoxW(0, message, f"TAI Startup Error — {title}", 0x10 | 0x00)
        except Exception:
            pass
    try:
        print(f"[!] {title}: {message}", file=sys.stderr)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Main Public Entry Point
# ---------------------------------------------------------------------------

def launch_control_center_desktop(
    host: str = "127.0.0.1",
    port: int = 8765,
    wait_for_window: bool = True,
    force_restart_server: bool = False,
    ois_host: str = DEFAULT_OIS_HOST,
    ois_port: int = DEFAULT_OIS_PORT,
    ois_backend_dir: Optional[Path] = None,
    ois_python_exe: Optional[Path] = None,
    ois_readiness_timeout: float = DEFAULT_OIS_READINESS_TIMEOUT,
    ois_startup_log: Optional[Path] = None,
    require_ois: Optional[bool] = None,
) -> int:
    """
    Main entry point for `tai` desktop experience.
    Ensures local server is running, then launches or focuses a dedicated standalone desktop window.
    Supervises lifecycle and exits cleanly when window is closed.
    """
    supervisor = LauncherLifecycleSupervisor(
        host=host,
        port=port,
        ois_host=ois_host,
        ois_port=ois_port,
        ois_backend_dir=ois_backend_dir,
        ois_python_exe=ois_python_exe,
        ois_readiness_timeout=ois_readiness_timeout,
        ois_startup_log=ois_startup_log,
    )

    try:
        # Focus a running window before cold-start setup and dependency checks.
        if supervisor.check_existing_instance(force_restart_server=force_restart_server):
            return 0

        # Validate core runtime Python dependencies before starting services.
        dep_ok, dep_msg = validate_startup_dependencies()
        if not dep_ok:
            show_startup_error("Missing Python Dependencies", dep_msg)
            return 1

        from modules.ois_client import is_ois_required

        ois_is_required = is_ois_required() if require_ois is None else bool(require_ois)
        supervisor.ownership.ois_required = ois_is_required

        # 1.5. Validate production environment and database connections
        try:
            from modules.control_center.startup_manager import validate_production_environment
            env_ok, env_reason, _ = validate_production_environment()
            if not env_ok:
                show_startup_error("Environment / Database Validation Failed", env_reason)
                supervisor.shutdown(reason="ENV_VALIDATION_FAILED")
                return 1
        except Exception as env_err:
            tb_env = traceback.format_exc()
            show_startup_error("Environment Validation Exception", f"{env_err}\n\n{tb_env}")
            supervisor.shutdown(reason="ENV_VALIDATION_ERROR")
            return 1

        # 2. Optional OIS Integration vs. Explicit Strict OIS Enforcement (Standalone TAI by default)
        if ois_is_required:
            if not supervisor.ensure_ois_gatekeeper():
                gk_state = getattr(supervisor.ownership, "ois_gatekeeper_state", "UNVERIFIED")
                detail_err = getattr(supervisor.ownership, "ois_last_error", None)
                extra = f"\nState: {gk_state}\nDetails: {detail_err}" if detail_err else f"\nState: {gk_state}"
                msg = (
                    f"Failed to verify or start OIS Gatekeeper on http://{ois_host}:{ois_port}.\n"
                    "Startup aborted (fail-closed)."
                    f"{extra}\n\n"
                    f"Please verify OIS backend health or ensure port {ois_port} is not blocked by an unrelated application."
                )
                show_startup_error("OIS Gatekeeper Startup Failed", msg)
                supervisor.shutdown(reason="OIS_GATEKEEPER_FAILED")
                return 1

        # 3. Start Control Center server (only after mandatory service checks pass)
        if not supervisor.start_server(force_restart=force_restart_server):
            err_detail = supervisor.last_startup_error or (
                f"Please check if another application is holding port {port} or inspect logs/launcher.log."
            )
            msg = (
                f"Failed to initialize TAI Control Center server on http://{host}:{port}.\n"
                f"{err_detail}"
            )
            show_startup_error("Control Center Server Initialization Failed", msg)
            supervisor.shutdown(reason="SERVER_START_FAILED")
            return 1

        # 4. Launch browser application window
        if not supervisor.launch_browser():
            msg = (
                f"Failed to launch desktop browser application window for http://{host}:{port}.\n"
                "Check logs/launcher.log for details."
            )
            show_startup_error("Control Center Browser Launch Failed", msg)
            supervisor.shutdown(reason="BROWSER_LAUNCH_FAILED")
            return 1

        # 5. Discover window and bind HWND
        if not supervisor.discover_and_bind_window():
            msg = (
                f"Control Center browser window failed to appear or exited immediately for http://{host}:{port}.\n"
                "Check logs/launcher.log and logs/control_center_server.log for details."
            )
            logger.warning("[LAUNCHER] Browser window failed to appear or exited early.")
            show_startup_error("Control Center Window Failed", msg)
            supervisor.shutdown(reason="WINDOW_DISCOVERY_FAILED")
            return 1

        if not ois_is_required:
            threading.Thread(
                target=supervisor.probe_optional_ois_status, name="TAI-Optional-OIS", daemon=True,
            ).start()

        # 6. Supervise lifecycle if requested (default True for CLI execution)
        if wait_for_window:
            return supervisor.supervise()

        return 0
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error(f"[LAUNCHER] Unhandled launcher exception: {exc}\n{tb}")
        show_startup_error("Unhandled Startup Exception", f"{exc}\n\nCheck logs/launcher.log for complete diagnostic details.")
        try:
            supervisor.shutdown(reason="UNHANDLED_EXCEPTION")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(launch_control_center_desktop(wait_for_window=True))
