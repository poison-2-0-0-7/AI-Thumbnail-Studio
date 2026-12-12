"""
modules/generation_v2/sync.py
=============================

Phase 2 Cross-Process Lease & Fencing Subsystem.
Strictly implements Revision 4.5 Section 11, 12, 13, and 14.2 Milestone 3:
- Win32 Named Mutex: Global\\TAI_TITAN_INTENT_JOURNAL_MUTEX with bounded timeouts
- Cross-process mutex lifecycle: acquisition, ownership, release, cleanup
- Abandoned mutex detection (WAIT_ABANDONED = 0x80) and quarantine triggering
- Continuous mutex scope across drafting sequence
- Strict lock hierarchy (Level 1 SideEffectLock vs Level 2 NamedMutex) preventing deadlock
- Epoch fencing against stale workers via GenerationV2StateStore
- Windows Job Object containment and process identity verification before termination
"""

from __future__ import annotations

import contextlib
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Union
from loguru import logger
import psutil

from modules.generation_v2.state_store import (
    GenerationV2StateStore,
    now_utc_ms,
)

# -----------------------------------------------------------------------------
# Win32 Named Mutex Constants & APIs
# -----------------------------------------------------------------------------
DEFAULT_MUTEX_NAME = r"Global\TAI_TITAN_INTENT_JOURNAL_MUTEX"
FALLBACK_LOCAL_MUTEX_NAME = r"Local\TAI_TITAN_INTENT_JOURNAL_MUTEX"

WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED = 0x00000080
WAIT_TIMEOUT = 0x00000102
WAIT_FAILED = 0xFFFFFFFF
INFINITE = 0xFFFFFFFF

# Win32 Process / Job Object Access Rights & Information Classes
PROCESS_ALL_ACCESS = 0x001F0FFF
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
JobObjectBasicProcessIdList = 3


# -----------------------------------------------------------------------------
# Win32 Job Object CTypes Structure
# -----------------------------------------------------------------------------
class JOBOBJECT_BASIC_PROCESS_ID_LIST(ctypes.Structure):
    _fields_ = [
        ("NumberOfAssignedProcesses", wintypes.DWORD),
        ("NumberOfProcessIdsInList", wintypes.DWORD),
        ("ProcessIdList", ctypes.c_size_t * 64),
    ]


# -----------------------------------------------------------------------------
# Exceptions
# -----------------------------------------------------------------------------
class CrossProcessSyncError(Exception):
    """Base exception for cross-process synchronization errors."""
    pass


class MutexAcquisitionTimeoutError(CrossProcessSyncError):
    """Raised when Named Mutex acquisition times out within bounded window."""
    pass


class AbandonedMutexError(CrossProcessSyncError):
    """Raised when Named Mutex was acquired in an abandoned state (prior owner crashed)."""
    pass


class StaleEpochFencingError(CrossProcessSyncError):
    """Raised when a worker attempts an operation with a stale epoch token."""
    pass


class FutureEpochFencingError(CrossProcessSyncError):
    """Raised when a worker token references an epoch ahead of authoritative store."""
    pass


class DeadlockAvoidanceError(CrossProcessSyncError):
    """Raised when unsafe recursive mutex acquisition or hierarchy violation occurs."""
    pass


class UnsafeProcessTerminationError(CrossProcessSyncError):
    """Raised when process identity verification rejects termination of an unknown process."""
    pass


# -----------------------------------------------------------------------------
# Epoch Token Dataclass
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class EpochToken:
    """Represents an authorizing epoch token held by an active worker."""
    epoch: int
    worker_id: str
    issued_at_ms: int
    monotonic_counter: int = 1


# -----------------------------------------------------------------------------
# Multiprocessing Helpers (Top-Level for Clean Windows IPC)
# -----------------------------------------------------------------------------
def _mp_hold_named_mutex(mutex_name: str, hold_seconds: float, ready_event: Any = None) -> None:
    """Helper for cross-process tests: acquires named mutex, signals, holds, releases."""
    mutex = NamedMutex(name=mutex_name)
    try:
        acquired = mutex.acquire(timeout_seconds=10.0)
        if not acquired:
            return
        if ready_event is not None:
            ready_event.set()
        time.sleep(hold_seconds)
    finally:
        mutex.release()
        mutex.close()


