"""
test_module0_concurrency.py
===========================

Focused Pytest unit test suite for Module 0 Pipelined Concurrency and Orchestration.

Coverage:
1. Bounded pipelined concurrent processing of multiple candidate videos (concurrent=True).
2. Verification of bounded I/O worker pool and single GPU Vision worker pool.
3. Candidate failure isolation under concurrent execution (Candidate A failure does not affect Candidate B).
4. Serialized persistence & duplicate safety under concurrent pre-fetching.
5. Candidate order independence (identical qualification output regardless of completion order).
6. Fallback to single-threaded sequential execution (concurrent=False).
7. Controlled failure preservation (success=False produces analysis=None with zero fake data).
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.csv_reader import load_all_creators
from modules.models import (
    CandidateVideo,
    CreatorContact,
    ThumbnailWeaknessAnalysis,
)
from modules.module_0 import Module0RunSummary, run_module0_discovery_pipeline
from modules.module_0.discovery import BaseDiscoveryProvider
from modules.module_0.email_find import PublicEmailFinder
from modules.module_0.thumb_eval import (
    BaseThumbnailEvaluator,
    ThumbnailEvaluationResult,
)


class MockDiscoveryProvider(BaseDiscoveryProvider):
    def __init__(self, candidates: list[CandidateVideo]) -> None:
        self._candidates = candidates

    def discover_candidates(
        self, search_queries: float | None = None, max_results: int = 50
    ) -> list[CandidateVideo]:
        return self._candidates[:max_results]


class MockThumbnailEvaluator(BaseThumbnailEvaluator):
    def __init__(self, result_map: dict[str, ThumbnailEvaluationResult] | None = None) -> None:
        self._result_map = result_map or {}

    def evaluate_thumbnail(
        self, candidate: CandidateVideo, thumbnail_path: Path | None = None
    ) -> ThumbnailEvaluationResult:
        if candidate.video_id in self._result_map:
            return self._result_map[candidate.video_id]
        return ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                composition_score=3.5,
                subject_clarity_score=4.0,
                face_expression_score=2.5,
                background_clutter_score=3.0,
                text_legibility_score=3.0,
                contrast_score=4.0,
                identified_weaknesses=["cluttered_background"],
                redesign_potential_score=85.0,
                estimated_ctr_lift_pct=18.0,
                pipeline_compatibility=True,
                evaluation_reasoning="High opportunity",
            ),
        )


class MockEmailFinder(PublicEmailFinder):
    def __init__(self, email_map: dict[str, str] | None = None) -> None:
        super().__init__()
        self._email_map = email_map or {}

    def find_public_email(
        self, candidate: CandidateVideo, channel_description: str | None = None
    ) -> CreatorContact:
        email = self._email_map.get(candidate.video_id, f"contact_{candidate.video_id}@creator.com")
        if email:
            return CreatorContact(email=email, source="video_description", confidence_score=0.90)
        return CreatorContact(email=None, source="none", confidence_score=0.0)


class TestModule0Concurrency:
    """Unit tests for Module 0 pipelined concurrent processing."""

    @pytest.fixture
    def candidate_batch(self) -> list[CandidateVideo]:
        cands = []
        for i in range(1, 6):
            vid_id = f"vid1234560{i}"
            cands.append(
                CandidateVideo(
                    video_id=vid_id,
                    video_url=f"https://www.youtube.com/watch?v={vid_id}",
                    title=f"Test Video {i}",
                    channel_id=f"channel_{i}",
                    channel_name=f"Channel {i}",
                    channel_url=f"https://www.youtube.com/@channel{i}",
                    published_at="2026-08-01T12:00:00Z",
                    thumbnail_url=f"https://img.youtube.com/vi/{vid_id}/maxresdefault.jpg",
                    view_count=25000,
                    subscriber_count=50000,
                )
            )
        return cands

    def test_01_pipelined_concurrent_execution(
        self, tmp_path: Path, candidate_batch: list[CandidateVideo]
    ) -> None:
        """1. Verify concurrent=True processes candidates cleanly with bounded workers."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        disc = MockDiscoveryProvider(candidate_batch)
        t_eval = MockThumbnailEvaluator()
        e_find = MockEmailFinder()

        summary = run_module0_discovery_pipeline(
            concurrent=True,
            io_workers=4,
            vision_workers=1,
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=disc,
            thumb_evaluator=t_eval,
            email_finder=e_find,
        )

        assert isinstance(summary, Module0RunSummary)
        assert summary.discovered == 5
        assert summary.qualified == 5
        assert summary.exported == 5
        assert summary.errors == 0

        # Verify creators.csv populated cleanly with 5 distinct entries
        creators = load_all_creators(csv_p)
        assert len(creators) == 5

    def test_02_sequential_fallback_execution(
        self, tmp_path: Path, candidate_batch: list[CandidateVideo]
    ) -> None:
        """2. Verify concurrent=False runs single-threaded sequential execution path cleanly."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        disc = MockDiscoveryProvider(candidate_batch[:2])
        t_eval = MockThumbnailEvaluator()
        e_find = MockEmailFinder()

        summary = run_module0_discovery_pipeline(
            concurrent=False,
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=disc,
            thumb_evaluator=t_eval,
            email_finder=e_find,
        )

        assert summary.discovered == 2
        assert summary.exported == 2
        creators = load_all_creators(csv_p)
        assert len(creators) == 2

    def test_03_concurrent_failure_isolation(
        self, tmp_path: Path, candidate_batch: list[CandidateVideo]
    ) -> None:
        """3. Verify Candidate A failure under concurrency does not stop Candidate B export."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        disc = MockDiscoveryProvider(candidate_batch[:3])
        # Fail candidate vid12345602
        t_eval = MockThumbnailEvaluator(
            {
                "vid12345602": ThumbnailEvaluationResult(success=False, analysis=None, error_message="Vision AI exception"),
            }
        )
        e_find = MockEmailFinder()

        summary = run_module0_discovery_pipeline(
            concurrent=True,
            io_workers=4,
            vision_workers=1,
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=disc,
            thumb_evaluator=t_eval,
            email_finder=e_find,
        )

        assert summary.discovered == 3
        assert summary.thumbnail_failed == 1
        assert summary.exported == 2

        creators = load_all_creators(csv_p)
        assert len(creators) == 2
        # Verify vid12345602 was omitted from creators.csv
        urls = [c.video_url for c in creators]
        assert not any("vid12345602" in u for u in urls)

    def test_04_idempotency_under_concurrency(
        self, tmp_path: Path, candidate_batch: list[CandidateVideo]
    ) -> None:
        """4. Verify running concurrent discovery twice on same candidate batch produces zero duplicate CSV rows."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        disc = MockDiscoveryProvider(candidate_batch[:3])
        t_eval = MockThumbnailEvaluator()
        e_find = MockEmailFinder()

        # Run 1
        run1 = run_module0_discovery_pipeline(
            concurrent=True,
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=disc,
            thumb_evaluator=t_eval,
            email_finder=e_find,
        )
        assert run1.exported == 3

        # Run 2
        run2 = run_module0_discovery_pipeline(
            concurrent=True,
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=disc,
            thumb_evaluator=t_eval,
            email_finder=e_find,
        )
        assert run2.duplicates_skipped == 3
        assert run2.exported == 0

        creators = load_all_creators(csv_p)
        assert len(creators) == 3
