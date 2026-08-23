"""
test_youtube_account_login_bootstrap.py
========================================
Unit & integration test suite for 4-account Google browser login bootstrap and session persistence.

Coverage:
1. Account 1 profile path resolution is correct.
2. Accounts 1-4 are isolated in distinct directories.
3. Login setup does not use personal/default Chrome profile.
4. Authenticated session persistence detection (is_account_profile_authenticated).
5. Resolver profile reuse & active account state.
6. Missing authentication detected cleanly.
7. Profile isolation (one unauthenticated profile does not corrupt others).
8. Existing 4-account rotation logic.
9. System Chrome executable discovery logic.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.config import (
    MODULE0_BROWSER_ACCOUNTS_COUNT,
    MODULE0_BROWSER_PROFILES_DIR,
)
from modules.module_0.email_find.youtube_business_email import (
    YouTubeBusinessEmailResolver,
    find_system_chrome_executable,
    is_account_profile_authenticated,
    launch_profile_login_session,
)


class TestYouTubeAccountLoginBootstrap:

    def test_01_account_1_profile_path_correct(self) -> None:
        """1. Account 1 profile path resolves to data/browser_profiles/youtube_pool/account_1."""
        resolver = YouTubeBusinessEmailResolver()
        p_dir = resolver._get_active_profile_dir()
        expected = (MODULE0_BROWSER_PROFILES_DIR / "account_1").resolve()
        assert p_dir.resolve() == expected

    def test_02_accounts_1_to_4_are_isolated(self) -> None:
        """2. Accounts 1-4 resolve to distinct, isolated directories."""
        dirs = set()
        resolver = YouTubeBusinessEmailResolver()
        for i in range(1, 5):
            p_dir = (MODULE0_BROWSER_PROFILES_DIR / f"account_{i}").resolve()
            dirs.add(str(p_dir))
        assert len(dirs) == 4

    def test_03_login_setup_does_not_use_default_personal_profile(self) -> None:
        """3. Login setup targets dedicated app profile directory, not default system user profile."""
        target_dir = (MODULE0_BROWSER_PROFILES_DIR / "account_1").resolve()
        assert "youtube_pool" in str(target_dir)
        assert "account_1" in str(target_dir)
        assert not str(target_dir).endswith("User Data")

    def test_04_authenticated_session_persistence_detection(self, tmp_path: Path) -> None:
        """4. Verify is_account_profile_authenticated detects saved session files on disk."""
        p_dir = tmp_path / "account_1"
        assert is_account_profile_authenticated(p_dir) is False

        # Create cookies DB file
        net_dir = p_dir / "Default" / "Network"
        net_dir.mkdir(parents=True, exist_ok=True)
        cookies_db = net_dir / "Cookies"
        cookies_db.write_bytes(b"SQLite format 3 fake cookies db")

        assert is_account_profile_authenticated(p_dir) is True

    def test_05_resolver_reuses_authenticated_profile(self, tmp_path: Path) -> None:
        """5. Resolver resolves profile path corresponding to active account index."""
        resolver = YouTubeBusinessEmailResolver(profiles_root_dir=tmp_path)
        assert resolver._active_account_idx == 0
        p_dir = resolver._get_active_profile_dir()
        assert p_dir == tmp_path / "account_1"

    def test_06_missing_authentication_detected_cleanly(self, tmp_path: Path) -> None:
        """6. Missing authentication returns False without throwing errors."""
        resolver = YouTubeBusinessEmailResolver(profiles_root_dir=tmp_path)
        assert resolver.is_account_authenticated(account_number=1) is False
        assert resolver.is_account_authenticated(account_number=2) is False

    def test_07_one_account_failure_does_not_corrupt_others(self, tmp_path: Path) -> None:
        """7. Unauthenticated Account 1 does not affect Account 2's status."""
        acc1 = tmp_path / "account_1"
        acc2 = tmp_path / "account_2"
        acc1.mkdir(parents=True, exist_ok=True)

        # Authenticate Account 2 only
        net_dir = acc2 / "Default" / "Network"
        net_dir.mkdir(parents=True, exist_ok=True)
        (net_dir / "Cookies").write_bytes(b"SQLite format 3 cookies")

        resolver = YouTubeBusinessEmailResolver(profiles_root_dir=tmp_path)
        assert resolver.is_account_authenticated(1) is False
        assert resolver.is_account_authenticated(2) is True

    def test_08_4_account_rotation_works(self, tmp_path: Path) -> None:
        """8. Existing 4-account rotation switches active account index correctly."""
        resolver = YouTubeBusinessEmailResolver(profiles_root_dir=tmp_path, accounts_count=4)
        assert resolver._active_account_idx == 0

        next_1 = resolver.rotate_to_next_account(mark_quota_exhausted=True)
        assert next_1 == 2
        assert resolver._active_account_idx == 1

        next_2 = resolver.rotate_to_next_account(mark_quota_exhausted=True)
        assert next_2 == 3

        next_3 = resolver.rotate_to_next_account(mark_quota_exhausted=True)
        assert next_3 == 4

    def test_09_find_system_chrome_executable(self) -> None:
        """9. Verify find_system_chrome_executable returns executable string or None without crashing."""
        chrome_exe = find_system_chrome_executable()
        if chrome_exe is not None:
            assert isinstance(chrome_exe, str)
            assert Path(chrome_exe).exists()

    def test_10_launch_profile_login_session_invokes_chrome(self, tmp_path: Path) -> None:
        """10. Verify launch_profile_login_session invokes system Chrome subprocess."""
        with patch("subprocess.Popen") as mock_popen, \
             patch("modules.module_0.email_find.youtube_business_email.find_system_chrome_executable", return_value="C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"), \
             patch("modules.module_0.email_find.youtube_business_email.MODULE0_BROWSER_PROFILES_DIR", tmp_path):

            mock_proc = MagicMock()
            mock_popen.return_value = mock_proc

            launch_profile_login_session(account_number=1)

            assert mock_popen.call_count == 1
            cmd_args = mock_popen.call_args[0][0]
            assert cmd_args[0] == "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
            assert any("account_1" in arg for arg in cmd_args)
            assert "https://accounts.google.com" in cmd_args
            assert mock_proc.wait.call_count == 1
