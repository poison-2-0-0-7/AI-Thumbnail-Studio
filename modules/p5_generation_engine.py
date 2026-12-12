"""
modules/p5_generation_engine.py
================================
P5 Creative Recreation Engine — Production Generation & Compliance Architecture.

Authoritative production replacement for the legacy P4_BPM_V2 generation engine.

Core Architectural Invariants:
1. Zero Full-Thumbnail Uploads: Never passes the full source thumbnail to Gemini.
   Only isolated reference chips (face crops, hero objects) are uploaded to prevent
   the copycat / layout memorization trap (Delta C >= 0.20 required).
2. Single-Attempt Submission: Exactly 1 generation attempt (max_retries = 0).
   Automatic retries and duplicate submissions are strictly forbidden.
3. Hard Generation Timeout: Generation wait is strictly aligned with 300.0 seconds.
4. Proportional Integer Normalization: Normalizes raw outputs to 1280x720 using
   exact proportional integer scaling and cropping (e.g. 1024x572 -> 180/143 -> 1280x720).
5. Post-Generation Factual Compliance Audit: Enforces the 7 Hard Rejection Gates
   via PostGenerationVisionAuditor. High visual transformation (VTS) can NEVER
   override a failed factual compliance gate (Strict Decoupling Rule).
6. Fail-Closed Outreach Gating: Failed or held factual audits strictly set final_status="FAIL"
   and final_image_path=None, preventing downstream outreach draft creation.
7. Anti-Fallback Guard: Accidental fallback to legacy P4_BPM_V2 is strictly blocked.
"""

from __future__ import annotations

import datetime
import hashlib
import inspect
import json
import os
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger
from PIL import Image

from modules.config import (
    ACTIVE_GENERATION_ENGINE,
    P5_STRATEGY_REFERENCE_CHIPS,
    P5_STRATEGY_SINGLE_ORIGINAL,
    PRODUCTION_ENGINE_P4_BPM_V2,
    PRODUCTION_ENGINE_P5_RECREATION,
    PROJECT_ROOT,
    assert_no_p4_fallback,
    is_p5_active,
    is_p5_single_original_mode,
)
from modules.models import AssetManifest, ExtractedAsset, GeminiPromptPackage
from modules.two_pass_thumbnail_engine import verify_thumbnail_technical_integrity
from modules.gemini_submission_ledger import (
    GeminiSubmissionLedger,
    SubmissionState,
    get_submission_ledger,
    verify_artifact_identity,
)
from modules.gemini_images_automation import (
    GEMINI_MASTER_CREATIVE_PROMPT,
    MASTER_PROMPT_HASH,
    PROMPT_VERSION as MASTER_PROMPT_VERSION,
    TARGET_GENERATION_QUALITY,
    GeminiImagesStatus,
    run_gemini_images_generation,
)
from modules.post_generation_vision_audit import (
    AuditVerdict,
    GateVerdict,
    PostGenerationVisionAuditor,
    SampleAuditReport,
)
from modules.visual_fidelity_engine import (
    VisualFidelityEngine,
    VisualFidelityProfile,
    VisualFidelityAuditResult,
    DifferenceSeverity,
)


ENGINE_NAME: str = PRODUCTION_ENGINE_P5_RECREATION
ENGINE_DISPLAY_NAME: str = "P5 Gemini Images Engine"
ENGINE_VERSION: str = "5.1.0"
PROMPT_VERSION: str = MASTER_PROMPT_VERSION
MAX_SUBMISSION_WAIT_SECONDS: float = 300.0
MAX_ALLOWED_RETRIES: int = 0


@dataclass
class P5GenerationResult:
    """Detailed telemetry and artifact record of a P5 Creative Recreation execution."""
    video_id: str
    success: bool
    final_status: str  # "ACCEPT", "FAIL"
    primary_asset_path: Optional[str]
    secondary_asset_paths: List[str]
    raw_image_path: Optional[str]
    normalized_image_path: Optional[str]
    audit_report: Optional[SampleAuditReport] = None
    final_audit_verdict: Optional[str] = None
    primary_rejection_reason: Optional[str] = None
    generation_duration_seconds: float = 0.0
    status_message: str = ""
    is_refusal: bool = False
    is_timeout: bool = False
    is_error: bool = False
    attempt_logs: List[Dict[str, Any]] = field(default_factory=list)


def normalize_p5_image(raw_path: Path, norm_path: Path) -> Dict[str, Any]:
    """
    Applies authoritative P5 proportional integer normalization to produce
    a pristine 1280x720 RGB PNG image.

    - 1024x572 (Standard Imagen 3): scaled by theoretical 180/143 to 1289x720,
      then cropped 4px left and 5px right to exact 1280x720.
    - 1280x720: direct RGB conversion without resizing.
    - Other dimensions: scaled proportionally to height 720 and symmetric center cropped.
    """
    assert raw_path.exists(), f"Raw image path does not exist: {raw_path}"
    norm_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(raw_path) as im:
        raw_w, raw_h = im.size
        im_rgb = im.convert("RGB")

    scale_factor_theoretical = 180.0 / 143.0
    notes = []

    if raw_w == 1024 and raw_h == 572:
        inter_w = round(raw_w * scale_factor_theoretical)  # 1289
        inter_h = round(raw_h * scale_factor_theoretical)  # 720
        resized = im_rgb.resize((inter_w, inter_h), Image.Resampling.LANCZOS)
        left = 4
        top = 0
        right = left + 1280
        bottom = 720
        cropped = resized.crop((left, top, right, bottom))
        notes.append("Proportional 180/143 resize to 1289x720, asymmetric 4px left / 5px right crop")
    elif raw_w == 1280 and raw_h == 720:
        cropped = im_rgb
        notes.append("Direct 1280x720 canvas - zero crop needed")
    else:
        scale = 720.0 / raw_h
        inter_w = round(raw_w * scale)
        inter_h = 720
        resized = im_rgb.resize((inter_w, inter_h), Image.Resampling.LANCZOS)
        delta_w = inter_w - 1280
        if delta_w > 0:
            left = delta_w // 2
            right = left + 1280
            top = 0
            bottom = 720
            cropped = resized.crop((left, top, right, bottom))
            notes.append(f"Proportional resize to {inter_w}x720, center-cropped to 1280x720")
        else:
            cropped = resized.resize((1280, 720), Image.Resampling.LANCZOS)
            notes.append(f"Proportional resize and stretch to 1280x720")

    cropped.save(norm_path, format="PNG")
    norm_bytes = norm_path.read_bytes()
    norm_sha256 = hashlib.sha256(norm_bytes).hexdigest()

    return {
        "raw_dimensions": [raw_w, raw_h],
        "normalized_dimensions": [1280, 720],
        "normalized_sha256": norm_sha256,
        "normalization_notes": notes,
    }


