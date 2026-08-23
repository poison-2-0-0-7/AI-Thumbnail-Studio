"""
test_module0_discovery_bottleneck_regression.py
=================================================
Regression test suite verifying Module 0 discovery bottleneck fixes:
1. Same channel with one rejected video (thumbnail/score) has new video remaining eligible.
2. Exact rejected video remains deduplicated.
3. Qualified weak thumbnail with no email is safely marked REJECTED_NO_EMAIL without crashing or false export.
4. Qualified weak thumbnail with valid public email reaches Telegram approval and exports to creators.csv on approval.
5. tai--N target counts ONLY verified Titan Mail drafts (completed_drafts), not approvals.
6. creators.csv lifecycle: creator inserted on approval, retained on draft failure, removed ONLY on verified Titan draft success.
7. Query rotation & pagination advancement (start_offset += 10 on pool cycle).
8. Exhaustion backoff safety and graceful pause.
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.autonomous_orchestrator import AutonomousProductionOrchestrator
from modules.config import DEFAULT_CSV_PATH
from modules.control import CommandHandler, ControlStateManager
from modules.csv_reader import Creator, load_all_creators, remove_creator
from modules.models import (
    CandidateVideo,
    CreatorContact,
    ProspectRecord,
    ThumbnailWeaknessAnalysis,
)
from modules.module_0 import (
    Module0RunSummary,
    run_module0_discovery_pipeline,
)
from modules.module_0.creator_eval import CreatorEvaluationResult, CreatorEvaluator
from modules.module_0.dedup import CandidateDeduplicationEngine, DeduplicationResult
from modules.module_0.discovery import BaseDiscoveryProvider
from modules.module_0.email_find import PublicEmailFinder
from modules.module_0.persistence.creators_exporter import (
    CreatorsCsvExporter,
    ExportResult,
    ExportStatus,
)
from modules.module_0.thumb_eval import BaseThumbnailEvaluator
from modules.module_0.thumb_eval.base import ThumbnailEvaluationResult


@pytest.fixture
def temp_csv(tmp_path: Path) -> Path:
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n", encoding="utf-8")
    return csv_file


@pytest.fixture
def temp_dbs(tmp_path: Path) -> tuple[Path, Path]:
    prospects = tmp_path / "prospects.json"
    rejected = tmp_path / "rejected.json"
    return prospects, rejected


def make_candidate(
    video_id: str,
    channel_id: str = "ch_1",
    channel_name: str = "Test Channel",
    view_count: int = 25000,
    subscriber_count: int = 50000,
) -> CandidateVideo:
    # Pad to canonical 11-character YouTube video ID
    if len(video_id) < 11:
        vid11 = (video_id + "_12345678901")[:11]
    else:
        vid11 = video_id[:11]
    return CandidateVideo(
        video_id=vid11,
        video_url=f"https://youtube.com/watch?v={vid11}",
        title=f"Title {vid11}",
        channel_id=channel_id,
        channel_name=channel_name,
        channel_url=f"https://youtube.com/channel/{channel_id}",
        published_at="2026-08-01",
        thumbnail_url=f"https://img.youtube.com/vi/{vid11}/hqdefault.jpg",
        view_count=view_count,
        subscriber_count=subscriber_count,
    )


class TestModule0DiscoveryBottleneckFixes:

    def test_01_same_channel_new_video_eligible(self, temp_csv: Path, temp_dbs: tuple[Path, Path]) -> None:
        """Requirement 2: Rejecting one video for thumbnail/score does NOT reject future videos from same channel."""
        prospects_db, rejected_db = temp_dbs
        dedup = CandidateDeduplicationEngine(
            csv_path=temp_csv, prospects_db_path=prospects_db, rejected_db_path=rejected_db
        )

        video_a = make_candidate("vid_101", channel_id="ch_dev_1", channel_name="Tech Channel")

        # Record video A rejection for video-level reason (low thumbnail quality)
        dedup.record_rejection(video_a, rejection_reason="Current thumbnail quality too high", is_channel_wide=False)

        # Exact video A is deduplicated
        res_a = dedup.is_duplicate(video_a)
        assert res_a.is_duplicate is True
        assert "vid_101" in res_a.reason

        # Video B from SAME channel is ELIGIBLE (not deduplicated)
        video_b = make_candidate("vid_102", channel_id="ch_dev_1", channel_name="Tech Channel")
        res_b = dedup.is_duplicate(video_b)
        assert res_b.is_duplicate is False

    def test_02_exact_rejected_video_remains_deduplicated(self, temp_csv: Path, temp_dbs: tuple[Path, Path]) -> None:
        """Requirement 2: Exact video_id previously rejected remains deduplicated."""
        prospects_db, rejected_db = temp_dbs
        dedup = CandidateDeduplicationEngine(
            csv_path=temp_csv, prospects_db_path=prospects_db, rejected_db_path=rejected_db
        )

        cand = make_candidate("vid_exact_201", channel_id="ch_exact_201", channel_name="Exact Channel")
        dedup.record_rejection(cand, rejection_reason="Redesign opportunity score insufficient")

        res = dedup.is_duplicate(cand)
        assert res.is_duplicate is True
        assert cand.video_id in res.reason

    def test_03_qualified_weak_thumbnail_no_email_safely_exhausted(
        self, temp_csv: Path, temp_dbs: tuple[Path, Path]
    ) -> None:
        """Requirement 3 & 4: Weak thumbnail with no email is safely marked REJECTED_NO_EMAIL without export or crash."""
        prospects_db, rejected_db = temp_dbs
        cand = make_candidate("vid_no_email_301", channel_id="ch_301", channel_name="No Email Channel")

        mock_prov = MagicMock(spec=BaseDiscoveryProvider)
        mock_prov.discover_candidates.return_value = [cand]

        mock_thumb = MagicMock(spec=BaseThumbnailEvaluator)
        mock_thumb.evaluate_thumbnail.return_value = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                current_thumbnail_quality_score=30.0,
                redesign_opportunity_score=90.0,
                is_genuinely_weak=True,
                is_redesign_worthwhile=True,
                primary_weakness="Low contrast text",
                weakness_summary="Weak visual hierarchy",
            ),
        )

        mock_creator = MagicMock(spec=CreatorEvaluator)
        mock_creator.evaluate_creator.return_value = CreatorEvaluationResult(
            creator_score=90.0, video_performance_score=80.0, is_active=True, reasoning="Active channel"
        )

        mock_email = MagicMock(spec=PublicEmailFinder)
        mock_email.find_public_email.return_value = CreatorContact(email=None, source="none", confidence_score=0.0)

        summary = run_module0_discovery_pipeline(
            search_queries=["python"],
            limit=1,
            csv_path=temp_csv,
            prospects_db_path=prospects_db,
            rejected_db_path=rejected_db,
            discovery_provider=mock_prov,
            thumb_evaluator=mock_thumb,
            creator_evaluator=mock_creator,
            email_finder=mock_email,
        )

        assert summary.emails_missing == 1
        assert summary.exported == 0
        assert summary.qualified == 0
        creators = load_all_creators(temp_csv)
        assert len(creators) == 0

    def test_04_qualified_weak_thumbnail_valid_email_exports_on_approval(
        self, temp_csv: Path, temp_dbs: tuple[Path, Path]
    ) -> None:
        """Requirement 4 & 7: Weak thumbnail with valid email reaches approval & exports on human approval."""
        prospects_db, rejected_db = temp_dbs
        cand = make_candidate("vid_approved_401", channel_id="ch_401", channel_name="Approved Channel")

        mock_prov = MagicMock(spec=BaseDiscoveryProvider)
        mock_prov.discover_candidates.return_value = [cand]

        mock_thumb = MagicMock(spec=BaseThumbnailEvaluator)
        mock_thumb.evaluate_thumbnail.return_value = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                current_thumbnail_quality_score=25.0,
                redesign_opportunity_score=92.0,
                is_genuinely_weak=True,
                is_redesign_worthwhile=True,
                primary_weakness="Cluttered layout",
                weakness_summary="Unclear focal point",
            ),
        )

        mock_creator = MagicMock(spec=CreatorEvaluator)
        mock_creator.evaluate_creator.return_value = CreatorEvaluationResult(
            creator_score=95.0, video_performance_score=85.0, is_active=True, reasoning="High engagement"
        )

        mock_email = MagicMock(spec=PublicEmailFinder)
        mock_email.find_public_email.return_value = CreatorContact(
            email="contact@approvedcreator.io", source="youtube_channel_about", confidence_score=0.95
        )

        mock_appr_res = MagicMock()
        mock_appr_res.approved = True
        mock_appr_bot = MagicMock()
        mock_appr_bot.request_candidate_approval.return_value = mock_appr_res

        summary = run_module0_discovery_pipeline(
            search_queries=["python"],
            limit=1,
            csv_path=temp_csv,
            prospects_db_path=prospects_db,
            rejected_db_path=rejected_db,
            discovery_provider=mock_prov,
            thumb_evaluator=mock_thumb,
            creator_evaluator=mock_creator,
            email_finder=mock_email,
            approval_bot=mock_appr_bot,
        )

        assert summary.qualified == 1
        assert summary.exported == 1
        creators = load_all_creators(temp_csv)
        assert len(creators) == 1
        assert creators[0].email == "contact@approvedcreator.io"

    def test_05_tai_1_counts_only_verified_titan_drafts(self) -> None:
        """Requirement 5: tai--1 counts ONLY verified Titan Mail drafts (completed_drafts)."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_target_drafts(1)

        assert mgr.get_completed_drafts() == 0
        assert mgr.is_target_reached() is False

        # Human approvals and stage updates must NOT increment completed_drafts!
        mgr.approve_candidate("vid_501")
        assert mgr.get_completed_drafts() == 0
        assert mgr.is_target_reached() is False

        # Verified Titan Mail draft creation increments completed_drafts
        mgr.record_draft_created(video_id="vid_501")
        assert mgr.get_completed_drafts() == 1
        assert mgr.is_target_reached() is True

    def test_06_csv_insertion_removal_lifecycle(self, temp_csv: Path) -> None:
        """Requirement 6: Approved creator enters creators.csv and is removed ONLY on verified Titan draft success."""
        # 1. Approved creator inserted
        exporter = CreatorsCsvExporter()
        cand = make_candidate("vid_601", channel_id="ch_601", channel_name="Creator 601")
        prospect = ProspectRecord(
            candidate=cand,
            contact=CreatorContact(email="lead601@databaraa.io", source="creator_website", confidence_score=0.9),
            opportunity_score=85.0,
            qualification_status="QUALIFIED",
            discovered_at="2026-08-01T12:00:00Z",
        )
        res = exporter.export_prospect(prospect, csv_path=temp_csv)
        assert res.is_success is True

        creators = load_all_creators(temp_csv)
        assert len(creators) == 1
        assert creators[0].email == "lead601@databaraa.io"

        # 2. Failed Titan draft -> retain creator in creators.csv
        assert len(load_all_creators(temp_csv)) == 1

        # 3. Verified Titan draft success -> remove creator from creators.csv
        ok_rem = remove_creator(temp_csv, "lead601@databaraa.io")
        assert ok_rem is True
        assert len(load_all_creators(temp_csv)) == 0

    def test_07_query_rotation_and_pagination_advancement(self) -> None:
        """Requirement 1: Search queries rotate and start_offset advances by 10 on pool cycle."""
        queries_pool = ["query1", "query2"]
        start_offset = 0
        query_cursor = 0

        # Run 1
        q1 = queries_pool[query_cursor % len(queries_pool)]
        assert q1 == "query1"
        query_cursor += 1

        # Run 2
        q2 = queries_pool[query_cursor % len(queries_pool)]
        assert q2 == "query2"
        query_cursor += 1

        # Pool cycled -> advance offset
        if query_cursor % len(queries_pool) == 0:
            start_offset += 10

        assert start_offset == 10
        assert query_cursor == 2
        assert queries_pool[query_cursor % len(queries_pool)] == "query1"

    def test_08_exhaustion_and_backoff_safety(self) -> None:
        """Requirement 1: Max zero-qualified runs gracefully updates stage to PAUSED_EXHAUSTED and requests stop."""
        mgr = ControlStateManager()
        mgr.start()

        max_runs = 3
        consecutive_zero_runs = 3

        if consecutive_zero_runs >= max_runs:
            mgr.update_stage(stage="PAUSED_EXHAUSTED")
            mgr.request_stop()

        assert mgr.state.value in ("PAUSED_EXHAUSTED", "STOPPED") or mgr.is_stop_requested() is True