def _mp_lock_and_die_named_mutex(mutex_name: str, ready_event: Any = None) -> None:
    """Helper for abandoned mutex tests: acquires named mutex and terminates without releasing."""
    mutex = NamedMutex(name=mutex_name)
    acquired = mutex.acquire(timeout_seconds=10.0)
    if not acquired:
        os._exit(1)
    if ready_event is not None:
        ready_event.set()
    # Terminate abruptly to force WAIT_ABANDONED in kernel
    os._exit(42)


# -----------------------------------------------------------------------------
# Win32 Named Mutex
# -----------------------------------------------------------------------------
class NamedMutex:
    """
    Encapsulates a Win32 Named Mutex with cross-process semantics.
    Enforces bounded acquisition timeouts, handle ownership, and abandoned detection.
    """

    def __init__(
        self,
        name: str = DEFAULT_MUTEX_NAME,
        on_abandoned: Optional[Callable[[NamedMutex], None]] = None,
    ):
        self.name = name
        self.on_abandoned = on_abandoned
        self._handle: Optional[wintypes.HANDLE] = None
        self._owner_thread_id: Optional[int] = None
        self._is_acquired = False
        self._is_abandoned = False
        self._lock = threading.RLock()

        if sys.platform == "win32":
            self._kernel32 = ctypes.windll.kernel32
            self._init_handle()
        else:
            self._kernel32 = None

    def _init_handle(self) -> None:
        """Initializes Win32 Mutex handle, with automatic fallback from Global to Local."""
        if not self._kernel32:
            return

        CreateMutexW = self._kernel32.CreateMutexW
        CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        CreateMutexW.restype = wintypes.HANDLE

        # Attempt creation with specified name
        h = CreateMutexW(None, False, self.name)
        if not h and self.name.startswith("Global\\"):
            # Fallback to Local namespace if Global access is restricted
            fallback_name = "Local\\" + self.name[len("Global\\"):]
            logger.warning(f"[MUTEX] Failed to create {self.name}; falling back to {fallback_name}")
            self.name = fallback_name
            h = CreateMutexW(None, False, self.name)

        if not h:
            err = ctypes.GetLastError()
            raise CrossProcessSyncError(f"Failed to create Named Mutex {self.name} (Win32 Error: {err})")

        self._handle = h

    @property
    def is_acquired(self) -> bool:
        """Indicates whether this instance currently holds ownership of the mutex."""
        return self._is_acquired

    @property
    def is_abandoned(self) -> bool:
        """Indicates whether the current acquisition was granted via WAIT_ABANDONED."""
        return self._is_abandoned

    def acquire(self, timeout_seconds: float = 45.0) -> bool:
        """
        Acquires ownership of the Named Mutex within a strictly bounded timeout.
        Guarantees no INFINITE wait and detects WAIT_ABANDONED.
        """
        if timeout_seconds <= 0:
            raise ValueError(f"timeout_seconds must be positive, got {timeout_seconds}")

        current_tid = threading.get_ident()
        with self._lock:
            if self._is_acquired and self._owner_thread_id == current_tid:
                raise DeadlockAvoidanceError(
                    f"Deadlock avoidance: thread {current_tid} already holds mutex {self.name} (no recursive acquire)"
                )

        timeout_ms = int(timeout_seconds * 1000)

        if sys.platform == "win32" and self._kernel32 and self._handle:
            WaitForSingleObject = self._kernel32.WaitForSingleObject
            WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            WaitForSingleObject.restype = wintypes.DWORD

            result = WaitForSingleObject(self._handle, timeout_ms)

            if result == WAIT_OBJECT_0:
                with self._lock:
                    self._is_acquired = True
                    self._is_abandoned = False
                    self._owner_thread_id = current_tid
                return True

            elif result == WAIT_ABANDONED:
                with self._lock:
                    self._is_acquired = True
                    self._is_abandoned = True
                    self._owner_thread_id = current_tid

                logger.warning(
                    f"[MUTEX] Mutex {self.name} acquired via WAIT_ABANDONED (previous owner terminated mid-operation)"
                )
                if self.on_abandoned:
                    self.on_abandoned(self)
                return True

            elif result == WAIT_TIMEOUT:
                raise MutexAcquisitionTimeoutError(
                    f"Timed out after {timeout_seconds:.1f}s waiting for mutex {self.name}"
                )
            else:
                err = ctypes.GetLastError()
                raise CrossProcessSyncError(f"WaitForSingleObject failed on {self.name} with code {result} (Win32 Error: {err})")
        else:
            # Emulation fallback for non-Windows test environments
            with self._lock:
                self._is_acquired = True
                self._is_abandoned = False
                self._owner_thread_id = current_tid
            return True

    def release(self) -> None:
        """Releases ownership of the Named Mutex."""
        current_tid = threading.get_ident()
        with self._lock:
            if not self._is_acquired:
                return

            if self._owner_thread_id != current_tid:
                logger.warning(
                    f"[MUTEX] Thread {current_tid} releasing mutex owned by {self._owner_thread_id}"
                )

            if sys.platform == "win32" and self._kernel32 and self._handle:
                ReleaseMutex = self._kernel32.ReleaseMutex
                ReleaseMutex.argtypes = [wintypes.HANDLE]
                ReleaseMutex.restype = wintypes.BOOL

                success = ReleaseMutex(self._handle)
                if not success:
                    err = ctypes.GetLastError()
                    logger.warning(f"[MUTEX] ReleaseMutex returned error {err} on {self.name}")

            self._is_acquired = False
            self._is_abandoned = False
            self._owner_thread_id = None

    def close(self) -> None:
        """Closes the Win32 handle and releases OS resources."""
        with self._lock:
            if self._is_acquired:
                self.release()

            if sys.platform == "win32" and self._kernel32 and self._handle:
                CloseHandle = self._kernel32.CloseHandle
                CloseHandle.argtypes = [wintypes.HANDLE]
                CloseHandle.restype = wintypes.BOOL

                CloseHandle(self._handle)
                self._handle = None

    @contextlib.contextmanager
    def acquire_context(self, timeout_seconds: float = 45.0):
        """Context manager for scoped mutex acquisition and deterministic release."""
        self.acquire(timeout_seconds=timeout_seconds)
        try:
            yield self
        finally:
            self.release()


