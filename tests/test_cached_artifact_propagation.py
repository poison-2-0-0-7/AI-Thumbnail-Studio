"""
test_cached_artifact_propagation.py
======================================

Focused unit tests for N.10.3: Cached Artifact Path Propagation.

Verifies that ControllerExecutionResult populated from both fresh and cached execution
contains valid, non-null paths for:
- generated thumbnail
- Before/After composite image
- YouTube Homepage Mockup image
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    CreativeDimensionScore,
    CreativeJudgmentReport,
    CreativeScores,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    QAReport,
    QAScores,
)
from modules.thumbnail_generation_controller import run_controlled_generation


@pytest.fixture
def sample_video_id() -> str:
    return "test_vid_103"


@pytest.fixture
def sample_video_id_alt() -> str:
    return "test_vid_alt_103"


@pytest.fixture
def setup_cached_files(tmp_path: Path, sample_video_id: str):
    """Setup mock files on disk representing cached generation and artifacts."""
    gen_dir = tmp_path / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)
    gen_thumb = gen_dir / f"{sample_video_id}.png"
    # Valid PNG image bytes (16:9 1280x720 dummy)
    gen_thumb.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_thumbnail_1280_720")

    src_dir = tmp_path / "thumbnails"
    src_dir.mkdir(parents=True, exist_ok=True)
    src_thumb = src_dir / f"{sample_video_id}.jpg"
    src_thumb.write_bytes(b"fake_source_jpg")

    pkg_dir = tmp_path / "packages"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    pkg_file = pkg_dir / f"{sample_video_id}.json"
    pkg = GeminiPromptPackage(
        video_id=sample_video_id,
        thumbnail_path=str(src_thumb),
        video_title="Test Video Title 103",
        gemini_prompt="Redesign prompt",
        status="success",
        created_at="2026-08-17T00:00:00Z",
    )
    pkg_file.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    qa_dir = tmp_path / "qa"
    vid_qa_dir = qa_dir / sample_video_id
    vid_qa_dir.mkdir(parents=True, exist_ok=True)

    ba_file = vid_qa_dir / f"{sample_video_id}_before_after.png"
    ba_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_ba")

    ym_file = vid_qa_dir / f"{sample_video_id}_youtube_mockup.png"
    ym_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_ym")

    manifest_dir = tmp_path / "assets" / sample_video_id
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_file = manifest_dir / "manifest.json"
    manifest = AssetManifest(
        video_id=sample_video_id,
        source_thumbnail_path=str(src_thumb),
        source_thumbnail_hash="hash123",
        created_at="2026-08-17T00:00:00Z",
    )
    manifest_file.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    return {
        "gen_thumb": gen_thumb,
        "src_thumb": src_thumb,
        "pkg_file": pkg_file,
        "ba_file": ba_file,
        "ym_file": ym_file,
        "qa_dir": qa_dir,
        "gen_dir": gen_dir,
        "assets_dir": tmp_path / "assets",
    }


def make_mock_qa_report(vid: str, path: Path, src_path: Path) -> QAReport:
    return QAReport(
        video_id=vid,
        generated_thumbnail_path=str(path),
        source_thumbnail_path=str(src_path),
        overall_status="PASS",
        scores=QAScores(overall_score=95.0, text_contrast_score=90.0, face_clarity_score=90.0, composition_balance_score=95.0),
        created_at="2026-08-17T00:00:00Z",
    )


def make_mock_creative_report(vid: str, path: Path, src_path: Path) -> CreativeJudgmentReport:
    dim = CreativeDimensionScore(score=9.0, weight=0.1, rating="EXCELLENT", critique="Good")
    scores = CreativeScores(
        subject_dominance=dim,
        composition_flow=dim,
        scroll_stop_power=dim,
        visual_impact=dim,
        story_clarity=dim,
        typography_hierarchy=dim,
        asset_utilization=dim,
        background_control=dim,
        thumbnail_aesthetic=dim,
        mobile_readability=dim,
        overall_creative_score=90.0,
    )
    return CreativeJudgmentReport(
        video_id=vid,
        candidate_image_path=str(path),
        source_image_path=str(src_path),
        decision="ACCEPT",
        thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
        scores=scores,
        created_at="2026-08-17T00:00:00Z",
    )


def mock_gen_web(thumbnail_path, prompt_package_path, output_image_path, **kwargs):
    Path(output_image_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_image_path).write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_gen_1280_720" + b"x" * 2000)
    return True, str(output_image_path), "OK"


def mock_cleanup(input_path, output_path, **kwargs):
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_clean" + b"x" * 2000)
    return MagicMock(success=True, detection_time_s=0.1, inpaint_time_s=0.1, mask_area_px=10, error_message=None)


def test_01_fresh_generation_returns_all_artifact_paths(setup_cached_files, sample_video_id):
    """1. Fresh generation returns all artifact paths."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=mock_gen_web), \
         patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.cleanup_gemini_mark", side_effect=mock_cleanup), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative), \
         patch("modules.thumbnail_generation_controller.compose_before_after", return_value=env["ba_file"]), \
         patch("modules.thumbnail_generation_controller.create_youtube_home_mockup", return_value=env["ym_file"]):

        result: ControllerExecutionResult = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=True,
            enable_qa=True,
        )

        assert result.final_image_path is not None
        assert result.before_after_image_path is not None
        assert result.youtube_mockup_image_path is not None


