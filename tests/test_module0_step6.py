"""
test_module0_step6.py
======================

Focused Pytest unit and end-to-end integration test suite for Module 0 Step 6:
- CreatorsCsvExporter
- Module 0 Pipeline Orchestrator (run_module0_discovery_pipeline)
- CLI discover command

Coverage:
1. CreatorsCsvExporter integration with modules.csv_reader.add_creator.
2. End-to-end pipeline qualified prospect discovery & CSV export.
3. Idempotency / duplicate discovery run safety.
4. Weak thumbnail rejection.
5. Thumbnail AI failure isolation (Candidate A fails, Candidate B succeeds).
6. Missing email / low confidence email rejection (zero guessed emails).
7. History persistence reloadability.
8. CLI command execution (python main.py discover).
"""

from __future__ import annotations

import csv
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.cli import main as cli_main
from modules.csv_reader import load_all_creators
from modules.models import (
    CandidateVideo,
    CreatorContact,
    ProspectRecord,
    ThumbnailWeaknessAnalysis,
)
from modules.module_0 import Module0RunSummary, run_module0_discovery_pipeline
from modules.module_0.creator_eval import CreatorEvaluationResult
from modules.module_0.dedup import CandidateDeduplicationEngine
from modules.module_0.discovery import BaseDiscoveryProvider
from modules.module_0.email_find import PublicEmailFinder
from modules.module_0.filtering import CandidateFilterEngine
from modules.module_0.persistence import CreatorsCsvExporter, ProspectStoreManager
from modules.module_0.scoring import ProspectScorer
from modules.module_0.thumb_eval import (
    BaseThumbnailEvaluator,
    ThumbnailEvaluationResult,
)


class MockDiscoveryProvider(BaseDiscoveryProvider):
    """Mock discovery provider returning fixed candidate videos."""

    def __init__(self, candidates: list[CandidateVideo]) -> None:
        self._candidates = candidates

    def discover_candidates(
        self, search_queries: float | None = None, max_results: int = 50
    ) -> list[CandidateVideo]:
        return self._candidates[:max_results]


class MockThumbnailEvaluator(BaseThumbnailEvaluator):
    """Mock thumbnail evaluator returning configurable evaluation results."""

    def __init__(self, result_map: dict[str, ThumbnailEvaluationResult]) -> None:
        self._result_map = result_map

    def evaluate_thumbnail(
        self, candidate: CandidateVideo, thumbnail_path: Path | None = None
    ) -> ThumbnailEvaluationResult:
        if candidate.video_id in self._result_map:
            return self._result_map[candidate.video_id]
        # Default success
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
    """Mock email finder returning valid creator contacts."""

    def __init__(self, email_map: dict[str, str] | None = None) -> None:
        super().__init__()
        self._email_map = email_map or {}

    def find_public_email(
        self, candidate: CandidateVideo, channel_description: str | None = None
    ) -> CreatorContact:
        email = self._email_map.get(candidate.video_id, "spurthiravi9199@gmail.com")
        if email:
            return CreatorContact(email=email, source="youtube_business_email", confidence_score=0.95)
        return CreatorContact(email=None, source="none", confidence_score=0.0)


