"""
test_logging_process_safety.py
===============================
Exhaustive regression test suite verifying process-safe logging architecture,
multi-process log rotation, concurrent writing, worker lifecycle, and zero
WinError 32 file rotation collisions on Windows.
"""

import multiprocessing
import os
import shutil
import sys
import time
from pathlib import Path

import pytest
from loguru import logger

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.logging_config import (
    get_process_safe_log_path,
    reset_registered_sinks_for_testing,
    setup_process_safe_logger,
)


def _worker_log_task(base_log_path: str, worker_id: int, num_logs: int, bytes_per_log: int):
    """Target function executed in child OS process simulating a browser worker."""
    # Ensure child process sets worker flag
    os.environ["TAI_WORKER_PROCESS"] = "1"
    reset_registered_sinks_for_testing()

    setup_process_safe_logger(
        log_path=base_log_path,
        sink_key=f"worker_{worker_id}",
        rotation="1 KB",  # Very small rotation trigger to force frequent rotations
        retention="30 days",
        level="DEBUG",
        worker_id=worker_id,
    )

    padding = "X" * bytes_per_log
    for i in range(num_logs):
        logger.debug(f"[WORKER {worker_id}] Log message {i} payload: {padding}")
        time.sleep(0.001)


def _multiprocess_pid_log_task(base_log_path: str, num_logs: int):
    """Target function for multi-process PID log testing."""
    os.environ["TAI_MULTI_PROCESS_LOGGING"] = "1"
    reset_registered_sinks_for_testing()

    setup_process_safe_logger(
        log_path=base_log_path,
        rotation="1 KB",
        retention="30 days",
        level="DEBUG",
    )

    for i in range(num_logs):
        logger.info(f"[PID {os.getpid()}] Multiprocess log message {i}")
        time.sleep(0.001)


class TestLoggingProcessSafety:

    def setup_method(self):
        reset_registered_sinks_for_testing()

    def test_01_process_safe_path_resolution(self, tmp_path: Path):
        """Test process-safe log path generation for main vs worker processes."""
        base = tmp_path / "gemini_browser.log"

        # Default process PID path
        default_path = get_process_safe_log_path(base)
        assert default_path.name == f"gemini_browser_pid{os.getpid()}.log"

        # Explicit worker_id path
        worker_path = get_process_safe_log_path(base, worker_id=2)
        assert worker_path.name == "gemini_browser_w2.log"

    def test_02_idempotent_sink_registration(self, tmp_path: Path):
        """Test that multiple calls in the same process do not add duplicate sinks."""
        base = tmp_path / "test_idempotent.log"

        sid1 = setup_process_safe_logger(base, sink_key="test_idempotent")
        assert sid1 is not None

        sid2 = setup_process_safe_logger(base, sink_key="test_idempotent")
        assert sid2 is None  # Second call skipped idempotently

    def test_03_concurrent_multi_worker_logging_and_rotation(self, tmp_path: Path):
        """
        Scenario: 4 concurrent worker processes writing heavily to force log rotations.
        Verify ZERO WinError 32 collisions occur and logs are successfully written.
        """
        base_log = tmp_path / "gemini_browser.log"
        num_workers = 4
        num_logs_per_worker = 100
        payload_size = 500  # 500 bytes per log = 50 KB total per worker, forces multiple 1 KB rotations

        processes = []
        for w_id in range(num_workers):
            p = multiprocessing.Process(
                target=_worker_log_task,
                args=(str(base_log), w_id, num_logs_per_worker, payload_size),
            )
            processes.append(p)
            p.start()

        for p in processes:
            p.join(timeout=30)
            assert p.exitcode == 0

        # Verify worker log files exist and contain written logs
        log_files = list(tmp_path.glob("gemini_browser_w*.log*"))
        assert len(log_files) >= num_workers

        # Check content in at least one worker log file
        w0_files = list(tmp_path.glob("gemini_browser_w0.log*"))
        assert len(w0_files) > 0
        with open(w0_files[0], "r", encoding="utf-8") as f:
            content = f.read()
            assert "[WORKER 0]" in content

    def test_04_repeated_worker_startup_shutdown(self, tmp_path: Path):
        """Test repeated creation and destruction of worker processes logging concurrently."""
        base_log = tmp_path / "gemini_browser.log"

        for cycle in range(3):
            processes = []
            for w_id in range(2):
                p = multiprocessing.Process(
                    target=_worker_log_task,
                    args=(str(base_log), w_id + (cycle * 10), 30, 200),
                )
                processes.append(p)
                p.start()

            for p in processes:
                p.join(timeout=15)
                assert p.exitcode == 0

    def test_05_multi_process_pid_logging(self, tmp_path: Path):
        """Test concurrent logging with PID-scoped logger sinks."""
        base_log = tmp_path / "gemini_browser.log"
        processes = []

        for _ in range(3):
            p = multiprocessing.Process(
                target=_multiprocess_pid_log_task,
                args=(str(base_log), 50),
            )
            processes.append(p)
            p.start()

        for p in processes:
            p.join(timeout=15)
            assert p.exitcode == 0

        active_pid_files = [p for p in tmp_path.glob("gemini_browser_pid*.log") if not p.name.count(".202")]
        assert len(active_pid_files) == 3
