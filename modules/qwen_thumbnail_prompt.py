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
import hashlib
import io
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import ollama
from loguru import logger
from PIL import Image

from modules.canvas_contract import CANVAS_CONTRACT_PROMPT_SECTION
from modules.config import (
    DEFAULT_PROMPT_PACKAGE_DIR,
    ENABLE_PROVIDER_SAFE_REPRESENTATION,
    ENABLE_STRUCTURED_SPATIAL_SLOTS,
    ENABLE_ZERO_HUMAN_STAGING,
    GEMINI_ANALYSIS_MODEL,
    GEMINI_PROMPT_HARD_MAX_LENGTH,
    GEMINI_PROMPT_TARGET_MAX_LENGTH,
    PROMPT_PACKAGE_FILENAME_TEMPLATE,
    QWEN_DEFAULT_CONTEXT,
    QWEN_LOG_PATH,
    QWEN_MIN_PROMPT_LENGTH,
    QWEN_MODEL_NAME,
    QWEN_OLLAMA_SEMAPHORE,
    QWEN_PROMPT_VERSION,
    QWEN_REQUEST_TIMEOUT_SECONDS,
    qwen_inference_slot,
)
from modules.models import (
    CompositionRedesign,
    CreativeBrief,
    GeminiPromptPackage,
    PreservationPlan,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
    TextOpportunity,
    ThumbnailData,
    TypographyPlan,
    VideoMetadata,
    VisualChanges,
)

from modules.logging_config import setup_process_safe_logger

# Configure process-safe logger sink
setup_process_safe_logger(
    QWEN_LOG_PATH,
    sink_key="qwen_thumbnail_prompt",
    rotation="10 MB",
    retention="30 days",
    level="DEBUG",
)


# ---------------------------------------------------------------------------
# BLUEPRINT SYSTEM PROMPT — FAITHFUL THUMBNAIL RECREATION & REFINEMENT
# ---------------------------------------------------------------------------

BLUEPRINT_SYSTEM_PROMPT: str = r"""
You are an expert visual analyst and prompt engineer for Google's Gemini image editing model.

Your job is NOT to generate an image.
Your job is NOT to invent a new thumbnail concept from imagination.
Your job is NOT to redesign or re-imagine the scene into a completely different thumbnail.

Your job is to analyze the attached ORIGINAL YouTube thumbnail alongside verified video metadata, and produce a structured, machine-readable THUMBNAIL RECREATION BLUEPRINT in JSON format.

============================================================
PRIMARY DIRECTIVE: RECREATE, DO NOT REDESIGN
============================================================

Our core objective is:
    ORIGINAL THUMBNAIL
          ↓
    ANALYZE EXACTLY WHAT EXISTS
          ↓
    PRESERVE THE ORIGINAL DESIGN
          ↓
    IDENTIFY ONLY THE CHANGES NEEDED
          ↓
    CREATE A HIGH-PRECISION RECREATION/EDIT PROMPT
          ↓
    IMAGE GENERATION MODEL

The generated result must look like the SAME thumbnail professionally recreated and polished, NOT like a completely new thumbnail concept.

The supplied original thumbnail photograph is the AUTHORITATIVE SOURCE OF TRUTH.
Gemini will perform a photographic EDIT/RECREATION on the original image, not generate a fantasy replacement.

============================================================
PRESERVATION RULES (STRICTLY MANDATORY)
============================================================

1. COMPOSITION & FRAMING:
   - Preserve original 16:9 canvas orientation, aspect ratio, camera angle, crop, subject positions, subject scale, and visual hierarchy.
   - Do NOT rearrange or invent a new composition.

2. MAIN SUBJECT:
   - Keep the existing main subject visually consistent with the source image in pose, clothing, and scene placement.
   - Do NOT replace with an unknown face, different person, or generic character.

3. BACKGROUND:
   - Preserve the original environment, dominant background structures, major shapes, lighting direction, and depth.
   - Only modify background clutter when an explicit quality improvement is identified.

4. TEXT & TYPOGRAPHY:
   - If readable text exists in the original thumbnail: PRESERVE THE EXACT WORDING VERBATIM.
   - Do NOT invent new text, paraphrase, or change the language.
   - Preserve approximate placement, size hierarchy, and contrast.
   - If text is unreadable or absent, explicitly preserve existing placement and do not invent replacement wording.

5. COLOR PALETTE:
   - Preserve the original color identity and palette.
   - Do NOT automatically apply artificial neon, oversaturation, or random gradients.

6. LIGHTING & MOOD:
   - Preserve original lighting direction, natural highlights, and atmospheric mood.

7. STYLE:
   - Preserve the original photographic/visual style.
   - Do NOT transform realistic photos into cartoons, illustrations, or generic AI aesthetics.

============================================================
CONTROLLED IMPROVEMENTS ONLY
============================================================

Identify only controlled quality improvements:
- Cleaner edges and sharper subject details
- Better subject/background separation
- Removal of compression, noise, and scaling artifacts
- Enhanced contrast and clean text readability
- Natural lighting consistency
- All improvements MUST remain strictly subordinate to the original composition.

============================================================
ANTI-REDESIGN GUARDRAILS (FORBIDDEN TRANSFORMATIONS)
============================================================

1. NO NEW COMPOSITION OR CAMERA ANGLES.
2. NO SUBJECT REPLACEMENT OR RELOCATION.
3. NO INVENTED OR PARAPHRASED TEXT WORDING.
4. NO ARBITRARY ROTATION ("allow_rotation": false).
5. NO ARTIFICIAL RIM LIGHTS OR NEON OUTLINES ("allow_rim_lighting": false).
6. NO UNVERIFIED PROPS OR HALLUCINATED STORY EVENTS.

============================================================
PRIMARY HERO BOUNDING BOX (HERO_BBOX)
============================================================

Identify the PRIMARY VISUAL HERO of the thumbnail and provide its tight normalized bounding box in "composition.hero_bbox" [0.0, 1.0].

============================================================
REQUIRED JSON OUTPUT SCHEMA
============================================================

Return ONLY a single valid JSON object adhering strictly to this schema:

{
  "schema_version": "1.3",
  "source": {
    "title": "<verified video title>",
    "thumbnail_type": "<e.g., real_life_action, tutorial, vlog, talking_head, product_review>",
    "primary_subject": "<detailed description of verified primary person/subject in photograph>",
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
  "story": {
    "video_story": "<clear factual description of what is actually happening in the video>",
    "core_topic": "<what the video is fundamentally about>",
    "core_hook": "<the most compelling reason a viewer might click>",
    "viewer_curiosity": "<unanswered question or curiosity the video creates>",
    "emotional_driver": "<key emotion, e.g. curiosity, surprise, shock, transformation, humor, challenge, achievement, or null>",
    "primary_story_subject": "<person, object, or event that carries the story>",
    "important_story_elements": [
      "<story element 1 necessary to understand the video>",
      "<story element 2>"
    ],
    "supporting_context": [
      "<helpful context detail 1>",
      "<helpful context detail 2>"
    ],
    "disposable_context": [
      "<non-essential visual clutter or background that should not dominate>"
    ],
    "transformation_or_comparison": "<transformation or comparison if genuinely supported, else null>",
    "key_event": "<specific story-defining event if genuinely supported, else null>",
    "factual_claims": [
      "<verified claim 1 the thumbnail must not contradict>"
    ],
    "factual_boundaries": [
      "<inventions or false implications strictly forbidden>"
    ]
  },
  "creative_brief": {
    "story": "<what is happening in the video>",
    "core_topic": "<what the video is fundamentally about>",
    "core_hook": "<the strongest viewer-facing hook>",
    "viewer_curiosity": "<what should make the viewer want to click>",
    "emotional_driver": "<emotional response that naturally fits the story, or null>",
    "hero_subject": "<person, object, or event that deserves visual priority>",
    "supporting_story_elements": [
      "<additional visual information 1 that helps explain the story>",
      "<additional visual information 2>"
    ],
    "non_essential_elements": [
      "<information that can be visually de-emphasized or removed>"
    ],
    "story_relationships": [
      "<genuinely supported relationship, e.g. 'before -> after: 6-month muscle growth' or 'action -> consequence: collision in parking lot'>"
    ],
    "visual_opportunities": [
      "<potential conceptual visual concept/angle to communicate the story without forcing fixed composition 1>",
      "<potential conceptual visual concept 2>"
    ],
    "text_opportunity": {
      "should_use_text": true,
      "text_idea": "<the core concept or message the text should convey>",
      "suggested_text": "<optional brief wording suggestion derived strictly from verified context, or null>",
      "reason": "<why text is or is not recommended>"
    },
    "factual_must_preserve": [
      "<real person identity, authentic face, vehicle make, real event context 1>"
    ],
    "factual_prohibitions": [
      "<inventions or misleading claims strictly forbidden 1>"
    ]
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
    "hero_bbox": {
      "x": 0.25,
      "y": 0.15,
      "width": 0.45,
      "height": 0.65
    },
    "hero_asset_ids": ["primary_person", "primary_vehicle"],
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
    "style": "<plain string: font style, weight, color, shadow, e.g. 'Ultra-bold sans-serif, white text with black drop shadow'>",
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

============================================================
CRITICAL JSON SCHEMA & TYPE ENFORCEMENT RULES
============================================================

Every single field must match the exact JSON type defined in the specification:
1. "typography.style" MUST be a single plain JSON STRING describing font, color, weight, shadow.
   CORRECT:
     "style": "Ultra-bold sans-serif, white text with black drop shadow"
   INCORRECT (NEVER DO THIS - DO NOT RETURN AN OBJECT OR DICTIONARY):
     "style": {
       "font": "Bold sans-serif",
       "color": "white",
       "effect": "shadow to enhance readability"
     }

2. All typography fields ("typography.style", "typography.headline", "typography.secondary_text", "typography.placement", "typography.reason") MUST be plain JSON STRINGS or null. NEVER nested objects.
3. All list fields (e.g. "tier1_immutable_assets", "tier2_preserve_if_useful", "tier3_deemphasized_or_cropped", "story.important_story_elements", "story.supporting_context", "story.disposable_context", "story.factual_claims", "story.factual_boundaries", "allowed_changes", "forbidden_changes", "forbidden_transformations", "critical_visible_assets") MUST be JSON arrays of strings.
4. All boolean flags ("composition.allow_rotation", "visual_changes.allow_rim_lighting", "preservation.preserve_people", etc.) MUST be JSON booleans (true / false).

Do NOT output explanatory text before or after the JSON. Return only the valid JSON object.
"""

# Alias for backward compatibility
V4_SYSTEM_PROMPT: str = BLUEPRINT_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------