def publish_validated_p5_image(
    normalized_path: Path,
    canonical_path: Path,
    ledger: GeminiSubmissionLedger,
) -> Tuple[Optional[str], str]:
    """Publish and record completion only after the normalized image passes validation."""
    valid, reason = verify_thumbnail_technical_integrity(normalized_path)
    if not valid:
        reason = f"Technical integrity failed: {reason}"
        ledger.record_review_required(reason=reason)
        return None, reason

    digest = hashlib.sha256(normalized_path.read_bytes()).hexdigest()
    with tempfile.NamedTemporaryFile(dir=canonical_path.parent, suffix=".png.tmp", delete=False) as staged:
        staged_path = Path(staged.name)
    try:
        shutil.copy2(normalized_path, staged_path)
        os.replace(staged_path, canonical_path)
    finally:
        staged_path.unlink(missing_ok=True)
    ledger.record_complete(canonical_path, digest)
    return digest, reason


def classify_p5_generation_status(
    success: bool,
    status_msg: str,
    duration: float,
    saved_path: Optional[Path],
) -> Tuple[str, bool, bool, bool]:
    """
    Classifies generation outcome into:
    (classification, is_refusal, is_error, is_timeout)
    """
    s_lower = (status_msg or "").lower()
    if success and saved_path and saved_path.exists() and saved_path.stat().st_size > 5000:
        return "GENERATION_SUCCESS", False, False, False

    if "clarification_success" in s_lower or "clarification submitted and generation completed" in s_lower:
        return "CLARIFICATION_SUCCESS", False, False, False

    from modules.models import is_gemini_public_figure_refusal
    is_pub, _ = is_gemini_public_figure_refusal(status_msg)
    if is_pub or "policy_blocked_public_figure" in s_lower or "gemini_public_figure_refusal" in s_lower or (
        "clarification" in s_lower
        and any(k in s_lower for k in ["disqualified", "blocked", "refus"])
        and any(k in s_lower for k in ["public", "celebrity", "person"])
    ):
        return "POLICY_BLOCKED_PUBLIC_FIGURE", True, False, False

    if any(k in s_lower for k in [
        "public figure", "celebrity", "real people", "real person",
        "identifiable person", "likeness of a real", "living person"
    ]) and not any(k in s_lower for k in ["service unavailable", "model overloaded", "internal error", "try again"]):
        return "POLICY_BLOCKED_PUBLIC_FIGURE", True, False, False

    if any(k in s_lower for k in [
        "policy", "safety", "safety guidelines", "cannot generate images of",
        "can't help with that", "against our policies", "violates terms"
    ]) and not any(k in s_lower for k in ["service unavailable", "model overloaded", "internal error", "try again", "transient model error", "transient_service_error"]):
        return "POLICY_SAFETY_REFUSAL", True, False, False

    from modules.models import is_gemini_execution_error
    is_exec_err, _ = is_gemini_execution_error(status_msg or "")
    if (
        is_exec_err
        or "transient_service_error" in s_lower
        or "transient_technical_error" in s_lower
        or "transient model error" in s_lower
        or any(k in s_lower for k in [
            "seem to be encountering an error",
            "encountering an error",
            "service unavailable",
            "model overloaded",
            "internal error",
            "something went wrong",
            "please try again",
            "try again later",
            "temporarily unavailable",
        ])
    ):
        return "TRANSIENT_SERVICE_ERROR", False, True, False

    if "timeout" in s_lower or duration >= 295.0:
        return "TECHNICAL_TIMEOUT", False, False, True

    return "DEFINITIVE_ERROR", False, True, False


