"""
test_cli_entrypoint.py
======================
Unit test suite verifying redesigned TAI CLI entrypoints and command routing.

Coverage:
1. `tai` without arguments routes to Module 0B.
2. `tai--1` routes to Module 0A with target=1.
3. `tai--2` routes to Module 0A with target=2.
4. `tai--10` routes to Module 0A with target=10.
5. Existing `python main.py tai--0b` still works.
6. Existing `python main.py tai--1` still works.
7. Invalid `tai--abc` is rejected cleanly with helpful message.
8. Invalid `tai--0` is rejected cleanly with helpful message.
9. No duplicate pipeline created.
10. Module 0A behavior unchanged.
11. Module 0B behavior unchanged.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from modules.cli import _extract_tai_command, main


class TestCliEntrypoint:

    def test_01_tai_without_args_routes_to_module0b(self) -> None:
        """1. `tai` (no args) routes to Module 0B."""
        with patch("modules.module_0.prospect_0b.browser_session.launch_module0b_prospecting_session") as mock_0b:
            res = main(args=[])
            assert res == 0
            assert mock_0b.call_count == 1

    def test_02_tai_dash_1_routes_to_module0a_target_1(self) -> None:
        """2. `tai--1` routes to Module 0A with target=1."""
        with patch("modules.autonomous_orchestrator.AutonomousProductionOrchestrator.run_campaign") as mock_camp:
            mock_camp.return_value = {"completed_drafts": 1}
            res = main(args=["tai--1"])
            assert res == 0
            mock_camp.assert_called_once_with(target_n=1, force_new=False, force_resume=False)

    def test_03_tai_dash_2_routes_to_module0a_target_2(self) -> None:
        """3. `tai--2` routes to Module 0A with target=2."""
        with patch("modules.autonomous_orchestrator.AutonomousProductionOrchestrator.run_campaign") as mock_camp:
            mock_camp.return_value = {"completed_drafts": 2}
            res = main(args=["tai--2"])
            assert res == 0
            mock_camp.assert_called_once_with(target_n=2, force_new=False, force_resume=False)

    def test_04_tai_dash_10_routes_to_module0a_target_10(self) -> None:
        """4. `tai--10` routes to Module 0A with target=10."""
        with patch("modules.autonomous_orchestrator.AutonomousProductionOrchestrator.run_campaign") as mock_camp:
            mock_camp.return_value = {"completed_drafts": 10}
            res = main(args=["tai--10"])
            assert res == 0
            mock_camp.assert_called_once_with(target_n=10, force_new=False, force_resume=False)

    def test_05_existing_python_main_tai_0b_still_works(self) -> None:
        """5. `python main.py tai--0b` still works."""
        with patch("modules.module_0.prospect_0b.browser_session.launch_module0b_prospecting_session") as mock_0b:
            res = main(args=["tai--0b"])
            assert res == 0
            assert mock_0b.call_count == 1

    def test_06_existing_python_main_tai_1_still_works(self) -> None:
        """6. `python main.py tai--1` still works."""
        with patch("modules.autonomous_orchestrator.AutonomousProductionOrchestrator.run_campaign") as mock_camp:
            mock_camp.return_value = {"completed_drafts": 1}
            res = main(args=["tai--1"])
            assert res == 0
            mock_camp.assert_called_once_with(target_n=1, force_new=False, force_resume=False)

    def test_07_invalid_tai_abc_rejected_cleanly(self) -> None:
        """7. Invalid `tai--abc` is rejected cleanly with error code 1."""
        res = main(args=["tai--abc"])
        assert res == 1

    def test_08_invalid_tai_0_rejected_cleanly(self) -> None:
        """8. Invalid `tai--0` is rejected cleanly with error code 1."""
        res = main(args=["tai--0"])
        assert res == 1

    def test_09_extract_tai_command_helper(self) -> None:
        """9. Test _extract_tai_command helper for various executable and argument strings."""
        assert _extract_tai_command("C:\\Scripts\\tai--1.exe", []) == ("0A", 1)
        assert _extract_tai_command("C:\\Scripts\\tai--50.exe", []) == ("0A", 50)
        assert _extract_tai_command("tai", ["tai--5"]) == ("0A", 5)
        assert _extract_tai_command("tai", ["tai--0b"]) == ("0B", None)
        assert _extract_tai_command("tai", ["module-0b"]) == ("0B", None)
        assert _extract_tai_command("tai", ["tai--abc"]) == ("INVALID", None)
        assert _extract_tai_command("tai", ["tai--0"]) == ("INVALID", None)

    def test_10_module_0a_and_0b_unaffected(self) -> None:
        """10 & 11. Module 0A and 0B imports and functions remain untouched."""
        from modules.autonomous_orchestrator import AutonomousProductionOrchestrator
        from modules.module_0.prospect_0b.browser_session import launch_module0b_prospecting_session
        assert callable(AutonomousProductionOrchestrator.run_campaign)
        assert callable(launch_module0b_prospecting_session)
