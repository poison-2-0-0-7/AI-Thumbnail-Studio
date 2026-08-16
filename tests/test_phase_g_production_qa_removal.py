"""
tests/test_phase_g_production_qa_removal.py
=============================================

Phase G Test Suite:
Verifies Qwen 8K promotion, QA removal from normal production path,
Basic Artifact Validation, and preservation of standalone QA modules.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.config import QWEN_DEFAULT_CONTEXT
import modules.qwen_thumbnail_prompt as qwen_module
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_generation_controller import run_controlled_generation
from modules.thumbnail_qa_checker import run_thumbnail_qa


@pytest.fixture
def dummy_valid_image(tmp_path: Path) -> Path:
    img_path = tmp_path / "valid_thumb.png"
    img = Image.new("RGB", (1280, 720), color=(100, 150, 200))
    img.save(img_path, format="PNG")
    return img_path


@pytest.fixture
def dummy_corrupt_image(tmp_path: Path) -> Path:
    img_path = tmp_path / "corrupt_thumb.png"
    img_path.write_bytes(b"not a real image payload")
    return img_path


@pytest.fixture
def dummy_prompt_package(tmp_path: Path) -> Path:
    pkg_path = tmp_path / "test_vid.json"
    data = {
        "video_id": "test_vid",
        "thumbnail_path": str(tmp_path / "src.jpg"),
        "video_title": "Test Title",
        "model": "qwen3-vl:8b-instruct",
        "prompt_version": "v5",
        "gemini_prompt": "You are an expert professional YouTube thumbnail designer...",
        "blueprint": {
            "schema_version": "1.3",
            "source": {
                "title": "Test Title",
                "thumbnail_type": "general",
                "primary_subject": "Hero person",
                "tier1_immutable_assets": ["Hero person"],
                "tier2_preserve_if_useful": [],
                "tier3_deemphasized_or_cropped": []
            },
            "story": None,
            "creative_brief": None,
            "preservation": {
                "preserve_people": True,
                "preserve_faces": True,
                "preserve_identity": True,
                "preserve_clothing": True,
                "preserve_main_objects": True,
                "preserve_vehicles": True,
                "preserve_scene_context": True,
                "preserve_original_relationships": True,
                "source_immutable_rules": ["Preserve face"],
                "notes": "None"
            },
            "composition": {
                "current_problem": "Clutter",
                "recommended_crop": "Crop background",
                "critical_visible_assets": [],
                "allow_rotation": False,
                "subject_position": "Center",
                "subject_scale": "Prominent",
                "negative_space": "Clean",
                "safe_text_area": None,
                "visual_flow": "Center",
                "hero_bbox": None,
                "hero_asset_ids": []
            },
            "visual_changes": {
                "lighting": "Natural",
                "contrast": "Natural",
                "color": "Natural",
                "background": "Softened",
                "depth_of_field": "Subtle blur",
                "sharpening": "Light",
                "allow_rim_lighting": False
            },
            "typography": {
                "add_text": True,
                "headline": "Test Headline",
                "secondary_text": None,
                "placement": "Top-center",
                "style": "Bold white sans-serif",
                "reason": "Clear communication"
            },
            "allowed_changes": ["Crop"],
            "forbidden_changes": ["Different faces"],
            "forbidden_transformations": ["Rotation"],
            "gemini_prompt": "Edit thumbnail..."
        },
        "created_at": "2026-08-16T12:00:00Z",
        "status": "success"
    }
    pkg_path.write_text(json.dumps(data), encoding="utf-8")
    return pkg_path


def make_mock_gemini_success(src_img: Path):
    def side_effect(*args, **kwargs):
        out_path = kwargs.get("output_image_path")
        if out_path:
            shutil.copy2(src_img, out_path)
            return True, Path(out_path), "Success"
        return True, src_img, "Success"
    return side_effect


# TEST 1 — QWEN CONFIG
def test_qwen_config_promoted_to_8192():
    assert QWEN_DEFAULT_CONTEXT == 8192


# TEST 2 — SINGLE QWEN CALL
@patch("ollama.chat")
def test_single_qwen_call(mock_ollama_chat, dummy_valid_image, tmp_path):
    mock_ollama_chat.return_value = {
        "message": {"content": json.dumps({
            "source": {"title": "T", "primary_subject": "S", "tier1_immutable_assets": ["S"], "tier2_preserve_if_useful": [], "tier3_deemphasized_or_cropped": []},
            "preservation": {"preserve_people": True, "preserve_faces": True, "preserve_identity": True, "preserve_clothing": True, "preserve_main_objects": True, "preserve_vehicles": True, "preserve_scene_context": True, "preserve_original_relationships": True, "source_immutable_rules": ["P"], "notes": "N"},
            "composition": {"current_problem": "P", "recommended_crop": "C", "critical_visible_assets": [], "allow_rotation": False, "subject_position": "C", "subject_scale": "S", "negative_space": "N", "visual_flow": "V"},
            "visual_changes": {"lighting": "L", "contrast": "C", "color": "C", "background": "B", "depth_of_field": "D", "sharpening": "S", "allow_rim_lighting": False},
            "typography": {"add_text": True, "headline": "H", "placement": "P", "style": "Bold white", "reason": "R"},
            "allowed_changes": ["A"], "forbidden_changes": ["F"], "forbidden_transformations": ["T"],
            "gemini_prompt": "You are an expert professional YouTube thumbnail designer..."
        })},
        "total_duration": 1000000000,
        "load_duration": 100000000,
        "prompt_eval_duration": 100000000,
        "eval_duration": 800000000,
        "prompt_eval_count": 1000,
        "eval_count": 500
    }

    qwen_module.generate_gemini_prompt(
        thumbnail_path=dummy_valid_image,
        video_title="Test Video",
        video_id="test_vid",
        force_refresh=True,
        package_dir=tmp_path / "packages"
    )

    assert mock_ollama_chat.call_count == 1
    call_args = mock_ollama_chat.call_args
    assert call_args.kwargs["options"]["num_ctx"] == 8192


# TEST 3 & ASSERTION — QA NOT CALLED IN NORMAL PRODUCTION FLOW
@patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web")
@patch("modules.thumbnail_generation_controller.run_thumbnail_qa")
@patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality")
def test_qa_not_called_in_production_flow(
    mock_creative_qa, mock_tech_qa, mock_gemini_web, dummy_valid_image, dummy_prompt_package, tmp_path
):
    mock_gemini_web.side_effect = make_mock_gemini_success(dummy_valid_image)

    res = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=dummy_valid_image,
        prompt_package_path=dummy_prompt_package,
        generated_dir=tmp_path / "generated",
        qa_dir=tmp_path / "qa",
        enable_qa=False,
    )

    assert res.final_status == "ACCEPT"
    assert mock_tech_qa.call_count == 0
    assert mock_creative_qa.call_count == 0


# TEST 4 — NO QUALITY REJECTION
@patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web")
@patch("modules.thumbnail_generation_controller.run_thumbnail_qa")
@patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality")
def test_no_quality_rejection(
    mock_creative_qa, mock_tech_qa, mock_gemini_web, dummy_valid_image, dummy_prompt_package, tmp_path
):
    mock_gemini_web.side_effect = make_mock_gemini_success(dummy_valid_image)

    res = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=dummy_valid_image,
        prompt_package_path=dummy_prompt_package,
        generated_dir=tmp_path / "generated",
        qa_dir=tmp_path / "qa",
        enable_qa=False,
    )

    assert res.final_status == "ACCEPT"
    assert res.total_attempts == 1


# TEST 5 — NO CREATIVE REGENERATION
@patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web")
def test_no_creative_regeneration(mock_gemini_web, dummy_valid_image, dummy_prompt_package, tmp_path):
    mock_gemini_web.side_effect = make_mock_gemini_success(dummy_valid_image)

    res = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=dummy_valid_image,
        prompt_package_path=dummy_prompt_package,
        generated_dir=tmp_path / "generated",
        qa_dir=tmp_path / "qa",
        max_attempts=3,
        enable_qa=False,
    )

    assert res.final_status == "ACCEPT"
    assert mock_gemini_web.call_count == 1


# TEST 6 — BASIC ARTIFACT VALIDATION (SUCCESS)
@patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web")
def test_basic_artifact_validation_success(mock_gemini_web, dummy_valid_image, dummy_prompt_package, tmp_path):
    mock_gemini_web.side_effect = make_mock_gemini_success(dummy_valid_image)

    res = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=dummy_valid_image,
        prompt_package_path=dummy_prompt_package,
        generated_dir=tmp_path / "generated",
        qa_dir=tmp_path / "qa",
        enable_qa=False,
    )

    assert res.final_status == "ACCEPT"
    assert Path(res.final_image_path).exists()


# TEST 7 — CORRUPT IMAGE FAILURE HANDLING
@patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web")
def test_corrupt_image_artifact_failure(mock_gemini_web, dummy_corrupt_image, dummy_prompt_package, tmp_path):
    mock_gemini_web.side_effect = make_mock_gemini_success(dummy_corrupt_image)

    res = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=dummy_corrupt_image,
        prompt_package_path=dummy_prompt_package,
        generated_dir=tmp_path / "generated",
        qa_dir=tmp_path / "qa",
        enable_qa=False,
    )

    assert res.final_status == "FAIL"


# TEST 8 — MISSING FILE FAILURE HANDLING
@patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web")
def test_missing_file_artifact_failure(mock_gemini_web, dummy_valid_image, dummy_prompt_package, tmp_path):
    mock_gemini_web.return_value = (False, None, "File missing on download")

    res = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=dummy_valid_image,
        prompt_package_path=dummy_prompt_package,
        generated_dir=tmp_path / "generated",
        qa_dir=tmp_path / "qa",
        enable_qa=False,
    )

    assert res.final_status == "FAIL"


# TEST 9 — EXISTING GEMINI LIFECYCLE INTACT
def test_gemini_lifecycle_functions_exist():
    from modules.gemini_browser_automation import (
        cleanup_gemini_thread_ui,
        close_and_cleanup_browser_session,
        validate_downloaded_image,
    )
    assert callable(cleanup_gemini_thread_ui)
    assert callable(close_and_cleanup_browser_session)
    assert callable(validate_downloaded_image)


# TEST 10 — QA MODULE PRESERVATION
def test_qa_modules_preserved():
    assert callable(run_thumbnail_qa)
    assert callable(evaluate_thumbnail_creative_quality)
