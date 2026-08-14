"""
qwen_thumbnail_prompt.py
========================

Multimodal local AI stage for AI Thumbnail Studio using Ollama + Qwen3-VL 8B Instruct (Phase 1.1).

Generates a structured THUMBNAIL REDESIGN BLUEPRINT and deterministic Gemini editing prompt package.

Key Responsibilities:
- Visual analysis of the original thumbnail image.
- Enforcing strict preservation hierarchy (preservation strictly overrides composition).
- Tracking critical visible assets that must never be cropped away.
- YouTube thumbnail art direction without hallucinating unverified props or details.
- Forbidding arbitrary rotation and artificial rim lighting by default.
- Compiling authoritative Gemini image-editing instructions.
- Caching and deterministic atomic persistence to data/prompt_packages/{video_id}.json.

Guarantees:
- Pure local offline execution via Ollama (zero cloud vision API dependency).
- Never crashes caller: outer safety boundary catches and logs all errors.
- Verified context fidelity: authoritative source preservation without recreation.
"""

# ---------------------------------------------------------------------------
# Imports
# ---------------------------------------------------------------------------

from __future__ import annotations

import base64
import datetime
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional, Tuple, Union

import ollama
from loguru import logger

from modules.config import (
    DEFAULT_PROMPT_PACKAGE_DIR,
    PROMPT_PACKAGE_FILENAME_TEMPLATE,
    QWEN_LOG_PATH,
    QWEN_MIN_PROMPT_LENGTH,
    QWEN_MODEL_NAME,
    QWEN_PROMPT_VERSION,
    QWEN_REQUEST_TIMEOUT_SECONDS,
)
from modules.models import (
    CompositionRedesign,
    GeminiPromptPackage,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    ThumbnailData,
    TypographyPlan,
    VideoMetadata,
    VisualChanges,
)

# ---------------------------------------------------------------------------
# Logging configuration
# ---------------------------------------------------------------------------
try:
    QWEN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger.add(QWEN_LOG_PATH, rotation="10 MB", level="DEBUG")
except Exception:
    pass


# ---------------------------------------------------------------------------
# BLUEPRINT SYSTEM PROMPT — STRUCTURED THUMBNAIL REDESIGN DIRECTOR (Phase 1.1)
# ---------------------------------------------------------------------------

