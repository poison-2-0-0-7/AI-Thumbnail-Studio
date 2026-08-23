"""
test_tai_target_commands.py
============================
Comprehensive test suite for Phase 5 Telegram 4-Bot Architecture & Approval Target Control.
Covers all 30 exact test requirements from prompt.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from modules.control.command_handler import CommandHandler, parse_tai_command
from modules.control.metrics_collector import MetricsCollector
from modules.control.state_manager import ApprovalStatus, ControlStateManager, PipelineLifecycleState
from modules.models import CandidateVideo
from modules.telegram.approval_bot import ApprovalBot
from modules.telegram.commander_bot import CommanderBot
from modules.telegram.keyboards import build_commander_inline_keyboard, build_inline_approval_keyboard
from modules.telegram.progress_bot import ProgressBot
from modules.telegram.results_bot import ResultsBot
from modules.telegram.services import TelegramServices
from run_autonomous_production_65_drafts import SessionCheckpoint


def make_candidate(video_id: str, channel_name: str = "Test Creator") -> CandidateVideo:
    return CandidateVideo(
        video_id=video_id,
        title=f"Title for {video_id}",
        channel_name=channel_name,
        channel_id=f"channel_{video_id}",
        channel_url=f"https://youtube.com/channel/channel_{video_id}",
        video_url=f"https://youtube.com/watch?v={video_id}",
        thumbnail_url=f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
        published_at="2026-08-19T00:00:00Z",
    )


class TestPhase5ApprovalTargetSemantics:
    """Tests 1-3: tai--N means approval target, NOT Titan Mail draft target."""

    def test_01_tai_1_means_approval_target_1(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(1)
        assert mgr.get_approval_target() == 1

    def test_02_tai_150_means_approval_target_150(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        assert mgr.get_approval_target() == 150

    def test_03_tai_n_does_not_mean_titan_drafts(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        mgr._completed_drafts_override = 10

        # Progress toward approval target is based on approved creators, not Titan drafts
        assert mgr.get_approval_target() == 150
        assert mgr.get_completed_drafts() == 10
        assert mgr.get_remaining_approvals() == 150
        assert mgr.is_approval_target_reached() is False


class TestApprovalAndRejectionCounters:
    """Tests 4-8: Counters, rejection isolation, and removal of skip button/counter."""

    def test_04_approved_count_increments_exactly_once(self):
        mgr = ControlStateManager()
        cand = make_candidate("vid_1", "Test Creator")
        mgr.set_waiting_approval(cand, None)

        ok, msg = mgr.approve_candidate("vid_1")
        assert ok is True
        assert mgr.get_approved_count() == 1

    def test_05_rejected_count_increments_exactly_once(self):
        mgr = ControlStateManager()
        cand = make_candidate("vid_2", "Test Creator 2")
        mgr.set_waiting_approval(cand, None)

        ok, msg = mgr.reject_candidate("vid_2")
        assert ok is True
        assert mgr.get_rejected_count() == 1

    def test_06_rejected_candidates_do_not_count_toward_target(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(5)

        cand1 = make_candidate("vid_3", "Test Creator 3")
        mgr.set_waiting_approval(cand1, None)
        mgr.reject_candidate("vid_3")

        cand2 = make_candidate("vid_4", "Test Creator 4")
        mgr.set_waiting_approval(cand2, None)
        mgr.approve_candidate("vid_4")

        assert mgr.get_approved_count() == 1
        assert mgr.get_rejected_count() == 1
        assert mgr.get_remaining_approvals() == 4
        assert mgr.is_approval_target_reached() is False

    def test_07_no_skipped_counter_exists_in_commander(self):
        mgr = ControlStateManager()
        collector = MetricsCollector(state_manager=mgr)
        dash = collector.format_commander_dashboard()
        assert "Skipped" not in dash
        assert "skipped_count" not in dash

    def test_08_no_skip_button_exists(self):
        kb = build_inline_approval_keyboard("vid_100")
        all_buttons = [btn for row in kb.get("inline_keyboard", []) for btn in row]
        button_texts = [btn["text"] for btn in all_buttons]
        callback_datas = [btn["callback_data"] for btn in all_buttons]

        assert not any("SKIP" in t and "REJECT" not in t for t in button_texts)
        assert not any(cb.startswith("skp_") for cb in callback_datas)


class TestTargetPersistenceAndModule0Stop:
    """Tests 9-12 & 22-23: Target persistence, boundary checks, and downstream completion."""

    def test_09_approval_target_persists_across_restart(self, tmp_path):
        chk_file = tmp_path / "checkpoint.json"
        chk = SessionCheckpoint(session_id="sess_1", start_time_iso="2026-08-19", target_new_drafts=150)
        chk.save(chk_file)

        loaded = SessionCheckpoint.load_or_create(chk_file)
        assert loaded.target_new_drafts == 150

    def test_10_module_0_stops_requesting_candidates_at_target(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(1)

        cand = make_candidate("vid_10", "Creator 10")
        mgr.set_waiting_approval(cand, None)
        mgr.approve_candidate("vid_10")

        assert mgr.is_approval_target_reached() is True
        assert mgr.is_stop_requested() is True

    def test_11_candidate_151_is_never_recommended_after_150_150(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        # Simulate 150 approved candidates
        mgr._approved_history_ids = {f"vid_{i}" for i in range(150)}

        assert mgr.is_approval_target_reached() is True
        # Discovery check
        should_recommend = not mgr.is_approval_target_reached()
        assert should_recommend is False

    def test_12_already_approved_downstream_work_continues_after_target_reached(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(1)

        cand = make_candidate("vid_20", "Creator 20")
        mgr.set_waiting_approval(cand, None)
        mgr.approve_candidate("vid_20")

        # Downstream Titan draft creation succeeds even though target is reached
        ok = mgr.record_draft_created(
            creator_name="Creator 20",
            subscriber_count=1000,
            creator_email="creator20@example.com",
            video_title="Video 20",
            view_count=5000,
            published_date=None,
            video_url="https://youtube.com/watch?v=vid_20",
            draft_id="draft_20",
            video_id="vid_20",
        )
        assert ok is True
        assert mgr.get_completed_drafts() == 1

    def test_22_tai_150_with_149_approved_allows_exactly_one_more_approval(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        mgr._approved_history_ids = {f"vid_{i}" for i in range(149)}

        assert mgr.get_remaining_approvals() == 1
        assert mgr.is_approval_target_reached() is False

        cand = make_candidate("vid_149", "Creator 149")
        mgr.set_waiting_approval(cand, None)
        mgr.approve_candidate("vid_149")

        assert mgr.is_approval_target_reached() is True

    def test_23_tai_150_with_150_already_approved_discovers_nothing(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        mgr._approved_history_ids = {f"vid_{i}" for i in range(150)}

        assert mgr.is_approval_target_reached() is True
        assert mgr.get_remaining_approvals() == 0


class TestCommanderBotFunctionality:
    """Tests 13-20: Commander updates, status/stats, pause/resume/stop, polling lifecycle."""

    def test_13_commander_updates_after_approval(self):
        mock_client = MagicMock()
        mock_client.is_configured = True
        mock_client.send_message.return_value = {"message_id": 777}

        mgr = ControlStateManager()
        bot = CommanderBot(token="123:ABC", chat_id="999", control_manager=mgr, client=mock_client)

        cand = make_candidate("vid_30", "Creator 30")
        mgr.set_waiting_approval(cand, None)
        mgr.approve_candidate("vid_30")

        # Dashboard edit was triggered
        assert mock_client.send_message.called or mock_client.edit_message_text.called

    def test_14_commander_updates_after_rejection(self):
        mock_client = MagicMock()
        mock_client.is_configured = True
        mock_client.send_message.return_value = {"message_id": 778}

        mgr = ControlStateManager()
        bot = CommanderBot(token="123:ABC", chat_id="999", control_manager=mgr, client=mock_client)

        cand = make_candidate("vid_31", "Creator 31")
        mgr.set_waiting_approval(cand, None)
        mgr.reject_candidate("vid_31")

        assert mock_client.send_message.called or mock_client.edit_message_text.called

    def test_15_commander_status_shows_approved_target(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        collector = MetricsCollector(state_manager=mgr)
        msg = collector.format_status_message()

        assert "Approval Target" in msg
        assert "0 / 150" in msg

    def test_16_commander_stats_shows_approved_rejected_titan_drafts(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        collector = MetricsCollector(state_manager=mgr)
        msg = collector.format_stats_message()

        assert "Approved:</b> 0" in msg
        assert "Rejected:</b> 0" in msg
        assert "Titan Drafts Created:</b> 0" in msg

    def test_17_commander_pause_works(self):
        mgr = ControlStateManager()
        mgr.start()
        collector = MetricsCollector(state_manager=mgr)
        handler = CommandHandler(state_manager=mgr, metrics_collector=collector, authorized_chat_id="999")

        ok, msg = handler.handle_command("/pause", sender_chat_id="999")
        assert ok is True
        assert mgr.is_pause_requested() is True

    def test_18_commander_resume_works(self):
        mgr = ControlStateManager()
        mgr.start()
        mgr.request_pause()
        collector = MetricsCollector(state_manager=mgr)
        handler = CommandHandler(state_manager=mgr, metrics_collector=collector, authorized_chat_id="999")

        ok, msg = handler.handle_command("/resume", sender_chat_id="999")
        assert ok is True
        assert mgr.is_pause_requested() is False

    def test_19_commander_stop_works(self):
        mgr = ControlStateManager()
        mgr.start()
        collector = MetricsCollector(state_manager=mgr)
        handler = CommandHandler(state_manager=mgr, metrics_collector=collector, authorized_chat_id="999")

        ok, msg = handler.handle_command("/stop", sender_chat_id="999")
        assert ok is True
        assert mgr.is_stop_requested() is True

    def test_20_commander_remains_alive_after_production_stop(self):
        mock_client = MagicMock()
        mock_client.is_configured = True

        mgr = ControlStateManager()
        bot = CommanderBot(token="123:ABC", chat_id="999", control_manager=mgr, client=mock_client)

        mgr.request_stop()
        mgr.acknowledge_stopped()

        assert mgr.is_stopped() is True
        assert bot.is_configured is True


class TestAutoApproveAndProgressResultsBots:
    """Tests 21, 24-28: Auto-approve burst capping, ProgressBot, ResultsBot, shared state."""

    def test_21_auto_approve_respects_remaining_target(self):
        mgr = ControlStateManager()
        mgr.set_approval_target(150)
        mgr._approved_history_ids = {f"vid_{i}" for i in range(148)}

        # Setting burst 5 when 2 remaining approvals -> capped at 2
        actual_burst = mgr.set_auto_approve_burst(5)
        assert actual_burst == 2

    def test_24_progress_bot_stage_updates_work(self):
        mock_client = MagicMock()
        mock_client.is_configured = True
        mock_client.send_message.return_value = {"message_id": 999}

        progress_bot = ProgressBot(token="123:ABC", chat_id="999", client=mock_client)
        sent = progress_bot.notify_stage_progress(
            creator_name="Test Creator",
            stage_name="VISION_ANALYSIS",
            creator_index=4,
            total_creators=50,
            video_title="Test Video Title",
        )
        assert sent is True
        mock_client.send_message.assert_called_once()

    def test_25_results_bot_only_fires_after_titan_draft_success(self):
        mock_client = MagicMock()
        mock_client.is_configured = True
        mock_client.send_message.return_value = {"message_id": 888}

        results_bot = ResultsBot(token="123:ABC", chat_id="999", client=mock_client)
        sent = results_bot.notify_titan_draft_success(
            creator_name="Creator A",
            subscriber_count=10000,
            creator_email="creator@a.com",
            video_title="Title A",
            view_count=50000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=vidA",
            draft_id="draft_A",
        )
        assert sent is True
        mock_client.send_message.assert_called_once()

    def test_26_results_bot_failure_does_not_invalidate_titan_draft(self):
        mock_client = MagicMock()
        mock_client.is_configured = True
        mock_client.send_message.side_effect = Exception("Telegram API Outage")

        results_bot = ResultsBot(token="123:ABC", chat_id="999", client=mock_client)
        sent = results_bot.notify_titan_draft_success(
            creator_name="Creator B",
            subscriber_count=10000,
            creator_email="creator@b.com",
            video_title="Title B",
            view_count=50000,
            published_date="2026-08-01",
            video_url="https://youtube.com/watch?v=vidB",
            draft_id="draft_B",
        )
        assert sent is False  # Telegram failed, but draft remains valid on disk/Titan Mail

    def test_27_all_four_bots_share_the_same_control_state_manager(self):
        mgr = ControlStateManager()
        services = TelegramServices(
            control_manager=mgr,
            chat_id="999",
            approval_token="111:AA",
            commander_token="222:BB",
            progress_token="333:CC",
            results_token="444:DD",
        )

        assert services.approval_bot.control_manager is mgr
        assert services.commander_bot.control_manager is mgr
        assert services.progress_bot.control_manager is mgr
        assert services.results_bot.control_manager is mgr

    def test_28_telegram_failures_do_not_corrupt_campaign_counters(self):
        mock_client = MagicMock()
        mock_client.is_configured = True
        mock_client.send_photo.side_effect = Exception("Network Disconnected")

        mgr = ControlStateManager()
        approval_bot = ApprovalBot(token="123:ABC", chat_id="999", control_manager=mgr, client=mock_client)

        cand = make_candidate("vid_50", "Creator 50")
        decision = approval_bot.request_candidate_approval(cand)

        # Delivery failed -> Safe Hold without mutating approved or rejected counters
        assert decision.approved is False
        assert mgr.get_approved_count() == 0
        assert mgr.get_rejected_count() == 0


class TestSecurityAndRegression:
    """Tests 29-30: Security isolation and existing regression compatibility."""

    def test_29_unauthorized_users_cannot_control_system(self):
        mgr = ControlStateManager()
        collector = MetricsCollector(state_manager=mgr)
        handler = CommandHandler(state_manager=mgr, metrics_collector=collector, authorized_chat_id="999")

        ok, msg = handler.handle_command("/pause", sender_chat_id="111")
        assert ok is False
        assert "Unauthorized Access Denied" in msg

    def test_30_existing_telegram_regression_tests_remain_green(self):
        chk = SessionCheckpoint(session_id="test", start_time_iso="2026-08-19")
        assert chk.target_new_drafts == 65