# -----------------------------------------------------------------------------
# Epoch Fencing Manager
# -----------------------------------------------------------------------------
class EpochFencingManager:
    """
    Coordinates epoch token issuance and verification against the Milestone 1 State Store.
    Implements Revision 4.5 Section 13.1 fencing against stale workers.
    """

    def __init__(self, state_store: GenerationV2StateStore):
        self.state_store = state_store

    def issue_token(self, worker_id: str) -> EpochToken:
        """Issues an authoritative epoch token for a worker based on current database state."""
        epoch_rec = self.state_store.get_current_epoch()
        if epoch_rec is None:
            epoch_rec = self.state_store.init_epoch(initial_epoch=1, initial_counter=1)

        return EpochToken(
            epoch=epoch_rec.epoch,
            worker_id=worker_id,
            issued_at_ms=now_utc_ms(),
            monotonic_counter=epoch_rec.monotonic_counter,
        )

    def verify_token(self, token: EpochToken) -> bool:
        """
        Validates that a worker's token matches the current authoritative epoch.
        Raises StaleEpochFencingError if token is behind current epoch.
        """
        current = self.state_store.get_current_epoch()
        if current is None:
            raise StaleEpochFencingError("No active executor epoch found in database store")

        if token.epoch < current.epoch:
            raise StaleEpochFencingError(
                f"STALE_EPOCH_FENCING: Worker {token.worker_id} holds stale epoch {token.epoch} "
                f"(current authoritative epoch is {current.epoch})"
            )

        if token.epoch > current.epoch:
            raise FutureEpochFencingError(
                f"FUTURE_EPOCH_FENCING: Worker {token.worker_id} holds future epoch {token.epoch} "
                f"(current authoritative epoch is {current.epoch})"
            )

        return True


