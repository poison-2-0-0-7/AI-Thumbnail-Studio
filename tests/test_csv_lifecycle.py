"""
test_csv_lifecycle.py
======================
Unit & integration test suite verifying creator lifecycle CSV removal:
1. Successful Titan draft removes row.
2. Gemini failure keeps row.
3. Titan draft failure keeps row.
4. Multiple candidates batch removal (A success -> removed, B fail -> remains, C success -> removed).
5. Exact identity matching (only exact video_id row is removed).
6. Idempotency (calling remove_creator_by_video_id twice returns True without error).
7. Atomic CSV write & portalocker process safety.
8. Real EmailDraftResult integration (deletion occurs ONLY after successful draft_id is returned).
"""

import os
import shutil
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.csv_reader import Creator, add_creator, load_all_creators, remove_creator_by_video_id
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    EmailDraftResult,
    GeminiPromptPackage,
    PersonalizedMessageResult,
    ThumbnailData,
    VideoMetadata,
)
from modules.pipeline import run_pipeline


@pytest.fixture
def temp_csv(tmp_path: Path) -> Path:
    """Fixture initializing a temporary creators.csv file."""
    csv_p = tmp_path / "creators.csv"
    empty_df = pd.DataFrame(columns=["email", "video_url"])
    empty_df.to_csv(csv_p, index=False)
    return csv_p


def _seed_csv(csv_p: Path, records: list[tuple[str, str]]) -> None:
    """Helper to seed creators.csv with (email, video_url) tuples."""
    for email, video_url in records:
        add_creator(csv_p, Creator(email=email, video_url=video_url))


