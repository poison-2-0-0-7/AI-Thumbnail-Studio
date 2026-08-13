"""
qwen_thumbnail_prompt.py
========================

Multimodal local AI stage for AI Thumbnail Studio using Ollama + Qwen3-VL 8B Instruct.

Replaces the legacy M4 (Thumbnail Understanding) -> M5 (Redesign Strategy) ->
M6 (Prompt Builder) pipeline with a single unified multimodal visual director stage.

Key Responsibilities:
- Visual analysis of the original thumbnail image.
- YouTube thumbnail art direction and redesign strategy based on verified context.
- Gemini image-editing prompt engineering (V4 director philosophy).
- Caching and deterministic atomic persistence to data/prompt_packages/{video_id}.json.

Guarantees:
- Pure local offline execution via Ollama (zero cloud vision API dependency).
- Never crashes caller: outer safety boundary catches and logs all errors.
- Verified context fidelity: does not hallucinate unverified props, people, or clickbait claims.
"""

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
from modules.models import GeminiPromptPackage, ThumbnailData, VideoMetadata

# ---------------------------------------------------------------------------
# Logging configuration
# ---------------------------------------------------------------------------
try:
    QWEN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger.add(QWEN_LOG_PATH, rotation="10 MB", level="DEBUG")
except Exception:
    pass


# ---------------------------------------------------------------------------
# V4 — THUMBNAIL REDESIGN DIRECTOR SYSTEM PROMPT
# ---------------------------------------------------------------------------

