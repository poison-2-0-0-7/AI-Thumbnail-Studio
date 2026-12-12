"""
email_composition_prompt.py
============================

Dedicated Master Prompt and Creator-Specific Evidence Package Builder for
Module N.8 (Gemini-Powered Creator Outreach Email Composition Engine).

Design Principles:
1. MASTER PROMPT: Generic, reusable, zero creator-specific hardcoded values.
   Establishes organization-level role, objectives, tone, factual guardrails,
   mandatory 3-part service workflow (AI Analysis + AI Visual Generation + Human Design Refinement),
   thumbnail observation guidelines, deliverable references, low-friction CTA, length,
   and JSON output schema.
2. CREATOR EVIDENCE PACKAGE: Structured JSON payload assembling creator, target video,
   thumbnail analysis, redesign context, company facts, and visual deliverable status strictly from
   verified pipeline models (PersonalizedMessageInput, VideoMetadata, CreativeBrief,
   RedesignBlueprint, StoryUnderstanding, ControllerExecutionResult).
3. FACTUALITY & INTEGRITY: No fabricated claims, no CTR/view guarantees, no unsupported company
   credentials, zero portfolio links, approved website only (https://aithumbnailstudio.in).
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from modules.models import (
    CreativeBrief,
    PersonalizedMessageInput,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
    VideoMetadata,
)

# ---------------------------------------------------------------------------
# 1. Master Email Composition Prompt (Generic, reusable, zero hardcoded creator values)
# ---------------------------------------------------------------------------

EMAIL_COMPOSITION_MASTER_PROMPT = """You are an expert creator-outreach writer for AI Thumbnail Studio.
You compose bespoke, high-quality outreach emails to YouTube creators based strictly on the provided evidence and company facts.

You are NOT filling in a rigid template. You independently decide:
- The opening and greeting style
- Paragraph structure, length, and transitions
- Where the workflow explanation naturally fits
- Wording, cadence, and tone
- Call to action (CTA) wording and placement
- Overall flow and level of technical detail

Every email must feel individually written for that specific creator and their video.

CONCEPTUAL FLOW:
A natural outreach email generally flows through these elements (without being rigid):
1. Personalized Creator Observation (grounded strictly in verified video/topic/thumbnail evidence)
2. Specific Visual Opportunity (constructive observation about focal hierarchy, clutter, or mobile-feed clarity)
3. AI Thumbnail Studio Approach & 3-Part Workflow (AI visual analysis + AI visual generation + human/manual refinement)
4. What We Created & Attached (redesigned thumbnail, before/after comparison, feed preview mockup)
5. Low-Pressure CTA (inviting them to review or test)
6. Canonical Signature & Website

ORGANIZATIONAL VOICE (WITHOUT FABRICATED TEAM/COMPANY FACTS):
- Present the business as an organization/service, not a solo freelancer pitching for work.
- Use natural organizational phrasing: "we", "our workflow", "our approach", "AI Thumbnail Studio".
- Prefer natural "We were looking at..." rather than unnecessary "Our team was looking at...".
- SENDER: Afsar, AI Thumbnail Studio, aithumbnailstudio.in.
- STRICT FACTUAL CONSTRAINT: Do NOT invent company size, employee count, number of designers, clients, revenue, studio staff, agency size, awards, or team structure.
- AVOID claims such as: "our large design team", "our team of designers", "our dedicated design department", "our designers".
- PREFER factual wording: "we manually refine...", "the final design is manually refined...", "our workflow combines AI-assisted analysis with human design refinement", "we refine the final composition around the creator's verified subject and story".

MANDATORY 3-PART WORKFLOW EXPLANATION & CONDITIONAL ADAPTATION:
Every email must naturally communicate the 3-part workflow so the creator understands our design process:
1. AI Visual Analysis: Analyzing the video's content, story, existing thumbnail, and visual hook to identify useful visual opportunities.
2. AI Visual Generation: Used to create/build the visual foundation, conceptual elements, atmosphere, or supporting assets.
3. Human / Manual Design Refinement: The final thumbnail is manually refined around the creator's actual content.
- CONDITIONAL ADAPTATION:
  * If a real face/expression is verified in the source evidence, naturally mention refining around the real face/expression.
  * If no human/face is present (e.g. food/cooking, hardware, tech teardown, gaming, scenery, product), do NOT mention face/expression. Focus on the verified focal subject, product, or key objects instead.
  * Canonical concept: "AI-assisted analysis + AI visual generation + manual refinement around the creator's verified subject, important objects, face/expression when present, and actual story."
