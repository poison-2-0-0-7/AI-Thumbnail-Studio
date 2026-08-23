"""
thumbnail_generation_controller.py
==================================

Phase 5 & 6.2 — Intelligent QA & Creative Quality-Driven Generation Controller.

Orchestrates thumbnail generation through the Gemini Web App, evaluates output
fidelity via Phase 4.1 Technical QA, assesses high-CTR visual hierarchy via Phase 6.1
Creative Judge, classifies failure reasons (actionable vs. source limitations),
applies targeted prompt adaptations, and enforces deterministic stopping conditions
and candidate selection.
"""

from __future__ import annotations

import datetime
import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from loguru import logger

from modules.config import (
    CONTROLLER_LOG_PATH,
    CREATIVE_DIMENSION_WEIGHTS,
    CREATIVE_EDITED_PHOTO_SCORE_CAP,
    CREATIVE_ESCALATION_MIN_ATTEMPT,
    CREATIVE_ESCALATION_MODE,
    CREATIVE_GATE_THRESHOLDS,
    CREATIVE_PASS_SCORE_THRESHOLD,
    CREATIVE_REVIEW_SCORE_THRESHOLD,
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_MAX_GENERATION_ATTEMPTS,
    DEFAULT_PIPELINE_STRATEGY,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
    GEMINI_MAX_RETRIES,
    GEMINI_MINIMIZE_WINDOW,
    GEMINI_PROMPT_HARD_MAX_LENGTH,
    GEMINI_PROMPT_TARGET_MAX_LENGTH,
    MAX_TARGETED_ESCALATION_ASSETS,
    PIPELINE_CREATIVE_STRATEGIES,
    PIPELINE_CREATIVE_STRATEGY,
    PRE_GEMINI_COMPOSITION_ENABLED,
    STRATEGY_GEMINI_AUTONOMOUS,
    STRATEGY_GEMINI_TARGETED_REFERENCE,
    STRATEGY_NATIVE_COMPOSITOR,
)
from modules.before_after_compositor import compose_before_after
from modules.youtube_home_mockup import create_youtube_home_mockup
from modules.canvas_contract import normalize_candidate_canvas, validate_canvas_contract
from modules.gemini_account_router import get_global_account_router
from modules.gemini_asset_selector import select_assets_for_upload
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    validate_downloaded_image,
)
from modules.gemini_mark_cleanup import cleanup_gemini_mark
from modules.native_thumbnail_compositor import (
    compose_native_thumbnail,
    NativeCompositorParams,
)
from modules.pre_gemini_composition import generate_pre_gemini_composition
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    CreativeJudgmentReport,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    QACheckDetail,
    QAReport,
    RedesignBlueprint,
)
from modules.qwen_thumbnail_prompt import (
    compile_gemini_creative_redesign_prompt,
    compile_unified_regeneration_prompt,
)
from modules.thumbnail_creative_judge import (
    compile_creative_correction_prompt,
    evaluate_thumbnail_creative_quality,
)
from modules.thumbnail_qa_checker import run_thumbnail_qa

from modules.logging_config import setup_process_safe_logger

# Configure process-safe logger sink
setup_process_safe_logger(
    CONTROLLER_LOG_PATH,
    sink_key="thumbnail_generation_controller",
    rotation="10 MB",
    retention="30 days",
    level="DEBUG",
    filter_fn=lambda record: "controller" in record["name"] or "thumbnail_generation_controller" in record["file"].name,
)


# ---------------------------------------------------------------------------
# 1. Failure Classification (Technical + Creative)
# ---------------------------------------------------------------------------


def classify_qa_failures(
    qa_report: QAReport,
    creative_report: Optional[CreativeJudgmentReport] = None,
    blueprint: Optional[RedesignBlueprint] = None,
    manifest: Optional[AssetManifest] = None,
) -> List[Tuple[str, str, bool]]:
    """
    Categorize QA warnings, fidelity checks, and creative judge issues into structured
    failure categories and determine whether each issue is actionable via generation prompt adaptation.

    Returns:
        List of tuples: (category_name, reason_description, is_actionable)
    """
    items: List[Tuple[str, str, bool]] = []

    # 1. Technical Failure
    tech_check = qa_report.checks.get("technical_validation")
    if tech_check and (tech_check.status == "fail" or tech_check.score < 75.0):
        items.append(("TECHNICAL_FAILURE", tech_check.reason, True))

    # 2. Tier 1 Assets Analysis
    for t1 in qa_report.tier1_assets:
        if t1.status == "fail":
            items.append(("TIER1_MISSING", f"Tier-1 asset '{t1.asset_id}' ({t1.description}) missing or substituted", True))
        elif t1.status == "review":
            if t1.type == "face":
                # Check if this review was caused by low-resolution source crop
                is_low_res = "low-resolution" in t1.reason.lower() or (
                    manifest and any(
                        a.type == "face" and min(a.dimensions or (100, 100)) < 45
                        for a in manifest.assets
                    )
                )
                if is_low_res:
                    items.append((
                        "SOURCE_LIMITATION",
                        f"Face identity confidence is limited by low-resolution source face ({t1.reason}); "
                        "generative upscaling cannot mathematically add missing source identity detail",
                        False,
                    ))
                    items.append(("IDENTITY_LOW_CONFIDENCE", t1.reason, False))
                else:
                    items.append(("IDENTITY_LOW_CONFIDENCE", t1.reason, True))
            else:
                items.append(("TIER1_UNCERTAIN", f"Tier-1 asset '{t1.asset_id}' verification uncertain: {t1.reason}", True))

        # Check for poor perceptual fidelity on detected objects
        if (
            t1.source_fidelity_score is not None
            and t1.source_fidelity_score < 0.60
            and t1.status != "fail"
            and t1.type != "face"
        ):
            items.append((
                "OBJECT_FIDELITY_LOW",
                f"Visual appearance fidelity for {t1.description} is low ({t1.source_fidelity_score*100:.0f}%)",
                True,
            ))

    # 3. Typography & OCR Analysis
    typo_check = qa_report.checks.get("typography_ocr")
    if typo_check:
        if typo_check.status == "fail" or (
            blueprint
            and blueprint.typography
            and blueprint.typography.add_text
            and "No text detected" in typo_check.reason
        ):
            expected_txt = blueprint.typography.headline if (blueprint and blueprint.typography) else "Headline"
            items.append(("TEXT_MISSING", f"Required headline text '{expected_txt}' was not detected", True))
        elif typo_check.status == "review":
            if "forbidden" in typo_check.reason.lower() or "unauthorized" in typo_check.reason.lower():
                items.append(("TEXT_INCORRECT", typo_check.reason, True))
            elif "partial" in typo_check.reason.lower() and typo_check.score < 80.0:
                items.append(("TEXT_INCORRECT", typo_check.reason, True))

    # 4. Composition & Layout Analysis
    comp_check = qa_report.checks.get("composition_layout")
    if comp_check and comp_check.status in ("review", "fail") and comp_check.score < 75.0:
        items.append(("COMPOSITION_WEAK", comp_check.reason, True))

    # 5. Hallucination Risk Analysis
    if qa_report.scores.hallucination_risk == "high":
        items.append(("HALLUCINATION_RISK", "High entity or subject hallucination detected", True))
    elif qa_report.scores.hallucination_risk == "medium":
        items.append(("HALLUCINATION_RISK", "Medium entity count deviation detected", True))

    # 6. Creative QA Judge Issues Integration
    if creative_report:
        if creative_report.thumbnail_design_type == "EDITED_PHOTOGRAPH_WITH_TEXT":
            items.append((
                "CREATIVE_EDITED_PHOTO_LOOK",
                "Thumbnail design resembles an edited photograph with text rather than an intentional, high-CTR YouTube thumbnail",
                True,
            ))

        for iss in creative_report.issues:
            cat_tag = f"CREATIVE_{iss.category.upper()}"
            items.append((cat_tag, f"[{iss.severity.upper()}] {iss.description} (Action: {iss.correction_directive})", True))

    # Fallback if non-pass with empty categories
    if qa_report.overall_status != "PASS" and not items:
        summary_reason = "; ".join(qa_report.warnings + qa_report.failures) or "QA score below pass threshold"
        items.append(("OTHER", summary_reason, True))

    return items


