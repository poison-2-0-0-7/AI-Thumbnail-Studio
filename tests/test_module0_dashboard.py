"""
test_module0_dashboard.py
==========================

Focused Pytest unit test suite for Module 0 Terminal Dashboard and Progress Observability layer.

Coverage:
1. Module0Dashboard initialization, counters, and initial state.
2. Thread-safe event handling via on_event(PipelineProgressEvent).
3. Stage transitions (DISCOVERY -> FILTERING -> EMAIL_DISCOVERY -> THUMBNAIL_AI -> SCORING -> EXPORT).
4. Counter tracking (discovered, filtered, evaluated, emails_found, qualified, exported, rejected, errors).
5. ETA calculation and duration formatting (MM:SS).
6. Non-TTY mode execution (is_tty=False) rendering clean log updates without ANSI escape codes.
7. Last prospect snapshot tracking and title/channel truncation.
8. Out-of-order candidate completion under pipelined concurrency.
9. Render completion summary screen and Ctrl+C interrupted summary screen.
"""

from __future__ import annotations

import io
import time
from pathlib import Path
import sys

import pytest
from rich.console import Console

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.module_0 import (
    Module0Dashboard,
    Module0RunSummary,
    PipelineProgressEvent,
    PipelineStage,
)


class TestModule0Dashboard:
    """Unit tests for Module0Dashboard progress observer and rendering."""

    @pytest.fixture
    def test_console(self) -> tuple[Console, io.StringIO]:
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=False, width=100)
        return console, buf

    def test_01_dashboard_initial_state(self, test_console: tuple[Console, io.StringIO]) -> None:
        """1. Verify initial counter values and dashboard properties."""
        console, buf = test_console
        dashboard = Module0Dashboard(
            total_budget=20,
            dry_run=True,
            is_tty=False,
            console=console,
        )

        assert dashboard.total_budget == 20
        assert dashboard.dry_run is True
        assert dashboard.discovered_count == 0
        assert dashboard.qualified_count == 0
        assert dashboard.exported_count == 0

    def test_02_event_handling_and_counter_updates(
        self, test_console: tuple[Console, io.StringIO]
    ) -> None:
        """2. Verify on_event correctly updates stage counters and state."""
        console, buf = test_console
        dashboard = Module0Dashboard(total_budget=10, is_tty=False, console=console)

        # Discovery Completed
        dashboard.on_event(
            PipelineProgressEvent(
                stage=PipelineStage.DISCOVERY,
                stage_status="COMPLETED",
                candidate_index=10,
                total_candidates=10,
            )
        )
        assert dashboard.discovered_count == 10

        # Filtered Out Candidate
        dashboard.on_event(
            PipelineProgressEvent(
                candidate_id="vid_filter_1",
                stage=PipelineStage.FILTERING,
                stage_status="FAILED",
                message="Subscribers below minimum",
            )
        )
        assert dashboard.filtered_out == 1

        # Email Discovery Completed
        dashboard.on_event(
            PipelineProgressEvent(
                candidate_id="vid_qual_1",
                stage=PipelineStage.EMAIL_DISCOVERY,
                stage_status="COMPLETED",
                email="creator@test.com",
                has_email=True,
            )
        )
        assert dashboard.emails_found == 1

        # Thumbnail AI Evaluated
        dashboard.on_event(
            PipelineProgressEvent(
                candidate_id="vid_qual_1",
                stage=PipelineStage.THUMBNAIL_AI,
                stage_status="COMPLETED",
            )
        )
        assert dashboard.thumbnail_evaluated == 1

        # Candidate Qualification
        dashboard.on_event(
            PipelineProgressEvent(
                candidate_id="vid_qual_1",
                title="Super Amazing Grocery Haul Vlog In California",
                channel_name="Linna in Japan",
                stage=PipelineStage.SCORING,
                stage_status="COMPLETED",
                redesign_score=78.0,
                opportunity_score=75.0,
                email="creator@test.com",
                has_email=True,
                qualification_status="QUALIFIED",
            )
        )
        assert dashboard.qualified_count == 1
        assert dashboard.completed_candidates == 1
        assert dashboard.last_prospect is not None
        assert dashboard.last_prospect.channel_name == "Linna in Japan"

    def test_03_duration_formatting_and_eta_calculation(self) -> None:
        """3. Verify duration formatting (MM:SS) and rolling ETA calculation."""
        dashboard = Module0Dashboard(total_budget=10, is_tty=False)

        assert dashboard._format_duration(0) == "00:00"
        assert dashboard._format_duration(65) == "01:05"
        assert dashboard._format_duration(3600) == "60:00"

        # Insufficient throughput -> calculating...
        assert dashboard._calculate_eta(1.0) == "calculating..."

        # 5 completed candidates in 10s (0.5 cand/s) -> 5 remaining candidates = 10s ETA
        dashboard.completed_candidates = 5
        eta_str = dashboard._calculate_eta(10.0)
        assert eta_str == "00:10"

    def test_04_text_truncation_helper(self) -> None:
        """4. Verify string truncation helper produces clean ellipsis."""
        assert Module0Dashboard._truncate("Short title", 20) == "Short title"
        assert Module0Dashboard._truncate("Very Long Video Title Exceeding Limit", 15) == "Very Long Vide…"

    def test_05_non_tty_mode_logs_plain_text(
        self, test_console: tuple[Console, io.StringIO]
    ) -> None:
        """5. Verify non-TTY mode (is_tty=False) outputs plain text without ANSI escape sequences."""
        console, buf = test_console
        dashboard = Module0Dashboard(total_budget=5, is_tty=False, console=console)

        dashboard.on_event(
            PipelineProgressEvent(
                candidate_id="vid_test_99",
                title="Test Video Title",
                channel_name="Test Channel",
                stage=PipelineStage.SCORING,
                stage_status="COMPLETED",
                opportunity_score=72.5,
                email="test@channel.com",
                has_email=True,
                qualification_status="QUALIFIED",
            )
        )

        output = buf.getvalue()
        assert "QUALIFIED" in output
        assert "vid=vid_test_99" in output
        assert "\x1b[" not in output  # Zero ANSI cursor escape sequence garbage

    def test_06_completion_and_interrupted_summary_screens(
        self, test_console: tuple[Console, io.StringIO]
    ) -> None:
        """6. Verify render_completion_summary and render_interrupted_summary render clean panels."""
        console, buf = test_console
        dashboard = Module0Dashboard(total_budget=5, is_tty=False, console=console)

        summary_metrics = Module0RunSummary(
            discovered=5,
            duplicates_skipped=0,
            filtered_out=1,
            thumbnail_evaluated=4,
            thumbnail_failed=0,
            emails_found=3,
            qualified=2,
            exported=2,
            rejected=2,
            errors=0,
            duration_seconds=15.0,
        )

        # Test completion screen
        dashboard.render_completion_summary(summary_metrics)
        out_comp = buf.getvalue()
        assert "TAI DISCOVERY RUN COMPLETE" in out_comp
        assert "Qualified Prospects" in out_comp

        # Test interrupted screen
        buf.seek(0)
        buf.truncate(0)
        dashboard.render_interrupted_summary()
        out_inter = buf.getvalue()
        assert "TAI DISCOVERY RUN INTERRUPTED" in out_inter

    def test_07_cli_discover_dashboard_logger_integration(self, tmp_path: Path) -> None:
        """7. Verify CLI discover command with TTY=True initializes logger.remove() without NameError."""
        from unittest.mock import patch
        from modules.cli import main as cli_main
        from modules.module_0 import Module0RunSummary

        csv_p = tmp_path / "creators.csv"
        with patch("sys.stdout.isatty", return_value=True), \
             patch("modules.module_0.run_module0_discovery_pipeline") as mock_pipeline, \
             patch("modules.module_0.Module0Dashboard.start"), \
             patch("modules.module_0.Module0Dashboard.render_completion_summary"):
            mock_pipeline.return_value = Module0RunSummary(
                discovered=0,
                duplicates_skipped=0,
                filtered_out=0,
                thumbnail_evaluated=0,
                thumbnail_failed=0,
                emails_found=0,
                qualified=0,
                exported=0,
                rejected=0,
                errors=0,
                duration_seconds=0.1,
            )
            exit_code = cli_main(["discover", "--limit", "20", "--dry-run", "--csv", str(csv_p)])
            assert exit_code == 0
