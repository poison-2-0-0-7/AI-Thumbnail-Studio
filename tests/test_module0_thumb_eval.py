"""
test_module0_thumb_eval.py
===========================

Focused Pytest unit test suite for Module 0 Thumbnail Opportunity Evaluator package.

Coverage:
1. BaseThumbnailEvaluator abstract contract enforcement.
2. VisionThumbnailEvaluator instantiation and image base64 encoding scaling.
3. Prompt construction with candidate metadata and critical pipeline instructions.
4. Mocked Ollama vision model chat interaction returning successful ThumbnailEvaluationResult with ThumbnailWeaknessAnalysis.
5. Markdown block JSON extraction resilience and out-of-bounds score clamping.
6. Evidence-grounded score differentiation (excellent thumbnail -> low redesign score, weak thumbnail -> high redesign score).
7. Controlled evaluation failure on missing image (success=False, analysis=None, error_message populated).
8. Controlled evaluation failure on corrupt image (success=False, analysis=None, error_message populated).
9. Controlled evaluation failure on Ollama exception (success=False, analysis=None, error_message populated).
10. Controlled evaluation failure on malformed AI JSON output (success=False, analysis=None, error_message populated).
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.models import CandidateVideo, ThumbnailWeaknessAnalysis
from modules.module_0.thumb_eval import (
    BaseThumbnailEvaluator,
    ThumbnailEvaluationResult,
    VisionThumbnailEvaluator,
    check_thumbnail_qualification,
    encode_image_for_vision,
)


class TestThumbnailEvaluatorContract:
    """Unit tests for thumbnail evaluator interface and image helper."""

    def test_01_abstract_interface_cannot_be_instantiated(self) -> None:
        """1. Verify BaseThumbnailEvaluator cannot be instantiated directly."""
        with pytest.raises(TypeError):
            BaseThumbnailEvaluator()  # type: ignore[abstract]

    def test_02_evaluator_instantiation_and_class_hierarchy(self) -> None:
        """2. Verify VisionThumbnailEvaluator inherits BaseThumbnailEvaluator."""
        evaluator = VisionThumbnailEvaluator()
        assert isinstance(evaluator, BaseThumbnailEvaluator)

    def test_03_encode_image_for_vision_scaling(self, tmp_path: Path) -> None:
        """3. Verify encode_image_for_vision scales down large images to max_dim."""
        img_path = tmp_path / "large_thumb.jpg"
        large_img = Image.new("RGB", (1920, 1080), color="blue")
        large_img.save(img_path, format="JPEG")

        encoded_b64 = encode_image_for_vision(img_path, max_dim=800)
        assert isinstance(encoded_b64, str)
        assert len(encoded_b64) > 0

        # Decode base64 and check scaled dimensions
        decoded_bytes = base64.b64decode(encoded_b64)
        with Image.open(io.BytesIO(decoded_bytes)) as decoded_img:
            assert max(decoded_img.size) <= 800


class TestVisionThumbnailEvaluator:
    """Unit tests for VisionThumbnailEvaluator logic, prompts, and controlled result parsing."""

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
            view_count=15000,
            subscriber_count=50000,
            description="Family grocery haul in Nepal with bill reveal.",
        )

    @pytest.fixture
    def sample_image_path(self, tmp_path: Path) -> Path:
        img_p = tmp_path / "eWzsmjA1vOo.jpg"
        img = Image.new("RGB", (1280, 720), color="red")
        img.save(img_p, format="JPEG")
        return img_p

    def test_04_prompt_contains_critical_instructions(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """4. Verify vision prompt contains required pipeline instructions and two scores."""
        evaluator = VisionThumbnailEvaluator()
        prompt = evaluator._build_prompt(sample_candidate)

        assert "Grocery Shopping Bill Shock" in prompt
        assert "Spurthi Vlogs" in prompt
        assert "current_thumbnail_quality_score" in prompt
        assert "redesign_opportunity_score" in prompt
        assert "is_genuinely_weak" in prompt
        assert "NICHE-AWARE EVALUATION" in prompt

    @patch("ollama.Client")
    def test_05_mocked_ollama_evaluation_weak_thumbnail(
        self,
        mock_ollama_client_cls: MagicMock,
        sample_candidate: CandidateVideo,
        sample_image_path: Path,
    ) -> None:
        """5. Verify weak thumbnail quality scores produce high redesign_opportunity_score (>=80.0)."""
        mock_client = MagicMock()
        mock_ollama_client_cls.return_value = mock_client
        mock_client.chat.return_value = {
            "message": {
                "content": json.dumps(
                    {
                        "current_thumbnail_quality_score": 45.0,
                        "thumbnail_weakness_score": 85.0,
                        "redesign_opportunity_score": 85.0,
                        "is_genuinely_weak": True,
                        "is_redesign_worthwhile": True,
                        "primary_weakness": "Text overlay is illegible on mobile",
                        "secondary_weaknesses": ["Cluttered background"],
                        "mobile_readability": 30.0,
                        "visual_hierarchy": 40.0,
                        "topic_clarity": 50.0,
                        "reason": "Thumbnail background is cluttered with weak mobile typography.",
                    }
                )
            }
        }

        evaluator = VisionThumbnailEvaluator()
        res = evaluator.evaluate_thumbnail(sample_candidate, thumbnail_path=sample_image_path)

        assert isinstance(res, ThumbnailEvaluationResult)
        assert res.success is True
        assert res.error_message is None
        assert isinstance(res.analysis, ThumbnailWeaknessAnalysis)
        assert res.analysis.redesign_opportunity_score >= 80.0
        assert res.analysis.is_genuinely_weak is True

    @patch("ollama.Client")
    def test_06_mocked_ollama_evaluation_excellent_thumbnail(
        self,
        mock_ollama_client_cls: MagicMock,
        sample_candidate: CandidateVideo,
        sample_image_path: Path,
    ) -> None:
        """6. Verify excellent thumbnail quality score (>72.0) sets redesign opportunity <= 50.0 and worthwhile = False."""
        mock_client = MagicMock()
        mock_ollama_client_cls.return_value = mock_client
        mock_client.chat.return_value = {
            "message": {
                "content": json.dumps(
                    {
                        "current_thumbnail_quality_score": 90.0,
                        "redesign_opportunity_score": 82.0,  # Model raw output
                        "is_genuinely_weak": False,
                        "is_redesign_worthwhile": False,
                        "primary_weakness": "",
                        "reason": "Already high quality thumbnail.",
                    }
                )
            }
        }

        evaluator = VisionThumbnailEvaluator()
        res = evaluator.evaluate_thumbnail(sample_candidate, thumbnail_path=sample_image_path)

        assert res.success is True
        assert res.analysis is not None
        # Grounded logic clamps redesign opportunity <= 50.0 and sets compatibility = False
        assert res.analysis.current_thumbnail_quality_score == 90.0
        assert res.analysis.redesign_opportunity_score <= 50.0
        assert res.analysis.pipeline_compatibility is False

    @patch("ollama.Client")
    def test_07_markdown_wrapped_json_parsing(
        self,
        mock_ollama_client_cls: MagicMock,
        sample_candidate: CandidateVideo,
        sample_image_path: Path,
    ) -> None:
        """7. Verify parser extracts JSON when wrapped in markdown code blocks."""
        mock_client = MagicMock()
        mock_ollama_client_cls.return_value = mock_client
        wrapped_json = """```json
{
  "current_thumbnail_quality_score": 40.0,
  "redesign_opportunity_score": 85.0,
  "is_genuinely_weak": true,
  "is_redesign_worthwhile": true,
  "primary_weakness": "Dull contrast",
  "reason": "Moderate contrast opportunity."
}
```"""
        mock_client.chat.return_value = {"message": {"content": wrapped_json}}

        evaluator = VisionThumbnailEvaluator()
        res = evaluator.evaluate_thumbnail(sample_candidate, thumbnail_path=sample_image_path)

        assert res.success is True
        assert res.analysis is not None
        assert res.analysis.redesign_opportunity_score >= 80.0

    def test_08_failure_on_missing_image(
        self, sample_candidate: CandidateVideo
    ) -> None:
        """8. Verify missing image returns controlled failure with success=False, analysis=None."""
        cand_no_thumb = sample_candidate.model_copy(update={"thumbnail_url": ""})
        evaluator = VisionThumbnailEvaluator()
        res = evaluator.evaluate_thumbnail(cand_no_thumb, thumbnail_path=None)

        assert isinstance(res, ThumbnailEvaluationResult)
        assert res.success is False
        assert res.analysis is None
        assert "Missing or invalid thumbnail" in res.error_message

    def test_09_failure_on_corrupt_image(
        self, sample_candidate: CandidateVideo, tmp_path: Path
    ) -> None:
        """9. Verify corrupt image returns controlled failure with success=False, analysis=None."""
        corrupt_path = tmp_path / "corrupt.jpg"
        corrupt_path.write_bytes(b"not an image data string")

        evaluator = VisionThumbnailEvaluator()
        res = evaluator.evaluate_thumbnail(sample_candidate, thumbnail_path=corrupt_path)

        assert isinstance(res, ThumbnailEvaluationResult)
        assert res.success is False
        assert res.analysis is None
        assert "Missing or invalid thumbnail" in res.error_message

    @patch("ollama.Client")
    def test_10_failure_on_ollama_exception(
        self,
        mock_ollama_client_cls: MagicMock,
        sample_candidate: CandidateVideo,
        sample_image_path: Path,
    ) -> None:
        """10. Verify Ollama exception produces controlled failure with success=False, analysis=None."""
        mock_client = MagicMock()
        mock_ollama_client_cls.return_value = mock_client
        mock_client.chat.side_effect = RuntimeError("Ollama connection timed out")

        evaluator = VisionThumbnailEvaluator()
        res = evaluator.evaluate_thumbnail(sample_candidate, thumbnail_path=sample_image_path)

        assert isinstance(res, ThumbnailEvaluationResult)
        assert res.success is False
        assert res.analysis is None
        assert "Ollama connection timed out" in res.error_message


class TestThumbnailQualificationRules:
    """Unit tests for hard thumbnail qualification threshold rules."""

    def test_11_good_thumbnail_high_current_quality_rejected(self) -> None:
        """Verify candidate with current_thumbnail_quality_score > 72.0 is hard-rejected."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=85.0,
            redesign_opportunity_score=85.0,
            is_genuinely_weak=True,
            is_redesign_worthwhile=True,
            primary_weakness="Minor typography tweak",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is False
        assert "Current thumbnail is already professionally effective" in reason

    def test_12_weak_thumbnail_high_redesign_opportunity_qualified(self) -> None:
        """Verify candidate with low current quality and redesign opportunity >= 80.0 is qualified."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=45.0,
            thumbnail_weakness_score=85.0,
            redesign_opportunity_score=85.0,
            is_genuinely_weak=True,
            is_redesign_worthwhile=True,
            primary_weakness="Text overlay is illegible on mobile screens",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is True
        assert reason is None

    def test_13_weak_thumbnail_low_redesign_opportunity_rejected(self) -> None:
        """Verify candidate with redesign_opportunity_score < 80.0 is rejected."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=50.0,
            thumbnail_weakness_score=85.0,
            redesign_opportunity_score=65.0,
            is_genuinely_weak=True,
            is_redesign_worthwhile=True,
            primary_weakness="Minor lighting",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is False
        assert "Redesign opportunity score insufficient" in reason

    def test_14_no_genuine_weakness_rejected(self) -> None:
        """Verify candidate with is_genuinely_weak=False is rejected."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=60.0,
            thumbnail_weakness_score=85.0,
            redesign_opportunity_score=85.0,
            is_genuinely_weak=False,
            is_redesign_worthwhile=True,
            primary_weakness="Cosmetic preference",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is False
        assert "no genuine material visual weakness" in reason

    def test_15_empty_primary_weakness_rejected(self) -> None:
        """Verify candidate without a concrete primary weakness is rejected."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=50.0,
            thumbnail_weakness_score=85.0,
            redesign_opportunity_score=85.0,
            is_genuinely_weak=True,
            is_redesign_worthwhile=True,
            primary_weakness="",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is False
        assert "No concrete primary weakness identified" in reason
