"""
personalized_message.py
========================

Phase N.8 — Personalized Outreach Message Generation Module.

Generates a concise, human-sounding, client-appropriate outreach email for YouTube creators
by synthesizing video title and topic context without exposing internal design analysis,
physical subject descriptions, or design-process jargon.

New Outreach Philosophy:
1. Natural personalized opening based on actual video title/content.
2. Briefly state having put together a thumbnail concept for that video.
3. Mention attached artifacts (redesigned thumbnail, before/after, homepage preview).
4. Soft, non-pushy CTA for future uploads.
5. Professional sign-off.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import List, Optional, Tuple, Union

from loguru import logger
import requests

from modules.config import OLLAMA_HOST, QWEN_MODEL_NAME
from modules.models import (
    PersonalizedMessageInput,
    PersonalizedMessageResult,
    contains_forbidden_claim,
)


CANONICAL_SIGNATURE_TEXT = (
    "Best,\n"
    "Afsar\n"
    "AI Thumbnail Studio\n"
    "Portfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
)


# Explicit list of forbidden design-process, criticism, and physical description patterns
FORBIDDEN_DESIGN_PATTERNS: List[str] = [
    r"\bi\s+(?:brought|moved|changed|added|removed|placed|used|framed|pulled|simplified|created\s+a\s+redesign|focused|isolated)\b",
    r"\b(?:your\s+thumbnail|the\s+original\s+thumbnail|the\s+redesign|lacked|blends\s+into|competes\s+with|distracting|visual\s+hierarchy|focal\s+slot|rim\s+lighting|bold\s+text\s+behind)\b",
    r"\b(?:man\s+with|woman\s+with|dark\s+curly\s+hair|mustache|plain\s+t-shirt|short\s+dark\s+hair|beard|plaid\s+shirt|face\s+and\s+upper\s+body)\b",
    r"\b(?:hope\s+this\s+email\s+finds\s+you\s+well|thoroughly\s+impressed|couldn't\s+help\s+but\s+notice)\b",
]


def _clean_creator_name(uploader: str, channel_name: Optional[str] = None) -> Tuple[str, str]:
    """
    Clean creator uploader / channel name.
    Returns Tuple of (full_clean_name, first_name_for_greeting).
    Guarantees no email address or handle is used raw as the creator name.
    """
    candidate = uploader.strip() if uploader else (channel_name.strip() if channel_name else "")

    if not candidate or candidate.lower() in ["there", "creator", "unknown", "unknown creator"]:
        return "there", "there"

    # If candidate is an email address, strip domain
    if "@" in candidate:
        candidate = candidate.split("@")[0]
        candidate = re.sub(r"[0-9_\.]+$", "", candidate)
        candidate = candidate.replace("_", " ").replace(".", " ").title().strip()

    # Strip handle '@' if present
    candidate = re.sub(r"^@", "", candidate).strip()

    if not candidate:
        return "there", "there"

    first_name = candidate.split()[0]
    return candidate, first_name


def _build_ollama_prompt(input_data: PersonalizedMessageInput) -> str:
    """
    Construct a structured prompt for local Ollama instruction-tuned LLM.
    Enforces Human-Pitch Outreach Philosophy — short, friendly, personalized by video content, zero design jargon.
    """
    v_meta = input_data.video_metadata
    c_meta = v_meta.channel_metadata if v_meta else None
    story = input_data.story_understanding

    raw_uploader = v_meta.uploader if (v_meta and v_meta.uploader) else (c_meta.channel_name if c_meta else "")
    full_name, first_name = _clean_creator_name(raw_uploader, c_meta.channel_name if c_meta else None)

    video_title = v_meta.title.strip() if (v_meta and v_meta.title) else input_data.video_id

    transcript_snippet = ""
    if v_meta and v_meta.transcript and len(v_meta.transcript.strip()) > 10:
        snippet = v_meta.transcript.strip()[:200].replace("\n", " ")
        transcript_snippet = f"\n- Video Transcript Snippet: \"{snippet}...\""

    handle_str = f" ({c_meta.channel_handle})" if (c_meta and c_meta.channel_handle) else ""
    topic_summary = (story.core_topic if story else "") or video_title

    prompt = f"""You are a professional YouTube thumbnail designer sending a short, friendly, human outreach email to a creator.