def test_02_cached_generation_returns_all_artifact_paths(setup_cached_files, sample_video_id):
    """2. Cached generation returns all artifact paths."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative):

        result: ControllerExecutionResult = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
            enable_qa=True,
        )

        assert result.final_image_path == str(env["gen_thumb"].resolve())
        assert result.before_after_image_path == str(env["ba_file"].resolve())
        assert result.youtube_mockup_image_path == str(env["ym_file"].resolve())


def test_03_cached_result_equivalent_to_fresh_result(setup_cached_files, sample_video_id):
    """3. Cached ControllerExecutionResult is equivalent in required artifact fields to a fresh result."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=mock_gen_web), \
         patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.cleanup_gemini_mark", side_effect=mock_cleanup), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative), \
         patch("modules.thumbnail_generation_controller.compose_before_after", return_value=env["ba_file"]), \
         patch("modules.thumbnail_generation_controller.create_youtube_home_mockup", return_value=env["ym_file"]):

        fresh_res = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=True,
            enable_qa=True,
        )

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative):

        cached_res = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
            enable_qa=True,
        )

    assert fresh_res.final_image_path == cached_res.final_image_path
    assert fresh_res.before_after_image_path == cached_res.before_after_image_path
    assert fresh_res.youtube_mockup_image_path == cached_res.youtube_mockup_image_path


def test_04_before_after_non_null_when_file_exists(setup_cached_files, sample_video_id):
    """4. before_after_image_path is non-null when the file exists."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative):

        result = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
        )

        assert result.before_after_image_path is not None
        assert Path(result.before_after_image_path).exists()


def test_05_youtube_mockup_non_null_when_file_exists(setup_cached_files, sample_video_id):
    """5. youtube_mockup_image_path is non-null when the file exists."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative):

        result = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
        )

        assert result.youtube_mockup_image_path is not None
        assert Path(result.youtube_mockup_image_path).exists()


def test_06_generated_thumbnail_path_remains_correct(setup_cached_files, sample_video_id):
    """6. generated thumbnail path remains correct."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative):

        result = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
        )

        assert result.final_image_path == str(env["gen_thumb"].resolve())


def test_07_all_paths_belong_to_current_video_id(setup_cached_files, sample_video_id):
    """7. All paths belong to the current video_id."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative):

        result = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
        )

        assert sample_video_id in result.final_image_path
        assert sample_video_id in result.before_after_image_path
        assert sample_video_id in result.youtube_mockup_image_path


def test_08_missing_artifacts_fail_safely(setup_cached_files, sample_video_id):
    """8. Missing artifacts fail safely (returns None for missing paths without crashing)."""
    env = setup_cached_files
    # Unlink before/after and mockup
    if env["ba_file"].exists():
        env["ba_file"].unlink()
    if env["ym_file"].exists():
        env["ym_file"].unlink()

    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative), \
         patch("modules.thumbnail_generation_controller.compose_before_after", side_effect=RuntimeError("Compositor error")), \
         patch("modules.thumbnail_generation_controller.create_youtube_home_mockup", side_effect=RuntimeError("Mockup error")):

        result = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
        )

        assert result.final_image_path is not None
        assert result.before_after_image_path is None
        assert result.youtube_mockup_image_path is None


def test_09_cross_video_artifact_leak_prevention(setup_cached_files, sample_video_id, sample_video_id_alt):
    """9. One video's cached artifacts cannot be returned for another video."""
    env = setup_cached_files
    mock_qa = make_mock_qa_report(sample_video_id, env["gen_thumb"], env["src_thumb"])
    mock_creative = make_mock_creative_report(sample_video_id, env["gen_thumb"], env["src_thumb"])

    with patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, "")), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, env["gen_thumb"], "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=mock_creative):

        result = run_controlled_generation(
            video_id=sample_video_id,
            prompt_package_path=env["pkg_file"],
            source_thumbnail_path=env["src_thumb"],
            generated_dir=env["gen_dir"],
            qa_dir=env["qa_dir"],
            assets_dir=env["assets_dir"],
            force_refresh=False,
        )

        assert sample_video_id_alt not in result.final_image_path
        assert sample_video_id_alt not in result.before_after_image_path
        assert sample_video_id_alt not in result.youtube_mockup_image_path
