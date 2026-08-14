"""
test_pipeline.py
================

Unit tests for TAI pipeline orchestration layer (modules/pipeline.py and modules/cli.py).
All M1-M3, Qwen, and Gemini stage calls are fully mocked so no network calls, GPUs, or external services are used.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.cli import main as cli_main
from modules.csv_reader import Creator
from modules.models import (
    ControllerExecutionResult,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    ThumbnailData,
    VideoMetadata,
)
from modules.pipeline import PipelineSummary, VideoResult, run_pipeline


def make_mock_controller_result(vid: str, success: bool, out_path: Path, msg: str = "OK") -> ControllerExecutionResult:
    final_status = "ACCEPT" if success else "FAIL"
    action = "ACCEPT" if success else "STOP_FAIL"
    rec = GenerationAttemptRecord(
        attempt_number=1,
        prompt_package_path="pkg.json",
        output_image_path=str(out_path),
        qa_status="PASS" if success else "FAIL",
        qa_score=90.0 if success else 40.0,
        action_taken=action,
        decision_reason=msg,
        created_at="2026-08-14T00:00:00Z",
    )
    return ControllerExecutionResult(
        schema_version="1.0",
        video_id=vid,
        final_status=final_status,
        selected_attempt=1,
        total_attempts=1,
        final_score=90.0 if success else 40.0,
        final_qa_status="PASS" if success else "FAIL",
        final_image_path=str(out_path),
        attempts=[rec],
        summary_reason=msg,
        completed_at="2026-08-14T00:00:00Z",
    )


@pytest.fixture
def sample_creators() -> list[Creator]:
    return [
        Creator(email="lead1@example.com", video_url="https://www.youtube.com/watch?v=video_id_01"),
        Creator(email="lead2@example.com", video_url="https://www.youtube.com/watch?v=video_id_02"),
    ]


@pytest.fixture
def mock_video_metadata_1() -> VideoMetadata:
    return VideoMetadata(
        video_id="video_id_01",
        title="Sample Video 1",
        uploader="Channel 1",
        uploader_id="channel_1_id",
        channel_id="channel_1_id",
        thumbnail_url="https://img.youtube.com/vi/video_id_01/maxresdefault.jpg",
        status="success",
    )


@pytest.fixture
def mock_video_metadata_2() -> VideoMetadata:
    return VideoMetadata(
        video_id="video_id_02",
        title="Sample Video 2",
        uploader="Channel 2",
        uploader_id="channel_2_id",
        channel_id="channel_2_id",
        thumbnail_url="https://img.youtube.com/vi/video_id_02/maxresdefault.jpg",
        status="success",
    )


@pytest.fixture
def mock_thumbnail_data_1(mock_video_metadata_1: VideoMetadata) -> ThumbnailData:
    return ThumbnailData(metadata=mock_video_metadata_1, thumbnail_path="data/thumbnails/video_id_01.jpg")


@pytest.fixture
def mock_thumbnail_data_2(mock_video_metadata_2: VideoMetadata) -> ThumbnailData:
    return ThumbnailData(metadata=mock_video_metadata_2, thumbnail_path="data/thumbnails/video_id_02.jpg")


@pytest.fixture
def mock_prompt_package_1() -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id="video_id_01",
        thumbnail_path="data/thumbnails/video_id_01.jpg",
        video_title="Sample Video 1",
        model="qwen3-vl:8b-instruct",
        prompt_version="v4",
        gemini_prompt="Photorealistic YouTube thumbnail featuring primary focal subject with bold typography.",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )


@pytest.fixture
def mock_prompt_package_2() -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id="video_id_02",
        thumbnail_path="data/thumbnails/video_id_02.jpg",
        video_title="Sample Video 2",
        model="qwen3-vl:8b-instruct",
        prompt_version="v4",
        gemini_prompt="High-CTR YouTube thumbnail redesign with dominant subject and vibrant color separation.",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )


# ---------------------------------------------------------------------------
# Pipeline Orchestration Tests
# ---------------------------------------------------------------------------


def test_run_pipeline_success_all_stages(
    sample_creators: list[Creator],
    mock_video_metadata_1: VideoMetadata,
    mock_video_metadata_2: VideoMetadata,
    mock_thumbnail_data_1: ThumbnailData,
    mock_thumbnail_data_2: ThumbnailData,
    mock_prompt_package_1: GeminiPromptPackage,
    mock_prompt_package_2: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify clean full-batch execution across M1 -> M2 -> M3 -> Qwen -> Gemini."""
    gen_p1 = tmp_path / "gen1.png"
    gen_p2 = tmp_path / "gen2.png"
    res1 = make_mock_controller_result("video_id_01", True, gen_p1)
    res2 = make_mock_controller_result("video_id_02", True, gen_p2)

    with patch("modules.pipeline.load_all_creators", return_value=sample_creators), \
         patch("modules.pipeline.process_video", side_effect=[mock_video_metadata_1, mock_video_metadata_2]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[mock_thumbnail_data_1, mock_thumbnail_data_2]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[mock_prompt_package_1, mock_prompt_package_2]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[res1, res2]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.successful_creators == 2
        assert summary.failed_creators == 0
        assert len(summary.results) == 2

        r1, r2 = summary.results
        assert r1.is_success is True
        assert r1.m1_status is True
        assert r1.m2_status is True
        assert r1.m3_status is True
        assert r1.qwen_status is True
        assert r1.gemini_status is True
        assert r1.video_id == "video_id_01"

        assert r2.is_success is True
        assert r2.gemini_status is True
        assert r2.video_id == "video_id_02"


def test_run_pipeline_gemini_failure_isolation(
    sample_creators: list[Creator],
    mock_video_metadata_1: VideoMetadata,
    mock_video_metadata_2: VideoMetadata,
    mock_thumbnail_data_1: ThumbnailData,
    mock_thumbnail_data_2: ThumbnailData,
    mock_prompt_package_1: GeminiPromptPackage,
    mock_prompt_package_2: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify failure in Gemini stage for video 1 does not stop video 2."""
    gen_p1 = tmp_path / "gen1.png"
    gen_p2 = tmp_path / "gen2.png"
    res1 = make_mock_controller_result("video_id_01", False, gen_p1, msg="Generation timed out")
    res2 = make_mock_controller_result("video_id_02", True, gen_p2)

    with patch("modules.pipeline.load_all_creators", return_value=sample_creators), \
         patch("modules.pipeline.process_video", side_effect=[mock_video_metadata_1, mock_video_metadata_2]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[mock_thumbnail_data_1, mock_thumbnail_data_2]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[mock_prompt_package_1, mock_prompt_package_2]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[res1, res2]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.successful_creators == 1
        assert summary.failed_creators == 1

        r1, r2 = summary.results
        assert r1.is_success is False
        assert r1.failed_stage == "Gemini"
        assert "Generation timed out" in r1.error_message

        assert r2.is_success is True
        assert r2.gemini_status is True


def test_run_pipeline_m2_failure_isolation(
    sample_creators: list[Creator],
    mock_video_metadata_2: VideoMetadata,
    mock_thumbnail_data_2: ThumbnailData,
    mock_prompt_package_2: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify failure in M2 for video 1 does not stop video 2."""
    error_meta = VideoMetadata(
        video_id="video_id_01",
        title="",
        uploader="",
        uploader_id="",
        channel_id="",
        status="error",
        error_message="Video is private or removed",
    )
    gen_p2 = tmp_path / "gen2.png"
    res2 = make_mock_controller_result("video_id_02", True, gen_p2)

    with patch("modules.pipeline.load_all_creators", return_value=sample_creators), \
         patch("modules.pipeline.process_video", side_effect=[error_meta, mock_video_metadata_2]), \
         patch("modules.pipeline.process_thumbnail", return_value=mock_thumbnail_data_2), \
         patch("modules.pipeline.process_qwen_prompt", return_value=mock_prompt_package_2), \
         patch("modules.pipeline.run_controlled_generation", return_value=res2):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.successful_creators == 1
        assert summary.failed_creators == 1

        r1, r2 = summary.results
        assert r1.is_success is False
        assert r1.failed_stage == "M2"
        assert "Video is private" in r1.error_message

        assert r2.is_success is True
        assert r2.video_id == "video_id_02"


def test_run_pipeline_m3_failure_isolation(
    sample_creators: list[Creator],
    mock_video_metadata_1: VideoMetadata,
    mock_video_metadata_2: VideoMetadata,
    mock_thumbnail_data_2: ThumbnailData,
    mock_prompt_package_2: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify failure in M3 for video 1 does not stop video 2."""
    gen_p2 = tmp_path / "gen2.png"
    res2 = make_mock_controller_result("video_id_02", True, gen_p2)

    with patch("modules.pipeline.load_all_creators", return_value=sample_creators), \
         patch("modules.pipeline.process_video", side_effect=[mock_video_metadata_1, mock_video_metadata_2]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[RuntimeError("404 Thumbnail not found"), mock_thumbnail_data_2]), \
         patch("modules.pipeline.process_qwen_prompt", return_value=mock_prompt_package_2), \
         patch("modules.pipeline.run_controlled_generation", return_value=res2):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.successful_creators == 1
        assert summary.failed_creators == 1

        r1, r2 = summary.results
        assert r1.is_success is False
        assert r1.failed_stage == "M3"
        assert "404" in r1.error_message

        assert r2.is_success is True


def test_run_pipeline_qwen_failure_isolation(
    sample_creators: list[Creator],
    mock_video_metadata_1: VideoMetadata,
    mock_video_metadata_2: VideoMetadata,
    mock_thumbnail_data_1: ThumbnailData,
    mock_thumbnail_data_2: ThumbnailData,
    mock_prompt_package_2: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify failure in Qwen stage for video 1 does not stop video 2."""
    error_pkg = GeminiPromptPackage(
        video_id="video_id_01",
        thumbnail_path="thumb.jpg",
        video_title="Sample Video 1",
        model="qwen3-vl:8b-instruct",
        prompt_version="v4",
        gemini_prompt="",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="error",
        error_message="Ollama inference timeout",
    )
    gen_p2 = tmp_path / "gen2.png"
    res2 = make_mock_controller_result("video_id_02", True, gen_p2)

    with patch("modules.pipeline.load_all_creators", return_value=sample_creators), \
         patch("modules.pipeline.process_video", side_effect=[mock_video_metadata_1, mock_video_metadata_2]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[mock_thumbnail_data_1, mock_thumbnail_data_2]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[error_pkg, mock_prompt_package_2]), \
         patch("modules.pipeline.run_controlled_generation", return_value=res2):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.successful_creators == 1
        assert summary.failed_creators == 1

        r1, r2 = summary.results
        assert r1.is_success is False
        assert r1.failed_stage == "Qwen"
        assert "Ollama inference timeout" in r1.error_message

        assert r2.is_success is True


def test_run_pipeline_video_id_filter(
    sample_creators: list[Creator],
    mock_video_metadata_2: VideoMetadata,
    mock_thumbnail_data_2: ThumbnailData,
    mock_prompt_package_2: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify video_id_filter selects only the requested video ID."""
    gen_p2 = tmp_path / "gen2.png"
    res2 = make_mock_controller_result("video_id_02", True, gen_p2)

    with patch("modules.pipeline.load_all_creators", return_value=sample_creators), \
         patch("modules.pipeline.process_video", return_value=mock_video_metadata_2), \
         patch("modules.pipeline.process_thumbnail", return_value=mock_thumbnail_data_2), \
         patch("modules.pipeline.process_qwen_prompt", return_value=mock_prompt_package_2), \
         patch("modules.pipeline.run_controlled_generation", return_value=res2):

        summary = run_pipeline(
            csv_path="dummy.csv",
            video_id_filter="video_id_02",
            package_dir=tmp_path,
            generated_dir=tmp_path,
        )

        assert summary.total_creators == 1
        assert summary.successful_creators == 1
        assert summary.results[0].video_id == "video_id_02"


def test_run_pipeline_dry_run(sample_creators: list[Creator], tmp_path: Path):
    """Verify dry_run executes without calling downstream modules."""
    with patch("modules.pipeline.load_all_creators", return_value=sample_creators), \
         patch("modules.pipeline.process_video") as mock_m2, \
         patch("modules.pipeline.process_thumbnail") as mock_m3, \
         patch("modules.pipeline.process_qwen_prompt") as mock_qwen, \
         patch("modules.pipeline.run_controlled_generation") as mock_ctrl:

        summary = run_pipeline(csv_path="dummy.csv", dry_run=True, package_dir=tmp_path, generated_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.successful_creators == 2
        mock_m2.assert_not_called()
        mock_m3.assert_not_called()
        mock_qwen.assert_not_called()
        mock_ctrl.assert_not_called()


def test_run_pipeline_gemini_cache_and_force(
    sample_creators: list[Creator],
    mock_video_metadata_1: VideoMetadata,
    mock_thumbnail_data_1: ThumbnailData,
    mock_prompt_package_1: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify cached generated thumbnail is reused on default run and refreshed on --force."""
    out_dir = tmp_path / "generated_thumbnails"
    out_dir.mkdir(parents=True, exist_ok=True)
    cached_img = out_dir / "video_id_01.png"
    # Create valid image
    img = Image.new("RGB", (1280, 720), color=(100, 100, 100))
    img.save(cached_img, format="PNG")
    res1 = make_mock_controller_result("video_id_01", True, cached_img)

    # 1. Non-force run -> run_controlled_generation handles caching
    with patch("modules.pipeline.load_all_creators", return_value=[sample_creators[0]]), \
         patch("modules.pipeline.process_video", return_value=mock_video_metadata_1), \
         patch("modules.pipeline.process_thumbnail", return_value=mock_thumbnail_data_1), \
         patch("modules.pipeline.process_qwen_prompt", return_value=mock_prompt_package_1), \
         patch("modules.pipeline.run_controlled_generation", return_value=res1) as mock_ctrl:

        summary = run_pipeline(
            csv_path="dummy.csv",
            force_refresh=False,
            package_dir=tmp_path,
            generated_dir=out_dir,
        )

        assert summary.successful_creators == 1
        assert summary.results[0].gemini_status is True
        mock_ctrl.assert_called_once()
        assert mock_ctrl.call_args.kwargs["force_refresh"] is False

    # 2. Force run -> must pass force_refresh=True to run_controlled_generation
    with patch("modules.pipeline.load_all_creators", return_value=[sample_creators[0]]), \
         patch("modules.pipeline.process_video", return_value=mock_video_metadata_1), \
         patch("modules.pipeline.process_thumbnail", return_value=mock_thumbnail_data_1), \
         patch("modules.pipeline.process_qwen_prompt", return_value=mock_prompt_package_1), \
         patch("modules.pipeline.run_controlled_generation", return_value=res1) as mock_ctrl:

        summary = run_pipeline(
            csv_path="dummy.csv",
            force_refresh=True,
            package_dir=tmp_path,
            generated_dir=out_dir,
        )

        assert summary.successful_creators == 1
        assert summary.results[0].gemini_status is True
        mock_ctrl.assert_called_once()
        assert mock_ctrl.call_args.kwargs["force_refresh"] is True


# ---------------------------------------------------------------------------
# CLI Integration Tests
# ---------------------------------------------------------------------------


def test_cli_version(capsys):
    """Verify `tai --version` or `tai version` returns version string."""
    ret = cli_main(["version"])
    assert ret == 0
    captured = capsys.readouterr()
    assert "thumbnail-ai v" in captured.out


def test_cli_status(capsys):
    """Verify `tai status` prints status."""
    ret = cli_main(["status"])
    assert ret == 0
    captured = capsys.readouterr()
    assert "Pipeline Ready" in captured.out


def test_cli_doctor(capsys):
    """Verify `tai doctor` executes system health check."""
    with patch("modules.cli.check_ollama_availability", return_value=(True, "Online")):
        ret = cli_main(["doctor"])
        assert ret == 0
        captured = capsys.readouterr()
        assert "Doctor Check:" in captured.out
        assert "Ollama & qwen3-vl:8b-instruct: OK" in captured.out


def test_cli_default_no_args_runs_pipeline(sample_creators: list[Creator]):
    """Verify bare `tai` (no arguments) automatically runs the production pipeline."""
    mock_summary = PipelineSummary(total_creators=2, successful_creators=2, failed_creators=0)

    with patch("modules.cli.run_pipeline", return_value=mock_summary) as mock_run:
        ret = cli_main([])
        assert ret == 0
        mock_run.assert_called_once()
        kwargs = mock_run.call_args.kwargs
        assert kwargs["video_id_filter"] is None
        assert kwargs["force_refresh"] is False
        assert kwargs["dry_run"] is False


def test_cli_forwarding_video_id():
    """Verify `tai --video-id XYZ` and `tai run --video-id XYZ` forward video_id correctly."""
    mock_summary = PipelineSummary(total_creators=1, successful_creators=1, failed_creators=0)

    with patch("modules.cli.run_pipeline", return_value=mock_summary) as mock_run:
        ret = cli_main(["--video-id", "Ey_SfwEZPR0"])
        assert ret == 0
        assert mock_run.call_args.kwargs["video_id_filter"] == "Ey_SfwEZPR0"

    with patch("modules.cli.run_pipeline", return_value=mock_summary) as mock_run:
        ret = cli_main(["run", "--video-id", "Ey_SfwEZPR0"])
        assert ret == 0
        assert mock_run.call_args.kwargs["video_id_filter"] == "Ey_SfwEZPR0"


def test_cli_forwarding_force():
    """Verify `tai --force` and `tai run --force` forward force_refresh=True."""
    mock_summary = PipelineSummary(total_creators=1, successful_creators=1, failed_creators=0)

    with patch("modules.cli.run_pipeline", return_value=mock_summary) as mock_run:
        ret = cli_main(["--force"])
        assert ret == 0
        assert mock_run.call_args.kwargs["force_refresh"] is True

    with patch("modules.cli.run_pipeline", return_value=mock_summary) as mock_run:
        ret = cli_main(["run", "--force"])
        assert ret == 0
        assert mock_run.call_args.kwargs["force_refresh"] is True


def test_cli_forwarding_limit():
    """Verify `tai --limit 3` and `tai run --limit 3` forward limit=3."""
    mock_summary = PipelineSummary(total_creators=1, successful_creators=1, failed_creators=0)

    with patch("modules.cli.run_pipeline", return_value=mock_summary) as mock_run:
        ret = cli_main(["--limit", "3"])
        assert ret == 0
        assert mock_run.call_args.kwargs["limit"] == 3

    with patch("modules.cli.run_pipeline", return_value=mock_summary) as mock_run:
        ret = cli_main(["run", "--limit", "3"])
        assert ret == 0
        assert mock_run.call_args.kwargs["limit"] == 3


def test_cli_run_dry_run(sample_creators: list[Creator], capsys):
    """Verify `tai run --dry-run` and `tai --dry-run` run cleanly."""
    with patch("modules.pipeline.load_all_creators", return_value=sample_creators):
        ret = cli_main(["run", "--dry-run"])
        assert ret == 0
        captured = capsys.readouterr()
        assert "AI THUMBNAIL STUDIO" in captured.out
        assert "PIPELINE COMPLETE" in captured.out


# ---------------------------------------------------------------------------
# Pipeline Integration with Phase 5 Controller
# ---------------------------------------------------------------------------


def test_run_pipeline_controller_integration(
    sample_creators: list[Creator],
    mock_video_metadata_1: VideoMetadata,
    mock_prompt_package_1: GeminiPromptPackage,
    tmp_path: Path,
):
    """Verify pipeline integrates with Phase 5 controller and populates VideoResult with controller_result."""
    gen_p1 = tmp_path / "gen1.png"
    thumb_p1 = tmp_path / "thumb1.jpg"
    thumb_p1.write_bytes(b"fake_thumbnail_data")
    mock_thumb_1 = ThumbnailData(metadata=mock_video_metadata_1, thumbnail_path=str(thumb_p1))
    ctrl_res = make_mock_controller_result("video_id_01", True, gen_p1)

    with patch("modules.pipeline.load_all_creators", return_value=[sample_creators[0]]), \
         patch("modules.pipeline.process_video", return_value=mock_video_metadata_1), \
         patch("modules.pipeline.process_thumbnail", return_value=mock_thumb_1), \
         patch("modules.pipeline.process_qwen_prompt", return_value=mock_prompt_package_1), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res) as mock_ctrl:

        summary = run_pipeline(
            csv_path="dummy.csv",
            package_dir=tmp_path,
            generated_dir=tmp_path,
            max_attempts=3,
        )

        assert summary.total_creators == 1
        assert summary.successful_creators == 1
        assert summary.results[0].is_success is True
        assert summary.results[0].controller_result is not None
        assert summary.results[0].controller_result.final_status == "ACCEPT"
        mock_ctrl.assert_called_once()
        assert mock_ctrl.call_args.kwargs["max_attempts"] == 3



