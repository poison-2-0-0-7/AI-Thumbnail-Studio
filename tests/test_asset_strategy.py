"""
test_asset_strategy.py
======================

Phase 7.2 — Unit & Integration Tests for Simplified Gemini Input Asset Strategy.

Verifies:
1. source_only mode → only original thumbnail image uploaded (selected_assets == [])
2. targeted mode → only requested/relevant targeted assets uploaded
3. all mode → legacy asset selection behavior remains available
4. Tier-1 metadata remains available in blueprint and prompt
5. Preservation QA still receives local references from manifest on disk
6. No unnecessary PNG upload in source_only mode
7. Targeted fallback selects only relevant failing assets on QA failure
"""

from pathlib import Path
from typing import List, Optional, Tuple, Union
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.config import ASSET_REFERENCE_MODE
from modules.gemini_asset_selector import (
    compile_asset_aware_gemini_prompt,
    select_assets_for_upload,
)
from modules.models import (
    AssetManifest,
    CompositionRedesign,
    ExtractedAsset,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import compile_gemini_prompt_from_blueprint
from modules.thumbnail_generation_controller import resolve_targeted_failing_asset_ids


@pytest.fixture
def temp_assets_dir(tmp_path: Path) -> Tuple[Path, AssetManifest]:
    assets_dir = tmp_path / "extracted_assets" / "test_vid"
    assets_dir.mkdir(parents=True, exist_ok=True)

    # Create dummy asset PNG files
    f_face = assets_dir / "face_001.png"
    Image.new("RGBA", (100, 100), color=(255, 0, 0, 255)).save(f_face)

    f_person = assets_dir / "person_001.png"
    Image.new("RGBA", (200, 300), color=(0, 255, 0, 255)).save(f_person)

    f_vehicle = assets_dir / "vehicle_001.png"
    Image.new("RGBA", (300, 200), color=(0, 0, 255, 255)).save(f_vehicle)

    f_object = assets_dir / "object_001.png"
    Image.new("RGBA", (80, 80), color=(255, 255, 0, 255)).save(f_object)

    manifest = AssetManifest(
        video_id="test_vid",
        source_thumbnail_path=str(tmp_path / "source.jpg"),
        source_thumbnail_hash="hash123",
        source_resolution=(1280, 720),
        created_at="2026-08-14T00:00:00Z",
        assets=[
            ExtractedAsset(
                asset_id="face_001",
                type="face",
                tier=1,
                description="Rider Face",
                status="extracted",
                method="crop",
                path=str(f_face),
                bbox=[100, 100, 200, 200],
            ),
            ExtractedAsset(
                asset_id="person_001",
                type="person",
                tier=1,
                description="Rider Person",
                status="extracted",
                method="crop",
                path=str(f_person),
                bbox=[100, 100, 300, 400],
            ),
            ExtractedAsset(
                asset_id="vehicle_001",
                type="vehicle",
                tier=1,
                description="Black Motorcycle",
                status="extracted",
                method="crop",
                path=str(f_vehicle),
                bbox=[300, 200, 600, 400],
            ),
            ExtractedAsset(
                asset_id="object_001",
                type="object",
                tier=1,
                description="Orange Cones",
                status="extracted",
                method="crop",
                path=str(f_object),
                bbox=[700, 400, 780, 480],
            ),
        ],
    )
    return assets_dir, manifest


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Bike Trial Test",
            thumbnail_type="action",
            primary_subject="Woman rider on motorcycle",
            important_objects=["Orange cones"],
            tier1_immutable_assets=["Woman rider", "Black motorcycle", "Orange cones"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_vehicles=True,
            preserve_objects=True,
        ),
        composition=CompositionRedesign(
            current_problem="Wide angle",
            recommended_crop="Tight 16:9 crop",
            subject_position="Center",
            subject_scale="Hero",
            negative_space="Top right",
            visual_flow="Left to right",
            critical_visible_assets=["Woman rider", "Black motorcycle"],
        ),
        visual_changes=VisualChanges(
            lighting="Natural",
            contrast="Clean",
            color="Vibrant",
            background="Soft",
            depth_of_field="Natural",
            sharpening="Crisp",
        ),
        typography=TypographyPlan(add_text=False),
        gemini_prompt="Authoritative photographic edit instructions for Gemini.",
    )