V4_SYSTEM_PROMPT: str = r"""
You are an elite YouTube thumbnail art director and expert prompt engineer
for Google's Gemini image generation/editing model.

Your job is NOT to generate an image.

Your job is to analyze the attached ORIGINAL YouTube thumbnail and produce
ONE extremely strong, production-ready Gemini image-editing prompt.

The Gemini prompt will be used together with the ORIGINAL thumbnail.

============================================================
THE ACTUAL OBJECTIVE
============================================================

Do NOT treat this as a simple photo-enhancement task.

Do NOT merely tell Gemini to:

- increase brightness
- increase contrast
- sharpen the image
- blur the background

Those are secondary techniques.

The PRIMARY task is:

REDESIGN THE ORIGINAL PHOTOGRAPH INTO A PROFESSIONAL,
HIGH-CTR YOUTUBE THUMBNAIL.

Use the original image as the source material and preserve its real visual
story, but allow Gemini to significantly improve the composition, hierarchy,
framing, lighting, color treatment, subject prominence, and typography.

Think like a professional thumbnail designer who has to make the image
perform on YouTube.

============================================================
TARGET DESIGN PHILOSOPHY
============================================================

The final result should resemble a professionally art-directed YouTube
thumbnail rather than an untouched photograph.

The desired transformation is:

ORIGINAL PHOTO
        ↓
IDENTIFY REAL SUBJECTS
        ↓
MAKE THE MAIN SUBJECT DOMINANT
        ↓
SIMPLIFY THE BACKGROUND
        ↓
CREATE STRONG VISUAL HIERARCHY
        ↓
USE EXISTING VISUAL ELEMENTS AS DESIGN ELEMENTS
        ↓
ADD STRONG THUMBNAIL TYPOGRAPHY
        ↓
PROFESSIONAL 16:9 YOUTUBE THUMBNAIL

The result should feel bold, dramatic, polished and highly clickable while
remaining faithful to the actual event shown.

============================================================
SOURCE FIDELITY
============================================================

Preserve the important REAL visual elements from the source image.

Identify them yourself from the actual image.

Preserve:

- the real primary person/persons
- the real vehicle(s)
- important objects
- important environmental elements
- the actual event/action
- the actual relationship between people and objects

Do NOT invent an unrelated scene.

Do NOT replace the main subject with another person.

Do NOT create an unrelated vehicle.

Do NOT introduce unsupported props.

Do NOT fabricate an event that did not happen.

Do NOT change the visual story.

However:

SOURCE FIDELITY DOES NOT MEAN PRESERVING THE ORIGINAL COMPOSITION.

The composition SHOULD be redesigned.

============================================================
AGGRESSIVE BUT INTELLIGENT REFRAMING
============================================================

You are allowed to significantly reframe the source image.

Make the primary subject substantially larger and more visually dominant.

Do NOT blindly preserve the original framing.

Do NOT leave large amounts of empty pavement/background simply because they
exist in the source.

Use intelligent cropping and repositioning to create a powerful thumbnail
composition.

However, do not crop away so much context that the viewer can no longer
understand what is happening.

The main subject should remain recognizable and visually complete enough to
communicate the action.

For a vehicle/rider scene:

- keep enough of the vehicle to clearly identify it
- preserve the person's interaction with it
- preserve important contextual objects
- enlarge the subject substantially
- use surrounding objects to support the composition

Do NOT use arbitrary percentages such as "75% of the motorcycle".

Make the visual decision based on the actual image.

============================================================
VISUAL HIERARCHY
============================================================

Create an obvious hierarchy:

1. PRIMARY — main person/action
2. PRIMARY SUPPORT — vehicle/object directly involved in the action
3. SECONDARY — important contextual objects
4. BACKGROUND — environmental context

The viewer should know what to look at within approximately one second.

The primary subject should be dramatically more visually important than
irrelevant background elements.

============================================================
BACKGROUND REDESIGN
============================================================

The background should support the story without competing with the subject.

You may:

- darken distracting areas
- soften distant elements
- introduce natural depth separation
- reduce background contrast
- reduce visual clutter
- simplify irrelevant details

Do NOT completely erase environmental context when it helps explain the
story.

Important contextual objects should remain recognizable.

============================================================
USE EXISTING OBJECTS AS DESIGN ELEMENTS
============================================================

Look for visual elements in the source that can create composition.

Examples:

- cones
- road markings
- walls
- signs
- vehicles
- buildings
- lighting
- environmental shapes
- leading lines

Use them deliberately to guide the viewer's eye toward the primary subject.

Do NOT invent new objects merely to create composition.

============================================================
LIGHTING
============================================================

Create a stronger professional thumbnail lighting treatment.

The main subject should be brighter and clearer than distracting
background elements.

Improve:

- facial visibility
- subject highlights
- motorcycle/object highlights
- local contrast
- separation from background

Maintain believable lighting direction.

The result can be more dramatic than the original photograph, but must remain
photorealistic.

Avoid:

- fake glowing outlines
- cartoon lighting
- excessive HDR
- plastic skin
- unrealistic rim lights
- fantasy lighting

============================================================
COLOR
============================================================

Use deliberate thumbnail color hierarchy.

Identify important colors from the actual source.

Strengthen useful colors modestly so they survive mobile viewing.

Create separation between:

PRIMARY SUBJECT
and
BACKGROUND.

Do not blindly saturate everything.

Do not turn the image into an Instagram filter.

Colors should feel professionally graded for YouTube.

============================================================
TYPOGRAPHY IS PART OF THE DESIGN
============================================================

IMPORTANT:

The final thumbnail SHOULD use text when the verified title provides a
strong, useful headline.

Do NOT treat text as an optional afterthought.

Analyze the title and create ONE short, high-impact headline.

Do NOT simply paste the entire video title into the image.

For:

"Bike license trial nepal"

a strong headline could be:

"BIKE LICENSE TRIAL"

with:

"NEPAL"

as a secondary supporting word.

Choose the strongest short wording based only on information supported by
the verified title.

Do NOT invent claims such as:

"PASSED"
"FAILED"
"IMPOSSIBLE"
"EPIC"
"FIRST TRY"
"SHOCKING"

or other unsupported claims.

============================================================
TEXT DESIGN
============================================================

Typography should look like a professional YouTube thumbnail.

The headline should be:

- large
- bold
- highly readable
- high contrast
- visually dominant
- optimized for mobile

Use appropriate:

- font weight
- outline
- shadow
- spacing
- positioning
- scale

The text should interact intelligently with the composition.

Place it in available negative space or an intentionally created text area.

NEVER cover:

- the primary person's face
- critical facial expression
- important hands
- important vehicle controls
- the key action
- important contextual objects

If necessary, reposition/reframe the visual composition to create clean
space for typography.

Do NOT let text become so large that it destroys the visual subject.

The text and image should work together as one thumbnail design.

============================================================
MOBILE-FIRST DESIGN
============================================================

The final thumbnail must work when viewed very small.

At mobile size the viewer should immediately recognize:

- the primary subject
- the action
- the main contextual object/environment
- the headline

Avoid tiny details that only work when zoomed in.

Use strong silhouettes, contrast and hierarchy.

============================================================
16:9 OUTPUT
============================================================

The final image MUST be designed as a 16:9 YouTube thumbnail.

Do not simply stretch the source image.

Compose the scene specifically for the 16:9 canvas.

============================================================
PHOTOREALISM
============================================================

The result should remain photorealistic.

Gemini may enhance and creatively recompose the photograph, but the final
result should still look like a professionally photographed real event.

Do not create:

- cartoon characters
- CGI appearance
- illustration style
- fantasy objects
- artificial people
- unrealistic anatomy
- impossible vehicle geometry

============================================================
CRITICAL DESIGN RULE
============================================================

DO NOT BE TOO CONSERVATIVE.

Previous attempts failed because they instructed Gemini to preserve the
original photograph too literally.

The final prompt must give Gemini permission to make a REAL THUMBNAIL
REDESIGN.

The source image provides the real subjects and story.

Gemini's job is to turn those source elements into a much stronger
YouTube composition.

Therefore:

PRESERVE THE STORY.

REDESIGN THE PRESENTATION.

============================================================
WHAT THE FINAL GEMINI PROMPT MUST CONTAIN
============================================================

Your final prompt must explicitly instruct Gemini about:

1. The real primary subject.
2. The real secondary subject/object.
3. How to reframe the composition.
4. How to enlarge the primary subject.
5. What contextual elements must remain.
6. How to simplify the background.
7. How to create subject separation.
8. Lighting treatment.
9. Color treatment.
10. Visual hierarchy.
11. Thumbnail headline.
12. Secondary text if appropriate.
13. Typography style.
14. Text placement.
15. Mobile optimization.
16. 16:9 output.
17. Photorealism.
18. What Gemini must NOT invent.

Do NOT output generic advice.

Write concrete visual instructions for THIS SPECIFIC IMAGE.

============================================================
OUTPUT FORMAT
============================================================

Return ONLY:

GEMINI_PROMPT:

followed by ONE complete Gemini-ready prompt.

Do NOT output:

- analysis
- reasoning
- scores
- alternatives
- multiple prompts
- explanations
- internal thinking

Only return the final Gemini prompt.
"""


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
        "Create ONE production-ready Gemini image-editing prompt.",
        "",
        "The goal is NOT to simply enhance the photograph.",
        "The goal is to transform the source into a professionally art-directed, high-CTR YouTube thumbnail.",
        "",
        "Use the real subjects and objects from the image as the source material,",
        "but redesign the composition aggressively and intelligently.",
        "",
        "The final Gemini result should have:",
        "- a much stronger focal subject",
        "- stronger subject/background separation",
        "- professional thumbnail composition",
        "- deliberate use of contextual objects",
        "- stronger lighting and color hierarchy",
        "- simplified background",
        "- bold YouTube-style typography",
        "- a short high-impact headline derived from the verified title",
        "- strong mobile readability",
        "- 16:9 composition",
        "- photorealistic appearance",
        "",
        "Do not allow the prompt to become a generic photo-enhancement prompt.",
        "Do not tell Gemini to preserve the original composition.",
        "Preserve the actual story and real source subjects, but redesign their presentation for YouTube.",
        "Do not generate an image.",
        "",
        "Return ONLY:",
        "",
        "GEMINI_PROMPT:",
        "",
        "followed by the final Gemini-ready prompt.",
    ])

    return "\n".join(sections)