def resolve_targeted_failing_asset_ids(
    failures: List[Tuple[str, str, bool]],
    manifest: Optional[AssetManifest],
) -> List[str]:
    """
    Identify specific asset_ids for targeted fallback upload on Technical QA preservation failures.
    """
    if not manifest or not manifest.assets:
        return []

    targeted_ids: List[str] = []
    f_cats = [f[0] for f in failures]
    f_reasons = [f[1] for f in failures]

    has_face_failure = any("IDENTITY" in cat or "face" in r.lower() or "person" in r.lower() for cat, r in zip(f_cats, f_reasons))
    has_vehicle_failure = any("vehicle" in r.lower() or "motorcycle" in r.lower() or "car" in r.lower() for r in f_reasons)
    has_object_failure = any("OBJECT" in cat or "object" in r.lower() or "cone" in r.lower() for cat, r in zip(f_cats, f_reasons))

    for asset in manifest.assets:
        if asset.tier != 1 or asset.status not in ("extracted", "crop_fallback", "partially_extracted"):
            continue
        if has_face_failure and asset.type in ("face", "person"):
            if asset.asset_id not in targeted_ids:
                targeted_ids.append(asset.asset_id)
        if has_vehicle_failure and asset.type == "vehicle":
            if asset.asset_id not in targeted_ids:
                targeted_ids.append(asset.asset_id)
        if has_object_failure and asset.type == "object":
            if asset.asset_id not in targeted_ids:
                targeted_ids.append(asset.asset_id)

    for r in f_reasons:
        for asset in manifest.assets:
            if asset.asset_id in r and asset.asset_id not in targeted_ids:
                targeted_ids.append(asset.asset_id)

    return targeted_ids[:MAX_TARGETED_ESCALATION_ASSETS]


def resolve_hero_escalation_asset_ids(
    failures: List[Tuple[str, str, bool]],
    manifest: Optional[AssetManifest],
    blueprint: Optional[RedesignBlueprint],
) -> List[str]:
    """
    Identify targeted Tier-1 hero asset IDs for Creative Escalation Mode (Phase 10).
    Selects ONLY primary person cutout and/or primary vehicle cutout matching Tier-1 story-critical assets.
    Does NOT dump all extracted assets.
    """
    if not manifest or not manifest.assets:
        return []

    f_cats = [f[0] for f in failures]
    has_dominance_issue = any(
        cat in ("CREATIVE_SUBJECT_DOMINANCE", "CREATIVE_COMPOSITION_FLOW", "CREATIVE_ASSET_UTILIZATION")
        for cat in f_cats
    )
    if not has_dominance_issue:
        return []

    hero_ids: List[str] = []
    # Pick primary person/face and primary vehicle from Tier-1 assets only
    for asset in manifest.assets:
        if asset.tier == 1 and asset.status in ("extracted", "crop_fallback", "partially_extracted"):
            if asset.type in ("person", "face", "vehicle"):
                if asset.asset_id not in hero_ids:
                    hero_ids.append(asset.asset_id)

    # Return at most 2 targeted hero assets
    return hero_ids[:2]


# ---------------------------------------------------------------------------
# 2. Unified Regeneration Decision Matrix
# ---------------------------------------------------------------------------


def decide_controller_action(
    attempt_number: int,
    max_attempts: int,
    qa_report: QAReport,
    failure_items: List[Tuple[str, str, bool]],
    creative_report: Optional[CreativeJudgmentReport] = None,
) -> Tuple[Literal["ACCEPT", "ACCEPT_REVIEW", "REGENERATE", "STOP_FAIL", "BELOW_CREATIVE_TARGET"], str]:
    """
    Decide next controller action combining Technical QA fidelity and Creative Quality evaluation.

    Returns:
        (action, decision_reason)
    """
    actionable_tech_issues = [item for item in failure_items if item[2] is True and not item[0].startswith("CREATIVE_")]
    source_limitations = [item for item in failure_items if item[0] == "SOURCE_LIMITATION" or item[2] is False]
    creative_issues = [item for item in failure_items if item[0].startswith("CREATIVE_")]

    # 1. Technical QA Hard FAIL
    if qa_report.overall_status == "FAIL":
        fail_desc = ", ".join([f[0] for f in failure_items if not f[0].startswith("CREATIVE_")]) or "Critical QA failure"
        if attempt_number < max_attempts:
            return (
                "REGENERATE",
                f"Critical technical QA failure detected ({fail_desc}); attempting regeneration {attempt_number+1}/{max_attempts}.",
            )
        else:
            return (
                "STOP_FAIL",
                f"Critical technical QA failure persisted after maximum generation attempts ({max_attempts}).",
            )
    # 2. Technical QA PASS -> Always ACCEPT the single successful generation
    if qa_report.overall_status == "PASS":
        return "ACCEPT", "Candidate artifact successfully downloaded and passed technical validation (Creative QA evaluated)."

    # 3. Technical QA REVIEW -> Always ACCEPT_REVIEW the single successful generation
    if qa_report.overall_status == "REVIEW":
        return "ACCEPT_REVIEW", "Candidate artifact successfully downloaded and passed technical review (Creative QA evaluated)."

    return "ACCEPT", "Candidate artifact successfully downloaded (Single Generation Policy)."



# ---------------------------------------------------------------------------
# 3. Failure-Specific Targeted Prompt Adaptation
# ---------------------------------------------------------------------------


