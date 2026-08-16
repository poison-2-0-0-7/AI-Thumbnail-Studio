"""
test_gemini_asset_selector.py
=============================

Unit tests for Phase 3 — Gemini Asset Selection, Role Labeling & Prompt Compilation.
"""

from __future__ import annotations

from pathlib import Path
import pytest

from modules.gemini_asset_selector import (
    compile_asset_aware_gemini_prompt,
    generate_preservation_instruction,
    select_assets_for_upload,
)
from modules.models import (
    AssetManifest,
    ExtractedAsset,
    RedesignBlueprint,
    SourceAnalysis,
)


@pytest.fixture
def mock_manifest_with_files(tmp_path: Path) -> AssetManifest:
    """Create a mock manifest with real temporary image files on disk."""
    assets = []
    asset_defs = [
        ("interaction_001", "interaction", 1, "Rider and motorcycle interaction", "crops/interaction_001.png"),
        ("face_001", "face", 1, "Rider face and expression", "tier1/face_001.png"),
        ("person_001", "person", 1, "Rider body", "tier1/person_001.png"),
        ("vehicle_001", "vehicle", 1, "Black motorcycle", "tier1/vehicle_001.png"),
        ("object_001", "object", 1, "Orange traffic cones", "tier1/object_001.png"),
        ("environment_001", "environment", 1, "Yellow course line", "tier1/environment_001.png"),
        ("person_002", "person", 2, "Distant test proctor", "tier2/person_002.png"),
    ]

    for aid, atype, atier, adesc, rel_path in asset_defs:
        p = tmp_path / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 200)

        assets.append(
            ExtractedAsset(
                asset_id=aid,
                type=atype,
                tier=atier,
                description=adesc,
                status="extracted",
                method="crop",
                path=str(p),
                dimensions=(100, 100),
            )
        )

    return AssetManifest(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path=str(tmp_path / "thumb.jpg"),
        source_thumbnail_hash="123456",
        created_at="2026-08-14T00:00:00Z",
        assets=assets,
    )


def test_select_assets_prioritizes_interaction_and_avoids_redundancy(mock_manifest_with_files: AssetManifest):
    """Verify interaction_001 is prioritized and separate person/vehicle are omitted to avoid redundancy in mode='all'."""
    selected = select_assets_for_upload(None, mock_manifest_with_files, max_assets=4, mode="all")
    selected_ids = [a.asset_id for a in selected]

    assert "interaction_001" in selected_ids
    assert "face_001" in selected_ids
    assert "object_001" in selected_ids
    assert "environment_001" in selected_ids
    # Redundant separate person and vehicle should NOT be selected when interaction_001 is present
    assert "person_001" not in selected_ids
    assert "vehicle_001" not in selected_ids


def test_select_assets_without_interaction(mock_manifest_with_files: AssetManifest, tmp_path: Path):
    """Verify fallback selection of individual person, face, and vehicle when interaction_001 is absent in mode='all'."""
    non_interaction_assets = [a for a in mock_manifest_with_files.assets if a.type != "interaction"]
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path=str(tmp_path / "thumb.jpg"),
        source_thumbnail_hash="123456",
        created_at="now",
        assets=non_interaction_assets,
    )

    selected = select_assets_for_upload(None, manifest, max_assets=4, mode="all")
    selected_ids = [a.asset_id for a in selected]

    assert "person_001" in selected_ids
    assert "face_001" in selected_ids
    assert "vehicle_001" in selected_ids
    assert "object_001" in selected_ids


def test_select_assets_respects_max_assets(mock_manifest_with_files: AssetManifest):
    """Verify asset selection strictly caps at max_assets limit in mode='all'."""
    selected_2 = select_assets_for_upload(None, mock_manifest_with_files, max_assets=2, mode="all")
    assert len(selected_2) == 2

    selected_3 = select_assets_for_upload(None, mock_manifest_with_files, max_assets=3, mode="all")
    assert len(selected_3) == 3


def test_select_assets_skips_missing_files(mock_manifest_with_files: AssetManifest, tmp_path: Path):
    """Verify assets whose files are missing or empty on disk are ignored in mode='all'."""
    (tmp_path / "crops/interaction_001.png").unlink()

    selected = select_assets_for_upload(None, mock_manifest_with_files, max_assets=4, mode="all")
    selected_ids = [a.asset_id for a in selected]

    assert "interaction_001" not in selected_ids


def test_compile_asset_aware_gemini_prompt(mock_manifest_with_files: AssetManifest):
    """Verify prompt compiler embeds structured image mapping and preservation rules when assets are uploaded."""
    selected = select_assets_for_upload(None, mock_manifest_with_files, max_assets=4, mode="all")
    base_prompt = "Redesign this YouTube thumbnail by tightening the crop around the motorcycle."

    compiled = compile_asset_aware_gemini_prompt(base_prompt, None, selected)

    assert "IMAGE 1 (PRIMARY SOURCE THUMBNAIL):" in compiled
    assert "IMAGE 2 — INTERACTION REFERENCE (interaction_001):" in compiled
    assert "IMAGE 3 — FACE REFERENCE (face_001):" in compiled
    assert "MANDATORY ASSET-AWARE EDITING RULES:" in compiled
    assert base_prompt in compiled


def test_compile_asset_aware_gemini_prompt_empty_assets():
    """Verify empty assets list enforces canvas contract and includes base prompt."""
    base_prompt = "Original standalone prompt"
    compiled = compile_asset_aware_gemini_prompt(base_prompt, None, [])
    assert "FINAL OUTPUT CANVAS:" in compiled
    assert base_prompt in compiled