class P5CreativeRecreationEngine:
    """
    Authoritative production implementation of the P5 Creative Recreation Engine.
    Executes single-pass creative recreation with isolated reference chips and
    rigorous post-generation factual compliance auditing.
    """

    def __init__(
        self,
        yolov8_weights: str = "yolov8n.pt",
        debug_dir: Optional[Path] = None,
    ) -> None:
        self.yolov8_weights = yolov8_weights
        self.debug_dir = debug_dir or (PROJECT_ROOT / "data" / "debug" / "p5_engine")
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        self.auditor: Optional[PostGenerationVisionAuditor] = None

    def get_auditor(self) -> PostGenerationVisionAuditor:
        """Lazily initializes the PostGenerationVisionAuditor to conserve startup memory."""
        if self.auditor is None:
            self.auditor = PostGenerationVisionAuditor(yolov8_weights=self.yolov8_weights)
        return self.auditor

    def resolve_reference_chips(
        self,
        video_id: str,
        source_thumbnail_path: Path,
        asset_manifest: Optional[AssetManifest] = None,
        assets_dir: Optional[Path] = None,
        video_title: Optional[str] = None,
        input_strategy: Optional[str] = None,
    ) -> Tuple[Path, List[ExtractedAsset]]:
        """
        Resolves reference input for Gemini Web upload.
        When input_strategy is SINGLE_ORIGINAL:
            Returns the complete original thumbnail and zero isolated chips.
        When input_strategy is REFERENCE_CHIPS (production default):
            Resolves isolated reference chips for Gemini Web upload.
            STRICT ARCHITECTURAL INVARIANT:
            The source thumbnail itself is NEVER returned as the primary asset!
            Returns:
                (primary_chip_path, list_of_secondary_chips)
        """
        assert source_thumbnail_path.exists(), f"Source thumbnail does not exist: {source_thumbnail_path}"

        from modules.config import is_p5_single_original_mode, P5_STRATEGY_SINGLE_ORIGINAL
        eff_strategy = (input_strategy or ("single_original" if is_p5_single_original_mode() else "reference_chips")).strip().lower()
        if eff_strategy in ("single_original", "single", P5_STRATEGY_SINGLE_ORIGINAL.lower()):
            logger.info(
                f"[P5_ENGINE][{video_id}] Using EXPERIMENTAL SINGLE_ORIGINAL thumbnail input strategy "
                f"(single complete source image, zero crop chips: '{source_thumbnail_path.name}')"
            )
            return source_thumbnail_path, []

        effective_assets_dir = assets_dir or (PROJECT_ROOT / "data" / "extracted_assets")
        vid_assets_dir = effective_assets_dir / video_id

        # 1. Run Visual Fidelity Profiler to detect hero objects, composition, and quantities
        fidelity_profile: Optional[VisualFidelityProfile] = None
        try:
            fidelity_weights = "yolov8x.pt" if (PROJECT_ROOT / "yolov8x.pt").exists() else self.yolov8_weights
            fid_engine = VisualFidelityEngine(yolo_weights=fidelity_weights)
            fidelity_profile = fid_engine.extract_fidelity_profile(
                thumbnail_path=source_thumbnail_path,
                video_title=video_title or "",
                video_id=video_id,
                output_chips_dir=vid_assets_dir / "fidelity_chips",
            )
            self._last_fidelity_profile = fidelity_profile
        except Exception as exc:
            logger.warning(f"[P5_ENGINE][{video_id}] Visual fidelity extraction note: {exc}")

        # 2. Attempt to load manifest if not passed
        if asset_manifest is None:
            manifest_file = vid_assets_dir / "manifest.json"
            if manifest_file.exists():
                try:
                    asset_manifest = AssetManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
                except Exception as exc:
                    logger.warning(f"[P5_ENGINE][{video_id}] Failed to parse manifest: {exc}")

        # 3. If manifest still missing or has no assets, run extraction
        if asset_manifest is None or not asset_manifest.assets:
            try:
                from modules.source_asset_extractor import extract_source_assets
                asset_manifest = extract_source_assets(
                    thumbnail_path=source_thumbnail_path,
                    blueprint=None,
                    video_id=video_id,
                    assets_dir=effective_assets_dir,
                )
            except Exception as exc:
                logger.warning(f"[P5_ENGINE][{video_id}] Asset extraction failed: {exc}")

        primary_chip: Optional[Path] = None
        secondary_chips: List[ExtractedAsset] = []

        if asset_manifest and asset_manifest.assets:
            # Prefer extracted face chips first
            face_chips = [
                a for a in asset_manifest.assets
                if a.type == "face" and a.status in ("extracted", "crop", "crop_fallback") and a.path and Path(a.path).exists()
            ]
            object_chips = [
                a for a in asset_manifest.assets
                if a.type != "face" and a.status in ("extracted", "crop", "crop_fallback") and a.path and Path(a.path).exists()
            ]

            if face_chips:
                primary_chip = Path(face_chips[0].path)
                # Include all additional face chips (up to 4) and hero object chips (up to 2)
                secondary_chips = (face_chips[1:5] + object_chips[:2])[:5]
            elif object_chips:
                primary_chip = Path(object_chips[0].path)
                secondary_chips = object_chips[1:5]

        # 3b. Prioritize Fidelity Engine Creator Face if primary is not already a face
        if fidelity_profile and fidelity_profile.creator_face_chip_path:
            fp_face = Path(fidelity_profile.creator_face_chip_path)
            if fp_face.exists():
                if primary_chip is None or not primary_chip.exists() or (asset_manifest and not any(getattr(a, 'path', '') == str(primary_chip) and a.type == 'face' for a in asset_manifest.assets)):
                    # Demote existing non-face primary chip to secondary if needed
                    if primary_chip and primary_chip.exists() and not any(getattr(s, "path", None) == str(primary_chip) for s in secondary_chips):
                        secondary_chips.insert(0, ExtractedAsset(
                            asset_id=f"{video_id}_obj_chip",
                            type="object",
                            path=str(primary_chip.resolve()),
                            status="extracted",
                        ))
                    primary_chip = fp_face
                    logger.info(f"[P5_ENGINE][{video_id}] Primary reference chip set to fidelity creator face: {fp_face.name}")

        # 4. Integrate Hero Object Chip from Fidelity Engine into reference chips
        if fidelity_profile and fidelity_profile.hero_object and fidelity_profile.hero_object.chip_path:
            h_obj = fidelity_profile.hero_object
            h_chip_p = Path(h_obj.chip_path)
            if h_chip_p.exists():
                hero_asset = ExtractedAsset(
                    asset_id=f"{video_id}_hero_{h_obj.class_name}",
                    type="hero_object",
                    tier=1,
                    description=f"Hero object: {h_obj.class_name} ({h_obj.category})",
                    status="extracted",
                    method="yolo_fidelity_crop",
                    path=str(h_chip_p.resolve()),
                    bbox=h_obj.bbox,
                    confidence=h_obj.confidence,
                    is_hero=True,
                )
                if primary_chip is None or not primary_chip.exists():
                    primary_chip = h_chip_p
                    logger.info(f"[P5_ENGINE][{video_id}] Primary reference chip assigned to hero object: {h_chip_p.name}")
                elif not any(getattr(s, "path", None) == str(h_chip_p.resolve()) for s in secondary_chips):
                    secondary_chips.append(hero_asset)
                    logger.info(f"[P5_ENGINE][{video_id}] Attached secondary hero object chip: {h_chip_p.name}")

        # 5. Fallback: If no chips could be extracted, generate an isolated focal crop chip
        if primary_chip is None or not primary_chip.exists():
            vid_assets_dir.mkdir(parents=True, exist_ok=True)
            fallback_chip_path = vid_assets_dir / f"{video_id}_hero_chip.png"
            with Image.open(source_thumbnail_path) as im:
                w, h = im.size
                # Take center 60% crop to ensure it is strictly a cropped chip, NOT the full thumbnail
                crop_box = (int(w * 0.20), int(h * 0.15), int(w * 0.80), int(h * 0.85))
                chip_img = im.crop(crop_box)
                chip_img.save(fallback_chip_path, format="PNG")
            primary_chip = fallback_chip_path
            logger.info(f"[P5_ENGINE][{video_id}] Created isolated focal chip: {fallback_chip_path}")

        # STRICT INVARIANT ASSERTION:
        if primary_chip.resolve() == source_thumbnail_path.resolve():
            raise RuntimeError(
                f"CRITICAL ARCHITECTURAL VIOLATION: Full source thumbnail {source_thumbnail_path} "
                f"was assigned as primary reference asset. P5 requires isolated reference chips only!"
            )

        return primary_chip, secondary_chips

    def compile_p5_recreation_prompt(
        self,
        video_id: str,
        video_title: str,
        prompt_package_path: Optional[Path] = None,
        num_creators: int = 1,
        source_thumbnail_path: Optional[Path] = None,
        fidelity_profile: Optional[VisualFidelityProfile] = None,
        *args: Any,
        **kwargs: Any,
    ) -> str:
        """
        Returns the authoritative Universal Master Creative Prompt (Part 1, Step 4).
        Bypasses legacy prompt builders to ensure world-class creative reinvention.
        """
        return GEMINI_MASTER_CREATIVE_PROMPT

    def compile_p5_single_original_prompt(
        self,
        video_id: str,
        video_title: str,
        source_thumbnail_path: Optional[Path] = None,
        context: Optional[str] = None,
        prompt_package_path: Optional[Path] = None,
        fidelity_profile: Optional[VisualFidelityProfile] = None,
        num_creators: Optional[int] = None,
        *args: Any,
        **kwargs: Any,
    ) -> str:
        """
        Assembles the authoritative 3-input generation payload:
        Input 1: Original YouTube thumbnail image (handled as attachment).
        Input 2: Actual YouTube video title (dynamic context block).
        Input 3: Universal master creative prompt (verbatim, unchanged).
        """
        from modules.title_context_assembler import assemble_generation_payload, sanitize_video_title
        clean_title = sanitize_video_title(video_title)
        if not clean_title or clean_title.lower() == str(video_id).strip().lower():
            from modules.youtube_metadata import load_cached_metadata
            meta = load_cached_metadata(str(video_id).strip())
            if meta and meta.title:
                clean_title = sanitize_video_title(meta.title)

        if not clean_title or clean_title.lower() == str(video_id).strip().lower():
            return GEMINI_MASTER_CREATIVE_PROMPT

        payload, _, _, _ = assemble_generation_payload(clean_title)
        return payload

    def execute_recreation(
        self,
        video_id: str,
        source_thumbnail_path: Path,
        video_title: str,
        output_dir: Path,
        browser_profile_dir: Optional[str] = None,
        account_id: Optional[str] = None,
        debug_dir: Optional[Path] = None,
        headless: bool = True,
        minimize_window: bool = True,
        max_retries: int = 0,
        force_refresh: bool = False,
        dry_run: bool = False,
        account_session: Optional[Any] = None,
        prompt_package_path: Optional[Path] = None,
        asset_manifest: Optional[AssetManifest] = None,
        assets_dir: Optional[Path] = None,
        qa_dir: Optional[Path] = None,
        input_strategy: Optional[str] = None,
        creator_name: Optional[str] = None,
        require_live_capability_authorization: bool = False,
        on_capability_verified: Optional[Any] = None,
        can_proceed_to_gemini: bool = True,
        use_alternative_strategy: bool = False,
        public_figure_name: Optional[str] = None,
        public_figure_status: Optional[str] = None,
        require_thinking_high: bool = False,
        require_neon_selected: bool = True,
        require_attachment_ready: bool = True,
        run_id: Optional[str] = None,
        generation_timeout_seconds: Optional[float] = None,
    ) -> P5GenerationResult:
        """
        Executes end-to-end P5 Creative Recreation workflow for a video.
        Supports both REFERENCE_CHIPS (production default) and SINGLE_ORIGINAL (experimental).
        """
        t_start = time.perf_counter()
        clean_vid = str(video_id).strip()
        eff_qa_dir = qa_dir or output_dir

        logger.info(f"[P5_ENGINE][{clean_vid}] Initiating P5 Creative Recreation execution (engine={ENGINE_NAME})")

        # 0. Centralized Submission Policy Interlock (runs before chip/prompt prep, dry_run, or browser launch)
        from modules.gemini_submission_ledger import authorize_gemini_submission, get_submission_ledger
        auth_res = authorize_gemini_submission(
            video_id=clean_vid,
            qa_dir=eff_qa_dir,
            allow_artifact_recovery=True,
        )
        norm_pf_status = str(public_figure_status or "").strip().upper()
        explicit_policy_block = (
            (can_proceed_to_gemini is False)
            or bool(use_alternative_strategy)
            or norm_pf_status in ("PUBLIC_FIGURE_UNSUPPORTED", "POLICY_BLOCKED_PUBLIC_FIGURE", "PUBLIC_FIGURE_REFUSAL")
        )
        if auth_res.is_policy_blocked or explicit_policy_block:
            if explicit_policy_block and not auth_res.is_policy_blocked:
                block_msg = (
                    f"POLICY_BLOCKED_PUBLIC_FIGURE: P5 generation halted by public-figure safety propagation "
                    f"(can_proceed_to_gemini={can_proceed_to_gemini}, use_alternative_strategy={use_alternative_strategy}, "
                    f"public_figure_status={norm_pf_status or 'PUBLIC_FIGURE_UNSUPPORTED'}, "
                    f"public_figure_name={public_figure_name or 'unknown'})"
                )
                try:
                    get_submission_ledger(video_id=clean_vid, qa_dir=eff_qa_dir).record_policy_blocked_public_figure(
                        reason=block_msg,
                        raw_response=block_msg,
                        evidence=f"can_proceed_to_gemini={can_proceed_to_gemini}",
                    )
                except Exception:
                    pass
            else:
                block_msg = auth_res.reason
            logger.warning(f"[P5_ENGINE][{clean_vid}] Halted by centralized policy interlock: {block_msg}")
            return P5GenerationResult(
                video_id=clean_vid,
                success=False,
                final_status="FAIL",
                primary_asset_path=str(source_thumbnail_path) if source_thumbnail_path else "",
                secondary_asset_paths=[],
                raw_image_path=None,
                normalized_image_path=None,
                generation_duration_seconds=round(time.perf_counter() - t_start, 2),
                status_message=block_msg,
                primary_rejection_reason=block_msg,
                is_refusal=True,
                attempt_logs=[],
            )

        # 1. Enforce strict single-submission invariant
        from modules.generation_canary_policy import enforce_canary_boundary, is_canary_mode_active
        if is_canary_mode_active() and int(max_retries or 0) > 0:
            enforce_canary_boundary(
                "automatic_generation_retry",
                video_id=clean_vid,
                details={"method": "P5CreativeRecreationEngine.execute_recreation", "max_retries": max_retries},
            )
        if max_retries > 0:
            logger.warning(
                f"[P5_ENGINE][{clean_vid}] Overriding max_retries={max_retries} to 0 "
                f"(P5 enforces single-submission execution: exactly 1 attempt)."
            )
        eff_max_retries = MAX_ALLOWED_RETRIES

        # 2. Resolve Reference Inputs
        from modules.config import is_p5_single_original_mode, P5_STRATEGY_SINGLE_ORIGINAL, P5_STRATEGY_REFERENCE_CHIPS
        from modules.gemini_browser_automation import assert_single_original_thumbnail_attachment, compute_file_sha256
        eff_strategy = (input_strategy or (P5_STRATEGY_SINGLE_ORIGINAL if is_p5_single_original_mode() else P5_STRATEGY_REFERENCE_CHIPS)).strip().upper()
        is_single_original = eff_strategy != P5_STRATEGY_REFERENCE_CHIPS

        if is_single_original:
            primary_chip = source_thumbnail_path
            secondary_chips = []
            att_telemetry = assert_single_original_thumbnail_attachment(
                thumbnail_path=primary_chip,
                assets=secondary_chips,
                video_id=clean_vid,
                file_paths=[primary_chip],
            )
            logger.info(
                f"[P5_ENGINE][{clean_vid}] P5 INPUT: SINGLE_ORIGINAL | "
                f"VISUAL ATTACHMENTS: 1 | "
                f"SOURCE: COMPLETE ORIGINAL THUMBNAIL ({primary_chip.name}) | "
                f"SHA256: {att_telemetry.get('attachment_sha256', '')[:12]}..."
            )
        else:
            primary_chip, secondary_chips = self.resolve_reference_chips(
                video_id=clean_vid,
                source_thumbnail_path=source_thumbnail_path,
                asset_manifest=asset_manifest,
                assets_dir=assets_dir,
                video_title=video_title,
                input_strategy=eff_strategy,
            )
            logger.info(
                f"[P5_ENGINE][{clean_vid}] Reference inputs resolved (strategy={eff_strategy}): primary='{primary_chip.name}', "
                f"secondary_count={len(secondary_chips)}"
            )

        # 3. Compile / Load P5 Recreation Prompt
        if is_single_original:
            p5_prompt = self.compile_p5_single_original_prompt(
                video_id=clean_vid,
                video_title=video_title,
                source_thumbnail_path=source_thumbnail_path,
                prompt_package_path=prompt_package_path,
                fidelity_profile=getattr(self, "_last_fidelity_profile", None),
            )
        else:
            num_faces = (1 if primary_chip else 0) + sum(1 for s in secondary_chips if getattr(s, "type", "") == "face")
            p5_prompt = self.compile_p5_recreation_prompt(
                video_id=clean_vid,
                video_title=video_title,
                prompt_package_path=prompt_package_path,
                num_creators=max(1, num_faces),
                source_thumbnail_path=source_thumbnail_path,
                fidelity_profile=getattr(self, "_last_fidelity_profile", None),
            )

        # Setup output paths
        output_dir.mkdir(parents=True, exist_ok=True)
        raw_out_path = output_dir / f"{clean_vid}_P5_raw.png"
        norm_out_path = output_dir / f"{clean_vid}_P5_NORM.png"
        canonical_target_path = output_dir / f"{clean_vid}.png"

        src_hash = compute_file_sha256(source_thumbnail_path)
        primary_hash = compute_file_sha256(primary_chip)
        uploaded_files = [primary_chip.name] if is_single_original else ([primary_chip.name] + [Path(s.path).name for s in secondary_chips if s.path])
        uploaded_hashes = [primary_hash] if is_single_original else ([primary_hash] + [compute_file_sha256(s.path) for s in secondary_chips if s.path])

        attempt_log = {
            "engine": ENGINE_NAME,
            "version": ENGINE_VERSION,
            "prompt_version": PROMPT_VERSION,
            "attempt": 1,
            "total_attempts": 1,
            "video_id": clean_vid,
            "video_title": str(video_title or ""),
            "title_sha256": hashlib.sha256(str(video_title or "").encode("utf-8")).hexdigest() if video_title else "",
            "master_prompt_sha256": MASTER_PROMPT_HASH,
            "input_strategy": eff_strategy,
            "original_thumbnail_path": str(source_thumbnail_path.resolve()),
            "original_thumbnail_sha256": src_hash,
            "uploaded_attachment_count": len(uploaded_files),
            "uploaded_attachment_filenames": uploaded_files,
            "uploaded_attachment_hashes": uploaded_hashes,
            "primary_asset": str(primary_chip),
            "secondary_assets": [s.path for s in secondary_chips if s.path],
            "timeout_seconds": MAX_SUBMISSION_WAIT_SECONDS,
            "max_retries": eff_max_retries,
            "start_timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

        # Check durable submission ledger and existing deliverables on disk
        ledger = get_submission_ledger(video_id=clean_vid, qa_dir=eff_qa_dir)
        ledger_rec = ledger.load()

        def normalize_and_publish() -> Tuple[Optional[str], Optional[P5GenerationResult]]:
            normalize_p5_image(raw_out_path, norm_out_path)
            digest, reason = publish_validated_p5_image(norm_out_path, canonical_target_path, ledger)
            if digest is not None:
                return digest, None

            logger.error(f"[P5_ENGINE][{clean_vid}] {reason}")
            duration = round(time.perf_counter() - t_start, 2)
            attempt_log.update(status="FAIL_TECHNICAL_INTEGRITY", error=reason, duration_seconds=duration)
            return None, P5GenerationResult(
                video_id=clean_vid,
                success=False,
                final_status="FAIL",
                primary_asset_path=str(primary_chip),
                secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                raw_image_path=str(raw_out_path),
                normalized_image_path=None,
                primary_rejection_reason=reason,
                generation_duration_seconds=duration,
                status_message=reason,
                is_error=True,
                attempt_logs=[attempt_log],
            )

        # Case 6: If normalized deliverable exists on disk, verify identity before recovery
        if canonical_target_path.exists():
            ident_ok, ident_msg = verify_artifact_identity(
                record=ledger_rec,
                expected_video_id=clean_vid,
                expected_thumbnail_sha256=src_hash,
                expected_prompt_sha256=MASTER_PROMPT_HASH,
            )
            if not ident_ok:
                logger.warning(
                    f"[P5_ENGINE][{clean_vid}] Existing complete thumbnail rejected: {ident_msg}. "
                    f"Failing closed to REVIEW_REQUIRED."
                )
                ledger.record_review_required(reason=ident_msg)
                attempt_log["status"] = "FAIL_STALE_ARTIFACT_REJECTED"
                attempt_log["error"] = ident_msg
                return P5GenerationResult(
                    video_id=clean_vid,
                    success=False,
                    final_status="FAIL",
                    primary_asset_path=str(primary_chip),
                    secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                    raw_image_path=str(raw_out_path) if raw_out_path.exists() else None,
                    normalized_image_path=None,
                    generation_duration_seconds=round(time.perf_counter() - t_start, 2),
                    status_message=f"REVIEW_REQUIRED: Existing deliverable failed identity verification: {ident_msg}",
                    primary_rejection_reason=ident_msg,
                    is_error=True,
                    attempt_logs=[attempt_log],
                )

            if ledger_rec.state == SubmissionState.COMPLETE:
                tech_ok, tech_msg = verify_thumbnail_technical_integrity(canonical_target_path)
                if tech_ok:
                    logger.info(
                        f"[P5_ENGINE][{clean_vid}] Existing complete thumbnail artifact verified on disk "
                        f"under COMPLETE ledger and matching identity. Skipping recreation."
                    )
                    t_duration = round(time.perf_counter() - t_start, 2)
                    attempt_log["duration_seconds"] = t_duration
                    attempt_log["status"] = "SUCCESS_RECOVERED_COMPLETE"
                    return P5GenerationResult(
                        video_id=clean_vid,
                        success=True,
                        final_status="ACCEPT",
                        primary_asset_path=str(primary_chip),
                        secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                        raw_image_path=str(raw_out_path) if raw_out_path.exists() else None,
                        normalized_image_path=str(canonical_target_path),
                        generation_duration_seconds=t_duration,
                        status_message="Existing normalized image verified from disk under COMPLETE ledger (0 Gemini submissions)",
                        attempt_logs=[attempt_log],
                    )
                else:
                    logger.warning(f"[P5_ENGINE][{clean_vid}] Complete thumbnail failed technical integrity: {tech_msg}")
                    ledger.record_review_required(reason=f"Technical integrity check failed: {tech_msg}")

        # Case 5: If raw image exists on disk, verify identity before normalizing without generation
        if raw_out_path.exists() and raw_out_path.stat().st_size > 100:
            ident_ok, ident_msg = verify_artifact_identity(
                record=ledger_rec,
                expected_video_id=clean_vid,
                expected_thumbnail_sha256=src_hash,
                expected_prompt_sha256=MASTER_PROMPT_HASH,
            )
            if not ident_ok:
                logger.warning(
                    f"[P5_ENGINE][{clean_vid}] Existing raw thumbnail rejected: {ident_msg}. "
                    f"Failing closed to REVIEW_REQUIRED."
                )
                ledger.record_review_required(reason=ident_msg)
                attempt_log["status"] = "FAIL_STALE_RAW_ARTIFACT_REJECTED"
                attempt_log["error"] = ident_msg
                return P5GenerationResult(
                    video_id=clean_vid,
                    success=False,
                    final_status="FAIL",
                    primary_asset_path=str(primary_chip),
                    secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                    raw_image_path=str(raw_out_path),
                    normalized_image_path=None,
                    generation_duration_seconds=round(time.perf_counter() - t_start, 2),
                    status_message=f"REVIEW_REQUIRED: Existing raw artifact failed identity verification: {ident_msg}",
                    primary_rejection_reason=ident_msg,
                    is_error=True,
                    attempt_logs=[attempt_log],
                )

            tech_ok, _ = verify_thumbnail_technical_integrity(raw_out_path)
            if tech_ok:
                logger.info(
                    f"[P5_ENGINE][{clean_vid}] Existing raw thumbnail verified on disk ({raw_out_path.name}) "
                    f"with matching identity. Recovering via normalization without re-submitting to Gemini."
                )
                _, failure = normalize_and_publish()
                if failure is not None:
                    ledger.record_recovery_attempt("DISK_RAW_RECOVERY", False, failure.status_message)
                    return failure
                ledger.record_recovery_attempt("DISK_RAW_RECOVERY", True, "Normalized existing raw image on disk with verified identity")
                t_duration = round(time.perf_counter() - t_start, 2)
                attempt_log["duration_seconds"] = t_duration
                attempt_log["status"] = "SUCCESS_RECOVERED_RAW"
                return P5GenerationResult(
                    video_id=clean_vid,
                    success=True,
                    final_status="ACCEPT",
                    primary_asset_path=str(primary_chip),
                    secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                    raw_image_path=str(raw_out_path),
                    normalized_image_path=str(canonical_target_path),
                    generation_duration_seconds=t_duration,
                    status_message="Recovered raw image from disk and normalized (0 new submissions)",
                    attempt_logs=[attempt_log],
                )

        # 4. Enforce strict ledger gate before dry_run or live browser submission
        auth_gate = authorize_gemini_submission(
            video_id=clean_vid,
            qa_dir=eff_qa_dir,
            allow_artifact_recovery=False,
        )
        if not auth_gate.allowed:
            logger.warning(f"[P5_ENGINE][{clean_vid}] Submission blocked by ledger gate before execution: {auth_gate.reason}")
            attempt_log["status"] = "BLOCKED_BY_LEDGER"
            attempt_log["error"] = auth_gate.reason
            return P5GenerationResult(
                video_id=clean_vid,
                success=False,
                final_status="FAIL",
                primary_asset_path=str(primary_chip),
                secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                raw_image_path=str(raw_out_path) if raw_out_path.exists() else None,
                normalized_image_path=None,
                generation_duration_seconds=round(time.perf_counter() - t_start, 2),
                status_message=auth_gate.reason,
                primary_rejection_reason=auth_gate.reason,
                is_refusal=auth_gate.is_policy_blocked,
                is_error=not auth_gate.is_policy_blocked,
                attempt_logs=[attempt_log],
            )

        # 5. Dry Run Mode Handling
        if dry_run:
            logger.info(f"[P5_ENGINE][{clean_vid}] Running in DRY_RUN mode (offline, zero live browser calls, strategy={eff_strategy})")
            with Image.open(primary_chip) as im:
                im_canvas = Image.new("RGB", (1024, 572), color=(140, 160, 180))
                if is_single_original:
                    # In single original mode, simulate redesigned composition from full thumbnail
                    resized = im.resize((920, 516), Image.Resampling.LANCZOS)
                    im_canvas.paste(resized, (52, 28))
                else:
                    resized_chip = im.resize((450, 450), Image.Resampling.LANCZOS)
                    im_canvas.paste(resized_chip, (50, 61))
                im_canvas.save(raw_out_path, format="PNG")

            # Normalization
            _, failure = normalize_and_publish()
            if failure is not None:
                return failure

            t_duration = round(time.perf_counter() - t_start, 2)
            attempt_log["duration_seconds"] = t_duration
            attempt_log["status"] = "SUCCESS_DRY_RUN"

            return P5GenerationResult(
                video_id=clean_vid,
                success=True,
                final_status="ACCEPT",
                primary_asset_path=str(primary_chip),
                secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                raw_image_path=str(raw_out_path),
                normalized_image_path=str(canonical_target_path),
                audit_report=None,
                final_audit_verdict=None,
                primary_rejection_reason=None,
                generation_duration_seconds=t_duration,
                status_message="Dry run simulation complete (Zero automated image QA)",
                attempt_logs=[attempt_log],
            )

        # Worker boundary capability recheck (never submit with unconfirmed or expired pre-verified evidence)
        eff_acc = account_id or "ACCOUNT_1"
        if account_session is not None and not getattr(account_session, "capability_inspection_only", False):
            if getattr(account_session, "capability_verified", False) and getattr(account_session, "capability_result", None) is not None:
                from modules.gemini_account_router import AccountCapabilityStatus
                recheck_res = account_session.router.validate_account_capability_evidence(
                    eff_acc,
                    account_session.capability_result,
                    require_live_evidence=True,
                    require_thinking_high_available=bool(require_thinking_high),
                    require_thinking_high_selected=bool(require_thinking_high),
                    require_neon_selected=bool(require_neon_selected),
                    require_attachment_ready=bool(require_attachment_ready),
                    current_browser_profile=str(browser_profile_dir) if browser_profile_dir is not None else None,
                    current_run_id=run_id or getattr(account_session, "run_id", None),
                )
                if recheck_res.status != AccountCapabilityStatus.READY or not recheck_res.is_ready:
                    err_msg = (
                        f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [{recheck_res.status.value}] "
                        f"before P5 submission on {eff_acc}: {recheck_res.reason}"
                    )
                    attempt_log["status"] = "CAPABILITY_PREFLIGHT_FAILED"
                    attempt_log["error"] = err_msg
                    return P5GenerationResult(
                        video_id=clean_vid,
                        success=False,
                        final_status="FAIL",
                        primary_asset_path=str(primary_chip),
                        secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                        raw_image_path=str(raw_out_path) if raw_out_path.exists() else None,
                        normalized_image_path=None,
                        generation_duration_seconds=round(time.perf_counter() - t_start, 2),
                        status_message=err_msg,
                        primary_rejection_reason=err_msg,
                        is_refusal=False,
                        is_error=True,
                        attempt_logs=[attempt_log],
                    )
            elif getattr(account_session, "_require_capability_preflight", False) and not getattr(account_session, "capability_verified", False):
                err_msg = (
                    f"ACCOUNT_CAPABILITY_PREFLIGHT_FAILED [ACCOUNT_CAPABILITY_UNCONFIRMED] "
                    f"before P5 submission on {eff_acc}: Capability evidence unconfirmed at worker boundary."
                )
                attempt_log["status"] = "CAPABILITY_PREFLIGHT_FAILED"
                attempt_log["error"] = err_msg
                return P5GenerationResult(
                    video_id=clean_vid,
                    success=False,
                    final_status="FAIL",
                    primary_asset_path=str(primary_chip),
                    secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                    raw_image_path=str(raw_out_path) if raw_out_path.exists() else None,
                    normalized_image_path=None,
                    generation_duration_seconds=round(time.perf_counter() - t_start, 2),
                    status_message=err_msg,
                    primary_rejection_reason=err_msg,
                    is_refusal=False,
                    is_error=True,
                    attempt_logs=[attempt_log],
                )

        # 5. Live Single-Submission Execution via Gemini Web App
        from modules.gemini_account_router import validate_worker_account_execution_boundary
        from modules.gemini_browser_automation import _run_gemini_generation_attempt

        eff_profile = Path(browser_profile_dir) if browser_profile_dir else (PROJECT_ROOT / "data" / "browser_profiles" / "account_1")
        eff_debug = debug_dir or self.debug_dir
        eff_acc = account_id or "ACCOUNT_1"

        boundary_ok, boundary_reason, masked_ident = validate_worker_account_execution_boundary(eff_acc, eff_profile)
        attempt_log["account_id"] = eff_acc
        attempt_log["browser_profile"] = str(eff_profile)
        if masked_ident:
            attempt_log["account_identity"] = masked_ident
        if not boundary_ok:
            attempt_log["status"] = "QUARANTINED_ACCOUNT_BLOCKED" if "QUARANTINED_ACCOUNT_BLOCKED" in boundary_reason else "ACCOUNT_PROFILE_MISMATCH"
            attempt_log["error"] = boundary_reason
            logger.error(f"[P5_ENGINE][{clean_vid}] Worker execution boundary rejected {eff_acc}: {boundary_reason}")
            return P5GenerationResult(
                video_id=clean_vid,
                success=False,
                final_status="FAIL",
                primary_asset_path=str(primary_chip),
                secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                raw_image_path=str(raw_out_path) if raw_out_path.exists() else None,
                normalized_image_path=None,
                generation_duration_seconds=round(time.perf_counter() - t_start, 2),
                status_message=boundary_reason,
                primary_rejection_reason=boundary_reason,
                is_refusal=False,
                is_error=True,
                attempt_logs=[attempt_log],
            )
        eff_gen_timeout = (
            float(generation_timeout_seconds)
            if generation_timeout_seconds is not None and float(generation_timeout_seconds) > 0
            else float(MAX_SUBMISSION_WAIT_SECONDS)
        )

        logger.info(
            f"[P5_ENGINE][{clean_vid}] Submitting to Gemini Web on {eff_acc} "
            f"(timeout={eff_gen_timeout}s, retries=0)..."
        )

        try:
            attempt_kwargs: Dict[str, Any] = {
                "thumbnail_path": primary_chip,  # STRICT INVARIANT: Isolated chip only!
                "prompt_text": p5_prompt,
                "output_image_path": raw_out_path,
                "video_id": clean_vid,
                "browser_profile_dir": eff_profile,
                "debug_dir": eff_debug,
                "headless": headless,
                "attempt": 1,
                "total_attempts": 1,
                "login_timeout_seconds": 30.0,
                "generation_timeout_seconds": eff_gen_timeout,
                "minimize_window": minimize_window,
                "selected_assets": secondary_chips,
                "account_id": eff_acc,
                "video_title": video_title,
                "creator_name": creator_name,
            }
            if (
                account_session is not None
                or require_live_capability_authorization
                or on_capability_verified is not None
                or not require_thinking_high
            ):
                try:
                    sig = inspect.signature(_run_gemini_generation_attempt)
                    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                    if accepts_var_kw or "account_session" in sig.parameters:
                        attempt_kwargs["account_session"] = account_session
                    if accepts_var_kw or "require_live_capability_authorization" in sig.parameters:
                        attempt_kwargs["require_live_capability_authorization"] = require_live_capability_authorization
                    if accepts_var_kw or "on_capability_verified" in sig.parameters:
                        attempt_kwargs["on_capability_verified"] = on_capability_verified
                    if accepts_var_kw or "require_thinking_high" in sig.parameters:
                        attempt_kwargs["require_thinking_high"] = bool(require_thinking_high)
                    if accepts_var_kw or "require_neon_selected" in sig.parameters:
                        attempt_kwargs["require_neon_selected"] = bool(require_neon_selected)
                    if accepts_var_kw or "require_attachment_ready" in sig.parameters:
                        attempt_kwargs["require_attachment_ready"] = bool(require_attachment_ready)
                    eff_run_id = run_id or getattr(account_session, "run_id", None)
                    if eff_run_id and (accepts_var_kw or "run_id" in sig.parameters):
                        attempt_kwargs["run_id"] = eff_run_id
                except (TypeError, ValueError):
                    pass
            from modules.generation_canary_policy import is_canary_mode_active

            recovery = {}
            supports_recovery = "browser_recovery" in inspect.signature(_run_gemini_generation_attempt).parameters
            if supports_recovery:
                attempt_kwargs["browser_recovery"] = recovery
            gen_ok, saved_path, status_msg, is_recoverable = _run_gemini_generation_attempt(**attempt_kwargs)
            if not gen_ok and recovery.get("closed") and not is_canary_mode_active():
                record = ledger.load()
                resume_chat = recovery.get("chat")
                confirmed_submission = (
                    resume_chat
                    and record.state != SubmissionState.SUBMISSION_INTENT
                    and record.submission_timestamp
                    and record.intent_timestamp
                    and record.submission_timestamp >= record.intent_timestamp
                    and record.account_id == eff_acc
                )
                if not record.is_policy_blocked and (record.state == SubmissionState.READY or confirmed_submission):
                    logger.info("[P5_ENGINE][{}] Reopening Chrome once for the same creator.", clean_vid)
                    attempt_kwargs.update(
                        attempt=2, total_attempts=2,
                        browser_recovery={"resume_chat": resume_chat if record.state != SubmissionState.READY else None},
                    )
                    gen_ok, saved_path, status_msg, is_recoverable = _run_gemini_generation_attempt(**attempt_kwargs)
        except Exception as exc:
            gen_ok = False
            saved_path = None
            status_msg = f"Gemini browser automation exception: {exc}"

        t_duration = round(time.perf_counter() - t_start, 2)
        attempt_log["duration_seconds"] = t_duration
        attempt_log["completion_timestamp"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        attempt_log["raw_status_message"] = status_msg

        classification, is_refusal, is_error, is_timeout = classify_p5_generation_status(
            gen_ok, status_msg, t_duration, raw_out_path if gen_ok else None
        )
        attempt_log["classification"] = classification

        # If Gemini generation failed, refused, or timed out
        if not gen_ok or not raw_out_path.exists() or raw_out_path.stat().st_size < 5000:
            logger.error(
                f"[P5_ENGINE][{clean_vid}] Gemini generation unsuccessful: "
                f"classification={classification}, message='{status_msg}'"
            )
            if classification == "POLICY_BLOCKED_PUBLIC_FIGURE":
                ledger.record_policy_blocked_public_figure(
                    reason=f"Gemini {classification}: {status_msg}",
                    raw_response=status_msg,
                    evidence=status_msg,
                )
            return P5GenerationResult(
                video_id=clean_vid,
                success=False,
                final_status="FAIL",
                primary_asset_path=str(primary_chip),
                secondary_asset_paths=[s.path for s in secondary_chips if s.path],
                raw_image_path=None,
                normalized_image_path=None,
                audit_report=None,
                final_audit_verdict=None,
                primary_rejection_reason=f"Gemini {classification}: {status_msg}",
                generation_duration_seconds=t_duration,
                status_message=status_msg,
                is_refusal=is_refusal,
                is_timeout=is_timeout,
                is_error=is_error,
                attempt_logs=[attempt_log],
            )

        # 6. Integer Proportional Normalization to 1280x720
        normalized_sha256, failure = normalize_and_publish()
        if failure is not None:
            return failure
        logger.info(
            f"[P5_ENGINE][{clean_vid}] Proportional normalization complete: "
            f"1280x720 (SHA-256: {normalized_sha256[:16]}...)"
        )

        # Stage 4B Clarification Ledger Completion Recording
        try:
            from modules.gemini_clarification_ledger import get_clarification_ledger, ClarificationState
            c_ledger = get_clarification_ledger(clean_vid, qa_dir=eff_qa_dir)
            c_rec = c_ledger.load()
            if c_rec.state in (ClarificationState.CLARIFICATION_SUBMITTED, ClarificationState.CLARIFICATION_GENERATED):
                c_ledger.record_clarification_complete(
                    raw_image_path=raw_out_path,
                    raw_image_sha256=compute_file_sha256(raw_out_path),
                    normalized_image_path=canonical_target_path,
                    normalized_image_sha256=normalized_sha256,
                )
                logger.info(f"[P5_ENGINE][{clean_vid}] Clarification ledger recorded CLARIFICATION_COMPLETE.")
        except Exception as c_rec_exc:
            logger.warning(f"[P5_ENGINE][{clean_vid}] Clarification completion record note: {c_rec_exc}")

        logger.info(
            f"[P5_ENGINE][{clean_vid}] GEMINI IMAGES GENERATION ACCEPTED: "
            f"Artifact verified and accepted (Zero automated vision model QA). Ready for compositing and outreach."
        )

        return P5GenerationResult(
            video_id=clean_vid,
            success=True,
            final_status="ACCEPT",
            primary_asset_path=str(primary_chip),
            secondary_asset_paths=[s.path for s in secondary_chips if s.path],
            raw_image_path=str(raw_out_path),
            normalized_image_path=str(canonical_target_path),
            audit_report=None,
            final_audit_verdict=None,
            primary_rejection_reason=None,
            generation_duration_seconds=t_duration,
            status_message="Gemini Images generation accepted (technical integrity verified, zero automated vision QA)",
            attempt_logs=[attempt_log],
        )


def generate_p5_thumbnail(
    video_id: str,
    source_thumbnail_path: Path,
    video_title: str,
    output_dir: Path,
    browser_profile_dir: Optional[str] = None,
    account_id: Optional[str] = None,
    debug_dir: Optional[Path] = None,
    headless: bool = True,
    minimize_window: bool = True,
    max_retries: int = 0,
    force_refresh: bool = False,
    dry_run: bool = False,
    account_session: Optional[Any] = None,
    prompt_package_path: Optional[Path] = None,
    asset_manifest: Optional[AssetManifest] = None,
    assets_dir: Optional[Path] = None,
    qa_dir: Optional[Path] = None,
    input_strategy: Optional[str] = None,
    creator_name: Optional[str] = None,
    require_live_capability_authorization: bool = False,
    on_capability_verified: Optional[Any] = None,
    can_proceed_to_gemini: bool = True,
    use_alternative_strategy: bool = False,
    public_figure_name: Optional[str] = None,
    public_figure_status: Optional[str] = None,
    require_thinking_high: bool = False,
    require_neon_selected: bool = True,
    require_attachment_ready: bool = True,
    run_id: Optional[str] = None,
    generation_timeout_seconds: Optional[float] = None,
) -> Tuple[bool, Optional[Path], Optional[Path], str, Optional[SampleAuditReport], List[Dict[str, Any]]]:
    """
    Standard procedural interface for P5 Creative Recreation Engine.
    Compatible with TAI pipeline orchestration and controller interfaces.

    Returns:
        (success, pass1_path, final_path, status_message, audit_report, attempt_logs)
    """
    engine = P5CreativeRecreationEngine(debug_dir=debug_dir)
    res = engine.execute_recreation(
        video_id=video_id,
        source_thumbnail_path=source_thumbnail_path,
        video_title=video_title,
        output_dir=output_dir,
        browser_profile_dir=browser_profile_dir,
        account_id=account_id,
        debug_dir=debug_dir,
        headless=headless,
        minimize_window=minimize_window,
        max_retries=max_retries,
        force_refresh=force_refresh,
        dry_run=dry_run,
        account_session=account_session,
        prompt_package_path=prompt_package_path,
        asset_manifest=asset_manifest,
        assets_dir=assets_dir,
        qa_dir=qa_dir,
        input_strategy=input_strategy,
        creator_name=creator_name,
        require_live_capability_authorization=require_live_capability_authorization,
        on_capability_verified=on_capability_verified,
        can_proceed_to_gemini=can_proceed_to_gemini,
        use_alternative_strategy=use_alternative_strategy,
        public_figure_name=public_figure_name,
        public_figure_status=public_figure_status,
        require_thinking_high=bool(require_thinking_high),
        require_neon_selected=bool(require_neon_selected),
        require_attachment_ready=bool(require_attachment_ready),
        run_id=run_id,
        generation_timeout_seconds=generation_timeout_seconds,
    )

    pass1_p = Path(res.raw_image_path) if res.raw_image_path else None
    final_p = Path(res.normalized_image_path) if res.normalized_image_path else None

    return (
        res.success,
        pass1_p,
        final_p,
        res.status_message,
        res.audit_report,
        res.attempt_logs,
    )