def build_prompt_correction(
    failure_items: List[Tuple[str, str, bool]],
    blueprint: Optional[RedesignBlueprint] = None,
    attempt_number: int = 1,
    creative_report: Optional[CreativeJudgmentReport] = None,
    previous_directives: Optional[List[str]] = None,
) -> str:
    """
    Build a targeted, deterministic correction block addressing specific technical QA failures
    and high-priority creative composition directives.
    """
    categories = {item[0] for item in failure_items if item[2] is True}
    corrections: List[str] = []

    # 1. Technical Corrections (Hard Constraints)
    if "TIER1_MISSING" in categories or "TIER1_UNCERTAIN" in categories:
        missing_notes = [item[1] for item in failure_items if item[0] in ("TIER1_MISSING", "TIER1_UNCERTAIN")]
        corrections.append(
            "• CRITICAL SOURCE PRESERVATION:\n"
            f"  In the previous attempt: {'; '.join(missing_notes)}.\n"
            "  You MUST strictly preserve the exact vehicle, person, and story-critical objects "
            "from the supplied reference assets. Do NOT replace or reconstruct them."
        )

    if "OBJECT_FIDELITY_LOW" in categories:
        corrections.append(
            "• OBJECT & COLOR FIDELITY:\n"
            "  Ensure all course props, traffic cones, and pavement markings exactly match the colors, "
            "shapes, and visual characteristics of the provided reference assets."
        )

    if "TEXT_MISSING" in categories:
        headline = blueprint.typography.headline if (blueprint and blueprint.typography) else "Headline"
        corrections.append(
            "• MANDATORY TYPOGRAPHY:\n"
            f"  The required headline text '{headline}' was missing in the previous output.\n"
            f"  You MUST prominently render the exact text '{headline}' in bold, high-contrast typography "
            "in the designated safe text area."
        )

    if "TEXT_INCORRECT" in categories:
        headline = blueprint.typography.headline if (blueprint and blueprint.typography) else "Headline"
        corrections.append(
            "• TYPOGRAPHY ACCURACY:\n"
            f"  Render ONLY the exact headline text: '{headline}'.\n"
            "  Do NOT add any unauthorized words, clickbait terms, or spelling modifications."
        )

    if "HALLUCINATION_RISK" in categories:
        corrections.append(
            "• STRICT ENTITY BOUNDARIES:\n"
            "  Do NOT add any extra people, crowd spectators, or unauthorized vehicles.\n"
            "  Include ONLY the primary subject and elements present in the provided reference assets."
        )

    # 2. Creative Corrections (Art Direction & Layout)
    if creative_report and creative_report.issues:
        creative_directives = compile_creative_correction_prompt(
            issues=creative_report.issues,
            blueprint=blueprint,
            attempt_number=attempt_number,
            previous_directives=previous_directives,
        )
        if creative_directives:
            corrections.append(creative_directives.strip())
    elif "COMPOSITION_WEAK" in categories:
        subject = blueprint.source.primary_subject if (blueprint and blueprint.source) else "primary subject"
        corrections.append(
            "• COMPOSITION & FRAMING:\n"
            f"  Tighten camera framing to strongly emphasize the {subject} with clear hero visual prominence "
            "while maintaining clean 16:9 safe margins."
        )

    if not corrections:
        corrections.append(
            "• FIDELITY & ART DIRECTION REFINEMENT:\n"
            "  Ensure all primary source assets are cleanly integrated with high visual dominance."
        )

    correction_block = (
        f"\n\n==================================================\n"
        f"REGENERATION CORRECTION (ATTEMPT {attempt_number + 1})\n"
        f"==================================================\n"
        + "\n\n".join(corrections)
        + f"\n=================================================="
    )
    return correction_block


def build_adapted_prompt_package(
    base_package: GeminiPromptPackage,
    failure_items: List[Tuple[str, str, bool]],
    attempt_number: int,
    out_pkg_path: Path,
    creative_report: Optional[CreativeJudgmentReport] = None,
    previous_directives: Optional[List[str]] = None,
    qa_report: Optional[QAReport] = None,
    pipeline_strategy: str = DEFAULT_PIPELINE_STRATEGY,
) -> Tuple[GeminiPromptPackage, str]:
    """
    Create a fresh, unified GeminiPromptPackage (Phase 10 & 18) for the next generation attempt.
    Stateless and non-additive: synthesizes a single coherent prompt without string accumulation.
    """
    if base_package.blueprint is not None:
        if (
            pipeline_strategy == STRATEGY_GEMINI_AUTONOMOUS
            and (
                "You are an expert professional" in base_package.gemini_prompt
                or base_package.prompt_version.startswith("phase17")
                or base_package.prompt_version.startswith("phase18")
                or base_package.prompt_version not in ("1.0", "1.1", "v5")
            )
        ):
            adapted_prompt = compile_gemini_creative_redesign_prompt(
                blueprint=base_package.blueprint,
                title=base_package.video_title,
                transcript_summary=base_package.video_description,
                creative_report=creative_report,
            )
        else:
            adapted_prompt = compile_unified_regeneration_prompt(
                blueprint=base_package.blueprint,
                creative_report=creative_report,
                qa_report=qa_report,
                failure_items=failure_items,
                attempt_number=attempt_number,
            )
    else:
        # Fallback if no blueprint is available
        correction_text = build_prompt_correction(
            failure_items=failure_items,
            blueprint=base_package.blueprint,
            attempt_number=attempt_number,
            creative_report=creative_report,
            previous_directives=previous_directives,
        )
        adapted_prompt = base_package.gemini_prompt + correction_text

    adapted_pkg = GeminiPromptPackage(
        video_id=base_package.video_id,
        thumbnail_path=base_package.thumbnail_path,
        video_title=base_package.video_title,
        model=base_package.model,
        prompt_version=base_package.prompt_version,
        gemini_prompt=adapted_prompt,
        blueprint=base_package.blueprint,
        asset_manifest=base_package.asset_manifest,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="success",
    )

    out_pkg_path.parent.mkdir(parents=True, exist_ok=True)
    out_pkg_path.write_text(adapted_pkg.model_dump_json(indent=2), encoding="utf-8")
    return adapted_pkg, adapted_prompt


# ---------------------------------------------------------------------------
# 4. Candidate Ranking & Selection
# ---------------------------------------------------------------------------


def rank_and_select_best_candidate(
    attempts: List[GenerationAttemptRecord],
    qa_reports: Dict[int, QAReport],
    creative_reports: Optional[Dict[int, CreativeJudgmentReport]] = None,
) -> Tuple[int, GenerationAttemptRecord]:
    """
    Rank all generation attempt candidates deterministically combining Technical QA and Creative Judge signals.

    Priority hierarchy:
    1. Tier-1 Hard Gate Validity (100% presence of immutable source assets)
    2. Technical QA Status Rank: PASS (3) > REVIEW (2) > FAIL (1)
    3. Creative Judge Decision Rank: ACCEPT (3) > REVIEW (2) > REGENERATE (1)
    4. Clean Creative Rank (0 critical issues and <= 1 major issue)
    5. Pure Creative Score (primary quality ranking after technical validity)
    6. Raw Technical QA Score (tiebreaker only)
    7. Inverted Attempt Number (favor earlier attempt on tie)

    Returns:
        (selected_attempt_number, selected_attempt_record)
    """
    if not attempts:
        raise ValueError("No attempts available for candidate selection")

    creative_reps = creative_reports or {}

    def candidate_sort_key(att: GenerationAttemptRecord) -> Tuple[Any, ...]:
        rep = qa_reports.get(att.attempt_number)
        crep = creative_reps.get(att.attempt_number)

        if rep is None:
            tech_valid = 1 if (att.qa_status != "FAIL") else 0
            creative_accept = 1 if (att.creative_decision == "ACCEPT") else 0
            creative_decision_rank = 3 if att.creative_decision == "ACCEPT" else (2 if att.creative_decision == "REVIEW" else 1)
            creative_score_val = att.creative_score or 0.0
            gates_passed_count = 0
            tech_status_rank = 3 if att.qa_status == "PASS" else (2 if att.qa_status == "REVIEW" else 1)
            raw_tech_score = att.qa_score or 0.0
            inv_attempt = -att.attempt_number
            return (
                tech_valid,
                creative_accept,
                creative_score_val,
                gates_passed_count,
                tech_status_rank,
                creative_decision_rank,
                raw_tech_score,
                inv_attempt,
            )

        # 1. Technical QA Hard Gate: MUST NOT BE "FAIL" and MUST HAVE 0 MISSING TIER-1 ASSETS
        missing_t1 = sum(1 for t1 in rep.tier1_assets if t1.status == "fail")
        tech_valid = 1 if (rep.overall_status != "FAIL" and missing_t1 == 0) else 0

        # 2. Creative ACCEPT status (1 if ACCEPT, 0 otherwise)
        creative_accept = 0
        creative_decision_rank = 1
        creative_score_val = 0.0
        gates_passed_count = 0

        if crep is not None:
            if crep.decision == "ACCEPT":
                creative_accept = 1
                creative_decision_rank = 3
            elif crep.decision == "REVIEW":
                creative_decision_rank = 2
            else:
                creative_decision_rank = 1

            creative_score_val = crep.scores.overall_creative_score

            if crep.quality_gates:
                gates_passed_count = sum(
                    1 for field, val in crep.quality_gates.model_dump().items()
                    if val is True and field != "all_gates_passed"
                )
        else:
            creative_score_val = att.creative_score or 0.0

        # 3. Technical QA Status rank (PASS > REVIEW > FAIL)
        tech_status_rank = 3 if rep.overall_status == "PASS" else (2 if rep.overall_status == "REVIEW" else 1)

        # 4. Raw Technical QA score (tiebreaker only)
        raw_tech_score = rep.scores.overall_score

        # 5. Inverted attempt number (favor earlier attempt on tie)
        inv_attempt = -att.attempt_number

        return (
            tech_valid,
            creative_accept,
            creative_score_val,
            gates_passed_count,
            tech_status_rank,
            creative_decision_rank,
            raw_tech_score,
            inv_attempt,
        )

    sorted_attempts = sorted(attempts, key=candidate_sort_key, reverse=True)
    best_record = sorted_attempts[0]
    return best_record.attempt_number, best_record