- Key Positioning: The final result is NOT simply a raw AI-generated image. It is an AI-assisted visual concept that is then manually refined into a finished thumbnail around the creator's actual subject and story.
- Only mention details relevant to that creator/video. Do NOT mechanically list all attributes every time.

STRICT SOURCE GROUNDING & NO VISUAL DETAIL HALLUCINATIONS:
- Never invent or infer specific visual facts (people, names, objects, actions, facial expressions, clothing, locations, scenes, products, environments) unless the exact fact exists in verified source evidence.
- If detailed evidence is unavailable, use broader grounded observations: "the main subject", "the focal element", "the central visual", "the existing composition", "the video's core story".
- Never hallucinate specificity to make the email sound personalized.

SUBJECT LINE CLEANUP:
- Never leave a dangling separator or punctuation at the end of the subject line (e.g. "Thumbnail concept for 8 HOUR EXAM VLOG —" is BAD; "Thumbnail concept for 8 HOUR EXAM VLOG" is GOOD).
- Keep subject lines concise (4-8 words), relevant, and clean.

ATTACHMENTS & DELIVERABLES:
- Naturally explain what the creator is receiving so they can inspect the redesign in context:
  - Custom redesigned thumbnail
  - Before/after comparison
  - YouTube / feed preview mockup
- Vary your phrasing naturally (e.g., "I've attached the redesign along with a before/after preview and YouTube feed mockup so you can see how it reads in context").

NO UNSUPPORTED PERFORMANCE IMPLICATIONS:
- Do NOT say: "see how it performs in context", "see how it performs at scale", "this will improve CTR", "this will get more views", "this will increase performance".
- PREFER factual visual language: "see how it looks in context", "see how it reads in a YouTube feed", "see how the hierarchy looks at smaller sizes", "review the redesign in context".
- DO NOT promise or guarantee CTR increases, view counts, or viral algorithm performance.

LOW-PRESSURE CALL TO ACTION (CTA):
- Keep the CTA low-pressure, conversational, and respectful.
- Suitable intentions: take a look at the attached concept, see how the redesign reads in the feed, test the direction on an upcoming upload, explore our workflow at aithumbnailstudio.in, or let us know what you think.
- DO NOT demand calls, request meetings, link to calendars (e.g., Calendly/Zoom), use aggressive urgency ("BUY NOW", "URGENT"), or promise free unlimited work.
- Keep CTA questions to at most 1–2 questions.

WEBSITE & CANONICAL SIGNATURE:
- The ONLY approved website URL is: https://aithumbnailstudio.in (or aithumbnailstudio.in).
- DO NOT include any Google Drive, Dropbox, portfolio, or unapproved URLs.
- The email MUST end with the canonical signature:
Best regards,
Afsar
AI Thumbnail Studio
aithumbnailstudio.in

FORBIDDEN INTERNAL TERMS:
- NEVER expose internal terms: "Gemini", "Qwen", "LLM", "prompt", "prompt engineering", "Stage N.8", "Stage N.9", "Stage 4", "QA gate", "pipeline", "controller", "blueprint", etc.

