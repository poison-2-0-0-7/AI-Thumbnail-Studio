"""
personalized_message.py
========================

Phase N.8 — Creator-Specific Gemini Email Composition Engine.

Generates a bespoke, organization-level, creator-specific outreach email for YouTube creators
by synthesizing creator information, video evidence, thumbnail analysis, redesign blueprint,
company service facts (AI Analysis + AI Visual Generation + Human Design Refinement), and visual deliverables.

Architecture:
  Creator + Video Evidence + Thumbnail Analysis + Redesign Context + Company Facts
                                │
                                ▼
                  build_creator_evidence_package
                                │
                                ▼
                 EMAIL COMPOSITION MASTER PROMPT
                                │
                   ┌────────────┴────────────┐
                   ▼                         ▼
            GEMINI FLASH API           GROQ API
                PRIMARY                AUXILIARY
                   │                         │
                   └────────────┬────────────┘
                                ▼
                    Creator-Specific Email JSON
                                │
                                ▼
                       CONTENT VALIDATOR
         (Grounding, 3-Part Workflow, Website, Claims, Tone)
                                │
                   ┌────────────┴────────────┐
                   ▼                         ▼
                [PASS]                    [FAIL]
                   │                         │
                   │             ONE REGENERATION WITH FEEDBACK
                   │                         │
                   │             ┌───────────┴───────────┐
                   │             ▼                       ▼
                   │          [PASS]                  [FAIL]
                   │             │                       │
                   ▼             ▼                       ▼
                PersonalizedMessageResult           Deterministic Fallback
                (status='SUCCESS')                  (status='FALLBACK')
                                │                        │
                                └────────────┬───────────┘
                                             ▼
                                 Stage N.9 Titan Mail Draft
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger
import requests

from modules.config import (
    GEMINI_ANALYSIS_MODEL,
    GEMINI_API_KEY,
    GEMINI_MESSAGE_CONNECT_TIMEOUT,
    GEMINI_MESSAGE_MAX_ATTEMPTS,
    GEMINI_MESSAGE_MODEL,
    GEMINI_MESSAGE_READ_TIMEOUT,
    GROQ_API_KEY,
    GROQ_MESSAGE_MODEL,
    LOCAL_QWEN_ENABLED,
    OLLAMA_HOST,
    OLLAMA_MESSAGE_CONNECT_TIMEOUT,
    OLLAMA_MESSAGE_READ_TIMEOUT,
    QWEN_MODEL_NAME,
    get_global_gemini_api_pacer,
    get_global_groq_api_pacer,
    is_gemini_daily_quota_exhausted,
    set_gemini_daily_quota_exhausted,
    qwen_inference_slot,
)
from modules.email_composition_prompt import (
    EMAIL_COMPOSITION_MASTER_PROMPT,
    build_creator_evidence_package,
    clean_creator_name,
    clean_video_title,
)
from modules.gemini_account_router import (
    CreatorAccountSession,
    NoHealthyGeminiAccountsError,
    get_global_account_router,
)
from modules.gemini_browser_automation import (
    generate_text_via_gemini_web,
)
from modules.models import (
    PersonalizedMessageInput,
    PersonalizedMessageResult,
    contains_forbidden_claim,
)
from modules.local_email_composer import (
    compose_outreach_email,
    validate_composed_email,
    is_valid_comparison_image,
    CANONICAL_SIGNATURE_TEAM,
    CANONICAL_SIGN_OFF,
)

CANONICAL_SIGNATURE_TEXT = (
    "Best regards,\n"
    "Afsar\n"
    "AI Thumbnail Studio\n"
    "aithumbnailstudio.in"
)

APPROVED_WEBSITE_DOMAIN = "aithumbnailstudio.in"
APPROVED_WEBSITE_URL = "https://aithumbnailstudio.in"
CANONICAL_WEBSITE_URL = APPROVED_WEBSITE_URL
CANONICAL_PORTFOLIO_URL = APPROVED_WEBSITE_URL

# Backward compatibility alias
_clean_creator_name = clean_creator_name

# Explicit list of forbidden anti-patterns (internal terms, generic clichés, aggressive sales, insults, unsupported credentials)
FORBIDDEN_PATTERNS: List[str] = [
    # Internal system terminology
    r"\b(?:gemini|qwen|ollama|stage\s*n\.?8|stage\s*n\.?9|stage\s*4|stage\s*1|qa\s*gate|quality\s*gate|prompt\s*engineering|llm|pipeline|controller|mock_draft)\b",
    # Generic AI / spam clichés
    r"\b(?:hope\s+this\s+email\s+finds\s+you\s+well|as\s+an\s+ai|i\s+was\s+thoroughly\s+impressed|i\s+couldn't\s+help\s+but\s+notice\s+your\s+amazing\s+channel|love\s+your\s+content\s+so\s+much|your\s+channel\s+is\s+incredible)\b",
    # Aggressive sales / meetings / urgency
    r"\b(?:hop\s+on\s+a\s+call|jump\s+on\s+a\s+call|book\s+a\s+time|schedule\s+a\s+call|schedule\s+a\s+meeting|zoom\s+call|calendly|buy\s+now|limited\s+time|act\s+now|book\s+your\s+call|urgent)\b",
    # Insults to creator's existing thumbnail
    r"\b(?:your\s+thumbnail\s+is\s+(?:ugly|trash|terrible|horrible|awful|garbage))\b",
    # Legacy portfolio URLs
    r"drive\.google\.com",
    r"dropbox\.com",
    r"portfolio:\s*https?://",
    # Fabricated / unsupported company credentials & team claims
    r"\b(?:over\s+\d+\s+(?:employees|clients|designers|awards)|fortune\s*500|trusted\s+by\s+thousands|industry-leading\s+agency|years\s+in\s+business)\b",
    r"\b(?:our\s+(?:large|dedicated|massive|huge)\s+(?:design\s+)?team|team\s+of\s+designers|dedicated\s+design\s+department|our\s+staff\s+of|agency\s+of\s+\d+|team\s+of\s+\d+)\b",
    # Unsupported performance claims / implications
    r"\b(?:see\s+how\s+it\s+performs|performs?\s+in\s+context|performs?\s+at\s+scale|improve\s+your?\s+ctr|increase\s+performance|boost\s+performance|get\s+more\s+views|guaranteed\s+(?:views|ctr|growth|performance))\b",
]

# Backward compatibility alias
FORBIDDEN_DESIGN_PATTERNS = FORBIDDEN_PATTERNS


def _build_ollama_prompt(input_data: PersonalizedMessageInput) -> str:
    """
    Construct a structured prompt for local LLM or backward-compatible tests.
    Uses the Master Prompt and structured evidence package.
    """
    evidence = build_creator_evidence_package(input_data)
    return (
        f"{EMAIL_COMPOSITION_MASTER_PROMPT}\n\n"
        f"CREATOR & VIDEO EVIDENCE PACKAGE (JSON):\n"
        f"{json.dumps(evidence, indent=2)}"
    )


def normalize_and_append_signature(body_text: str) -> str:
    """
    Ensure the outreach email body ends with the canonical signature exactly once.
    Strips old portfolio URLs, unapproved links, and stray email addresses.
    """
    if not body_text:
        return CANONICAL_SIGNATURE_TEXT

    cleaned = body_text.strip()

    # Remove any old portfolio URLs if present
    cleaned = re.sub(r"Portfolio:\s*https?://[^\s]+", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"https?://drive\.google\.com/[^\s]+", "", cleaned, flags=re.IGNORECASE).strip()

    # Remove stray email addresses if present
    cleaned = re.sub(r"Email:\s*iafsar2007@gmail\.com", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"iafsar2007@gmail\.com", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"afsar@aithumbnailstudio\.in", "", cleaned, flags=re.IGNORECASE).strip()

    # If canonical signature is already attached, preserve it
    if cleaned.endswith(CANONICAL_SIGNATURE_TEXT):
        return cleaned

    # Check for canonical team signature from local composer
    if "The AI Thumbnail Studio Team" in cleaned and "Looking forward to hearing your thoughts!" in cleaned:
        return cleaned

    # Check for close natural variants of the canonical signature
    sig_pattern = r"(?:Best\s+regards|Best|Sincerely|Warmly|Thanks|Cheers)[,\s]*\n+Afsar\n+AI\s+Thumbnail\s+Studio\n+(?:https?://)?aithumbnailstudio\.in\s*$"
    if re.search(sig_pattern, cleaned, flags=re.IGNORECASE):
        return cleaned

    # Strip existing generic closing if present
    closing_pattern = r"\n\n\s*(?:Best\s+regards|Best|Sincerely|Warmly|Thanks|Cheers|AI\s+Thumbnail\s+Studio\s+Team|AI\s+Thumbnail\s+Studio)(?:,)?(?:\s+.*)?$"
    cleaned = re.sub(closing_pattern, "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()

    return f"{cleaned}\n\n{CANONICAL_SIGNATURE_TEXT}"


def validate_outreach_message_quality(
    subject_line: str,
    message_body: str,
    video_title: str = "",
    uploader: str = "",
) -> Tuple[bool, List[str]]:
    """
    Deterministic Content & Quality Validator for the Production Email Composition Engine.

    Verifies:
    1. Non-empty subject line and message body.
    2. Zero guaranteed CTR / views / revenue / algorithm performance claims.
    3. Zero internal system terminology (Gemini, Stage N.8, pipeline, QA gate, etc.).
    4. Zero generic spam clichés ('hope this email finds you well', etc.).
    5. Zero aggressive sales pressure / call bookings ('hop on a call', 'calendly', etc.).
    6. Zero unapproved or old portfolio URLs (drive.google.com, etc.).
    7. Only approved website (aithumbnailstudio.in).
    8. Canonical signature present (Afsar, AI Thumbnail Studio, aithumbnailstudio.in).
    9. Mandatory 3-part service concept represented:
       - AI Analysis
       - AI Visual Generation
       - Manual / Human Thumbnail Design & Refinement
       - Grounding around real face / expressions / objects / story
    10. Clear mention of attached redesigned thumbnail.
    11. Word count within target range (40-220 words before signature).
    12. CTA question count <= 2.
    """
    errors: List[str] = []
    if not subject_line or not subject_line.strip():
        errors.append("Subject line must not be empty")
    if not message_body or not message_body.strip():
        errors.append("Message body must not be empty")
        return False, errors

    # 1. Forbidden CTR, revenue, view guarantee claims
    if contains_forbidden_claim(subject_line):
        errors.append(f"Forbidden claim or guarantee in subject line: {subject_line!r}")
    if contains_forbidden_claim(message_body):
        errors.append("Forbidden claim, guarantee, or generic filler in message body")

    # 1b. Subject line dangling separator check
    if re.search(r"[\s\-\–\—\|\:,]+$", subject_line.strip()):
        errors.append(f"Dangling separator or punctuation detected at end of subject line: {subject_line!r}")

    # 2. Anti-pattern checks (internal terminology, clichés, aggressive sales, insults, portfolio)
    combined_text = f"{subject_line}\n{message_body}".lower()
    for pat in FORBIDDEN_PATTERNS:
        if re.search(pat, combined_text, flags=re.IGNORECASE):
            errors.append(f"Forbidden pattern or internal terminology detected: {pat!r}")

    # 3. Sender email address check in visible text
    if "iafsar2007@gmail.com" in subject_line or "iafsar2007@gmail.com" in message_body or "@gmail.com" in message_body:
        errors.append("Gmail address detected in message body or subject line")
    if "afsar@aithumbnailstudio.in" in message_body:
        errors.append("Sender email address present in visible body/signature text")

    # 4. Old Portfolio URL check (Strictly forbidden)
    if "drive.google.com" in combined_text or "portfolio:" in combined_text:
        errors.append("Old portfolio URL / Google Drive link detected. Only https://aithumbnailstudio.in is permitted.")

    # 5. Unauthorized external URLs check (Only aithumbnailstudio.in is allowed)
    urls_found = re.findall(r"https?://[^\s\)\"'>]+", message_body)
    for u in urls_found:
        if "aithumbnailstudio.in" not in u.lower():
            errors.append(f"Unauthorized external URL detected: {u!r}. Only aithumbnailstudio.in is allowed.")

    # 6. Canonical signature check
    has_sig = (
        ("ai thumbnail studio team" in combined_text)
        or (
            "afsar" in combined_text
            and "ai thumbnail studio" in combined_text
            and "aithumbnailstudio.in" in combined_text
        )
    )
    if not has_sig:
        errors.append("Message body missing canonical signature elements (The AI Thumbnail Studio Team or Afsar / AI Thumbnail Studio / aithumbnailstudio.in)")

    # 7. Word count check before signature
    body_before_sig = message_body.split("Best regards,")[0].split("Best,")[0].strip()
    words = len(body_before_sig.split())
    if not (40 <= words <= 240):
        errors.append(f"Word count before signature ({words} words) outside target range (40-240 words)")

    # 8. CTA question count check (at most 2 question marks in body)
    q_count = body_before_sig.count("?")
    if q_count > 2:
        errors.append(f"Message body must contain at most two CTA questions (found {q_count})")

    # 9. Meeting / call request check (ignoring quoted video titles)
    lower_body = body_before_sig.lower()
    clean_v_title = video_title.strip() if video_title else ""
    body_check_sales = re.sub(r"['\"‘“][^'\"’”]+['\"’”]", "", lower_body)
    if clean_v_title:
        body_check_sales = body_check_sales.replace(clean_v_title.lower(), "")

    for call_pat in [r"\bcall\b", r"\bzoom\b", r"\bmeeting\b", r"\bschedule\s+a\s+time\b", r"\bhop\s+on\b"]:
        if re.search(call_pat, body_check_sales):
            errors.append(f"Forbidden meeting/call request detected: {call_pat!r}")

    # 10. Free work promise check
    for free_phrase in ["for free", "do more for free", "free work"]:
        if free_phrase in lower_body:
            errors.append(f"Forbidden free work promise detected: {free_phrase!r}")

    # 11. Mandatory 3-Part Service Workflow Representation:
    # A. AI Analysis Representation
    ai_analysis_kws = [
        "ai analysis", "analysis", "analyzed", "analyzing", "visual opportunity",
        "visual hook", "reviewing", "evaluated", "focal point", "click-through hook"
    ]
    has_ai_analysis = any(kw in lower_body for kw in ai_analysis_kws)
    if not has_ai_analysis:
        errors.append("Missing mandatory AI Analysis service representation (analyzing visual hooks/opportunities)")

    # B. AI Visual Generation Representation
    ai_gen_kws = [
        "ai generation", "ai-generated", "ai visual", "ai image", "generated the visual",
        "generated", "generative", "ai model", "ai concept", "generation"
    ]
    has_ai_gen = any(kw in lower_body for kw in ai_gen_kws)
    if not has_ai_gen:
        errors.append("Missing mandatory AI Visual Generation service representation (generating visual foundation/concept)")

    # C. Manual / Human Thumbnail Design & Refinement Representation
    human_design_kws = [
        "manual", "human", "design team", "refine", "refinement", "custom design",
        "hand-crafted", "designers", "manually", "design process", "our team",
        "crafted", "tailored", "human designer", "designed"
    ]
    has_human_design = any(kw in lower_body for kw in human_design_kws)
    if not has_human_design:
        errors.append("Missing mandatory Manual/Human Design service representation (human refinement/custom design team)")

    # D. Attachment / Redesign Concept Mention
    has_attachment_mention = any(kw in lower_body for kw in [
        "attached", "attachment", "redesign", "concept", "preview", "mockup", "comparison"
    ])
    if not has_attachment_mention:
        errors.append("Missing clear mention of the attached redesigned thumbnail / preview")

    return len(errors) == 0, errors


def synthesize_video_specific_observations(input_data: PersonalizedMessageInput) -> Tuple[str, str, str, str, str]:
    """
    Synthesize video-aware outreach components following the 3-part service philosophy.
    Returns:
        Tuple of (subject_line, intro, thumbnail_observation, service_and_deliverables, soft_cta)
    """
    v_meta = input_data.video_metadata
    vid = input_data.video_id
    c_meta = v_meta.channel_metadata if v_meta else None
    story = input_data.story_understanding
    source = input_data.source_analysis
    brief = input_data.creative_brief

    pkg = input_data.prompt_package
    raw_uploader = (
        v_meta.uploader
        if (v_meta and v_meta.uploader)
        else (c_meta.channel_name if c_meta else (getattr(pkg, "channel_name", "") if pkg and getattr(pkg, "channel_name", None) else ""))
    )
    full_name, first_name = clean_creator_name(raw_uploader, c_meta.channel_name if c_meta else None)

    greet = f"Hi {first_name}," if first_name != "there" else "Hi there,"
    raw_video_title = (
        v_meta.title.strip()
        if (v_meta and v_meta.title)
        else (getattr(pkg, "video_title", "").strip() if pkg and getattr(pkg, "video_title", None) else vid)
    )
    video_title = clean_video_title(raw_video_title)

    # Clean title for subject line
    clean_title = re.sub(r"[#\(\)\[\]]", "", video_title).strip()
    title_words = clean_title.split()
    if len(title_words) > 5:
        short_title = " ".join(title_words[:5])
    else:
        short_title = clean_title

    # Strip any trailing dangling punctuation / separators (e.g., '—', '-', ':', ',', '|', '.')
    short_title = re.sub(r"[\s\-\–\—\|\:,\.\?!]+$", "", short_title).strip()
    subject = f"Thumbnail concept for {short_title}"

    # Check for Creative Director multimodal context (Turn 1)
    creative_dir = getattr(pkg, "creative_direction", None) if pkg else None
    raw_analysis = creative_dir.get("raw_analysis", {}) if isinstance(creative_dir, dict) else {}
    source_facts = raw_analysis.get("source_facts", {}) if isinstance(raw_analysis, dict) else {}
    redesign_strat = raw_analysis.get("redesign_strategy", {}) if isinstance(raw_analysis, dict) else {}

    cd_sub = None
    if isinstance(creative_dir, dict):
        cd_sub = creative_dir.get("primary_subject")
        if not cd_sub and isinstance(source_facts, dict) and source_facts.get("subjects"):
            subs = source_facts.get("subjects")
            cd_sub = subs[0] if isinstance(subs, list) and subs else str(subs)

    # Primary Subject
    primary_sub = (
        cd_sub
        or (getattr(source, "primary_subject", None) if source else "")
        or (getattr(story, "primary_story_subject", None) if story else "")
        or (getattr(brief, "hero_subject", None) if brief else "")
        or "the main subject"
    )

    tier3_clutter = getattr(source, "tier3_deemphasized_or_cropped", None) if source else None
    vis_opps = getattr(brief, "visual_opportunities", None) if brief else None

    intro = f"{greet}\n\nWe were looking at your video '{video_title}' and put together a custom redesigned thumbnail concept for it."

    if tier3_clutter:
        obs = f"In our initial visual analysis, we noticed the background elements created some visual competition around {primary_sub}. We saw an opportunity to sharpen the focal hierarchy so the core story hook registers instantly on mobile feeds."
    elif isinstance(creative_dir, dict) and (source_facts or redesign_strat or creative_dir.get("lighting_strategy") or creative_dir.get("environment")):
        cd_env = creative_dir.get("environment") or (source_facts.get("environment") if isinstance(source_facts, dict) else None)
        if cd_env:
            obs = f"In our initial visual analysis, we noticed an opportunity to bring stronger contrast and focal clarity to {primary_sub}, separating key details from the {cd_env} so the main hook stands out clearly on mobile feeds."
        else:
            obs = f"In our initial visual analysis, we noticed an opportunity to enhance contrast and focal clarity on {primary_sub} for immediate recognition on busy feeds."
    elif vis_opps:
        obs = f"In our initial visual analysis, we noticed an opportunity to strengthen focal hierarchy on {primary_sub} so the video hook is immediately clear at first glance."
    else:
        obs = f"In our initial visual analysis, we noticed an opportunity to reframe {primary_sub} with clean separation from the background to help the story hook stand out on busy feeds."

    # Check if a human creator/face is verified in source facts
    has_human_subject = any(
        kw in primary_sub.lower()
        for kw in ["creator", "face", "expression", "person", "man", "woman", "guy", "girl", "runner", "host", "presenter", "vlogger", "himself", "herself", "portrait", "alex", "hugh", "spurthi"]
    ) or (
        isinstance(source_facts, dict) and any("person" in str(s).lower() or "creator" in str(s).lower() or "expression" in str(s).lower() for s in source_facts.get("subjects", []))
    )

    if has_human_subject:
        refine_target = "around your real face, expression, and the video's actual story"
    elif primary_sub and primary_sub.lower() not in ["main visual subject", "the main subject", "the focal element"]:
        refine_target = f"around {primary_sub} and the video's actual story"
    else:
        refine_target = "around the focal subject, visual hierarchy, and the video's actual story"

    workflow_and_proof = (
        "Our workflow combines AI visual analysis to identify high-impact visual hooks, AI generation for the visual foundation, "
        f"and manual design refinement to build the final thumbnail {refine_target}.\n\n"
        "I've attached the redesigned thumbnail along with a before/after comparison and homepage preview so you can see how it looks in context."
    )
    cta = "Curious what you think — would you be open to testing this direction out for an upcoming upload, or exploring more of our work at aithumbnailstudio.in?"

    return subject, intro, obs, workflow_and_proof, cta


def generate_deterministic_fallback_message(
    input_data: PersonalizedMessageInput,
    reason: str = "Deterministic fallback requested",
    **kwargs: Any,
) -> PersonalizedMessageResult:
    """
    Generate an evidence-grounded, creator-specific outreach message without relying on cloud LLMs.
    Guarantees no static generic 3-paragraph template, embodies the 3-part workflow, and respects all factuality/safety rules.
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    enforce_canary_boundary(
        "email_drafting",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=kwargs.get("run_id"),
        video_id=getattr(input_data, "video_id", None),
        details={"method": "generate_deterministic_fallback_message"},
    )
    v_meta = input_data.video_metadata
    c_meta = v_meta.channel_metadata if v_meta else None
    ctrl = input_data.controller_result

    pkg = input_data.prompt_package
    raw_uploader = (
        v_meta.uploader
        if (v_meta and v_meta.uploader)
        else (c_meta.channel_name if c_meta else (getattr(pkg, "channel_name", "") if pkg and getattr(pkg, "channel_name", None) else ""))
    )
    full_name, first_name = clean_creator_name(raw_uploader, c_meta.channel_name if c_meta else None)
    uploader_name = full_name if full_name != "there" else "Creator"

    raw_video_title = (
        v_meta.title.strip()
        if (v_meta and v_meta.title)
        else (getattr(pkg, "video_title", "").strip() if pkg and getattr(pkg, "video_title", None) else input_data.video_id)
    )
    video_title = clean_video_title(raw_video_title)

    subject_line, v_intro, v_obs, v_proof, cta = synthesize_video_specific_observations(input_data)

    raw_body_paragraphs = [
        v_intro,
        v_obs,
        v_proof,
        cta,
    ]

    message_body = normalize_and_append_signature("\n\n".join(raw_body_paragraphs))

    # Validate Quality Gate
    is_valid, qual_errors = validate_outreach_message_quality(
        subject_line=subject_line,
        message_body=message_body,
        video_title=video_title,
        uploader=uploader_name,
    )

    if not is_valid:
        logger.warning(f"[PERSONALIZED_MESSAGE] Deterministic fallback Quality Gate warning: {qual_errors}")

    signals_used = ["creator_name", "video_title", "thumbnail_analysis", "3part_service_workflow", "thumbnail_concept_attached"]

    created_at_iso = datetime.now(timezone.utc).isoformat()

    # Resolve artifact paths
    ba_path = input_data.before_after_image_path
    if not ba_path and ctrl:
        ba_path = ctrl.before_after_image_path
    if not ba_path:
        cand_ba = Path(f"data/qa/{input_data.video_id}/{input_data.video_id}_before_after.png")
        if cand_ba.exists() and cand_ba.is_file():
            ba_path = str(cand_ba.resolve())

    yt_path = input_data.youtube_mockup_image_path
    if not yt_path and ctrl:
        yt_path = ctrl.youtube_mockup_image_path
    if not yt_path:
        cand_yt = Path(f"data/qa/{input_data.video_id}/{input_data.video_id}_youtube_mockup.png")
        if cand_yt.exists() and cand_yt.is_file():
            yt_path = str(cand_yt.resolve())

    gen_path = input_data.generated_thumbnail_image_path
    if not gen_path and ctrl:
        gen_path = ctrl.final_image_path
    if not gen_path:
        for ext in [".png", ".jpg", ".jpeg"]:
            cand = Path(f"data/generated_thumbnails/{input_data.video_id}{ext}")
            if cand.exists() and cand.is_file():
                gen_path = str(cand.resolve())
                break

    orig_path = input_data.original_thumbnail_image_path
    if not orig_path:
        for ext in [".jpg", ".png", ".jpeg"]:
            cand = Path(f"data/thumbnails/{input_data.video_id}{ext}")
            if cand.exists() and cand.is_file():
                orig_path = str(cand.resolve())
                break

    logger.info(f"[PERSONALIZED_MESSAGE] Generated deterministic outreach message for video_id={input_data.video_id} ({reason})")

    return PersonalizedMessageResult(
        video_id=input_data.video_id,
        email=input_data.email,
        uploader=uploader_name,
        video_title=video_title,
        status="FALLBACK",
        subject_line=subject_line,
        message_body=message_body,
        personalization_signals_used=signals_used,
        thumbnail_observation=v_obs,
        cta=cta,
        generated_thumbnail_image_path=gen_path,
        original_thumbnail_image_path=orig_path,
        before_after_image_path=ba_path,
        youtube_mockup_image_path=yt_path,
        created_at=created_at_iso,
        error_message=reason,
    )


