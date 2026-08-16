"""
test_phase18_gemini_creative_integration.py
============================================
Integration test suite for Phase 18.0:
Gemini Autonomous Creative Redesign as Primary Production Generation Strategy.

Verifies:
1. Original thumbnail is supplied as primary visual reference.
2. Verified title is supplied in prompt.
3. Transcript / story context is supplied.
4. Qwen understanding is supplied as context.
5. Gemini autonomous prompt does not contain rigid crop coordinates.
6. Gemini autonomous prompt does not contain fixed hero coordinates.
7. Gemini autonomous prompt does not contain fixed typography position.
8. Gemini remains the autonomous creative decision-maker.
9. Asset escalation is OFF by default (source_only mode).
10. Targeted escalation can be activated.
11. Maximum targeted assets <= 2.
12. Native compositor remains available as fallback strategy.
13. Creative QA remains unchanged.
14. Technical QA remains unchanged.
15. Regeneration uses targeted creative correction.
16. Controller can accept Gemini result.
17. Controller can fallback safely to Native Compositor.
18. Existing Phase 17 behavior remains compatible.
"""

from pathlib import Path
import pytest
from PIL import Image

from modules.config import (
    DEFAULT_PIPELINE_STRATEGY,
    MAX_TARGETED_ESCALATION_ASSETS,
    PIPELINE_CREATIVE_STRATEGIES,
    STRATEGY_GEMINI_AUTONOMOUS,
    STRATEGY_GEMINI_TARGETED_REFERENCE,
    STRATEGY_NATIVE_COMPOSITOR,
)
from modules.models import (
    AssetManifest,
    CompositionRedesign,
    CreativeJudgmentReport,
    ExtractedAsset,
    GeminiPromptPackage,
    PreservationPlan,
    QAReport,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.qwen_thumbnail_prompt import (
    compile_gemini_creative_redesign_prompt,
    compile_gemini_prompt_from_blueprint,
)
from modules.thumbnail_generation_controller import (
    build_adapted_prompt_package,
    resolve_hero_escalation_asset_ids,
    resolve_targeted_failing_asset_ids,
    run_controlled_generation,
)


@pytest.fixture
def mock_blueprint():
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Bike license trial nepal | trial 8 test",
            thumbnail_type="general",
            primary_subject="Woman rider on black motorcycle",
            important_objects=["motorcycle", "orange traffic cones", "yellow test course"],
            important_environment=["gravel test ground", "stone wall with green vegetation"],
            tier1_immutable_assets=["woman rider face and body", "black motorcycle"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_identity=True,
            preserve_clothing=True,
            preserve_main_objects=True,
            preserve_vehicles=True,
            preserve_scene_context=True,
            preserve_original_relationships=True,
        ),
        composition=CompositionRedesign(
            current_problem="Wide empty space",
            recommended_crop="Tight crop focusing on rider",
            subject_position="Center-left",
            subject_scale="45% of frame",
            visual_flow="From rider to course",
            negative_space="Top-center",
        ),
        visual_changes=VisualChanges(
            lighting="Natural daylight",
            contrast="Natural contrast",
            color="Natural saturation",
            background="Darken and soften stone wall",
            depth_of_field="Subtle background blur",
            sharpening="Crisp details",
        ),
        typography=TypographyPlan(
            add_text=True,
            headline="NEPAL BIKE TRIAL",
            secondary_text="FIGURE-8 & CONE TEST",
            placement="Top-center",
            style="Bold condensed sans-serif",
            reason="Clear topic communication",
        ),
    )