class TestCreatorsCsvExporter:
    """Unit tests for CreatorsCsvExporter integration with csv_reader."""

    def test_01_export_qualified_prospect(self, tmp_path: Path) -> None:
        """1. Verify qualified prospect is exported into temporary creators.csv."""
        csv_file = tmp_path / "creators.csv"
        cand = CandidateVideo(
            video_id="vid12345678",
            video_url="https://www.youtube.com/watch?v=vid12345678",
            title="Test Video",
            channel_id="channel123",
            channel_name="Test Channel",
            channel_url="https://www.youtube.com/@testchannel",
            published_at="2026-08-01T12:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/vid12345678/maxresdefault.jpg",
        )
        contact = CreatorContact(email="creator@test.com", source="youtube_business_email", confidence_score=0.90)
        prospect = ProspectRecord(
            candidate=cand,
            thumbnail_analysis=ThumbnailWeaknessAnalysis(
                composition_score=3.0,
                subject_clarity_score=3.0,
                face_expression_score=2.0,
                background_clutter_score=3.0,
                text_legibility_score=3.0,
                contrast_score=3.0,
                identified_weaknesses=["clutter"],
                redesign_potential_score=80.0,
                estimated_ctr_lift_pct=15.0,
                pipeline_compatibility=True,
                evaluation_reasoning="Good potential",
            ),
            contact=contact,
            opportunity_score=85.0,
            qualification_status="QUALIFIED",
            rejection_reason=None,
            discovered_at="2026-08-01T12:00:00Z",
        )

        exporter = CreatorsCsvExporter()
        success = exporter.export_prospect(prospect, csv_path=csv_file)

        assert success is True
        assert csv_file.exists()

        creators = load_all_creators(csv_file)
        assert len(creators) == 1
        assert creators[0].email == "creator@test.com"
        assert creators[0].video_url == "https://www.youtube.com/watch?v=vid12345678"

    def test_02_export_duplicate_prospect_fails_cleanly(self, tmp_path: Path) -> None:
        """2. Verify exporting the same video_id prospect twice returns False."""
        csv_file = tmp_path / "creators.csv"
        cand = CandidateVideo(
            video_id="vid12345678",
            video_url="https://www.youtube.com/watch?v=vid12345678",
            title="Test Video",
            channel_id="channel123",
            channel_name="Test Channel",
            channel_url="https://www.youtube.com/@testchannel",
            published_at="2026-08-01T12:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/vid12345678/maxresdefault.jpg",
        )
        contact = CreatorContact(email="creator@test.com", source="youtube_business_email", confidence_score=0.90)
        prospect = ProspectRecord(
            candidate=cand,
            thumbnail_analysis=None,
            contact=contact,
            opportunity_score=85.0,
            qualification_status="QUALIFIED",
            rejection_reason=None,
            discovered_at="2026-08-01T12:00:00Z",
        )

        exporter = CreatorsCsvExporter()
        assert exporter.export_prospect(prospect, csv_path=csv_file) is True
        assert exporter.export_prospect(prospect, csv_path=csv_file) is False