CREATOR & VIDEO INPUTS:
- Creator Name: {first_name}
- Channel/Brand: {full_name}{handle_str}
- Video Title: "{video_title}"{transcript_snippet}
- Topic/Context: {topic_summary}

OUTREACH PHILOSOPHY & MANDATORY STRUCTURE:
1. SUBJECT LINE: Concise and natural (e.g. "A thumbnail idea for your {video_title[:35]} video" or "Thumbnail concept for {video_title[:35]}").
2. GREETING & OPENING: Natural personalized opening referencing their video (e.g. "Hi {first_name}, I came across your {video_title[:35]} video and liked the concept...").
3. THUMBNAIL CONCEPT: Simply state that you put together a thumbnail concept for it.
4. ATTACHMENT MENTION: Mention attachments naturally without explaining how they were made (e.g. "I've attached the redesigned thumbnail along with a quick before/after and homepage preview so you can see how it could look on YouTube.").
5. SOFT CTA: Low-pressure, non-pushy closing (e.g. "Just wanted to share the idea — no pressure at all. If you like the direction, I'd be happy to work on thumbnails for a future upload. Would you be open to trying it out?").
6. SIGNATURE: Must end with the exact canonical signature.

CRITICAL FORBIDDEN RULES:
- NEVER describe the physical appearance of people (e.g. "man with dark curly hair", "mustache", "t-shirt").
- NEVER use design action verbs ("I moved...", "I changed...", "I added...", "I removed...", "I placed...", "I used...", "I framed...").
- NEVER criticize their existing thumbnail ("I noticed your thumbnail...", "lacked...", "blends into...", "was cluttered...").
- NEVER explain internal design decisions or describe the generated image.
- NEVER use corporate or AI clichés ("I hope this email finds you well", "I was thoroughly impressed", "I couldn't help but notice").
- BODY LENGTH: 70 to 120 words before signature.

Return ONLY a valid JSON object:
{{
  "subject_line": "Subject line text",
  "message_body": "Full body text ending with Best,\\nAfsar\\nAI Thumbnail Studio\\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
  "personalization_signals_used": ["creator_name", "video_title"]
}}"""
    return prompt


def normalize_and_append_signature(body_text: str) -> str:
    """
    Ensure the outreach email body ends with the canonical signature exactly once.
    """
    if not body_text:
        return CANONICAL_SIGNATURE_TEXT

    cleaned = body_text.strip()

    # Remove any stray email lines or addresses if present
    cleaned = re.sub(r"Email:\s*iafsar2007@gmail\.com", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"iafsar2007@gmail\.com", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"afsar@aithumbnailstudio\.in", "", cleaned, flags=re.IGNORECASE).strip()

    # If canonical signature is already attached, preserve it
    if cleaned.endswith(CANONICAL_SIGNATURE_TEXT):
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
    Quality Gate Validator enforcing Human Outreach Philosophy.
    Rejects:
    - Empty subject or body
    - Design action verbs ("I moved", "I changed", "I added", "I removed", "I placed", "I used")
    - Design jargon / criticism ("your thumbnail", "original thumbnail", "redesign", "lacked", "blends into")
    - Physical descriptions of subjects ("man with", "mustache", "curly hair", "t-shirt")
    - AI clichés ("hope this email finds you well", "thoroughly impressed")
    - Gmail / sender email addresses in visible body text
    - Missing portfolio URL or canonical signature
    - Word count outside 50-150 words before signature
    """
    errors: List[str] = []
    if not subject_line or not subject_line.strip():
        errors.append("Subject line must not be empty")
    if not message_body or not message_body.strip():
        errors.append("Message body must not be empty")
        return False, errors

    # Forbidden CTR, revenue, or guarantee claims
    if contains_forbidden_claim(subject_line):
        errors.append(f"Forbidden claim or guarantee in subject line: {subject_line!r}")
    if contains_forbidden_claim(message_body):
        errors.append("Forbidden claim, guarantee, or generic filler in message body")

    # Forbidden design-process, critique, or physical description patterns
    combined_text = f"{subject_line}\n{message_body}".lower()
    for pat in FORBIDDEN_DESIGN_PATTERNS:
        if re.search(pat, combined_text):
            errors.append(f"Forbidden design-process, criticism, or physical description pattern detected: {pat!r}")

    # Gmail / sender email address checks
    if "iafsar2007@gmail.com" in subject_line or "iafsar2007@gmail.com" in message_body or "@gmail.com" in message_body:
        errors.append("Gmail address detected in message body or subject line")
    if "afsar@aithumbnailstudio.in" in message_body:
        errors.append("Sender email address present in visible body/signature text")

    # Portfolio link check
    portfolio_url = "https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
    if portfolio_url not in message_body:
        errors.append("Exact portfolio URL missing from message signature")

    # Signature ending check
    if not message_body.endswith(CANONICAL_SIGNATURE_TEXT):
        errors.append("Message body does not end with exact canonical signature")

    # Word count check before signature
    body_before_sig = message_body.split("Best,\nAfsar\nAI Thumbnail Studio")[0].strip()
    words = len(body_before_sig.split())
    if not (50 <= words <= 150):
        errors.append(f"Word count before signature ({words} words) outside target range (50-150 words)")

    # CTA question count check
    q_count = body_before_sig.count("?")
    if q_count > 2:
        errors.append(f"Message body must contain at most one CTA question (found {q_count})")

    # Meeting / call request check
    lower_body = body_before_sig.lower()
    for forbidden_pattern in [r"\bcall\b", r"\bzoom\b", r"\bmeeting\b", r"\bschedule\s+a\s+time\b", r"\bhop\s+on\b"]:
        if re.search(forbidden_pattern, lower_body):
            errors.append(f"Forbidden meeting/call request detected: {forbidden_pattern!r}")

    # Free work promise check
    for free_phrase in ["for free", "do more for free", "free work"]:
        if free_phrase in lower_body:
            errors.append(f"Forbidden free work promise detected: {free_phrase!r}")

    return len(errors) == 0, errors


