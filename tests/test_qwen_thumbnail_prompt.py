"""
test_qwen_thumbnail_prompt.py
==============================

Unit and integration tests for Qwen3-VL multimodal thumbnail prompt generation stage (Phase 1.1).
Validates source fidelity, critical visible asset retention, no rotation/rim-lighting defaults,
contradiction prevention, structured RedesignBlueprint extraction, and deterministic prompt compilation.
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
from modules.models import (
    CompositionRedesign,
    GeminiPromptPackage,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    ThumbnailData,
    TypographyPlan,
    VideoMetadata,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import (
    BLUEPRINT_SYSTEM_PROMPT,
    V4_SYSTEM_PROMPT,
    build_qwen_user_prompt,
    check_ollama_availability,
    compile_gemini_prompt_from_blueprint,
    extract_gemini_prompt,
    extract_redesign_blueprint,
    generate_gemini_prompt,
    load_cached_prompt_package,
    process_qwen_prompt,
    save_prompt_package,
)


# ---------------------------------------------------------------------------
# Fixtures & Sample Blueprint Data (Phase 1.1 Hardened)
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


SAMPLE_VALID_BLUEPRINT_DICT = {
    "schema_version": "1.1",
    "source": {
        "title": "Bike license trial nepal",
        "thumbnail_type": "real_life_action",
        "primary_subject": "Woman wearing safety helmet riding motorcycle on driving test course",
        "secondary_subjects": ["Distant test proctor standing near course perimeter"],
        "important_objects": ["Orange traffic cones marking test boundary", "Yellow painted circular road markings"],
        "important_environment": ["Paved outdoor asphalt driving test center in Nepal", "Faint trees and fence in distant background"],
        "tier1_immutable_assets": [
            "Woman rider face and body",
            "Black motorcycle",
            "Orange traffic cones",
            "Yellow circular painted road marking"
        ],
        "tier2_preserve_if_useful": [
            "Distant test proctor standing near course perimeter",
            "Faint trees and fence in distant background"
        ],
        "tier3_deemphasized_or_cropped": [
            "Excess empty asphalt foreground",
            "Distracting perimeter spectators and distant clutter"
        ],
        "existing_text": None,
        "uncertainties": [],
    },
    "preservation": {
        "preserve_people": True,
        "preserve_faces": True,
        "preserve_identity": True,
        "preserve_clothing": True,
        "preserve_main_objects": True,
        "preserve_vehicles": True,
        "preserve_scene_context": True,
        "preserve_original_relationships": True,
        "source_immutable_rules": [
            "Keep exact people, skin tones, and facial identities unchanged",
            "Keep exact vehicle make, model, and key parts unchanged"
        ],
        "notes": "Keep rider facial features and motorcycle make unchanged",
    },
    "composition": {
        "current_problem": "Rider and motorcycle are small and centered in an expanse of empty pavement",
        "recommended_crop": "Reframe to enlarge subject while strictly keeping rider, motorcycle, and cones visible",
        "critical_visible_assets": [
            "rider",
            "rider face",
            "motorcycle",
            "traffic cones",
            "yellow course marking"
        ],
        "allow_rotation": False,
        "subject_position": "Center-right third",
        "subject_scale": "Prominent focal subject occupying significant frame height",
        "negative_space": "Top-left area over softened asphalt and distant fence",
        "safe_text_area": "Top-left negative space above course marking",
        "visual_flow": "Leading line from yellow circle curving into motorcycle wheels then up to rider helmet",
    },
    "visual_changes": {
        "lighting": "Natural exposure lift on rider face, helmet, and visible motorcycle parts",
        "contrast": "Elevate natural subject contrast against background asphalt",
        "color": "Natural color grading boosting saturation on orange cones and yellow test lines",
        "background": "Subtle background softening and darkening of distant perimeter clutter",
        "depth_of_field": "Natural depth separation blurring background beyond 15 meters",
        "sharpening": "Enhance texture clarity on visible motorcycle frame and rider jacket",
        "allow_rim_lighting": False,
    },
    "typography": {
        "add_text": True,
        "headline": "BIKE LICENSE TRIAL",
        "secondary_text": "NEPAL",
        "placement": "Top-left negative space",
        "style": "Ultra-bold sans-serif, white text with dark drop shadow",
        "reason": "Clarifies the exact high-stakes driving test event for mobile viewers",
    },
    "allowed_changes": [
        "Crop and reframe without removing critical visible assets",
        "Natural exposure and contrast adjustment",
        "Natural color grading optimized for mobile",
        "Subtle background softening and depth separation"
    ],
    "forbidden_changes": [
        "different faces or identities",
        "different people or bodies",
        "different clothing",
        "different main vehicle",
        "invented objects, props, or events",
        "unsupported clickbait claims",
        "cartoon or CGI styling"
    ],
    "forbidden_transformations": [
        "image rotation or tilt",
        "artificial rim lighting or glowing outlines",
        "face regeneration or beautification",
        "recreating the scene from scratch"
    ],
    "gemini_prompt": "",
}

SAMPLE_VALID_BLUEPRINT_JSON = json.dumps(SAMPLE_VALID_BLUEPRINT_DICT, indent=2)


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
# 2. User Prompt Construction & Context Embedding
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
    assert "THUMBNAIL REDESIGN BLUEPRINT" in prompt
    assert "PRESERVATION OVERRIDES COMPOSITION" in prompt
    assert "CRITICAL VISIBLE ASSETS" in prompt


# ---------------------------------------------------------------------------
# 3. Phase 1.1 Hardened Fidelity & Contradiction Tests
# ---------------------------------------------------------------------------


def test_critical_assets_cannot_be_removed_by_crop():
    """1. Critical assets are tracked and cannot be removed by contradictory crop instructions."""
    data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    data["composition"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["composition"])
    data["composition"]["critical_visible_assets"] = ["rider", "rider face", "motorcycle"]
    data["composition"]["recommended_crop"] = "Crop from bottom third to top of head height removing face"

    is_valid, bp, err = extract_redesign_blueprint(json.dumps(data))
    assert is_valid is False
    assert bp is None
    assert "removes or cuts off face" in err.lower() or "contradiction" in err.lower()


def test_rotation_not_allowed_by_default():
    """2. Rotation is not allowed by default (allow_rotation=False), and rotation in allowed_changes is rejected."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    assert bp.composition.allow_rotation is False
    assert "rotation" not in [c.lower() for c in bp.allowed_changes]

    # Attempting to allow rotation when allow_rotation=False must raise contradiction
    bad_data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    bad_data["allowed_changes"] = ["Reframing via crop and rotation"]
    is_valid, _, err = extract_redesign_blueprint(json.dumps(bad_data))
    assert is_valid is False
    assert "rotation is forbidden" in err.lower()


