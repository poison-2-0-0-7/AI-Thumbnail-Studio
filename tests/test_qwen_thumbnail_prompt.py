"""
test_qwen_thumbnail_prompt.py
==============================

Unit and integration tests for Qwen3-VL multimodal thumbnail prompt generation stage.
All Ollama API calls are mocked for fast, deterministic, offline unit testing.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.config import DEFAULT_PROMPT_PACKAGE_DIR, QWEN_MODEL_NAME, QWEN_PROMPT_VERSION
from modules.models import GeminiPromptPackage, ThumbnailData, VideoMetadata
from modules.qwen_thumbnail_prompt import (
    V4_SYSTEM_PROMPT,
    build_qwen_user_prompt,
    check_ollama_availability,
    extract_gemini_prompt,
    generate_gemini_prompt,
    load_cached_prompt_package,
    process_qwen_prompt,
    save_prompt_package,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_thumbnail(tmp_path: Path) -> Path:
    """Create a temporary valid JPEG thumbnail image."""
    img_path = tmp_path / "test_video_123.jpg"
    img = Image.new("RGB", (1280, 720), color=(100, 150, 200))
    img.save(img_path, format="JPEG")
    return img_path


@pytest.fixture
def sample_metadata() -> VideoMetadata:
    return VideoMetadata(
        video_id="test_video_123",
        title="Bike license trial nepal",
        uploader="Nepal Moto Channel",
        uploader_id="@nepal_moto",
        channel_id="UC_moto_nepal_12345",
        description="A complete guide to passing the bike license trial in Nepal.",
        transcript="First make sure your helmet is secured. Drive through the figure 8 course.",
        tags=["license", "trial", "nepal", "bike"],
        status="success",
    )


@pytest.fixture
def sample_thumbnail_data(sample_metadata: VideoMetadata, tmp_thumbnail: Path) -> ThumbnailData:
    return ThumbnailData(
        metadata=sample_metadata,
        thumbnail_path=str(tmp_thumbnail),
    )


SAMPLE_VALID_GEMINI_PROMPT = (
    "A photorealistic, high-impact 16:9 YouTube thumbnail featuring the primary motorcycle rider "
    "navigating the test course. The motorcycle and rider are reframed prominently in the center-right "
    "with sharp subject separation. Clean bold text overlay 'BIKE LICENSE TRIAL' with supporting text 'NEPAL' "
    "in the upper-left negative space. Professional lighting with vibrant asphalt contrast."
)


# ---------------------------------------------------------------------------
# 1. Ollama Availability & Health Check Tests
# ---------------------------------------------------------------------------


def test_check_ollama_availability_success():
    """Verify check_ollama_availability reports True when server is up and model is present."""
    mock_model = MagicMock()
    mock_model.model = "qwen3-vl:8b-instruct"
    mock_resp = MagicMock()
    mock_resp.models = [mock_model]

    with patch("ollama.list", return_value=mock_resp):
        is_ok, msg = check_ollama_availability("qwen3-vl:8b-instruct")
        assert is_ok is True
        assert "qwen3-vl:8b-instruct" in msg


def test_check_ollama_availability_server_down():
    """Verify check_ollama_availability reports False and actionable message when Ollama is unreachable."""
    with patch("ollama.list", side_effect=ConnectionError("Connection refused")):
        is_ok, msg = check_ollama_availability("qwen3-vl:8b-instruct")
        assert is_ok is False
        assert "Ollama is unreachable" in msg
        assert "ollama serve" in msg


def test_check_ollama_availability_model_missing():
    """Verify check_ollama_availability reports False and pull command when model is missing."""
    mock_model = MagicMock()
    mock_model.model = "llama3:latest"
    mock_resp = MagicMock()
    mock_resp.models = [mock_model]

    with patch("ollama.list", return_value=mock_resp):
        is_ok, msg = check_ollama_availability("qwen3-vl:8b-instruct")
        assert is_ok is False
        assert "not installed in Ollama" in msg
        assert "ollama pull qwen3-vl:8b-instruct" in msg


# ---------------------------------------------------------------------------
# 2. Prompt Building & Extraction Tests
# ---------------------------------------------------------------------------


def test_build_qwen_user_prompt_includes_context(sample_metadata: VideoMetadata):
    """Verify user prompt properly embeds verified title, uploader, tags, and transcript."""
    prompt = build_qwen_user_prompt(
        video_title="Bike license trial nepal",
        video_description=sample_metadata.description,
        transcript=sample_metadata.transcript,
        metadata=sample_metadata,
    )
    assert 'Verified video title:\n"Bike license trial nepal"' in prompt
    assert 'Channel / Creator: "Nepal Moto Channel"' in prompt
    assert "Tags: license, trial, nepal, bike" in prompt
    assert "Verified description excerpt:" in prompt
    assert "Verified transcript excerpt:" in prompt
    assert "GEMINI_PROMPT:" in prompt


def test_extract_gemini_prompt_with_prefix():
    """Verify extract_gemini_prompt extracts text following GEMINI_PROMPT: prefix."""
    raw = f"Here is my director prompt:\n\nGEMINI_PROMPT:\n{SAMPLE_VALID_GEMINI_PROMPT}"
    is_valid, prompt, err = extract_gemini_prompt(raw)
    assert is_valid is True
    assert prompt == SAMPLE_VALID_GEMINI_PROMPT
    assert err is None


def test_extract_gemini_prompt_strips_think_tags():
    """Verify extract_gemini_prompt removes reasoning tokens (<think>...</think>)."""
    raw = f"<think>Analyzing visual composition and contrast...</think>\nGEMINI_PROMPT:\n{SAMPLE_VALID_GEMINI_PROMPT}"
    is_valid, prompt, err = extract_gemini_prompt(raw)
    assert is_valid is True
    assert "<think>" not in prompt
    assert prompt == SAMPLE_VALID_GEMINI_PROMPT


def test_extract_gemini_prompt_strips_code_fences():
    """Verify extract_gemini_prompt removes outer markdown code fences."""
    raw = f"```\nGEMINI_PROMPT:\n{SAMPLE_VALID_GEMINI_PROMPT}\n```"
    is_valid, prompt, err = extract_gemini_prompt(raw)
    assert is_valid is True
    assert prompt == SAMPLE_VALID_GEMINI_PROMPT


def test_extract_gemini_prompt_without_prefix_still_validates():
    """Verify prompt is accepted even if model omitted GEMINI_PROMPT: prefix."""
    raw = SAMPLE_VALID_GEMINI_PROMPT
    is_valid, prompt, err = extract_gemini_prompt(raw)
    assert is_valid is True
    assert prompt == SAMPLE_VALID_GEMINI_PROMPT


def test_extract_gemini_prompt_empty_fails():
    """Verify empty or whitespace response fails cleanly."""
    is_valid, prompt, err = extract_gemini_prompt("   ")
    assert is_valid is False
    assert "Empty response" in err


def test_extract_gemini_prompt_too_short_fails():
    """Verify prompt shorter than minimum length fails."""
    is_valid, prompt, err = extract_gemini_prompt("GEMINI_PROMPT:\nShort prompt.")
    assert is_valid is False
    assert "too short" in err


# ---------------------------------------------------------------------------
# 3. Persistence & Caching Tests
# ---------------------------------------------------------------------------


def test_save_and_load_cached_prompt_package(tmp_path: Path):
    """Verify atomic persistence and cache loading by deterministic video ID."""
    pkg = GeminiPromptPackage(
        video_id="video_abc_123",
        thumbnail_path=str(tmp_path / "thumb.jpg"),
        video_title="Test Video Title",
        model=QWEN_MODEL_NAME,
        prompt_version=QWEN_PROMPT_VERSION,
        gemini_prompt=SAMPLE_VALID_GEMINI_PROMPT,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )

    saved_path = save_prompt_package(pkg, package_dir=tmp_path)
    assert saved_path == tmp_path / "video_abc_123.json"
    assert saved_path.exists()

    # Load from cache
    loaded = load_cached_prompt_package(video_id="video_abc_123", package_dir=tmp_path)
    assert loaded is not None
    assert loaded.video_id == "video_abc_123"
    assert loaded.gemini_prompt == SAMPLE_VALID_GEMINI_PROMPT


def test_cache_miss_on_version_mismatch(tmp_path: Path):
    """Verify cache is bypassed if prompt version differs."""
    pkg = GeminiPromptPackage(
        video_id="video_abc_123",
        thumbnail_path=str(tmp_path / "thumb.jpg"),
        video_title="Test Video Title",
        model=QWEN_MODEL_NAME,
        prompt_version="v3_old",
        gemini_prompt=SAMPLE_VALID_GEMINI_PROMPT,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    save_prompt_package(pkg, package_dir=tmp_path)

    loaded = load_cached_prompt_package(
        video_id="video_abc_123",
        package_dir=tmp_path,
        prompt_version=QWEN_PROMPT_VERSION,  # "v4"
    )
    assert loaded is None


def test_cache_miss_on_corrupt_file(tmp_path: Path):
    """Verify corrupted JSON file in cache returns None without raising."""
    corrupt_file = tmp_path / "corrupt_video.json"
    corrupt_file.write_text("{invalid json content...", encoding="utf-8")

    loaded = load_cached_prompt_package(video_id="corrupt_video", package_dir=tmp_path)
    assert loaded is None


# ---------------------------------------------------------------------------
# 4. End-to-End generate_gemini_prompt Mocked Execution Tests
# ---------------------------------------------------------------------------


def test_generate_gemini_prompt_success(tmp_thumbnail: Path, tmp_path: Path, sample_metadata: VideoMetadata):
    """Verify generate_gemini_prompt executes successfully with mocked Ollama chat."""
    mock_ollama_resp = {
        "message": {
            "content": f"GEMINI_PROMPT:\n{SAMPLE_VALID_GEMINI_PROMPT}"
        }
    }

    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", return_value=mock_ollama_resp) as mock_chat:

        pkg = generate_gemini_prompt(
            thumbnail_path=tmp_thumbnail,
            video_title="Bike license trial nepal",
            video_description=sample_metadata.description,
            transcript=sample_metadata.transcript,
            metadata=sample_metadata,
            package_dir=tmp_path,
        )

        assert pkg.status == "success"
        assert pkg.gemini_prompt == SAMPLE_VALID_GEMINI_PROMPT
        assert pkg.video_id == "test_video_123"
        assert pkg.model == QWEN_MODEL_NAME
        assert pkg.prompt_version == QWEN_PROMPT_VERSION
        assert (tmp_path / "test_video_123.json").exists()

        # Check ollama.chat invocation arguments
        mock_chat.assert_called_once()
        call_kwargs = mock_chat.call_args.kwargs
        assert call_kwargs["model"] == QWEN_MODEL_NAME
        assert len(call_kwargs["messages"]) == 2
        assert call_kwargs["messages"][0]["role"] == "system"
        assert call_kwargs["messages"][1]["role"] == "user"
        assert "images" in call_kwargs["messages"][1]


def test_generate_gemini_prompt_uses_cache(tmp_thumbnail: Path, tmp_path: Path):
    """Verify subsequent call reuses cached package without calling Ollama."""
    pkg = GeminiPromptPackage(
        video_id="cached_video_id",
        thumbnail_path=str(tmp_thumbnail),
        video_title="Cached Video",
        model=QWEN_MODEL_NAME,
        prompt_version=QWEN_PROMPT_VERSION,
        gemini_prompt=SAMPLE_VALID_GEMINI_PROMPT,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    save_prompt_package(pkg, package_dir=tmp_path)

    with patch("ollama.chat") as mock_chat:
        res = generate_gemini_prompt(
            thumbnail_path=tmp_thumbnail,
            video_title="Cached Video",
            video_id="cached_video_id",
            package_dir=tmp_path,
            force_refresh=False,
        )
        assert res.status == "success"
        assert res.gemini_prompt == SAMPLE_VALID_GEMINI_PROMPT
        mock_chat.assert_not_called()


def test_generate_gemini_prompt_force_refresh_bypasses_cache(tmp_thumbnail: Path, tmp_path: Path):
    """Verify force_refresh=True forces Ollama re-execution even if cache exists."""
    pkg = GeminiPromptPackage(
        video_id="cached_video_id",
        thumbnail_path=str(tmp_thumbnail),
        video_title="Cached Video",
        model=QWEN_MODEL_NAME,
        prompt_version=QWEN_PROMPT_VERSION,
        gemini_prompt="Old prompt that should be refreshed",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    save_prompt_package(pkg, package_dir=tmp_path)

    new_prompt = SAMPLE_VALID_GEMINI_PROMPT + " (regenerated)"
    mock_ollama_resp = {"message": {"content": f"GEMINI_PROMPT:\n{new_prompt}"}}

    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", return_value=mock_ollama_resp) as mock_chat:

        res = generate_gemini_prompt(
            thumbnail_path=tmp_thumbnail,
            video_title="Cached Video",
            video_id="cached_video_id",
            package_dir=tmp_path,
            force_refresh=True,
        )
        assert res.status == "success"
        assert res.gemini_prompt == new_prompt
        mock_chat.assert_called_once()


def test_generate_gemini_prompt_missing_thumbnail_fails_cleanly(tmp_path: Path):
    """Verify missing thumbnail file returns error package without raising."""
    non_existent = tmp_path / "does_not_exist.jpg"
    res = generate_gemini_prompt(
        thumbnail_path=non_existent,
        video_title="Missing Image Video",
        video_id="missing_vid",
        package_dir=tmp_path,
    )
    assert res.status == "error"
    assert "Thumbnail image not found" in res.error_message


def test_generate_gemini_prompt_ollama_error_fails_cleanly(tmp_thumbnail: Path, tmp_path: Path):
    """Verify Ollama runtime exception returns error package without crashing caller."""
    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", side_effect=RuntimeError("Ollama CUDA out of memory")):

        res = generate_gemini_prompt(
            thumbnail_path=tmp_thumbnail,
            video_title="Error Video",
            video_id="err_vid",
            package_dir=tmp_path,
        )
        assert res.status == "error"
        assert "Ollama CUDA out of memory" in res.error_message


def test_process_qwen_prompt_bridge(sample_thumbnail_data: ThumbnailData, tmp_path: Path):
    """Verify process_qwen_prompt correctly bridges ThumbnailData to generate_gemini_prompt."""
    mock_ollama_resp = {"message": {"content": f"GEMINI_PROMPT:\n{SAMPLE_VALID_GEMINI_PROMPT}"}}

    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", return_value=mock_ollama_resp):

        res = process_qwen_prompt(sample_thumbnail_data, package_dir=tmp_path)
        assert res.status == "success"
        assert res.video_id == "test_video_123"
        assert res.gemini_prompt == SAMPLE_VALID_GEMINI_PROMPT