def synthesize_video_specific_observations(input_data: PersonalizedMessageInput) -> Tuple[str, str, str, str, str]:
    """
    Synthesize video-aware outreach components following the New Outreach Philosophy.
    Returns:
        Tuple of (subject_line, greeting_and_intro, thumbnail_concept, attachments_mention, soft_cta)
    """
    v_meta = input_data.video_metadata
    vid = input_data.video_id
    c_meta = v_meta.channel_metadata if v_meta else None

    raw_uploader = v_meta.uploader if (v_meta and v_meta.uploader) else (c_meta.channel_name if c_meta else "")
    full_name, first_name = _clean_creator_name(raw_uploader, c_meta.channel_name if c_meta else None)

    greet = f"Hi {first_name}," if first_name != "there" else "Hi there,"
    video_title = v_meta.title.strip() if (v_meta and v_meta.title) else vid

    # Clean title for natural subject line & intro
    clean_title = re.sub(r"[#\(\)\[\]]", "", video_title).strip()
    if len(clean_title) > 45:
        short_title = clean_title[:42].strip() + "..."
    else:
        short_title = clean_title

    subject = f"A thumbnail idea for your {short_title} video"
    intro = f"{greet}\n\nI came across your {video_title} video and liked the concept, so I put together a thumbnail concept for it."
    opportunity = ""  # No design criticism or opportunity commentary!
    proof = "I've attached the redesigned thumbnail along with a quick before/after and homepage preview so you can see how it could look on YouTube."
    cta = "Just wanted to share the idea — no pressure at all. If you like the direction, I'd be happy to work on thumbnails for a future upload. Would you be open to trying it out?"

    return subject, intro, opportunity, proof, cta