def test_unsupported_visual_details_not_inserted():
    """3. Verify blueprint and compiled prompt do not contain unverified details like helmet visor."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    prompt = compile_gemini_prompt_from_blueprint(bp)
    assert "helmet visor" not in prompt.lower()
    assert "helmet visor" not in bp.visual_changes.sharpening.lower()


def test_rim_lighting_forbidden_by_default():
    """4. Rim lighting is disabled by default and rejected if included in allowed_changes."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    assert bp.visual_changes.allow_rim_lighting is False
    prompt = compile_gemini_prompt_from_blueprint(bp)
    assert "rim lighting" not in prompt.lower() or "artificial rim lighting" in prompt.lower()

    # Attempting to allow rim lighting when allow_rim_lighting=False must fail
    bad_data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    bad_data["allowed_changes"] = ["Add subtle rim lighting around rider"]
    is_valid, _, err = extract_redesign_blueprint(json.dumps(bad_data))
    assert is_valid is False
    assert "rim lighting is forbidden" in err.lower()


def test_gemini_prompt_contains_immutable_source_rules():
    """5. Gemini prompt contains authoritative photographic edit and identity preservation rules."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    prompt = compile_gemini_prompt_from_blueprint(bp)

    assert "1. TASK: Create a professionally art-directed YouTube thumbnail" in prompt
    assert "2. SOURCE TRUTH:" in prompt
    assert "authoritative visual reference for all real people, faces" in prompt
    assert "7. PRESERVATION:" in prompt


def test_gemini_prompt_contains_critical_visible_assets():
    """6. Gemini prompt contains explicit Tier-1 assets list and composition redesign."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    prompt = compile_gemini_prompt_from_blueprint(bp)

    assert "7. PRESERVATION:" in prompt
    assert "Black motorcycle" in prompt or "motorcycle" in prompt
    assert "4. COMPOSITION:" in prompt


def test_gemini_prompt_contains_forbidden_transformations():
    """7. Gemini prompt explicitly lists canvas and preservation constraints."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    prompt = compile_gemini_prompt_from_blueprint(bp)

    assert "7. PRESERVATION:" in prompt
    assert "Do not replace, redraw, or invent" in prompt
    assert "8. FINAL CANVAS:" in prompt
    assert "Mandatory 16:9 LANDSCAPE composition" in prompt


def test_typography_cannot_cover_critical_assets():
    """8. Typography instructions forbid covering faces/actions and check safe text area."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    prompt = compile_gemini_prompt_from_blueprint(bp)

    assert "6. TYPOGRAPHY:" in prompt
    assert "Never cover faces, primary action, or Tier-1 assets" in prompt
    assert bp.composition.safe_text_area is not None


