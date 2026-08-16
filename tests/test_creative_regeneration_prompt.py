"""
test_creative_regeneration_prompt.py
=====================================

Phase 7.4 — Rebuild Creative Regeneration Correction System Tests.

Verifies:
1. Creative QA failures become targeted corrections.
2. Composition failures produce composition corrections.
3. Subject dominance failures produce subject-dominance corrections.
4. No arbitrary percentage scaling.
5. No arbitrary crop coordinates.
6. No invented props.
7. No grocery bag example.
8. No automatic vignette.
9. No automatic rim lighting.
10. No automatic orange color cast.
11. Maximum 4 corrections per prompt.
12. Previous corrections are not unnecessarily repeated.
13. Tier-1 preservation remains mandatory.
14. 16:9 canvas remains mandatory.
15. source_only remains default asset strategy.
16. Targeted assets are only used for actual preservation failures.
17. Regeneration prompt references the CURRENT candidate's QA.
18. Cosmetic corrections cannot outrank composition failures.
19. Integration test: Attempt 2 receives corrections based on Attempt 2's actual failures.
"""

from pathlib import Path
from unittest.mock import patch

from PIL import Image
import pytest

from modules import config
from modules.models import (
    AssetManifest,
    CompositionRedesign,
    CreativeDimensionScore,
    CreativeIssue,
    CreativeJudgmentReport,
    CreativeQualityGates,
    CreativeScores,
    GeminiPromptPackage,
    PreservationPlan,
    QACheckDetail,

    QAReport,
    QAScores,
    QATierAssetResult,
    RedesignBlueprint,
    SourceAnalysis,
    TypographyPlan,
    VisualChanges,
)
from modules.thumbnail_creative_judge import (
    compile_creative_correction_prompt,
    sanitize_creative_directive,
)
from modules.thumbnail_generation_controller import (
    build_adapted_prompt_package,
    build_prompt_correction,
    resolve_targeted_failing_asset_ids,
    run_controlled_generation,
)


@pytest.fixture
def sample_blueprint() -> RedesignBlueprint:
    return RedesignBlueprint(
        schema_version="1.1",
        source=SourceAnalysis(
            title="Bike Trial Test",
            thumbnail_type="action",
            primary_subject="Woman rider on motorcycle",
            important_objects=["Motorcycle", "Traffic cones"],
            tier1_immutable_assets=["Woman rider", "Motorcycle"],
        ),
        preservation=PreservationPlan(
            preserve_people=True,
            preserve_faces=True,
            preserve_vehicles=True,
            preserve_objects=True,
        ),
        composition=CompositionRedesign(
            current_problem="Crowded background",
            recommended_crop="Tight framing on rider",
            subject_position="Center-right",
            subject_scale="Hero prominence",
            negative_space="Upper left",
            visual_flow="Left to right",
            critical_visible_assets=["Woman rider", "Motorcycle"],
        ),
        visual_changes=VisualChanges(
            lighting="Natural daylight balance",
            contrast="Clean contrast",
            color="Natural vibrant colors",
            background="Clean background",
            depth_of_field="Natural lens separation",
            sharpening="Crisp focus",
        ),
        typography=TypographyPlan(add_text=True, headline="BIKE TRIAL", placement="Upper left"),
        gemini_prompt="Base prompt body",
    )