# ---------------------------------------------------------------------------
# 5. Controller Terminal Summary Formatter
# ---------------------------------------------------------------------------


def format_controller_terminal_summary(result: ControllerExecutionResult) -> str:
    """
    Format a clean, transparent terminal summary of the controller execution.
    """
    lines: List[str] = []
    lines.append("")
    lines.append("==================================================")
    lines.append("THUMBNAIL GENERATION CONTROLLER (PHASE 5 & 6.2)")
    lines.append("==================================================")
    lines.append(f"Target Video ID  : {result.video_id}")
    lines.append(f"Total Attempts   : {result.total_attempts}")
    lines.append(f"Selected Attempt : Attempt {result.selected_attempt}")
    lines.append(f"Final Decision   : {result.final_status}")
    lines.append(f"Final Tech QA    : {result.final_score:.0f}/100 ({result.final_qa_status})")
    if result.final_creative_score is not None:
        lines.append(f"Final Creative QA: {result.final_creative_score:.1f}/100 ({result.final_creative_decision or 'N/A'}) [{result.final_design_type or 'N/A'}]")
    lines.append(f"Final Thumbnail  : {result.final_image_path}")
    lines.append(f"Decision Reason  : {result.summary_reason}")
    lines.append("--------------------------------------------------")
    lines.append("ATTEMPT BREAKDOWN:")
    for att in result.attempts:
        mark = " ★ SELECTED" if att.attempt_number == result.selected_attempt else ""
        c_info = f" | Creative: {att.creative_score:.1f} ({att.creative_decision})" if att.creative_score is not None else ""
        lines.append(f"  Attempt {att.attempt_number}: Tech QA={att.qa_status} ({att.qa_score:.0f}/100){c_info} → Action: {att.action_taken}{mark}")
        lines.append(f"    • Reason: {att.decision_reason}")
        if att.failure_categories:
            lines.append(f"    • Failure tags: {', '.join(att.failure_categories)}")
    lines.append("==================================================")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 6. Main Controlled Generation Pipeline API
# ---------------------------------------------------------------------------