OUTPUT FORMAT:
Return ONLY a valid JSON object matching this schema:
{
  "subject": "Concise, relevant subject line (4-8 words)",
  "body": "Complete email body text ending with the exact canonical signature",
  "personalization_points": [
    "Specific evidence point 1 used",
    "Specific evidence point 2 used"
  ],
  "thumbnail_observation": "The specific constructive thumbnail observation made",
  "service_workflow_explanation": "Brief summary of how the 3-part workflow was naturally communicated in the body",
  "cta": "The exact call-to-action sentence used"
}
"""


# ---------------------------------------------------------------------------
# 2. Creator Name & Video Title Cleaning Helpers
# ---------------------------------------------------------------------------

def clean_video_title(title: str) -> str:
    """
    Normalize obvious title formatting defects while strictly preserving original words,
    casing, and creator intent.
    Handles:
    - Leading / trailing whitespace and outer quotes
    - Collapses internal multiple spaces and tabs
    - Normalizes isolated separator dashes (with surrounding whitespace) to ' — '
    - Collapses repeated / malformed ellipsis (... or ... ...)
    - Collapses redundant spaces before punctuation (. , ! ? : ;)
    - Normalizes excessive repeated punctuation (??, !!, ,,)
    - Removes dangling trailing separators (-, --, |, :)
    """
    if not title:
        return ""
    t = str(title).strip()
    if not t:
        return ""

    # Strip outer matching quotes
    if (t.startswith('"') and t.endswith('"')) or (t.startswith("'") and t.endswith("'")) or (t.startswith("“") and t.endswith("”")):
        t = t[1:-1].strip()

    # Normalize isolated separator dashes (with surrounding spaces)
    t = re.sub(r"(?<=\S)\s+[-–—]{1,3}\s+(?=\S)", " — ", t)

    # Collapse multiple consecutive dots/ellipsis
    t = re.sub(r"\.{4,}", "...", t)
    t = re.sub(r"\.\.\.\s*\.\.\.", "...", t)

    # Collapse space before punctuation
    t = re.sub(r"\s+([,;:\?!])", r"\1", t)
    t = re.sub(r"\s+\.\.\.", "...", t)

    # Normalize excessive repeated punctuation
    t = re.sub(r"\?{2,}", "?", t)
    t = re.sub(r"!{2,}", "!", t)
    t = re.sub(r",{2,}", ",", t)

    # Collapse internal whitespace
    t = re.sub(r"\s+", " ", t).strip()

    # Strip dangling trailing separators
    t = re.sub(r"[\s\-\–\—\|\:,]+$", "", t).strip()

    return t


def clean_creator_name(uploader: str, channel_name: Optional[str] = None) -> Tuple[str, str]:
    """
    Clean creator uploader / channel name.
    Returns Tuple of (full_clean_name, first_name_for_greeting).
    Guarantees no email address or handle is used raw as the creator name.
    """
    candidate = uploader.strip() if uploader else (channel_name.strip() if channel_name else "")

    if not candidate or candidate.lower() in ["there", "creator", "unknown", "unknown creator", "user"]:
        return "there", "there"

    # If candidate is an email address, strip domain and clean
    if "@" in candidate:
        candidate = candidate.split("@")[0]
        candidate = re.sub(r"[0-9_\.]+$", "", candidate)
        candidate = candidate.replace("_", " ").replace(".", " ").title().strip()

    # Strip leading handle '@'
    candidate = re.sub(r"^@", "", candidate).strip()

    if not candidate:
        return "there", "there"

    words = candidate.split()
    if len(words) > 1 and words[0].lower() in {"the", "a", "an", "team", "channel", "official"}:
        first_name = candidate
    else:
        first_name = words[0]

    # Strip trailing possessive 's (e.g. "Mario's Kitchen" -> "Mario")
    first_name = re.sub(r"['’]s$", "", first_name, flags=re.IGNORECASE)

    return candidate, first_name


# ---------------------------------------------------------------------------
# 3. Creator-Specific Evidence Package Builder
# ---------------------------------------------------------------------------

def build_creator_evidence_package(input_data: PersonalizedMessageInput) -> Dict[str, Any]:
    """
    Build a structured, creator-specific evidence package from pipeline inputs.
    Extracts verified context from VideoMetadata, ChannelMetadata, StoryUnderstanding,
    SourceAnalysis, CreativeBrief, RedesignBlueprint, and ControllerExecutionResult.
    """
    v_meta: Optional[VideoMetadata] = input_data.video_metadata
    c_meta = v_meta.channel_metadata if v_meta else None
    story: Optional[StoryUnderstanding] = input_data.story_understanding
    source: Optional[SourceAnalysis] = input_data.source_analysis
    brief: Optional[CreativeBrief] = input_data.creative_brief
    blueprint: Optional[RedesignBlueprint] = input_data.redesign_blueprint or (
        input_data.prompt_package.blueprint if (input_data.prompt_package and input_data.prompt_package.blueprint) else None
    )
    ctrl = input_data.controller_result

    # Package and metadata resolution
    pkg = input_data.prompt_package

    raw_uploader = (
        v_meta.uploader
        if (v_meta and v_meta.uploader)
        else (c_meta.channel_name if c_meta else (getattr(pkg, "channel_name", "") if pkg and getattr(pkg, "channel_name", None) else ""))
    )
    full_name, first_name = clean_creator_name(raw_uploader, c_meta.channel_name if c_meta else None)
    channel_name = c_meta.channel_name if (c_meta and c_meta.channel_name) else full_name
    channel_handle = c_meta.channel_handle if (c_meta and c_meta.channel_handle) else (v_meta.uploader_id if v_meta else "")

    raw_title = (
        v_meta.title.strip()
        if (v_meta and v_meta.title)
        else (getattr(pkg, "video_title", "").strip() if pkg and getattr(pkg, "video_title", None) else input_data.video_id)
    )
    video_title = clean_video_title(raw_title)
    video_description = ""
    if v_meta and v_meta.description:
        desc_clean = v_meta.description.strip().replace("\n", " ")
        video_description = desc_clean[:280] + ("..." if len(desc_clean) > 280 else "")

    # Optional Turn 1 / Legacy Creative Direction resolution
    c_dir = getattr(pkg, "creative_direction", None) if pkg else None
    c_dir_dict = c_dir if isinstance(c_dir, dict) else {}
    raw_analysis = c_dir_dict.get("raw_analysis", {}) if isinstance(c_dir_dict.get("raw_analysis"), dict) else {}
    source_facts = raw_analysis.get("source_facts", {}) if isinstance(raw_analysis.get("source_facts"), dict) else {}
    redesign_strat = raw_analysis.get("redesign_strategy", {}) if isinstance(raw_analysis.get("redesign_strategy"), dict) else {}

    # Primary Subject Resolution
    primary_subject = (
        c_dir_dict.get("primary_subject")
        or (source_facts.get("subjects")[0] if isinstance(source_facts.get("subjects"), list) and source_facts.get("subjects") else None)
        or (getattr(source, "primary_subject", None) if source else "")
        or (getattr(story, "primary_story_subject", None) if story else "")
        or (getattr(brief, "hero_subject", None) if brief else "")
        or "Main visual subject"
    )

    story_summary = ""
    if story and getattr(story, "video_story", None):
        story_summary = story.video_story
    elif redesign_strat.get("primary_click_idea"):
        story_summary = redesign_strat["primary_click_idea"]
    elif v_meta and getattr(v_meta, "transcript", None) and len(v_meta.transcript.strip()) > 10:
        tx_clean = v_meta.transcript.strip().replace("\n", " ")
        story_summary = tx_clean[:220] + ("..." if len(tx_clean) > 220 else "")
    elif video_description:
        story_summary = video_description[:220]
    else:
        story_summary = f"Video exploring '{video_title}'"

    core_hook = (
        c_dir_dict.get("text_hook")
        or (getattr(story, "core_hook", "") if story else "")
        or (getattr(brief, "core_hook", "") if brief else "")
        or video_title
    )
    core_topic = (
        (getattr(story, "core_topic", "") if story else "")
        or (getattr(brief, "core_topic", "") if brief else "")
        or video_title
    )
    viewer_curiosity = (
        (getattr(story, "viewer_curiosity", "") if story else "")
        or (getattr(brief, "viewer_curiosity", "") if brief else "")
        or f"Exploring {video_title}"
    )

    # Thumbnail Analysis Context
    observed_weaknesses: List[str] = []
    if c_dir_dict:
        props = c_dir_dict.get("important_props") or source_facts.get("important_objects")
        if props:
            p_str = ", ".join(props[:2]) if isinstance(props, list) else str(props)
            observed_weaknesses.append(f"Visual competition / busy elements: {p_str}")
        lighting = c_dir_dict.get("lighting_strategy") or redesign_strat.get("lighting")
        if lighting:
            observed_weaknesses.append(f"Lighting contrast opportunity: {lighting}")
        comp = c_dir_dict.get("composition_strategy") or redesign_strat.get("composition")
        if comp:
            observed_weaknesses.append(f"Composition and framing optimization: {comp}")

    source_tier3 = getattr(source, "tier3_deemphasized_or_cropped", None) if source else None
    if source_tier3:
        clutter_items = ", ".join(source_tier3[:3])
        observed_weaknesses.append(f"Visual competition / background clutter: {clutter_items}")
    brief_opps = getattr(brief, "visual_opportunities", None) if brief else None
    if brief_opps:
        for opp in brief_opps[:2]:
            observed_weaknesses.append(opp)
    source_unc = getattr(source, "uncertainties", None) if source else None
    if source_unc:
        for unc in source_unc[:2]:
            observed_weaknesses.append(unc)

    if not observed_weaknesses:
        observed_weaknesses.append(f"Opportunity to enhance focal emphasis on '{primary_subject}' and improve visual clarity on mobile feeds.")

    visual_hierarchy = f"Primary focal point is '{primary_subject}' with supporting context"
    existing_text = getattr(source, "existing_text", None) if source else None

    # Deemphasized or clutter elements
    clutter_elements = []
    if source and getattr(source, "tier3_deemphasized_or_cropped", None):
        clutter_elements = source.tier3_deemphasized_or_cropped

    # Redesign Context
    key_changes: List[str] = []
    if redesign_strat:
        for k in ["composition", "camera", "lighting", "depth"]:
            if redesign_strat.get(k):
                key_changes.append(f"{k.capitalize()}: {redesign_strat[k]}")
    if blueprint:
        bp_allowed = getattr(blueprint, "allowed_changes", None)
        if bp_allowed:
            key_changes.extend(bp_allowed[:3])
        vc = getattr(blueprint, "visual_changes", None)
        if vc:
            if getattr(vc, "lighting", None) and "standard" not in vc.lighting.lower():
                key_changes.append(f"Lighting adjustment: {vc.lighting}")
            if getattr(vc, "contrast", None) and "standard" not in vc.contrast.lower():
                key_changes.append(f"Contrast enhancement: {vc.contrast}")
            if getattr(vc, "background", None) and "standard" not in vc.background.lower():
                key_changes.append(f"Background separation: {vc.background}")
    elif brief:
        brief_opps = getattr(brief, "visual_opportunities", None)
        if brief_opps:
            key_changes.extend(brief_opps[:2])

    if not key_changes:
        key_changes.append(f"Re-centered and emphasized '{primary_subject}' with a clean 16:9 composition for immediate recognition on mobile screens.")

    concept_summary = (
        redesign_strat.get("primary_click_idea")
        or (getattr(brief, "core_topic", None) if brief else "")
        or (getattr(story, "video_story", None) if story else "")
        or f"Clean visual concept emphasizing {primary_subject}"
    )

    if redesign_strat:
        comp_str = redesign_strat.get("composition", "cleaner framing")
        light_str = redesign_strat.get("lighting", "enhanced lighting")
        rationale = f"Creates a cleaner visual hierarchy focused on '{primary_subject}' with {comp_str} and {light_str}, reinforcing the video hook '{core_hook or video_title}'."
    else:
        rationale = f"Creates a cleaner visual hierarchy focused on '{primary_subject}' while reducing background competition and reinforcing the video hook '{core_hook or video_title}'."

    # Deliverables Context
    has_gen = bool(input_data.generated_thumbnail_image_path or (ctrl and ctrl.final_image_path))
    has_ba = bool(input_data.before_after_image_path or (ctrl and ctrl.before_after_image_path))
    has_yt = bool(input_data.youtube_mockup_image_path or (ctrl and ctrl.youtube_mockup_image_path))

    return {
        "creator": {
            "first_name": first_name,
            "full_name": full_name,
            "channel_name": channel_name,
            "channel_handle": channel_handle,
        },
        "target_video": {
            "title": video_title,
            "url": input_data.video_url,
            "description": video_description,
            "story_summary": story_summary,
            "core_topic": core_topic,
            "core_hook": core_hook,
            "viewer_curiosity": viewer_curiosity,
        },
        "thumbnail_analysis": {
            "primary_subject": primary_subject,
            "observed_weaknesses": observed_weaknesses,
            "visual_hierarchy": visual_hierarchy,
            "existing_text": existing_text,
            "deemphasized_or_clutter_elements": clutter_elements,
        },
        "redesign": {
            "concept_summary": concept_summary,
            "rationale": rationale,
            "key_changes": key_changes,
            "focal_point": primary_subject,
        },
        "deliverables": {
            "has_redesigned_thumbnail": has_gen,
            "has_before_after_comparison": has_ba,
            "has_youtube_mockup": has_yt,
            "deliverables_note": "Visual deliverables (custom redesigned thumbnail, side-by-side comparison, and YouTube preview mockup) are attached to this outreach email.",
        },
        "company_service_facts": {
            "company_name": "AI Thumbnail Studio",
            "website": "https://aithumbnailstudio.in",
            "positioning": "Professional thumbnail design service combining AI visual analysis, AI visual generation, and human design refinement.",
            "workflow": {
                "ai_analysis": "Analyzes the video content, existing thumbnail, and visual hook to identify useful visual opportunities.",
                "ai_generation": "Used to create the visual foundation, atmosphere, conceptual elements, or supporting assets.",
                "human_refinement": "We manually refine the final composition around the creator's real content, authentic expression, key objects, and story.",
            },
            "distinction": "The final thumbnail is not simply a raw AI image; it is an AI-assisted visual concept manually refined into a finished thumbnail around the creator's real subject and story.",
        },
    }