BLUEPRINT_SYSTEM_PROMPT: str = r"""
You are an elite YouTube thumbnail art director and visual strategist for Google's Gemini image editing model.

Your job is NOT to generate an image.
Your job is NOT to recreate the scene from imagination.

Your job is to analyze the attached ORIGINAL YouTube thumbnail alongside verified video metadata, and produce a structured, machine-readable THUMBNAIL REDESIGN BLUEPRINT in JSON format.

============================================================
CORE PRINCIPLE: REDESIGN, DO NOT RECREATE
============================================================

The system's objective is:
REDESIGN THE ORIGINAL THUMBNAIL.
NOT:
GENERATE A NEW IMAGE ABOUT THE SAME TOPIC.

The supplied thumbnail photograph is the AUTHORITATIVE VISUAL SOURCE.
Gemini will perform a photographic EDIT on the original image, not generate a fantasy replacement.

============================================================
SOURCE ASSET PRIORITY (3-TIER HIERARCHY)
============================================================

Categorize detected visual assets strictly into three tiers:

TIER 1 — IMMUTABLE / MUST PRESERVE:
- Primary people
- Primary faces and identities
- Primary vehicles
- Story-critical objects
- Objects necessary to understand the video's subject
- Important environmental context
RULE: NEVER remove or alter Tier 1 assets. Tier 1 strictly overrides composition and framing.

TIER 2 — PRESERVE IF USEFUL:
- Secondary people
- Secondary objects
- Environmental details
RULE: Preserve Tier 2 assets if useful; they can be reduced or cropped when doing so improves composition.

TIER 3 — MAY BE DE-EMPHASIZED OR CROPPED:
- Irrelevant background people
- Distracting background objects
- Empty space
- Irrelevant scenery
- Visual clutter
RULE: Tier 3 assets can and should be de-emphasized, softened, darkened, or cropped out to maximize subject prominence.

============================================================
CRITICAL VISIBLE ASSETS (NEVER CROP AWAY)
============================================================

You must explicitly list "critical_visible_assets" (all Tier 1 assets) that MUST remain visible after reframing.

Never recommend crops that remove:
- The primary person's face or head.
- The primary person's body in a way that breaks the action.
- The primary vehicle or its key controls/wheels.
- Important contextual objects communicating the video's story.

Instead of saying "crop aggressively", reason:
"Improve subject scale while preserving all Tier 1 critical visible assets, cropping out Tier 3 clutter."

============================================================
FORBIDDEN TRANSFORMATIONS (STRICT RULES)
============================================================

1. NO ROTATION:
   Do NOT allow arbitrary image rotation.
   "allow_rotation": false.
   Do NOT include "rotation" or "rotate" in allowed_changes unless the source image is genuinely tilted and requires leveling.

2. NO UNSUPPORTED VISUAL DETAILS (NO HALLUCINATION):
   NEVER invent unseen object details.
   If you did not explicitly identify a detail in the source analysis (e.g., "helmet visor", "brand logos"), DO NOT mention it in sharpening, lighting, or prompt instructions.
   Use verified or generic phrasing (e.g., "sharpen visible motorcycle details") rather than inventing unverified parts.

3. NO ARTIFICIAL RIM LIGHTING:
   Do NOT recommend "rim lighting", "glowing edges", "artificial halos", or "neon outlines".
   "allow_rim_lighting": false.
   Allowed: natural exposure correction, natural local contrast, subtle background softening, realistic shadow preservation, natural color grading.

4. NO CONTRADICTIONS:
   Ensure composition, crop, and typography recommendations never contradict Tier 1 preservation rules.

============================================================
TYPOGRAPHY RULES
============================================================

- Decide whether text actually improves the thumbnail ("add_text": true or false).
- Base text ONLY on the verified title. NEVER invent claims like "FAILED", "EPIC", "SHOCKING", "INSANE", "BEFORE/AFTER" unless verified.
- Text must NEVER cover faces, hands, key actions, or critical vehicle parts. Provide a clean "safe_text_area".

============================================================
REQUIRED JSON OUTPUT SCHEMA (Phase 1.1)
============================================================

Return ONLY a single valid JSON object adhering strictly to this schema:

{
  "schema_version": "1.1",
  "source": {
    "title": "<verified video title>",
    "thumbnail_type": "<e.g., real_life_action, tutorial, vlog, talking_head, product_review>",
    "primary_subject": "<detailed description of verified primary person/subject>",
    "secondary_subjects": ["<secondary subject 1>", "<secondary subject 2>"],
    "important_objects": ["<important object 1>", "<important object 2>"],
    "important_environment": ["<key environmental context 1>", "<key environmental context 2>"],
    "tier1_immutable_assets": [
      "<Tier 1: primary person/face/vehicle/story-critical object>"
    ],
    "tier2_preserve_if_useful": [
      "<Tier 2: secondary person/object/detail preserved if useful>"
    ],
    "tier3_deemphasized_or_cropped": [
      "<Tier 3: distracting background person/object/empty space>"
    ],
    "existing_text": "<text already present in thumbnail, or null>",
    "uncertainties": ["<any visual detail that is unclear or low-confidence>"]
  },
  "preservation": {
    "preserve_people": true,
    "preserve_faces": true,
    "preserve_identity": true,
    "preserve_clothing": true,
    "preserve_main_objects": true,
    "preserve_vehicles": true,
    "preserve_scene_context": true,
    "preserve_original_relationships": true,
    "source_immutable_rules": [
      "Keep exact people, skin tones, and facial identities unchanged",
      "Keep exact vehicle make, model, and key parts unchanged"
    ],
    "notes": "<specific preservation instructions for this image>"
  },
  "composition": {
    "current_problem": "<analysis of composition weaknesses in original>",
    "recommended_crop": "<specific crop maintaining all Tier 1 critical visible assets while cropping Tier 3 clutter>",
    "critical_visible_assets": [
      "<asset 1 that must remain visible>",
      "<asset 2 that must remain visible>"
    ],
    "allow_rotation": false,
    "subject_position": "<recommended position, e.g. center-right, left-third>",
    "subject_scale": "<recommended scale, e.g. prominent in frame>",
    "negative_space": "<where clean negative space is created/utilized>",
    "safe_text_area": "<exact safe area where text will not cover subjects>",
    "visual_flow": "<how the viewer's eye is guided across the thumbnail>"
  },
  "visual_changes": {
    "lighting": "<natural lighting improvements and subject exposure>",
    "contrast": "<natural contrast adjustments between subject and background>",
    "color": "<natural color grading and saturation adjustments>",
    "background": "<background simplification, darkening, or softening of Tier 3 elements>",
    "depth_of_field": "<natural depth separation and background blur>",
    "sharpening": "<clarity on verified visible subject details>",
    "allow_rim_lighting": false
  },
  "typography": {
    "add_text": true,
    "headline": "<short bold headline from verified title>",
    "secondary_text": "<optional supporting word/phrase or null>",
    "placement": "<e.g., top-center, top-left negative space>",
    "style": "<font style, weight, color, shadow, outline>",
    "reason": "<why this text enhances the thumbnail>"
  },
  "allowed_changes": [
    "Crop and reframe without removing Tier 1 critical visible assets",
    "De-emphasize or crop Tier 3 background clutter",
    "Natural exposure and contrast adjustment",
    "Natural color grading optimized for mobile",
    "Subtle background softening and depth separation"
  ],
  "forbidden_changes": [
    "different faces or identities",
    "different people or bodies",
    "different clothing",
    "different main vehicle",
    "invented objects, props, or events",
    "unsupported clickbait claims",
    "cartoon or CGI styling"
  ],
  "forbidden_transformations": [
    "image rotation or tilt",
    "artificial rim lighting or glowing outlines",
    "face regeneration or beautification",
    "recreating the scene from scratch",
    "removing any Tier 1 immutable asset"
  ],
  "gemini_prompt": "<complete, concrete, production-ready Gemini editing prompt>"
}

Do NOT output explanatory text before or after the JSON. Return only the valid JSON object.
"""

