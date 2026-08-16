"""
test_phase19_1_reliability.py
=============================
Focused test suite for Phase 19.1:
1. Chrome lifecycle and browser profile process management
2. Qwen blueprint schema reconciliation and Tier-1 preservation integrity
"""

import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch
import pytest

from modules.gemini_browser_automation import (
    close_and_cleanup_browser_session,
    ensure_profile_lock_released,
    get_profile_processes,
    _reset_gemini_session,
)
from modules.models import RedesignBlueprint
from modules.qwen_thumbnail_prompt import (
    _reconcile_blueprint_tier1_and_crop,
    extract_redesign_blueprint,
)


# ===========================================================================
# 1. Chrome Lifecycle Tests (Requirements 1 - 7)
# ===========================================================================

def test_page_closes_during_session_cleanup():
    """Requirement 3: Page closes safely during cleanup."""
    mock_page = MagicMock()
    mock_context = MagicMock()

    close_and_cleanup_browser_session(page=mock_page, context=mock_context)
    mock_page.close.assert_called_once()
    mock_context.close.assert_called_once()


def test_browser_context_closes_during_session_cleanup():
    """Requirement 2: Browser context closes safely during cleanup."""
    mock_context = MagicMock()

    _reset_gemini_session(page=None, context=mock_context)
    mock_context.close.assert_called_once()


def test_browser_closes_after_generation():
    """Requirement 1: Browser and context close after generation completion."""
    mock_page = MagicMock()
    mock_context = MagicMock()

    # When exception or normal exit happens in _reset_gemini_session
    _reset_gemini_session(page=mock_page, context=mock_context)
    mock_page.close.assert_called_once()
    mock_context.close.assert_called_once()


def test_get_profile_processes_filters_strictly_by_profile_dir(tmp_path):
    """Requirement 7: Unrelated Chrome processes are never touched or killed."""
    profile_dir = tmp_path / "test_browser_profile"
    profile_dir.mkdir(parents=True)
    norm_pdir = str(profile_dir.resolve()).lower().replace("/", "\\")

    # Mock psutil processes: 1 matching profile dir, 1 unrelated user chrome process
    mock_proc_profile = MagicMock()
    mock_proc_profile.info = {
        "pid": 1001,
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", f"--user-data-dir={norm_pdir}", "--headless"],
    }

    mock_proc_unrelated = MagicMock()
    mock_proc_unrelated.info = {
        "pid": 2002,
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", "--user-data-dir=C:\\Users\\iafsa\\AppData\\Local\\Google\\Chrome\\User Data"],
    }

    with patch("psutil.process_iter", return_value=[mock_proc_profile, mock_proc_unrelated]):
        matched = get_profile_processes(profile_dir)
        assert len(matched) == 1
        assert matched[0].info["pid"] == 1001
        # Unrelated process is NOT in matched list
        assert mock_proc_unrelated not in matched


def test_chromium_process_terminates_and_lock_released(tmp_path):
    """Requirement 4 & 5: Chromium process terminates and profile lock is released."""
    profile_dir = tmp_path / "test_browser_profile"
    profile_dir.mkdir(parents=True)
    lock_file = profile_dir / "lockfile"
    lock_file.write_text("locked", encoding="utf-8")

    mock_proc = MagicMock()
    mock_proc.info = {
        "pid": 1234,
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", f"--user-data-dir={str(profile_dir)}"],
    }
    mock_child = MagicMock()
    mock_proc.children.return_value = [mock_child]

    with patch("modules.gemini_browser_automation.get_profile_processes", return_value=[mock_proc]), \
         patch("psutil.wait_procs", side_effect=[([], [mock_proc]), ([mock_proc], [])]):
        released = ensure_profile_lock_released(profile_dir, timeout_seconds=2.0)
        assert released is True
        mock_child.kill.assert_called()
        mock_proc.kill.assert_called()


def test_next_video_can_start_safely_after_cleanup(tmp_path):
    """Requirement 6: Next sequential video can start safely without lock conflict."""
    profile_dir = tmp_path / "test_browser_profile"
    profile_dir.mkdir(parents=True)
    lock_file = profile_dir / "lockfile"
    lock_file.write_text("", encoding="utf-8")

    # When no lingering processes exist, lock release check succeeds immediately
    with patch("modules.gemini_browser_automation.get_profile_processes", return_value=[]):
        released = ensure_profile_lock_released(profile_dir)
        assert released is True


# ===========================================================================
# 2. Qwen Schema & Tier-1 Reconciliation Tests (Requirements 8 - 11)
# ===========================================================================