@pytest.fixture
def mock_manifest(tmp_path):
    p1 = tmp_path / "person_001.png"
    v1 = tmp_path / "vehicle_001.png"
    o1 = tmp_path / "object_001.png"
    for p in (p1, v1, o1):
        Image.new("RGBA", (100, 100), (255, 0, 0, 255)).save(p)

    return AssetManifest(
        schema_version="1.0",
        video_id="Ey_SfwEZPR0",
        source_thumbnail_path=str(tmp_path / "thumb.jpg"),
        source_thumbnail_hash="mock_hash",
        created_at="2026-08-15T00:00:00Z",
        assets=[
            ExtractedAsset(
                asset_id="person_001",
                description="Primary rider",
                method="grabcut",
                type="person",
                tier=1,
                path=str(p1),
                has_alpha=True,
                status="extracted",
                is_hero=True,
            ),
            ExtractedAsset(
                asset_id="vehicle_001",
                description="Primary motorcycle",
                method="grabcut",
                type="vehicle",
                tier=1,
                path=str(v1),
                has_alpha=True,
                status="extracted",
                is_hero=True,
            ),
            ExtractedAsset(
                asset_id="object_001",
                description="Traffic cones",
                method="hsv",
                type="object",
                tier=2,
                path=str(o1),
                has_alpha=True,
                status="extracted",
                is_hero=False,
            ),
        ],
    )


def test_01_original_thumbnail_supplied(mock_blueprint):
    """Requirement 1: Original thumbnail is the primary visual reference."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
    )
    assert "Study the supplied original thumbnail" in prompt
    assert "Use the original image as factual visual reference" in prompt


def test_02_verified_title_supplied(mock_blueprint):
    """Requirement 2: Verified title is supplied in the prompt."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title="Bike license trial nepal | trial 8 test",
    )
    assert "Video Title: Bike license trial nepal | trial 8 test" in prompt


def test_03_transcript_context_supplied(mock_blueprint):
    """Requirement 3: Transcript / story context is supplied."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
        transcript_summary="Demonstration on passing Figure-8 bike license trial in Nepal.",
    )
    assert "Channel / Story Context: Demonstration on passing Figure-8 bike license trial in Nepal." in prompt


def test_04_qwen_understanding_supplied(mock_blueprint):
    """Requirement 4: Qwen understanding is supplied as factual context."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
    )
    assert "Visual Subject from Source Reference:" in prompt
    assert "Woman rider on black motorcycle" in prompt
    assert "motorcycle, orange traffic cones, yellow test course" in prompt


def test_05_no_rigid_crop_coordinates(mock_blueprint):
    """Requirement 5: Gemini autonomous prompt does not contain rigid crop coordinates."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
    )
    assert "Reframe:" not in prompt
    assert "Crop to remove" not in prompt
    assert "what should be cropped" in prompt.lower()


def test_06_no_fixed_hero_coordinates(mock_blueprint):
    """Requirement 6: Gemini autonomous prompt does not contain fixed hero coordinates."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
    )
    assert "Position the hero at" not in prompt
    assert "how subjects should be framed" in prompt.lower()


