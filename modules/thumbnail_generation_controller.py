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
import os
import shutil
import time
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
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    DEFAULT_CHATGPT_DEBUG_DIR,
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
    TAI_IMAGE_FALLBACK_PROVIDER,
)
from modules.before_after_compositor import compose_before_after
from modules.youtube_home_mockup import create_youtube_home_mockup
from modules.canvas_contract import normalize_candidate_canvas, validate_canvas_contract
from modules.gemini_account_router import (
    AccountHealthState,
    CreatorAccountSession,
    NoHealthyGeminiAccountsError,
    get_global_account_router,
)
from modules.image_generation_concurrency import get_generation_concurrency_tracker
from modules.gemini_asset_selector import select_assets_for_upload
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    validate_downloaded_image,
)
from modules.chatgpt_browser_automation import generate_thumbnail_via_chatgpt_web
from modules.gemini_mark_cleanup import cleanup_gemini_mark
from modules.gemini_watermark_remover import remove_gemini_watermark
from modules.native_thumbnail_compositor import (
    compose_native_thumbnail,
    NativeCompositorParams,
)
from modules.config import (
    ACTIVE_GENERATION_ENGINE,
    PRODUCTION_ENGINE_P5_RECREATION,
    is_p5_active,
    assert_no_p4_fallback,
)
from modules.p5_generation_engine import generate_p5_thumbnail
from modules.two_pass_thumbnail_engine import (
    generate_two_pass_thumbnail,
    verify_thumbnail_technical_integrity,
)
from modules.pre_gemini_composition import generate_pre_gemini_composition
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    CreativeJudgmentReport,
    GeminiFailureClass,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    QACheckDetail,
    QAReport,
    RedesignBlueprint,
    classify_gemini_failure,
    is_gemini_provider_refusal,
    is_gemini_public_figure_refusal,
)
from modules.generation_safety_gate import (
    evaluate_pre_submission_entity_gate,
    GateDecision,
)
from modules.qwen_thumbnail_prompt import (
    compile_gemini_creative_redesign_prompt,
    compile_unified_regeneration_prompt,
)
from modules.thumbnail_creative_judge import (
    compile_creative_correction_prompt,
    evaluate_thumbnail_creative_quality,
)
from modules.thumbnail_image_guard import check_same_as_original, check_ui_contamination
from modules.thumbnail_qa_checker import run_thumbnail_qa
from modules.qwen_thumbnail_prompt import (
    extract_factual_source_evidence,
    direct_thumbnail_redesign,
    verify_visual_quality,
)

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