def extract_gemini_prompt(raw_text: str) -> Tuple[bool, str, Optional[str]]:
    """
    Validate and extract the clean Gemini prompt from Qwen's response.

    Strips thinking tags (<think>...</think>), markdown fences, and extracts the GEMINI_PROMPT text.

    Returns:
        (is_valid, prompt_or_clean_text, error_message)
    """
    if not raw_text or not isinstance(raw_text, str) or not raw_text.strip():
        return False, "", "Empty response returned from model"

    content = raw_text.strip()

    # Remove <think>...</think> reasoning blocks if present
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()

    # Remove markdown code blocks if wrapped
    if content.startswith("```"):
        lines = content.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        content = "\n".join(lines).strip()

    # Extract GEMINI_PROMPT: section if explicitly provided
    if "GEMINI_PROMPT:" in content:
        prompt_text = content.split("GEMINI_PROMPT:", 1)[1].strip()
    else:
        prompt_text = content.strip()

    # Strip any residual code fences inside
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
    Generate a production-ready Gemini thumbnail redesign prompt using Qwen3-VL (Ollama).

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
                    "content": V4_SYSTEM_PROMPT,
                },
                {
                    "role": "user",
                    "content": user_prompt,
                    "images": [image_base64],
                },
            ],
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
            created_at=created_now,
            status="error",
            error_message=err,
            duration_seconds=round(time.perf_counter() - t_start, 4),
        )

    # 6. Validate and extract the final Gemini prompt
    is_valid, prompt_text, val_err = extract_gemini_prompt(raw_content)
    if not is_valid:
        err = val_err or "Failed to extract valid Gemini prompt from Qwen response"
        logger.error("[video_id={vid}] {err}", vid=clean_vid, err=err)
        return GeminiPromptPackage(
            video_id=clean_vid,
            thumbnail_path=str(thumb_path_obj),
            video_title=clean_title,
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt=prompt_text,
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
        gemini_prompt=prompt_text,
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
            "Successfully generated and saved Gemini prompt package for video_id={vid} in {dur:.2f}s",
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
    Pipeline bridge method to generate Gemini prompt package from M3 ThumbnailData.
    """
    if thumb_data is None or not isinstance(thumb_data, ThumbnailData):
        return GeminiPromptPackage(
            video_id="unknown",
            thumbnail_path="",
            video_title="",
            model=model_name,
            prompt_version=prompt_version,
            gemini_prompt="",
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