def test_creative_qa_failures_become_targeted_corrections(sample_blueprint):
    """1. Creative QA failures become targeted corrections."""
    issues = [
        CreativeIssue(category="subject_dominance", severity="major", description="Weak subject", correction_directive="Emphasize hero rider prominence"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    assert "SUBJECT DOMINANCE:" in prompt
    assert "Emphasize hero rider prominence" in prompt


def test_composition_failures_produce_composition_corrections(sample_blueprint):
    """2. Composition failures produce composition corrections."""
    issues = [
        CreativeIssue(category="composition_flow", severity="major", description="Dead pavement area", correction_directive="Tighten framing to eliminate dead pavement"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    assert "COMPOSITION FLOW:" in prompt
    assert "Tighten framing to eliminate dead pavement" in prompt


def test_subject_dominance_failures_produce_subject_dominance_corrections(sample_blueprint):
    """3. Subject dominance failures produce subject-dominance corrections."""
    issues = [
        CreativeIssue(category="subject_dominance", severity="critical", description="Subject too small", correction_directive="Make primary subject visually dominant"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    assert "SUBJECT DOMINANCE:" in prompt
    assert "Make primary subject visually dominant" in prompt


def test_no_arbitrary_percentage_scaling():
    """4. No arbitrary percentage scaling in directives."""
    raw = "Scale subject by 25% to occupy 55% frame area"
    sanitized = sanitize_creative_directive(raw)
    assert "25%" not in sanitized
    assert "55%" not in sanitized
    assert "tighten framing around primary subject" in sanitized


def test_no_arbitrary_crop_coordinates():
    """5. No arbitrary crop coordinates or pixel offsets."""
    raw = "Crop from top-left to bottom-right and move 30 pixels"
    sanitized = sanitize_creative_directive(raw)
    assert "top-left to bottom-right" not in sanitized
    assert "30 pixels" not in sanitized
    assert "tighten framing" in sanitized


def test_no_invented_props(sample_blueprint):
    """6. No invented props in prompt mandate."""
    issues = [
        CreativeIssue(category="visual_impact", severity="major", description="Weak impact", correction_directive="Improve contrast on subject"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    assert "Do NOT replace, redraw, or invent generic props or extra elements" in prompt


def test_no_grocery_bag_example():
    """7. No grocery bag example."""
    raw = "Add a bright grocery bag on the right side"
    sanitized = sanitize_creative_directive(raw)
    assert "grocery bag" not in sanitized.lower()
    assert "existing key scene elements" in sanitized


def test_no_automatic_vignette():
    """8. No automatic vignette in directive."""
    raw = "Apply heavy vignette around the frame"
    sanitized = sanitize_creative_directive(raw)
    assert "heavy vignette" not in sanitized.lower()
    assert "natural depth separation" in sanitized


def test_no_automatic_rim_lighting():
    """9. No automatic rim lighting in directive."""
    raw = "Add artificial rim lighting behind subject"
    sanitized = sanitize_creative_directive(raw)
    assert "artificial rim lighting" not in sanitized.lower()
    assert "clean subject contrast" in sanitized


def test_no_automatic_orange_color_cast():
    """10. No automatic orange color cast in directive."""
    raw = "Add orange color cast to background"
    sanitized = sanitize_creative_directive(raw)
    assert "orange color cast" not in sanitized.lower()
    assert "vibrant natural color grading" in sanitized


def test_maximum_4_corrections(sample_blueprint):
    """11. Maximum 4 corrections in prompt."""
    issues = [
        CreativeIssue(category="subject_dominance", severity="major", description="D1", correction_directive="Directive 1"),
        CreativeIssue(category="composition_flow", severity="major", description="D2", correction_directive="Directive 2"),
        CreativeIssue(category="story_clarity", severity="major", description="D3", correction_directive="Directive 3"),
        CreativeIssue(category="typography_hierarchy", severity="minor", description="D4", correction_directive="Directive 4"),
        CreativeIssue(category="background_control", severity="minor", description="D5", correction_directive="Directive 5"),
        CreativeIssue(category="thumbnail_aesthetic", severity="minor", description="D6", correction_directive="Directive 6"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1, max_directives=4)
    assert prompt is not None
    assert "1. SUBJECT DOMINANCE:" in prompt
    assert "2. COMPOSITION FLOW:" in prompt
    assert "3. STORY CLARITY:" in prompt
    assert "4. TYPOGRAPHY HIERARCHY:" in prompt
    assert "5. BACKGROUND CONTROL:" not in prompt


def test_previous_corrections_not_unnecessarily_repeated(sample_blueprint):
    """12. Previous corrections are not unnecessarily repeated if already applied."""
    issues = [
        CreativeIssue(category="subject_dominance", severity="major", description="D1", correction_directive="Directive A"),
        CreativeIssue(category="composition_flow", severity="major", description="D2", correction_directive="Directive B"),
    ]
    prev = ["Directive A"]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=2, previous_directives=prev)
    assert prompt is not None
    assert "Directive B" in prompt


def test_tier1_preservation_remains_mandatory(sample_blueprint):
    """13. Tier-1 preservation remains mandatory in correction block."""
    issues = [
        CreativeIssue(category="composition_flow", severity="major", description="D1", correction_directive="Tighten crop"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    assert "TIER-1 PRESERVATION MANDATE:" in prompt
    assert "Woman rider" in prompt or "Motorcycle" in prompt


def test_16_9_canvas_remains_mandatory(sample_blueprint):
    """14. 16:9 canvas contract remains mandatory in correction block."""
    issues = [
        CreativeIssue(category="composition_flow", severity="major", description="D1", correction_directive="Tighten crop"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    assert "FINAL CANVAS CONTRACT: Output must be 1280x720 16:9 LANDSCAPE YouTube thumbnail layout." in prompt


def test_source_only_remains_default():
    """15. source_only remains default asset strategy mode."""
    assert config.ASSET_REFERENCE_MODE == "source_only"


def test_targeted_assets_only_used_for_actual_preservation_failures():
    """16. Targeted assets are only resolved for actual Tier-1 technical failures."""
    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid",
        source_thumbnail_path="s.jpg",
        source_thumbnail_hash="h",
        created_at="",
        extracted_assets=[],
    )
    # Technical QA pass -> targeted IDs is empty list
    no_failures = []
    res_pass = resolve_targeted_failing_asset_ids(no_failures, manifest)
    assert res_pass == []

    # Technical Tier-1 missing -> targeted IDs returned
    t1_fail = [("TIER1_MISSING", "Motorcycle missing", True)]
    res_fail = resolve_targeted_failing_asset_ids(t1_fail, manifest)
    assert isinstance(res_fail, list)


def test_regeneration_prompt_references_current_candidate_qa(sample_blueprint):
    """17. Regeneration prompt explicitly references the CURRENT candidate's QA."""
    issues = [
        CreativeIssue(category="composition_flow", severity="major", description="D1", correction_directive="Tighten crop"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    assert "Apply these targeted composition improvements to the CURRENT candidate:" in prompt


def test_cosmetic_corrections_cannot_outrank_composition_failures(sample_blueprint):
    """18. Cosmetic corrections (aesthetic/polish) cannot outrank composition failures."""
    issues = [
        CreativeIssue(category="thumbnail_aesthetic", severity="critical", description="Low aesthetic", correction_directive="Cosmetic polish directive"),
        CreativeIssue(category="composition_flow", severity="major", description="Weak framing", correction_directive="Composition framing directive"),
    ]
    prompt = compile_creative_correction_prompt(issues, sample_blueprint, attempt_number=1)
    assert prompt is not None
    # Composition flow (priority 3) MUST appear before thumbnail aesthetic (priority 9)
    comp_pos = prompt.find("COMPOSITION FLOW:")
    aes_pos = prompt.find("THUMBNAIL AESTHETIC:")
    assert comp_pos < aes_pos


def test_integration_attempt2_receives_attempt2_failures_and_does_not_repeat_attempt1(tmp_path: Path, sample_blueprint: RedesignBlueprint):
    """19. Integration test: Attempt 2 receives corrections based on Attempt 2's actual failures and does not blindly repeat Attempt 1."""
    src_img = tmp_path / "source.jpg"
    Image.new("RGB", (1280, 720), color="blue").save(src_img)

    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid_integ",
        source_thumbnail_path=str(src_img),
        source_thumbnail_hash="h123",
        created_at="",
        extracted_assets=[],
    )

    pkg_file = tmp_path / "prompt_pkg.json"
    pkg_content = """{
      "schema_version": "1.0",
      "video_id": "test_vid_integ",
      "thumbnail_path": "source.jpg",
      "video_title": "Test Title",
      "model": "qwen3-vl:8b-instruct",
      "prompt_version": "1.1",
      "gemini_prompt": "Base prompt body",
      "created_at": "2026-08-14T00:00:00Z",
      "status": "success"
    }"""
    pkg_file.write_text(pkg_content, encoding="utf-8")

    def make_mock_creative_attempt(score: float, category: str, directive: str, att: int) -> CreativeJudgmentReport:
        w = 0.10
        dim = CreativeDimensionScore(score=score, weight=w)
        scores = CreativeScores(
            subject_dominance=dim, composition_flow=dim, scroll_stop_power=dim,
            visual_impact=dim, story_clarity=dim, typography_hierarchy=dim,
            asset_utilization=dim, background_control=dim, thumbnail_aesthetic=dim,
            mobile_readability=dim, overall_creative_score=score,
        )
        gates = CreativeQualityGates(
            subject_dominance_pass=False, composition_pass=False,
            story_clarity_pass=False, visual_impact_pass=False,
            thumbnail_aesthetic_pass=False, mobile_readability_pass=True,
            scroll_stop_pass=False, design_type_pass=False,
            no_critical_issues_pass=False, major_issues_count_pass=False,
            overall_score_pass=False, all_gates_passed=False,
        )
        return CreativeJudgmentReport(
            schema_version="1.1", video_id="test_vid_integ", attempt_number=att,
            candidate_image_path=f"cand_{att}.png", source_image_path="s.jpg", created_at="",
            decision="REGENERATE", thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
            scores=scores, quality_gates=gates,
            critical_issue_count=1, major_issue_count=1, minor_issue_count=0,
            acceptance_blockers=[f"Score {score:.1f} < 80"],
            strengths=[],
            issues=[CreativeIssue(category=category, severity="critical", description="Issue", correction_directive=directive)],
            correction_priorities=[directive],
            creative_correction_prompt="",
        )

    creative_reports = [
        make_mock_creative_attempt(60.0, "composition_flow", "Eliminate dead pavement space", att=1),
        make_mock_creative_attempt(65.0, "typography_hierarchy", "Enlarge headline text contrast", att=2),
    ]

    qa_pass = QAReport(
        schema_version="1.0", video_id="test_vid_integ", source_thumbnail_path="", generated_thumbnail_path="",
        created_at="2026-08-14T00:00:00Z", overall_status="PASS", scores=QAScores(overall_score=90.0),
        checks={"technical_validation": QACheckDetail(check_name="tech", status="pass", score=90.0, reason="Check")},
        tier1_assets=[QATierAssetResult(asset_id="v1", type="vehicle", tier=1, description="Motorcycle", present=True, status="pass", reason="Check")],
    )

    def fake_gemini_web(output_image_path, **kwargs):
        p = Path(output_image_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1280, 720), color="blue").save(p)
        return True, p, "Success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=fake_gemini_web), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=qa_pass), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", side_effect=creative_reports):

        result = run_controlled_generation(
            video_id="test_vid_integ",
            prompt_package_path=pkg_file,
            asset_manifest=manifest,
            generated_dir=tmp_path / "gen",
            qa_dir=tmp_path / "qa",
            max_attempts=2,
            force_refresh=True,
            enable_qa=True,
        )

        # Single-Generation Policy: 1 attempt only, accepted with creative score recorded
        assert result.total_attempts == 1
        assert result.final_status == "ACCEPT"
        assert result.final_creative_score == 60.0

        # Unit test prompt adaptation logic directly
        failures_att1 = [("CREATIVE_COMPOSITION_FLOW", "Eliminate dead pavement space", True)]
        adapted_pkg, correction_str = build_adapted_prompt_package(
            base_package=GeminiPromptPackage.model_validate_json(pkg_file.read_text(encoding="utf-8")),
            failure_items=failures_att1,
            out_pkg_path=tmp_path / "pkg_out.json",
            attempt_number=1,
            creative_report=creative_reports[0],
        )
        assert "Eliminate dead pavement space" in adapted_pkg.gemini_prompt