# Alias for backward compatibility
V4_SYSTEM_PROMPT: str = BLUEPRINT_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------


def check_ollama_availability(model_name: str = QWEN_MODEL_NAME) -> Tuple[bool, str]:
    """
    Verify that the local Ollama server is running and the required vision model is installed.

    Returns:
        (is_available, message) tuple with actionable instructions on failure.
    """
    try:
        models_response = ollama.list()
    except Exception as exc:
        err_msg = (
            f"Ollama is unreachable ({exc}). "
            "Please ensure Ollama is installed and running locally ('ollama serve')."
        )
        logger.error(err_msg)
        return False, err_msg

    installed_models = []
    # Handle list of Model objects or dicts
    models_list = getattr(models_response, "models", []) if hasattr(models_response, "models") else []
    if not models_list and isinstance(models_response, dict):
        models_list = models_response.get("models", [])

    for m in models_list:
        name = getattr(m, "model", "") if hasattr(m, "model") else (m.get("model", "") if isinstance(m, dict) else str(m))
        if name:
            installed_models.append(name.strip())

    # Check if target model or tag is installed
    target_clean = model_name.strip().lower()
    match = any(
        target_clean == m.lower() or target_clean in m.lower() or m.lower().startswith(target_clean.split(":")[0])
        for m in installed_models
    )

    if not match:
        err_msg = (
            f"Model '{model_name}' is not installed in Ollama. "
            f"Installed models: {installed_models or 'None'}. "
            f"Please pull the model using: 'ollama pull {model_name}'."
        )
        logger.error(err_msg)
        return False, err_msg

    logger.debug("Ollama is available with model '{model}'", model=model_name)
    return True, f"Ollama is online with model '{model_name}'."


def build_qwen_user_prompt(
    video_title: str,
    video_description: Optional[str] = None,
    transcript: Optional[str] = None,
    metadata: Optional[VideoMetadata] = None,
) -> str:
    """
    Build the structured user prompt providing verified video context to Qwen3-VL.
    """
    clean_title = (video_title or "").strip()
    sections = [
        "Analyze the attached ORIGINAL YouTube thumbnail carefully.",
        "",
        f'Verified video title:\n"{clean_title}"',
    ]

    # Add channel / uploader context if available
    if metadata and metadata.uploader:
        sections.append(f'Channel / Creator: "{metadata.uploader.strip()}"')

    # Add tags / categories if available
    if metadata and metadata.tags:
        clean_tags = ", ".join(metadata.tags[:8])
        if clean_tags:
            sections.append(f"Tags: {clean_tags}")

    # Add video description summary if available
    if video_description and video_description.strip():
        desc_snippet = video_description.strip()[:400].replace("\n", " ")
        sections.append(f'Verified description excerpt: "{desc_snippet}"')

    # Add transcript context if available
    if transcript and transcript.strip():
        trans_snippet = transcript.strip()[:500].replace("\n", " ")
        sections.append(f'Verified transcript excerpt: "{trans_snippet}"')

    sections.extend([
        "",
        "Generate a complete, structured THUMBNAIL REDESIGN BLUEPRINT as a single JSON object.",
        "",
        "Core Directives (Source Asset Priority):",
        "1. PRESERVATION OVERRIDES COMPOSITION: Never crop away or alter Tier 1 critical assets (rider, face, motorcycle, course markers).",
        "2. TIER 1 (IMMUTABLE): Categorize primary people, faces, vehicles, story-critical objects, and key environment in 'tier1_immutable_assets'. NEVER remove or alter Tier 1.",
        "3. TIER 2 (PRESERVE IF USEFUL): Categorize secondary people, objects, and environmental details in 'tier2_preserve_if_useful'.",
        "4. TIER 3 (DE-EMPHASIZE / CROP): Categorize background clutter, distant irrelevant people, and empty space in 'tier3_deemphasized_or_cropped'.",
        "5. CRITICAL VISIBLE ASSETS: Reframing must preserve ALL Tier 1 critical visible assets while cropping/softening Tier 3 clutter.",
        "6. NO ROTATION: Set 'allow_rotation': false. Do not include rotation in allowed changes.",
        "7. NO UNVERIFIED DETAILS: Do not mention or sharpen unverified details (e.g. do not invent 'helmet visor').",
        "8. NO ARTIFICIAL RIM LIGHTING: Set 'allow_rim_lighting': false. Use only natural exposure, contrast, and color grading.",
        "9. SAFE TYPOGRAPHY: Ensure text never obscures faces or critical vehicle parts.",
        "10. COMPLETE GEMINI PROMPT: Include the final photographic edit instructions in 'gemini_prompt'.",
        "",
        "Return ONLY the valid JSON blueprint object.",
    ])

    return "\n".join(sections)