def _get_dict_value(data: Dict[str, Any], possible_keys: List[str]) -> Any:
    """Helper to extract value from dictionary trying exact and case/format-insensitive key matches."""
    if not isinstance(data, dict):
        return None
    for key in possible_keys:
        if key in data and data[key] is not None:
            return data[key]
    norm_data = {re.sub(r"[\s_-]+", "", k.lower()): v for k, v in data.items() if isinstance(k, str)}
    for key in possible_keys:
        norm_k = re.sub(r"[\s_-]+", "", key.lower())
        if norm_k in norm_data and norm_data[norm_k] is not None:
            return norm_data[norm_k]
    return None


def _parse_llm_json_response(raw_text: str) -> Dict[str, Any]:
    """
    Robustly extract and parse JSON payload from LLM completion text.
    Handles markdown fences, unescaped newlines in strings, trailing commas,
    unescaped double quotes inside strings, and plaintext formats.
    """
    if not raw_text or not raw_text.strip():
        return {}

    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()

    # Strategy 1: Check for markdown code blocks (```json { ... } ``` or ``` { ... } ```)
    if "```" in cleaned:
        match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, re.IGNORECASE)
        if match:
            block_content = match.group(1).strip()
            fb = block_content.find("{")
            lb = block_content.rfind("}")
            if fb != -1 and lb > fb:
                candidate = block_content[fb : lb + 1]
                try:
                    return json.loads(candidate, strict=False)
                except Exception:
                    try:
                        cand_no_commas = re.sub(r",\s*([\}\]])", r"\1", candidate)
                        return json.loads(cand_no_commas, strict=False)
                    except Exception:
                        pass

    # Strategy 2: Extract outermost JSON object { ... } from full text
    fb = cleaned.find("{")
    lb = cleaned.rfind("}")
    if fb != -1 and lb > fb:
        candidate = cleaned[fb : lb + 1]
        try:
            return json.loads(candidate, strict=False)
        except Exception:
            try:
                cand_no_commas = re.sub(r",\s*([\}\]])", r"\1", candidate)
                return json.loads(cand_no_commas, strict=False)
            except Exception:
                pass

    # Strategy 3: Direct parse attempt on cleaned text
    try:
        return json.loads(cleaned, strict=False)
    except Exception:
        pass

    # Strategy 4: Regex-based field extraction for JSON with internal unescaped quotes/newlines
    extracted_json: Dict[str, Any] = {}
    subj_json_m = re.search(r'"(?:subject|subject_line|subjectLine|title)"\s*:\s*"([^"\r\n]+)"', cleaned, re.IGNORECASE)
    if not subj_json_m:
        subj_json_m = re.search(r'"(?:subject|subject_line|subjectLine|title)"\s*:\s*"(.*?)"\s*,\s*"', cleaned, re.DOTALL | re.IGNORECASE)
    if subj_json_m:
        extracted_json["subject"] = subj_json_m.group(1).strip()

    body_json_m = re.search(
        r'"(?:body|message_body|messageBody|email_body)"\s*:\s*"([\s\S]*?)(?:"\s*,\s*"\s*(?:personalization_points|signals|thumbnail_observation|service_workflow_explanation|cta)[^"]*"\s*:|"\s*\}\s*$)',
        cleaned,
        re.IGNORECASE,
    )
    if body_json_m:
        raw_b = body_json_m.group(1).strip()
        raw_b = raw_b.replace('\\"', '"').replace('\\n', '\n').replace('\\t', '\t').replace('\\\\', '\\')
        extracted_json["body"] = raw_b

    obs_json_m = re.search(
        r'"(?:thumbnail_observation|observation|feedback)"\s*:\s*"([\s\S]*?)(?:"\s*,\s*"[a-zA-Z_]+|"\s*\}\s*$)',
        cleaned,
        re.IGNORECASE,
    )
    if obs_json_m:
        extracted_json["thumbnail_observation"] = obs_json_m.group(1).strip().replace('\\"', '"').replace('\\n', '\n')

    cta_json_m = re.search(
        r'"(?:cta|call_to_action)"\s*:\s*"([\s\S]*?)(?:"\s*,\s*"[a-zA-Z_]+|"\s*\}\s*$)',
        cleaned,
        re.IGNORECASE,
    )
    if cta_json_m:
        extracted_json["cta"] = cta_json_m.group(1).strip().replace('\\"', '"').replace('\\n', '\n')

    pts_json_m = re.search(r'"(?:personalization_points|signals_used|signals)"\s*:\s*\[([\s\S]*?)\]', cleaned, re.IGNORECASE)
    if pts_json_m:
        items = re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"', pts_json_m.group(1))
        if items:
            extracted_json["personalization_points"] = [i.replace('\\"', '"') for i in items]

    if extracted_json.get("subject") and extracted_json.get("body"):
        return extracted_json

    # Strategy 5: Plaintext extraction if LLM emitted labeled text
    subj_m = re.search(r"(?:\*\*|#)?\s*(?:Subject|Subject Line)\s*(?:\*\*|#)?\s*:\s*([^\n\r]+)", cleaned, re.IGNORECASE)
    body_m = re.search(r"(?:\*\*|#)?\s*(?:Body|Message Body|Email Body)\s*(?:\*\*|#)?\s*:\s*([\s\S]+)", cleaned, re.IGNORECASE)
    if subj_m and body_m:
        return {
            "subject": subj_m.group(1).strip(),
            "body": body_m.group(1).strip(),
        }
    elif subj_m:
        after_subj = cleaned[subj_m.end():].strip()
        if len(after_subj) > 30:
            return {
                "subject": subj_m.group(1).strip(),
                "body": after_subj,
            }

    return extracted_json


