"""
test_module0_filtering_dedup.py
================================

Focused Pytest unit test suite for Module 0 Filtering and Deduplication Engines.

Coverage:
1. CandidateFilterEngine metric evaluation (subscribers, views, video age, missing metadata).
2. Identifier normalization rules (normalize_youtube_video_id, normalize_email, normalize_channel_id).
3. CandidateDeduplicationEngine 3-tier checking (Tier 1 CSV, Tier 2 Prospect Store, Tier 3 Rejection Store).
4. ProspectStoreManager persistence resilience (missing file, empty file, corrupted JSON recovery, atomic write).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.csv_reader import Creator, add_creator
from modules.models import CandidateVideo, ProspectRecord
from modules.module_0.dedup import (
    CandidateDeduplicationEngine,
    ProspectStoreManager,
    normalize_channel_id,
    normalize_email,
    normalize_youtube_video_id,
)
from modules.module_0.filtering import CandidateFilterEngine, FilterResult


class TestCandidateFilterEngine:
    """Unit tests for CandidateFilterEngine."""

    @pytest.fixture
    def filter_engine(self) -> CandidateFilterEngine:
        return CandidateFilterEngine(
            min_subscribers=5000,
            max_subscribers=500000,
            min_views=1000,
            max_video_age_days=90,
        )

    @pytest.fixture
    def sample_candidate(self) -> CandidateVideo:
        now_iso = datetime.now(timezone.utc).isoformat()
        return CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Bill Shock",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthi",
            published_at=now_iso,
            thumbnail_url="https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
            view_count=15000,
            subscriber_count=50000,
        )

    def test_01_filter_valid_candidate_passes(
        self, filter_engine: CandidateFilterEngine, sample_candidate: CandidateVideo
    ) -> None:
        """1. Verify valid candidate passes filter engine."""
        res = filter_engine.evaluate_candidate(sample_candidate)
        assert res.passed is True
        assert res.rejection_reason is None

    def test_02_filter_below_min_subscribers(
        self, filter_engine: CandidateFilterEngine, sample_candidate: CandidateVideo
    ) -> None:
        """2. Verify candidate below minimum subscribers is rejected."""
        cand = sample_candidate.model_copy(update={"subscriber_count": 1000})
        res = filter_engine.evaluate_candidate(cand)
        assert res.passed is False
        assert "SUBSCRIBER_COUNT_BELOW_MINIMUM" in res.rejection_reason

    def test_03_filter_above_max_subscribers(
        self, filter_engine: CandidateFilterEngine, sample_candidate: CandidateVideo
    ) -> None:
        """3. Verify candidate above maximum subscribers is rejected."""
        cand = sample_candidate.model_copy(update={"subscriber_count": 1000000})
        res = filter_engine.evaluate_candidate(cand)
        assert res.passed is False
        assert "SUBSCRIBER_COUNT_ABOVE_MAXIMUM" in res.rejection_reason

    def test_04_filter_below_min_views(
        self, filter_engine: CandidateFilterEngine, sample_candidate: CandidateVideo
    ) -> None:
        """4. Verify candidate below minimum view count is rejected."""
        cand = sample_candidate.model_copy(update={"view_count": 250})
        res = filter_engine.evaluate_candidate(cand)
        assert res.passed is False
        assert "VIEW_COUNT_BELOW_MINIMUM" in res.rejection_reason

    def test_05_filter_video_age_exceeds_maximum(
        self, filter_engine: CandidateFilterEngine, sample_candidate: CandidateVideo
    ) -> None:
        """5. Verify candidate older than max_video_age_days is rejected."""
        old_date = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
        cand = sample_candidate.model_copy(update={"published_at": old_date})
        res = filter_engine.evaluate_candidate(cand)
        assert res.passed is False
        assert "VIDEO_AGE_EXCEEDS_MAXIMUM" in res.rejection_reason

    def test_06_filter_missing_thumbnail_url(
        self, filter_engine: CandidateFilterEngine, sample_candidate: CandidateVideo
    ) -> None:
        """6. Verify candidate with blank thumbnail URL is rejected."""
        cand = sample_candidate.model_copy(update={"thumbnail_url": "   "})
        res = filter_engine.evaluate_candidate(cand)
        assert res.passed is False
        assert res.rejection_reason == "MISSING_THUMBNAIL_URL"

    def test_07_batch_filter_candidates(
        self, filter_engine: CandidateFilterEngine, sample_candidate: CandidateVideo
    ) -> None:
        """7. Verify batch filtering returns passed list and all filter results."""
        invalid_cand = sample_candidate.model_copy(update={"video_id": "I-bnBd5lCew", "view_count": 50})
        passed, results = filter_engine.filter_candidates([sample_candidate, invalid_cand])
        assert len(passed) == 1
        assert passed[0].video_id == "eWzsmjA1vOo"
        assert len(results) == 2


class TestIdentifierNormalization:
    """Unit tests for identifier normalization utilities."""

    def test_08_normalize_youtube_video_id_variants(self) -> None:
        """8. Verify normalize_youtube_video_id extracts canonical 11-char ID across URL variants."""
        expected = "eWzsmjA1vOo"
        assert normalize_youtube_video_id("eWzsmjA1vOo") == expected
        assert normalize_youtube_video_id("https://www.youtube.com/watch?v=eWzsmjA1vOo") == expected
        assert normalize_youtube_video_id("https://youtu.be/eWzsmjA1vOo") == expected
        assert normalize_youtube_video_id("https://www.youtube.com/watch?v=eWzsmjA1vOo&feature=share") == expected

    def test_09_normalize_email_and_channel_id(self) -> None:
        """9. Verify normalize_email and normalize_channel_id handling."""
        assert normalize_email("  Afsar@AITHUMBNAILSTUDIO.IN ") == "afsar@aithumbnailstudio.in"
        assert normalize_channel_id("  UCX6OQ3DkcsbYNE6H8uQQuVA  ") == "UCX6OQ3DkcsbYNE6H8uQQuVA"


class TestCandidateDeduplicationEngine:
    """Unit tests for CandidateDeduplicationEngine 3-tier deduplication."""

    @pytest.fixture
    def setup_store_paths(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        csv_path = tmp_path / "creators.csv"
        prospects_path = tmp_path / "prospects.json"
        rejected_path = tmp_path / "rejected_prospects.json"
        return csv_path, prospects_path, rejected_path

    @pytest.fixture
    def sample_candidate(self) -> CandidateVideo:
        return CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Bill Shock",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthi",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/thumb.jpg",
        )

    def test_10_clean_candidate_not_duplicate(
        self, setup_store_paths: tuple[Path, Path, Path], sample_candidate: CandidateVideo
    ) -> None:
        """10. Verify clean candidate returns is_duplicate=False."""
        csv_p, prosp_p, rej_p = setup_store_paths
        dedup = CandidateDeduplicationEngine(csv_path=csv_p, prospects_db_path=prosp_p, rejected_db_path=rej_p)
        res = dedup.is_duplicate(sample_candidate, candidate_email="newcreator@gmail.com")
        assert res.is_duplicate is False
        assert res.tier is None

    def test_11_tier1_duplicate_video_url_in_csv(
        self, setup_store_paths: tuple[Path, Path, Path], sample_candidate: CandidateVideo
    ) -> None:
        """11. Verify Tier 1 deduplication catches duplicate video_url/video_id in creators.csv."""
        csv_p, prosp_p, rej_p = setup_store_paths
        add_creator(csv_p, Creator(email="spurthiravi9199@gmail.com", video_url=sample_candidate.video_url))

        dedup = CandidateDeduplicationEngine(csv_path=csv_p, prospects_db_path=prosp_p, rejected_db_path=rej_p)
        res = dedup.is_duplicate(sample_candidate)
        assert res.is_duplicate is True
        assert res.tier == "TIER1_CREATORS_CSV"
        assert "video_id" in res.reason

    def test_12_tier1_duplicate_email_in_csv(
        self, setup_store_paths: tuple[Path, Path, Path], sample_candidate: CandidateVideo
    ) -> None:
        """12. Verify Tier 1 deduplication catches duplicate email in creators.csv."""
        csv_p, prosp_p, rej_p = setup_store_paths
        add_creator(csv_p, Creator(email="spurthiravi9199@gmail.com", video_url="https://www.youtube.com/watch?v=OTHER123456"))

        dedup = CandidateDeduplicationEngine(csv_path=csv_p, prospects_db_path=prosp_p, rejected_db_path=rej_p)
        res = dedup.is_duplicate(sample_candidate, candidate_email="SPURTHIRAVI9199@GMAIL.COM")
        assert res.is_duplicate is True
        assert res.tier == "TIER1_CREATORS_CSV"
        assert "email" in res.reason

    def test_13_tier2_duplicate_prospect_history(
        self, setup_store_paths: tuple[Path, Path, Path], sample_candidate: CandidateVideo
    ) -> None:
        """13. Verify Tier 2 deduplication catches duplicate in prospects.json."""
        csv_p, prosp_p, rej_p = setup_store_paths
        dedup = CandidateDeduplicationEngine(csv_path=csv_p, prospects_db_path=prosp_p, rejected_db_path=rej_p)

        prospect = ProspectRecord(
            candidate=sample_candidate,
            opportunity_score=80.0,
            qualification_status="QUALIFIED",
            discovered_at="2026-08-01T00:00:00Z",
        )
        assert dedup.record_prospect(prospect) is True

        res = dedup.is_duplicate(sample_candidate)
        assert res.is_duplicate is True
        assert res.tier == "TIER2_PROSPECT_HISTORY"

    def test_14_tier3_duplicate_rejection_history(
        self, setup_store_paths: tuple[Path, Path, Path], sample_candidate: CandidateVideo
    ) -> None:
        """14. Verify Tier 3 deduplication catches duplicate in rejected_prospects.json."""
        csv_p, prosp_p, rej_p = setup_store_paths
        dedup = CandidateDeduplicationEngine(csv_path=csv_p, prospects_db_path=prosp_p, rejected_db_path=rej_p)

        assert dedup.record_rejection(sample_candidate, rejection_reason="WEAK_REDESIGN_POTENTIAL") is True

        res = dedup.is_duplicate(sample_candidate)
        assert res.is_duplicate is True
        assert res.tier == "TIER3_REJECTION_HISTORY"


class TestProspectStoreManager:
    """Unit tests for ProspectStoreManager resilience and atomic operations."""

    def test_15_load_records_missing_and_empty_file(self, tmp_path: Path) -> None:
        """15. Verify loading missing or empty file returns [] safely."""
        missing_file = tmp_path / "non_existent.json"
        assert ProspectStoreManager.load_records(missing_file) == []

        empty_file = tmp_path / "empty.json"
        empty_file.write_text("", encoding="utf-8")
        assert ProspectStoreManager.load_records(empty_file) == []

    def test_16_load_records_corrupted_json_recovery(self, tmp_path: Path) -> None:
        """16. Verify corrupted JSON file is backed up and returns [] without crashing."""
        corrupted_file = tmp_path / "bad.json"
        corrupted_file.write_text("{this is corrupted json", encoding="utf-8")

        records = ProspectStoreManager.load_records(corrupted_file)
        assert records == []

        backups = list(tmp_path.glob("bad.corrupted_*.json"))
        assert len(backups) == 1

    def test_17_atomic_append_and_save(self, tmp_path: Path) -> None:
        """17. Verify atomic append and save operations."""
        store_file = tmp_path / "prospects.json"
        rec1 = {"video_id": "eWzsmjA1vOo", "score": 80.0}
        rec2 = {"video_id": "I-bnBd5lCew", "score": 85.0}

        assert ProspectStoreManager.append_record(store_file, rec1) is True
        assert ProspectStoreManager.append_record(store_file, rec2) is True

        loaded = ProspectStoreManager.load_records(store_file)
        assert len(loaded) == 2
        assert loaded[0]["video_id"] == "eWzsmjA1vOo"
        assert loaded[1]["video_id"] == "I-bnBd5lCew"
