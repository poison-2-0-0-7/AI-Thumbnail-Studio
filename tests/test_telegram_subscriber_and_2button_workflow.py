"""
test_telegram_subscriber_and_2button_workflow.py
=================================================
Pytest test suite covering the 16 requirements for:
1. Subscriber count formatting & zero-loss data contract (84.2K, 125K, 1.2M, N/A handling).
2. Strict two-button approval workflow (Approve & Pitch, Reject only).
3. Complete removal of Auto-Approve burst mode and aut_5 callbacks.
4. Approval target (tai--N) semantics: N approved creators stop recommendations, rejections do NOT count toward target.
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Optional

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.control import CommandHandler, ControlStateManager, MetricsCollector, PipelineLifecycleState
from modules.models import CandidateVideo, ThumbnailWeaknessAnalysis
from modules.telegram import (
    ApprovalBot,
    TelegramClient,
    format_candidate_approval_caption,
)
from modules.telegram.keyboards import build_inline_approval_keyboard
from modules.telegram.notifications import format_subscriber_count


def make_cand(video_id: str, subscriber_count: Optional[int] = None) -> CandidateVideo:
    """Helper for constructing valid CandidateVideo instances."""
    return CandidateVideo(
        video_id=video_id,
        video_url=f"https://youtube.com/watch?v={video_id}",
        title=f"Title {video_id}",
        channel_id=f"UC_{video_id}",
        channel_name=f"Creator {video_id}",
        channel_url=f"https://youtube.com/@creator_{video_id}",
        published_at="2026-08-01T00:00:00Z",
        thumbnail_url=f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
        subscriber_count=subscriber_count,
    )


def make_analysis() -> ThumbnailWeaknessAnalysis:
    """Helper for constructing valid ThumbnailWeaknessAnalysis instances."""
    return ThumbnailWeaknessAnalysis(
        composition_score=3.0,
        subject_clarity_score=3.0,
        face_expression_score=3.0,
        background_clutter_score=3.0,
        text_legibility_score=3.0,
        contrast_score=3.0,
        redesign_potential_score=75.0,
        evaluation_reasoning="Reason",
    )


class TestSubscriberFormattingAndDataContract:
    """Tests 1-7: Subscriber count formatting, zero-loss data contract, and N/A handling."""

    def test_01_approval_card_contains_actual_subscriber_count(self) -> None:
        """1. Approval card contains actual subscriber count."""
        cand = make_cand("vid_01", subscriber_count=84200)
        caption = format_candidate_approval_caption(cand)
        assert "84.2K" in caption
        assert "N/A" not in caption

    def test_02_subscriber_count_survives_data_flow(self) -> None:
        """2. Subscriber count survives candidate creation -> ApprovalBot caption."""
        cand = make_cand("vid_02", subscriber_count=125000)
        assert cand.subscriber_count == 125000
        caption = format_candidate_approval_caption(cand)
        assert "125K" in caption

    def test_03_format_84200_subscriber_count(self) -> None:
        """3. 84,200 formats correctly to 84.2K."""
        assert format_subscriber_count(84200) == "84.2K"

    def test_04_format_125000_subscriber_count(self) -> None:
        """4. 125,000 formats correctly to 125K."""
        assert format_subscriber_count(125000) == "125K"

    def test_05_format_1200000_subscriber_count(self) -> None:
        """5. 1,200,000 formats correctly to 1.2M."""
        assert format_subscriber_count(1200000) == "1.2M"

    def test_06_missing_subscriber_count_displays_na(self) -> None:
        """6. Missing subscriber count legitimately displays N/A."""
        assert format_subscriber_count(None) == "N/A"
        cand = make_cand("vid_06", subscriber_count=None)
        caption = format_candidate_approval_caption(cand)
        assert "Subscribers:</b> N/A" in caption

    def test_07_no_fake_subscriber_count_generated(self) -> None:
        """7. Verify no fake/random subscriber count is generated when count is None."""
        cand = make_cand("vid_07", subscriber_count=None)
        assert cand.subscriber_count is None
        assert format_subscriber_count(cand.subscriber_count) == "N/A"


class TestTwoButtonWorkflowAndAutoApproveRemoval:
    """Tests 8-11: Strict two-button layout (Approve & Reject) and complete Auto-Approve removal."""

    def test_08_approval_card_contains_approve_and_reject_only(self) -> None:
        """8. Inline keyboard contains APPROVE & PITCH and REJECT only."""
        kb = build_inline_approval_keyboard("vid_08")
        rows = kb["inline_keyboard"]
        assert len(rows) == 1
        row_buttons = [b["text"] for b in rows[0]]
        assert row_buttons == ["✅ APPROVE & PITCH", "❌ REJECT"]

    def test_09_auto_approve_button_is_absent(self) -> None:
        """9. Auto-Approve button is absent from inline keyboard."""
        kb = build_inline_approval_keyboard("vid_09")
        all_buttons = [b["text"] for row in kb["inline_keyboard"] for b in row]
        assert not any("AUTO" in b for b in all_buttons)

    def test_10_aut5_callback_is_removed(self) -> None:
        """10. aut_5_* callback data is absent from inline keyboard."""
        kb = build_inline_approval_keyboard("vid_10")
        all_callbacks = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        assert not any(cb.startswith("aut_5") for cb in all_callbacks)

    def test_11_auto_approve_state_no_longer_used(self) -> None:
        """11. Auto-approve state methods are no longer present on ControlStateManager."""
        mgr = ControlStateManager()
        assert not hasattr(mgr, "_auto_approve_remaining")
        assert not hasattr(mgr, "set_auto_approve_burst")
        assert not hasattr(mgr, "consume_auto_approve")


class TestApprovalTargetSemantics:
    """Tests 12-16: tai--N approval target semantics and counter logic."""

    def test_12_approve_increments_approved_count(self) -> None:
        """12. APPROVE increments approved_count."""
        mgr = ControlStateManager()
        mgr.start()
        cand = make_cand("vid_12")
        analysis = make_analysis()
        mgr.set_waiting_approval(cand, analysis)
        ok, _ = mgr.approve_candidate("vid_12", source="User")
        assert ok is True
        assert mgr.get_approved_count() == 1

    def test_13_reject_increments_rejected_count(self) -> None:
        """13. REJECT increments rejected_count."""
        mgr = ControlStateManager()
        mgr.start()
        cand = make_cand("vid_13")
        analysis = make_analysis()
        mgr.set_waiting_approval(cand, analysis)
        ok, _ = mgr.reject_candidate("vid_13", reason="Low quality", source="User")
        assert ok is True
        assert mgr.get_rejected_count() == 1
        assert mgr.get_approved_count() == 0  # Rejections do not increment approved count

    def test_14_tai_n_approval_target_still_works(self) -> None:
        """14. tai--N approval target configures ControlStateManager target."""
        mgr = ControlStateManager()
        mgr.start()
        metrics = MetricsCollector(state_manager=mgr)
        cmd_handler = CommandHandler(state_manager=mgr, metrics_collector=metrics, authorized_chat_id="123456789")
        ok, msg = cmd_handler.handle_command("tai--150", sender_chat_id="123456789")
        assert ok is True
        assert mgr.get_approval_target() == 150

    def test_15_tai_n_stops_at_n_verified_drafts(self) -> None:
        """15. tai--N counts VERIFIED TITAN DRAFTS, not approvals."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_target_drafts(2)

        cand1 = make_cand("vid_15_1")
        cand2 = make_cand("vid_15_2")
        analysis = make_analysis()

        mgr.set_waiting_approval(cand1, analysis)
        mgr.approve_candidate("vid_15_1")
        mgr.set_waiting_approval(cand2, analysis)
        mgr.approve_candidate("vid_15_2")

        # Approved count is 2, but completed drafts is 0 -> pipeline MUST continue running!
        assert mgr.get_approved_count() == 2
        assert mgr.get_completed_drafts() == 0
        assert mgr.is_target_reached() is False
        assert mgr.is_stop_requested() is False

        # Record verified Titan draft 1
        mgr.record_draft_created(video_id="vid_15_1")
        assert mgr.get_completed_drafts() == 1
        assert mgr.is_target_reached() is False

        # Record verified Titan draft 2 (reaches target N=2)
        mgr.record_draft_created(video_id="vid_15_2")
        assert mgr.get_completed_drafts() == 2
        assert mgr.is_target_reached() is True
        assert mgr.is_stop_requested() is True

    def test_16_rejected_creators_do_not_count_toward_approval_target(self) -> None:
        """16. Rejected creators do NOT count toward approval target."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_approval_target(2)
        analysis = make_analysis()

        # Reject 5 creators
        for i in range(5):
            cand = make_cand(f"rej_vid_{i}")
            mgr.set_waiting_approval(cand, analysis)
            mgr.reject_candidate(f"rej_vid_{i}")

        assert mgr.get_rejected_count() == 5
        assert mgr.get_approved_count() == 0
        assert mgr.is_approval_target_reached() is False
        assert mgr.is_stop_requested() is False