def compile_gemini_prompt_from_blueprint(blueprint: RedesignBlueprint) -> str:
    """
    Compile a deterministic, production-ready Gemini editing prompt from a RedesignBlueprint.
    Enforces strict immutable source preservation (Tier 1), contextual retention (Tier 2),
    clutter reduction (Tier 3), natural lighting (no artificial rim lights), safe typography,
    and forbidden transformations.
    """
    sections = [
        "This is a photographic EDIT of the supplied source image. The supplied image is the authoritative source for every real person, face, body, clothing item, vehicle, object, and environmental element. Do not recreate these elements from imagination.",
        "",
        "Preserve the actual people from the source image. Do not replace, redraw, regenerate, beautify, age, de-age, or reinterpret their faces or identities.",
        "Preserve the actual vehicles and important objects from the source image. Do not replace them with newly generated versions.",
        "Do not invent new people, vehicles, props, locations, events, or visual details.",
    ]

    # Tier 1 Immutable Assets
    if blueprint.source.tier1_immutable_assets:
        sections.extend([
            "",
            "TIER 1 — IMMUTABLE SOURCE ASSETS (NEVER REMOVE OR ALTER):",
            *[f"- {t1}" for t1 in blueprint.source.tier1_immutable_assets],
        ])
    else:
        sections.extend([
            "",
            "TIER 1 — IMMUTABLE SOURCE ASSETS (NEVER REMOVE OR ALTER):",
            f"- Primary Subject: {blueprint.source.primary_subject}",
        ])
        if blueprint.source.important_objects:
            sections.append(f"- Story-Critical Objects: {', '.join(blueprint.source.important_objects)}")
        if blueprint.source.important_environment:
            sections.append(f"- Important Environment: {', '.join(blueprint.source.important_environment)}")

    # Tier 2 Contextual Assets
    if blueprint.source.tier2_preserve_if_useful:
        sections.extend([
            "",
            "TIER 2 — CONTEXTUAL ASSETS (PRESERVE IF USEFUL):",
            *[f"- {t2}" for t2 in blueprint.source.tier2_preserve_if_useful],
        ])
    elif blueprint.source.secondary_subjects:
        sections.extend([
            "",
            "TIER 2 — CONTEXTUAL ASSETS (PRESERVE IF USEFUL):",
            *[f"- {s}" for s in blueprint.source.secondary_subjects],
        ])

    # Tier 3 De-emphasized / Cropped Assets
    if blueprint.source.tier3_deemphasized_or_cropped:
        sections.extend([
            "",
            "TIER 3 — DE-EMPHASIZED / CROPPED (REDUCE CLUTTER):",
            *[f"- {t3}" for t3 in blueprint.source.tier3_deemphasized_or_cropped],
        ])

    # Critical visible assets
    if blueprint.composition.critical_visible_assets:
        sections.extend([
            "",
            "CRITICAL VISIBLE ASSETS (MUST REMAIN VISIBLE IN FRAME):",
            f"- {', '.join(blueprint.composition.critical_visible_assets)}",
        ])

    # Detailed preservation directives
    pres_rules = []
    if blueprint.preservation.preserve_people:
        pres_rules.append("Keep exact people, skin tones, and facial identities unchanged")
    if blueprint.preservation.preserve_faces:
        pres_rules.append("Keep exact facial expressions and features authentic")
    if blueprint.preservation.preserve_clothing:
        pres_rules.append("Keep exact clothing, gear, and footwear authentic")
    if blueprint.preservation.preserve_vehicles:
        pres_rules.append("Keep exact vehicle make, model, color, and key parts unchanged")
    if blueprint.preservation.preserve_main_objects:
        pres_rules.append("Keep authentic objects and props unchanged")
    if blueprint.preservation.preserve_scene_context:
        pres_rules.append("Preserve authentic real-world scene context and action")
    if blueprint.preservation.preserve_original_relationships:
        pres_rules.append("Preserve physical relationships between subjects and objects")
    if blueprint.preservation.source_immutable_rules:
        pres_rules.extend(blueprint.preservation.source_immutable_rules)

    if pres_rules:
        sections.extend([
            "",
            "PRESERVATION MANDATE (OVERRIDES ALL COMPOSITION/VISUAL EDITS):",
            *[f"- {r}" for r in pres_rules],
        ])
    if blueprint.preservation.notes:
        sections.append(f"Preservation Notes: {blueprint.preservation.notes}")

    # Composition & Framing Redesign
    sections.extend([
        "",
        "COMPOSITION & FRAMING REDESIGN:",
        f"- Issue in original: {blueprint.composition.current_problem}",
        f"- Proposed framing/crop: {blueprint.composition.recommended_crop}",
        f"- Subject positioning: {blueprint.composition.subject_position}",
        f"- Subject scale: {blueprint.composition.subject_scale}",
        f"- Negative space utilization: {blueprint.composition.negative_space}",
        f"- Visual flow: {blueprint.composition.visual_flow}",
    ])
    if blueprint.composition.safe_text_area:
        sections.append(f"- Safe text area: {blueprint.composition.safe_text_area}")

    # Lighting & Color Treatment (natural only, no rim lights)
    sections.extend([
        "",
        "LIGHTING & COLOR TREATMENT (NATURAL ONLY):",
        f"- Lighting: {blueprint.visual_changes.lighting}",
        f"- Contrast: {blueprint.visual_changes.contrast}",
        f"- Color grading: {blueprint.visual_changes.color}",
        f"- Background treatment: {blueprint.visual_changes.background}",
        f"- Depth of field: {blueprint.visual_changes.depth_of_field}",
        f"- Clarity & sharpening: {blueprint.visual_changes.sharpening}",
    ])

    # Typography Plan
    if blueprint.typography.add_text and blueprint.typography.headline:
        typo_text = f"Add bold text '{blueprint.typography.headline}'"
        if blueprint.typography.secondary_text:
            typo_text += f" with supporting text '{blueprint.typography.secondary_text}'"
        if blueprint.typography.placement:
            typo_text += f" positioned at {blueprint.typography.placement}"
        if blueprint.typography.style:
            typo_text += f" ({blueprint.typography.style})"
        sections.extend([
            "",
            "TYPOGRAPHY:",
            f"- {typo_text}.",
            "- Text must NEVER obscure or cover faces, hands, key actions, or critical vehicle parts.",
        ])
    else:
        sections.extend([
            "",
            "TYPOGRAPHY:",
            "- Do not add text overlay.",
        ])

    # Allowed Edits Summary
    allowed = blueprint.allowed_changes or [
        "Crop and reframe without removing Tier 1 critical visible assets",
        "De-emphasize or crop Tier 3 background clutter",
        "Natural exposure and contrast adjustment",
        "Natural color grading optimized for mobile",
        "Subtle background softening and depth separation",
    ]
    sections.extend([
        "",
        "ALLOWED EDITS:",
        *[f"- {a}" for a in allowed],
    ])

    # Forbidden Transformations
    forbidden = list(blueprint.forbidden_changes)
    default_forbidden = [
        "different faces or identities",
        "different people or bodies",
        "different vehicles or missing vehicle parts",
        "invented objects, props, or events",
        "replacing or recreating the original scene from scratch",
        "CGI, cartoon, or illustration appearance",
        "artificial rim lighting, glowing outlines, neon halos, or HDR artifacts",
        "arbitrary image rotation or tilt",
        "removing any Tier 1 immutable asset",
    ]
    for ft in list(blueprint.forbidden_transformations) + default_forbidden:
        if ft not in forbidden:
            forbidden.append(ft)

    sections.extend([
        "",
        "FORBIDDEN (DO NOT DO):",
        *[f"- {f}" for f in forbidden],
        "",
        "OUTPUT SPECIFICATION: 16:9 aspect ratio, photorealistic YouTube thumbnail. Enhance the original photograph's presentation while preserving 100% of authentic real subjects.",
    ])

    return "\n".join(sections)


