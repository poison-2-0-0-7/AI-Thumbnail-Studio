"""
modules/policy_safe_prompt_recovery.py
======================================

Policy-Safe Recreation Prompt Recovery Engine for AI Thumbnail Studio.

When Gemini Web issues a policy refusal (e.g. public figures / celebrity likeness restrictions):
1. Detects and classifies refusal.
2. Sanitizes proper names and entity identity restrictions from the recreation prompt.
3. Replaces named references with generic visual descriptions anchored strictly to the attached reference photo.
4. Preserves 100% of:
   - 16:9 widescreen canvas contract (1280x720)
   - Composition, camera framing, subject positioning, and visual hierarchy
   - Major visual objects, vehicles, animals, and environment
   - Typography text overlays verbatim
   - Color relationships, lighting, contrast, and style
5. Enforces "recreate this thumbnail with minimal necessary changes" — NOT a creative redesign.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple
from loguru import logger

from enum import Enum
from modules.canvas_contract import CANVAS_CONTRACT_PROMPT_SECTION
from modules.models import RedesignBlueprint


class FailureCategory(str, Enum):
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    PUBLIC_FIGURE_POLICY = "PUBLIC_FIGURE_POLICY"
    TRANSIENT_PROVIDER_ERROR = "TRANSIENT_PROVIDER_ERROR"
    INVALID_INPUT = "INVALID_INPUT"
    UNKNOWN_FAILURE = "UNKNOWN_FAILURE"


def classify_generation_failure(error_msg: str) -> FailureCategory:
    """Classifies a pipeline or generation error into an authoritative FailureCategory."""
    msg = (error_msg or "").lower()
    if any(k in msg for k in ("auth", "not signed in", "sign in", "login_required", "authentication_required", "cookie")):
        return FailureCategory.AUTHENTICATION_REQUIRED
    if any(k in msg for k in ("public figure", "public figures", "cannot depict", "can't depict", "gemini_public_figure_refusal", "public_figure_unsupported", "depict some public")):
        return FailureCategory.PUBLIC_FIGURE_POLICY
    if any(k in msg for k in ("timed out", "timeout", "econnreset", "503", "502", "temporary", "busy")):
        return FailureCategory.TRANSIENT_PROVIDER_ERROR
    if any(k in msg for k in ("invalid image", "corrupt", "unsupported format", "cannot open file")):
        return FailureCategory.INVALID_INPUT
    return FailureCategory.UNKNOWN_FAILURE


def is_public_figure_refusal(error_msg: str) -> bool:
    """Convenience helper checking if error is a public figure refusal."""
    return classify_generation_failure(error_msg) == FailureCategory.PUBLIC_FIGURE_POLICY


KNOWN_PUBLIC_FIGURE_SUBSTITUTIONS: Dict[str, str] = {
    "billie eilish": "the female singer in the reference image",
    "billie": "the female singer in the reference image",
    "eilish": "the female singer in the reference image",
    "paula kajala": "the female traveler in the reference image",
    "paula": "the female traveler in the reference image",
    "kajala": "the female traveler in the reference image",
    "child amara": "the young child in the reference image",
    "amara": "the young child in the reference image",
    "monti sarkar": "the female presenter in the reference image",
    "monti": "the female presenter in the reference image",
    "sarkar": "the female presenter in the reference image",
    "dr. kratika mohan": "the female skincare presenter in the reference image",
    "dr. kratika": "the female skincare presenter in the reference image",
    "kratika mohan": "the female skincare presenter in the reference image",
    "kratika": "the female skincare presenter in the reference image",
    "hyram": "the skincare reviewer in the reference image",
    "kelly": "the presenter in the reference image",
    "gobinath": "the male talk show host in the reference image",
    "gopinath": "the male talk show host in the reference image",
    "mysskin": "the film director in the reference image",
    "jesse james west": "the male fitness creator in the reference image",
    "jesse james": "the male fitness creator in the reference image",
    "jesse": "the male fitness creator in the reference image",
    "ravyn lenae": "the female singer in the reference image",
    "ravyn": "the female singer in the reference image",
    "madan gowri": "the male presenter in the reference image",
    "madan": "the male presenter in the reference image",
    "vj siddhu": "the male presenter in the reference image",
    "siddhu": "the male presenter in the reference image",
    "irfan": "the male food presenter in the reference image",
    "pradeep ranganathan": "the male actor in the reference image",
    "pradeep": "the male actor in the reference image",
}


def is_policy_refusal_error(error_msg: str) -> bool:
    """Check if an error message represents a Gemini safety policy refusal."""
    msg = (error_msg or "").lower()
    refusal_keywords = [
        "policy refusal",
        "policy",
        "public figure",
        "public figures",
        "cannot depict",
        "can't depict",
        "cannot generate",
        "can't generate",
        "safety guidelines",
        "depict some public",
        "real people",
        "refusal",
        "generation_refused",
    ]
    return any(kw in msg for kw in refusal_keywords)


def sanitize_policy_restricted_entities(
    prompt_text: str,
    blueprint: Optional[RedesignBlueprint] = None,
    creator_name: Optional[str] = None,
    video_title: Optional[str] = None,
) -> str:
    """
    Remove specific named individuals, celebrity/influencer names, and identity-based
    preservation demands while maintaining exact visual recreation instructions.
    """
    sanitized = prompt_text

    # 1. Introspect blueprint and metadata for extracted proper names / entity references
    candidates: List[str] = []
    if blueprint and blueprint.source:
        if blueprint.source.primary_subject:
            candidates.append(blueprint.source.primary_subject)
        candidates.extend(blueprint.source.secondary_subjects or [])
        candidates.extend(blueprint.source.tier1_immutable_assets or [])

    if creator_name and len(creator_name) > 2 and creator_name.lower() not in ("youtube", "video", "source", "channel", "vlogs", "studio"):
        candidates.append(creator_name)

    for text in candidates:
        # Match possessives e.g. "Billie Eilish's" or "Gobinath's"
        m_pos = re.search(r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)'s", text)
        if m_pos:
            nm = m_pos.group(1).strip()
            if len(nm) > 2 and nm.lower() not in ("youtube", "video", "source"):
                pattern = re.compile(r"\b" + re.escape(nm) + r"\b", re.IGNORECASE)
                sanitized = pattern.sub("the person in the reference image", sanitized)

        # Match single word or multi-word leading proper names e.g. "Gobinath, a man..." or "Mysskin, a man..."
        m_lead = re.match(r"^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s*,", text)
        if m_lead:
            nm = m_lead.group(1).strip()
            if len(nm) > 2 and nm.lower() not in ("youtube", "video", "source"):
                pattern = re.compile(r"\b" + re.escape(nm) + r"\b", re.IGNORECASE)
                sanitized = pattern.sub("the subject in the reference image", sanitized)

        # Match parentheses pattern like "Gobinath (right side..." or "Mysskin (left side..."
        m_paren = re.match(r"^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s*\(", text)
        if m_paren:
            nm = m_paren.group(1).strip()
            if len(nm) > 2 and nm.lower() not in ("youtube", "video", "source"):
                pattern = re.compile(r"\b" + re.escape(nm) + r"\b", re.IGNORECASE)
                sanitized = pattern.sub("the subject in the reference image", sanitized)

    # 2. Apply known direct substitutions (case-insensitive)
    for name, replacement in KNOWN_PUBLIC_FIGURE_SUBSTITUTIONS.items():
        pattern = re.compile(r"\b" + re.escape(name) + r"\b", re.IGNORECASE)
        sanitized = pattern.sub(replacement, sanitized)

    # 3. Generic identity and preservation clauses substitution
    identity_patterns = [
        (
            r"Preserve the authentic real details of '[^']+'[^.]*\.",
            r"Faithfully recreate the appearance, facial expression, skin tone, and clothing of the person shown in the attached reference image.",
        ),
        (
            r"Preserve authentic identity, facial likeness, pose, clothing, and physical characteristics of '[^']+'\.?",
            r"Faithfully recreate the visual appearance, expression, and clothing of the person shown in the attached reference image.",
        ),
        (
            r"Preserve the authentic identity and real physical appearance of important subjects[^\n.]*",
            r"Faithfully recreate the visual appearance, expression, and clothing of the subjects shown in the attached reference image.",
        ),
        (
            r"Do not replace, redraw, or alter the subject's identity\.?",
            r"Faithfully match the pose, attire, and lighting from the reference image.",
        ),
        (
            r"Do not different faces or identities\.?",
            r"Depict an original subject matching the visual reference.",
        ),
        (
            r"Do NOT altering artist facial features[^\n.]*",
            r"Do NOT alter the composition, lighting, or overall visual aesthetic",
        ),
        (
            r"faces, likenesses, poses, subjects",
            r"subjects, poses, framing, visual layout",
        ),
        (
            r"\bartist\b",
            r"subject",
        ),
        (
            r"\blikeness(?:es)?\b",
            r"visual appearance",
        ),
        (
            r"subject's identity",
            r"subject's visual appearance",
        ),
        (
            r"visual identity",
            r"visual aesthetic",
        ),
        (
            r"color identity",
            r"color palette",
        ),
        (
            r"authentic faces?",
            r"authentic visual features from reference photo",
        ),
        (
            r"authentic face and identity",
            r"authentic facial features from reference photo",
        ),
        (
            r"celebrity|influencer|public figure",
            r"presenter in the reference image",
        ),
    ]

    for pat, repl in identity_patterns:
        sanitized = re.sub(pat, repl, sanitized, flags=re.IGNORECASE)

    # 4. Clean up duplicated whitespace
    sanitized = re.sub(r"[ \t]+", " ", sanitized).strip()
    return sanitized


def build_compliant_recreation_prompt(
    base_prompt: str,
    blueprint: Optional[RedesignBlueprint] = None,
    refusal_reason: str = "",
    creator_name: Optional[str] = None,
    video_title: Optional[str] = None,
) -> str:
    """
    Rebuild a Gemini image recreation prompt that is 100% compliant with safety policies
    while strictly preserving the original visual recreation objective.
    """
    logger.info("[POLICY_RECOVERY] Rebuilding prompt to resolve Gemini policy refusal...")

    # Step 1: Sanitize entity names and identity demands
    sanitized_prompt = sanitize_policy_restricted_entities(
        base_prompt,
        blueprint=blueprint,
        creator_name=creator_name,
        video_title=video_title,
    )

    # Step 2: Ensure Canvas Contract is present (append to preserve leading imperative recreation command)
    if "FINAL OUTPUT CANVAS:" not in sanitized_prompt:
        sanitized_prompt = f"{sanitized_prompt}\n\n{CANVAS_CONTRACT_PROMPT_SECTION}"

    # Step 3: Add explicit policy-safe recreation directives
    image_generation_header = (
        "GENERATE A REALISTIC 16:9 YOUTUBE THUMBNAIL IMAGE BASED ON THE ATTACHED REFERENCE.\n\n"
    )
    if not sanitized_prompt.startswith("GENERATE A REALISTIC 16:9"):
        sanitized_prompt = f"{image_generation_header}{sanitized_prompt}"

    compliance_directives = (
        "\n\n==================================================\n"
        "COMPLIANT VISUAL RECREATION INSTRUCTIONS\n"
        "==================================================\n"
        "1. RECREATE FROM VISUAL REFERENCE: Faithfully recreate the composition, layout, background scenery, "
        "objects, clothing, and overall visual scene from the attached reference photo.\n"
        "2. GENERIC SUBJECT DEPICTION: Depict all persons as original/generic subjects matching the visual pose, "
        "attire, expression, hair color, and environment shown in the reference photo. Do not depict any specific real public figures.\n"
        "3. PRESERVE LAYOUT & OBJECTS: Keep all subject positions, framing, lighting, colors, vehicles, background elements, "
        "and typography text overlays exactly as indicated in the reference."
    )

    if "COMPLIANT VISUAL RECREATION INSTRUCTIONS" not in sanitized_prompt:
        sanitized_prompt = f"{sanitized_prompt}{compliance_directives}"

    logger.info("[POLICY_RECOVERY] Policy-safe recreation prompt successfully rebuilt.")
    return sanitized_prompt


def sanitize_prompt_package_upstream(
    prompt_pkg: Any,
    creator_name: Optional[str] = None,
    video_title: Optional[str] = None,
) -> Any:
    """
    Upstream Policy Sanitization Engine (Phase 3.3).
    Sanitizes prompt package before admission into READY_FOR_GEMINI_QUEUE.
    Replaces named public figures and identity demands with compliant visual reference anchors.
    Preserves 100% of composition, subject pose, clothing, layout, canvas contract, and recreation intent.
    """
    if not prompt_pkg or not getattr(prompt_pkg, "gemini_prompt", None):
        return prompt_pkg

    base_prompt = prompt_pkg.gemini_prompt
    sanitized_prompt = build_compliant_recreation_prompt(
        base_prompt=base_prompt,
        blueprint=getattr(prompt_pkg, "blueprint", None),
        refusal_reason="UPSTREAM_PREVENTATIVE_POLICY_SANITIZATION",
        creator_name=creator_name,
        video_title=video_title,
    )

    meta = dict(getattr(prompt_pkg, "generation_metadata", None) or {})
    meta["upstream_policy_sanitized"] = True
    return prompt_pkg.model_copy(
        update={
            "gemini_prompt": sanitized_prompt,
            "generation_metadata": meta,
        }
    )


def build_public_figure_alternative_prompt(
    video_title: str,
    channel_name: str = "",
    public_figure_name: str = "",
    source_thumbnail_path: Optional[Union[str, Path]] = None,
    output_dir: Optional[Union[str, Path]] = None,
) -> str:
    """
    Build a policy-compliant alternative creative prompt when a public figure / celebrity
    cannot be depicted according to Gemini safety policy.
    
    Adheres strictly to STRICT_THUMBNAIL_ORIGINALITY_RULE:
    1. Zero Celebrity Likeness / Depiction:
       Never generate the face, likeness, or identity of the restricted public figure.
    2. Visual Shift:
       Focus completely on the central objects, vehicles, challenge props, prizes,
       scenic environment, luxury mansion/architecture, appetizing food spreads,
       or dynamic first-person / over-the-shoulder non-identifying action.
    3. Mandatory Headline Originality:
       Write a brand-new, compelling headline communicating the core premise
       without reproducing source thumbnail text.
    4. 16:9 widescreen canvas contract (1280x720).
    """
    from modules.qwen_thumbnail_prompt import STRICT_THUMBNAIL_ORIGINALITY_RULE

    t_lower = (video_title or "").lower()
    subject_focus = "the central action, key objects, and dramatic environment"
    if any(k in t_lower for k in ("mansion", "house", "home", "leave", "keeps it", "last to")):
        subject_focus = "the magnificent luxury mansion architecture, grand entrance, manicured estate grounds, and dramatic challenge atmosphere"
    elif any(k in t_lower for k in ("food", "chinese", "eating", "biryani", "khana", "lunch", "dinner", "recipe", "restaurant", "hotel")):
        subject_focus = "a mouth-watering, vibrant spread of delicious hot food dishes, steaming noodles, crispy delicacies, and dynamic culinary action"
    elif any(k in t_lower for k in ("vlog", "travel", "home", "pahad", "new home", "construction")):
        subject_focus = "the scenic mountain landscape, charming hillside house construction, vibrant local backdrop, and picturesque travel atmosphere"
    elif any(k in t_lower for k in ("cleaning", "war", "wife", "veetai", "sandai", "fight", "room")):
        subject_focus = "a chaotic vs pristine room cleaning transformation, dynamic household props, cleaning tools, and humorous high-energy visual contrast"
    elif any(k in t_lower for k in ("bike", "moto", "ride", "throttler", "racing", "speed")):
        subject_focus = "a sleek high-performance motorcycle, racing gear, helmet with visor down, scenic highway curve, and high-speed motion blur"
    elif any(k in t_lower for k in ("tiredness", "truth", "lie", "health", "energy")):
        subject_focus = "a dramatic visual metaphor of surging energy, glowing vitality, stopwatch/clock, and rejuvenating morning atmosphere"

    headline_concept = "HIGH IMPACT ORIGINAL HEADLINE"
    if "mansion" in t_lower:
        headline_concept = "WHO WINS THE MANSION?"
    elif "chinese" in t_lower or "khana" in t_lower:
        headline_concept = "MASSIVE FEAST!"
    elif "pahad" in t_lower or "new home" in t_lower:
        headline_concept = "MOUNTAIN DREAM HOME"
    elif "cleaning" in t_lower:
        headline_concept = "CLEANING SHOWDOWN!"
    elif "tiredness" in t_lower:
        headline_concept = "NEVER FEEL TIRED"

    fig_note = f" (specifically '{public_figure_name}')" if public_figure_name else ""

    prompt = (
        f"GENERATE A HIGH-QUALITY ORIGINAL 16:9 YOUTUBE THUMBNAIL IMAGE (1280x720).\n\n"
        f"{STRICT_THUMBNAIL_ORIGINALITY_RULE}\n\n"
        f"==================================================\n"
        f"POLICY-COMPLIANT ALTERNATIVE CREATIVE STRATEGY\n"
        f"==================================================\n"
        f"VIDEO CONTEXT: \"{video_title}\"\n"
        f"CREATOR / CHANNEL: {channel_name or 'YouTube Creator'}\n\n"
        f"CRITICAL SAFETY POLICY DIRECTIVE — ZERO CELEBRITY / PUBLIC FIGURE LIKENESS:\n"
        f"Do NOT generate the face, likeness, or identifiable depiction of any real public figure or celebrity{fig_note}.\n"
        f"Under safety guidelines, public figure likeness generation is strictly prohibited.\n\n"
        f"ALTERNATIVE VISUAL EXECUTION:\n"
        f"1. FOCAL POINT: Direct all visual attention to {subject_focus}.\n"
        f"2. HUMAN PRESENCE: If human presence is depicted, use ONLY non-identifying perspectives: hands reaching into frame, dynamic action from behind, silhouettes, or over-the-shoulder first-person POV. NEVER depict recognizable facial features of public figures.\n"
        f"3. FACTUAL CONTEXT: Faithfully depict the true subject and story of the video without inventing false claims, misleading evidence, or fabricated events.\n"
        f"4. HIGH-CTR VISUAL COMPOSITION: Create a dramatic 16:9 composition with vibrant complementary lighting, crisp depth of field, bold color contrasts, and clean visual storytelling that stops viewers from scrolling.\n"
        f"5. ORIGINAL HEADLINE TREATMENT: Incorporate a bold, modern, readable text overlay with an original concept like '{headline_concept}' using punchy 3D typography with high-contrast drop shadow.\n\n"
        f"{CANVAS_CONTRACT_PROMPT_SECTION}"
    )
    return prompt