def generate_deterministic_fallback_message(
    input_data: PersonalizedMessageInput,
    reason: str = "Deterministic fallback requested",
) -> PersonalizedMessageResult:
    """
    Generate a clean, human outreach message following the New Outreach Philosophy.
    """
    v_meta = input_data.video_metadata
    c_meta = v_meta.channel_metadata if v_meta else None
    ctrl = input_data.controller_result

    uploader_name = "there"
    if v_meta and v_meta.uploader and v_meta.uploader.strip():
        uploader_name = v_meta.uploader.strip()
    elif c_meta and c_meta.channel_name and c_meta.channel_name.strip():
        uploader_name = c_meta.channel_name.strip()

    video_title = "your recent video"
    if v_meta and v_meta.title and v_meta.title.strip():
        video_title = v_meta.title.strip()

    subject_line, v_intro, _, v_proof, cta = synthesize_video_specific_observations(input_data)

    raw_body_paragraphs = [
        v_intro,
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
        logger.warning(f"[PERSONALIZED_MESSAGE] Deterministic fallback failed quality gate: {qual_errors}")

    signals_used = ["creator_name", "video_title", "thumbnail_concept_attached"]

    created_at_iso = datetime.now(timezone.utc).isoformat()

    if ctrl is not None:
        ba_path = ctrl.before_after_image_path if (ctrl.before_after_image_path and Path(ctrl.before_after_image_path).exists()) else None
        yt_path = ctrl.youtube_mockup_image_path if (ctrl.youtube_mockup_image_path and Path(ctrl.youtube_mockup_image_path).exists()) else None
    else:
        cand_ba = Path(f"data/qa/{input_data.video_id}/{input_data.video_id}_before_after.png")
        ba_path = str(cand_ba.resolve()) if (cand_ba.exists() and cand_ba.is_file()) else None
        cand_yt = Path(f"data/qa/{input_data.video_id}/{input_data.video_id}_youtube_mockup.png")
        yt_path = str(cand_yt.resolve()) if (cand_yt.exists() and cand_yt.is_file()) else None

    # Resolve generated redesigned thumbnail path
    gen_path = ctrl.final_image_path if (ctrl and ctrl.final_image_path and Path(ctrl.final_image_path).exists()) else None
    if not gen_path:
        for ext in [".png", ".jpg", ".jpeg"]:
            cand = Path(f"data/generated_thumbnails/{input_data.video_id}{ext}")
            if cand.exists() and cand.is_file():
                gen_path = str(cand.resolve())
                break

    # Resolve original source thumbnail path
    orig_path = None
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
        generated_thumbnail_image_path=gen_path,
        original_thumbnail_image_path=orig_path,
        before_after_image_path=ba_path,
        youtube_mockup_image_path=yt_path,
        created_at=created_at_iso,
        error_message=reason,
    )