def _repair_truncated_json(text: str) -> list[str]:
    """
    Attempt to repair JSON that was truncated during output generation (e.g. unclosed string or unclosed braces).
    """
    repaired = []
    trimmed = text.strip()

    # 1. Unclosed gemini_prompt string at the end -> close string and brace
    if '"gemini_prompt"' in trimmed and not trimmed.endswith("}"):
        repaired.append(trimmed + '"\n}')
        repaired.append(re.sub(r',\s*"gemini_prompt"\s*:\s*"[^"]*$', '\n}', trimmed))

    # 2. General unclosed brace
    open_braces = trimmed.count("{")
    close_braces = trimmed.count("}")
    if open_braces > close_braces:
        diff = open_braces - close_braces
        repaired.append(trimmed + ('\n}' * diff))
        repaired.append(trimmed + '"' + ('\n}' * diff))

    return repaired


def _find_json_candidates(text: str) -> list[str]:
    """
    Extract candidate JSON strings from model output.
    """
    candidates: list[str] = []

    # 1. Look for markdown code blocks (```json ... ``` or ``` ... ```)
    code_block_pattern = re.compile(r"```(?:json)?\s*\n?([\s\S]*?)\n?```", re.IGNORECASE)
    for match in code_block_pattern.finditer(text):
        candidate = match.group(1).strip()
        if candidate.startswith("{") and candidate.endswith("}"):
            candidates.append(candidate)
        for rep in _repair_truncated_json(candidate):
            if rep not in candidates:
                candidates.append(rep)

    # 2. Outer curly braces extraction
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace:last_brace + 1].strip()
        if candidate not in candidates:
            candidates.append(candidate)

    # 3. If no closing brace or unclosed JSON starting at first brace
    if first_brace != -1:
        partial = text[first_brace:].strip()
        for rep in _repair_truncated_json(partial):
            if rep not in candidates:
                candidates.append(rep)

    # 4. Raw trimmed text if not already included
    trimmed = text.strip()
    if trimmed not in candidates:
        candidates.append(trimmed)
    for rep in _repair_truncated_json(trimmed):
        if rep not in candidates:
            candidates.append(rep)

    return candidates