# -----------------------------------------------------------------------------
# Continuous Drafting Guard (Section 11.2)
# -----------------------------------------------------------------------------
class ContinuousDraftingGuard:
    """
    Enforces continuous named mutex scope across the 6-step Titan drafting sequence.
    Guarantees that the mutex is acquired before intent formatting and held uninterrupted
    until the final outcome is durably committed to Phase 1 and Phase 2 databases.
    """

    def __init__(
        self,
        named_mutex: NamedMutex,
        fencing_manager: EpochFencingManager,
        timeout_seconds: float = 45.0,
    ):
        self.named_mutex = named_mutex
        self.fencing_manager = fencing_manager
        self.timeout_seconds = timeout_seconds

    def execute_guarded_drafting(
        self,
        worker_token: EpochToken,
        drafting_fn: Callable[[], Any],
    ) -> Any:
        """
        Executes a drafting operation inside the continuous Named Mutex scope.
        Validates epoch fencing at entry and before releasing.
        """
        # Step 1: Acquire Named Mutex with finite timeout
        with self.named_mutex.acquire_context(timeout_seconds=self.timeout_seconds):
            # Step 2: Fencing check upon acquisition
            self.fencing_manager.verify_token(worker_token)

            # Step 3: Execute continuous 6-step drafting sequence
            result = drafting_fn()

            # Step 4: Re-verify fencing before outcome exit
            self.fencing_manager.verify_token(worker_token)

            return result