def test_contradictory_preservation_composition_rejected():
    """9. Contradictory vehicle removal vs preservation is rejected."""
    bad_data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    bad_data["composition"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["composition"])
    bad_data["composition"]["recommended_crop"] = "Crop out motorcycle completely"

    is_valid, _, err = extract_redesign_blueprint(json.dumps(bad_data))
    assert is_valid is False
    assert "removes primary vehicle" in err.lower() or "contradiction" in err.lower()


def test_tier1_immutable_assets_cannot_be_cropped():
    """Tier 1 immutable assets cannot be removed by crop instructions."""
    bad_data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    bad_data["source"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["source"])
    bad_data["source"]["tier1_immutable_assets"] = ["motorcycle", "rider face"]
    bad_data["composition"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["composition"])
    bad_data["composition"]["recommended_crop"] = "Remove motorcycle to focus on helmet"

    is_valid, _, err = extract_redesign_blueprint(json.dumps(bad_data))
    assert is_valid is False
    assert "removes" in err.lower() or "contradiction" in err.lower()


def test_tier2_and_tier3_can_be_deemphasized():
    """Tier 2 and Tier 3 assets can be de-emphasized or cropped to improve composition."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    assert len(bp.source.tier1_immutable_assets) == 4
    assert len(bp.source.tier2_preserve_if_useful) == 2
    assert len(bp.source.tier3_deemphasized_or_cropped) == 2

    prompt = compile_gemini_prompt_from_blueprint(bp)
    assert "7. PRESERVATION:" in prompt
    assert "5. BACKGROUND & DEPTH:" in prompt


def test_gemini_prompt_contains_source_asset_priority_tiers():
    """Gemini prompt reflects tier hierarchy with strict Tier 1 preservation."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    prompt = compile_gemini_prompt_from_blueprint(bp)

    assert "7. PRESERVATION:" in prompt
    assert "Black motorcycle" in prompt
    assert "8. FINAL CANVAS:" in prompt


# ---------------------------------------------------------------------------
# 4. Structured JSON Parsing & Extraction Tests
# ---------------------------------------------------------------------------


def test_extract_redesign_blueprint_valid_json():
    """10. Valid Qwen JSON parsing succeeds and constructs typed RedesignBlueprint."""
    is_valid, bp, err = extract_redesign_blueprint(SAMPLE_VALID_BLUEPRINT_JSON)
    assert is_valid is True
    assert bp is not None
    assert err is None
    assert bp.schema_version == "1.1"
    assert bp.source.title == "Bike license trial nepal"
    assert bp.source.primary_subject.startswith("Woman wearing safety helmet")
    assert bp.preservation.preserve_people is True
    assert bp.composition.subject_position == "Center-right third"
    assert bp.composition.allow_rotation is False
    assert bp.visual_changes.allow_rim_lighting is False
    assert bp.typography.add_text is True
    assert bp.typography.headline == "BIKE LICENSE TRIAL"
    assert len(bp.gemini_prompt) > 50


def test_extract_redesign_blueprint_markdown_fences():
    """JSON wrapped in markdown fences parses cleanly."""
    wrapped_json_tag = f"```json\n{SAMPLE_VALID_BLUEPRINT_JSON}\n```"
    is_valid1, bp1, err1 = extract_redesign_blueprint(wrapped_json_tag)
    assert is_valid1 is True
    assert bp1 is not None
    assert bp1.source.title == "Bike license trial nepal"

    wrapped_no_tag = f"```\n{SAMPLE_VALID_BLUEPRINT_JSON}\n```"
    is_valid2, bp2, err2 = extract_redesign_blueprint(wrapped_no_tag)
    assert is_valid2 is True
    assert bp2 is not None


def test_extract_redesign_blueprint_explanatory_text():
    """JSON surrounded by explanatory text and thinking tags parses successfully."""
    raw = (
        "<think>Analyzing thumbnail image composition and subject hierarchy...</think>\n"
        "Here is the structured thumbnail redesign blueprint for the bike license trial video:\n\n"
        f"```json\n{SAMPLE_VALID_BLUEPRINT_JSON}\n```\n\n"
        "Let me know if you would like me to adjust any preservation parameters!"
    )
    is_valid, bp, err = extract_redesign_blueprint(raw)
    assert is_valid is True
    assert bp is not None


