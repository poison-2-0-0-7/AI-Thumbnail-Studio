"""
Phase W.6 Integration Unit Tests — Gemini Mark Cleanup Production Integration.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch
import cv2
import numpy as np
import pytest

from modules.gemini_mark_cleanup import GeminiMarkCleanupResult, BoundingBox
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    GeminiPromptPackage,
)
from modules.thumbnail_generation_controller import run_controlled_generation


def create_test_pkg(tmp_path: Path, video_id: str = "vid_w6") -> Path:
    pkg_dir = tmp_path / "prompt_packages"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    pkg_path = pkg_dir / f"{video_id}.json"
    pkg = GeminiPromptPackage(
        schema_version="1.0",
        video_id=video_id,
        video_title="Test Video W6 Cleanup Integration",
        video_description="Testing cleanup integration in production controller",
        thumbnail_path=str(tmp_path / f"{video_id}.jpg"),
        gemini_prompt="Test prompt",
        prompt_version="phase24",
        created_at="2026-08-16T20:00:00Z",
    )
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    return pkg_path


def create_test_manifest(tmp_path: Path, video_id: str = "vid_w6") -> AssetManifest:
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
    cv2.putText(img, "TEST 1280x720", (100, 100), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    cv2.imwrite(str(path), img)


def test_01_cleanup_success_persists_cleaned_final_artifact(tmp_path: Path):
    """TEST 1 & 2 & 7 & 8: Gemini extraction -> cleanup succeeds -> cleaned image persisted."""
    video_id = "test_w6_success"
    pkg_path = create_test_pkg(tmp_path, video_id)
    manifest = create_test_manifest(tmp_path, video_id)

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
        assert res.selected_attempt == 1
        final_img = gen_dir / f"{video_id}.png"
        assert final_img.exists()
        img = cv2.imread(str(final_img))
        assert img.shape == (720, 1280, 3)


def test_02_cleanup_failure_fails_current_attempt_and_retries(tmp_path: Path):
    """TEST 4 & 5 & 10 & 18: Attempt 1 cleanup fails, Attempt 2 cleanup succeeds -> Attempt 2 selected."""
    video_id = "test_w6_retry"
    pkg_path = create_test_pkg(tmp_path, video_id)
    manifest = create_test_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"

    def fake_gemini_success(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        create_dummy_1280x720_image(out_p)
        return True, out_p, "Success"

    call_count = 0

    def fake_cleanup(input_path, output_path, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return GeminiMarkCleanupResult(
                success=False,
                input_path=str(input_path),
                output_path=str(output_path),
                validation_status="FAILED",
                stage="INPAINTING",
                error_message="Simulated cleanup failure on attempt 1",
            )
        else:
            create_dummy_1280x720_image(Path(output_path))
            return GeminiMarkCleanupResult(
                success=True,
                input_path=str(input_path),
                output_path=str(output_path),
                mark_detected=True,
                mask_generated=True,
                bounding_box=BoundingBox(x=1170, y=640, width=105, height=70),
                mask_area_px=7350,
                validation_status="PASSED",
                stage="COMPLETED",
            )

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_success), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", side_effect=lambda image_path, output_path, manifest: (True, output_path, "Valid 16:9")), \
         patch("modules.thumbnail_generation_controller.cleanup_gemini_mark", side_effect=fake_cleanup):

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
        assert res.total_attempts == 2


def test_03_all_attempts_cleanup_fail_returns_failure_and_protects_old_artifact(tmp_path: Path):
    """TEST 5 & 6 & 19 & 20: Critical Regression Test — All attempts fail cleanup -> Return FAILURE and protect old artifact."""
    video_id = "test_w6_critical_fail"
    pkg_path = create_test_pkg(tmp_path, video_id)
    manifest = create_test_manifest(tmp_path, video_id)

    gen_dir = tmp_path / "generated_thumbnails"
    qa_dir = tmp_path / "qa"
    gen_dir.mkdir(parents=True, exist_ok=True)

    # Pre-existing old final thumbnail
    old_final_img = gen_dir / f"{video_id}.png"
    old_final_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 3333)
    old_size = old_final_img.stat().st_size

    def fake_gemini_success(*args, **kwargs):
        out_p = Path(kwargs["output_image_path"])
        create_dummy_1280x720_image(out_p)
        return True, out_p, "Success"

    def fake_cleanup_fail(input_path, output_path, **kwargs):
        return GeminiMarkCleanupResult(
            success=False,
            input_path=str(input_path),
            output_path=str(output_path),
            validation_status="FAILED",
            stage="INPAINTING",
            error_message="Simulated cleanup failure across all attempts",
        )

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_success), \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", side_effect=lambda image_path, output_path, manifest: (True, output_path, "Valid 16:9")), \
         patch("modules.thumbnail_generation_controller.cleanup_gemini_mark", side_effect=fake_cleanup_fail):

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
        # Ensure old final image was NOT promoted/overwritten as a success
        assert old_final_img.stat().st_size == old_size


def test_04_source_thumbnail_not_modified_by_cleanup(tmp_path: Path):
    """TEST 16: Source thumbnail file remains 100% untouched throughout pipeline."""
    video_id = "test_w6_src_touch"
    pkg_path = create_test_pkg(tmp_path, video_id)
    manifest = create_test_manifest(tmp_path, video_id)

    src_thumb = tmp_path / f"{video_id}.jpg"
    create_dummy_1280x720_image(src_thumb)
    src_bytes_before = src_thumb.read_bytes()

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
            source_thumbnail_path=src_thumb,
            prompt_package_path=pkg_path,
            asset_manifest=manifest,
            generated_dir=gen_dir,
            qa_dir=qa_dir,
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "ACCEPT"
        assert src_thumb.read_bytes() == src_bytes_before