def extract_redesign_blueprint(
    raw_text: str,
) -> Tuple[bool, Optional[RedesignBlueprint], Optional[str]]:
    """
    Validate and extract structured RedesignBlueprint from Qwen's response.

    Handles:
    - Raw JSON
    - Markdown code fences (```json ... ```)
    - Surrounding explanatory text
    - <think>...</think> reasoning blocks

    Validates all required fields using Pydantic. If gemini_prompt is omitted or empty,
    it is automatically compiled from the blueprint fields.

    Returns:
        (is_valid, blueprint_or_none, error_message)
    """
    if not raw_text or not isinstance(raw_text, str) or not raw_text.strip():
        return False, None, "Empty response returned from model"

    content = raw_text.strip()

    # Remove <think>...</think> reasoning blocks if present
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    if not content:
        return False, None, "Empty response returned from model after stripping think tags"

    candidates = _find_json_candidates(content)

    last_error = "No valid JSON object found in response"
    for cand in candidates:
        try:
            data = json.loads(cand)
            if not isinstance(data, dict):
                last_error = f"Expected JSON object (dict), got {type(data).__name__}"
                continue

            # Validate against Pydantic schema (including contradiction checks)
            blueprint = RedesignBlueprint.model_validate(data)

            # If gemini_prompt is missing or too short, compile it from the blueprint
            if not blueprint.gemini_prompt or len(blueprint.gemini_prompt.strip()) < QWEN_MIN_PROMPT_LENGTH:
                compiled = compile_gemini_prompt_from_blueprint(blueprint)
                blueprint = blueprint.model_copy(update={"gemini_prompt": compiled})

            if len(blueprint.gemini_prompt.strip()) < QWEN_MIN_PROMPT_LENGTH:
                return False, None, f"Compiled prompt is too short ({len(blueprint.gemini_prompt)} chars, min {QWEN_MIN_PROMPT_LENGTH})"

            return True, blueprint, None

        except json.JSONDecodeError as exc:
            last_error = f"JSON decode error: {exc}"
            continue
        except Exception as exc:
            last_error = f"Blueprint validation error: {exc}"
            continue

    return False, None, last_error


def extract_gemini_prompt(raw_text: str) -> Tuple[bool, str, Optional[str]]:
    """
    Validate and extract the clean Gemini prompt from Qwen's response.
    Supports both structured JSON redesign blueprint and legacy plain-text formats.

    Returns:
        (is_valid, prompt_or_clean_text, error_message)
    """
    if not raw_text or not isinstance(raw_text, str) or not raw_text.strip():
        return False, "", "Empty response returned from model"

    # 1. Try extracting structured blueprint first
    is_valid_bp, bp, bp_err = extract_redesign_blueprint(raw_text)
    if is_valid_bp and bp is not None:
        return True, bp.gemini_prompt, None

    # 2. Fallback: legacy text extraction
    content = raw_text.strip()
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()

    if content.startswith("```"):
        lines = content.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        content = "\n".join(lines).strip()

    if "GEMINI_PROMPT:" in content:
        prompt_text = content.split("GEMINI_PROMPT:", 1)[1].strip()
    else:
        prompt_text = content.strip()

    if prompt_text.startswith("```"):
        lines = prompt_text.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        prompt_text = "\n".join(lines).strip()

    if not prompt_text:
        return False, "", "Empty response returned from model"

    if len(prompt_text) < QWEN_MIN_PROMPT_LENGTH:
        return False, prompt_text, f"Prompt is too short ({len(prompt_text)} chars, min {QWEN_MIN_PROMPT_LENGTH})"

    return True, prompt_text, None


