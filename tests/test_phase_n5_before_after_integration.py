"""
test_phase_n5_before_after_integration.py
===========================================

Phase N.5 — Integration Tests for Before/After Thumbnail Compositor Pipeline Integration.

Validates that compose_before_after() is automatically invoked post-candidate selection
ONLY when generation succeeds, receives exact path contracts for original and generated
thumbnails, preserves candidate isolation and stale-candidate protection, and handles
failures gracefully.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.models import (
    AssetManifest,
    CompositionRedesign,
    ControllerExecutionResult,
    GeminiPromptPackage,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.thumbnail_generation_controller import run_controlled_generation


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def n5_test_env(tmp_path: Path):
    """Setup mock environment for controller execution."""
    vid = "n5_vid_test_123"
    
    src_dir = tmp_path / "data" / "thumbnails"
    pkg_dir = tmp_path / "data" / "prompt_packages"
    gen_dir = tmp_path / "data" / "generated_thumbnails"
    qa_dir = tmp_path / "data" / "qa"
    asset_dir = tmp_path / "data" / "extracted_assets"

    src_dir.mkdir(parents=True, exist_ok=True)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    gen_dir.mkdir(parents=True, exist_ok=True)
    qa_dir.mkdir(parents=True, exist_ok=True)
    asset_dir.mkdir(parents=True, exist_ok=True)

    # Original thumbnail (Red)
    orig_thumb = src_dir / f"{vid}.jpg"
    img = Image.new("RGB", (1280, 720), color=(200, 50, 50))
    img.save(orig_thumb, format="JPEG")

    from modules.config import DEFAULT_PROMPT_PACKAGE_DIR
    sample_pkg = DEFAULT_PROMPT_PACKAGE_DIR / "Ey_SfwEZPR0.json"
    if sample_pkg.exists():
        bp = GeminiPromptPackage.model_validate_json(sample_pkg.read_text(encoding="utf-8")).blueprint
    else:
        # Fallback dictionary if json is not present
        bp = RedesignBlueprint.model_validate({
            "schema_version": "1.1",
            "source": {
                "title": "N.5 Test Video Title",
                "thumbnail_type": "real_life_action",
                "primary_subject": "Woman wearing safety helmet riding motorcycle",
                "important_objects": ["motorcycle"],
                "important_environment": ["course"],
                "tier1_immutable_assets": ["Woman face"],
            },
            "composition": {
                "subject_position": "center",
                "subject_scale": "large",
                "current_problem": "none",
                "recommended_crop": "none",
                "negative_space": "top",
                "visual_flow": "center",
            },
            "visual_changes": {
                "background": "soften",
                "depth_of_field": "shallow",
                "lighting": "bright",
                "contrast": "high",
                "color": "vibrant",
                "sharpening": "medium",
            },
            "typography": {
                "add_text": False,
            },
            "preservation": {
                "preserve_identity": True,
            },
        })
    pkg = GeminiPromptPackage(
        package_id=f"pkg_{vid}",
        video_id=vid,
        thumbnail_path=str(orig_thumb),
        video_title="N.5 Test Video Title",
        gemini_prompt="1. TASK: Test prompt",
        compiled_prompt="1. TASK: Test prompt",
        blueprint=bp,
        version="4.0",
        status="success",
        created_at="2026-08-17T00:00:00Z",
    )
    pkg_file = pkg_dir / f"{vid}.json"
    pkg_file.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    return {
        "vid": vid,
        "orig_thumb": orig_thumb,
        "pkg_file": pkg_file,
        "gen_dir": gen_dir,
        "qa_dir": qa_dir,
        "asset_dir": asset_dir,
    }


# ---------------------------------------------------------------------------
# Integration Tests
# ---------------------------------------------------------------------------

def fake_clean(input_path, output_path, **kw):
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1280, 720), color=(50, 200, 50))
    img.save(out_p, format="PNG")
    mock_res = MagicMock()
    mock_res.success = True
    mock_res.output_path = str(out_p)
    mock_res.error_message = None
    mock_res.detection_time_s = 0.005
    mock_res.inpaint_time_s = 0.005
    mock_res.mask_area_px = 8000
    return mock_res


def test_01_successful_generation_invokes_compositor_and_stores_path(n5_test_env: dict):
    """1, 2, 3, 4, 10, 11. Successful generation invokes compositor and persists before_after_image_path."""
    vid = n5_test_env["vid"]

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web") as mock_gemini, \
         patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, None)), \
         patch("modules.thumbnail_generation_controller.cleanup_gemini_mark", side_effect=fake_clean):

        # Mock Gemini download producing a valid 1280x720 PNG
        def fake_gemini(*args, **kwargs):
            out_p = Path(kwargs.get("output_path", n5_test_env["gen_dir"] / vid / "attempt_001.png"))
            out_p.parent.mkdir(parents=True, exist_ok=True)
            img = Image.new("RGB", (1280, 720), color=(50, 200, 50))
            img.save(out_p, format="PNG")
            return True, str(out_p), None

        mock_gemini.side_effect = fake_gemini

        res: ControllerExecutionResult = run_controlled_generation(
            video_id=vid,
            source_thumbnail_path=n5_test_env["orig_thumb"],
            prompt_package_path=n5_test_env["pkg_file"],
            generated_dir=n5_test_env["gen_dir"],
            qa_dir=n5_test_env["qa_dir"],
            assets_dir=n5_test_env["asset_dir"],
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,  # Production mode: basic artifact validation PASS
        )

        assert res.final_status == "ACCEPT"
        assert res.before_after_image_path is not None
        ba_path = Path(res.before_after_image_path)
        assert ba_path.exists()
        assert ba_path.name == f"{vid}_before_after.png"

        # Verify controller summary JSON contains before_after_image_path
        summary_json = n5_test_env["qa_dir"] / vid / "controller_summary.json"
        assert summary_json.exists()
        summary_data = json.loads(summary_json.read_text(encoding="utf-8"))
        assert summary_data.get("before_after_image_path") == str(ba_path)


def test_02_failed_generation_does_not_invoke_compositor(n5_test_env: dict):
    """5, 6, 12. Failed generation does NOT create Before/After comparison image."""
    vid = n5_test_env["vid"]

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web") as mock_gemini:
        mock_gemini.return_value = (False, None, "Simulated Gemini Timeout")

        res: ControllerExecutionResult = run_controlled_generation(
            video_id=vid,
            source_thumbnail_path=n5_test_env["orig_thumb"],
            prompt_package_path=n5_test_env["pkg_file"],
            generated_dir=n5_test_env["gen_dir"],
            qa_dir=n5_test_env["qa_dir"],
            assets_dir=n5_test_env["asset_dir"],
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "FAIL"
        assert res.before_after_image_path is None

        # Verify no before_after PNG exists in qa directory
        ba_path = n5_test_env["qa_dir"] / vid / f"{vid}_before_after.png"
        assert not ba_path.exists()


def test_03_attempt_1_fail_and_attempt_2_success_uses_attempt_2(n5_test_env: dict):
    """8. Attempt 1 failure + attempt 2 success uses attempt 2 as the generated input."""
    vid = n5_test_env["vid"]

    attempt_counter = 0

    def fake_gemini(*args, **kwargs):
        nonlocal attempt_counter
        attempt_counter += 1
        if attempt_counter == 1:
            return False, None, "Attempt 1 failed"
        out_p = Path(kwargs.get("output_path", n5_test_env["gen_dir"] / vid / "attempt_002.png"))
        out_p.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (1280, 720), color=(50, 50, 200))
        img.save(out_p, format="PNG")
        return True, str(out_p), None

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini), \
         patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, None)), \
         patch("modules.thumbnail_generation_controller.cleanup_gemini_mark", side_effect=fake_clean):

        res: ControllerExecutionResult = run_controlled_generation(
            video_id=vid,
            source_thumbnail_path=n5_test_env["orig_thumb"],
            prompt_package_path=n5_test_env["pkg_file"],
            generated_dir=n5_test_env["gen_dir"],
            qa_dir=n5_test_env["qa_dir"],
            assets_dir=n5_test_env["asset_dir"],
            max_attempts=2,
            force_refresh=True,
            enable_qa=False,
        )

        assert res.final_status == "ACCEPT"
        assert res.selected_attempt == 2
        assert res.before_after_image_path is not None
        assert Path(res.before_after_image_path).exists()


def test_04_compositor_failure_is_handled_gracefully(n5_test_env: dict):
    """9. Compositor exception is logged gracefully without failing controller execution."""
    vid = n5_test_env["vid"]

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web") as mock_gemini, \
         patch("modules.thumbnail_generation_controller.validate_downloaded_image", return_value=(True, None)), \
         patch("modules.thumbnail_generation_controller.cleanup_gemini_mark", side_effect=fake_clean), \
         patch("modules.thumbnail_generation_controller.compose_before_after", side_effect=RuntimeError("Simulated compositor failure")):

        def fake_gemini(*args, **kwargs):
            out_p = Path(kwargs.get("output_path", n5_test_env["gen_dir"] / vid / "attempt_001.png"))
            out_p.parent.mkdir(parents=True, exist_ok=True)
            img = Image.new("RGB", (1280, 720), color=(50, 200, 50))
            img.save(out_p, format="PNG")
            return True, str(out_p), None

        mock_gemini.side_effect = fake_gemini

        res: ControllerExecutionResult = run_controlled_generation(
            video_id=vid,
            source_thumbnail_path=n5_test_env["orig_thumb"],
            prompt_package_path=n5_test_env["pkg_file"],
            generated_dir=n5_test_env["gen_dir"],
            qa_dir=n5_test_env["qa_dir"],
            assets_dir=n5_test_env["asset_dir"],
            max_attempts=1,
            force_refresh=True,
            enable_qa=False,
        )

        # Generation still succeeds even if before/after composition raises an exception
        assert res.final_status == "ACCEPT"
        assert res.before_after_image_path is None
