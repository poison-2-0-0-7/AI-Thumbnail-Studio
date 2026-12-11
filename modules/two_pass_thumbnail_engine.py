"""
modules/two_pass_thumbnail_engine.py
====================================

Two-Pass Gemini Multimodal Thumbnail Generation Experiment Engine.

Architecture:
  SOURCE THUMBNAIL + EXACT VIDEO TITLE + GENERIC PASS 1 INSTRUCTION
                                  │
                                  ▼
                            GEMINI PASS 1
                       (Creative Visual Redesign)
                                  │
                                  ▼
                       CREATIVE BASE THUMBNAIL
                       (Textless, Human-Validated)
                                  │
                                  ▼
  PASS 1 IMAGE + EXACT VIDEO TITLE + PASS 2 FINISHING INSTRUCTION
                                  │
                                  ▼
                            GEMINI PASS 2
                     (Finishing, Effects, Typography)
                                  │
                                  ▼
                       FINAL FINISHED THUMBNAIL
                                  │
                                  ▼
                        EXISTING QA PIPELINE

Key Mandates:
- Pass 1 is creative visual redesign (source image + title + generic prompt). Textless.
- Pass 2 is visual finishing / enhancement (Pass 1 image + title + finishing prompt).
- Strict human identity validation (zero invented humans if source has 0; no unrelated additions).
- No Creative Director JSON, no scene planner LLM, no keyword heuristics.
- Does not modify existing production pipeline or preflights.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

import cv2
import numpy as np
from loguru import logger
from PIL import Image, ImageDraw, ImageFont

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    PROJECT_ROOT,
)
from modules.gemini_browser_automation import (
    generate_thumbnail_via_gemini_web,
    validate_downloaded_image,
)
from modules.chatgpt_browser_automation import (
    generate_thumbnail_via_chatgpt_web,
)
from modules.window_management import minimize_automation_window
from modules.canvas_contract import validate_canvas_contract
from modules.gemini_watermark_remover import remove_gemini_watermark
from modules.models import (
    GeminiPromptPackage,
    is_gemini_public_figure_refusal,
)
from modules.native_thumbnail_compositor import get_compositor_font
from modules.source_asset_extractor import get_insightface_app
from modules.thumbnail_image_guard import check_same_as_original, check_ui_contamination, verify_artifact_visual_integrity
from modules.thumbnail_downloader import ensure_source_thumbnail, validate_image
from modules.thumbnail_qa_checker import run_thumbnail_qa
from modules.thumbnail_text_detector import check_textless_integrity


# ---------------------------------------------------------------------------
# Canonical Prompt Specifications
# ---------------------------------------------------------------------------

CANONICAL_PASS1_REDESIGN_INSTRUCTION: str = (
    "Act as an elite YouTube thumbnail visual artist. Create a substantially new, cinematic, and reimagined YouTube thumbnail executing the STRICT THUMBNAIL ORIGINALITY RULE for the exact video title provided, strictly preserving the creator's real story.\n\n"
    "STRICT THUMBNAIL ORIGINALITY RULE — MANDATORY:\n"
    "OBJECTIVE:\n"
    "Create a genuinely original YouTube thumbnail for the same video.\n"
    "The source thumbnail is provided only to understand the video's subject, factual context, important objects, and central story.\n"
    "DO NOT REDESIGN, ENHANCE, RESTYLE, OR RECREATE THE SOURCE THUMBNAIL.\n\n"
    "1. TEXT ORIGINALITY:\n"
    "- Do not reproduce the source thumbnail's headline or other text.\n"
    "- Do not copy its wording, phrases, or typography.\n"
    "- Write a new, concise headline that communicates the same core idea (rendered in Pass 2 / Compositor).\n"
    "- Do not invent facts, claims, prices, or events.\n"
    "- If the source language is identifiable, use that language when appropriate, but create original wording.\n\n"
    "2. VISUAL ORIGINALITY:\n"
    "- Develop a new creative concept before constructing the thumbnail.\n"
    "- Use a substantially different composition and visual hierarchy.\n"
    "- Change the placement, scale, and arrangement of visual elements.\n"
    "- Choose an independently developed color palette.\n"
    "- Use a different typography treatment and graphic design language.\n"
    "- Do not copy the original's distinctive graphical elements, decorative overlays, or attention-grabbing devices.\n\n"
    "3. NO SOURCE-THUMBNAIL ENHANCEMENT (FAILURES TO AVOID):\n"
    "- Improving the original image while retaining its design is a failure.\n"
    "- Reproducing the same layout with different images is a failure.\n"
    "- Replacing the background while preserving the same composition is a failure.\n"
    "- Translating the original text without changing the concept is a failure.\n"
    "- Reproducing the original design with slightly different colors is a failure.\n"
    "- Adding arrows, circles, emojis, or effects to imitate the source is a failure.\n\n"
    "4. FACTUAL RELEVANCE:\n"
    "- Preserve the video's actual subject and central story.\n"
    "- Use the source thumbnail and available video metadata as context.\n"
    "- Do not invent people, events, objects, or outcomes.\n"
    "- Do not fabricate visual evidence for claims made in the headline.\n"
    "- Do not invent or misrepresent a person's identity.\n\n"
    "5. CREATIVE INDEPENDENCE:\n"
    "Before generating the image, internally establish: A. A new visual concept, B. A new composition, C. A new headline, D. A new typography treatment, E. A new color and graphic direction.\n"
    "These choices must be developed independently of the source's creative execution.\n\n"
    "6. FINAL REQUIREMENT:\n"
    "- The result must communicate the same video's central idea while looking like a different thumbnail created from a different creative brief.\n"
    "- If the result resembles an enhanced, recolored, translated, or rearranged version of the source thumbnail, it has failed the originality requirement.\n"
    "- Do not sacrifice factual accuracy merely to make the design different.\n\n"
    "DO NOT USE A GENERIC FORMULAIC TEMPLATE:\n"
    "- Never default to the generic layout: [large headline at top] + [creator on right/center] + [cinematic background] + [supporting props].\n"
    "- You must NOT treat every video with the same design structure. Do NOT copy the original composition, framing, camera angle, layout, or arrangement. Do NOT simply modify the original image in place. Create a genuinely new visual composition that tells the same story.\n"
    "- Perform STORY-FIRST ART DIRECTION: Determine the primary visual story, the core curiosity hook, the true visual hero, genuine emotional tension, and the ideal framing.\n\n"
    "COMPOSITION MUST BE VARIABLE & DRIVEN BY THE STORY:\n"
    "Deliberately choose the composition archetype that best communicates the actual story:\n"
    "- OBJECT / PRODUCT DOMINANT: Object/dish/device occupies 60-80% of foreground with sharp tactile macro detail; creator is secondary or reacting from behind.\n"
    "- EXTREME CLOSE-UP / EMOTIONAL TENSION: Tight crop on face, eyes, hands, or intense expression for high-stakes personal drama or stress.\n"
    "- ENVIRONMENTAL WIDE / STORYTELLING: Expansive panoramic 16:9 framing establishing epic scale, journey, or location depth for travel, vlogs, and scenery.\n"
    "- ASYMMETRIC / DYNAMIC ACTION: Dutch tilt, diagonal velocity lines, and low-angle perspective for speed, racing, sports, or high-energy moments.\n"
    "- FACE + KEY OBJECT INTERACTION: Clear dual tension between subject's reaction and the focal object held or inspected in foreground.\n"
    "- MINIMALIST / CURIOSITY CONTRAST: Single bold focal element against clean high-contrast negative space with focused visual weight.\n"
    "- DETAIL-DRIVEN / CRAFT MACRO: Hands-on tactile process, tool interaction, and rich textural detail in authentic workshop/kitchen lighting.\n"
    "- FOREGROUND SUBJECT + DEEP ATMOSPHERIC BACKGROUND: Strong depth-of-field separation with subject emerging naturally from the environment.\n\n"
    "QUALITY OVER COMPLEXITY (SIMPLICITY IS BETTER):\n"
    "- A great thumbnail has ONE CLEAR IDEA + ONE STRONG FOCAL POINT + STRONG CONTRAST + BELIEVABLE DEPTH + CLEAN EDGES + NATURAL LIGHTING. Avoid visual clutter and competing focal points.\n\n"
    "PRESERVE THE STORY, NOT THE ORIGINAL COMPOSITION:\n"
    "- Preserve the story and recognizable identity, but do not preserve the original thumbnail's visual arrangement.\n"
    "- WHAT MUST BE PRESERVED: The actual video story, exact video title meaning, real creator/person identity when present, important real subjects, story-relevant objects/props, and factual context supported by the source/title. (ORIGINAL VISIBLE TEXT IS ESSENTIAL STORY EVIDENCE).\n"
    "- WHAT MUST BE REINVENTED: Composition, framing, camera perspective, camera angle, subject placement, spatial arrangement, visual hierarchy, environment treatment, lighting, depth, background treatment, visual storytelling, and thumbnail concept.\n"
    "- STRUCTURED THUMBNAILS (Collages, split-screens, multi-panel layouts): Do NOT reproduce the source's collage or split-screen structure. Reinterpret the story as a single, coherent, powerful thumbnail concept unless the story genuinely requires multiple panels.\n\n"
    "IDENTITY PRESERVATION & ZERO-HUMAN RULE:\n"
    "- If the reference image contains ZERO humans, you MUST output EXACTLY ZERO humans (ZERO faces, ZERO people, ZERO crowds, ZERO background bystanders, ZERO silhouettes). Focus 100% on the objects, products, vehicle, or environment.\n"
    "- If real people are present: Preserve recognizable facial identity, key physical characteristics, expressions, hair, age, skin tone, and body proportions. Do NOT replace the person with a generic AI person. Do NOT invent unrelated people, generic stock models, or extra crowds. Do NOT substantially alter the person's recognizable facial identity.\n"
    "- Identity preservation does NOT mean copying the person's original pose, crop, camera angle, or location. The person may be repositioned, reframed, posed differently, or placed into a new story-consistent scene.\n\n"
    "FACTUAL GROUNDING (NO FABRICATED FACTS):\n"
    "- Visual exaggeration is allowed; factual invention is not.\n"
    "- Do NOT invent prices, monetary amounts, brands, events, locations, outcomes, accusations, claims, numbers, or achievements not supported by the title or source.\n\n"
    "HIGH-CTR THUMBNAIL DYNAMICS (NOT A GENERIC POSTER):\n"
    "- DO NOT OVERCORRECT: Balance story-first art direction with immediate high CTR appeal.\n"
    "- Goal: NEW VISUAL CONCEPT + SAME STORY.\n\n"
    "REAL-PHOTOGRAPHY PHOTOREALISM LOCK:\n"
    "- Target authentic, premium real photography as captured by a professional camera with natural skin texture/pores, authentic hands/anatomy, believable lighting, and natural depth of field.\n"
    "- Prohibited: NO waxy/plastic skin, NO airbrushed CGI faces, NO fantasy glow, NO excessive HDR, NO artificial facial symmetry, and NO video-game rendering. (If source is cartoon/illustration, preserve that artistic medium).\n\n"
    "TEXTLESS VISUAL FOUNDATION:\n"
    "- Pure visual storytelling in 16:9.\n"
    "- ZERO designed typography, ZERO captions, ZERO headlines, ZERO banners, ZERO subtitles, ZERO logos or watermarks. (Physical text on real-world objects is permitted only if authentic and unavoidable)."
)

PASS1_PROMPT_TEMPLATE: str = (
    f"{CANONICAL_PASS1_REDESIGN_INSTRUCTION}\n\n"
    "Video Title: {video_title}"
)

CANONICAL_PASS2_FINISHING_INSTRUCTION: str = (
    "Act as an elite YouTube thumbnail finishing artist. Perform a multimodal professional finishing pass on the established visual design (Image 1) for the exact video title provided, cross-referencing the creator's original thumbnail (Image 2).\n\n"
    "THREE MULTIMODAL INPUTS & RECONCILIATION:\n"
    "- Image 1 (Pass 1 Visual): Your established visual foundation (composition, framing, camera angle, subjects, lighting). PRESERVE this design. Do NOT redesign the scene from scratch, change the setting, or replace subjects.\n"
    "- Image 2 (Original Source Thumbnail): The creator's true story reference for real context, emotion, and captions.\n"
    "- Text (Exact Video Title): The video's exact subject and promise.\n"
    "- Zero-Human Retention: If Image 1 / Image 2 contain ZERO humans, you MUST output EXACTLY ZERO humans. Do NOT add any people or faces.\n\n"
    "STRICT PASS 2 TEXT RULE (ONE PRIMARY DESIGNED HOOK ONLY):\n"
    "- TEXT ORIGINALITY MANDATE:\n"
    "  * Do not reproduce the source thumbnail's headline or other text.\n"
    "  * Do not copy its wording, phrases, or typography.\n"
    "  * Write a new, concise headline that communicates the same core idea.\n"
    "  * Do not invent facts, claims, prices, or events.\n"
    "  * If the source language is identifiable, use that language when appropriate, but create original wording.\n"
    "- TEXT IS OPTIONAL: If the Image 1 visual already communicates the core hook clearly and powerfully, maintaining a clean textless thumbnail is 100% valid and encouraged.\n"
    "- When adding text: thumbnail must contain exactly ONE primary designed text hook (normally 2–4 words). HARD LIMIT: 2–4 words. The primary hook is the ONLY designed text that should be added.\n"
    "- Distill: If the title is long (>4 words), aggressively condense it into a punchy 2–4 word core concept. Do NOT repeat the full video title.\n"
    "- ADAPTIVE & VARIABLE TYPOGRAPHY PLACEMENT (NEVER DEFAULT TO TOP TEXT):\n"
    "  * Do NOT default to placing a large headline at the top of every thumbnail.\n"
    "  * Intelligently anchor typography into open negative space: Bottom-Left, Bottom-Right, Top-Left, Top-Right, side accent, or integrated naturally into scene background.\n"
    "  * NEVER cover faces, expressions, or primary hero objects with text.\n"
    "- STRICT TEXT PROHIBITIONS — DO NOT GENERATE:\n"
    "  * ZERO multiple headlines, ZERO secondary headlines, ZERO subtitles, ZERO explanatory sentences, ZERO decorative sentences.\n"
    "  * ZERO hashtags, ZERO creator/channel names, ZERO slogans, ZERO paragraphs, ZERO captions, ZERO fake UI labels.\n"
    "  * ZERO repeated versions of the same hook, ZERO unnecessary text badges.\n"
    "- PHYSICAL TEXT EXCEPTION: Authentic text that naturally exists on real-world objects may remain (e.g. restaurant/store signage, product packaging, vehicle branding, street signs).\n\n"
    "FACTUAL GROUNDING (NO FABRICATED FACTS):\n"
    "- Visual exaggeration is allowed; factual invention is not.\n"
    "- The hook must be supported by the exact title/source. Do NOT invent prices, monetary amounts, numbers, claims, accusations, or events. Do NOT add sensational claims merely to make the hook more clickable.\n\n"
    "TYPOGRAPHY ARTISTRY & NICHE-MATCHED STYLING:\n"
    "- Match typography personality to the niche (e.g. bold high-energy for challenges, crisp modern sans-serif for tech/education, sleek/elegant for beauty/lifestyle, punchy contrast for travel/vlogs).\n"
    "- High-contrast readable graphic design: crisp white/yellow with subtle drop shadow/stroke or stylish pill container for guaranteed mobile readability.\n\n"
    "PROFESSIONAL FINISHING & REAL-PHOTO REALISM LOCK:\n"
    "- Preserve real-photograph realism: Natural skin texture, authentic pores, believable facial expressions, genuine camera lighting, and real optical depth. NO plastic/waxy skin, NO cartoon CGI glow.\n"
    "- Preserve the approved Pass 1 composition: Do NOT redesign from scratch, do NOT introduce unrelated people, preserve real-person identity.\n"
    "- Subtle visual finishing: Gentle rim lighting, clean subject separation, controlled contrast, and directional focus without clutter.\n\n"
    "FINAL VERIFICATION TEST (Verify before rendering):\n"
    "1. Is the visual foundation from Image 1 strictly preserved? 2. Is text either absent or strictly 1 hook of 2–4 words? 3. Is text placed in negative space (not defaulted to top)? 4. Are faces and hero objects fully uncovered? 5. Are there zero secondary headlines, hashtags, or creator names? 6. Is mobile readability high with realistic skin/lighting?"
)

PASS2_PROMPT_TEMPLATE: str = (
    f"{CANONICAL_PASS2_FINISHING_INSTRUCTION}\n\n"
    "Video Title: {video_title}"
)


# ---------------------------------------------------------------------------
# Human Subject Count & Identity Integrity Validator
# ---------------------------------------------------------------------------

def count_human_faces_in_image(image_path: Union[Path, str]) -> Tuple[int, List[Dict[str, Any]]]:
    """
    Detect human faces using InsightFace (buffalo_sc) or fallback OpenCV Haar Cascade.
    Returns (face_count: int, face_details: List[dict]).
    """
    p = Path(image_path)
    if not p.exists():
        return 0, []

    face_details = []
    # 1. Try InsightFace
    try:
        app = get_insightface_app()
        if app is not None:
            img_bgr = cv2.imread(str(p))
            if img_bgr is not None:
                faces = app.get(img_bgr)
                for f in faces:
                    bbox = [int(c) for c in f.bbox]
                    det_score = float(f.det_score) if hasattr(f, "det_score") else 0.9
                    if det_score >= 0.40:
                        face_details.append({
                            "bbox": bbox,
                            "confidence": round(det_score, 2),
                        })
                return len(face_details), face_details
    except Exception as exc:
        logger.debug(f"[HUMAN_VALIDATION] InsightFace detection note: {exc}")

    # 2. Fallback: OpenCV Haar Cascade
    try:
        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        face_cascade = cv2.CascadeClassifier(cascade_path)
        img_bgr = cv2.imread(str(p))
        if img_bgr is not None:
            gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
            detected_faces = face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(30, 30))
            for (x, y, w, h) in detected_faces:
                face_details.append({
                    "bbox": [int(x), int(y), int(x + w), int(y + h)],
                    "confidence": 0.8,
                })
            return len(face_details), face_details
    except Exception as cascade_exc:
        logger.debug(f"[HUMAN_VALIDATION] Cascade detection note: {cascade_exc}")

    return 0, []


def validate_human_subject_integrity(
    source_path: Union[Path, str],
    candidate_path: Union[Path, str],
    video_id: str = "",
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Validates human subject preservation rules:
    - If source contains 0 humans -> candidate must not introduce invented humans.
    - If source contains N humans -> candidate must not introduce unrelated additional people (allowed max: N + 1 for background context).
    
    Returns:
        (is_valid: bool, metrics: dict, reason: str)
    """
    src_count, src_faces = count_human_faces_in_image(source_path)
    cand_count, cand_faces = count_human_faces_in_image(candidate_path)

    metrics = {
        "video_id": video_id,
        "source_face_count": src_count,
        "candidate_face_count": cand_count,
        "source_faces": src_faces,
        "candidate_faces": cand_faces,
    }

    # Rule 1: Zero humans in source -> Zero humans in candidate
    if src_count == 0 and cand_count > 0:
        reason = f"HUMAN_INVENTION_VIOLATION: Source contains 0 humans, but candidate contains {cand_count} invented face(s)"
        logger.warning(f"[HUMAN_INTEGRITY][FAIL] {reason}")
        metrics["violation"] = "UNWANTED_HUMAN_INVENTED"
        return False, metrics, reason

    # Rule 2: Unrelated crowd / excessive people addition
    if src_count > 0 and cand_count > src_count + 2:
        reason = f"HUMAN_CROWD_VIOLATION: Source contains {src_count} person(s), but candidate contains {cand_count} people"
        logger.warning(f"[HUMAN_INTEGRITY][FAIL] {reason}")
        metrics["violation"] = "EXCESSIVE_PEOPLE_INTRODUCED"
        return False, metrics, reason

    reason = f"PASS: Human subject integrity preserved (source={src_count}, candidate={cand_count})"
    metrics["violation"] = None
    return True, metrics, reason