def test_extract_redesign_blueprint_missing_required_fields_fails():
    """Missing required fields in JSON fails validation cleanly without creating fake data."""
    incomplete_json = json.dumps({
        "schema_version": "1.1",
        "source": {
            "title": "Incomplete Video"
        },
    })
    is_valid, bp, err = extract_redesign_blueprint(incomplete_json)
    assert is_valid is False
    assert bp is None
    assert "validation error" in err.lower() or "missing" in err.lower()


def test_extract_redesign_blueprint_malformed_json_fails():
    """Malformed/truncated JSON syntax fails cleanly with descriptive error."""
    malformed = '{"schema_version": "1.1", "source": {"title": "Test", "primary_subject": '
    is_valid, bp, err = extract_redesign_blueprint(malformed)
    assert is_valid is False
    assert bp is None
    assert "JSON decode error" in err or "validation error" in err.lower()


def test_extract_redesign_blueprint_empty_fails():
    """Empty or whitespace Qwen response fails cleanly."""
    for empty_val in ["", "   \n\t  ", None]:
        is_valid, bp, err = extract_redesign_blueprint(empty_val)
        assert is_valid is False
        assert bp is None
        assert "Empty response" in err


# ---------------------------------------------------------------------------
# 5. Persistence & Cache Round-Trip (11. Prompt Package Tests)
# ---------------------------------------------------------------------------