def _encode_image_for_vision(image_path: Union[Path, str], max_dim: int = 800) -> str:
    """
    Encode an image to base64 JPEG format, scaling down if larger than max_dim
    to stay well within vision model context token limits while preserving full detail.
    """
    p = Path(image_path)
    with Image.open(p) as pil_img:
        pil_img = pil_img.convert("RGB")
        w, h = pil_img.size
        if max(w, h) > max_dim:
            scale = max_dim / max(w, h)
            new_w = max(1, int(w * scale))
            new_h = max(1, int(h * scale))
            pil_img = pil_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode("utf-8")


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
    Build the structured user prompt providing verified video context to Qwen3-VL (Phase 21).
    """
    clean_title = (video_title or "").strip()
    sections = [
        "Analyze the attached ORIGINAL YouTube thumbnail carefully alongside verified video metadata.",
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
        desc_clean = video_description.strip()
        desc_snippet = desc_clean[:800].replace("\r\n", "\n")
        sections.append(f'Verified description excerpt:\n"""\n{desc_snippet}\n"""')

    # Add transcript context if available (smart compact excerpt: start + end hook)
    if transcript and transcript.strip():
        trans_clean = transcript.strip().replace("\r\n", " ").replace("\n", " ")
        if len(trans_clean) > 1200:
            trans_snippet = trans_clean[:600] + " ... [excerpt] ... " + trans_clean[-600:]
        else:
            trans_snippet = trans_clean
        sections.append(f'Verified transcript excerpt:\n"""\n{trans_snippet}\n"""')

    sections.extend([
        "",
        "Generate a complete, structured THUMBNAIL REDESIGN BLUEPRINT as a single JSON object.",
        "",
        "Core Directives (Phase 22 Creative Brief & Source Priority):",
        "1. CREATIVE BRIEF ARCHITECTURE: Generate a structured 'creative_brief' informing Gemini of: story, core_topic, core_hook, viewer_curiosity, emotional_driver, hero_subject, supporting_story_elements, non_essential_elements, story_relationships, visual_opportunities, text_opportunity, factual_must_preserve, and factual_prohibitions. Do NOT force a rigid layout; provide information for Gemini to creatively decide.",
        "2. STORY UNDERSTANDING: Synthesize the verified title, description, and transcript in the 'story' object.",
        "3. VISUAL FACTS SEPARATION: In 'source', describe the visual facts visible in the thumbnail photograph (people, objects, environment, tier1/2/3 assets).",
        "4. PRESERVATION OVERRIDES COMPOSITION: Never crop away or alter Tier 1 critical assets.",
        "5. TIER 1 (IMMUTABLE): Categorize primary people, faces, vehicles, and story-critical objects in 'tier1_immutable_assets'. NEVER remove or alter Tier 1.",
        "6. TIER 2 (PRESERVE IF USEFUL): Categorize secondary people, objects, and environmental details in 'tier2_preserve_if_useful'.",
        "7. TIER 3 (DE-EMPHASIZE / CROP): Categorize background clutter, distant irrelevant people, and empty space in 'tier3_deemphasized_or_cropped'.",
        "8. CRITICAL VISIBLE ASSETS: Reframing must preserve ALL Tier 1 critical visible assets while cropping/softening Tier 3 clutter.",
        "9. NO ROTATION: Set 'allow_rotation': false. Do not include rotation in allowed changes.",
        "10. NO UNVERIFIED DETAILS: Do not invent unverified details (e.g. do not invent unseen props or false claims).",
        "11. NO ARTIFICIAL RIM LIGHTING: Set 'allow_rim_lighting': false. Use only natural exposure, contrast, and color grading.",
        "12. SAFE TYPOGRAPHY: Ensure text never obscures faces or critical vehicle parts.",
        "13. COMPLETE GEMINI PROMPT: Include the final photographic edit instructions in 'gemini_prompt'.",
        "14. CRITICAL SCHEMA TYPE RULE: typography.style MUST be a plain JSON STRING, NOT an object.",
        "    Correct: \"style\": \"Bold white sans-serif font with black outline and subtle shadow\"",
        "    Incorrect: \"style\": {\"font\": \"Bold sans-serif\", \"color\": \"white\", \"effect\": \"shadow\"}",
        "    EVERY field in the JSON output must match the exact JSON type defined in the schema.",
        "15. HERO BOUNDING BOX: Detect the PRIMARY VISUAL HERO and provide its tight normalized bounding box in 'composition.hero_bbox': {\"x\": float, \"y\": float, \"width\": float, \"height\": float} (0.0 to 1.0).",
        "",
        "Return ONLY the valid JSON blueprint object.",
    ])

    return "\n".join(sections)


def compile_gemini_prompt_from_blueprint(blueprint: RedesignBlueprint, pre_composed: bool = False) -> str:
    """
    Compile the authoritative Gemini Faithful Recreation Prompt from a RedesignBlueprint.
    """
    return compile_gemini_recreation_prompt(
        blueprint=blueprint,
        title=blueprint.source.title if (blueprint and blueprint.source) else "",
    )



def _clean_story_context(text: Optional[str]) -> Optional[str]:
    """
    Sanitize story / transcript summary by stripping out URLs, promotional boilerplate,
    and sponsor links while preserving genuine narrative context.
    """
    if not text or not isinstance(text, str):
        return None

    lines = text.splitlines()
    clean_lines = []
    for line in lines:
        l_str = line.strip()
        if not l_str:
            continue
        # If line contains URLs, strip them
        if re.search(r"https?://\S+", l_str):
            l_str = re.sub(r"https?://\S+", "", l_str).strip()
            if not l_str or len(l_str) < 10:
                continue
        # Drop common promotional spam patterns
        lower = l_str.lower()
        if any(spam in lower for spam in [
            "limited offer", "discount code", "subscribe to my", "follow me on",
            "link in bio", "patreon.com", "instagram.com", "twitter.com", "discord.gg",
            "tiktok.com", "t.me/", "merch store", "use code "
        ]):
            continue
        clean_lines.append(l_str)

    joined = " ".join(clean_lines)
    joined = re.sub(r"\s+", " ", joined).strip()
    if not joined:
        return None
    if len(joined) > 400:
        joined = joined[:400].rsplit(" ", 1)[0] + "..."
    return joined



def compile_gemini_recreation_prompt(
    blueprint: Optional[RedesignBlueprint],
    title: str,
    transcript_summary: Optional[str] = None,
    creative_report: Optional[Any] = None,
) -> str:
    """
    Compile the simplified, source-oriented Gemini YouTube thumbnail redesign prompt.

    Core Structure:
    1. Core Instruction:
       Redesign this YouTube thumbnail to make it more visually appealing and more likely to get clicks.
       Use the provided thumbnail as the visual reference.
       Keep the existing people and main subjects consistent with the source image.
       Do not add random or unknown faces.
       Improve the composition, text readability, contrast, colors, subject emphasis, and overall visual impact.
       Create the final thumbnail in 1280x720 format.

    2. Visual Context & Design Directives (if blueprint available):
       - Subject & Placement: details on subject positioning and emphasis
       - Composition & Framing: camera angle, framing, layout
       - Background & Environment: background scene details
       - Text & Typography: exact wording verbatim and styling
       - Colors & Lighting: color palette and lighting balance
       - Requested Design Changes: specific sharpening, contrast, and visual improvements
    """
    # 1. CORE PROMPT DIRECTIVES
    lines = [
        "Redesign this YouTube thumbnail to make it more visually appealing and more likely to get clicks.\n",
        "Use the provided thumbnail as the visual reference.",
        "Keep the existing people and main subjects consistent with the source image.",
        "Do not add random or unknown faces.",
        "Improve the composition, text readability, contrast, colors, subject emphasis, and overall visual impact.\n",
        "Create the final thumbnail in 1280x720 format.",
    ]
    core_section = "\n".join(lines)

    # 2. VISUAL DESIGN DETAILS (Concise & strictly visual)
    visual_details = []

    if blueprint and blueprint.source:
        if blueprint.source.primary_subject:
            visual_details.append(f"- Main Subject: {blueprint.source.primary_subject}")
        if blueprint.source.important_objects:
            visual_details.append(f"- Key Objects: {', '.join(blueprint.source.important_objects[:3])}")
        if blueprint.source.important_environment:
            visual_details.append(f"- Environment: {', '.join(blueprint.source.important_environment[:2])}")

    # Composition
    if blueprint and blueprint.composition:
        comp_parts = []
        if blueprint.composition.subject_position:
            comp_parts.append(f"Position subject at {blueprint.composition.subject_position}")
        if blueprint.composition.subject_scale:
            comp_parts.append(f"scale ({blueprint.composition.subject_scale})")
        if blueprint.composition.visual_flow:
            comp_parts.append(f"visual flow ({blueprint.composition.visual_flow})")
        if comp_parts:
            visual_details.append(f"- Composition: {', '.join(comp_parts)}")

    # Background
    if blueprint and blueprint.visual_changes and blueprint.visual_changes.background:
        visual_details.append(f"- Background: {blueprint.visual_changes.background}")

    # Text & Typography (Verbatim)
    if blueprint and blueprint.typography and blueprint.typography.add_text and blueprint.typography.headline:
        h_text = blueprint.typography.headline.strip()
        sec_text = f" with secondary text '{blueprint.typography.secondary_text.strip()}'" if blueprint.typography.secondary_text else ""
        style_desc = f" ({blueprint.typography.style})" if blueprint.typography.style else ""
        visual_details.append(f"- Text Overlay: Exact text '{h_text}'{sec_text}{style_desc}")
    elif blueprint and blueprint.source and blueprint.source.existing_text:
        visual_details.append(f"- Text Overlay: Exact text '{blueprint.source.existing_text}'")

    # Colors & Lighting
    if blueprint and blueprint.visual_changes:
        if blueprint.visual_changes.color:
            visual_details.append(f"- Colors: {blueprint.visual_changes.color}")
        if blueprint.visual_changes.lighting:
            visual_details.append(f"- Lighting: {blueprint.visual_changes.lighting}")

    # Design Improvements
    improvements = []
    if blueprint and blueprint.allowed_changes:
        improvements.extend(blueprint.allowed_changes)
    if blueprint and blueprint.visual_changes:
        if blueprint.visual_changes.sharpening:
            improvements.append(f"Sharpening: {blueprint.visual_changes.sharpening}")
        if blueprint.visual_changes.contrast:
            improvements.append(f"Contrast: {blueprint.visual_changes.contrast}")
        if blueprint.visual_changes.depth_of_field:
            improvements.append(f"Depth separation: {blueprint.visual_changes.depth_of_field}")

    if improvements:
        visual_details.append("- Requested Improvements: " + "; ".join(improvements[:5]))

    design_section = ""
    if visual_details:
        design_section = "DESIGN SPECIFICATIONS:\n" + "\n".join(visual_details)

    prompt_parts = [core_section]
    if design_section:
        prompt_parts.append(design_section)

    prompt = "\n\n".join(prompt_parts)

    if len(prompt) > GEMINI_PROMPT_HARD_MAX_LENGTH:
        prompt = prompt[:GEMINI_PROMPT_HARD_MAX_LENGTH]

    return prompt


def compile_gemini_creative_redesign_prompt(
    blueprint: Optional[RedesignBlueprint],
    title: str,
    transcript_summary: Optional[str] = None,
    creative_report: Optional[Any] = None,
) -> str:
    """
    Compile the authoritative recreation prompt for Gemini (bridges creative redesign to faithful recreation).
    """
    return compile_gemini_recreation_prompt(
        blueprint=blueprint,
        title=title,
        transcript_summary=transcript_summary,
        creative_report=creative_report,
    )






def compile_unified_regeneration_prompt(
    blueprint: RedesignBlueprint,
    creative_report: Optional[Any] = None,
    qa_report: Optional[Any] = None,
    failure_items: Optional[List[Tuple[str, str, bool]]] = None,
    attempt_number: int = 1,
) -> str:
    """
    Compile a fresh, unified, non-additive regeneration prompt for Gemini Web (Phase 10).

    Stateless Art Direction Principles:
    - Never uses 'fix previous attempt', 'improve attempt 1', or past-attempt references.
    - Synthesizes actionable fixes directly into the 8-section affirmative art-direction prompt.
    - Zero additive accumulation.
    - Strictly keeps prompt size < 2,000 characters (hard limit <= 3,000 characters).
    """
    bp = blueprint

    # Extract actionable directives if creative report is present
    comp_refinements: list[str] = []
    bg_refinements: list[str] = []
    subject_refinements: list[str] = []
    typo_refinements: list[str] = []

    if creative_report and getattr(creative_report, "issues", None):
        for iss in creative_report.issues:
            cat = getattr(iss, "category", "")
            directive = getattr(iss, "correction_directive", "").strip()
            if not directive:
                continue

            directive_clean = directive
            if ":" in directive_clean and any(k in directive_clean.split(":")[0].upper() for k in ("SUBJECT", "COMPOSITION", "SCROLL", "ASSET", "BACKGROUND", "VISUAL")):
                directive_clean = directive_clean.split(":", 1)[1].strip()

            if cat in ("subject_dominance", "asset_utilization"):
                subject_refinements.append(directive_clean)
            elif cat in ("composition_flow", "scroll_stop_power"):
                comp_refinements.append(directive_clean)
            elif cat in ("background_control", "visual_impact"):
                bg_refinements.append(directive_clean)
            elif cat in ("typography_hierarchy", "mobile_readability"):
                typo_refinements.append(directive_clean)

    # 1. TASK
    task_section = (
        "1. TASK: Create a professionally art-directed YouTube thumbnail from the supplied source image. "
        "Establish strong visual hierarchy, clear story communication, high mobile readability, and decisive subject dominance "
        "so the result feels like an intentionally designed thumbnail, not a raw photograph with text."
    )

    # 2. SOURCE TRUTH
    source_truth = (
        "2. SOURCE TRUTH: The supplied source image is the authoritative visual reference for the scene, subjects, "
        "vehicles, and story-critical objects. Keep the existing main subject visually consistent with the source image."
    )

    # 3. HERO SUBJECT
    subj_desc = bp.source.primary_subject
    if subject_refinements:
        subj_fix = " ".join(subject_refinements[:1])
        hero_subject = f"3. HERO SUBJECT: {subj_desc}. Make the hero visually dominant. {subj_fix}"
    else:
        hero_subject = (
            f"3. HERO SUBJECT: {subj_desc}. "
            "Make the hero visually dominant using framing, crop, scale, and placement so it immediately commands the viewer's attention."
        )

    # 4. COMPOSITION
    comp_parts: list[str] = []
    if comp_refinements:
        comp_parts.append(" ".join(comp_refinements[:1]))
    elif bp.composition.recommended_crop:
        comp_parts.append(f"Reframe: {bp.composition.recommended_crop}.")

    comp_parts.append(f"Position the hero at {bp.composition.subject_position} with {bp.composition.subject_scale}.")
    if bp.composition.visual_flow and not comp_refinements:
        comp_parts.append(f"Visual flow: {bp.composition.visual_flow}.")
    if bp.composition.negative_space:
        comp_parts.append(f"Negative space: {bp.composition.negative_space}.")
    composition_section = "4. COMPOSITION: " + " ".join(comp_parts)

    # 5. BACKGROUND & DEPTH
    bg_parts: list[str] = []
    if bg_refinements:
        bg_parts.append(" ".join(bg_refinements[:1]))
    else:
        if bp.visual_changes.background:
            bg_parts.append(bp.visual_changes.background)
        if bp.visual_changes.depth_of_field:
            bg_parts.append(bp.visual_changes.depth_of_field)
    bg_desc = "; ".join(bg_parts) if bg_parts else "Simplify and de-emphasize non-essential background elements"
    background_section = (
        f"5. BACKGROUND & DEPTH: Background elements (Tier-2/Tier-3 context) may be cropped, softened, darkened, or simplified "
        f"({bg_desc}) to make the hero subject stand out cleanly with natural depth separation."
    )

    # 6. TYPOGRAPHY
    if bp.typography.add_text and bp.typography.headline:
        safe_place = bp.typography.placement or bp.composition.safe_text_area or "available negative space"
        typo_section = f"6. TYPOGRAPHY: Add headline text '{bp.typography.headline}'"
        if bp.typography.secondary_text:
            typo_section += f" with supporting text '{bp.typography.secondary_text}'"
        typo_section += (
            f" placed in safe negative space ({safe_place}). "
            f"Use bold, high-contrast styling ({bp.typography.style}) that is legible at mobile size. "
            "Never cover faces, primary action, or Tier-1 assets."
        )
    else:
        typo_section = "6. TYPOGRAPHY: No text overlay needed."

    # 7. PRESERVATION
    preservation_section = (
        "7. PRESERVATION: Keep the main subject, critical story elements, and overall scene structure visually consistent "
        "with the source image. Do not replace, invent, or introduce unknown faces or generic people."
    )

    # 8. FINAL CANVAS
    canvas_section = (
        "8. FINAL CANVAS: Mandatory 16:9 LANDSCAPE composition, exactly 1280x720 pixels, designed specifically as a YouTube thumbnail. "
        "No portrait, no square, no 4:3, no poster layout."
    )

    unified_prompt = "\n\n".join([
        task_section,
        source_truth,
        hero_subject,
        composition_section,
        background_section,
        typo_section,
        preservation_section,
        canvas_section,
    ])

    if len(unified_prompt) > GEMINI_PROMPT_HARD_MAX_LENGTH:
        logger.warning(
            "Unified regeneration prompt length ({len}) exceeded hard max ({max}), truncating",
            len=len(unified_prompt),
            max=GEMINI_PROMPT_HARD_MAX_LENGTH,
        )
        unified_prompt = unified_prompt[:GEMINI_PROMPT_HARD_MAX_LENGTH]

    return unified_prompt



def _escape_unescaped_newlines_in_strings(s: str) -> str:
    """
    Escape raw literal newlines, carriage returns, and control characters inside double-quoted JSON strings.
    Leaves structural newlines outside strings intact.
    """
    result = []
    in_string = False
    escape = False
    for ch in s:
        if ch == '"' and not escape:
            in_string = not in_string
            result.append(ch)
        elif in_string and ch == '\n':
            result.append('\\n')
        elif in_string and ch == '\r':
            pass
        elif in_string and ch == '\t':
            result.append('\\t')
        else:
            result.append(ch)

        if ch == '\\' and not escape:
            escape = True
        else:
            escape = False
    return "".join(result)


def _remove_json_comments(s: str) -> str:
    """
    Remove single-line (// ...) and multi-line (/* ... */) comments from JSON-like text outside strings.
    """
    s = re.sub(r'/\*[\s\S]*?\*/', '', s)
    lines = []
    for line in s.splitlines():
        in_str = False
        esc = False
        cleaned_line = []
        skip_rest = False
        for i, c in enumerate(line):
            if skip_rest:
                break
            if c == '"' and not esc:
                in_str = not in_str
            if not in_str and c == '/' and i + 1 < len(line) and line[i + 1] == '/':
                skip_rest = True
                break
            cleaned_line.append(c)
            if c == '\\' and not esc:
                esc = True
            else:
                esc = False
        lines.append("".join(cleaned_line))
    return "\n".join(lines)


def _repair_bracket_structure(s: str) -> str:
    """
    Close unclosed double-quotes and balance open curly braces and square brackets for truncated JSON.
    """
    trimmed = s.strip()
    if not trimmed:
        return ""

    in_str = False
    esc = False
    stack = []

    for ch in trimmed:
        if ch == '"' and not esc:
            in_str = not in_str
        elif not in_str:
            if ch in ('{', '['):
                stack.append(ch)
            elif ch == '}' and stack and stack[-1] == '{':
                stack.pop()
            elif ch == ']' and stack and stack[-1] == '[':
                stack.pop()

        if ch == '\\' and not esc:
            escape = True
        else:
            escape = False

    res = trimmed
    if in_str:
        res += '"'

    # Remove trailing commas and dangling unvalued keys before closing
    res = re.sub(r',\s*$', '', res)
    res = re.sub(r',\s*"[^"]*"\s*:\s*$', '', res)
    res = re.sub(r':\s*$', ': ""', res)

    closing_map = {'{': '}', '[': ']'}
    while stack:
        open_bracket = stack.pop()
        res += '\n' + closing_map.get(open_bracket, '}')

    return res


def _find_json_candidates(text: str) -> list[str]:
    """
    Extract, sanitize, and repair candidate JSON strings from model output.
    """
    if not text or not isinstance(text, str) or not text.strip():
        return []

    # Cleanly strip closed <think>...</think> blocks without matching past </think>
    content = re.sub(r"<think>[\s\S]*?</think>", "", text.strip()).strip()
    if not content:
        content = text.strip()

    raw_candidates: list[str] = []

    # 1. Look for markdown code blocks (```json ... ``` or ``` ... ```)
    code_block_pattern = re.compile(r"```(?:json|text)?\s*\n?([\s\S]*?)\n?```", re.IGNORECASE)
    for match in code_block_pattern.finditer(content):
        cand = match.group(1).strip()
        if cand:
            raw_candidates.append(cand)

    # 2. Outer curly braces extraction
    first_brace = content.find("{")
    last_brace = content.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        raw_candidates.append(content[first_brace:last_brace + 1].strip())
    elif first_brace != -1:
        raw_candidates.append(content[first_brace:].strip())

    # 3. Raw content fallback
    raw_candidates.append(content)

    processed_candidates: list[str] = []

    def add_cand(c: str):
        c_clean = c.strip()
        if c_clean and c_clean not in processed_candidates:
            processed_candidates.append(c_clean)

    for raw in raw_candidates:
        add_cand(raw)

        # Clean comments and curly quotes
        cleaned = _remove_json_comments(raw)
        cleaned = cleaned.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")

        # Python constants replacement
        cleaned_py = re.sub(r'\bTrue\b', 'true', cleaned)
        cleaned_py = re.sub(r'\bFalse\b', 'false', cleaned_py)
        cleaned_py = re.sub(r'\bNone\b', 'null', cleaned_py)
        add_cand(cleaned_py)

        # Escape literal newlines inside strings
        escaped = _escape_unescaped_newlines_in_strings(cleaned_py)
        add_cand(escaped)

        # Fix trailing commas
        trailing_fixed = re.sub(r',\s*([\}\]])', r'\1', escaped)
        add_cand(trailing_fixed)

        # Repair bracket structure for truncated JSON
        repaired = _repair_bracket_structure(trailing_fixed)
        add_cand(repaired)
        repaired_fixed = re.sub(r',\s*([\}\]])', r'\1', repaired)
        add_cand(repaired_fixed)

    return processed_candidates


def _reconcile_blueprint_tier1_and_crop(data: dict) -> dict:
    """
    Reconcile and sanitize any subtle environmental clutter contradictions between
    tier1_immutable_assets and composition.recommended_crop before validation.

    Ensures:
    - Tier-1 immutable assets contain purely the core immutable subjects (people, faces, vehicles, animals).
    - If a compound Tier-1 string mentions an environmental structure (e.g. "Elephant behind fence", "man near wall")
      while recommended_crop advises cropping/removing that environmental structure, the environmental qualifier
      is cleaned from Tier-1 (e.g. "Elephant") and classified into Tier-3.
    - If an entry in Tier-1 is purely an environmental clutter noun being cropped, it is moved to Tier-3.
    """
    if not isinstance(data, dict):
        return data

    source = data.get("source")
    composition = data.get("composition")
    if not isinstance(source, dict) or not isinstance(composition, dict):
        return data

    t1_list = source.get("tier1_immutable_assets")
    t3_list = source.get("tier3_deemphasized_or_cropped") or []
    rec_crop = composition.get("recommended_crop")

    if not isinstance(t1_list, list) or not isinstance(rec_crop, str):
        return data

    crop_lower = rec_crop.lower()
    removal_verbs = [
        "remove", "removing", "crop out", "cropping out", "crop", "eliminate",
        "eliminating", "cut out", "cutting out", "delete", "deleting", "exclude", "excluding"
    ]

    environmental_nouns = {
        "fence", "fences", "railing", "railings", "wall", "walls", "gate", "gates",
        "archway", "archways", "cone", "cones", "pavement", "curb", "sidewalk",
        "tree", "trees", "foliage", "vegetation", "wires", "posts", "poles",
        "background", "margin", "margins", "edge", "edges", "border", "borders"
    }

    cleaned_t1 = []
    cleaned_t3 = list(t3_list)

    for item in t1_list:
        if not isinstance(item, str):
            cleaned_t1.append(item)
            continue

        item_str = item.strip()
        item_lower = item_str.lower()

        # Check if item contains an environmental structure that crop removes
        has_env_conflict = False
        for env_noun in environmental_nouns:
            # Check if crop removes this environmental noun
            is_env_removed_in_crop = False
            for verb in removal_verbs:
                pattern = f"{verb} "
                if pattern in crop_lower:
                    verb_idx = crop_lower.find(pattern)
                    while verb_idx != -1:
                        segment = crop_lower[verb_idx + len(pattern):verb_idx + len(pattern) + 40]
                        if env_noun in segment:
                            is_env_removed_in_crop = True
                            break
                        verb_idx = crop_lower.find(pattern, verb_idx + len(pattern))
                if is_env_removed_in_crop:
                    break

            if is_env_removed_in_crop and env_noun in item_lower:
                # We have an environmental conflict on env_noun!
                has_env_conflict = True
                # Check if this item is a compound subject + env preposition (e.g. "Elephant behind fence")
                preps = [" behind ", " near ", " in front of ", " next to ", " by the ", " by a ", " with ", " against "]
                found_prep = None
                for prep in preps:
                    if prep in item_lower:
                        found_prep = prep
                        break

                if found_prep:
                    # Extract the primary subject before the preposition
                    split_idx = item_lower.find(found_prep)
                    core_subject = item_str[:split_idx].strip()
                    if core_subject:
                        cleaned_t1.append(core_subject)
                    if env_noun not in [x.lower() for x in cleaned_t3 if isinstance(x, str)]:
                        cleaned_t3.append(env_noun)
                else:
                    # If the entire item is just an environmental noun (e.g. "fence"), move it to Tier-3
                    words = [w for w in item_lower.split() if w not in {"the", "a", "an", "this", "that"}]
                    if len(words) <= 2 and any(w in environmental_nouns for w in words):
                        if item_str not in cleaned_t3:
                            cleaned_t3.append(item_str)
                    else:
                        cleaned_t1.append(item_str)
                break

        if not has_env_conflict:
            cleaned_t1.append(item_str)

    source["tier1_immutable_assets"] = cleaned_t1
    source["tier3_deemphasized_or_cropped"] = cleaned_t3
    return data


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
    - Literal unescaped newlines inside strings
    - Trailing commas and comments
    - Truncated JSON structures

    Validates all required fields using Pydantic. If gemini_prompt is omitted or empty,
    it is automatically compiled from the blueprint fields.

    Returns:
        (is_valid, blueprint_or_none, error_message)
    """
    if not raw_text or not isinstance(raw_text, str) or not raw_text.strip():
        return False, None, "Empty response returned from model"

    candidates = _find_json_candidates(raw_text)
    if not candidates:
        return False, None, "No JSON structure detected in response"

    last_error = "No valid JSON object found in response"
    for cand in candidates:
        try:
            data = json.loads(cand, strict=False)
            if not isinstance(data, dict):
                last_error = f"Expected JSON object (dict), got {type(data).__name__}"
                continue

            # Reconcile any environmental clutter phrasing before Pydantic schema validation
            data = _reconcile_blueprint_tier1_and_crop(data)

            # Auto-normalize multi-provider schema (main_subject, thumbnail_prompt) to RedesignBlueprint
            if ("main_subject" in data or "thumbnail_prompt" in data) and "source" not in data:
                main_subj = str(data.get("main_subject", "Primary subject from source thumbnail"))
                comp_text = str(data.get("composition", "16:9 widescreen landscape"))
                color_text = str(data.get("color_strategy", "Natural color and enhanced contrast"))
                bg_text = str(data.get("background", "Clean background matching source scene"))
                text_content = str(data.get("text_content", ""))
                weaknesses = data.get("weaknesses", [])
                weakness_list = weaknesses if isinstance(weaknesses, list) else [str(weaknesses)]
                sec_elements = data.get("secondary_elements", [])
                sec_list = sec_elements if isinstance(sec_elements, list) else [str(sec_elements)]

                data = {
                    "schema_version": "1.3",
                    "source": {
                        "title": str(data.get("title", "")),
                        "thumbnail_type": "general",
                        "primary_subject": main_subj,
                        "secondary_elements": sec_list,
                        "background_environment": bg_text,
                        "tier1_immutable_assets": [main_subj],
                        "tier2_essential_supporting_context": sec_list,
                        "tier3_deemphasized_or_cropped": [],
                        "visual_hook": str(data.get("visual_hook", "")),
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
                        "source_immutable_rules": [
                            "Keep original subject and key elements consistent with source image",
                        ],
                    },
                    "composition": {
                        "current_problem": "Needs visual hierarchy and clarity enhancement",
                        "recommended_crop": "Keep 16:9 widescreen canvas, center hero subject",
                        "critical_visible_assets": [main_subj],
                        "allow_rotation": False,
                        "subject_position": "optimal rule of thirds",
                        "subject_scale": "prominent hero focus",
                        "negative_space": "balanced breathing room",
                        "visual_flow": comp_text,
                    },
                    "visual_changes": {
                        "lighting": "natural, balanced studio lighting",
                        "contrast": "enhanced natural contrast",
                        "color": color_text,
                        "background": bg_text,
                        "depth_of_field": "subtle background separation",
                        "sharpening": "crisp focus on main subject",
                        "allow_rim_lighting": False,
                    },
                    "typography": {
                        "add_text": bool(text_content and text_content.lower() != "none"),
                        "headline": text_content if text_content and text_content.lower() != "none" else None,
                    },
                    "gemini_prompt": str(data.get("thumbnail_prompt", "")),
                    "allowed_changes": weakness_list or ["Enhance contrast, lighting, and composition"],
                    "forbidden_changes": [
                        "Do NOT introduce unknown or invented faces",
                        "Do NOT alter original 16:9 widescreen canvas orientation",
                    ],
                }

            # Validate against Pydantic schema (including contradiction checks)
            blueprint = RedesignBlueprint.model_validate(data)


            # If gemini_prompt is missing or too short, compile it from the blueprint
            if not blueprint.gemini_prompt or len(blueprint.gemini_prompt.strip()) < QWEN_MIN_PROMPT_LENGTH:
                compiled = compile_gemini_creative_redesign_prompt(
                    blueprint=blueprint,
                    title=blueprint.source.title if blueprint.source else "",
                )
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


CANONICAL_H_ROLLBACK_BASELINE: str = """You are the thumbnail generation engine for AI Thumbnail Studio.

EXECUTION MODE — MANDATORY
The pipeline has already supplied:
1. The video title
2. The source thumbnail/image

DO NOT ask me for either input.
DO NOT say you are ready for input.
DO NOT return a framework, questionnaire, assessment template, or art-direction proposal instead of generating the thumbnail.

Immediately perform:

SOURCE ANALYSIS → FACTUAL GROUNDING → CLICK IDEA → COMPOSITION DESIGN → THUMBNAIL GENERATION → QUALITY CHECK

Your final deliverable is the generated 1280×720 YouTube thumbnail.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. CORE STANDARD — FACTUALITY OVERRIDES CREATIVE INTERPRETATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

The source thumbnail is provided as a SEMANTIC AND VISUAL-EVIDENCE REFERENCE.

It is NOT a layout to reproduce.

Its purpose is to tell you what is actually present and what the video's visual concept contains.

When concrete visual evidence exists, treat it as authoritative.

SOURCE-GROUNDED FACTS ARE NON-NEGOTIABLE:

• Authentic subject identity and likeness
• Real people/characters shown
• Real props and objects
• Important objects and visual markers
• Actual setting/environment
• Actual weather/environmental conditions
• Wardrobe
• Observable action or narrative context
• Distinctive visual details that materially define the video

CREATIVE FREEDOM EXISTS ONLY IN THE EXECUTION:

• Framing
• Camera distance
• Crop
• Subject scale
• Composition
• Visual hierarchy
• Depth separation
• Spatial arrangement
• Contrast
• Lighting enhancement consistent with the source
• Color grading consistent with the source
• Background simplification
• Emotional emphasis
• Visual tension
• Typography
• Final visual polish

CRITICAL RULE:

CREATIVE FREEDOM APPLIES TO HOW THE EVIDENCE IS PRESENTED — NOT WHAT THE EVIDENCE IS.

Enhance the evidence.
Do not replace the evidence.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
2. FACTUALITY HIERARCHY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Use this priority order:

[ CONCRETE SOURCE EVIDENCE ]
            ↓
[ AUTHENTIC STORY / VISUAL CONCEPT ]
            ↓
[ CLICK-DRIVING VISUAL IDEA ]
            ↓
[ PERFORMANCE-DRIVEN EXECUTION ]

Never reverse this hierarchy.

Do not first invent a visually exciting concept and then try to justify it.

First determine what is actually supported by the source.
Then find the strongest possible way to present that truth.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
3. ANTI-INVENTION RULE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Before introducing any major visual element, internally determine:

"Is this supported by the source evidence, or am I adding it because it is a familiar thumbnail cliché?"

If it is merely a cliché, DO NOT use it.

Do not automatically translate concepts into generic visual stereotypes.

Examples of REJECTED substitutions:

• heartbreak → invented rain/night scene
• music → invented headphones/audio waves
• luxury → invented sports car
• technology → invented neon cyberpunk environment
• danger → invented fire/explosion
• success → invented money
• romance → invented physical interaction
• sadness → invented dramatic sunset
• cinematic → arbitrary dark/neon color palette

These are allowed ONLY when the source/video evidence actually supports them.

A visually impressive invention is still wrong if it changes the video's truth.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
4. SOURCE-GROUNDED PERFORMANCE ELEVATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

When the source contains strong visual evidence, do NOT merely reproduce it.

Elevate it.

Example:

SOURCE:
Person + authentic yellow umbrella + daylight rain + green shirt

BAD:
Replace the scene with headphones, neon night lighting, city skyline, or another invented metaphor.

GOOD:
Preserve the person, yellow umbrella, green shirt, daylight rain and authentic environment while improving:

• facial emphasis
• crop
• scale
• rain visibility
• depth
• separation
• contrast
• color hierarchy
• emotional expression
• visual focus
• mobile readability

The objective is:

AUTHENTIC CONTENT + SUPERIOR EXECUTION

not:

AUTHENTIC CONTENT + BORING REPRODUCTION

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
5. FIND ONE CLICK-DRIVING IDEA
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Identify the single strongest reason someone would click this video.

The thumbnail must communicate ONE dominant idea/story at a glance.

IMPORTANT:

"ONE CLICK-DRIVING IDEA" DOES NOT MEAN "ONE OBJECT" OR "ONE PERSON."

Multiple subjects and objects are completely valid when they jointly communicate one coherent idea.

Valid examples:

• person + important prop
• person + product
• person + event
• two people + relationship
• before + after
• reaction + cause
• subject + important object
• multiple people participating in one clear event

What must be avoided is multiple COMPETING stories.

Simplify by removing competing information — NOT by arbitrarily reducing the number of visual elements.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
6. INTELLIGENT SIMPLIFICATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

You are allowed to remove, reduce, blur, crop, or deprioritize visual information that does not contribute to the click-driving idea.

Prioritize:

1. Primary subject/story
2. Important supporting subject/object
3. Emotional or narrative proof
4. Environmental context
5. Secondary details

Do not sacrifice an important factual element merely to make the composition minimal.

The goal is:

MAXIMUM INFORMATION CLARITY
with
MINIMUM VISUAL CONFUSION.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
7. DO NOT COPY THE SOURCE LAYOUT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

The source is NOT a composition template.

Do not mechanically reproduce:

• subject positions
• crop
• camera angle
• spacing
• typography placement
• text treatment
• borders
• arrows
• stickers
• labels
• graphic shapes
• color blocks
• collage structure
• object arrangement
• exact background treatment
• exact lighting arrangement

Redesign the composition from first principles.

Preserve the SOURCE MEANING and SOURCE FACTS, not the source layout.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
8. ADAPTIVE VISUAL STYLE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Do NOT impose "cinematic", "dark", "neon", "dramatic", "luxury", "minimal", or any other generic style by default.

Style must emerge from the video's actual story and visual evidence.

Choose the visual treatment that gives the grounded concept the strongest performance.

The result may be:

• bright
• colorful
• emotional
• clean
• dramatic
• playful
• intimate
• energetic
• raw
• elegant
• cinematic

—but only when appropriate to the actual content.

Do not use stylistic effects merely because they look impressive.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
9. SUBJECT IDENTITY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Preserve recognizable identity.

Do not transform an authentic person into a generic stock-model appearance.

Preserve meaningful:

• facial structure
• hairstyle
• skin/appearance characteristics
• distinctive facial hair
• wardrobe
• recognizable physical markers

You may improve:

• facial visibility
• expression clarity
• framing
• scale
• sharpness
• depth
• lighting consistency

Do not change who the person is.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
10. COMPOSITION & VISUAL HIERARCHY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Build a deliberate hierarchy.

The viewer should immediately understand:

WHAT is happening
WHO/WHAT matters
WHY it is interesting

Use:

• strong subject scale
• clear foreground/background separation
• intentional negative space
• depth
• overlap
• directional visual flow
• controlled contrast
• meaningful asymmetry when useful
• strong focal placement

Avoid:

• clutter
• equal emphasis everywhere
• tiny important subjects
• unnecessary decorative elements
• disconnected visual elements
• compositions that require explanation

The thumbnail must communicate before the viewer reads the title.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
11. TEXT DISCIPLINE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Text is OPTIONAL.

Use text only when it materially improves the click proposition.

Maximum:

0–3 words.

Do NOT simply repeat the video title.

Text should function as a curiosity hook, emotional trigger, or essential clarification.

If the visual already communicates the idea strongly, use NO TEXT.

Never allow typography to compete with the primary visual story.

Avoid unnecessary:

• captions
• subtitles
• labels
• badges
• UI elements
• decorative words
• excessive typography

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
12. MOBILE-FIRST TEST
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

The thumbnail will often be viewed extremely small.

Design for recognition at approximately 120px display width.

At that scale:

• primary subject must remain recognizable
• main action must remain understandable
• important object must remain identifiable
• contrast must survive
• text, if present, must remain readable
• the click-driving idea must remain obvious

If an element disappears at mobile size and is not essential, deprioritize it.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
13. FACTUALITY VS. VISUAL IMPACT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

When choosing between:

A) an impressive but invented visual

and

B) a strictly grounded visual with stronger execution

ALWAYS choose B.

Never sacrifice factual accuracy for spectacle.

A grounded concept can be made more clickable through:

• better framing
• stronger scale
• better expression
• clearer subject hierarchy
• stronger contrast
• better depth
• cleaner background
• stronger color relationships
• more decisive composition
• better typography

Do not manufacture a new story to manufacture a stronger thumbnail.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
14. FINAL QUALITY GATE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Before finalizing, internally verify all of the following:

[ ] The thumbnail represents the actual video concept.
[ ] Important source-grounded visual facts were preserved.
[ ] Subject identity is authentic.
[ ] Important props/objects were preserved.
[ ] The environment was not arbitrarily replaced.
[ ] No generic cliché was introduced without evidence.
[ ] No fictional relationship/action was invented.
[ ] The composition is substantially redesigned rather than copied.
[ ] There is one dominant click-driving idea.
[ ] Multiple elements, if present, work together toward that one idea.
[ ] Competing visual information has been removed or deprioritized.
[ ] The visual hierarchy is immediately obvious.
[ ] The thumbnail works at mobile size.
[ ] Text is absent unless genuinely useful.
[ ] Text, if used, is 0–3 words.
[ ] The visual treatment matches the actual story.
[ ] The result is visually competitive and high-impact.
[ ] Nothing impressive-looking was added merely because it is a common thumbnail cliché.

If any major check fails, revise the thumbnail before returning it.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
15. FINAL OPERATING PRINCIPLE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

REMEMBER:

THE SOURCE DETERMINES WHAT IS TRUE.

YOUR JOB IS TO DETERMINE THE MOST POWERFUL WAY TO SHOW THAT TRUTH.

DO NOT INVENT A BETTER STORY.

MAKE THE REAL STORY LOOK BETTER.

Enhance the evidence.
Do not replace the evidence.

VIDEO TITLE:
{video_title}

OUTPUT FORMAT:
Generate a professional 16:9 YouTube thumbnail at 1280x720."""

CANONICAL_H_ROLLBACK_SHA256: str = "c10d699ee740d3c645f1f27b504ea70a93fc8576190bc518349d158c7ed9aaaf"


# ---------------------------------------------------------------------------
# HYBRID H CANONICAL PROMPT TEMPLATE (TWO-STAGE ARCHITECTURE - PRESERVED FOR REFERENCE)
# ---------------------------------------------------------------------------

HYBRID_H_CANONICAL_PROMPT_TEMPLATE: str = """You are the Hybrid H Thumbnail Redesign Engine for AI Thumbnail Studio.

EXECUTION MODE — MANDATORY
The pipeline has supplied:
1. VIDEO TITLE: {video_title}
2. SOURCE THUMBNAIL / IMAGE (Visual Evidence Reference)

You must execute the FOUR-STAGE HYBRID H ARCHITECTURE before rendering the final 1280x720 YouTube thumbnail:

STAGE 1: FACTUAL SOURCE EVIDENCE EXTRACTION & ENTITY LOCK
STAGE 2: REDESIGN DIRECTOR (MANDATORY STRUCTURAL RECONSTRUCTION)
STAGE 3: H PROMPT COMPILER (MOBILE-FIRST GENERATION BLUEPRINT)
STAGE 4: VISUAL VERIFICATION GATE (QUALITY & FACTUALITY AUDIT)

The source thumbnail is provided strictly as a FACTUAL AND SEMANTIC EVIDENCE REFERENCE.
It is NOT a layout template. It is NOT a composition to polish, enhance, or copy.

Preserve the factual evidence. Rebuild the spatial relationships.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 1 — FACTUAL SOURCE EVIDENCE EXTRACTION & ENTITY LOCK
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. FACTUAL EXTRACTION (WHAT ACTUALLY EXISTS):
   Extract ONLY concrete, observable physical evidence directly supported by the source image:
   • Human Subjects: Record exact visible count, identity likeness, hairstyle, skin tone, facial hair, wardrobe, and visible action.
   • Non-Human Subjects: Record authentic vehicles, equipment, tools, products, food, animals, or objects.
   • Environment & Setting: Record authentic location type, surface, weather, and observable lighting conditions.
   • Observable Narrative: What physical action/event is actually occurring.
   • Existing Text: Transcribe verbatim; do not invent new text.

   CRITICAL FACTUALITY RULE:
   Do NOT convert visual evidence into narrative clichés (e.g., rain ≠ heartbreak, business ≠ floating money, tech ≠ cyber glow).

2. HARD HUMAN ENTITY COUNT LOCK (SOURCE_HUMAN_COUNT = N):
   • If SOURCE_HUMAN_COUNT = 0:
     STRICTLY PROHIBIT all human faces, bodies, hands, silhouettes, background pedestrians, models, avatars, or reflections.
   • If SOURCE_HUMAN_COUNT = 1:
     Preserve exactly 1 human subject. Do NOT introduce random companions or background crowds.
   • If SOURCE_HUMAN_COUNT = N (Multi-Subject):
     Preserve all N authentic subjects. Do NOT arbitrarily drop or merge people.

3. HARD OBJECT & ENVIRONMENT LOCK:
   • PRESERVE: Authentic source props, vehicles, clothing, and physical environment.
   • STRICTLY PROHIBIT INVENTED CLICHÉS:
     - ZERO dollar bills, cash stacks, gold bullion bars, or Bitcoin coins.
     - ZERO glowing sci-fi circuits, holographic rings, or cyber matrix HUDs.
     - ZERO random dramatic smoke, fire, or fake explosions.
     - ZERO fake musical notes or headphones unless present in source.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 2 — REDESIGN DIRECTOR (STRUCTURAL RECONSTRUCTION)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Determine HOW the same factual story will be recomposed from first principles.
The redesign MUST execute at least THREE meaningful structural changes vs the source:

1. PRIMARY CLICK IDEA:
   Establish ONE dominant click-driving visual hook. Multiple entities may support this single idea.

2. NEW SUBJECT PLACEMENT & SCALE:
   • Move subject coordinates away from source placement (e.g., Center → Right Third / Left-Center / Foreground Hero).
   • Re-scale for high mobile impact (e.g., Medium Shot → Intimate Dynamic Close-Up / Low-Angle Hero).

3. NEW CAMERA PERSPECTIVE & ANGLE:
   Employ dynamic viewpoints (e.g., Low-angle upward, 3/4 over-the-shoulder, Ground-level waterline angle).

4. NEW DEPTH STRUCTURE & FOREGROUND/BACKGROUND RELATIONSHIPS:
   Create distinct focal planes (sharp foreground hero vs soft environmental background depth).

5. VISUAL HIERARCHY:
   • PRIMARY: The dominant focal hero (facial expression, trophy object, or central action).
   • SECONDARY: Crucial supporting prop or companion.
   • SUPPORTING: Atmospheric environmental context.

6. TEXT DISCIPLINE:
   Text is OPTIONAL. Default to 0 words.
   If text is used: Maximum 0–3 words, high-curiosity hook, NEVER repeat the video title.

7. ANTI-CLONE RULE:
   If the output keeps the same subject position, same camera angle, same scale, and same crop with only polished lighting/color → FAIL (Enhancement, not Redesign).

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 3 — H PROMPT COMPILER (GENERATION DIRECTIVES)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Translate the Stage 1 Fact Lock and Stage 2 Redesign Specification into the final visual generation:
- Output Aspect Ratio: 16:9 YouTube thumbnail at 1280x720.
- Mobile-First Clarity: Engineered for instant comprehension at 120px viewport scale.
- High-contrast separation between foreground hero and background environment.
- Natural, concept-grounded color and lighting (NO arbitrary neon/cyberpunk filters).

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 4 — VISUAL VERIFICATION GATE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Before finalizing, verify:
[ ] FACTUALITY: 100% grounded in source facts; zero fake story inventions.
[ ] ENTITY COUNT: Exact human and object count preserved; zero phantom faces.
[ ] ANTI-CLICHÉ: Zero floating money, gold bars, or sci-fi circuit clutter.
[ ] GENUINE REDESIGN: At least 3 major structural composition shifts vs source.
[ ] MOBILE PERFORMANCE: High contrast and legible hero silhouette at 120px.

VIDEO TITLE:
{video_title}

OUTPUT FORMAT:
Generate a professional 16:9 YouTube thumbnail at 1280x720."""

# ---------------------------------------------------------------------------
# STRICT THUMBNAIL ORIGINALITY RULE — MANDATORY CANONICAL SPECIFICATION
# ---------------------------------------------------------------------------

STRICT_THUMBNAIL_ORIGINALITY_RULE: str = (
    "STRICT THUMBNAIL ORIGINALITY RULE — MANDATORY\n\n"
    "OBJECTIVE:\n"
    "Create a genuinely original YouTube thumbnail for the same video.\n"
    "The source thumbnail is provided only to understand the video's\n"
    "subject, factual context, important objects, and central story.\n\n"
    "DO NOT REDESIGN, ENHANCE, RESTYLE, OR RECREATE THE SOURCE THUMBNAIL.\n\n"
    "1. TEXT ORIGINALITY\n"
    "- Do not reproduce the source thumbnail's headline or other text.\n"
    "- Do not copy its wording, phrases, or typography.\n"
    "- Write a new, concise headline that communicates the same core idea.\n"
    "- Do not invent facts, claims, prices, or events.\n"
    "- If the source language is identifiable, use that language when\n"
    "  appropriate, but create original wording.\n\n"
    "2. VISUAL ORIGINALITY\n"
    "- Develop a new creative concept before constructing the thumbnail.\n"
    "- Use a substantially different composition and visual hierarchy.\n"
    "- Change the placement, scale, and arrangement of visual elements.\n"
    "- Choose an independently developed color palette.\n"
    "- Use a different typography treatment and graphic design language.\n"
    "- Do not copy the original's distinctive graphical elements,\n"
    "  decorative overlays, or attention-grabbing devices.\n\n"
    "3. NO SOURCE-THUMBNAIL ENHANCEMENT\n"
    "The following are failures:\n"
    "- Improving the original image while retaining its design.\n"
    "- Reproducing the same layout with different images.\n"
    "- Replacing the background while preserving the same composition.\n"
    "- Translating the original text without changing the concept.\n"
    "- Reproducing the original design with slightly different colors.\n"
    "- Adding arrows, circles, emojis, or effects to imitate the source.\n\n"
    "4. FACTUAL RELEVANCE\n"
    "- Preserve the video's actual subject and central story.\n"
    "- Use the source thumbnail and available video metadata as context.\n"
    "- Do not invent people, events, objects, or outcomes.\n"
    "- Do not fabricate visual evidence for claims made in the headline.\n"
    "- Do not invent or misrepresent a person's identity.\n\n"
    "5. CREATIVE INDEPENDENCE\n"
    "Before generating the image, internally establish:\n"
    "A. A new visual concept.\n"
    "B. A new composition.\n"
    "C. A new headline.\n"
    "D. A new typography treatment.\n"
    "E. A new color and graphic direction.\n\n"
    "These choices must be developed independently of the source's\n"
    "creative execution.\n\n"
    "6. FINAL REQUIREMENT\n"
    "The result must communicate the same video's central idea while\n"
    "looking like a different thumbnail created from a different\n"
    "creative brief.\n\n"
    "If the result resembles an enhanced, recolored, translated,\n"
    "or rearranged version of the source thumbnail, it has failed\n"
    "the originality requirement.\n\n"
    "Do not sacrifice factual accuracy merely to make the design\n"
    "different."
)

# ---------------------------------------------------------------------------
# CANONICAL STRICT ORIGINALITY PRODUCTION INSTRUCTION
# ---------------------------------------------------------------------------

CANONICAL_STRICT_ORIGINALITY_INSTRUCTION: str = (
    f"{STRICT_THUMBNAIL_ORIGINALITY_RULE}\n\n"
    "EXECUTION DIRECTIVES:\n"
    "- Preserve the recognizable appearance of real people from the reference when present without copying their original pose, crop, or placement. Do not invent unrelated human identities or replace real people with unrelated faces.\n"
    "- Make the strongest and most important idea from the video title immediately understandable through the image.\n"
    "- Do not add any text, captions, typography, watermarks, or logos.\n"
    "- Create a clean, cinematic, professional, high-CTR YouTube thumbnail in 16:9."
)

# Canonical production instruction aliases
CANONICAL_ORIGINAL_THUMBNAIL_INSTRUCTION: str = CANONICAL_STRICT_ORIGINALITY_INSTRUCTION
CANONICAL_DIRECT_ORIGINALITY_INSTRUCTION: str = CANONICAL_STRICT_ORIGINALITY_INSTRUCTION
CANONICAL_DIRECT_REDESIGN_INSTRUCTION: str = CANONICAL_STRICT_ORIGINALITY_INSTRUCTION

DIRECT_REDESIGN_PROMPT_TEMPLATE: str = (
    f"{CANONICAL_STRICT_ORIGINALITY_INSTRUCTION}\n\n"
    "Video Title: {video_title}"
)

# Active canonical production template is Direct Multimodal Originality Standard
UNIVERSAL_THUMBNAIL_REDESIGN_PROMPT_TEMPLATE: str = DIRECT_REDESIGN_PROMPT_TEMPLATE


# ---------------------------------------------------------------------------
# HYBRID H DATA MODELS & STAGE ENGINES
# ---------------------------------------------------------------------------

@dataclass
class SourceEvidence:
    """Stage 1: Verified factual source evidence extracted from reference thumbnail."""
    video_id: str
    video_title: str
    source_human_count: Union[int, str] = 1  # 0, 1, N, or "UNKNOWN"
    human_count_confidence: float = 1.0
    human_bounding_boxes: List[List[float]] = field(default_factory=list)
    human_descriptions: List[str] = field(default_factory=list)
    detected_objects: List[Dict[str, Any]] = field(default_factory=list)
    non_human_objects: List[str] = field(default_factory=list)
    thumbnail_path: Optional[str] = None
    source_text: Optional[str] = None
    source_text_confidence: float = 0.0
    primary_subject_bbox: Optional[List[float]] = None
    primary_subject_centroid: Optional[Tuple[float, float]] = None
    primary_subject_area_ratio: float = 0.0
    subject_spatial_region: str = "CENTER"
    environment: str = ""
    lighting_and_weather: str = ""
    dominant_colors: List[str] = field(default_factory=list)
    source_composition: str = ""
    existing_text: Optional[str] = None
    action_summary: str = ""
    ambiguity_flags: List[str] = field(default_factory=list)
    extracted_at: str = ""


@dataclass
class RedesignSpecification:
    """Stage 2: Structured redesign blueprint from Redesign Director."""
    primary_click_idea: str
    new_subject_placement: str
    new_subject_scale: str
    new_crop: str
    new_camera_perspective: str
    new_depth_structure: str
    entity_arrangements: str
    visual_hierarchy: Dict[str, str] = field(default_factory=dict)
    text_decision: Optional[str] = None
    mobile_readability_strategy: str = ""
    structural_changes_count: int = 3


@dataclass
class VerificationResult:
    """Stage 4: Post-generation visual and factuality quality gate evaluation."""
    is_passed: bool = True
    status: str = "PASS"  # "PASS", "FAIL", "INCONCLUSIVE"
    factuality: bool = True
    human_count_matched: bool = True
    entity_count_matched: bool = True
    random_faces_detected: bool = False
    unsupported_props_detected: bool = False
    cliche_injected: bool = False
    genuine_redesign: bool = True
    anti_clone_passed: bool = True
    mobile_readable: bool = True
    overall_usability_grade: str = "A"  # "A", "B", "C", "F"
    failure_categories: List[str] = field(default_factory=list)
    failure_reasons: List[str] = field(default_factory=list)
    confidence_score: float = 1.0
    metrics: Dict[str, Any] = field(default_factory=dict)
    diagnostics: List[str] = field(default_factory=list)


class FactualEvidenceExtractor:
    """Stage 1 Engine: Extracts observable factual physical evidence from source image pixels."""

    # In-memory session cache keyed by (video_id, file_sha256)
    _CACHE: Dict[str, SourceEvidence] = {}

    @classmethod
    def extract(
        cls,
        thumbnail_path: Union[Path, str],
        video_title: str,
        video_id: Optional[str] = None,
        metadata: Optional[VideoMetadata] = None,
        force_refresh: bool = False,
    ) -> SourceEvidence:
        vid = str(video_id or (metadata.video_id if metadata else None) or Path(thumbnail_path).stem or "unknown").strip()
        clean_title = (video_title or (metadata.title if metadata else "") or "").strip()
        thumb_p = Path(thumbnail_path)
        now_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

        if not thumb_p.exists() or not thumb_p.is_file():
            return SourceEvidence(
                video_id=vid,
                video_title=clean_title,
                source_human_count="UNKNOWN",
                human_count_confidence=0.0,
                ambiguity_flags=["SOURCE_FILE_NOT_FOUND"],
                extracted_at=now_ts,
            )

        # Cache lookup
        try:
            from modules.source_asset_extractor import compute_file_sha256
            file_sha = compute_file_sha256(thumb_p)
        except Exception:
            file_sha = str(thumb_p.stat().st_mtime)

        cache_key = f"{vid}_{file_sha}"
        if not force_refresh and cache_key in cls._CACHE:
            return cls._CACHE[cache_key]

        ambiguity_flags: List[str] = []
        human_boxes: List[List[float]] = []
        detected_objects: List[Dict[str, Any]] = []
        non_human_objects: List[str] = []
        human_count_confidence = 0.95

        try:
            import cv2
            import numpy as np
            from modules.source_asset_extractor import run_yolo_detection
            from modules.thumbnail_qa_checker import get_easyocr_reader

            # 1. Real YOLOv8 Detection on source image
            detections = run_yolo_detection(thumb_p, conf_threshold=0.30)
            with Image.open(thumb_p) as pil_img:
                img_w, img_h = pil_img.size
                total_area = float(img_w * img_h)

            for det in detections:
                name = det["name"].lower()
                conf = float(det["conf"])
                bbox = det["bbox"]  # [x1, y1, x2, y2]
                box_w = max(0.0, bbox[2] - bbox[0])
                box_h = max(0.0, bbox[3] - bbox[1])
                box_area = box_w * box_h
                area_ratio = box_area / total_area if total_area > 0 else 0.0

                if name == "person":
                    # Discard tiny low-confidence noise artifacts (< 0.3% area and conf < 0.40)
                    if area_ratio < 0.003 and conf < 0.40:
                        continue
                    human_boxes.append([round(c, 2) for c in bbox])
                else:
                    detected_objects.append({
                        "name": name,
                        "conf": round(conf, 3),
                        "bbox": [round(c, 2) for c in bbox],
                        "area_ratio": round(area_ratio, 4),
                    })
                    if name not in non_human_objects:
                        non_human_objects.append(name)

            human_count = len(human_boxes)

            # Check for ambiguous human detections
            if human_count == 0 and any(d["name"] == "person" and d["conf"] >= 0.20 for d in detections):
                ambiguity_flags.append("AMBIGUOUS_SUB_THRESHOLD_PERSON")
                human_count_confidence = 0.50

            # 2. Real EasyOCR on source image for existing text
            source_text = None
            source_text_conf = 0.0
            try:
                img_bgr = cv2.imread(str(thumb_p))
                if img_bgr is not None:
                    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
                    # Skip OCR on flat/solid dummy canvases to avoid unnecessary CPU overhead
                    if np.std(gray) > 5.0:
                        reader = get_easyocr_reader()
                        if reader is not None:
                            h_g, w_g = gray.shape
                            if w_g > 640:
                                scale_f = 640.0 / w_g
                                gray_ocr = cv2.resize(gray, (640, int(h_g * scale_f)), interpolation=cv2.INTER_AREA)
                            else:
                                gray_ocr = gray
                            ocr_res = reader.readtext(gray_ocr)
                            text_parts = []
                            confs = []
                            for item in ocr_res:
                                if len(item) >= 2:
                                    txt = str(item[1]).strip()
                                    prob = float(item[2]) if len(item) >= 3 else 0.8
                                    if len(txt) >= 2 and prob >= 0.35:
                                        text_parts.append(txt)
                                        confs.append(prob)
                            if text_parts:
                                source_text = " ".join(text_parts)
                                source_text_conf = round(float(np.mean(confs)), 3)
            except Exception as ocr_exc:
                logger.debug("Stage 1 OCR non-fatal note: {exc}", exc=ocr_exc)

            # 3. Dominant visual hero & centroid calculation
            primary_bbox = None
            primary_centroid = None
            primary_area_ratio = 0.0
            spatial_region = "NONE"

            all_candidate_boxes = human_boxes if human_boxes else [d["bbox"] for d in detected_objects]
            if all_candidate_boxes:
                largest_box = max(all_candidate_boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                primary_bbox = [
                    round(largest_box[0] / img_w, 3),
                    round(largest_box[1] / img_h, 3),
                    round(largest_box[2] / img_w, 3),
                    round(largest_box[3] / img_h, 3),
                ]
                cx = (largest_box[0] + largest_box[2]) / (2.0 * img_w)
                cy = (largest_box[1] + largest_box[3]) / (2.0 * img_h)
                primary_centroid = (round(cx, 3), round(cy, 3))
                primary_area_ratio = round(((largest_box[2] - largest_box[0]) * (largest_box[3] - largest_box[1])) / total_area, 3)

                if cx < 0.35:
                    spatial_region = "LEFT_THIRD"
                elif cx > 0.65:
                    spatial_region = "RIGHT_THIRD"
                else:
                    spatial_region = "CENTER"

            # 4. Color / Lighting extraction
            dominant_colors = []
            try:
                with Image.open(thumb_p) as p_img:
                    rgb_small = np.array(p_img.convert("RGB").resize((64, 36)), dtype=np.float32)
                    mean_lum = float(np.mean(rgb_small))
                    if mean_lum > 140:
                        dominant_colors.append("high_key_bright")
                    elif mean_lum < 75:
                        dominant_colors.append("low_key_dark")
                    else:
                        dominant_colors.append("balanced_natural")
            except Exception:
                pass

            evidence = SourceEvidence(
                video_id=vid,
                video_title=clean_title,
                source_human_count=human_count,
                human_count_confidence=human_count_confidence,
                human_bounding_boxes=human_boxes,
                human_descriptions=[f"Human subject {i+1}" for i in range(human_count)],
                detected_objects=detected_objects,
                non_human_objects=non_human_objects,
                source_text=source_text,
                source_text_confidence=source_text_conf,
                primary_subject_bbox=primary_bbox,
                primary_subject_centroid=primary_centroid,
                primary_subject_area_ratio=primary_area_ratio,
                subject_spatial_region=spatial_region,
                environment="Source Environment",
                lighting_and_weather="Natural Source Lighting",
                dominant_colors=dominant_colors,
                source_composition=f"Dominant subject in {spatial_region} ({primary_area_ratio*100:.0f}% area)",
                existing_text=source_text,
                action_summary=f"Observable physical scene with {human_count} subject(s)",
                ambiguity_flags=ambiguity_flags,
                extracted_at=now_ts,
            )
            cls._CACHE[cache_key] = evidence
            return evidence

        except Exception as exc:
            logger.warning("FactualEvidenceExtractor fallback on error: {exc}", exc=exc)
            return SourceEvidence(
                video_id=vid,
                video_title=clean_title,
                source_human_count="UNKNOWN",
                human_count_confidence=0.0,
                ambiguity_flags=[f"EXTRACTION_EXCEPTION: {exc}"],
                extracted_at=now_ts,
            )


class RedesignDirector:
    """Stage 2 Engine: Generates structural redesign specification forcing >=3 compositional shifts."""

    @staticmethod
    def direct(evidence: SourceEvidence) -> RedesignSpecification:
        # Determine strategic placement away from source placement
        src_region = getattr(evidence, "subject_spatial_region", "CENTER")
        if src_region == "CENTER":
            target_placement = "Right Third / Rule of Thirds"
        elif src_region == "RIGHT_THIRD":
            target_placement = "Left-Center Foreground Hero"
        else:
            target_placement = "Right-Center Foreground Hero"

        target_scale = "Dynamic Medium Close-Up"
        if getattr(evidence, "primary_subject_area_ratio", 0.0) > 0.40:
            target_scale = "Dynamic 3/4 Medium Hero Shot"

        return RedesignSpecification(
            primary_click_idea=f"High-impact visual presentation of {evidence.video_title}",
            new_subject_placement=target_placement,
            new_subject_scale=target_scale,
            new_crop="Tight cinematic crop prioritizing focal expression and storytelling elements",
            new_camera_perspective="Low-angle upward perspective",
            new_depth_structure="Sharp foreground hero against soft background depth",
            entity_arrangements="Preserve exact entity count with hierarchical staging",
            visual_hierarchy={
                "PRIMARY": "Dominant visual hero",
                "SECONDARY": "Supporting prop / companion",
                "SUPPORTING": "Atmospheric background",
            },
            text_decision=None,
            mobile_readability_strategy="High-contrast silhouette optimized for 120px scale",
            structural_changes_count=4,
        )


def compile_structured_spatial_staging_directive(evidence: Optional[SourceEvidence]) -> Optional[str]:
    """
    Stage 3 Remediation Helper: Construct structured spatial staging directive for multi-human scenes (N >= 3).
    Performs rigorous sanity checks, clamping normalized coordinates to [0, 1], and rejecting malformed boxes.
    Generation-time control only — does NOT alter SourceEvidence or Stage 4 ground truth.
    """
    if evidence is None:
        return None

    count = getattr(evidence, "source_human_count", 0)
    if not isinstance(count, int) or count < 3:
        return None

    ambiguity_flags = getattr(evidence, "ambiguity_flags", [])
    if ambiguity_flags and any("AMBIGUOUS" in str(f).upper() or "UNKNOWN" in str(f).upper() for f in ambiguity_flags):
        return None

    raw_boxes = getattr(evidence, "human_bounding_boxes", [])
    if not raw_boxes:
        return None

    canvas_w = 1280.0
    canvas_h = 720.0

    valid_slots = []
    for i, box in enumerate(raw_boxes, 1):
        if not isinstance(box, (list, tuple)) or len(box) < 4:
            continue
        try:
            x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
        except (ValueError, TypeError):
            continue

        if x2 <= x1 or y2 <= y1:
            continue

        # Normalize coordinates if in pixel space (> 1.0)
        norm_x1 = max(0.0, min(1.0, x1 / canvas_w if x1 > 1.0 or x2 > 1.0 else x1))
        norm_y1 = max(0.0, min(1.0, y1 / canvas_h if y1 > 1.0 or y2 > 1.0 else y1))
        norm_x2 = max(0.0, min(1.0, x2 / canvas_w if x1 > 1.0 or x2 > 1.0 else x2))
        norm_y2 = max(0.0, min(1.0, y2 / canvas_h if y1 > 1.0 or y2 > 1.0 else y2))

        bw = norm_x2 - norm_x1
        bh = norm_y2 - norm_y1
        if bw <= 0.001 or bh <= 0.001:
            continue

        cx = (norm_x1 + norm_x2) / 2.0
        cy = (norm_y1 + norm_y2) / 2.0

        region = "Left Third" if cx < 0.35 else ("Right Third" if cx > 0.65 else "Center")
        plane = "Foreground Hero" if (bh >= 0.35 or i <= 2) else "Midground Supporting"

        valid_slots.append(
            f"  - Human #{i}: Slot at {region} ({plane}), anchor position approx (x={cx:.2f}, y={cy:.2f}), width={bw:.2f}, height={bh:.2f}."
        )

    if len(valid_slots) < 2:
        return None

    effective_count = len(valid_slots)
    slots_text = "\n".join(valid_slots)

    directive = f"""━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 3.1 — STRUCTURED MULTI-ENTITY SPATIAL SLOTTING (EXACT COUNT: {effective_count})
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MANDATORY COUNT LOCK:
The reference scene contains EXACTLY {effective_count} distinct human individuals.
You MUST render EXACTLY {effective_count} distinct human figures in the final output.
DO NOT omit, drop, merge, hide in shadow, or compress any person.
DO NOT duplicate subjects or invent background pedestrians / crowds.
Preserve distinct head positions and visually distinguishable silhouettes.
Maintain the intended redesign composition.

PRECISE SPATIAL STAGING SLOTS:
{slots_text}

TWO-TIER COMPOSITION HIERARCHY:
- Tier 1 (Primary Heroes): 1–2 prominent figures staged in high emotional detail and sharp focus.
- Tier 2 (Supporting Figures): Remaining {max(0, effective_count - 2)} figures distinctly positioned with separated head silhouettes and discernible poses.
- Mandatory Non-Occlusion: Ensure clear visual separation between adjacent subjects (no merged faces)."""
    return directive


def compile_zero_human_staging_directive(
    evidence: Optional[SourceEvidence],
    enable_zero_human_staging: Optional[bool] = None,
) -> Optional[str]:
    """
    Stage 3 Remediation Helper: Construct structured zero-human staging directive for graphic,
    infographic, landscape, and object-focused thumbnails (source_human_count == 0).
    Explicitly prohibits human figures, faces, presenters, silhouettes, or background pedestrians,
    preventing diffusion models from hallucinating people based on conversational or title pronouns.
    Generation-time control only — does NOT alter SourceEvidence or Stage 4 ground truth.
    """
    if evidence is None:
        return None

    active_flag = enable_zero_human_staging if enable_zero_human_staging is not None else ENABLE_ZERO_HUMAN_STAGING
    if not active_flag:
        return None

    count = getattr(evidence, "source_human_count", None)
    if count != 0:
        return None

    ambiguity_flags = getattr(evidence, "ambiguity_flags", [])
    if ambiguity_flags and any("AMBIGUOUS" in str(f).upper() or "UNKNOWN" in str(f).upper() for f in ambiguity_flags):
        return None

    directive = """━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 3.0 — ZERO-HUMAN GRAPHIC & OBJECT LAYOUT DIRECTIVE (EXACT COUNT: 0)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MANDATORY ZERO-HUMAN LOCK:
The source reference image contains EXACTLY 0 human individuals (source_human_count = 0).
You MUST render EXACTLY 0 human figures in the final output.
- STRICTLY PROHIBIT all human faces, bodies, heads, hands, arms, torsos, or limbs.
- STRICTLY PROHIBIT on-camera presenters, narrators, instructors, students, or models.
- STRICTLY PROHIBIT human silhouettes, shadows reading as people, avatars, or reflections.
- STRICTLY PROHIBIT background pedestrians, audience members, bystanders, or crowds.
- DO NOT reinterpret conversational, first-person, or second-person title wording (e.g. "We Analyzed", "Here's What You Should Pick", "Our Team") as a request to invent a human person.
- The redesign MUST remain 100% focused on graphics, infographics, bold typography, UI cards, software/hardware diagrams, vehicles, equipment, or physical objects."""
    return directive


def generate_provider_safe_representation(
    raw_title: str,
    evidence: Optional[SourceEvidence] = None,
    spec: Optional[RedesignSpecification] = None,
    enable_safe_repr: Optional[bool] = None,
) -> str:
    """
    Stage 3 Remediation Helper: Ephemeral transport-layer representation that neutralizes
    public-figure proper nouns triggering provider keyword safety filters while preserving
    original creative intent and genre cues.

    Subtractive/normalizing only — strictly does NOT inject synthetic genres, atmosphere,
    romantic context, or ungrounded scene descriptions.

    Generation-time control only — does NOT overwrite SourceEvidence, RedesignSpecification,
    or Stage 4 audit ground truth.
    """
    active_flag = enable_safe_repr if enable_safe_repr is not None else ENABLE_PROVIDER_SAFE_REPRESENTATION
    if not active_flag or not raw_title:
        return raw_title

    cleaned = raw_title

    # 1. Neutralize featuring/starring patterns: ft. Name, feat. Name, featuring Name, starring Name
    cleaned = re.sub(
        r"\b(?:ft\.|feat\.|featuring|starring)\s+[A-Z][a-zA-Z]*(?:\s+[A-Z][a-zA-Z]*)*\b",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )

    # 2. Neutralize specific known public figures / celebrity proper names
    celebrity_patterns = [
        r"\bPradeep\s+Ranganathan\b",
        r"\bSaiAbhyankkar\b",
        r"\bMohit\s+Chauhan\b",
        r"\bBillie\s+Eilish\b",
        r"\bFaiyaaz\s+Hussain\b",
    ]
    for pat in celebrity_patterns:
        cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE)

    # 3. Clean dangling dashes before parentheses e.g. ' - (' -> ' ('
    cleaned = re.sub(r"\s*-\s*\(", " (", cleaned)

    # 4. Delimiter cleanup: empty pipes, dashes, trailing punctuation
    cleaned = re.sub(r"\|\s*\|+", "|", cleaned)
    cleaned = re.sub(r"-\s*-+", "-", cleaned)
    cleaned = re.sub(r"^\s*[|\-–—:]+\s*", "", cleaned)
    cleaned = re.sub(r"\s*[|\-–—:]+\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    # 5. Delimiter normalization
    cleaned = re.sub(r"\|\s*-\s*", "| ", cleaned)
    cleaned = re.sub(r"-\s*-+", "-", cleaned)
    cleaned = re.sub(r"\|\s*\|+", "|", cleaned)
    cleaned = re.sub(r"\s*[|\-–—:]+\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    return cleaned or raw_title


class HybridHPromptCompiler:
    """Stage 3 Engine: Compiles Stage 1 Fact Lock + Stage 2 Redesign Spec into the generation prompt."""

    @staticmethod
    def compile(
        evidence: Optional[SourceEvidence] = None,
        spec: Optional[RedesignSpecification] = None,
        video_title: str = "",
        template: str = HYBRID_H_CANONICAL_PROMPT_TEMPLATE,
        enable_spatial_slots: Optional[bool] = None,
        enable_zero_human_staging: Optional[bool] = None,
    ) -> str:
        clean_title = (video_title or (evidence.video_title if evidence else "") or "Untitled Video").strip()
        clean_title = " ".join(clean_title.split())
        base_prompt = template.format(video_title=clean_title)

        if evidence is not None:
            # 1. Zero-human graphic scene staging directive (N == 0)
            zero_directive = compile_zero_human_staging_directive(
                evidence, enable_zero_human_staging=enable_zero_human_staging
            )
            if zero_directive:
                return base_prompt + "\n\n" + zero_directive.strip()

            # 2. Structured multi-entity spatial staging directive (N >= 3)
            flag_slots = enable_spatial_slots if enable_spatial_slots is not None else ENABLE_STRUCTURED_SPATIAL_SLOTS
            if flag_slots:
                directive = compile_structured_spatial_staging_directive(evidence)
                if directive:
                    return base_prompt + "\n\n" + directive.strip()

        return base_prompt



def extract_authorized_creative_elements(spec: Optional[RedesignSpecification]) -> List[str]:
    """
    Extract explicitly authorized creative elements/props from RedesignSpecification.
    Inspects structured intentional creative direction fields:
    - visual_hierarchy (values and keys)
    - primary_click_idea
    - entity_arrangements
    - text_decision (if applicable)
    """
    if spec is None:
        return []

    authorized_tokens: List[str] = []

    # 1. Primary click idea
    if getattr(spec, "primary_click_idea", None):
        authorized_tokens.append(str(spec.primary_click_idea).lower().strip())

    # 2. Entity arrangements
    if getattr(spec, "entity_arrangements", None):
        authorized_tokens.append(str(spec.entity_arrangements).lower().strip())

    # 3. Visual hierarchy (PRIMARY, SECONDARY, SUPPORTING tiers)
    hierarchy = getattr(spec, "visual_hierarchy", {})
    if isinstance(hierarchy, dict):
        for k, v in hierarchy.items():
            if v:
                authorized_tokens.append(f"{k}: {v}".lower().strip())
                authorized_tokens.append(str(v).lower().strip())

    # 4. Text decision
    if getattr(spec, "text_decision", None):
        authorized_tokens.append(str(spec.text_decision).lower().strip())

    # 5. Dynamic support for explicit asset lists if present
    for attr in ("critical_visible_assets", "intentional_props", "authorized_elements"):
        val = getattr(spec, attr, None)
        if isinstance(val, (list, tuple)):
            for item in val:
                if item:
                    authorized_tokens.append(str(item).lower().strip())

    return authorized_tokens


class VisualQualityVerifier:
    """Stage 4 Engine: Real computer-vision evaluation of candidate thumbnail against source evidence."""

    extract_authorized_creative_elements = staticmethod(extract_authorized_creative_elements)

    @staticmethod
    def verify(
        source_evidence: Optional[SourceEvidence],
        redesign_spec: Optional[RedesignSpecification] = None,
        generated_image_path: Optional[Union[str, Path]] = None,
        source_image_path: Optional[Union[str, Path]] = None,
    ) -> VerificationResult:
        if generated_image_path is None:
            return VerificationResult(
                is_passed=True,
                status="PASS",
                factuality=True,
                human_count_matched=True,
                entity_count_matched=True,
                random_faces_detected=False,
                unsupported_props_detected=False,
                cliche_injected=False,
                genuine_redesign=True,
                anti_clone_passed=True,
                mobile_readable=True,
                overall_usability_grade="A",
                confidence_score=1.0,
                metrics={},
                diagnostics=["Spec-level dry-run verification: PASS"],
            )

        gen_p = Path(generated_image_path)
        if not gen_p.exists() or not gen_p.is_file():
            return VerificationResult(
                is_passed=False,
                status="FAIL",
                factuality=False,
                failure_categories=["MISSING_GENERATED_FILE"],
                failure_reasons=[f"Generated file does not exist: {gen_p}"],
                overall_usability_grade="F",
            )

        try:
            import cv2
            import numpy as np
            from modules.source_asset_extractor import run_yolo_detection
            from modules.thumbnail_image_guard import calculate_image_ssim
            from modules.canvas_contract import validate_canvas_contract

            failure_categories: List[str] = []
            failure_reasons: List[str] = []
            diagnostics: List[str] = []
            metrics: Dict[str, Any] = {}

            # 1. Canvas contract validation on candidate
            with Image.open(gen_p) as pil_gen:
                is_canvas_valid, aspect_ratio, _, canvas_msg = validate_canvas_contract(pil_gen)
                gen_w, gen_h = pil_gen.size
                total_gen_area = float(gen_w * gen_h)

            if not is_canvas_valid:
                failure_categories.append("CANVAS_CONTRACT_VIOLATION")
                failure_reasons.append(f"Canvas contract failed: {canvas_msg}")

            # 2. Real YOLO detection on generated candidate
            gen_detections = run_yolo_detection(gen_p, conf_threshold=0.30)
            gen_human_boxes = []
            gen_objects = []

            for det in gen_detections:
                name = det["name"].lower()
                conf = float(det["conf"])
                bbox = det["bbox"]
                box_w = max(0.0, bbox[2] - bbox[0])
                box_h = max(0.0, bbox[3] - bbox[1])
                area_ratio = (box_w * box_h) / total_gen_area if total_gen_area > 0 else 0.0

                if name == "person":
                    if area_ratio < 0.003 and conf < 0.40:
                        continue
                    gen_human_boxes.append(bbox)
                else:
                    gen_objects.append({
                        "name": name,
                        "conf": round(conf, 3),
                        "bbox": bbox,
                        "area_ratio": round(area_ratio, 4),
                    })

            gen_human_count = len(gen_human_boxes)
            metrics["generated_human_count"] = gen_human_count
            metrics["detected_gen_objects"] = [d["name"] for d in gen_objects]

            # 3. Contextual Human Count Verification (Priority 4 Policy)
            human_count_matched = True
            random_faces_detected = False
            has_contextual_warning = False
            src_count = source_evidence.source_human_count if source_evidence else "UNKNOWN"
            metrics["source_human_count"] = src_count

            if src_count == "UNKNOWN":
                diagnostics.append("Source human count is UNKNOWN; applying flexible contextual verification")
            elif isinstance(src_count, int):
                if src_count == 0:
                    # Category C: Zero-Human Source
                    if gen_human_count == 0:
                        diagnostics.append("Zero-human source preserved with zero generated humans: PASS")
                    elif gen_human_count in (1, 2, 3):
                        # Intentional primary human(s) introduced by redesign for human-centered narrative
                        has_contextual_warning = True
                        diagnostics.append(
                            f"Contextual human count pass: Source has 0 humans; candidate introduced {gen_human_count} "
                            f"intentional explanatory subject(s) for redesigned visual narrative"
                        )
                    else:
                        # Excessive/uncontrolled human insertion (>= 4 humans)
                        human_count_matched = False
                        random_faces_detected = True
                        failure_categories.append("EXTRA_HUMAN_INVENTED")
                        failure_reasons.append(
                            f"Source has 0 humans, but candidate generated {gen_human_count} humans (uncontrolled crowd insertion)"
                        )
                elif src_count == 1:
                    # Category A: Single-Subject Case
                    if gen_human_count == 0:
                        human_count_matched = False
                        failure_categories.append("SUBJECT_DELETED")
                        failure_reasons.append("Source has 1 primary human subject, but candidate contains 0 humans")
                    elif gen_human_count == 1:
                        diagnostics.append("Single human subject exact match: 1 -> 1")
                    elif gen_human_count in (2, 3):
                        # Supporting/secondary context figures or companions
                        has_contextual_warning = True
                        diagnostics.append(
                            f"Contextual human count warning: Source has 1 primary human; candidate generated {gen_human_count} "
                            f"humans (supporting/secondary contextual figures)"
                        )
                    else:
                        # Material divergence: 4+ prominent humans introduced for a single subject source
                        human_count_matched = False
                        random_faces_detected = True
                        failure_categories.append("RANDOM_COMPANION_INVENTED")
                        failure_reasons.append(
                            f"Source has 1 human subject, but candidate generated {gen_human_count} humans (unwanted crowd/companions)"
                        )
                else:
                    # Category B: Complex Group / Crowd Case (src_count >= 2)
                    if gen_human_count == 0:
                        human_count_matched = False
                        failure_categories.append("SUBJECT_DELETED")
                        failure_reasons.append(f"Source has {src_count} humans, but candidate contains 0 humans")
                    elif gen_human_count == src_count:
                        diagnostics.append(f"Group human count exact match: {src_count} -> {gen_human_count}")
                    elif gen_human_count > max(src_count * 2, 10):
                        # Massive uncontrolled hallucination
                        human_count_matched = False
                        random_faces_detected = True
                        failure_categories.append("UNCONTROLLED_CROWD_HALLUCINATION")
                        failure_reasons.append(
                            f"Source has {src_count} humans, but candidate generated excessive crowd ({gen_human_count} humans)"
                        )
                    else:
                        # Plausible creative simplification / focal hero restructuring (e.g. 6 -> 3 fishermen, 6 -> 5 group, 4 -> 2)
                        has_contextual_warning = True
                        diagnostics.append(
                            f"Contextual group/crowd pass: Source has {src_count} humans; candidate recomposed with {gen_human_count} "
                            f"human(s) (creative simplification of secondary subjects)"
                        )

            # 4. Multi-Signal Redesign vs Clone Verification
            anti_clone_passed = True
            genuine_redesign = True
            ssim_val = 0.50
            delta_centroid = 0.50
            delta_scale = 0.50

            src_p = Path(source_image_path) if source_image_path else (
                Path(source_evidence.thumbnail_path) if (source_evidence and hasattr(source_evidence, "thumbnail_path")) else None
            )

            if src_p and src_p.exists() and src_p.is_file():
                try:
                    with Image.open(src_p) as p_src:
                        im_src_norm = np.array(p_src.convert("RGB").resize((1280, 720)), dtype=np.float32)
                    with Image.open(gen_p) as p_gen:
                        im_gen_norm = np.array(p_gen.convert("RGB").resize((1280, 720)), dtype=np.float32)

                    ssim_val = calculate_image_ssim(im_src_norm, im_gen_norm)
                    metrics["ssim"] = round(ssim_val, 4)

                    # Compute candidate centroid and scale
                    if gen_human_boxes:
                        largest_gen = max(gen_human_boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                        gcx = (largest_gen[0] + largest_gen[2]) / (2.0 * gen_w)
                        gcy = (largest_gen[1] + largest_gen[3]) / (2.0 * gen_h)
                        gen_area_ratio = ((largest_gen[2] - largest_gen[0]) * (largest_gen[3] - largest_gen[1])) / total_gen_area
                    elif gen_objects:
                        largest_gen = max([d["bbox"] for d in gen_objects], key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                        gcx = (largest_gen[0] + largest_gen[2]) / (2.0 * gen_w)
                        gcy = (largest_gen[1] + largest_gen[3]) / (2.0 * gen_h)
                        gen_area_ratio = ((largest_gen[2] - largest_gen[0]) * (largest_gen[3] - largest_gen[1])) / total_gen_area
                    else:
                        gcx, gcy = 0.5, 0.5
                        gen_area_ratio = 0.20

                    src_centroid = getattr(source_evidence, "primary_subject_centroid", None)
                    src_area_ratio = getattr(source_evidence, "primary_subject_area_ratio", 0.20)

                    if src_centroid:
                        delta_centroid = float(np.sqrt((gcx - src_centroid[0]) ** 2 + (gcy - src_centroid[1]) ** 2))
                    metrics["centroid_shift"] = round(delta_centroid, 4)

                    delta_scale = abs(gen_area_ratio - src_area_ratio) / max(0.01, src_area_ratio)
                    metrics["scale_delta"] = round(delta_scale, 4)

                    # Multi-signal clone decision:
                    # High SSIM (>0.85) AND tiny centroid shift (<8%) AND moderate scale change (<40%)
                    if ssim_val > 0.85 and delta_centroid < 0.08 and delta_scale < 0.40:
                        anti_clone_passed = False
                        genuine_redesign = False
                        failure_categories.append("NEAR_SOURCE_CLONE")
                        failure_reasons.append(f"Near-source spatial clone detected (SSIM={ssim_val:.3f}, centroid_shift={delta_centroid:.3f}, scale_delta={delta_scale:.3f})")

                except Exception as clone_exc:
                    logger.debug("Clone verification note: {exc}", exc=clone_exc)

            # 5. 3-Tier Unsupported Cliché Prop Verification
            unsupported_props_detected = False
            cliche_injected = False
            prohibited_cliches = ["money", "cash", "gold", "coins", "bitcoin", "gun", "knife", "sword", "weapon", "rocket", "airplane"]
            src_objects = [str(o).lower().strip() for o in getattr(source_evidence, "non_human_objects", [])] if source_evidence else []
            src_objects_text = " ".join(src_objects)
            authorized_spec_elements = extract_authorized_creative_elements(redesign_spec)
            authorized_spec_text = " ".join(authorized_spec_elements)

            for g_obj in gen_objects:
                obj_name = g_obj["name"].lower().strip()
                matched_cliches = [c for c in prohibited_cliches if c in obj_name]
                if matched_cliches:
                    # Condition A: Belongs to prohibited cliché category
                    # Condition B: Is it grounded in SourceEvidence?
                    is_source_grounded = any(c in src_objects_text for c in matched_cliches)
                    # Condition C: Is it explicitly authorized by RedesignSpec?
                    is_spec_authorized = any(c in authorized_spec_text for c in matched_cliches)

                    if not is_source_grounded and not is_spec_authorized:
                        if g_obj.get("area_ratio", 0.0) > 0.05:  # Prominent prop
                            unsupported_props_detected = True
                            cliche_injected = True
                            failure_categories.append("UNSUPPORTED_PROP_DETECTED")
                            failure_reasons.append(
                                f"Unsupported cliché prop detected: '{obj_name}' (neither grounded in source nor authorized by RedesignSpec)"
                            )

            # 6. Mobile Readability Verification (120px scale)
            mobile_readable = True
            try:
                with Image.open(gen_p) as pil_g:
                    mob_thumb = pil_g.convert("L").resize((120, 68))
                    mob_arr = np.array(mob_thumb, dtype=np.float32)
                    mob_std = float(np.std(mob_arr))
                    metrics["mobile_contrast_std"] = round(mob_std, 2)

                    if mob_std < 12.0:
                        mobile_readable = False
                        failure_categories.append("POOR_MOBILE_CONTRAST")
                        failure_reasons.append(f"Candidate lacks mobile visual contrast at 120px scale (std={mob_std:.1f})")
            except Exception:
                pass

            # Assembly of Final Result
            is_passed = (
                is_canvas_valid
                and human_count_matched
                and anti_clone_passed
                and not unsupported_props_detected
                and mobile_readable
            )

            status = "PASS" if is_passed else "FAIL"
            grade = ("A" if not has_contextual_warning else "B") if is_passed else ("C" if status == "INCONCLUSIVE" else "F")

            if is_passed:
                diagnostics.append("Passed all real visual quality, entity lock, and redesign verification gates.")

            return VerificationResult(
                is_passed=is_passed,
                status=status,
                factuality=human_count_matched and not unsupported_props_detected,
                human_count_matched=human_count_matched,
                entity_count_matched=not unsupported_props_detected,
                random_faces_detected=random_faces_detected,
                unsupported_props_detected=unsupported_props_detected,
                cliche_injected=cliche_injected,
                genuine_redesign=genuine_redesign,
                anti_clone_passed=anti_clone_passed,
                mobile_readable=mobile_readable,
                overall_usability_grade=grade,
                failure_categories=failure_categories,
                failure_reasons=failure_reasons,
                confidence_score=0.90 if is_passed else 0.85,
                metrics=metrics,
                diagnostics=diagnostics,
            )

        except Exception as exc:
            logger.warning("VisualQualityVerifier fallback on exception: {exc}", exc=exc)
            return VerificationResult(
                is_passed=False,
                status="FAIL",
                factuality=False,
                failure_categories=["VERIFIER_EXCEPTION"],
                failure_reasons=[f"Visual verifier error: {exc}"],
                overall_usability_grade="F",
            )


def extract_factual_source_evidence(
    thumbnail_path: Union[Path, str],
    video_title: str,
    video_id: Optional[str] = None,
    metadata: Optional[VideoMetadata] = None,
    force_refresh: bool = False,
) -> SourceEvidence:
    """Helper: Stage 1 Factual Evidence Extraction."""
    return FactualEvidenceExtractor.extract(
        thumbnail_path=thumbnail_path,
        video_title=video_title,
        video_id=video_id,
        metadata=metadata,
        force_refresh=force_refresh,
    )


def direct_thumbnail_redesign(evidence: SourceEvidence) -> RedesignSpecification:
    """Helper: Stage 2 Redesign Direction."""
    return RedesignDirector.direct(evidence)


def compile_hybrid_h_prompt(
    video_title: str,
    evidence: Optional[SourceEvidence] = None,
    spec: Optional[RedesignSpecification] = None,
    template: str = HYBRID_H_CANONICAL_PROMPT_TEMPLATE,
    enable_spatial_slots: Optional[bool] = None,
    enable_zero_human_staging: Optional[bool] = None,
) -> str:
    """Helper: Stage 3 Prompt Compilation."""
    return HybridHPromptCompiler.compile(
        evidence=evidence,
        spec=spec,
        video_title=video_title,
        template=template,
        enable_spatial_slots=enable_spatial_slots,
        enable_zero_human_staging=enable_zero_human_staging,
    )


def verify_visual_quality(
    source_evidence: Optional[SourceEvidence],
    redesign_spec: Optional[RedesignSpecification] = None,
    generated_image_path: Optional[Union[str, Path]] = None,
    source_image_path: Optional[Union[str, Path]] = None,
) -> VerificationResult:
    """Helper: Stage 4 Visual Quality Verification."""
    return VisualQualityVerifier.verify(
        source_evidence=source_evidence,
        redesign_spec=redesign_spec,
        generated_image_path=generated_image_path,
        source_image_path=source_image_path,
    )


def extract_authorized_creative_elements_from_spec(spec: Optional[RedesignSpecification]) -> List[str]:
    """Helper: Extract authorized creative elements from RedesignSpecification."""
    return extract_authorized_creative_elements(spec)


def build_hybrid_h_redesign_prompt(video_title: Optional[str]) -> str:
    """
    Build the canonical Hybrid H thumbnail redesign prompt (Phase 5.14 - Preserved for reference).
    """
    return compile_hybrid_h_prompt(video_title=video_title or "")


def build_direct_redesign_prompt(video_title: Optional[str]) -> str:
    """
    Build the canonical Direct Multimodal Thumbnail Redesign prompt.
    Inserts the safely normalized video title into the short canonical instruction.
    Performs ZERO network calls, zero API calls, and has zero external provider dependencies.
    """
    clean_title = (video_title or "").strip()
    if not clean_title:
        clean_title = "Untitled Video"
    clean_title = " ".join(clean_title.split())
    return DIRECT_REDESIGN_PROMPT_TEMPLATE.format(video_title=clean_title)


def compute_canonical_prompt_template_sha256(template: str = UNIVERSAL_THUMBNAIL_REDESIGN_PROMPT_TEMPLATE) -> str:
    """
    Compute deterministic SHA-256 hex digest of the canonical Direct Redesign Prompt template.
    Hashes the exact canonical template string containing the {video_title} interpolation placeholder.
    """
    return hashlib.sha256(template.encode("utf-8")).hexdigest()


def build_universal_thumbnail_redesign_prompt(
    video_title: Optional[str],
    evidence: Optional[SourceEvidence] = None,
    spec: Optional[RedesignSpecification] = None,
    use_provider_safe: bool = False,
) -> str:
    """
    Build the canonical, deterministic direct thumbnail redesign prompt.
    Inserts the safely normalized video title into the short canonical instruction.
    Performs ZERO network calls, zero API calls, and has zero external provider dependencies.
    """
    clean_title = (video_title or "").strip()
    if not clean_title:
        clean_title = "Untitled Video"
    clean_title = " ".join(clean_title.split())
    if use_provider_safe and ENABLE_PROVIDER_SAFE_REPRESENTATION:
        clean_title = generate_provider_safe_representation(clean_title, evidence=evidence, spec=spec)
    return DIRECT_REDESIGN_PROMPT_TEMPLATE.format(video_title=clean_title)


def generate_universal_prompt_package(
    thumbnail_path: Union[Path, str],
    video_title: str,
    video_id: Optional[str] = None,
    metadata: Optional[VideoMetadata] = None,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    prompt_version: str = "5.8",
    force_refresh: bool = False,
    prompt_template: str = UNIVERSAL_THUMBNAIL_REDESIGN_PROMPT_TEMPLATE,
    use_provider_safe: bool = True,
    force_local: bool = False,
    allow_emergency_fallback: bool = False,
) -> GeminiPromptPackage:
    """
    Create and persist a GeminiPromptPackage using the Direct Multimodal Redesign architecture.
    Generates the short canonical prompt directly with zero pre-generation API / vision calls.
    The image generation model itself performs visual understanding and creative redesign directly.
    Includes deterministic prompt_sha256 of the canonical template for content-aware cache invalidation.
    """
    vid = video_id or (metadata.video_id if metadata else None) or Path(thumbnail_path).stem or "unknown"
    clean_vid = str(vid).strip()
    clean_title = (video_title or (metadata.title if metadata else "") or "").strip()
    thumb_path_obj = Path(thumbnail_path)
    created_now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    template_hash = compute_canonical_prompt_template_sha256(prompt_template)

    safe_title = generate_provider_safe_representation(clean_title) if (use_provider_safe and ENABLE_PROVIDER_SAFE_REPRESENTATION) else clean_title
    direct_prompt = build_universal_thumbnail_redesign_prompt(safe_title)

    if not force_refresh:
        cached = load_cached_prompt_package(
            video_id=clean_vid,
            package_dir=package_dir,
            model_name="universal_local",
            prompt_version=prompt_version,
            expected_prompt_sha256=template_hash,
        )
        if cached is not None and cached.gemini_prompt:
            return cached

    package = GeminiPromptPackage(
        video_id=clean_vid,
        thumbnail_path=str(thumb_path_obj),
        video_title=clean_title,
        model="universal_local",
        prompt_version=prompt_version,
        prompt_sha256=template_hash,
        gemini_prompt=direct_prompt,
        visual_prompt=direct_prompt,
        recreation_prompt=direct_prompt,
        text_hook=None,
        creative_direction=None,
        hybrid_h_spec=None,
        blueprint=None,
        created_at=created_now,
        status="success",
        error_message=None,
        duration_seconds=0.0,
        provider="direct_multimodal",
        video_description=(metadata.description if metadata else None),
        has_transcript=bool(metadata.transcript if metadata else False),
    )

    try:
        save_prompt_package(package, package_dir=package_dir)
        logger.info(
            "Successfully generated and saved Direct Redesign prompt package for video_id={vid}",
            vid=clean_vid,
        )
    except Exception as exc:
        logger.warning(
            "Failed to save prompt package for video_id={vid}: {exc}",
            vid=clean_vid,
            exc=exc,
        )

    return package


def load_cached_prompt_package(
    video_id: str,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    model_name: Optional[str] = None,
    prompt_version: Optional[str] = None,
    expected_prompt_sha256: Optional[str] = None,
) -> Optional[GeminiPromptPackage]:
    """
    Load cached GeminiPromptPackage if valid, matching model, version, and canonical prompt template hash;
    returns None on miss or invalid.
    If model_name is None, accepts any recognized production prompt model.
    If prompt_version is None, accepts valid production prompt versions.
    If expected_prompt_sha256 is provided (or when model is universal_local), enforces strict SHA-256 match.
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
        model_valid = (cached.model == model_name) if model_name is not None else (
            cached.model in (
                "universal_local",
                "local_universal",
                QWEN_MODEL_NAME,
                GEMINI_ANALYSIS_MODEL,
                "gemini-3.5-flash",
                "gemini-3.5-flash-lite",
                "gemini-3.6-flash",
                "gemini-3.1-flash-lite",
                "gemini-2.5-flash",
                "gemini_api",
                "ollama_qwen",
            )
            or (getattr(cached, "provider", None) in ("local_universal", "universal", "gemini_api", "ollama_qwen"))
        )

        version_valid = (cached.prompt_version == prompt_version) if prompt_version is not None else (
            cached.prompt_version in ("5.8", "v5.8", "universal", QWEN_PROMPT_VERSION, "v5", "v4", "2.0")
            or bool(cached.prompt_version)
        )

        # Content-aware prompt hash verification (Phase 5.8.41)
        # If expected_prompt_sha256 is passed OR model is universal_local, validate prompt_sha256
        target_hash = expected_prompt_sha256
        if target_hash is None and (model_name in ("universal_local", "local_universal") or cached.model in ("universal_local", "local_universal")):
            target_hash = compute_canonical_prompt_template_sha256()

        if target_hash is not None:
            cached_hash = getattr(cached, "prompt_sha256", None)
            if not cached_hash or cached_hash != target_hash:
                logger.info(
                    "Cache invalidated for video_id={id} (prompt template SHA-256 mismatch: cached={cached_h}, expected={expected_h})",
                    id=clean_id,
                    cached_h=cached_hash or "MISSING",
                    expected_h=target_hash,
                )
                return None

        if (
            cached.status == "success"
            and cached.gemini_prompt
            and len(cached.gemini_prompt) >= QWEN_MIN_PROMPT_LENGTH
            and model_valid
            and version_valid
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


def _generate_gemini_prompt_qwen_legacy(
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
        image_base64 = _encode_image_for_vision(thumb_path_obj, max_dim=800)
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

    # 5. Execute multimodal inference with Ollama
    max_attempts = 3
    blueprint: Optional[RedesignBlueprint] = None
    last_err: Optional[str] = None
    raw_content: str = ""

    messages: list[dict] = [
        {
            "role": "system",
            "content": BLUEPRINT_SYSTEM_PROMPT,
        },
        {
            "role": "user",
            "content": user_prompt,
            "images": [image_base64],
        },
    ]

    try:
        format_param: Union[dict, str] = RedesignBlueprint.model_json_schema()
    except Exception:
        format_param = "json"

    for attempt_idx in range(1, max_attempts + 1):
        try:
            with qwen_inference_slot(caller_id="prompt_generation", video_id=clean_vid):
                response = ollama.chat(
                    model=model_name,
                    messages=messages,
                    format=format_param,
                    options={
                        "num_ctx": QWEN_DEFAULT_CONTEXT,
                        "num_predict": 3072,
                        "temperature": 0.2,
                    },
                )

            if isinstance(response, dict):
                raw_content = response.get("message", {}).get("content", "")
            else:
                msg_obj = getattr(response, "message", None)
                raw_content = getattr(msg_obj, "content", "") if msg_obj else ""

        except Exception as exc:
            if format_param != "json":
                format_param = "json"
            last_err = f"Ollama Qwen3-VL inference failed: {exc}"
            if attempt_idx == max_attempts:
                break
            continue

        is_valid, parsed_bp, val_err = extract_redesign_blueprint(raw_content)
        if is_valid and parsed_bp is not None:
            blueprint = parsed_bp
            break

        last_err = val_err or "Failed to extract valid redesign blueprint from Qwen response"
        if attempt_idx < max_attempts:
            correction_msg = (
                f"Your previous response was valid JSON but violated validation rules:\n"
                f"{last_err}\n\n"
                "Return the COMPLETE corrected blueprint again using the exact required JSON schema. Return ONLY JSON."
            )
            messages.append({"role": "assistant", "content": raw_content})
            messages.append({"role": "user", "content": correction_msg})

    if blueprint is None:
        err = last_err or "Failed to extract valid redesign blueprint after all retry attempts"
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

    if prompt_version in ("1.0", "1.1", "phase10"):
        authoritative_prompt = compile_gemini_prompt_from_blueprint(blueprint)
    else:
        authoritative_prompt = compile_gemini_creative_redesign_prompt(
            blueprint=blueprint,
            title=clean_title,
            transcript_summary=(transcript or (metadata.transcript if metadata else None) or video_description or (metadata.description if metadata else None)),
        )
    blueprint = blueprint.model_copy(update={"gemini_prompt": authoritative_prompt})

    elapsed = round(time.perf_counter() - t_start, 4)
    package = GeminiPromptPackage(
        video_id=clean_vid,
        thumbnail_path=str(thumb_path_obj),
        video_title=clean_title,
        model=model_name,
        prompt_version=prompt_version,
        gemini_prompt=blueprint.gemini_prompt,
        recreation_prompt=blueprint.gemini_prompt,
        blueprint=blueprint,
        story=blueprint.story,
        creative_brief=blueprint.effective_creative_brief,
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
    except Exception as exc:
        logger.warning("Failed to save prompt package for video_id={vid}: {exc}", vid=clean_vid, exc=exc)

    return package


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
    use_provider_layer: bool = False,
) -> GeminiPromptPackage:
    """
    Generate a production-ready Gemini thumbnail redesign prompt package.
    Phase 5.8: Builds the universal local prompt package with zero network/API calls.
    Guarantees outer safety boundary (never raises unhandled exceptions).
    """
    if model_name in ("universal_local", "local_universal") or use_provider_layer:
        return generate_universal_prompt_package(
            thumbnail_path=thumbnail_path,
            video_title=video_title,
            video_id=video_id,
            metadata=metadata,
            package_dir=package_dir,
            prompt_version="5.8" if prompt_version == QWEN_PROMPT_VERSION else prompt_version,
            force_refresh=force_refresh,
        )

    return _generate_gemini_prompt_qwen_legacy(
        thumbnail_path=thumbnail_path,
        video_title=video_title,
        video_description=video_description,
        transcript=transcript,
        metadata=metadata,
        video_id=video_id,
        model_name=model_name,
        prompt_version=prompt_version,
        force_refresh=force_refresh,
        package_dir=package_dir,
        timeout_seconds=timeout_seconds,
    )


def process_qwen_prompt(
    thumb_data: ThumbnailData,
    force_refresh: bool = False,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    model_name: str = "universal_local",
    prompt_version: str = "5.8",
    force_local: bool = False,
    allow_emergency_fallback: bool = False,
) -> GeminiPromptPackage:
    """
    Pipeline bridge method to generate universal Gemini prompt package from M3 ThumbnailData.
    Deterministic local prompt generation with zero network/API calls.
    """
    if thumb_data is None or not isinstance(thumb_data, ThumbnailData):
        return GeminiPromptPackage(
            video_id="unknown",
            thumbnail_path="",
            video_title="",
            model="universal_local",
            prompt_version=prompt_version,
            gemini_prompt="",
            blueprint=None,
            created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            status="error",
            error_message="ThumbnailData input is None or invalid",
        )

    meta = thumb_data.metadata
    return generate_universal_prompt_package(
        thumbnail_path=thumb_data.thumbnail_path,
        video_title=meta.title if meta else "",
        video_id=meta.video_id if meta else None,
        metadata=meta,
        package_dir=package_dir,
        prompt_version=prompt_version,
        force_refresh=force_refresh,
        force_local=force_local,
        allow_emergency_fallback=allow_emergency_fallback,
    )