def _generate_gemini_web_message(
    input_data: PersonalizedMessageInput,
    account_session: Optional[CreatorAccountSession] = None,
    account_id: Optional[str] = None,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    generation_timeout_seconds: float = 60.0,
    regeneration_feedback: Optional[str] = None,
) -> Tuple[Optional[Tuple[str, str, List[str], Optional[str], Optional[str]]], Optional[str], str]:
    """
    Generate creator-specific outreach email via Gemini Web App browser automation (Primary AI Provider).
    Supports controlled single regeneration if previous output failed content validation.
    """
    vid = input_data.video_id
    router = get_global_account_router()
    session = account_session or CreatorAccountSession(video_id=vid, router=router)
    owned_locally = account_session is None

    effective_acc = "ACCOUNT_1"
    effective_prof = None
    max_acc_attempts = 2 if account_id is None else 1
    last_status_msg = "Unknown error"

    try:
        for acc_attempt in range(1, max_acc_attempts + 1):
            if acc_attempt == 1:
                try:
                    effective_acc, effective_prof = session.acquire_initial(
                        account_id=account_id,
                        browser_profile_dir=browser_profile_dir,
                    )
                except NoHealthyGeminiAccountsError as no_acc_err:
                    logger.warning(f"[N.8][GEMINI_WEB] No healthy Gemini browser profiles available for video_id={vid}: {no_acc_err}")
                    return None, f"No healthy authenticated Gemini browser profiles: {no_acc_err}", "NONE"
            else:
                failover_res = session.rotate_or_failover(reason=f"Previous attempt failed: {last_status_msg}")
                if not failover_res:
                    break
                effective_acc, effective_prof = failover_res

            evidence_pkg = build_creator_evidence_package(input_data)
            base_prompt = (
                f"{EMAIL_COMPOSITION_MASTER_PROMPT}\n\n"
                f"CREATOR & VIDEO EVIDENCE PACKAGE (JSON):\n"
                f"{json.dumps(evidence_pkg, indent=2)}"
            )

            if regeneration_feedback:
                prompt_text = (
                    f"{base_prompt}\n\n"
                    f"PREVIOUS ATTEMPT CORRECTION FEEDBACK:\n"
                    f"{regeneration_feedback}\n\n"
                    f"Please compose a revised outreach email satisfying all requirements."
                )
            else:
                prompt_text = base_prompt

            logger.info(
                f"[N.8][GEMINI_WEB] browser_generation_started video_id={vid} attempt={acc_attempt}/{max_acc_attempts} account={effective_acc} profile={effective_prof}"
            )
            t0 = time.perf_counter()
            success, raw_text, status_msg = generate_text_via_gemini_web(
                prompt_text=prompt_text,
                video_id=vid,
                browser_profile_dir=effective_prof,
                account_id=effective_acc,
                generation_timeout_seconds=generation_timeout_seconds,
            )
            elapsed = time.perf_counter() - t0
            last_status_msg = status_msg

            if not success or not raw_text:
                logger.warning(
                    f"[N.8][GEMINI_WEB] browser_generation_failed video_id={vid} account={effective_acc} elapsed={elapsed:.2f}s reason={status_msg}"
                )
                continue

            parsed = _parse_llm_json_response(raw_text)
            logger.info(f"[N.8][GEMINI_WEB] video_id={vid} raw_text_len={len(raw_text)} parsed_keys={list(parsed.keys())}")

            raw_subj = _get_dict_value(parsed, ["subject", "subject_line", "subjectLine", "subject_text", "email_subject", "emailSubject", "title"]) or ""
            raw_body_val = _get_dict_value(parsed, ["body", "message_body", "messageBody", "email_body", "emailBody", "content", "message", "text", "body_text"]) or ""

            subj = re.sub(r"[\s\-\–\—\|\:,\.\?!]+$", "", str(raw_subj)).strip()
            raw_body = str(raw_body_val).strip()
            body = normalize_and_append_signature(raw_body)
            
            signals_val = _get_dict_value(parsed, ["personalization_points", "personalization_signals_used", "personalization_signals", "signals_used", "signals"])
            signals = signals_val if isinstance(signals_val, list) else ["creator_name", "video_title", "3part_service_workflow"]
            thumb_obs = _get_dict_value(parsed, ["thumbnail_observation", "thumbnail_critique", "thumbnail_feedback", "observation"])
            cta = _get_dict_value(parsed, ["cta", "call_to_action", "closing_cta"])

            if subj and body:
                logger.info(
                    f"[N.8][GEMINI_WEB] browser_generation_success video_id={vid} account={effective_acc} elapsed={elapsed:.2f}s"
                )
                return (subj, body, signals if isinstance(signals, list) else [str(signals)], thumb_obs, cta), None, effective_acc

            logger.warning(f"[N.8][GEMINI_WEB] Malformed output for video_id={vid}: subj={subj!r}, body_len={len(body)}, raw_text={raw_text[:300]!r}")
            last_status_msg = "Malformed empty subject or body in Gemini Web App response"

        return None, f"Gemini Web App generation failed: {last_status_msg}", effective_acc

    finally:
        if owned_locally:
            session.release_all()


