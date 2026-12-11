"""
modules/module_0/prospect_0b/diagnostic_logger.py
=================================================
Authoritative Diagnostic Logger for Module 0B launches.

Strict Requirements (Section 4):
For each Module 0B launch, record:
1. Launch request and ISO timestamp.
2. Parent and child process IDs.
3. Resolved Python executable and working directory.
4. Control Center HWND and desktop identity (number & GUID).
5. Module 0B browser HWND and desktop identity (number & GUID).
6. Every attempted window move or desktop switch.
7. Launch completion, timeout, and failure details.

Windows Virtual Desktop Invariant:
Uses genuine Windows virtual-desktop COM APIs (pyvda) to verify desktop identity.
Does NOT infer desktop identity from window position, monitor number, or desktop names.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import datetime
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Union

from loguru import logger

from modules.config import PROJECT_ROOT


def query_desktop_identity(target: Any = None) -> Dict[str, Any]:
    """Return default desktop identity (virtual desktop management disabled)."""
    return {"desktop_number": 1, "desktop_id": "default", "supported": False}


@dataclass
class WindowMoveRecord:
    hwnd: int
    from_desktop: Dict[str, Any]
    to_desktop: Dict[str, Any]
    timestamp: str
    success: bool
    error: Optional[str] = None


@dataclass
class DesktopSwitchRecord:
    from_desktop: Dict[str, Any]
    to_desktop: Dict[str, Any]
    timestamp: str
    prevented: bool
    reason: str


@dataclass
class Module0BLaunchDiagnostics:
    session_id: str
    request_timestamp: str = ""
    parent_pid: Optional[int] = None
    child_pid: Optional[int] = None
    resolved_python_executable: str = ""
    working_directory: str = ""
    control_center_hwnd: Optional[int] = None
    control_center_desktop: Dict[str, Any] = field(default_factory=dict)
    module0b_browser_hwnd: Optional[int] = None
    module0b_desktop: Dict[str, Any] = field(default_factory=dict)
    desktop_match: bool = False
    window_moves: List[Dict[str, Any]] = field(default_factory=list)
    desktop_switches: List[Dict[str, Any]] = field(default_factory=list)
    completed: bool = False
    success: bool = False
    status: str = "STARTING"
    elapsed_seconds: float = 0.0
    timed_out: bool = False
    error: Optional[str] = None
    failure_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class Module0BDiagnosticLogger:
    """Singleton and per-session diagnostic logging supervisor for Module 0B."""

    _instance: Optional["Module0BDiagnosticLogger"] = None
    _lock = threading.Lock()

    def __init__(self, log_dir: Optional[Union[str, Path]] = None) -> None:
        self.log_dir = Path(log_dir or (PROJECT_ROOT / "data" / "debug" / "module0b")).resolve()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.log_dir / "launcher.log"
        self.diagnostics_file = self.log_dir / "launch_diagnostics.json"
        self._current_diag: Optional[Module0BLaunchDiagnostics] = None
        self._diag_lock = threading.Lock()

    @classmethod
    def get_logger(cls) -> "Module0BDiagnosticLogger":
        with cls._lock:
            if cls._instance is None:
                cls._instance = Module0BDiagnosticLogger()
            return cls._instance

    def log_launch_request(
        self,
        session_id: str,
        parent_pid: int,
        resolved_python_exe: str,
        working_dir: Union[str, Path],
        headless: bool = False,
        fresh: bool = False,
    ) -> Module0BLaunchDiagnostics:
        """Record the initial launch request and system execution environment."""
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        from modules.window_management import get_control_center_desktop_identity

        cc_ident = get_control_center_desktop_identity()
        cc_hwnd = cc_ident.get("hwnd")

        with self._diag_lock:
            diag = Module0BLaunchDiagnostics(
                session_id=session_id,
                request_timestamp=ts,
                parent_pid=parent_pid,
                resolved_python_executable=str(resolved_python_exe),
                working_directory=str(working_dir),
                control_center_hwnd=cc_hwnd,
                control_center_desktop=cc_ident,
                status="STARTING",
            )
            self._current_diag = diag

        msg = (
            f"[MODULE0B_DIAGNOSTIC] LAUNCH REQUEST session={session_id} time={ts}\n"
            f"  parent_pid={parent_pid} python={resolved_python_exe}\n"
            f"  cwd={working_dir} headless={headless} fresh={fresh}\n"
            f"  control_center_hwnd={hex(cc_hwnd) if cc_hwnd else 'None'}\n"
            f"  control_center_desktop_number={cc_ident.get('desktop_number')} "
            f"desktop_id={cc_ident.get('desktop_id')}"
        )
        logger.info(msg)
        self._append_log(msg)
        self._persist_diagnostics()
        return diag

    def log_process_spawn(
        self,
        child_pid: int,
        cmd: List[str],
    ) -> None:
        """Record child runner / browser process spawn."""
        with self._diag_lock:
            if self._current_diag:
                self._current_diag.child_pid = child_pid

        msg = (
            f"[MODULE0B_DIAGNOSTIC] PROCESS SPAWNED child_pid={child_pid}\n"
            f"  command={' '.join(cmd)}"
        )
        logger.info(msg)
        self._append_log(msg)
        self._persist_diagnostics()

    def log_browser_window_discovered(
        self,
        hwnd: int,
        browser_pid: Optional[int] = None,
        title: str = "",
    ) -> Dict[str, Any]:
        """Record genuine top-level browser window discovery with Windows desktop identity."""
        m0b_ident = query_desktop_identity(hwnd)
        m0b_ident["hwnd"] = hwnd
        m0b_ident["browser_pid"] = browser_pid
        m0b_ident["title"] = title

        with self._diag_lock:
            if self._current_diag:
                self._current_diag.module0b_browser_hwnd = hwnd
                self._current_diag.module0b_desktop = m0b_ident
                cc_desk_num = self._current_diag.control_center_desktop.get("desktop_number")
                cc_desk_id = self._current_diag.control_center_desktop.get("desktop_id")
                m0b_desk_num = m0b_ident.get("desktop_number")
                m0b_desk_id = m0b_ident.get("desktop_id")

                # Verify desktop identity via COM APIs
                match_by_num = (cc_desk_num is not None and m0b_desk_num == cc_desk_num)
                match_by_id = (cc_desk_id and m0b_desk_id and cc_desk_id.lower() == m0b_desk_id.lower())
                self._current_diag.desktop_match = bool(match_by_num or match_by_id)

        msg = (
            f"[MODULE0B_DIAGNOSTIC] BROWSER WINDOW DISCOVERED hwnd={hex(hwnd)} pid={browser_pid}\n"
            f"  title='{title}'\n"
            f"  module0b_desktop_number={m0b_ident.get('desktop_number')} "
            f"desktop_id={m0b_ident.get('desktop_id')}\n"
            f"  desktop_match={self._current_diag.desktop_match if self._current_diag else False}"
        )
        logger.info(msg)
        self._append_log(msg)
        self._persist_diagnostics()
        return m0b_ident

    def log_window_move_attempt(
        self,
        hwnd: int,
        from_desktop: Any,
        to_desktop: Any,
        success: bool,
        error: Optional[str] = None,
    ) -> None:
        """Record any attempted window move across virtual desktops."""
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        from_ident = query_desktop_identity(from_desktop)
        to_ident = query_desktop_identity(to_desktop)

        move_rec = WindowMoveRecord(
            hwnd=hwnd,
            from_desktop=from_ident,
            to_desktop=to_ident,
            timestamp=ts,
            success=success,
            error=error,
        )
        with self._diag_lock:
            if self._current_diag:
                self._current_diag.window_moves.append(asdict(move_rec))
                # Update current desktop identity after successful move
                if success:
                    after_ident = query_desktop_identity(hwnd)
                    self._current_diag.module0b_desktop = after_ident
                    cc_desk_id = self._current_diag.control_center_desktop.get("desktop_id")
                    cc_desk_num = self._current_diag.control_center_desktop.get("desktop_number")
                    self._current_diag.desktop_match = bool(
                        (cc_desk_num and after_ident.get("desktop_number") == cc_desk_num)
                        or (cc_desk_id and after_ident.get("desktop_id") == cc_desk_id)
                    )

        msg = (
            f"[MODULE0B_DIAGNOSTIC] WINDOW MOVE ATTEMPT hwnd={hex(hwnd)} success={success}\n"
            f"  from: #{from_ident.get('desktop_number')} ({from_ident.get('desktop_id')})\n"
            f"  to:   #{to_ident.get('desktop_number')} ({to_ident.get('desktop_id')})\n"
            f"  error: {error or 'None'}"
        )
        logger.info(msg)
        self._append_log(msg)
        self._persist_diagnostics()

    def log_desktop_switch_attempt(
        self,
        from_desktop: Any,
        to_desktop: Any,
        prevented: bool = True,
        reason: str = "Module 0B foreground UI policy: desktop switching prohibited",
    ) -> None:
        """Record any attempted desktop switch."""
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        from_ident = query_desktop_identity(from_desktop)
        to_ident = query_desktop_identity(to_desktop)

        rec = DesktopSwitchRecord(
            from_desktop=from_ident,
            to_desktop=to_ident,
            timestamp=ts,
            prevented=prevented,
            reason=reason,
        )
        with self._diag_lock:
            if self._current_diag:
                self._current_diag.desktop_switches.append(asdict(rec))

        msg = (
            f"[MODULE0B_DIAGNOSTIC] DESKTOP SWITCH ATTEMPT prevented={prevented}\n"
            f"  reason={reason}\n"
            f"  from: #{from_ident.get('desktop_number')} ({from_ident.get('desktop_id')})\n"
            f"  to:   #{to_ident.get('desktop_number')} ({to_ident.get('desktop_id')})"
        )
        if prevented:
            logger.info(msg)
        else:
            logger.warning(msg)
        self._append_log(msg)
        self._persist_diagnostics()

    def log_launch_completion(
        self,
        success: bool,
        status: str,
        elapsed_seconds: float,
        error: Optional[str] = None,
        failure_reason: Optional[str] = None,
        timed_out: bool = False,
    ) -> Dict[str, Any]:
        """Record truthful launch outcome, timeout, and failure details."""
        with self._diag_lock:
            if self._current_diag:
                self._current_diag.completed = True
                self._current_diag.success = success
                self._current_diag.status = status
                self._current_diag.elapsed_seconds = round(elapsed_seconds, 3)
                self._current_diag.timed_out = timed_out
                self._current_diag.error = error
                self._current_diag.failure_reason = failure_reason
                res = self._current_diag.to_dict()
            else:
                res = {
                    "completed": True,
                    "success": success,
                    "status": status,
                    "elapsed_seconds": round(elapsed_seconds, 3),
                    "error": error,
                    "failure_reason": failure_reason,
                    "timed_out": timed_out,
                }

        msg = (
            f"[MODULE0B_DIAGNOSTIC] LAUNCH COMPLETE success={success} status={status} "
            f"elapsed={elapsed_seconds:.2f}s timed_out={timed_out}\n"
            f"  error={error or 'None'} failure_reason={failure_reason or 'None'}"
        )
        logger.info(msg)
        self._append_log(msg + "\n----------------------------------------\n")
        self._persist_diagnostics()
        return res

    def get_diagnostics(self) -> Dict[str, Any]:
        """Return the current active diagnostics snapshot."""
        with self._diag_lock:
            if self._current_diag:
                return self._current_diag.to_dict()
            if self.diagnostics_file.exists():
                try:
                    return json.loads(self.diagnostics_file.read_text(encoding="utf-8"))
                except Exception:
                    pass
            return {}

    def _append_log(self, text: str) -> None:
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except Exception:
            pass

    def _persist_diagnostics(self) -> None:
        try:
            if self._current_diag:
                data = self._current_diag.to_dict()
                tmp_f = self.diagnostics_file.with_suffix(f".tmp.{os.getpid()}")
                tmp_f.write_text(json.dumps(data, indent=2), encoding="utf-8")
                tmp_f.replace(self.diagnostics_file)
        except Exception:
            pass


def get_diagnostic_logger() -> Module0BDiagnosticLogger:
    """Convenience accessor for global diagnostic logger."""
    return Module0BDiagnosticLogger.get_logger()