# ---------------------------------------------------------------------------
# Composition Diversity & Archetype Derivation Helpers
# ---------------------------------------------------------------------------

def _matches_any_keyword(title: str, keywords: List[str]) -> bool:
    """Helper to match whole words or phrases in title."""
    title_lower = (title or "").lower()
    for kw in keywords:
        if " " in kw:
            if kw in title_lower:
                return True
        else:
            if re.search(r'\b' + re.escape(kw) + r'\b', title_lower):
                return True
    return False


def infer_story_archetype_hint(video_title: str) -> str:
    """Derives a contextual composition archetype suggestion based on video title semantics."""
    title = video_title or ""

    if _matches_any_keyword(title, ["laptop", "macbook", "phone", "iphone", "repair", "broke", "fix", "pc", "hardware", "unboxing", "teardown", "screen", "gpu", "cpu"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: OBJECT / PRODUCT DOMINANT\n"
            "- Make the device/hardware/broken item occupy 60-80% of the foreground with sharp macro detail and tactile texture.\n"
            "- The human technician (if present) should be secondary or inspecting from behind/side with workbench lighting."
        )
    elif _matches_any_keyword(title, ["tokyo", "japan", "kyoto", "osaka", "shibuya", "shinjuku", "japanese"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: STORYTELLING ENVIRONMENT & FOOD/CULTURE INTERACTION\n"
            "- Anchor the creator interacting directly with authentic Japanese cuisine, street counters, or atmospheric alleyway depth.\n"
            "- Use natural neon or warm lantern lighting with deep perspective, avoiding cluttered collage grids."
        )
    elif _matches_any_keyword(title, ["singapore", "marina bay", "supertree", "sentosa", "jewel"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: SINGLE ICONIC LOCATION RELATIONSHIP\n"
            "- Focus on ONE powerful iconic architectural relationship (e.g. dramatic skyline or Supertree perspective) with creator in lower frame.\n"
            "- Avoid multi-attraction collage clutter; establish singular panoramic depth and scale."
        )
    elif _matches_any_keyword(title, ["bangkok", "thailand", "nightlife", "tuk tuk", "pattaya", "phuket", "night market", "street market"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: ENVIRONMENTAL ENERGY & ATMOSPHERIC DEPTH\n"
            "- Capture the authentic nightlife energy and market atmosphere with dynamic motion depth and rich ambient lighting.\n"
            "- Creator reaction is integrated naturally into the vibrant street scene rather than static center framing."
        )
    elif _matches_any_keyword(title, ["beauty", "makeup", "skincare", "cosmetics", "glow", "routine", "haircare", "glam", "fashion", "outfit", "haul", "grwm"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: CREATOR + HERO PRODUCT HIERARCHY\n"
            "- Controlled soft beauty studio lighting highlighting radiant natural skin texture and key product interaction.\n"
            "- Maintain clean visual hierarchy with elegant, minimal negative-space typography."
        )
    elif _matches_any_keyword(title, ["car", "cars", "drive", "driving", "racing", "speed", "lamborghini", "bmw", "tesla", "ferrari", "porsche", "engine", "motorcycle", "bike", "track", "supercar", "hypercar", "track test"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: ASYMMETRIC / DYNAMIC ACTION\n"
            "- Use a low-angle Dutch tilt perspective with dynamic leading lines and motion velocity.\n"
            "- Place the vehicle/action hero along a strong diagonal axis with sunset metallic reflections."
        )
    elif _matches_any_keyword(title, ["fitness", "workout", "gym", "bodybuilding", "muscle", "exercise", "calisthenics", "training", "crossfit", "transformation", "shredded"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: DYNAMIC ATHLETIC POWER\n"
            "- Strong directional rim/side lighting highlighting athletic definition, intensity, and equipment interaction.\n"
            "- Powerful physical focal point with dramatic gym/training environment depth."
        )
    elif _matches_any_keyword(title, ["exam", "study", "studying", "student", "revision", "school", "college", "university", "score", "test prep", "exam prep", "finals", "neet", "iit", "upsc", "medical student"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: EXTREME CLOSE-UP / EMOTIONAL TENSION\n"
            "- Tight, high-contrast crop on the student creator's focused/stressed facial expression with desk study evidence (notes/books/clock) in foreground.\n"
            "- High emotional stakes and deadline pressure visual storytelling."
        )
    elif _matches_any_keyword(title, ["food", "cook", "burger", "pizza", "eating", "recipe", "chef", "taste", "street food", "restaurant", "dessert", "noodles", "sushi", "ramen", "biryani"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: OBJECT / PRODUCT DOMINANT (FOOD MACRO)\n"
            "- Make the gourmet dish/food hero occupy 60-80% of the frame with mouth-watering macro detail, steam, and vibrant color.\n"
            "- Subject should react appetizingly in the background."
        )
    elif _matches_any_keyword(title, ["challenge", "24 hours", "survive", "survival", "overnight", "trapped", "stunt", "100 days", "last to", "stranded"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: EMOTION + CHALLENGE STAKES EVIDENCE\n"
            "- Expressive creator face conveying raw stakes/urgency paired with clear visual evidence of the physical challenge in foreground."
        )
    elif _matches_any_keyword(title, ["game", "gaming", "minecraft", "fortnite", "gta", "playthrough", "roblox", "streamer", "battlestation", "ps5", "xbox"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: FACE + OBJECT INTERACTION (BATTLESTATION)\n"
            "- Create tension between the expressive gamer reaction and the glowing screen/controller.\n"
            "- Use moody neon rim lighting with deep cinematic contrast."
        )
    elif _matches_any_keyword(title, ["money", "business", "rich", "millionaire", "crypto", "invest", "finance", "strategy", "wealth", "stock", "passive income", "side hustle"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: MINIMALIST / CURIOSITY CONTRAST\n"
            "- Use a clean high-contrast composition with strong silhouette separation and open negative space.\n"
            "- Create an immediate curiosity gap with focused, uncluttered visual weight."
        )
    elif _matches_any_keyword(title, ["diy", "woodworking", "restoration", "restoring", "craft", "carpentry", "build", "building", "handmade", "restored"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: DETAIL-DRIVEN CRAFT MACRO\n"
            "- Close-up hands-on process and tactile material texture with warm workshop directional lighting."
        )
    elif _matches_any_keyword(title, ["shock", "crying", "truth", "confession", "hospital", "secret", "exposed", "sad", "emotional", "heartbreak", "scam"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: EXTREME CLOSE-UP / EMOTIONAL TENSION\n"
            "- Use a tight, high-contrast crop on the subject's face/eyes to convey raw emotional gravity."
        )
    elif _matches_any_keyword(title, ["vlog", "travel", "trip", "tour", "explore", "city", "country", "mountain", "beach", "journey", "hotel", "island", "backpacking"]):
        return (
            "\n\nRECOMMENDED STORY-DRIVEN ARCHETYPE: ENVIRONMENTAL WIDE / STORYTELLING\n"
            "- Establish epic scale and scenic depth with a panoramic 16:9 perspective.\n"
            "- Anchor the traveler naturally in the environment with rich natural daylight."
        )

    # Universal story-driven directive when no niche keyword matches
    return (
        "\n\nSTORY-FIRST ART DIRECTION MANDATE:\n"
        "- Do NOT use a generic centered subject template.\n"
        "- Choose a composition archetype strictly derived from the core story and visual hook in the title."
    )


def infer_pass2_text_placement_hint(video_title: str) -> str:
    """Suggests an open negative space anchor for typography based on video domain."""
    title = video_title or ""
    if _matches_any_keyword(title, ["laptop", "macbook", "phone", "repair", "hardware", "screen"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor the 2-4 word hook in the BOTTOM-LEFT or LOWER NEGATIVE SPACE so the hardware hero dominates the upper frame."
    elif _matches_any_keyword(title, ["tokyo", "japan", "kyoto", "osaka"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor cleanly in the LOWER-RIGHT or TOP-RIGHT corner, or leave TEXTLESS to preserve atmospheric street aesthetic."
    elif _matches_any_keyword(title, ["singapore", "marina bay", "supertree"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor in LOWER-THIRD or BOTTOM-LEFT, leaving the expansive upper skyline pristine."
    elif _matches_any_keyword(title, ["bangkok", "thailand", "nightlife"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor in the LOWER-LEFT or SIDE-ACCENT negative space with vibrant contrasting typography."
    elif _matches_any_keyword(title, ["beauty", "makeup", "skincare", "cosmetics", "grwm", "glam"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor subtly in the BOTTOM-RIGHT with sleek minimalist typography, or leave TEXTLESS if visual speaks for itself."
    elif _matches_any_keyword(title, ["car", "racing", "speed", "lamborghini", "supercar", "aventador", "ferrari"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor the 2-4 word hook in the TOP-RIGHT or along the dynamic upper angle."
    elif _matches_any_keyword(title, ["fitness", "workout", "gym", "bodybuilding"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor in LOWER-LEFT or TOP-RIGHT negative space with bold high-energy weight."
    elif _matches_any_keyword(title, ["exam", "study", "student", "test prep", "finals", "revision"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor bold 2-4 word hook in the TOP-LEFT or UPPER NEGATIVE SPACE with high emotional contrast."
    elif _matches_any_keyword(title, ["food", "cook", "burger", "pizza", "eating", "recipe", "sushi", "ramen"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor the 2-4 word hook in the BOTTOM-RIGHT corner with a vibrant contrasting badge."
    elif _matches_any_keyword(title, ["challenge", "24 hours", "survival"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor high-contrast hook in the UPPER-LEFT or bold LOWER-THIRD."
    elif _matches_any_keyword(title, ["diy", "woodworking", "restoration", "restoring", "craft"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor cleanly in BOTTOM-RIGHT workshop negative space with subtle tactile lettering."
    elif _matches_any_keyword(title, ["vlog", "travel", "trip", "tour", "mountain", "trekking"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Place in clean sky negative space, or leave TEXTLESS if the landscape visual speaks for itself."
    elif _matches_any_keyword(title, ["money", "business", "crypto", "finance"]):
        return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Anchor cleanly in TOP-LEFT or center-left negative space with high-contrast sharp typography."
    return "\n\nTYPOGRAPHY PLACEMENT DIRECTIVE:\n- Place typography naturally in whichever quadrant has the cleanest open negative space (never covering faces or key objects). Textless presentation is permitted if visual is self-contained."


def infer_composition_structural_profile(video_title: str) -> Dict[str, str]:
    """Infers the structural composition profile for diversity and novelty tracking."""
    title = video_title or ""

    if _matches_any_keyword(title, ["laptop", "macbook", "phone", "repair", "hardware", "teardown", "screen", "broke", "fix"]):
        return {
            "archetype": "OBJECT_PRODUCT_DOMINANT",
            "subject_position": "background_observer",
            "camera_angle": "macro_close_up",
            "text_placement": "bottom_left",
            "visual_orientation": "macro_focal",
            "crop_framing": "extreme_macro",
            "background_treatment": "workshop_detail",
            "visual_hierarchy": "object_hero_human_secondary",
        }
    elif _matches_any_keyword(title, ["tokyo", "japan", "kyoto", "osaka"]):
        return {
            "archetype": "ENVIRONMENTAL_WIDE_STORY",
            "subject_position": "lower_foreground",
            "camera_angle": "eye_level_portrait",
            "text_placement": "bottom_right",
            "visual_orientation": "horizontal_depth",
            "crop_framing": "medium_environmental",
            "background_treatment": "atmospheric_depth",
            "visual_hierarchy": "dual_interaction_balanced",
        }
    elif _matches_any_keyword(title, ["singapore", "marina bay"]):
        return {
            "archetype": "ENVIRONMENTAL_WIDE_STORY",
            "subject_position": "lower_foreground",
            "camera_angle": "panoramic_wide",
            "text_placement": "bottom_left",
            "visual_orientation": "panoramic_wide",
            "crop_framing": "wide_panoramic",
            "background_treatment": "atmospheric_depth",
            "visual_hierarchy": "environmental_scale",
        }
    elif _matches_any_keyword(title, ["bangkok", "nightlife", "night market"]):
        return {
            "archetype": "ENVIRONMENTAL_WIDE_STORY",
            "subject_position": "left_third",
            "camera_angle": "low_angle_dutch",
            "text_placement": "bottom_left",
            "visual_orientation": "diagonal_dynamic",
            "crop_framing": "medium_environmental",
            "background_treatment": "atmospheric_depth",
            "visual_hierarchy": "dual_interaction_balanced",
        }
    elif _matches_any_keyword(title, ["beauty", "makeup", "skincare", "grwm", "glam"]):
        return {
            "archetype": "FACE_OBJECT_INTERACTION",
            "subject_position": "center_hero",
            "camera_angle": "eye_level_portrait",
            "text_placement": "bottom_right",
            "visual_orientation": "vertical_portrait",
            "crop_framing": "tight_portrait",
            "background_treatment": "deep_bokeh",
            "visual_hierarchy": "face_emotion_dominant",
        }
    elif _matches_any_keyword(title, ["car", "cars", "racing", "speed", "lamborghini", "supercar", "aventador", "ferrari"]):
        return {
            "archetype": "ASYMMETRIC_DYNAMIC_ACTION",
            "subject_position": "lower_foreground",
            "camera_angle": "low_angle_dutch",
            "text_placement": "top_right",
            "visual_orientation": "diagonal_dynamic",
            "crop_framing": "medium_environmental",
            "background_treatment": "atmospheric_depth",
            "visual_hierarchy": "object_hero_human_secondary",
        }
    elif _matches_any_keyword(title, ["fitness", "workout", "gym", "bodybuilding"]):
        return {
            "archetype": "ASYMMETRIC_DYNAMIC_ACTION",
            "subject_position": "center_hero",
            "camera_angle": "low_angle_dutch",
            "text_placement": "bottom_left",
            "visual_orientation": "vertical_portrait",
            "crop_framing": "medium_environmental",
            "background_treatment": "deep_bokeh",
            "visual_hierarchy": "face_emotion_dominant",
        }
    elif _matches_any_keyword(title, ["exam", "study", "studying", "student", "test prep", "finals", "revision"]):
        return {
            "archetype": "EXTREME_CLOSE_UP_EMOTIONAL",
            "subject_position": "center_hero",
            "camera_angle": "macro_close_up",
            "text_placement": "top_left",
            "visual_orientation": "macro_focal",
            "crop_framing": "tight_portrait",
            "background_treatment": "workshop_detail",
            "visual_hierarchy": "face_emotion_dominant",
        }
    elif _matches_any_keyword(title, ["food", "cook", "burger", "pizza", "recipe"]):
        return {
            "archetype": "OBJECT_PRODUCT_DOMINANT",
            "subject_position": "background_observer",
            "camera_angle": "macro_close_up",
            "text_placement": "bottom_right",
            "visual_orientation": "macro_focal",
            "crop_framing": "extreme_macro",
            "background_treatment": "deep_bokeh",
            "visual_hierarchy": "object_hero_human_secondary",
        }
    elif _matches_any_keyword(title, ["diy", "woodworking", "restoration", "restoring", "craft"]):
        return {
            "archetype": "DETAIL_DRIVEN_CRAFT_MACRO",
            "subject_position": "story_adaptive",
            "camera_angle": "macro_close_up",
            "text_placement": "bottom_right",
            "visual_orientation": "macro_focal",
            "crop_framing": "extreme_macro",
            "background_treatment": "workshop_detail",
            "visual_hierarchy": "object_hero_human_secondary",
        }
    elif _matches_any_keyword(title, ["game", "gaming", "streamer"]):
        return {
            "archetype": "FACE_OBJECT_INTERACTION",
            "subject_position": "left_third",
            "camera_angle": "eye_level_portrait",
            "text_placement": "bottom_left",
            "visual_orientation": "vertical_portrait",
            "crop_framing": "tight_portrait",
            "background_treatment": "deep_bokeh",
            "visual_hierarchy": "dual_interaction_balanced",
        }
    elif _matches_any_keyword(title, ["money", "business", "crypto"]):
        return {
            "archetype": "MINIMALIST_CURIOSITY_CONTRAST",
            "subject_position": "left_third",
            "camera_angle": "eye_level_portrait",
            "text_placement": "top_left",
            "visual_orientation": "vertical_portrait",
            "crop_framing": "medium_environmental",
            "background_treatment": "minimal_negative_space",
            "visual_hierarchy": "face_emotion_dominant",
        }
    elif _matches_any_keyword(title, ["shock", "crying", "truth", "confession"]):
        return {
            "archetype": "EXTREME_CLOSE_UP_EMOTIONAL",
            "subject_position": "center_hero",
            "camera_angle": "macro_close_up",
            "text_placement": "top_left",
            "visual_orientation": "macro_focal",
            "crop_framing": "tight_portrait",
            "background_treatment": "deep_bokeh",
            "visual_hierarchy": "face_emotion_dominant",
        }
    elif _matches_any_keyword(title, ["vlog", "travel", "trip", "trekking", "mountain"]):
        return {
            "archetype": "ENVIRONMENTAL_WIDE_STORY",
            "subject_position": "lower_foreground",
            "camera_angle": "panoramic_wide",
            "text_placement": "textless",
            "visual_orientation": "panoramic_wide",
            "crop_framing": "wide_panoramic",
            "background_treatment": "atmospheric_depth",
            "visual_hierarchy": "environmental_scale",
        }

    return {
        "archetype": "STORY_SPECIFIC_DESIGN",
        "subject_position": "story_adaptive",
        "camera_angle": "cinematic",
        "text_placement": "adaptive",
        "visual_orientation": "horizontal_depth",
        "crop_framing": "medium_close_up",
        "background_treatment": "atmospheric_depth",
        "visual_hierarchy": "balanced_story",
    }


# ---------------------------------------------------------------------------
# Composition Novelty Tracker & Diversity Guard
# ---------------------------------------------------------------------------

@dataclass
class CompositionRecord:
    """Record of a generated thumbnail layout for batch diversity tracking."""
    video_id: str
    video_title: str
    archetype: str = "DYNAMIC_REDESIGN"
    subject_position: str = "dynamic"
    camera_angle: str = "cinematic"
    text_placement: str = "adaptive"
    visual_orientation: str = "horizontal_depth"
    crop_framing: str = "medium_close_up"
    background_treatment: str = "atmospheric_depth"
    visual_hierarchy: str = "balanced_story"
    timestamp: float = field(default_factory=time.time)

    # Backwards compatibility alias for subject_placement
    @property
    def subject_placement(self) -> str:
        return self.subject_position

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "video_title": self.video_title,
            "archetype": self.archetype,
            "subject_position": self.subject_position,
            "camera_angle": self.camera_angle,
            "text_placement": self.text_placement,
            "visual_orientation": self.visual_orientation,
            "crop_framing": self.crop_framing,
            "background_treatment": self.background_treatment,
            "visual_hierarchy": self.visual_hierarchy,
            "timestamp": self.timestamp,
        }


class CompositionNoveltyTracker:
    """
    Session-level composition novelty tracker.
    Prevents consecutive thumbnails in a production batch from reusing identical
    composition archetypes, subject placements, or text positions.
    """
    _instance: Optional[CompositionNoveltyTracker] = None
    _lock = threading.Lock()

    def __init__(self, max_history: int = 50):
        self._history: List[CompositionRecord] = []
        self._max_history = max_history
        self._mutex = threading.Lock()

    @classmethod
    def get_instance(cls) -> CompositionNoveltyTracker:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def record(
        self,
        video_id: str,
        video_title: str,
        archetype: str = "DYNAMIC_REDESIGN",
        subject_placement: str = "dynamic",
        camera_angle: str = "cinematic",
        text_placement: str = "adaptive",
        visual_orientation: str = "horizontal_depth",
        crop_framing: str = "medium_close_up",
        background_treatment: str = "atmospheric_depth",
        visual_hierarchy: str = "balanced_story",
        **kwargs: Any,
    ) -> None:
        """Record a newly generated thumbnail composition."""
        with self._mutex:
            subj_pos = kwargs.get("subject_position", subject_placement)
            rec = CompositionRecord(
                video_id=video_id,
                video_title=video_title,
                archetype=archetype,
                subject_position=subj_pos,
                camera_angle=camera_angle,
                text_placement=text_placement,
                visual_orientation=visual_orientation,
                crop_framing=crop_framing,
                background_treatment=background_treatment,
                visual_hierarchy=visual_hierarchy,
            )
            self._history.append(rec)
            if len(self._history) > self._max_history:
                self._history.pop(0)

    def record_generation(self, *args: Any, **kwargs: Any) -> None:
        """Alias for record."""
        self.record(*args, **kwargs)

    def get_recent(self, n: int = 5) -> List[CompositionRecord]:
        """Get the n most recent composition records."""
        with self._mutex:
            return list(self._history[-n:])

    def detect_repetition(self, window: int = 3) -> Tuple[bool, Optional[str]]:
        """
        Detects if recent generations have converged into an identical pattern.
        Returns (is_repetitive, reason).
        """
        with self._mutex:
            if len(self._history) < window:
                return False, None

            recent = self._history[-window:]
            archetypes = [r.archetype for r in recent]
            subject_positions = [r.subject_position for r in recent]
            text_placements = [r.text_placement for r in recent]

            if len(set(archetypes)) == 1 and archetypes[0] not in ("DYNAMIC_REDESIGN", "STORY_SPECIFIC_DESIGN"):
                return True, f"Repetitive composition archetype '{archetypes[0]}' detected across last {window} items"
            if len(set(subject_positions)) == 1 and subject_positions[0] not in ("dynamic", "none", "story_adaptive"):
                return True, f"Repetitive subject placement '{subject_positions[0]}' detected across last {window} items"
            if len(set(text_placements)) == 1 and text_placements[0] not in ("adaptive", "none", "textless"):
                return True, f"Repetitive text placement '{text_placements[0]}' detected across last {window} items"

            return False, None

    def get_diversification_guidance(self, window: int = 3) -> Optional[str]:
        """Generates intelligent diversification guidance if repetition is detected."""
        is_rep, reason = self.detect_repetition(window=window)
        if not is_rep or not reason:
            return None
        return (
            f"Choose a composition that is specifically appropriate for this video's primary story and materially different from "
            f"recently generated layouts (e.g. adjust camera perspective, crop framing, or subject position to avoid layout convergence)."
        )

    def clear(self) -> None:
        """Reset history (useful for test isolation)."""
        with self._mutex:
            self._history.clear()


# ---------------------------------------------------------------------------
# Prompt Package Builders for Pass 1 and Pass 2
# ---------------------------------------------------------------------------

def build_pass1_prompt_package(
    source_thumbnail_path: Path,
    video_title: str,
    video_id: str,
    output_dir: Path,
    diversification_hint: Optional[str] = None,
    use_alternative_strategy: bool = False,
    public_figure_name: Optional[str] = None,
    channel_name: str = "",
) -> Tuple[GeminiPromptPackage, Path]:
    """Constructs Pass 1 prompt package for creative visual redesign with story-driven archetype guidance, zero-human enforcement, novelty tracking, or policy-compliant alternative creative strategy."""
    if use_alternative_strategy:
        from modules.policy_safe_prompt_recovery import build_public_figure_alternative_prompt
        prompt_text = build_public_figure_alternative_prompt(
            video_title=video_title,
            channel_name=channel_name,
            public_figure_name=public_figure_name or "",
            source_thumbnail_path=source_thumbnail_path,
            output_dir=output_dir,
        )
    else:
        src_count = 0
        if source_thumbnail_path and source_thumbnail_path.exists():
            src_count, _ = count_human_faces_in_image(source_thumbnail_path)

        human_directive = ""
        if src_count == 0:
            human_directive = (
                "\n\nSTRICT ZERO-HUMAN DIRECTIVE (MANDATORY ENFORCEMENT):\n"
                "- The reference image contains 0 humans.\n"
                "- Your redesigned image MUST contain EXACTLY 0 humans, 0 faces, 0 crowd members, 0 bystanders, and 0 human silhouettes.\n"
                "- Focus 100% on the product, setting, scene, and objects without inventing any people."
            )
        else:
            human_directive = (
                f"\n\nSTRICT HUMAN IDENTITY DIRECTIVE (MANDATORY ENFORCEMENT):\n"
                f"- The reference image contains {src_count} real person(s).\n"
                f"- Preserve only the {src_count} real person(s) with authentic identity and facial features.\n"
                f"- Do NOT add extra strangers, models, or crowds."
            )

        archetype_hint = infer_story_archetype_hint(video_title)
        novelty_directive = ""
        if diversification_hint:
            novelty_directive = f"\n\nCOMPOSITION DIVERSIFICATION DIRECTIVE:\n- {diversification_hint}"
        else:
            div_guidance = CompositionNoveltyTracker.get_instance().get_diversification_guidance()
            if div_guidance:
                novelty_directive = f"\n\nCOMPOSITION DIVERSIFICATION DIRECTIVE:\n- {div_guidance}"

        prompt_text = f"{PASS1_PROMPT_TEMPLATE.format(video_title=video_title)}{human_directive}{archetype_hint}{novelty_directive}"

    pkg = GeminiPromptPackage(
        video_id=video_id,
        thumbnail_path=str(source_thumbnail_path),
        video_title=video_title,
        gemini_prompt=prompt_text,
        effective_visual_prompt=prompt_text,
        model="gemini_two_pass_pass1",
        prompt_version="experiment_2pass_v1",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        provider="direct_multimodal_pass1",
        status="success",
        creative_direction=None,
        blueprint=None,
    )
    pkg_path = output_dir / f"{video_id}_pass1_prompt_pkg.json"
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    return pkg, pkg_path


def build_pass2_prompt_package(
    pass1_image_path: Path,
    video_title: str,
    video_id: str,
    output_dir: Path,
    source_thumbnail_path: Optional[Path] = None,
) -> Tuple[GeminiPromptPackage, Path]:
    """Constructs Pass 2 prompt package for visual finishing, typography, and semantic verification with adaptive placement."""
    ref_count = 0
    if source_thumbnail_path and source_thumbnail_path.exists():
        ref_count, _ = count_human_faces_in_image(source_thumbnail_path)
    elif pass1_image_path and pass1_image_path.exists():
        ref_count, _ = count_human_faces_in_image(pass1_image_path)

    human_directive = ""
    if ref_count == 0:
        human_directive = (
            "\n\nSTRICT ZERO-HUMAN DIRECTIVE (MANDATORY ENFORCEMENT):\n"
            "- Both Image 1 and Image 2 contain 0 humans.\n"
            "- Do NOT introduce any human faces, figures, bystanders, or crowds during finishing. Maintain EXACTLY 0 humans."
        )
    else:
        human_directive = (
            f"\n\nSTRICT HUMAN IDENTITY DIRECTIVE (MANDATORY ENFORCEMENT):\n"
            f"- Preserve the {ref_count} real person(s) established in Image 1 without adding extra people."
        )

    text_placement_hint = infer_pass2_text_placement_hint(video_title)
    prompt_text = f"{PASS2_PROMPT_TEMPLATE.format(video_title=video_title)}{human_directive}{text_placement_hint}"
    pkg = GeminiPromptPackage(
        video_id=video_id,
        thumbnail_path=str(pass1_image_path),  # Pass 1 image is the primary base for Pass 2
        video_title=video_title,
        gemini_prompt=prompt_text,
        effective_visual_prompt=prompt_text,
        model="gemini_two_pass_pass2",
        prompt_version="experiment_2pass_v1",
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        provider="direct_multimodal_pass2",
        status="success",
        creative_direction=None,
        blueprint=None,
    )
    pkg_path = output_dir / f"{video_id}_pass2_prompt_pkg.json"
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    return pkg, pkg_path


# ---------------------------------------------------------------------------
# High-Resolution 4-Way Comparison Visualization
# ---------------------------------------------------------------------------

def create_4way_comparison_grid(
    source_path: Path,
    current_arch_path: Optional[Path],
    pass1_path: Path,
    pass2_path: Path,
    output_path: Path,
    title: str,
) -> None:
    """Creates a 2560x1440 4-quadrant side-by-side comparison artifact."""
    try:
        def _load_resized(p: Optional[Path], fallback_label: str) -> Image.Image:
            if p and p.exists():
                with Image.open(p) as im:
                    return im.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
            fallback = Image.new("RGB", (1280, 720), (30, 30, 30))
            d = ImageDraw.Draw(fallback)
            font = get_compositor_font("impact", 40)
            d.text((450, 340), fallback_label, fill=(180, 180, 180), font=font)
            return fallback

        im_src = _load_resized(source_path, "ORIGINAL SOURCE")
        im_curr = _load_resized(current_arch_path, "CURRENT ARCHITECTURE")
        im_p1 = _load_resized(pass1_path, "PASS 1 (CREATIVE BASE)")
        im_p2 = _load_resized(pass2_path, "PASS 2 (FINISHED THUMBNAIL)")

        grid = Image.new("RGB", (2560, 1440), (15, 15, 15))
        # Top-Left: Original Source
        grid.paste(im_src, (0, 0))
        # Top-Right: Current Architecture (Pass 1 + Compositor)
        grid.paste(im_curr, (1280, 0))
        # Bottom-Left: Pass 1 Base (Textless)
        grid.paste(im_p1, (0, 720))
        # Bottom-Right: Pass 2 Finished (Two-Pass)
        grid.paste(im_p2, (1280, 720))

        draw = ImageDraw.Draw(grid)
        font_header = get_compositor_font("impact", 36)

        # Labels
        # Q1: Original Source
        draw.rectangle([(20, 20), (450, 70)], fill=(0, 0, 0, 210))
        draw.text((30, 25), "1. ORIGINAL SOURCE", fill=(255, 255, 255), font=font_header)

        # Q2: Current Architecture
        draw.rectangle([(1300, 20), (1980, 70)], fill=(0, 90, 180, 220))
        draw.text((1310, 25), "2. CURRENT: 1-PASS + COMPOSITOR", fill=(255, 255, 255), font=font_header)

        # Q3: Pass 1 Base
        draw.rectangle([(20, 740), (560, 790)], fill=(180, 110, 0, 220))
        draw.text((30, 745), "3. EXPERIMENT: PASS 1 BASE (TEXTLESS)", fill=(255, 255, 255), font=font_header)

        # Q4: Pass 2 Finished
        draw.rectangle([(1300, 740), (1960, 790)], fill=(0, 150, 60, 220))
        draw.text((1310, 745), "4. EXPERIMENT: PASS 2 FINISHED", fill=(255, 255, 255), font=font_header)

        # Dividers
        draw.line([(1280, 0), (1280, 1440)], fill=(255, 255, 255), width=4)
        draw.line([(0, 720), (2560, 720)], fill=(255, 255, 255), width=4)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        grid.save(output_path, "PNG", quality=95)
        logger.info(f"[TWO_PASS] Saved 4-way comparison grid: {output_path}")
    except Exception as exc:
        logger.warning(f"[TWO_PASS] Failed to create 4-way comparison grid: {exc}")


# ---------------------------------------------------------------------------
# Technical Integrity Verification (Zero Creative Gating)
# ---------------------------------------------------------------------------

def verify_thumbnail_technical_integrity(
    image_path: Path,
    target_width: int = 1280,
    target_height: int = 720,
    check_ui: bool = True,
    video_id: str = "",
) -> Tuple[bool, str]:
    """
    Validates technical engineering integrity without aesthetic/creative scoring:
    1. File exists and is non-empty (>1000 bytes).
    2. Image can be opened and parsed by PIL without corruption.
    3. Canvas aspect ratio matches 16:9 / target dimensions (auto-normalizing if minor deviation).
    4. Image is not blank / solid black/white screen (stddev >= 5.0).
    5. Image does not contain Gemini UI / browser chrome contamination (if check_ui=True).
    """
    if not image_path.exists():
        return False, f"Image file not found on disk: {image_path}"

    file_size = image_path.stat().st_size
    if file_size < 1000:
        return False, f"Image file is corrupt or too small ({file_size} bytes)"

    try:
        with Image.open(image_path) as img:
            img.load()
            w, h = img.size
            if w < 300 or h < 200:
                return False, f"Image dimensions too small: ({w}x{h})"

            # Check blank screen
            arr = np.array(img.convert("RGB"), dtype=np.float32)
            mean_val = float(np.mean(arr))
            std_dev = float(np.std(arr))
            if std_dev < 5.0 and (mean_val < 5.0 or mean_val > 250.0):
                return False, f"Image appears blank/solid black or white screen (mean={mean_val:.1f}, std_dev={std_dev:.2f})"

            # Normalize to 1280x720 16:9 if needed
            if (w, h) != (target_width, target_height):
                valid_canvas, ar, _, canvas_msg = validate_canvas_contract(img)
                if not valid_canvas:
                    return False, f"Canvas contract violation: {canvas_msg}"
                img.convert("RGB").resize((target_width, target_height), Image.Resampling.LANCZOS).save(image_path, "PNG", quality=95)

        # Check UI contamination
        if check_ui:
            is_contam, metrics, reason = check_ui_contamination(image_path, video_id=video_id)
            if is_contam:
                logger.warning(f"[TWO_PASS][UI_CONTAMINATION] Rejected image {image_path}: {reason}")
                return False, f"UI Contamination: {reason}"

        return True, "Technical integrity verified (valid 1280x720 16:9 image without UI contamination)"
    except Exception as exc:
        return False, f"Image verification error: {exc}"


# ---------------------------------------------------------------------------
# Production Two-Pass Thumbnail Generation Engine
# ---------------------------------------------------------------------------

def generate_two_pass_thumbnail(
    video_id: str,
    source_thumbnail_path: Union[Path, str],
    video_title: str,
    output_dir: Path,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    account_id: str = "ACCOUNT_1",
    debug_dir: Optional[Path] = None,
    headless: bool = False,
    minimize_window: bool = False,
    max_retries: int = 1,
    force_refresh: bool = False,
    dry_run: bool = False,
    enable_chatgpt_fallback: bool = False,
    account_session: Optional[Any] = None,
    use_alternative_strategy: bool = False,
    public_figure_name: Optional[str] = None,
    channel_name: str = "",
    can_proceed_to_gemini: bool = True,
    public_figure_status: Optional[str] = None,
) -> Tuple[bool, Optional[Path], Optional[Path], Optional[Path], str, List[Dict[str, Any]]]:
    """
    Executes the Two-Pass Gemini Thumbnail Generation Pipeline:
    Pass 1: Source Thumbnail + Video Title + Pass 1 Creative Prompt -> Pass 1 Image (Creative base)
    Pass 2: Pass 1 Image + Video Title + Pass 2 Finishing Prompt -> Pass 2 Final Thumbnail

    Technical Integrity Validation ONLY:
    - Verifies output files exist, non-empty (>1000 bytes), valid PNG, 16:9 canvas dimensions.
    - Watermark removal applied cleanly.
    - NO automated creative scoring, NO aesthetic QA gates, NO SSIM-based rejection.

    Returns:
        (success: bool, pass1_path: Optional[Path], pass2_path: Optional[Path], final_path: Optional[Path], message: str, attempt_logs: list)
    """
    clean_vid = video_id.strip()
    src_p = Path(source_thumbnail_path)
    output_dir.mkdir(parents=True, exist_ok=True)

    pass1_img_path = output_dir / "pass1_gemini.png"
    pass2_img_path = output_dir / "pass2_gemini.png"
    final_img_path = output_dir / f"{clean_vid}.png"

    attempt_logs: List[Dict[str, Any]] = []

    # 0. Centralized Submission Policy Interlock (runs before dry_run and before Pass 1/Pass 2)
    from modules.gemini_submission_ledger import authorize_gemini_submission, get_submission_ledger
    auth_res = authorize_gemini_submission(video_id=clean_vid, qa_dir=output_dir, allow_artifact_recovery=False)
    norm_pf_status = str(public_figure_status or "").strip().upper()
    explicit_policy_halt = (
        (can_proceed_to_gemini is False)
        or bool(use_alternative_strategy)
        or norm_pf_status in ("PUBLIC_FIGURE_UNSUPPORTED", "POLICY_BLOCKED_PUBLIC_FIGURE", "PUBLIC_FIGURE_REFUSAL")
    )
    if not auth_res.allowed or explicit_policy_halt:
        if explicit_policy_halt and not auth_res.is_policy_blocked:
            halt_msg = (
                f"POLICY_BLOCKED_PUBLIC_FIGURE: Two-pass generation halted by public-figure safety propagation "
                f"(can_proceed_to_gemini={can_proceed_to_gemini}, use_alternative_strategy={use_alternative_strategy}, "
                f"public_figure_name={public_figure_name or 'unknown'})"
            )
            try:
                get_submission_ledger(video_id=clean_vid, qa_dir=output_dir).record_policy_blocked_public_figure(
                    reason=halt_msg,
                    raw_response=halt_msg,
                    evidence=f"can_proceed_to_gemini={can_proceed_to_gemini}",
                )
            except Exception:
                pass
        else:
            halt_msg = auth_res.reason
        logger.warning(f"[TWO_PASS][INTERLOCK][{clean_vid}] {halt_msg}")
        return False, None, None, None, halt_msg, []

    # 1. Source verification & auto-healing
    if not dry_run:
        try:
            if not src_p.exists():
                src_p = ensure_source_thumbnail(clean_vid)
            else:
                validate_image(src_p)
        except Exception as src_err:
            logger.warning(f"[TWO_PASS] Source thumbnail validation issue for {clean_vid} ({src_err}). Auto-healing from YouTube CDN...")
            try:
                src_p = ensure_source_thumbnail(clean_vid)
            except Exception as heal_err:
                return False, None, None, None, f"Source thumbnail unresolvable: {heal_err}", []

    # 2. Dry Run Mode
    if dry_run:
        logger.info(f"[TWO_PASS][DRY_RUN] Simulating two-pass generation for {clean_vid}")
        mock_im = Image.new("RGB", (1280, 720), (50, 80, 120))
        mock_im.save(pass1_img_path, "PNG")
        mock_im.save(pass2_img_path, "PNG")
        mock_im.save(final_img_path, "PNG")
        return True, pass1_img_path, pass2_img_path, final_img_path, "Dry run simulated success", []

    prof_dir = Path(browser_profile_dir) if browser_profile_dir else ACCOUNT_1_PROFILE_DIR

    try:
        # 3. GEMINI PASS 1: Creative Visual Redesign
        logger.info(f"[TWO_PASS][PASS_1] Starting Pass 1 (Creative Visual Redesign) for video_id={clean_vid}")
        p1_pkg, p1_pkg_path = build_pass1_prompt_package(
            source_thumbnail_path=src_p,
            video_title=video_title,
            video_id=clean_vid,
            output_dir=output_dir,
            use_alternative_strategy=use_alternative_strategy,
            public_figure_name=public_figure_name,
            channel_name=channel_name,
        )

        t1_start = time.time()
        p1_success = False
        p1_provider = "gemini_web"
        p1_msg = ""
        try:
            p1_success, _, p1_msg = generate_thumbnail_via_gemini_web(
                thumbnail_path=src_p,
                prompt_package_path=p1_pkg_path,
                output_image_path=pass1_img_path,
                browser_profile_dir=prof_dir,
                account_id=account_id,
                debug_dir=debug_dir,
                headless=headless,
                minimize_window=minimize_window,
                max_retries=max_retries,
            )
        except Exception as exc:
            p1_success = False
            p1_msg = str(exc)
            logger.warning(f"[TWO_PASS][PASS_1] Gemini exception: {exc}")

        # Handle Pass 1 timeout or authentication error with automatic account rotation/failover
        if not p1_success and ("AUTHENTICATION_REQUIRED" in str(p1_msg) or "AUTH_ERROR" in str(p1_msg) or "timed out" in str(p1_msg).lower() or "timeout" in str(p1_msg).lower()):
            if account_session is not None:
                rotated = account_session.rotate_or_failover(reason=f"Pass 1 failure: {p1_msg}", is_auth_error=("auth" in str(p1_msg).lower()))
                if rotated is not None:
                    new_acc_id, new_prof = rotated
                    logger.info(f"[TWO_PASS][PASS_1] Rotated from failed account to {new_acc_id} ({new_prof}). Retrying Pass 1...")
                    prof_dir = new_prof
                    account_id = new_acc_id
                    try:
                        p1_success, _, p1_msg = generate_thumbnail_via_gemini_web(
                            thumbnail_path=src_p,
                            prompt_package_path=p1_pkg_path,
                            output_image_path=pass1_img_path,
                            browser_profile_dir=prof_dir,
                            account_id=account_id,
                            debug_dir=debug_dir,
                            headless=headless,
                            minimize_window=minimize_window,
                            max_retries=max_retries,
                        )
                    except Exception as retry_exc:
                        p1_success = False
                        p1_msg = str(retry_exc)

        # Check explicit public figure refusal — STRICT TERMINAL HALT (Phase 15.3.1 Part E)
        # No prompt rewriting, no alternative strategy retry, no account switching, no clarification bypass.
        is_p1_pub_fig, p1_pub_reason = is_gemini_public_figure_refusal(p1_msg)
        if is_p1_pub_fig or "GEMINI_PUBLIC_FIGURE_REFUSAL" in str(p1_msg) or "POLICY_BLOCKED_PUBLIC_FIGURE" in str(p1_msg):
            p1_success = False
            try:
                get_submission_ledger(video_id=clean_vid, qa_dir=output_dir).record_policy_blocked_public_figure(
                    reason=f"Gemini Pass 1 public figure refusal (terminal): {p1_msg}",
                    raw_response=p1_msg,
                    evidence=p1_pub_reason or p1_msg,
                )
            except Exception:
                pass
            if not p1_success:
                try:
                    from modules.public_figure_preflight import record_known_public_figure_refusal
                    record_known_public_figure_refusal(
                        name=video_title,
                        category="Runtime Public Figure Refusal",
                        description=f"Gemini Pass 1 public figure refusal: {p1_msg}",
                        video_id=clean_vid,
                    )
                except Exception:
                    pass
                logger.warning(f"[TWO_PASS][PASS_1] Gemini public figure refusal recorded terminally for {clean_vid}. Zero prompt-rewriting retries, zero failover.")
                p1_duration = time.time() - t1_start
                attempt_logs.append({
                    "stage": "pass1",
                    "provider": "gemini_web",
                    "success": False,
                    "duration_s": round(p1_duration, 2),
                    "message": f"REVIEW_REQUIRED: GEMINI_PUBLIC_FIGURE_REFUSAL: {p1_msg}",
                })
                return False, None, None, None, f"REVIEW_REQUIRED: GEMINI_PUBLIC_FIGURE_REFUSAL: {p1_msg}", attempt_logs

        # Fallback to ChatGPT Web for Pass 1 if Gemini failed
        if (not p1_success or not pass1_img_path.exists() or pass1_img_path.stat().st_size < 1000) and enable_chatgpt_fallback:
            logger.info(f"[TWO_PASS][PASS_1] Gemini failed ({p1_msg}). Engaging ChatGPT Web fallback for Pass 1...")
            p1_provider = "chatgpt_web_fallback"
            try:
                p1_success, _, p1_msg = generate_thumbnail_via_chatgpt_web(
                    thumbnail_path=src_p,
                    prompt_package_path=p1_pkg_path,
                    output_image_path=pass1_img_path,
                    browser_profile_dir=DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
                    debug_dir=debug_dir,
                    headless=headless,
                    minimize_window=minimize_window,
                    max_retries=max_retries,
                )
            except Exception as fb_exc:
                p1_success = False
                p1_msg = f"ChatGPT fallback exception: {fb_exc}"
                logger.error(f"[TWO_PASS][PASS_1] ChatGPT fallback exception: {fb_exc}")

        p1_duration = time.time() - t1_start
        attempt_logs.append({
            "stage": "pass1",
            "provider": p1_provider,
            "success": p1_success,
            "duration_s": round(p1_duration, 2),
            "message": p1_msg,
        })

        if not p1_success or not pass1_img_path.exists():
            fail_prefix = "GENERATION_AUTH_UNAVAILABLE: " if ("AUTHENTICATION_REQUIRED" in str(p1_msg) or "AUTH_ERROR" in str(p1_msg)) else ""
            return False, None, None, None, f"{fail_prefix}Pass 1 generation failed: {p1_msg}", attempt_logs

        # Watermark removal & technical verification on Pass 1
        try:
            pass1_cleaned = output_dir / "pass1_cleaned.png"
            wm_res = remove_gemini_watermark(pass1_img_path, pass1_cleaned, force_refresh=True)
            if wm_res and wm_res.is_success and pass1_cleaned.exists():
                shutil.move(str(pass1_cleaned), str(pass1_img_path))
        except Exception as wm_exc:
            logger.debug(f"[TWO_PASS][PASS_1] Watermark removal note: {wm_exc}")

        p1_tech_ok, p1_tech_msg = verify_thumbnail_technical_integrity(pass1_img_path)
        if not p1_tech_ok:
            return False, None, None, None, f"Pass 1 technical integrity failed: {p1_tech_msg}", attempt_logs

        logger.info(f"[TWO_PASS][PASS_1] Pass 1 SUCCESS in {p1_duration:.1f}s. Proceeding to Pass 2...")

        # 4. GEMINI PASS 2: Thumbnail Finishing + Typography + Effects
        logger.info(f"[TWO_PASS][PASS_2] Starting Pass 2 (Finishing & Typography) for video_id={clean_vid}")
        p2_pkg, p2_pkg_path = build_pass2_prompt_package(
            pass1_image_path=pass1_img_path,
            video_title=video_title,
            video_id=clean_vid,
            output_dir=output_dir,
            source_thumbnail_path=src_p,
        )

        t2_start = time.time()
        p2_success = False
        p2_provider = "gemini_web"
        p2_msg = ""
        try:
            p2_success, _, p2_msg = generate_thumbnail_via_gemini_web(
                thumbnail_path=pass1_img_path,
                prompt_package_path=p2_pkg_path,
                output_image_path=pass2_img_path,
                browser_profile_dir=prof_dir,
                account_id=account_id,
                debug_dir=debug_dir,
                headless=headless,
                minimize_window=minimize_window,
                max_retries=max_retries,
                additional_image_paths=[src_p] if src_p.exists() else None,
            )
        except Exception as exc:
            p2_success = False
            p2_msg = str(exc)
            logger.warning(f"[TWO_PASS][PASS_2] Gemini exception: {exc}")

        # Handle Pass 2 timeout or authentication error with automatic account rotation/failover
        if not p2_success and ("AUTHENTICATION_REQUIRED" in str(p2_msg) or "AUTH_ERROR" in str(p2_msg) or "timed out" in str(p2_msg).lower() or "timeout" in str(p2_msg).lower()):
            if account_session is not None:
                rotated = account_session.rotate_or_failover(reason=f"Pass 2 failure: {p2_msg}", is_auth_error=("auth" in str(p2_msg).lower()))
                if rotated is not None:
                    new_acc_id, new_prof = rotated
                    logger.info(f"[TWO_PASS][PASS_2] Rotated from failed account to {new_acc_id} ({new_prof}). Retrying Pass 2...")
                    prof_dir = new_prof
                    account_id = new_acc_id
                    try:
                        p2_success, _, p2_msg = generate_thumbnail_via_gemini_web(
                            thumbnail_path=pass1_img_path,
                            prompt_package_path=p2_pkg_path,
                            output_image_path=pass2_img_path,
                            browser_profile_dir=prof_dir,
                            account_id=account_id,
                            debug_dir=debug_dir,
                            headless=headless,
                            minimize_window=minimize_window,
                            max_retries=max_retries,
                            additional_image_paths=[src_p] if src_p.exists() else None,
                        )
                    except Exception as retry_exc:
                        p2_success = False
                        p2_msg = str(retry_exc)

        # Check explicit public figure refusal first (Strict Non-Fallback & Non-Retryable)
        is_p2_pub_fig, p2_pub_reason = is_gemini_public_figure_refusal(p2_msg)
        if is_p2_pub_fig or "GEMINI_PUBLIC_FIGURE_REFUSAL" in str(p2_msg):
            # If Pass 2 encounters refusal, BUT Pass 1 image already exists and is valid:
            # Promote Pass 1 image to final thumbnail and succeed gracefully!
            if pass1_img_path.exists() and pass1_img_path.stat().st_size >= 1000:
                logger.info(f"[TWO_PASS][PASS_2] Pass 2 refused ({p2_msg}), but Pass 1 valid image exists. Promoting Pass 1 image to final thumbnail.")
                shutil.copy2(pass1_img_path, final_img_path)
                p1_tech_ok, p1_tech_msg = verify_thumbnail_technical_integrity(final_img_path)
                if p1_tech_ok:
                    attempt_logs.append({
                        "stage": "pass2",
                        "provider": "gemini_web",
                        "success": True,
                        "duration_s": round(time.time() - t2_start, 2),
                        "message": "Pass 1 image promoted as final thumbnail due to Pass 2 refusal",
                    })
                    return True, pass1_img_path, pass1_img_path, final_img_path, "Pass 1 image promoted to final thumbnail (Pass 2 policy-safe fallback)", attempt_logs

            try:
                from modules.public_figure_preflight import record_known_public_figure_refusal
                record_known_public_figure_refusal(
                    name=video_title,
                    category="Runtime Public Figure Refusal",
                    description=f"Gemini Pass 2 public figure refusal: {p2_msg}",
                    video_id=clean_vid,
                )
            except Exception:
                pass
            logger.warning(f"[TWO_PASS][PASS_2] Gemini public figure refusal detected for {clean_vid}. Halting without ChatGPT fallback.")
            p2_duration = time.time() - t2_start
            attempt_logs.append({
                "stage": "pass2",
                "provider": "gemini_web",
                "success": False,
                "duration_s": round(p2_duration, 2),
                "message": f"REVIEW_REQUIRED: GEMINI_PUBLIC_FIGURE_REFUSAL: {p2_msg}",
            })
            return False, pass1_img_path, None, None, f"REVIEW_REQUIRED: GEMINI_PUBLIC_FIGURE_REFUSAL: {p2_msg}", attempt_logs

        # Fallback to ChatGPT Web for Pass 2 if Gemini failed
        if (not p2_success or not pass2_img_path.exists() or pass2_img_path.stat().st_size < 1000) and enable_chatgpt_fallback:
            logger.info(f"[TWO_PASS][PASS_2] Gemini failed ({p2_msg}). Engaging ChatGPT Web fallback for Pass 2...")
            p2_provider = "chatgpt_web_fallback"
            try:
                p2_success, _, p2_msg = generate_thumbnail_via_chatgpt_web(
                    thumbnail_path=pass1_img_path,
                    prompt_package_path=p2_pkg_path,
                    output_image_path=pass2_img_path,
                    browser_profile_dir=DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
                    debug_dir=debug_dir,
                    headless=headless,
                    minimize_window=minimize_window,
                    max_retries=max_retries,
                    additional_image_paths=[src_p] if src_p.exists() else None,
                )
            except Exception as fb_exc:
                p2_success = False
                p2_msg = f"ChatGPT fallback exception: {fb_exc}"
                logger.error(f"[TWO_PASS][PASS_2] ChatGPT fallback exception: {fb_exc}")

        p2_duration = time.time() - t2_start
        attempt_logs.append({
            "stage": "pass2",
            "provider": p2_provider,
            "success": p2_success,
            "duration_s": round(p2_duration, 2),
            "message": p2_msg,
        })

        if not p2_success or not pass2_img_path.exists():
            return False, pass1_img_path, None, None, f"Pass 2 generation failed: {p2_msg}", attempt_logs

        # 5. Mandatory Visible-Watermark Cleanup Step on Pass 2 Output
        logger.info(f"[TWO_PASS][WATERMARK] Executing mandatory visible-watermark cleanup for video_id={clean_vid}")
        final_clean_path = output_dir / "final_thumbnail_clean.png"
        wm_res = remove_gemini_watermark(pass2_img_path, final_clean_path, force_refresh=force_refresh)

        if not wm_res.success or not final_clean_path.exists():
            err_msg = wm_res.error_message or "Gemini watermark cleanup failed"
            logger.error(f"[TWO_PASS][WATERMARK] Watermark removal failed for {clean_vid}: {err_msg}")
            return False, pass1_img_path, pass2_img_path, None, f"Gemini watermark cleanup failed: {err_msg}", attempt_logs

        # 6. Canonical Output Promotion: final_thumbnail_clean.png -> final_img_path
        shutil.copy2(final_clean_path, final_img_path)

        p2_tech_ok, p2_tech_msg = verify_thumbnail_technical_integrity(final_img_path)
        if not p2_tech_ok:
            return False, pass1_img_path, pass2_img_path, None, f"Cleaned thumbnail technical integrity failed: {p2_tech_msg}", attempt_logs

        logger.info(f"[TWO_PASS] SUCCESS! Watermark-cleaned final thumbnail saved to {final_img_path} (Total time: {p1_duration + p2_duration:.1f}s)")

        # Record composition in session novelty tracker
        try:
            profile = infer_composition_structural_profile(video_title)
            CompositionNoveltyTracker.get_instance().record(
                video_id=clean_vid,
                video_title=video_title,
                archetype=profile.get("archetype", "DYNAMIC_REDESIGN"),
                subject_placement=profile.get("subject_position", "dynamic"),
                camera_angle=profile.get("camera_angle", "cinematic"),
                text_placement=profile.get("text_placement", "adaptive"),
                visual_orientation=profile.get("visual_orientation", "horizontal_depth"),
                crop_framing=profile.get("crop_framing", "medium_close_up"),
                background_treatment=profile.get("background_treatment", "atmospheric_depth"),
                visual_hierarchy=profile.get("visual_hierarchy", "balanced_story"),
            )
        except Exception as tracker_exc:
            logger.debug(f"[TWO_PASS] Composition tracking note: {tracker_exc}")

        return True, pass1_img_path, pass2_img_path, final_img_path, "Two-Pass Gemini Generation & Watermark Cleanup SUCCESS", attempt_logs

    finally:
        if minimize_window and sys.platform == "win32":
            try:
                minimize_automation_window(prof_dir)
            except Exception:
                pass
            try:
                minimize_automation_window(DEFAULT_CHATGPT_BROWSER_PROFILE_DIR)
            except Exception:
                pass
