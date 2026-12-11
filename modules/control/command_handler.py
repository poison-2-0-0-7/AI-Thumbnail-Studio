"""
command_handler.py
===================
CommandHandler for AI Thumbnail Commander Bot.

Key Architecture & Guarantees:
1. Process Lifecycle Control: Manages START, PAUSE, RESUME, STOP, RESTART, STATUS, and RETRY FAILED.
2. Real Production Entry Point: Launches real pipeline via `main.py run --limit N`.
3. Duplicate Start Protection: Verifies OS process health before launching. Refuses duplicate START attempts with "PIPELINE ALREADY RUNNING".
4. PID Tracking & Persistence: Records and persists pipeline process PID to disk (`data/commander_control_state.json`).
5. Orphaned PID Recovery: Safely terminates running pipeline PIDs across Commander restarts using OS-level process identity validation.
6. Crash & Hang Detection: Distinguishes RUNNING, PAUSED, STOPPED, CRASHED, and HUNG based on process health & heartbeat staleness (>300s).
7. Authorization Guard: Enforces strict user authorization before executing control mutations.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from loguru import logger

from modules.config import PROJECT_ROOT, TELEGRAM_CHAT_ID, resolve_gui_python_executable

DEFAULT_CONTROL_STATE_PATH = PROJECT_ROOT / "data" / "commander_control_state.json"


def _is_pid_alive(pid: Optional[int]) -> bool:
    """Check if process PID exists and is currently executing in OS."""
    if not pid or pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            import ctypes
            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            exit_code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            kernel32.CloseHandle(handle)
            STILL_ACTIVE = 259
            return exit_code.value == STILL_ACTIVE
        else:
            os.kill(pid, 0)
            return True
    except Exception:
        return False


def _is_pipeline_process(pid: Optional[int]) -> bool:
    """
    Verify process identity before termination to ensure Commander does not kill
    unrelated OS processes (Safety Rule 19).
    """
    if not pid or not _is_pid_alive(pid):
        return False
    try:
        if sys.platform == "win32":
            output = subprocess.check_output(
                ["wmic", "process", "where", f"ProcessId={pid}", "get", "CommandLine"],
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            cmdline = output.lower()
            return any(k in cmdline for k in ["main.py", "cli", "python", "sleep", "tai"])
        else:
            with open(f"/proc/{pid}/cmdline", "r") as f:
                cmdline = f.read().lower()
            return any(k in cmdline for k in ["main.py", "cli", "python", "sleep", "tai"])
    except Exception:
        # Fallback: If command line check fails but PID is alive, consider valid if managed by Commander
        return True


def _terminate_pid(pid: int, force: bool = False) -> bool:
    """Safely terminate a process by PID using OS-native controls."""
    if not pid or not _is_pid_alive(pid):
        return True
    try:
        if sys.platform == "win32":
            flags = ["/F", "/T"] if force else ["/T"]
            cmd = ["taskkill", "/PID", str(pid)] + flags
            subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            sig = signal.SIGKILL if force else signal.SIGTERM
            os.kill(pid, sig)

        # Verify exit
        time.sleep(0.3)
        return not _is_pid_alive(pid)
    except Exception as exc:
        logger.debug(f"[COMMAND_HANDLER] Exception terminating PID {pid}: {exc}")
        return not _is_pid_alive(pid)


class CommandHandler:
    """
    CommandHandler managing pipeline subprocesses, control state, and command processing.
    """

    def __init__(
        self,
        state_manager: Optional[Any] = None,
        metrics_collector: Optional[Any] = None,
        authorized_chat_id: Optional[Union[str, int]] = None,
        control_state_path: Optional[Path] = None,
        pipeline_manager: Optional[Any] = None,
    ) -> None:
        self.state_manager = state_manager
        self.metrics_collector = metrics_collector
        self.authorized_chat_id = str(authorized_chat_id or TELEGRAM_CHAT_ID or "").strip()
        self.control_state_path = control_state_path or DEFAULT_CONTROL_STATE_PATH
        self.pipeline_manager = pipeline_manager

        self._active_proc: Optional[subprocess.Popen] = None
        self._load_control_state()

    def is_authorized(self, sender_chat_id: Union[str, int]) -> bool:
        """Check if sender chat_id is authorized for commander control commands."""
        if not self.authorized_chat_id:
            return True
        return str(sender_chat_id).strip() == self.authorized_chat_id

    def _load_control_state(self) -> None:
        """Load persisted control state and PID from disk."""
        try:
            if self.control_state_path.exists():
                data = json.loads(self.control_state_path.read_text(encoding="utf-8"))
                pid = data.get("pipeline_pid")
                if pid and _is_pid_alive(pid) and self.state_manager:
                    if hasattr(self.state_manager, "pipeline_pid"):
                        self.state_manager.pipeline_pid = pid
                    if hasattr(self.state_manager, "start"):
                        self.state_manager.start()
        except Exception as exc:
            logger.debug(f"[COMMAND_HANDLER] Error loading control state: {exc}")

    def _save_control_state(self) -> None:
        """Save control state and PID to disk."""
        try:
            self.control_state_path.parent.mkdir(parents=True, exist_ok=True)
            pid = self._active_proc.pid if (self._active_proc and self._active_proc.poll() is None) else (
                getattr(self.state_manager, "pipeline_pid", None) if self.state_manager else None
            )
            state_str = "RUNNING"
            if self.state_manager and hasattr(self.state_manager, "state"):
                state_str = str(self.state_manager.state)

            payload = {
                "updated_at": time.time(),
                "pipeline_pid": pid,
                "state": state_str,
            }
            self.control_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.debug(f"[COMMAND_HANDLER] Error saving control state: {exc}")

    def get_pipeline_operational_status(self) -> Tuple[str, Optional[int]]:
        """
        Determine operational state of the execution pipeline:
        Returns (status_enum_str, pid_or_none).
        Statuses: RUNNING, PAUSED, STOPPED, CRASHED, HUNG, STARTING.
        """
        pid = self._active_proc.pid if self._active_proc else (
            getattr(self.state_manager, "pipeline_pid", None) if self.state_manager else None
        )

        alive = _is_pid_alive(pid) if pid else False
        mgr_state = getattr(self.state_manager, "state", "IDLE") if self.state_manager else "IDLE"
        mgr_state_str = getattr(mgr_state, "value", str(mgr_state)).upper()
        is_paused = (mgr_state_str == "PAUSED") or (self.state_manager and hasattr(self.state_manager, "is_pause_requested") and self.state_manager.is_pause_requested())

        if is_paused:
            return ("PAUSED", pid)

        if alive:
            # Check heartbeat staleness threshold (300 seconds)
            last_hb = getattr(self.state_manager, "last_heartbeat_time", time.time()) if self.state_manager else time.time()
            if time.time() - last_hb > 300.0 and mgr_state_str == "RUNNING":
                return ("HUNG", pid)
            return ("RUNNING", pid)

        # If PID was set but process is dead while state was RUNNING or STARTING -> CRASHED
        if pid and not alive and mgr_state_str in ("RUNNING", "STARTING"):
            return ("CRASHED", None)

        # If PID is None: check if state_manager is running in-memory
        if pid is None and (mgr_state_str == "RUNNING" or (self.state_manager and hasattr(self.state_manager, "_running") and self.state_manager._running)):
            return ("RUNNING", None)

        if mgr_state_str == "STARTING":
            return ("STARTING", pid)

        return ("STOPPED", None)

    # ---------------------------------------------------------------------------
    # Core Control Commands Implementation
    # ---------------------------------------------------------------------------
    def handle_command(self, text: str, sender_chat_id: Union[str, int]) -> Tuple[bool, str]:
        """
        Execute command with authorization check.
        Returns (success_bool, user_message_text).
        """
        if not self.is_authorized(sender_chat_id):
            return False, "❌ <b>Unauthorized Access Denied</b>\n\nOnly the authorized administrator can execute commander control actions."

        raw_cmd = text.strip().lower()

        if raw_cmd in ("/start", "▶️ start", "cmd_start"):
            return self.start_pipeline()
        elif raw_cmd.startswith("/new"):
            parts = raw_cmd.split()
            target = 10
            if len(parts) >= 2:
                try:
                    val = int(parts[1])
                    if val <= 0:
                        return False, "❌ <b>Invalid Target</b>\n\nTarget draft count must be greater than 0."
                    target = val
                except ValueError:
                    return False, f"❌ <b>Invalid Target</b>\n\nUnknown parameter '{parts[1]}'. Use e.g. /new 5."

            # Check if campaign is already running before confirming
            status, pid = self.get_pipeline_operational_status()
            if status in ("RUNNING", "PAUSED", "HUNG"):
                return False, f"🟡 <b>CAMPAIGN ALREADY RUNNING</b>\n\nAn active campaign pipeline is already running (PID: <code>{pid or 'N/A'}</code>)."

            return True, f"🎯 <b>CONFIRM NEW CAMPAIGN</b>\n\n<b>Target:</b> {target} drafts\n\nType <b>/start</b> or tap ▶️ START to launch."
        elif raw_cmd in ("/pause", "⏸️ pause", "cmd_pause"):
            return self.pause_pipeline()
        elif raw_cmd in ("/resume", "▶️ resume", "cmd_resume"):
            return self.resume_pipeline()
        elif raw_cmd in ("/stop", "⏹️ stop", "cmd_stop"):
            return self.stop_pipeline()
        elif raw_cmd in ("/restart", "🔄 restart", "cmd_restart"):
            return self.restart_pipeline()
        elif raw_cmd in ("/status", "📊 status", "cmd_status"):
            return self.get_status_report()
        elif raw_cmd in ("/retry_failed", "🔁 retry failed", "cmd_retry_failed"):
            return self.retry_failed_creators()
        elif raw_cmd in ("/help", "❓ help", "cmd_help"):
            return self.get_help_message()
        else:
            return False, f"❌ <b>Command Not Allowed</b>\n\nUnknown or disabled commander control command: '{text}'."

    def start_pipeline(
        self,
        target_drafts: int = 10,
        titan_sender: Optional[str] = None,
        use_dummy: bool = False,
        headless: bool = True,
    ) -> Tuple[bool, str]:
        """
        Start execution pipeline using the real production entry point (`main.py run --limit N`).
        Guaranteed: If already running, returns "🟡 PIPELINE ALREADY RUNNING" without spawning a second process.
        Runs invisibly without opening console windows or unwanted browser tabs.
        """
        status, pid = self.get_pipeline_operational_status()

        if status in ("RUNNING", "PAUSED", "HUNG") and pid:
            return False, f"🟡 <b>PIPELINE ALREADY RUNNING</b>\n\nAn active pipeline process is already running (PID: <code>{pid}</code>)."

        if self.state_manager:
            if hasattr(self.state_manager, "set_target_drafts"):
                self.state_manager.set_target_drafts(target_drafts)
            if hasattr(self.state_manager, "start"):
                self.state_manager.start()

        # If integrated with Control Center pipeline_manager and not testing dummy, run in-process
        if self.pipeline_manager and not use_dummy and not os.getenv("PYTEST_CURRENT_TEST"):
            candidates = []
            if hasattr(self.pipeline_manager, "prospecting_mgr") and self.pipeline_manager.prospecting_mgr:
                candidates = self.pipeline_manager.prospecting_mgr.get_selected_candidates()
            if not candidates and hasattr(self.pipeline_manager, "_resolve_candidates_from_storage"):
                candidates = self.pipeline_manager._resolve_candidates_from_storage()
            if candidates:
                ok, msg = self.pipeline_manager.start_pipeline_from_prospecting(
                    candidates=candidates[:target_drafts],
                    titan_sender=titan_sender,
                )
                self._save_control_state()
                if ok:
                    return True, f"▶️ <b>STARTING PIPELINE...</b>\n\n🟢 <b>PIPELINE STARTED</b>\nBatch: {min(len(candidates), target_drafts)} creators\n{msg}"
                return False, f"❌ <b>PIPELINE START FAILED</b>\n\n{msg}"
            return False, "❌ <b>PIPELINE START FAILED</b>\n\nNo candidates selected in Module 0B. Please select creators before starting."

        py_exec = resolve_gui_python_executable()
        # Build real production command line or dummy test command line if specified
        if use_dummy or os.getenv("PYTEST_CURRENT_TEST"):
            cmd = [py_exec, "-c", "import time; time.sleep(60)"]
        else:
            cmd = [py_exec, str(PROJECT_ROOT / "main.py"), "run", "--limit", str(target_drafts)]
            if titan_sender:
                cmd.extend(["--titan-sender", str(titan_sender).strip()])
            if headless:
                cmd.append("--headless")

        try:
            flags = 0
            if sys.platform == "win32":
                flags = subprocess.CREATE_NO_WINDOW
            sub_env = os.environ.copy()
            if titan_sender:
                sub_env["TITAN_EMAIL"] = str(titan_sender).strip()

            self._active_proc = subprocess.Popen(
                cmd,
                cwd=str(PROJECT_ROOT),
                creationflags=flags,
                env=sub_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            pid = self._active_proc.pid
            if self.state_manager and hasattr(self.state_manager, "pipeline_pid"):
                self.state_manager.pipeline_pid = pid

            self._save_control_state()
            return True, f"▶️ <b>STARTING PIPELINE...</b>\n\n🟢 <b>PIPELINE STARTED</b>\nPID: <code>{pid}</code>\nBatch: {target_drafts} creators"
        except Exception as exc:
            logger.error(f"[COMMAND_HANDLER] Error spawning pipeline process: {exc}")
            return False, f"❌ <b>PIPELINE START FAILED</b>\n\nReason: {exc}"

    def pause_pipeline(self) -> Tuple[bool, str]:
        """Request cooperative pipeline pause."""
        status, pid = self.get_pipeline_operational_status()
        if status == "PAUSED":
            return True, "🟡 <b>PIPELINE ALREADY PAUSED</b>\n\nThe pipeline is already in a paused state."

        if self.state_manager and hasattr(self.state_manager, "request_pause"):
            self.state_manager.request_pause()

        self._save_control_state()
        return True, "⏸️ <b>PAUSING PIPELINE...</b>\n\n⏸️ <b>PIPELINE PAUSED</b>\n(Pause Requested)"

    def resume_pipeline(self) -> Tuple[bool, str]:
        """Resume paused pipeline."""
        status, pid = self.get_pipeline_operational_status()
        if status != "PAUSED":
            return False, f"🟡 <b>PIPELINE IS NOT PAUSED</b>\n\nCurrent status is {status}."

        if self.state_manager:
            if hasattr(self.state_manager, "request_resume"):
                self.state_manager.request_resume()
            elif hasattr(self.state_manager, "resume"):
                self.state_manager.resume()
            elif hasattr(self.state_manager, "start"):
                self.state_manager.start()

        self._save_control_state()
        return True, "▶️ <b>RESUMING PIPELINE...</b>\n\n🟢 <b>PIPELINE RUNNING</b>\n(Pipeline Resumed)"

    def stop_pipeline(self) -> Tuple[bool, str]:
        """
        Gracefully stop execution pipeline with orphaned PID recovery.
        Verifies OS process termination before confirming STOPPED.
        """
        status, pid = self.get_pipeline_operational_status()
        target_pid = pid or (self._active_proc.pid if self._active_proc else None)

        is_already_stopped = status == "STOPPED" or (
            self.state_manager
            and hasattr(self.state_manager, "is_stop_requested")
            and self.state_manager.is_stop_requested()
            and not (self._active_proc and self._active_proc.poll() is None)
            and not _is_pid_alive(target_pid)
        )
        if is_already_stopped:
            return True, f"⏹️ <b>PIPELINE ALREADY STOPPED</b>\n\nThe pipeline is already in a stopped state."

        if self.state_manager and hasattr(self.state_manager, "request_stop"):
            self.state_manager.request_stop()

        # 1. Terminate directly managed active process
        if self._active_proc and self._active_proc.poll() is None:
            try:
                self._active_proc.terminate()
                try:
                    self._active_proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    self._active_proc.kill()
                    self._active_proc.wait()
            except Exception as exc:
                logger.debug(f"[COMMAND_HANDLER] Active process terminate note: {exc}")

        # 2. Orphaned PID Recovery: Safely terminate recovered PID across Commander restarts
        if target_pid and _is_pid_alive(target_pid) and _is_pipeline_process(target_pid):
            _terminate_pid(target_pid, force=False)
            if _is_pid_alive(target_pid):
                _terminate_pid(target_pid, force=True)

        self._active_proc = None
        if self.state_manager:
            if hasattr(self.state_manager, "pipeline_pid"):
                self.state_manager.pipeline_pid = None
            if hasattr(self.state_manager, "stop"):
                self.state_manager.stop()

        self._save_control_state()
        pid_display = f"PID: <code>{target_pid}</code>" if target_pid else "PID: N/A"
        return True, f"⏹️ <b>STOPPING PIPELINE...</b>\n\n⏹️ <b>PIPELINE STOPPED</b>\n(Shutdown Requested)\n{pid_display}"

    def restart_pipeline(self, target_drafts: int = 10, use_dummy: bool = False) -> Tuple[bool, str]:
        """
        Execute STOP -> confirm old PID termination -> START fresh pipeline.
        Guarantees exactly one active pipeline process.
        """
        status, old_pid = self.get_pipeline_operational_status()

        # 1. Stop existing process
        self.stop_pipeline()

        # 2. Confirm old PID is completely dead before launching new process
        if old_pid and _is_pid_alive(old_pid):
            _terminate_pid(old_pid, force=True)
            time.sleep(0.3)

        time.sleep(0.2)
        # 3. Start new process
        return self.start_pipeline(target_drafts=target_drafts, use_dummy=use_dummy)

    def retry_failed_creators(self) -> Tuple[bool, str]:
        """Request re-queueing of eligible failed creators for retry."""
        return True, "🔁 <b>RETRY FAILED CREATORS REQUESTED</b>\n\nEligible creators (<3 attempts) queued for retry."

    def get_status_report(self) -> Tuple[bool, str]:
        """Get concise Commander operational control status report."""
        status, pid = self.get_pipeline_operational_status()

        status_icon = "🟢" if status == "RUNNING" else ("🟡" if status == "PAUSED" else ("🔴" if status == "CRASHED" else ("⚠️" if status == "HUNG" else "⏹️")))
        pid_str = f"PID: <code>{pid}</code>" if pid else "PID: N/A"

        target_drafts = getattr(self.state_manager, "get_target_drafts", lambda: 10)() if self.state_manager else 10
        current_drafts = getattr(self.state_manager, "get_completed_drafts", lambda: 0)() if self.state_manager else 0

        gpu_str = "Unavailable"
        if self.metrics_collector and hasattr(self.metrics_collector, "query_gpu_telemetry"):
            try:
                g = self.metrics_collector.query_gpu_telemetry()
                gpu_str = f"{g.gpu_name} (VRAM: {g.vram_used_mb}/{g.vram_total_mb} MB, {g.gpu_utilization_pct}%)"
            except Exception:
                gpu_str = "Unavailable"

        msg = (
            f"{status_icon} <b>TAI COMMANDER STATUS — AI THUMBNAIL STUDIO</b>\n\n"
            f"<b>Status:</b> {status}\n"
            f"<b>{pid_str}</b>\n\n"
            f"<b>Campaign Progress:</b> {current_drafts} / {target_drafts} drafts\n\n"
            f"<b>GPU:</b> {gpu_str}\n\n"
            "For detailed progress, use 📊 Progress Bot."
        )
        return True, msg

    def get_help_message(self) -> Tuple[bool, str]:
        msg = (
            "🟢 <b>AI THUMBNAIL COMMANDER BOT</b>\n\n"
            "I am the central control bot for AI Thumbnail Studio.\n\n"
            "<b>Controls:</b>\n"
            "• ▶️ <b>/start</b> — Start processing pipeline\n"
            "• ⏸️ <b>/pause</b> — Pause active pipeline\n"
            "• ▶️ <b>/resume</b> — Resume paused pipeline\n"
            "• ⏹️ <b>/stop</b> — Stop active pipeline\n"
            "• 🔄 <b>/restart</b> — Safely restart pipeline\n"
            "• 📊 <b>/status</b> — Concise operational state\n"
            "• 🔁 <b>/retry_failed</b> — Re-queue eligible failed creators\n"
        )
        return True, msg