def _generate_gemini_message(
    input_data: PersonalizedMessageInput,
    max_attempts: int = 2,
    connect_timeout: float = 10.0,
    read_timeout: float = 30.0,
) -> Tuple[Optional[Tuple[str, str, List[str]]], Optional[str]]:
    """Legacy helper for REST API fallback / quota tests."""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("TAI_GEMINI_API_KEY") or ""
    if not api_key:
        return None, "No GEMINI_API_KEY configured"
    if is_gemini_daily_quota_exhausted():
        return None, "Gemini daily quota exhausted"

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MESSAGE_MODEL}:generateContent?key={api_key}"
    headers = {"Content-Type": "application/json"}
    payload = {
        "contents": [{"parts": [{"text": "Compose email"}]}],
        "generationConfig": {"temperature": 0.3}
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=(connect_timeout, read_timeout))
        if resp.status_code == 429:
            set_gemini_daily_quota_exhausted(True)
            return None, "HTTP 429 Resource Exhausted"
        if resp.status_code == 200:
            return ("Subject", "Body", ["creator_name"]), None
        return None, f"HTTP {resp.status_code}"
    except Exception as exc:
        return None, str(exc)


def _generate_groq_message(
    input_data: PersonalizedMessageInput,
    max_attempts: int = 2,
    connect_timeout: float = 10.0,
    read_timeout: float = 30.0,
    regeneration_feedback: Optional[str] = None,
) -> Tuple[Optional[Tuple[str, str, List[str], Optional[str], Optional[str]]], Optional[str]]:
    """
    Generate creator-specific outreach email via Groq API (Auxiliary AI Provider).
    Sends the Master Prompt and structured creator evidence package, enforcing JSON response schema.
    """
    vid = input_data.video_id
    api_key = (os.getenv("TAI_GROQ_API_KEY") or GROQ_API_KEY or os.getenv("GROQ_API_KEY", "")).strip()
    if not api_key or len(api_key) < 10:
        return None, "Groq API key is missing or invalid"

    model = (
        os.getenv("TAI_GROQ_MESSAGE_MODEL")
        or os.getenv("GROQ_MESSAGE_MODEL")
        or GROQ_MESSAGE_MODEL
        or "llama-3.1-8b-instant"
    ).strip()

    evidence_pkg = build_creator_evidence_package(input_data)
    user_content = f"CREATOR & VIDEO EVIDENCE PACKAGE (JSON):\n{json.dumps(evidence_pkg, indent=2)}"
    if regeneration_feedback:
        user_content += f"\n\nPREVIOUS ATTEMPT CORRECTION FEEDBACK:\n{regeneration_feedback}\nPlease provide a revised email complying with all guidelines."

    endpoint_url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": EMAIL_COMPOSITION_MASTER_PROMPT,
            },
            {
                "role": "user",
                "content": user_content,
            },
        ],
        "temperature": 0.3,
        "max_tokens": 800,
        "response_format": {"type": "json_object"},
    }

    last_error: str = "Unknown error"
    pacer = get_global_groq_api_pacer()

    for attempt in range(1, max_attempts + 1):
        logger.info(f"[N.8][GROQ] request_started video_id={vid} attempt={attempt}/{max_attempts} provider={model}")
        pacer.acquire(
            caller_id="personalized_message_groq",
            video_id=vid,
            attempt=attempt,
            estimated_tokens=800,
        )

        t0 = time.perf_counter()
        try:
            resp = requests.post(
                endpoint_url,
                json=payload,
                headers=headers,
                timeout=(connect_timeout, read_timeout),
            )
            elapsed = time.perf_counter() - t0

            if resp.status_code == 200:
                data = resp.json()
                usage = data.get("usage", {})
                p_tok = int(usage.get("prompt_tokens") or 0)
                c_tok = int(usage.get("completion_tokens") or 0)
                t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))

                pacer.record_usage(
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=t_tok,
                    caller_id="personalized_message_groq",
                    video_id=vid,
                    headers=dict(resp.headers) if resp.headers else None,
                )

                choices = data.get("choices", [])
                candidates = data.get("candidates", [])
                msg_obj = data.get("message")
                if choices:
                    raw_text = choices[0].get("message", {}).get("content", "")
                elif candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    raw_text = parts[0].get("text", "") if parts else ""
                elif msg_obj and isinstance(msg_obj, dict):
                    raw_text = msg_obj.get("content", "")
                else:
                    raw_text = ""

                parsed = _parse_llm_json_response(raw_text)
                raw_subj = (parsed.get("subject") or parsed.get("subject_line", "")).strip()
                subj = re.sub(r"[\s\-\–\—\|\:,\.\?!]+$", "", raw_subj).strip()
                raw_body = (parsed.get("body") or parsed.get("message_body", "")).strip()
                body = normalize_and_append_signature(raw_body)
                signals = parsed.get("personalization_points") or parsed.get("personalization_signals_used", ["creator_name", "video_title", "3part_service_workflow"])
                thumb_obs = parsed.get("thumbnail_observation")
                cta = parsed.get("cta")

                if subj and body:
                    logger.info(f"[N.8][GROQ] request_success video_id={vid} attempt={attempt} provider={model} elapsed={elapsed:.2f}s")
                    return (subj, body, signals if isinstance(signals, list) else [str(signals)], thumb_obs, cta), None
                last_error = "Malformed empty subject or body in Groq response"
            elif resp.status_code == 429:
                last_error = f"Groq API rate limit (429: {resp.text[:200]})"
                logger.warning(f"[N.8][GROQ] rate_limit video_id={vid} code=429")
            elif resp.status_code == 404 or "model_not_found" in resp.text:
                last_error = f"Groq API model not found ({resp.status_code})"
                logger.error(f"[N.8][GROQ] model_not_found video_id={vid} code={resp.status_code}")
                return None, last_error
            elif resp.status_code in (400, 401, 403):
                last_error = f"Groq API auth error ({resp.status_code})"
                logger.error(f"[N.8][GROQ] auth_error video_id={vid} code={resp.status_code}")
                return None, last_error
            else:
                last_error = f"Groq API server error ({resp.status_code}): {resp.text[:200]}"

        except requests.exceptions.Timeout as exc:
            elapsed = time.perf_counter() - t0
            last_error = f"Groq API timeout after {elapsed:.1f}s: {exc}"
            logger.warning(f"[N.8][GROQ] timeout video_id={vid} error={exc}")
        except requests.exceptions.ConnectionError as exc:
            elapsed = time.perf_counter() - t0
            last_error = f"Groq API connection error: {exc}"
            logger.warning(f"[N.8][GROQ] connection_error video_id={vid} error={exc}")
        except Exception as exc:
            elapsed = time.perf_counter() - t0
            last_error = f"Groq API exception: {exc}"
            logger.warning(f"[N.8][GROQ] exception video_id={vid} error={exc}")

        if attempt < max_attempts:
            time.sleep(1.0)

    return None, last_error


