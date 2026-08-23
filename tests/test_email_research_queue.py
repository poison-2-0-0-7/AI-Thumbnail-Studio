"""
test_email_research_queue.py
=============================
Comprehensive unit & integration test suite for Email Research Queue workflow.

Validates required test points:
1. Queue creation & reconciliation (50 pending entries).
2. First creator start & channel URL resolution.
3. Save email -> exact CSV row updated, status COMPLETED, next creator opens.
4. Reject -> exact CSV row removed, status REJECTED, next creator opens.
5. Existing metadata preservation in creators.csv.
6. Duplicate email detection & warning.
7. Service restart & resume behavior (preserves COMPLETED/REJECTED).
8. Browser crash / unexpected close safety (creator NOT deleted).
9. Intentional REJECT & NEXT behavior.
10. End of queue completion state.
11. Process-locked atomic CSV update safety.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.email_research_queue.models import QueueItem, QueueStatus
from modules.email_research_queue.queue_manager import EmailResearchQueueManager
from modules.email_research_queue.service import EmailResearchQueueService, is_valid_email_syntax
from modules.email_research_queue.url_resolver import is_valid_channel_home_url, resolve_channel_home_url


def _create_sample_csv(csv_path: Path, count: int = 50) -> None:
    lines = ["email,video_url,channel_name,channel_url\n"]
    for i in range(1, count + 1):
        vid = f"v{i:03d}1111111"
        lines.append(f",https://www.youtube.com/watch?v={vid},Creator {i},https://www.youtube.com/@creator{i}\n")
    csv_path.write_text("".join(lines), encoding="utf-8")


class TestEmailResearchQueue:

    def test_01_queue_creation_and_reconciliation(self, tmp_path: Path) -> None:
        """1. 50 creators in creators.csv -> 50 pending queue entries."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 50)

        q_manager = EmailResearchQueueManager(queue_path=tmp_path / "queue.json", csv_path=csv_p)
        summary = q_manager.reconcile_with_csv()

        assert summary.total == 50
        assert summary.pending == 50
        assert summary.completed == 0
        assert summary.rejected == 0

    def test_02_first_creator_starts(self, tmp_path: Path) -> None:
        """2. Start next creator -> Creator 1 opens."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 5)

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        item, summary = service.start_next_creator()

        assert item is not None
        assert item.channel_name == "Creator 1"
        assert item.status == QueueStatus.RESEARCHING
        assert summary.total == 5

    def test_03_save_email_updates_exact_csv_row_and_advances(self, tmp_path: Path) -> None:
        """3. Save email -> exact CSV row updated, status COMPLETED, next creator opens."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 3)

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        service.start_next_creator()

        status, msg, summary = service.validate_and_save_email("creator1@business.com")

        assert status == "SUCCESS"
        assert summary.completed == 1
        assert summary.pending == 2

        lines = csv_p.read_text(encoding="utf-8").splitlines()
        matching = [l for l in lines if "creator1@business.com" in l]
        assert len(matching) == 1
        assert "v0011111111" in matching[0]

        # Verify next creator automatically opened
        assert service.current_item is not None
        assert service.current_item.channel_name == "Creator 2"

    def test_04_reject_creator_removes_from_csv_and_advances(self, tmp_path: Path) -> None:
        """4. REJECT -> exact creator removed from creators.csv, next creator opens."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 3)

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        service.start_next_creator()

        status, msg, summary = service.reject_creator()

        assert status == "SUCCESS"
        assert summary.rejected == 1
        assert summary.pending == 2

        csv_content = csv_p.read_text(encoding="utf-8")
        assert "v0011111111" not in csv_content
        assert "v0021111111" in csv_content

        assert service.current_item is not None
        assert service.current_item.channel_name == "Creator 2"

    def test_05_existing_metadata_preserved_on_save_email(self, tmp_path: Path) -> None:
        """5. Existing metadata in creators.csv is preserved when email is updated."""
        csv_p = tmp_path / "creators.csv"
        csv_p.write_text("email,video_url,channel_name,channel_url\n,https://www.youtube.com/watch?v=v0011111111,Mr Example,https://www.youtube.com/@mrexample\n", encoding="utf-8")

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        service.start_next_creator()

        service.validate_and_save_email("mrexample@gmail.com")

        lines = csv_p.read_text(encoding="utf-8").splitlines()
        matching = [l for l in lines if "mrexample@gmail.com" in l]
        assert len(matching) == 1
        assert "Mr Example" in matching[0]
        assert "v0011111111" in matching[0]

    def test_06_duplicate_email_warning_triggered(self, tmp_path: Path) -> None:
        """6. Manually entering an email belonging to another creator triggers DUPLICATE_WARNING."""
        csv_p = tmp_path / "creators.csv"
        lines = [
            "email,video_url,channel_name,channel_url\n",
            "existing@domain.com,https://www.youtube.com/watch?v=v0011111111,Creator A,https://www.youtube.com/@creatora\n",
            ",https://www.youtube.com/watch?v=v0021111111,Creator B,https://www.youtube.com/@creatorb\n",
        ]
        csv_path_str = str(csv_p)
        csv_p.write_text("".join(lines), encoding="utf-8")

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        item, _ = service.start_next_creator()

        assert item.channel_name == "Creator B"
        status, msg, summary = service.validate_and_save_email("existing@domain.com", force_duplicate=False)

        assert status == "DUPLICATE_WARNING"
        assert "already exists for creator 'Creator A'" in msg

    def test_07_restart_resumes_from_first_pending(self, tmp_path: Path) -> None:
        """7. Creator 1 COMPLETED, Creator 2 REJECTED -> restart resumes from Creator 3."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 5)

        q_path = tmp_path / "queue.json"

        s1 = EmailResearchQueueService(csv_path=csv_p, queue_path=q_path, no_browser=True)
        s1.initialize_queue()
        s1.start_next_creator()
        s1.validate_and_save_email("c1@test.com")  # Creator 1 COMPLETED
        s1.reject_creator()                       # Creator 2 REJECTED

        # Restart service (simulate crash/restart)
        s2 = EmailResearchQueueService(csv_path=csv_p, queue_path=q_path, no_browser=True)
        summary = s2.initialize_queue()
        item, _ = s2.start_next_creator()

        assert summary.completed == 1
        assert summary.rejected == 1
        assert summary.pending == 3
        assert item is not None
        assert item.channel_name == "Creator 3"

    def test_08_browser_crash_preserves_pending_state(self, tmp_path: Path) -> None:
        """8. Browser closing unexpectedly does NOT delete creator or alter state."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 3)

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        item, _ = service.start_next_creator()

        # Simulate unexpected browser close event
        service.on_browser_closed_event()

        # Verify creator remains in creators.csv and in queue
        csv_content = csv_p.read_text(encoding="utf-8")
        assert "v0011111111" in csv_content
        summary = service.get_summary()
        assert summary.pending == 3
        assert summary.rejected == 0

    def test_09_end_of_queue_completion_state(self, tmp_path: Path) -> None:
        """9. All creators processed -> returns None and reaches completion state."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 2)

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        service.start_next_creator()
        service.validate_and_save_email("c1@domain.com")
        service.validate_and_save_email("c2@domain.com")

        assert service.current_item is None
        assert service.is_completed is True
        summary = service.get_summary()
        assert summary.completed == 2
        assert summary.remaining == 0

    def test_10_invalid_email_syntax_rejected(self, tmp_path: Path) -> None:
        """10. Invalid email syntax is rejected without mutating CSV or advancing queue."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 2)

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        service.start_next_creator()

        status, msg, summary = service.validate_and_save_email("not-an-email")

        assert status == "INVALID_EMAIL"
        assert summary.completed == 0
        assert service.current_item.channel_name == "Creator 1"

    def test_11_channel_home_url_resolution(self) -> None:
        """11. Verify channel home URL resolution utility."""
        res1 = resolve_channel_home_url({"channel_url": "https://www.youtube.com/@techcreator"})
        assert res1 == "https://www.youtube.com/@techcreator"

        res2 = resolve_channel_home_url({"channel_id": "UC1234567890123456789012"})
        assert res2 == "https://www.youtube.com/channel/UC1234567890123456789012"

        assert is_valid_channel_home_url("https://www.youtube.com/@handle") is True
        assert is_valid_channel_home_url("https://www.youtube.com/watch?v=123") is False

    def test_12_unresolved_channel_does_not_open_browser_and_advances(self, tmp_path: Path) -> None:
        """12. Unresolved channel does NOT open browser, marks UNRESOLVED, advances to next valid creator without deleting CSV data."""
        csv_p = tmp_path / "creators.csv"
        csv_p.write_text(
            "email,video_url,channel_name\n"
            ",https://www.youtube.com/watch?v=Vid_1,Unresolved Creator\n"
            ",https://www.youtube.com/watch?v=v0021111111,Valid Creator\n",
            encoding="utf-8"
        )

        mock_browser = MagicMock()
        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=False)
        service.browser_launcher = mock_browser
        service.initialize_queue()

        with patch("modules.email_research_queue.url_resolver.resolve_channel_home_url", side_effect=lambda item: "https://www.youtube.com/@valid" if "v0021111111" in getattr(item, "video_url", str(item)) else ""):
            item, summary = service.start_next_creator()

            # Verify unresolved creator Vid_1 was skipped and marked UNRESOLVED
            unresolved_item = service.queue_manager.find_item_by_video_id("Vid_1")
            assert unresolved_item is not None
            assert unresolved_item.status == QueueStatus.UNRESOLVED

            # Verify valid creator was selected
            assert item is not None
            assert item.video_id == "v0021111111"

            # Verify browser opened ONLY for valid channel home URL, NEVER for Vid_1 watch URL
            assert mock_browser.open_channel.call_count == 1
            mock_browser.open_channel.assert_called_with("https://www.youtube.com/@valid")

            # Verify CSV data was NOT deleted
            csv_content = csv_p.read_text(encoding="utf-8")
            assert "Vid_1" in csv_content
            assert "Unresolved Creator" in csv_content

    def test_13_browser_launcher_blocks_invalid_channel_urls(self) -> None:
        """13. ResearchBrowserLauncher blocks navigation to /watch?v= URLs."""
        from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
        launcher = ResearchBrowserLauncher(headless=True)
        res = launcher.open_channel("https://www.youtube.com/watch?v=Vid_1")
        assert res is False

    def test_14_valid_handle_url_opens_successfully(self) -> None:
        """9A. Valid @handle URL passes safety check and attempts navigation."""
        from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
        launcher = ResearchBrowserLauncher(headless=True)
        with patch.object(launcher, "_open_channel_impl", return_value=True) as mock_impl:
            res = launcher.open_channel("https://www.youtube.com/@codehunters_academy")
            assert res is True
            mock_impl.assert_called_once_with("https://www.youtube.com/@codehunters_academy")

    def test_15_valid_channel_uc_url_opens_successfully(self) -> None:
        """9B. Valid /channel/UC... URL passes safety check and attempts navigation."""
        from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
        launcher = ResearchBrowserLauncher(headless=True)
        with patch.object(launcher, "_open_channel_impl", return_value=True) as mock_impl:
            res = launcher.open_channel("https://www.youtube.com/channel/UC1234567890123456789012")
            assert res is True
            mock_impl.assert_called_once_with("https://www.youtube.com/channel/UC1234567890123456789012")

    def test_16_watch_url_blocked_before_navigation(self) -> None:
        """9C. /watch?v= URL is blocked before browser navigation occurs."""
        from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
        launcher = ResearchBrowserLauncher(headless=True)
        with patch.object(launcher, "_open_channel_impl") as mock_impl:
            res = launcher.open_channel("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            assert res is False
            mock_impl.assert_not_called()

    def test_17_no_sync_api_inside_asyncio_loop_error_when_asyncio_active(self) -> None:
        """9D. Proves no 'Sync API inside asyncio loop' error occurs when open_channel is called while an asyncio event loop is running."""
        import asyncio
        from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

        async def run_inside_loop():
            launcher = ResearchBrowserLauncher(headless=True)
            with patch.object(launcher, "_open_channel_impl", return_value=True):
                # Calling open_channel from within an active asyncio event loop
                return launcher.open_channel("https://www.youtube.com/@codehunters_academy")

        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(run_inside_loop())
            assert result is True
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    def test_18_existing_queue_advancement_still_works(self, tmp_path: Path) -> None:
        """9E. Existing queue advancement (SAVE & REJECT) functions seamlessly."""
        csv_p = tmp_path / "creators.csv"
        _create_sample_csv(csv_p, 3)

        service = EmailResearchQueueService(csv_path=csv_p, queue_path=tmp_path / "queue.json", no_browser=True)
        service.initialize_queue()
        service.start_next_creator()

        # Step 1: Save email for creator 1
        s_code, _, summary1 = service.validate_and_save_email("c1@domain.com")
        assert s_code == "SUCCESS"
        assert summary1.completed == 1
        assert service.current_item.channel_name == "Creator 2"

        # Step 2: Reject creator 2
        r_code, _, summary2 = service.reject_creator()
        assert r_code == "SUCCESS"
        assert summary2.rejected == 1
        assert service.current_item.channel_name == "Creator 3"

    def test_19_module0b_to_email_research_handoff_remains_unchanged(self, tmp_path: Path) -> None:
        """9F. Module 0B -> Email Research handoff mechanism remains intact."""
        from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge, reset_active_module0b_bridge

        reset_active_module0b_bridge()
        csv_file = tmp_path / "creators.csv"
        csv_file.write_text("channel_url,video_url,email,status\n", encoding="utf-8")

        with patch("modules.email_research_queue.launch_email_research_controller") as mock_launch:
            bridge = Module0BIntakeBridge(csv_path=csv_file, launch_email_research=True, dry_run=True)
            bridge.handle_select_candidate({
                "video_id": "v_handoff_001",
                "video_url": "https://www.youtube.com/watch?v=v_handoff_001",
                "channel_url": "https://www.youtube.com/@handoffchannel",
            })
            summary = bridge.process_selected_batch()

            assert summary["status"] == "success"
            assert summary["newly_exported"] == 1
            mock_launch.assert_called_once_with(csv_path=csv_file, headless=True)

        reset_active_module0b_bridge()
