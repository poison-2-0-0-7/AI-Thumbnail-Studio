"""
test_module0_models_config.py
==============================

Focused Pytest unit test suite for Module 0 Pydantic v2 data models and configuration settings.

Coverage:
1. CandidateVideo model validation, bounds, and serialization.
2. ThumbnailWeaknessAnalysis model validation, score bounds, reasoning validation, and serialization.
3. CreatorContact model validation, source enum literals, confidence score bounds, and serialization.
4. ProspectRecord model validation, nested model inclusion, qualification status literals, and serialization.
5. Module 0 configuration defaults and environment variable overrides in modules.config.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest
from pydantic import ValidationError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules import config
from modules.models import (
    CandidateVideo,
    CreatorContact,
    ProspectRecord,
    ThumbnailWeaknessAnalysis,
)


class TestModule0Models:
    """Unit tests for Module 0 Pydantic v2 data models."""

    def test_01_candidate_video_valid(self) -> None:
        """1. Verify valid CandidateVideo construction and field retrieval."""
        cand = CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Shopping Bill Shock in Nepal",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthivlogs",
            published_at="2026-08-01T12:00:00Z",
            thumbnail_url="https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
            view_count=15000,
            subscriber_count=50000,
        )
        assert cand.video_id == "eWzsmjA1vOo"
        assert cand.view_count == 15000
        assert cand.like_count is None
        assert cand.subscriber_count == 50000

    def test_02_candidate_video_empty_field_validation(self) -> None:
        """2. Verify CandidateVideo rejects empty required strings."""
        with pytest.raises(ValidationError):
            CandidateVideo(
                video_id="",
                video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
                title="Title",
                channel_id="UC123",
                channel_name="Channel",
                channel_url="https://www.youtube.com/@ch",
                published_at="2026-08-01T00:00:00Z",
                thumbnail_url="https://img.youtube.com/thumb.jpg",
            )

    def test_03_candidate_video_serialization(self) -> None:
        """3. Verify CandidateVideo JSON serialization and deserialization."""
        cand = CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Grocery Shopping Bill Shock",
            channel_id="UC123",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthi",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/thumb.jpg",
        )
        data = cand.model_dump()
        assert data["video_id"] == "eWzsmjA1vOo"
        json_str = cand.model_dump_json()
        reconstructed = CandidateVideo.model_validate_json(json_str)
        assert reconstructed == cand

    def test_04_thumbnail_weakness_analysis_valid(self) -> None:
        """4. Verify valid ThumbnailWeaknessAnalysis construction."""
        analysis = ThumbnailWeaknessAnalysis(
            composition_score=3.5,
            subject_clarity_score=4.0,
            face_expression_score=2.0,
            background_clutter_score=3.0,
            text_legibility_score=2.5,
            contrast_score=4.0,
            identified_weaknesses=["cluttered_background", "illegible_mobile_text", "dull_contrast"],
            redesign_potential_score=85.0,
            estimated_ctr_lift_pct=15.5,
            pipeline_compatibility=True,
            evaluation_reasoning="Current thumbnail has small text and dull background contrast.",
        )
        assert analysis.composition_score == 3.5
        assert analysis.redesign_potential_score == 85.0
        assert len(analysis.identified_weaknesses) == 3

    def test_05_thumbnail_weakness_analysis_score_bounds(self) -> None:
        """5. Verify ThumbnailWeaknessAnalysis enforces score range bounds."""
        with pytest.raises(ValidationError):
            ThumbnailWeaknessAnalysis(
                composition_score=11.0,  # Max is 10.0
                subject_clarity_score=5.0,
                face_expression_score=5.0,
                background_clutter_score=5.0,
                text_legibility_score=5.0,
                contrast_score=5.0,
                redesign_potential_score=80.0,
                evaluation_reasoning="Reasoning",
            )

        with pytest.raises(ValidationError):
            ThumbnailWeaknessAnalysis(
                composition_score=5.0,
                subject_clarity_score=5.0,
                face_expression_score=5.0,
                background_clutter_score=5.0,
                text_legibility_score=5.0,
                contrast_score=5.0,
                redesign_potential_score=105.0,  # Max is 100.0
                evaluation_reasoning="Reasoning",
            )

    def test_06_creator_contact_valid(self) -> None:
        """6. Verify valid CreatorContact construction across sources."""
        contact = CreatorContact(
            email="business@creator.com",
            source="channel_about",
            confidence_score=0.95,
            raw_snippet="For business inquiries: business@creator.com",
        )
        assert contact.email == "business@creator.com"
        assert contact.source == "channel_about"
        assert contact.confidence_score == 0.95

    def test_07_creator_contact_confidence_bounds(self) -> None:
        """7. Verify CreatorContact confidence score bounds (0.0 to 1.0)."""
        with pytest.raises(ValidationError):
            CreatorContact(email="a@b.com", confidence_score=1.5)

        with pytest.raises(ValidationError):
            CreatorContact(email="a@b.com", confidence_score=-0.1)

    def test_08_prospect_record_valid(self) -> None:
        """8. Verify ProspectRecord construction with nested candidate, analysis, contact."""
        cand = CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Title",
            channel_id="UC123",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthi",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/thumb.jpg",
        )
        analysis = ThumbnailWeaknessAnalysis(
            composition_score=4.0,
            subject_clarity_score=4.0,
            face_expression_score=4.0,
            background_clutter_score=4.0,
            text_legibility_score=4.0,
            contrast_score=4.0,
            redesign_potential_score=80.0,
            evaluation_reasoning="Strong redesign candidate",
        )
        contact = CreatorContact(
            email="spurthiravi9199@gmail.com",
            source="channel_about",
            confidence_score=1.0,
        )
        prospect = ProspectRecord(
            candidate=cand,
            thumbnail_analysis=analysis,
            contact=contact,
            opportunity_score=82.5,
            qualification_status="QUALIFIED",
            discovered_at="2026-08-18T22:30:00Z",
        )
        assert prospect.qualification_status == "QUALIFIED"
        assert prospect.candidate.video_id == "eWzsmjA1vOo"
        assert prospect.contact.email == "spurthiravi9199@gmail.com"

    def test_09_prospect_record_serialization(self) -> None:
        """9. Verify ProspectRecord nested JSON serialization and deserialization."""
        cand = CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Title",
            channel_id="UC123",
            channel_name="Spurthi Vlogs",
            channel_url="https://www.youtube.com/@spurthi",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/thumb.jpg",
        )
        prospect = ProspectRecord(
            candidate=cand,
            opportunity_score=75.0,
            qualification_status="QUALIFIED",
            discovered_at="2026-08-18T22:30:00Z",
        )
        json_str = prospect.model_dump_json()
        reconstructed = ProspectRecord.model_validate_json(json_str)
        assert reconstructed == prospect


class TestModule0Config:
    """Unit tests for Module 0 configuration settings in modules.config."""

    def test_10_config_defaults(self) -> None:
        """10. Verify default values of Module 0 configuration settings."""
        assert config.MODULE0_MIN_SUBSCRIBERS == 5000
        assert config.MODULE0_MAX_SUBSCRIBERS == 500000
        assert config.MODULE0_MIN_VIEWS == 1000
        assert config.MODULE0_MAX_VIDEO_AGE_DAYS == 21
        assert config.MODULE0_MIN_REDESIGN_OPPORTUNITY_SCORE == 80.0
        assert config.MODULE0_MAX_CURRENT_THUMBNAIL_QUALITY_SCORE == 55.0
        assert config.MODULE0_MIN_EMAIL_CONFIDENCE == 0.7
        assert config.MODULE0_MIN_OPPORTUNITY_SCORE == 70.0
        assert config.MODULE0_MAX_CANDIDATES_PER_RUN == 50
        assert config.MODULE0_DISCOVERY_MAX_RETRIES == 3
        assert config.MODULE0_REQUEST_TIMEOUT_SECONDS == 15.0

    def test_11_config_paths(self) -> None:
        """11. Verify default paths for Module 0 database and QA directory."""
        assert config.MODULE0_PROSPECTS_DB_PATH == config.PROJECT_ROOT / "data" / "prospects.json"
        assert config.MODULE0_REJECTED_DB_PATH == config.PROJECT_ROOT / "data" / "rejected_prospects.json"
        assert config.MODULE0_QA_DIR == config.PROJECT_ROOT / "data" / "prospect_qa"