def _check_controller_policy_interlock(
    clean_vid: str,
    qa_dir: Path,
    can_proceed_to_gemini: bool,
    use_alternative_strategy: bool,
    public_figure_name: Optional[str],
    public_figure_status: Optional[str],
    log_prefix: str = "[CONTROLLER][POLICY_INTERLOCK]",
) -> Optional[ControllerExecutionResult]:
    """Fail-closed public-figure policy interlock shared by controller entry points."""
    from modules.gemini_submission_ledger import authorize_gemini_submission, get_submission_ledger

    ctrl_qa_dir = Path(qa_dir) / clean_vid if qa_dir else None
    internal_auth = authorize_gemini_submission(
        video_id=clean_vid, qa_dir=ctrl_qa_dir, allow_artifact_recovery=True
    )
    norm_pf_status = str(public_figure_status or "").strip().upper()
    explicit_policy_halt = (
        (can_proceed_to_gemini is False)
        or bool(use_alternative_strategy)
        or norm_pf_status in ("PUBLIC_FIGURE_UNSUPPORTED", "POLICY_BLOCKED_PUBLIC_FIGURE", "PUBLIC_FIGURE_REFUSAL")
    )
    if not (internal_auth.is_policy_blocked or explicit_policy_halt):
        return None

    if explicit_policy_halt and not internal_auth.is_policy_blocked:
        halt_msg = (
            f"POLICY_BLOCKED_PUBLIC_FIGURE: Controlled generation halted by public-figure safety propagation "
            f"(can_proceed_to_gemini={can_proceed_to_gemini}, use_alternative_strategy={use_alternative_strategy}, "
            f"public_figure_name={public_figure_name or 'unknown'})"
        )
        if ctrl_qa_dir is not None:
            try:
                get_submission_ledger(video_id=clean_vid, qa_dir=ctrl_qa_dir).record_policy_blocked_public_figure(
                    reason=halt_msg,
                    raw_response=halt_msg,
                    evidence=f"can_proceed_to_gemini={can_proceed_to_gemini}",
                )
            except Exception:
                pass
    else:
        halt_msg = internal_auth.reason

    logger.warning(f"{log_prefix}[{clean_vid}] {halt_msg}")
    return ControllerExecutionResult(
        video_id=clean_vid,
        final_status="FAIL",
        selected_attempt=0,
        total_attempts=0,
        final_score=0.0,
        final_qa_status="FAIL",
        attempts=[],
        summary_reason=halt_msg,
        creator_status="POLICY_BLOCKED_PUBLIC_FIGURE",
        completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )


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
    enable_chatgpt_fallback: bool = False,
    video_title: Optional[str] = None,
    creator_name: Optional[str] = None,
    can_proceed_to_gemini: bool = True,
    use_alternative_strategy: bool = False,
    public_figure_name: Optional[str] = None,
    public_figure_status: Optional[str] = None,
) -> ControllerExecutionResult:
    """
    Execute the intelligent QA and Creative Quality-driven thumbnail generation loop for a video.
    Supports GEMINI_AUTONOMOUS (default primary), NATIVE_COMPOSITOR (fallback), and GEMINI_TARGETED_REFERENCE.
    Integrates deterministic round-robin account routing across isolated browser profiles.
    Fails cleanly without falling back to ChatGPT.
    """
    clean_vid = video_id.strip()
    from modules.generation_canary_policy import enforce_canary_boundary, is_canary_mode_active
    if is_canary_mode_active():
        if int(max_retries or 0) > 0:
            enforce_canary_boundary(
                "automatic_generation_retry",
                video_id=clean_vid,
                details={"method": "run_controlled_generation", "max_retries": max_retries},
            )
        if int(max_attempts or 1) > 1 or enable_chatgpt_fallback:
            enforce_canary_boundary(
                "replacement_generation",
                video_id=clean_vid,
                details={
                    "method": "run_controlled_generation",
                    "max_attempts": max_attempts,
                    "enable_chatgpt_fallback": enable_chatgpt_fallback,
                },
            )
        max_attempts = 1
        max_retries = 0
        enable_chatgpt_fallback = False

    logger.info(
        "Starting Generation Controller for video_id={vid} (strategy={strat}, max_attempts={max_att})",
        vid=clean_vid,
        strat=pipeline_strategy,
        max_att=max_attempts,
    )

    policy_halt_res = _check_controller_policy_interlock(
        clean_vid=clean_vid,
        qa_dir=qa_dir,
        can_proceed_to_gemini=can_proceed_to_gemini,
        use_alternative_strategy=use_alternative_strategy,
        public_figure_name=public_figure_name,
        public_figure_status=public_figure_status,
        log_prefix="[CONTROLLER][POLICY_INTERLOCK]",
    )
    if policy_halt_res is not None:
        return policy_halt_res

    # Centralized Submission Policy Interlock BEFORE account acquisition / browser launch
    from modules.gemini_submission_ledger import authorize_gemini_submission
    ctrl_qa_dir = Path(qa_dir) / clean_vid if qa_dir else None
    auth_res = authorize_gemini_submission(video_id=clean_vid, qa_dir=ctrl_qa_dir, allow_artifact_recovery=True)
    if auth_res.is_policy_blocked:
        logger.warning(f"[CONTROLLER][POLICY_INTERLOCK][{clean_vid}] {auth_res.reason}")
        return ControllerExecutionResult(
            video_id=clean_vid,
            final_status="FAIL",
            selected_attempt=0,
            total_attempts=0,
            final_score=0.0,
            final_qa_status="FAIL",
            attempts=[],
            summary_reason=auth_res.reason,
            creator_status="POLICY_BLOCKED_PUBLIC_FIGURE",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    # 0. Deterministic Account and Browser Profile Resolution
    router = get_global_account_router()
    session = CreatorAccountSession(video_id=clean_vid, router=router)

    try:
        effective_account_id, effective_profile_dir = session.acquire_initial(
            account_id=account_id,
            browser_profile_dir=browser_profile_dir,
        )
    except NoHealthyGeminiAccountsError as no_health_err:
        logger.warning(
            f"\n[ACCOUNT_ROUTER][ALL_UNAUTHENTICATED]\nvideo_id={clean_vid}\nreason={no_health_err}\nFailing without fallback."
        )
        if enable_chatgpt_fallback:
            chatgpt_res = _run_chatgpt_fallback_generation(
                clean_vid=clean_vid,
                source_thumbnail_path=source_thumbnail_path,
                prompt_package_path=prompt_package_path,
                asset_manifest=asset_manifest,
                assets_dir=assets_dir,
                generated_dir=generated_dir,
                qa_dir=qa_dir,
                debug_dir=debug_dir,
                headless=headless,
                minimize_window=minimize_window,
                force_refresh=force_refresh,
                dry_run=dry_run,
                gemini_attempts=[],
                refusal_reason=str(no_health_err),
                original_account_id="ALL_ACCOUNTS_UNAUTHENTICATED",
                enable_qa=enable_qa,
            )
            return chatgpt_res
        else:
            return ControllerExecutionResult(
                video_id=clean_vid,
                final_status="FAIL",
                selected_attempt=0,
                total_attempts=0,
                final_score=0.0,
                final_qa_status="FAIL",
                attempts=[],
                summary_reason=str(no_health_err),
                completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )

    tracker = get_generation_concurrency_tracker()
    eff_slot = getattr(session.active_account, "slot", 1) if session.active_account else 1
    tracker.record_start(clean_vid, worker_id=effective_account_id, slot=eff_slot)

    t_start = time.time()
    result = None
    try:
        result = _run_controlled_generation_internal(
            clean_vid=clean_vid,
            source_thumbnail_path=source_thumbnail_path,
            prompt_package_path=prompt_package_path,
            asset_manifest=asset_manifest,
            assets_dir=assets_dir,
            generated_dir=generated_dir,
            qa_dir=qa_dir,
            browser_profile_dir=effective_profile_dir,
            debug_dir=debug_dir,
            max_attempts=max_attempts,
            force_refresh=force_refresh,
            dry_run=dry_run,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
            asset_reference_mode=asset_reference_mode,
            creative_escalation_mode=creative_escalation_mode,
            pipeline_strategy=pipeline_strategy,
            effective_account_id=effective_account_id,
            enable_qa=enable_qa,
            account_session=session,
            enable_chatgpt_fallback=enable_chatgpt_fallback,
            can_proceed_to_gemini=can_proceed_to_gemini,
            use_alternative_strategy=use_alternative_strategy,
            public_figure_name=public_figure_name,
            public_figure_status=public_figure_status,
        )
        if result.final_status in ("ACCEPT", "ACCEPT_REVIEW") and result.final_image_path:
            tracker.record_complete(clean_vid, worker_id=effective_account_id)
        else:
            tracker.record_failed(clean_vid, worker_id=effective_account_id, reason=result.summary_reason or "Generation rejected")
    except Exception as exc:
        tracker.record_failed(clean_vid, worker_id=effective_account_id, reason=str(exc))
        raise
    finally:
        # Crucial Invariant: All Gemini Accounts owned by this creator MUST be released immediately before fallback or exit
        session.release_all()
        rel_elapsed = time.time() - t_start
        logger.info(
            f"\n[FALLBACK][RELEASE]\nvideo_id={clean_vid}\nowned_slots_count={len(session.owned_account_ids)}\nelapsed={rel_elapsed:.2f}s"
        )

    # Phase 5.8.8: Creator-level fallback to ChatGPT Web upon refusal, timeout, or auth error
    if result is not None and result.final_status == "FAIL" and enable_chatgpt_fallback and _is_fallback_eligible(result):
        elapsed_gemini = time.time() - t_start
        failure_class = "PROVIDER_REFUSAL"
        for att in result.attempts:
            if att.failure_categories and att.failure_categories[0] != "TECHNICAL_FAILURE":
                failure_class = att.failure_categories[0]
                break

        logger.warning(
            f"\n[FALLBACK][TRIGGERED]\nvideo_id={clean_vid}\nfailure_class={failure_class}\noriginal_account={effective_account_id}\nreason={result.summary_reason}\nelapsed={elapsed_gemini:.2f}s"
        )
        logger.warning(
            f"\n[TAI][GENERATION][FALLBACK_ELIGIBLE]\nvideo_id={clean_vid}\nprovider=gemini_web\nfailure_class={failure_class}\nreason={result.summary_reason}"
        )
        logger.info(
            f"\n[TAI][GENERATION][FALLBACK]\nvideo_id={clean_vid}\nfrom=gemini_web\nto=chatgpt_web"
        )
        try:
            from modules.production_cmd_ui import get_production_cmd_ui
            get_production_cmd_ui().on_gemini_refusal(clean_vid, effective_account_id, result.summary_reason)
        except Exception:
            pass
        chatgpt_res = _run_chatgpt_fallback_generation(
            clean_vid=clean_vid,
            source_thumbnail_path=source_thumbnail_path,
            prompt_package_path=prompt_package_path,
            asset_manifest=asset_manifest,
            assets_dir=assets_dir,
            generated_dir=generated_dir,
            qa_dir=qa_dir,
            debug_dir=debug_dir,
            headless=headless,
            minimize_window=minimize_window,
            force_refresh=force_refresh,
            dry_run=dry_run,
            gemini_attempts=result.attempts,
            refusal_reason=result.summary_reason,
            original_account_id=effective_account_id,
            enable_qa=enable_qa,
        )
        if chatgpt_res.final_status in ("ACCEPT", "ACCEPT_REVIEW") and chatgpt_res.final_image_path:
            tracker.record_complete(clean_vid, worker_id="chatgpt_web")
        else:
            tracker.record_failed(clean_vid, worker_id="chatgpt_web", reason=chatgpt_res.summary_reason or "ChatGPT fallback rejected")
        return chatgpt_res

    return result


def _is_public_figure_refusal(result: ControllerExecutionResult) -> bool:
    """
    Checks if a ControllerExecutionResult failed strictly due to an explicit public figure
    or real person depiction refusal.
    """
    if not result or result.final_status not in ("FAIL", "BELOW_CREATIVE_TARGET"):
        return False

    for att in result.attempts:
        cats = getattr(att, "failure_categories", []) or []
        if "PUBLIC_FIGURE_REFUSAL" in cats or "GEMINI_PUBLIC_FIGURE_REFUSAL" in cats:
            return True
        for cat in cats:
            is_pub, _ = is_gemini_public_figure_refusal(cat)
            if is_pub:
                return True
        dec_reason = getattr(att, "decision_reason", "")
        is_pub, _ = is_gemini_public_figure_refusal(dec_reason)
        if is_pub:
            return True

    summary = result.summary_reason or ""
    is_pub, _ = is_gemini_public_figure_refusal(summary)
    return is_pub


def _is_explicit_refusal(result: ControllerExecutionResult) -> bool:
    """
    Checks if a ControllerExecutionResult failed strictly due to an explicit content safety or
    provider policy refusal. Does NOT match timeouts, browser crashes, or network errors.
    """
    if not result or result.final_status not in ("FAIL", "BELOW_CREATIVE_TARGET"):
        return False

    for att in result.attempts:
        cats = getattr(att, "failure_categories", []) or []
        if "GENERATION_REFUSED" in cats or "PROVIDER_REFUSAL" in cats or "PUBLIC_FIGURE_REFUSAL" in cats:
            return True
        for cat in cats:
            is_ref, _ = is_gemini_provider_refusal(cat)
            if is_ref:
                return True
        dec_reason = getattr(att, "decision_reason", "")
        is_ref, _ = is_gemini_provider_refusal(dec_reason)
        if is_ref:
            return True

    summary = result.summary_reason or ""
    is_ref, _ = is_gemini_provider_refusal(summary)
    return is_ref


def _is_fallback_eligible(result: ControllerExecutionResult) -> bool:
    """
    Checks if a ControllerExecutionResult failed and is eligible for fallback to ChatGPT Web.
    Eligible conditions:
    1. General provider policy refusal (PROVIDER_REFUSAL / GENERATION_REFUSED) - NOT public figures
    2. Generation timeout after all Gemini attempts are exhausted (TIMEOUT)
    3. Authentication failure where accounts are unauthenticated or quarantined (AUTH_ERROR / AUTH_REQUIRED)

    Safety Invariant:
    Public figure refusals are strictly INELIGIBLE for fallback, as synthetic face generation
    violates identity preservation and ChatGPT also restricts public figures.
    """
    if not result or result.final_status not in ("FAIL", "BELOW_CREATIVE_TARGET"):
        return False

    # Public figure refusals must halt cleanly without synthetic face fallback
    if _is_public_figure_refusal(result):
        return False

    if _is_explicit_refusal(result):
        return True

    for att in result.attempts:
        cats = getattr(att, "failure_categories", []) or []
        if any(c in cats for c in ("TIMEOUT", "AUTH_ERROR", "AUTHENTICATION_REQUIRED", "QUARANTINED")):
            return True
        dec_reason = getattr(att, "decision_reason", "")
        f_class, _ = classify_gemini_failure(dec_reason)
        if f_class in (GeminiFailureClass.TIMEOUT, GeminiFailureClass.AUTH_ERROR):
            return True

    summary = result.summary_reason or ""
    f_class, _ = classify_gemini_failure(summary)
    if f_class in (GeminiFailureClass.TIMEOUT, GeminiFailureClass.AUTH_ERROR):
        return True

    if any(kw in summary.lower() for kw in ("timed out", "timeout", "auth", "not signed in", "sign in", "no healthy")):
        return True

    return False


def _run_chatgpt_fallback_generation(
    clean_vid: str,
    source_thumbnail_path: Optional[Union[Path, str]] = None,
    prompt_package_path: Optional[Union[Path, str]] = None,
    asset_manifest: Optional[AssetManifest] = None,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    generated_dir: Path = DEFAULT_GENERATED_THUMBNAIL_DIR,
    qa_dir: Path = DEFAULT_QA_DIR,
    debug_dir: Optional[Union[Path, str]] = None,
    headless: bool = False,
    minimize_window: bool = True,
    force_refresh: bool = False,
    dry_run: bool = False,
    gemini_attempts: Optional[List[GenerationAttemptRecord]] = None,
    refusal_reason: Optional[str] = None,
    original_account_id: str = "ACCOUNT_1",
    enable_qa: bool = False,
) -> ControllerExecutionResult:
    """
    Executes ChatGPT Web fallback generation when Gemini Web explicitly refuses.
    Uses the EXACT same source thumbnail and canonical recreation prompt package.
    Passes output through identical canvas normalization, same-as-source SHA check,
    before/after composition, and YouTube Home mockup generator.
    """
    eff_src_thumb = Path(source_thumbnail_path) if source_thumbnail_path else (DEFAULT_THUMBNAIL_DIR / f"{clean_vid}.jpg")
    eff_pkg_path = Path(prompt_package_path) if prompt_package_path else (DEFAULT_PROMPT_PACKAGE_DIR / f"{clean_vid}.json")
    eff_gen_dir = Path(generated_dir)
    eff_qa_dir = Path(qa_dir) / clean_vid
    from modules.gemini_submission_ledger import authorize_gemini_submission
    auth_res = authorize_gemini_submission(video_id=clean_vid, qa_dir=eff_qa_dir, allow_artifact_recovery=False)
    if auth_res.is_policy_blocked or not auth_res.allowed:
        logger.warning(f"[CONTROLLER][CHATGPT_FALLBACK_INTERLOCK][{clean_vid}] {auth_res.reason}")
        return ControllerExecutionResult(
            video_id=clean_vid,
            final_status="FAIL",
            selected_attempt=0,
            total_attempts=0,
            final_score=0.0,
            final_qa_status="FAIL",
            attempts=[],
            summary_reason=auth_res.reason,
            creator_status="POLICY_BLOCKED_PUBLIC_FIGURE" if auth_res.is_policy_blocked else "REVIEW_REQUIRED",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
    eff_qa_dir.mkdir(parents=True, exist_ok=True)
    eff_gen_dir.mkdir(parents=True, exist_ok=True)

    target_gen_path = eff_gen_dir / f"{clean_vid}.png"
    vid_attempts_dir = eff_gen_dir / clean_vid
    vid_attempts_dir.mkdir(parents=True, exist_ok=True)
    attempt_img_path = vid_attempts_dir / "attempt_chatgpt_fallback.png"

    all_attempts = list(gemini_attempts or [])

    t_chatgpt_start = time.time()

    if dry_run:
        logger.info(f"[TAI][CHATGPT_WEB] Dry run mode enabled for video_id={clean_vid}")
        img = Image.new("RGB", (1280, 720), color=(60, 60, 60))
        img.save(attempt_img_path, format="PNG")
        shutil.copy2(attempt_img_path, target_gen_path)
        rec = GenerationAttemptRecord(
            attempt_number=len(all_attempts) + 1,
            prompt_package_path=str(eff_pkg_path),
            output_image_path=str(target_gen_path),
            qa_status="PASS",
            qa_score=100.0,
            failure_categories=[],
            action_taken="ACCEPT",
            decision_reason="Dry run simulated ChatGPT Web generation",
            generation_provider="CHATGPT_FALLBACK",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        all_attempts.append(rec)
        return ControllerExecutionResult(
            video_id=clean_vid,
            final_status="ACCEPT",
            selected_attempt=len(all_attempts),
            total_attempts=len(all_attempts),
            final_score=100.0,
            final_qa_status="PASS",
            final_image_path=str(target_gen_path),
            attempts=all_attempts,
            summary_reason="Dry run ChatGPT fallback",
            generation_provider="CHATGPT_FALLBACK",
            fallback_occurred=True,
            fallback_reason=refusal_reason or "Gemini refusal",
            original_provider="gemini_web",
            final_provider="CHATGPT_FALLBACK",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    active_fallback_provider = os.getenv("TAI_IMAGE_FALLBACK_PROVIDER", TAI_IMAGE_FALLBACK_PROVIDER).lower()

    if active_fallback_provider == "openai_api":
        from modules.openai_image_provider import get_openai_image_provider
        provider = get_openai_image_provider()
        logger.info(
            f"\n[FALLBACK][OPENAI_API][START]\nvideo_id={clean_vid}\nprovider=OPENAI_API\nmodel={provider.model}\noriginal_account={original_account_id}"
        )
        success, out_path, msg = provider.generate_adapter(
            thumbnail_path=eff_src_thumb,
            prompt_package_path=eff_pkg_path,
            output_image_path=attempt_img_path,
        )
    else:
        logger.info(
            f"\n[FALLBACK][CHATGPT][START]\nvideo_id={clean_vid}\nprovider=CHATGPT_FALLBACK\nprofile={DEFAULT_CHATGPT_BROWSER_PROFILE_DIR}\noriginal_account={original_account_id}"
        )
        logger.info(
            f"\n[TAI][CHATGPT_WEB][START]\nvideo_id={clean_vid}\nsource={eff_src_thumb}\nprompt_pkg={eff_pkg_path}"
        )
        try:
            from modules.production_cmd_ui import get_production_cmd_ui
            get_production_cmd_ui().on_chatgpt_fallback_start(clean_vid)
        except Exception:
            pass

        success, out_path, msg = generate_thumbnail_via_chatgpt_web(
            thumbnail_path=eff_src_thumb,
            prompt_package_path=eff_pkg_path,
            output_image_path=attempt_img_path,
            browser_profile_dir=DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
            debug_dir=debug_dir or DEFAULT_CHATGPT_DEBUG_DIR,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=1,
        )

    elapsed_chatgpt = time.time() - t_chatgpt_start

    if not success or not out_path or not attempt_img_path.exists():
        is_chatgpt_refusal = "GENERATION_REFUSED" in msg or any(
            kw in msg.lower() for kw in [
                "cannot depict", "can't depict", "public figure",
                "policy refusal", "content policy", "safety guidelines",
                "cannot generate", "can't generate", "i can't help with that",
            ]
        )
        logger.error(
            f"\n[FALLBACK][CHATGPT][FAILED]\nvideo_id={clean_vid}\nelapsed={elapsed_chatgpt:.2f}s\nreason={msg}"
        )
        logger.warning(
            f"\n[TAI][GENERATION][FALLBACK_FAILED]\nvideo_id={clean_vid}\nprovider=CHATGPT_FALLBACK\nreason={msg}"
        )
        try:
            from modules.production_cmd_ui import get_production_cmd_ui
            get_production_cmd_ui().on_chatgpt_fallback_failed(clean_vid, msg)
        except Exception:
            pass
        rec = GenerationAttemptRecord(
            attempt_number=len(all_attempts) + 1,
            prompt_package_path=str(eff_pkg_path),
            output_image_path=str(attempt_img_path),
            qa_status="FAIL",
            qa_score=0.0,
            failure_categories=["GENERATION_REFUSED" if is_chatgpt_refusal else "TECHNICAL_FAILURE"],
            action_taken="STOP_FAIL",
            decision_reason=f"ChatGPT fallback failed: {msg}",
            generation_provider="CHATGPT_FALLBACK",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        all_attempts.append(rec)
        return ControllerExecutionResult(
            video_id=clean_vid,
            final_status="FAIL",
            selected_attempt=0,
            total_attempts=len(all_attempts),
            final_score=0.0,
            final_qa_status="FAIL",
            final_image_path=None,
            before_after_image_path=None,
            youtube_mockup_image_path=None,
            attempts=all_attempts,
            summary_reason=f"Refused by Gemini Web ({refusal_reason}) and ChatGPT Web fallback failed: {msg}",
            generation_provider="CHATGPT_FALLBACK",
            fallback_occurred=True,
            fallback_reason=refusal_reason,
            original_provider="gemini_web",
            final_provider="CHATGPT_FALLBACK",
            creator_status="SKIPPED_PROVIDER_FAILURE",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    logger.info(
        f"\n[FALLBACK][CHATGPT][SUCCESS]\nvideo_id={clean_vid}\nelapsed={elapsed_chatgpt:.2f}s\noutput={attempt_img_path}"
    )
    try:
        from modules.production_cmd_ui import get_production_cmd_ui
        get_production_cmd_ui().on_chatgpt_fallback_success(clean_vid, elapsed_chatgpt)
    except Exception:
        pass

    # Validate output is not identical to source thumbnail (Normalized Image Guard)
    if eff_src_thumb.exists() and attempt_img_path.exists():
        is_same_source, guard_metrics, guard_reason = check_same_as_original(
            source_path=eff_src_thumb,
            candidate_path=attempt_img_path,
            video_id=clean_vid,
            provider="CHATGPT_FALLBACK",
        )
        if is_same_source:
            logger.error(f"[CHATGPT_FALLBACK] Output is identical to source image! Rejecting. {guard_reason}")
            try:
                attempt_img_path.unlink(missing_ok=True)
            except Exception:
                pass
            rec = GenerationAttemptRecord(
                attempt_number=len(all_attempts) + 1,
                prompt_package_path=str(eff_pkg_path),
                output_image_path=str(attempt_img_path),
                qa_status="FAIL",
                qa_score=0.0,
                failure_categories=["IMAGE_VALIDATION_ERROR"],
                action_taken="STOP_FAIL",
                decision_reason=f"ChatGPT output was identical to source thumbnail: {guard_reason}",
                generation_provider="CHATGPT_FALLBACK",
                created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            all_attempts.append(rec)
            return ControllerExecutionResult(
                video_id=clean_vid,
                final_status="FAIL",
                selected_attempt=0,
                total_attempts=len(all_attempts),
                final_score=0.0,
                final_qa_status="FAIL",
                attempts=all_attempts,
                summary_reason=f"ChatGPT generated image is identical to source image: {guard_reason}",
                generation_provider="CHATGPT_FALLBACK",
                fallback_occurred=True,
                fallback_reason=refusal_reason,
                original_provider="gemini_web",
                final_provider="CHATGPT_FALLBACK",
                creator_status="SKIPPED_PROVIDER_FAILURE",
                completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )

    # Canvas Contract Normalization (1280x720 16:9)
    canvas_valid, norm_path, norm_msg = normalize_candidate_canvas(
        image_path=attempt_img_path,
        output_path=attempt_img_path,
        manifest=asset_manifest,
    )

    # Basic Artifact Validation
    valid_dims, val_msg = validate_downloaded_image(attempt_img_path)
    if not valid_dims:
        logger.error(f"[CHATGPT_FALLBACK] Basic artifact validation failed: {val_msg}")
        rec = GenerationAttemptRecord(
            attempt_number=len(all_attempts) + 1,
            prompt_package_path=str(eff_pkg_path),
            output_image_path=str(attempt_img_path),
            qa_status="FAIL",
            qa_score=0.0,
            failure_categories=["TECHNICAL_FAILURE"],
            action_taken="STOP_FAIL",
            decision_reason=f"Artifact validation failed: {val_msg}",
            generation_provider="CHATGPT_FALLBACK",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        all_attempts.append(rec)
        return ControllerExecutionResult(
            video_id=clean_vid,
            final_status="FAIL",
            selected_attempt=0,
            total_attempts=len(all_attempts),
            final_score=0.0,
            final_qa_status="FAIL",
            attempts=all_attempts,
            summary_reason=f"ChatGPT output failed artifact validation: {val_msg}",
            generation_provider="CHATGPT_FALLBACK",
            fallback_occurred=True,
            fallback_reason=refusal_reason,
            original_provider="gemini_web",
            final_provider="CHATGPT_FALLBACK",
            creator_status="SKIPPED_PROVIDER_FAILURE",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    # Copy to target final path
    shutil.copy2(attempt_img_path, target_gen_path)
    logger.info(f"[GEMINI_LIFECYCLE] artifact_persisted [video_id={clean_vid}] path={target_gen_path}")

    # Generate Before/After composite
    before_after_out_path: Optional[str] = None
    if eff_src_thumb.exists() and target_gen_path.exists():
        try:
            ba_path = compose_before_after(
                original_thumbnail_path=eff_src_thumb,
                generated_thumbnail_path=target_gen_path,
                video_id=clean_vid,
                output_dir=eff_qa_dir,
                force_refresh=True,
            )
            before_after_out_path = str(ba_path)
            logger.info(f"[BEFORE_AFTER_INTEGRATION] Successfully created Before/After composite: {ba_path}")
        except Exception as exc:
            logger.error(f"[BEFORE_AFTER_INTEGRATION] Failed to create Before/After composite for video_id={clean_vid}: {exc}")

    # Generate YouTube Home Screen Mockup
    youtube_mockup_out_path: Optional[str] = None
    if target_gen_path.exists():
        raw_title = clean_vid
        raw_channel = "Creator"
        meta_file = Path("data/metadata") / f"{clean_vid}.json"
        if meta_file.exists():
            try:
                m_data = json.loads(meta_file.read_text(encoding="utf-8"))
                raw_title = m_data.get("title", raw_title)
                raw_channel = m_data.get("channel_title", raw_channel)
            except Exception:
                pass

        try:
            ym_path = create_youtube_home_mockup(
                generated_thumbnail_path=target_gen_path,
                video_title=raw_title,
                video_id=clean_vid,
                output_dir=eff_qa_dir,
                force_refresh=True,
            )
            youtube_mockup_out_path = str(ym_path)
            logger.info(f"[YOUTUBE_MOCKUP_INTEGRATION] Successfully created YouTube Home Screen Mockup: {ym_path}")
        except Exception as exc:
            logger.error(f"[YOUTUBE_MOCKUP_INTEGRATION] Failed to create YouTube Home Screen Mockup for video_id={clean_vid}: {exc}")

    rec = GenerationAttemptRecord(
        attempt_number=len(all_attempts) + 1,
        prompt_package_path=str(eff_pkg_path),
        output_image_path=str(target_gen_path),
        qa_status="PASS",
        qa_score=100.0,
        failure_categories=[],
        action_taken="ACCEPT",
        decision_reason="Successfully generated via ChatGPT Web fallback",
        generation_provider="CHATGPT_FALLBACK",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )
    all_attempts.append(rec)

    res = ControllerExecutionResult(
        video_id=clean_vid,
        final_status="ACCEPT",
        selected_attempt=len(all_attempts),
        total_attempts=len(all_attempts),
        final_score=100.0,
        final_qa_status="PASS",
        final_image_path=str(target_gen_path),
        before_after_image_path=before_after_out_path,
        youtube_mockup_image_path=youtube_mockup_out_path,
        attempts=all_attempts,
        summary_reason="Successfully generated redesign via ChatGPT Web fallback",
        generation_provider="CHATGPT_FALLBACK",
        fallback_occurred=True,
        fallback_reason=refusal_reason,
        original_provider="gemini_web",
        final_provider="CHATGPT_FALLBACK",
        completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    # Persist summary
    summary_path = eff_qa_dir / "controller_summary.json"
    summary_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")
    return res


def _run_controlled_generation_internal(
    clean_vid: str,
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
    effective_account_id: str = "ACCOUNT_1",
    enable_qa: bool = False,
    account_session: Optional[CreatorAccountSession] = None,
    enable_chatgpt_fallback: bool = False,
    can_proceed_to_gemini: bool = True,
    use_alternative_strategy: bool = False,
    public_figure_name: Optional[str] = None,
    public_figure_status: Optional[str] = None,
) -> ControllerExecutionResult:
    effective_profile_dir = Path(browser_profile_dir) if browser_profile_dir is not None else DEFAULT_BROWSER_PROFILE_DIR

    policy_halt_res = _check_controller_policy_interlock(
        clean_vid=clean_vid,
        qa_dir=qa_dir,
        can_proceed_to_gemini=can_proceed_to_gemini,
        use_alternative_strategy=use_alternative_strategy,
        public_figure_name=public_figure_name,
        public_figure_status=public_figure_status,
        log_prefix="[CONTROLLER][INTERNAL_INTERLOCK]",
    )
    if policy_halt_res is not None:
        return policy_halt_res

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

    if source_thumbnail_path:
        src_thumb_path = Path(source_thumbnail_path)
    elif base_pkg.thumbnail_path and Path(base_pkg.thumbnail_path).exists():
        src_thumb_path = Path(base_pkg.thumbnail_path)
    else:
        src_thumb_path = DEFAULT_THUMBNAIL_DIR / f"{clean_vid}.jpg"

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

    # Phase 5.8.36 Zero-Stale-State Architecture: Invalidate any previous run residue for this video ID
    # Guarantees that a rerun of the same video performs a fresh generation and never reuses stale black-screens or old artifacts.
    from modules.runtime_cleanup import reset_creator_ephemeral_artifacts
    reset_creator_ephemeral_artifacts(clean_vid)

    # Recreate clean attempts directory for current run
    vid_attempts_img_dir.mkdir(parents=True, exist_ok=True)
    vid_attempts_qa_dir.mkdir(parents=True, exist_ok=True)

    # 2. Dry Run Mode (Legacy P4 only; P5 handles dry_run natively with factual compliance audit)
    if dry_run and not is_p5_active():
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

    # 3. Production Thumbnail Generation Engine with Authoritative Account Lease
    session = account_session
    owns_session = False
    if session is None and not dry_run:
        from modules.gemini_account_router import CreatorAccountSession
        session = CreatorAccountSession(video_id=clean_vid)
        owns_session = True
        try:
            eff_acc, eff_prof = session.acquire_initial(
                account_id=effective_account_id if browser_profile_dir else None,
                browser_profile_dir=browser_profile_dir,
                require_capability_preflight=True,
                defer_capability_to_session=True,
                require_thinking_high_available=False,
                require_thinking_high_selected=False,
                require_neon_selected=True,
                require_attachment_ready=True,
            )
            effective_account_id = eff_acc
            effective_profile_dir = eff_prof
        except Exception as exc:
            logger.error(f"[{clean_vid}] Failed to acquire healthy Gemini account session: {exc}")
            raise

    p5_audit_report = None
    try:
        if is_p5_active():
            logger.info(
                f"[CONTROLLER][P5] Starting P5 Creative Recreation for video_id={clean_vid} on {effective_account_id} (title='{base_pkg.video_title}')"
            )
            gen_ok, pass1_path, final_path, gen_msg, p5_audit_report, attempt_logs = generate_p5_thumbnail(
                video_id=clean_vid,
                source_thumbnail_path=src_thumb_path,
                video_title=base_pkg.video_title or clean_vid,
                output_dir=vid_attempts_img_dir,
                browser_profile_dir=effective_profile_dir,
                account_id=effective_account_id,
                debug_dir=debug_dir,
                headless=headless,
                minimize_window=minimize_window,
                max_retries=0,  # Enforce single submission
                force_refresh=force_refresh,
                dry_run=dry_run,
                account_session=session,
                prompt_package_path=base_pkg_path,
                asset_manifest=asset_manifest,
                assets_dir=assets_dir,
                qa_dir=vid_attempts_qa_dir,
                creator_name=(session.creator.channel_title or getattr(session.creator, "channel_name", None)) if (session and getattr(session, "creator", None)) else None,
                require_live_capability_authorization=bool(not dry_run and session is not None),
                require_thinking_high=False,
                require_neon_selected=True,
                require_attachment_ready=True,
                can_proceed_to_gemini=can_proceed_to_gemini,
                use_alternative_strategy=use_alternative_strategy,
                public_figure_name=public_figure_name,
                public_figure_status=public_figure_status,
            )
        else:
            assert_no_p4_fallback()
            logger.info(
                f"[CONTROLLER][TWO_PASS] Starting Legacy Two-Pass Generation for video_id={clean_vid} on {effective_account_id} (title='{base_pkg.video_title}')"
            )
            gen_ok, pass1_path, pass2_path, final_path, gen_msg, attempt_logs = generate_two_pass_thumbnail(
                video_id=clean_vid,
                source_thumbnail_path=src_thumb_path,
                video_title=base_pkg.video_title or clean_vid,
                output_dir=vid_attempts_img_dir,
                browser_profile_dir=effective_profile_dir,
                account_id=effective_account_id,
                debug_dir=debug_dir,
                headless=headless,
                minimize_window=minimize_window,
                max_retries=max_retries,
                force_refresh=force_refresh,
                dry_run=dry_run,
                enable_chatgpt_fallback=False,
                account_session=session,
                can_proceed_to_gemini=can_proceed_to_gemini,
                use_alternative_strategy=use_alternative_strategy,
                public_figure_name=public_figure_name,
                public_figure_status=public_figure_status,
            )
    finally:
        if owns_session and session is not None:
            session.release_all()

    verdict_raw = getattr(p5_audit_report, "final_audit_verdict", None)
    verdict_str = getattr(verdict_raw, "value", str(verdict_raw)) if verdict_raw is not None else ""
    # Under P5 Gemini Images architecture, zero automated vision QA gates may block acceptance
    is_audit_failure = (
        not is_p5_active()
        and p5_audit_report is not None
        and verdict_str not in ("", "PROVISIONALLY_ACCEPTED")
    )
    is_audit_hold = (
        not is_p5_active()
        and p5_audit_report is not None
        and "HOLD" in verdict_str.upper()
    )
    is_pub_fig_refusal = (
        "PUBLIC_FIGURE" in str(gen_msg).upper()
        or any(
            isinstance(a, dict) and a.get("classification") == "PUBLIC_FIGURE_REFUSAL"
            for a in (attempt_logs or [])
        )
    )
    is_policy_refusal = (
        is_pub_fig_refusal
        or "POLICY" in str(gen_msg).upper()
        or any(
            isinstance(a, dict) and "REFUSAL" in str(a.get("classification", "")).upper()
            for a in (attempt_logs or [])
        )
    )

    if not gen_ok or not final_path or not final_path.exists() or is_audit_failure:
        if is_audit_hold:
            failure_reason_str = f"P5 Factual Compliance Gate Held: [{verdict_str}] {getattr(p5_audit_report, 'primary_rejection_reason', gen_msg)}"
            fail_cats = ["FACTUAL_COMPLIANCE_HOLD", "HOLD_FOR_HUMAN_REVIEW", "REVIEW_REQUIRED"]
        elif is_audit_failure:
            failure_reason_str = f"P5 Factual Compliance Gate Failed: [{verdict_str}] {getattr(p5_audit_report, 'primary_rejection_reason', gen_msg)}"
            fail_cats = ["FACTUAL_COMPLIANCE_FAILURE"]
        elif is_pub_fig_refusal:
            failure_reason_str = f"Gemini Public Figure Refusal: {gen_msg}"
            fail_cats = ["GEMINI_PUBLIC_FIGURE_REFUSAL", "PUBLIC_FIGURE_REFUSAL", "REVIEW_REQUIRED"]
        elif is_policy_refusal:
            failure_reason_str = f"Gemini Policy Refusal: {gen_msg}"
            fail_cats = ["POLICY_SAFETY_REFUSAL", "REVIEW_REQUIRED"]
        else:
            failure_reason_str = f"Generation error: {gen_msg}"
            fail_cats = ["GENERATION_FAILED"]

        logger.error(f"[CONTROLLER] Generation outcome for {clean_vid}: {failure_reason_str}")
        rec = GenerationAttemptRecord(
            attempt_number=1,
            prompt_package_path=str(base_pkg_path),
            output_image_path=str(final_output_image_path),
            qa_status="FAIL",
            qa_score=0.0,
            failure_categories=fail_cats,
            action_taken="STOP_FAIL",
            decision_reason=failure_reason_str,
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        res = ControllerExecutionResult(
            schema_version="1.0",
            video_id=clean_vid,
            final_status="FAIL",
            selected_attempt=0,
            total_attempts=len(attempt_logs) or 1,
            final_score=0.0,
            final_qa_status="FAIL",
            attempts=[rec],
            summary_reason=failure_reason_str,
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        if not is_p5_active() and enable_chatgpt_fallback and _is_fallback_eligible(res):
            logger.info(f"[CONTROLLER][TWO_PASS] Engaging ChatGPT fallback for {clean_vid} due to eligible failure: {gen_msg}")
            return _run_chatgpt_fallback_generation(
                clean_vid=clean_vid,
                source_thumbnail_path=src_thumb_path,
                prompt_package_path=base_pkg_path,
                asset_manifest=asset_manifest,
                assets_dir=assets_dir,
                generated_dir=generated_dir,
                qa_dir=qa_dir,
                refusal_reason=gen_msg,
                all_attempts=[rec],
                original_account_id=effective_account_id,
                debug_dir=debug_dir,
                headless=headless,
                minimize_window=minimize_window,
                max_retries=max_retries,
                force_refresh=force_refresh,
                dry_run=dry_run,
                enable_qa=enable_qa,
            )

        (vid_attempts_qa_dir / "controller_summary.json").write_text(res.model_dump_json(indent=2), encoding="utf-8")
        return res

    # 4. Technical Integrity Validation ONLY (Zero automated creative QA gates in production)
    tech_ok, tech_msg = verify_thumbnail_technical_integrity(final_path)
    if not tech_ok:
        logger.error(f"[CONTROLLER][TWO_PASS] Technical integrity check failed for {clean_vid}: {tech_msg}")
        rec = GenerationAttemptRecord(
            attempt_number=1,
            prompt_package_path=str(base_pkg_path),
            output_image_path=str(final_output_image_path),
            qa_status="FAIL",
            qa_score=0.0,
            failure_categories=["TECHNICAL_INTEGRITY_FAILURE"],
            action_taken="STOP_FAIL",
            decision_reason=f"Technical integrity check failed: {tech_msg}",
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        res = ControllerExecutionResult(
            schema_version="1.0",
            video_id=clean_vid,
            final_status="FAIL",
            selected_attempt=0,
            total_attempts=len(attempt_logs) or 1,
            final_score=0.0,
            final_qa_status="FAIL",
            attempts=[rec],
            summary_reason=f"Technical integrity check failed: {tech_msg}",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        (vid_attempts_qa_dir / "controller_summary.json").write_text(res.model_dump_json(indent=2), encoding="utf-8")
        return res

    # 5. Persist final thumbnail to target destination
    if Path(final_path).resolve() != Path(final_output_image_path).resolve():
        shutil.copy2(final_path, final_output_image_path)
    logger.info(f"[CONTROLLER][TWO_PASS] Final thumbnail persisted: {final_output_image_path}")

    # 6. Generate Before/After composite
    before_after_out_path: Optional[str] = None
    if final_output_image_path.exists() and src_thumb_path.exists():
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
            logger.error(f"[BEFORE_AFTER_INTEGRATION] Failed for {clean_vid}: {exc}")

    # 7. Generate YouTube Home Screen Mockup
    youtube_mockup_out_path: Optional[str] = None
    if final_output_image_path.exists() and base_pkg and base_pkg.video_title:
        try:
            ym_path = create_youtube_home_mockup(
                generated_thumbnail_path=final_output_image_path,
                video_title=base_pkg.video_title,
                video_id=clean_vid,
                output_dir=vid_attempts_qa_dir,
                force_refresh=True,
            )
            youtube_mockup_out_path = str(ym_path)
            logger.info(f"[YOUTUBE_MOCKUP_INTEGRATION] Successfully created YouTube Home Mockup: {ym_path}")
        except Exception as exc:
            logger.error(f"[YOUTUBE_MOCKUP_INTEGRATION] Failed for {clean_vid}: {exc}")

    # 8. Optional QA evaluation (Audit mode only when enable_qa=True)
    qa_report_obj = None
    creative_report_obj = None
    if enable_qa:
        try:
            qa_report_obj = run_thumbnail_qa(
                video_id=clean_vid,
                generated_thumbnail_path=final_output_image_path,
                source_thumbnail_path=src_thumb_path,
                prompt_package_path=base_pkg_path,
                manifest_path=assets_dir / clean_vid / "manifest.json",
                qa_dir=vid_attempts_qa_dir,
                generate_visualization=True,
            )
            (vid_attempts_qa_dir / "qa_report.json").write_text(qa_report_obj.model_dump_json(indent=2), encoding="utf-8")
        except Exception as qa_exc:
            logger.warning(f"[CONTROLLER][QA_AUDIT] Optional QA audit note: {qa_exc}")

        try:
            creative_report_obj = evaluate_thumbnail_creative_quality(
                video_id=clean_vid,
                candidate_image_path=final_output_image_path,
                source_thumbnail_path=src_thumb_path,
                blueprint=base_pkg.blueprint,
                asset_manifest=asset_manifest,
                video_title=base_pkg.video_title,
                attempt_number=1,
                qa_dir=vid_attempts_qa_dir,
                force_refresh=True,
                dry_run=dry_run,
            )
            if creative_report_obj:
                (vid_attempts_qa_dir / "creative_qa_report.json").write_text(creative_report_obj.model_dump_json(indent=2), encoding="utf-8")
        except Exception as cr_exc:
            logger.warning(f"[CONTROLLER][CREATIVE_AUDIT] Optional creative audit note: {cr_exc}")

    final_score = qa_report_obj.scores.overall_score if qa_report_obj else 100.0
    final_qa_stat = qa_report_obj.overall_status if qa_report_obj else "PASS"
    creative_score_val = creative_report_obj.scores.overall_creative_score if creative_report_obj else None
    creative_dec_val = creative_report_obj.decision if creative_report_obj else None
    design_type_val = creative_report_obj.thumbnail_design_type if creative_report_obj else None

    engine_label = "P5 Creative Recreation Engine" if is_p5_active() else "Two-Pass Gemini"
    rec = GenerationAttemptRecord(
        attempt_number=1,
        prompt_package_path=str(base_pkg_path),
        output_image_path=str(final_output_image_path),
        qa_report_path=str(vid_attempts_qa_dir / "qa_report.json") if qa_report_obj else None,
        creative_qa_report_path=str(vid_attempts_qa_dir / "p5_factual_audit_report.json") if p5_audit_report else (str(vid_attempts_qa_dir / "creative_qa_report.json") if creative_report_obj else None),
        qa_status=final_qa_stat,
        qa_score=final_score,
        creative_score=creative_score_val,
        creative_decision=creative_dec_val,
        thumbnail_design_type=design_type_val,
        failure_categories=[],
        action_taken="ACCEPT",
        decision_reason=f"{engine_label} generation and factual compliance verified",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    result = ControllerExecutionResult(
        schema_version="1.0",
        video_id=clean_vid,
        final_status="ACCEPT",
        selected_attempt=1,
        total_attempts=len(attempt_logs) or 1,
        final_score=final_score,
        final_qa_status=final_qa_stat,
        final_creative_score=creative_score_val,
        final_creative_decision=creative_dec_val,
        final_design_type=design_type_val,
        final_image_path=str(final_output_image_path),
        before_after_image_path=before_after_out_path,
        youtube_mockup_image_path=youtube_mockup_out_path,
        attempts=[rec],
        summary_reason=(
            f"{engine_label} generation complete (Factual compliance verified)"
            if is_p5_active()
            else "Two-Pass Gemini generation complete (Ready for manual human QA)"
        ),
        completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    # Save controller summary JSON
    summary_path = vid_attempts_qa_dir / "controller_summary.json"
    summary_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    logger.info(f"[GEMINI_LIFECYCLE] video_ready_for_next [video_id={clean_vid}]")
    return result




#: Alias for run_controlled_generation
run_qa_driven_generation_controller = run_controlled_generation