def generate_personalized_message(
    input_data: PersonalizedMessageInput,
    ollama_url: Optional[str] = None,
    timeout: int = 15,
    force_fallback: bool = False,
) -> PersonalizedMessageResult:
    """
    Generate a personalized outreach message for a YouTube creator.
    Tries structured local Ollama inference first; validates output against Quality Gate,
    and falls back to deterministic generation if Ollama is unavailable or fails quality gate.
    """
    vid = input_data.video_id
    if not vid or not vid.strip():
        raise ValueError("video_id must not be empty")

    ctrl = input_data.controller_result

    if ctrl is not None:
        ba_path = ctrl.before_after_image_path if (ctrl.before_after_image_path and Path(ctrl.before_after_image_path).exists()) else None
        yt_path = ctrl.youtube_mockup_image_path if (ctrl.youtube_mockup_image_path and Path(ctrl.youtube_mockup_image_path).exists()) else None
    else:
        cand_ba = Path(f"data/qa/{vid}/{vid}_before_after.png")
        ba_path = str(cand_ba.resolve()) if (cand_ba.exists() and cand_ba.is_file()) else None
        cand_yt = Path(f"data/qa/{vid}/{vid}_youtube_mockup.png")
        yt_path = str(cand_yt.resolve()) if (cand_yt.exists() and cand_yt.is_file()) else None

    v_meta = input_data.video_metadata
    c_meta = v_meta.channel_metadata if v_meta else None
    uploader_name = v_meta.uploader if (v_meta and v_meta.uploader) else (c_meta.channel_name if c_meta else "Creator")
    video_title = v_meta.title if (v_meta and v_meta.title) else "Video"

    if force_fallback:
        return generate_deterministic_fallback_message(input_data, reason="force_fallback=True requested")

    base_url = ollama_url or OLLAMA_HOST
    chat_endpoint = f"{base_url.rstrip('/')}/api/chat"

    prompt_text = _build_ollama_prompt(input_data)

    payload = {
        "model": QWEN_MODEL_NAME,
        "messages": [
            {"role": "user", "content": prompt_text}
        ],
        "stream": False,
        "format": "json",
    }

    try:
        logger.info(f"[PERSONALIZED_MESSAGE] Invoking Ollama ({QWEN_MODEL_NAME}) for video_id={vid}...")
        resp = requests.post(chat_endpoint, json=payload, timeout=timeout)
        resp.raise_for_status()

        resp_json = resp.json()
        raw_content = resp_json.get("message", {}).get("content", "")

        parsed_dict = json.loads(raw_content)

        subject = parsed_dict.get("subject_line", "").strip()
        raw_body = parsed_dict.get("message_body", "").strip()
        body = normalize_and_append_signature(raw_body)
        signals = parsed_dict.get("personalization_signals_used", ["creator_name", "video_title"])

        if not subject or not body:
            logger.warning(f"[PERSONALIZED_MESSAGE] Ollama returned empty subject or body for video_id={vid}")
            return generate_deterministic_fallback_message(input_data, reason="Malformed empty response from LLM")

        # Validate Quality Gate
        is_valid, q_errors = validate_outreach_message_quality(
            subject_line=subject,
            message_body=body,
            video_title=video_title,
            uploader=uploader_name,
        )

        if not is_valid:
            logger.warning(f"[PERSONALIZED_MESSAGE] Rejected Ollama output due to Quality Gate failures in video_id={vid}: {q_errors}")
            return generate_deterministic_fallback_message(input_data, reason=f"Ollama output failed Quality Gate: {q_errors[0]}")

        created_at_iso = datetime.now(timezone.utc).isoformat()

        # Resolve generated redesigned thumbnail path
        gen_path = ctrl.final_image_path if (ctrl and ctrl.final_image_path and Path(ctrl.final_image_path).exists()) else None
        if not gen_path:
            for ext in [".png", ".jpg", ".jpeg"]:
                cand = Path(f"data/generated_thumbnails/{vid}{ext}")
                if cand.exists() and cand.is_file():
                    gen_path = str(cand.resolve())
                    break

        # Resolve original source thumbnail path
        orig_path = None
        for ext in [".jpg", ".png", ".jpeg"]:
            cand = Path(f"data/thumbnails/{vid}{ext}")
            if cand.exists() and cand.is_file():
                orig_path = str(cand.resolve())
                break

        logger.info(f"[PERSONALIZED_MESSAGE] Successfully generated personalized message via Ollama for video_id={vid}")

        res = PersonalizedMessageResult(
            video_id=vid,
            email=input_data.email,
            uploader=uploader_name,
            video_title=video_title,
            status="SUCCESS",
            subject_line=subject,
            message_body=body,
            personalization_signals_used=signals if isinstance(signals, list) else ["creator_name", "video_title"],
            generated_thumbnail_image_path=gen_path,
            original_thumbnail_image_path=orig_path,
            before_after_image_path=ba_path,
            youtube_mockup_image_path=yt_path,
            created_at=created_at_iso,
        )

        if res.video_id != input_data.video_id:
            raise ValueError(f"PersonalizedMessageResult video_id '{res.video_id}' does not match input video_id '{input_data.video_id}'")
        if res.email != input_data.email:
            raise ValueError(f"PersonalizedMessageResult email '{res.email}' does not match input email '{input_data.email}'")

        return res

    except Exception as exc:
        logger.warning(f"[PERSONALIZED_MESSAGE] Ollama inference unavailable or failed ({exc}). Using deterministic fallback.")
        return generate_deterministic_fallback_message(input_data, reason=f"Ollama inference exception: {exc}")


def save_personalized_message(
    result: PersonalizedMessageResult,
    output_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """
    Persist a PersonalizedMessageResult to data/qa/{video_id}/personalized_message.json.
    """
    default_dir = Path(__file__).resolve().parent.parent / "data" / "qa" / result.video_id
    out_dir = Path(output_dir) if output_dir else default_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "personalized_message.json"

    tmp_file = out_dir / "personalized_message_tmp.json"
    tmp_file.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    if out_file.exists():
        out_file.unlink()
    tmp_file.rename(out_file)

    logger.info(f"[PERSONALIZED_MESSAGE] Persisted message artifact to {out_file}")
    return out_file
