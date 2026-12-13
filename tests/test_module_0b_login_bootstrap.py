"""
test_module_0b_login_bootstrap.py
==================================
Regression test suite verifying pure system Chrome login bootstrap command for Module 0B.

Validates:
1. --no-sandbox absent from login command.
2. --enable-automation absent from login command.
3. --remote-debugging-port absent from login command.
4. --remote-debugging-pipe absent from login command.
5. Playwright is NOT used for login bootstrap.
6. Correct system Chrome executable used.
7. Correct module_0b profile directory used.
8. Target YouTube URL passed correctly.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.config import MODULE0B_BROWSER_PROFILE_DIR
from modules.module_0.prospect_0b.browser_session import (
    build_login_subprocess_command,
    is_module0b_authenticated,
    launch_module0b_login_session,
)


class TestModule0BLoginBootstrap:

    def test_01_login_command_flags_are_clean(self, tmp_path: Path) -> None:
        """1-4 & 6-8. Build login command and verify zero automation or sandbox flags."""
        chrome_exe = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
        prof_dir = tmp_path / "module_0b"

        cmd = build_login_subprocess_command(chrome_exe, prof_dir, "https://www.youtube.com")

        # Verify executable and positional args
        assert cmd[0] == chrome_exe
        assert f"--user-data-dir={prof_dir.resolve()}" in cmd
        assert "https://www.youtube.com" in cmd

        # Verify FORBIDDEN flags are absent
        joined_cmd = " ".join(cmd).lower()
        assert "--no-sandbox" not in joined_cmd
        assert "--enable-automation" not in joined_cmd
        assert "--remote-debugging-port" not in joined_cmd
        assert "--remote-debugging-pipe" not in joined_cmd
        assert "automationcontrolled" not in joined_cmd

    def test_02_login_bootstrap_uses_popen_not_playwright(self, tmp_path: Path) -> None:
        """5. Verify launch_module0b_login_session invokes subprocess.Popen without Playwright."""
        mock_chrome = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"

        with patch("modules.module_0b_google_login.find_system_chrome_executable", return_value=mock_chrome), \
             patch("modules.module_0.prospect_0b.browser_session.MODULE0B_BROWSER_PROFILE_DIR", tmp_path / "module_0b"), \
             patch("modules.module_0.prospect_0b.browser_session.focus_and_restore_module0b_window"), \
             patch("modules.module_0.prospect_0b.browser_session.time.sleep"), \
             patch("subprocess.Popen") as mock_popen, \
             patch("modules.module_0.prospect_0b.browser_session.sync_playwright") as mock_pw:

            mock_proc = MagicMock()
            mock_popen.return_value = mock_proc

            launch_module0b_login_session()

            # Popen was called once with unautomated system Chrome
            assert mock_popen.call_count == 1
            launched_args = mock_popen.call_args[0][0]

            assert launched_args[0] == mock_chrome
            assert "--no-sandbox" not in launched_args
            assert "--enable-automation" not in launched_args

            # Playwright was NEVER invoked for login
            assert mock_pw.call_count == 0

    def test_03_is_module0b_authenticated_returns_false_for_empty_dir(self, tmp_path: Path) -> None:
        """Verify is_module0b_authenticated returns False when profile lacks Google session cookies."""
        empty_profile = tmp_path / "empty_0b"
        empty_profile.mkdir(parents=True)
        assert is_module0b_authenticated(empty_profile) is False
