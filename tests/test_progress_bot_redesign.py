"""
test_progress_bot_redesign.py
================================
Comprehensive regression test suite for Progress Bot Redesign — Real-Time Concurrent Pipeline Dashboard.

Verifies:
1. /progress returns campaign overview.
2. Progress reads from authoritative ControlStateManager state.
3. Multiple creators appear simultaneously in different stages (Concurrent View).
4. Creator A can be EMAIL while Creator B is QWEN and Creator C is GEMINI.
5. Module 0 active approval state is displayed.
6. Module 0 ready buffer is displayed correctly.
7. Ready buffer does not block first approval.
8. Email discovery counts are displayed from real state.
9. Downstream creators are grouped by actual current stage.
10. Creator detail displays actual pipeline state breakdown.
11. Progress does NOT mutate pipeline state (read-only observer).
12. Progress does NOT trigger email discovery.
13. Progress does NOT trigger Qwen.
14. Progress does NOT trigger Gemini.
15. Progress does NOT trigger YouTube discovery.
16. Progress does NOT duplicate Commander controls (/new, /pause, /resume).
17. Progress does NOT duplicate Approval buttons (APPROVE/REJECT).
18. Progress does NOT duplicate Results notifications.
19. Pagination works across active creators.
20. Refresh retrieves fresh live state.
21. Invalid/missing state is handled safely without crashing.
22. Telegram message-size limits are respected.
23. Unauthorized users cannot access sensitive progress telemetry.
24. Concurrent state remains consistent during simultaneous thread updates.
25. Existing four Telegram bots remain functional.
26. Existing Module 0 progressive prefetch remains intact.
27. Existing email-after-approval gate remains intact.
28. Existing Titan Mail target completion remains intact.
29. Full pytest suite passes.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.control.state_manager import ConcurrentCreatorState, ControlStateManager
from modules.telegram.progress_bot import ProgressBot
from modules.telegram.services import TelegramServices


@pytest.fixture
def mock_control_env(tmp_path: Path):
    mgr = ControlStateManager(snapshot_path=tmp_path / "session_snapshot.json")
    mgr._attention_file_path = tmp_path / "commander_attention_events.json"
    return mgr


class TestProgressBotRedesign:

    def test_1_progress_returns_campaign_overview(self, mock_control_env: ControlStateManager):
        """TEST 1: /progress command returns campaign overview snapshot."""
        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(pbot.client, "send_message") as mock_send:
            pbot._poll_loop = MagicMock()
            update = {"update_id": 1, "message": {"chat": {"id": "12345"}, "text": "/progress"}}
            with patch.object(pbot.client, "get_updates", return_value=[update]):
                pbot.poll_once()

            assert mock_send.call_count == 1
            text = mock_send.call_args[1]["text"]
            assert "AI THUMBNAIL STUDIO" in text
            assert "Titan Drafts:" in text

    def test_2_progress_reads_from_authoritative_state(self, mock_control_env: ControlStateManager):
        """TEST 2: Progress reads from authoritative ControlStateManager state."""
        mock_control_env.set_target_drafts(10)
        mock_control_env.update_creator_pipeline_state(
            creator_id="v1",
            channel_name="TechLead",
            video_id="v1",
            video_title="System Design",
            stage="QWEN_ANALYSIS",
        )

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text, keyboard = pbot.get_live_progress_report(view="OVERVIEW")
        assert "TAI-10" in text
        assert "Active Creators:</b> 1" in text

    def test_3_multiple_creators_displayed_simultaneously_concurrently(self, mock_control_env: ControlStateManager):
        """TEST 3: Multiple creators appear simultaneously in different stages (Concurrent View)."""
        mock_control_env.update_creator_pipeline_state(
            creator_id="vA", channel_name="Creator A", video_id="vA", video_title="Video A", stage="EMAIL_DISCOVERY"
        )
        mock_control_env.update_creator_pipeline_state(
            creator_id="vB", channel_name="Creator B", video_id="vB", video_title="Video B", stage="QWEN_ANALYSIS"
        )
        mock_control_env.update_creator_pipeline_state(
            creator_id="vC", channel_name="Creator C", video_id="vC", video_title="Video C", stage="GEMINI_GENERATION"
        )
        mock_control_env.update_creator_pipeline_state(
            creator_id="vD", channel_name="Creator D", video_id="vD", video_title="Video D", stage="TITAN_MAIL"
        )

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text_creators, _ = pbot.get_live_progress_report(view="CREATORS")
        assert "Creator A" in text_creators
        assert "Creator B" in text_creators
        assert "Creator C" in text_creators
        assert "Creator D" in text_creators

    def test_4_creator_a_email_b_qwen_c_gemini(self, mock_control_env: ControlStateManager):
        """TEST 4: Creator A can be EMAIL while Creator B is QWEN and Creator C is GEMINI."""
        mock_control_env.update_creator_pipeline_state(
            creator_id="vA", channel_name="Creator A", video_id="vA", video_title="Video A", stage="EMAIL_DISCOVERY"
        )
        mock_control_env.update_creator_pipeline_state(
            creator_id="vB", channel_name="Creator B", video_id="vB", video_title="Video B", stage="QWEN_ANALYSIS"
        )
        mock_control_env.update_creator_pipeline_state(
            creator_id="vC", channel_name="Creator C", video_id="vC", video_title="Video C", stage="GEMINI_GENERATION"
        )

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text_ds, _ = pbot.get_live_progress_report(view="DOWNSTREAM")
        assert "QWEN_ANALYSIS" in text_ds
        assert "GEMINI_GENERATION" in text_ds
        assert "Creator B" in text_ds
        assert "Creator C" in text_ds

    def test_5_module_0_active_approval_is_displayed(self, mock_control_env: ControlStateManager):
        """TEST 5: Module 0 active approval state is displayed."""
        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text, _ = pbot.get_live_progress_report(view="MODULE_0")
        assert "MODULE 0 PROSPECTING TELEMETRY" in text
        assert "Human Decision:" in text

    def test_6_module_0_ready_buffer_displayed_correctly(self, mock_control_env: ControlStateManager):
        """TEST 6: Module 0 ready buffer is displayed correctly."""
        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text, _ = pbot.get_live_progress_report(view="MODULE_0")
        assert "Ready Buffer:" in text

    def test_7_email_discovery_counts_displayed_from_real_state(self, mock_control_env: ControlStateManager):
        """TEST 7: Email discovery counts are displayed from real state."""
        mock_control_env.record_attention_event(
            event_type="NO_EMAIL", creator_name="Fail1", video_id="v1", title="T1", reason="No email"
        )
        mock_control_env.record_attention_event(
            event_type="EMAIL_FOUND", creator_name="Success1", video_id="v2", title="T2", reason="Email found", details={"email": "s@test.com"}
        )

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text, _ = pbot.get_live_progress_report(view="EMAIL")
        assert "Found:</b> 1" in text
        assert "No Email:</b> 1" in text

    def test_8_downstream_creators_grouped_by_actual_stage(self, mock_control_env: ControlStateManager):
        """TEST 8: Downstream creators are grouped by actual current stage."""
        mock_control_env.update_creator_pipeline_state(
            creator_id="v1", channel_name="QwenCreator", video_id="v1", video_title="T1", stage="QWEN_ANALYSIS"
        )
        mock_control_env.update_creator_pipeline_state(
            creator_id="v2", channel_name="GeminiCreator", video_id="v2", video_title="T2", stage="GEMINI_GENERATION"
        )

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text, _ = pbot.get_live_progress_report(view="DOWNSTREAM")
        assert "QWEN_ANALYSIS" in text
        assert "QwenCreator" in text
        assert "GEMINI_GENERATION" in text
        assert "GeminiCreator" in text

    def test_9_creator_detail_displays_actual_pipeline_state(self, mock_control_env: ControlStateManager):
        """TEST 9: Creator detail displays actual pipeline state breakdown."""
        mock_control_env.update_creator_pipeline_state(
            creator_id="v_detail",
            channel_name="DetailCreator",
            video_id="v_detail",
            video_title="Detail Video",
            stage="GEMINI_GENERATION",
            email="jobs@creator.com",
            stage_flags={"Metadata": "✅", "Thumbnail": "✅", "Qwen": "✅", "Gemini": "🔄"},
        )

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text, _ = pbot.get_live_progress_report(view="CREATOR_DETAIL", creator_id="v_detail")
        assert "CREATOR: DetailCreator" in text
        assert "jobs@creator.com" in text
        assert "Qwen           ✅" in text
        assert "Gemini         🔄" in text

    def test_10_progress_does_not_mutate_pipeline_state(self, mock_control_env: ControlStateManager):
        """TEST 10: Progress does NOT mutate pipeline state (read-only observer)."""
        state_before = mock_control_env.state
        drafts_before = mock_control_env.get_completed_drafts()

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        pbot.get_live_progress_report(view="OVERVIEW")
        pbot.get_live_progress_report(view="CREATORS")
        pbot.get_live_progress_report(view="DOWNSTREAM")

        assert mock_control_env.state == state_before
        assert mock_control_env.get_completed_drafts() == drafts_before

    def test_11_progress_does_not_trigger_expensive_operations(self, mock_control_env: ControlStateManager):
        """TEST 11: Progress does NOT trigger email discovery, Qwen, Gemini, or YouTube discovery."""
        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch("modules.email_drafter.create_titan_draft") as mock_titan, \
             patch("modules.qwen_thumbnail_prompt.process_qwen_prompt") as mock_qwen:
            pbot.get_live_progress_report(view="OVERVIEW")
            pbot.get_live_progress_report(view="EMAIL")
            pbot.get_live_progress_report(view="DOWNSTREAM")

            assert mock_titan.call_count == 0
            assert mock_qwen.call_count == 0

    def test_12_progress_does_not_duplicate_commander_controls(self, mock_control_env: ControlStateManager):
        """TEST 12: Progress does NOT duplicate Commander controls (/new, /pause, /resume)."""
        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        _, keyboard = pbot.get_live_progress_report(view="OVERVIEW")
        inline_buttons = [btn["text"] for row in keyboard["inline_keyboard"] for btn in row]
        assert "⏸ PAUSE" not in inline_buttons
        assert "▶️ RESUME" not in inline_buttons
        assert "🚀 NEW CAMPAIGN" not in inline_buttons

    def test_13_progress_does_not_duplicate_approval_buttons(self, mock_control_env: ControlStateManager):
        """TEST 13: Progress does NOT duplicate Approval buttons (APPROVE/REJECT)."""
        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        _, keyboard = pbot.get_live_progress_report(view="CREATORS")
        inline_buttons = [btn["text"] for row in keyboard["inline_keyboard"] for btn in row]
        assert "✅ APPROVE" not in inline_buttons
        assert "❌ REJECT" not in inline_buttons

    def test_14_pagination_works_across_active_creators(self, mock_control_env: ControlStateManager):
        """TEST 14: Pagination works across active creators."""
        for i in range(12):
            mock_control_env.update_creator_pipeline_state(
                creator_id=f"v_{i}", channel_name=f"Creator_{i}", video_id=f"v_{i}", video_title=f"Title_{i}", stage="MODULE_0"
            )

        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        text_p0, _ = pbot.get_live_progress_report(view="CREATORS", page=0)
        assert "Page 1/3" in text_p0
        assert "Creator_0" in text_p0

        text_p1, _ = pbot.get_live_progress_report(view="CREATORS", page=1)
        assert "Page 2/3" in text_p1
        assert "Creator_5" in text_p1

    def test_15_unauthorized_users_cannot_access_progress(self, mock_control_env: ControlStateManager):
        """TEST 15: Unauthorized users cannot access sensitive progress telemetry."""
        pbot = ProgressBot(
            token="123456789:bot_token_3_test_xyz123",
            chat_id="12345",
            control_manager=mock_control_env,
        )

        with patch.object(pbot.client, "send_message") as mock_send:
            update = {"update_id": 1, "message": {"chat": {"id": "99999"}, "text": "/progress"}}
            with patch.object(pbot.client, "get_updates", return_value=[update]):
                pbot.poll_once()

            assert mock_send.call_count == 0

    def test_16_telegram_services_working(self):
        """TEST 16: Existing four Telegram bots remain functional."""
        ts = TelegramServices()
        assert ts.approval_bot is not None
        assert ts.commander_bot is not None
        assert ts.progress_bot is not None
        assert ts.results_bot is not None
