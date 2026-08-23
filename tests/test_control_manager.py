"""
test_control_manager.py
=======================
Pytest unit & concurrency test suite for Phase 2: Central ControlManager & State Layer.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.control import (
    ActiveCandidateContext,
    ApprovalStatus,
    CommandHandler,
    ControlStateManager,
    GpuTelemetry,
    MetricsCollector,
    PipelineLifecycleState,
)
from modules.models import CandidateVideo, ThumbnailWeaknessAnalysis


@pytest.fixture
def sample_candidate() -> CandidateVideo:
    return CandidateVideo(
        video_id="dQw4w9WgXcQ",
        video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Epic Tech Review 2026",
        channel_id="UC_tech123",
        channel_name="Tech Reviewer",
        channel_url="https://www.youtube.com/@techreviewer",
        published_at="2026-08-01T12:00:00Z",
        thumbnail_url="https://img.youtube.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
        view_count=50000,
        subscriber_count=80000,
        description="Business inquiries: contact@techreviewer.com",
    )


@pytest.fixture
def sample_analysis() -> ThumbnailWeaknessAnalysis:
    return ThumbnailWeaknessAnalysis(
        composition_score=2.5,
        subject_clarity_score=3.0,
        face_expression_score=2.0,
        background_clutter_score=2.0,
        text_legibility_score=2.0,
        contrast_score=3.0,
        identified_weaknesses=["cluttered_background", "low_contrast"],
        redesign_potential_score=85.0,
        estimated_ctr_lift_pct=22.0,
        pipeline_compatibility=True,
        evaluation_reasoning="High potential weakness",
    )


class TestControlStateManager:
    """Unit tests for ControlStateManager lifecycle transitions and approval safety."""

    # 1. Initial State
    def test_01_initial_state(self) -> None:
        """1. Verify initial state is IDLE and not running."""
        mgr = ControlStateManager()
        assert mgr.state == PipelineLifecycleState.IDLE
        assert mgr.is_running() is False
        assert mgr.is_paused() is False
        assert mgr.is_stopped() is False
        assert mgr.get_active_candidate() is None

    # 2. RUNNING Transition
    def test_02_running_transition(self) -> None:
        """2. Verify start() transitions state to RUNNING."""
        mgr = ControlStateManager()
        assert mgr.start() is True
        assert mgr.state == PipelineLifecycleState.RUNNING
        assert mgr.is_running() is True

    # 3. Cooperative Pause
    def test_03_cooperative_pause(self) -> None:
        """3. Verify request_pause() sets flag and acknowledge_paused() transitions to PAUSED."""
        mgr = ControlStateManager()
        mgr.start()

        assert mgr.request_pause() is True
        assert mgr.is_pause_requested() is True
        assert mgr.is_paused() is False  # Not yet acknowledged

        mgr.acknowledge_paused()
        assert mgr.is_paused() is True
        assert mgr.state == PipelineLifecycleState.PAUSED

    # 4. Resume Transition
    def test_04_resume_transition(self) -> None:
        """4. Verify request_resume() restores state to RUNNING."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.request_pause()
        mgr.acknowledge_paused()
        assert mgr.is_paused() is True

        assert mgr.request_resume() is True
        assert mgr.is_paused() is False
        assert mgr.is_pause_requested() is False
        assert mgr.state == PipelineLifecycleState.RUNNING

    # 5. Cooperative Stop
    def test_05_cooperative_stop(self) -> None:
        """5. Verify request_stop() transitions to STOPPING, and acknowledge_stopped() to STOPPED."""
        mgr = ControlStateManager()
        mgr.start()

        assert mgr.request_stop() is True
        assert mgr.is_stop_requested() is True
        assert mgr.state == PipelineLifecycleState.STOPPING

        mgr.acknowledge_stopped()
        assert mgr.state == PipelineLifecycleState.STOPPED
        assert mgr.is_stopped() is True
        assert mgr.is_running() is False

    # 6. WAITING_APPROVAL Transition
    def test_06_waiting_approval_transition(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """6. Verify set_waiting_approval() creates active candidate context and updates state."""
        mgr = ControlStateManager()
        mgr.start()

        ctx = mgr.set_waiting_approval(
            candidate=sample_candidate,
            analysis=sample_analysis,
            email="contact@techreviewer.com",
            email_source="youtube_business_email",
            approval_message_id=105,
        )

        assert mgr.state == PipelineLifecycleState.WAITING_APPROVAL
        assert ctx.video_id == sample_candidate.video_id
        assert ctx.status == ApprovalStatus.PENDING
        assert ctx.email == "contact@techreviewer.com"
        assert ctx.approval_message_id == 105
        assert mgr.get_active_candidate() is not None

    # 7. Approve Transition
    def test_07_approve_transition(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """7. Verify approve_candidate() marks candidate APPROVED and returns state to RUNNING."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_waiting_approval(sample_candidate, sample_analysis, approval_message_id=105)

        ok, msg = mgr.approve_candidate(video_id=sample_candidate.video_id, message_id=105)
        assert ok is True
        assert "Approved" in msg
        assert mgr.get_active_candidate() is None
        assert mgr.state == PipelineLifecycleState.RUNNING
        assert mgr.get_approved_count() == 1

    # 8. Reject Transition
    def test_08_reject_transition(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """8. Verify reject_candidate() marks candidate REJECTED and records reason."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_waiting_approval(sample_candidate, sample_analysis, approval_message_id=105)

        ok, msg = mgr.reject_candidate(
            video_id=sample_candidate.video_id,
            message_id=105,
            reason="Thumbnail not fit for portfolio",
        )
        assert ok is True
        assert "Rejected" in msg
        assert mgr.get_active_candidate() is None
        assert mgr.state == PipelineLifecycleState.RUNNING
        assert mgr.get_rejected_count() == 1

    # 9. Skip Transition
    def test_09_skip_transition(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """9. Verify skip_candidate() behaves like rejection with reason='User Skipped'."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_waiting_approval(sample_candidate, sample_analysis)

        ok, msg = mgr.skip_candidate(video_id=sample_candidate.video_id)
        assert ok is True
        assert mgr.get_rejected_count() == 1

    # 10. Stale Candidate Protection
    def test_10_stale_candidate_protection(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """10. Verify old callbacks for previous candidate are rejected without altering current state."""
        mgr = ControlStateManager()
        mgr.start()

        # Candidate A
        cand_a = sample_candidate.model_copy(update={"video_id": "cand_a_vid1"})
        mgr.set_waiting_approval(cand_a, sample_analysis)
        mgr.reject_candidate("cand_a_vid1")

        # Candidate B is now active
        cand_b = sample_candidate.model_copy(update={"video_id": "cand_b_vid2"})
        mgr.set_waiting_approval(cand_b, sample_analysis)

        # Stale click on Candidate A's old button
        ok, reason = mgr.approve_candidate("cand_a_vid1")
        assert ok is False
        assert "Stale callback" in reason or "already" in reason

        # Candidate B must still be PENDING and active!
        active = mgr.get_active_candidate()
        assert active is not None
        assert active.video_id == "cand_b_vid2"
        assert active.status == ApprovalStatus.PENDING

    # 11. Duplicate Approval Protection
    def test_11_duplicate_approval_protection(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """11. Verify pressing [Approve] multiple times on the same candidate does not double-approve."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_waiting_approval(sample_candidate, sample_analysis)

        # 1st press
        ok1, msg1 = mgr.approve_candidate(sample_candidate.video_id)
        assert ok1 is True

        # 2nd press (rapid double-tap)
        ok2, msg2 = mgr.approve_candidate(sample_candidate.video_id)
        assert ok2 is False
        assert "already approved" in msg2.lower()
        assert mgr.get_approved_count() == 1

    # 12. Stale Message ID Protection
    def test_12_stale_message_id_protection(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """12. Verify mismatched message_id is rejected as stale."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_waiting_approval(sample_candidate, sample_analysis, approval_message_id=200)

        # Callback with old message ID 199
        ok, msg = mgr.approve_candidate(sample_candidate.video_id, message_id=199)
        assert ok is False
        assert "Stale message ID" in msg

    # 13. Auto-Approve Burst Counter State
    def test_13_auto_approve_counter_state(self) -> None:
        """13. Verify auto_approve burst counter decrements cleanly to 0."""
        mgr = ControlStateManager()
        assert mgr.get_auto_approve_remaining() == 0

        mgr.set_auto_approve_burst(3)
        assert mgr.get_auto_approve_remaining() == 3

        assert mgr.consume_auto_approve() is True
        assert mgr.get_auto_approve_remaining() == 2

        assert mgr.consume_auto_approve() is True
        assert mgr.get_auto_approve_remaining() == 1

        assert mgr.consume_auto_approve() is True
        assert mgr.get_auto_approve_remaining() == 0

        # After reaching 0, returns False
        assert mgr.consume_auto_approve() is False
        assert mgr.get_auto_approve_remaining() == 0

    # 14. Thread / Concurrency Safety
    def test_14_thread_concurrency_safety(
        self, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """14. Verify concurrent thread access to ControlStateManager maintains state integrity."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_waiting_approval(sample_candidate, sample_analysis)

        results = []

        def worker_approve(worker_id: int):
            ok, msg = mgr.approve_candidate(sample_candidate.video_id, source=f"Worker-{worker_id}")
            results.append((ok, msg))

        threads = [threading.Thread(target=worker_approve, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Exactly ONE thread must succeed; all other 9 must be rejected cleanly
        successes = [r for r in results if r[0] is True]
        failures = [r for r in results if r[0] is False]

        assert len(successes) == 1
        assert len(failures) == 9
        assert mgr.get_approved_count() == 1

    # 15. Checkpoint Snapshot Persistence & Restoration
    def test_15_snapshot_persistence_and_restore(
        self, tmp_path: Path, sample_candidate: CandidateVideo, sample_analysis: ThumbnailWeaknessAnalysis
    ) -> None:
        """15. Verify saving and restoring control snapshot across process restarts."""
        snap_file = tmp_path / "control_state.json"
        mgr1 = ControlStateManager(snapshot_path=snap_file)
        mgr1.start()
        mgr1.set_auto_approve_burst(4)
        mgr1.set_waiting_approval(sample_candidate, sample_analysis)
        mgr1.request_pause()

        # Create new manager instance and restore
        mgr2 = ControlStateManager()
        assert mgr2.restore_from_snapshot(snap_file) is True
        assert mgr2.get_auto_approve_remaining() == 4
        assert mgr2.is_paused() is True
        active = mgr2.get_active_candidate()
        assert active is not None
        assert active.video_id == sample_candidate.video_id


class TestMetricsCollectorAndCommandHandler:
    """Unit tests for MetricsCollector and CommandHandler."""

    @pytest.fixture
    def setup_control(self) -> tuple[ControlStateManager, MetricsCollector, CommandHandler]:
        mgr = ControlStateManager()
        mgr.start()
        metrics = MetricsCollector(state_manager=mgr)
        cmd_h = CommandHandler(
            state_manager=mgr,
            metrics_collector=metrics,
            authorized_chat_id="123456789",
        )
        return mgr, metrics, cmd_h

    # 16. Security: Unauthorized User Rejection
    def test_16_unauthorized_user_rejected(self, setup_control: tuple) -> None:
        """16. Verify unauthorized sender chat_id is denied access without exposing state."""
        _, _, cmd_h = setup_control
        ok, msg = cmd_h.handle_command("/status", sender_chat_id="999999999")
        assert ok is False
        assert "Unauthorized Access Denied" in msg

    # 17. Authorized /status Command
    def test_17_authorized_status_command(self, setup_control: tuple) -> None:
        """17. Verify authorized /status command returns formatted telemetry."""
        _, _, cmd_h = setup_control
        ok, msg = cmd_h.handle_command("/status", sender_chat_id="123456789")
        assert ok is True
        assert "AI THUMBNAIL STUDIO" in msg
        assert "Campaign" in msg
        assert "GPU" in msg

    # 18. Authorized /pause and /resume Commands
    def test_18_authorized_pause_and_resume(self, setup_control: tuple) -> None:
        """18. Verify /pause and /resume commands toggle state."""
        mgr, _, cmd_h = setup_control

        # /pause
        ok1, msg1 = cmd_h.handle_command("/pause", sender_chat_id="123456789")
        assert ok1 is True
        assert "Pause Requested" in msg1
        assert mgr.is_pause_requested() is True

        # /resume
        ok2, msg2 = cmd_h.handle_command("/resume", sender_chat_id="123456789")
        assert ok2 is True
        assert "Pipeline Resumed" in msg2
        assert mgr.is_pause_requested() is False

    # 19. Authorized /stop Command
    def test_19_authorized_stop_command(self, setup_control: tuple) -> None:
        """19. Verify /stop command initiates cooperative shutdown."""
        mgr, _, cmd_h = setup_control
        ok, msg = cmd_h.handle_command("/stop", sender_chat_id="123456789")
        assert ok is True
        assert "Shutdown Requested" in msg
        assert mgr.is_stop_requested() is True

    # 20. Real GPU Metrics Query with Safe Fallback
    def test_20_gpu_telemetry_safe_query(self) -> None:
        """20. Verify query_gpu_telemetry runs safely and returns structured GpuTelemetry object."""
        mgr = ControlStateManager()
        metrics = MetricsCollector(state_manager=mgr)
        gpu = metrics.query_gpu_telemetry()
        assert isinstance(gpu, GpuTelemetry)
        assert isinstance(gpu.has_gpu, bool)
        assert isinstance(gpu.vram_used_mb, float)
        assert isinstance(gpu.temperature_c, float)