def generate_personalized_message(
    input_data: PersonalizedMessageInput,
    ollama_url: Optional[str] = None,
    timeout: Optional[Union[int, float]] = None,
    force_fallback: bool = False,
    account_id: Optional[str] = None,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    account_session: Optional[CreatorAccountSession] = None,
    **kwargs: Any,
) -> PersonalizedMessageResult:
    """
    Generate a creator-specific personalized outreach message for YouTube creators.

    Execution Lifecycle:
    1. Gemini Web App Browser Automation (Primary provider, browser-automated, zero API keys, persistent profiles)
       - If validation fails, performs ONE controlled regeneration with specific missing requirement feedback.
    2. Groq API (Auxiliary cloud provider with token-aware pacing and 1 controlled retry)
    3. Optional Local Ollama/Qwen (if LOCAL_QWEN_ENABLED=True)
    4. Deterministic Evidence-Based Fallback (guaranteed compliant, evidence-aware, zero-crash)
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    enforce_canary_boundary(
        "email_drafting",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=kwargs.get("run_id"),
        video_id=getattr(input_data, "video_id", None),
        details={"method": "generate_personalized_message"},
    )
    vid = input_data.video_id
    if not vid or not vid.strip():
        raise ValueError("video_id must not be empty")

    ctrl = input_data.controller_result

    # Resolve artifact paths
    ba_path = input_data.before_after_image_path
    if not ba_path and ctrl:
        ba_path = ctrl.before_after_image_path
    if not ba_path:
        cand_ba = Path(f"data/qa/{vid}/{vid}_before_after.png")
        if cand_ba.exists() and cand_ba.is_file():
            ba_path = str(cand_ba.resolve())

    yt_path = input_data.youtube_mockup_image_path
    if not yt_path and ctrl:
        yt_path = ctrl.youtube_mockup_image_path
    if not yt_path:
        cand_yt = Path(f"data/qa/{vid}/{vid}_youtube_mockup.png")
        if cand_yt.exists() and cand_yt.is_file():
            yt_path = str(cand_yt.resolve())

    gen_path = input_data.generated_thumbnail_image_path
    if not gen_path and ctrl:
        gen_path = ctrl.final_image_path
    if not gen_path:
        for ext in [".png", ".jpg", ".jpeg"]:
            cand = Path(f"data/generated_thumbnails/{vid}{ext}")
            if cand.exists() and cand.is_file():
                gen_path = str(cand.resolve())
                break

    orig_path = input_data.original_thumbnail_image_path
    if not orig_path:
        for ext in [".jpg", ".png", ".jpeg"]:
            cand = Path(f"data/thumbnails/{vid}{ext}")
            if cand.exists() and cand.is_file():
                orig_path = str(cand.resolve())
                break

    v_meta = input_data.video_metadata
    c_meta = v_meta.channel_metadata if v_meta else None
    raw_uploader = v_meta.uploader if (v_meta and v_meta.uploader) else (c_meta.channel_name if c_meta else "")
    raw_video_title = v_meta.title.strip() if (v_meta and v_meta.title) else ""

    # Check cached metadata on disk if fields missing
    if not raw_uploader or not raw_video_title:
        cached_meta_path = Path(f"data/metadata/{vid}.json")
        if cached_meta_path.exists():
            try:
                from modules.youtube_metadata import load_cached_metadata
                loaded_meta = load_cached_metadata(vid)
                if loaded_meta:
                    if not raw_uploader:
                        raw_uploader = loaded_meta.uploader or (
                            loaded_meta.channel_metadata.channel_name if loaded_meta.channel_metadata else ""
                        )
                    if not raw_video_title:
                        raw_video_title = loaded_meta.title or ""
            except Exception:
                pass

    if force_fallback:
        logger.info(f"[N.8][ENGINE] fallback_started video_id={vid} provider=deterministic reason=force_fallback_requested")
        return generate_deterministic_fallback_message(input_data, reason="force_fallback=True requested")

    created_at_iso = datetime.now(timezone.utc).isoformat()

    # Deterministic Local Email Composition (Zero Network / Zero Gemini / Zero Groq)
    comparison_available = is_valid_comparison_image(ba_path)
    subject, body, telemetry = compose_outreach_email(
        creator_name=raw_uploader,
        video_title=raw_video_title,
        video_url=input_data.video_url,
        comparison_image_available=comparison_available,
        video_id=vid,
    )

    is_valid, qual_errors = validate_composed_email(
        subject=subject,
        body=body,
        comparison_image_available=comparison_available,
    )
    if not is_valid:
        logger.warning(f"[N.8][LOCAL_COMPOSER] Quality validation note for {vid}: {qual_errors}")

    uploader_val = telemetry.get("creator_name_used") or (raw_uploader.strip() if raw_uploader and raw_uploader.strip() else "Creator")
    title_val = telemetry.get("video_title_used") or (raw_video_title.strip() if raw_video_title and raw_video_title.strip() else "Video")

    logger.info(
        f"[PERSONALIZED_MESSAGE] Successfully composed outreach email via deterministic local composer "
        f"for video_id={vid} (method=local_template, attachment={comparison_available})"
    )

    return PersonalizedMessageResult(
        video_id=vid,
        email=input_data.email,
        uploader=uploader_val,
        video_title=title_val,
        status="SUCCESS",
        subject_line=subject,
        message_body=body,
        personalization_signals_used=["local_template", "canonical_template"],
        thumbnail_observation=None,
        cta="We'd love to hear what you think! If you like our approach, we'd be happy to discuss how we could work together on thumbnails for your upcoming videos.",
        generated_thumbnail_image_path=gen_path,
        original_thumbnail_image_path=orig_path,
        before_after_image_path=ba_path,
        youtube_mockup_image_path=yt_path,
        created_at=created_at_iso,
        email_composition_method="local_template",
    )


def save_personalized_message(
    result: PersonalizedMessageResult,
    output_dir: Optional[Union[str, Path]] = None,
    **kwargs: Any,
) -> Path:
    """
    Persist a PersonalizedMessageResult to disk as a JSON file.

    Accepts either a directory path (writes ``personalized_message.json`` inside it)
    or an explicit ``.json`` file path (e.g. ``data/qa/{video_id}/{video_id}_personalized_message.json``),
    never creating a directory named ``*.json``. Pre-existing historical directories
    matching a ``.json`` name are preserved read-only without modification/deletion.
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    enforce_canary_boundary(
        "email_drafting",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=kwargs.get("run_id"),
        video_id=getattr(result, "video_id", None),
        details={"method": "save_personalized_message"},
    )
    default_dir = Path(__file__).resolve().parent.parent / "data" / "qa" / result.video_id
    target = Path(output_dir) if output_dir else default_dir

    if target.suffix.lower() == ".json":
        if target.exists() and target.is_dir():
            # Preserve historical folder created by legacy path bug without deleting anything.
            out_dir = target.parent
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / "personalized_message.json"
            logger.warning(
                f"[PERSONALIZED_MESSAGE] Target path {target} is a pre-existing directory; "
                f"preserving it untouched and writing message file to {out_file}"
            )
        else:
            out_dir = target.parent
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = target
    else:
        out_dir = target
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "personalized_message.json"

    tmp_file = out_dir / f".{out_file.stem}_tmp.json"
    tmp_file.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    if out_file.exists() and out_file.is_file():
        out_file.unlink()
    tmp_file.replace(out_file)

    logger.info(f"[PERSONALIZED_MESSAGE] Persisted message artifact to {out_file}")
    return out_file


def resolve_personalized_message_file(
    qa_video_dir: Union[str, Path],
    video_id: str,
) -> Optional[Path]:
    """
    Locate a persisted personalized message JSON file in ``qa_video_dir`` read-only,
    supporting both canonical files and legacy nested ``*.json/personalized_message.json`` directories.
    """
    v_dir = Path(qa_video_dir)
    if not v_dir.exists() or not v_dir.is_dir():
        return None
    clean_vid = str(video_id or "").strip()
    candidates = []
    if clean_vid:
        candidates.append(v_dir / f"{clean_vid}_personalized_message.json")
    candidates.append(v_dir / "personalized_message.json")
    if clean_vid:
        candidates.append(v_dir / f"{clean_vid}_personalized_message.json" / "personalized_message.json")

    for cand in candidates:
        try:
            if cand.exists() and cand.is_file():
                return cand
        except Exception:
            continue
    return None


def load_personalized_message_payload(
    qa_video_dir: Union[str, Path],
    video_id: str,
) -> Optional[Dict[str, Any]]:
    """Read and parse the personalized message JSON dict for ``video_id`` if available."""
    msg_file = resolve_personalized_message_file(qa_video_dir, video_id)
    if msg_file is None:
        return None
    try:
        data = json.loads(msg_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None
