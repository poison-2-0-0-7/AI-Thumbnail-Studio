"""
Phase N.3.5.4 Unit Tests — Stale Candidate Prevention & Fresh-Run Candidate Isolation.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch
import cv2
import numpy as np
import pytest

from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    GenerationAttemptRecord,
    GeminiPromptPackage,
    QAReport,
    QAScores,
)
from modules.thumbnail_generation_controller import (
    run_controlled_generation,
    rank_and_select_best_candidate,
)


def create_dummy_prompt_pkg(tmp_path: Path, video_id: str = "vid_isolation") -> Path:
    pkg_dir = tmp_path / "prompt_packages"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    pkg_path = pkg_dir / f"{video_id}.json"
    pkg = GeminiPromptPackage(
        schema_version="1.0",
        video_id=video_id,
        video_title="Test Video Isolation",
        video_description="Testing candidate isolation",
        thumbnail_path=str(tmp_path / f"{video_id}.jpg"),
        gemini_prompt="Test prompt",
        prompt_version="phase24",
        created_at="2026-08-16T20:00:00Z",
    )
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    return pkg_path


def create_dummy_manifest(tmp_path: Path, video_id: str = "vid_isolation") -> AssetManifest:
    assets_dir = tmp_path / "extracted_assets" / video_id
    assets_dir.mkdir(parents=True, exist_ok=True)
    manifest = AssetManifest(
        schema_version="1.0",
        video_id=video_id,
        source_thumbnail_path=str(tmp_path / f"{video_id}.jpg"),
        source_thumbnail_hash="abc123hash",
        created_at="2026-08-16T20:00:00Z",
        assets=[],
    )
    (assets_dir / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    return manifest


def create_dummy_1280x720_image(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    cv2.imwrite(str(path), img)


def test_01_old_attempt_file_not_selected_on_failed_current_attempt(tmp_path: Path):
    """TEST 1: Old attempt_001.png exists. Current run attempt 1 fails -> OLD candidate NOT selected for persistence."""
    video_id = "test_vid_01"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"
    attempts_dir = gen_dir / video_id
    attempts_dir.mkdir(parents=True, exist_ok=True)

    old_attempt_file = attempts_dir / "attempt_001.png"
    create_dummy_1280x720_image(old_attempt_file)
    assert old_attempt_file.exists()

    def fake_gemini_fail(*args, **kwargs):
        # Simulate generation failure (returns False and does NOT create a valid file)
        out_p = Path(kwargs["output_image_path"])
        if out_p.exists():
            out_p.unlink()
        return False, None, "Canvas extraction failed"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_fail):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "FAIL"
        final_img = gen_dir / f"{video_id}.png"
        assert not final_img.exists()


def test_02_old_final_artifact_not_persisted_when_current_run_fails(tmp_path: Path):
    """TEST 2: Old final generated thumbnail exists. Current run completely fails -> No new successful artifact reported."""
    video_id = "test_vid_02"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"
    gen_dir.mkdir(parents=True, exist_ok=True)

    old_final_file = gen_dir / f"{video_id}.png"
    create_dummy_1280x720_image(old_final_file)

    def fake_gemini_fail(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        if out_p.exists():
            out_p.unlink()
        return False, None, "Canvas extraction failed"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_fail):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=2,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "FAIL"
        assert res.total_attempts == 2


def test_03_current_run_attempt_1_succeeds(tmp_path: Path):
    """TEST 3: Current run attempt 1 succeeds -> Current attempt 1 is selected."""
    video_id = "test_vid_03"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"

    def fake_gemini_success(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        create_dummy_1280x720_image(out_p)
        return True, out_p, "Canvas extraction succeeded"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_success), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", side_effect=lambda image_path, output_path, manifest: (True, output_path, "Valid 16:9")):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "ACCEPT"
        assert res.selected_attempt == 1
        final_img = gen_dir / f"{video_id}.png"
        assert final_img.exists()


def test_04_all_current_attempts_fail_returns_failure(tmp_path: Path):
    """TEST 4: Current run attempts 1, 2, 3 all fail -> Generation returns FAILURE."""
    video_id = "test_vid_04"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"

    def fake_gemini_fail(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        if out_p.exists():
            out_p.unlink()
        return False, None, "Generation failed"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_fail):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "FAIL"
        assert res.total_attempts == 3


def test_05_attempt_2_succeeds_when_attempt_1_failed(tmp_path: Path):
    """TEST 5: Attempt 1 fails, attempt 2 succeeds -> Attempt 2 is selected."""
    video_id = "test_vid_05"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"

    call_count = 0

    def fake_gemini_step(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        out_p = Path(kwargs["output_image_path"])
        if call_count == 1:
            if out_p.exists():
                out_p.unlink()
            return False, None, "Attempt 1 Canvas error"
        else:
            create_dummy_1280x720_image(out_p)
            return True, out_p, "Attempt 2 Canvas success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_step), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", side_effect=lambda image_path, output_path, manifest: (True, output_path, "Valid 16:9")):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "ACCEPT"
        assert res.selected_attempt == 2
        final_img = gen_dir / f"{video_id}.png"
        assert final_img.exists()


def test_06_previous_run_attempt_files_wiped_on_fresh_force_refresh(tmp_path: Path):
    """TEST 6: Previous run attempt directory contains old attempt_001.png. Fresh force_refresh wipes stale files."""
    video_id = "test_vid_06"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"
    attempts_dir = gen_dir / video_id
    attempts_dir.mkdir(parents=True, exist_ok=True)

    old_stale_file = attempts_dir / "attempt_001.png"
    create_dummy_1280x720_image(old_stale_file)
    assert old_stale_file.exists()

    def fake_gemini_fail(*args, **kwargs):
        return False, None, "Failed"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_fail):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "FAIL"
        # Verify old stale file was deleted at start of fresh run
        assert not old_stale_file.exists()


def test_07_successful_current_run_persists_final_artifact(tmp_path: Path):
    """TEST 7: A successful current run persists final output thumbnail correctly."""
    video_id = "test_vid_07"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"

    def fake_gemini_success(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        create_dummy_1280x720_image(out_p)
        return True, out_p, "Success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_success), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", side_effect=lambda image_path, output_path, manifest: (True, output_path, "Valid 16:9")):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "ACCEPT"
        final_img = gen_dir / f"{video_id}.png"
        assert final_img.exists()
        assert final_img.stat().st_size > 1000


def test_08_retry_behavior_preserved_on_failure(tmp_path: Path):
    """TEST 8: Controller retry loop attempts up to max_attempts when attempts fail."""
    video_id = "test_vid_08"
    pkg_path = create_dummy_prompt_pkg(tmp_path, video_id)
    manifest = create_dummy_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"

    call_count = 0

    def fake_gemini_count(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return False, None, f"Fail call {call_count}"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_count):
        res = run_controlled_generation(
            video_id=video_id,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=3,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "FAIL"
        assert res.total_attempts == 3
        assert call_count == 3