def test_tier1_asset_cannot_be_contradicted_by_crop_direct_validation():
    """Requirement 8: Tier-1 asset cannot be contradicted by crop (validator remains strict)."""
    # A true person/face in Tier-1 cannot be cropped out
    bad_data = {
        "schema_version": "1.1",
        "source": {
            "title": "Bike license trial nepal",
            "thumbnail_type": "action",
            "primary_subject": "A woman rider",
            "secondary_subjects": [],
            "important_objects": ["motorcycle"],
            "important_environment": [],
            "tier1_immutable_assets": ["A woman rider's face and body", "motorcycle"],
            "tier2_preserve_if_useful": [],
            "tier3_deemphasized_or_cropped": [],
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
            "source_immutable_rules": ["keep face"],
            "notes": "preserve",
        },
        "composition": {
            "current_problem": "clutter",
            "recommended_crop": "Crop out face and remove motorcycle completely",
            "critical_visible_assets": ["motorcycle"],
            "hero_bbox": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8},
            "hero_asset_ids": ["primary_person"],
            "allow_rotation": False,
            "subject_position": "center",
            "subject_scale": "dominant",
            "negative_space": "top",
            "safe_text_area": "top",
            "visual_flow": "center",
        },
        "visual_changes": {
            "lighting": "natural",
            "contrast": "natural",
            "color": "natural",
            "background": "natural",
            "depth_of_field": "natural",
            "sharpening": "natural",
            "allow_rim_lighting": False,
        },
        "typography": {
            "add_text": False,
            "headline": None,
            "secondary_text": None,
            "placement": None,
            "style": None,
            "reason": None,
        },
        "allowed_changes": ["Crop"],
        "forbidden_changes": ["none"],
        "forbidden_transformations": ["rotation"],
        "gemini_prompt": "Test prompt with sufficient length for validation purposes...",
    }

    with pytest.raises(ValueError, match="Contradiction"):
        RedesignBlueprint.model_validate(bad_data)


def test_reconcile_environmental_clutter_from_tier1():
    """Requirement 9 & 10: Environmental structure in Tier-1 is reconciled to core hero + Tier-3 clutter."""
    raw_data = {
        "source": {
            "tier1_immutable_assets": ["Jawed's face", "Elephant behind fence"],
            "tier3_deemphasized_or_cropped": ["distracting trees"],
        },
        "composition": {
            "recommended_crop": "Crop tightly to focus on Jawed and elephants while removing the fence and background railing",
        },
    }

    reconciled = _reconcile_blueprint_tier1_and_crop(raw_data)
    assert reconciled["source"]["tier1_immutable_assets"] == ["Jawed's face", "Elephant"]
    assert "fence" in reconciled["source"]["tier3_deemphasized_or_cropped"]


def test_extract_redesign_blueprint_with_environmental_contradiction():
    """Requirement 10: Contradictory blueprint JSON from Qwen extracts successfully with reconciliation."""
    raw_json = json.dumps({
        "schema_version": "1.1",
        "source": {
            "title": "Me at the zoo",
            "thumbnail_type": "vlog",
            "primary_subject": "Jawed speaking to camera",
            "secondary_subjects": ["Elephants"],
            "important_objects": ["Elephant behind fence"],
            "important_environment": ["Zoo"],
            "tier1_immutable_assets": ["Jawed's face and body", "Elephant behind fence"],
            "tier2_preserve_if_useful": ["zoo backdrop"],
            "tier3_deemphasized_or_cropped": ["pavement"],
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
            "source_immutable_rules": ["keep Jawed", "keep elephants"],
            "notes": "preserve",
        },
        "composition": {
            "current_problem": "distant",
            "recommended_crop": "Crop tightly around Jawed and the elephants while removing the fence and railing",
            "critical_visible_assets": ["Jawed's face and body", "Elephant"],
            "hero_bbox": {"x": 0.2, "y": 0.2, "width": 0.6, "height": 0.6},
            "hero_asset_ids": ["primary_person"],
            "allow_rotation": False,
            "subject_position": "left-third",
            "subject_scale": "dominant",
            "negative_space": "top-right",
            "safe_text_area": "top-right",
            "visual_flow": "left to right",
        },
        "visual_changes": {
            "lighting": "natural",
            "contrast": "natural",
            "color": "natural",
            "background": "softened",
            "depth_of_field": "shallow",
            "sharpening": "clarity",
            "allow_rim_lighting": False,
        },
        "typography": {
            "add_text": True,
            "headline": "ME AT THE ZOO",
            "secondary_text": None,
            "placement": "top-right",
            "style": "Ultra-bold sans-serif white text",
            "reason": "Identify video",
        },
        "allowed_changes": ["Crop without removing tier 1 assets"],
        "forbidden_changes": ["different people"],
        "forbidden_transformations": ["rotation", "rim lighting"],
        "gemini_prompt": "Redesign thumbnail of Jawed at the zoo in front of the elephants with bold typography ME AT THE ZOO in top right.",
    })

    is_valid, bp, err = extract_redesign_blueprint(f"```json\n{raw_json}\n```")
    assert is_valid is True
    assert bp is not None
    assert err is None
    assert "Elephant" in bp.source.tier1_immutable_assets
    assert "fence" in bp.source.tier3_deemphasized_or_cropped


def test_existing_tier1_preservation_rules_remain_consistent():
    """Requirement 11: Existing valid blueprints remain unchanged."""
    valid_data = {
        "source": {
            "tier1_immutable_assets": ["primary rider", "black motorcycle"],
            "tier3_deemphasized_or_cropped": ["distant spectators"],
        },
        "composition": {
            "recommended_crop": "Crop out empty asphalt and distant spectators",
        },
    }

    reconciled = _reconcile_blueprint_tier1_and_crop(valid_data)
    assert reconciled["source"]["tier1_immutable_assets"] == ["primary rider", "black motorcycle"]
    assert reconciled["source"]["tier3_deemphasized_or_cropped"] == ["distant spectators"]
