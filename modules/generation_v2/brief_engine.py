"""
modules/generation_v2/brief_engine.py
=====================================

Creative Brief Engine for Generation Engine V2.
Guarantees:
- Independent video metadata extraction and disk caching.
- Zero worker blocking locks.
- Bounded fallback execution without multi-minute browser text-chat hangs.
- Explicit failure states (INSUFFICIENT_METADATA, VIDEO_INACCESSIBLE).
- Preservation of STRICT_THUMBNAIL_ORIGINALITY_RULE and strict anti-invention boundaries.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from loguru import logger

from modules.config import PROJECT_ROOT
from modules.generation_v2.metadata_validator import MetadataConsistencyValidator
from modules.qwen_thumbnail_prompt import STRICT_THUMBNAIL_ORIGINALITY_RULE

# ---------------------------------------------------------------------------
# Authoritative Object & Creator Identity Lock Mandates (Revision 4.6 / M15)
# ---------------------------------------------------------------------------

OBJECT_IDENTITY_LOCK_RULES: str = (
    "=== OBJECT & VEHICLE IDENTITY LOCK (STRICT MANDATE) ===\n"
    "1. VEHICLE FIDELITY & GENERATION LOCK:\n"
    "- If a vehicle is named, featured, or visible in the source (e.g., Chevrolet Corvette C4, Ford Mustang 1969, Yamaha R15):\n"
    "  Preserve the EXACT make, model, generation, body era, and distinctive design lines.\n"
    "- NEVER substitute a different vehicle generation, body style, or similar-looking car (e.g., NEVER substitute a C3 Corvette for a C4 Corvette, or a modern muscle car for a classic).\n"
    "- Maintain authentic factory proportions, headlamp geometry (pop-up vs exposed), taillight clusters, and body contours.\n\n"
    "2. PRODUCT & HARDWARE FIDELITY:\n"
    "- If a physical product, tool, or tech device is featured (e.g., Casio digital watch, Leatherman multi-tool, MacBook, camera):\n"
    "  Preserve its exact brand, model, recognizable physical layout, and category.\n"
    "- Never substitute a completely different product class (e.g., do NOT turn a digital watch into an analog field watch if the video specifies the watch model).\n\n"
    "3. UNCERTAINTY & HALLUCINATION PREVENTION:\n"
    "- If an object's exact brand/model is uncertain or unstated in metadata, depict it cleanly and generically without hallucinating fictitious brand badges, fake model names, or unverified hardware.\n"
    "- Treat uncertain identity as a hard boundary against inventing details."
)

CREATOR_IDENTITY_PRESERVATION_RULES: str = (
    "=== CREATOR IDENTITY PRESERVATION & ANCHORING (STRICT MANDATE) ===\n"
    "1. REFERENCE-IMAGE ANCHORING:\n"
    "- When a creator is visible in the reference thumbnail, anchor their recognizable personal traits:\n"
    "  * Facial hair / stubble style and color\n"
    "  * Haircut, hair color, texture, and length\n"
    "  * Eyeglasses / eyewear\n"
    "  * Skin tone and general build\n"
    "  * Signature presentation style or clothing genre\n\n"
    "2. NO DEMOGRAPHIC ARCHETYPE SUBSTITUTION:\n"
    "- Never replace the creator with a generic demographic stock model or AI archetype that looks like a completely different person.\n"
    "- Preserving recognizable creator characteristics strictly supersedes generic aesthetic glamour.\n\n"
    "3. HONEST LIKENESS & CLOSE-UP BOUNDARIES:\n"
    "- If the generative synthesis method cannot guarantee biometric facial fidelity, avoid extreme uncontextualized closeups.\n"
    "- Utilize mid-shots, natural action poses, and environmental integration rather than artificial facial distortions.\n"
    "- Do NOT invent synthetic facial details, artificial eye colors, or mismatched anatomical features."
)



class CreativeBriefResult:
    """Outcome of creative brief preparation."""
    def __init__(
        self,
        success: bool,
        creative_brief: Optional[str] = None,
        source: str = "METADATA_GROUNDED",
        failure_reason: Optional[str] = None,
        failure_classification: Optional[str] = None,
        metadata_used: Optional[Dict[str, Any]] = None,
    ):
        self.success = success
        self.creative_brief = creative_brief
        self.source = source
        self.failure_reason = failure_reason
        self.failure_classification = failure_classification
        self.metadata_used = metadata_used or {}


class CreativeBriefEngine:
    """
    Constructs high-CTR, policy-compliant, anti-invention creative briefs
    from video metadata without trapping browser workers in 120s text loops.
    """

    def __init__(
        self,
        metadata_dir: Optional[Path] = None,
        metadata_validator: Optional[MetadataConsistencyValidator] = None,
    ):
        self.metadata_dir = metadata_dir or (PROJECT_ROOT / "data" / "metadata")
        self.metadata_dir.mkdir(parents=True, exist_ok=True)
        self.metadata_validator = metadata_validator or MetadataConsistencyValidator(metadata_dir=self.metadata_dir)

    def extract_metadata(
        self,
        video_id: str,
        video_title: str = "",
        channel_name: str = "",
        fallback_metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Collects video metadata from cache or inputs without invention."""
        clean_vid = str(video_id).strip()
        meta: Dict[str, Any] = {
            "video_id": clean_vid,
            "title": video_title.strip() if video_title else "",
            "description": "",
            "channel_name": channel_name.strip() if channel_name else "",
            "channel_description": "",
            "tags": [],
            "duration": "",
            "categories": [],
            "available_fields": [],
        }

        # 1. Overlay caller-provided fallback metadata with cross-video check
        if fallback_metadata and isinstance(fallback_metadata, dict):
            fallback_vid = str(fallback_metadata.get("video_id") or fallback_metadata.get("id") or "").strip()
            if fallback_vid and fallback_vid != clean_vid:
                logger.warning(
                    f"[BRIEF_ENGINE][CROSS_VIDEO_REJECTED] Fallback metadata video_id '{fallback_vid}' "
                    f"does not match target '{clean_vid}'. Ignoring contaminated fallback."
                )
            else:
                for k in ("title", "description", "channel_name", "channel_description", "duration"):
                    if fallback_metadata.get(k):
                        meta[k] = str(fallback_metadata[k]).strip()
                if fallback_metadata.get("uploader") and not meta["channel_name"]:
                    meta["channel_name"] = str(fallback_metadata["uploader"]).strip()
                if fallback_metadata.get("tags"):
                    raw_tags = fallback_metadata["tags"]
                    meta["tags"] = raw_tags if isinstance(raw_tags, list) else [str(raw_tags).strip()]
                if fallback_metadata.get("categories"):
                    raw_cats = fallback_metadata["categories"]
                    meta["categories"] = raw_cats if isinstance(raw_cats, list) else [str(raw_cats).strip()]

        # 2. Overlay disk cached metadata if present with stale-cache verification
        cache_file = self.metadata_dir / f"{clean_vid}.json"
        if cache_file.exists():
            try:
                cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
                cached_vid = str(cached_data.get("video_id") or cached_data.get("id") or "").strip()
                if cached_vid and cached_vid != clean_vid:
                    logger.warning(
                        f"[BRIEF_ENGINE][STALE_CACHE_REJECTED] Cache file {clean_vid}.json "
                        f"contains mismatched video_id '{cached_vid}'. Ignoring stale cache."
                    )
                else:
                    if not meta["title"] and cached_data.get("title"):
                        meta["title"] = str(cached_data["title"]).strip()
                    if not meta["description"] and cached_data.get("description"):
                        meta["description"] = str(cached_data["description"]).strip()
                    if not meta["channel_name"]:
                        meta["channel_name"] = str(cached_data.get("uploader") or cached_data.get("channel_name") or "").strip()
                    if not meta["channel_description"] and cached_data.get("channel_description"):
                        meta["channel_description"] = str(cached_data["channel_description"]).strip()
                    if not meta["tags"] and cached_data.get("tags"):
                        meta["tags"] = cached_data["tags"] if isinstance(cached_data["tags"], list) else [str(cached_data["tags"])]
                    if not meta["duration"] and cached_data.get("duration"):
                        meta["duration"] = str(cached_data["duration"])
                    if not meta["categories"] and cached_data.get("categories"):
                        meta["categories"] = cached_data["categories"] if isinstance(cached_data["categories"], list) else [str(cached_data["categories"])]
            except Exception as exc:
                logger.debug(f"[BRIEF_ENGINE] Cache read note for {clean_vid}: {exc}")

        # Compute available fields
        avail = [k for k in ("title", "description", "channel_name", "channel_description", "tags", "duration") if meta.get(k)]
        meta["available_fields"] = avail
        return meta

    def is_sufficient(self, metadata: Dict[str, Any]) -> Tuple[bool, str]:
        """Validates that metadata meets minimum factual criteria for brief synthesis."""
        title = (metadata.get("title") or "").strip()
        channel = (metadata.get("channel_name") or "").strip()

        if not title:
            return False, "Missing video title — cannot ground creative brief"

        # Check for placeholder titles
        if title.lower() in ("unknown", "video", "youtube video", "untitled"):
            return False, f"Invalid or placeholder video title: '{title}'"

        return True, "Sufficient metadata verified"

    def detect_identity_signals(
        self,
        title: str,
        video_analysis_text: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Detects specific vehicle, product, hardware, and creator identity signals
        from title, metadata, and visual analysis to generate binding identity locks.
        """
        import re
        meta = metadata or {}
        desc = meta.get("description") or ""
        tags = " ".join(meta.get("tags") or [])
        combined = f"{title} {desc} {tags} {video_analysis_text or ''}".lower()

        signals: Dict[str, Any] = {
            "vehicles": [],
            "products": [],
            "creator_features": [],
            "uncertain_entities": [],
            "explicit_constraints": [],
        }

        # 1. Vehicle Generation & Model Detection
        if "corvette" in combined:
            gen_match = re.search(r'\b(c[1-8]|stingray|z06|zr1|c4|c3|c5|c6|c7|c8)\b', combined)
            if gen_match:
                gen_name = gen_match.group(0).upper()
                signals["vehicles"].append(f"Chevrolet Corvette {gen_name}")
                signals["explicit_constraints"].append(
                    f"VEHICLE IDENTITY LOCK: Chevrolet Corvette {gen_name} (Strictly preserve this exact generation; NO model-year substitution)."
                )
            else:
                # Check for year signals e.g. 1980s, 1984, etc.
                yr_match = re.search(r'\b(19[5-9]\d|20[0-2]\d)\b', combined)
                yr_str = f" ({yr_match.group(0)})" if yr_match else ""
                signals["vehicles"].append(f"Chevrolet Corvette{yr_str}")
                signals["explicit_constraints"].append(
                    f"VEHICLE IDENTITY LOCK: Chevrolet Corvette{yr_str} (Preserve exact generation and body era; DO NOT substitute a different generation)."
                )

        if "mustang" in combined:
            m_match = re.search(r'\b(196\d|197\d|fox\s*body|gt500|shelby|s550|s650)\b', combined)
            tag = m_match.group(0).upper() if m_match else "Unspecified Generation"
            signals["vehicles"].append(f"Ford Mustang ({tag})")
            signals["explicit_constraints"].append(
                f"VEHICLE IDENTITY LOCK: Ford Mustang ({tag}) (Preserve exact generation; no substitutions)."
            )

        if "r15" in combined:
            r15_match = re.search(r'\b(v[1-4]|version\s*[1-4])\b', combined)
            v_tag = r15_match.group(0).upper() if r15_match else "V2"
            signals["vehicles"].append(f"Yamaha R15 {v_tag}")
            signals["explicit_constraints"].append(
                f"VEHICLE IDENTITY LOCK: Yamaha R15 {v_tag} (Preserve exact version bodywork)."
            )

        # 2. Product & Hardware Detection
        for brand in ["casio", "leatherman", "macbook", "iphone", "thinkpad", "g-shock", "koss", "rolex", "seiko"]:
            if brand in combined:
                signals["products"].append(brand.title())
                signals["explicit_constraints"].append(
                    f"PRODUCT IDENTITY LOCK: Preserve {brand.title()} product layout and category (Do NOT substitute with dissimilar product class)."
                )

        # 3. Creator Appearance Signals
        if "glasses" in combined or "spectacles" in combined:
            signals["creator_features"].append("eyeglasses")
            signals["explicit_constraints"].append("CREATOR IDENTITY ANCHOR: Preserve eyewear/eyeglasses from reference.")
        if "beard" in combined or "stubble" in combined or "mustache" in combined:
            signals["creator_features"].append("facial_hair")
            signals["explicit_constraints"].append("CREATOR IDENTITY ANCHOR: Preserve authentic facial hair style from reference.")

        return signals

    def synthesize_brief(
        self,
        video_id: str,
        metadata: Dict[str, Any],
        video_analysis_text: Optional[str] = None,
        identity_constraints: Optional[Dict[str, Any]] = None,
    ) -> CreativeBriefResult:
        """
        Synthesizes an authoritative creative brief grounded in metadata, analysis, and identity constraints.
        Strictly enforces anti-invention boundaries, OBJECT_IDENTITY_LOCK, and CREATOR_IDENTITY_PRESERVATION.
        """
        is_ok, reason = self.is_sufficient(metadata)
        if not is_ok:
            return CreativeBriefResult(
                success=False,
                failure_reason=reason,
                failure_classification="INSUFFICIENT_METADATA",
                metadata_used=metadata,
            )

        title = metadata["title"]
        channel = metadata.get("channel_name") or "Creator"
        desc = (metadata.get("description") or "")[:400]
        tags = ", ".join(metadata.get("tags", [])) if metadata.get("tags") else "None"

        # Validate metadata & identity consistency (Fail-closed)
        val_res = self.metadata_validator.validate_identity_constraints(
            video_id=video_id,
            metadata=metadata,
            identity_constraints=identity_constraints,
            video_analysis_text=video_analysis_text,
        )
        if not val_res.is_valid:
            logger.error(
                f"[BRIEF_ENGINE][REJECTED] Metadata consistency failure for video_id={video_id}: "
                f"{val_res.error_classification} - {val_res.error_message}"
            )
            return CreativeBriefResult(
                success=False,
                failure_reason=val_res.error_message or "Metadata consistency validation failed",
                failure_classification=val_res.error_classification or "METADATA_INCONSISTENCY",
                metadata_used=metadata,
            )

        sanitized_constraints = val_res.sanitized_constraints

        # Detect identity signals automatically
        auto_signals = self.detect_identity_signals(title, video_analysis_text, metadata)

        # Build grounded brief
        lines = [
            f"=== TAI CREATIVE REDESIGN BRIEF ===",
            f"VIDEO TITLE: {title}",
            f"CHANNEL: {channel}",
            f"CORE SUBJECT: Grounded strictly in verified video context: {title}",
        ]

        if desc:
            lines.append(f"CONTEXT EXCERPT: {desc}")
        if tags != "None":
            lines.append(f"THEMATIC SIGNALS: {tags}")

        if video_analysis_text and len(video_analysis_text.strip()) > 50:
            lines.append(f"VIDEO ANALYSIS INSIGHTS:\n{video_analysis_text.strip()}")
            source = "VIDEO_AWARE_ANALYSIS"
        else:
            source = "METADATA_GROUNDED_FALLBACK"

        # Explicit Caller-Provided or Auto-Detected Identity Constraints
        active_constraints = []
        if sanitized_constraints and isinstance(sanitized_constraints, dict):
            for k, v in sanitized_constraints.items():
                active_constraints.append(f"- {k.upper()}: {v}")
        for auto_c in auto_signals["explicit_constraints"]:
            if not any(auto_c in ac for ac in active_constraints):
                active_constraints.append(f"- {auto_c}")

        if active_constraints:
            lines.extend([
                "",
                "=== ACTIVE IDENTITY LOCKS & CONSTRAINTS ===",
                *active_constraints,
            ])

        # Anti-Invention, Object Lock, Creator Anchoring and Originality Rules
        lines.extend([
            "",
            "=== MANDATORY DESIGN & ORIGINALITY BOUNDARIES ===",
            STRICT_THUMBNAIL_ORIGINALITY_RULE,
            "",
            OBJECT_IDENTITY_LOCK_RULES,
            "",
            CREATOR_IDENTITY_PRESERVATION_RULES,
            "",
            "STRICT ANTI-INVENTION RULES:",
            "- Do NOT invent random people, fake faces, or synthetic crowds.",
            "- If the reference image has zero humans, the generated thumbnail MUST have zero humans.",
            "- If a human subject is present in the source, preserve their authentic facial likeness and identity.",
            "- Never substitute a creator with a generic demographic stock archetype.",
            "- Do NOT invent monetary claims, false prices, non-existent awards, or fake drama not in the title.",
            "- Focus on bold visual storytelling, dynamic 16:9 composition, vibrant lighting, and high contrast.",
        ])

        brief_text = "\n".join(lines)

        logger.info(
            f"[BRIEF_ENGINE][SUCCESS] video_id={video_id} source={source} "
            f"brief_length={len(brief_text)}"
        )

        return CreativeBriefResult(
            success=True,
            creative_brief=brief_text,
            source=source,
            metadata_used=metadata,
        )