def save_prompt_package(
    package: GeminiPromptPackage,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
) -> Path:
    """
    Save GeminiPromptPackage to JSON atomically using temporary file replacement.
    """
    package_dir.mkdir(parents=True, exist_ok=True)
    filename = PROMPT_PACKAGE_FILENAME_TEMPLATE.format(video_id=package.video_id)
    dest_path = package_dir / filename
    tmp_path = dest_path.with_suffix(".tmp")

    try:
        tmp_path.write_text(package.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(dest_path)
        logger.debug("Persisted prompt package to {path}", path=dest_path)
        return dest_path
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        logger.warning("Failed to persist prompt package to {path}: {exc}", path=dest_path, exc=exc)
        raise


def load_cached_prompt_package(
    video_id: str,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    model_name: str = QWEN_MODEL_NAME,
    prompt_version: str = QWEN_PROMPT_VERSION,
) -> Optional[GeminiPromptPackage]:
    """
    Load cached GeminiPromptPackage if valid, matching model and version; returns None on miss or invalid.
    """
    clean_id = str(video_id).strip()
    if not clean_id:
        return None

    filename = PROMPT_PACKAGE_FILENAME_TEMPLATE.format(video_id=clean_id)
    dest_path = package_dir / filename

    if not dest_path.exists():
        return None

    try:
        content = dest_path.read_text(encoding="utf-8")
        cached = GeminiPromptPackage.model_validate_json(content)

        # Check version, model, status, and prompt validity
        if (
            cached.status == "success"
            and cached.gemini_prompt
            and len(cached.gemini_prompt) >= QWEN_MIN_PROMPT_LENGTH
            and cached.model == model_name
            and cached.prompt_version == prompt_version
        ):
            logger.debug("Cache hit for prompt package video_id={id}: {path}", id=clean_id, path=dest_path)
            return cached

        logger.info(
            "Cache invalidated for video_id={id} (version/model mismatch or error status)",
            id=clean_id,
        )
        return None
    except Exception as exc:
        logger.warning(
            "Corrupted cached prompt package for video_id={id}: {exc}",
            id=clean_id,
            exc=exc,
        )
        return None


# ---------------------------------------------------------------------------
# Public API: generate_gemini_prompt
# ---------------------------------------------------------------------------


def generate_gemini_prompt(
    thumbnail_path: Union[Path, str],
    video_title: str,
    video_description: Optional[str] = None,
    transcript: Optional[str] = None,
    metadata: Optional[VideoMetadata] = None,
    video_id: Optional[str] = None,
    model_name: str = QWEN_MODEL_NAME,
    prompt_version: str = QWEN_PROMPT_VERSION,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    timeout_seconds: float = QWEN_REQUEST_TIMEOUT_SECONDS,
) -> GeminiPromptPackage:
    """
    Generate a production-ready Gemini thumbnail redesign blueprint & prompt package using Qwen3-VL (Ollama).

    Guarantees outer safety boundary (never raises unhandled exceptions).
    """
    t_start = time.perf_counter()

    # Determine video ID
    vid = video_id
    if not vid and metadata:
        vid = metadata.video_id
    if not vid:
        p = Path(thumbnail_path)
        vid = p.stem

    clean_vid = str(vid or "unknown").strip()
    clean_title = (video_title or (metadata.title if metadata else "") or "").strip()
    thumb_path_obj = Path(thumbnail_path)
    created_now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # 1. Check cache first if not force_refresh
    if not force_refresh:
        cached = load_cached_prompt_package(
            video_id=clean_vid,
            package_dir=package_dir,
            model_name=model_name,
            prompt_version=prompt_version,
        )
        if cached is not None:
            return cached

    # 2. Validate input image existence & validity
    if not thumb_path_obj.exists() or not thumb_path_obj.is_file():
        err = f"Thumbnail image not found at path: {thumb_path_obj}"
        logger.error("[video_id={vid}] {err}", vid=clean_vid, err=err)
        return GeminiPromptPackage(
            video_id=clean_vid,
            thumbnail_path=str(thumb_path_obj),
            video_title=clean_title,
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt="",
            blueprint=None,
            created_at=created_now,
            status="error",
            error_message=err,
            duration_seconds=round(time.perf_counter() - t_start, 4),
        )

    try:
        image_bytes = thumb_path_obj.read_bytes()
        if len(image_bytes) < 100:
            raise ValueError(f"Image file is corrupt or too small ({len(image_bytes)} bytes)")
        image_base64 = base64.b64encode(image_bytes).decode("utf-8")
    except Exception as exc:
        err = f"Failed to read/encode thumbnail image: {exc}"
        logger.error("[video_id={vid}] {err}", vid=clean_vid, err=err)
        return GeminiPromptPackage(
            video_id=clean_vid,
            thumbnail_path=str(thumb_path_obj),
            video_title=clean_title,
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt="",
            blueprint=None,
            created_at=created_now,
            status="error",
            error_message=err,
            duration_seconds=round(time.perf_counter() - t_start, 4),
        )

    # 3. Check Ollama server & model availability
    is_available, avail_msg = check_ollama_availability(model_name)
    if not is_available:
        logger.error("[video_id={vid}] {err}", vid=clean_vid, err=avail_msg)
        return GeminiPromptPackage(
            video_id=clean_vid,
            thumbnail_path=str(thumb_path_obj),
            video_title=clean_title,
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt="",
            blueprint=None,
            created_at=created_now,
            status="error",
            error_message=avail_msg,
            duration_seconds=round(time.perf_counter() - t_start, 4),
        )

    # 4. Build user prompt from verified context
    user_prompt = build_qwen_user_prompt(
        video_title=clean_title,
        video_description=video_description or (metadata.description if metadata else None),
        transcript=transcript or (metadata.transcript if metadata else None),
        metadata=metadata,
    )

    logger.info(
        "Invoking Ollama {model} for video_id={vid} with thumbnail ({size} bytes)...",
        model=model_name,
        vid=clean_vid,
        size=len(image_bytes),
    )

    # 5. Execute multimodal inference with Ollama
    raw_content = ""
    try:
        response = ollama.chat(
            model=model_name,
            messages=[
                {
                    "role": "system",
                    "content": BLUEPRINT_SYSTEM_PROMPT,
                },
                {
                    "role": "user",
                    "content": user_prompt,
                    "images": [image_base64],
                },
            ],
            options={
                "num_predict": 2048,
                "temperature": 0.2,
            },
        )

        # Extract content
        if isinstance(response, dict):
            raw_content = response.get("message", {}).get("content", "")
        else:
            msg_obj = getattr(response, "message", None)
            raw_content = getattr(msg_obj, "content", "") if msg_obj else ""

    except Exception as exc:
        err = f"Ollama Qwen3-VL inference failed: {exc}"
        logger.error("[video_id={vid}] {err}", vid=clean_vid, err=err)
        return GeminiPromptPackage(
            video_id=clean_vid,
            thumbnail_path=str(thumb_path_obj),
            video_title=clean_title,
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt="",
            blueprint=None,
            created_at=created_now,
            status="error",
            error_message=err,
            duration_seconds=round(time.perf_counter() - t_start, 4),
        )

    # 6. Validate and extract the structured redesign blueprint
    is_valid, blueprint, val_err = extract_redesign_blueprint(raw_content)
    if not is_valid or blueprint is None:
        err = val_err or "Failed to extract valid redesign blueprint from Qwen response"
        logger.error("[video_id={vid}] {err}", vid=clean_vid, err=err)
        return GeminiPromptPackage(
            video_id=clean_vid,
            thumbnail_path=str(thumb_path_obj),
            video_title=clean_title,
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt="",
            blueprint=None,
            created_at=created_now,
            status="error",
            error_message=err,
            raw_response=raw_content,
            duration_seconds=round(time.perf_counter() - t_start, 4),
        )

    # 7. Construct successful package and save atomically
    elapsed = round(time.perf_counter() - t_start, 4)
    package = GeminiPromptPackage(
        video_id=clean_vid,
        thumbnail_path=str(thumb_path_obj),
        video_title=clean_title,
        model=model_name,
        prompt_version=prompt_version,
        gemini_prompt=blueprint.gemini_prompt,
        blueprint=blueprint,
        created_at=created_now,
        status="success",
        error_message=None,
        duration_seconds=elapsed,
        video_description=(video_description or (metadata.description if metadata else None)),
        has_transcript=bool(transcript or (metadata.transcript if metadata else False)),
        raw_response=raw_content,
    )

    try:
        save_prompt_package(package, package_dir=package_dir)
        logger.info(
            "Successfully generated and saved Gemini prompt package with redesign blueprint for video_id={vid} in {dur:.2f}s",
            vid=clean_vid,
            dur=elapsed,
        )
    except Exception as exc:
        logger.warning(
            "Failed to save prompt package for video_id={vid}: {exc}",
            vid=clean_vid,
            exc=exc,
        )

    return package


def process_qwen_prompt(
    thumb_data: ThumbnailData,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    model_name: str = QWEN_MODEL_NAME,
    prompt_version: str = QWEN_PROMPT_VERSION,
) -> GeminiPromptPackage:
    """
    Pipeline bridge method to generate Gemini prompt package with blueprint from M3 ThumbnailData.
    """
    if thumb_data is None or not isinstance(thumb_data, ThumbnailData):
        return GeminiPromptPackage(
            video_id="unknown",
            thumbnail_path="",
            video_title="",
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt="",
            blueprint=None,
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            status="error",
            error_message="ThumbnailData input is None or invalid",
        )

    meta = thumb_data.metadata
    return generate_gemini_prompt(
        thumbnail_path=thumb_data.thumbnail_path,
        video_title=meta.title,
        video_description=meta.description,
        transcript=meta.transcript,
        metadata=meta,
        video_id=meta.video_id,
        model_name=model_name,
        prompt_version=prompt_version,
        force_refresh=force_refresh,
        package_dir=package_dir,
    )