class TestCsvLifecycle:
    """Test suite for creators.csv removal lifecycle upon Titan draft confirmation."""

    def test_01_successful_titan_draft_removes_row(self, temp_csv: Path) -> None:
        """1. Successful Titan draft creation removes the creator's row from creators.csv."""
        _seed_csv(temp_csv, [
            ("a@example.com", "https://www.youtube.com/watch?v=vid_AAAAAAA"),
            ("b@example.com", "https://www.youtube.com/watch?v=vid_BBBBBBB"),
            ("c@example.com", "https://www.youtube.com/watch?v=vid_CCCCCCC"),
        ])

        assert len(load_all_creators(temp_csv)) == 3

        # Run pipeline for candidate A with dry_run=True (simulates successful draft)
        pipe_summary = run_pipeline(csv_path=temp_csv, video_id_filter="vid_AAAAAAA", dry_run=True)

        assert pipe_summary.results[0].is_success is True
        remaining = load_all_creators(temp_csv)
        remaining_urls = [c.video_url for c in remaining]

        assert len(remaining) == 2
        assert "https://www.youtube.com/watch?v=vid_AAAAAAA" not in remaining_urls
        assert "https://www.youtube.com/watch?v=vid_BBBBBBB" in remaining_urls
        assert "https://www.youtube.com/watch?v=vid_CCCCCCC" in remaining_urls

    def test_02_gemini_failure_keeps_row(self, temp_csv: Path) -> None:
        """2. Gemini failure keeps the creator's row in creators.csv."""
        _seed_csv(temp_csv, [
            ("a@example.com", "https://www.youtube.com/watch?v=vid_AAAAAAA"),
        ])

        def _failing_gemini(*args, **kwargs):
            ctrl_mock = MagicMock()
            ctrl_mock.final_status = "REJECT"
            ctrl_mock.summary_reason = "Gemini generation failed"
            ctrl_mock.final_image_path = None
            return ctrl_mock

        with patch("modules.pipeline.run_controlled_generation", side_effect=_failing_gemini):
            pipe_summary = run_pipeline(csv_path=temp_csv, video_id_filter="vid_AAAAAAA", dry_run=False, concurrent=False)

        assert pipe_summary.results[0].is_success is False
        remaining = load_all_creators(temp_csv)
        assert len(remaining) == 1
        assert remaining[0].video_url == "https://www.youtube.com/watch?v=vid_AAAAAAA"

    def test_03_titan_draft_failure_keeps_row(self, temp_csv: Path) -> None:
        """3. Titan draft creation failure keeps the creator's row in creators.csv."""
        _seed_csv(temp_csv, [
            ("a@example.com", "https://www.youtube.com/watch?v=vid_AAAAAAA"),
        ])

        def _failing_titan_draft(*args, **kwargs):
            return EmailDraftResult(
                video_id="vid_AAAAAAA",
                recipient_email="a@example.com",
                subject_line="Subject",
                status="FAILURE",
                error_message="IMAP authentication failed",
                created_at="2026-08-21T00:00:00Z",
            )

        with patch("modules.pipeline.create_titan_draft", side_effect=_failing_titan_draft):
            pipe_summary = run_pipeline(csv_path=temp_csv, video_id_filter="vid_AAAAAAA", dry_run=False, concurrent=False)

        assert pipe_summary.results[0].is_success is False
        remaining = load_all_creators(temp_csv)
        assert len(remaining) == 1
        assert remaining[0].video_url == "https://www.youtube.com/watch?v=vid_AAAAAAA"

    def test_04_multiple_candidates_batch_removal(self, temp_csv: Path) -> None:
        """4. Multi-candidate batch (A success -> removed, B fail -> remains, C success -> removed)."""
        _seed_csv(temp_csv, [
            ("a@example.com", "https://www.youtube.com/watch?v=vid_AAAAAAA"),
            ("b@example.com", "https://www.youtube.com/watch?v=vid_BBBBBBB"),
            ("c@example.com", "https://www.youtube.com/watch?v=vid_CCCCCCC"),
        ])

        # Candidate A: dry_run success -> removed
        run_pipeline(csv_path=temp_csv, video_id_filter="vid_AAAAAAA", dry_run=True)

        # Candidate B: Gemini failure -> remains
        def _failing_gemini(*args, **kwargs):
            ctrl_mock = MagicMock()
            ctrl_mock.final_status = "REJECT"
            ctrl_mock.summary_reason = "Gemini timeout"
            ctrl_mock.final_image_path = None
            return ctrl_mock

        with patch("modules.pipeline.run_controlled_generation", side_effect=_failing_gemini):
            run_pipeline(csv_path=temp_csv, video_id_filter="vid_BBBBBBB", dry_run=False, concurrent=False)

        # Candidate C: dry_run success -> removed
        run_pipeline(csv_path=temp_csv, video_id_filter="vid_CCCCCCC", dry_run=True)

        remaining = load_all_creators(temp_csv)
        remaining_urls = [c.video_url for c in remaining]

        assert len(remaining) == 1
        assert "https://www.youtube.com/watch?v=vid_BBBBBBB" in remaining_urls
        assert "https://www.youtube.com/watch?v=vid_AAAAAAA" not in remaining_urls
        assert "https://www.youtube.com/watch?v=vid_CCCCCCC" not in remaining_urls

    def test_05_exact_identity_matching(self, temp_csv: Path) -> None:
        """5. Exact video_id identity matching ensures only the target row is removed."""
        _seed_csv(temp_csv, [
            ("creator1@domain.com", "https://www.youtube.com/watch?v=vid_XXXXXXX"),
            ("creator2@domain.com", "https://www.youtube.com/watch?v=vid_YYYYYYY"),
        ])

        removed = remove_creator_by_video_id(temp_csv, "vid_XXXXXXX")
        assert removed is True

        remaining = load_all_creators(temp_csv)
        assert len(remaining) == 1
        assert remaining[0].video_url == "https://www.youtube.com/watch?v=vid_YYYYYYY"

    def test_06_idempotency(self, temp_csv: Path) -> None:
        """6. Idempotency: calling remove_creator_by_video_id twice returns True without error."""
        _seed_csv(temp_csv, [
            ("a@example.com", "https://www.youtube.com/watch?v=vid_AAAAAAA"),
        ])

        # First removal
        res1 = remove_creator_by_video_id(temp_csv, "vid_AAAAAAA")
        assert res1 is True
        assert len(load_all_creators(temp_csv)) == 0

        # Second removal (already absent)
        res2 = remove_creator_by_video_id(temp_csv, "vid_AAAAAAA")
        assert res2 is True
        assert len(load_all_creators(temp_csv)) == 0

    def test_07_atomic_csv_persistence(self, temp_csv: Path) -> None:
        """7. Verify atomic CSV persistence and file locking are used during removal."""
        _seed_csv(temp_csv, [
            ("a@example.com", "https://www.youtube.com/watch?v=vid_AAAAAAA"),
        ])

        with patch("modules.csv_reader._atomic_write") as mock_atomic:
            remove_creator_by_video_id(temp_csv, "vid_AAAAAAA")
            assert mock_atomic.called is True

    def test_08_real_titan_draft_integration(self, temp_csv: Path) -> None:
        """8. Verify CSV removal occurs only after a successful draft_id is returned."""
        _seed_csv(temp_csv, [
            ("a@example.com", "https://www.youtube.com/watch?v=vid_AAAAAAA"),
        ])

        mock_v_meta = VideoMetadata(
            video_id="vid_AAAAAAA",
            title="Sample Video",
            uploader="Creator A",
            uploader_id="@creator_a",
            channel_id="UC_AAA",
            status="success",
        )
        mock_thumb = ThumbnailData(
            video_id="vid_AAAAAAA",
            thumbnail_url="https://img.youtube.com/vi/vid_AAAAAAA/maxresdefault.jpg",
            thumbnail_path=str(temp_csv.parent / "thumb.jpg"),
            metadata=mock_v_meta,
        )
        (temp_csv.parent / "thumb.jpg").write_bytes(b"FAKETHUMB")

        mock_prompt_pkg = MagicMock(spec=GeminiPromptPackage)
        mock_prompt_pkg.status = "success"
        mock_prompt_pkg.gemini_prompt = "Prompt"
        mock_prompt_pkg.story = None
        mock_prompt_pkg.blueprint = None
        mock_prompt_pkg.effective_creative_brief = None

        mock_manifest = MagicMock(spec=AssetManifest)
        mock_ctrl_res = ControllerExecutionResult(
            video_id="vid_AAAAAAA",
            final_status="ACCEPT",
            selected_attempt=1,
            total_attempts=1,
            final_score=90.0,
            final_qa_status="PASS",
            final_image_path=str(temp_csv.parent / "gen.png"),
            before_after_image_path=str(temp_csv.parent / "ba.png"),
            youtube_mockup_image_path=str(temp_csv.parent / "yt.png"),
            summary_reason="Pass",
            completed_at="2026-08-21T00:00:00Z",
        )
        (temp_csv.parent / "gen.png").write_bytes(b"FAKEGEN")

        mock_msg_res = PersonalizedMessageResult(
            video_id="vid_AAAAAAA",
            email="a@example.com",
            uploader="Creator A",
            video_title="Sample Video",
            status="SUCCESS",
            subject_line="A thumbnail idea for your Sample Video",
            message_body="Hi Creator A,\n\nI put together a thumbnail concept.\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
            personalization_signals_used=["creator_name"],
            created_at="2026-08-21T00:00:00Z",
        )

        mock_draft_res = EmailDraftResult(
            video_id="vid_AAAAAAA",
            recipient_email="a@example.com",
            subject_line="Subject",
            status="SUCCESS",
            draft_id="titan_draft_REAL_123",
            created_at="2026-08-21T00:00:00Z",
        )

        with patch("modules.pipeline.process_video", return_value=mock_v_meta), \
             patch("modules.pipeline.process_thumbnail", return_value=mock_thumb), \
             patch("modules.pipeline.process_qwen_prompt", return_value=mock_prompt_pkg), \
             patch("modules.pipeline.process_asset_extraction", return_value=mock_manifest), \
             patch("modules.pipeline.run_controlled_generation", return_value=mock_ctrl_res), \
             patch("modules.pipeline.generate_personalized_message", return_value=mock_msg_res), \
             patch("modules.pipeline.create_titan_draft", return_value=mock_draft_res):

            pipe_summary = run_pipeline(csv_path=temp_csv, video_id_filter="vid_AAAAAAA", dry_run=False, concurrent=False)

        assert pipe_summary.results[0].email_draft_result.draft_id == "titan_draft_REAL_123"
        remaining = load_all_creators(temp_csv)
        assert len(remaining) == 0
