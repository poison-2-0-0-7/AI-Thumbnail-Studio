"""
thumbnail_generation_controller.py
==================================

Phase 5 — Intelligent QA-Driven Thumbnail Generation & Regeneration Controller.

Orchestrates thumbnail generation through the Gemini Web App, evaluates output
fidelity via Phase 4 QA, classifies failure reasons (actionable vs. source limitations),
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
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_MAX_GENERATION_ATTEMPTS,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_QA_DIR,
    DEFAULT_THUMBNAIL_DIR,
    GEMINI_MAX_RETRIES,
    GEMINI_MINIMIZE_WINDOW,
)
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    validate_downloaded_image,
)
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    QACheckDetail,
    QAReport,
    RedesignBlueprint,
)
from modules.thumbnail_qa_checker import run_thumbnail_qa

# Configure dedicated controller log
try:
    logger.add(
        str(CONTROLLER_LOG_PATH),
        rotation="10 MB",
        retention="30 days",
        level="DEBUG",
        filter=lambda record: "controller" in record["name"] or "thumbnail_generation_controller" in record["file"].name,
    )
except Exception:
    pass


# ---------------------------------------------------------------------------
# 1. Failure Classification
# ---------------------------------------------------------------------------


def classify_qa_failures(
    qa_report: QAReport,
    blueprint: Optional[RedesignBlueprint] = None,
    manifest: Optional[AssetManifest] = None,
) -> List[Tuple[str, str, bool]]:
    """
    Categorize QA warnings and failures into structured failure categories and
    determine whether each issue is actionable via generation prompt adaptation.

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

    # Fallback if non-pass with empty categories
    if qa_report.overall_status != "PASS" and not items:
        summary_reason = "; ".join(qa_report.warnings + qa_report.failures) or "QA score below pass threshold"
        items.append(("OTHER", summary_reason, True))

    return items


# ---------------------------------------------------------------------------
# 2. Regeneration Decision Matrix
# ---------------------------------------------------------------------------


def decide_controller_action(
    attempt_number: int,
    max_attempts: int,
    qa_report: QAReport,
    failure_items: List[Tuple[str, str, bool]],
) -> Tuple[Literal["ACCEPT", "ACCEPT_REVIEW", "REGENERATE", "STOP_FAIL"], str]:
    """
    Decide next controller action based on QA status, failure classifications,
    actionability, and remaining generation attempt budget.

    Returns:
        (action, decision_reason)
    """
    # 1. QA PASS -> Always ACCEPT
    if qa_report.overall_status == "PASS":
        return "ACCEPT", "All technical, asset fidelity, and typography checks passed with high confidence."

    # Actionable vs Non-Actionable (Source Limitations)
    actionable_issues = [item for item in failure_items if item[2] is True]
    source_limitations = [item for item in failure_items if item[0] == "SOURCE_LIMITATION" or item[2] is False]

    # 2. QA REVIEW Decision
    if qa_report.overall_status == "REVIEW":
        # If the ONLY issues are source limitations / measurement uncertainty -> ACCEPT_REVIEW
        if not actionable_issues and source_limitations:
            limitations_desc = "; ".join([s[1] for s in source_limitations])
            return (
                "ACCEPT_REVIEW",
                f"Review status is solely due to source image limitation ({limitations_desc}); "
                "regeneration is unlikely to increase ground-truth source detail.",
            )

        # If there are actionable issues and attempts remain -> REGENERATE
        if attempt_number < max_attempts:
            actionable_desc = ", ".join([a[0] for a in actionable_issues])
            return (
                "REGENERATE",
                f"Actionable QA review issues detected ({actionable_desc}); attempting regeneration {attempt_number+1}/{max_attempts}.",
            )
        else:
            return (
                "ACCEPT_REVIEW",
                f"Maximum attempt budget reached ({max_attempts}); accepting best available review candidate.",
            )

    # 3. QA FAIL Decision
    if qa_report.overall_status == "FAIL":
        if attempt_number < max_attempts:
            fail_desc = ", ".join([f[0] for f in failure_items])
            return (
                "REGENERATE",
                f"Critical QA failure detected ({fail_desc}); attempting regeneration {attempt_number+1}/{max_attempts}.",
            )
        else:
            return (
                "STOP_FAIL",
                f"Critical QA failure persisted after maximum generation attempts ({max_attempts}).",
            )

    return "STOP_FAIL", "Unknown QA state"