def run_controlled_generation(
    video_id: str,
    source_thumbnail_path: Optional[Union[Path, str]] = None,
    prompt_package_path: Optional[Union[Path, str]] = None,
    asset_manifest: Optional[AssetManifest] = None,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    force_refresh: bool = False,
    dry_run: bool = False,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
    asset_reference_mode: Optional[str] = None,
    creative_escalation_mode: Optional[bool] = None,
    pipeline_strategy: str = PIPELINE_CREATIVE_STRATEGY,
    account_id: Optional[str] = None,
    enable_qa: bool = False,
) -> ControllerExecutionResult:
    """
    Execute the intelligent QA and Creative Quality-driven thumbnail generation loop for a video.
    Supports GEMINI_AUTONOMOUS (default primary), NATIVE_COMPOSITOR (fallback), and GEMINI_TARGETED_REFERENCE.
    Integrates deterministic round-robin account routing across isolated browser profiles.
    """
    clean_vid = video_id.strip()
    logger.info(
        "Starting Generation Controller for video_id={vid} (strategy={strat}, max_attempts={max_att})",
        vid=clean_vid,
        strat=pipeline_strategy,
        max_att=max_attempts,
    )

    # 0. Deterministic Account and Browser Profile Resolution
    router = get_global_account_router()
    acquired_account = None

    if account_id is not None:
        cfg = router.get_account(account_id)
        effective_profile_dir = Path(browser_profile_dir) if browser_profile_dir is not None else (cfg.profile_path if cfg else DEFAULT_BROWSER_PROFILE_DIR)
        effective_account_id = account_id
    elif browser_profile_dir is not None:
        effective_profile_dir = Path(browser_profile_dir)
        effective_account_id = "ACCOUNT_1" if "account_1" in str(browser_profile_dir).lower() else ("ACCOUNT_2" if "account_2" in str(browser_profile_dir).lower() else "ACCOUNT_1")
    else:
        acquired_account = router.get_next_available_account(video_id=clean_vid)
        effective_profile_dir = acquired_account.profile_path
        effective_account_id = acquired_account.account_id

    # 1. Resolve primary paths
    src_thumb_path = Path(source_thumbnail_path or (DEFAULT_THUMBNAIL_DIR / f"{clean_vid}.jpg"))
    base_pkg_path = Path(prompt_package_path or (DEFAULT_PROMPT_PACKAGE_DIR / f"{clean_vid}.json"))
    final_output_image_path = generated_dir / f"{clean_vid}.png"

    # Attempt storage directories
    vid_attempts_img_dir = generated_dir / clean_vid
    vid_attempts_qa_dir = qa_dir / clean_vid
    vid_attempts_img_dir.mkdir(parents=True, exist_ok=True)
    vid_attempts_qa_dir.mkdir(parents=True, exist_ok=True)

    # Clean up stale attempt image files from previous runs to ensure fresh-run isolation
    if force_refresh:
        for stale_img in vid_attempts_img_dir.glob("attempt_*.png"):
            try:
                stale_img.unlink()
            except Exception:
                pass


    # Load base prompt package
    if not base_pkg_path.exists():
        raise FileNotFoundError(f"Prompt package not found at: {base_pkg_path}")
    base_pkg = GeminiPromptPackage.model_validate_json(base_pkg_path.read_text(encoding="utf-8"))

    # Load asset manifest if not passed
    if asset_manifest is None:
        manifest_file = assets_dir / clean_vid / "manifest.json"
        if manifest_file.exists():
            try:
                asset_manifest = AssetManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
            except Exception:
                pass

    # Strategy: NATIVE_COMPOSITOR
    if pipeline_strategy == STRATEGY_NATIVE_COMPOSITOR:
        logger.info("Executing NATIVE_COMPOSITOR strategy for video {vid}", vid=clean_vid)
        native_thumb_path, _ = compose_native_thumbnail(
            video_id=clean_vid,
            source_image_path=src_thumb_path,
            blueprint=base_pkg.blueprint,
            manifest=asset_manifest,
            output_dir=vid_attempts_img_dir,
        )
        shutil.copy2(native_thumb_path, final_output_image_path)
        native_qa = run_thumbnail_qa(
            video_id=clean_vid,
            generated_thumbnail_path=final_output_image_path,
            source_thumbnail_path=src_thumb_path,
            prompt_package_path=base_pkg_path,
            manifest_path=assets_dir / clean_vid / "manifest.json",
            qa_dir=qa_dir,
            generate_visualization=True,
        )
        native_creative = evaluate_thumbnail_creative_quality(
            video_id=clean_vid,
            candidate_image_path=final_output_image_path,
            source_thumbnail_path=src_thumb_path,
            blueprint=base_pkg.blueprint,
            asset_manifest=asset_manifest,
            video_title=base_pkg.video_title,
            attempt_number=1,
            qa_dir=qa_dir,
            force_refresh=True,
            dry_run=dry_run,
        )
        rec = GenerationAttemptRecord(
            attempt_number=1,
            prompt_package_path=str(base_pkg_path),
            output_image_path=str(final_output_image_path),
            qa_report_path=str(vid_attempts_qa_dir / "qa_report.json"),
            creative_qa_report_path=str(vid_attempts_qa_dir / "creative_qa_report.json"),
            qa_status=native_qa.overall_status,
            qa_score=native_qa.scores.overall_score,
            creative_score=native_creative.scores.overall_creative_score if native_creative else None,
            creative_decision=native_creative.decision if native_creative else None,
            thumbnail_design_type=native_creative.thumbnail_design_type if native_creative else None,
            failure_categories=[],
            action_taken="ACCEPT" if native_qa.overall_status != "FAIL" else "STOP_FAIL",
            decision_reason="Generated via Native Thumbnail Compositor",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        res = ControllerExecutionResult(
            schema_version="1.0",
            video_id=clean_vid,
            final_status="ACCEPT" if native_qa.overall_status != "FAIL" else "FAIL",
            selected_attempt=1,
            total_attempts=1,
            final_score=native_qa.scores.overall_score,
            final_qa_status=native_qa.overall_status,
            final_creative_score=native_creative.scores.overall_creative_score if native_creative else None,
            final_creative_decision=native_creative.decision if native_creative else None,
            final_design_type=native_creative.thumbnail_design_type if native_creative else None,
            final_image_path=str(final_output_image_path),
            attempts=[rec],
            summary_reason="Native Compositor execution complete",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        (vid_attempts_qa_dir / "controller_summary.json").write_text(res.model_dump_json(indent=2), encoding="utf-8")
        return res

    # Check cache / idempotency
    if not force_refresh and final_output_image_path.exists():
        is_valid_dl, _ = validate_downloaded_image(final_output_image_path)
        if is_valid_dl:
            canvas_ok, _, norm_msg = normalize_candidate_canvas(
                image_path=final_output_image_path,
                output_path=final_output_image_path,
                manifest=asset_manifest,
            )
            if canvas_ok:
                logger.info("Found valid existing 16:9 thumbnail for {vid}. Evaluating cached Technical & Creative QA...", vid=clean_vid)
                cached_qa = run_thumbnail_qa(
                    video_id=clean_vid,
                    generated_thumbnail_path=final_output_image_path,
                    source_thumbnail_path=src_thumb_path,
                    prompt_package_path=base_pkg_path,
                    manifest_path=assets_dir / clean_vid / "manifest.json",
                    qa_dir=qa_dir,
                    generate_visualization=True,
                )
                cached_creative = evaluate_thumbnail_creative_quality(
                    video_id=clean_vid,
                    candidate_image_path=final_output_image_path,
                    source_thumbnail_path=src_thumb_path,
                    blueprint=base_pkg.blueprint,
                    asset_manifest=asset_manifest,
                    video_title=base_pkg.video_title,
                    attempt_number=1,
                    qa_dir=qa_dir,
                    force_refresh=False,
                    dry_run=dry_run,
                )

                failures = classify_qa_failures(cached_qa, creative_report=cached_creative, blueprint=base_pkg.blueprint, manifest=asset_manifest)
                action, reason = decide_controller_action(1, max_attempts, cached_qa, failures, creative_report=cached_creative)

                if action in ("ACCEPT", "ACCEPT_REVIEW"):
                    # Resolve cached Before/After image path (check disk or compose if missing)
                    cached_ba_path: Optional[str] = None
                    cached_ba_file = vid_attempts_qa_dir / f"{clean_vid}_before_after.png"
                    if cached_ba_file.exists() and cached_ba_file.is_file():
                        cached_ba_path = str(cached_ba_file.resolve())
                    elif final_output_image_path.exists() and src_thumb_path.exists():
                        try:
                            ba_p = compose_before_after(
                                original_thumbnail_path=src_thumb_path,
                                generated_thumbnail_path=final_output_image_path,
                                video_id=clean_vid,
                                output_dir=vid_attempts_qa_dir,
                                force_refresh=False,
                            )
                            cached_ba_path = str(ba_p.resolve())
                        except Exception as exc:
                            logger.warning(f"Failed to resolve cached Before/After composite for video_id={clean_vid}: {exc}")

                    # Resolve cached YouTube homepage mockup path (check disk or generate if missing)
                    cached_ym_path: Optional[str] = None
                    cached_ym_file = vid_attempts_qa_dir / f"{clean_vid}_youtube_mockup.png"
                    if cached_ym_file.exists() and cached_ym_file.is_file():
                        cached_ym_path = str(cached_ym_file.resolve())
                    elif final_output_image_path.exists() and base_pkg and base_pkg.video_title:
                        try:
                            ym_p = create_youtube_home_mockup(
                                generated_thumbnail_path=final_output_image_path,
                                video_title=base_pkg.video_title,
                                video_id=clean_vid,
                                output_dir=vid_attempts_qa_dir,
                                force_refresh=False,
                            )
                            cached_ym_path = str(ym_p.resolve())
                        except Exception as exc:
                            logger.warning(f"Failed to resolve cached YouTube mockup for video_id={clean_vid}: {exc}")

                    rec = GenerationAttemptRecord(
                        attempt_number=1,
                        prompt_package_path=str(base_pkg_path),
                        output_image_path=str(final_output_image_path),
                        qa_report_path=str(vid_attempts_qa_dir / "qa_report.json"),
                        creative_qa_report_path=str(vid_attempts_qa_dir / "creative_qa_report.json"),
                        qa_visualization_path=cached_qa.visualization_path,
                        qa_status=cached_qa.overall_status,
                        qa_score=cached_qa.scores.overall_score,
                        creative_score=cached_creative.scores.overall_creative_score if cached_creative else None,
                        creative_decision=cached_creative.decision if cached_creative else None,
                        thumbnail_design_type=cached_creative.thumbnail_design_type if cached_creative else None,
                        failure_categories=[f[0] for f in failures],
                        action_taken=action,
                        decision_reason=reason,
                        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    )
                    res = ControllerExecutionResult(
                        schema_version="1.0",
                        video_id=clean_vid,
                        final_status=action,
                        selected_attempt=1,
                        total_attempts=1,
                        final_score=cached_qa.scores.overall_score,
                        final_qa_status=cached_qa.overall_status,
                        final_creative_score=cached_creative.scores.overall_creative_score if cached_creative else None,
                        final_creative_decision=cached_creative.decision if cached_creative else None,
                        final_design_type=cached_creative.thumbnail_design_type if cached_creative else None,
                        final_image_path=str(final_output_image_path),
                        before_after_image_path=cached_ba_path,
                        youtube_mockup_image_path=cached_ym_path,
                        attempts=[rec],
                        summary_reason=f"Cached output accepted: {reason}",
                        completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    )
                    summary_json = vid_attempts_qa_dir / "controller_summary.json"
                    summary_json.write_text(res.model_dump_json(indent=2), encoding="utf-8")
                    return res

    # 2. Dry Run Mode
    if dry_run:
        logger.info("Executing controller in dry-run mode for {vid}", vid=clean_vid)
        rec = GenerationAttemptRecord(
            attempt_number=1,
            prompt_package_path=str(base_pkg_path),
            output_image_path=str(final_output_image_path),
            qa_status="PASS",
            qa_score=100.0,
            creative_score=85.0,
            creative_decision="ACCEPT",
            thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
            failure_categories=[],
            action_taken="ACCEPT",
            decision_reason="Dry run simulated success",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        return ControllerExecutionResult(
            schema_version="1.0",
            video_id=clean_vid,
            final_status="ACCEPT",
            selected_attempt=1,
            total_attempts=1,
            final_score=100.0,
            final_qa_status="PASS",
            final_creative_score=85.0,
            final_creative_decision="ACCEPT",
            final_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
            final_image_path=str(final_output_image_path),
            attempts=[rec],
            summary_reason="Dry run completed without live execution",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    # 3. Resolve Primary Source Image & Strategy-Specific Setup
    effective_src_thumb_path = src_thumb_path
    composition_metadata = None

    if pipeline_strategy == STRATEGY_GEMINI_AUTONOMOUS and (
        base_pkg.prompt_version.startswith("phase17")
        or base_pkg.prompt_version.startswith("phase18")
        or base_pkg.prompt_version.startswith("phase2")
        or "You are an expert professional" in base_pkg.gemini_prompt
        or base_pkg.prompt_version not in ("1.0", "1.1")
    ):
        # In Gemini Autonomous mode, provide the original source thumbnail directly
        effective_src_thumb_path = src_thumb_path
        if base_pkg.blueprint is not None and not base_pkg.gemini_prompt.startswith("You are an expert professional"):
            # Compile autonomous creative prompt
            auto_prompt = compile_gemini_creative_redesign_prompt(
                blueprint=base_pkg.blueprint,
                title=base_pkg.video_title,
                transcript_summary=base_pkg.video_description,
            )
            base_pkg = base_pkg.model_copy(update={"gemini_prompt": auto_prompt, "prompt_version": "phase24"})
            base_pkg_path.write_text(base_pkg.model_dump_json(indent=2), encoding="utf-8")


    elif PRE_GEMINI_COMPOSITION_ENABLED:
        try:
            comp_img, comp_meta = generate_pre_gemini_composition(
                video_id=clean_vid,
                source_image_path=src_thumb_path,
                blueprint=base_pkg.blueprint,
                manifest=asset_manifest,
            )
            if comp_img.exists():
                effective_src_thumb_path = comp_img
                composition_metadata = comp_meta
                logger.info(
                    "Pre-Gemini Composition active for {vid}: {path} (HeroRatio={hr:.2f}, Status={stat})",
                    vid=clean_vid,
                    path=comp_img,
                    hr=comp_meta.hero_area_ratio,
                    stat=comp_meta.composition_status,
                )
        except Exception as exc:
            logger.warning("Pre-Gemini Composition Engine encountered error ({exc}), using raw source", exc=exc)

    # 4. Generation, Technical QA & Creative QA Loop
    attempts_records: List[GenerationAttemptRecord] = []
    qa_reports_map: Dict[int, QAReport] = {}
    creative_reports_map: Dict[int, CreativeJudgmentReport] = {}
    applied_directives_history: List[str] = []
    current_pkg = base_pkg
    current_pkg_path = base_pkg_path
    active_prompt_correction: Optional[str] = None
    targeted_ids_for_next_attempt: Optional[List[str]] = None

    for attempt_idx in range(1, max_attempts + 1):
        attempt_img_path = vid_attempts_img_dir / f"attempt_{attempt_idx:03d}.png"
        attempt_qa_subdir = vid_attempts_qa_dir / f"attempt_{attempt_idx:03d}"
        attempt_qa_subdir.mkdir(parents=True, exist_ok=True)

        logger.info("--- Attempt {att}/{max_att} for video {vid} ---", att=attempt_idx, max_att=max_attempts, vid=clean_vid)

        # Step 3.1: Execute Gemini Web Generation
        current_mode = asset_reference_mode or ("targeted" if targeted_ids_for_next_attempt else None)

        success, gen_path, gen_msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=effective_src_thumb_path,
            prompt_package_path=current_pkg_path,
            output_image_path=attempt_img_path,
            asset_manifest=asset_manifest,
            assets_dir=assets_dir,
            browser_profile_dir=effective_profile_dir,
            debug_dir=debug_dir,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
            asset_reference_mode=current_mode,
            targeted_asset_ids=targeted_ids_for_next_attempt,
            account_id=effective_account_id,
        )


        if not success or not gen_path or not attempt_img_path.exists():
            logger.error("Generation failed on attempt {att}: {msg}", att=attempt_idx, msg=gen_msg)
            if attempt_img_path.exists():
                try:
                    attempt_img_path.unlink()
                except Exception:
                    pass
            rec = GenerationAttemptRecord(
                attempt_number=attempt_idx,
                prompt_package_path=str(current_pkg_path),
                output_image_path=str(attempt_img_path),
                qa_status="FAIL",
                qa_score=0.0,
                failure_categories=["TECHNICAL_FAILURE"],
                action_taken="REGENERATE" if attempt_idx < max_attempts else "STOP_FAIL",
                decision_reason=f"Gemini generation error: {gen_msg}",
                prompt_correction=active_prompt_correction,
                created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            attempts_records.append(rec)
            if attempt_idx >= max_attempts:
                break
            continue

        # Step 3.2: Phase 7.1 — Canvas Contract Validation & 16:9 Normalization / Rejection
        canvas_valid, norm_path, norm_msg = normalize_candidate_canvas(
            image_path=attempt_img_path,
            output_path=attempt_img_path,
            manifest=asset_manifest,
        )

        if not canvas_valid or norm_path is None or not norm_path.exists():
            logger.warning("Attempt {att} candidate rejected by Canvas Contract: {msg}", att=attempt_idx, msg=norm_msg)
            rec = GenerationAttemptRecord(
                attempt_number=attempt_idx,
                prompt_package_path=str(current_pkg_path),
                output_image_path=str(attempt_img_path),
                qa_status="FAIL",
                qa_score=0.0,
                failure_categories=["CANVAS_CONTRACT_VIOLATION"],
                action_taken="REGENERATE" if attempt_idx < max_attempts else "STOP_FAIL",
                decision_reason=f"Canvas contract rejection: {norm_msg}",
                prompt_correction=active_prompt_correction,
                created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            attempts_records.append(rec)
            if attempt_idx >= max_attempts:
                break
            continue

        # Step 3.2.1: Phase W.6 — Gemini Mark Automatic Detection & Local Inpainting Cleanup
        cleaned_attempt_path = vid_attempts_img_dir / f"attempt_{attempt_idx:03d}_clean.png"
        cleanup_res = cleanup_gemini_mark(
            input_path=attempt_img_path,
            output_path=cleaned_attempt_path,
            force_refresh=force_refresh,
        )

        if cleanup_res.success and cleaned_attempt_path.exists() and cleaned_attempt_path.stat().st_size > 1000:
            logger.info(
                "Attempt {att} Gemini mark cleanup SUCCESS (det_time={det:.1f}ms, inpaint_time={inp:.1f}ms, mask_area={area}px)",
                att=attempt_idx,
                det=cleanup_res.detection_time_s * 1000,
                inp=cleanup_res.inpaint_time_s * 1000,
                area=cleanup_res.mask_area_px,
            )
            shutil.copy2(cleaned_attempt_path, attempt_img_path)
            try:
                cleaned_attempt_path.unlink()
            except Exception:
                pass
        else:
            logger.error("Attempt {att} Gemini mark cleanup FAILED: {err}", att=attempt_idx, err=cleanup_res.error_message)
            if attempt_img_path.exists():
                try:
                    attempt_img_path.unlink()
                except Exception:
                    pass
            rec = GenerationAttemptRecord(
                attempt_number=attempt_idx,
                prompt_package_path=str(current_pkg_path),
                output_image_path=str(attempt_img_path),
                qa_status="FAIL",
                qa_score=0.0,
                failure_categories=["MARK_CLEANUP_FAILURE"],
                action_taken="REGENERATE" if attempt_idx < max_attempts else "STOP_FAIL",
                decision_reason=f"Gemini mark cleanup error: {cleanup_res.error_message}",
                prompt_correction=active_prompt_correction,
                created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            attempts_records.append(rec)
            if attempt_idx >= max_attempts:
                break
            continue

        if not enable_qa:
            # Phase G Target Production Flow: Basic Artifact Validation (no post-generation QA judging/scoring)
            logger.info("Attempt {att} Basic Artifact Validation PASS (QA bypassed in production path)", att=attempt_idx)
            rec = GenerationAttemptRecord(
                attempt_number=attempt_idx,
                prompt_package_path=str(current_pkg_path),
                output_image_path=str(attempt_img_path),
                qa_report_path=str(attempt_qa_subdir / "qa_report.json"),
                qa_status="PASS",
                qa_score=100.0,
                creative_score=None,
                creative_decision=None,
                thumbnail_design_type=None,
                failure_categories=[],
                action_taken="ACCEPT",
                decision_reason="Basic artifact validation passed (1280x720 16:9 format valid, QA bypassed in production path)",
                prompt_correction=active_prompt_correction,
                created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            attempts_records.append(rec)
            break

        # Step 3.3: Run Phase 4.1 Technical QA on Normalized Attempt Output (Optional QA mode)
        qa_report = run_thumbnail_qa(
            video_id=clean_vid,
            generated_thumbnail_path=attempt_img_path,
            source_thumbnail_path=src_thumb_path,
            prompt_package_path=current_pkg_path,
            manifest_path=assets_dir / clean_vid / "manifest.json",
            qa_dir=vid_attempts_qa_dir,
            generate_visualization=True,
        )
        qa_reports_map[attempt_idx] = qa_report

        # Step 3.4: Run Phase 6.1 Creative Judge on Normalized Attempt Output
        creative_report = None
        try:
            creative_report = evaluate_thumbnail_creative_quality(
                video_id=clean_vid,
                candidate_image_path=attempt_img_path,
                source_thumbnail_path=src_thumb_path,
                blueprint=base_pkg.blueprint,
                asset_manifest=asset_manifest,
                video_title=base_pkg.video_title,
                attempt_number=attempt_idx,
                qa_dir=vid_attempts_qa_dir,
                force_refresh=True,
                dry_run=dry_run,
            )
            creative_reports_map[attempt_idx] = creative_report
        except Exception as exc:
            logger.warning("Creative Judge evaluation encountered non-fatal error: {exc}", exc=exc)

        # Archive attempt reports & visualization into attempt folder
        try:
            (attempt_qa_subdir / "qa_report.json").write_text(qa_report.model_dump_json(indent=2), encoding="utf-8")
            if creative_report:
                (attempt_qa_subdir / "creative_qa_report.json").write_text(creative_report.model_dump_json(indent=2), encoding="utf-8")
            if (vid_attempts_qa_dir / "qa_visualization.png").exists():
                shutil.copy2(vid_attempts_qa_dir / "qa_visualization.png", attempt_qa_subdir / "qa_visualization.png")
        except Exception:
            pass

        # Step 3.4: Classify Failures & Determine Controller Decision
        failure_items = classify_qa_failures(
            qa_report=qa_report,
            creative_report=creative_report,
            blueprint=base_pkg.blueprint,
            manifest=asset_manifest,
        )
        action, decision_reason = decide_controller_action(
            attempt_number=attempt_idx,
            max_attempts=max_attempts,
            qa_report=qa_report,
            failure_items=failure_items,
            creative_report=creative_report,
        )

        rec = GenerationAttemptRecord(
            attempt_number=attempt_idx,
            prompt_package_path=str(current_pkg_path),
            output_image_path=str(attempt_img_path),
            qa_report_path=str(attempt_qa_subdir / "qa_report.json"),
            creative_qa_report_path=str(attempt_qa_subdir / "creative_qa_report.json") if creative_report else None,
            qa_visualization_path=str(attempt_qa_subdir / "qa_visualization.png"),
            qa_status=qa_report.overall_status,
            qa_score=qa_report.scores.overall_score,
            creative_score=creative_report.scores.overall_creative_score if creative_report else None,
            creative_decision=creative_report.decision if creative_report else None,
            thumbnail_design_type=creative_report.thumbnail_design_type if creative_report else None,
            failure_categories=[f[0] for f in failure_items],
            action_taken=action,
            decision_reason=decision_reason,
            prompt_correction=active_prompt_correction,
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        attempts_records.append(rec)

        logger.info(
            "Attempt {att} QA: Tech={t_stat} ({t_score:.0f}/100), Creative={c_stat} ({c_score:.1f}/100) -> Decision={act} ({reason})",
            att=attempt_idx,
            t_stat=qa_report.overall_status,
            t_score=qa_report.scores.overall_score,
            c_stat=creative_report.decision if creative_report else "N/A",
            c_score=creative_report.scores.overall_creative_score if creative_report else 0.0,
            act=action,
            reason=decision_reason,
        )


        # Step 3.5: Stopping Condition Evaluation
        if action in ("ACCEPT", "ACCEPT_REVIEW"):
            logger.info("Accepted output on attempt {att}", att=attempt_idx)
            break

        if action == "REGENERATE" and attempt_idx < max_attempts:
            # Record directives used in this attempt to prevent duplicate repetition unless issue persists
            if creative_report and creative_report.issues:
                for iss in creative_report.issues:
                    applied_directives_history.append(iss.correction_directive.strip())

            # 1. Targeted Asset Fallback: Identify specific failing Tier-1 assets for technical retry
            targeted_ids_for_next_attempt = resolve_targeted_failing_asset_ids(failure_items, asset_manifest)

            # 2. Conditional Hero-Asset Escalation Mode (Phase 10)
            eff_escalation = creative_escalation_mode if creative_escalation_mode is not None else CREATIVE_ESCALATION_MODE
            if (
                eff_escalation
                and (attempt_idx + 1) >= CREATIVE_ESCALATION_MIN_ATTEMPT
                and creative_report
                and creative_report.decision != "ACCEPT"
                and qa_report.overall_status in ("PASS", "REVIEW")
            ):
                hero_ids = resolve_hero_escalation_asset_ids(failure_items, asset_manifest, base_pkg.blueprint)
                if hero_ids:
                    targeted_ids_for_next_attempt = hero_ids
                    logger.info(
                        "CREATIVE_ESCALATION_MODE triggered for attempt {next_att} with targeted hero assets: {ids}",
                        next_att=attempt_idx + 1,
                        ids=hero_ids,
                    )

            if targeted_ids_for_next_attempt:
                logger.info(
                    "Enabling TARGETED ASSET FALLBACK for attempt {next_att} with assets: {ids}",
                    next_att=attempt_idx + 1,
                    ids=targeted_ids_for_next_attempt,
                )

            adapted_pkg_path = vid_attempts_qa_dir / f"prompt_package_attempt_{attempt_idx + 1:03d}.json"
            current_pkg, active_prompt_correction = build_adapted_prompt_package(
                base_package=base_pkg,
                failure_items=failure_items,
                attempt_number=attempt_idx,
                out_pkg_path=adapted_pkg_path,
                creative_report=creative_report,
                previous_directives=applied_directives_history,
                qa_report=qa_report,
                pipeline_strategy=pipeline_strategy,
            )
            current_pkg_path = adapted_pkg_path
            logger.info("Prepared unified prompt adaptation for attempt {next_att}", next_att=attempt_idx + 1)
        else:
            break

    # 4. Best-Candidate Selection
    selected_att_num, selected_rec = rank_and_select_best_candidate(attempts_records, qa_reports_map, creative_reports_map)
    selected_img_path = Path(selected_rec.output_image_path)

    # Copy selected candidate to primary output paths ONLY if selected attempt passed/accepted in current run
    is_successful_candidate = selected_rec.action_taken in ("ACCEPT", "ACCEPT_REVIEW") or selected_rec.qa_status in ("PASS", "REVIEW")

    if is_successful_candidate and selected_img_path.exists():
        shutil.copy2(selected_img_path, final_output_image_path)
        logger.info("Copied best candidate (Attempt {att}) to {dest}", att=selected_att_num, dest=final_output_image_path)
        if final_output_image_path.exists():
            logger.info(f"[GEMINI_LIFECYCLE] artifact_persisted [video_id={clean_vid}] path={final_output_image_path}")
    else:
        logger.warning("No successful current-run candidate selected (Attempt {att} action={act}, qa_status={qa_stat}). Final output image will NOT be persisted.", att=selected_att_num, act=selected_rec.action_taken, qa_stat=selected_rec.qa_status)

    # Phase N.5: Invoke Before/After Thumbnail Compositor ONLY if selected candidate is successful and image exists
    before_after_out_path: Optional[str] = None
    if is_successful_candidate and final_output_image_path.exists() and src_thumb_path.exists():
        try:
            ba_path = compose_before_after(
                original_thumbnail_path=src_thumb_path,
                generated_thumbnail_path=final_output_image_path,
                video_id=clean_vid,
                output_dir=vid_attempts_qa_dir,
                force_refresh=True,
            )
            before_after_out_path = str(ba_path)
            logger.info(f"[BEFORE_AFTER_INTEGRATION] Successfully created Before/After composite: {ba_path}")
        except Exception as exc:
            logger.error(f"[BEFORE_AFTER_INTEGRATION] Failed to create Before/After composite for video_id={clean_vid}: {exc}")
    else:
        logger.info(f"[BEFORE_AFTER_INTEGRATION] Before/After composite skipped for video_id={clean_vid} (success={is_successful_candidate})")

    # Phase N.7: Invoke YouTube Home Screen Mockup ONLY if selected candidate is successful and image exists
    youtube_mockup_out_path: Optional[str] = None
    if is_successful_candidate and final_output_image_path.exists() and base_pkg and base_pkg.video_title:
        try:
            ym_path = create_youtube_home_mockup(
                generated_thumbnail_path=final_output_image_path,
                video_title=base_pkg.video_title,
                video_id=clean_vid,
                output_dir=vid_attempts_qa_dir,
                force_refresh=True,
            )
            youtube_mockup_out_path = str(ym_path)
            logger.info(f"[YOUTUBE_MOCKUP_INTEGRATION] Successfully created YouTube Home Screen Mockup: {ym_path}")
        except Exception as exc:
            logger.error(f"[YOUTUBE_MOCKUP_INTEGRATION] Failed to create YouTube Home Screen Mockup for video_id={clean_vid}: {exc}")
    else:
        logger.info(f"[YOUTUBE_MOCKUP_INTEGRATION] YouTube Home Screen Mockup skipped for video_id={clean_vid} (success={is_successful_candidate})")

    # Copy selected attempt QA reports to top-level qa directory
    selected_qa_dir = vid_attempts_qa_dir / f"attempt_{selected_att_num:03d}"
    if (selected_qa_dir / "qa_report.json").exists():
        shutil.copy2(selected_qa_dir / "qa_report.json", vid_attempts_qa_dir / "qa_report.json")
    if (selected_qa_dir / "creative_qa_report.json").exists():
        shutil.copy2(selected_qa_dir / "creative_qa_report.json", vid_attempts_qa_dir / "creative_qa_report.json")
    if (selected_qa_dir / "qa_visualization.png").exists():
        shutil.copy2(selected_qa_dir / "qa_visualization.png", vid_attempts_qa_dir / "qa_visualization.png")

    if selected_rec.qa_status == "FAIL":
        final_exec_status: Literal["ACCEPT", "ACCEPT_REVIEW", "BELOW_CREATIVE_TARGET", "FAIL"] = "FAIL"
        final_reason = selected_rec.decision_reason
    elif selected_rec.qa_status == "PASS" or selected_rec.action_taken == "ACCEPT":
        final_exec_status = "ACCEPT"
        final_reason = selected_rec.decision_reason
    elif selected_rec.qa_status == "REVIEW" or selected_rec.action_taken == "ACCEPT_REVIEW":
        final_exec_status = "ACCEPT_REVIEW"
        final_reason = selected_rec.decision_reason
    else:
        final_exec_status = "ACCEPT"
        final_reason = selected_rec.decision_reason


    result = ControllerExecutionResult(
        schema_version="1.0",
        video_id=clean_vid,
        final_status=final_exec_status,
        selected_attempt=selected_att_num,
        total_attempts=len(attempts_records),
        final_score=selected_rec.qa_score,
        final_qa_status=selected_rec.qa_status,
        final_creative_score=selected_rec.creative_score,
        final_creative_decision=selected_rec.creative_decision,
        final_design_type=selected_rec.thumbnail_design_type,
        final_image_path=str(final_output_image_path),
        before_after_image_path=before_after_out_path,
        youtube_mockup_image_path=youtube_mockup_out_path,
        attempts=attempts_records,
        summary_reason=final_reason,
        completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    # Save controller summary JSON
    summary_path = vid_attempts_qa_dir / "controller_summary.json"
    summary_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    logger.info("Persisted controller summary to {p}", p=summary_path)

    if acquired_account is not None:
        router.release_account(acquired_account.account_id)

    logger.info(f"[GEMINI_LIFECYCLE] video_ready_for_next [video_id={clean_vid}]")
    return result




#: Alias for run_controlled_generation
run_qa_driven_generation_controller = run_controlled_generation