def test_save_and_load_cached_prompt_package_with_blueprint(tmp_path: Path):
    """11. Verify atomic persistence and cache loading of GeminiPromptPackage with structured blueprint."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    compiled_prompt = compile_gemini_prompt_from_blueprint(bp)
    bp = bp.model_copy(update={"gemini_prompt": compiled_prompt})

    pkg = GeminiPromptPackage(
        video_id="video_abc_123",
        thumbnail_path=str(tmp_path / "thumb.jpg"),
        video_title="Bike license trial nepal",
        model=QWEN_MODEL_NAME,
        prompt_version=QWEN_PROMPT_VERSION,
        gemini_prompt=bp.gemini_prompt,
        blueprint=bp,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )

    saved_path = save_prompt_package(pkg, package_dir=tmp_path)
    assert saved_path == tmp_path / "video_abc_123.json"
    assert saved_path.exists()

    # Verify JSON content on disk includes structured blueprint
    disk_data = json.loads(saved_path.read_text(encoding="utf-8"))
    assert "blueprint" in disk_data
    assert disk_data["blueprint"]["source"]["title"] == "Bike license trial nepal"
    assert disk_data["blueprint"]["preservation"]["preserve_people"] is True
    assert disk_data["blueprint"]["composition"]["allow_rotation"] is False

    # Load from cache
    loaded = load_cached_prompt_package(video_id="video_abc_123", package_dir=tmp_path)
    assert loaded is not None
    assert loaded.video_id == "video_abc_123"
    assert loaded.blueprint is not None
    assert loaded.blueprint.source.title == "Bike license trial nepal"
    assert loaded.gemini_prompt == bp.gemini_prompt


def test_cache_miss_on_version_mismatch(tmp_path: Path):
    """Verify cache is bypassed if prompt version differs."""
    pkg = GeminiPromptPackage(
        video_id="video_abc_123",
        thumbnail_path=str(tmp_path / "thumb.jpg"),
        video_title="Test Video Title",
        model=QWEN_MODEL_NAME,
        prompt_version="v4_old",
        gemini_prompt=SAMPLE_VALID_BLUEPRINT_DICT["gemini_prompt"] or "Test prompt with sufficient length for validation",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    save_prompt_package(pkg, package_dir=tmp_path)

    loaded = load_cached_prompt_package(
        video_id="video_abc_123",
        package_dir=tmp_path,
        prompt_version=QWEN_PROMPT_VERSION,
    )
    assert loaded is None


def test_cache_miss_on_corrupt_file(tmp_path: Path):
    """Verify corrupted JSON file in cache returns None without raising."""
    corrupt_file = tmp_path / "corrupt_video.json"
    corrupt_file.write_text("{invalid json content...", encoding="utf-8")

    loaded = load_cached_prompt_package(video_id="corrupt_video", package_dir=tmp_path)
    assert loaded is None


# ---------------------------------------------------------------------------
# 6. End-to-End Mocked Inference & Pipeline Bridge (12. Compatibility)
# ---------------------------------------------------------------------------


def test_generate_gemini_prompt_success(tmp_thumbnail: Path, tmp_path: Path, sample_metadata: VideoMetadata):
    """Verify generate_gemini_prompt executes successfully with mocked Ollama chat returning blueprint JSON."""
    mock_ollama_resp = {
        "message": {
            "content": f"```json\n{SAMPLE_VALID_BLUEPRINT_JSON}\n```"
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
        assert "You are an expert professional YouTube thumbnail designer." in pkg.gemini_prompt
        assert pkg.video_id == "test_video_123"
        assert pkg.model == QWEN_MODEL_NAME
        assert pkg.prompt_version == QWEN_PROMPT_VERSION
        assert pkg.blueprint is not None
        assert pkg.blueprint.source.title == "Bike license trial nepal"
        assert (tmp_path / "test_video_123.json").exists()

        mock_chat.assert_called_once()


def test_generate_gemini_prompt_uses_cache(tmp_thumbnail: Path, tmp_path: Path):
    """Verify subsequent call reuses cached package without calling Ollama."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    compiled_prompt = compile_gemini_prompt_from_blueprint(bp)
    bp = bp.model_copy(update={"gemini_prompt": compiled_prompt})

    pkg = GeminiPromptPackage(
        video_id="cached_video_id",
        thumbnail_path=str(tmp_thumbnail),
        video_title="Cached Video",
        model=QWEN_MODEL_NAME,
        prompt_version=QWEN_PROMPT_VERSION,
        gemini_prompt=bp.gemini_prompt,
        blueprint=bp,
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
        assert res.gemini_prompt == bp.gemini_prompt
        assert res.blueprint is not None
        mock_chat.assert_not_called()


def test_generate_gemini_prompt_force_refresh_bypasses_cache(tmp_thumbnail: Path, tmp_path: Path):
    """Verify force_refresh=True forces Ollama re-execution even if cache exists."""
    bp = RedesignBlueprint.model_validate(SAMPLE_VALID_BLUEPRINT_DICT)
    compiled_prompt = compile_gemini_prompt_from_blueprint(bp)
    bp = bp.model_copy(update={"gemini_prompt": compiled_prompt})

    pkg = GeminiPromptPackage(
        video_id="cached_video_id",
        thumbnail_path=str(tmp_thumbnail),
        video_title="Cached Video",
        model=QWEN_MODEL_NAME,
        prompt_version=QWEN_PROMPT_VERSION,
        gemini_prompt="Old prompt that should be refreshed",
        blueprint=bp,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )
    save_prompt_package(pkg, package_dir=tmp_path)

    mock_ollama_resp = {"message": {"content": SAMPLE_VALID_BLUEPRINT_JSON}}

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
        assert "You are an expert professional YouTube thumbnail designer." in res.gemini_prompt
        assert res.blueprint is not None
        mock_chat.assert_called_once()


def test_process_qwen_prompt_bridge(sample_thumbnail_data: ThumbnailData, tmp_path: Path):
    """12. Pipeline compatibility: verify process_qwen_prompt bridges ThumbnailData to prompt package with blueprint."""
    mock_ollama_resp = {"message": {"content": SAMPLE_VALID_BLUEPRINT_JSON}}

    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", return_value=mock_ollama_resp):

        res = process_qwen_prompt(sample_thumbnail_data, package_dir=tmp_path)
        assert res.status == "success"
        assert res.video_id == "test_video_123"
        assert "You are an expert professional YouTube thumbnail designer." in res.gemini_prompt
        assert res.blueprint is not None

        assert res.blueprint.source.title == "Bike license trial nepal"
        assert res.blueprint.preservation.preserve_people is True
        assert res.blueprint.composition.allow_rotation is False


# ---------------------------------------------------------------------------
# 7. Robust JSON Extraction & Repair Tests (Phase 6.2.2)
# ---------------------------------------------------------------------------


def test_extract_redesign_blueprint_unescaped_literal_newlines():
    """Verify extraction handles literal unescaped newlines inside strings without JSONDecodeError."""
    raw = (
        '{\n'
        '  "schema_version": "1.1",\n'
        '  "source": {\n'
        '    "title": "Bike license trial in Nepal",\n'
        '    "thumbnail_type": "real_life_action",\n'
        '    "primary_subject": "Woman wearing safety helmet\nriding motorcycle on course",\n'
        '    "secondary_subjects": [],\n'
        '    "important_objects": ["Cones"],\n'
        '    "important_environment": ["Outdoor test center"],\n'
        '    "tier1_immutable_assets": ["Woman rider", "Black motorcycle"],\n'
        '    "tier2_preserve_if_useful": [],\n'
        '    "tier3_deemphasized_or_cropped": ["Excess pavement"],\n'
        '    "existing_text": null,\n'
        '    "uncertainties": []\n'
        '  },\n'
        '  "preservation": {\n'
        '    "preserve_people": true,\n'
        '    "preserve_faces": true,\n'
        '    "preserve_identity": true,\n'
        '    "preserve_clothing": true,\n'
        '    "preserve_main_objects": true,\n'
        '    "preserve_vehicles": true,\n'
        '    "preserve_scene_context": true,\n'
        '    "preserve_original_relationships": true,\n'
        '    "source_immutable_rules": ["Keep exact person"],\n'
        '    "notes": "Keep rider\nand motorcycle unchanged"\n'
        '  },\n'
        '  "composition": {\n'
        '    "current_problem": "Wide shot with dead space",\n'
        '    "recommended_crop": "Tighten frame on rider and bike",\n'
        '    "critical_visible_assets": ["Woman rider", "Black motorcycle"],\n'
        '    "allow_rotation": false,\n'
        '    "subject_position": "Center",\n'
        '    "subject_scale": "Hero scale",\n'
        '    "negative_space": "Top right",\n'
        '    "safe_text_area": "Top right",\n'
        '    "visual_flow": "Left to right"\n'
        '  },\n'
        '  "visual_changes": {\n'
        '    "lighting": "Natural daylight",\n'
        '    "contrast": "Crisp",\n'
        '    "color": "Vibrant",\n'
        '    "background": "Soft blur",\n'
        '    "depth_of_field": "Natural",\n'
        '    "sharpening": "Sharp",\n'
        '    "allow_rim_lighting": false\n'
        '  },\n'
        '  "typography": {\n'
        '    "add_text": true,\n'
        '    "headline": "BIKE LICENSE TRIAL",\n'
        '    "placement": "Top right"\n'
        '  },\n'
        '  "allowed_changes": ["Tighten frame"],\n'
        '  "forbidden_changes": ["No AI faces"],\n'
        '  "forbidden_transformations": ["different motorcycle"],\n'
        '  "gemini_prompt": "Complete prompt for editing"\n'
        '}'
    )
    is_valid, bp, err = extract_redesign_blueprint(raw)
    assert is_valid is True
    assert bp is not None
    assert "Woman wearing safety helmet" in bp.source.primary_subject


def test_extract_redesign_blueprint_trailing_commas():
    """Verify extraction handles trailing commas before closing braces and brackets."""
    raw = (
        '{\n'
        '  "schema_version": "1.1",\n'
        '  "source": {\n'
        '    "title": "Bike license trial in Nepal",\n'
        '    "thumbnail_type": "real_life_action",\n'
        '    "primary_subject": "Woman riding motorcycle",\n'
        '    "secondary_subjects": [],\n'
        '    "important_objects": ["Cones", "Markers",],\n'
        '    "important_environment": ["Outdoor test center",],\n'
        '    "tier1_immutable_assets": ["Woman rider", "Black motorcycle",],\n'
        '    "tier2_preserve_if_useful": [],\n'
        '    "tier3_deemphasized_or_cropped": [],\n'
        '    "existing_text": null,\n'
        '    "uncertainties": [],\n'
        '  },\n'
        '  "preservation": {\n'
        '    "preserve_people": true,\n'
        '    "preserve_faces": true,\n'
        '    "preserve_identity": true,\n'
        '    "preserve_clothing": true,\n'
        '    "preserve_main_objects": true,\n'
        '    "preserve_vehicles": true,\n'
        '    "preserve_scene_context": true,\n'
        '    "preserve_original_relationships": true,\n'
        '    "source_immutable_rules": ["Keep exact person",],\n'
        '    "notes": "Keep unchanged",\n'
        '  },\n'
        '  "composition": {\n'
        '    "current_problem": "Wide shot",\n'
        '    "recommended_crop": "Tighten frame",\n'
        '    "critical_visible_assets": ["Woman rider", "Black motorcycle",],\n'
        '    "allow_rotation": false,\n'
        '    "subject_position": "Center",\n'
        '    "subject_scale": "Hero scale",\n'
        '    "negative_space": "Top right",\n'
        '    "safe_text_area": "Top right",\n'
        '    "visual_flow": "Left to right",\n'
        '  },\n'
        '  "visual_changes": {\n'
        '    "lighting": "Natural daylight",\n'
        '    "contrast": "Crisp",\n'
        '    "color": "Vibrant",\n'
        '    "background": "Soft blur",\n'
        '    "depth_of_field": "Natural",\n'
        '    "sharpening": "Sharp",\n'
        '    "allow_rim_lighting": false,\n'
        '  },\n'
        '  "typography": {\n'
        '    "add_text": true,\n'
        '    "headline": "BIKE LICENSE TRIAL",\n'
        '    "placement": "Top right",\n'
        '  },\n'
        '  "allowed_changes": ["Tighten frame",],\n'
        '  "forbidden_changes": ["No AI faces",],\n'
        '  "forbidden_transformations": ["different motorcycle",],\n'
        '  "gemini_prompt": "Complete prompt for editing",\n'
        '}'
    )
    is_valid, bp, err = extract_redesign_blueprint(raw)
    assert is_valid is True
    assert bp is not None
    assert bp.source.title == "Bike license trial in Nepal"


def test_extract_redesign_blueprint_comments_and_smart_quotes():
    """Verify extraction handles single/multi-line comments and smart curly quotes."""
    raw = (
        '{\n'
        '  // Schema header\n'
        '  "schema_version": "1.1",\n'
        '  /* Source details */\n'
        '  "source": {\n'
        '    "title": “Bike license trial in Nepal”,\n'
        '    "thumbnail_type": "real_life_action",\n'
        '    "primary_subject": "Woman riding motorcycle",\n'
        '    "secondary_subjects": [],\n'
        '    "important_objects": ["Cones"],\n'
        '    "important_environment": ["Outdoor test center"],\n'
        '    "tier1_immutable_assets": ["Woman rider", "Black motorcycle"],\n'
        '    "tier2_preserve_if_useful": [],\n'
        '    "tier3_deemphasized_or_cropped": [],\n'
        '    "existing_text": null,\n'
        '    "uncertainties": []\n'
        '  },\n'
        '  "preservation": {\n'
        '    "preserve_people": true,\n'
        '    "preserve_faces": true,\n'
        '    "preserve_identity": true,\n'
        '    "preserve_clothing": true,\n'
        '    "preserve_main_objects": true,\n'
        '    "preserve_vehicles": true,\n'
        '    "preserve_scene_context": true,\n'
        '    "preserve_original_relationships": true,\n'
        '    "source_immutable_rules": ["Keep exact person"],\n'
        '    "notes": "Keep unchanged"\n'
        '  },\n'
        '  "composition": {\n'
        '    "current_problem": "Wide shot",\n'
        '    "recommended_crop": "Tighten frame",\n'
        '    "critical_visible_assets": ["Woman rider", "Black motorcycle"],\n'
        '    "allow_rotation": false,\n'
        '    "subject_position": "Center",\n'
        '    "subject_scale": "Hero scale",\n'
        '    "negative_space": "Top right",\n'
        '    "safe_text_area": "Top right",\n'
        '    "visual_flow": "Left to right"\n'
        '  },\n'
        '  "visual_changes": {\n'
        '    "lighting": "Natural daylight",\n'
        '    "contrast": "Crisp",\n'
        '    "color": "Vibrant",\n'
        '    "background": "Soft blur",\n'
        '    "depth_of_field": "Natural",\n'
        '    "sharpening": "Sharp",\n'
        '    "allow_rim_lighting": false\n'
        '  },\n'
        '  "typography": {\n'
        '    "add_text": true,\n'
        '    "headline": "BIKE LICENSE TRIAL",\n'
        '    "placement": "Top right"\n'
        '  },\n'
        '  "allowed_changes": ["Tighten frame"],\n'
        '  "forbidden_changes": ["No AI faces"],\n'
        '  "forbidden_transformations": ["different motorcycle"],\n'
        '  "gemini_prompt": "Complete prompt for editing"\n'
        '}'
    )
    is_valid, bp, err = extract_redesign_blueprint(raw)
    assert is_valid is True
    assert bp is not None
    assert bp.source.title == "Bike license trial in Nepal"


# ---------------------------------------------------------------------------
# 8. Schema Conformance & Bounded Retry Tests (Phase 6.2.2.2)
# ---------------------------------------------------------------------------


def test_typography_style_string_passes():
    """1. typography.style as a plain string passes strict schema validation."""
    data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    data["typography"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["typography"])
    data["typography"]["style"] = "Bold sans-serif, white text with black drop shadow"

    is_valid, bp, err = extract_redesign_blueprint(json.dumps(data))
    assert is_valid is True
    assert bp is not None
    assert bp.typography.style == "Bold sans-serif, white text with black drop shadow"


def test_typography_style_object_fails_validation():
    """2. typography.style as a dictionary/object fails strict schema validation without auto-coercion."""
    data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    data["typography"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["typography"])
    data["typography"]["style"] = {
        "font": "Bold sans-serif",
        "color": "white",
        "effect": "shadow to enhance readability",
    }

    is_valid, bp, err = extract_redesign_blueprint(json.dumps(data))
    assert is_valid is False
    assert bp is None
    assert "validation error" in err.lower() or "string" in err.lower()


def test_generate_gemini_prompt_retries_on_schema_error_and_succeeds(
    tmp_thumbnail: Path, tmp_path: Path, sample_metadata: VideoMetadata
):
    """3 & 4. Invalid schema on 1st attempt triggers bounded Qwen retry; 2nd attempt valid string succeeds."""
    bad_data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    bad_data["typography"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["typography"])
    bad_data["typography"]["style"] = {"font": "Bold", "color": "white"}
    bad_resp = {"message": {"content": json.dumps(bad_data)}}

    good_resp = {"message": {"content": SAMPLE_VALID_BLUEPRINT_JSON}}

    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", side_effect=[bad_resp, good_resp]) as mock_chat:

        pkg = generate_gemini_prompt(
            thumbnail_path=tmp_thumbnail,
            video_title="Bike license trial nepal",
            video_description=sample_metadata.description,
            transcript=sample_metadata.transcript,
            metadata=sample_metadata,
            package_dir=tmp_path,
            force_refresh=True,
        )

        assert pkg.status == "success"
        assert pkg.blueprint is not None
        assert mock_chat.call_count == 2


def test_generate_gemini_prompt_enforces_retry_limit(
    tmp_thumbnail: Path, tmp_path: Path, sample_metadata: VideoMetadata
):
    """5, 6, 7. When all retries remain invalid, stops at max attempts (initial + 2 retries = 3) without infinite loop."""
    bad_data = dict(SAMPLE_VALID_BLUEPRINT_DICT)
    bad_data["typography"] = dict(SAMPLE_VALID_BLUEPRINT_DICT["typography"])
    bad_data["typography"]["style"] = {"font": "Bold", "color": "white"}
    bad_resp = {"message": {"content": json.dumps(bad_data)}}

    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", side_effect=[bad_resp, bad_resp, bad_resp, bad_resp]) as mock_chat:

        pkg = generate_gemini_prompt(
            thumbnail_path=tmp_thumbnail,
            video_title="Bike license trial nepal",
            video_description=sample_metadata.description,
            transcript=sample_metadata.transcript,
            metadata=sample_metadata,
            package_dir=tmp_path,
            force_refresh=True,
        )

        assert pkg.status == "error"
        assert pkg.blueprint is None
        assert "validation error" in pkg.error_message.lower() or "string" in pkg.error_message.lower()
        # Exactly 3 attempts (1 initial + 2 retries)
        assert mock_chat.call_count == 3


def test_generate_gemini_prompt_retries_on_malformed_json_and_succeeds(
    tmp_thumbnail: Path, tmp_path: Path, sample_metadata: VideoMetadata
):
    """8. Malformed JSON on attempt 1 triggers retry; valid JSON on attempt 2 succeeds."""
    malformed_resp = {"message": {"content": "{ broken json without closing"}}
    good_resp = {"message": {"content": SAMPLE_VALID_BLUEPRINT_JSON}}

    with patch("modules.qwen_thumbnail_prompt.check_ollama_availability", return_value=(True, "OK")), \
         patch("ollama.chat", side_effect=[malformed_resp, good_resp]) as mock_chat:

        pkg = generate_gemini_prompt(
            thumbnail_path=tmp_thumbnail,
            video_title="Bike license trial nepal",
            video_description=sample_metadata.description,
            transcript=sample_metadata.transcript,
            metadata=sample_metadata,
            package_dir=tmp_path,
            force_refresh=True,
        )

        assert pkg.status == "success"
        assert pkg.blueprint is not None
        assert mock_chat.call_count == 2


def test_strict_pydantic_schema_remains_unchanged():
    """9. Verify strict Pydantic schema contract remains unchanged: typography.style is Optional[str]."""
    from typing import Optional, Union
    typography_fields = TypographyPlan.model_fields
    assert "style" in typography_fields
    annotation = typography_fields["style"].annotation
    assert annotation in (Optional[str], str, Union[str, None]) or str(annotation) in ("typing.Optional[str]", "str | None", "typing.Union[str, NoneType]")

    blueprint_fields = RedesignBlueprint.model_fields
    assert "typography" in blueprint_fields
    assert blueprint_fields["typography"].annotation == TypographyPlan