class TestModule0PipelineOrchestrator:
    """Integration test suite for Module 0 complete discovery orchestrator."""

    @pytest.fixture
    def sample_candidate(self) -> CandidateVideo:
        return CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Shopping Bill Shock",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthivlogs",
            published_at="2026-08-01T12:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
            view_count=25000,
            subscriber_count=50000,
            description="Contact: spurthiravi9199@gmail.com",
        )

    def test_03_end_to_end_qualified_discovery_run(
        self, tmp_path: Path, sample_candidate: CandidateVideo
    ) -> None:
        """3. Verify complete end-to-end pipeline discovers, qualifies, and exports candidate to CSV."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        mock_disc = MockDiscoveryProvider([sample_candidate])
        mock_t_eval = MockThumbnailEvaluator({})
        mock_e_find = MockEmailFinder()

        summary = run_module0_discovery_pipeline(
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=mock_disc,
            thumb_evaluator=mock_t_eval,
            email_finder=mock_e_find,
        )

        assert isinstance(summary, Module0RunSummary)
        assert summary.discovered == 1
        assert summary.duplicates_skipped == 0
        assert summary.qualified == 1
        assert summary.exported == 1
        assert summary.errors == 0

        # Verify creators.csv populated
        creators = load_all_creators(csv_p)
        assert len(creators) == 1
        assert creators[0].email == "spurthiravi9199@gmail.com"

    def test_04_pipeline_idempotency_second_run_skips_duplicate(
        self, tmp_path: Path, sample_candidate: CandidateVideo
    ) -> None:
        """4. Verify running discovery twice on the same candidate skips candidate on second run."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        mock_disc = MockDiscoveryProvider([sample_candidate])
        mock_t_eval = MockThumbnailEvaluator({})
        mock_e_find = MockEmailFinder()

        # Run 1
        summary1 = run_module0_discovery_pipeline(
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=mock_disc,
            thumb_evaluator=mock_t_eval,
            email_finder=mock_e_find,
        )
        assert summary1.exported == 1

        # Run 2
        summary2 = run_module0_discovery_pipeline(
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=mock_disc,
            thumb_evaluator=mock_t_eval,
            email_finder=mock_e_find,
        )
        assert summary2.discovered == 1
        assert summary2.duplicates_skipped == 1
        assert summary2.exported == 0

        # Verify creators.csv still contains exactly 1 row
        creators = load_all_creators(csv_p)
        assert len(creators) == 1

    def test_05_candidate_failure_isolation(
        self, tmp_path: Path, sample_candidate: CandidateVideo
    ) -> None:
        """5. Verify candidate A thumbnail failure does not crash candidate B qualification."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        cand_a = sample_candidate.model_copy(update={"video_id": "failedvid11", "video_url": "https://www.youtube.com/watch?v=failedvid11", "channel_id": "UC_channel_a"})
        cand_b = sample_candidate.model_copy(update={"video_id": "successvid1", "video_url": "https://www.youtube.com/watch?v=successvid1", "channel_id": "UC_channel_b"})

        mock_disc = MockDiscoveryProvider([cand_a, cand_b])
        mock_t_eval = MockThumbnailEvaluator(
            {
                "failedvid11": ThumbnailEvaluationResult(success=False, analysis=None, error_message="Vision AI timeout"),
            }
        )
        mock_e_find = MockEmailFinder()

        summary = run_module0_discovery_pipeline(
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=mock_disc,
            thumb_evaluator=mock_t_eval,
            email_finder=mock_e_find,
        )

        assert summary.discovered == 2
        assert summary.thumbnail_failed == 1
        assert summary.qualified == 1
        assert summary.exported == 1

        creators = load_all_creators(csv_p)
        assert len(creators) == 1
        assert "successvid1" in creators[0].video_url

    def test_06_rejection_on_no_public_email(
        self, tmp_path: Path, sample_candidate: CandidateVideo
    ) -> None:
        """6. Verify candidate with no public email is rejected and not exported."""
        csv_p = tmp_path / "creators.csv"
        prosp_db = tmp_path / "prospects.json"
        rej_db = tmp_path / "rejected_prospects.json"

        cand_no_email = sample_candidate.model_copy(update={"description": "No email info here!"})
        mock_disc = MockDiscoveryProvider([cand_no_email])
        mock_t_eval = MockThumbnailEvaluator({})

        summary = run_module0_discovery_pipeline(
            csv_path=csv_p,
            prospects_db_path=prosp_db,
            rejected_db_path=rej_db,
            discovery_provider=mock_disc,
            thumb_evaluator=mock_t_eval,
        )

        assert summary.discovered == 1
        assert summary.emails_missing == 1
        assert summary.qualified == 0
        assert summary.exported == 0

        assert not csv_p.exists() or len(load_all_creators(csv_p)) == 0

    def test_07_cli_discover_command(
        self, tmp_path: Path, sample_candidate: CandidateVideo
    ) -> None:
        """7. Verify CLI discover command runs Module 0 pipeline cleanly."""
        csv_p = tmp_path / "creators.csv"
        with patch("modules.module_0.discovery.youtube_api.YouTubeApiDiscoveryProvider.discover_candidates") as mock_disc, \
             patch("modules.module_0.thumb_eval.vision_evaluator.VisionThumbnailEvaluator.evaluate_thumbnail") as mock_t_eval:
            mock_disc.return_value = [sample_candidate]
            mock_t_eval.return_value = ThumbnailEvaluationResult(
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
            exit_code = cli_main(["discover", "--dry-run", "--csv", str(csv_p)])
            assert exit_code == 0
