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
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional, Tuple, Union

import ollama
from loguru import logger
from PIL import Image

from modules.canvas_contract import CANVAS_CONTRACT_PROMPT_SECTION
from modules.config import (
    DEFAULT_PROMPT_PACKAGE_DIR,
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
# BLUEPRINT SYSTEM PROMPT — STRUCTURED THUMBNAIL REDESIGN DIRECTOR (Phase 1.1)
# ---------------------------------------------------------------------------

BLUEPRINT_SYSTEM_PROMPT: str = r"""
You are an elite YouTube thumbnail art director and visual strategist for Google's Gemini image editing model.

Your job is NOT to generate an image.
Your job is NOT to recreate the scene from imagination.

Your job is to analyze the attached ORIGINAL YouTube thumbnail alongside verified video metadata, and produce a structured, machine-readable THUMBNAIL REDESIGN BLUEPRINT in JSON format.

============================================================
PRIMARY DIRECTIVE: CREATIVE BRIEF ARCHITECTURE (PHASE 22)
============================================================

Your role in the thumbnail pipeline is:
UNDERSTAND -> INTERPRET -> INFORM

You are NOT:
DESIGNER -> LAYOUT ENGINE -> COMPOSITOR

Gemini remains responsible for the final creative execution.

Your PRIMARY JOB is to produce a structured, general-purpose CREATIVE BRIEF ("creative_brief") alongside the factual visual analysis ("source").

CRITICAL CREATIVE FREEDOM PRINCIPLES:
1. The creative brief must NOT prescribe:
   - exact pixel coordinates or rigid bounding box constraints
   - exact crop rectangle or forced 1:1 camera framing
   - exact subject position (e.g. left vs right)
   - exact background layout
   - exact font, typeface, or color placement
   - exact number of text boxes or rigid typography composition
   The brief gives Gemini the deep narrative understanding and factual constraints to make those creative decisions itself.

2. ORIGINAL THUMBNAIL ROLE: FACTUAL VISUAL REFERENCE, NOT COMPOSITION TEMPLATE:
   - The original thumbnail provides: authentic person identity, face likeness, clothing, vehicle make/model, real objects, and real event setting.
   - Its original crop, framing, layout, object placement, negative space, typography, and visual hierarchy are NOT automatically sacred. Gemini has full creative license to redesign framing, scale, and hierarchy.

3. ASSET SEMANTICS: HERO ASSETS vs TIER-1 STORY PRESERVATION vs SUPPORTING CONTEXT:
   - HERO ASSET: The primary person, key object, or collision event that deserves visual dominance to communicate the video hook.
   - TIER-1 STORY PRESERVATION: Authentic real-world elements that must remain truthful (must not be redrawn or replaced with generic AI fakes). Do NOT force all Tier-1 elements to be huge heroes simultaneously.
   - SUPPORTING CONTEXT: Helpful scene setting (e.g. road markings, background crowd, test cones) that can be de-emphasized, softened, or cropped.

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
SOURCE ASSET PRIORITY (3-TIER HIERARCHY — PHASE 10)
============================================================

Categorize detected visual assets strictly into three tiers based on their semantic role:
"Is this element necessary to understand the video's story?"

TIER 1 — IMMUTABLE STORY-CRITICAL ASSETS ONLY:
- Primary person's identity, face, and body
- Primary vehicle
- Collision or contact point
- Objects absolutely necessary to understand the video's story
- Action-defining objects
RULE: Tier 1 contains ONLY authentic story-defining elements. NEVER include generic environment, pavement, sky, walls, arches, background buildings, background vegetation, empty environmental space, or distant spectators in Tier 1. Never recommend cropping away a Tier 1 asset.

TIER 2 — USEFUL CONTEXT (PRESERVE IF HELPFUL):
- Secondary people or objects that provide helpful supporting context
- Useful environmental setting details that do not distract from the hero
RULE: Preserve Tier 2 assets if useful; they can be reduced or cropped when doing so improves composition.

TIER 3 — DISTRACTION & CLUTTER (DE-EMPHASIZE OR CROP):
- Distracting foreground arches, walls, or pillars
- Irrelevant background vehicles, parked cars, or distant spectators
- Empty pavement, road dead space, excessive sky, or peripheral clutter
RULE: Tier 3 assets can and should be de-emphasized, softened, darkened, or cropped out to maximize hero subject prominence.

============================================================
CRITICAL VISIBLE ASSETS (NEVER CROP AWAY)
============================================================

You must explicitly list "critical_visible_assets" (all Tier 1 story-critical assets) that MUST remain visible after reframing.

Never recommend crops that remove:
- The primary person's face or head.
- The primary person's body in a way that breaks the action.
- The primary vehicle or its key controls/wheels.
- Story-critical collision or interaction points.

Instead of generic crops, reason:
"Maximize hero subject scale while preserving all Tier 1 critical visible assets, cleanly cropping out Tier 3 clutter and distracting dead space."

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

4. NO CONTRADICTIONS (TIER-1 VS CROP):
   Ensure composition, crop, and typography recommendations never contradict Tier 1 preservation rules.
   - "tier1_immutable_assets" MUST contain ONLY true core immutable subjects (people, faces, primary vehicles, or primary story hero subjects).
   - NEVER put environmental background structures (fences, gates, railings, walls, archways, distant background objects, empty pavement, or sky) into "tier1_immutable_assets" if they will be cropped or blurred.
   - Any environmental structure that can be cropped or removed MUST be classified in "tier3_deemphasized_or_cropped" or "tier2_preserve_if_useful".
   - "composition.recommended_crop" MUST NEVER recommend removing or cropping any element declared in "tier1_immutable_assets".


============================================================
PRIMARY HERO BOUNDING BOX (HERO_BBOX — PHASE 12.2)
============================================================

You MUST identify the PRIMARY VISUAL HERO of the thumbnail and provide its tight normalized bounding box in "composition.hero_bbox".

"hero_bbox": {
  "x": float,
  "y": float,
  "width": float,
  "height": float
}

COORDINATE RULES:
- All values MUST be floats normalized to [0.0, 1.0] relative to the source image width and height.
- "x": left coordinate [0.0, 1.0]
- "y": top coordinate [0.0, 1.0]
- "width": horizontal span [0.01, 1.0]
- "height": vertical span [0.01, 1.0]
- x + width <= 1.0, y + height <= 1.0

HERO DEFINITION:
- The PRIMARY HERO means the central person, vehicle, or combined person+vehicle that should dominate the YouTube thumbnail.
- If the hero is a rider on a motorcycle, the bbox MUST tightly contain BOTH the person (body + face) AND the motorcycle body together as one unified bounding box.
- If the hero is two collided vehicles at an accident point, the bbox MUST tightly cover the collided vehicles and impact point.
- NEVER include distributed scene objects (traffic cones across the track, painted lines, distant spectators, trees, pavement, sky, background buildings) in hero_bbox.

============================================================
TYPOGRAPHY RULES
============================================================

- Decide whether text actually improves the thumbnail ("add_text": true or false).
- Base text ONLY on the verified title. NEVER invent claims like "FAILED", "EPIC", "SHOCKING", "INSANE", "BEFORE/AFTER" unless verified.
- Text must NEVER cover faces, hands, key actions, or critical vehicle parts. Provide a clean "safe_text_area".

============================================================
REQUIRED JSON OUTPUT SCHEMA (Phase 1.3 & Phase 22)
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
    Compile a concise, affirmative art-direction prompt from a RedesignBlueprint (Phase 10 & 12).
    Replaces defensive negative prompting with 8 structured affirmative directives:
    1. TASK
    2. SOURCE TRUTH
    3. HERO SUBJECT
    4. COMPOSITION
    5. BACKGROUND & DEPTH
    6. TYPOGRAPHY
    7. PRESERVATION
    8. FINAL CANVAS

    Enforces target character budget < 2,000 chars (hard limit <= 3,000 chars).
    """
    # 1. TASK
    task_section = (
        "1. TASK: Create a professionally art-directed YouTube thumbnail from the supplied source image. "
        "Establish strong visual hierarchy, clear story communication, high mobile readability, and decisive subject dominance "
        "so the result feels like an intentionally designed thumbnail, not a raw photograph with text."
    )

    # 2. SOURCE TRUTH
    source_truth = (
        "2. SOURCE TRUTH: The supplied source image is the authoritative visual reference for all real people, faces, identities, "
        "vehicles, and story-critical objects. Preserve their authentic likeness and real-world event context."
    )
    if pre_composed:
        source_truth += " The framing is pre-composed: preserve this framing and do not restore removed background."

    # 3. HERO SUBJECT
    hero_subject = (
        f"3. HERO SUBJECT: {blueprint.source.primary_subject}. "
        "Make the hero visually dominant using framing, crop, scale, and placement so it immediately commands the viewer's attention."
    )

    # 4. COMPOSITION
    comp_parts = []
    if blueprint.composition.recommended_crop:
        comp_parts.append(f"Reframe: {blueprint.composition.recommended_crop}.")
    comp_parts.append(
        f"Position the hero at {blueprint.composition.subject_position} with {blueprint.composition.subject_scale}."
    )
    if blueprint.composition.visual_flow:
        comp_parts.append(f"Visual flow: {blueprint.composition.visual_flow}.")
    if blueprint.composition.negative_space:
        comp_parts.append(f"Negative space: {blueprint.composition.negative_space}.")
    composition_section = "4. COMPOSITION: " + " ".join(comp_parts)

    # 5. BACKGROUND & DEPTH
    bg_parts = []
    if blueprint.visual_changes.background:
        bg_parts.append(blueprint.visual_changes.background)
    if blueprint.visual_changes.depth_of_field:
        bg_parts.append(blueprint.visual_changes.depth_of_field)
    bg_desc = "; ".join(bg_parts) if bg_parts else "Simplify and de-emphasize non-essential background elements"
    background_section = (
        f"5. BACKGROUND & DEPTH: Background elements (Tier-2/Tier-3 context) may be cropped, softened, darkened, or simplified "
        f"({bg_desc}) to make the hero subject stand out cleanly with natural depth separation."
    )

    # 6. TYPOGRAPHY
    if blueprint.typography.add_text and blueprint.typography.headline:
        safe_place = blueprint.typography.placement or blueprint.composition.safe_text_area or "available negative space"
        typo_section = (
            f"6. TYPOGRAPHY: Add headline text '{blueprint.typography.headline}'"
        )
        if blueprint.typography.secondary_text:
            typo_section += f" with supporting text '{blueprint.typography.secondary_text}'"
        typo_section += (
            f" placed in safe negative space ({safe_place}). "
            f"Use bold, high-contrast styling ({blueprint.typography.style}) that is legible at mobile size. "
            "Never cover faces, primary action, or Tier-1 assets."
        )
    else:
        typo_section = "6. TYPOGRAPHY: No text overlay needed."

    # 7. PRESERVATION
    tier1_items = list(blueprint.source.tier1_immutable_assets or [])
    if not tier1_items and blueprint.source.primary_subject:
        tier1_items.append(blueprint.source.primary_subject)
    tier1_str = ", ".join(f"'{item}'" for item in tier1_items)
    preservation_section = (
        f"7. PRESERVATION: Preserve the authentic real details of {tier1_str}. "
        "Do not replace, redraw, or invent generic people, props, or artificial design elements."
    )

    # 8. FINAL CANVAS
    canvas_section = (
        "8. FINAL CANVAS: Mandatory 16:9 LANDSCAPE composition, exactly 1280x720 pixels, designed specifically as a full-bleed YouTube thumbnail. "
        "The artwork must extend completely to all four outer edges and all four corners of the 1280x720 canvas. "
        "DO NOT add white borders, white frames, gray borders, gray frames, white vignette, gray vignette, fade-to-white edges, fade-to-gray edges, "
        "rounded corners, rounded card treatment, poster/card appearance, decorative outer frames, canvas margins, or soft edge shading. "
        "Do not reproduce any border, frame, rounded-corner treatment, white edge, or card-like presentation from the reference image. "
        "The thumbnail must look like a clean, full-bleed YouTube thumbnail, not a graphic placed inside a card or poster."
    )
    if pre_composed:
        canvas_section += " Preserve the supplied framing; do not zoom out or restore cropped background."

    prompt = "\n\n".join([
        task_section,
        source_truth,
        hero_subject,
        composition_section,
        background_section,
        typo_section,
        preservation_section,
        canvas_section,
    ])

    if len(prompt) > GEMINI_PROMPT_HARD_MAX_LENGTH:
        logger.warning(
            "Compiled Gemini prompt length ({len}) exceeded hard max ({max}), truncating",
            len=len(prompt),
            max=GEMINI_PROMPT_HARD_MAX_LENGTH,
        )
        prompt = prompt[:GEMINI_PROMPT_HARD_MAX_LENGTH]

    return prompt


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



def compile_gemini_creative_redesign_prompt(
    blueprint: Optional[RedesignBlueprint],
    title: str,
    transcript_summary: Optional[str] = None,
    creative_report: Optional[Any] = None,
) -> str:
    """
    Compile the Phase 23 Master Gemini Creative Redesign prompt.

    Core Philosophy:
    - Gemini is the expert YouTube thumbnail designer with full creative authority.
    - The original thumbnail is a factual visual reference, NOT a fixed layout or crop template.
    - Delivers Phase 21 story understanding and Phase 22 creative brief cleanly.
    - Establishes clear factual boundaries without defensive repetition.
    - Text is optional and non-prescriptive.
    - Canvas is stated cleanly once (1280x720 16:9 widescreen landscape).
    - Hard character budget: < 3,000 characters.
    """
    sections = [
        "You are an expert professional YouTube thumbnail designer.",
        "",
        "==================================================",
        "SOURCE IMAGE REFERENCE & CREATIVE AUTHORITY",
        "==================================================",
        "Study the supplied original thumbnail together with the verified video information and story brief.",
        "The supplied original thumbnail is a FACTUAL VISUAL REFERENCE for authentic subject appearance, physical details, and genuine scene context.",
        "It is NOT a composition template, fixed layout, required crop, or typography arrangement.",
        "You have complete creative authority to substantially redesign the visual composition, framing, crop, subject scale, visual hierarchy, lighting, contrast, color grading, and negative space to achieve the strongest YouTube thumbnail.",
        "",
        "==================================================",
        "VIDEO INFORMATION & STORY UNDERSTANDING",
        "==================================================",
        f"Video Title: {title}",
    ]

    clean_context = _clean_story_context(transcript_summary)
    if clean_context:
        sections.append(f"Channel / Story Context: {clean_context}")

    brief = blueprint.creative_brief if (blueprint and blueprint.creative_brief) else None
    if brief:
        sections.extend([
            "",
            "Story Understanding & Creative Brief for Gemini:",
            f"- Video Story: {brief.story}",
            f"- Core Topic: {brief.core_topic}",
            f"- Core Hook: {brief.core_hook}",
            f"- Viewer Curiosity: {brief.viewer_curiosity}",
            f"- Primary Story Subject / Hero: {brief.hero_subject}",
        ])
        if brief.emotional_driver:
            sections.append(f"- Emotional Driver: {brief.emotional_driver}")
        if brief.supporting_story_elements:
            sections.append(f"- Supporting Story Elements: {', '.join(brief.supporting_story_elements[:3])}")
        if brief.non_essential_elements:
            sections.append(f"- Non-Essential Context: {', '.join(brief.non_essential_elements[:2])}")
        if brief.story_relationships:
            sections.append(f"- Story Relationships: {'; '.join(brief.story_relationships[:2])}")
        if brief.visual_opportunities:
            sections.append(f"- Visual Opportunities: {'; '.join(brief.visual_opportunities[:2])}")
        if brief.text_opportunity and brief.text_opportunity.should_use_text:
            t_idea = brief.text_opportunity.text_idea or ""
            t_sug = f" (e.g. '{brief.text_opportunity.suggested_text}')" if brief.text_opportunity.suggested_text else ""
            sections.append(f"- Text Opportunity: Consider text conveying '{t_idea}'{t_sug}")
        elif brief.text_opportunity:
            sections.append("- Text Opportunity: No text overlay needed unless you determine it strongly elevates the thumbnail")
        if brief.factual_must_preserve:
            sections.append(f"- Factual Must-Preserve: {', '.join(brief.factual_must_preserve[:3])}")
        if brief.factual_prohibitions:
            sections.append(f"- Factual Prohibitions: {', '.join(brief.factual_prohibitions[:2])}")
    elif blueprint and blueprint.story:
        sections.extend([
            "",
            "Story Understanding & Video Content:",
            f"- Video Story: {blueprint.story.video_story}",
            f"- Core Topic: {blueprint.story.core_topic}",
            f"- Core Hook: {blueprint.story.core_hook}",
            f"- Viewer Curiosity: {blueprint.story.viewer_curiosity}",
            f"- Primary Story Subject: {blueprint.story.primary_story_subject}",
        ])
        if blueprint.story.emotional_driver:
            sections.append(f"- Emotional Driver: {blueprint.story.emotional_driver}")
        if blueprint.story.transformation_or_comparison:
            sections.append(f"- Transformation / Comparison: {blueprint.story.transformation_or_comparison}")
        if blueprint.story.key_event:
            sections.append(f"- Key Event: {blueprint.story.key_event}")
        if blueprint.story.factual_claims:
            sections.append(f"- Factual Claims: {', '.join(blueprint.story.factual_claims[:2])}")
        if blueprint.story.factual_boundaries:
            sections.append(f"- Factual Boundaries: {', '.join(blueprint.story.factual_boundaries[:2])}")

    if blueprint and blueprint.source:
        sections.extend([
            "",
            "Visual Subject from Source Reference:",
            f"- Primary Subject: {blueprint.source.primary_subject}",
        ])
        if blueprint.source.important_objects:
            sections.append(f"- Key Objects: {', '.join(blueprint.source.important_objects)}")
        if blueprint.source.important_environment:
            sections.append(f"- Scene Context: {', '.join(blueprint.source.important_environment)}")


    sections.extend([
        "",
        "==================================================",
        "CREATIVE OBJECTIVE & DESIGN PRINCIPLES",
        "==================================================",
        "First understand what the video is actually about and identify the core visual story.",
        "Independently redesign the thumbnail into the strongest professional YouTube thumbnail that makes viewers immediately understand the video's subject and want to click.",
        "You have creative freedom to redesign the composition.",
        "Decide independently:",
        "- which visual elements should dominate",
        "- what should be cropped",
        "- how subjects should be framed",
        "- how large important subjects should appear",
        "- what background treatment is appropriate",
        "- whether typography is useful",
        "- what short text, if any, should appear",
        "- where typography should be placed",
        "- what visual hierarchy is strongest",
        "- what color and contrast treatment is appropriate",
        "- what overall thumbnail style best communicates the story",
        "Do not simply retouch the original photograph or add text to the original image; create a genuinely redesigned YouTube thumbnail.",
        "The result should look intentionally designed for YouTube, not like an ordinary photograph with text added.",
        "You are responsible for deciding the creative solution.",
        "",
        "==================================================",
        "FACTUAL BOUNDARIES",
        "==================================================",
        "Use the original image as factual visual reference and the title and context as story context.",
        "Preserve the authentic identity and real physical appearance of important subjects when they are used.",
    ])


    if blueprint and blueprint.source and blueprint.source.tier1_immutable_assets:
        tier1_str = ", ".join(f"'{item}'" for item in blueprint.source.tier1_immutable_assets[:3])
        sections.append(f"Preserve the authentic real details of {tier1_str}.")

    sections.extend([
        "Do not invent false events, unrelated people, unsupported objects, or misleading claims.",
        "Non-essential background elements and visual clutter may be freely cropped, simplified, or de-emphasized.",
        "",
        "==================================================",
        "CANVAS SPECIFICATION & FULL-BLEED REQUIREMENT",
        "==================================================",
        "Target canvas: 1280x720 16:9 widescreen landscape.",
        "FULL-BLEED CANVAS REQUIREMENT: The thumbnail artwork MUST extend completely to all four outer edges and all four corners of the canvas. The outermost pixels must contain actual thumbnail artwork or background scene. ABSOLUTELY DO NOT create or leave any outer frame, border, margin, padding, rounded corners, rounded card treatment, poster/card appearance, white/gray/black frame, white/gray outer glow, fade-to-white/gray edges, or edge shading. Do not reproduce any border, frame, rounded-corner treatment, white edge, or card-like presentation from the reference image. The corners must contain actual background pixels, not white rounded-corner padding.",
    ])

    if creative_report and getattr(creative_report, "issues", None):
        corrections = []
        for iss in creative_report.issues:
            dir_text = getattr(iss, "correction_directive", "").strip()
            if dir_text:
                corrections.append(f"• {dir_text}")
        if corrections:
            sections.extend([
                "",
                "==================================================",
                "TARGETED CREATIVE REFINEMENT DIRECTIVES",
                "==================================================",
                "Please address the following creative goals in your redesign:",
                *corrections[:2],
            ])

    prompt = "\n".join(sections)
    if len(prompt) > GEMINI_PROMPT_HARD_MAX_LENGTH:
        logger.warning(
            "Compiled Gemini prompt length ({len}) exceeded hard max ({max}), truncating",
            len=len(prompt),
            max=GEMINI_PROMPT_HARD_MAX_LENGTH,
        )
        prompt = prompt[:GEMINI_PROMPT_HARD_MAX_LENGTH]
    return prompt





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
        "2. SOURCE TRUTH: The supplied source image is the authoritative visual reference for all real people, faces, identities, "
        "vehicles, and story-critical objects. Preserve their authentic likeness and real-world event context."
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
    tier1_items = list(bp.source.tier1_immutable_assets or [])
    if not tier1_items and bp.source.primary_subject:
        tier1_items.append(bp.source.primary_subject)
    tier1_str = ", ".join(f"'{item}'" for item in tier1_items)
    preservation_section = (
        f"7. PRESERVATION: Preserve the authentic real details of {tier1_str}. "
        "Do not replace, redraw, or invent generic people, props, or artificial design elements."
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

    content = re.sub(r"<think>[\s\S]*?</think>", "", text.strip()).strip()
    if not content:
        return []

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

    logger.info(
        "Invoking Ollama {model} for video_id={vid} with thumbnail...",
        model=model_name,
        vid=clean_vid,
    )

    # 5. Execute multimodal inference with Ollama (initial attempt + up to 2 bounded retries on validation failure)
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

    # Prefer schema-constrained generation if supported by Ollama, fallback to format="json"
    try:
        format_param: Union[dict, str] = RedesignBlueprint.model_json_schema()
    except Exception:
        format_param = "json"

    for attempt_idx in range(1, max_attempts + 1):
        try:
            logger.info(f"[ORCHESTRATOR][QWEN][{clean_vid}] Acquiring Ollama VRAM semaphore...")
            with QWEN_OLLAMA_SEMAPHORE:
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
                logger.warning("Ollama chat with JSON schema failed ({exc}), falling back to format='json'", exc=exc)
                format_param = "json"
            last_err = f"Ollama Qwen3-VL inference failed: {exc}"
            logger.warning(
                "[video_id={vid}] Attempt {att}/{max_a} inference error: {err}",
                vid=clean_vid,
                att=attempt_idx,
                max_a=max_attempts,
                err=last_err,
            )
            if attempt_idx == max_attempts:
                break
            continue

        # 6. Validate and extract the structured redesign blueprint
        is_valid, parsed_bp, val_err = extract_redesign_blueprint(raw_content)
        if is_valid and parsed_bp is not None:
            blueprint = parsed_bp
            if attempt_idx > 1:
                logger.info(
                    "[video_id={vid}] Succeeded on retry attempt {att}/{max_a}",
                    vid=clean_vid,
                    att=attempt_idx,
                    max_a=max_attempts,
                )
            break

        last_err = val_err or "Failed to extract valid redesign blueprint from Qwen response"
        logger.warning(
            "[video_id={vid}] Attempt {att}/{max_a} schema validation failed: {err}",
            vid=clean_vid,
            att=attempt_idx,
            max_a=max_attempts,
            err=last_err,
        )

        if attempt_idx < max_attempts:
            correction_msg = (
                f"Your previous response was valid JSON but violated validation rules:\n"
                f"{last_err}\n\n"
                "IMPORTANT CORRECTIONS:\n"
                "- Tier 1 contains ONLY immutable story-critical assets (primary person, primary vehicle, collision point). DO NOT put generic track, pavement, walls, or environment in Tier 1 if they are to be cropped or reduced.\n"
                "- The field typography.style MUST be a plain JSON STRING, not an OBJECT.\n"
                "- All typography fields ('style', 'headline', 'secondary_text', 'placement', 'reason') MUST be plain JSON STRINGS or null.\n"
                "- All list fields ('tier1_immutable_assets', 'allowed_changes', etc.) MUST be JSON arrays of strings.\n"
                "- All boolean flags ('allow_rotation', 'allow_rim_lighting', etc.) MUST be booleans (true/false).\n\n"
                "Return the COMPLETE corrected blueprint again using the exact required JSON schema. Return ONLY JSON."
            )
            messages.append({"role": "assistant", "content": raw_content})
            messages.append({"role": "user", "content": correction_msg})

    if blueprint is None:
        err = last_err or "Failed to extract valid redesign blueprint after all retry attempts"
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

    # 7. Compile authoritative Phase 23/24 Master Gemini prompt (or legacy if version requested)
    if prompt_version in ("1.0", "1.1", "phase10"):
        authoritative_prompt = compile_gemini_prompt_from_blueprint(blueprint)
    else:
        authoritative_prompt = compile_gemini_creative_redesign_prompt(
            blueprint=blueprint,
            title=clean_title,
            transcript_summary=(transcript or (metadata.transcript if metadata else None) or video_description or (metadata.description if metadata else None)),
        )
    blueprint = blueprint.model_copy(update={"gemini_prompt": authoritative_prompt})

    # 8. Construct successful package and save atomically

    elapsed = round(time.perf_counter() - t_start, 4)
    package = GeminiPromptPackage(
        video_id=clean_vid,
        thumbnail_path=str(thumb_path_obj),
        video_title=clean_title,
        model=model_name,
        prompt_version=prompt_version,
        gemini_prompt=blueprint.gemini_prompt,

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