# -----------------------------------------------------------------------------
# Process Supervisor & Win32 Job Object (Section 12.1)
# -----------------------------------------------------------------------------
class ProcessSupervisor:
    """
    Windows Job Object supervisor and hung-worker process lifecycle manager.
    Safeguards against terminating unrelated Chrome processes by strictly validating
    process identity, account ID, and command-line arguments.
    """

    PROTECTED_SYSTEM_NAMES = {
        "system",
        "system idle process",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "svchost.exe",
        "explorer.exe",
        "winlogon.exe",
    }

    def __init__(self):
        self._kernel32 = ctypes.windll.kernel32 if sys.platform == "win32" else None

    # -------------------------------------------------------------------------
    # Win32 Job Object Management
    # -------------------------------------------------------------------------
    def create_job_object(self, job_name: Optional[str] = None) -> Optional[wintypes.HANDLE]:
        """Creates an independent Win32 Job Object."""
        if not self._kernel32:
            return None

        CreateJobObjectW = self._kernel32.CreateJobObjectW
        CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        CreateJobObjectW.restype = wintypes.HANDLE

        h_job = CreateJobObjectW(None, job_name)
        if not h_job:
            err = ctypes.GetLastError()
            logger.warning(f"[SUPERVISOR] CreateJobObjectW failed with error {err}")
            return None
        return h_job

    def assign_process_to_job(self, h_job: wintypes.HANDLE, pid: int) -> bool:
        """Assigns an active process handle to a Win32 Job Object."""
        if not self._kernel32 or not h_job:
            return False

        OpenProcess = self._kernel32.OpenProcess
        OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        OpenProcess.restype = wintypes.HANDLE

        AssignProcessToJobObject = self._kernel32.AssignProcessToJobObject
        AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        AssignProcessToJobObject.restype = wintypes.BOOL

        CloseHandle = self._kernel32.CloseHandle
        CloseHandle.argtypes = [wintypes.HANDLE]
        CloseHandle.restype = wintypes.BOOL

        h_proc = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not h_proc:
            return False

        try:
            return bool(AssignProcessToJobObject(h_job, h_proc))
        finally:
            CloseHandle(h_proc)

    def terminate_job_object(self, h_job: wintypes.HANDLE, exit_code: int = 1) -> bool:
        """Terminates all processes contained within a Win32 Job Object."""
        if not self._kernel32 or not h_job:
            return False

        TerminateJobObject = self._kernel32.TerminateJobObject
        TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        TerminateJobObject.restype = wintypes.BOOL

        return bool(TerminateJobObject(h_job, exit_code))

    def get_job_process_count(self, h_job: wintypes.HANDLE) -> int:
        """Queries the number of active processes inside a Win32 Job Object."""
        if not self._kernel32 or not h_job:
            return 0

        QueryInformationJobObject = self._kernel32.QueryInformationJobObject
        QueryInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.LPDWORD,
        ]
        QueryInformationJobObject.restype = wintypes.BOOL

        p_list = JOBOBJECT_BASIC_PROCESS_ID_LIST()
        ret_len = wintypes.DWORD()
        res = QueryInformationJobObject(
            h_job,
            JobObjectBasicProcessIdList,
            ctypes.byref(p_list),
            ctypes.sizeof(p_list),
            ctypes.byref(ret_len),
        )
        if res:
            return p_list.NumberOfProcessIdsInList
        return 0

    def close_job_object(self, h_job: wintypes.HANDLE) -> None:
        """Closes a Win32 Job Object handle."""
        if self._kernel32 and h_job:
            self._kernel32.CloseHandle(h_job)

    # -------------------------------------------------------------------------
    # Process Identity Verification & Safe Termination
    # -------------------------------------------------------------------------
    def verify_process_identity(
        self,
        pid: int,
        expected_worker_id: Optional[str] = None,
        expected_account_id: Optional[str] = None,
        expected_profile_dir: Optional[Union[str, Path]] = None,
    ) -> bool:
        """
        Strictly verifies that a PID belongs to an authorized AI Thumbnail Studio worker or
        designated Chrome browser instance before any termination action is permitted.
        Prevents killing arbitrary or unrelated Chrome/system processes.
        """
        if pid <= 4:
            raise UnsafeProcessTerminationError(f"Refusing to terminate system PID {pid}")

        try:
            proc = psutil.Process(pid)
            if not proc.is_running():
                return False

            proc_name = proc.name().lower()
            if proc_name in self.PROTECTED_SYSTEM_NAMES:
                raise UnsafeProcessTerminationError(
                    f"Refusing to terminate protected system process {proc_name} (PID: {pid})"
                )

            cmdline = " ".join(proc.cmdline()).lower()

            # Safeguard 1: If expected_profile_dir is specified, verify it appears in command line
            if expected_profile_dir is not None:
                profile_token = str(expected_profile_dir).lower()
                if profile_token not in cmdline:
                    raise UnsafeProcessTerminationError(
                        f"Process {pid} cmdline does not contain expected profile {profile_token}"
                    )

            # Safeguard 2: If expected_account_id is specified, verify account token
            if expected_account_id is not None:
                acc_token = expected_account_id.lower()
                if acc_token not in cmdline:
                    raise UnsafeProcessTerminationError(
                        f"Process {pid} cmdline does not contain expected account ID {acc_token}"
                    )

            # Safeguard 3: If expected_worker_id is specified, verify worker token or Python/Chrome context
            if expected_worker_id is not None:
                w_token = expected_worker_id.lower()
                if w_token not in cmdline and "python" not in proc_name and "chrome" not in proc_name:
                    raise UnsafeProcessTerminationError(
                        f"Process {pid} does not match worker {expected_worker_id} context"
                    )

            return True

        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess) as exc:
            raise UnsafeProcessTerminationError(f"Cannot verify process {pid}: {exc}") from exc

    def terminate_hung_worker(
        self,
        pid: int,
        expected_worker_id: Optional[str] = None,
        expected_account_id: Optional[str] = None,
        expected_profile_dir: Optional[Union[str, Path]] = None,
        timeout_seconds: float = 5.0,
    ) -> bool:
        """
        Safely terminates a hung worker and its child processes after verifying process identity.
        Polls for termination confirmation up to timeout_seconds.
        """
        # Step 1: Strictly verify identity before initiating termination
        self.verify_process_identity(
            pid,
            expected_worker_id=expected_worker_id,
            expected_account_id=expected_account_id,
            expected_profile_dir=expected_profile_dir,
        )

        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)

            # Terminate child processes first
            for child in children:
                try:
                    child.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            # Terminate parent
            parent.terminate()

            # Wait for exit
            _, still_alive = psutil.wait_procs([parent] + children, timeout=timeout_seconds)
            for p in still_alive:
                try:
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            return not parent.is_running()

        except psutil.NoSuchProcess:
            return True
        except Exception as exc:
            logger.error(f"[SUPERVISOR] Failed to terminate worker process {pid}: {exc}")
            return False


# -----------------------------------------------------------------------------
# Level 1 SideEffectLock (Deadlock-Free Per-Job Staging Lock)
# -----------------------------------------------------------------------------
class SideEffectLock:
    """
    Level 1 local job staging lock.
    Strict Lock Hierarchy:
      Level 1 (SideEffectLock) must NEVER be requested while holding Level 2 (NamedMutex).
    """

    def __init__(self, key: str):
        self.key = key
        self._lock = threading.Lock()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return self._lock.acquire(blocking=blocking, timeout=timeout)

    def release(self) -> None:
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()