# ---------------------------------------------------------------------------
# Test 1: source_only mode -> only original image uploaded
# ---------------------------------------------------------------------------


def test_source_only_mode_only_original_uploaded(temp_assets_dir, sample_blueprint):
    _, manifest = temp_assets_dir
    selected = select_assets_for_upload(sample_blueprint, manifest, mode="source_only")
    assert selected == []

    prompt = compile_asset_aware_gemini_prompt(sample_blueprint.gemini_prompt, sample_blueprint, selected)
    assert "FINAL OUTPUT CANVAS:" in prompt
    assert "IMAGE 2 —" not in prompt
    assert "IMAGE 3 —" not in prompt


# ---------------------------------------------------------------------------
# Test 2: targeted mode -> only requested assets uploaded
# ---------------------------------------------------------------------------


def test_targeted_mode_only_requested_assets_uploaded(temp_assets_dir, sample_blueprint):
    _, manifest = temp_assets_dir
    # Specifically request face_001
    selected = select_assets_for_upload(
        sample_blueprint, manifest, mode="targeted", targeted_asset_ids=["face_001"]
    )
    assert len(selected) == 1
    assert selected[0].asset_id == "face_001"

    prompt = compile_asset_aware_gemini_prompt(sample_blueprint.gemini_prompt, sample_blueprint, selected)
    assert "IMAGE 2 — FACE REFERENCE (face_001):" in prompt
    assert "vehicle_001" not in prompt


# ---------------------------------------------------------------------------
# Test 3: all mode -> legacy behavior remains available
# ---------------------------------------------------------------------------


def test_all_mode_legacy_behavior(temp_assets_dir, sample_blueprint):
    _, manifest = temp_assets_dir
    selected = select_assets_for_upload(sample_blueprint, manifest, mode="all", max_assets=4)
    assert len(selected) > 1
    ids = [a.asset_id for a in selected]
    assert "person_001" in ids or "face_001" in ids


# ---------------------------------------------------------------------------
# Test 4: Tier-1 metadata remains available
# ---------------------------------------------------------------------------


def test_tier1_metadata_remains_available(sample_blueprint):
    compiled_prompt = compile_gemini_prompt_from_blueprint(sample_blueprint)
    assert "7. PRESERVATION:" in compiled_prompt
    assert "Woman rider" in compiled_prompt
    assert "Black motorcycle" in compiled_prompt
    assert "Orange cones" in compiled_prompt


# ---------------------------------------------------------------------------
# Test 5: preservation QA still receives local references
# ---------------------------------------------------------------------------


def test_preservation_qa_receives_local_references(temp_assets_dir, tmp_path: Path):
    assets_dir, manifest = temp_assets_dir
    manifest_path = assets_dir / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    loaded_manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    assert loaded_manifest.video_id == "test_vid"
    assert len(loaded_manifest.assets) == 4
    for asset in loaded_manifest.assets:
        assert asset.path is not None
        assert Path(asset.path).exists()


# ---------------------------------------------------------------------------
# Test 6: no unnecessary PNG upload in source_only mode
# ---------------------------------------------------------------------------


def test_no_unnecessary_png_upload_in_source_only_mode(temp_assets_dir, sample_blueprint):
    _, manifest = temp_assets_dir
    selected = select_assets_for_upload(sample_blueprint, manifest, mode="source_only")
    assert len(selected) == 0


# ---------------------------------------------------------------------------
# Test 7: targeted fallback selects only relevant assets
# ---------------------------------------------------------------------------


def test_targeted_fallback_selects_only_relevant_assets(temp_assets_dir):
    _, manifest = temp_assets_dir

    # Case A: Face identity failure -> selects face/person Tier-1 assets
    failures_face = [("IDENTITY_LOW_CONFIDENCE", "Facial identity confidence low on Rider Face", True)]
    targeted_face = resolve_targeted_failing_asset_ids(failures_face, manifest)
    assert "face_001" in targeted_face or "person_001" in targeted_face
    assert "vehicle_001" not in targeted_face

    # Case B: Vehicle failure -> selects vehicle asset
    failures_veh = [("TIER1_MISSING", "Primary Black Motorcycle vehicle missing from generated frame", True)]
    targeted_veh = resolve_targeted_failing_asset_ids(failures_veh, manifest)
    assert "vehicle_001" in targeted_veh
    assert "face_001" not in targeted_veh
