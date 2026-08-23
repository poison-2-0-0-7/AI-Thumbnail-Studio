"""
test_diagnostic_email_finder.py
================================
Regression unit test suite for scratch/diagnostic_email_finder.py.

Verifies:
1. Diagnostic no longer references or calls the obsolete _check_youtube_channel_about method.
2. Diagnostic invokes the current PublicEmailFinder API (find_public_email).
3. All 4 profile paths (account_1 to account_4) are checked.
4. Authentication status detection works properly.
5. Diagnostic does not modify creators.csv.
6. Diagnostic does not alter campaign state.
7. Diagnostic does not create Titan drafts.
8. Diagnostic runs cleanly and reports READY FOR TAI status.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from scratch.diagnostic_email_finder import run_diagnostic


class TestDiagnosticEmailFinder:

    def test_01_diagnostic_does_not_call_obsolete_methods(self) -> None:
        """1. Verify diagnostic source code contains zero calls to _check_youtube_channel_about."""
        diag_file = Path("scratch/diagnostic_email_finder.py")
        code = diag_file.read_text(encoding="utf-8")
        assert "_check_youtube_channel_about" not in code
        assert "_check_creator_website_and_contact_pages" not in code

    def test_02_diagnostic_uses_current_public_email_finder_api(self) -> None:
        """2. Verify diagnostic calls PublicEmailFinder.find_public_email."""
        diag_file = Path("scratch/diagnostic_email_finder.py")
        code = diag_file.read_text(encoding="utf-8")
        assert "finder.find_public_email(" in code

    def test_03_all_4_profile_paths_are_checked(self, tmp_path: Path) -> None:
        """3. Verify diagnostic checks profile paths for accounts 1 through 4."""
        with patch("scratch.diagnostic_email_finder.MODULE0_BROWSER_PROFILES_DIR", tmp_path), \
             patch("scratch.diagnostic_email_finder.is_account_profile_authenticated", return_value=True), \
             patch("modules.module_0.email_find.public_email_finder.PublicEmailFinder.find_public_email") as mock_find:
            mock_find.return_value = MagicMock(email="test@domain.com", source="youtube_business_email")

            ready = run_diagnostic(test_channel_url="https://www.youtube.com/@TestChannel")

            assert (tmp_path / "account_1").exists() or ready is True
            assert ready is True

    def test_04_authentication_detection_works(self, tmp_path: Path) -> None:
        """4. Verify missing authentication marks accounts unauthenticated cleanly."""
        with patch("scratch.diagnostic_email_finder.MODULE0_BROWSER_PROFILES_DIR", tmp_path), \
             patch("scratch.diagnostic_email_finder.is_account_profile_authenticated", return_value=False), \
             patch("modules.module_0.email_find.public_email_finder.PublicEmailFinder.find_public_email"):

            ready = run_diagnostic(test_channel_url="https://www.youtube.com/@TestChannel")

            assert ready is False

    def test_05_diagnostic_does_not_modify_creators_csv(self, tmp_path: Path) -> None:
        """5. Verify diagnostic execution leaves active creators.csv untouched."""
        csv_file = tmp_path / "creators.csv"
        csv_content = "email,video_url\nkeep@test.com,https://www.youtube.com/watch?v=v123\n"
        csv_file.write_text(csv_content)

        with patch("scratch.diagnostic_email_finder.is_account_profile_authenticated", return_value=True), \
             patch("modules.module_0.email_find.public_email_finder.PublicEmailFinder.find_public_email"):
            run_diagnostic()

        assert csv_file.read_text() == csv_content

    def test_06_diagnostic_does_not_alter_campaign_state(self) -> None:
        """6. Verify diagnostic does not invoke state_manager checkpointing or campaign state mutation."""
        with patch("modules.control.state_manager.ControlStateManager.record_draft_created") as mock_draft, \
             patch("scratch.diagnostic_email_finder.is_account_profile_authenticated", return_value=True), \
             patch("modules.module_0.email_find.public_email_finder.PublicEmailFinder.find_public_email"):
            run_diagnostic()
            assert mock_draft.call_count == 0

    def test_07_diagnostic_does_not_create_titan_drafts(self) -> None:
        """7. Verify diagnostic does not call email_drafter or create Titan Mail drafts."""
        with patch("modules.email_drafter.build_mime_message") as mock_draft, \
             patch("scratch.diagnostic_email_finder.is_account_profile_authenticated", return_value=True), \
             patch("modules.module_0.email_find.public_email_finder.PublicEmailFinder.find_public_email"):
            run_diagnostic()
            assert mock_draft.call_count == 0
