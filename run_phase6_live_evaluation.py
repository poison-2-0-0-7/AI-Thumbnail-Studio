"""
run_phase6_live_evaluation.py
=============================

Standalone live execution of Phase 6.1.1 Calibrated Creative Thumbnail Quality Judge
against real candidate Ey_SfwEZPR0 using local Qwen3-VL via Ollama.
Does NOT perform any generation or modification of repository files.
"""

import json
from pathlib import Path
from modules.models import GeminiPromptPackage, AssetManifest
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality

def main():
    video_id = "Ey_SfwEZPR0"
    source_thumb = Path("data/thumbnails") / f"{video_id}.jpg"
    generated_thumb = Path("data/generated_thumbnails") / f"{video_id}.png"
    prompt_pkg_path = Path("data/prompt_packages") / f"{video_id}.json"
    manifest_path = Path("data/extracted_assets") / video_id / "manifest.json"

    blueprint = None
    if prompt_pkg_path.exists():
        pkg = GeminiPromptPackage.model_validate_json(prompt_pkg_path.read_text(encoding="utf-8"))
        blueprint = pkg.blueprint

    manifest = None
    if manifest_path.exists():
        manifest = AssetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))

    print("=" * 65)
    print(f"RUNNING PHASE 6.1.1 CALIBRATED CREATIVE EVALUATION FOR {video_id}")
    print("=" * 65)
    print(f"Source Image:    {source_thumb}")
    print(f"Generated Image: {generated_thumb}")

    report = evaluate_thumbnail_creative_quality(
        video_id=video_id,
        candidate_image_path=generated_thumb,
        source_thumbnail_path=source_thumb,
        blueprint=blueprint,
        asset_manifest=manifest,
        video_title="Bike license trial nepal",
        attempt_number=1,
        force_refresh=True,
    )

    print("\n" + "=" * 65)
    print("STRUCTURED CREATIVE JUDGMENT REPORT (JSON)")
    print("=" * 65)
    print(report.model_dump_json(indent=2))

    print("\n" + "=" * 65)
    print("DESIGN CLASSIFICATION & QUALITY GATES")
    print("=" * 65)
    print(f"Thumbnail Design Type: {report.thumbnail_design_type}")
    if report.quality_gates:
        qg = report.quality_gates
        print("\nHard Quality Gates Status:")
        print(f"  • Subject Dominance (>=75)  : {'PASS' if qg.subject_dominance_pass else 'FAIL'}")
        print(f"  • Composition Flow (>=75)   : {'PASS' if qg.composition_pass else 'FAIL'}")
        print(f"  • Scroll-Stop Power (>=70)  : {'PASS' if qg.scroll_stop_pass else 'FAIL'}")
        print(f"  • Story Clarity (>=75)      : {'PASS' if qg.story_clarity_pass else 'FAIL'}")
        print(f"  • Visual Impact (>=70)      : {'PASS' if qg.visual_impact_pass else 'FAIL'}")
        print(f"  • Thumbnail Aesthetic (>=75): {'PASS' if qg.thumbnail_aesthetic_pass else 'FAIL'}")
        print(f"  • Mobile Readability (>=70) : {'PASS' if qg.mobile_readability_pass else 'FAIL'}")
        print(f"  • Design Type Valid         : {'PASS' if qg.design_type_pass else 'FAIL'}")
        print(f"  • No Critical Issues (==0)  : {'PASS' if qg.no_critical_issues_pass else 'FAIL'}")
        print(f"  • Major Issues Limit (<=1)  : {'PASS' if qg.major_issues_count_pass else 'FAIL'}")
        print(f"  • Overall Score (>=80.0)    : {'PASS' if qg.overall_score_pass else 'FAIL'}")
        print(f"  ========================================")
        print(f"  ALL GATES PASSED            : {'YES (ACCEPT)' if qg.all_gates_passed else 'NO (REGENERATE/REVIEW)'}")

    print("\n" + "=" * 65)
    print("10-DIMENSION CREATIVE SCORES BREAKDOWN")
    print("=" * 65)
    scores = report.scores
    for dim_name in [
        "subject_dominance", "composition_flow", "scroll_stop_power",
        "visual_impact", "story_clarity", "typography_hierarchy",
        "asset_utilization", "background_control", "thumbnail_aesthetic",
        "mobile_readability"
    ]:
        dim_obj = getattr(scores, dim_name)
        print(f"  - {dim_name:24s}: {dim_obj.score:5.1f}/100  (Weight: {dim_obj.weight:.2f})")
        if dim_obj.positive_observations:
            print(f"      + Positives: {', '.join(dim_obj.positive_observations)}")
        if dim_obj.negative_observations:
            print(f"      - Negatives: {', '.join(dim_obj.negative_observations)}")
        if dim_obj.actionable_fix:
            print(f"      > Fix:       {dim_obj.actionable_fix}")

    print("-" * 65)
    print(f"OVERALL CREATIVE SCORE: {scores.overall_creative_score:.1f}/100")
    print(f"CREATIVE DECISION:      {report.decision}")
    print(f"ISSUE COUNTS:           Critical: {report.critical_issue_count} | Major: {report.major_issue_count} | Minor: {report.minor_issue_count}")
    if report.acceptance_blockers:
        print("\nACCEPTANCE BLOCKERS:")
        for blk in report.acceptance_blockers:
            print(f"  [X] {blk}")

    print("\n" + "=" * 65)
    print("DETECTED ISSUES & DEFECTS")
    print("=" * 65)
    if not report.issues:
        print("  None detected.")
    for idx, iss in enumerate(report.issues, start=1):
        print(f"  {idx}. [{iss.severity.upper()}] {iss.category} ({iss.target_area or 'general'}):")
        print(f"     Description: {iss.description}")
        print(f"     Directive:   {iss.correction_directive}")

    print("\n" + "=" * 65)
    print("CORRECTION PRIORITIES")
    print("=" * 65)
    for p in report.correction_priorities:
        print(f"  • {p}")

    print("\n" + "=" * 65)
    print("GENERATED CREATIVE CORRECTION PROMPT BLOCK")
    print("=" * 65)
    print(report.creative_correction_prompt or "(No correction required)")

if __name__ == "__main__":
    main()