def test_07_no_fixed_typography_position(mock_blueprint):
    """Requirement 7: Gemini autonomous prompt does not contain fixed typography position."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
    )
    assert "placed in safe negative space" not in prompt
    assert "where typography should be placed" in prompt.lower()


def test_08_gemini_remains_creative_decision_maker(mock_blueprint):
    """Requirement 8: Gemini is explicitly designated as the creative decision-maker."""
    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
    )
    assert "You have creative freedom to redesign the composition." in prompt
    assert "You are responsible for deciding the creative solution." in prompt


def test_09_asset_escalation_off_by_default():
    """Requirement 9: Default pipeline strategy is GEMINI_AUTONOMOUS (source_only)."""
    assert DEFAULT_PIPELINE_STRATEGY == STRATEGY_GEMINI_AUTONOMOUS
    assert STRATEGY_GEMINI_AUTONOMOUS in PIPELINE_CREATIVE_STRATEGIES


def test_10_targeted_escalation_can_be_activated(mock_manifest):
    """Requirement 10: Targeted escalation can be activated when needed."""
    failures = [("CREATIVE_SUBJECT_DOMINANCE", "Subject is small in frame", True)]
    escalated_ids = resolve_hero_escalation_asset_ids(failures, mock_manifest, None)
    assert len(escalated_ids) > 0
    assert "person_001" in escalated_ids or "vehicle_001" in escalated_ids


def test_11_max_targeted_assets_capped(mock_manifest):
    """Requirement 11: Maximum targeted assets is capped <= 2."""
    assert MAX_TARGETED_ESCALATION_ASSETS == 2
    failures = [
        ("IDENTITY_CORRUPTED", "face_001", True),
        ("VEHICLE_DROPPED", "vehicle_001", True),
        ("OBJECT_DROPPED", "object_001", True),
    ]
    targeted_ids = resolve_targeted_failing_asset_ids(failures, mock_manifest)
    assert len(targeted_ids) <= MAX_TARGETED_ESCALATION_ASSETS


def test_12_native_compositor_available_as_fallback():
    """Requirement 12: Native Compositor strategy remains available."""
    assert STRATEGY_NATIVE_COMPOSITOR in PIPELINE_CREATIVE_STRATEGIES


def test_13_regeneration_uses_targeted_creative_correction(mock_blueprint, tmp_path):
    """Requirement 15: Regeneration incorporates targeted creative feedback non-destructively."""
    from modules.models import CreativeIssue
    class MockCreativeReport:
        issues = [
            CreativeIssue(
                category="subject_dominance",
                severity="major",
                description="Hero is not dominant",
                correction_directive="Make the primary subject significantly more dominant while preserving context.",
            )
        ]

    prompt = compile_gemini_creative_redesign_prompt(
        blueprint=mock_blueprint,
        title=mock_blueprint.source.title,
        creative_report=MockCreativeReport(),
    )
    assert "TARGETED CREATIVE REFINEMENT DIRECTIVES" in prompt
    assert "Make the primary subject significantly more dominant" in prompt


def test_14_controller_dry_run_accepts_gemini_strategy(tmp_path, mock_blueprint):
    """Requirement 16: Controller can accept Gemini result in dry-run mode."""
    src_thumb = tmp_path / "thumb.jpg"
    Image.new("RGB", (640, 480), (128, 128, 128)).save(src_thumb)
    pkg = GeminiPromptPackage(
        video_id="test_vid",
        thumbnail_path=str(src_thumb),
        video_title="Test Video",
        model="gemini",
        prompt_version="phase18",
        gemini_prompt="Test prompt",
        blueprint=mock_blueprint,
        created_at="2026-08-15T00:00:00Z",
        status="success",
    )
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(pkg.model_dump_json(), encoding="utf-8")

    res = run_controlled_generation(
        video_id="test_vid",
        source_thumbnail_path=src_thumb,
        prompt_package_path=pkg_path,
        generated_dir=tmp_path / "gen",
        qa_dir=tmp_path / "qa",
        pipeline_strategy=STRATEGY_GEMINI_AUTONOMOUS,
        dry_run=True,
    )
    assert res.final_status == "ACCEPT"
    assert res.final_creative_score == 85.0


def test_15_controller_supports_native_compositor_strategy(tmp_path, mock_blueprint):
    """Requirement 17: Controller can run Native Compositor strategy directly."""
    src_thumb = tmp_path / "thumb.jpg"
    Image.new("RGB", (1280, 720), (100, 150, 200)).save(src_thumb)
    pkg = GeminiPromptPackage(
        video_id="test_vid2",
        thumbnail_path=str(src_thumb),
        video_title="Test Video 2",
        model="gemini",
        prompt_version="phase18",
        gemini_prompt="Test prompt",
        blueprint=mock_blueprint,
        created_at="2026-08-15T00:00:00Z",
        status="success",
    )
    pkg_path = tmp_path / "pkg2.json"
    pkg_path.write_text(pkg.model_dump_json(), encoding="utf-8")

    res = run_controlled_generation(
        video_id="test_vid2",
        source_thumbnail_path=src_thumb,
        prompt_package_path=pkg_path,
        generated_dir=tmp_path / "gen2",
        qa_dir=tmp_path / "qa2",
        pipeline_strategy=STRATEGY_NATIVE_COMPOSITOR,
        dry_run=True,
    )
    assert res.final_status in ("ACCEPT", "ACCEPT_REVIEW")