# ---------------------------------------------------------------------------
# 3. Failure-Specific Targeted Prompt Adaptation
# ---------------------------------------------------------------------------


def build_prompt_correction(
    failure_items: List[Tuple[str, str, bool]],
    blueprint: Optional[RedesignBlueprint] = None,
    attempt_number: int = 1,
) -> str:
    """
    Build a targeted, deterministic correction block addressing specific QA failures.
    """
    categories = {item[0] for item in failure_items if item[2] is True}
    corrections: List[str] = []

    # Tier-1 missing correction
    if "TIER1_MISSING" in categories or "TIER1_UNCERTAIN" in categories:
        missing_notes = [item[1] for item in failure_items if item[0] in ("TIER1_MISSING", "TIER1_UNCERTAIN")]
        corrections.append(
            "• CRITICAL SOURCE PRESERVATION:\n"
            f"  In the previous attempt: {'; '.join(missing_notes)}.\n"
            "  You MUST strictly preserve the exact vehicle, person, and story-critical objects "
            "from the supplied reference assets. Do NOT replace or reconstruct them."
        )

    # Object fidelity low correction
    if "OBJECT_FIDELITY_LOW" in categories:
        corrections.append(
            "• OBJECT & COLOR FIDELITY:\n"
            "  Ensure all course props, traffic cones, and pavement markings exactly match the colors, "
            "shapes, and visual characteristics of the provided reference assets."
        )

    # Text missing correction
    if "TEXT_MISSING" in categories:
        headline = blueprint.typography.headline if (blueprint and blueprint.typography) else "Headline"
        corrections.append(
            "• MANDATORY TYPOGRAPHY:\n"
            f"  The required headline text '{headline}' was missing in the previous output.\n"
            f"  You MUST prominently render the exact text '{headline}' in bold, high-contrast typography "
            "in the designated safe text area."
        )

    # Text incorrect correction
    if "TEXT_INCORRECT" in categories:
        headline = blueprint.typography.headline if (blueprint and blueprint.typography) else "Headline"
        corrections.append(
            "• TYPOGRAPHY ACCURACY:\n"
            f"  Render ONLY the exact headline text: '{headline}'.\n"
            "  Do NOT add any unauthorized words, clickbait terms, or spelling modifications."
        )

    # Composition weak correction
    if "COMPOSITION_WEAK" in categories:
        subject = blueprint.source.primary_subject if (blueprint and blueprint.source) else "primary subject"
        corrections.append(
            "• COMPOSITION & FRAMING:\n"
            f"  Adjust camera framing to strongly emphasize the {subject} with clear hero placement "
            "occupying a balanced 25-45% of the frame while maintaining clean 16:9 safe margins."
        )

    # Hallucination correction
    if "HALLUCINATION_RISK" in categories:
        corrections.append(
            "• STRICT ENTITY BOUNDARIES:\n"
            "  Do NOT add any extra people, crowd spectators, or unauthorized vehicles.\n"
            "  Include ONLY the primary subject and elements present in the provided reference assets."
        )

    if not corrections:
        corrections.append(
            "• FIDELITY REFINEMENT:\n"
            "  Ensure all primary source assets are cleanly integrated with high visual fidelity."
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
) -> Tuple[GeminiPromptPackage, str]:
    """
    Create an adapted GeminiPromptPackage containing targeted corrections while preserving
    all original source instructions, blueprints, and asset mappings.
    """
    correction_text = build_prompt_correction(
        failure_items=failure_items,
        blueprint=base_package.blueprint,
        attempt_number=attempt_number,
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
    return adapted_pkg, correction_text


# ---------------------------------------------------------------------------
# 4. Candidate Ranking & Selection
# ---------------------------------------------------------------------------


def rank_and_select_best_candidate(
    attempts: List[GenerationAttemptRecord],
    qa_reports: Dict[int, QAReport],
) -> Tuple[int, GenerationAttemptRecord]:
    """
    Rank all generation attempt candidates deterministically.

    Priority hierarchy:
    1. Tier-1 Hard Gate Validity (zero missing Tier-1 assets always beats missing Tier-1)
    2. QA Status: PASS (3) > REVIEW (2) > FAIL (1)
    3. Zero technical validation errors (valid 16:9 non-blank image)
    4. Higher asset fidelity score
    5. Higher identity score
    6. Lower hallucination risk: low (3) > medium (2) > high (1)
    7. Higher overall QA score
    8. Lower attempt number (favor earlier attempt on tie)

    Returns:
        (selected_attempt_number, selected_attempt_record)
    """
    if not attempts:
        raise ValueError("No attempts available for candidate selection")

    def candidate_sort_key(att: GenerationAttemptRecord) -> Tuple[Any, ...]:
        rep = qa_reports.get(att.attempt_number)
        if rep is None:
            return (0, 0, 0, 0, 0, 0, 0, -att.attempt_number)

        # 1. Tier 1 hard gate validity
        missing_t1 = sum(1 for t1 in rep.tier1_assets if t1.status == "fail")
        t1_gate_valid = 1 if missing_t1 == 0 else 0

        # 2. QA Status rank
        status_rank = 3 if rep.overall_status == "PASS" else (2 if rep.overall_status == "REVIEW" else 1)

        # 3. Technical validity
        tech_valid = 1 if rep.checks.get("technical_validation", QACheckDetail(check_name="", status="fail", reason="")).status == "pass" else 0

        # 4. Asset Fidelity
        fid_score = rep.scores.asset_fidelity_score

        # 5. Identity Score
        id_score = rep.scores.identity_score

        # 6. Hallucination Risk
        hallu_rank = 3 if rep.scores.hallucination_risk == "low" else (2 if rep.scores.hallucination_risk == "medium" else 1)

        # 7. Overall Score
        overall_score = rep.scores.overall_score

        # 8. Inverted attempt number (prefer earlier attempt)
        inv_attempt = -att.attempt_number

        return (
            t1_gate_valid,
            status_rank,
            tech_valid,
            fid_score,
            id_score,
            hallu_rank,
            overall_score,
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
    lines.append("THUMBNAIL GENERATION CONTROLLER (PHASE 5)")
    lines.append("==================================================")
    lines.append(f"Target Video ID  : {result.video_id}")
    lines.append(f"Total Attempts   : {result.total_attempts}")
    lines.append(f"Selected Attempt : Attempt {result.selected_attempt}")
    lines.append(f"Final Decision   : {result.final_status}")
    lines.append(f"Final QA Score   : {result.final_score:.0f}/100 ({result.final_qa_status})")
    lines.append(f"Final Thumbnail  : {result.final_image_path}")
    lines.append(f"Decision Reason  : {result.summary_reason}")
    lines.append("--------------------------------------------------")
    lines.append("ATTEMPT BREAKDOWN:")
    for att in result.attempts:
        mark = " ★ SELECTED" if att.attempt_number == result.selected_attempt else ""
        lines.append(f"  Attempt {att.attempt_number}: {att.qa_status} ({att.qa_score:.0f}/100) → Action: {att.action_taken}{mark}")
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
    browser_profile_dir: Path = DEFAULT_BROWSER_PROFILE_DIR,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    max_attempts: int = DEFAULT_MAX_GENERATION_ATTEMPTS,
    force_refresh: bool = False,
    dry_run: bool = False,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    max_retries: int = GEMINI_MAX_RETRIES,
) -> ControllerExecutionResult:
    """
    Execute the intelligent QA-driven thumbnail generation loop for a video.
    """
    clean_vid = video_id.strip()
    logger.info("Starting QA-Driven Generation Controller for video_id={vid} (max_attempts={max_att})", vid=clean_vid, max_att=max_attempts)

    # 1. Resolve primary paths
    src_thumb_path = Path(source_thumbnail_path or (DEFAULT_THUMBNAIL_DIR / f"{clean_vid}.jpg"))
    base_pkg_path = Path(prompt_package_path or (DEFAULT_PROMPT_PACKAGE_DIR / f"{clean_vid}.json"))
    final_output_image_path = generated_dir / f"{clean_vid}.png"

    # Attempt storage directories
    vid_attempts_img_dir = generated_dir / clean_vid
    vid_attempts_qa_dir = qa_dir / clean_vid
    vid_attempts_img_dir.mkdir(parents=True, exist_ok=True)
    vid_attempts_qa_dir.mkdir(parents=True, exist_ok=True)

    # Load base prompt package
    if not base_pkg_path.exists():
        raise FileNotFoundError(f"Prompt package not found at: {base_pkg_path}")
    base_pkg = GeminiPromptPackage.model_validate_json(base_pkg_path.read_text(encoding="utf-8"))

    # Check cache / idempotency
    if not force_refresh and final_output_image_path.exists():
        is_valid, _ = validate_downloaded_image(final_output_image_path)
        if is_valid:
            logger.info("Found valid existing thumbnail for {vid}. Evaluating cached QA...", vid=clean_vid)
            cached_qa = run_thumbnail_qa(
                video_id=clean_vid,
                generated_thumbnail_path=final_output_image_path,
                source_thumbnail_path=src_thumb_path,
                prompt_package_path=base_pkg_path,
                manifest_path=assets_dir / clean_vid / "manifest.json",
                qa_dir=qa_dir,
                generate_visualization=True,
            )
            failures = classify_qa_failures(cached_qa, blueprint=base_pkg.blueprint, manifest=asset_manifest)
            action, reason = decide_controller_action(1, max_attempts, cached_qa, failures)

            if action in ("ACCEPT", "ACCEPT_REVIEW"):
                rec = GenerationAttemptRecord(
                    attempt_number=1,
                    prompt_package_path=str(base_pkg_path),
                    output_image_path=str(final_output_image_path),
                    qa_report_path=str(vid_attempts_qa_dir / "qa_report.json"),
                    qa_visualization_path=cached_qa.visualization_path,
                    qa_status=cached_qa.overall_status,
                    qa_score=cached_qa.scores.overall_score,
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
                    final_image_path=str(final_output_image_path),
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
            final_image_path=str(final_output_image_path),
            attempts=[rec],
            summary_reason="Dry run completed without live execution",
            completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )

    # 3. Generation & QA Loop
    attempts_records: List[GenerationAttemptRecord] = []
    qa_reports_map: Dict[int, QAReport] = {}
    current_pkg = base_pkg
    current_pkg_path = base_pkg_path
    active_prompt_correction: Optional[str] = None

    for attempt_idx in range(1, max_attempts + 1):
        attempt_img_path = vid_attempts_img_dir / f"attempt_{attempt_idx:03d}.png"
        attempt_qa_subdir = vid_attempts_qa_dir / f"attempt_{attempt_idx:03d}"
        attempt_qa_subdir.mkdir(parents=True, exist_ok=True)

        logger.info("--- Attempt {att}/{max_att} for video {vid} ---", att=attempt_idx, max_att=max_attempts, vid=clean_vid)

        # Step 3.1: Execute Gemini Web Generation
        success, gen_path, gen_msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=src_thumb_path,
            prompt_package_path=current_pkg_path,
            output_image_path=attempt_img_path,
            asset_manifest=asset_manifest,
            assets_dir=assets_dir,
            browser_profile_dir=browser_profile_dir,
            debug_dir=debug_dir,
            headless=headless,
            minimize_window=minimize_window,
            max_retries=max_retries,
        )

        if not success or not gen_path or not attempt_img_path.exists():
            logger.error("Generation failed on attempt {att}: {msg}", att=attempt_idx, msg=gen_msg)
            # Create a technical failure record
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

        # Step 3.2: Run Phase 4 QA on Attempt Output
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

        # Archive attempt QA report & visualization into attempt folder
        try:
            shutil.copy2(vid_attempts_qa_dir / "qa_report.json", attempt_qa_subdir / "qa_report.json")
            if (vid_attempts_qa_dir / "qa_visualization.png").exists():
                shutil.copy2(vid_attempts_qa_dir / "qa_visualization.png", attempt_qa_subdir / "qa_visualization.png")
        except Exception:
            pass

        # Step 3.3: Classify Failures & Determine Controller Decision
        failure_items = classify_qa_failures(qa_report, blueprint=base_pkg.blueprint, manifest=asset_manifest)
        action, decision_reason = decide_controller_action(attempt_idx, max_attempts, qa_report, failure_items)

        rec = GenerationAttemptRecord(
            attempt_number=attempt_idx,
            prompt_package_path=str(current_pkg_path),
            output_image_path=str(attempt_img_path),
            qa_report_path=str(attempt_qa_subdir / "qa_report.json"),
            qa_visualization_path=str(attempt_qa_subdir / "qa_visualization.png"),
            qa_status=qa_report.overall_status,
            qa_score=qa_report.scores.overall_score,
            failure_categories=[f[0] for f in failure_items],
            action_taken=action,
            decision_reason=decision_reason,
            prompt_correction=active_prompt_correction,
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        attempts_records.append(rec)

        logger.info(
            "Attempt {att} QA: Status={stat}, Score={score:.0f}/100 -> Decision={act} ({reason})",
            att=attempt_idx,
            stat=qa_report.overall_status,
            score=qa_report.scores.overall_score,
            act=action,
            reason=decision_reason,
        )

        # Step 3.4: Stopping Condition Evaluation
        if action in ("ACCEPT", "ACCEPT_REVIEW"):
            logger.info("Accepted output on attempt {att}", att=attempt_idx)
            break

        if action == "REGENERATE" and attempt_idx < max_attempts:
            # Build failure-specific prompt correction for next attempt
            adapted_pkg_path = vid_attempts_qa_dir / f"prompt_package_attempt_{attempt_idx + 1:03d}.json"
            current_pkg, active_prompt_correction = build_adapted_prompt_package(
                base_package=base_pkg,
                failure_items=failure_items,
                attempt_number=attempt_idx,
                out_pkg_path=adapted_pkg_path,
            )
            current_pkg_path = adapted_pkg_path
            logger.info("Prepared prompt adaptation for attempt {next_att}", next_att=attempt_idx + 1)
        else:
            break

    # 4. Best-Candidate Selection
    selected_att_num, selected_rec = rank_and_select_best_candidate(attempts_records, qa_reports_map)
    selected_img_path = Path(selected_rec.output_image_path)

    # Copy selected candidate to primary output paths
    if selected_img_path.exists():
        shutil.copy2(selected_img_path, final_output_image_path)
        logger.info("Copied best candidate (Attempt {att}) to {dest}", att=selected_att_num, dest=final_output_image_path)

    # Copy selected attempt QA report to top-level qa_report.json
    selected_qa_dir = vid_attempts_qa_dir / f"attempt_{selected_att_num:03d}"
    if (selected_qa_dir / "qa_report.json").exists():
        shutil.copy2(selected_qa_dir / "qa_report.json", vid_attempts_qa_dir / "qa_report.json")
    if (selected_qa_dir / "qa_visualization.png").exists():
        shutil.copy2(selected_qa_dir / "qa_visualization.png", vid_attempts_qa_dir / "qa_visualization.png")

    final_exec_status: Literal["ACCEPT", "ACCEPT_REVIEW", "FAIL"] = (
        "ACCEPT" if selected_rec.qa_status == "PASS" else ("ACCEPT_REVIEW" if selected_rec.action_taken == "ACCEPT_REVIEW" or selected_rec.qa_status == "REVIEW" else "FAIL")
    )

    result = ControllerExecutionResult(
        schema_version="1.0",
        video_id=clean_vid,
        final_status=final_exec_status,
        selected_attempt=selected_att_num,
        total_attempts=len(attempts_records),
        final_score=selected_rec.qa_score,
        final_qa_status=selected_rec.qa_status,
        final_image_path=str(final_output_image_path),
        attempts=attempts_records,
        summary_reason=selected_rec.decision_reason,
        completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    # Save controller summary JSON
    summary_path = vid_attempts_qa_dir / "controller_summary.json"
    summary_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    logger.info("Persisted controller summary to {p}", p=summary_path)

    return result
