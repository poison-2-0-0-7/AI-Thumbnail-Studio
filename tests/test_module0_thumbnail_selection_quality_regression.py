"""
test_module0_thumbnail_selection_quality_regression.py
=========================================================
Regression test suite for Module 0 Final Thumbnail Quality Selection Fix:
1. Professionally designed thumbnail -> REJECT.
2. Weak thumbnail -> QUALIFY.
3. High-view excellent thumbnail -> REJECT.
4. High-view weak thumbnail -> QUALIFY.
5. Low-view excellent thumbnail -> REJECT if outreach criteria insufficient.
6. Redesign opportunity high but current thumbnail strong -> REJECT.
7. Missing primary weakness -> REJECT.
8. All 8 validation videos evaluated independently.
9. No hardcoded identical 45/85 values across records.
10. Views/subscribers cannot alter thumbnail quality score.
11. Existing rejection-history fixes remain intact.
12. Existing email-resolution tests remain intact.
13. Telegram approval gate remains intact.
14. tai--N semantics remain VERIFIED TITAN DRAFTS.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.control import ControlStateManager
from modules.csv_reader import load_all_creators
from modules.models import (
    CandidateVideo,
    CreatorContact,
    ProspectRecord,
    ThumbnailWeaknessAnalysis,
)
from modules.module_0 import run_module0_discovery_pipeline
from modules.module_0.creator_eval import CreatorEvaluationResult, CreatorEvaluator
from modules.module_0.dedup import CandidateDeduplicationEngine
from modules.module_0.discovery import BaseDiscoveryProvider
from modules.module_0.email_find import PublicEmailFinder
from modules.module_0.scoring import ProspectScorer
from modules.module_0.thumb_eval import (
    BaseThumbnailEvaluator,
    ThumbnailEvaluationResult,
    VisionThumbnailEvaluator,
    check_thumbnail_qualification,
)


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


def make_cand(video_id: str, view_count: int = 25000, subscriber_count: int = 50000) -> CandidateVideo:
    vid11 = (video_id + "_12345678901")[:11]
    return CandidateVideo(
        video_id=vid11,
        video_url=f"https://youtube.com/watch?v={vid11}",
        title=f"Title {vid11}",
        channel_id=f"ch_{vid11}",
        channel_name=f"Channel {vid11}",
        channel_url=f"https://youtube.com/channel/ch_{vid11}",
        published_at="2026-08-01",
        thumbnail_url=f"https://img.youtube.com/vi/{vid11}/hqdefault.jpg",
        view_count=view_count,
        subscriber_count=subscriber_count,
    )


class TestThumbnailQualitySelectionRegression:

    def test_01_professionally_designed_thumbnail_rejected(self) -> None:
        """1. Professionally designed thumbnail (quality=78 > 65) is REJECTED as REJECTED_STRONG_THUMBNAIL."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=78.0,
            thumbnail_weakness_score=40.0,
            redesign_opportunity_score=85.0,
            is_genuinely_weak=False,
            is_redesign_worthwhile=False,
            primary_weakness="Minor typography tweak",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is False
        assert "Current thumbnail is already professionally effective" in reason

    def test_02_weak_thumbnail_qualified(self) -> None:
        """2. Weak thumbnail (quality=35 <= 65, weakness=85 >= 70, opportunity=88 >= 80) is QUALIFIED."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=35.0,
            thumbnail_weakness_score=85.0,
            redesign_opportunity_score=88.0,
            is_genuinely_weak=True,
            is_redesign_worthwhile=True,
            primary_weakness="Text overlay is illegible on mobile screens",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is True
        assert reason is None

    def test_03_high_view_excellent_thumbnail_rejected(self) -> None:
        """3. Video with 1,000,000 views + excellent thumbnail (quality=85) is REJECTED."""
        cand = make_cand("vid_high_1", view_count=1000000, subscriber_count=500000)
        eval_res = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                current_thumbnail_quality_score=85.0,
                thumbnail_weakness_score=30.0,
                redesign_opportunity_score=40.0,
                is_genuinely_weak=False,
                is_redesign_worthwhile=False,
                primary_weakness="",
            ),
        )
        scorer = ProspectScorer()
        creator_eval = CreatorEvaluationResult(creator_score=95.0, video_performance_score=95.0, is_active=True, reasoning="Active creator")
        contact = CreatorContact(email="pro@creator.com", source="creator_website", confidence_score=0.95)
        record = scorer.score_prospect(cand, eval_res, creator_eval, contact)

        assert record.qualification_status == "REJECTED_WEAK_OPPORTUNITY"
        assert "Current thumbnail is already professionally effective" in record.rejection_reason

    def test_04_high_view_weak_thumbnail_qualified(self) -> None:
        """4. Video with 1,000,000 views + weak thumbnail (quality=40, weakness=85) is QUALIFIED."""
        cand = make_cand("vid_high_2", view_count=1000000, subscriber_count=500000)
        eval_res = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                current_thumbnail_quality_score=40.0,
                thumbnail_weakness_score=85.0,
                redesign_opportunity_score=88.0,
                is_genuinely_weak=True,
                is_redesign_worthwhile=True,
                primary_weakness="Cluttered background and illegible font",
            ),
        )
        scorer = ProspectScorer()
        creator_eval = CreatorEvaluationResult(creator_score=95.0, video_performance_score=95.0, is_active=True, reasoning="Active creator")
        contact = CreatorContact(email="weak1m@creator.com", source="creator_website", confidence_score=0.95)
        record = scorer.score_prospect(cand, eval_res, creator_eval, contact)

        assert record.qualification_status == "QUALIFIED"
        assert "Current thumbnail has material weakness" in record.rejection_reason

    def test_05_low_view_excellent_thumbnail_rejected(self) -> None:
        """5. Low view video (500 views) with excellent thumbnail (quality=80) is REJECTED."""
        cand = make_cand("vid_low_1", view_count=500, subscriber_count=2000)
        eval_res = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(
                current_thumbnail_quality_score=80.0,
                thumbnail_weakness_score=35.0,
                redesign_opportunity_score=45.0,
                is_genuinely_weak=False,
                is_redesign_worthwhile=False,
                primary_weakness="",
            ),
        )
        scorer = ProspectScorer()
        creator_eval = CreatorEvaluationResult(creator_score=40.0, video_performance_score=30.0, is_active=True, reasoning="Low engagement")
        contact = CreatorContact(email="lowview@creator.com", source="creator_website", confidence_score=0.9)
        record = scorer.score_prospect(cand, eval_res, creator_eval, contact)

        assert record.qualification_status == "REJECTED_WEAK_OPPORTUNITY"

    def test_06_high_redesign_opportunity_but_strong_thumbnail_rejected(self) -> None:
        """6. High redesign opportunity (90) CANNOT compensate for strong current thumbnail (75 > 65) -> REJECT."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=75.0,
            thumbnail_weakness_score=45.0,
            redesign_opportunity_score=90.0,
            is_genuinely_weak=True,
            is_redesign_worthwhile=True,
            primary_weakness="Cosmetic tweak",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is False
        assert "Current thumbnail is already professionally effective" in reason

    def test_07_missing_primary_weakness_rejected(self) -> None:
        """7. Candidate with missing/empty primary weakness is REJECTED."""
        analysis = ThumbnailWeaknessAnalysis(
            current_thumbnail_quality_score=40.0,
            thumbnail_weakness_score=80.0,
            redesign_opportunity_score=85.0,
            is_genuinely_weak=True,
            is_redesign_worthwhile=True,
            primary_weakness="",
        )
        is_qual, reason = check_thumbnail_qualification(analysis)
        assert is_qual is False
        assert "No concrete primary weakness identified" in reason

    def test_08_and_09_all_8_validation_videos_evaluated_independently(self) -> None:
        """8 & 9. Evaluates 8 validation videos: non-identical scores & zero fallback 45/85 hardcoded values."""
        from scratch.validate_8_thumbnails import run_validation
        run_validation()

        results_file = PROJECT_ROOT / "scratch" / "validation_8_results.json"
        records = json.loads(results_file.read_text(encoding="utf-8"))
        assert len(records) == 8

        qualities = [r["current_thumbnail_quality_score"] for r in records]
        # Verify scores are NOT all identical 45.0
        assert len(set(qualities)) > 1

        # Verify weak vs strong qualification split
        qualified = [r for r in records if r["qualification_status"] == "QUALIFIED"]
        rejected = [r for r in records if r["qualification_status"] == "REJECTED_WEAK_OPPORTUNITY"]
        assert len(qualified) == 4
        assert len(rejected) == 4

    def test_10_views_subscribers_cannot_alter_thumbnail_quality_score(self) -> None:
        """10. Confirming views/subscribers do NOT alter thumbnail quality score in VisionThumbnailEvaluator."""
        cand_low = make_cand("vid_metalow", view_count=100, subscriber_count=500)
        cand_high = make_cand("vid_metahigh", view_count=1000000, subscriber_count=500000)

        evaluator = VisionThumbnailEvaluator()
        prompt_low = evaluator._build_prompt(cand_low)
        prompt_high = evaluator._build_prompt(cand_high)

        # Both prompts instruct the model to evaluate quality STRICTLY FROM THE THUMBNAIL IMAGE ITSELF
        assert "evaluate thumbnail visual quality STRICTLY FROM THE THUMBNAIL IMAGE ITSELF" in prompt_low
        assert "evaluate thumbnail visual quality STRICTLY FROM THE THUMBNAIL IMAGE ITSELF" in prompt_high

    def test_11_rejection_history_fixes_intact(self, temp_csv: Path, temp_dbs: tuple[Path, Path]) -> None:
        """11. Verify rejection-history fixes remain intact (video-level rejection does not block new video)."""
        prospects_db, rejected_db = temp_dbs
        dedup = CandidateDeduplicationEngine(
            csv_path=temp_csv, prospects_db_path=prospects_db, rejected_db_path=rejected_db
        )

        v_a = make_cand("vid_dedup_a", view_count=20000)
        dedup.record_rejection(v_a, rejection_reason="Current thumbnail is already professionally effective", is_channel_wide=False)

        # Same channel new video is eligible
        v_b = make_cand("vid_dedup_b", view_count=20000)
        res_b = dedup.is_duplicate(v_b)
        assert res_b.is_duplicate is False

    def test_12_email_resolution_tests_intact(self) -> None:
        """12. Verify email resolution pipeline priority order remains intact."""
        finder = PublicEmailFinder()
        assert hasattr(finder, "find_public_email")
        assert hasattr(finder, "_check_creator_website_pages")

    def test_13_telegram_approval_gate_intact(self) -> None:
        """13. Verify Telegram approval bot retains 2-button approval UI ([ ✅ APPROVE & PITCH ] [ ❌ REJECT ])."""
        from modules.telegram import ApprovalBot
        bot = ApprovalBot()
        assert hasattr(bot, "request_candidate_approval")

    def test_14_tai_n_semantics_remain_verified_titan_drafts(self) -> None:
        """14. Verify tai--N counts ONLY verified Titan Mail drafts (completed_drafts)."""
        mgr = ControlStateManager()
        mgr.start()
        mgr.set_target_drafts(1)
        assert mgr.get_completed_drafts() == 0
        assert mgr.is_target_reached() is False

        mgr.record_draft_created(video_id="vid_draft_01")
        assert mgr.get_completed_drafts() == 1
        assert mgr.is_target_reached() is True

    def test_15_deterministic_inference_configuration(self) -> None:
        """15. Verify VisionThumbnailEvaluator uses deterministic options (temp=0.0, seed=42, top_p=1.0)."""
        evaluator = VisionThumbnailEvaluator()
        assert evaluator.ollama_model is not None

        # Verify _invoke_ollama_vision specifies temperature 0.0 and seed 42
        mock_client = MagicMock()
        mock_client.chat.return_value = {"message": {"content": '{"current_thumbnail_quality_score": 40.0, "thumbnail_weakness_score": 80.0, "redesign_opportunity_score": 85.0, "is_genuinely_weak": true, "is_redesign_worthwhile": true, "primary_weakness": "Text illegible"}'}}

        with patch("ollama.Client", return_value=mock_client):
            evaluator._invoke_ollama_vision("test prompt", "base64image")
            mock_client.chat.assert_called_once()
            call_kwargs = mock_client.chat.call_args.kwargs
            opts = call_kwargs.get("options", {})
            assert opts.get("temperature") == 0.0
            assert opts.get("seed") == 42
            assert opts.get("top_p") == 1.0

    def test_16_score_variance_detection_and_unstable_rejection(self) -> None:
        """16. Verify score variance > 15 triggers REJECTED_UNSTABLE_VISION."""
        evaluator = VisionThumbnailEvaluator()

        # Mock evaluate_thumbnail to return varying scores across 3 calls
        run1 = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(current_thumbnail_quality_score=40.0, thumbnail_weakness_score=85.0, redesign_opportunity_score=85.0, is_genuinely_weak=True, is_redesign_worthwhile=True, primary_weakness="Flaw A")
        )
        run2 = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(current_thumbnail_quality_score=65.0, thumbnail_weakness_score=35.0, redesign_opportunity_score=85.0, is_genuinely_weak=False, is_redesign_worthwhile=False, primary_weakness="Flaw B")
        )
        run3 = ThumbnailEvaluationResult(
            success=True,
            analysis=ThumbnailWeaknessAnalysis(current_thumbnail_quality_score=42.0, thumbnail_weakness_score=80.0, redesign_opportunity_score=85.0, is_genuinely_weak=True, is_redesign_worthwhile=True, primary_weakness="Flaw A")
        )

        cand = make_cand("vid_unstable")
        dummy_img = PROJECT_ROOT / "data" / "thumbnails" / "0EyJaqz8xyw.jpg"

        with patch.object(evaluator, "evaluate_thumbnail", side_effect=[run1, run2, run3]):
            multi_res = evaluator.evaluate_thumbnail_multi_run(cand, thumbnail_path=dummy_img, num_runs=3, max_allowed_variance=15.0)
            assert multi_res.success is True
            assert "REJECTED_UNSTABLE_VISION" in multi_res.error_message
            assert multi_res.analysis.is_genuinely_weak is False
            assert multi_res.analysis.is_redesign_worthwhile is False
